import json
import unittest
from task_outline import outline, TOOLS


class OutlineTests(unittest.TestCase):
    def test_order_only(self):
        def select(prompt, raw):
            self.assertIn("先看日程", prompt)
            self.assertEqual(json.loads(raw), dict(available=list(TOOLS), completed=[]))
            return '["plan.review","web.search"]'
        self.assertEqual(outline({"question":"先看日程再查公开网页"}, select),
                         dict(steps=["plan.review","web.search"],selectedBy="model",writes=0))

    def test_unclear_never_executes(self):
        result = outline({"question":"帮我弄一下"}, lambda *_:"[]")
        self.assertEqual((result["state"], result["steps"], result["writes"]), ("clarify", [], 0))

    def test_no_authority_or_parameters(self):
        for reply in (["plan.review"]*2, ["desktop.write"], [{"name":"web.search"}],
                      {"steps":["plan.review"],"approved":True}, ["web.search","plan.write"]):
            with self.subTest(reply=reply), self.assertRaises(ValueError):
                outline({"question":"复盘"}, lambda *_:json.dumps(reply))

    def test_reject_client_grants_before_inference(self):
        for data in ({"question":"查网页","approved":True},{"question":""},{"question":"x"*361}):
            with self.assertRaises(ValueError):
                outline(data, lambda *_:self.fail("unexpected inference"))
