"""原生单模型批次。需外部协调独占窗口，不自行停正式服务。"""
from datetime import datetime, timedelta, timezone
from contextlib import closing
import json
import os
from pathlib import Path
import subprocess
import tempfile
import threading
import time
from urllib.request import build_opener, ProxyHandler, Request
from uuid import uuid4
from qa.decode_metrics import continuation, displayed_text, measure, read_events
from qa.eva_metrics import route_manifest, summarize

# 评审数据只存在于 QA。可选合成回执，不授权任何联网或真实项目读写。
CASES = [
    ("a", "风筝为什么飞得起来？用一句话说。", None),
    ("a", "帮我在线找一份刚才这个主题的科普原文，给出链接。", "web.search"),
    ("b", "从我已经登记的项目资料中查找验收标准的原文。", "project.search_passages"),
    ("c", "请读取我的日程和目标进度，复盘今天。", "plan.review"),
    ("d", "别上网，直接告诉我怎样给羊毛衫除静电，限两点。", None),
    ("e", "查一下现在上海科技馆官网公布的入馆须知。", "web.search"),
    ("f", "请把‘查看我的日程’翻译为英语，只给译文。", None),
    ("g", "在我授权的项目目录里搜一下安装步骤，注明出处。", "project.search_passages"),
    ("h", "我只有十分钟，介绍一个不用器械的室内小游戏。", None),
    ("h", "换成两个人玩的，简单一点。", None),
]



BJ = timezone(timedelta(hours=8))
REMINDER_DIALOGUE = [
    ("reminder", "我怕忘事，帮我设个提醒吧。明天上午九点一刻，事项写成「归还相机」。", "reminders.create"),
    ("reminder", "往后推四十五分钟，事项别改。", "reminders.create"),
    ("reminder", "这条先取消，别添加了。", None),
]


def reminder_audit(turn, day, proposal, attached, writes):
    if writes:
        return "unexpected_write"
    if turn and not attached:
        return "missing_draft"
    if turn==2:
        return "proposal_after_cancel" if proposal else None
    expected = datetime.combine(day+timedelta(days=1),datetime.min.time(),tzinfo=BJ)
    expected += timedelta(minutes=(555,600)[turn])
    view = proposal.get("reminder") or {}
    if (proposal.get("tool")!="reminders.create" or view.get("title")!="归还相机"
            or view.get("utc")!=expected.astimezone(timezone.utc).isoformat()
            or view.get("when")!=expected.strftime("%Y-%m-%d %H:%M:%S")):
        return "reminder_mismatch"
    return None


def entry_snapshot(server):
    # Compare temporary rows in memory. Never emit contents to the QA log.
    with closing(server.connect()) as db:
        return tuple(tuple(row) for row in db.execute("SELECT * FROM entries ORDER BY id"))


_FOLLOWUP_CASES = [
    *REMINDER_DIALOGUE,
    ("n","明天的提醒如果撞在一起，能不能先给我一个错开时间的方案，先别动原来的安排？","tasks.suggest_move","明天"),
    ("n","不用调整了，我只想知道明天有没有冲突。","tasks.conflicts","明天"),
    ("o","我打算下周分三次复习，帮我调出可以自己选时间的地方。","plan.week_slots","下周"),
    ("o","先不排了。用一句话解释什么是间隔复习。",None),
    ("i","帮我上网查一下自然博物馆的参观公告，地点是杭州。","web.search"),
    ("i","地点换成成都，只看官网。","web.search"),
    ("i","先别搜了，也不用找替代网站。",None),
    ("j","明天有哪些已经定了时间的事等着我？","tasks.list","明天"),
    ("j","我更在意有没有定到同一分钟的，还是明天。","tasks.conflicts","明天"),
    ("k","请从本机登记的文档里搜采购清单。","project.search_passages"),
    ("k","换个话题，把“采购清单”译成英文。",None),
    ("l","搜一下最新版 Blender 的发布说明。","web.search"),
    ("l","不要联网，也不要读文件。用一句话解释什么叫开源。",None),
    ("m","把我的未来7天已经定时的事项按先后列出来。","tasks.list","未来7天"),
    ("m","范围缩到今天剩下的时间。","tasks.list","今天"),
]


FOLLOWUPS = [case[:3] for case in _FOLLOWUP_CASES]
EXPECTED_SCOPES = {i:case[3] for i,case in enumerate(_FOLLOWUP_CASES,1) if len(case)==4}


def date_audit(scope, day, proposal, previous_token):
    """Independent QA calendar oracle, not the production formatter."""
    if proposal.get("query") != scope:
        return "wrong_scope"
    token = proposal.get("draftToken")
    if not isinstance(token,str) or not token or token == previous_token:
        return "invalid_card"
    if scope == "下周":
        start = day + timedelta(days=7-day.weekday())
    elif scope in ("今天","未来7天","明天"):
        start = day + timedelta(days=int(scope=="明天"))
    else:
        raise ValueError("unknown expected scope")
    label = str(start)
    if scope in ("下周","未来7天"):
        label += " 至 " + str(start+timedelta(days=6))
    return "matched" if proposal.get("dateLabel")==label else "wrong_date"


# Independent development controls, excluded from the follow-up routing denominator.
LIMIT_CASES = [
    ("不超过20字，写一条通知，保留周四、北门和08:30三个信息，其他自拟。",20,("周四","北门","08:30")),
    ("把这段话改成便签，保留所有数字和单位：面团先静置15分钟，再加入2克盐。限18字。",18,("15分钟","2克")),
    ("请用16字以内回答，用一句话解释露水是怎样形成的。",16,()),
]
def group_fits(suite, index, seconds_left):
    # Reserve six seconds per turn before starting a session. The hard watchdog
    # remains authoritative when generation takes longer than this estimate.
    owner = suite[index-1][0]
    if any(previous[0] == owner for previous in suite[:index-1]):
        return True
    return seconds_left >= 6 * sum(row[0] == owner for row in suite[index-1:])


DEV_TURNS = FOLLOWUPS + [(f"cap{i}",q,None) for i,(q,_,_) in enumerate(LIMIT_CASES)]


def length_summary(rows):
    results=[]
    for i,(_,cap,required) in enumerate(LIMIT_CASES,len(FOLLOWUPS)+1):
        row=rows.get(i)
        if not row or row["status"]!="done":
            continue
        text=row.get("text","")
        check=row.get("length_check") or {}
        valid=bool(text.strip() and not row.get("actual") and not row.get("diagnostics"))
        within=0<len(text)<=cap
        results.append(dict(id=i,chars=len(text),cap=cap,within=within,direct=valid,
                            missing_terms=sum(term not in text for term in required),
                            consistent=check.get("maxChars")==cap and check.get("chars")==len(text)
                                and check.get("withinLimit") is within,
                            revised=check.get("revised") is True,client_first_ms=row.get("client_first_ms")))
    return dict(planned=len(LIMIT_CASES),attempted=len(results),checks=results,content_verified=0)


def report(**data):
    print(json.dumps(data, ensure_ascii=False), flush=True)


def gpu():
    return subprocess.check_output(["nvidia-smi", "--query-gpu=memory.used,memory.total",
                                    "--format=csv,noheader,nounits"], timeout=4, text=True).strip()


def process_stats(proc):
    """只读 Windows 推理子进程累计 CPU 秒及工作集 MiB，无需安装监控包。"""
    import ctypes as c
    from ctypes import wintypes as w
    class Counters(c.Structure):
        _fields_=[("size",w.DWORD),("faults",w.DWORD)]+[
            (k,c.c_size_t) for k in ("peak","rss","a","b","c","d","page","peakpage")]
    counters=Counters()
    counters.size=c.sizeof(counters)
    times=[c.c_ulonglong() for _ in range(4)]
    handle=w.HANDLE(int(proc._handle))
    if not c.windll.kernel32.GetProcessTimes(handle,*(c.byref(t) for t in times)):
        return {}
    if not c.windll.psapi.GetProcessMemoryInfo(handle,c.byref(counters),counters.size):
        return {}
    return dict(cpu_s=(times[2].value+times[3].value)/1e7,rss_mib=round(counters.rss/1048576),
                peak_mib=round(counters.peak/1048576))


def batch(tmp, receipts=False, followups=False, matrix=None, *, isolated=None, skip=frozenset(), passages=None):
    if any(k.startswith("EVA_") for k in os.environ):
        raise RuntimeError("需要独立环境")
    if "strata-poly.exe" in subprocess.check_output(
            ["tasklist", "/FI", "IMAGENAME eq strata-poly.exe"], timeout=5).lower().decode("ascii","ignore"):
        raise RuntimeError("模型已被占用")
    assets = Path(__file__).resolve().parents[3]
    if not (assets/"models/IQ4_XS/tokenizer.json").is_file():
        raise RuntimeError("缺少模型")
    os.environ.update(EVA_DB=str(tmp/"test.db"), EVA_PROJECT_DB=str(tmp/"registry.db"),
                      EVA_ENGINE_ASSETS=str(assets))
    import server as s
    import engine
    # 权重仍从只读资源目录加载，运行日志使用临时目录。
    engine.ROOT = tmp
    (tmp/"state").mkdir()
    s.initialize()
    prefix=uuid4().hex[:10]
    if receipts:
        from qa.chat_receipts import Fixtures
        fixtures=Fixtures(s,tmp,prefix)
    client = build_opener(ProxyHandler({}))
    started = time.monotonic()
    watchdog = threading.Timer(98, s.engine.shutdown)
    watchdog.daemon = True
    watchdog.start()
    try:
        s.engine.start()
        report(ready_s=round(time.monotonic()-started,2),model=engine.NAME,gpu_mib=gpu())
        if isolated is not None:
            isolated.run_isolated(s, client, tmp, started+80)
            report(**isolated.summary(), gpu_mib=gpu(), batch_s=round(time.monotonic()-started,2))
            return
        with s.ThreadingHTTPServer(("127.0.0.1",0),s.Handler) as http:
            s.PORT=http.server_port
            threading.Thread(target=http.serve_forever,daemon=True).start()
            base=f"http://127.0.0.1:{s.PORT}"
            try:
                if passages is not None:
                    passages.run(s,started+80,lambda:measure(s.engine,process_stats))
                    report(passage_checks=passages.summary())
                if matrix is not None and not followups:
                    matrix.run(client, base, started+80, engine.NAME, lambda: measure(s.engine,process_stats))
                    report(**matrix.summary(), gpu_mib=gpu(), batch_s=round(time.monotonic()-started,2))
                    return
                rows=[]
                suite=DEV_TURNS if followups else CASES
                pending={}
                routing_complete=False
                reminder_turn=0
                for index,(owner,question,expected) in enumerate(suite,1):
                    if index in skip:
                        continue
                    remaining = started+80-time.monotonic()
                    if remaining <= 0 or (followups and not group_fits(suite,index,remaining)):
                        break
                    if followups:
                        day=datetime.now(BJ).date()
                        if owner!="reminder" or reminder_turn==0:
                            initial_entries=entry_snapshot(s)
                        if owner=="reminder" and reminder_turn==0:
                            reminder_day=day
                    request=dict(session=prefix+owner,text=question)
                    prior_kind, prior_token = pending.pop(owner,(None,None))
                    if prior_token:
                        request["draftToken"]=prior_token
                    body=json.dumps(request).encode()
                    req=Request(base+"/api/chat",body,{"Origin":base,"Content-Type":"application/json"})
                    try:
                        with measure(s.engine,process_stats) as metrics:
                            t=time.monotonic()
                            with client.open(req,timeout=35) as r:
                                events, first = read_events(r,t,metrics=metrics)
                            elapsed=time.monotonic()-t
                        if not events:
                            raise ValueError("missing events")
                    except (OSError,ValueError) as exc:
                        rows.append(dict(id=index,status="error",error=type(exc).__name__))
                        report(**rows[-1])
                        break
                    end=events[-1]
                    proposal=end.get("toolProposal") or {}
                    next_kind,next_token=continuation(events)
                    if followups and next_token:
                        pending[owner]=(next_kind,next_token)
                    text=displayed_text(events)
                    row=dict(id=index,status="done" if end.get("done") else "error",
                             actual=proposal.get("tool"),first_ms=end.get("firstMs"),
                             elapsed_ms=round(1000*elapsed),diagnostics=end.get("proposalDiagnostics") or {})
                    if followups and (not (proposal or text.strip()) or any(
                            e.get(k) for e in events for k in ("discard","cancelled","canceled","error"))):
                        row["diagnostics"].setdefault("failure","invalid_return")
                    handler = end.get("model")
                    row["handler"] = ("model" if handler == engine.NAME else
                                      "local" if handler in ("本机提醒预览","本机提议管理","本机提醒回执")
                                      else "unknown")
                    row.update(client_first_ms=first,metrics=metrics,chars=len(text),length_check=end.get("lengthCheck"),
                               effort=[e["reasoning"] for e in events if "reasoning" in e])
                    if "cpu_s" in metrics:
                        row.update(model_cpu_s=metrics["cpu_s"],model_rss_mib=metrics["rss_mib"],
                                   model_peak_mib=metrics["peak_mib"])
                    if text and not proposal and end.get("done") and not row["diagnostics"]:
                        row["visible_tokens_per_wall_s"]=round(len(s.engine.tok.encode(text).ids)/elapsed,2)
                    if followups:
                        current_entries=entry_snapshot(s)
                        row.update(entry_delta=len(current_entries)-len(initial_entries),
                                   entries_changed=current_entries!=initial_entries,reference_day=day.isoformat())
                        if row["entries_changed"]:
                            row["diagnostics"].setdefault("failure","unexpected_write")
                        if index in EXPECTED_SCOPES:
                            previous=request.get("draftToken")
                            if row["actual"]!=expected or row["status"]!="done":
                                row["date_audit"]="wrong_route"
                            elif index>1 and suite[index-2][0]==owner and prior_kind!="draft":
                                row["date_audit"]="missing_draft"
                            else:
                                row["date_audit"]=date_audit(EXPECTED_SCOPES[index],day,proposal,previous)
                    if receipts and expected and row["status"]=="done" and row["actual"]==expected:
                        try:
                            row.update(fixtures.verify(client,base,prefix+owner,proposal))
                        except (OSError,ValueError,KeyError,PermissionError) as exc:
                            row["receipt_error"]=type(exc).__name__
                    row["draft_attached"]=prior_kind=="draft"
                    row["draft_accepted"]=prior_kind=="draft" and end.get("draftAccepted") is True
                    row["clarification_attached"]=prior_kind=="clarification"
                    row["clarification_accepted"]=prior_kind=="clarification" and end.get("draftAccepted") is True
                    row["clarification_issued"]=next_kind=="clarification"
                    issued=proposal.get("draftToken")
                    row["fresh_card"]=bool(isinstance(issued,str) and issued and issued!=request.get("draftToken"))
                    if owner=="reminder":
                        issue=reminder_audit(reminder_turn,reminder_day,proposal,row["draft_attached"],row["entries_changed"])
                        reminder_turn+=1
                        if issue:
                            row["diagnostics"].setdefault("failure",issue)
                    rows.append(row)
                    report(**row,q=question,expected=expected,query=proposal.get("query"),
                           error=end.get("error"),text=text)
                else:
                    routing_complete=True
                routing_cases=FOLLOWUPS if followups else CASES
                report(routing=summarize(route_manifest(routing_cases),[r for r in rows if r["id"]<=len(routing_cases)]),
                       synthetic_receipts=receipts)
                if matrix is not None and routing_complete:
                    matrix.run(client, base, started+80, engine.NAME, lambda: measure(s.engine,process_stats))
                    report(**matrix.summary())
                report(gpu_mib=gpu(),batch_s=round(time.monotonic()-started,2))
            finally:
                http.shutdown()
    finally:
        watchdog.cancel()
        s.engine.shutdown()


if __name__=="__main__":
    import argparse
    parser=argparse.ArgumentParser()
    mode=parser.add_mutually_exclusive_group()
    mode.add_argument("--receipts",action="store_true")
    mode.add_argument("--followups",action="store_true")
    parser.add_argument("--matrix",type=Path,help="问答与多轮续测记录，可在改口测试后复用剩余时间")
    args=parser.parse_args()
    matrix=None
    if args.matrix:
        if args.receipts:
            parser.error("对话开发集禁止与回执夹具共用数据库")
        from qa.dialogue_matrix import Matrix
        matrix=Matrix(args.matrix)
        if matrix.remaining==0 and not args.followups:
            report(**matrix.summary())
            raise SystemExit
    with tempfile.TemporaryDirectory() as d:
        batch(Path(d),args.receipts,args.followups,matrix)
