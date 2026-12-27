"""Synthetic public API JSON only, never a real network call."""
import json,os
from unittest import TestCase
from unittest.mock import patch
from dataclasses import replace
import origin_reader as origin
import public_web as web
from source_receipt import digest,event
from ports.web.unknown_reader import UnknownRead
from ports.web.json_records import observations

URL="https://learn.microsoft.com/api/catalog/?locale=en-us&type=modules&uid=learn.fixture.python"
HOST="learn.microsoft.com"
BODY='{"modules":[{"title":"Python <b>training</b>","x/y~z":"Python course","score":12.50,"url":"https://www.example.org/Python"},{"title":"Other course"}]}'


def response(body=BODY,mime="application/json",wrong_digest=False):
    raw=(body+(" " if wrong_digest else "")).encode("utf8")
    r=event(URL,raw,"TLSv1.3",b"synthetic-certificate",2,"article")
    r.update(trust="origin_tls",redirects=0,content_type=mime)
    return body,r


class ExplicitJson(TestCase):
    def setUp(self):
        self.enterContext(patch.dict(os.environ,{"EVA_EXPLICIT_PUBLIC_JSON":"1"}))
        self.enterContext(patch.object(web,"network",return_value=(123,)))
    def job(self,url=URL,term="Python",**kwargs):
        return UnknownRead("alice","s","job",lambda *_:True,url,term,json_records=True,**kwargs)
    def test_default_off_and_literal_fields(self):
        with patch.dict(os.environ,{"EVA_EXPLICIT_PUBLIC_JSON":"0"}),patch.object(origin,"_read") as read:
            with self.assertRaises(PermissionError):self.job()
            read.assert_not_called()
        with patch.object(origin,"_read",return_value=response()) as read:
            job=self.job()
            read.assert_not_called()
            with self.assertRaises(PermissionError):job.confirm("alice",replace(job.proposal,url=URL+"&limit=5"))
            with self.assertRaises(PermissionError):job.confirm("bob",job.proposal)
            result=job.confirm("alice",job.proposal)
            self.assertEqual([p["json_pointer"] for p in result["passages"]], ["/modules/0/title","/modules/0/x~1y~0z","/modules/0/url"])
            self.assertEqual(result["passages"][0]["text"], '"Python <b>training</b>"')
            self.assertEqual(result["passages"][0]["sha256"],digest(result["passages"][0]["text"].encode()))
            self.assertEqual(result["data_observation"],"json_scalar_fields")
            self.assertEqual(result["receipt"]["digest"],digest(BODY.encode()))
            self.assertEqual(result["sources"],[]);self.assertEqual(result["navigation"],[])
            self.assertFalse(result["publisher_independence_verified"]);self.assertFalse(result["claim_proven"])
            self.assertNotIn("visual",result)
            self.assertEqual(read.call_args.args[0],URL);self.assertTrue(read.call_args.kwargs["json_records"])
            with self.assertRaises(PermissionError):job.confirm("alice",job.proposal)
            read.assert_called_once()
    def test_scope_and_strict_body(self):
        with patch.object(origin,"_read") as read:
            for u in (URL+"&token=bad",URL+"&uid=another",URL+"&limit=500",URL+"&q=foo",URL+"#x",URL.replace("/api/catalog/","/api/users/"),URL.replace(HOST,"127.0.0.1"),URL.replace("locale=en-us","locale=http%3A%2F%2Fbad")):
                with self.subTest(url=u),self.assertRaises((PermissionError,ValueError)):self.job(u)
            with self.assertRaises(PermissionError):self.job(visual=True)
            read.assert_not_called()
        long='x'*300+'Python'+'y'*600
        v=observations(json.dumps({"a":[{"title":long,"n":12.5}]}),"Python",lambda:None)[0]
        self.assertEqual(v["json_pointer"],"/a/0/title")
        self.assertEqual(v["value_sha256"],digest(json.dumps(long,ensure_ascii=False).encode()))
        self.assertEqual(v["text"],json.dumps(long,ensure_ascii=False)[v["start"]-1:v["end"]])
        n=observations('{"n":12.50}',"12.5",lambda:None)[0]
        self.assertEqual((n["json_type"],n["text"]),("number","12.50"))
        for raw in ('{"a":"Python","a":"Python"}', '{"n":NaN}', '{"error":"login"}', '{"access_token":"x"}', '{"a":"'+('a'*4097)+'"}', '['*14+'null'+']'*14, '['+','.join('null' for _ in range(1001))+']', '42'):
            with self.subTest(raw=raw[:20]),self.assertRaises(OSError):observations(raw,"Python",lambda:None)
        for body,mime,bad in [(BODY,"text/html",False),(BODY,"application/json",True),('{"a":Infinity}',"application/json",False)]:
            with patch.object(origin,"_read",return_value=response(body,mime,bad)) as read:
                job=self.job()
                with self.assertRaises(OSError):job.confirm("alice",job.proposal)
                with self.assertRaises(PermissionError):job.confirm("alice",job.proposal)
                read.assert_called_once()
    def test_transport_one_exact_public_get(self):
        with patch.object(origin,"addresses",return_value=["8.8.8.8"]) as addresses, patch.object(origin.socket,"socket") as socket, patch.object(origin.ssl,"create_default_context") as context, patch.object(origin.http.client,"HTTPConnection") as http:
            tcp=socket.return_value.__enter__.return_value
            tcp.getpeername.return_value=("8.8.8.8",443)
            ctx=context.return_value;ctx.check_hostname=True;ctx.verify_mode=origin.ssl.CERT_REQUIRED
            tls=ctx.wrap_socket.return_value.__enter__.return_value
            tls.getpeername.return_value=("8.8.8.8",443);tls.version.return_value="TLSv1.3"
            tls.getpeercert.return_value=b"synthetic"
            conn=http.return_value;r=conn.getresponse.return_value.__enter__.return_value
            r.status=200;r.headers.get_content_type.return_value="application/json";r.headers.get_content_charset.return_value="utf-8";r.length=0
            r.getheader.side_effect=lambda name,default:default;r.read1.side_effect=[BODY.encode(),b""]
            with patch.dict(os.environ,{"EVA_EXPLICIT_PUBLIC_JSON":"0"}):
                with self.assertRaises(PermissionError):origin._read(URL,(123,),lambda:None,explicit_host=HOST,json_records=True)
            with self.assertRaises(PermissionError):origin.read(URL,(123,),lambda:None)
            addresses.assert_not_called()
            body,receipt=origin._read(URL,(123,),lambda:None,explicit_host=HOST,json_records=True)
            self.assertEqual(body,BODY);self.assertEqual(receipt["digest"],digest(BODY.encode()));self.assertEqual(receipt["content_type"],"application/json")
            self.assertEqual(conn.request.call_args.args,("GET","/api/catalog/?"+URL.split("?")[1]))
            self.assertFalse(set(conn.request.call_args.kwargs["headers"]) & {"Authorization","Cookie"})
            for status,mime,disposition in [(302,"application/json",""),(200,"text/html",""),(200,"application/json","attachment")]:
                r.status=status;r.headers.get_content_type.return_value=mime
                r.getheader.side_effect=lambda name,default,disposition=disposition:disposition if name=="Content-Disposition" else default
                with self.assertRaises(OSError):origin._read(URL,(123,),lambda:None,explicit_host=HOST,json_records=True)
            self.assertEqual(r.read1.call_count,2)
