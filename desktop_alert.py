"""Opt-in local Windows notification. No private content goes into the OS banner."""
from contextlib import closing
from datetime import datetime, timezone, timedelta
import os,subprocess,threading,logging
from pathlib import Path

BJ=timezone(timedelta(hours=8))
POWERSHELL=Path(os.environ.get("SystemRoot",r"C:\Windows"))/"System32/WindowsPowerShell/v1.0/powershell.exe"
SCRIPT=r"""
$ErrorActionPreference="Stop"
Add-Type -AssemblyName System.Windows.Forms
Add-Type -AssemblyName System.Drawing
$icon=New-Object System.Windows.Forms.NotifyIcon
try {
  $icon.Icon=[System.Drawing.SystemIcons]::Information
  $icon.Text="EVA"
  $icon.Visible=$true
  $icon.ShowBalloonTip(6000,"EVA","有新提醒，请打开本机工作台查看。",[System.Windows.Forms.ToolTipIcon]::Info)
  $timer=[Diagnostics.Stopwatch]::StartNew()
  while($timer.Elapsed.TotalSeconds -lt 8) {
    [System.Windows.Forms.Application]::DoEvents()
    Start-Sleep -Milliseconds 150
  }
} finally {
  $icon.Visible=$false
  $icon.Dispose()
}
"""
_busy=threading.Lock()


def enabled(db):
    return bool(db.execute("SELECT 1 FROM life_settings WHERE name='desktop'").fetchone())


def configure(db,on,now):
    if type(on) is not bool:raise ValueError()
    if on:
        db.execute("INSERT OR IGNORE INTO life_settings VALUES('desktop',?)",(now.astimezone(timezone.utc).isoformat(),))
    else:
        db.execute("DELETE FROM life_settings WHERE name='desktop'")


def claim(connect,now):
    if not 7<=now.astimezone(BJ).hour<22:return False
    with closing(connect()) as db,db:
        if not enabled(db):return False
        db.execute("BEGIN IMMEDIATE")
        setting=db.execute("SELECT value FROM life_settings WHERE name='desktop'").fetchone()
        if not setting:return False
        low=max(setting[0],(now-timedelta(hours=24)).astimezone(timezone.utc).isoformat())
        high=now.astimezone(timezone.utc).isoformat()
        db.execute("""INSERT OR IGNORE INTO desktop_sent(entry,due)
            SELECT e.id,r.due FROM reminder_inbox r JOIN entries e ON r.entry_id=e.id AND e.due=r.due
            WHERE r.acknowledged=0 AND e.kind='task' AND e.done=0 AND r.due BETWEEN ? AND ?
            UNION ALL SELECT -i.id,i.delivery FROM life_inbox i JOIN life_rules lr ON lr.id=i.rule_id
            WHERE i.seen=0 AND i.delivery BETWEEN ? AND ?""",
            (low,high,low,high))
        return db.execute("SELECT changes()").fetchone()[0]>0


def banner(connect):
    try:
        with closing(connect()) as db:
            if not enabled(db):return
        subprocess.run([str(POWERSHELL),"-NoProfile","-NonInteractive","-Command",SCRIPT],
                       creationflags=subprocess.CREATE_NO_WINDOW,timeout=18,check=True,
                       stdin=subprocess.DEVNULL,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
    except (OSError,subprocess.SubprocessError):
        logging.warning('Desktop notification unavailable. Check EVA inbox.')
    finally:
        _busy.release()


def tick(connect):
    if not _busy.acquire(False):return
    try:
        if claim(connect,datetime.now(timezone.utc)):
            threading.Thread(target=banner,args=(connect,),daemon=True).start()
            return
    except Exception:
        logging.warning('Desktop notification skipped')
    _busy.release()
