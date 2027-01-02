"""原生 Excel 普通数值格新副本，禁止公式与原文件修改。"""
import base64
from decimal import Decimal
import hashlib
import json
import os
from pathlib import Path
import subprocess
import tempfile
from file_copy_port import read_pinned
from office_preview import _lock
from xlsx_numeric_copy import NumericXlsxCopy, value

_SCRIPT = r"""
$ErrorActionPreference='Stop'
if(Get-Process -Name EXCEL -ErrorAction SilentlyContinue){exit 2}
$q=ConvertFrom-Json ([Text.Encoding]::UTF8.GetString([Convert]::FromBase64String([Console]::ReadLine())))
$app=New-Object -ComObject Excel.Application
$book=$null;$owned=0
$inv=[Globalization.CultureInfo]::InvariantCulture
try {
    Add-Type -TypeDefinition 'using System; using System.Runtime.InteropServices; public static class EvaExcelNative { [DllImport("user32.dll")] public static extern uint GetWindowThreadProcessId(IntPtr h, out uint p); }'
    $seen=@(Get-Process -Name EXCEL -ErrorAction SilentlyContinue)
    [uint32]$nativePid=0
    $null=[EvaExcelNative]::GetWindowThreadProcessId([IntPtr]$app.Hwnd,[ref]$nativePid)
    if($seen.Count -ne 1 -or $seen[0].Id -ne $nativePid -or $app.Visible -or $app.Workbooks.Count -ne 0){exit 3}
    $owned=$nativePid;$started=$seen[0].StartTime.ToUniversalTime().Ticks
    $app.AutomationSecurity=3;$app.DisplayAlerts=$false
    function CheckOwner($n){
        $p=@(Get-Process -Name EXCEL -ErrorAction SilentlyContinue)
        [uint32]$now=0
        $null=[EvaExcelNative]::GetWindowThreadProcessId([IntPtr]$app.Hwnd,[ref]$now)
        if($p.Count -ne 1 -or $p[0].Id -ne $owned -or $now -ne $owned -or $p[0].StartTime.ToUniversalTime().Ticks -ne $started -or $app.Visible -or $app.Workbooks.Count -ne $n){throw 'excel ownership changed'}
    }
    function CheckCell($readonly,$expected){
        CheckOwner 1
        if($book.FullName -cne $q.path -or $book.ReadOnly -ne $readonly -or !$book.Saved -or $book.Worksheets.Count -ne 1 -or $book.Sheets.Count -ne 1){throw 'excel book scope'}
        $ws=$book.Worksheets.Item(1)
        if($ws.Name -cne $q.sheet -or $ws.Visible -ne -1){throw 'excel sheet scope'}
        $cell=$ws.Range($q.cell)
        if($cell.Count -ne 1 -or $cell.Address($false,$false) -cne $q.cell -or $cell.HasFormula -ne $false -or $cell.NumberFormat -notin @('General','G/通用格式') -or $cell.Value2 -isnot [double]){throw 'excel literal numeric scope'}
        if($cell.Value2 -ne [double]::Parse($expected,$inv)){throw 'excel numeric readback mismatch'}
        $cell.Value2.ToString('G15',$inv)
    }
    function OpenBook($readonly){
        # UpdateLinks=0, AddToMru=false，严格输入包早已拒绝公式或外部关系。
        $app.Workbooks.Open($q.path,0,$readonly)
    }
    CheckOwner 0
    $book=OpenBook (!$q.write)
    $old=CheckCell (!$q.write) $q.old
    "NATIVE_READ:$old"
    if($q.write){
        CheckOwner 1
        $book.Worksheets.Item(1).Range($q.cell).Value2=[double]::Parse($q.new,$inv)
        CheckOwner 1
        $book.Save()
        $book.Close($false);$book=$null
        CheckOwner 0
        $book=OpenBook $true
        $after=CheckCell $true $q.new
        "NATIVE_READBACK:$after"
    }
    function Digest($path){
        $h=[Security.Cryptography.SHA256]::Create()
        $f=[IO.File]::Open($path,[IO.FileMode]::Open,[IO.FileAccess]::Read,[IO.FileShare]::ReadWrite)
        try { [BitConverter]::ToString($h.ComputeHash($f)).Replace('-','').ToLowerInvariant() }
        finally { $f.Dispose();$h.Dispose() }
    }
    $hash=Digest $q.path
    $book.Close($false);$book=$null
    CheckOwner 0
    if((Digest $q.path) -cne $hash){throw 'excel file changed after readback'}
    "NATIVE_HASH:$hash"
    "EXCEL_PID:$owned"
    "EXCEL_STARTED:$started"
    "EXCEL_VERSION:$($app.Version)"
} finally {
    if($owned -and $book -and $book.FullName -ceq $q.path){$book.Close($false)}
    if($owned -and !$app.Visible -and $app.Workbooks.Count -eq 0){$app.Quit()}
}
"""


def wait_owned_exit(pid, started):
    # Quit() 异步收尾；只等待本次已核PID退出，不终止任何进程、不重试启动。
    import ctypes as c
    from ctypes import wintypes as w
    k=c.WinDLL('kernel32',use_last_error=True)
    k.OpenProcess.argtypes=[w.DWORD,w.BOOL,w.DWORD];k.OpenProcess.restype=w.HANDLE
    k.WaitForSingleObject.argtypes=[w.HANDLE,w.DWORD];k.WaitForSingleObject.restype=w.DWORD
    k.CloseHandle.argtypes=[w.HANDLE];k.CloseHandle.restype=w.BOOL
    k.GetProcessTimes.argtypes=[w.HANDLE,c.POINTER(w.FILETIME),c.POINTER(w.FILETIME),c.POINTER(w.FILETIME),c.POINTER(w.FILETIME)]
    k.GetProcessTimes.restype=w.BOOL
    h=k.OpenProcess(0x00101000,False,pid)
    if not h:
        if c.get_last_error()==87:return
        raise ValueError("native_excel_exit_unverified")
    try:
        times=[w.FILETIME() for _ in range(4)]
        if not k.GetProcessTimes(h,*(c.byref(t) for t in times)):
            raise ValueError("native_excel_exit_identity")
        ticks=(times[0].dwHighDateTime<<32|times[0].dwLowDateTime)+504911232000000000
        if ticks!=started:raise ValueError("native_excel_exit_identity")
        if k.WaitForSingleObject(h,5000)!=0:raise ValueError("native_excel_still_running")
    finally:k.CloseHandle(h)


def semantic_cells(parsed):
    # Excel会重新序列化数值词面或共享字符串；比较整表语义，不忽略任何其他格。
    if parsed["omittedFormulas"] or parsed["omittedErrors"]:
        raise ValueError("native_excel_formula_or_error")
    return {c["cell"]:(c["valueType"],Decimal(c["quote"]) if c["valueType"]=="number_raw" else c["quote"]) for c in parsed["cells"]}


def native_roundtrip(raw, grant, cell, old, new, guard):
    guard()
    _,actual,before=value(raw,grant,cell,for_edit=False)
    if actual!=old or (new is not None and Decimal(old)==Decimal(new)):
        raise PermissionError("native_excel_source_or_same_value")
    with tempfile.TemporaryDirectory(prefix="eva-excel-native-") as stage:
        path=Path(stage)/"copy.xlsx";path.write_bytes(raw)
        payload=dict(path=str(path),sheet=grant["sheet"],cell=cell,old=old,new=new or "",write=new is not None)
        with _lock:
            guard()
            proc=subprocess.run([str(Path(os.environ["SystemRoot"])/"System32/WindowsPowerShell/v1.0/powershell.exe"),
                "-NoProfile","-NonInteractive","-STA","-Command",_SCRIPT],
                input=base64.b64encode(json.dumps(payload,ensure_ascii=False).encode())+b"\n",capture_output=True,
                timeout=35,creationflags=subprocess.CREATE_NO_WINDOW)
            guard()
            if proc.returncode:
                raise ValueError("native_excel_unverified")
            receipt={a.split(":",1)[0]:a.split(":",1)[1] for a in proc.stdout.decode("ascii","ignore").splitlines() if ":" in a}
            if not receipt.get("EXCEL_PID", "").isdigit() or not receipt.get("EXCEL_STARTED", "").isdigit():
                raise ValueError("native_excel_exit_identity")
            wait_owned_exit(int(receipt["EXCEL_PID"]),int(receipt["EXCEL_STARTED"]))
        guard()
        if (not receipt.get("EXCEL_PID","").isdigit() or not receipt.get("EXCEL_VERSION")
                or Decimal(receipt.get("NATIVE_READ","NaN"))!=Decimal(old)
                or (new is not None and Decimal(receipt.get("NATIVE_READBACK","NaN"))!=Decimal(new))):
            raise ValueError("native_excel_exact_readback")
        _,result=read_pinned(path.parent,path.name)
        if hashlib.sha256(result).hexdigest()!=receipt.get("NATIVE_HASH"):
            raise ValueError("native_excel_artifact_hash")
        if new is None:
            if result!=raw:raise ValueError("native_excel_read_modified")
        else:
            _,actual,after=value(result,grant,cell,for_edit=False)
            expected=semantic_cells(before);expected[cell]=("number_raw",Decimal(new))
            if Decimal(actual)!=Decimal(new) or semantic_cells(after)!=expected:
                raise ValueError("native_excel_other_cells_changed")
        guard()
        return result,receipt


class NativeExcelNumericCopy(NumericXlsxCopy):
    enable_flag="EVA_XLSX_NATIVE_NUMERIC_COPY"

    def __init__(self,owner,root,source,target,current,sheet,cell,new):
        super().__init__(owner,root,source,target,current,sheet,cell,new)
        instance,raw=self.read_source()
        if instance!=self.source_id or hashlib.sha256(raw).hexdigest()!=self.sha:
            raise PermissionError("source_changed")
        if Decimal(self.old)==Decimal(self.new):raise ValueError("native_excel_same_value")
        _,self.native_preview=native_roundtrip(raw,self.grant,self.cell,self.old,None,self.guard)

    def preview(self,owner):
        return dict(super().preview(owner),method="native_excel_numeric_copy",nativeReadback=True)

    def output_bytes(self,raw):
        result,self.native_commit=native_roundtrip(raw,self.grant,self.cell,self.old,self.new,self.guard)
        return result

    def confirm(self,owner,token):
        return dict(super().confirm(owner,token),method="native_excel_numeric_copy",nativeReadback=True)
