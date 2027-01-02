"""固定只读意图。票据只存本进程、不可恢复，不接受客户端或模型提供的目标键。"""
import json,secrets,threading,time,sqlite3
from dataclasses import replace
from datetime import datetime,timezone
from contextlib import closing,contextmanager,nullcontext
import project_port as pp
import experience
import project_report as reports
import project_documents as documents

class Denied(Exception): pass
def intent(binding):
    if isinstance(binding,pp.Binding): return binding.question,binding.scope,binding.goal
    raise Denied()

class GoalHost:
    def __init__(self,connect,clock=time.monotonic,*,fence_connect=None,report_output=None):
        self.connect,self.clock=connect,clock
        self.fence_connect=fence_connect
        self.lock=threading.RLock()
        self.rows={}
        self.projects={}
        self.access_pending=set()
        self.report_output=report_output
        self.report_drafts={}

    @contextmanager
    def access_change(self,owner,enabled):
        # 关闭旧票与暂停新授权属于同一宿主操作；不持票锁等 SQLite 写锁或 COMMIT。
        with self.lock:
            if owner in self.access_pending:raise Denied()
            self.access_pending.add(owner)
            if not enabled:self.revoke(owner)
        try:yield
        finally:
            with self.lock:self.access_pending.discard(owner)
            self.release_idle_managed(owner)

    def bind_project(self,owner,project=None):
        old=None;installed=False
        try:
            with self.lock:
                self.rows={k:r for k,r in self.rows.items() if k[0]!=owner}
                self.report_drafts={k:r for k,r in self.report_drafts.items() if r["owner"]!=owner}
                old=self.projects.pop(owner,None)
                if project:
                    with project.lock:
                        b=pp.Binding(project,project.ticket,project.generation)
                        try:b.check()
                        except PermissionError:raise Denied() from None
                        self.projects[owner]=b;installed=True
        finally:
            # Managed real-folder pins are task-scoped; release without host/core lock.
            if old and old.project is not project and getattr(old.project,"managed",False):old.project.close()
            if project and not installed and getattr(project,"managed",False):project.close()

    def release_idle_managed(self,owner):
        project=None
        with self.lock:
            b=self.projects.get(owner)
            if b and getattr(b.project,"managed",False) and not any(k[0]==owner for k in self.rows):
                project=self.projects.pop(owner).project
        if project:project.close()

    def version(self,owner,review=False,personal=False,use_experience=False):
        with closing(self.connect()) as db:
            if personal:
                # Single snapshot: actual schedule revision, memory revision, ACL
                # generation and earliest possible expiry. A changed/expired source
                # invalidates the whole joined answer, even if ACL is reenabled.
                query="""SELECT (SELECT rev FROM schedule_version WHERE id=1),
                  (SELECT rev FROM memory_revision WHERE id=1),
                  coalesce((SELECT rev FROM memory_acl_epoch WHERE session=?),0),
                  (SELECT min(review_at) FROM entries WHERE kind='memory' AND review_at>?)"""
                if use_experience:query+=", (SELECT rev FROM experience_revision WHERE id=1)"
                row=db.execute(query+" WHERE EXISTS(SELECT 1 FROM memory_access WHERE session=?)",
                               (owner,datetime.now(timezone.utc).isoformat(),owner)).fetchone()
                return tuple(row) if row else None
            if review:
                query="SELECT rev"
                if use_experience:query+=", (SELECT rev FROM experience_revision WHERE id=1)"
                row=db.execute(query+" FROM schedule_version WHERE id=1 AND EXISTS(SELECT 1 FROM memory_access WHERE session=?)",
                               (owner,)).fetchone()
                return (tuple(row) if use_experience else row[0]) if row else None
            return 1 if db.execute("SELECT 1 FROM memory_access WHERE session=?",(owner,)).fetchone() else None

    def knowledge_stamp(self,owner,project):
        with closing(self.connect()) as db:
            grant=db.execute("""SELECT coalesce((SELECT rev FROM memory_acl_epoch WHERE session=?),0)
                WHERE EXISTS(SELECT 1 FROM memory_access WHERE session=?)""",(owner,owner)).fetchone()
        if not grant or project.owner!=owner:raise Denied()
        return grant[0],project.knowledge_version()

    def check(self,key,phase):
        r=self.rows.get(key)
        if key[0] in self.access_pending or not r or r[0]!=phase or self.clock()>=r[1] :
            raise Denied()
        project=isinstance(r[3],pp.Binding)
        if project:
            with r[3].project.lock:
                try:r[3].check()
                except PermissionError:raise Denied() from None
        rev=self.version(key[0],r[3].goal in pp.REVIEW_GOALS,
                         r[3].goal==pp.PERSONAL_REVIEW_GOAL,r[3].use_experience)
        if r[3].goal==pp.KB_GOAL and self.fence_connect:
            if self.knowledge_stamp(key[0],r[3].project)!=r[4]:raise Denied()
        if r[3].use_experience and (rev is None or rev[-1]!=r[4]):raise Denied()
        if rev is None or (phase=="active" and rev!=r[2]) or self.clock()>=r[1]:
            raise Denied()
        return r,rev

    def prepare(self,owner,*,goal=pp.GOAL,question=pp.QUESTION,scope=pp.SCOPE,use_experience=False,source_selection=None,followup=None):
        personal=goal==pp.PERSONAL_REVIEW_GOAL
        kb=goal==pp.KB_GOAL
        review=goal in pp.REVIEW_GOALS
        report=goal==pp.REPORT_GOAL
        if source_selection is not None and not kb:raise Denied()
        extra=()
        if followup is not None:
            if not kb or source_selection is not None or not self.fence_connect:raise Denied()
            from project_followup import bind
            extra=bind(followup)
        if report and (question!=pp.REPORT_QUESTION or scope!="未来7天" or use_experience):raise Denied()
        if type(use_experience) is not bool or (use_experience and not review):raise Denied()
        if review:
            if not self.fence_connect or type(question) is not str or not 1<=len(question.strip())<=360 or scope not in ("今天","明天","未来7天"):raise Denied()
            question=question.strip()
        elif kb:
            if scope!=pp.SCOPE:raise Denied()
            if type(question) is not str or len(question)>80:raise Denied()
            try:
                coords=documents.word_coordinates(question)
                if not coords:documents.terms(question)
            except documents.ParseRefused:raise Denied() from None
            question=question.strip()
        elif (goal,question,scope)!=(pp.GOAL,pp.QUESTION,pp.SCOPE):raise Denied()
        with self.lock:
            now=self.clock()
            self.rows={k:r for k,r in self.rows.items() if r[1]>now}
            if owner in self.access_pending or len(self.rows)>=32 or self.version(owner) is None:raise Denied()
            b=self.projects.get(owner)
            if not b:raise Denied()
            with b.project.lock:
                try:b.check()
                except PermissionError:raise Denied() from None
            selected=()
            if source_selection is not None:
                if not getattr(b.project,"managed",False):raise Denied()
                selected=b.project.bind_source_selection(b.ticket,source_selection)
            if kb and coords and (len(selected)!=2 or any(not name.lower().endswith(".docx") for _,name,_ in selected)):
                raise Denied()
            rid=secrets.token_urlsafe(24)
            bound=replace(b,goal=goal,question=question,scope=scope,use_experience=use_experience,source_scope=selected,followup=extra)
            version=self.version(owner,review,personal,use_experience)
            if version is None:raise Denied()
            scope_version=version[-1] if use_experience else None
            if kb and self.fence_connect:
                scope_version=self.knowledge_stamp(owner,b.project)
            self.rows[owner,rid]=["ready",now+60,None,bound,scope_version]
            note=(question+"；仅本次读取登记项目 "+b.project.name+" 与北京时间 "+scope+" 的本机提醒。"+
                  ("并读取与本目标相关、已由本人确认的长期记忆（最多3条），最多5个只读工具；" if personal else "最多4个只读工具；")+
                  "不外发、不写入。" if review
                  else pp.QUESTION+" 仅本次，范围："+pp.SCOPE+" "+b.project.name)
            if kb:note=("关键词「"+question+"」；仅本次只读检索已登记项目 "+b.project.name+
                " 的有界本地索引原文（含明确获准工作表的字面单元格）。非联网、非语义/向量检索、不修改文件。")
            if extra:
                if len(extra)==3:
                    note+=" 重新核对原项目版本及两条明确选择的片段（须来自不同文件）；只将每条前600字符与陈述交给本机模型，不带聊天或记忆，不保存。"
                else:
                    note+=f" 重新核对前{len(extra[1])}条片段，仅将每条前600字符和本次追问交给本机模型，不带聊天或记忆，不保存。"
            if kb and coords:
                table,row,label,value=coords
                note=f"只读对照两份 Word 的 XML 表 {table} 行 {row}，科目格 {label} 和金额格 {value}。仅展示这四格，不生成副本。"
            if selected:
                note+=" 本次结果仅限所选登记文件（不包含其他文件的匹配、冲突或补充证据）："+"；".join(name+" SHA-256 "+sha for _,name,sha in selected)+"。仍会读取整个原已批准登记项目进行版本一致性校验；这不是物理上只读取所选文件。"
            if report:
                note+=" · 预览实际资料及未决分歧，确认读取不会写文件。"
                note+=(" 未配置获准保存目录，仅可预览，不能保存。" if self.report_output is None else " 可另行确认后保存至获准的临时专用目录。")
            if use_experience:note+=" 另允许本次参考最多一条同项目、同类目标的本人已确认流程经验；仅为现有只读工具优先提示。"
            return {"state":"await_consent","requestId":rid,"note":note}

    def revoke(self,owner,rid=None):
        with self.lock:
            if rid is not None:return self.rows.pop((owner,rid),None) is not None
            self.rows={k:r for k,r in self.rows.items() if k[0]!=owner}
            self.report_drafts={k:r for k,r in self.report_drafts.items() if r["owner"]!=owner}

    def grant(self,owner,rid):
        @contextmanager
        def guard():
            with self.lock:
                try:r,_=self.check((owner,rid),"active")
                except Denied:raise PermissionError() from None
                yield r[3]
        return guard

    def confirm(self,loop,owner,rid,budget,emit):
        key=owner,rid
        with self.lock:
            r,rev=self.check(key,"ready")
            b=r[3]
            project=isinstance(b,pp.Binding)
            r[:3]=["active",min(r[1],self.clock()+budget),rev]
        try:
            question,scope,goal=intent(b)
            body,code=loop.run(owner,rid,question,"inspect",scope,goal)
            if code!=200 or body["state"]!="read_only":
                return emit({**body,"observations":[]},code,None)
            if b.goal in experience.REVIEWS and getattr(b.project,"managed",False):
                with closing(self.connect()) as db:
                    acl=db.execute("""SELECT coalesce((SELECT rev FROM memory_acl_epoch WHERE session=?),0)
                                    WHERE EXISTS(SELECT 1 FROM memory_access WHERE session=?)""",(owner,owner)).fetchone()
                if acl:
                    token=experience.offer(owner,rid,b,body,acl[0])
                    if token:body["feedbackToken"]=token
            draft=None
            if b.goal==pp.REPORT_GOAL:
                report,preview=reports.build(body,b.project.name,b.scope)
                with closing(self.connect()) as db:
                    acl=db.execute("SELECT coalesce((SELECT rev FROM memory_acl_epoch WHERE session=?),0) WHERE EXISTS(SELECT 1 FROM memory_access WHERE session=?)",(owner,owner)).fetchone()
                if not acl:raise Denied()
                # The read-only draft is a result, not a write-capability.
                with self.lock:output=self.report_output
                if output is None:
                    body["report"]={**report,"saveAvailable":False,"saveReason":"output_not_configured"}
                else:
                    token=secrets.token_urlsafe(24)
                    draft={"owner":owner,"project":b.project.key,"generation":b.generation,"revision":rev,"acl":acl[0],
                           "expires":self.clock()+120,"report":report,"preview":preview,"output":output}
                    body["report"]={**report,"saveAvailable":True,"token":token,"outputDirectory":str(output.root)}
            raw=json.dumps(body,ensure_ascii=False).encode()
            def commit_first(send_one):
                # 不反向调用核心；锁内只允许一次非阻塞、单字节的内核发送。
                with self.lock, (b.commit_guard() if project else nullcontext()):
                    if b.goal==pp.KB_GOAL and self.fence_connect:
                        # 最后复核与首字节提交间不能再切换项目或重授权限。
                        with closing(sqlite3.connect(b.project.store.path,timeout=0)) as registry, closing(self.fence_connect()) as db:
                            try:
                                registry.execute("BEGIN IMMEDIATE")
                                db.execute("BEGIN IMMEDIATE")
                                self._send_current(key,send_one)
                            except sqlite3.Error:raise Denied() from None
                    elif b.goal in pp.REVIEW_GOALS:
                        # Nonwaiting SQLite reservation closes the schedule-version/send gap.
                        # No rows are written. If an unrelated writer is active, reject rather than wait.
                        db=self.fence_connect()
                        try:
                            try:db.execute("BEGIN IMMEDIATE")
                            except sqlite3.OperationalError:raise Denied() from None
                            if draft is not None:
                                if self.report_output is not draft['output']:raise Denied()
                                self.report_drafts={k:v for k,v in self.report_drafts.items() if v["expires"]>self.clock()}
                                if len(self.report_drafts)>=32:raise Denied()
                            self._send_current(key,send_one)
                            if draft is not None:self.report_drafts[token]=draft
                        finally:
                            # No business changes. Once a byte has been sent, cleanup must not
                            # turn the response into a second error frame.
                            try:db.rollback()
                            except sqlite3.Error:pass
                            try:db.close()
                            except sqlite3.Error:pass
                    else:self._send_current(key,send_one)
            return emit(raw,code,commit_first)
        finally:
            with self.lock:self.rows.pop(key,None)
            self.release_idle_managed(owner)

    def report_cancel(self,owner,token):
        with self.lock:
            data=self.report_drafts.get(token)
            if not data or data["owner"]!=owner:raise Denied()
            self.report_drafts.pop(token,None)
            return {"state":"cancelled","writes":0}

    def report_save(self,owner,token,store,*,format_name="txt"):
        if format_name not in ("txt","docx"):raise Denied()
        # Same lock order as first-byte fencing: host -> project -> store -> DB.
        # Only a host-minted one-use token can cause the bounded filesystem write.
        with self.lock:
            data=self.report_drafts.get(token)
            if not data or data["owner"]!=owner:raise Denied()
            del self.report_drafts[token]  # consume even if stale; never silently retry a write
            if self.report_output is None or self.report_output is not data.get('output') or owner in self.access_pending or self.clock()>=data["expires"]:
                raise Denied()
            if self.version(owner,True)!=data["revision"]:raise Denied()
            p=store.open_selected(owner)
            if p is None:raise Denied()
            try:
                if (p.key,p.generation)!=(data["project"],data["generation"]):raise Denied()
                with p.lock,p.files.lock:
                    binding=pp.Binding(p,p.ticket,p.generation,goal=pp.REPORT_GOAL,question=pp.REPORT_QUESTION,scope="未来7天")
                    port=pp.ProjectPort(binding,None)
                    port.call(pp.SUMMARY,{})
                    _,preview=port.call(pp.PREVIEW,{})
                    if preview!=data["preview"]:raise Denied()
                    db=self.fence_connect()
                    try:
                        try:db.execute("BEGIN IMMEDIATE")
                        except sqlite3.OperationalError:raise Denied() from None
                        rev=db.execute("SELECT (SELECT rev FROM schedule_version WHERE id=1),coalesce((SELECT rev FROM memory_acl_epoch WHERE session=?),0) WHERE EXISTS(SELECT 1 FROM memory_access WHERE session=?)",(owner,owner)).fetchone()
                        if (not rev or tuple(rev)!=(data["revision"],data["acl"]) or owner in self.access_pending or self.clock()>=data["expires"]):
                            raise Denied()
                        binding.check()
                        save=self.report_output.save_docx if format_name=="docx" else self.report_output.save
                        return save(data["report"]["text"],data["report"]["sha256"],p.files.pin.root)
                    finally:
                        try:db.rollback()
                        except sqlite3.Error:pass
                        try:db.close()
                        except sqlite3.Error:pass
            finally:
                try:p.close()
                except (OSError,ValueError):pass

    def _send_current(self,key,send_one):
        self.check(key,"active")
        try:sent=send_one()
        except BlockingIOError:raise Denied() from None
        if sent!=1:raise Denied()
        del self.rows[key]

