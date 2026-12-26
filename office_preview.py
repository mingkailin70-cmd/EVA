"""独立 Office 活动预览。默认临时检查，另行确认才保存新副本。"""
import hashlib
import os
from pathlib import Path
import secrets
import tempfile
import subprocess
import threading

_lock = threading.Lock()
_SCRIPT = r"""
$ErrorActionPreference='Stop'
function Digest($file){
  $hash=[Security.Cryptography.SHA256]::Create()
  try { [BitConverter]::ToString($hash.ComputeHash([IO.File]::ReadAllBytes($file))).Replace('-','') }
  finally { $hash.Dispose() }
}
$kind=$env:EVA_OFFICE
$word=$kind -eq 'Word'
$name=if($word){'WINWORD'}else{'EXCEL'}
if(Get-Process -Name $name -ErrorAction SilentlyContinue){exit 2}
$text=[Text.Encoding]::UTF8.GetString([Convert]::FromBase64String([Console]::ReadLine()))
$app=New-Object -ComObject ($kind+'.Application')
$doc=$null
try {
  $docs=if($word){,$app.Documents}else{,$app.Workbooks}
  if($docs.Count -ne 0 -or $app.Visible){exit 3}
  $doc=$docs.Add()
  if($env:EVA_STAGE){
    $ext='.xlsx'
    $base=Join-Path $env:EVA_STAGE ('blank'+$ext)
    $copy=Join-Path $env:EVA_STAGE ('copy'+$ext)
    $doc.SaveAs($base,51)
    $doc.Close($false)
    $doc=$null
    $sha=(Digest $base)
    [IO.File]::Copy($base,$copy,$false)
    $doc=$docs.Open($copy)
  }
  if($word){
    if($doc.Content.Text -ne "`r"){exit 4}
    $doc.Content.Text=$text
    $value=$doc.Content.Text.TrimEnd([char]13).Replace("`r","`n")
  }else{
    $cell=$doc.Worksheets.Item(1).Range('A1')
    if($null -ne $cell.Value2){exit 4}
    $cell.NumberFormat='@'
    $cell.Value2=$text
    if($cell.HasFormula){exit 5}
    $value=$cell.Value2
  }
  if($value -cne $text){exit 6}
  if($env:EVA_STAGE){
    $doc.Save()
    $doc.Close($false)
    $doc=$null
    $doc=$docs.Open($copy,$false,$true)
    if(!$doc.ReadOnly){exit 7}
    $cell=$doc.Worksheets.Item(1).Range('A1')
    if($cell.HasFormula){exit 8}
    $value=$cell.Value2
    if($value -cne $text -or (Digest $base) -ne $sha){exit 9}
    $doc.Close($false)
    $doc=$null
    "COPY_OK:$sha"
  }
  if($env:EVA_PREVIEW -eq 'keep'){
    $app.Visible=$true
    $doc=$null
  }
  'READ_OK'
} finally {
  if($null -ne $doc){$doc.Close($false)}
  if(!$app.Visible -and $docs.Count -eq 0){$app.Quit()}
}
"""


def deliver(kind, text, keep, *, guard=None, stage=None):
    import base64
    if kind not in ("Word", "Excel") or not text.strip():
        raise ValueError("请选择 Office 应用并核对草稿")
    with _lock:
        if guard is not None:
            guard()
        proc = subprocess.run(
            [os.path.join(os.environ["SystemRoot"],r"System32\WindowsPowerShell\v1.0\powershell.exe"),
             "-NoProfile","-NonInteractive","-STA","-Command",_SCRIPT],
            input=base64.b64encode(text.encode())+b"\n",capture_output=True,
            env={**os.environ,"EVA_STAGE":str(stage or ""),"EVA_OFFICE":kind,"EVA_PREVIEW":"keep" if keep else "close"},
            timeout=35,creationflags=subprocess.CREATE_NO_WINDOW)
        if proc.returncode or b"READ_OK" not in proc.stdout:
            raise ValueError("请确认应用已安装、已关闭且可正常启动，再重新预览")
        if stage:
            return proc.stdout
        return dict(state="opened" if keep else "checked",application=kind)


class PreviewUnavailable(RuntimeError):
    pass


def check_draft(kind, text, guard):
    """仅使用新建空文档。关闭且不保存，原应用在用时拒绝。"""
    try:
        return deliver(kind, text, keep=False, guard=guard)
    except PermissionError:
        raise
    except (ValueError, OSError, subprocess.TimeoutExpired) as exc:
        raise PreviewUnavailable() from exc


def output_root(path):
    """仅接受宿主预设、已存在的本地目录。"""
    root = Path(path)
    if (not root.is_absolute() or len(root.drive) != 2 or ".." in root.parts
            or any(p.is_symlink() or p.is_junction() for p in (root, *root.parents))
            or not root.is_dir()):
        raise ValueError("Office 输出目录不可用")
    return root


def save_copy(kind, text, guard, root):
    if kind != "Excel":
        raise PreviewUnavailable()
    suffix = ".xlsx"
    try:
        with tempfile.TemporaryDirectory(dir=output_root(root)) as folder:
            stage = Path(folder)
            receipt = deliver(kind, text, False, guard=guard, stage=stage)
            original = stage / ("blank" + suffix)
            copy = stage / ("copy" + suffix)
            if any(p.is_symlink() or p.stat().st_nlink != 1 for p in (original, copy)):
                raise PreviewUnavailable()
            before = hashlib.sha256(original.read_bytes()).hexdigest()
            if b"COPY_OK:" + before.upper().encode() not in receipt.splitlines():
                raise PreviewUnavailable()
            digest = hashlib.sha256(copy.read_bytes()).hexdigest()
            target = output_root(root) / ("EVA-" + secrets.token_hex(12) + suffix)
            guard()
            # Windows 同卷改名，目标已存在时失败，绝不替换。
            copy.rename(target)
            return dict(state="saved", application=kind, filename=target.name,
                        sha256=digest, original_sha256=before)
    except PermissionError:
        raise
    except (ValueError, OSError, subprocess.TimeoutExpired) as exc:
        raise PreviewUnavailable() from exc
