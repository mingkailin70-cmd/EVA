"""原生 Word 普通 DOCX 副本编辑。只打开宿主已审核的隔离副本。"""
import base64
import hashlib
import json
import os
from pathlib import Path
import subprocess
import tempfile
from office_preview import _lock
from file_copy_port import read_pinned
from word_openxml_append import OpenXmlWordAppend, plain_paragraphs

_SCRIPT = r"""
$ErrorActionPreference='Stop'
if(Get-Process -Name WINWORD -ErrorAction SilentlyContinue){exit 2}
$q=ConvertFrom-Json ([Text.Encoding]::UTF8.GetString([Convert]::FromBase64String([Console]::ReadLine())))
$app=New-Object -ComObject Word.Application
$doc=$null;$pidOwned=0
try {
    $seen=@(Get-Process -Name WINWORD -ErrorAction SilentlyContinue)
    if($seen.Count -ne 1 -or $app.Visible -or $app.Documents.Count -ne 0){exit 3}
    $pidOwned=$seen[0].Id
    $started=$seen[0].StartTime.ToUniversalTime().Ticks
    $app.AutomationSecurity=3
    $app.DisplayAlerts=0
    function CheckOwner($n){
        $p=@(Get-Process -Name WINWORD -ErrorAction SilentlyContinue)
        if($p.Count -ne 1 -or $p[0].Id -ne $pidOwned -or $p[0].StartTime.ToUniversalTime().Ticks -ne $started -or $app.Visible -or $app.Documents.Count -ne $n){throw 'word ownership changed'}
    }
    function CheckDoc($readonly,$expected){
        CheckOwner 1
        if($doc.FullName -cne $q.path -or $doc.ReadOnly -ne $readonly -or !$doc.Saved -or $doc.Content.Text -cne $expected){throw 'word readback mismatch'}
        # Word 窗口须属于刚创建的进程，即使隐藏也不借用其他实例。
        [uint32]$nativePid=0
        $null=[EvaWordNative]::GetWindowThreadProcessId([IntPtr]$doc.ActiveWindow.Hwnd,[ref]$nativePid)
        if($nativePid -ne $pidOwned){throw 'word window identity mismatch'}
    }
    Add-Type -TypeDefinition 'using System; using System.Runtime.InteropServices; public static class EvaWordNative { [DllImport("user32.dll")] public static extern uint GetWindowThreadProcessId(IntPtr h, out uint p); }'
    CheckOwner 0
    $expected=([string]::Join("`r",[string[]]$q.lines))+"`r"
    $doc=$app.Documents.Open($q.path,$false,(!$q.write),$false)
    CheckDoc (!$q.write) $expected
    'NATIVE_READ_OK'
    if($q.write){
        CheckOwner 1
        $r=$doc.Range($doc.Content.End-1,$doc.Content.End-1)
        $r.InsertAfter("`r"+[string]$q.append)
        if($doc.Content.Text -cne ($expected+[string]$q.append+"`r")){throw 'word append result mismatch'}
        CheckOwner 1
        $doc.Save()
        $doc.Close($false);$doc=$null
        CheckOwner 0
        $doc=$app.Documents.Open($q.path,$false,$true,$false)
        CheckDoc $true ($expected+[string]$q.append+"`r")
        'NATIVE_WRITE_READBACK_OK'
    }
    # 将原生只读回看时的实际文件摘要绑定到Python后续NTFS发布字节。
    function Digest($path){
        $h=[Security.Cryptography.SHA256]::Create()
        $f=[IO.File]::Open($path,[IO.FileMode]::Open,[IO.FileAccess]::Read,[IO.FileShare]::ReadWrite)
        try { [BitConverter]::ToString($h.ComputeHash($f)).Replace('-','').ToLowerInvariant() }
        finally { $f.Dispose();$h.Dispose() }
    }
    $hash=Digest $q.path
    $doc.Close($false);$doc=$null
    CheckOwner 0
    if((Digest $q.path) -cne $hash){throw 'word file changed after readback'}
    "NATIVE_HASH:$hash"
    "WORD_PID:$pidOwned"
    "WORD_VERSION:$($app.Version)"
} finally {
    if($pidOwned -and $doc -and $doc.FullName -ceq $q.path){$doc.Close($false)}
    if($pidOwned -and !$app.Visible -and $app.Documents.Count -eq 0){$app.Quit()}
}
"""


def native_roundtrip(raw, lines, append, guard):
    """只处理经过严格静态审计的普通文档。取消不发布临时结果。"""
    guard()
    if plain_paragraphs(raw) != lines:
        raise PermissionError("word_native_source_changed")
    with tempfile.TemporaryDirectory(prefix="eva-word-native-") as stage:
        path = Path(stage) / "copy.docx"
        path.write_bytes(raw)
        payload = dict(path=str(path), lines=list(lines), append=append or "", write=append is not None)
        with _lock:
            guard()
            proc = subprocess.run([str(Path(os.environ["SystemRoot"]) / "System32/WindowsPowerShell/v1.0/powershell.exe"),
                "-NoProfile", "-NonInteractive", "-STA", "-Command", _SCRIPT],
                input=base64.b64encode(json.dumps(payload, ensure_ascii=False).encode()) + b"\n",
                capture_output=True, timeout=35, creationflags=subprocess.CREATE_NO_WINDOW)
        guard()
        stdout=proc.stdout.decode("ascii", "ignore").splitlines()
        if proc.returncode or "NATIVE_READ_OK" not in stdout or (append is not None and "NATIVE_WRITE_READBACK_OK" not in stdout):
            raise ValueError("native_word_unverified")
        receipt={x.split(":",1)[0]:x.split(":",1)[1] for x in stdout if x.startswith(("WORD_PID:","WORD_VERSION:","NATIVE_HASH:"))}
        if not receipt.get("WORD_PID", "").isdigit() or not receipt.get("WORD_VERSION", ""):
            raise ValueError("native_word_identity_unverified")
        _, result=read_pinned(path.parent,path.name)
        if hashlib.sha256(result).hexdigest()!=receipt.get("NATIVE_HASH"):
            raise ValueError("native_word_artifact_hash")
        if append is None:
            if result != raw:
                raise ValueError("native_word_read_modified")
        elif plain_paragraphs(result, native_generated=True) != lines+(append,):
            raise ValueError("native_word_package_readback")
        guard()
        return result, receipt


class NativeWordAppend(OpenXmlWordAppend):
    enable_flag = "EVA_WORD_NATIVE_APPEND_COPY"

    def __init__(self, owner, root, source, target, current, append):
        super().__init__(owner, root, source, target, current, append)
        instance, raw = self.read_source()
        if instance != self.source_id or hashlib.sha256(raw).hexdigest() != self.sha:
            raise PermissionError("source_changed")
        _, self.native_preview = native_roundtrip(raw, self.lines, None, self.guard)

    def preview(self, owner):
        return dict(super().preview(owner), method="native_word_copy", nativeReadback=True)

    def output_bytes(self, raw):
        result, self.native_commit = native_roundtrip(raw, self.lines, self.append, self.guard)
        return result

    def confirm(self, owner, token):
        result=super().confirm(owner,token)
        return dict(result, nativeReadback=True, method="native_word_copy")
