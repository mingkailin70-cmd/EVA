"""Trusted host receipt and fresh user-authorized targeted excerpt source version review."""
from contextlib import closing, ExitStack
from dataclasses import dataclass
import json
import secrets
from threading import RLock, Timer
import time

from goal_host import Denied
from index_jobs import manifest_files
from registered_file_list import registered_status


@dataclass(frozen=True)
class EvidenceReceipt:
    host: object
    store: object
    owner: str
    project: str
    generation: str
    root_id: str
    filename: str
    report_sha256: str
    sources: tuple
    output_root: object
    output_instance: str
    artifact_instance: str | None = None


def seal_excerpt(copying):
    """Private export-side hook inside original approval fence. Only returned after readback."""
    p=copying.project
    pin=p.files.pin
    by_ref={r["ref"]:r for r in copying.items}
    if copying.second:
        for r in copying.second[1]:
            by_ref.setdefault(r["ref"],r)
    selected={}
    for source in copying.sources:
        row=by_ref[source["ref"]]
        name=row["file"]
        actual=pin.sources[name]
        if row["content_sha256"]!=actual["sha256"] or source["content_sha256"]!=actual["sha256"]:
            raise Denied()
        key=(name,row["file_id"],actual["instance"],actual["sha256"])
        selected.setdefault(key,[]).append(row["ref"])
    if not selected:
        raise Denied()
    return EvidenceReceipt(copying.host,p.store,copying.owner,p.key,p.generation,
                           pin.root_identity,copying.name,copying.digest,
                           tuple((*key,tuple(refs)) for key,refs in selected.items()),
                           copying.output.root,copying.output.instance)


class EvidenceVersionReview:
    """New explicit review of a host-retained receipt; original export grants no new access."""
    def __init__(self, host, store, owner, receipt):
        if (type(receipt) is not EvidenceReceipt or receipt.host is not host or receipt.store is not store
                or receipt.owner!=owner or not host.fence_connect):
            raise Denied()
        self.host,self.store,self.owner,self.receipt=host,store,owner,receipt
        self.lock=RLock()
        self.pending=self.timer=None

    def _guard(self,p,stamp,until):
        if (self.owner in self.host.access_pending or time.monotonic()>=until
                or p.key!=self.receipt.project or self.host.knowledge_stamp(self.owner,p)!=stamp):
            raise Denied()
        p.guard(p.ticket)

    def cancel(self):
        with self.lock:
            if self.timer:
                self.timer.cancel()
                self.timer=None
            if self.pending:
                self.pending[1].close()
                self.pending=None

    def _expire(self,nonce):
        with self.lock:
            if self.pending and self.pending[0]==nonce:
                self.cancel()

    def preview(self, *, include_artifact=False):
        if type(include_artifact) is not bool or (include_artifact and not self.receipt.artifact_instance):
            raise Denied()
        with self.lock,self.host.lock,self.store.lock:
            self.cancel()
            p=self.store.open_selected(self.owner,ttl=60)
            if p is None:
                raise Denied()
            until=min(p.ticket.expires,time.monotonic()+60)
            try:
                stamp=self.host.knowledge_stamp(self.owner,p)
                self._guard(p,stamp,until)
                nonce=secrets.token_hex(24)
                self.pending=(nonce,p,stamp,until,include_artifact)
                self.timer=Timer(max(0,until-time.monotonic()),self._expire,args=(nonce,))
                self.timer.daemon=True
                self.timer.start()
                result=dict(state="preview",nonce=nonce,filename=self.receipt.filename,
                            exportedReportSha256=self.receipt.report_sha256,
                            sources=[dict(file=n,fileId=f,sourceSha256=sha,refs=list(refs))
                                     for n,f,_,sha,refs in self.receipt.sources])
                if include_artifact:
                    result["artifact"]=dict(directory=str(self.receipt.output_root),filename=self.receipt.filename,
                                            exportedSha256=self.receipt.report_sha256)
                return result
            except BaseException:
                self.cancel()
                p.close()
                raise

    def decide(self,nonce,*,confirmed,send_one):
        if not callable(send_one):
            raise Denied()
        with self.lock,self.host.lock:
            if not self.pending or type(nonce) is not str or self.pending[0]!=nonce:
                raise Denied()
            _,p,stamp,until,include_artifact=self.pending
            self.pending=None
            if self.timer:
                self.timer.cancel()
                self.timer=None
            try:
                if confirmed is not True:
                    return dict(state="dismissed")
                with p.lock,self.store.lock,closing(self.store.connect()) as registry,closing(self.host.fence_connect()) as acl:
                    registry.execute("BEGIN IMMEDIATE")
                    acl.execute("BEGIN IMMEDIATE")
                    self._guard(p,stamp,until)
                    row=self.store._row(registry,self.owner,p.key)
                    manifest=json.loads(row["manifest"])
                    files=manifest_files(manifest)
                    results={}
                    targets=[]
                    # 只重查旧报告明确引用且本次仍登记的同一来源。新版本/新身份不读内容。
                    for name,fid,instance,old_sha,refs in self.receipt.sources:
                        item=dict(file=name,fileId=fid,exportedSourceSha256=old_sha,refs=list(refs))
                        recorded=files.get(name)
                        if manifest["root_instance"]!=self.receipt.root_id:
                            item["state"]="root_changed"
                        elif recorded is None:
                            item["state"]="no_longer_registered"
                        elif recorded[0]!=instance:
                            item["state"]="registered_identity_changed"
                        elif recorded[1]!=old_sha:
                            item["state"]="registered_version_changed"
                        else:
                            item["state"]="unavailable"
                            targets.append([name,instance,old_sha])
                        results[name]=item
                    def emit(status=None,current=lambda:True,artifact=None,artifact_current=lambda:True):
                        if status:
                            for item in status["files"]:
                                result=results[item["file"]]
                                result["state"]=item["state"]
                                result["observedSha256"]=item["observedSha256"]
                        self._guard(p,stamp,until)
                        if not current() or not artifact_current():
                            raise Denied()
                        body=dict(state="exported_sources_review",filename=self.receipt.filename,
                                  exportedReportSha256=self.receipt.report_sha256,
                                  currentArtifactVerified=bool(artifact and artifact["state"]=="unchanged"),
                                  exportedGeneration=self.receipt.generation,currentGeneration=p.generation,
                                  allSelectedSourceBytesCurrent=all(x["state"]=="unchanged" for x in results.values()),
                                  sources=list(results.values()),writes=0)
                        if artifact is not None:
                            body["artifact"]=artifact
                        return send_one(body)
                    # 原件和报告的证据句柄共同保持到响应发送；不读替换身份。
                    with ExitStack() as stack:
                        status,current=None,lambda:True
                        if targets:
                            subset=dict(root_instance=manifest["root_instance"],files=targets)
                            status,current=stack.enter_context(registered_status(row["root"],subset))
                        artifact,artifact_current=None,lambda:True
                        if include_artifact:
                            r=self.receipt
                            subset=dict(root_instance=r.output_instance,
                                        files=[[r.filename,r.artifact_instance,r.report_sha256]])
                            checked,artifact_current=stack.enter_context(registered_status(r.output_root,subset))
                            data=checked["files"]
                            artifact=dict(filename=r.filename,exportedSha256=r.report_sha256,
                                          state="unavailable",observedSha256=None)
                            if data:
                                artifact.update(state=data[0]["state"],observedSha256=data[0]["observedSha256"])
                        return emit(status,current,artifact,artifact_current)
            finally:
                p.close()
