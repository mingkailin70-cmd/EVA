import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch
from qa import local_regression as reg


class Regression(unittest.TestCase):
    def test_selection(self):
        self.assertEqual(reg.select(["chat_capabilities.py"]), ["receipts", "workspace", "scope"])
        self.assertEqual(reg.select(["date_scope.py"]), ["workspace", "scope"])
        self.assertEqual(reg.select(["web/agent.js"]), ["workspace"])
        self.assertEqual(reg.select(["evidence_version_review.py"]), ["artifact"])
        self.assertEqual(reg.select(["project_report.py"]), ["weekly", "edge", "comparison"])
        self.assertEqual(reg.select(["web/mobile-task-card.mjs"]), ["node"])
        self.assertEqual(reg.select(["unexpected", "project_report.py"]), list(reg.SUITES))

    def test_offline_scope(self):
        self.assertEqual(reg.select(["local_projects.py"]), ["weekly", "comparison", "source"])
        self.assertEqual(reg.select(["agent_loop.py"]), ["receipts", "planner"])
        self.assertEqual(reg.select(["life.py"]), ["reminders", "memory", "brief"])
        self.assertEqual(reg.select(["index_jobs.py"]), ["inbox"])
        self.assertEqual(reg.select(["session_memory.py"]), ["memory"])
        self.assertEqual(reg.select(["qa/model_window.py"]), ["scheduler"])
        self.assertEqual(len(reg.test_files("comparison")), 3)
        for key in reg.SUITES:
            self.assertTrue(reg.test_files(key))
            for name in reg.SUITES[key]:
                self.assertTrue((reg.ROOT / name).is_file(), name)

    def test_dependency_sample_and_unknown_invalidate(self):
        with tempfile.TemporaryDirectory() as path:
            root = Path(path)
            dep = root/"dependency"
            dep.write_bytes(b"one")
            key = reg.fingerprint({"sample": 1}, ["dependency"], root)
            previous = dict(key=key, passed=True)
            current = dict(key=key, unknown_changes=False)
            self.assertTrue(reg.comparable(previous, current))
            self.assertFalse(reg.comparable(previous, dict(current, unknown_changes=True)))
            self.assertFalse(reg.comparable(dict(previous, passed=False), current))
            self.assertNotEqual(key, reg.fingerprint({"sample": 2}, ["dependency"], root))
            dep.write_bytes(b"two")
            self.assertFalse(reg.comparable(previous, dict(current,
                key=reg.fingerprint({"sample": 1}, ["dependency"], root))))

    def test_failures_and_redaction(self):
        for code, expected in [
            ("print('private-marker'); raise RuntimeError('private-marker')", "failed"),
            ("import time; time.sleep(10)", "timeout"),
            ("import eva_nonexistent_package_for_regression_test", "missing_dependency"),
            ("print('Ran 1 test in 0.01s'); print('OK (skipped=1)')", "skipped"),
            ("print('Ran 0 tests in 0.01s')", "failed")]:
            with self.subTest(expected=expected):
                result = reg.execute([sys.executable, "-B", "-c", code], 1)
                self.assertEqual(result["status"], expected)
                self.assertNotIn("private-marker", json.dumps(result))

    def test_failure_candidates_only_contain_known_source_locations(self):
        output = b"FAIL: test_reordered_duplicates_missing_and_exact (secret)\nERROR: test_user_data (private)"
        name = "tests/test_project_keyed_compare.py"
        self.assertEqual(reg.failure_locations(output, []), [])
        locations = reg.failure_locations(output, [name])
        self.assertEqual(len(locations), 1)
        self.assertRegex(locations[0], r"^tests/test_project_keyed_compare\.py:\d+$")

    def test_incomplete_success_summaries_are_not_evidence(self):
        for output, node in [
            ("Ran 1 test in 0.01s", False),
            ("Ran 1 test in 0.01s\nOK (expected failures=1)", False),
            ("# tests 2\n# pass 1\n# fail 0\n# cancelled 0\n# skipped 0\n# todo 1", True),
            ("# tests 2\n# pass 2", True),
        ]:
            result = reg.execute([sys.executable, "-B", "-c", f"print({output!r})"], 3, node)
            self.assertEqual(result["status"], "failed")

    def test_failure_blocks_even_with_matching_evidence(self):
        with tempfile.TemporaryDirectory() as tmp:
            latest = Path(tmp)/"latest.json"
            latest.write_text('{"key":"a","passed":true}')
            with patch.object(reg, "OUT", Path(tmp)), patch.object(sys, "argv", ["check"]), \
                 patch.object(reg, "snapshot", side_effect=lambda: dict(
                     key="a", suites=["receipts"], unknown_changes=False)), \
                 patch.object(reg, "execute", return_value={"status":"failed"}) as execute, \
                 patch("builtins.print"):
                self.assertEqual(reg.main(), 1)
                execute.assert_called_once()
            report = json.loads(latest.read_text())
            self.assertTrue(report["prior_comparable"])
            self.assertFalse(report["passed"])
