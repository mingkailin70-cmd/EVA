"""Host-only, independently confirmed report from authorized origin observations."""
from copy import deepcopy
from datetime import datetime, timezone
from pathlib import Path
import secrets
import time

import public_web
from ports.web.origin_summary import summarize
from project_report import TempOutput, render_report_docx, sha


def _claim_lines(summary, receipt, numbers):
    # 仅记录同批受信结果，逐项回查摘要中的原文和两种SHA；不把缺失当反对。
    pair=tuple(receipt["pair"])
    result=receipt["result"]
    if (pair not in [tuple(x) for x in summary["candidate_pairs"]] or len(pair)!=2
            or result.get("claim_proven") is not False or result.get("factual_independence_verified") is not False
            or result.get("publisher_independence_verified") is not False or result.get("writes")!=0):
        raise PermissionError("claim_report_scope_changed")
    by_url={o["url"]:o for o in summary["observations"]}
    evidence={}
    for item in result["evidence"]:
        url=item["url"]
        if (url not in pair or url in evidence or item["label"] not in ("支持","反对")):
            raise PermissionError("claim_report_evidence_changed")
        o=by_url[url]
        if (item["body_sha256"]!=o["body_sha256"] or (item["excerpt"],item["sha256"]) not in
                zip(o["excerpts"],o["excerpt_sha256"])):
            raise PermissionError("claim_report_evidence_changed")
        evidence[url]=item
    expected="insufficient" if len(evidence)!=2 else "conflict" if len({e["label"] for e in evidence.values()})==2 else "agree"
    origin_status=next((o["status"] for o in summary["origin_checks"] if tuple(o["urls"])==pair),"unknown")
    if expected!=result["verdict"] or origin_status!=result["origin_status"]:
        raise PermissionError("claim_report_result_changed")
    outcomes={"conflict":"两份摘录意见冲突，不能得出事实结论。","agree":"两份摘录判断同向，但不能得出事实结论。","insufficient":"摘录不足，不能作双源判断。"}
    lines=["", "三、已确认的陈述核验（仅本机模型判断）", "待核陈述："+receipt["claim"],
           "判断："+outcomes[expected],"事实与来源独立性均未证实；共同来源或引用关系不得独立计数。"]
    for url in pair:
        item=evidence.get(url)
        lines.append(f"来源 {numbers[url]}（{url}）："+(item["label"] if item else "不足；没有取得支持/反对的有效引文。"))
        if item:
            lines.extend(["判别引用："+item["excerpt"],"摘录 SHA-256："+item["sha256"],"正文 SHA-256："+item["body_sha256"]])
    return lines


def _draft(summary, claim=None):
    now = datetime.now(timezone.utc)
    lines = ["网页原文证据与陈述核验报告（观察及模型判断）" if claim else "网页原文证据报告（仅记录观察）", "检索主题：" + summary["term"],
             "仅所选陈述经本机模型比较；事实独立性未验证；不能据此确认结论或排除冲突。" if claim else "语义一致性未评估；事实独立性未验证；不能据此确认结论或排除冲突。",
             "", "一、原站观察及匹配摘录"]
    sources = summary["observations"]
    if not any(o["excerpt_sha256"] for o in sources):
        raise ValueError("no_matching_origin_excerpt")
    numbers = {}
    for i, o in enumerate(sources, 1):
        if o["trust"] != "origin_tls":
            raise PermissionError("origin_report_requires_verified_transport")
        observed = datetime.fromisoformat(o["observed_at"])
        if observed.tzinfo is None or not 0 <= (now - observed).total_seconds() <= 180:
            raise PermissionError("origin_report_source_expired")
        numbers[o["url"]] = i
        lines.extend([f"来源 {i}：{o['url']}", f"发布者标识：{o['publisher']}",
                      "原站响应 SHA-256：" + o["body_sha256"], "观察时间：" + o["observed_at"]])
        for text, h in zip(o["excerpts"], o["excerpt_sha256"]):
            lines.extend(["原文摘录：" + text, "摘录 SHA-256：" + h])
        if not o["excerpts"]:
            lines.append("无匹配摘录；此来源不构成支持证据。")
    lines.extend(["", "二、来源关系（仅观察，不推断事实独立性）"])
    reasons = {"same_publisher": "发布者相同", "same_body": "响应内容相同",
               "same_excerpt": "摘录相同", "shared_passage": "片段重叠",
               "declared_same_canonical": "声明的规范地址相同"}
    states = {"unknown": "来源关系未知", "cross_reference": "观察到交叉引用",
              "shared_upstream": "观察到共同上游线索",
              "distinct_editorial_sources": "观察到不同编辑来源，不能证明事实独立"}
    for item in summary["exclusions"]:
        a,b = item["urls"]
        lines.append(f"来源 {numbers[a]} / {numbers[b]}：{reasons[item['reason']]}，不计为独立候选。")
    for item in summary["origin_checks"]:
        a,b = item["urls"]
        lines.append(f"来源 {numbers[a]} / {numbers[b]}：{states[item['status']]}。")
    if not summary["candidate_pairs"]:
        lines.append("不同发布者的可比较原文证据不足。")
    if claim:
        lines.extend(_claim_lines(summary,claim,numbers))
        lines.extend(["", "四、待核事项", "需人工复核所选陈述及原文；未证实事实真伪或因果关系。"])
    else:
        lines.extend(["", "三、待核事项", "需人工核对摘录中的一致、差异及冲突；未判定语义、事实真伪或因果关系。"])
    text = "\n".join(lines)
    digest = sha(text.encode("utf-8"))
    # 预览时也校验正式 DOCX 的真实可渲染性，不延迟到确认后发现无效字符。
    render_report_docx(text, digest)
    return text, digest


class OriginReport:
    """Called by the trusted controller; not a JSON/HTTP/Agent tool surface."""

    def __init__(self, desk, output):
        if type(output) is not TempOutput:
            raise PermissionError("dedicated_output_required")
        self.desk, self.output = desk, output

    def _snapshot_locked(self, owner, session, task):
        if owner != session:
            raise PermissionError("origin_report_session")
        desk = self.desk
        c = desk._compare_locked(owner, task, public_web.network())
        if c["pending"] is not None or not c["records"] or c.get("evaluating"):
            raise PermissionError("origin_report_incomplete")
        records = deepcopy(c["records"])
        def current(user, supplied_session, supplied_task):
            return (user == supplied_session == owner and supplied_task == task
                    and desk._compare_locked(owner, task, public_web.network()) is c
                    and c["pending"] is None and c["records"] == records)
        summary = summarize(owner, session, task, c["term"], records, current)
        claim=c.get("last_claim")
        if claim and claim["revision"]!=c.get("revision",0):
            raise PermissionError("claim_report_scope_changed")
        text, digest = _draft(summary,claim)
        if not current(owner, session, task):
            raise PermissionError("origin_report_scope_changed")
        binding = (owner, session, task, c.get("revision", 0), c["route"], records,
                   str(self.output.root), self.output.instance, claim["id"] if claim else None, digest)
        return c, text, digest, binding

    def preview(self, owner, session, task, *, expected_binding=None):
        """Return the exact draft and destination; no file writes."""
        with self.desk.lock:
            c, text, digest, binding = self._snapshot_locked(owner, session, task)
            if expected_binding is not None and binding != expected_binding:
                raise PermissionError("origin_report_stage_changed")
            nonce = secrets.token_urlsafe(24)
            c["origin_report"] = (nonce, binding, min(c["until"], time.monotonic()+60))
            return dict(state="preview", text=text, sha256=digest, nonce=nonce,
                        directory=str(self.output.root), writes=0)

    def save(self, owner, session, task, nonce, digest, *, host_confirmed=False,
             expected_binding=None, commit_check=None):
        """Consume the one-shot host confirmation and revalidate before exclusive creation."""
        if host_confirmed is not True:
            raise PermissionError("origin_report_confirmation")
        # 锁住授权登记，拒绝读取中、注销、更新后的旧预览，直至文件读回完成。
        with self.desk.lock:
            c, text, expected, binding = self._snapshot_locked(owner, session, task)
            if expected_binding is not None and binding != expected_binding:
                raise PermissionError("origin_report_stage_changed")
            token = c.get("origin_report")
            if (not token or token[0] != nonce or token[1] != binding
                    or expected != digest or time.monotonic() >= token[2]):
                raise PermissionError("origin_report_binding_changed")
            del c["origin_report"]
            self.desk._compare_locked(owner, task, public_web.network())
            # TempOutput pins its exact directory and creates/reads back a new OOXML file.
            if commit_check is not None and (not callable(commit_check) or commit_check() is not True):
                raise PermissionError("origin_report_stage_cancelled")
            return self.output.save_docx(text, expected, Path(__file__).resolve().parent)

ORIGIN_REPORT_PREVIEW = "web.report_preview"


class OriginReportStage:
    """Host-only bridge after actual ResearchDesk confirmed origin observations.

    current is the trusted task-version predicate; the controller must update
    it synchronously with the task's cancellation/approval lifecycle. It must
    not acquire desk.lock. No model-supplied URL, ticket, payload or file path.
    """

    def __init__(self, report, owner, task, current):
        from threading import RLock
        if type(report) is not OriginReport or not callable(current) or current() is not True:
            raise PermissionError("origin_stage_scope")
        self._report, self._owner, self._task = report, owner, task
        self._current, self._lock = current, RLock()
        self._state, self._preview, self._receipt = "new", None, None
        with report.desk.lock:
            self._compare, _, _, self._binding = report._snapshot_locked(owner, owner, task)

    def guard(self):
        with self._lock:
            try:
                if self._state not in ("new", "preview") or self._current() is not True:
                    raise PermissionError("origin_stage_scope")
                with self._report.desk.lock:
                    c, _, _, binding = self._report._snapshot_locked(
                        self._owner, self._owner, self._task)
                    if c is not self._compare or binding != self._binding:
                        raise PermissionError("origin_stage_changed")
                    if self._preview is not None:
                        token = c.get("origin_report")
                        if (not token or token[0] != self._preview["nonce"]
                                or token[1] != binding or time.monotonic() >= token[2]):
                            raise PermissionError("origin_stage_preview_changed")
            except Exception:
                self.cancel()
                raise

    def steps(self):
        return {ORIGIN_REPORT_PREVIEW: ((), self._build)}

    def _build(self):
        with self._lock:
            if self._state != "new":
                raise PermissionError("origin_stage_already_attempted")
            self.guard()
            try:
                self._preview = self._report.preview(self._owner, self._owner, self._task,
                                                     expected_binding=self._binding)
                self._state = "preview"
                self.guard()
                # 模型只看状态，源文和确认密钥由宿主保管。
                return {"state": "awaiting_confirmation",
                        "sources": len(self._binding[5]), "writes": 0}
            except Exception:
                self.cancel()
                raise

    def host_review(self):
        with self._lock:
            if self._state != "preview":
                raise PermissionError("origin_stage_not_prepared")
            self.guard()
            return deepcopy(self._preview)

    def confirm(self, owner, nonce, *, confirmed):
        from project_report import WriteUncertain
        with self._lock:
            if (self._state != "preview" or owner != self._owner or type(confirmed) is not bool
                    or type(nonce) is not str or nonce != self._preview["nonce"]):
                raise PermissionError("origin_stage_confirmation")
            if not confirmed:
                return self.cancel()
            self.guard()
            preview = self._preview
            self._state = "saving"
            try:
                saved = self._report.save(owner, owner, self._task, nonce, preview["sha256"],
                        host_confirmed=True, expected_binding=self._binding, commit_check=self._current)
                if (type(saved) is not dict or saved.get("state") != "saved" or saved.get("writes") != 1
                        or saved.get("report_sha256") != preview["sha256"]
                        or type(saved.get("bytes")) is not int or saved["bytes"] < 1
                        or not isinstance(saved.get("sha256"), str)
                        or len(saved["sha256"]) != 64):
                    self._state = "uncertain"
                    return {"state": "unverified"}
                # 真实 TempOutput.save_docx 已对原文档文件身份和字节读回，只保留可追溯摘要。
                self._receipt = {
                    "owner": owner, "compare": self._task, "revision": self._binding[3],
                    "sources": [dict(url=consent.url, request_id=consent.request_id,
                                     trust=page["receipt"]["trust"],
                                     body_sha256=page["receipt"]["digest"],
                                     observed_at=page["receipt"]["observed_at"],
                                     excerpt_sha256=[p["sha256"] for p in page["passages"]])
                                for consent, result in self._binding[5] for page in result["pages"]],
                    "artifact": {k: saved[k] for k in ("filename", "path", "sha256", "bytes", "report_sha256")}
                }
                self._state = "completed"
                return {"state": "saved", "filename": saved["filename"],
                        "sha256": saved["sha256"], "writes": 1}
            except WriteUncertain:
                self._state = "uncertain"
                return {"state": "unverified"}
            except Exception:
                self._state = "failed"
                raise
            finally:
                self._discard_preview()

    def host_receipt(self):
        with self._lock:
            if self._state != "completed" or self._current() is not True:
                raise PermissionError("origin_stage_no_receipt")
            return deepcopy(self._receipt)

    def _discard_preview(self):
        # 只清理本阶段的预览令牌，不影响新的用户读取或其他预览。
        with self._report.desk.lock:
            c = self._report.desk.compares.get(self._task)
            if self._preview and c is self._compare and c["owner"] == self._owner:
                token = c.get("origin_report")
                if token and token[0] == self._preview["nonce"] and token[1] == self._binding:
                    c.pop("origin_report")
            self._preview = None

    def cancel(self):
        with self._lock:
            if self._state in ("new", "preview"):
                self._state = "cancelled"
                self._discard_preview()
                return {"state": "cancelled", "writes": 0}
            return {"state": self._state}


class OriginRecoveryStage:
    """Expose only an edit request after a scoped observation, never a search grant."""
    target = "web.revise_query"

    def __init__(self, desk, owner, task, current):
        self.desk, self.owner, self.task, self.current = desk, owner, task, current
        self._review = None
        with desk.lock:
            c = desk._compare_locked(owner, task, public_web.network())
            self._compare, self._revision = c, c.get("revision", 0)
            self._records = deepcopy(c["records"])
        self.guard()

    def guard(self):
        if self.current() is not True:
            raise PermissionError("origin_recovery_expired")
        with self.desk.lock:
            c = self.desk._compare_locked(self.owner, self.task, public_web.network())
            if (c is not self._compare or c["pending"] is not None or
                    c.get("revision", 0) != self._revision or c["records"] != self._records):
                raise PermissionError("origin_recovery_changed")

    def steps(self):
        return {self.target: ((), self._prepare)}

    def _prepare(self):
        self.guard()
        result = self.desk.compare_review(self.owner, self.task, expected=self._records)
        self.guard()
        if result.get("recovery", {}).get("state") != "no_matching_origin_excerpt":
            raise PermissionError("origin_recovery_not_needed")
        self._review = result["recovery"]
        return {"state": "needs_user_query", "writes": 0}

    def host_review(self):
        self.guard()
        if self._review is None:
            raise PermissionError("origin_recovery_not_prepared")
        return deepcopy(self._review)


def plan_origin_stage(report, owner, task, current):
    """Choose a preview from observed evidence. Neither branch writes or sends."""
    if type(report) is not OriginReport or current() is not True:
        raise PermissionError("origin_stage_scope")
    probe = OriginRecoveryStage(report.desk, owner, task, current)
    result = report.desk.compare_review(owner, task, expected=probe._records)
    stage = probe if result.get("recovery") else OriginReportStage(report, owner, task, current)
    probe.guard()
    return stage
