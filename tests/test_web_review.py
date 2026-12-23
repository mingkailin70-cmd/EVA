import unittest
from unittest.mock import patch
import public_web as web
import web_tools as tools


class WebReview(unittest.TestCase):
    def test_host_boundary(self):
        self.assertTrue(web.readable("www.gl.gov.cn"))
        self.assertTrue(web.readable("peps.python.org"))
        self.assertFalse(web.readable("evilpython.org"))
        self.assertFalse(web.readable("docs.python.org.other.net"))

    def test_baidu(self):
        page=web.SearchPage()
        page.feed('<div class="result" mu="https://docs.python.org/"><h3><a href="https://www.baidu.com/link?k">文档</a></h3></div>')
        self.assertEqual(page.hits,{"https://docs.python.org/":"文档"})

    def test_compare(self):
        items=[dict(text="第一份公开文档原文"),dict(text="第二份公开资料原文")]
        def infer(*_):
            return '{"relation":"一致","fact":"模型对照","a":1,"b":1}'
        self.assertEqual(tools._compare(infer,"公开",items)["quotes"],[e["text"] for e in items])
        self.assertIsNone(tools._compare(infer,"公开",items[:1]))
        self.assertIsNone(tools._compare(lambda *_:infer().replace('"a":1','"a":0'),"公开",items))

    def test_no_silent_fallback(self):
        with patch.object(web,"find",side_effect=ValueError("页面受限")) as f:
            r=tools._research(dict(query="公开",engine="百度"),None,lambda:None,None,None,"s")
            self.assertEqual(f.call_count,1)
            self.assertFalse(r["evidence"])

    def test_version_comparison(self):
        items=[dict(text="Added in version 2.9."),dict(text="从 2.9 开始引入这个方法")]
        self.assertEqual(tools._compare(None,"主题",items)["relation"],"字段一致")
        items[1]["text"]="从 2.9 开始未引入这个方法"
        self.assertIsNone(tools._compare(lambda *_:"{}","主题",items))
