
import unittest,json,time
from contextlib import contextmanager
from unittest.mock import patch,Mock
from ports.desktop import native_picker as p
from ports.desktop import registry as r
from ports.desktop import native_handoff as h
class SyntheticSelection:
    last=None
    def __init__(self,owner,session,task,current,hwnd,pin):
        self.binding=(owner,session,task);self.current=current;self.identity={'hwnd':hwnd,'pid':1,'started':20,'image':'fixture'};self.selected=False;self.opened=False;self.bound=False
        self.port=Mock();self.port.read.return_value={'state':'read_only','text':'Synthetic local only','writes':0}
        self.closed=False;SyntheticSelection.last=self
    def guard(self):
        if self.closed or not self.current(*self.binding):raise PermissionError()
    def select(self,control,proposal,owned_draft=False):
        assert control=='id' and proposal is None;self.selected=True
    def steps(self):return {'desktop.inspect':((),self.port.read)}
    @contextmanager
    def open(self):
        self.opened=True
        try:yield self
        finally:self.close()
    def close(self):self.closed=True
    def cancel(self):self.close()
class LocalRead(unittest.TestCase):
    def test_real_registry_picker_status_without_raw_text(self):
        picker=p.NativePicker();registry=r.PreviewRegistry(picker,allow_write=True)
        try:
            t=registry.request('alice',{'action':'confirm'})['id']
            identity={'hwnd':42,'pid':1,'started':20,'image':'fixture'}
            with patch.object(r,'SelectedDesktop',SyntheticSelection),patch.object(h,'SelectedDesktop',SyntheticSelection),patch.object(p.native,'window_identity',return_value=identity):
                result=picker.confirm(t,Mock(),identity,'id',None)
                self.assertIsInstance(result,h.LocalReadObservation)
                self.assertEqual(result.text,'Synthetic local only')
                self.assertNotIn('Synthetic local only',repr(result))
                result.valid()
                status=registry.request('alice',{'action':'status','id':t})
                self.assertEqual(status,{'state':'complete','writes':0,'review':{'state':'read_only','writes':0}})
                self.assertNotIn(result.text,json.dumps(status))
                self.assertEqual(SyntheticSelection.last.port.read.call_count,1)
                SyntheticSelection.last.port.confirm.assert_not_called()
                SyntheticSelection.last.port.preview.assert_not_called()
                self.assertTrue(SyntheticSelection.last.closed)
                with self.assertRaises(PermissionError):picker.confirm(t,Mock(),identity,'id',None)
                with self.assertRaises(PermissionError):registry.request('bob',{'action':'status','id':t})
                registry.request('alice',{'action':'cancel','id':t})
                with self.assertRaises(PermissionError):result.valid()
        finally:picker.shutdown()
    def test_changed_foreground_rejected_before_read(self):
        picker=p.NativePicker();cb=Mock();picker.offer('t',cb)
        try:
            identity={'hwnd':42,'pid':1,'started':20,'image':'fixture'}
            with patch.object(p.native,'window_identity',return_value=dict(identity,pid=2)):
                with self.assertRaises(PermissionError):picker.confirm('t',Mock(),identity,'id',None)
            cb.assert_not_called()
        finally:picker.shutdown()

    def test_completed_read_local_revoke_and_shutdown(self):
        picker=p.NativePicker();registry=r.PreviewRegistry(picker)
        identity={"hwnd":42,"pid":1,"started":20,"image":"fixture"}
        try:
            with patch.object(r,"SelectedDesktop",SyntheticSelection),patch.object(h,"SelectedDesktop",SyntheticSelection),patch.object(p.native,"window_identity",return_value=identity):
                first=registry.request("alice",{"action":"confirm"})["id"]
                old=picker.confirm(first,Mock(),identity,"id",None)
                old.valid()
                self.assertNotIn(old.text,repr(picker.reads))
                self.assertTrue(picker.cancel_pending(first))
                self.assertFalse(picker.cancel_pending(first))
                self.assertEqual(registry.request("alice",{"action":"status","id":first}),{"state":"cancelled","writes":0})
                with self.assertRaises(PermissionError):old.valid()
                second=registry.request("alice",{"action":"confirm"})["id"]
                current=picker.confirm(second,Mock(),identity,"id",None)
                picker.shutdown()
                self.assertEqual(registry.request("alice",{"action":"status","id":second}),{"state":"cancelled","writes":0})
                with self.assertRaises(PermissionError):current.valid()
                self.assertEqual(picker.reads,{})
                self.assertEqual(registry.jobs,{})
        finally:picker.shutdown()
