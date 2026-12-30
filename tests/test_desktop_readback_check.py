import json, os, subprocess, unittest
from pathlib import Path
from unittest.mock import patch
from ports.desktop import desktop_port as native
from ports.desktop.selected_host import SelectedDesktop, InstallPin, _sha
from ports.desktop.readback_check import ReadbackCheck

class ReadbackTests(unittest.TestCase):
    def setUp(self):
        path = Path(os.environ["SystemRoot"])/"System32"/"notepad.exe"
        self.pin = InstallPin(str(path), _sha(path))
        self.identity = dict(hwnd=123,pid=456,started=789,image=str(path))
        self.binding=("owner","session","task")
        self.active,self.value,self.root,self.on_read=True,"old","root",None
        def bridge(*args,**kwargs):
            q=json.loads(kwargs["input"]); r={"ok":True}
            if q["op"]=="register": r.update(root=self.root,items=[{"id":"target","name":"test","writable":True}])
            elif q["op"]=="read":
                if self.on_read:self.on_read()
                r.update(value=self.value,writes=0)
            else:self.fail("unexpected write")
            return subprocess.CompletedProcess(args[0],0,json.dumps(r).encode(),b"")
        for obj,name,value in ((native,"window_identity",lambda hwnd:dict(self.identity)),(native.subprocess,"run",bridge)):
            p=patch.object(obj,name,value);p.start();self.addCleanup(p.stop)
    def current(self,*args):
        return self.active and args==self.binding
    def selection(self,proposed=None):
        s=SelectedDesktop(*self.binding,self.current,123,self.pin)
        self.addCleanup(s.close);s.select("target",proposed,owned_draft=proposed is not None);return s
    def capture(self):
        with self.selection("new").open() as selected:
            selected.port.preview(selected.port.read())
            return ReadbackCheck(selected)
    def test_uncertain_handoff_never_replays_or_claims_success(self):
        from ports.desktop.native_handoff import NativePreviewHandoff
        gate = NativePreviewHandoff(self.binding, self.current)
        gate.browser_confirm(self.binding)
        offer = gate.native_preview(self.binding, self.selection("new"), allow_write=True)
        with patch.object(native.DesktopPort, "confirm", side_effect=TimeoutError) as submit:
            with self.assertRaises(TimeoutError):
                offer.commit()
            self.value = "new"
            result = gate.native_readback(self.binding, self.selection(), local_confirmed=True)
            self.assertEqual(result["match"], "expected")
            self.assertIsNone(gate.status(self.binding)["writes"])
            with self.assertRaises(PermissionError):
                gate.native_readback(self.binding, self.selection(), local_confirmed=True)
            submit.assert_called_once()

    def test_values_and_one_shot(self):
        for value,match in (("old","original"),("new","expected"),("later","different")):
            self.value="old"; check=self.capture();self.value=value
            self.assertEqual(check.verify(self.selection(),local_confirmed=True),
                dict(state="current_value_verified",match=match,writes=0,originalWriteCount=None))
            with self.assertRaises(PermissionError):check.verify(self.selection(),local_confirmed=True)
    def test_target_change_and_confirmation(self):
        check=self.capture();self.root="other"
        with self.assertRaises(PermissionError):check.verify(self.selection(),local_confirmed=True)
        self.root="root"
        with self.assertRaises(PermissionError):self.capture().verify(self.selection())
    def test_revocation_during_read(self):
        check=self.capture();fresh=self.selection();self.on_read=lambda:setattr(self,"active",False)
        with self.assertRaises((PermissionError,native.Denied)):check.verify(fresh,local_confirmed=True)
