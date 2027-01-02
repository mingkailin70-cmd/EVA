"""A chat intent can prepare only an explicit, registered, read-only comparison."""
from threading import Event, Lock
from secrets import token_urlsafe
from chat_capabilities import checked_proposal, ProposalError
from project_numeric_compare import (_position_selection, deliver_numeric_comparison,
                                     deliver_keyed_numeric_comparison)
from project_files import Refused

TOOL = "project.compare_values"


def _selection(raw, files, keyed):
    fields={"fileId","sha256","sheet","valueColumn","firstRow","lastRow"}
    if keyed:
        fields.add("keyColumn")
    if type(raw) is not dict or set(raw)!=fields:
        raise Refused("comparison_scope")
    pos=_position_selection(tuple(raw[k] for k in
        ("fileId","sha256","sheet","valueColumn","firstRow","lastRow")))
    matches=[f for f in files if (f["fileId"],f["sha256"])==pos[:2]]
    if len(matches)!=1:
        raise Refused("comparison_source_changed")
    name=matches[0]["file"]
    # Alpha 只接已获准 CSV/XLSX 列选择；不猜 Word/PPT XML 坐标。
    if not ((name.lower().endswith(".csv") and pos[2] is None)
            or (name.lower().endswith(".xlsx") and type(pos[2]) is str)):
        raise Refused("comparison_sheet_changed")
    if keyed:
        k=raw["keyColumn"]
        if type(k) is not int or not 1<=k<=32 or k==pos[3]:
            raise Refused("comparison_scope")
        pos=pos[:3]+(k,)+pos[3:]
    return pos, {**raw,"file":name}


def prepare_chat_comparison(store,drafts,owner,epoch,payload,*,current,at=None):
    """Authenticated host calls with user-selected fields, not a model payload."""
    fields={"draftToken","query","left","right","metric","unit","alignment"}
    if type(payload) is not dict or set(payload)!=fields or not callable(current):
        raise PermissionError("comparison_scope")
    query=payload["query"]
    try:
        proposal=checked_proposal({"tool":TOOL,"query":query})
    except ProposalError:
        raise PermissionError("invalid_chat_comparison") from None
    if proposal["query"]!=query or current(owner,epoch) is not True:
        raise PermissionError("chat_scope_changed")
    draft=drafts.consume(owner,payload["draftToken"],epoch,at=at)
    if draft!={"tool":TOOL,"query":query}:
        raise PermissionError("chat_draft_changed")
    alignment=payload["alignment"]
    if alignment not in ("explicit_position","explicit_text_key","explicit_key_sum"):
        raise Refused("comparison_scope")
    metric,unit=payload["metric"],payload["unit"]
    if any(type(v) is not str or not v.strip() or v!=v.strip()
           or len(v)>80 or any(ord(c)<32 for c in v) for v in (metric,unit)):
        raise Refused("comparison_scope")
    project=store.open_selected(owner)
    if project is None:raise Refused("project_not_current")
    try:
        version=project.knowledge_version()
        key,gen,metadata=store.source_catalog(owner)
        if (key,gen)!=(project.key,project.generation):
            raise Refused("comparison_generation")
        keyed=alignment in ("explicit_text_key","explicit_key_sum")
        left,lshown=_selection(payload["left"],metadata["files"],keyed)
        right,rshown=_selection(payload["right"],metadata["files"],keyed)
        if left[0]==right[0] or not keyed and left[-1]-left[-2]!=right[-1]-right[-2]:
            raise Refused("comparison_scope")
        if current(owner,epoch) is not True or project.knowledge_version()!=version:
            raise PermissionError("comparison_scope_changed")
        project.guard(project.ticket)
        preview=ComparisonPreview(project,owner,epoch,current,version,left,right,
                                  metric,unit,alignment)
        return preview,dict(state="await_consent",requestId=preview.request_id,
                            tool=TOOL,query=query,left=lshown,right=rshown,
                            metric=metric,unit=unit,unitVerified=False,alignment=alignment,
                            note=("确认后按完全相同的文本键汇总所选原值；缺失值、公式或不完整组不参与计算，不猜单位，不写文件。"
                                  if alignment=="explicit_key_sum" else
                                  "确认后仅比较已选择的登记文件原值，不猜单位、公式或行对应关系，不写文件。"),writes=0)
    except BaseException:
        project.close()
        raise


class ComparisonPreview:
    """One original registered-project lease, solely a local read confirmation."""
    def __init__(self,project,owner,epoch,current,version,left,right,metric,unit,alignment):
        self.project,self.owner,self.epoch,self.current=project,owner,epoch,current
        self.version=version
        self.left,self.right,self.metric,self.unit,self.alignment=left,right,metric,unit,alignment
        self.request_id=token_urlsafe(24)
        self.stop=Event()
        self.lock=Lock()
        self.used=False
        self.active=False
        self.report_stage=None
        self.goal_stage=None
        self.analysis_stage=None

    def cancel(self):
        # 运行中只撤销，等原比较函数退出后释放文件句柄。
        self.stop.set()
        with self.lock:
            self.used=True
            close=not self.active
        if self.report_stage is not None:self.report_stage.cancel()
        elif self.goal_stage is not None:self.goal_stage.cancel()
        elif self.analysis_stage is not None:self.analysis_stage.cancel()
        elif close:self.project.close()

    def confirm(self,owner,request_id,confirmed,send_one,*,report_output=None,report_format="docx",goal_host=None,analysis=False):
        if owner!=self.owner or request_id!=self.request_id or type(confirmed) is not bool or not callable(send_one):
            raise PermissionError("comparison_confirmation")
        if sum((report_output is not None, goal_host is not None, analysis is True)) > 1:
            raise PermissionError('comparison_followup_exclusive')
        if (report_output is not None or goal_host is not None) and self.alignment not in ("explicit_text_key","explicit_key_sum"):
            raise PermissionError("report_requires_keyed_comparison")
        with self.lock:
            if self.used or self.stop.is_set():
                raise PermissionError("comparison_confirmation")
            self.used=True
            self.active=True
        p=self.project
        binding=(self.owner,p.key,p.generation,self.left,self.right,self.metric,self.unit,self.alignment)
        def scope(*actual):
            return (not self.stop.is_set() and actual==binding
                    and self.current(owner,self.epoch) is True
                    and p.knowledge_version()==self.version)
        try:
            if not confirmed:return {"state":"dismissed","writes":0}
            func=(deliver_keyed_numeric_comparison if self.alignment in ("explicit_text_key","explicit_key_sum")
                  else deliver_numeric_comparison)
            # 原工具在两边原实例及版本保持期间核对并同步发回结果。
            def deliver(result):
                stage=None
                if report_output is not None:
                    from numeric_report_stage import NumericReportStage
                    stage=NumericReportStage(self,result,report_output,report_format)
                elif goal_host is not None:
                    from numeric_evidence_goal import NumericEvidenceGoalStage
                    stage=NumericEvidenceGoalStage(self,result,goal_host)
                elif analysis:
                    from comparison_analysis import ComparisonAnalysis
                    stage=ComparisonAnalysis(self,result)
                try:
                    response=send_one({**result,"writes":0})
                    if stage is None:return response
                    if not scope(*binding):raise PermissionError("comparison_scope_changed")
                    with self.lock:
                        if self.stop.is_set():raise PermissionError("comparison_scope_changed")
                        if goal_host is not None:self.goal_stage=stage
                        elif analysis:self.analysis_stage=stage
                        else:self.report_stage=stage
                    # 仅可信宿主持有后续阶段对象；HTTP只发送原比较回执。
                    return response,stage
                except BaseException:
                    if stage is not None:stage.cancel()
                    raise
            kwargs={"alignment":self.alignment} if self.alignment!="explicit_position" else {}
            return func(p,p.ticket,self.left,self.right,self.metric,self.unit,scope,deliver,**kwargs)
        finally:
            self.stop.set()
            with self.lock:self.active=False
            if self.report_stage is None and self.goal_stage is None and self.analysis_stage is None:p.close()


class ChatComparisons:
    """Hold one short-lived, server-owned selection per conversation."""
    def __init__(self):
        self.lock = Lock()
        self.entries = {}
        self.reports = {}

    def _expire(self, owner, offer):
        with self.lock:
            item = self.entries.get(owner)
            if not item or item[0] is not offer:
                return
            del self.entries[owner]
        offer.cancel()

    def prepare(self, store, drafts, owner, epoch, payload, current):
        from threading import Timer
        from time import monotonic
        until = monotonic() + 60
        def live(user, version):
            return monotonic() < until and current(user, version) is True
        offer, review = prepare_chat_comparison(store, drafts, owner, epoch, payload, current=live)
        timer = Timer(60, self._expire, args=(owner, offer))
        timer.daemon = True
        with self.lock:
            if owner not in self.entries and len(self.entries) >= 16:
                offer.cancel()
                raise PermissionError()
            old = self.entries.get(owner)
            self.entries[owner] = (offer, timer)
            from numeric_evidence_goal import NumericEvidenceGoalStage
            previous=self.reports.get(owner)
            from comparison_analysis import ComparisonAnalysis
            if type(previous) in (NumericEvidenceGoalStage, ComparisonAnalysis):
                del self.reports[owner]
            else:
                previous=None
        if previous:previous.cancel()
        if old:
            old[1].cancel()
            old[0].cancel()
        timer.start()
        return review

    def _drop_report(self, owner, stage):
        with self.lock:
            if self.reports.get(owner) is not stage:
                return
            del self.reports[owner]
        stage.cancel()

    def _retain_followup(self, owner, stage):
        from threading import Timer
        with self.lock:
            if owner not in self.reports and len(self.reports)>=16:
                raise PermissionError()
            old = self.reports.get(owner)
            self.reports[owner] = stage
        if old:
            old.cancel()
        timer = Timer(60,self._drop_report,args=(owner,stage))
        timer.daemon = True
        timer.start()

    def _goal_stage(self, owner, offer_id):
        from numeric_evidence_goal import NumericEvidenceGoalStage
        with self.lock:
            stage = self.reports.get(owner)
            if type(stage) is not NumericEvidenceGoalStage or stage.offer_id != offer_id:
                raise PermissionError()
            return stage

    def goal_preview(self, owner, offer_id, indices, spec, now):
        stage = self._goal_stage(owner, offer_id)
        try:
            return stage.preview(owner, indices, spec, now)
        finally:
            if stage.state == "cancelled":
                self._drop_report(owner, stage)

    def goal_decision(self, owner, offer_id, nonce, confirmed, now):
        stage = self._goal_stage(owner, offer_id)
        try:
            return stage.confirm(owner, nonce, confirmed=confirmed, now=now)
        finally:
            if stage.state != "preview":
                self._drop_report(owner, stage)

    def goal_cancel(self, owner, offer_id):
        stage = self._goal_stage(owner, offer_id)
        result = stage.cancel()
        self._drop_report(owner, stage)
        return result


    def _analysis_stage(self, owner, offer_id):
        from comparison_analysis import ComparisonAnalysis
        with self.lock:
            stage = self.reports.get(owner)
            if type(stage) is not ComparisonAnalysis or stage.offer_id != offer_id:
                raise PermissionError()
            return stage

    def analysis_preview(self, owner, offer_id, question, infer):
        stage = self._analysis_stage(owner, offer_id)
        try:
            return stage.preview(owner, question, infer)
        except BaseException:
            self._drop_report(owner,stage)
            raise
        finally:
            if stage.state == "cancelled": self._drop_report(owner,stage)

    def analysis_decision(self, owner, offer_id, nonce, confirmed, deliver):
        stage = self._analysis_stage(owner,offer_id)
        try:
            return stage.confirm(owner,nonce,confirmed,deliver)
        finally:
            if stage.state != "preview": self._drop_report(owner,stage)

    def analysis_cancel(self, owner, offer_id):
        stage = self._analysis_stage(owner,offer_id)
        self._drop_report(owner,stage)
        return {"state":"cancelled","writes":0}

    def report_decision(self, owner, nonce, confirmed):
        if type(nonce) is not str or type(confirmed) is not bool:
            raise ValueError()
        with self.lock:
            stage = self.reports.get(owner)
            from numeric_report_stage import NumericReportStage
            if type(stage) is not NumericReportStage:
                raise PermissionError()
        try:
            result = stage.confirm(owner, nonce, confirmed=confirmed)
            if result["state"] == "saved":
                try:
                    result["path"] = stage.host_receipt()["path"]
                except PermissionError:
                    return {"state":"unverified"}
            return result
        finally:
            if stage.state != "preview":
                self._drop_report(owner, stage)

    def decide(self, owner, request_id, confirmed, deliver, *, output=None, fmt=None, goal_host=None, analysis=False):
        if type(confirmed) is not bool or type(request_id) is not str or sum((goal_host is not None, fmt is not None, analysis is True)) > 1:
            raise ValueError()
        with self.lock:
            item = self.entries.get(owner)
            if not item or item[0].request_id != request_id:
                raise PermissionError()
            del self.entries[owner]
        offer, timer = item
        timer.cancel()
        if not confirmed:
            offer.cancel()
            return deliver({"state":"dismissed","writes":0})
        if analysis:
            result, stage = offer.confirm(owner,request_id,True,lambda row:row,analysis=True)
            try:
                self._retain_followup(owner,stage)
                result["analysisOffer"] = stage.offer_id
                stage.guard()
                return deliver(result)
            except BaseException:
                self._drop_report(owner,stage)
                stage.cancel()
                raise
        if goal_host is not None:
            result, stage = offer.confirm(owner,request_id,True,lambda row:row,goal_host=goal_host)
            try:
                choices = stage.choices(owner)
                if not choices:
                    stage.cancel()
                    return deliver(result)
                self._retain_followup(owner, stage)
                result["goalOffer"] = dict(id=stage.offer_id, choices=choices)
                return deliver(result)
            except BaseException:
                self._drop_report(owner,stage)
                stage.cancel()
                raise

        if fmt is None:
            return offer.confirm(owner, request_id, True, deliver)
        if output is None or fmt not in ("docx","xlsx") or offer.alignment=="explicit_position":
            offer.cancel()
            raise PermissionError()
        result, stage = offer.confirm(owner,request_id,True,lambda row:row,
                                      report_output=output,report_format=fmt)
        try:
            stage.build()
            preview = stage.host_review()
            self._retain_followup(owner, stage)
            result["report"] = dict(nonce=preview["binding"][-1],text=preview["text"],
                                    sha256=preview["sha256"],directory=str(output.root),format=fmt)
            stage.guard()
            return deliver(result)
        except BaseException:
            self._drop_report(owner,stage)
            stage.cancel()
            raise
