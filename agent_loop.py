
"""本机候选 P2：只允许结构化只读观察与人工确认的改期建议。"""
import json
import re
import sqlite3
import threading
import time
from collections import OrderedDict
from contextlib import closing
from copy import deepcopy
from dataclasses import dataclass
from datetime import datetime
from types import MappingProxyType

from date_scope import clarification
from tool_policy import permitted, TOOLS, PROJECT_TOOLS, KB_TOOLS
import project_port as pp
import life
import experience
import project_documents as documents
from eva_queue import Busy
from task_loop import BJ, UTC, TaskLoop, inspect, inspect_rows, pending_rows, _minute, _periodic_slots

SCOPES = ("今天", "明天", "未来7天")
MODES = ("inspect", "propose")
GOALS = ("planner", "agenda-read")
AGENDA_READ = ("tasks.list", "tasks.conflicts")
MAX_STEPS = 4                  # 包括 finish 或一次修正，不能无限等待模型。
BUDGET_SECONDS = 25
_ID = re.compile(r"[A-Za-z0-9_-]{12,64}")
_SESSION = re.compile(r"[A-Za-z0-9_-]{1,64}")


def strict_object(pairs):
    values = dict(pairs)
    if len(values) != len(pairs):
        raise ValueError("duplicate_fields")
    return values


def parse_step(raw):
    if type(raw) is not str or not 1 <= len(raw) <= 768:
        raise ValueError("planner_output_size")
    d = json.loads(raw, object_pairs_hook=strict_object)
    if type(d) is not dict:
        raise ValueError("object_required")
    if set(d) == {"finish"} and d["finish"] is True:
        return None
    if set(d) != {"tool", "args"} or type(d["tool"]) is not str or type(d["args"]) is not dict:
        raise ValueError("invalid_tool_envelope")
    return d["tool"], d["args"]


@dataclass(frozen=True)
class Tool:
    kind: str
    arguments: tuple
    handler: object
    requires: tuple[str, str] | None = None

    def ready(self, observations):
        if self.requires is None:
            return True
        source, field = self.requires
        return observations.get(source, {}).get(field) is True


class Rejected(Exception):
    """已知工具名称、权限、顺序或参数错误；不让模型继续尝试。"""


class Ended(Exception):
    pass


class ToolRegistry:
    def __init__(self, tasks, connect, now):
        self._tasks, self._connect, self._now = tasks, connect, now
        self._tools = MappingProxyType({
            "clock.today": Tool("read", (), self._date),
            "tasks.list": Tool("read", ("scope",), self._list),
            "tasks.conflicts": Tool("read", ("scope",), self._conflicts),
            "tasks.preview_reschedule": Tool("preview", ("scope",), self._preview,
                                             ("tasks.conflicts", "hasSuggestion")),
        })

        if set(self._tools)!=set(permitted("agenda",propose=True)) or any(
                TOOLS[k].action!=v.kind for k,v in self._tools.items()):
            raise RuntimeError("agenda policy mismatch")

    def catalog(self, mode):
        return {name: list(tool.arguments) for name, tool in self._tools.items()
                if name in permitted("agenda",propose=mode=="propose")}

    def remaining(self, catalog, observations):
        """Expose only authorized, unconsumed steps whose evidence is present."""
        return {name: fields for name, fields in catalog.items()
                if name not in observations and self._tools[name].ready(observations)}

    def call(self, session, mode, scope, name, args, observations, agenda=None):
        tool = self._tools.get(name)
        if tool is None or name not in permitted("agenda",propose=mode=="propose"):
            raise Rejected("tool_not_allowed")
        if set(args) != set(tool.arguments) or ("scope" in args and args["scope"] != scope):
            raise Rejected("arguments_outside_user_scope")
        if name in observations:
            raise Rejected("repeated_tool_call")
        if not tool.ready(observations):
            raise Rejected("preview_without_observed_conflict")
        if agenda is not None:
            if name not in AGENDA_READ or mode != "inspect":
                raise Rejected("tool_not_allowed")
            if not agenda:
                agenda.update(self._agenda_views(scope))
            return agenda[name]
        return tool.handler(session, scope)

    def _date(self, _session, _scope):
        date = self._now().astimezone(BJ).date().isoformat()
        return {"date": date, "zone": "UTC+08:00"}, {"date": date, "zone": "UTC+08:00"}

    def _list(self, _session, scope):
        with closing(self._connect()) as db:
            return self._list_view(pending_rows(db, scope, self._now(), 21))

    @staticmethod
    def _list_view(rows):
        # 标题只给本机界面，不送入模型，避免把待办内容误当指令。
        view = {"items": [{"id": r[0], "title": r[1], "due": r[2]} for r in rows[:20]], "truncated": len(rows) > 20}
        return {"listed": len(view["items"]), "truncated": view["truncated"]}, view

    def _conflicts(self, _session, scope):
        with closing(self._connect()) as db:
            return self._conflict_view(*inspect(db, scope, self._now()))

    @staticmethod
    def _conflict_view(view, item):
        coverage = view.get("coverageComplete", True)
        return {"hasSuggestion": item is not None, "coverageComplete": coverage}, {
            "text": view["text"], "hasSuggestion": item is not None, "coverageComplete": coverage}

    def _agenda_views(self, scope):
        # Use one read transaction and clock for both tools, then release it before planning.
        with closing(self._connect()) as db:
            db.execute("BEGIN")
            now = self._now()
            rows = pending_rows(db, scope, now, 501)
            periodic = _periodic_slots(db, scope, now)
        view, move = inspect_rows(rows, scope, periodic)
        model, display = self._conflict_view(view, move)
        # Only the separately authorized project-review display gets the actual earliest group.
        # Use the same bounded SQL rows and same minute comparison as inspect_rows.
        marker=next((_minute(row["due"]) for row in rows if row["id"]==view.get("taskId")),None)
        if marker is not None:
            group=[row for row in rows if _minute(row["due"])==marker]
            display["sourceCount"]=len(group)
            if marker in periodic:
                display["periodicCount"]=len(periodic[marker])
            display["sources"]=[{"id":row["id"],"title":row["content"],"due":row["due"]} for row in group[:3]]
        return {"tasks.list": self._list_view(rows),"tasks.conflicts": (model,display)}

    def _preview(self, session, scope):
        # P1 事务实现仍负责过期、重新算空位、条件更新、一次性 token 及提交后读回。
        view = self._tasks.review(session, scope)
        return {"proposalAvailable": "proposal" in view}, view


class AgentLoop:
    def __init__(self, connect, planner, *, clock=time.monotonic, now=lambda: datetime.now(UTC), goal_grant=None):
        self._goal_grant=goal_grant
        self._connect=connect
        self._clock, self._planner = clock, planner
        self._tasks = TaskLoop(connect, clock=clock, now=now)
        self._tools = ToolRegistry(self._tasks, connect, now)
        self._lock = threading.Lock()
        self._active = {}
        self._recent = OrderedDict()

    @staticmethod
    def _check_identity(session, request_id):
        if type(session) is not str or not _SESSION.fullmatch(session) or type(request_id) is not str or not _ID.fullmatch(request_id):
            raise ValueError("identity")

    def cancel(self, session, request_id):
        self._check_identity(session, request_id)
        with self._lock:
            active = self._active.get((session, request_id))
            if active is None:
                return {"state": "not_active", "note": "没有可停止的规划；等待确认的方案请选不修改。"}, 409
            active.set()
        return {"state": "stopping", "note": "不再产生新动作；本地模型当前生成可能仍在收尾。"}, 202

    def decide(self, session, proposal, action):
        if type(session) is not str or not _SESSION.fullmatch(session):
            raise ValueError("session")
        try:
            return self._tasks.decide(session, proposal, action)
        except (sqlite3.Error, OSError):
            # 连接异常可能发生在提交后的读回。不要重试，不要假称没写。
            return {"state": "verify_required", "note": "无法确认写入结果，请刷新待办核对；系统不会自动重试。"}, 503

    def run(self, session, request_id, question, mode, scope, goal="planner"):
        self._check_identity(session, request_id)
        personal=goal==pp.PERSONAL_REVIEW_GOAL
        report=goal==pp.REPORT_GOAL
        review=goal in pp.REVIEW_GOALS
        kb=goal==pp.KB_GOAL
        project=goal in (pp.GOAL,pp.KB_GOAL)+pp.REVIEW_GOALS
        if kb:
            try:documents.terms(question)
            except documents.ParseRefused:return {"state":"rejected","observations":[],"writes":0},422
        if project and not (self._goal_grant and mode=="inspect" and
                            ((review and scope in SCOPES and type(question) is str and 1<=len(question.strip())<=360)
                             or (kb and scope==pp.SCOPE)
                             or (not review and not kb and scope==pp.SCOPE and question==pp.QUESTION))):
            return {"state":"not_authorized","observations":[],"writes":0},403
        if (type(question) is not str or not 1 <= len(question.strip()) <= 360
                or mode not in MODES or (not project and (scope not in SCOPES or goal not in GOALS))
                or (goal == "agenda-read" and mode != "inspect")):
            raise ValueError("request")
        issue = None if project and not review else clarification(question, scope)
        if issue:
            reason, note = issue
            return {"state": "clarification_required", "reason": reason, "note": note,
                    "observations": [], "writes": 0}, 422
        key = (session, request_id)
        stop = threading.Event()
        with self._lock:
            now = self._clock()
            while self._recent and next(iter(self._recent.values())) <= now:
                self._recent.popitem(last=False)
            if key in self._recent or key in self._active:
                return {"state": "duplicate", "note": "这次请求已接收，请核对原结果。"}, 409
            if self._active:
                return {"state": "busy", "note": "本机 Agent 正忙，没有排第二个规划。"}, 429
            self._active[key] = stop
        timer = None
        deadline = now + BUDGET_SECONDS
        trail, observations, proposal = [], {}, None
        required = AGENDA_READ if goal == "agenda-read" else ()
        agenda = {} if required else None
        retry = True
        tool_errors=[]
        selected=set()
        correcting_review=False
        repeat_feedback=None
        missing_feedback=None
        experience_hint,experience_display=None,None
        steps=6 if personal else (5 if review else MAX_STEPS)

        def active():
            if stop.is_set() or self._clock() >= deadline:
                raise Ended()

        def finish(status, code=200, **kv):
            return {"state": status, "observations": [] if project and status!="read_only" else trail, "writes": 0, **kv}, code

        def review_ready():
            return pp.SUMMARY in observations and pp.PREVIEW in observations and ("tasks.list" in observations if report else any(k in observations for k in AGENDA_READ)) and (not personal or "memory.recall" in observations)

        def review_result():
            # No model-written fact or reminder. Notes cite actual observations and retain gaps.
            pdata=next(x["data"] for x in trail if x["tool"]==pp.PREVIEW)
            notes=[]
            if personal:
                md=next(x["data"] for x in trail if x["tool"]=="memory.recall")
                if md["items"]:
                    notes.append({"text":"参考本次检索到的本人已确认相关记忆；它是偏好或约束，不代替项目和日程证据。",
                                  "memoryRefs":[x["id"] for x in md["items"]]})
                else:notes.append({"text":"本次没有匹配且有确认来源的记忆；以下建议不推断偏好。","memoryRefs":[]})
            if pdata["conflicts"]:
                notes.append({"text":"先核对尚未解决的项目分歧；不要把任一说法当成结论。",
                              "refs":list(dict.fromkeys(ref for c in pdata["conflicts"] for ref in c["refs"]))})
            else:notes.append({"text":"复查已登记事件和决策；未登记事项不作结论。","refs":pdata["summaries"]})
            if "tasks.list" in observations:
                notes.append({"text":"以所选日期范围内已登记提醒为依据安排复盘；未核实真实空闲。","tool":"tasks.list"})
            if "tasks.conflicts" in observations:
                notes.append({"text":"先核对已登记提醒的同一分钟冲突；不能据此证明实际时间不重叠。","tool":"tasks.conflicts"})
            return finish("read_only",completion=("registered_project_weekly_report" if report else "registered_personal_project_review" if personal else "registered_project_agenda_review"),
                          **({"experience":experience_display or {"state":"none","note":"无匹配的已确认流程经验。"}}
                             if binding.use_experience else {}),
                          observedTools=[x["tool"] for x in trail],toolErrors=tool_errors.copy(),reviewNotes=notes,
                          note="按实际观察形成只读复盘建议；未核实真实空闲，未修改记录。")

        try:
            timer = threading.Timer(BUDGET_SECONDS, stop.set)
            timer.daemon = True
            timer.start()
            catalog = self._tools.catalog(mode)
            if required:
                if any(name not in catalog for name in required):
                    raise Rejected("required_tool_unavailable")
                catalog = {name: catalog[name] for name in required}
            if project:
                required=(pp.KB_SEARCH,) if kb else (pp.SUMMARY,pp.PREVIEW) if not review else ()
                project_catalog={k:[] for k in permitted("project_kb" if kb else "project",memory=True,
                                                         catalog=KB_TOOLS if kb else PROJECT_TOOLS)}
                catalog=project_catalog.copy()
                if review:
                    agenda={}
                    catalog.update({k:v for k,v in self._tools.catalog("inspect").items() if k in AGENDA_READ})
                    if personal and "memory.recall" in permitted("workspace",memory=True):catalog["memory.recall"]=[]
            port=None
            if project:
                guard=self._goal_grant(session,request_id)
                with guard() as binding:
                    active()
                    if not isinstance(binding,pp.Binding) or (binding.goal,binding.question,binding.scope)!=(goal,question.strip(),scope):
                        raise PermissionError()
                port=pp.ProjectPort(binding,guard)
                if review and binding.use_experience:
                    with closing(self._connect()) as db:
                        db.execute("PRAGMA query_only=ON")
                        db.execute("BEGIN")
                        experience_hint,experience_display=experience.recall(db,session,binding)
                    with guard():active()
            result = None
            for step_index in range(steps):
                active()
                if project:
                    with guard():active()
                frame={"question":question.strip(),"scope":scope,"mode":mode,
                       "tools":{k:v for k,v in catalog.items() if k not in selected} if review else catalog.copy(),
                       "requiredObservations":list(required),"stepsLeft":steps - step_index,
                       "observations":observations.copy(),"correctJson":not retry}
                if review:
                    frame["reviewConstraints"]={"need":(["memory.recall"] if personal else [])+[pp.SUMMARY,pp.PREVIEW],"oneOf":list(AGENDA_READ),
                                                "dependency":{pp.PREVIEW:[pp.SUMMARY]},
                                                "toolErrors":tool_errors.copy(),"noWrites":True}
                    if report:
                        frame["reviewConstraints"]["need"].append("tasks.list")
                        frame["reviewConstraints"]["oneOf"]=["tasks.list"]
                    needed=frame["reviewConstraints"]["need"]
                    choices=frame["reviewConstraints"]["oneOf"]
                    missing=[k for k in needed if k not in observations]
                    need_agenda=not any(k in observations for k in choices)
                    if correcting_review and not review_ready():
                        allowed=set(missing)
                        if need_agenda:
                            allowed.update(choices)
                        if pp.SUMMARY not in observations:
                            allowed.discard(pp.PREVIEW)
                        frame["tools"]={k:v for k,v in frame["tools"].items() if k in allowed}
                    frame["reviewProgress"]={
                        "completed":list(observations),
                        "failed":[e["tool"] for e in tool_errors],
                        "remaining":list(frame["tools"]),
                        "missingRequired":missing.copy(),
                        "missingOneOf":need_agenda,
                        "canFinish":review_ready(),
                        "finishResponse":{"finish":True} if review_ready() else None,
                    }
                    if correcting_review and not review_ready():
                        frame["reviewProgress"]["correction"]={"code":"missing_evidence"}
                    if repeat_feedback is not None:
                        frame["reviewProgress"]["correction"]=repeat_feedback.copy()
                if not project:
                    frame["tools"]=self._tools.remaining(catalog, observations)
                    if tool_errors:
                        frame["toolErrors"]=tool_errors
                        frame["mode"]="inspect"
                    if required:
                        frame["requiredObservations"]=[k for k in required if k not in observations]
                if missing_feedback:
                    # 模型过早结束时仅返回缺失的观察，不扩大授权或重放已读工具。
                    frame["missingObservations"]=missing_feedback
                    frame["tools"]={k:catalog[k] for k in missing_feedback}
                if experience_hint and experience_hint["preferredTool"] in frame["tools"]:
                    frame["experienceHint"]=experience_hint
                # Never expose live nested observation or contract objects to
                # a planner. Dispatch rechecks the host-owned prerequisites.
                raw=self._planner(deepcopy(frame),stop)
                active()
                try:
                    call = parse_step(raw)
                except (ValueError, RecursionError):
                    if retry:
                        retry = False
                        continue
                    raise Rejected("invalid_planner_output") from None
                if call is None:
                    if review:
                        if not review_ready():
                            # One recovery within the original budget. A mandatory
                            # agenda read can also satisfy the one-of requirement.
                            extra=need_agenda and not set(choices).intersection(missing)
                            if (correcting_review or len(missing)+int(extra)>steps-step_index-1
                                    or any(k not in catalog for k in missing)
                                    or (extra and not any(k in catalog for k in choices))):
                                raise Rejected("review_evidence_missing")
                            correcting_review=True
                            continue
                        result=review_result();break
                    if required and not all(name in observations for name in required):
                        missing=[k for k in required if k not in observations]
                        if not project and missing_feedback is None and steps - step_index - 1 >= len(missing):
                            missing_feedback=missing
                            continue
                        raise Rejected("required_observations_missing")
                    if tool_errors:
                        result=finish("unavailable",503,toolErrors=tool_errors.copy(),
                                      note="未取得所需的只读结果，没有重试或修改记录。")
                        break
                    if not any(name.startswith("tasks.") for name in observations):
                        raise Rejected("no_task_observation")
                    result = finish("read_only", note="已完成只读检查，本机记录未修改。")
                    break
                name, args = call
                if name not in catalog:
                    raise Rejected("tool_not_allowed")
                if review:
                    if name in selected:
                        # Validate the exact same authorized argument contract even for a
                        # duplicate: never silently discard altered scope or extra fields.
                        if set(args)!=set(catalog[name]) or ("scope" in args and args["scope"]!=scope):
                            raise Rejected("arguments_outside_user_scope")
                        if name not in observations or not review_ready() or repeat_feedback is not None:
                            raise Rejected("repeated_tool_call")
                        # One bounded correction within the existing step/time budget.
                        # No second dispatch, fabricated result, or automatic finish.
                        repeat_feedback={"code":"already_completed","tool":name,"executedAgain":False,
                                         "expected":{"finish":True}}
                        continue
                    if correcting_review and (review_ready() or name not in allowed):
                        raise Rejected("tool_not_allowed")
                    selected.add(name)
                    with guard():active()
                    if personal and name=="memory.recall":
                        if args:raise Rejected("memory_scope")
                        with closing(self._connect()) as db:
                            db.execute("PRAGMA query_only=ON")
                            db.execute("BEGIN")
                            ob,display=life.confirmed_recall(db,session,question)
                    elif name in project_catalog:
                        if args or (name==pp.PREVIEW and pp.SUMMARY not in observations):raise Rejected("project_contract")
                        try:ob,display=port.call(name,args)
                        except ValueError:raise Rejected("project_source_or_order") from None
                    else:
                        try:ob,display=self._tools.call(session,"inspect",scope,name,args,observations,agenda)
                        except (sqlite3.OperationalError,OSError):
                            # One read-only alternative; no hidden replay and no raw exception sent to model.
                            if tool_errors or any(k in observations for k in AGENDA_READ):raise
                            tool_errors.append({"tool":name,"state":"read_unavailable"})
                            catalog.pop(name)
                            with guard():active()
                            continue
                        if ob.get("truncated") is True or ob.get("coverageComplete") is False:
                            if tool_errors or any(k in observations for k in AGENDA_READ):raise Rejected("agenda_coverage_incomplete")
                            tool_errors.append({"tool":name,"state":"coverage_incomplete"});catalog.pop(name)
                            with guard():active()
                            continue
                    with guard():active()
                    observations[name]=ob;trail.append({"tool":name,"data":display})
                    if review_ready() and (step_index == steps - 1 or set(catalog)<=selected):
                        result=review_result();break
                    continue
                if project:
                    if name!=required[len(observations)] or args:raise Rejected("project_contract")
                    with guard():active()
                    try:ob,display=port.call(name,args)
                    except ValueError:raise Rejected("project_source_or_order") from None
                    with guard():active()
                    observations[name]=ob
                    trail.append({"tool":name,"data":display})
                    if name==pp.KB_SEARCH:
                        result=finish("read_only",completion="registered_project_kb_search",
                                      note="仅返回本次登记版本的词法匹配段落，不将文件陈述当成事实。")
                        break
                    if name==pp.PREVIEW:
                        result=finish("read_only",completion="registered_project_preview",note="按原记录展示，未解决的分歧不作结论。")
                        break
                    continue
                try:
                    ob, display = self._tools.call(session, "inspect" if tool_errors else mode, scope,
                                                   name, args, observations, agenda)
                except (sqlite3.OperationalError, OSError) as exc:
                    # Only independent optional reads may be reconsidered. Never
                    # replay the failed tool, relax a grant, or replace required evidence.
                    active()
                    if (required or name not in AGENDA_READ or isinstance(exc, PermissionError)
                            or (getattr(exc, "sqlite_errorcode", 0) & 255) in
                            (sqlite3.SQLITE_AUTH, sqlite3.SQLITE_PERM, sqlite3.SQLITE_INTERRUPT, sqlite3.SQLITE_ABORT)):
                        raise
                    tool_errors.append({"tool":name,"state":"read_unavailable"})
                    alternatives={k:v for k,v in self._tools.remaining(catalog, observations).items()
                                  if k in AGENDA_READ and k!=name}
                    if len(tool_errors)>1 or not alternatives or step_index+1>=steps:
                        raise
                    catalog=alternatives
                    continue
                observations[name] = ob
                if name == "tasks.preview_reschedule":
                    proposal = display.get("proposal")
                    result = (finish("await_confirmation", proposal=display, note="仅建议，不会自动改期。")
                              if proposal else finish("read_only", note=display["text"]))
                    break
                trail.append({"tool": name, "data": display})
                if missing_feedback:
                    missing_feedback=[k for k in missing_feedback if k not in observations]
                if tool_errors:
                    result=finish("read_incomplete",toolErrors=tool_errors.copy(),
                                  note="部分读取失败，仅展示另一项只读观察，未完成全量核对，未修改记录。")
                    break
                if ob.get("truncated") is True or ob.get("coverageComplete") is False:
                    result = finish("read_incomplete", note="只读数据超出显示或检查上限，未完成全量核对。请缩小时间范围。")
                    break
                # 仅在页面明确选「待办和提醒冲突」时，以两项已执行的观察结束。
                # 通用规划、日期和改期不走此规则；结果不是模型猜测，也不写本机记录。
                if required and all(tool in observations for tool in required):
                    result = finish("read_only", completion="verified_agenda_goal",
                                    requiredObserved=list(required),
                                    note="已按同一时点核对待办和同一分钟提醒冲突；本机记录未修改。")
                    break
            if result is None:
                result = finish("budget_exhausted", 422, note="已达到规划步数上限，没有修改记录。")
            # 与停止请求串行：成功交付后，停止不会谎称没发出预览。
            with self._lock:
                active()
                if project:
                    with guard():
                        port.check_rows()
                        active()
                self._active.pop(key)
                self._remember(key)
            return result
        except Ended:
            if proposal:
                self._tasks.decide(session, proposal, "dismiss")
            late = self._clock() >= deadline
            return finish("deadline" if late else "cancelled", 408 if late else 200, note="规划结束，未修改本机记录。")
        except Rejected as exc:
            note="项目来源已变化或不符合登记范围，请核对并重新索引。" if project and str(exc)=="project_source_or_order" else "超出允许范围，已停止；未写入。"
            return finish("rejected", 422, reason=str(exc), note=note)
        except (sqlite3.Error, OSError, Busy, RuntimeError, ValueError) as exc:
            if project and isinstance(exc,PermissionError):
                return finish("not_delivered",409,note="项目授权或版本已变化，未展示。")
            # 取消后，底层单模型协议可能报告空输出或已中断，不把已取消误报成故障。
            if stop.is_set() or self._clock() >= deadline:
                late = self._clock() >= deadline
                return finish("deadline" if late else "cancelled", 408 if late else 200, note="规划结束，未修改本机记录。")
            if tool_errors:
                return finish("unavailable",503,note="日程读取未取得完整组合证据，已停止；没有补造结果或写入。",toolErrors=tool_errors.copy())
            return finish("unavailable", 503, note="本机推理或读取失败，已停止；没有自动重试或写入。")
        finally:
            if timer is not None:
                timer.cancel()
            with self._lock:
                if self._active.pop(key, None) is not None:
                    self._remember(key)

    def _remember(self, key):
        self._recent[key] = self._clock() + 300
        while len(self._recent) > 128:
            self._recent.popitem(last=False)
