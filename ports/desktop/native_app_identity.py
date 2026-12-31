"""Installation identity and read-only selected-window preflight, host only.
No window enumeration, UIA operation, focus change or permission extension."""
from dataclasses import dataclass
from pathlib import Path
import os
import stat
import subprocess
import time

from .office_discovery import _canonical, _roots
from .selected_host import _sha
from .desktop_port import window_identity

_APPS = {
    "explorer": ("explorer.exe", "Microsoft Windows"),
    "edge": ("Microsoft/Edge/Application/msedge.exe", "Microsoft Corporation"),
    "chrome": ("Google/Chrome/Application/chrome.exe", "Google LLC"),
    "firefox": ("Mozilla Firefox/firefox.exe", "Mozilla Corporation"),
}


def _signed(path, publisher):
    shell = Path(os.environ["SystemRoot"]) / "System32/WindowsPowerShell/v1.0/powershell.exe"
    command = """
$ErrorActionPreference='Stop'
$s=Get-AuthenticodeSignature -LiteralPath $env:EVA_APP_PROBE
if ($s.Status -eq 'Valid' -and $null -ne $s.SignerCertificate -and
    $s.SignerCertificate.GetNameInfo([System.Security.Cryptography.X509Certificates.X509NameType]::SimpleName,$false) -eq $env:EVA_APP_PUBLISHER) {
    [Console]::WriteLine('verified')
}
"""
    res = subprocess.run([str(shell), "-NoProfile", "-NonInteractive", "-Command", command],
                         env=dict(os.environ, EVA_APP_PROBE=str(path), EVA_APP_PUBLISHER=publisher,
                                  PSModulePath=str(shell.parent / "Modules")),
                         capture_output=True, timeout=12, check=True,
                         creationflags=subprocess.CREATE_NO_WINDOW)
    return res.stdout.strip() == b"verified"


def _locations(app, system, roots):
    relative = _APPS[app][0]
    bases = (system,) if app == "explorer" else roots
    paths = {}
    for raw in bases:
        candidate = Path(raw).joinpath(relative)
        # Reject nonlocal drives and reparse points before any following stat.
        try:
            p = _canonical(candidate)
        except FileNotFoundError:
            continue
        if p.is_file():
            paths[os.path.normcase(str(p))] = p
    return tuple(paths.values())


@dataclass(frozen=True)
class NativeApplicationPin:
    app: str
    path: str
    sha256: str
    publisher: str

    def check(self, image):
        if self.app not in _APPS or self.publisher != _APPS[self.app][1]:
            raise PermissionError("unrecognized_install")
        if Path(image) != Path(self.path):
            raise PermissionError("application_identity_changed")
        path = _canonical(self.path)
        before = path.stat()
        if (path.name.casefold() != Path(_APPS[self.app][0]).name.casefold()
                or not stat.S_ISREG(before.st_mode) or not 0 < before.st_size <= 512*1024*1024
                or _sha(path) != self.sha256):
            raise PermissionError("application_identity_changed")
        after = _canonical(path).stat()
        if (before.st_dev, before.st_ino, before.st_size, before.st_mtime_ns) != (
                after.st_dev, after.st_ino, after.st_size, after.st_mtime_ns):
            raise PermissionError("application_identity_changed")


def discover_native_apps(*, roots=_roots, signer=_signed, system=None):
    """Only standard machine installation files; no running window, user profile or launch."""
    result = {}
    system = os.environ["SystemRoot"] if system is None else system
    try:
        registered_roots = tuple(roots())
    except Exception:
        registered_roots = ()
    for app, (_, publisher) in _APPS.items():
        try:
            candidates = _locations(app, system, registered_roots)
            if len(candidates) != 1:
                result[app] = {"status":"ambiguous" if candidates else "unavailable"}
                continue
            p = candidates[0]
            before = p.stat()
            if not 0 < before.st_size <= 512*1024*1024:
                raise PermissionError("install_size")
            sha = _sha(p)
            if not signer(p,publisher) or _sha(p)!=sha:
                raise PermissionError("signature_or_identity_changed")
            after = p.stat()
            if _canonical(p)!=p or (before.st_ino,before.st_size,before.st_mtime_ns)!=(
                    after.st_ino,after.st_size,after.st_mtime_ns):
                raise PermissionError("install_changed")
            result[app] = {"status":"identified","pin":NativeApplicationPin(app,str(p),sha,publisher)}
        except Exception:
            result[app] = {"status":"unverified"}
    return result


def capability_status(inventory):
    """Only installation status leaves host; no supported UIA actions inferred."""
    states = ("identified","unavailable","ambiguous","unverified")
    return {app: {"installation": status if status in states else "unverified",
                  "uia_read":"unverified","uia_write":"unverified"}
            for app in _APPS for status in (inventory.get(app,{}).get("status"),)}


class SelectedAppIdentity:
    """Host-owned preflight for a *manually* selected foreground window/control.
    Does not register a control with the existing Notepad/bridge UIA pin or read content.
    Trusted host must bind current() to exact scope, user selection and app pin;
    call guard before/after its separately authorized native read, not expose to HTTP.
    """
    def __init__(self, owner, session, task, pin, identity, control_id, current,
                 *, seconds=15, lookup=window_identity):
        if (not all(type(v) is str and 1<=len(v)<=96 for v in (owner,session,task))
                or type(pin) is not NativeApplicationPin
                or type(identity) is not dict or set(identity)!={"hwnd","pid","started","image"}
                or any(type(identity[k]) is not int or identity[k]<=0 for k in ("hwnd","pid","started"))
                or type(identity["image"]) is not str
                or type(control_id) is not str or not 1<=len(control_id)<=256 or "\0" in control_id
                or not callable(current) or not callable(lookup)
                or type(seconds) is not int or not 1<=seconds<=15):
            raise PermissionError("selected_app_scope_required")
        self.binding=(owner,session,task)
        self.pin=pin
        self.identity=dict(identity)
        self.control_id=control_id
        self.current=current
        self.lookup=lookup
        self.until=time.monotonic()+seconds
        self.guard()

    def _authorized(self):
        if (time.monotonic()>=self.until or self.current(
                self.binding,self.pin,dict(self.identity),self.control_id) is not True
                or time.monotonic()>=self.until):
            raise PermissionError("selected_app_scope_expired")

    def guard(self):
        # Deny before touching any window and recheck exact PID/creation time/image twice.
        self._authorized()
        if self.lookup(self.identity["hwnd"])!=self.identity:
            raise PermissionError("selected_window_changed")
        self.pin.check(self.identity["image"])
        self._authorized()
        if self.lookup(self.identity["hwnd"])!=self.identity:
            raise PermissionError("selected_window_changed")
        self._authorized()
