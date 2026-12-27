from unittest import TestCase
from unittest.mock import patch
import os
import origin_reader,public_web as web
from ports.web.unknown_native import NativeUnknownPicker
from ports.web.table_records import observations,serial
from source_receipt import event,digest

URL1="https://www.example.org/release"
URL2="https://www.iana.org/release"
TABLE1='<title>Public fixture</title><table><thead><tr><th scope="col">Currency</th><th scope="col">USD per unit</th></tr></thead><tbody><tr><th scope="row">EUR</th><td>1.0956</td></tr></tbody></table>'
TABLE2='<title>Public fixture second</title><table><tr><th>Currency</th><th>Jan 2 USD per unit</th><th>Jan 3 USD per unit</th></tr><tr><td>EUR</td><td><a href="https://www.example.org/link">1.0957</a></td><td>1.0919</td></tr></table>'
DATA={URL1:TABLE1,URL2:TABLE2}
COND={"quantity":"USD per EUR","period":"2024-01-02 (date only)","unit":"USD/EUR"}

def read(url,route,guard,**kw):
    guard();body=DATA[url];r=event(url,body.encode(),"TLSv1.3",b"fixture",1,"article")
    r.update(trust="origin_tls",redirects=0)
    return body,r

class NativeTable(TestCase):
    def setUp(self):
        self.enterContext(patch.dict(os.environ,{"EVA_PUBLIC_DATA_COMPARE":"1","EVA_EXPLICIT_PUBLIC_TABLE":"1"}))
        self.enterContext(patch.object(web,"network",return_value=1))
    def test_simple_table_and_second_source(self):
        p=NativeUnknownPicker();key=p.request("owner",{"action":"offer"})["id"]
        with patch.object(origin_reader,"_read",side_effect=read) as transport:
            with patch.dict(os.environ,{"EVA_EXPLICIT_PUBLIC_TABLE":"0"}):
                with self.assertRaises(PermissionError):p.choose_local(key,URL1,"table:EUR")
            a=p.choose_local(key,URL1,"table:EUR")
            transport.assert_not_called()
            r=p.confirm_local(key,a)
            self.assertEqual(r["passages"][0]["headers"],["Currency","USD per unit"])
            self.assertEqual(r["passages"][0]["values"],["EUR","1.0956"])
            self.assertEqual(r["passages"][0]["sha256"],digest(serial(["EUR","1.0956"]).encode()))
            self.assertEqual(r["navigation"],[])
            p.request("owner",dict(action="offer_data_second",id=key))
            b=p.choose_local(key,URL2,"table:EUR")
            self.assertEqual(transport.call_count,1)
            p.confirm_local(key,b)
            result=p.request("owner",dict(action="compare_data",id=key,selection=[dict(index=0,column=2)]*2,conditions=COND))
            self.assertEqual(result["comparison"],"literal_different")
            self.assertEqual([v["value"] for v in result["observations"]],["1.0956","1.0957"])
            self.assertEqual([v["header"] for v in result["observations"]],["USD per unit","Jan 2 USD per unit"])
            self.assertEqual([(v["table"],v["row"],v["column"]) for v in result["observations"]],[(1,2,2),(1,2,2)])
            self.assertEqual(result["sources"],[]);self.assertFalse(result["claim_proven"])
            self.assertEqual(transport.call_count,2)
    def test_complex_header_bounds_and_hidden_structure(self):
        for invalid in (
            TABLE1.replace('scope="col"','colspan="2"',1),
            TABLE1.replace('USD per unit','Currency'),
            TABLE1.replace('<th scope="col">Currency</th>','<td>Currency</td>'),
            TABLE1.replace('<tr><th scope="row">','<tr hidden><th scope="row">'),
            TABLE1.replace('<tr><th scope="row">','<tr role="navigation"><th scope="row">'),
            TABLE1.replace('<td>1.0956</td>','<td><table><tr><td>1.0956</td></tr></table></td>'),
            TABLE1.replace('<td>1.0956</td>','<td>1.0956</td><td>ambiguous</td>'),
            TABLE1.replace('<td>1.0956</td>','<td headers="other">1.0956</td>'),
        ):
            self.assertEqual(observations(invalid,"EUR",lambda:None),[])
        good='<table hidden><tr><th>Hidden</th></tr><tr><td>EUR</td></tr></table>'+TABLE1
        self.assertEqual(observations(good,"EUR",lambda:None)[0]["table"],2)
        with self.assertRaises(OSError):observations("x"*1000001,"EUR",lambda:None)
        huge="<table><tr><th>Currency</th></tr>"+("<tr><td>EUR</td></tr>"*512)+"</table>"
        with self.assertRaises(OSError):observations(huge,"EUR",lambda:None)
