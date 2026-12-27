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
$excelRows=$env:EVA_EXCEL_ROWS -eq '1'
$excelTable=$env:EVA_EXCEL_TABLE -eq '1'
$name=if($kind -eq 'PowerPoint'){'POWERPNT'}elseif($word){'WINWORD'}else{'EXCEL'}
if(Get-Process -Name $name -ErrorAction SilentlyContinue){exit 2}
$text=[Text.Encoding]::UTF8.GetString([Convert]::FromBase64String([Console]::ReadLine()))
function CheckRows($book,$lines){
  $sheet=$book.Worksheets.Item(1)
  for($i=0;$i -lt $lines.Length;$i++){
    $cell=$sheet.Cells.Item($i+1,1)
    if($cell.HasFormula){throw 'formula refused'}
    $actual=$cell.Value2
    if($null -eq $actual){$actual=''}
    if($actual -isnot [string] -or !$actual.Equals($lines[$i])){throw 'row readback mismatch'}
  }
}
$lines=if($excelRows){,$text.Split([char]10)}else{$null}
# 结构化摘录逐格当作文本，绝不计算网页内容。
$table=if($excelTable){,(ConvertFrom-Json -InputObject $text)}else{$null}
function CheckTable($book,$rows){
  if($book.Worksheets.Count -ne 1){throw 'sheet count mismatch'}
  $sheet=$book.Worksheets.Item(1)
  if($sheet.Name -ne 'Excerpts'){throw 'sheet name mismatch'}
  if($sheet.UsedRange.Rows.Count -ne $rows.Count -or $sheet.UsedRange.Columns.Count -ne 3){throw 'shape mismatch'}
  for($i=0;$i -lt $rows.Count;$i++){
    for($j=0;$j -lt 3;$j++){
      $cell=$sheet.Cells.Item($i+1,$j+1)
      $actual=$cell.Value2
      if($cell.HasFormula -or $cell.NumberFormat -ne '@' -or $actual -isnot [string] -or !$actual.Equals($rows[$i][$j])){throw 'table cell mismatch'}
    }
  }
}
# 对排他新工作簿：再次检查 Excel 进程，并仅使用刚创建的实例。
if($excelTable -and (Get-Process -Name EXCEL -ErrorAction SilentlyContinue)){exit 2}
$app=New-Object -ComObject ($kind+'.Application')
$ownedExcel=0
if($excelTable){
  Add-Type -TypeDefinition 'using System; using System.Runtime.InteropServices; public static class EvaExcelPid { [DllImport("user32.dll")] public static extern uint GetWindowThreadProcessId(IntPtr h, out uint p); }'
  [uint32]$appPid=0
  $null=[EvaExcelPid]::GetWindowThreadProcessId([IntPtr]$app.Hwnd,[ref]$appPid)
  $observed=@(Get-Process -Name EXCEL -ErrorAction SilentlyContinue)
  if(!$appPid -or $observed.Count -ne 1 -or $observed[0].Id -ne $appPid -or $app.Visible -or $app.Workbooks.Count -ne 0){exit 3}
  $ownedExcel=$appPid
}
function CheckExcelOwner($expected){
  if(!$excelTable){return}
  $seen=@(Get-Process -Name EXCEL -ErrorAction SilentlyContinue)
  if($seen.Count -ne 1 -or $seen[0].Id -ne $ownedExcel -or $app.Visible -or $app.Workbooks.Count -ne $expected){throw 'Excel ownership changed'}
}
$doc=$null
if($kind -eq 'PowerPoint'){
  $docs=$app.Presentations
  if(!$env:EVA_STAGE -or $docs.Count -ne 0 -or $app.Visible){exit 3}
  try {
    $base=Join-Path $env:EVA_STAGE 'blank.pptx'
    $copy=Join-Path $env:EVA_STAGE 'copy.pptx'
    $doc=$docs.Add(0)
    $null=$doc.Slides.Add(1,12)
    $doc.SaveAs($base,24)
    $doc.Close()
    $doc=$null
    $sha=Digest $base
    [IO.File]::Copy($base,$copy,$false)
    $doc=$docs.Open($copy,0,0,0)
    $pieces=@([regex]::Matches($text,'(?s).{1,380}(?![\uDC00-\uDFFF])'))
    for($i=1;$i -le $pieces.Count;$i++){
      if($i -gt 1){$null=$doc.Slides.Add($i,12)}
      $box=$doc.Slides.Item($i).Shapes.AddTextbox(1,28,28,$doc.PageSetup.SlideWidth-56,$doc.PageSetup.SlideHeight-56)
      $box.TextFrame.WordWrap=-1
      $box.TextFrame.TextRange.Text=$pieces[$i-1].Value.Replace("`n","`r")
      $box.TextFrame.TextRange.Font.Size=15
      $box.TextFrame2.AutoSize=2
    }
    $doc.Save()
    $doc.Close()
    $doc=$null
    $doc=$docs.Open($copy,-1,0,0)
    if($doc.Slides.Count -ne $pieces.Count){exit 9}
    $value=''
    foreach($slide in $doc.Slides){
      if($slide.Shapes.Count -ne 1){exit 9}
      $value+=$slide.Shapes.Item(1).TextFrame.TextRange.Text.Replace("`r","`n")
    }
    if(!$value.Equals($text) -or (Digest $base) -ne $sha){exit 9}
    "COPY_OK:$sha"
    "READ_OK"
  } finally {
    if($doc){$doc.Saved=-1;$doc.Close()}
    if(!$app.Visible -and $docs.Count -eq 0){$app.Quit()}
  }
  exit 0
}
try {
  $docs=if($word){,$app.Documents}else{,$app.Workbooks}
  if($docs.Count -ne 0 -or $app.Visible){exit 3}
  CheckExcelOwner 0
  $doc=$docs.Add()
  CheckExcelOwner 1
  if($env:EVA_STAGE){
    $ext=if($word){'.docx'}else{'.xlsx'}
    $base=Join-Path $env:EVA_STAGE ('blank'+$ext)
    $copy=Join-Path $env:EVA_STAGE ('copy'+$ext)
    CheckExcelOwner 1
    if($word){$doc.SaveAs2($base,12)}else{$doc.SaveAs($base,51)}
    $doc.Close($false)
    $doc=$null
    $sha=(Digest $base)
    [IO.File]::Copy($base,$copy,$false)
    CheckExcelOwner 0
    $doc=$docs.Open($copy)
    CheckExcelOwner 1
  }
  if($word){
    if($doc.Content.Text -ne "`r"){exit 4}
    $doc.Content.Text=$text.Replace("`n","`r")
    $raw=$doc.Content.Text
    if(!$raw.EndsWith("`r")){exit 6}
    $value=$raw.Substring(0,$raw.Length-1).Replace("`r","`n")
  }elseif($excelTable){
    # 默认新工作簿必须只有一个空工作表；不编辑其他工作簿。
    if($doc.Worksheets.Count -ne 1){exit 4}
    $sheet=$doc.Worksheets.Item(1)
    $sheet.Name='Excerpts'
    $range=$sheet.Range('A1',('C'+$table.Count))
    $range.NumberFormat='@'
    $range.WrapText=$true
    $sheet.Columns.Item(1).ColumnWidth=25
    $sheet.Columns.Item(2).ColumnWidth=45
    $sheet.Columns.Item(3).ColumnWidth=80
    for($i=0;$i -lt $table.Count;$i++){
      for($j=0;$j -lt 3;$j++){
        $cell=$sheet.Cells.Item($i+1,$j+1)
        if($null -ne $cell.Value2){exit 4}
        $cell.Value2=[string]$table[$i][$j]
      }
    }
    CheckExcelOwner 1
    CheckTable $doc $table
    $value=$text
  }elseif($excelRows){
    $sheet=$doc.Worksheets.Item(1)
    $sheet.Name='Excerpts'
    $range=$sheet.Range('A1',('A'+$lines.Length))
    $range.NumberFormat='@'
    $range.WrapText=$true
    $sheet.Columns.Item(1).ColumnWidth=90
    for($i=0;$i -lt $lines.Length;$i++){
      $cell=$sheet.Cells.Item($i+1,1)
      if($null -ne $cell.Value2){exit 4}
      $cell.Value2=$lines[$i]
    }
    CheckRows $doc $lines
    $value=$text
  }else{
    $cell=$doc.Worksheets.Item(1).Range('A1')
    if($null -ne $cell.Value2){exit 4}
    $cell.NumberFormat='@'
    $cell.Value2=$text
    if($cell.HasFormula){exit 5}
    $value=$cell.Value2
  }
  if(($word -and !$value.Equals($text)) -or (!$word -and $value -cne $text)){exit 6}
  if($env:EVA_STAGE){
    CheckExcelOwner 1
    $doc.Save()
    $doc.Close($false)
    $doc=$null
    CheckExcelOwner 0
    $doc=$docs.Open($copy,$false,$true)
    CheckExcelOwner 1
    if(!$doc.ReadOnly){exit 7}
    if($word){
      $raw=$doc.Content.Text
      if(!$raw.EndsWith("`r")){exit 8}
      $value=$raw.Substring(0,$raw.Length-1).Replace("`r","`n")
    }elseif($excelTable){
      CheckTable $doc $table
      CheckExcelOwner 1
      $value=$text
      "TABLE_OK:$($table.Count):3"
    }elseif($excelRows){
      CheckRows $doc $lines
      $value=$text
      "ROWS_OK:$($lines.Length)"
    }else{
      $cell=$doc.Worksheets.Item(1).Range('A1')
      if($cell.HasFormula){exit 8}
      $value=$cell.Value2
    }
    if(($word -and !$value.Equals($text)) -or (!$word -and $value -cne $text) -or (Digest $base) -ne $sha){exit 9}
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
  if($excelTable){
    if(!$app.Visible -and $ownedExcel -and (Get-Process -Id $ownedExcel -ErrorAction SilentlyContinue)){
      if($null -ne $doc -and $docs.Count -eq 1){$doc.Close($false)}
      if($docs.Count -eq 0){$app.Quit()}
    }
  }else{
    if($null -ne $doc){$doc.Close($false)}
    if(!$app.Visible -and $docs.Count -eq 0){$app.Quit()}
  }
}
"""


def rows_count(text):
    # Exact source lines, including empty lines; bound Excel UTF-16 input before COM.
    if type(text) is not str or not text.strip() or "\r" in text or "\0" in text:
        raise ValueError("excel_rows_text")
    lines=text.split("\n")
    if not 1<=len(lines)<=256 or len(text.encode("utf-16-le"))//2>32767 or any(len(line.encode("utf-16-le"))//2>4096 for line in lines):
        raise ValueError("excel_rows_bound")
    return len(lines)


def table_count(text):
    import json
    if type(text) is not str or len(text.encode("utf-16-le"))//2 > 65536:
        raise ValueError("excel_table_bound")
    rows=json.loads(text)
    if type(rows) is not list or not 2<=len(rows)<=65 or rows[0]!=["Query","Source URL","Excerpt"]:
        raise ValueError("excel_table_shape")
    if any(type(row) is not list or len(row)!=3 or any(type(cell) is not str or not cell or "\r" in cell or "\0" in cell or len(cell.encode("utf-16-le"))//2>4096 for cell in row) for row in rows):
        raise ValueError("excel_table_cell")
    return len(rows)


def deliver(kind, text, keep, *, guard=None, stage=None):
    import base64
    if (kind not in ("Word", "Excel") and not (kind in ("PowerPoint","ExcelRows","ExcelTable") and stage and not keep)) or not text.strip():
        raise ValueError("请选择 Office 应用并核对草稿")
    if kind=="ExcelRows":
        rows_count(text)
    if kind=="ExcelTable":
        table_count(text)
    with _lock:
        if guard is not None:
            guard()
        proc = subprocess.run(
            [os.path.join(os.environ["SystemRoot"],r"System32\WindowsPowerShell\v1.0\powershell.exe"),
             "-NoProfile","-NonInteractive","-STA","-Command",_SCRIPT],
            input=base64.b64encode(text.encode())+b"\n",capture_output=True,
            env={**os.environ,"EVA_STAGE":str(stage or ""),"EVA_OFFICE":"Excel" if kind in ("ExcelRows","ExcelTable") else kind,"EVA_EXCEL_ROWS":"1" if kind=="ExcelRows" else "", "EVA_EXCEL_TABLE":"1" if kind=="ExcelTable" else "","EVA_PREVIEW":"keep" if keep else "close"},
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
    if kind not in ("Word","Excel","PowerPoint","ExcelRows","ExcelTable"):
        raise PreviewUnavailable()
    suffix = {"Word":".docx","Excel":".xlsx","ExcelRows":".xlsx","ExcelTable":".xlsx","PowerPoint":".pptx"}[kind]
    try:
        rows=rows_count(text) if kind=="ExcelRows" else table_count(text) if kind=="ExcelTable" else None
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
            if kind=="ExcelRows" and f"ROWS_OK:{rows}".encode() not in receipt.splitlines():
                raise PreviewUnavailable()
            if kind=="ExcelTable" and f"TABLE_OK:{rows}:3".encode() not in receipt.splitlines():
                raise PreviewUnavailable()
            digest = hashlib.sha256(copy.read_bytes()).hexdigest()
            target = output_root(root) / ("EVA-" + secrets.token_hex(12) + suffix)
            guard()
            # Windows 同卷改名，目标已存在时失败，绝不替换。
            copy.rename(target)
            result=dict(state="saved", application=kind, filename=target.name,
                        sha256=digest, original_sha256=before)
            if rows is not None:result["rows"]=rows
            if kind=="ExcelTable":result["columns"]=3
            return result
    except PermissionError:
        raise
    except (ValueError, OSError, subprocess.TimeoutExpired) as exc:
        raise PreviewUnavailable() from exc
