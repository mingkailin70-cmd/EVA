"""Host-only Office installation inventory; does not grant desktop permissions."""
import hashlib
import ctypes
import os
from pathlib import Path
import re
import stat
import subprocess
import winreg

_APPS = {"word": "WINWORD.EXE", "excel": "EXCEL.EXE", "powerpoint": "POWERPNT.EXE"}
_VIEWS = (winreg.KEY_WOW64_64KEY, winreg.KEY_WOW64_32KEY)
_APP_PATHS = r"SOFTWARE\Microsoft\Windows\CurrentVersion\App Paths"
_CURRENT = r"SOFTWARE\Microsoft\Windows\CurrentVersion"


def _registry_value(key, name, view):
    try:
        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, key, 0, winreg.KEY_READ | view) as opened:
            value, kind = winreg.QueryValueEx(opened, name)
        if kind == winreg.REG_EXPAND_SZ:
            value = winreg.ExpandEnvironmentStrings(value)
        return value if kind in (winreg.REG_SZ, winreg.REG_EXPAND_SZ) and type(value) is str else None
    except OSError:
        return None


def _roots():
    # 仅查询机器安装目录，不枚举用户文件夹。
    return tuple(x for view in _VIEWS for name in ("ProgramFilesDir", "ProgramFilesDir (x86)")
                 if (x := _registry_value(_CURRENT, name, view)))


def _candidates(exe):
    return tuple(x for view in _VIEWS
                 if (x := _registry_value(_APP_PATHS + "\\" + exe, None, view)))


def _local_absolute(path):
    return path.is_absolute() and len(path.drive) == 2 and path.drive[1] == ":"


def _local_volume(drive):
    # Inspect the DOS device mapping without touching a mapped filesystem.
    target = ctypes.create_unicode_buffer(32768)
    return bool(ctypes.windll.kernel32.QueryDosDeviceW(drive, target, len(target))
                and re.fullmatch(r"\\Device\\HarddiskVolume[0-9]+", target.value, re.I))


def _canonical(path):
    p = Path(path)
    if (not _local_absolute(p) or any(":" in x or x.endswith((" ", ".")) for x in p.parts[1:])
            or not _local_volume(p.drive)):
        raise ValueError("nonlocal_path")
    # Reject each reparse point before descending to the next component.
    current = Path(p.anchor)
    for part in p.parts[1:]:
        current /= part
        if current.lstat().st_file_attributes & stat.FILE_ATTRIBUTE_REPARSE_POINT:
            raise ValueError("path_alias")
    resolved = p.resolve(strict=True)
    if os.path.normcase(str(resolved)) != os.path.normcase(str(p)):
        raise ValueError("path_alias")
    return resolved


def _signer(path):
    # 执行系统签名查询而非目标应用；不修改注册表或进程环境。
    shell = Path(os.environ["SystemRoot"]) / "System32/WindowsPowerShell/v1.0/powershell.exe"
    command = """
$ErrorActionPreference='Stop'
$s=Get-AuthenticodeSignature -LiteralPath $env:EVA_OFFICE_PROBE
if ($s.Status -eq 'Valid' -and $null -ne $s.SignerCertificate -and
    $s.SignerCertificate.GetNameInfo([System.Security.Cryptography.X509Certificates.X509NameType]::SimpleName,$false) -eq 'Microsoft Corporation') {
    [Console]::WriteLine('microsoft-valid')
} else { [Console]::WriteLine('unverified') }
"""
    result = subprocess.run([str(shell), "-NoProfile", "-NonInteractive", "-Command", command],
                            env=dict(os.environ, EVA_OFFICE_PROBE=str(path),
                                     PSModulePath=str(shell.parent / "Modules")),
                            capture_output=True, timeout=12, check=True,
                            creationflags=subprocess.CREATE_NO_WINDOW)
    return result.stdout.strip() == b"microsoft-valid"


def _candidate(raw, exe, roots, signer):
    p = Path(raw)
    if p.name.upper() != exe:
        raise ValueError("unexpected_executable")
    # 只接受 Office 标准机器安装子树；自定义目录留给宿主另行验证。
    permitted = []
    for raw_root in roots:
        if not p.is_relative_to(Path(raw_root) / "Microsoft Office"):
            continue
        try:
            root = _canonical(raw_root)
            office = _canonical(root / "Microsoft Office")
            permitted.append(office)
        except (OSError, ValueError):
            continue
    if not any(p.is_relative_to(root) for root in permitted):
        raise ValueError("nonstandard_install")
    p = _canonical(p)
    if not p.is_file():
        raise ValueError("unexpected_executable")
    before = p.stat()
    if not 0 < before.st_size <= 512 * 1024 * 1024:
        raise ValueError("invalid_size")
    with p.open("rb") as f:
        digest = hashlib.file_digest(f, "sha256").hexdigest()
    if not signer(p):
        raise ValueError("signature_unverified")
    with p.open("rb") as f:
        if hashlib.file_digest(f, "sha256").hexdigest() != digest:
            raise ValueError("changed_during_probe")
    after = p.stat()
    if _canonical(str(p)) != p or (before.st_ino, before.st_size, before.st_mtime_ns) != (
            after.st_ino, after.st_size, after.st_mtime_ns):
        raise ValueError("changed_during_probe")
    return {"path": str(p), "sha256": digest, "publisher": "Microsoft Corporation"}


def discover_office(*, candidates=_candidates, roots=_roots, signer=_signer):
    """Trusted local host only. No UIA pin generated and no command invocation of Office."""
    result = {}
    try:
        allowed = tuple(roots())
    except Exception:
        allowed = ()
    for app, exe in _APPS.items():
        try:
            raw = tuple(candidates(exe))
            unique = {os.path.normcase(x): x for x in raw if type(x) is str and x}
            if not unique:
                result[app] = {"status": "unavailable"}
            elif len(unique) != 1:
                result[app] = {"status": "ambiguous"}
            else:
                result[app] = {"status": "identified", **_candidate(next(iter(unique.values())), exe, allowed, signer)}
        except Exception:
            result[app] = {"status": "unverified"}
    return result


def capability_status(inventory):
    # 模型只获得安装识别状态；真实第三方控件能力需另行授权验收。
    states = ("identified", "unavailable", "ambiguous", "unverified")
    return {app: {"installation": status if status in states else "unverified",
                  "uia_read": "unverified", "uia_write": "unverified"}
            for app in _APPS
            for status in (inventory.get(app, {}).get("status"),)}
