from unittest import TestCase
from unittest.mock import patch
import public_web as web
from ports.web.web_session import WebTools
from research_desk import ResearchDesk

HTML='<title>Fixture</title><main><h1>示例页面</h1><div style="font-size:32px">测试正文只在可见布局区域</div><script>fetch("https://never.example.org")</script></main>'
URL="https://docs.python.org/fixture"

class WebVisualTests(TestCase):
    def setUp(self):
        self.calls=[]
        self.enterContext(patch.object(web,"network",return_value=1))
        self.enterContext(patch.object(web,"fetch",side_effect=self.fetch))
    def fetch(self,url,route,guard,events):
        guard();self.calls.append(url)
        body=('<h2><a href="'+URL+'">fixture</a></h2>') if 'bing.com/search' in url else HTML
        events.append(web.provenance.event(url,body.encode(),"TLSv1.3",b"fixture",1));return body
    def test_host_scope_no_auto_ocr_without_option(self):
        d=ResearchDesk();p=d.request("owner",dict(action="prepare",query="测试"))
        key=p["id"];h=d.request("owner",dict(action="search",id=key,query="测试"))["hits"][0]
        selection=d.request("owner",dict(action="select",id=key,ids=[h["id"]],term="测试"))
        with patch("background_view.screenshot") as screen:
            r=d.request("owner",dict(action="read",id=key,nonce=selection["nonce"]))
            screen.assert_not_called()
        self.assertEqual(r["pages"][0]["passages"],[])
        self.assertNotIn("visual",r["pages"][0])
        self.assertEqual(r["sources"],[])
    def test_same_page_empty_only_and_one_use(self):
        tool=WebTools();t=tool.prepare("owner",(),(URL,))
        link=next(iter(tool.confirm("owner",t)["links"]))
        p=tool.read("owner",t["id"],link)
        with patch("background_view.screenshot",return_value=b"pixels") as screen,patch("image_ocr.capture",return_value=dict(lines=[dict(text="测 试 正 文",box=[1,2,3,4])],width=800,height=540)):
            with self.assertRaises(PermissionError):tool.observe_visual("owner",t["id"],p["page_id"],["测试"],lambda:None)
            self.assertEqual(tool.passages("owner",t["id"],p["page_id"],["测试"])["passages"],[])
            with self.assertRaises(PermissionError):tool.observe_visual("owner",t["id"],p["page_id"],["其他"],lambda:None)
            with self.assertRaises(PermissionError):tool.observe_visual("other",t["id"],p["page_id"],["测试"],lambda:None)
            r=tool.observe_visual("owner",t["id"],p["page_id"],["测试"],lambda:None)
            self.assertEqual(r["state"],"visual_observed")
            self.assertEqual(r["sources"],[])
            self.assertEqual(r["body_sha256"],p["receipt"]["digest"])
            with self.assertRaises(PermissionError):tool.observe_visual("owner",t["id"],p["page_id"],["测试"],lambda:None)
            screen.assert_called_once_with(HTML)
    def test_cancel_between_screenshot_and_ocr(self):
        tool=WebTools();t=tool.prepare("owner",(),(URL,))
        link=next(iter(tool.confirm("owner",t)["links"]))
        p=tool.read("owner",t["id"],link)
        tool.passages("owner",t["id"],p["page_id"],["测试"])
        def cancel(_):
            tool.cancel("owner",t["id"]);return b"pixels"
        with patch("background_view.screenshot",side_effect=cancel),patch("image_ocr.capture") as ocr:
            with self.assertRaises(PermissionError):tool.observe_visual("owner",t["id"],p["page_id"],["测试"],lambda:None)
            ocr.assert_not_called()
