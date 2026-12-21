
"""本机候选 P2：只允许结构化只读观察与人工确认的改期建议。"""
import json
import re
import sqlite3
import threading
import time
from collections import OrderedDict
from contextlib import closing
from dataclasses import dataclass
from datetime import datetime
from types import MappingProxyType

from date_scope import clarification
from eva_queue import Busy
from task_loop import BJ, UTC, TaskLoop, inspect, inspect_rows, pending_rows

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
            "tasks.preview_reschedule": Tool("preview", ("scope",), self._preview),
        })

    def catalog(self, mode):
        return {name: list(tool.arguments) for name, tool in self._tools.items()
                if tool.kind == "read" or mode == "propose"}

    def call(self, session, mode, scope, name, args, observations, agenda=None):
        tool = self._tools.get(name)
        if tool is None or (tool.kind != "read" and mode != "propose"):
            raise Rejected("tool_not_allowed")
        if set(args) != set(tool.arguments) or ("scope" in args and args["scope"] != scope):
            raise Rejected("arguments_outside_user_scope")
        if name in observations:
            raise Rejected("repeated_tool_call")
        if tool.kind == "preview" and not observations.get("tasks.conflicts", {}).get("hasSuggestion"):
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
        # 两份只读结果来自一条有界 SQL。同一时点，不在模型等待期间持有连接。
        with closing(self._connect()) as db:
            rows = pending_rows(db, scope, self._now(), 501)
        return {"tasks.list": self._list_view(rows),
                "tasks.conflicts": self._conflict_view(*inspect_rows(rows, scope))}

    def _preview(self, session, scope):
        # P1 事务实现仍负责过期、重新算空位、条件更新、一次性 token 及提交后读回。
        view = self._tasks.review(session, scope)
        return {"proposalAvailable": "proposal" in view}, view


class AgentLoop:
    def __init__(self, connect, planner, *, clock=time.monotonic, now=lambda: datetime.now(UTC)):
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
        if (type(question) is not str or not 1 <= len(question.strip()) <= 360
                or mode not in MODES or scope not in SCOPES or goal not in GOALS
                or (goal == "agenda-read" and mode != "inspect")):
            raise ValueError("request")
        issue = clarification(question, scope)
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
        timer = threading.Timer(BUDGET_SECONDS, stop.set)
        timer.daemon = True
        timer.start()
        deadline = now + BUDGET_SECONDS
        trail, observations, proposal = [], {}, None
        required = AGENDA_READ if goal == "agenda-read" else ()
        agenda = {} if required else None
        catalog = self._tools.catalog(mode)
        if required:
            catalog = {name: catalog[name] for name in required}
        retry = True

        def active():
            if stop.is_set() or self._clock() >= deadline:
                raise Ended()

        def finish(status, code=200, **kv):
            return {"state": status, "observations": trail, "writes": 0, **kv}, code

        try:
            result = None
            for _ in range(MAX_STEPS):
                active()
                raw = self._planner({"question": question.strip(), "scope": scope, "mode": mode,
                                      "tools": catalog, "requiredObservations": list(required), "stepsLeft": MAX_STEPS - _,
                                      "observations": observations.copy(), "correctJson": not retry}, stop)
                active()
                try:
                    call = parse_step(raw)
                except (ValueError, RecursionError):
                    if retry:
                        retry = False
                        continue
                    raise Rejected("invalid_planner_output") from None
                if call is None:
                    if required and not all(name in observations for name in required):
                        raise Rejected("required_observations_missing")
                    if not any(name.startswith("tasks.") for name in observations):
                        raise Rejected("no_task_observation")
                    result = finish("read_only", note="已完成只读检查，本机记录未修改。")
                    break
                name, args = call
                if name not in catalog:
                    raise Rejected("tool_not_allowed")
                ob, display = self._tools.call(session, mode, scope, name, args, observations, agenda)
                observations[name] = ob
                if name == "tasks.preview_reschedule":
                    proposal = display.get("proposal")
                    result = (finish("await_confirmation", proposal=display, note="仅建议，不会自动改期。")
                              if proposal else finish("read_only", note=display["text"]))
                    break
                trail.append({"tool": name, "data": display})
                if required and (ob.get("truncated") is True or ob.get("coverageComplete") is False):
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
                self._active.pop(key)
                self._remember(key)
            return result
        except Ended:
            if proposal:
                self._tasks.decide(session, proposal, "dismiss")
            late = self._clock() >= deadline
            return finish("deadline" if late else "cancelled", 408 if late else 200, note="规划结束，未修改本机记录。")
        except Rejected as exc:
            return finish("rejected", 422, reason=str(exc), note="超出允许范围，已停止；未写入。")
        except (sqlite3.Error, OSError, Busy, RuntimeError, ValueError):
            # 取消后，底层单模型协议可能报告空输出或已中断，不把已取消误报成故障。
            if stop.is_set() or self._clock() >= deadline:
                late = self._clock() >= deadline
                return finish("deadline" if late else "cancelled", 408 if late else 200, note="规划结束，未修改本机记录。")
            return finish("unavailable", 503, note="本机推理或读取失败，已停止；没有自动重试或写入。")
        finally:
            timer.cancel()
            with self._lock:
                if self._active.pop(key, None) is not None:
                    self._remember(key)

    def run_web_research(self, session, request_id, question, confirmed_query, *, provider=None):
        """Separate read-only Agent goal; never opens a user database or invokes a model."""
        from p3_web import run_web
        self._check_identity(session, request_id)
        data = run_web(question, confirmed_query, provider)
        return {"state": data["status"], "observations": [{"tool": "web.research", "data": data}],
                "writes": 0}, 200

    def _remember(self, key):
        self._recent[key] = self._clock() + 300
        while len(self._recent) > 128:
            self._recent.popitem(last=False)
