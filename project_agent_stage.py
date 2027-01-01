"""Consent-backed KB registration for a unified HostRun/ToolRun.

The host creates a stage only inside GoalHost.confirm's active lease.  Models
may select the fixed tool name; neither paths nor queries are tool arguments.
"""
from threading import Lock
import project_port as pp


class KnowledgeStage:
    def __init__(self, guard, owner, question, scope):
        self._lease = guard
        self._lock = Lock()
        self._used = False
        self._display = None
        with guard() as binding:
            if (type(binding) is not pp.Binding
                    or (binding.goal, binding.question, binding.scope)
                    != (pp.KB_GOAL, question, scope)
                    or getattr(binding.project, "owner", None) != owner
                    or not getattr(binding.project, "managed", False)):
                raise PermissionError("knowledge_scope_required")
            self._binding = binding
            self._port = pp.ProjectPort(binding, guard)
            binding.check()

    def guard(self):
        # 必须仍为本次激活的会话、授权项目与原登记版本。
        with self._lease() as binding:
            if binding is not self._binding:
                raise PermissionError("knowledge_scope_changed")
            binding.check()

    def steps(self):
        return {pp.KB_SEARCH: ((), self._search)}

    def _search(self):
        with self._lock:
            self.guard()
            if self._used:
                raise PermissionError("knowledge_already_attempted")
            self._used = True
            summary, display = self._port.call(pp.KB_SEARCH, {})
            self.guard()
            self._display = display
            return summary

    def host_review(self):
        with self._lock:
            self.guard()
            if self._display is None:
                raise PermissionError("knowledge_not_complete")
            # 只交可信宿主；发送首字节仍需原 GoalHost 权限与版本检查。
            from copy import deepcopy
            return deepcopy(self._display)


def confirm_knowledge(host, owner, request_id, budget, dispatch, emit, *, export=None, infer=None):
    """Reuse one-shot GoalHost consent, first-byte guard and file cleanup.

    dispatch(stage) is the trusted unified planner/dispatcher adapter. Register
    stage.steps() and invoke stage.guard() alongside the other active guards.
    It must not publish raw observations independently of emit's final fence.
    """
    from goal_host import Denied

    attached = False

    class Bridge:
        def run(self, session, rid, question, mode, scope, goal):
            if session != owner or rid != request_id or mode != "inspect" or goal != pp.KB_GOAL:
                raise Denied()
            stage = KnowledgeStage(host.grant(owner, request_id), owner, question, scope)
            dispatch(stage)
            review = stage.host_review()
            nonlocal attached
            followup=getattr(stage._binding,"followup",())
            if followup:
                if infer is None:raise Denied()
                from project_followup import answer
                reply=answer(followup,review,infer,stage.guard)
                offer={}
                if export is not None and reply["state"] == "cited" and review.get("method") != "word_pair":
                    # Export only exact, fully visible citations, not generated prose.
                    cited = {row["ref"]: row for row in reply["sources"]}
                    approved = [row for row in review["items"] if row["ref"] in cited]
                    if (len(approved) == len(cited) and approved
                            and all(row["quote"] == cited[row["ref"]]["quote"]
                                    and (row["file"].lower().endswith((".txt",".md"))
                                         or (row["file"].lower().endswith(".docx")
                                             and row["locator"] in ("paragraph","docx_table_cell_paragraph")))
                                    for row in approved)):
                        export.bind(host, owner, stage._binding, review,
                                    allowed_refs=tuple(cited))
                        attached = True
                        if hasattr(export,"offer_id"):
                            offer["excerptOffer"]=export.offer_id
                return dict(state="read_only",completion="project_passage_answer",
                            writes=0,observations=[],reply=reply,**offer),200
            offer={}
            eligible = (review["method"] != "word_pair" and not review.get("conflicts") and not review.get("conflictsTruncated")
                        and any(row["file"].lower().endswith((".txt",".md")) or
                                (row["file"].lower().endswith(".docx") and row["locator"] in ("paragraph","docx_table_cell_paragraph")) or
                                (row["file"].lower().endswith(".xlsx") and row["locator"]=="xlsx_cell") or
                                (row["file"].lower().endswith(".pdf") and row["locator"]=="pdf_ocr_line") or
                                (row["file"].lower().endswith(".pptx") and (row["locator"]=="pptx_table_cell_paragraph" or
                                 (row["locator"].startswith("pptx_slide_") and row["locator"].endswith("_paragraph"))))
                                for row in review["items"]))
            if export is not None and eligible:
                export.bind(host, owner, stage._binding, review)
                attached = True
                if hasattr(export,"offer_id"):
                    offer["excerptOffer"]=export.offer_id
            return dict(state="read_only", completion="registered_project_kb_search",**offer,
                        writes=0, observations=[{"tool": pp.KB_SEARCH, "data": review}]), 200

    if export is None:
        return host.confirm(Bridge(), owner, request_id, budget, emit)

    def deliver(raw, code, first):
        def commit(send_one):
            with export.lock:
                if export.state != "bound":
                    raise Denied()
                first(send_one)
                export.delivered()
        return emit(raw, code, commit if first and attached else first)
    try:
        return host.confirm(Bridge(), owner, request_id, budget, deliver)
    finally:
        if export.state != "read":
            export.cancel()
