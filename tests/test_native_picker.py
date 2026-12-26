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
