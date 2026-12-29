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
                outline({"question":"复盘"}, lambda *_, reply=reply:json.dumps(reply))

    def test_reject_client_grants_before_inference(self):
        for data in ({"question":"查网页","approved":True},{"question":""},{"question":"x"*361}):
            with self.assertRaises(ValueError):
                outline(data, lambda *_:self.fail("unexpected inference"))

    def test_remaining_only(self):
        def infer(prompt, raw):
            self.assertEqual(json.loads(raw), dict(available=list(TOOLS[1:]), completed=["web.search empty 0"]))
            return json.dumps(TOOLS[:0:-1])
        data = dict(order=list(TOOLS), results=[dict(state="empty", count=0)])
        self.assertEqual(outline(data, infer)["steps"], list(TOOLS[:0:-1]))
        for reply in [TOOLS, TOOLS[1:2], [], [TOOLS[0],TOOLS[2]], [TOOLS[1]]*2]:
            with self.assertRaises(ValueError):
                outline(data, lambda *_, reply=reply:json.dumps(reply))

    def test_partial_is_project_only_and_never_retried(self):
        data=dict(order=[TOOLS[1],TOOLS[0],TOOLS[2]],results=[dict(state="partial",count=2)])
        def infer(prompt,raw):
            self.assertEqual(json.loads(raw)["completed"],["project.search_passages partial 2"])
            return json.dumps([TOOLS[2],TOOLS[0]])
        self.assertEqual(outline(data,infer)["steps"],[TOOLS[2],TOOLS[0]])
        with self.assertRaises(ValueError):
            outline(dict(data,order=list(TOOLS)),lambda *_:self.fail())

    def test_reject_result_payloads(self):
        for row in [dict(state="ok",count=3,text="private"),dict(state="failed",count=1),
                    dict(state="ok",count=True),dict(state="ok",count=100),dict(state="path",count=0)]:
            with self.assertRaises(ValueError):
                outline(dict(order=list(TOOLS),results=[row]), lambda *_:self.fail())

    def test_single_json_fence(self):
        data = dict(order=list(TOOLS), results=[dict(state="empty", count=0)])
        answer = '```json\n["plan.review", "project.search_passages"]\n```'
        self.assertEqual(outline(data, lambda *_:answer)["steps"], list(TOOLS[:0:-1]))
        for bad in (answer+" run", answer+answer, answer.replace("plan.review","web.search")):
            with self.assertRaises(ValueError):
                outline(data, lambda *_, bad=bad:bad)
