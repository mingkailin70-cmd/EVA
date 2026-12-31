import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch
from qa import evaluation_dispatch as d


class SingleWindow(unittest.TestCase):
    def test_limits(self):
        for primary,weekly in [(90,0),(0,85),(None,0),(True,0),(0,float("nan"))]:
            with self.assertRaises(RuntimeError):
                d.verify_limits(dict(limit_id="codex",primary=dict(window_minutes=300,used_percent=primary),
                                     secondary=dict(window_minutes=10080,used_percent=weekly)))

    def test_reserve_permission_is_tied_to_one_live_week(self):
        import time
        reset = int(time.time()) + 3600
        limits = dict(limit_id="codex", primary=dict(window_minutes=300, used_percent=99),
                      secondary=dict(window_minutes=10080, used_percent=99, resets_at=reset))
        flag = "EVA_QA_USE_RESERVE_UNTIL"
        with patch.dict(d.os.environ, {flag: str(reset)}):
            d.verify_limits(limits)
            for key in ("primary", "secondary"):
                for bad in (100, True, -1, None, float("nan")):
                    with patch.dict(limits[key], used_percent=bad), self.assertRaises(RuntimeError):
                        d.verify_limits(limits)
            limits["secondary"]["resets_at"] += 1
            with self.assertRaises(RuntimeError):
                d.verify_limits(limits)
        with patch.dict(d.os.environ, {flag: "1"}), self.assertRaises(RuntimeError):
            limits["secondary"]["resets_at"] = 1
            d.verify_limits(limits)

    def setUp(self):
        tmp=TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.enterContext(patch.object(d.host,"TREE",Path(tmp.name)))
        self.enterContext(patch.object(d,"quota"))
        self.idle=self.enterContext(patch.object(d.p7,"hardware_idle"))
        self.enterContext(patch.object(d.host,"preflight"))
        self.check=self.enterContext(patch.object(d.host,"powershell",return_value="test"))
        self.enterContext(patch.object(d.host,"health",return_value=dict(generation=dict(phase="idle",waiting=0),semantic="idle")))
        self.launch=self.enterContext(patch.object(d.p7,"launch"))
        self.snapshot=dict(order=[dict(stage="P7",model="qwen")])
        self.inspect=self.enterContext(patch.object(d,"inspect_queue",return_value=self.snapshot))
        self.key=d.ticket(self.snapshot)

    def test_active_desktop_and_stale_ticket_do_not_consume(self):
        with self.assertRaises(RuntimeError):d.run_once("obsolete")
        self.idle.side_effect=RuntimeError("active")
        with self.assertRaises(RuntimeError):d.run_once(self.key)
        self.launch.assert_not_called()
        self.idle.side_effect=None
        self.inspect.side_effect=[self.snapshot,dict(order=[])]
        self.assertEqual(d.run_once(self.key),[])
        self.launch.assert_called_once_with("screen-qwen")

    def test_timeout_verifies_and_prevents_replay(self):
        self.launch.side_effect=TimeoutError
        with self.assertRaises(TimeoutError):d.run_once(self.key)
        self.check.assert_called_once_with(d.host.CHECK)
        with self.assertRaises(FileExistsError):d.run_once(self.key)
        self.launch.assert_called_once()
