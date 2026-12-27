import json
from dataclasses import replace
from unittest import TestCase
from unittest.mock import patch

import origin_reader as reader
import public_web as web
from source_receipt import event
from ports.web.unknown_reader import UnknownRead


class UnknownTests(TestCase):
    def setUp(self):
        self.url="https://www.example.org/guide"
        self.route=1
        self.active=True
        self.enterContext(patch.object(web,"network",lambda:self.route))

    def current(self,*_):return self.active
    def create(self,url=None):return UnknownRead("alice","s","task",self.current,url or self.url,"Python")
    def fixture(self,url,route,guard,*,explicit_host):
        guard()
        self.assertEqual((url,route,explicit_host),(self.url,1,"www.example.org"))
        html="<title>Public fixture</title><p>Python matching unknown public source fixture.</p>"
        receipt=event(url,html.encode(),"TLSv1.3",b"cert",1,"article")
        receipt.update(trust="origin_tls",redirects=0,peer="8.8.8.8")
        guard();return html,receipt

    def test_confirm_only_exact(self):
        with patch.object(reader,"_read",side_effect=self.fixture) as read:
            x=self.create()
            read.assert_not_called()
            self.assertIn("unknown",x.proposal.publisher)
            self.assertIn("Google Public DNS",x.proposal.network_path)
            for p in (replace(x.proposal,url="https://other.org/"),replace(x.proposal)):
                with self.assertRaises(PermissionError):x.confirm("alice",p)
            with self.assertRaises(PermissionError):x.confirm("bob",x.proposal)
            r=x.confirm("alice",x.proposal)
            self.assertEqual(r["sources"],[])
            self.assertEqual(r["trust"],"origin_tls_unknown_publisher")
            self.assertFalse(r["claim_proven"])
            self.assertEqual(len(r["passages"]),1)
            with self.assertRaises(PermissionError):x.confirm("alice",x.proposal)
            read.assert_called_once()
            self.assertNotIn("www.example.org",web.READERS)

    def test_private_and_unsafe_shape(self):
        invalid=["https://127.0.0.1/","https://[::1]/","https://localhost/",
                 "https://dev.local/","https://test.example/","https://x.example.org:443/",
                 "https://user@x.example.org/","https://x.example.org/?token=x","https://x.example.org/#x",
                 "https://x.example.org/%0a","http://x.example.org/","https://-abc.org/","https://docs.python.org/"]
        with patch.object(reader,"_read") as read:
            for url in invalid:
                with self.subTest(url=url),self.assertRaises((PermissionError,ValueError)):self.create(url)
            read.assert_not_called()

    def test_cancel_expiry_route(self):
        with patch.object(reader,"_read") as read:
            x=self.create();x.cancel("alice")
            with self.assertRaises(PermissionError):x.confirm("alice",x.proposal)
            x=self.create();x.end=0
            with self.assertRaises(PermissionError):x.confirm("alice",x.proposal)
            x=self.create();self.route+=1
            with self.assertRaises(PermissionError):x.confirm("alice",x.proposal)
            read.assert_not_called()

    def test_challenge_and_unknown_consumed(self):
        def challenged(*a,**kw):
            _,r=self.fixture(*a,**kw)
            return "<title>安全验证</title>",r
        with patch.object(reader,"_read",side_effect=challenged) as read:
            x=self.create()
            with self.assertRaisesRegex(OSError,"challenge"):x.confirm("alice",x.proposal)
            with self.assertRaises(PermissionError):x.confirm("alice",x.proposal)
            read.assert_called_once()

    def test_dns_public_binding(self):
        host="www.example.org"
        with patch.object(reader.http.client,"HTTPSConnection") as conn:
            response=conn.return_value.getresponse.return_value
            response.status=200
            with self.assertRaises(PermissionError):reader.addresses(host,(123,),lambda:None)
            conn.assert_not_called()
            for name,ip in [(host,"127.0.0.1"),(host,"169.254.1.2"),(host,"224.0.0.1"),
                            (host,"10.0.0.1"),("other.org","8.8.8.8")]:
                response.read.return_value=json.dumps(dict(Status=0,TC=False,
                    Question=[dict(name=name+".",type=1)],Answer=[dict(type=1,data=ip)])).encode()
                with self.subTest(ip=ip),self.assertRaises(OSError):
                    reader.addresses(host,(123,),lambda:None,explicit_host=host)
            response.read.return_value=json.dumps(dict(Status=0,TC=False,
                Question=[dict(name=host+".",type=1)],Answer=[dict(type=1,data="8.8.8.8")])).encode()
            self.assertEqual(reader.addresses(host,(123,),lambda:None,explicit_host=host),["8.8.8.8"])

    def test_direct_transport_guard(self):
        host="www.example.org"
        with patch.object(reader,"addresses",return_value=["8.8.8.8"]) as dns, \
             patch.object(reader.socket,"socket") as socket, \
             patch.object(reader.ssl,"create_default_context") as context, \
             patch.object(reader.http.client,"HTTPConnection") as http:
            tcp=socket.return_value.__enter__.return_value
            tcp.getpeername.return_value=("8.8.8.8",443)
            ctx=context.return_value;ctx.check_hostname=True;ctx.verify_mode=reader.ssl.CERT_REQUIRED
            tls=ctx.wrap_socket.return_value.__enter__.return_value
            tls.getpeername.return_value=("8.8.8.8",443);tls.version.return_value="TLSv1.3"
            tls.getpeercert.return_value=b"cert"
            r=http.return_value.getresponse.return_value.__enter__.return_value
            r.status=200;r.headers.get_content_type.return_value="text/html"
            r.headers.get_content_charset.return_value="utf-8";r.length=0
            r.getheader.side_effect=lambda name,default:default
            r.read1.side_effect=[b"<title>fixture</title>",b""]
            body,receipt=reader._read(self.url,(123,),lambda:None,explicit_host=host)
            self.assertEqual(body,"<title>fixture</title>")
            self.assertEqual(receipt["peer"],"8.8.8.8")
            tcp.connect.assert_called_once_with(("8.8.8.8",443))
            ctx.wrap_socket.assert_called_once_with(tcp,server_hostname=host)
            dns.assert_called_once_with(host,(123,),unittest_guard:=dns.call_args.args[2],explicit_host=host)
            r.status=302
            with self.assertRaises(OSError):reader._read(self.url,(123,),lambda:None,explicit_host=host)
            r.status=200;r.getheader.side_effect=lambda name,default:"attachment" if name=="Content-Disposition" else default
            with self.assertRaises(OSError):reader._read(self.url,(123,),lambda:None,explicit_host=host)
