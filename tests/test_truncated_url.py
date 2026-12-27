from unittest import TestCase
from unittest.mock import patch
from urllib.parse import urlsplit
import public_web as web
from research_desk import ResearchDesk
from ports.web.web_session import WebTools
from ports.web.unknown_reader import UnknownRead
import origin_reader

BAD="https://developer.mozilla.org/zh-CN/docs/Web/JavaScript/Guide..."
FULL="https://developer.mozilla.org/zh-CN/docs/Web/JavaScript/Guide"
NORMAL="https://docs.python.org/3/library/os.path.html"

class TruncatedURL(TestCase):
 def setUp(self):
    self.calls=[]
    self.enterContext(patch.object(web,"network",return_value=1))
    self.enterContext(patch.object(web,"fetch",side_effect=self.fetch))
 def fetch(self,url,route,guard,events):
    self.calls.append(url)
    html='<title>Fixture</title>'+''.join(f'<h2><a href="{u}">Guide</a></h2>' for u in (BAD,FULL,NORMAL,BAD[:-3]+'\u2026',BAD[:-3]+'%E2%80%A6'))
    events.append(web.provenance.event(url,html.encode(),"TLSv1.3",b"fixture",1))
    return html
 def test_real_observed_truncated_url_remains_display_only(self):
    d=ResearchDesk()
    p=d.request("owner",dict(action="prepare",query="JavaScript Guide"))
    r=d.request("owner",dict(id=p["id"],action="search",query="JavaScript Guide"))
    rows={h["url"]:h for h in r["hits"]}
    self.assertFalse(rows[BAD]["eligible"])
    self.assertTrue(rows[BAD]["truncated"])
    self.assertTrue(rows[FULL]["eligible"])
    self.assertTrue(rows[NORMAL]["eligible"])
    for url in (BAD,BAD[:-3]+'\u2026',BAD[:-3]+'%E2%80%A6'):
       self.assertTrue(rows[url]["truncated"])
       self.assertFalse(rows[url]["eligible"])
       with self.assertRaises(PermissionError):
          d.request("owner",dict(id=p["id"],action="select",ids=[rows[url]["id"]],term="Guide"))
    self.assertEqual(len(self.calls),1)
 def test_explicit_and_origin_reject_without_network(self):
    d=ResearchDesk()
    for url in (BAD,BAD[:-3]+'\u2026',BAD[:-3]+'%E2%80%A6',BAD[:-3]+'%2E%2E%2E'):
       with self.assertRaisesRegex(ValueError,"truncated_public_url"):
          d.prepare_url("owner",url,"Guide",verify=True)
       with self.assertRaises(ValueError):WebTools().prepare("owner",(),(url,))
       with patch.object(origin_reader,"addresses") as addresses:
          with self.assertRaises(PermissionError):origin_reader._read(url,1,lambda:None)
          addresses.assert_not_called()
    with self.assertRaises(ValueError):
       UnknownRead("owner","session","task",lambda *_:True,"https://example.org/Guide...","Guide")
    self.assertEqual(self.calls,[])
    self.assertTrue(d.prepare_url("owner",NORMAL,"Guide"))
 def test_only_tail_markers(self):
    for path in ("/a.b.html","/docs/v1.2","/a.../complete","/two..","/one."):
       self.assertFalse(web.truncated_url("https://docs.python.org"+path))
    self.assertTrue(web.truncated_url(BAD+"/"))
    self.assertTrue(web.truncated_url(BAD[:-3]+"%2E%2E%2E"))
