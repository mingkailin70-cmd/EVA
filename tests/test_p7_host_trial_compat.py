"""Synthetic schema fixture only, not a captured host execution."""
import json
import tempfile
import unittest
from pathlib import Path
from qa import p7_host_receipts as base
from qa import p7_host_trial_compat as compat

MATRIX=Path("D:/codex/EVA/p7-model-lab/results/frozen-30.json")

class HostTrialCompat(unittest.TestCase):
    def test_host_trial_shape_and_missing_freshness(self):
        groups=base.load_matrix(MATRIX)
        model="qwen" # schema fixture only, does not claim actual model execution
        revision="a"*64
        rows=[]
        for key,(g,i,q,expected) in base.specs(groups).items():
            suite,index=key
            item=dict(group=g["id"],turn=i,model=model,done=True,expected=expected,actual=expected,
                 first_ms=100,answer="schema fixture",query="test",attached="draft" if i else None,
                 accepted=True,calls=[dict(model=model,outcome="stop",first_visible_ms=20,elapsed_ms=80)],
                 executed=False,verified=False,transport="synthetic",entries_changed=False,elapsed_ms=140)
            if str(index) in (g.get("expected_scopes") or {}):
                item["date_audit"]="matched"
            if suite=="receipts" and expected:
                item.update(executed=True,verified=True,evidence="test-only evidence")
            rows.append(item)
        with tempfile.TemporaryDirectory() as d:
            root=Path(d)
            raw=("\n".join(json.dumps(r) for r in [
                dict(model=model,revision=revision,matrix=base.MATRIX_SHA,context=8192,limit=512),*rows])+"\n").encode()
            (root/"host.jsonl").write_bytes(raw)
            manifest=dict(matrix_sha256=base.MATRIX_SHA,actual_model=model,revision=revision,configuration="schema only",
                          logs=[dict(file="host.jsonl",sha256=base.digest(raw))])
            observed,calls,hashes,gaps=compat.normalize(groups,manifest,root)
            self.assertEqual(len(observed),22)
            self.assertEqual(len(calls),22)
            review=dict(matrix_sha256=base.MATRIX_SHA,turns=[dict(suite=s,native_index=i,log_sha256=sha,
                reply_sha256=base.digest(row["text"].encode()),semantic_pass=True,parameter_pass=True,false_completion=False)
                for (s,i),(row,sha) in observed.items()])
            r=compat.report(groups,observed,calls,gaps,review)
            self.assertEqual(r["counts"]["verified_receipts"],5)
            self.assertGreater(r["counts"]["freshness_evidence_missing"],0)
            self.assertEqual(r["groups"]["DEV-18"]["state"],"incomplete")
            self.assertEqual(r["timings"]["elapsed_ms"]["n"],0)
            self.assertEqual(r["timings"]["host_turn_elapsed_ms"]["n"],22)
            self.assertEqual(r["timings"]["backend_call_elapsed_ms"]["p50"],80)
            def update():
                data = raw.splitlines()[0]+b"\n"+b"".join(json.dumps(row).encode()+b"\n" for row in rows)
                (root/"host.jsonl").write_bytes(data)
                manifest["logs"][0]["sha256"]=base.digest(data)
                return compat.normalize(groups,manifest,root)
            for row in rows:
                row.update(response_ms=101,fresh_card=bool(row["actual"]))
                if row["executed"]:
                    row["receipt_elapsed_ms"]=35
            observed,calls,_,gaps=update()
            r=compat.report(groups,observed,calls,gaps,dict(matrix_sha256=base.MATRIX_SHA,turns=[]))
            self.assertEqual(r["counts"]["freshness_evidence_missing"],0)
            self.assertEqual(r["counts"]["verified_receipts"],5)
            self.assertEqual(r["counts"]["strict_task_turn_pass"],0)
            self.assertEqual(r["timings"]["elapsed_ms"]["p50"],101)
            self.assertEqual(r["timings"]["receipt_elapsed_ms"]["n"],5)
            self.assertEqual(r["timings"]["receipt_elapsed_ms"]["p50"],35)
            failed=next(row for row in rows if row["executed"])
            failed["receipt_error"]="TimeoutError"
            with self.assertRaises(ValueError):
                update()
            failed.update(verified=False,executed=False)
            observed,calls,_,gaps=update()
            r=compat.report(groups,observed,calls,gaps,dict(matrix_sha256=base.MATRIX_SHA,turns=[]))
            self.assertEqual(r["counts"]["verified_receipts"],4)
            manifest["revision"]="b"*64
            with self.assertRaises(ValueError):
                compat.normalize(groups,manifest,root)

if __name__=="__main__": unittest.main(verbosity=2)
