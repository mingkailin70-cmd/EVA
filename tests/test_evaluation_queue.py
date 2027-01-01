"""Synthetic queue faults only. Never invoke a worker or read a live ledger."""
import hashlib
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from qa import evaluation_queue as q
from qa.p7_dialog import scope


class Queue(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name).resolve()
        self.groups = [dict(id=key, runner="qa.blind_chat", turns=["a", "b"]) for key in ("A","B")]
        self.anchor = dict(model="qwen", configuration="a"*64, windows=[dict(attempts=1)])
        self.path = self.root / ("qwen-512-"+"a"*64+".jsonl")
        self.window = "pilot-"+"1"*16
        (self.root/self.window).mkdir()
        self.rows = [self.row(0,0)]
        self.save()
        self.anchor["sha256"] = hashlib.sha256(self.path.read_bytes()).hexdigest()

    def row(self, i, turn, timeout=False):
        g = self.groups[i]
        m = dict(transport="polystrata_gen",effort="off",temperature=None,stream_complete=True,
                 usable=True,finish_reason="stop",empty=False)
        return dict(id=g["id"],turn=turn,model="qwen",matrix=q.p7.DIGEST,tokens=512,
                    window=self.window,reply="" if timeout else "private", **scope(g),
                    metrics=dict(usable=False,timeout=True) if timeout else m)

    def save(self):
        self.path.write_bytes(b"".join(json.dumps(r).encode()+b"\n" for r in self.rows))
        peak = dict(max=1)
        device = dict(utilization_percent=peak,used_mib=peak,power_w=peak)
        meta = dict(model="qwen",setup_seconds=1,decode=dict(attempted=len(self.rows),ledger=self.path.name),
                    resources=dict(ram_used_mib=peak,cpu_percent=peak,devices={"0":device}))
        (self.root/self.window/"summary.json").write_text(json.dumps(meta))

    def read(self):
        return q._configuration(self.path,self.groups,self.anchor,active=True)

    def test_resume_exact_turn_and_timeout_is_terminal_for_group(self):
        self.assertEqual(self.read()["cursor"],dict(group="A", turn=1))
        self.rows.append(self.row(0,1,True))
        self.save()
        r = self.read()
        self.assertEqual(r["cursor"],dict(group="B",turn=0))
        self.assertEqual(r["failed"]["timeout"],1)
        self.assertNotIn("private",repr(r))
        self.rows.append(self.row(1,0,True))
        self.save()
        self.assertEqual(self.read()["skipped_after_failure"],1)
        self.assertIsNone(self.read()["cursor"])

    def test_corruption_duplicate_and_missing_summary_block(self):
        self.rows[0]["reply"] = "changed"
        self.save()
        with self.assertRaises(RuntimeError): self.read()
        self.rows = [self.row(0,0),self.row(0,0)]
        self.save()
        with self.assertRaises(ValueError): self.read()
        self.rows[-1] = self.row(0,1)
        self.save()
        self.path.write_bytes(self.path.read_bytes()[:-1])
        with self.assertRaises(ValueError): self.read()
        self.save()
        (self.root/self.window/"summary.json").unlink()
        with self.assertRaises(FileNotFoundError): self.read()

    def test_configuration_and_transport_drift(self):
        self.rows.append(self.row(0,1))
        self.rows[-1]["metrics"]["effort"]="high"
        self.save()
        with self.assertRaises(RuntimeError): self.read()
        with patch.object(q.p7, "matrix_path", return_value=self.path):
            with self.assertRaisesRegex(RuntimeError,"inventory"): q._inventory()

    def test_duplicate_inspection_and_lock(self):
        with patch.object(q.host,"TREE",self.root), patch.object(q,"_inventory",return_value=[
                self.read(),dict(state="historical")]) as inventory, patch.object(q,"_development",
                return_value=dict(remaining=15)), patch.object(q.host,"execute") as execute:
            with q.host.exclusive(self.root/"state/qa-model-window.lock"):
                with self.assertRaises(RuntimeError): q.inspect_queue()
            inventory.assert_not_called()
            result=q.inspect_queue()
            self.assertEqual(result,q.inspect_queue())
            self.assertEqual([job["stage"] for job in result["order"]],["P7","P0/P1"])
            execute.assert_not_called()

    def test_development_inspection_only_and_bad_totals(self):
        def inspect(rev, *, inspect_only):
            self.assertTrue(inspect_only)
            print(json.dumps(dict(revision=rev,finished=False,
                                  batch=dict(selected=31,done=16,failed=0,remaining=16))))
        with patch.object(q.host,"development",side_effect=inspect):
            with self.assertRaises(RuntimeError): q._development()

    def test_archived_runner_does_not_authorize_partial_or_different_capture(self):
        report = dict(sha256=q.FINAL_QWEN, attempts=43, state="exhausted", pending_turns=0,
                      pending_groups=0, cursor=None,
                      configuration="b08af44e5c9dd11f9c46c6088a479b03a2b3f26da52e98af755443f9bac60818")
        q._verify_completed(report)
        for change in (dict(sha256="0"*64), dict(attempts=42), dict(state="pending"),
                       dict(pending_turns=1), dict(pending_groups=1), dict(cursor={"group":"A"}),
                       dict(configuration="0"*64)):
            with self.subTest(change=change), self.assertRaises(RuntimeError):
                q._verify_completed(dict(report, **change))
        with patch.object(q, "_capture_source", return_value=b"changed"), self.assertRaises(RuntimeError):
            q._verify_completed(report)
