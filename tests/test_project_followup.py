import json
import unittest
from unittest.mock import Mock
from project_followup import bind, answer


class Followup(unittest.TestCase):
    def setUp(self):
        self.bound=bind(dict(question="解释",refs=["ref"]))
        self.review=dict(items=[dict(file="secret.txt",ref="ref",quote="原文"*400)])
        self.guard=Mock()

    def test_internal_diagnostics_do_not_copy_model_data(self):
        import project_followup as follow
        binding=follow.bind(dict(question="查询金额",refs=["a"]))
        review=dict(items=[dict(ref="a",file="a.txt",quote="金额为12元")])
        for raw,expected in [('private','json'),('{}','fields'),
                             ('{"answer":"private","sources":[2]}','answer_or_citations'),
                             ('{"answer":"99元","sources":[1]}','unsupported_literal')]:
            stats={}
            result=follow.answer(binding,review,lambda *_:raw,lambda:None,diagnostics=stats)
            self.assertEqual(result["state"],"invalid")
            self.assertEqual(stats,{"failure":expected})
            self.assertNotIn("private",str(result))

    def test_only_numbered_excerpt_reaches_inference(self):
        infer=Mock(return_value='{"answer":"答复","sources":[1]}')
        result=answer(self.bound,self.review,infer,self.guard)
        self.assertEqual(json.loads(infer.call_args.args[1]),
                         dict(question="解释",passages=[dict(number=1,quote="原文"*300)]))
        self.assertEqual(result["sources"][0]["file"],"secret.txt")
        self.assertEqual(self.guard.call_count,2)

    def test_identifiers_must_match_visible_cited_evidence(self):
        def check(text, numbers, quotes):
            items=[dict(file="a.txt",ref=str(i),quote=q) for i,q in enumerate(quotes)]
            binding=bind(dict(question="请核对记录",refs=[r["ref"] for r in items]))
            raw=json.dumps(dict(answer=text,sources=numbers))
            return answer(binding,dict(items=items),lambda p,q:raw,self.guard)
        quotes=["样本编号 AX-098B。","记录编号 qa_27.5。"]
        for text,numbers in (("编号AX-098B",[2]),("AX-098",[1]),("ax-098B",[1]),
                             ("qa_27.5 和 AX-098B",[1]),("AX-098B/qa_27.5",[1,2])):
            result=check(text,numbers,quotes)
            self.assertEqual(result["state"],"invalid")
            self.assertFalse(result["sources"])
            self.assertNotIn(text,result["text"])
        self.assertEqual(check("AX-098B、qa_27.5",[1,2],quotes)["state"],"cited")
        for suffix in ("C","-7",""):
            result=check("Q4",[1],["行"*598+"Q4"+suffix])
            self.assertEqual(result["state"],"invalid" if suffix else "cited")
        self.assertEqual(check("Q4",[1],["行"*600+"Q4"])["state"],"invalid")

    def test_numbers_must_preserve_sign_unit_and_source(self):
        def check(source, text, expected):
            review=dict(items=[dict(file="sample",ref="ref",quote=source)])
            raw=json.dumps(dict(answer=text,sources=[1]))
            result=answer(self.bound,review,lambda p,q:raw,self.guard)
            self.assertEqual(result["state"],expected,(source,text))
            if expected=="invalid":
                self.assertFalse(result["sources"])
        for source,text in (("编号 0093","93"),("温度−3℃","3℃"),("静置15分钟","15秒"),
                            ("负8.2%","8.2%"),("时间09:30","30"),("金额1,200元","200元"),
                            ("质量3 kg","3 g"),("编号X-304","304"),("材料"*299+"15分钟","15")):
            check(source,text,"invalid")
        for source,text in (("ID 0093 was selected","0093"),("编号 0093","编号为0093。"),("质量3 kg","3kg"),
                            ("温度−3℃","-3℃"),("时间09:30","09:30"),("金额1,200元","1,200元")):
            check(source,text,"cited")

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
            self.assertEqual(result["state"],"invalid")
            self.assertNotIn("x",result["text"])
        for refs in ([],["a","a"],[""]):
            with self.assertRaises(ValueError):
                bind(dict(question="x",refs=refs))
