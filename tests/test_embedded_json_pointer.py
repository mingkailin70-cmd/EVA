from unittest import TestCase
from unittest.mock import patch
import os
import origin_reader,public_web as web
from ports.web.unknown_native import NativeUnknownPicker
from ports.web.embedded_records import observe
from source_receipt import event,digest

URL="https://www.example.org/public"
DATA=' {"stats":[{"flow":12.50}],"link":"https://www.iana.org/next"}\n'
TAG='<script type="application/json" id="public-data">'+DATA+'</script>'
HTML='<title>Public fixture</title><script>throw new Error("must not execute");</script><script type="application/json" id="other">{"other":"do not read"}</script>'+TAG
TERM="embed:public-data:/stats/0/flow"
def read(url,route,guard,**kw):
    guard();r=event(url,HTML.encode(),"TLSv1.3",b"fixture",1,"article")
    r.update(trust="origin_tls",redirects=0)
    return HTML,r

class EmbeddedPointer(TestCase):
    def setUp(self):
        self.enterContext(patch.dict(os.environ,{"EVA_EXPLICIT_PUBLIC_JSON":"1","EVA_EXPLICIT_EMBEDDED_JSON":"1","EVA_PUBLIC_DATA_COMPARE":"1"}))
        self.enterContext(patch.object(web,"network",return_value=1))
    def test_exact_public_data_script_and_default_off(self):
        p=NativeUnknownPicker();key=p.request("owner",{"action":"offer"})["id"]
        with patch.object(origin_reader,"_read",side_effect=read) as transport:
            for flag in ("EVA_EXPLICIT_EMBEDDED_JSON","EVA_EXPLICIT_PUBLIC_JSON"):
                with patch.dict(os.environ,{flag:"0"}):
                    with self.assertRaises(PermissionError):p.choose_local(key,URL,TERM)
            for bad in ("embed:public-data:stats","embed:public-data:/stats/*","embed:public-data:/stats/~2"):
                with self.assertRaises((ValueError,PermissionError)):p.choose_local(key,URL,bad)
            for unsafe in ("https://www.example.org/login","https://www.example.org/account/profile","https://www.example.org/%61uth"):
                with self.assertRaises(PermissionError):p.choose_local(key,unsafe,TERM)
            proposal=p.choose_local(key,URL,TERM)
            transport.assert_not_called()
            result=p.confirm_local(key,proposal)
            hit=result["passages"][0]
            self.assertEqual((hit["json_pointer"],hit["json_type"],hit["text"]),("/stats/0/flow","number","12.50"))
            self.assertEqual(hit["sha256"],digest(b"12.50"))
            self.assertEqual(result["receipt"]["digest"],digest(HTML.encode()))
            self.assertEqual(result["embedded_sha256"],digest(DATA.encode()))
            self.assertEqual(result["embedded_bytes"],len(DATA.encode()))
            self.assertEqual(result["sources"],[]);self.assertEqual(result["navigation"],[])
            self.assertFalse(result["claim_proven"])
            self.assertNotIn("comparison_available",p.request("owner",dict(action="status",id=key)))
            with self.assertRaises(PermissionError):p.request("owner",dict(action="offer_data_second",id=key))
            transport.assert_called_once()
    def test_duplicate_wrong_type_external_hidden_sensitive_and_bound(self):
        for malformed in (TAG+TAG,TAG+'<div id="public-data"></div>',
            TAG.replace('application/json','text/javascript'),TAG.replace('type="application/json"','type'),
            TAG.replace('id="public-data"','id="public-data" src="https://example.org/other"'),
            '<template>'+TAG+'</template>','<textarea>'+TAG+'</textarea>','<div hidden>'+TAG+'</div>',
            '<script id="public-data" type="application/json"/>',TAG.replace(DATA,'{"password":"x","stats":[{"flow":12.5}]}'),
            TAG.replace(DATA,'{"a":"'+('x'*262145)+'"}'),TAG.replace('</script>',''),'<meta http-equiv="refresh" content="0;url=/login">'+TAG):
            with self.subTest(sample=malformed[:60]),self.assertRaises(OSError):
                observe(malformed,TERM,lambda:None)
        self.assertEqual(observe(TAG,"embed:public-data:/stats",lambda:None)["passages"],[])
        self.assertEqual(observe(TAG,"embed:public-data:/unknown",lambda:None)["passages"],[])
        p=NativeUnknownPicker();key=p.request("owner",{"action":"offer"})["id"]
        proposal=p.choose_local(key,URL,TERM)
        def challenged(url,route,guard,**kw):
            body=HTML+'<form id="captcha"><input type="password"></form>'
            r=event(url,body.encode(),"TLSv1.3",b"fixture",1,"article");r.update(trust="origin_tls",redirects=0)
            return body,r
        with patch.object(origin_reader,"_read",side_effect=challenged):
            with self.assertRaises(OSError):p.confirm_local(key,proposal)
        q=NativeUnknownPicker();key=q.request("owner",{"action":"offer"})["id"];proposal=q.choose_local(key,URL,TERM)
        def login(url,route,guard,**kw):
            body=HTML.replace("Public fixture","Login")
            r=event(url,body.encode(),"TLSv1.3",b"fixture",1,"article");r.update(trust="origin_tls",redirects=0)
            return body,r
        with patch.object(origin_reader,"_read",side_effect=login):
            with self.assertRaises(OSError):q.confirm_local(key,proposal)
