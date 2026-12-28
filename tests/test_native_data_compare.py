from unittest import TestCase
from unittest.mock import patch
import os
import origin_reader,public_web as web
from ports.web.unknown_native import NativeUnknownPicker
from source_receipt import event

URL1="https://www.example.org/table.csv"
URL2="https://www.iana.org/data.json"
URL3="https://www.example.org/table.txt"
DATA={URL1:("2024,5,426.70\n","text/csv"),URL2:('{"value":426.70}',"application/json"),URL3:("2024 5 426.71","text/plain")}
PICKS=[{"index":0,"column":3},{"index":0,"column":None}]
COND={"quantity":"CO2","period":"site A May 2024","unit":"ppm"}

def read(url,route,guard,**kw):
    guard();body,mime=DATA[url];r=event(url,body.encode(),"TLSv1.3",b"fixture",1,"article")
    r.update(trust="origin_tls",redirects=0,content_type=mime)
    return body,r

class NativeDataCompare(TestCase):
    def setUp(self):
        self.enterContext(patch.dict(os.environ,{"EVA_PUBLIC_DATA_COMPARE":"1","EVA_EXPLICIT_PUBLIC_JSON":"1"}))
        self.route=1
        self.enterContext(patch.object(web,"network",lambda:self.route))
        self.transport=self.enterContext(patch.object(origin_reader,"_read",side_effect=read))
        self.p=NativeUnknownPicker()
        self.key=self.p.request("owner",{"action":"offer"})["id"]
    def request(self,action,**kw):
        return self.p.request("owner",dict(action=action,id=self.key,**kw))
    def first(self):
        proposal=self.p.choose_local(self.key,URL1,"ym:2024-05")
        self.p.confirm_local(self.key,proposal)
        return proposal
    def second(self,url=URL2):
        self.request("offer_data_second")
        p=self.p.choose_local(self.key,url,"426.7",json_records=url==URL2)
        self.p.confirm_local(self.key,p)
    def test_two_exact_receipts_and_literal_comparison(self):
        old=self.first();end=self.p.jobs[self.key]["end"]
        self.assertTrue(self.request("status")["comparison_available"])
        self.request("offer_data_second")
        p=self.p.choose_local(self.key,URL2,"426.7",json_records=True)
        self.assertEqual(self.transport.call_count,1)
        with self.assertRaises(PermissionError):self.p.confirm_local(self.key,old)
        self.p.confirm_local(self.key,p)
        self.assertEqual(end,self.p.jobs[self.key]["end"])
        r=self.request("compare_data",selection=PICKS,conditions=COND)
        self.assertEqual(r["comparison"],"literal_equal")
        self.assertEqual(r["relation"],"unknown")
        self.assertEqual([x["value"] for x in r["observations"]],["426.70","426.70"])
        self.assertEqual(r["observations"][0]["line"],1)
        self.assertEqual(r["observations"][1]["json_pointer"],"/value")
        self.assertEqual(r["sources"],[]);self.assertFalse(r["claim_proven"]);self.assertFalse(r["publisher_independence_verified"])
        with self.assertRaises(PermissionError):self.request("offer_data_second")
        with self.assertRaises(PermissionError):self.p.request("other",dict(action="compare_data",id=self.key,selection=PICKS,conditions=COND))
        with self.assertRaises(ValueError):self.request("compare_data",selection=PICKS,conditions=COND,url=URL1)
        self.assertEqual(self.transport.call_count,2)
    def test_default_off_route_and_expiry(self):
        self.first()
        with patch.dict(os.environ,{"EVA_PUBLIC_DATA_COMPARE":"0"}):
            self.assertNotIn("comparison_available",self.request("status"))
            with self.assertRaises(PermissionError):self.request("offer_data_second")
        self.second()
        self.route=2
        with self.assertRaises(PermissionError):self.request("compare_data",selection=PICKS,conditions=COND)
        self.assertEqual(self.transport.call_count,2)
    def test_txt_different_shared_host_insufficient_cancel(self):
        self.first();self.second(URL3)
        picks=[PICKS[0],{"index":0,"column":3}]
        r=self.request("compare_data",selection=picks,conditions=COND)
        self.assertEqual((r["comparison"],r["relation"]),("literal_different","possible_shared_source"))
        r=self.request("compare_data",selection=picks,conditions=dict(COND,unit=""))
        self.assertEqual(r["comparison"],"insufficient")
        r=self.request("compare_data",selection=[dict(index=0,column=400),picks[1]],conditions=COND)
        self.assertEqual(r["comparison"],"insufficient")
        self.p.jobs[self.key]["end"]=0
        with self.assertRaises(PermissionError):self.request("compare_data",selection=picks,conditions=COND)
        self.assertEqual(self.transport.call_count,2)

    def test_mirrored_line_keeps_both_original_positions(self):
        mirror="https://www.iana.org/archive.csv"
        with patch.dict(DATA,{mirror:("year,month,value\n2024,5,426.70\n","text/csv")}):
            self.first()
            self.second(mirror)
            result=self.request("compare_data",selection=[PICKS[0]]*2,conditions=COND)
        self.assertEqual(result["overlap"],["same_physical_line"])
        self.assertEqual(result["relation"],"possible_shared_source")
        self.assertEqual([r["line"] for r in result["observations"]],[1,2])
        self.assertEqual(self.transport.call_count,2)
        self.assertFalse(result["publisher_independence_verified"])
        self.assertEqual(result["sources"],[])

    def test_matching_value_in_different_month_is_not_same_line(self):
        mirror="https://www.iana.org/archive.csv"
        with patch.dict(DATA,{mirror:("2024,6,426.70\n","text/csv")}):
            self.first()
            self.second(mirror)
            result=self.request("compare_data",selection=[PICKS[0]]*2,conditions=COND)
        self.assertEqual(result["literal_relation"],"literal_equal")
        self.assertEqual(result["overlap"],[])
        self.assertEqual(result["relation"],"unknown")
