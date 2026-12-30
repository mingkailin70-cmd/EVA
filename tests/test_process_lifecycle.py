import subprocess
import sys
import unittest
from unittest.mock import patch
from ports.environment.process_lifecycle import ProcessObservation, _WindowsProcess, _EPOCH

@unittest.skipUnless(sys.platform=="win32","Windows process API")
class ProcessObservationTests(unittest.TestCase):
    def own_process(self,code):
        p=subprocess.Popen([sys.executable,"-c",f"import time;time.sleep(.6);raise SystemExit({code})"],
                           creationflags=subprocess.CREATE_NO_WINDOW)
        self.addCleanup(lambda: p.wait(timeout=10))
        return p

    def test_real_exit_normal_and_nonzero(self):
        for code in (0,7):
            p=self.own_process(code)
            started=_WindowsProcess().created(int(p._handle))
            with ProcessObservation("host","session","task",lambda *_:True,watch_id="synthetic",source_revision="revision1",pid=p.pid,started=started) as obs:
                self.assertEqual(obs.observe()["status"],"running")
                p.wait(timeout=5)
                result=obs.observe()
                self.assertEqual(result["status"],"completed" if code==0 else "failed")
                self.assertEqual(result["exit_code"],code)
                self.assertEqual(result["watch_id"],"synthetic")
                self.assertEqual(result["source_revision"],"revision1")
                self.assertIn("+00:00",result["observed_at"])
                self.assertNotIn("pid",result)
            self.assertIsNone(obs.handle)
            with self.assertRaises(PermissionError):obs.observe()

    def test_identity_mismatch(self):
        p=self.own_process(0)
        started=_WindowsProcess().created(int(p._handle))
        with ProcessObservation("h","s","t",lambda *_:True,watch_id="synthetic",source_revision="revision1",pid=p.pid,started=started+1) as obs:
            self.assertEqual(obs.observe()["status"],"source_changed")
            self.assertIsNone(obs.handle)

    def test_bad_watch_identifier(self):
        with self.assertRaises(ValueError):
            ProcessObservation("h","s","t",lambda *_:True,watch_id="private path",source_revision="r",pid=1,started=_EPOCH+1)

    def test_unavailable_not_exit(self):
        with ProcessObservation("h","s","t",lambda *_:True,watch_id="synthetic",source_revision="revision1",pid=1,started=_EPOCH+1) as obs:
            with patch.object(obs.backend,"open",side_effect=OSError("synthetic access denied")):
                self.assertEqual(obs.observe()["status"],"unavailable")
            self.assertIsNone(obs.handle)

    def test_revocation_discards_inflight_result(self):
        p=self.own_process(0)
        started=_WindowsProcess().created(int(p._handle))
        live=[True]
        with ProcessObservation("h","s","t",lambda *_:live[0],watch_id="synthetic",source_revision="revision1",pid=p.pid,started=started) as obs:
            def revoke(_):
                live[0]=False
                return {"status":"running"}
            with patch.object(obs.backend,"observe",side_effect=revoke):
                with self.assertRaises(PermissionError):obs.observe()
            self.assertIsNone(obs.handle)

if __name__=="__main__": unittest.main()