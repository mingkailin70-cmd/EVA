"""Real install identity and synthetic foreground binding only; no real window read."""
import unittest
from unittest.mock import patch
from ports.desktop import native_app_identity as native
from pathlib import Path
from tempfile import TemporaryDirectory
from ports.desktop.native_app_identity import discover_native_apps, capability_status, SelectedAppIdentity

class NativeApplicationTest(unittest.TestCase):
    def test_install_and_selected_identity(self):
        inventory=discover_native_apps()
        status=capability_status(inventory)
        identified=[v["pin"] for v in inventory.values() if v["status"]=="identified"]
        self.assertTrue(identified)
        for pin in identified:
            pin.check(pin.path)
        self.assertTrue(all(x["uia_read"]==x["uia_write"]=="unverified" for x in status.values()))
        self.assertTrue(all(set(x)=={"installation","uia_read","uia_write"} for x in status.values()))
        # Actual Windows installation, but all window observations are controlled fixtures.
        pin=next((x for x in identified if x.app=="chrome"),identified[0])
        active=True
        calls=[]
        chosen=dict(hwnd=101,pid=202,started=303,image=pin.path)
        observed=dict(chosen)
        def current(binding, exact_pin, identity, ctrl):
            return active and binding==("owner","session","task") and exact_pin is pin and identity==chosen and ctrl=="chosen-control"
        def lookup(hwnd):
            calls.append(hwnd)
            return dict(observed)
        selected=SelectedAppIdentity("owner","session","task",pin,chosen,"chosen-control",current,lookup=lookup)
        self.assertEqual(calls,[101,101])
        selected.guard()
        observed["started"]=304
        with self.assertRaises(PermissionError):selected.guard()
        observed.update(chosen)
        # ApplicationFrameHost cannot stand in as Chrome/Explorer/Edge.
        original=dict(observed)
        observed["image"]=str(Path(pin.path).with_name("ApplicationFrameHost.exe"))
        with self.assertRaises(PermissionError):selected.guard()
        observed.update(original)
        active=False
        before=len(calls)
        with self.assertRaises(PermissionError):selected.guard()
        self.assertEqual(len(calls),before)
        active=True
        with self.assertRaises(PermissionError):
            SelectedAppIdentity("owner","session","task",pin,chosen,"other-control",current,lookup=lookup)
        self.assertEqual(len(calls),before)
        # Real installation pin check denies a different file name even when no window is read.
        with TemporaryDirectory() as td:
            path=Path(td)/"ApplicationFrameHost.exe"
            path.write_bytes(b"synthetic")
            with self.assertRaises(PermissionError):pin.check(str(path))
        active=True
        def revoke_lookup(hwnd):
            nonlocal active
            active=False
            return dict(chosen)
        with self.assertRaises(PermissionError):
            SelectedAppIdentity("owner","session","task",pin,chosen,"chosen-control",current,lookup=revoke_lookup)


class SyntheticIdentity(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        root = Path(temp.name).resolve()
        self.exe = root / "explorer.exe"
        self.exe.write_bytes(b"synthetic")
        inventory = discover_native_apps(roots=lambda: (), system=root, signer=lambda *_: True)
        self.pin = inventory["explorer"]["pin"]
        self.chosen = dict(hwnd=101, pid=202, started=303, image=self.pin.path)

    def test_valid_selection_and_process_reuse(self):
        observed = dict(self.chosen)
        selection = SelectedAppIdentity("owner","session","task",self.pin,self.chosen,
                                        "ctrl",lambda *_: True,lookup=lambda _: dict(observed))
        selection.guard()
        observed["started"] += 1
        with self.assertRaises(PermissionError):
            selection.guard()

    def test_no_filesystem_probe_before_local_validation(self):
        with patch.object(native,"_canonical",side_effect=ValueError("nonlocal_path")), \
                patch.object(Path,"is_file",return_value=False) as probe:
            item = discover_native_apps(roots=lambda: (), system="W:/Other", signer=lambda *_: True)
            probe.assert_not_called()
            self.assertEqual(item["explorer"]["status"], "unverified")

    def test_wrong_image_never_resolved(self):
        with patch.object(native,"_canonical",return_value=self.exe) as resolve:
            with self.assertRaises(PermissionError):
                self.pin.check(str(self.exe.with_name("other.exe")))
            resolve.assert_not_called()

    def test_replacement_during_recheck_denied(self):
        def replace(path):
            path.write_bytes(b"replacement")
            return self.pin.sha256
        with patch.object(native, "_sha", side_effect=replace), self.assertRaises(PermissionError):
            self.pin.check(self.pin.path)

    def test_expiration_during_scope_callback(self):
        now = [0]
        calls = []
        def current(*args):
            now[0] = 16
            return True
        def lookup(hwnd):
            calls.append(hwnd)
            return dict(self.chosen)
        with patch.object(native.time, "monotonic", side_effect=lambda: now[0]), self.assertRaises(PermissionError):
            SelectedAppIdentity("owner","session","task",self.pin,self.chosen,"ctrl",current,lookup=lookup)
        self.assertEqual(calls, [])
