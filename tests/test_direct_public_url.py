import unittest
from unittest.mock import patch
import public_web as web
from research_desk import ResearchDesk

URL="https://docs.python.org/3/tutorial/index.html"

class ExplicitURLTests(unittest.TestCase):
    def setUp(self):
        self.desk=ResearchDesk()
        self.route=1
        self.calls=[]
        self.enterContext(patch.object(web,"network",lambda:self.route))
        self.enterContext(patch.object(web,"fetch",self.fetch))

    def fetch(self,url,route,guard,events):
        guard()
        self.calls.append(url)
        html="<title>Python guide</title><p>Python documentation with a matching tutorial paragraph.</p>"
        events.append(web.provenance.event(url,html.encode(),"TLSv1.3",b"fixture",1))
        guard()
        return html

    def prepare(self,url=URL):
        return self.desk.request("owner",dict(action="prepare_url",url=url,term="Python"))

    def confirm(self,proposal,owner="owner"):
        return self.desk.request(owner,dict(action="direct_read",id=proposal["id"],nonce=proposal["nonce"]))

    def test_direct_once_no_bing(self):
        p=self.prepare()
        self.assertFalse(self.calls)
        with self.assertRaises(PermissionError):
            self.confirm(p,"other")
        r=self.confirm(p)
        self.assertEqual(self.calls,[URL])
        self.assertEqual((r["sources"],r["trust"]),([],"unverified_proxy"))
        self.assertEqual(r["pages"][0]["url"],URL)
        self.assertEqual(len(r["pages"][0]["passages"]),1)
        with self.assertRaises(PermissionError):
            self.confirm(p)

    def test_unsupported(self):
        for url in ("http://docs.python.org/x","https://docs.python.org.evil.net/x",
                    "https://docs.python.org/x?secret=123","https://docs.python.org/x#frag",
                    "https://example.gov.cn/x","https://docs.python.org@evil.net/x"):
            with self.subTest(url=url),self.assertRaises(ValueError):
                self.prepare(url)
        self.assertFalse(self.calls)

    def test_cancel_and_route(self):
        p=self.prepare()
        self.desk.request("owner",dict(action="cancel",id=p["id"]))
        with self.assertRaises(PermissionError): self.confirm(p)
        p=self.prepare()
        self.route=2
        with self.assertRaises(PermissionError): self.confirm(p)
        self.assertFalse(self.calls)

    def test_cancel_during_fetch(self):
        p=self.prepare()
        def cancel(*args):
            self.desk.request("owner",dict(action="cancel",id=p["id"]))
            return self.fetch(*args)
        with patch.object(web,"fetch",cancel),self.assertRaises(PermissionError):
            self.confirm(p)
        self.assertFalse(self.calls)

    def test_wrong_nonce_and_extra_fields(self):
        p=self.prepare()
        with self.assertRaises(ValueError):
            self.desk.request("owner",dict(action="direct_read",id=p["id"],nonce=p["nonce"],url=URL))
        with self.assertRaises(PermissionError):
            self.confirm(dict(p,nonce="bad"))
        with self.assertRaises(PermissionError): self.confirm(p)
        self.assertFalse(self.calls)
