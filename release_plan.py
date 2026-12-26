"""版本研究与周末提醒。网页内容不会转成模型指令或写入参数。"""
from contextlib import closing
from datetime import datetime, timedelta, timezone
import hashlib
import http.client
import json
import os
import re
import secrets
import shutil
import subprocess
import threading
import time

from engine import ASSETS
from research import network
from workflow import execute

BJ=timezone(timedelta(hours=8))
REPO="simplexai-labs/PolyStrata"
LOCK=threading.RLock()
JOBS={}


def release(route,guard):
    conn=http.client.HTTPSConnection("127.0.0.1",route[0],timeout=10)
    conn.set_tunnel("api.github.com",443)
    try:
        conn.connect()
        tls=conn.sock.version()
        guard()
        conn.request("GET","/repos/"+REPO+"/releases/latest",headers={"User-Agent":"EVA-local/1.9"})
        res=conn.getresponse()
        if res.status!=200 or res.headers.get_content_type()!="application/json":
            raise OSError("github")
        raw=res.read(1500001)
        guard()
        if len(raw)>1500000:
            raise ValueError("发布记录过大")
        data=json.loads(raw)
        tag=data["tag_name"]
        url="https://github.com/"+REPO+"/releases/tag/"+tag
        if (not re.fullmatch(r"v?\d[\w.\-]{1,64}",tag,re.ASCII) or data["html_url"]!=url
                or data["draft"] or data["prerelease"] or not data["body"].strip()):
            raise ValueError("发布记录不匹配")
        return dict(tag=tag,url=url,releaseId=data["id"],updated=data["updated_at"],
                    excerpt=data["body"][:480],sha256=hashlib.sha256(raw).hexdigest(),tls=tls)
    finally:
        conn.close()


def hardware():
    import winreg
    import ctypes
    with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE,r"HARDWARE\DESCRIPTION\System\CentralProcessor\0") as key:
        cpu=winreg.QueryValueEx(key,"ProcessorNameString")[0].strip()
    kb=ctypes.c_ulonglong()
    if not ctypes.windll.kernel32.GetPhysicallyInstalledSystemMemory(ctypes.byref(kb)):
        raise OSError("ram")
    exe=shutil.which("nvidia-smi.exe",path=os.path.join(os.environ["SystemRoot"],"System32"))
    if not exe:
        raise ValueError("未检测到 NVIDIA 系统工具")
    text=subprocess.check_output([exe,"--query-gpu=name,memory.total,compute_cap,driver_version",
                                  "--format=csv,noheader"],timeout=8,creationflags=subprocess.CREATE_NO_WINDOW)
    gpu,vram,cap,driver=map(str.strip,text.decode().splitlines()[0].split(","))
    build=json.loads((ASSETS/"runtime/PolyStrata/BUILD.json").read_text("utf8"))
    return dict(cpu=cpu,ramGiB=round(kb.value/1048576,1),gpu=gpu,vram=vram,driver=driver,
                arch=cap,installed=build["version"],covered=int(cap.replace(".","")) in build["archs"])


def assess(source,machine):
    same=source["tag"].lstrip("v")==machine["installed"].lstrip("v")
    return ("版本标签相同。" if same else "发布标签与本机不同。")+(
        "当前构建包含本机显卡架构。" if machine["covered"] else "当前构建未列出本机显卡架构。"
    )+"新包驱动要求、显存余量和实际速度仍需隔离验证，保留现有版本。"


def revision(db):
    return db.execute("SELECT rev FROM schedule_version WHERE id=1").fetchone()[0]


def weekend(db,now):
    for day in range(8):
        date=now+timedelta(days=day)
        if date.weekday()<5:
            continue
        for hour in (14,15,16,17,10,11):
            slot=date.replace(hour=hour,minute=0,second=0,microsecond=0)
            if slot<=now+timedelta(minutes=30):
                continue
            due=slot.astimezone(timezone.utc).isoformat()
            if not db.execute("SELECT 1 FROM entries WHERE kind='task' AND done=0 AND abs(julianday(due)-julianday(?))<0.04166667",(due,)).fetchone():
                return dict(due=due,local=slot.strftime("%Y-%m-%d %H:%M"),rev=revision(db))
    raise ValueError("周末无合适时段")


def run(p,owner,connect,infer):
    action=p.get("action")
    fields={"prepare":{"mode"},"confirm":{"id","mode"},"cancel":{"id","mode"},
            "commit":{"id","mode","preview"}}
    if not isinstance(action,str) or action not in fields or set(p)-{"session","action"}!=fields[action]:
        raise ValueError("任务参数不匹配")
    key=p.get("id")
    with LOCK:
        for k in list(JOBS):
            if JOBS[k]["end"]<=time.monotonic():
                del JOBS[k]
        if action=="prepare":
            mode=p.get("mode")
            if mode not in ("release","hardware","compare","weekend") or len(JOBS)>=32:
                raise ValueError("请选择任务")
            key=secrets.token_urlsafe(24)
            JOBS[key]=dict(owner=owner,mode=mode,end=time.monotonic()+120,state="ready",
                           route=None if mode=="hardware" else network())
            return dict(id=key,mode=mode)
        job=JOBS.get(key) if isinstance(key,str) else None
        if not job or job["owner"]!=owner or p["mode"]!=job["mode"]:
            raise ValueError("授权已失效")
        if action=="cancel":
            del JOBS[key]
            return dict(state="cancelled")
        mode=job["mode"]
        if action=="commit" and job["state"]=="preview" and p.get("preview")==job["preview"]:
            del JOBS[key]
            plan=job["preview"]
            with closing(connect()) as db,db:
                db.execute("BEGIN IMMEDIATE")
                if (time.monotonic()>=job["end"] or revision(db)!=plan["rev"]
                        or datetime.fromisoformat(plan["due"])<=datetime.now(BJ)):
                    raise ValueError("日程变化或预览已过期")
                if db.execute("SELECT 1 FROM entries WHERE kind='task' AND done=0 AND content=?",(plan["title"],)).fetchone():
                    raise ValueError("已有相同提醒")
                row=db.execute("INSERT INTO entries(kind,content,due) VALUES('task',?,?)",(plan["title"],plan["due"])).lastrowid
                if tuple(db.execute("SELECT content,due FROM entries WHERE id=?",(row,)).fetchone())!=(plan["title"],plan["due"]):
                    raise ValueError("读回失败")
            return dict(state="created",entry=row)
        if action!="confirm" or job["state"]!="ready" or p.get("mode")!=mode:
            raise ValueError("请核对任务范围")
        job["state"]="running"

    def guard():
        if job["route"] and network()!=job["route"]:
            raise ValueError("网络已变化，请重新确认")
        with LOCK:
            if JOBS.get(key) is not job or time.monotonic()>=job["end"]:
                raise ValueError("任务取消或超时")

    def preview(source,analysis):
        with closing(connect()) as db,db:
            db.execute("BEGIN")
            return dict(**weekend(db,datetime.now(BJ)),title="隔离测试 PolyStrata "+source["tag"])

    try:
        steps={}
        if mode!="hardware":
            steps["release.latest"]=([],lambda:release(job["route"],guard))
        if mode!="release":
            steps["device.summary"]=([],hardware)
        if mode in ("compare","weekend"):
            steps["release.compare"]=(["release.latest","device.summary"],assess)
        if mode=="weekend":
            steps["weekend.preview"]=(["release.latest","release.compare"],preview)
        out=execute(steps,infer,guard)
        with LOCK:
            guard()
            if mode=="weekend":
                job.update(state="preview",preview=out["results"]["weekend.preview"],end=time.monotonic()+300)
            return out
    finally:
        with LOCK:
            if job["state"]=="running":
                JOBS.pop(key,None)
