"""Opt-in local Windows notification. No private content goes into the OS banner."""
from contextlib import closing
from datetime import datetime, timezone, timedelta
import os,subprocess,threading,logging,sqlite3
from pathlib import Path
from reminders import bind_due_comparison, UNREAD_TASK

BJ=timezone(timedelta(hours=8))
POWERSHELL=Path(os.environ.get("SystemRoot",r"C:\Windows"))/"System32/WindowsPowerShell/v1.0/powershell.exe"
SCRIPT=r"""
$ErrorActionPreference="Stop"
function InQuietHours {
  $at = [DateTimeOffset]::UtcNow.ToOffset([TimeSpan]::FromHours(8))
  return ($at.Hour -lt 7 -or $at.Hour -ge 22)
}
if (InQuietHours) { exit 75 }
Add-Type -AssemblyName System.Windows.Forms
Add-Type -AssemblyName System.Drawing
$icon=New-Object System.Windows.Forms.NotifyIcon
try {
  $icon.Icon=[System.Drawing.SystemIcons]::Information
  $icon.Text="EVA"
  if (InQuietHours) { exit 75 }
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


def claim_receipts(connect,now):
    # 领取关于本次新插入的回执，确认没有弹窗时可以退回。
    if not 7<=now.astimezone(BJ).hour<22:return []
    with closing(connect()) as db,db:
        if not enabled(db):return []
        db.execute("BEGIN IMMEDIATE")
        setting=db.execute("SELECT value FROM life_settings WHERE name='desktop'").fetchone()
        if not setting:return []
        low=max(setting[0],(now-timedelta(hours=24)).astimezone(timezone.utc).isoformat())
        high=now.astimezone(timezone.utc).isoformat()
        bind_due_comparison(db)
        return [tuple(r) for r in db.execute(f"""INSERT OR IGNORE INTO desktop_sent(entry,due)
            SELECT e.id,e.due FROM entries e WHERE {UNREAD_TASK}
              AND julianday(e.due) BETWEEN julianday(?) AND julianday(?)
              AND NOT EXISTS(SELECT 1 FROM desktop_sent s WHERE s.entry=e.id
                  AND same_reminder_due(s.due,e.due))
            UNION ALL SELECT -i.id,i.delivery FROM life_inbox i JOIN life_rules lr ON lr.id=i.rule_id
            WHERE i.seen=0 AND julianday(i.delivery) BETWEEN julianday(?) AND julianday(?)
            RETURNING entry,due""",(low,high,low,high))]


def claim(connect,now):
    return bool(claim_receipts(connect,now))


def defer(connect,receipts):
    with closing(connect()) as db,db:
        db.executemany("DELETE FROM desktop_sent WHERE entry=? AND due=?",receipts)


def has_unread_receipt(db,receipts):
    # 领取后用户可能已读、改期或取消规则；只为仍有效的收件箱条目调用桌面提示。
    bind_due_comparison(db)
    for entry,due in receipts:
        if entry>0:
            row=db.execute(f"""SELECT 1 FROM entries e WHERE e.id=? AND
                same_reminder_due(e.due,?) AND {UNREAD_TASK}""",(entry,due)).fetchone()
        else:
            row=db.execute("""SELECT 1 FROM life_inbox i JOIN life_rules r ON r.id=i.rule_id
                WHERE i.id=? AND i.delivery=? AND i.seen=0""",(-entry,due)).fetchone()
        if row:return True
    return False


def banner(connect,receipts):
    try:
        with closing(connect()) as db:
            on=enabled(db)
            unread=has_unread_receipt(db,receipts) if on else False
        if not on or not 7<=datetime.now(timezone.utc).astimezone(BJ).hour<22:
            defer(connect,receipts);return
        if not unread:return
        result=subprocess.run([str(POWERSHELL),"-NoProfile","-NonInteractive","-Command",SCRIPT],
                              creationflags=subprocess.CREATE_NO_WINDOW,timeout=18,check=False,
                              stdin=subprocess.DEVNULL,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
        # 75 只由展示前的静默时段检查返回；其他不明失败保留回执，避免重复通知。
        if result.returncode==75:defer(connect,receipts)
        else:result.check_returncode()
    except (OSError,subprocess.SubprocessError,sqlite3.Error):
        logging.warning('Desktop notification unavailable. Check EVA inbox.')
    finally:
        _busy.release()


def tick(connect):
    if not _busy.acquire(False):return
    try:
        receipts=claim_receipts(connect,datetime.now(timezone.utc))
        if receipts:
            threading.Thread(target=banner,args=(connect,receipts),daemon=True).start()
            return
    except Exception:
        logging.warning('Desktop notification skipped')
    _busy.release()
