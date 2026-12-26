import unittest
from unittest.mock import patch
from pathlib import Path
from ports.desktop import selected_host as s
from ports.desktop.native_handoff import NativePreviewHandoff
from tests.test_selected_desktop_host import Port, fixture_pin_path


class FocusPort(Port):
    focus = False

    def guard(self):
        super().guard()
        if not self.focus:
            raise PermissionError('user_focus_changed')


class Tests(unittest.TestCase):
    def setUp(self):
        self.binding = ('owner','session','task')
        self.active = True
        p = fixture_pin_path(self)
        self.pin = s.InstallPin(str(p),s._sha(p))
        self.identity = {'hwnd':123,'pid':2,'started':3,'image':str(p)}
        def identity(hwnd):
            if not FocusPort.focus or hwnd != 123:
                raise PermissionError('user_focus_changed')
            return self.identity
        for obj,name,value in ((s.native,'window_identity',identity),(s.native,'DesktopPort',FocusPort)):
            q=patch.object(obj,name,value);q.start();self.addCleanup(q.stop)
        FocusPort.focus=False
        self.gate=NativePreviewHandoff(self.binding,self.current)

    def current(self,*binding):
        return self.active and binding==self.binding

    def selection(self):
        sel=s.SelectedDesktop(*self.binding,self.current,123,self.pin)
        self.addCleanup(sel.close)
        sel.select('one','draft',owned_draft=True)
        return sel

    def test_browser_focus_then_native_read_only(self):
        self.assertEqual(self.gate.browser_confirm(self.binding)['state'],'await_native')
        with self.assertRaises(PermissionError):self.selection()
        FocusPort.focus=True
        sel=self.selection()
        self.gate.native_preview(self.binding,sel)
        FocusPort.focus=False
        result=self.gate.status(self.binding)
        self.assertEqual(result['state'],'complete')
        self.assertEqual(result['writes'],0)
        self.assertEqual(sel.port.reads,1)
        self.assertNotIn('synthetic-private',str(result))
        with self.assertRaises(PermissionError):self.gate.native_preview(self.binding,sel)

    def test_early_or_wrong_task_and_cancel(self):
        FocusPort.focus=True
        sel=self.selection()
        with self.assertRaises(PermissionError):self.gate.native_preview(self.binding,sel)
        self.gate.browser_confirm(self.binding)
        with self.assertRaises(PermissionError):self.gate.native_preview(('owner','session','other'),sel)
        self.gate.cancel(self.binding)
        with self.assertRaises(PermissionError):self.gate.native_preview(self.binding,sel)
        self.assertEqual(sel.port.reads,0)

    def test_focus_loss_before_native(self):
        self.gate.browser_confirm(self.binding)
        FocusPort.focus=True
        sel=self.selection()
        FocusPort.focus=False
        with self.assertRaises(PermissionError):self.gate.native_preview(self.binding,sel)
        self.assertEqual(sel.port.reads,0)
        self.assertEqual(self.gate.status(self.binding)['state'],'failed')
        FocusPort.focus=True
        with self.assertRaises(PermissionError):self.gate.native_preview(self.binding,sel)
        self.active=False
        with self.assertRaises(PermissionError):self.gate.status(self.binding)

    def test_expiry_and_cross_owner(self):
        with self.assertRaises(PermissionError):self.gate.browser_confirm(('another','session','task'))
        self.gate.end=0
        with self.assertRaises(PermissionError):self.gate.browser_confirm(self.binding)

    def test_focus_loss_during_real_hostrun(self):
        self.gate.browser_confirm(self.binding)
        FocusPort.focus=True
        sel=self.selection()
        def interrupted():
            sel.port.reads+=1
            FocusPort.focus=False
            return {'state':'read_only','text':'synthetic-private','writes':0}
        sel.port.read=interrupted
        with self.assertRaises(PermissionError):self.gate.native_preview(self.binding,sel)
        self.assertEqual(self.gate.status(self.binding)['state'],'failed')
        self.assertIsNone(self.gate.status(self.binding)['review'])
        self.assertTrue(sel.port.closed)
        self.assertEqual(sel.port.reads,1)

    def test_registry_one_shot_and_scope(self):
        from ports.desktop.registry import PreviewRegistry
        from unittest.mock import Mock
        picker=Mock()
        registry=PreviewRegistry(picker)
        for field in ("hwnd","image","control","pin","proposed"):
            with self.assertRaises(ValueError):
                registry.request("alice",{"action":"confirm",field:123})
        grant=registry.request("alice",{"action":"confirm"})
        task=grant["id"]
        self.addCleanup(registry._remove,registry.jobs[task])
        status=dict(action="status",id=task)
        with self.assertRaises(PermissionError):
            registry.request("bob",status)
        with self.assertRaises(PermissionError):
            registry.request("alice",{"action":"confirm"})
        callback=picker.offer.call_args.args[1]
        FocusPort.focus=True
        callback(123,self.pin,"one","draft")
        result=registry.request("alice",status)
        self.assertEqual(result["state"],"complete")
        self.assertNotIn("synthetic-private",str(result))
        with self.assertRaises(PermissionError):
            callback(123,self.pin,"one","draft")
        registry.request("alice",dict(action="cancel",id=task))
        with self.assertRaises(PermissionError):
            registry.request("alice",status)

    def test_cancel_before_picker(self):
        from ports.desktop.registry import PreviewRegistry
        from unittest.mock import Mock
        picker=Mock()
        registry=PreviewRegistry(picker)
        task=registry.request("alice",{"action":"confirm"})["id"]
        callback=picker.offer.call_args.args[1]
        registry.request("alice",dict(action="cancel",id=task))
        FocusPort.focus=True
        with self.assertRaises(PermissionError):
            callback(123,self.pin,"one","draft")
