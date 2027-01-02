"""One-shot, read-only analysis of an already delivered comparison."""
from copy import deepcopy
from decimal import Decimal, localcontext
import json
from secrets import token_urlsafe
from threading import RLock
from agent_loop import strict_object
from tool_run import ToolRun

COMPARISON_RECEIPT="project.comparison_receipt"
COMPARISON_STATISTICS="project.comparison_statistics"

OPERATIONS = {"summary": "汇总可比较项目及不可比较项", "increases": "列出增加项并合计增加量", "decreases": "列出减少项并合计减少量", "uncomparable": "列出不能比较的项目", "unchanged": "列出未变化项"}


class ComparisonAnalysis:
    def __init__(self, offer, result):
        p = offer.project
        if (result.get("state") != "literal_comparison" or result.get("generation") != p.generation
                or result.get("leftSelection") != offer.left or result.get("rightSelection") != offer.right
                or result.get("alignment") != offer.alignment or result.get("metric") != offer.metric
                or result.get("unit") != offer.unit or result.get("unitVerified") is not False):
            raise PermissionError("analysis_scope")
        self.offer, self.project = offer, p
        self.result = deepcopy(result)
        self.offer_id, self.lock = token_urlsafe(24), RLock()
        self.state, self.nonce, self.operation = "new", None, None
        self._executing=False
        self._receipt_summary=self._analysis_result=None
        self.guard()

    def guard(self):
        o, p = self.offer, self.project
        if (self.state not in ("new", "preview") or p.closed or not p.files.pin
                or not o.current(o.owner, o.epoch) or p.knowledge_version() != o.version):
            raise PermissionError("analysis_scope_changed")
        p.guard(p.ticket)

    def preview(self, owner, question, infer):
        with self.lock:
            if owner != self.offer.owner or self.state != "new" or type(question) is not str or not 1 <= len(question.strip()) <= 500:
                raise PermissionError("analysis_scope")
            self.guard()
            # 模型只选择通用运算名称，不接触来源数据，不生成数值或参数。
            raw = infer("只判断用户希望如何分析已确认的双表比较。不回答问题、不输出金额。只能返回 JSON {\"operation\":\"summary|increases|decreases|uncomparable|unchanged|unsupported\"}。不支持的额外条件、混合操作、范围修改或其他问题返回 unsupported。", json.dumps({"question":question.strip(), "operations":OPERATIONS}, ensure_ascii=False))
            self.guard()
            try:
                reply = json.loads(raw, object_pairs_hook=strict_object)
                operation = reply.get("operation") if type(reply) is dict and set(reply)=={"operation"} else None
            except (ValueError, TypeError, RecursionError):
                operation = None
            if type(operation) is not str or operation not in OPERATIONS:
                self.cancel()
                return {"state":"unsupported", "writes":0}
            self.operation, self.nonce, self.state = operation, token_urlsafe(24), "preview"
            return dict(state="await_confirmation", nonce=self.nonce, operation=operation, label=OPERATIONS[operation], writes=0, note="仅分析原已交付的行；单位由用户指定，不能比较的值不计入合计；不读取新文件。")

    def steps(self):
        # 只有用户确认实际运算的临界区才能注册这两项；不允许模型跳过确认。
        if not self._executing:raise PermissionError("analysis_confirmation_required")
        self.guard()
        return {COMPARISON_RECEIPT:((),self._observation),
                COMPARISON_STATISTICS:((COMPARISON_RECEIPT,),self._statistics)}

    def _observation(self):
        self.guard()
        if not self._executing or self._receipt_summary is not None:
            raise PermissionError("analysis_receipt_scope")
        pairs=self.result["pairs"]
        self._receipt_summary=dict(state="reviewed",rows=len(pairs),
            comparable=sum(row["state"] in ("equal","different") for row in pairs),sources=2,writes=0)
        return deepcopy(self._receipt_summary)

    def _statistics(self, summary):
        self.guard()
        if (not self._executing or self._receipt_summary is None or summary!=self._receipt_summary
                or self._analysis_result is not None):
            raise PermissionError("analysis_dependency_changed")
        result=self.result
        # 只使用原已交付表格比较中的真实差值，模型与调度器不接触原值。
        groups={op:[] for op in OPERATIONS if op!="summary"}
        with localcontext() as ctx:
            ctx.prec=100
            for index,row in enumerate(result["pairs"],1):
                delta=Decimal(row["delta"]) if row["state"] in ("equal","different") else None
                op="uncomparable" if delta is None else "increases" if delta>0 else "decreases" if delta<0 else "unchanged"
                groups[op].append(dict(index=index,**row))
            increase=sum((Decimal(r["delta"]) for r in groups["increases"]),Decimal(0))
            decrease=-sum((Decimal(r["delta"]) for r in groups["decreases"]),Decimal(0))
            totals=dict(increases=format(increase,"f"),decreases=format(decrease,"f"),netComparable=format(increase-decrease,"f"))
        response={k:result[k] for k in ("metric","unit","unitVerified","alignment","generation","leftSelection","rightSelection")}
        response.update(state="literal_analysis",operation=self.operation,counts={k:len(v) for k,v in groups.items()},totals=totals,rows=deepcopy(groups if self.operation=="summary" else {self.operation:groups[self.operation]}),writes=0)
        self.guard()
        self._analysis_result=response
        # 统一执行图只保留计数及状态，不向规划器交原值或来源身份。
        return dict(state="literal_analysis",operation=self.operation,counts=deepcopy(response["counts"]),writes=0)

    def confirm(self, owner, nonce, confirmed, deliver):
        with self.lock, self.project.lock, self.project.store.lock:
            if (owner != self.offer.owner or self.state != "preview" or nonce != self.nonce or type(confirmed) is not bool):
                raise PermissionError("analysis_confirmation")
            if not confirmed:
                return deliver(self.cancel())
            try:
                self.guard()
                self._executing=True
                steps=self.steps()
                run=ToolRun(steps,steps,self.guard)
                run.dispatch(run.plan([COMPARISON_STATISTICS]))
                self.guard()
                if self._analysis_result is None:raise PermissionError("analysis_not_complete")
                response=deepcopy(self._analysis_result)
                response["toolReceipt"]=dict(completed=list(run.results),result=deepcopy(run.results[COMPARISON_STATISTICS]))
                return deliver(response)
            finally:
                self.cancel()

    def cancel(self):
        with self.lock:
            self.state = "cancelled"
            self.result = self._analysis_result = self._receipt_summary = None
            self._executing=False
            self.project.close()
            return dict(state="cancelled", writes=0)
