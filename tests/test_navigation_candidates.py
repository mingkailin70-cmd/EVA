import unittest
from unittest.mock import patch
import public_web as web
import origin_reader
from research_desk import ResearchDesk
from ports.web.web_session import navigation_candidates

URL="https://docs.python.org/3/tutorial/index.html"
NEXT="https://docs.python.org/3/tutorial/controlflow.html"
HTML="""<title>Python guide</title><p>Python documentation with fixture text.</p>
<a href="controlflow.html">read next</a><a href="../library/index.html">Library</a>
<a href="https://www.w3.org/standards/">other</a><a href="/go/123">short</a>
<a href="/files/download">file</a><a href="/foo.pdf">PDF</a>
<a href="/other.html" download>download</a><a href="javascript:alert(1)">script</a>
<a href="/a.html?x=y">query</a><a href="#parts">fragment</a>"""

def receipt(url,html):
    r = web.provenance.event(url,html.encode(),"TLSv1.3",b"fixture",1,"article")
    return dict(r,trust="origin_tls",redirects=0)

class NavigationTests(unittest.TestCase):
    def test_direct_navigation_exact_approval(self):
        desk=ResearchDesk()
        calls=[]
        def read(url,route,guard):
            guard();calls.append(url)
            return HTML,receipt(url,HTML)
        def prepare(url):
            return desk.request("owner",dict(action="prepare_origin",url=url,term="Python"))
        def confirm(p):
            return desk.request("owner",dict(action="direct_read",id=p["id"],nonce=p["nonce"]))
        with patch.object(web,"network",lambda:1),patch.object(origin_reader,"read",read):
            p=prepare(URL)
            self.assertEqual(calls,[])
            result=confirm(p)
            self.assertEqual(calls,[URL])
            page=result["pages"][0]
            self.assertEqual(page["navigation"],[NEXT,"https://docs.python.org/3/library/index.html"])
            self.assertEqual(page["receipt"]["digest"],web.provenance.digest(HTML.encode()))
            p=prepare(NEXT)
            desk.request("owner",dict(action="cancel",id=p["id"]))
            with self.assertRaises(PermissionError):confirm(p)
            self.assertEqual(calls,[URL])
            p=prepare(NEXT)
            confirm(p)
            self.assertEqual(calls,[URL,NEXT])
    def test_no_navigation_for_unverified_or_error(self):
        for html in (HTML.replace("Python guide","404 Not Found"),HTML+'<base href="/other/">',
                     HTML+'<form class="captcha"><input></form>'):
            self.assertEqual(navigation_candidates(URL,html,receipt(URL,html)),[])
        r=receipt(URL,HTML)
        self.assertEqual(navigation_candidates(URL,HTML+"changed",r),[])
        self.assertEqual(navigation_candidates(URL,HTML,dict(r,trust="unverified_proxy")),[])
        self.assertEqual(navigation_candidates(URL,HTML,dict(r,status=404)),[])
        self.assertEqual(navigation_candidates(URL,HTML,dict(r,redirects=1)),[])
