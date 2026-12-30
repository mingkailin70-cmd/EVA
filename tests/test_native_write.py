import json,os,unittest,subprocess
from pathlib import Path
from unittest.mock import patch
from ports.desktop import native_picker as p
from ports.desktop.registry import PreviewRegistry
from ports.desktop.native_handoff import LocalWriteConsent
from ports.desktop import desktop_port as native

class SelectedWriteTests(unittest.TestCase):
    def setUp(self):
        self.picker=p.NativePicker();self.registry=PreviewRegistry(self.picker,allow_write=True)
        self.addCleanup(self.picker.shutdown)
        self.path=Path(os.environ['SystemRoot'])/'System32'/'notepad.exe'
        if not Path(native.__file__).with_name('DesktopBridge.exe').exists():self.skipTest('sealed bridge must be installed')
        self.pin=self.picker.pin(self.path)
        self.identity={'hwnd':123,'pid':456,'started':789,'image':str(self.path)}
        self.focus=True;self.root='root-id';self.value='synthetic private old';self.writes=0;self.on_write=None;self.on_read=None
        def identity(hwnd):
            if not self.focus or hwnd!=123:raise native.Denied('user_focus_changed')
            return dict(self.identity)
        def bridge(*a,**kw):
            q=json.loads(kw['input']);op=q['op'];r={'ok':True}
            if op=='register':r.update(root=self.root,items=[{'id':'control-id','name':'fixture','writable':True}])
            elif op=='read':
                if self.on_read:self.on_read()
                r.update(value=self.value,writes=0)
            elif op=='write':
                self.assertEqual(q['root'],self.root);self.assertEqual(q['target'],'control-id');self.assertEqual(q['expected'],self.value)
                if self.on_write:self.on_write()
                self.value=q['next'];self.writes+=1;r.update(value=self.value,writes=1)
            else:self.fail(str(op))
            return subprocess.CompletedProcess(a[0],0,json.dumps(r).encode(),b'')
        for obj,name,value in ((native,'window_identity',identity),(native.subprocess,'run',bridge)):
            patcher=patch.object(obj,name,value);patcher.start();self.addCleanup(patcher.stop)

    def offer(self):
        self.task=self.registry.request('alice',{'action':'confirm'})['id']
        offer=self.picker.confirm(self.task,self.pin,dict(self.identity),'control-id','synthetic private new')
        self.assertEqual(self.writes,0);self.assertIs(type(offer),LocalWriteConsent)
        self.assertEqual((offer.old,offer.new),('synthetic private old','synthetic private new'))
        self.assertNotIn('synthetic private',str(self.status()))
        self.assertEqual(self.status()['state'],'await_local_write')
        return offer
    def status(self):return self.registry.request('alice',{'action':'status','id':self.task})
    def test_actual_port_read_preview_then_local_one_shot_readback(self):
        offer=self.offer()
        with self.assertRaises(ValueError):self.registry.request('alice',{'action':'write','id':self.task})
        self.assertEqual(self.picker.commit(self.task,offer),{'state':'read_back','writes':1})
        self.assertEqual(self.status()['writes'],1);self.assertEqual(self.value,'synthetic private new');self.assertEqual(self.writes,1)
        self.assertNotIn('synthetic private',str(self.status()))
        with self.assertRaises(PermissionError):self.picker.commit(self.task,offer)
        with self.assertRaises(PermissionError):offer.commit()
    def test_uncertain_write_readback_only_local_once(self):
        offer=self.offer()
        with patch.object(native.DesktopPort, "confirm", side_effect=TimeoutError) as submit:
            with self.assertRaises(TimeoutError):
                self.picker.commit(self.task,offer)
            self.assertTrue(self.picker.is_readback(self.task))
            self.assertIsNone(self.status()["writes"])
            self.value="synthetic private new"
            with self.assertRaises(ValueError):
                self.registry.request("alice",{"action":"readback","id":self.task})
            with self.assertRaises(PermissionError):
                self.picker.confirm(self.task,self.pin,self.identity,"control-id",None)
            result=self.picker.confirm(self.task,self.pin,self.identity,"control-id",None,readback=True)
            self.assertEqual(result,{"match":"expected"})
            self.assertIsNone(self.status()["writes"])
            self.assertEqual(self.status()["state"],"write_uncertain")
            with self.assertRaises(PermissionError):
                self.picker.confirm(self.task,self.pin,self.identity,"control-id",None,readback=True)
            submit.assert_called_once()
        self.assertEqual(self.writes,0)

    def test_uncertain_readback_wrong_target_and_revocation(self):
        offer=self.offer()
        with patch.object(native.DesktopPort,"confirm",side_effect=TimeoutError):
            with self.assertRaises(TimeoutError):
                self.picker.commit(self.task,offer)
        self.root="different-root"
        with self.assertRaises(PermissionError):
            self.picker.confirm(self.task,self.pin,self.identity,"control-id",None,readback=True)
        self.assertFalse(self.picker.is_readback(self.task))
        self.assertIsNone(self.status()["writes"])
        self.registry.request("alice",{"action":"cancel","id":self.task})
        self.root="root-id"
        offer=self.offer()
        with patch.object(native.DesktopPort,"confirm",side_effect=TimeoutError):
            with self.assertRaises(TimeoutError):
                self.picker.commit(self.task,offer)
        self.assertTrue(self.picker.cancel_pending(self.task))
        self.assertFalse(self.picker.is_readback(self.task))
        with self.assertRaises(PermissionError):
            self.picker.confirm(self.task,self.pin,self.identity,"control-id",None,readback=True)
        self.assertEqual(self.writes,0)

    def test_empty_draft_requires_separate_confirmation(self):
        self.value=""
        task=self.registry.request("alice",{"action":"confirm"})["id"]
        consent=self.picker.confirm(task,self.pin,dict(self.identity),"control-id","EVA test")
        self.assertEqual((consent.old,consent.new,self.writes),("","EVA test",0))
        self.assertEqual(self.picker.commit(task,consent),{"state":"read_back","writes":1})
        self.assertEqual((self.value,self.writes),("EVA test",1))

    def test_cancel_before_write(self):
        offer=self.offer();self.registry.request('alice',{'action':'cancel','id':self.task})
        with self.assertRaises(PermissionError):self.picker.commit(self.task,offer)
        with self.assertRaises(PermissionError):offer.commit()
        self.assertEqual(self.writes,0)
    def test_changed_old_or_target_or_focus(self):
        for attr,value in [('value','user changed'),('root','new root'),('focus',False),('identity',dict(self.identity,started=790))]:
            with self.subTest(attr=attr):
                offer=self.offer();before=getattr(self,attr);setattr(self,attr,value)
                with self.assertRaises((PermissionError,native.Denied)):self.picker.commit(self.task,offer)
                self.assertEqual(self.writes,0);setattr(self,attr,before)
                self.registry.request('alice',{'action':'cancel','id':self.task})
    def test_expired_offer_refused(self):
        offer=self.offer();self.registry.jobs[self.task].end=0
        with self.assertRaises(PermissionError):self.picker.commit(self.task,offer)
        self.assertEqual(self.writes,0)
    def test_inflight_cancel_is_unknown_not_zero(self):
        offer=self.offer();captured=[]
        self.on_write=lambda:captured.append(self.registry.request('alice',{'action':'cancel','id':self.task}))
        with self.assertRaises(native.VerifyRequired):self.picker.commit(self.task,offer)
        self.assertEqual(captured,[{'state':'cancelled','writes':None}]);self.assertEqual(self.writes,1)
        with self.assertRaises(PermissionError):offer.commit()
    def test_local_revoke_during_actual_host_preview(self):
        task=self.registry.request('alice',{'action':'confirm'})['id']
        job=self.registry.jobs[task]; revoked=[]
        self.on_read=lambda:revoked.append(self.picker.cancel_pending(task))
        with self.assertRaises((PermissionError,native.Denied)):
            self.picker.confirm(task,self.pin,dict(self.identity),'control-id','draft')
        self.assertEqual(revoked,[True]);self.assertEqual(job.state,'cancelled')
        self.assertEqual(self.writes,0);self.assertNotIn(task,self.registry.jobs)
        self.assertFalse(self.picker.cancel_pending(task))
    def test_local_revoke_during_native_write_does_not_claim_zero(self):
        offer=self.offer();job=self.registry.jobs[self.task];revoked=[]
        self.on_write=lambda:revoked.append(self.picker.cancel_pending(self.task))
        with self.assertRaises(native.VerifyRequired):self.picker.commit(self.task,offer)
        self.assertEqual(revoked,[True]);self.assertIsNone(job.writes)
        self.assertEqual(self.writes,1);self.assertNotIn(self.task,self.registry.jobs)
        with self.assertRaises(PermissionError):offer.commit()
    def test_shutdown_during_host_preview_revokes_claim(self):
        task=self.registry.request('alice',{'action':'confirm'})['id']
        job=self.registry.jobs[task]
        self.on_read=self.picker.shutdown
        with self.assertRaises((PermissionError,native.Denied)):
            self.picker.confirm(task,self.pin,dict(self.identity),'control-id','draft')
        self.assertEqual(job.state,'cancelled');self.assertEqual(self.writes,0)
        self.assertNotIn(task,self.registry.jobs)
    def test_default_still_zero_write(self):
        self.registry.allow_write=False
        task=self.registry.request('alice',{'action':'confirm'})['id']
        self.assertIsNone(self.picker.confirm(task,self.pin,dict(self.identity),'control-id','synthetic private new'))
        self.assertEqual(self.registry.request('alice',{'action':'status','id':task})['state'],'complete')
        self.assertEqual(self.writes,0)


class NativeWriteViewTests(unittest.TestCase):
    def test_real_hidden_tk_full_values_and_explicit_button(self):
        import sys
        probe=r'''import tkinter as tk,threading
from tkinter import filedialog
from unittest.mock import patch,Mock
from ports.desktop.native_picker import start_picker,NativePicker,native
from ports.desktop.native_handoff import LocalWriteConsent
identity={"hwnd":42,"pid":1,"started":20,"image":"fixture"}
old="old private\nsecond line";new="new private"
commit_calls=[];done=threading.Event();errors=[]
def committed():
 commit_calls.append(1);return {"state":"read_back","writes":1}
offer=LocalWriteConsent(old,new,committed,lambda:None)
real_after=tk.Tk.after
def after(root,ms,*args):return real_after(root,25 if ms==5000 else ms,*args)
def hidden(root):
 root.withdraw()
 def step1():
  try:
   fields=list(root.children.values());fields[1].set('x')
   buttons={w.cget('text'):w for w in fields[5].winfo_children() if w.winfo_class()=='TButton'}
   buttons['选择程序并登记控件'].invoke()
   root.after(200,step2)
  except BaseException as e:errors.append(str(e));done.set()
 def step2():
  try:
   fields=list(root.children.values());fields[2].selection_set(0);fields[3].insert(0,new);fields[4].invoke()
   buttons={w.cget('text'):w for w in fields if w.winfo_class()=='TButton'}
   assert not buttons['明确确认核对未知写入（仅匹配状态）'].winfo_manager()
   buttons['明确确认并切回目标'].invoke()
   root.after(100,step3)
  except BaseException as e:errors.append(str(e));done.set()
 def step3():
  try:
   frames=[w for w in root.children.values() if w.winfo_class()=='TFrame' and any(c.winfo_class()=='Text' for c in w.winfo_children())]
   # Hidden Tk root: check which panel is packed, not screen visibility.
   inactive=[w for w in frames if not w.winfo_manager()]
   assert len(inactive)==1 and all(not c.get('1.0','end-1c') for c in inactive[0].winfo_children() if c.winfo_class()=='Text')
   frames=[w for w in frames if w.winfo_manager()=='pack'];assert len(frames)==1
   children=list(frames[0].children.values());texts=[w for w in children if w.winfo_class()=='Text']
   assert [w.get('1.0','end-1c') for w in texts]==[old,new]
   assert all(w.cget('state')=='disabled' for w in texts) and not commit_calls
   assert not root.winfo_ismapped()
   [w for w in children if w.winfo_class()=='TButton'][0].invoke()
   root.after(100,step4)
  except BaseException as e:errors.append(str(e));done.set()
 def step4():
  try:assert commit_calls==[1] and not root.winfo_ismapped()
  except BaseException as e:errors.append(str(e))
  finally:done.set()
 root.after(400,step1)
with patch.object(tk.Tk,'iconify',hidden),patch.object(tk.Tk,'after',after),patch.object(filedialog,'askopenfilename',return_value='fixture'),patch.object(NativePicker,'pin',return_value=Mock()),patch.object(NativePicker,'capture',return_value=(identity,({'id':'target','name':'fixture'},))),patch.object(native,'window_identity',return_value=identity):
 p=start_picker(allow_write=True);p.offer('x',lambda *args:offer)
 try:assert done.wait(5) and not errors,errors
 finally:p.shutdown()
 print('hidden real Tk: exact old/new only local, explicit synthetic button once; no foreground window')
'''
        result=subprocess.run([sys.executable,"-B","-c",probe],cwd=Path(__file__).resolve().parents[1],capture_output=True,timeout=12)
        self.assertEqual(result.returncode,0,result.stderr)
        self.assertNotIn(b"Tcl_AsyncDelete",result.stderr)
