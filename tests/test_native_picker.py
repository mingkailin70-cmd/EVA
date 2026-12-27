import os
from pathlib import Path
import unittest
from unittest.mock import Mock, patch
from ports.desktop import native_picker as p


class NativePickerTests(unittest.TestCase):
    def test_actual_native_seals_and_invalid_window(self):
        if not Path(p.native.__file__).with_name("DesktopBridge.exe").exists():
            with self.assertRaises(PermissionError):
                p.verify_native()
            return
        p.verify_native()
        picker = p.NativePicker()
        install = Path(os.environ["SystemRoot"])/"System32"/"notepad.exe"
        self.assertEqual(picker.pin(str(install)).sha256, p._sha(install))
        with self.assertRaises(p.native.Denied):
            p.native.window_identity(0)

    def test_offer_is_not_native_grant_and_consume_once(self):
        picker = p.NativePicker()
        callback = Mock()
        picker.offer("task", callback)
        identity = {"hwnd":42,"pid":1,"started":20,"image":"test"}
        pin = Mock()
        callback.assert_not_called()
        with patch.object(p.native,"window_identity",return_value=identity):
            picker.confirm("task",pin,identity,"id","draft")
            with self.assertRaises(PermissionError):
                picker.confirm("task",pin,identity,"id","draft")
        callback.assert_called_once_with(42,pin,"id","draft",identity)

    def test_discard_and_changed_identity(self):
        picker = p.NativePicker()
        callback = Mock()
        picker.offer("task",callback)
        identity={"hwnd":42,"pid":1,"started":20,"image":"test"}
        with patch.object(p.native,"window_identity",return_value=dict(identity,started=21)):
            with self.assertRaises(PermissionError):
                picker.confirm("task",Mock(),identity,"id","draft")
        picker.discard("task")
        with self.assertRaises(PermissionError):
            picker.confirm("task",Mock(),identity,"id","draft")
        callback.assert_not_called()

    def test_capture_pin_rejected_before_metadata(self):
        picker = p.NativePicker()
        picker.offer("task",Mock())
        pin = Mock()
        pin.check.side_effect=PermissionError()
        with patch.object(p.native.u,"GetForegroundWindow",return_value=42), patch.object(p.native,"window_identity",return_value={"hwnd":42,"image":"other"}), patch.object(p.native,"DesktopPort") as port:
            with self.assertRaises(PermissionError):
                picker.capture("task",pin)
        port.assert_not_called()

    def test_shutdown(self):
        picker=p.NativePicker()
        picker.offer("task",Mock())
        picker.shutdown()
        self.assertEqual(picker.pending(),())
        with self.assertRaises(PermissionError):
            picker.offer("other",Mock())


class PickerShutdownTests(unittest.TestCase):
    @unittest.skipUnless(os.name == "nt", "Windows Tk")
    def test_hidden_task_switch_and_clean_exit(self):
        # 独立进程捕获 Tcl 退出时的原生崩溃，不触碰用户窗口。
        import subprocess
        import sys
        probe = r'''import tkinter as tk, threading
from unittest.mock import patch
from unittest.mock import patch
from ports.desktop.native_picker import start_picker
done=threading.Event()
def hide(root):
 root.withdraw()
 def check():
  fields=list(root.children.values())
  combo,entry,box=fields[1],fields[3],fields[4]
  combo.set('a')
  entry.insert(0,'draft')
  box.invoke()
  assert box.instate(['selected'])
  combo.set('b')
  assert not entry.get() and not box.instate(['selected']) and not root.winfo_ismapped()
  done.set()
 root.after(450,check)
with patch.object(tk.Tk,'iconify',hide):
 p=start_picker()
 for key in ('a','b'): p.offer(key,lambda *args:None)
 try:
  assert done.wait(3)
 finally:
  p.shutdown()

 assert not p.pending() and not any(t.name=='eva-native-picker' for t in threading.enumerate())
 print('Tk hidden: switch clears draft and consent, shutdown OK')
'''
        result = subprocess.run([sys.executable, "-B", "-c", probe],
                                cwd=Path(__file__).resolve().parents[1],
                                capture_output=True, timeout=12)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertNotIn(b"Tcl_AsyncDelete", result.stderr)


class LocalRevokeTests(unittest.TestCase):
    def test_real_registry_native_rejection_and_close(self):
        from ports.desktop.registry import PreviewRegistry
        picker=p.NativePicker()
        registry=PreviewRegistry(picker)
        first=registry.request("alice", {"action":"confirm"})["id"]
        other=registry.request("bob", {"action":"confirm"})["id"]
        stale_callback=picker.jobs[first][0]
        self.assertTrue(picker.cancel_pending(first))
        self.assertFalse(picker.cancel_pending(first))
        self.assertEqual(registry.request("alice", {"action":"status", "id":first}), {"state":"cancelled","writes":0})
        with self.assertRaises(PermissionError):
            stale_callback(0, None, "id", "draft")
        self.assertEqual(registry.request("bob", {"action":"status", "id":other})["state"], "await_native")
        replacement=registry.request("alice", {"action":"confirm"})["id"]
        picker.shutdown()
        for owner, ticket in (("alice", replacement), ("bob", other)):
            self.assertEqual(registry.request(owner, {"action":"status", "id":ticket}), {"state":"cancelled","writes":0})
        self.assertEqual(registry.jobs, {})

    def test_racing_browser_cancel_is_idempotent(self):
        from ports.desktop.registry import PreviewRegistry
        from threading import Barrier, Thread
        picker=p.NativePicker();registry=PreviewRegistry(picker)
        task=registry.request("alice", {"action":"confirm"})["id"]
        callback=picker.jobs[task][0]
        barrier=Barrier(2);errors=[]
        def browser():
            try:
                barrier.wait(2)
                registry.request("alice", {"action":"cancel", "id":task})
            except PermissionError:
                pass  # Already revoked by native cancellation.
            except Exception as e:errors.append(e)
        thread=Thread(target=browser);thread.start();barrier.wait(2)
        picker.cancel_pending(task);thread.join(3)
        self.assertFalse(thread.is_alive());self.assertFalse(errors)
        self.assertNotIn(task, registry.jobs);self.assertNotIn(task,picker.pending())
        with self.assertRaises(PermissionError):callback(0,None,"id","draft")

    def test_close_does_not_revoke_consumed_offer(self):
        picker=p.NativePicker();selected=Mock();cancel=Mock()
        identity={"hwnd":42,"pid":1,"started":20,"image":"fixture"}
        picker.offer("claimed",selected,cancel=cancel)
        with patch.object(p.native,"window_identity",return_value=identity):
            picker.confirm("claimed",Mock(),identity,"id","draft")
        selected.assert_called_once()
        self.assertFalse(picker.cancel_pending("claimed"))
        picker.shutdown()
        cancel.assert_not_called()

    @unittest.skipUnless(os.name == "nt", "Windows Tk")
    def test_hidden_native_button_revokes_only_selected_request(self):
        import subprocess,sys
        probe = r'''import tkinter as tk, threading
from unittest.mock import patch
from ports.desktop.native_picker import start_picker
from ports.desktop.registry import PreviewRegistry
done=threading.Event();shared={}
def hide(root):
 root.withdraw()
 def check():
  if not shared:
   root.after(100,check);return
  p,r,a,b=shared['values'];fields=list(root.children.values());fields[1].set(a)
  fields[-1].invoke()
  assert a not in p.pending() and a not in r.jobs and b in r.jobs
  assert not root.winfo_ismapped()
  done.set()
 root.after(400,check)
with patch.object(tk.Tk,'iconify',hide):
 p=start_picker();r=PreviewRegistry(p)
 a=r.request('alice',{'action':'confirm'})['id'];b=r.request('bob',{'action':'confirm'})['id']
 shared['values']=(p,r,a,b)
 try: assert done.wait(4)
 finally:p.shutdown()
 assert not r.jobs
 print('hidden Tk reject clears exact pending host grant; close revokes remaining grant')
'''
        result=subprocess.run([sys.executable,"-B","-c",probe],cwd=Path(__file__).resolve().parents[1],capture_output=True,timeout=12)
        self.assertEqual(result.returncode,0,result.stderr)
        self.assertNotIn(b"Tcl_AsyncDelete",result.stderr)

class InstalledNotepadTests(unittest.TestCase):
    def test_lookup_refuses_unrelated_executable(self):
        with patch("subprocess.run", return_value=Mock(stdout=b"C:/Temp/Notepad.exe")):
            with self.assertRaises(PermissionError):
                p.installed_notepad()

    def test_failed_signature_does_not_fall_back(self):
        import subprocess
        with patch("subprocess.run",side_effect=subprocess.CalledProcessError(3,"signature")):
            with self.assertRaises(subprocess.CalledProcessError):
                p.installed_notepad()

    def test_lookup_does_not_start_or_select_a_window(self):
        path=Path(os.environ["ProgramFiles"])/"WindowsApps"/"Microsoft.WindowsNotepad_test"/"Notepad"/"Notepad.exe"
        with patch("subprocess.run", return_value=Mock(stdout=str(path).encode())) as cmd:
            self.assertEqual(p.installed_notepad(),path)
            self.assertTrue(cmd.call_args.kwargs["check"])
            self.assertIn("Get-AuthenticodeSignature",cmd.call_args.args[0][-1])
            self.assertNotIn("Start-Process",cmd.call_args.args[0][-1])
