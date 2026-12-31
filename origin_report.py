"""Host-only, independently confirmed report from authorized origin observations."""
from copy import deepcopy
from datetime import datetime, timezone
from pathlib import Path
import secrets
import time

import public_web
from ports.web.origin_summary import summarize
from project_report import TempOutput, render_report_docx, sha


def _draft(summary):
    now = datetime.now(timezone.utc)
    lines = ["网页原文证据报告（仅记录观察）", "检索主题：" + summary["term"],
             "语义一致性未评估；事实独立性未验证；不能据此确认结论或排除冲突。",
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
        if c["pending"] is not None or not c["records"]:
            raise PermissionError("origin_report_incomplete")
        records = deepcopy(c["records"])
        def current(user, supplied_session, supplied_task):
            return (user == supplied_session == owner and supplied_task == task
                    and desk._compare_locked(owner, task, public_web.network()) is c
                    and c["pending"] is None and c["records"] == records)
        summary = summarize(owner, session, task, c["term"], records, current)
        text, digest = _draft(summary)
        if not current(owner, session, task):
            raise PermissionError("origin_report_scope_changed")
        binding = (owner, session, task, c.get("revision", 0), c["route"], records,
                   str(self.output.root), self.output.instance, digest)
        return c, text, digest, binding

    def preview(self, owner, session, task):
        """Return the exact draft and destination; no file writes."""
        with self.desk.lock:
            c, text, digest, binding = self._snapshot_locked(owner, session, task)
            nonce = secrets.token_urlsafe(24)
            c["origin_report"] = (nonce, binding, min(c["until"], time.monotonic()+60))
            return dict(state="preview", text=text, sha256=digest, nonce=nonce,
                        directory=str(self.output.root), writes=0)

    def save(self, owner, session, task, nonce, digest, *, host_confirmed=False):
        """Consume the one-shot host confirmation and revalidate before exclusive creation."""
        if host_confirmed is not True:
            raise PermissionError("origin_report_confirmation")
        # 锁住授权登记，拒绝读取中、注销、更新后的旧预览，直至文件读回完成。
        with self.desk.lock:
            c, text, expected, binding = self._snapshot_locked(owner, session, task)
            token = c.get("origin_report")
            if (not token or token[0] != nonce or token[1] != binding
                    or expected != digest or time.monotonic() >= token[2]):
                raise PermissionError("origin_report_binding_changed")
            del c["origin_report"]
            self.desk._compare_locked(owner, task, public_web.network())
            # TempOutput pins its exact directory and creates/reads back a new OOXML file.
            return self.output.save_docx(text, expected, Path(__file__).resolve().parent)
