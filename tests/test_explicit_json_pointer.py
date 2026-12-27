from unittest import TestCase
from unittest.mock import patch
import os
import origin_reader,public_web as web
from ports.web.unknown_native import NativeUnknownPicker
from ports.web.json_records import observations
from source_receipt import event,digest

URL="https://www.example.org/public.json"
BODY='{"stats":[{"flow":12.50,"x/y~z":"public text"}],"link":"https://www.iana.org/next"}'
def read(url,route,guard,**kw):
    guard();r=event(url,BODY.encode(),"TLSv1.3",b"fixture",1,"article")
    r.update(trust="origin_tls",redirects=0,content_type="application/json")
    return BODY,r

class ExactJsonPointer(TestCase):
    def setUp(self):
        self.enterContext(patch.dict(os.environ,{"EVA_EXPLICIT_PUBLIC_JSON":"1"}))
        self.enterContext(patch.object(web,"network",return_value=1))
    def test_unknown_value_exact_position_and_default_off(self):
        p=NativeUnknownPicker();key=p.request("owner",{"action":"offer"})["id"]
        with patch.object(origin_reader,"_read",side_effect=read) as transport:
            with patch.dict(os.environ,{"EVA_EXPLICIT_PUBLIC_JSON":"0"}):
                with self.assertRaises(PermissionError):p.choose_local(key,URL,"ptr:/stats/0/flow",json_records=True)
            for bad in ("ptr:stats/0/flow","ptr:/stats/*/flow","ptr:/stats/-/flow","ptr:/stats/0/x~2y","ptr:/stats/0/flow "):
                with self.assertRaises((ValueError,PermissionError)):p.choose_local(key,URL,bad,json_records=True)
            with self.assertRaises(PermissionError):p.choose_local(key,URL,"ptr:/stats/0/flow")
            proposal=p.choose_local(key,URL,"ptr:/stats/0/flow",json_records=True)
            transport.assert_not_called()
            result=p.confirm_local(key,proposal)
            hit=result["passages"][0]
            self.assertEqual((hit["json_pointer"],hit["text"],hit["json_type"]),("/stats/0/flow","12.50","number"))
            self.assertEqual(hit["sha256"],digest(b"12.50"))
            self.assertEqual(result["receipt"]["digest"],digest(BODY.encode()))
            self.assertEqual(result["data_selector"],"exact_json_pointer")
            self.assertEqual(result["sources"],[]);self.assertFalse(result["claim_proven"])
            transport.assert_called_once()
    def test_missing_non_scalars_escaping_sensitive_and_truncation(self):
        for term in ("ptr:/stats","ptr:/stats/0","ptr:/stats/0/Flow","ptr:/stats/00/flow","ptr:/missing"):
            self.assertEqual(observations(BODY,term,lambda:None),[])
        a=observations(BODY,"ptr:/stats/0/x~1y~0z",lambda:None)[0]
        self.assertEqual(a["text"],'"public text"')
        with self.assertRaises(OSError):observations('{"password":"secret","stats":12}',"ptr:/stats",lambda:None)
        long='"'+"x"*1000+'"'
        hit=observations('{"value":'+long+'}',"ptr:/value",lambda:None)[0]
        self.assertEqual((hit["start"],hit["end"]),(1,590))
        self.assertEqual(hit["value_sha256"],digest(long.encode()))
        self.assertEqual(observations(BODY,"public",lambda:None)[0]["json_pointer"],"/stats/0/x~1y~0z")
