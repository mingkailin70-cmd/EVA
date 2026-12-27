from unittest import TestCase
from unittest.mock import patch
from urllib.parse import urlsplit,parse_qs
import public_web as web
from research_desk import ResearchDesk

A="https://docs.python.org/a"
B="https://developer.mozilla.org/b"

class FollowupTests(TestCase):
    def setUp(self):
        self.route=1;self.calls=[];self.d=ResearchDesk()
        self.enterContext(patch.object(web,"network",lambda:self.route))
        self.enterContext(patch.object(web,"fetch",side_effect=self.fetch))
    def fetch(self,url,route,guard,events):
        guard();self.calls.append(url)
        if 'bing.com/search' in url:
            q=parse_qs(urlsplit(url).query)['q'][0]
            hits=[A] if q=="first guide" else [A,B] if q=="second guide" else []
            html="<title>Fixture</title>"+''.join(f'<h2><a href="{u}">Python fixture</a></h2>' for u in hits)
        else:html=f"<title>Fixture</title><p>Python public guide matching this source reference at {url}.</p>"
        events.append(web.provenance.event(url,html.encode(),"TLSv1.3",b"fixture",1));return html
    def call(self,key,action,**fields):
        return self.d.request("owner",dict(id=key,action=action,**fields))
    def start(self,q="first guide"):
        key=self.d.request("owner",dict(action="prepare",query=q))["id"]
        return key,self.call(key,"search",query=q)
    def test_followup_preserves_first_and_binding(self):
        key,r=self.start();first=r["hits"][0]
        p=self.call(key,"followup_prepare",query="second guide")
        self.assertEqual(len(self.calls),1)
        with self.assertRaises(PermissionError):
            self.d.request("other",dict(id=key,action="followup",nonce=p["nonce"]))
        r=self.call(key,"followup",nonce=p["nonce"])
        self.assertEqual(len(self.calls),2)
        self.assertEqual(r["queries"],["first guide","second guide"])
        self.assertEqual(len(r["hits"]),2)
        self.assertEqual(r["hits"][0]["id"],first["id"])
        self.assertEqual(r["hits"][0]["seen_queries"],r["queries"])
        self.assertEqual(r["hits"][1]["query"],"second guide")
        self.assertEqual(r["sources"],[])
        self.assertNotEqual(r["search_receipts"]["first guide"]["digest"],r["search_receipts"]["second guide"]["digest"])
        with self.assertRaises(PermissionError):self.call(key,"followup",nonce=p["nonce"])
        selection=self.call(key,"select",ids=[h["id"] for h in r["hits"]],term="Python")
        result=self.call(key,"read",nonce=selection["nonce"])
        self.assertEqual([p["evidence"]["query"] for p in result["pages"]],["first guide","second guide"])
        self.assertEqual(result["sources"],[])
    def test_cancel_and_route(self):
        key,_=self.start();p=self.call(key,"followup_prepare",query="second guide")
        self.call(key,"cancel")
        with self.assertRaises(PermissionError):self.call(key,"followup",nonce=p["nonce"])
        self.assertEqual(len(self.calls),1)
        key,_=self.start();p=self.call(key,"followup_prepare",query="second guide")
        self.route=2
        with self.assertRaises(OSError):self.call(key,"followup",nonce=p["nonce"])
        self.assertEqual(len(self.calls),2)
    def test_baidu_preview_superseded_by_followup(self):
        key,r=self.start("empty first");old=r["fallback"]["nonce"]
        p=self.call(key,"followup_prepare",query="empty second");r=self.call(key,"followup",nonce=p["nonce"])
        self.assertEqual(r["fallback"]["query"],"empty second")
        self.assertNotEqual(r["fallback"]["nonce"],old)
        self.assertEqual(len(self.calls),2)
        with self.assertRaises(PermissionError):self.call(key,"baidu",nonce=old)
        self.assertEqual(len(self.calls),2)

    def test_visual_only_second_round_is_not_source_or_draft(self):
        key,_=self.start()
        proposal=self.call(key,"followup_prepare",query="second guide")
        hits=self.call(key,"followup",nonce=proposal["nonce"])["hits"]
        selected=self.call(key,"select",ids=[hits[1]["id"]],term="diagram",visual=True)
        ocr=dict(lines=[dict(text="diagram",box=[1,2,3,4])],width=800,height=540)
        with patch("background_view.screenshot",return_value=b"pixels") as screen,patch("image_ocr.capture",return_value=ocr):
            result=self.call(key,"read",nonce=selected["nonce"])
        page=result["pages"][0]
        self.assertIn(B,screen.call_args.args[0])
        self.assertEqual(page["evidence"]["query"],"second guide")
        self.assertEqual(page["visual"]["state"],"visual_observed")
        self.assertEqual(len(self.calls),3)
        self.assertFalse(result.get("draft"))
        self.assertEqual(result["sources"],[])
