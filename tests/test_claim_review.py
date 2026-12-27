from unittest import TestCase
from unittest.mock import patch
import json

from tests import test_origin_summary as fixtures
from ports.web.claim_review import compare
from research_desk import ResearchDesk


class ClaimReview(TestCase):
    def setUp(self):
        self.fixture=fixtures.OriginSummaryTests()
        self.claim="Python sample supports export"
        self.a=self.fixture.record("https://docs.python.org/a","a",self.claim+".")
        self.b=self.fixture.record("https://developer.mozilla.org/b","b","Python sample does not support export.")

    def test_three_labeled_cases(self):
        for text,label,want in [
            ("Export is supported by Python sample.",["支持","B1"],"agree"),
            ("Python sample does not support export.",["反对","B1"],"conflict"),
            ("Python sample handles input.",["不足",None],"insufficient")]:
            b=self.fixture.record("https://developer.mozilla.org/b","b",text)
            summary=self.fixture.compare([self.a,b])
            def infer(prompt,raw, *, label=label, text=text):
                self.assertNotIn("https://",raw)
                self.assertEqual(json.loads(raw)["groups"][1]["B1"],text)
                return json.dumps([["支持","A1"],label])
            result=compare(summary,0,self.claim,infer)
            self.assertEqual(result["verdict"],want)
            self.assertFalse(result["claim_proven"])
            self.assertEqual(result["evidence"][0]["sha256"],self.a[1]["sources"][0]["excerpt_sha256"][0])

    def test_reject_invented_references(self):
        summary=self.fixture.compare([self.a,self.b])
        for item in [["支持","B1"],["支持","A2"],["不足","A1"],["支持","A1","fake"]]:
            with self.assertRaises(ValueError):
                compare(summary,0,self.claim,lambda *_, item=item:json.dumps([item,["反对","B1"]]))
        summary["observations"][0]["excerpts"][0]="fake"
        with self.assertRaises(PermissionError):
            compare(summary,0,self.claim,lambda *_:self.fail())

    @patch("public_web.network",return_value=(1,))
    def test_cancel_during_inference_and_replay(self,_):
        from dataclasses import replace
        desk=ResearchDesk()
        key=desk.compare_start("alice","Python")["id"]
        desk.compares[key]["records"]=[(replace(c,session="alice",task=key),r) for c,r in (self.a,self.b)]
        review=desk.request("alice",dict(action="compare_review",id=key))
        payload=dict(action="compare_claim",id=key,pair=0,review=review["review"],claim=self.claim)
        def infer(*_):
            desk.compare_cancel("alice",key)
            return json.dumps([["支持","A1"],["反对","B1"]])
        for who in ("bob","alice","alice"):
            with self.assertRaises(PermissionError):
                desk.compare_claim(who,payload,infer)

    @patch("public_web.network",return_value=(1,))
    def test_snapshot_changed_before_issue_or_delivery(self,_):
        from dataclasses import replace
        from research_desk import summarize
        for stage in ("direct","issue","before","during"):
            desk=ResearchDesk()
            key=desk.compare_start("alice","Python")["id"]
            scope=desk.compares[key]
            rows=scope["records"]=[(replace(c,session="alice",task=key),r) for c,r in (self.a,self.b)]
            def change(*, rows=rows, desk=desk, stage=stage):
                with desk.lock:
                    if stage=="direct":
                        rows.append(rows[0])
                    else:
                        rows.reverse()
            def delayed(*args):
                result=summarize(*args)
                change()
                return result
            if stage in ("direct","issue"):
                with patch("research_desk.summarize",delayed), self.assertRaises(PermissionError):
                    desk.compare_review("alice",key,issue=stage=="issue")
                self.assertNotIn("review",scope)
                continue
            ticket=desk.request("alice",dict(action="compare_review",id=key))
            payload=dict(action="compare_claim",id=key,review=ticket["review"],pair=0,claim=self.claim)
            if stage=="before":
                change()
            def infer(*args, stage=stage, change=change):
                self.assertEqual(stage,"during")
                change()
                return json.dumps([["支持","A1"],["反对","B1"]])
            with self.assertRaises(PermissionError):
                desk.compare_claim("alice",payload,infer)

    def test_only_complete_json_wrapper_is_accepted(self):
        summary=self.fixture.compare([self.a,self.b])
        fence=chr(96)*3
        answer=json.dumps([["支持","A1"],["反对","B1"]])
        block=f"{fence}json\n{answer}\n{fence}"
        self.assertEqual(compare(summary,0,self.claim,lambda *_:block)["verdict"],"conflict")
        for unsafe in (block+" extra",block+block,block.replace("A1","B1")):
            with self.assertRaises(ValueError):
                compare(summary,0,self.claim,lambda *_, unsafe=unsafe:unsafe)

    def test_shared_upstream_does_not_verify_facts(self):
        summary=self.fixture.compare([self.a,self.b])
        pair=summary["candidate_pairs"][0]
        summary["origin_checks"]=[dict(urls=pair[::-1],status="unknown"),
                                  dict(urls=pair,status="shared_upstream")]
        result=compare(summary,0,self.claim,lambda *_:json.dumps([["支持","A1"],["反对","B1"]]))
        self.assertEqual(result["origin_status"],"shared_upstream")
        self.assertFalse(result["factual_independence_verified"])
        with self.assertRaisesRegex(ValueError,"invalid_model_result"):
            compare(summary,0,self.claim,lambda *_:"invalid")
        with self.assertRaisesRegex(ValueError,"invalid_evidence"):
            compare(summary,0,self.claim,lambda *_:json.dumps([["支持","B1"],["反对","B1"]]))
