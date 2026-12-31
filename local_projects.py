"""持久项目登记与有界摘录。仅可信宿主 register() 接受明确授权的本地目录。"""
from pathlib import Path
from contextlib import closing
from dataclasses import dataclass
from datetime import date
import json,re,secrets,sqlite3,threading,time
from project_files import PinnedFiles,Refused,digest
import project_documents as docs

def h(text):return digest(text.encode())
def encode(x):return json.dumps(x,ensure_ascii=False,sort_keys=True)
def owner_key(owner):
 if not isinstance(owner,str) or not re.fullmatch(r"[-_a-zA-Z0-9]{1,64}",owner):raise Refused("invalid_owner")
 return owner
def project_key(key):
 if not isinstance(key,str) or not re.fullmatch(r"[0-9a-f]{32}",key):raise Refused("invalid_project")
 return key
def extract(key,gen,pin):
 rows=[];excluded=0
 for name,x in sorted(pin.sources.items()):
  if name.casefold().endswith((".docx",".png",".pdf",".xlsx",".pptx",".csv")):continue  # ordinary document paragraphs are not verified decisions
  fid=h(key+"\0"+name)[:24]
  for ln,quote in enumerate(x["text"].splitlines(),1):
   try:
    dt,kind,topic,value=quote.split("|",3)
    date.fromisoformat(dt)
    if kind not in ("说明","事件","决策") or not 1<=len(topic)<=80 or not 1<=len(value)<=240 or len(quote)>360:raise ValueError()
   except ValueError:
    if quote.strip():excluded+=1
    continue
   ref=h("\0".join((key,gen,fid,x["instance"],x["sha256"],str(ln),quote)))
   rows.append(dict(date=dt,kind=kind,topic=topic,value=value,source=dict(ref=ref,project=key,file_id=fid,file_instance=x["instance"],
              file=name,content_sha256=x["sha256"],registration=gen,line=ln,quote=quote)))
 rows.sort(key=lambda x:(x["date"],x["source"]["file"],x["source"]["line"]))
 if len(rows)>24 or sum(x["kind"]=="说明" for x in rows)>4:raise Refused("record_limit")
 return rows,excluded

@dataclass(frozen=True,eq=False)
class Ticket:
 expires:float

class LocalProjects:
 def __init__(self,path):
  self.path=Path(path);self.lock=threading.RLock()
  self.path.parent.mkdir(parents=True,exist_ok=True)
  # Refuse any existing non-project database before making changes.
  if self.path.exists():
   with closing(sqlite3.connect(self.path.resolve().as_uri()+"?mode=ro",uri=True,timeout=2)) as check:
    tables={x[0] for x in check.execute("SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'")}
    if not tables<={"projects","project_rows","project_selection","project_passages","project_kb_meta"}:raise Refused("not_project_index_database")
  with closing(self.connect()) as db,db:
   db.executescript("""PRAGMA journal_mode=WAL;
   CREATE TABLE IF NOT EXISTS projects(id TEXT PRIMARY KEY,owner TEXT NOT NULL,name TEXT NOT NULL,root TEXT NOT NULL,gen TEXT NOT NULL,manifest TEXT NOT NULL,excluded INTEGER NOT NULL,record_count INTEGER NOT NULL);
   CREATE TABLE IF NOT EXISTS project_rows(project TEXT NOT NULL,pos INTEGER NOT NULL,body TEXT NOT NULL,PRIMARY KEY(project,pos),FOREIGN KEY(project) REFERENCES projects(id) ON DELETE CASCADE);
   CREATE TABLE IF NOT EXISTS project_selection(owner TEXT PRIMARY KEY,project TEXT NOT NULL,FOREIGN KEY(project) REFERENCES projects(id) ON DELETE CASCADE);
   CREATE TABLE IF NOT EXISTS project_passages(project TEXT NOT NULL,pos INTEGER NOT NULL,body TEXT NOT NULL,
       PRIMARY KEY(project,pos),FOREIGN KEY(project) REFERENCES projects(id) ON DELETE CASCADE);
   CREATE TABLE IF NOT EXISTS project_kb_meta(project TEXT PRIMARY KEY,gen TEXT NOT NULL,passages INTEGER NOT NULL,unsupported TEXT NOT NULL,
       FOREIGN KEY(project) REFERENCES projects(id) ON DELETE CASCADE);
   """)
 def connect(self,readonly=False):
  if readonly:db=sqlite3.connect(self.path.resolve().as_uri()+"?mode=ro",uri=True,timeout=2)
  else:db=sqlite3.connect(self.path,timeout=5)
  db.row_factory=sqlite3.Row
  db.execute("PRAGMA foreign_keys=ON")
  if not readonly:db.execute("PRAGMA secure_delete=ON")
  return db
 def _row(self,db,owner,key):
  row=db.execute("SELECT * FROM projects WHERE owner=? AND id=?",(owner_key(owner),project_key(key))).fetchone()
  if not row:raise Refused("project_not_registered")
  return row
 def _index_data(self,key,gen,pin):
  rows,excluded=extract(key,gen,pin)
  try:passages=docs.passages(key,gen,pin)
  except docs.ParseRefused as e:raise Refused(str(e)) from None
  return rows,excluded,passages
 def _write_index(self,db,key,gen,pin,prepared=None):
  rows,excluded,passages=prepared if prepared is not None else self._index_data(key,gen,pin)
  db.execute("DELETE FROM project_passages WHERE project=?",(key,))
  db.executemany("INSERT INTO project_passages VALUES(?,?,?)",[(key,i,encode(x)) for i,x in enumerate(passages)])
  db.execute("""INSERT INTO project_kb_meta VALUES(?,?,?,?) ON CONFLICT(project) DO UPDATE SET
       gen=excluded.gen,passages=excluded.passages,unsupported=excluded.unsupported""",
       (key,gen,len(passages),encode(pin.unsupported)))
  db.execute("DELETE FROM project_rows WHERE project=?",(key,))
  db.executemany("INSERT INTO project_rows VALUES(?,?,?)",[(key,i,encode(x)) for i,x in enumerate(rows)])
  db.execute("UPDATE projects SET gen=?,manifest=?,excluded=?,record_count=? WHERE id=?",(gen,encode(pin.manifest()),excluded,len(rows),key))
 def register(self,owner,name,root,ocr_names=(),pdf_grant=None,*,xlsx_grant=None,pptx_grant=None,csv_grant=None,guard=None):
  """Host-only: caller obtained explicit directory approval. No HTTP/model dispatch to this method."""
  owner_key(owner)
  if not isinstance(name,str) or not 1<=len(name.strip())<=60 or any(ord(x)<32 for x in name):raise Refused("invalid_project_name")
  guard=guard or (lambda:None);guard()
  pin=PinnedFiles(root,ocr_names,pdf_grant=pdf_grant,xlsx_grant=xlsx_grant,pptx_grant=pptx_grant,csv_grant=csv_grant,guard=guard)
  try:
   with self.lock:
    key=secrets.token_hex(16);gen=secrets.token_hex(16)
    with closing(self.connect()) as db,db:
     db.execute("BEGIN IMMEDIATE");guard()
     if db.execute("SELECT COUNT(*) FROM projects WHERE owner=?",(owner,)).fetchone()[0]>=16:raise Refused("project_limit")
     # Each directory registration is scoped to owner; do not silently reuse another project.
     db.execute("INSERT INTO projects VALUES(?,?,?,?,?,?,?,?)",(key,owner,name.strip(),str(pin.root),gen,"{}",0,0))
     self._write_index(db,key,gen,pin);guard()
     if not pin.current():raise Refused("directory_changed")
    return key
  finally:pin.close()
 def list(self,owner):
  owner_key(owner)
  with self.lock,closing(self.connect(True)) as db:
   selected=db.execute("SELECT project FROM project_selection WHERE owner=?",(owner,)).fetchone()
   projects=[]
   for x in db.execute("SELECT id,name,record_count,excluded,manifest,gen FROM projects WHERE owner=? ORDER BY name,id",(owner,)):
    kb=db.execute("SELECT passages,unsupported FROM project_kb_meta WHERE project=? AND gen=?",(x["id"],x["gen"])).fetchone()
    projects.append(dict(id=x["id"],name=x["name"],records=x["record_count"],omitted=x["excluded"],
      unsupported=json.loads(x["manifest"])["skipped"],kbIndexed=bool(kb),passages=kb[0] if kb else 0,
      unsupportedFiles=json.loads(kb[1]) if kb else []))
   return dict(selected=selected[0] if selected else None,projects=projects)
 def source_catalog(self,owner):
  # 只读当前登记清单，不打开源文件、不返回正文或路径。
  with self.lock,closing(self.connect(True)) as db:
   key=self.selected(owner)
   if not key:raise Refused("project_not_current")
   row=self._row(db,owner,key);gen=row["gen"]
   if not db.execute("SELECT 1 FROM project_kb_meta WHERE project=? AND gen=?",(key,gen)).fetchone():
    raise Refused("knowledge_reindex_required")
   files=[dict(file=name,fileId=h(key+"\0"+name)[:24],sha256=sha)
          for name,_,sha in json.loads(row["manifest"])["files"]]
   return key,gen,dict(state="registered_sources",generation=gen,files=files)
 def selected_status(self,owner):
  owner_key(owner)
  with self.lock,closing(self.connect(True)) as db:
   row=db.execute("""SELECT p.id,p.gen,p.name,p.record_count,p.excluded,k.passages
      FROM project_selection s JOIN projects p ON p.id=s.project AND p.owner=s.owner
      LEFT JOIN project_kb_meta k ON k.project=p.id AND k.gen=p.gen
      WHERE s.owner=?""",(owner,)).fetchone()
   if not row:return None
   return (row["id"],row["gen"],dict(state="indexed_metadata",name=row["name"],records=row["record_count"],
       omitted=row["excluded"],kbIndexed=row["passages"] is not None,passages=row["passages"] or 0))
 def select(self,owner,key):
  with self.lock,closing(self.connect()) as db,db:
   db.execute("BEGIN IMMEDIATE");self._row(db,owner,key)
   db.execute("INSERT INTO project_selection VALUES(?,?) ON CONFLICT(owner) DO UPDATE SET project=excluded.project",(owner,key))
 def refresh(self,owner,key):
  """User explicitly requests re-index of already approved directory; no arbitrary new path."""
  with self.lock:
   with closing(self.connect(True)) as db:row=self._row(db,owner,key)
   manifest=json.loads(row["manifest"]);ocr_index=manifest.get("ocr_images",{});pdf_index=manifest.get("pdf_ocr")
   pin=PinnedFiles(row["root"],tuple(ocr_index),ocr_index,pdf_index["grant"] if pdf_index else None,pdf_index,xlsx_grant=manifest.get("xlsx_grant"),pptx_grant=manifest.get("pptx_grant"),csv_grant=manifest.get("csv_grant"))
   try:
    if pin.root_identity!=json.loads(row["manifest"])["root_instance"]:raise Refused("root_identity_changed_reapprove")
    with closing(self.connect()) as db,db:
     db.execute("BEGIN IMMEDIATE");self._row(db,owner,key)
     self._write_index(db,key,secrets.token_hex(16),pin)
     if not pin.current():raise Refused("directory_changed")
   finally:pin.close()
 def prepare_refresh(self,owner,key,base_gen,target_gen,guard):
  # Short metadata snapshot; file parsing happens outside the global store lock.
  with self.lock,closing(self.connect(True)) as db:
   row=dict(self._row(db,owner,key))
   if row["gen"]!=base_gen or not self.current(owner,key,base_gen):raise Refused("source_changed_refresh_required")
  guard()
  manifest=json.loads(row["manifest"]);images=manifest.get("ocr_images",{});pdf=manifest.get("pdf_ocr")
  pin=PinnedFiles(row["root"],tuple(images),images,pdf["grant"] if pdf else None,pdf,guard=guard,xlsx_grant=manifest.get("xlsx_grant"),pptx_grant=manifest.get("pptx_grant"),csv_grant=manifest.get("csv_grant"))
  try:
   if pin.root_identity!=manifest["root_instance"]:raise Refused("root_identity_changed_reapprove")
   data=self._index_data(key,target_gen,pin);guard()
   if not pin.current():raise Refused("directory_changed")
   return pin,data
  except BaseException:pin.close();raise
 def commit_refresh(self,owner,key,base_gen,target_gen,pin,data):
  # Caller holds host->store and main transaction cancellation fence; no source parsing here.
  with self.lock,closing(self.connect()) as db,db:
   db.execute("PRAGMA busy_timeout=0");db.execute("BEGIN IMMEDIATE")
   if self._row(db,owner,key)["gen"]!=base_gen or not self.current(owner,key,base_gen) or not pin.current():raise Refused("source_changed_refresh_required")
   self._write_index(db,key,target_gen,pin,data)
   if not pin.current():raise Refused("directory_changed")
 def remove(self,owner,key):
  with self.lock:
   with closing(self.connect()) as db,db:
    db.execute("BEGIN IMMEDIATE");self._row(db,owner,key);db.execute("DELETE FROM projects WHERE id=?",(key,))
   # Logical removal + secure_delete; checkpoint may be busy if another reader exists.
   with closing(self.connect()) as db:db.execute("PRAGMA wal_checkpoint(TRUNCATE)").fetchone()
 def selected(self,owner):
  owner_key(owner)
  with self.lock,closing(self.connect(True)) as db:
   row=db.execute("SELECT project FROM project_selection WHERE owner=?",(owner,)).fetchone()
   return row[0] if row else None
 def open_selected(self,owner,ttl=60):
  # Prepare only reads persisted registration metadata. Actual file handles are opened
  # after the explicit consent, when the first project.summary_counts tool executes.
  with self.lock,closing(self.connect(True)) as db:
   key=self.selected(owner)
   if not key:return None
   row=self._row(db,owner,key)
   return RegisteredProject(self,owner,row,ttl)
 def current(self,owner,key,gen):
  # Calling path already holds store lock (including first-byte commit_guard).
  with closing(self.connect(True)) as db:
   return bool(db.execute("""SELECT 1 FROM projects p JOIN project_selection s ON p.id=s.project AND p.owner=s.owner
                             WHERE p.owner=? AND p.id=? AND p.gen=?""",(owner,key,gen)).fetchone())

class StoreFiles:
 def __init__(self,project):self.project,self.pin=project,None;self.lock=project.store.lock
 def catalog(self,t):
  p=self.project
  with self.lock:
   if p.closed or t is not p.ticket or time.monotonic()>=t.expires or (self.pin is not None and not self.pin.current()) or not p.store.current(p.owner,p.key,p.generation):return {}
   return {"project":"registered"}
class RegisteredProject:
 """ProjectPort compatibility, task-scoped real source pins + persistent extracted rows."""
 managed=True
 def __init__(self,store,owner,row,ttl):
  self.store,self.owner,self.key,self.name,self.generation=store,owner,row["id"],row["name"],row["gen"]
  self.lock=threading.RLock();self.closed=False;self.ticket=Ticket(time.monotonic()+ttl)
  self.files=StoreFiles(self);self.rows=None;self.excluded=0;self.kb_rows=None
  self.kb_observer=None
  self.pending_reports={}
  self.timer=threading.Timer(ttl,self.close);self.timer.daemon=True;self.timer.start()
 def knowledge_version(self):
  # 同一只读连接观察登记库提交。任何登记变化都保守要求重新授权。
  with self.lock,self.store.lock:
   if self.closed:raise PermissionError()
   if self.kb_observer is None:
    uri=self.store.path.resolve().as_uri()+"?mode=ro"
    self.kb_observer=sqlite3.connect(uri,uri=True,timeout=0,check_same_thread=False)
   return self.kb_observer.execute("PRAGMA data_version").fetchone()[0]
 def guard(self,t):
  if not self.files.catalog(t):raise Refused("project_not_current")
 def ensure_source(self,t):
  # Called only by the consent-gated project tools; no raw source read on prepare.
  if self.rows is not None:return
  with self.store.lock,closing(self.store.connect(True)) as db:
   self.guard(t);row=self.store._row(db,self.owner,self.key)
   manifest=json.loads(row["manifest"]);ocr_index=manifest.get("ocr_images",{});pdf_index=manifest.get("pdf_ocr")
   pin=PinnedFiles(row["root"],tuple(ocr_index),ocr_index,pdf_index["grant"] if pdf_index else None,pdf_index,xlsx_grant=manifest.get("xlsx_grant"),pptx_grant=manifest.get("pptx_grant"),csv_grant=manifest.get("csv_grant"))
   try:
    if encode(pin.manifest())!=row["manifest"] or row["gen"]!=self.generation:raise Refused("source_changed_refresh_required")
    rows,excluded=extract(self.key,self.generation,pin)
    actual=[json.loads(x[0]) for x in db.execute("SELECT body FROM project_rows WHERE project=? ORDER BY pos",(self.key,))]
    if rows!=actual or excluded!=row["excluded"] or len(rows)!=row["record_count"]:raise Refused("index_evidence_changed")
    if not pin.current():raise Refused("directory_changed")
    self.guard(t)
    self.files.pin=pin;self.rows=rows;self.excluded=excluded
   except BaseException:pin.close();raise
 def view(self,t):
  with self.lock:
   self.guard(t);self.ensure_source(t)
   grouped={}
   for e in self.rows:
    if e["kind"]=="决策":grouped.setdefault((e["date"],e["topic"]),[]).append(e)
   conflicts=[dict(status="unresolved",statements=items) for items in grouped.values() if len({x["value"] for x in items})>1]
   self.guard(t)
   return {"summary":[e for e in self.rows if e["kind"]=="说明"],"timeline":self.rows,"conflicts":conflicts,
           "excluded_unconfirmed_rows":self.excluded}
 def bind_source_selection(self,t,selection):
  with self.lock,self.store.lock:
   self.guard(t)
   key,gen,catalog=self.store.source_catalog(self.owner)
   if (type(selection) is not dict or set(selection)!={"generation","files"}
       or (key,gen)!=(self.key,self.generation) or selection["generation"]!=gen
       or type(selection["files"]) is not list or not 2<=len(selection["files"])<=3):
    raise Refused("source_selection_changed")
   by={x["fileId"]:x for x in catalog["files"]};chosen=[]
   for x in selection["files"]:
    if (type(x) is not dict or set(x)!={"fileId","sha256"} or type(x["fileId"]) is not str
        or x["fileId"] not in by or x["sha256"]!=by[x["fileId"]]["sha256"]):
     raise Refused("source_selection_changed")
    f=by[x["fileId"]];chosen.append((f["fileId"],f["file"],f["sha256"]))
   if len({x[0] for x in chosen})!=len(chosen):raise Refused("source_selection_changed")
   return tuple(chosen)
 def word_pair(self,rows,scope,coords):
  from file_copy_port import read_pinned
  if len(scope)!=2:raise Refused("word_scope")
  table,line,label,value=coords
  pairs=[]
  for fid,name,sha in scope:
   if not name.lower().endswith(".docx") or fid!=digest((self.key+"\0"+name).encode())[:24]:raise Refused("word_scope")
   pin=self.files.pin
   identity,raw=read_pinned(pin.root,name)
   if identity!=pin.sources[name]["instance"] or digest(raw)!=sha:raise Refused("source_changed")
   # 索引摘要已整体重建核验。再比对每格的完整原段，拒绝截断和多段。
   segments=docs.docx_segments(raw,literal_only=True,literal_tables=True,single=True)
   pair=[]
   for cell in (label,value):
    hits=[x for x in rows if x["file_id"]==fid and x["locator"]=="docx_table_cell_paragraph"
          and (x["table"],x["row"],x["cell"])==(table,line,cell)]
    if len(hits)!=1:raise Refused("word_cell_unavailable")
    item=hits[0]
    if (item["start"]!=1 or item["end"]!=len(item["quote"]) or
        (f"docx_table_{table}_{line}_{cell}_1",item["number"],item["quote"]) not in segments):
     raise Refused("word_cell_incomplete")
    pair.append(item)
   pairs.append(pair)
  status=docs.word_budget_status(pairs)
  return dict(items=pairs[0]+pairs[1],matchedPassages=4,matchedFiles=2,truncated=False,
              method="word_pair",budgetStatus=status,budgetDifference=status=="different")

 def knowledge(self,t,query,source_scope=()):
  with self.lock:
   self.guard(t);self.ensure_source(t)
   if self.kb_rows is None:
    with self.store.lock,closing(self.store.connect(True)) as db:
     self.guard(t)
     meta=db.execute("SELECT passages,unsupported FROM project_kb_meta WHERE project=? AND gen=?",(self.key,self.generation)).fetchone()
     if not meta:raise Refused("knowledge_reindex_required")
     pin=self.files.pin
     try:recreated=docs.passages(self.key,self.generation,pin)
     except docs.ParseRefused as e:raise Refused(str(e)) from None
     indexed=[json.loads(row[0]) for row in db.execute("SELECT body FROM project_passages WHERE project=? ORDER BY pos",(self.key,))]
     if indexed!=recreated or meta[0]!=len(indexed) or json.loads(meta[1])!=pin.unsupported:raise Refused("knowledge_index_changed")
     self.guard(t);self.kb_rows=indexed;self.omitted_formats=json.loads(meta[1])
   self.guard(t)
   rows,records,omitted=self.kb_rows,self.rows,self.omitted_formats
   xlsx=self.files.pin.xlsx_source
   names=None
   if source_scope:
    # 原登记项目整体仍做字节版本校验；只有明确选中的资料参与匹配、冲突与漏项判断。
    ids={(fid,name,sha) for fid,name,sha in source_scope}
    names={name for _,name,_ in source_scope}
    def selected(r):return (r["file_id"],r["file"],r["content_sha256"]) in ids
    rows=[r for r in rows if selected(r)]
    records=[r for r in records if selected(r["source"])]
    omitted=[r for r in omitted if r["file"] in names]
    if xlsx is not None and xlsx["file"] not in names:xlsx=None
   # 仅已授权范围的空 OCR 页元数据，不加入搜索引用，不宣称页面无内容。
   pdf_no_text=[dict(file=name,page=page["page"],content_sha256=source["sha256"],render_sha256=page["render_sha256"])
       for name,source in self.files.pin.sources.items() if names is None or name in names
       for page in source.get("pdf_ocr",{}).get("pages",[]) if not page["lines"]]
   coords=docs.word_coordinates(query)
   result=self.word_pair(rows,source_scope,coords) if coords else docs.search(rows,query)
   conflicts,truncated=([],False) if coords or "cellAddress" in result else docs.registered_conflicts(records,query)
   self.guard(t)
   return {**result,"unsupported":omitted,"indexedPassages":len(rows),
           "conflicts":conflicts,"conflictsTruncated":truncated,
           **({"selectedSources":[dict(fileId=fid,file=name,sha256=sha) for fid,name,sha in source_scope]} if source_scope else {}),
           **({"xlsxSources":[xlsx]} if xlsx is not None else {}),
           **({"pdfNoTextPages":pdf_no_text} if pdf_no_text else {})}
 def resolve(self,t,ref):
  with self.lock:
   self.guard(t);self.ensure_source(t)
   row=next((x["source"] for x in self.rows if x["source"]["ref"]==ref),None)
   if row is None:raise Refused("ref_not_current")
   self.guard(t);return row
 def close(self):
  with self.lock,self.store.lock:
   if self.closed:return
   self.closed=True;self.timer.cancel()
   self.pending_reports.clear()
   if self.kb_observer is not None:self.kb_observer.close()
   if self.files.pin:self.files.pin.close()

