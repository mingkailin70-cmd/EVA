"""独立 Office 活动预览。只操作新建的空文档，不保存。"""
import subprocess
import threading

_lock = threading.Lock()
_SCRIPT = r"""
$ErrorActionPreference='Stop'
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


def deliver(kind, text, keep, *, guard=None):
    import base64
    import os
    if kind not in ("Word", "Excel") or not text.strip():
        raise ValueError("请选择 Office 应用并核对草稿")
    with _lock:
        if guard is not None:
            guard()
        proc = subprocess.run(
            [os.path.join(os.environ["SystemRoot"],r"System32\WindowsPowerShell\v1.0\powershell.exe"),
             "-NoProfile","-NonInteractive","-STA","-Command",_SCRIPT],
            input=base64.b64encode(text.encode())+b"\n",capture_output=True,
            env={**os.environ,"EVA_OFFICE":kind,"EVA_PREVIEW":"keep" if keep else "close"},
            timeout=35,creationflags=subprocess.CREATE_NO_WINDOW)
        if proc.returncode or b"READ_OK" not in proc.stdout:
            raise ValueError("请确认应用已安装、已关闭且可正常启动，再重新预览")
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
