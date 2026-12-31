"""One explicitly accepted local re-index job; durable metadata, no model or background polling."""
from contextlib import closing,contextmanager
from datetime import datetime,timezone
import threading,time,secrets,sqlite3,json,re,hashlib
from project_files import Refused
from local_projects import owner_key,project_key
from goal_host import Denied

ACTIVE=('accepted','reading','indexing')
LIMIT_SECONDS=45
SHA=re.compile(r"[0-9a-f]{64}")
CHANGE_STATES=("added","removed","modified","replaced")
MAX_MANIFEST_FILES=32
# 仅已知的登记授权失效类别，禁止持久化异常文本或路径。
REAPPROVAL_REASONS=frozenset((
    'pdf_changed_reapprove','pdf_missing_reapprove',
    'ocr_image_changed_reapprove','ocr_image_missing_reapprove',
    'pptx_changed_reapprove','pptx_missing_reapprove','xlsx_missing_reapprove',
    'csv_changed_reapprove','csv_missing_reapprove','root_identity_changed_reapprove',
))

def stamp():return datetime.now(timezone.utc).isoformat()
def manifest_files(manifest):
    # Only registered direct source names and NTFS identity/content digests;
    # OCR observations and document text never enter the version receipt.
    if not isinstance(manifest,dict) or not isinstance(manifest.get("root_instance"),str) or not SHA.fullmatch(manifest["root_instance"]):
        raise Refused("manifest_receipt_invalid")
    rows=manifest.get("files")
    if not isinstance(rows,list) or len(rows)>MAX_MANIFEST_FILES:raise Refused("manifest_receipt_invalid")
    files={}
    for row in rows:
        if not isinstance(row,list) or len(row)!=3:raise Refused("manifest_receipt_invalid")
        name,instance,digest=row
        if (not isinstance(name,str) or not 1<=len(name)<=255 or name in (".","..")
                or any(c in name for c in ("/","\\",":")) or any(ord(c)<32 for c in name)
                or name in files or not isinstance(instance,str) or not SHA.fullmatch(instance)
                or not isinstance(digest,str) or not SHA.fullmatch(digest)):raise Refused("manifest_receipt_invalid")
        files[name]=(instance,digest)
    return files

def manifest_digest(manifest):
    files=manifest_files(manifest)
    raw=json.dumps([manifest["root_instance"],sorted(files.items())],ensure_ascii=False,separators=(",",":")).encode()
    return hashlib.sha256(raw).hexdigest()

def source_changes(old,new,base,target):
    a,b=manifest_files(old),manifest_files(new)
    if old["root_instance"]!=new["root_instance"]:raise Refused("root_identity_changed_reapprove")
    counts={state:0 for state in CHANGE_STATES+("unchanged",)};changes=[]
    for name in sorted(a.keys()|b.keys()):
        x,y=a.get(name),b.get(name)
        state=("added" if x is None else "removed" if y is None else "replaced" if x[0]!=y[0] else "modified" if x[1]!=y[1] else "unchanged")
        counts[state]+=1
        if state!="unchanged":changes.append(dict(file=name,state=state,oldSha256=x[1] if x else None,newSha256=y[1] if y else None))
    return dict(baseGeneration=base,targetGeneration=target,baseManifestSha256=manifest_digest(old),
                targetManifestSha256=manifest_digest(new),counts=counts,files=changes)

def validated_changes(raw,row,manifest):
    # A sealed receipt is shown only against the exact currently registered target.
    # Reject malformed or inconsistent metadata instead of exposing it.
    if not isinstance(raw,str) or len(raw)>65536:return None
    try:
        receipt=json.loads(raw);current=manifest_files(manifest)
        if set(receipt)!={"baseGeneration","targetGeneration","baseManifestSha256","targetManifestSha256","counts","files"}:return None
        if receipt["baseGeneration"]!=row["base_gen"] or receipt["targetGeneration"]!=row["target_gen"]:return None
        if not isinstance(receipt["baseManifestSha256"],str) or not SHA.fullmatch(receipt["baseManifestSha256"]):return None
        if receipt["targetManifestSha256"]!=manifest_digest(manifest):return None
        counts=receipt["counts"];rows=receipt["files"]
        if set(counts)!=set(CHANGE_STATES+("unchanged",)) or any(type(v) is not int or not 0<=v<=MAX_MANIFEST_FILES for v in counts.values()):return None
        if not isinstance(rows,list) or len(rows)>2*MAX_MANIFEST_FILES:return None
        if sum(counts[s] for s in ("added","modified","replaced","unchanged"))!=len(current):return None
        if sum(counts[s] for s in ("removed","modified","replaced","unchanged"))>MAX_MANIFEST_FILES:return None
        seen=set();actual={s:0 for s in CHANGE_STATES}
        for entry in rows:
            if set(entry)!={"file","state","oldSha256","newSha256"}:return None
            name,state,x,y=entry["file"],entry["state"],entry["oldSha256"],entry["newSha256"]
            if (not isinstance(name,str) or not 1<=len(name)<=255 or name in (".","..")
                    or any(c in name for c in ("/","\\",":")) or any(ord(c)<32 for c in name) or name in seen or state not in CHANGE_STATES):return None
            if (x is not None and (not isinstance(x,str) or not SHA.fullmatch(x))) or (y is not None and (not isinstance(y,str) or not SHA.fullmatch(y))):return None
            if state=="added" and (x is not None or y is None):return None
            if state=="removed" and (x is None or y is not None or name in current):return None
            if state in ("modified","replaced") and (x is None or y is None):return None
            if state=="modified" and x==y:return None
            if state!="removed" and (name not in current or current[name][1]!=y):return None
            seen.add(name);actual[state]+=1
        if any(actual[s]!=counts[s] for s in actual):return None
        return receipt
    except (ValueError,TypeError,KeyError,AttributeError):return None

def initialize(db):
    from ports.environment.file_notice_outbox import initialize as initialize_notices
    initialize_notices(db)
    db.execute("""CREATE TABLE IF NOT EXISTS project_index_jobs(
      owner TEXT NOT NULL,project TEXT NOT NULL,job TEXT NOT NULL,base_gen TEXT NOT NULL,target_gen TEXT NOT NULL,
      acl_epoch INTEGER NOT NULL,state TEXT NOT NULL CHECK(state IN ('accepted','reading','indexing','completed','cancelled','interrupted','failed','unknown')),
      created TEXT NOT NULL,updated TEXT NOT NULL,reason TEXT,records INTEGER,passages INTEGER,
      PRIMARY KEY(owner,project))""")
    # Nullable additive migration; old completed jobs have no change receipt.
    if "source_changes" not in {row[1] for row in db.execute("PRAGMA table_info(project_index_jobs)")}:
        db.execute("ALTER TABLE project_index_jobs ADD COLUMN source_changes TEXT")


class IndexJobs:
    def __init__(self,connect,fence,host,store):
        self.connect,self.fence,self.host,self.store=connect,fence,host,store
        self.execution=threading.Lock()
    def enroll_file_notice(self,owner,session,task,project,generation,file_id,sha256,
                           *,mode,approved,current,subscribed,enabled):
        """Trusted host only. Bind consent to a registered version, never a client path."""
        from ports.environment.file_notice_outbox import FileNoticeOutbox
        scope=(owner,session,task,project,generation,file_id,sha256)
        if mode not in ("metadata","refresh") or not all(
                type(x) is str and 1<=len(x)<=128 for x in scope):
            raise Denied()
        if not all(callable(f) for f in (approved,current,subscribed,enabled)):
            raise Denied()
        def check():
            with self.host.lock,self.store.lock,closing(self.db(True)) as db:
                epoch=self.epoch(db,owner)
                if epoch is None or owner in self.host.access_pending or enabled() is not True:
                    raise Denied()
                key,gen,data=self.store.source_catalog(owner)
                if (key,gen)!=(project,generation) or not any(
                        item["fileId"]==file_id and item["sha256"]==sha256 for item in data["files"]):
                    raise Denied()
                return epoch
        version=check()
        binding=(*scope,secrets.token_hex(16))
        # Never hold a database or host lock while waiting for consent.
        if approved(mode,binding) is not True:
            raise Denied()
        with self.host.lock,self.store.lock:
            if check()!=version:
                raise Denied()
            watch=FileNoticeOutbox(self,binding,current,subscribed,enabled,mode=mode)
            if watch.epoch!=version:
                watch.close()
                raise Denied()
            return watch

    def db(self,short=False):
        d=(self.fence if short else self.connect)();d.row_factory=sqlite3.Row;return d
    @staticmethod
    def epoch(db,owner):
        r=db.execute("""SELECT coalesce((SELECT rev FROM memory_acl_epoch WHERE session=?),0)
            WHERE EXISTS(SELECT 1 FROM memory_access WHERE session=?)""",(owner,owner)).fetchone()
        return r[0] if r else None
    @staticmethod
    def public(row):
        if not row:return {"state":"none"}
        return {k:row[k] for k in ('job','state','created','updated','reason','records','passages')}
    def row(self,db,owner,key):
        return db.execute("SELECT * FROM project_index_jobs WHERE owner=? AND project=?",(owner,key)).fetchone()
    def registration(self,owner,key):
        # Metadata only; do not read or touch any file during status/recovery.
        with self.store.lock,closing(self.store.connect(True)) as d:
            r=d.execute("""SELECT p.gen,p.record_count,k.passages FROM projects p
                LEFT JOIN project_kb_meta k ON k.project=p.id AND k.gen=p.gen
                WHERE p.owner=? AND p.id=?""",(owner,key)).fetchone()
            return tuple(r) if r else None
    def registration_manifest(self,owner,key,gen):
        with self.store.lock,closing(self.store.connect(True)) as d:
            row=self.store._row(d,owner,key)
            if row["gen"]!=gen:raise Denied()
            try:return json.loads(row["manifest"])
            except ValueError:raise Refused("manifest_receipt_invalid") from None
    def _snapshot(self,owner,key,db):
        epoch=self.epoch(db,owner)
        if owner in self.host.access_pending or epoch is None or self.store.selected(owner)!=key:raise Denied()
        r=self.row(db,owner,key);response=self.public(r)
        if r and r["state"]=="completed":
            reg=self.registration(owner,key)
            response["resultCurrent"]=bool(reg and reg[0]==r["target_gen"])
            # Do not return a receipt after ACL revoke/regrant, obsolete generation,
            # or from an old job that predates the additive migration.
            if response["resultCurrent"] and epoch==r["acl_epoch"] and r["source_changes"] is not None:
                receipt=validated_changes(r["source_changes"],r,self.registration_manifest(owner,key,r["target_gen"]))
                if receipt is not None:response["sourceChanges"]=receipt
                else:response["sourceChangesUnavailable"]=True
        return epoch,response
    def status(self,owner,key):
        owner_key(owner);project_key(key)
        with self.host.lock,self.store.lock,closing(self.db(True)) as db:
            if owner in self.host.access_pending or self.epoch(db,owner) is None or self.store.selected(owner)!=key:raise Denied()
            r=self.row(db,owner,key)
            if r and r["state"] in ACTIVE and not self.execution.locked():
                self.reconcile(dict(r),interrupted=True,interrupted_reason="execution_not_active")
            return self._snapshot(owner,key,db)[1]
    def bound_status(self,owner,key):
        # status may reconcile a stopped worker; the subsequent read is inert.
        self.status(owner,key)
        with self.host.lock,self.store.lock,closing(self.db(True)) as db:
            db.execute("BEGIN");snapshot=self._snapshot(owner,key,db)
        def commit(send_one):
            with self.host.lock,self.store.lock,closing(self.db(True)) as db:
                db.execute("BEGIN IMMEDIATE")
                if self._snapshot(owner,key,db)!=snapshot:raise Denied()
                if send_one()!=1:raise OSError("index_status_first_byte_unavailable")
                db.rollback()
        return snapshot[1],commit
    @contextmanager
    def exclusive(self):
        # Old synchronous entry point shares the same resource exclusion.
        if not self.execution.acquire(False):raise Refused("index_job_busy")
        try:yield
        finally:self.execution.release()
    def start(self,owner,key):
        owner_key(owner);project_key(key)
        if not self.execution.acquire(False):raise Refused("index_job_busy")
        try:
            with self.host.lock,self.store.lock,closing(self.db(True)) as db,db:
                db.execute("BEGIN IMMEDIATE")
                epoch=self.epoch(db,owner)
                if owner in self.host.access_pending or epoch is None or self.store.selected(owner)!=key:raise Denied()
                reg=self.registration(owner,key)
                if not reg:raise Denied()
                if db.execute("SELECT 1 FROM project_index_jobs WHERE state IN ('accepted','reading','indexing') LIMIT 1").fetchone():raise Refused("index_job_busy")
                job=dict(owner=owner,project=key,job=secrets.token_hex(16),base_gen=reg[0],target_gen=secrets.token_hex(16),acl_epoch=epoch)
                now=stamp()
                db.execute("""INSERT INTO project_index_jobs(owner,project,job,base_gen,target_gen,acl_epoch,state,created,updated,reason,records,passages,source_changes) VALUES(?,?,?,?,?,?,'accepted',?,?,NULL,NULL,NULL,NULL)
                    ON CONFLICT(owner,project) DO UPDATE SET job=excluded.job,base_gen=excluded.base_gen,target_gen=excluded.target_gen,
                    acl_epoch=excluded.acl_epoch,state='accepted',created=excluded.created,updated=excluded.updated,reason=NULL,records=NULL,passages=NULL,source_changes=NULL""",
                    (owner,key,job['job'],job['base_gen'],job['target_gen'],epoch,now,now))
                return job,self.public(self.row(db,owner,key))
        except BaseException:
            self.execution.release();raise
    def active(self,db,j):
        r=self.row(db,j['owner'],j['project'])
        if not r or r['job']!=j['job'] or r['state'] not in ACTIVE:raise Denied()
        return r
    def guard(self,j,deadline):
        if time.monotonic()>=deadline:raise Refused("index_deadline")
        with self.host.lock,self.store.lock,closing(self.db(True)) as db:
            self.active(db,j)
            if j['owner'] in self.host.access_pending or self.epoch(db,j['owner'])!=j['acl_epoch'] or not self.store.current(j['owner'],j['project'],j['base_gen']):raise Denied()
    def stage(self,j,state,receipt=None):
        # Only idempotent metadata transition; no host/project lock while waiting briefly.
        with closing(self.db()) as db,db:
            db.execute("PRAGMA busy_timeout=500")
            db.execute("BEGIN IMMEDIATE");self.active(db,j)
            db.execute("UPDATE project_index_jobs SET state=?,updated=?,source_changes=? WHERE owner=? AND project=? AND job=?", (state,stamp(),json.dumps(receipt,ensure_ascii=False,separators=(",",":")) if receipt is not None else None,j['owner'],j['project'],j['job']))
    def cancel(self,owner,key,job):
        owner_key(owner);project_key(key)
        if type(job) is not str or len(job)!=32:raise ValueError()
        with closing(self.db(True)) as db,db:
            db.execute("BEGIN IMMEDIATE");r=self.row(db,owner,key)
            if not r or r['job']!=job:raise Denied()
            if r['state'] not in ACTIVE:return self.public(r),409
            db.execute("UPDATE project_index_jobs SET state='cancelled',reason='user_cancelled',updated=?,source_changes=NULL WHERE owner=? AND project=? AND job=?",(stamp(),owner,key,job))
            return self.public(self.row(db,owner,key)),200
    def select(self,owner,key):
        # Validate the requested project before invalidating a live task; lock host->store->main.
        with self.host.lock,self.store.lock:
            with closing(self.store.connect(True)) as pr:self.store._row(pr,owner,key)
            with closing(self.db(True)) as db,db:
                db.execute("BEGIN IMMEDIATE")
                db.execute("""UPDATE project_index_jobs SET state='cancelled',reason='selection_changed',updated=?,source_changes=NULL
                    WHERE owner=? AND project<>? AND state IN ('accepted','reading','indexing')""",(stamp(),owner,key))
            self.store.select(owner,key)
    def remove(self,owner,key):
        with self.host.lock,self.store.lock:
            # Prevent a precommit worker from using a removed project; no metadata survives explicit removal.
            # Keep cancellation durable before the existing project removal transaction.
            with closing(self.store.connect(True)) as pr:self.store._row(pr,owner,key)
            with closing(self.db(True)) as db,db:
                db.execute("BEGIN IMMEDIATE")
                db.execute("UPDATE project_index_jobs SET state='cancelled',reason='registration_removed',updated=?,source_changes=NULL WHERE owner=? AND project=? AND state IN ('accepted','reading','indexing')",(stamp(),owner,key))
            self.store.remove(owner,key)
            with closing(self.db(True)) as db,db:
                db.execute("BEGIN IMMEDIATE");db.execute("DELETE FROM project_index_jobs WHERE owner=? AND project=?",(owner,key))
    def reconcile(self,j,interrupted=False,reason="read_unavailable",interrupted_reason="restart_no_commit"):
        # Resolve the cross-DB crash window solely from the exact preassigned target generation.
        # Never retry a source read or overwrite a terminal cancellation.
        with self.host.lock,self.store.lock,closing(self.db(True)) as db,db:
            db.execute("BEGIN IMMEDIATE")
            r=self.row(db,j['owner'],j['project'])
            if not r or r['job']!=j['job'] or r['state'] not in ACTIVE:return
            reg=self.registration(j['owner'],j['project'])
            if reg and reg[0]==j['target_gen']:
                state,reason,records,passages='completed',None,reg[1],reg[2]
            elif reg and reg[0]==j['base_gen']:
                state='interrupted' if interrupted else 'failed';records=passages=None
                if interrupted:reason=interrupted_reason
            else:
                state,reason,records,passages='unknown','registration_changed',None,None
            db.execute("""UPDATE project_index_jobs SET state=?,reason=?,records=?,passages=?,updated=?,source_changes=CASE WHEN ?='completed' THEN source_changes ELSE NULL END
                WHERE owner=? AND project=? AND job=?""",(state,reason,records,passages,stamp(),state,j['owner'],j['project'],j['job']))
    def recover(self):
        with closing(self.db()) as db:
            all_active=[dict(r) for r in db.execute("SELECT * FROM project_index_jobs WHERE state IN ('accepted','reading','indexing')")]
        for j in all_active:self.reconcile(j,interrupted=True)
    @contextmanager
    def commit_fence(self,deadline):
        # A routine scheduler write may briefly own SQLite. Retry acquisition only,
        # before any index work; never repeat a transaction that has entered the body.
        until=min(deadline,time.monotonic()+.5)
        while True:
            with self.host.lock,self.store.lock,closing(self.db(True)) as db:
                try:db.execute("BEGIN IMMEDIATE")
                except sqlite3.OperationalError as exc:
                    if not any(word in str(exc).lower() for word in ("locked","busy")) or time.monotonic()>=until:raise
                else:
                    try:
                        yield db
                        db.commit()
                    except BaseException:
                        db.rollback();raise
                    return
            time.sleep(min(.025,max(0,until-time.monotonic())))

    def run(self,j):
        # Called only by the HTTP thread that admitted this one global operation.
        # The browser may leave; acceptance still binds the selected project and ACL.
        deadline=time.monotonic()+LIMIT_SECONDS;pin=None
        try:
            self.guard(j,deadline);self.stage(j,'reading')
            old_manifest=self.registration_manifest(j['owner'],j['project'],j['base_gen'])
            pin,prepared=self.store.prepare_refresh(j['owner'],j['project'],j['base_gen'],j['target_gen'],lambda:self.guard(j,deadline))
            receipt=source_changes(old_manifest,pin.manifest(),j['base_gen'],j['target_gen'])
            self.guard(j,deadline);self.stage(j,'indexing',receipt)
            # No scan, model call, socket send or unbounded waiting inside this fence.
            with self.commit_fence(deadline) as db:
                self.active(db,j)
                if time.monotonic()>=deadline or j['owner'] in self.host.access_pending or self.epoch(db,j['owner'])!=j['acl_epoch'] or not self.store.current(j['owner'],j['project'],j['base_gen']) or not pin.current():raise Denied()
                # Bind the staged receipt to the still-current base and pinned target.
                if manifest_digest(self.registration_manifest(j['owner'],j['project'],j['base_gen']))!=receipt['baseManifestSha256'] or manifest_digest(pin.manifest())!=receipt['targetManifestSha256']:raise Denied()
                if json.loads(self.active(db,j)['source_changes'] or '{}')!=receipt:raise Denied()
                # Commit index first; if process dies before metadata commit, recover() compares generation.
                self.store.commit_refresh(j['owner'],j['project'],j['base_gen'],j['target_gen'],pin,prepared)
                db.execute("""UPDATE project_index_jobs SET state='completed',updated=?,reason=NULL,records=?,passages=?
                    WHERE owner=? AND project=? AND job=?""",(stamp(),len(prepared[0]),len(prepared[2]),j['owner'],j['project'],j['job']))
            self.host.bind_project(j['owner'],None)
        except Exception as exc:
            reason='authorization_or_selection_changed' if isinstance(exc,Denied) else (('source_scope_reapproval' if str(exc) in REAPPROVAL_REASONS else 'source_requires_review') if isinstance(exc,Refused) else ('local_store_busy' if isinstance(exc,sqlite3.OperationalError) and any(w in str(exc).lower() for w in ('locked','busy')) else 'read_unavailable'))
            # Never persist exception text: it may contain a path.
            try:self.reconcile(j,reason=reason)
            except (sqlite3.Error,OSError):pass  # active state remains for explicit restart recovery
        finally:
            try:
                if pin:pin.close()
            finally:self.execution.release()
