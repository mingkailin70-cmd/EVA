"""Read-only by default. Run only with a coordinated Dot input and fresh quota check."""
import argparse
from contextlib import closing
import ctypes as c
from ctypes import wintypes as w
import hashlib
import tempfile
import zipfile
import io
from contextlib import contextmanager
import json
import os
from pathlib import Path
import sqlite3
import subprocess as sp
import time
from urllib.request import build_opener, ProxyHandler

TREE = Path(__file__).resolve().parents[1]
ROOT = TREE.parents[1]
PYTHON = ROOT/"runtime/eva/Scripts/python.exe"
FROZEN = "bc636485f86d7cc082cecebecef66666b889669dbd68135705dbac3cc79dcfe4"
CLIENT = build_opener(ProxyHandler({}))


def require(value, reason):
    if not value:
        raise RuntimeError(reason)


def health():
    with CLIENT.open("http://127.0.0.1:38117/api/health", timeout=2) as response:
        data = json.load(response)
    model = data["models"]["deep"]
    require(model["ready"] and "IQ4_XS 32K" in model["name"]
            and data["modelMode"] == "warm", "model unavailable")
    return data


def idle(db):
    require(not db.execute("""SELECT EXISTS(SELECT 1 FROM project_index_jobs
        WHERE state IN ('accepted','reading','indexing'))""").fetchone()[0], "index active")
    require(not db.execute("""SELECT EXISTS(SELECT 1 FROM entries WHERE NOT done AND due IS NOT NULL
        AND (julianday(due) IS NULL OR julianday(due) BETWEEN julianday('now','-5 minutes')
        AND julianday('now','+10 minutes')))""").fetchone()[0], "near reminder")
    # Conservative across cadence and midnight, including deferred quiet delivery.
    require(not db.execute("""SELECT EXISTS(SELECT 1 FROM life_rules
        WHERE time(clock) IS NULL OR
        ((strftime('%s','2000-01-01 '||clock)-strftime('%s','2000-01-01 '||time('now','+8 hours'))
          +86700)%86400)<=900 OR
        (quiet AND time('now','+8 hours') BETWEEN '06:50:00' AND '07:05:00'))""").fetchone()[0],
        "near recurring reminder")


def powershell(script):
    return sp.check_output(["pwsh","-NoProfile","-NonInteractive","-Command",
                            "$ErrorActionPreference='Stop';"+script], cwd=ROOT,
                           timeout=8, text=True).strip()


CHECK = r"""
$n=@(Get-NetTCPConnection -LocalPort 38117)
$l=@($n | Where-Object State -eq Listen)
if($l.Count -ne 1 -or $l[0].LocalAddress -ne '127.0.0.1' -or
   @($n | Where-Object State -NotIn Listen,TimeWait,Closed).Count){throw 'busy'}
$m=@(Get-CimInstance Win32_Process -Filter "Name='strata-poly.exe'")
$s=Get-CimInstance Win32_Process -Filter "ProcessId=$($l[0].OwningProcess)"
if($m.Count -ne 1 -or $m[0].ParentProcessId -ne $s.ProcessId -or
   $m[0].ExecutablePath -ne 'D:\Desktop\agent\runtime\PolyStrata\strata-poly.exe' -or
   $s.CommandLine -notlike '*D:\Desktop\agent\runtime\eva\Scripts\python.exe*server.py*'){throw 'ownership'}
"$($s.ProcessId) $($m[0].ProcessId)"
"""


def preflight():
    require(ROOT == Path("D:/Desktop/agent") and not any(k.startswith("EVA_") for k in os.environ),
            "unexpected environment")
    seen = set()
    for _ in range(3):
        data = health()
        require(data["generation"] == {"phase":"idle","waiting":0}
                and data["semantic"] == "idle", "busy")
        seen.add(powershell(CHECK))
        with closing(sqlite3.connect((ROOT/"state/eva.sqlite3").as_uri()+"?mode=ro",
                                     uri=True, timeout=1)) as db:
            idle(db)
    require(len(seen)==1, "process changed")
    return seen.pop()


def restore():
    # A terminated job may still be releasing the model. Never launch a second one.
    powershell("""
    $limit=(Get-Date).AddSeconds(5)
    while(Get-Process -Name strata-poly -ErrorAction SilentlyContinue){
        if((Get-Date) -gt $limit){throw 'model still present'}
        Start-Sleep -Milliseconds 150
    }
    if(Get-NetTCPConnection -LocalPort 38117 -State Listen -ErrorAction SilentlyContinue){throw 'port occupied'}
    """)
    sp.run([PYTHON, ROOT/"launch.py", "--no-browser"], cwd=ROOT, timeout=18, check=True)
    end = time.monotonic()+32
    while True:
        try:
            health()
            print("production ready", powershell(CHECK), flush=True)
            return
        except (RuntimeError, OSError):
            if time.monotonic() >= end:
                raise
            time.sleep(0.5)


def guarded(args, timeout, cwd=TREE):
    # Windows job contains the suspended venv launcher and all descendants.
    import _winapi as win
    kernel = c.WinDLL("kernel32", use_last_error=True)
    kernel.CreateJobObjectW.restype = w.HANDLE
    job = w.HANDLE(kernel.CreateJobObjectW(None, None))
    require(job.value, "job creation failed")
    proc = thread = None
    try:
        # JOBOBJECT_EXTENDED_LIMIT_INFORMATION on Win64.
        require(c.sizeof(c.c_void_p)==8, "Win64 only")
        limits = c.create_string_buffer(144)
        w.DWORD.from_buffer(limits,16).value = 0x2000
        require(kernel.SetInformationJobObject(job,9,c.byref(limits),144), "job limits failed")
        proc, thread, _, _ = win.CreateProcess(str(PYTHON), sp.list2cmdline([str(PYTHON),*args]),
            None,None,False,win.CREATE_NO_WINDOW | 4,None,str(cwd),sp.STARTUPINFO())
        require(kernel.AssignProcessToJobObject(job,w.HANDLE(proc)), "job assignment failed")
        require(kernel.ResumeThread(w.HANDLE(thread))==1, "resume failed")
        if win.WaitForSingleObject(proc,int(timeout*1000)) != 0:
            raise TimeoutError("batch time limit")
        require(win.GetExitCodeProcess(proc)==0, "batch failed")
    finally:
        if proc:
            if win.WaitForSingleObject(proc,0) != 0:
                win.TerminateProcess(proc,1)
            win.CloseHandle(proc)
        if thread:
            win.CloseHandle(thread)
        kernel.CloseHandle(job)


@contextmanager
def candidate(revision=FROZEN):
    # Windows can drop empty values from the native environment after patch.dict.
    # Preserve the caller's full Git configuration including explicitly empty values.
    archive = sp.check_output(["git","archive","--format=zip",revision], cwd=TREE,
                              env=os.environ.copy(), timeout=20)
    with tempfile.TemporaryDirectory(dir=TREE.parent, prefix="eva-frozen-") as folder:
        with zipfile.ZipFile(io.BytesIO(archive)) as files:
            files.extractall(folder)
        yield Path(folder)


def run(source, digest, output):
    require(not output.exists() and output.parent.is_dir(), "need new output")
    with candidate() as folder:
        data = source.read_bytes()
        require(hashlib.sha256(data).hexdigest()==digest.lower(), "input mismatch")
        sealed = folder/"batch.jsonl"
        with sealed.open("xb") as f:
            f.write(data)
        del data
        guarded(["-B","-X","utf8","-c",
                 "from qa.blind_chat import *; import io, server; "
                 "Blind(Path('batch.jsonl'),io.StringIO())"],10,folder)
        execute(folder, sealed, output)


DEV_SCRIPT = "import sys; from qa.dev_session import run; run(*sys.argv[1:])"


def snapshot_summary(folder, directory, revision):
    # The matrix fingerprint includes product sources. Always validate inside the archive.
    with tempfile.TemporaryDirectory() as temp:
        report = Path(temp)/"summary.json"
        guarded(["-B","-X","utf8","-c",
                 "import json, sys; from pathlib import Path; from qa.dev_session import summary,plan; "
                 "result=summary(Path(sys.argv[1]),sys.argv[2]); "
                 "completed,matrix=plan(sys.argv[1],sys.argv[2]); "
                 "result['batch']=dict(followup_turns=len(completed)-result.get('length_controls',{}).get('attempted',0),selected=len(matrix.selected),"
                 "done=len(matrix.done),failed=len(getattr(matrix,'failed',())),"
                 "remaining=getattr(matrix,'remaining',len(matrix.selected)-len(matrix.done))); "
                 "Path(sys.argv[3]).write_text(json.dumps(result),encoding='utf8')",
                 str(directory),revision,str(report)],10,folder)
        data = json.loads(report.read_text("utf8"))
        require(data["revision"]==revision and type(data["finished"]) is bool,"invalid summary")
        return data


def development(resume=None, *, inspect_only=False, frozen=False, admit=None):
    if not inspect_only:
        require(not sp.check_output(["git","status","--porcelain"],cwd=TREE), "commit candidate first")
    revision = resume if resume is not None else sp.check_output(
        ["git","log","-1","--format=%H","--","*.py","web"],cwd=TREE,text=True).strip()
    require(len(revision)==len(FROZEN) and all(ch in "0123456789abcdef" for ch in revision),
            "need full candidate hash")
    directory = TREE/"qa"/"evidence"/"windows"/revision
    if resume is not None:
        if frozen:
            require(not directory.exists() and directory.resolve()==directory,
                    "existing or redirected frozen directory; inspect before resuming")
        else:
            require(directory.resolve()==directory and any(directory.glob("*.jsonl")),
                "no local development checkpoint")
        sp.run(["git","merge-base","--is-ancestor",revision,"HEAD"],cwd=TREE,check=True,timeout=10)
    with candidate(revision) as folder:
        before = snapshot_summary(folder,directory,revision)
        if inspect_only or before["finished"]:
            print(json.dumps(before,ensure_ascii=False))
            return
        guarded(["-B","-X","utf8","-c",
                 "import server; from pathlib import Path; "
                 "assert (Path.cwd().parents[1]/'models/IQ4_XS/tokenizer.json').is_file()"],10,folder)
        execute(folder,None,directory,revision=revision,admit=admit)
        print(json.dumps(snapshot_summary(folder,directory,revision),ensure_ascii=False))


def execute(folder, source, output, *, revision=None, p7=False, admit=None):
    # Candidate extraction, imports and the three service probes can take
    # seconds. Recheck user activity before committing to an interruption.
    from qa.p7_window import hardware_idle
    server, model = map(int, preflight().split())
    hardware_idle()
    if admit is not None:
        admit()
    start = time.monotonic()
    marker = ROOT/"state/stop-38117"
    with marker.open("xb"):
        pass
    try:
        powershell(f"""
        Wait-Process -Id {server},{model} -Timeout 5 -ErrorAction SilentlyContinue
        if(Get-Process -Id {server},{model} -ErrorAction SilentlyContinue){{throw 'still running'}}
        if(Get-Process -Name strata-poly -ErrorAction SilentlyContinue){{throw 'occupied'}}
        if(Get-NetTCPConnection -LocalPort 38117 -State Listen -ErrorAction SilentlyContinue){{throw 'listener'}}
        """)
        command = (["-c",DEV_SCRIPT,str(output),revision] if revision else
                   ["-m","qa.blind_chat",str(source),str(output)])
        if p7:
            command=["-m","qa.p7_window","--worker",str(output)]
        guarded(["-B","-X","utf8",*command],98,folder)
    finally:
        restore()
        print("window seconds",round(time.monotonic()-start,2))


@contextmanager
def exclusive(path):
    """Release automatically if a controller process exits."""
    import msvcrt
    path.parent.mkdir(parents=True,exist_ok=True)
    with path.open("a+b") as handle:
        handle.seek(0)
        try:
            msvcrt.locking(handle.fileno(),msvcrt.LK_NBLCK,1)
        except OSError as exc:
            raise RuntimeError("another model window is active") from exc
        try:
            yield
        finally:
            handle.seek(0)
            msvcrt.locking(handle.fileno(),msvcrt.LK_UNLCK,1)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    modes = parser.add_mutually_exclusive_group()
    modes.add_argument("--development",action="store_true")
    modes.add_argument("--frozen-development",metavar="FULL_HASH")
    modes.add_argument("--resume-development",metavar="FULL_HASH")
    modes.add_argument("--inspect-development",metavar="FULL_HASH")
    modes.add_argument("--run", nargs=3, metavar=("SOURCE","SHA256","OUTPUT"))
    args = parser.parse_args()
    if args.development or args.frozen_development is not None or args.run or args.resume_development is not None or args.inspect_development is not None:
        with exclusive(TREE/"state"/"qa-model-window.lock"):
            if args.frozen_development is not None:
                development(args.frozen_development, frozen=True)
            elif not args.run:
                inspect = args.inspect_development is not None
                development(args.inspect_development if inspect else args.resume_development, inspect_only=inspect)
            else:
                src, digest, dest = args.run
                run(Path(src).resolve(strict=True), digest, Path(dest).resolve())
    else:
        print("idle", preflight())
