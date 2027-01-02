"""V1.16 宿主桥。外部工具只接收宿主保存的授权范围，不暴露写入句柄。"""
from hashlib import sha256
from threading import Lock
from tool_run import ToolRun


def run_readonly(port):
    """单一已授权意图只执行登记的只读工具，无须模型再次选名。"""
    from project_agent_stage import KnowledgeStage
    from plan_review_port import PlanReviewPort
    if type(port) not in (KnowledgeStage, PlanReviewPort):
        raise PermissionError("unknown_readonly_port")
    steps = port.steps()
    run = ToolRun(steps, steps, port.guard)
    run.dispatch(run.plan(list(steps)))
    return run.results


class ResearchTimeout(TimeoutError):
    """只有读取公开网页超时才允许保留独立的只读分支。"""


def research_steps(web, owner, ticket_id, query, terms):
    """由宿主在用户确认后创建。只从当次搜索命中里选原页。"""
    terms = tuple(terms)
    if not 1 <= len(terms) <= 4 or any(not isinstance(t, str) or not t.strip() or len(t)>60 for t in terms):
        raise ValueError("请指定一至四个关键词")

    def search():
        found = web.search(owner, ticket_id, query)
        # 只保留本次命中、可读取且标题满足全部关键词的候选。
        hit = next((h for h in found["hits"] if h.get("link") and
                    all(t.casefold() in h["title"].casefold() for t in terms)), None)
        return dict(hit=hit, receipt=found["receipt"])

    def read(found):
        hit = found["hit"]
        if hit:
            page = web.read(owner, ticket_id, hit["link"])
            origin = page["origin"]
            if (origin["kind"] != "bing_candidate" or origin["query"] != query
                    or origin["search_sha256"] != found["receipt"]["digest"]
                    or page["url"] != hit["url"] or origin["url"] != page["url"]):
                raise ValueError("原页与本次命中不匹配")
            return page
        return None

    def excerpt(page):
        # 即使取到原文，代理路径的观察也不能升级成已核验引用。
        result = dict(state="discovery_only", sources=[], passages=[])
        if not page:
            return result
        obs = web.passages(owner, ticket_id, page["page_id"], terms)
        if (obs["url"] != page["url"] or obs["page_id"] != page["page_id"]
                or obs["body_sha256"] != page["receipt"]["digest"]):
            raise ValueError("原文版本变化")
        result["url"] = page["url"]
        for part in obs["passages"][:4]:
            text = part["text"]
            if (not 0 < len(text) <= 600 or sha256(text.encode()).hexdigest() != part["sha256"]
                    or not all(t.casefold() in text.casefold() for t in terms)):
                raise ValueError("摘录不匹配")
            if text not in result["passages"]:
                result["passages"].append(text)
        if result["passages"]:
            result["state"] = "unverified_proxy"
        return result

    return {"web.search": ((), search), "web.read": (("web.search",), read),
            "web.excerpt": (("web.read",), excerpt)}


class HostRun:
    """只向规划器返回可选名称和已完成步骤，原文和控件值留在宿主。"""
    def __init__(self, guard, *, research=None, desktop=None, stage=None):
        steps = {}
        self._stage = stage
        if stage is not None:
            from ports.web.general_research import NamesStage
            # 分阶段搜索独立授权，不复用旧搜索或桌面票据。
            from origin_report import OriginRecoveryStage, OriginReportStage
            from ports.web.claim_stage import OriginClaimStage
            if type(stage) not in (NamesStage, OriginRecoveryStage, OriginReportStage, OriginClaimStage) or research is not None or desktop is not None:
                raise PermissionError("independent_scope_required")
            guard()
            stage.guard()
            steps.update(stage.steps())
        if research is not None:
            steps.update(research_steps(*research))
        if desktop is not None:
            controls = desktop.steps()
            if set(controls) not in ({"desktop.inspect"}, {"desktop.inspect","desktop.preview_value"}):
                raise ValueError("仅允许桌面读取和预览")
            steps.update(controls)

        def check():
            guard()
            if stage is not None:stage.guard()
            if desktop is not None:
                desktop.guard()

        self._run = ToolRun(steps, steps, check)
        self._failed = False
        self.skipped = ()
        self.no_match = False
        self._lock = Lock()

    def plan(self, targets):
        with self._lock:
            self._frame()
            plan = self._run.plan(targets)
            if self.skipped and any(name in self.skipped for name in plan):
                raise ValueError("已停止的工具需要重新授权")
            return plan

    def advance(self, names):
        # 拒绝同一任务并发提交，撤权由宿主独立处理。
        if not self._lock.acquire(blocking=False):
            raise ValueError("步骤执行中")
        try:
            return self._advance(names)
        finally:
            self._lock.release()

    def _advance(self, names):
        if self._failed:
            raise ValueError("任务已失效")
        try:
            if self.skipped and any(name in self.skipped for name in names):
                raise ValueError("已停止的工具不能重新执行")
            try:
                self._run.dispatch(names)
                if (self._stage is None and "web.search" in names and
                        "web.read" not in self._run.results and self._run.results["web.search"]["hit"] is None):
                    self.no_match = True
                    self.skipped = ("web.read", "web.excerpt")
            except ResearchTimeout:
                run = self._run
                if (names not in (["web.search"], ["web.read"]) or
                        "desktop.preview_value" not in run.steps or
                        any(n.startswith("web.") for n in run.plan(["desktop.preview_value"]))):
                    raise
                # 不重发网络请求，不重做已完成的桌面检查。失败步骤不计入完成。
                self.skipped = tuple(n for n in run.steps if n.startswith("web.") and n not in run.results)
            return self._frame()
        except Exception:
            self._failed = True
            self._run.results.clear()
            raise

    def frame(self):
        with self._lock:
            return self._frame()

    def _frame(self):
        if self._failed:
            raise ValueError("任务已失效")
        run = self._run
        try:
            run.guard()
        except Exception:
            self._failed = True
            run.results.clear()
            raise
        return dict(completed=list(run.results), available=[
            key for key,(deps,_) in run.steps.items()
            if key not in self.skipped and key not in run.results and set(deps) <= run.results.keys()])

    def host_review(self):
        with self._lock:
            return self._review()

    def _review(self):
        frame = self._frame()
        if frame["available"]:
            raise ValueError("还有未完成步骤")
        if self._stage is not None:
            review = self._stage.host_review()
            self._run.guard()
            return review
        review = {k:v for k,v in self._run.results.items()
                  if k in ("web.excerpt","desktop.preview_value")}
        if self.no_match:
            review["web.excerpt"] = dict(state="discovery_only", sources=[], passages=[])
        return review
