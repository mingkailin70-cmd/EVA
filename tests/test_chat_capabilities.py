import unittest
from chat_capabilities import route_stream


class ChatCapabilities(unittest.TestCase):
    def test_plain_immediate(self):
        def chunks():
            yield "普通"
            yield "答复"
        result = route_stream(chunks(), {})
        self.assertEqual(next(result), "普通")
        self.assertEqual(list(result), ["答复"])

    def test_every_boundary(self):
        text='  @EVA:{"tool":"web.search","query":"公示信息"}'
        for n in range(len(text)+1):
            out={}
            answer="".join(route_stream([text[:n], text[n:]],out))
            self.assertEqual(out["query"], "公示信息")
            self.assertIn("尚未执行",answer)
            self.assertNotIn("@EVA:",answer)

    def test_closed(self):
        for body in ['{}','{"tool":"x","query":"a"}','{"tool":"web.search","query":"a","confirm":true}',
                     '{"tool":"web.search","query":"a","query":"b"}','[]','{"tool":"web.search","query":"a"} trailing',
                     '{"tool":"web.search","query":"a"}'+" "*1025]:
            out={}
            answer="".join(route_stream(iter("@EVA:"+body),out))
            self.assertFalse(out)
            self.assertIn("未执行",answer)

    def test_inline_example_is_text(self):
        text='示例 @EVA:{"tool":"plan.review","query":"日程"}'
        out={}
        self.assertEqual("".join(route_stream(iter(text),out)),text)
        self.assertFalse(out)
