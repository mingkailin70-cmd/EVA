from pathlib import Path
import tempfile
import json
import unittest
from qa.p7_host_trial import DIGEST, pending


class HostResume(unittest.TestCase):
    def test_diagnostics_drop_payload_and_unknown_values(self):
        from qa.p7_host_trial import proposal_diagnostics
        safe = dict(failure="mixed_output", mixed_kind="leading_text")
        self.assertEqual(proposal_diagnostics(dict(safe, query="private", initial=["text"])), safe)
        self.assertEqual(proposal_diagnostics({"failure": "private"}), {})
        self.assertEqual(proposal_diagnostics(None), {})

    def test_pair_independence_and_partial_group(self):
        with tempfile.TemporaryDirectory() as root:
            folder = Path(root)
            output = folder/"pilot-test"
            output.mkdir()
            path = output/"host.jsonl"
            matrix = {"one":(False,[1,2]),"two":(True,[3])}
            model = "neutrino-2"
            header = dict(model=model,revision="A",matrix=DIGEST)
            def write(*turns):
                rows = [header]+[dict(group="one",turn=t,model=model) for t in turns]
                path.write_text("".join(json.dumps(r)+"\n" for r in rows),encoding="utf8")
            write(0)
            with self.assertRaises(RuntimeError):
                pending(folder,model,"A",matrix)
            write(0,1)
            self.assertEqual(pending(folder,model,"A",matrix),["two"])
            self.assertEqual(pending(folder,"qwen","A",matrix),list(matrix))
            self.assertEqual(pending(folder,model,"B",matrix),list(matrix))
            write(0,0)
            with self.assertRaises(RuntimeError):
                pending(folder,model,"A",matrix)

    def test_only_non_runtime_updates_reuse_capture(self):
        from qa.p7_host_trial import runtime_digest
        runtime=[b"blob A\tserver.py",b"blob B\tqa/p7_host_adapter.py"]
        notes=[b"blob C\ttests/test_alpha.py",b"blob D\tEVA-PROGRESS.md",b"blob E\tqa/evidence/report.json"]
        self.assertEqual(runtime_digest(runtime),runtime_digest(runtime+notes))
        self.assertNotEqual(runtime_digest(runtime),runtime_digest(runtime[:-1]))
        self.assertNotEqual(runtime_digest(runtime),runtime_digest([b"blob Z\tserver.py",runtime[1]]))

    def test_pair_requires_both_arms_and_summary(self):
        from qa.p7_host_coverage import paired, MATRIX, load_matrix
        groups=load_matrix(MATRIX)
        group=next(g for g in groups if len(g["turns"])==1)
        rev="a"*64
        with tempfile.TemporaryDirectory() as d:
            root=Path(d)
            for model in ("qwen","neutrino-2"):
                folder=root/("pilot-"+model)
                folder.mkdir()
                meta=dict(model=model,revision=rev,matrix=DIGEST,context=8192,limit=512)
                row=dict(group=group["id"],turn=0,model=model,done=True,actual=None,
                         expected=group["expected"][0],transport="synthetic",entries_changed=False,
                         executed=False,verified=False,answer="probe",calls=[],attached=None)
                log=folder/"host.jsonl"
                log.write_text(json.dumps(meta)+"\n"+json.dumps(row)+"\n",encoding="utf8")
                with self.assertRaises(ValueError):
                    paired(root,rev,groups)
                summary=dict(model=model,setup_seconds=3,resources=dict(samples=1,ram_used_mib=dict(max=10),devices={}))
                (folder/"summary.json").write_text(json.dumps(summary),encoding="utf8")
                result=paired(root,rev,groups)
                self.assertEqual(result["paired_groups"],[] if model=="qwen" else [group["id"]])
                self.assertFalse(result["complete_capture"])
            self.assertEqual(paired(root,"b"*64,groups)["paired_groups"],[])
