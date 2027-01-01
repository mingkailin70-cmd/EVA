"""Host-only read-only recovery from a live, sealed file-refresh notice."""
from contextlib import closing
from threading import RLock
import secrets
import time

from goal_host import Denied
from local_projects import h
from ports.environment.file_notice_outbox import FileNoticeOutbox


class ChangedSourceReview:
    """No polling, indexing, report writes, or authority from a client receipt.

    An already authorized, live refresh watch supplies the old source identity.
    A separate explicit decision is required to read the exact changed version.
    """

    def __init__(self, watch):
        if type(watch) is not FileNoticeOutbox or watch.mode != "refresh":
            raise Denied()
        self.watch = watch
        self.lock = RLock()
        self.pending = None

    def _scope(self, db):
        w = self.watch
        event = w.event
        if (w.closed or not w.captured or w.observer is None or event is None
                or time.monotonic() >= w.observer.until or w.enabled() is not True):
            raise Denied()
        owner,session,task,project,base,fid,old,watch_id = w.binding
        target = event.get("target_revision")
        if (event.get("status") not in ("content_changed","source_changed")
                or event.get("observation") != "registered_refresh_receipt"
                or not w._source(db,watch_id,base,target)
                or w.subscribed(w.binding,event["status"]) is not True):
            raise Denied()
        epoch,status = w.jobs._snapshot(owner,project,db)
        receipt = status.get("sourceChanges") or {}
        matches = [r for r in receipt.get("files",[]) if h(project+"\0"+r["file"])[:24] == fid]
        if len(matches) != 1:
            raise Denied()
        row = matches[0]
        if row["oldSha256"] != old or receipt.get("targetGeneration") != target:
            raise Denied()
        return (w.binding,epoch,status["job"],target,row["state"],row["file"],row["newSha256"])

    @staticmethod
    def _metadata(scope):
        binding,_,_,target,state,name,new = scope
        return dict(fileId=binding[5],file=name,change=state,
                    baseGeneration=binding[4],targetGeneration=target,
                    oldSha256=binding[6],newSha256=new,
                    comparison="file_version_only",historicalContentAvailable=False)

    def preview(self, query):
        if type(query) is not str or not 1 <= len(query.strip()) <= 1000:
            raise Denied()
        w,jobs = self.watch,self.watch.jobs
        with self.lock,w.lock,jobs.host.lock,jobs.store.lock,closing(jobs.db(True)) as db:
            self.pending = None
            db.execute("BEGIN")
            scope = self._scope(db)
            meta = self._metadata(scope)
            # 替换意味着文件实例已改变；删除也没有可重新读取的原对象。
            if scope[4] != "modified":
                return dict(state="source_reapproval_required",**meta)
            nonce = secrets.token_hex(24)
            until = min(w.observer.until,time.monotonic()+60)
            if time.monotonic() >= until:
                raise Denied()
            self.pending = (nonce,until,query.strip(),scope)
            return dict(state="preview",nonce=nonce,query=query.strip(),**meta)

    def cancel(self):
        with self.lock:
            self.pending = None

    def decide(self, nonce, *, confirmed, send_one):
        if not callable(send_one):
            raise Denied()
        w,jobs = self.watch,self.watch.jobs
        with self.lock,w.lock,jobs.host.lock,jobs.store.lock:
            if type(nonce) is not str or not self.pending or self.pending[0] != nonce:
                raise Denied()
            _,until,query,scope = self.pending
            self.pending = None
            if confirmed is not True:
                return dict(state="dismissed")
            if time.monotonic() >= until:
                raise Denied()
            # 沿用登记库和ACL首字节围栏，防止核验中撤权或替换登记版本。
            with closing(jobs.store.connect()) as registry,closing(jobs.db(True)) as db:
                registry.execute("PRAGMA busy_timeout=0")
                registry.execute("BEGIN IMMEDIATE")
                db.execute("BEGIN IMMEDIATE")
                def guard():
                    if time.monotonic() >= until or self._scope(db)!=scope:
                        raise Denied()
                guard()
                binding,_,_,target,_,name,new = scope
                owner,_,_,project,_,fid,_,_ = binding
                ttl = until-time.monotonic()
                if ttl<=0:
                    raise Denied()
                p = jobs.store.open_selected(owner,ttl=60)
                if p is None:
                    raise Denied()
                # 项目内部60秒票据不延长原通知审批；guard始终检查原deadline。
                p.lock.acquire()
                try:
                    if (p.key,p.generation)!=(project,target):
                        raise Denied()
                    guard()
                    review = p.knowledge(p.ticket,query,((fid,name,new),))
                    guard()
                    citations = []
                    fields = ("file","file_id","content_sha256","ref","quote","locator","number",
                              "start","end","table","row","cell","cellParagraph","slide","page",
                              "sheet","valueType","render_sha256")
                    for item in review["items"]:
                        if (item["file_id"],item["file"],item["content_sha256"]) != (fid,name,new):
                            raise Denied()
                        citations.append({k:item[k] for k in fields if k in item})
                    result = dict(state="current_source_review",**self._metadata(scope),
                                  query=query,matchedPassages=review["matchedPassages"],
                                  truncated=review["truncated"],citations=citations)
                    # 新版原文是可核验的现状，不能当作已确认修改的具体段落。
                    guard()
                    if send_one(result)!=1:
                        raise OSError("source_review_first_byte_unavailable")
                    return dict(state="delivered")
                finally:
                    try:
                        p.close()
                    finally:
                        p.lock.release()
