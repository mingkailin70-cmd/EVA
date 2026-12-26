import unittest
from unittest.mock import patch
from pathlib import Path
from ports.desktop import selected_host as s
import workbench as wb
original_verify=s.verify_native

class Port:
    controls=({'id':'one','writable':True},)
    def __init__(self,*a,**k): self.closed=False;self.reads=0;self.target=None
    def guard(self):
        if self.closed:raise PermissionError()
    def select(self,control,proposed,**kwargs):
        if control!='one' or proposed is not None and not kwargs.get('local_draft'):raise PermissionError()
        self.target=control;self.proposed=proposed
    def steps(self):
        return {s.native.READ:((),self.read),**({s.native.PREVIEW:((s.native.READ,),self.preview)} if self.proposed is not None else {})}
    def read(self): self.reads+=1;return {'state':'read_only','text':'synthetic-private','writes':0}
    def preview(self,obs): return {'state':'await_user_confirmation','writes':0}
    def cancel(self): self.closed=True
    def close(self): self.closed=True

def fixture_pin_path(case):
    # 原生组件由本机安装，干净源码检出也能验证模拟授权边界。
    path = s._ROOT / "DesktopBridge.exe"
    if not path.exists():
        import tempfile
        path = Path(case.enterContext(tempfile.TemporaryDirectory())) / path.name
        path.write_bytes(b"non-executable-test-data")
        case.enterContext(patch.object(s, "verify_native", return_value=None))
    return path

class Tests(unittest.TestCase):
    def setUp(self):
        self.current=True;self.calls=[]
        p=fixture_pin_path(self);self.pin=s.InstallPin(str(p),s._sha(p));self.identity={'hwnd':123,'pid':1,'started':1,'image':str(p)}
        for obj,name,value in ((s.native,'window_identity',lambda hwnd:self.identity),(s.native,'DesktopPort',Port),(wb.web,'network',lambda:1),(wb.web,'fetch',self.fetch)):
            q=patch.object(obj,name,value);q.start();self.addCleanup(q.stop)
    def fetch(self,url,route,guard,events):
        guard();self.calls.append(url);html='<h2><a href="https://docs.python.org/3/library/pathlib.html">Pathlib</a></h2>' if len(self.calls)==1 else '<title>Pathlib</title><p>Pathlib test.</p>'
        events.append(wb.web.provenance.event(url,html.encode(),'TLSv1.3',b'test',1));return html
    def selected(self,proposed='draft'):
        p=s.SelectedDesktop('owner','session','task',lambda *a:self.current,123,self.pin);self.addCleanup(p.close)
        p.select('one',proposed,owned_draft=proposed is not None);return p
    def bound(self):return s.BoundWorkbench(self.selected())
    def prepare(self,b):return b.request('owner',dict(action='prepare',query='Python pathlib',domain='docs.python.org',keyword='pathlib',desktop=True),lambda *_:'web.search')['id']
    def test_native_installation_gate(self):
        if (s._ROOT/"DesktopBridge.exe").is_file():
            s.verify_native()
        else:
            with self.assertRaises(PermissionError):
                original_verify()
    def test_wrong_pin(self):
        with self.assertRaises(PermissionError):s.SelectedDesktop('owner','session','task',lambda *a:True,123,s.InstallPin(self.pin.path,'0'*64))
    def test_read_only_hostrun(self):
        from host_run import HostRun
        p=self.selected(None)
        with p.open() as desktop:
            run=HostRun(lambda:None,desktop=desktop);self.assertEqual(run.frame()['available'],['desktop.inspect']);run.advance(['desktop.inspect']);self.assertEqual(run.host_review(),{})
        self.assertTrue(p.port.closed)
    def test_workbench_actual(self):
        b=self.bound();key=self.prepare(b)
        def choose(_,raw):self.assertNotIn('synthetic-private',raw);return 'invalid'
        result=b.request('owner',dict(action='confirm',id=key),choose)
        self.assertEqual(result['review']['desktop.preview_value']['writes'],0);self.assertEqual(b.selection.port.reads,1);self.assertTrue(b.selection.port.closed)
        self.assertNotIn('synthetic-private',str(result))
        with self.assertRaises(PermissionError):b.request('owner',dict(action='confirm',id=key),choose)
    def test_owner_cancel(self):
        b=self.bound();key=self.prepare(b)
        with self.assertRaises(PermissionError):b.request('attacker',dict(action='confirm',id=key),lambda *_:'invalid')
        b.request('owner',dict(action='cancel',id=key),lambda *_:'invalid');self.assertTrue(b.selection.port.closed);self.assertEqual(self.calls,[])
    def test_scope(self):
        p=self.selected();self.current=False
        with self.assertRaises(PermissionError):p.guard()
    def test_no_read_only_workbench(self):
        with self.assertRaises(PermissionError):s.BoundWorkbench(self.selected(None))
