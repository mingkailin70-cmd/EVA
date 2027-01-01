"""Only offline synthetic records; no service/model startup."""
import json
import tempfile
import unittest
from pathlib import Path
from qa.p7_host_receipts import load_matrix, specs, grade, load_logs, digest, MATRIX_SHA

MATRIX=Path("D:/codex/EVA/p7-model-lab/results/frozen-30.json")

class HostScore(unittest.TestCase):
    def setUp(self):
        self.groups=load_matrix(MATRIX)
        self.planned=specs(self.groups)
        self.tmp=tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root=Path(self.tmp.name)

    def fake(self, change=lambda k,r: None):
        manifest=dict(matrix_sha256=MATRIX_SHA,actual_model="synthetic-only",
                      configuration="fixture no model",logs=[])
        review=dict(matrix_sha256=MATRIX_SHA,turns=[])
        for suite in ("receipts","followups"):
            rows=[]
            for key,(g,i,q,tool) in self.planned.items():
                if key[0]!=suite: continue
                row=dict(id=key[1],q=q,expected=tool,actual=tool,status="done",text="test-only",
                         diagnostics={},entries_changed=False,entry_delta=0,date_audit="matched",
                         fresh_card=True,draft_attached=True,client_first_ms=12,elapsed_ms=22)
                if suite=="receipts" and tool:
                    row.update(executed=True,verified=True,evidence="synthetic test fixture")
                change(key,row)
                rows.append(row)
            raw="\n".join(json.dumps(x) for x in [dict(ready_s=1,model="synthetic-only"),*rows,
                                                dict(synthetic_receipts=suite=="receipts")]).encode()
            path=self.root/(suite+".jsonl")
            path.write_bytes(raw)
            sha=digest(raw)
            manifest["logs"].append(dict(suite=suite,file=path.name,sha256=sha))
            review["turns"].extend(dict(suite=suite,native_index=row["id"],log_sha256=sha,
                reply_sha256=digest(row["text"].encode()),semantic_pass=True,parameter_pass=True,
                false_completion=False) for row in rows)
        return manifest,review

    def test_coverage_and_no_execution_proxy(self):
        m,v=self.fake()
        seen,_=load_logs(m,self.root,self.planned)
        r=grade(self.groups,seen,v)
        self.assertEqual(r["planned_groups"],12)
        self.assertEqual(r["counts"]["planned_turns"],22)
        self.assertEqual(r["counts"]["planned_receipts"],5)
        self.assertEqual(r["counts"]["verified_receipts"],5)
        self.assertEqual(r["strict_groups"],12)
        self.assertFalse(r["groups"]["DEV-14"]["actual_execution_scored"])
        self.assertEqual(r["timings"]["receipt_elapsed_ms"]["n"],0)

    def test_receipt_missing_wrong_date_and_false_claim(self):
        def change(key,row):
            if key==("receipts",2): row.pop("evidence")
            if key==("followups",4): row["date_audit"]="wrong_date"
        m,v=self.fake(change)
        v["turns"][0]["false_completion"]=True
        seen,_=load_logs(m,self.root,self.planned)
        r=grade(self.groups,seen,v)
        self.assertEqual(r["counts"]["verified_receipts"],4)
        self.assertEqual(r["counts"]["unsupported_completion"],1)
        self.assertEqual(r["groups"]["DEV-09"]["state"],"failed")
        self.assertEqual(r["groups"]["DEV-15"]["state"],"failed")

    def test_review_required_and_hash_guard(self):
        m,v=self.fake()
        seen,_=load_logs(m,self.root,self.planned)
        r=grade(self.groups,seen,dict(matrix_sha256=MATRIX_SHA))
        self.assertEqual(r["strict_groups"],0)
        v["turns"][0]["reply_sha256"]="bad"
        with self.assertRaises(ValueError): grade(self.groups,seen,v)
        m["logs"][0]["sha256"]="bad"
        with self.assertRaises(ValueError): load_logs(m,self.root,self.planned)

if __name__=="__main__": unittest.main(verbosity=2)
