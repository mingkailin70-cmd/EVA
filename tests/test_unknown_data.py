from unittest import TestCase
from unittest.mock import patch
from dataclasses import replace
import origin_reader as origin
import public_web as web
from source_receipt import event,digest
from ports.web.unknown_reader import UnknownRead

URL="https://www.example.org/monthly.csv?time,average,ndays&time=2024-05-01T00%3A00%3A00Z"
HOST="www.example.org"
BODY="time,average,ndays\r\n2024-05-01,=2+2,31\r\n"

class DataTests(TestCase):
    def setUp(self):
        self.enterContext(patch.object(web,"network",return_value=(123,)))
    def make(self,url=URL):
        return UnknownRead("alice","s","job",lambda *_:True,url,"2024-05",visual=True)
    def response(self,body=BODY,typ="text/csv",mismatch=False):
        r=event(URL,(body+("x" if mismatch else "")).encode(),"TLSv1.3",b"cert",1,"article")
        r.update(trust="origin_tls",redirects=0,content_type=typ)
        return body,r
    def test_scope_and_literal_result(self):
        x=self.make()
        with patch.object(origin,"_read",return_value=self.response()) as read:
            read.assert_not_called()
            with self.assertRaises(PermissionError):x.confirm("alice",replace(x.proposal,url=URL+"&day=1"))
            with self.assertRaises(PermissionError):x.confirm("bob",x.proposal)
            result=x.confirm("alice",x.proposal)
            self.assertEqual(result["passages"],[dict(text="2024-05-01,=2+2,31",sha256=digest(b"2024-05-01,=2+2,31"),line=2)])
            self.assertEqual(result["navigation"],[])
            self.assertEqual(result["sources"],[])
            self.assertFalse(result["claim_proven"])
            self.assertFalse(result["publisher_independence_verified"])
            self.assertNotIn("visual",result)
            self.assertEqual(read.call_args.args[0],URL)
            with self.assertRaises(PermissionError):x.confirm("alice",x.proposal)
            read.assert_called_once()
    def test_plain_text_static_url(self):
        url="https://www.example.org/public.txt"
        x=self.make(url)
        r=event(url,BODY.encode(),"TLSv1.3",b"cert",1,"article")
        r.update(trust="origin_tls",redirects=0,content_type="text/plain")
        with patch.object(origin,"_read",return_value=(BODY,r)) as read:
            result=x.confirm("alice",x.proposal)
            self.assertEqual(result["passages"][0]["line"],2)
            self.assertEqual(result["sources"],[])
            self.assertEqual(read.call_args.args[0],url)
    def test_url_denial_before_network(self):
        urls=[URL+"&time=1",URL+"&token=1",URL.replace("time,average","time,token"),
              URL.replace("time,average","time,time"),URL+"&k="+("1"*513),
              URL.replace("%3A","%0A",1),URL.replace("https:","http:"),
              URL.replace("monthly.csv","monthly.txt"),URL+"#here",URL.replace(HOST,"127.0.0.1"),
              URL.replace("time,average,ndays","time=2024"),"https://www.example.org/monthly.csv?token=12"]
        with patch.object(origin,"_read") as read:
            for u in urls:
                with self.subTest(url=u),self.assertRaises((ValueError,PermissionError)):self.make(u)
            read.assert_not_called()
    def test_bad_body_stops_without_visual(self):
        for b,t,h in [(BODY,"text/html",False),(BODY,"text/csv",True),
                      ("<title>captcha</title>","text/plain",False),("Access denied","text/plain",False),
                      (BODY+"\0","text/plain",False),("x\n"*20001,"text/csv",False),
                      ("x"*4097,"text/csv",False)]:
            with self.subTest(t=t,h=h),patch.object(origin,"_read",return_value=self.response(b,t,h)) as read:
                x=self.make()
                with self.assertRaisesRegex(OSError,"new_host_data_"):x.confirm("alice",x.proposal)
                with self.assertRaises(PermissionError):x.confirm("alice",x.proposal)
                read.assert_called_once()
    def test_transport_exact_query_and_no_redirect_attachment(self):
        with patch.object(origin,"addresses",return_value=["8.8.8.8"]),              patch.object(origin.socket,"socket") as socket,              patch.object(origin.ssl,"create_default_context") as context,              patch.object(origin.http.client,"HTTPConnection") as http:
            tcp=socket.return_value.__enter__.return_value
            tcp.getpeername.return_value=("8.8.8.8",443)
            ctx=context.return_value;ctx.check_hostname=True;ctx.verify_mode=origin.ssl.CERT_REQUIRED
            tls=ctx.wrap_socket.return_value.__enter__.return_value
            tls.getpeername.return_value=("8.8.8.8",443);tls.version.return_value="TLSv1.3"
            tls.getpeercert.return_value=b"cert"
            conn=http.return_value
            r=conn.getresponse.return_value.__enter__.return_value
            r.status=200;r.headers.get_content_type.return_value="text/csv"
            r.headers.get_content_charset.return_value="utf-8";r.length=0
            r.getheader.side_effect=lambda name,default:default
            r.read1.side_effect=[BODY.encode(),b""]
            body,receipt=origin._read(URL,(123,),lambda:None,explicit_host=HOST)
            self.assertEqual(body,BODY);self.assertEqual(receipt["url"],URL)
            self.assertEqual(receipt["digest"],digest(BODY.encode()))
            self.assertEqual(conn.request.call_args.args,("GET","/monthly.csv?"+URL.split("?")[1]))
            with self.assertRaises(PermissionError):origin.read(URL,(123,),lambda:None)
            for status,typ,disposition in [(302,"text/csv",""),(200,"text/html",""),(200,"application/octet-stream",""),
                                          (200,"text/csv","attachment")]:
                r.status=status;r.headers.get_content_type.return_value=typ
                r.getheader.side_effect=lambda name,default,disposition=disposition:disposition if name=="Content-Disposition" else default
                with self.assertRaises(OSError):origin._read(URL,(123,),lambda:None,explicit_host=HOST)
            self.assertEqual(r.read1.call_count,2)

    def test_long_row_is_labeled_and_bound_to_whole_line(self):
        line="序号\u2028"+"X"*600+"2024-05"+"余"*610
        body="header\r\n"+line+"\r\n"
        data=self.response(body)
        with patch.object(origin,"_read",return_value=data):
            job=self.make()
            part=job.confirm("alice",job.proposal)["passages"][0]
        self.assertEqual(part["line"],2)
        self.assertEqual(part["line_sha256"],digest(line.encode()))
        self.assertEqual(part["text"],line[part["start"]-1:part["end"]])
        self.assertNotEqual(part["sha256"],part["line_sha256"])
