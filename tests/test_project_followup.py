import json
import unittest
from unittest.mock import Mock
from project_followup import bind, answer


class Followup(unittest.TestCase):
    def setUp(self):
        self.bound=bind(dict(question="解释",refs=["ref"]))
        self.review=dict(items=[dict(file="secret.txt",ref="ref",quote="原文"*400)])
        self.guard=Mock()

    def test_only_numbered_excerpt_reaches_inference(self):
        infer=Mock(return_value='{"answer":"答复","sources":[1]}')
        result=answer(self.bound,self.review,infer,self.guard)
        self.assertEqual(json.loads(infer.call_args.args[1]),
                         dict(question="解释",passages=[dict(number=1,quote="原文"*300)]))
        self.assertEqual(result["sources"][0]["file"],"secret.txt")
        self.assertEqual(self.guard.call_count,2)

    def test_expired_or_replaced(self):
        infer=Mock(return_value='{"answer":"答复","sources":[1]}')
        for review in (dict(self.review,conflicts=["x"]),dict(items=[dict(ref="changed")])):
            with self.assertRaises(PermissionError):
                answer(self.bound,review,infer,self.guard)
        infer.assert_not_called()
        self.guard.side_effect=[None,PermissionError()]
        with self.assertRaises(PermissionError):
            answer(self.bound,self.review,infer,self.guard)

    def test_bad_citations_or_commands(self):
        for raw in ('{"answer":"x","sources":[true]}','{"answer":"x","sources":[2]}',
                    '{"answer":"x","sources":[1],"action":"save"}',
                    '{"answer":"x","sources":[1],"sources":[1]}','@EVA:{"tool":"web.search"}'):
            result=answer(self.bound,self.review,lambda p,q:raw,self.guard)
            self.assertEqual(result["state"],"insufficient")
            self.assertNotIn("x",result["text"])
        for refs in ([],["a","a"],[""]):
            with self.assertRaises(ValueError):
                bind(dict(question="x",refs=refs))
