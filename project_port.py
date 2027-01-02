"""Host-only projection over the registered KB. No user-selectable project/path/query."""
from dataclasses import dataclass
from contextlib import contextmanager
import time
GOAL="project-record-preview"
KB_GOAL="project-kb-search"
KB_SEARCH="project.search_passages"
KB_ANSWER="project.answer_passages"
REVIEW_GOAL="project-agenda-review"
PERSONAL_REVIEW_GOAL="personal-project-agenda-review"
REPORT_GOAL="project-weekly-report-preview"
REVIEW_GOALS=(REVIEW_GOAL,PERSONAL_REVIEW_GOAL,REPORT_GOAL)
REPORT_QUESTION="依据当前登记项目原始记录与未来7天待办，预览中文周报草稿，不修改记录。"
QUESTION="只读预览当前登记项目的摘要、原始记录和冲突。不作事实推断，不修改记忆。"
SCOPE="当前登记项目"
SUMMARY,PREVIEW="project.summary_counts","project.preview_records"

@dataclass(frozen=True)
class Binding:
    project: object
    ticket: object
    generation: str
    goal: str=GOAL
    question: str=QUESTION
    scope: str=SCOPE
    use_experience: bool=False
    source_scope: tuple=()
    followup: tuple=()
    def check(self):
        p=self.project
        if (p.closed or p.files is None or p.generation!=self.generation or p.ticket is not self.ticket
                or time.monotonic()>=self.ticket.expires or not p.files.catalog(self.ticket)):raise PermissionError("project_changed")

    @contextmanager
    def commit_guard(self):
        with self.project.lock:
            if self.project.files is None:
                yield  # 宿主 check() 将明确拒绝
                return
            with self.project.files.lock:
                yield

class ProjectPort:
    def __init__(self,binding,guard):
        self.b,self.guard,self.view=binding,guard,None
    def check_rows(self):
        with self.b.project.lock:self.b.check()
    def call(self,name,args):
        if args!={}:raise ValueError("project_args")
        p=self.b.project
        if self.b.goal==KB_GOAL:
            if name!=KB_SEARCH or not getattr(p,"managed",False):raise ValueError("knowledge_contract")
            result=p.knowledge(self.b.ticket,self.b.question,self.b.source_scope) if self.b.source_scope else p.knowledge(self.b.ticket,self.b.question)
            return {k:result[k] for k in ("matchedPassages","matchedFiles","truncated","method")},result
        if name==SUMMARY and self.view is None:
            view=p.view(self.b.ticket)
            if len(view["timeline"])>24 or len(view["summary"])>4:raise ValueError("project_limit")
            self.view=view
            summary=[x["value"][:100] for x in view["summary"]]
            return {"registered_summary":summary,"records":len(view["timeline"]),"conflicts":len(view["conflicts"])},{"count":len(view["timeline"])}
        if name!=PREVIEW or self.view is None:raise ValueError("project_order")
        view=self.view;rows=[]
        for record in view["timeline"]:
            src=p.resolve(self.b.ticket,record["source"]["ref"])
            if src!=record["source"]:raise ValueError("record_changed")
            rows.append({k:src[k] for k in ("ref","file","file_id","line","content_sha256","quote")})
        # 不重新生成摘要、决策或冲突；引文严格回指同一注册版本的原记录。
        return {},{"records":rows,"summaries":[x["source"]["ref"] for x in view["summary"]],
                "conflicts":[{"status":"unresolved","refs":[x["source"]["ref"] for x in c["statements"]]} for c in view["conflicts"]],
                "excluded":view["excluded_unconfirmed_rows"]}
