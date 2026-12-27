"""Host-owned, read-only planning tool: reuse existing schedule and preview logic."""
from contextlib import closing
from datetime import datetime, timezone
from hashlib import sha256
import json
import time

import day_plan
import goal_progress
import goal_watch
import life
import proactive
import reschedule

NAME = 'plan.review'


def host_note(snapshot):
    # 宿主展示已授权的快照；模型仍只选择工具名和数量。
    lines=[snapshot["daily"]["summary"],snapshot["progress"]]
    for card in snapshot["daily"]["focus"]:
        if card["kind"]=="none":continue
        labels={"task":"代办","rule":"周期","goal":"目标"}
        refs=[labels[r["kind"]]+"#"+str(r["id"]) for r in card["refs"]]
        goals=[f"{g['title']} (目标#{g['goal_id']}, 代办#{g['task_id']})" for g in card.get("goalRefs",[])]
        lines.append(card["title"]+"："+card["reason"])
        if refs:lines.append("已展示来源："+"、".join(refs))
        if goals:lines.append("已登记目标归属："+"、".join(goals))
    # 补充不在优先关注卡中的行动建议，保留原有来源标记。
    def actions(cards):
        return dict.fromkeys((item["title"],item["reason"]) for item in cards)
    shown=actions(card for card in snapshot["daily"]["focus"] if card["kind"]!="none")
    extra=[pair for pair in actions(snapshot["daily"]["steps"]) if pair not in shown]
    if extra:
        lines.append("补充行动建议（仅供参考）：")
        lines.extend(title+"："+reason for title,reason in extra)
    if "evening" in snapshot:lines.append(snapshot["evening"])
    return "\n".join(lines)


class PlanReviewPort:
    """The host supplies a fresh explicit grant; the model sees only NAME."""
    def __init__(self, connect, owner, session, task, current, *, goal_id=None,
                 now=None, clock=time.monotonic, evening=False, attention=False):
        if type(evening) is not bool or type(attention) is not bool or (attention and (goal_id is None or evening)):raise ValueError('review_mode_required')
        self.attention=attention
        self.evening=evening
        if not all(type(x) is str and 0 < len(x) <= 96 for x in (owner, session, task)):
            raise ValueError('scope_required')
        if not callable(current) or current(owner, session, task) is not True:
            raise PermissionError('scope_revoked')
        if goal_id is not None and (type(goal_id) is not int or not 0 < goal_id < 2**63):
            raise ValueError('goal_required')
        self.connect, self.scope, self.current = connect, (owner, session, task), current
        self.goal_id, self.clock = goal_id, clock
        self.now = now or datetime.now(timezone.utc)
        if self.now.utcoffset() is None:
            raise ValueError('aware_clock_required')
        self.end = clock() + 60
        with closing(connect()) as db:
            db.execute('PRAGMA query_only=ON')
            db.execute('BEGIN')
            self.rev = self._version(db)
        self.guard()

    def _scope(self):
        if self.clock() >= self.end or self.current(*self.scope) is not True:
            raise PermissionError('scope_revoked_or_expired')

    def _version(self, db):
        # Session is the existing local-account memory grant; the host independently binds owner/task.
        if not life.allowed(db, self.scope[1]):
            raise PermissionError('schedule_access_denied')
        row = db.execute('SELECT (SELECT rev FROM schedule_version WHERE id=1),'
                         '(SELECT rev FROM memory_revision WHERE id=1)').fetchone()
        if row is None or any(x is None for x in row):
            raise PermissionError('revision_unavailable')
        return tuple(row)

    def guard(self):
        self._scope()
        with closing(self.connect()) as db:
            db.execute('PRAGMA query_only=ON')
            db.execute('BEGIN')
            if self._version(db) != self.rev:
                raise PermissionError('plan_changed')
        self._scope()

    def _snapshot(self):
        self.guard()
        with closing(self.connect()) as db:
            db.execute('PRAGMA query_only=ON')
            db.execute('BEGIN')
            if self._version(db) != self.rev:
                raise PermissionError('plan_changed')
            if self.attention:
                value=dict(state='preview_only',captured=self.now.isoformat(),writes=0,
                           goal_attention=goal_watch.attention(db,self.scope[1],self.goal_id,self.now),
                           quiet=proactive.quiet(self.now))
                # Reuse the same host receipt/guard as global plan.review.
            else:
                value=self._personal_snapshot(db)
        self.guard()
        raw = json.dumps(value, ensure_ascii=False, sort_keys=True).encode()
        if len(raw) > 32768:
            raise ValueError('preview_limit')
        return {**value, 'sha256': sha256(raw).hexdigest()}

    def _personal_snapshot(self,db):
        day = day_plan.plan(db, self.scope[1], self.now)
        progress = goal_progress.progress(db, self.now)
        cards = proactive.view(db, self.now)
        draft = None if self.goal_id is None else reschedule.preview(
            db, self.scope[1], self.goal_id, self.now)
        if draft and len(draft['items']) > 12:
            raise ValueError('draft_limit')
        value = dict(state='preview_only', captured=self.now.isoformat(),
                     scope='registered_personal_schedule', revision=self.rev,
                     daily=day, progress=progress, proactive=cards,
                     goal_draft=draft, writes=0,
                     apply='requires_existing_user_confirmed_preview')
        # 仅用户单独选择复盘时，将现有简报的完成记录纳入宿主快照。
        if self.evening:value["evening"]=life.summary(life.briefing(db,self.now),True)
        return value

    def steps(self):
        return {NAME: ((), self._snapshot)}

    def host_review(self, results):
        # Acknowledgements/watch updates need not change schedule_version. Re-read
        # the same snapshot before first disclosure, and refuse stale content.
        if type(results) is not dict or set(results) != {NAME}:
            raise PermissionError('preview_not_ready')
        value = self._snapshot()
        if results[NAME] != value:
            raise PermissionError('preview_changed')
        self.guard()
        return value
