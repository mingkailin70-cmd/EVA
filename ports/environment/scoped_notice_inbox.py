"""Read-only multi-task projection over registered LIVE local notice inboxes."""
from contextlib import ExitStack, closing, contextmanager
from datetime import datetime, timezone
import re
import time

from goal_host import Denied
from ports.environment.file_notice_session import FileNoticeSession
from ports.environment.file_arrival_session import FileArrivalSession
from ports.environment.process_notice_session import ProcessNoticeSession


_ID = re.compile(r"[A-Za-z0-9_.:-]{1,128}")


class ScopedNoticeInbox:
    """Trusted host only; registered(owner) -> tuple of
    (registration_id, task_id, existing_controller, live_token).
    The host supplies the current task registry, not IDs from model/UI or old DB rows.
    No check()/poll(), enrollment, background thread, persistent state or new transport.
    """
    def __init__(self, jobs, owner, registered):
        if not callable(registered) or type(owner) is not str or not owner:
            raise Denied()
        self.jobs,self.owner,self.registered = jobs,owner,registered

    def _registry(self):
        try:
            entries = self.registered(self.owner)
            if type(entries) is not tuple or len(entries)>8:
                raise Denied()
            ids=set();controllers=set()
            for entry in entries:
                if type(entry) is not tuple or len(entry)!=4:
                    raise Denied()
                reg,task,controller,token=entry
                if (any(type(v) is not str or not _ID.fullmatch(v) for v in (reg,task,token))
                        or type(controller) not in (FileNoticeSession,ProcessNoticeSession,FileArrivalSession)
                        or controller.owner!=self.owner or controller.jobs is not self.jobs
                        or reg in ids or id(controller) in controllers
                        or type(controller) in (ProcessNoticeSession,FileArrivalSession) and controller.task!=task):
                    raise Denied()
                ids.add(reg);controllers.add(id(controller))
            return entries
        except Exception:
            raise Denied() from None

    @contextmanager
    def _locked(self):
        entries=self._registry()
        # 与原单会话一致：先会话锁，再宿主和注册表；排序避免多会话反向锁。
        with ExitStack() as stack:
            for controller in sorted((row[2] for row in entries),key=id):
                stack.enter_context(controller.lock)
            # Arrival自身就是原outbox，会话锁已持有，不再引入第二把锁。
            watches=(row[2].watch for row in entries if type(row[2]) is not FileArrivalSession)
            for watch in sorted((w for w in watches if w is not None),key=id):
                stack.enter_context(watch.lock)
            stack.enter_context(self.jobs.host.lock)
            stack.enter_context(self.jobs.store.lock)
            if self._registry()!=entries:
                raise Denied()
            yield entries

    def _peek(self, entry):
        reg,task,controller,token=entry
        try:
            if type(controller) is FileNoticeSession:
                if controller.deadline is None or time.monotonic()>=controller.deadline:
                    return None
                watch=controller._authorized(token)
                if controller.mode=="refresh" and not controller._ready_refresh(watch):
                    return None
                mode=controller.mode
            elif type(controller) is FileArrivalSession:
                controller._authorized(token)
                if controller.observed is None or time.monotonic()>=controller.deadline:
                    return None
                watch=controller
                mode="arrival"
            else:
                watch=controller._authorized(token)
                mode="process"
            # 原inbox_item负责收件回执、ACL、现有来源和免打扰策略。
            # 不能从历史outbox行单独恢复任何可读内容或授权。
            with watch.lock:
                item=watch.inbox_item()
                if not item:
                    return None
                with closing(self.jobs.db(True)) as db:
                    row=watch._row(db)
                    live=watch._load(db,row,datetime.now(timezone.utc))
                    if (not live or not live["ready"] or row["state"]!="confirmed"
                            or row["receipt_key"]!=item["receipt_key"]
                            or not row["attempt"]):
                        return None
                    receipt=watch._inbox_row(db,row["receipt_key"],row["attempt"])
                    if not receipt or receipt[0]!=0:
                        return None
                    return dict(registrationId=reg,taskId=task,mode=mode,
                                receipt_key=item["receipt_key"],status=live["status"],
                                observedAt=live["observed_at"],content=item["content"])
        except (Denied,PermissionError):
            return None

    def _view(self, entries):
        return [item for entry in entries if (item:=self._peek(entry)) is not None]

    def deliver(self, send_one):
        """One trusted local delivery. Listing never advances an observation."""
        if not callable(send_one):
            raise Denied()
        with self._locked() as entries:
            items=self._view(entries)
            if self._registry()!=entries or self._view(entries)!=items:
                raise Denied()
            return send_one(dict(state="live_unread",items=items))

    def _selected(self, entries, reg, receipt):
        if type(reg) is not str or type(receipt) is not str or not _ID.fullmatch(reg):
            raise Denied()
        for entry in entries:
            if entry[0]!=reg:
                continue
            item=self._peek(entry)
            if item is not None and item["receipt_key"]==receipt and self._registry()==entries:
                return entry
        raise Denied()

    def acknowledge(self, reg, receipt):
        with self._locked() as entries:
            _,_,controller,token=self._selected(entries,reg,receipt)
            result=controller.acknowledge(token,receipt)
            if not result.get("opened") or result.get("receipt_key")!=receipt:
                raise Denied()
            return result

    def revoke(self, reg, receipt, *, confirmed):
        """Only the selected current unread receipt; no bulk or hidden revocation."""
        if confirmed is not True:
            raise Denied()
        with self._locked() as entries:
            _,_,controller,token=self._selected(entries,reg,receipt)
            return controller.revoke(token)
