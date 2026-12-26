"""工作台确认后只读执行。宿主保管查询、页面和桌面目标。"""
from contextlib import nullcontext
import re
import json
import secrets
import threading
import time

import public_web as web
from host_run import HostRun, ResearchTimeout
from planner_route import choose
from source_receipt import digest


class Search:
    def __init__(self, owner, key, query, domain, terms, route, guard):
        self.scope = (owner, key)
        self.query, self.domain, self.terms = query, domain, terms
        self.route, self.guard = route, guard
        self.events = []
        self.links = {}
        self.page = None

    def check(self, owner, key):
        self.guard()
        if self.scope != (owner, key):
            raise PermissionError()

    def search(self, owner, key, query):
        self.check(owner, key)
        if query != self.query or self.events:
            raise PermissionError()
        try:
            hits = web.find(query, "Bing", self.route, self.guard, self.events)
        except TimeoutError as exc:
            self.guard()
            raise ResearchTimeout() from exc
        out = []
        for hit in hits:
            if hit["host"] == self.domain and hit["readable"]:
                token = secrets.token_urlsafe(16)
                self.links[token] = hit
                out.append(dict(title=hit["title"], url=hit["url"], link=token))
        return dict(hits=out, receipt=self.events[0])

    def read(self, owner, key, link):
        self.check(owner, key)
        hit = self.links.pop(link)
        if hit["search_sha256"] != self.events[0]["digest"]:
            raise PermissionError()
        try:
            parts = web.inspect_hit(hit, " ".join(self.terms), self.route, self.guard, self.events)
        except TimeoutError as exc:
            self.guard()
            raise ResearchTimeout() from exc
        if parts is None:
            raise ValueError("原页不可核对")
        origin = dict(kind="bing_candidate", query=self.query, url=hit["url"],
                      search_sha256=hit["search_sha256"])
        pid = secrets.token_urlsafe(16)
        self.page = dict(page_id=pid, url=hit["url"], body_sha256=self.events[-1]["digest"],
                         passages=[dict(text=v,sha256=digest(v.encode())) for v in parts])
        return dict(page_id=pid, url=hit["url"], origin=origin, receipt=self.events[-1])

    def passages(self, owner, key, page_id, terms):
        self.check(owner, key)
        if self.page is None or self.page["page_id"] != page_id or terms != self.terms:
            raise PermissionError()
        return self.page


class StepFailure(ValueError):
    """只报告失败阶段，不透传窗口文字、内部路径或上游响应。"""
    def __init__(self, stage):
        self.stage = stage
        super().__init__(stage)


class Workbench:
    def __init__(self, desktop=None, *, copies=None):
        self.copies = copies
        self.desktop = desktop
        self.jobs = {}
        self.lock = threading.Lock()

    def request(self, owner, body, infer):
        action = body.get("action")
        with self.lock:
            now = time.monotonic()
            self.jobs = {k:j for k,j in self.jobs.items() if j["end"]>now}
            if action == "prepare":
                if set(body) != {"action","query","domain","keyword","desktop"}:
                    raise ValueError()
                q, domain, word = (body[k] for k in ("query","domain","keyword"))
                if not all(type(v) is str and v == v.strip() and 1<=len(v)<=100
                           and v.isprintable() for v in (q,domain,word)):
                    raise ValueError()
                if (len(q)<2 or len(word)>60 or word.casefold() not in q.casefold()
                        or not re.fullmatch(r"[a-z0-9.-]+",domain) or not re.search(r"\w",word)
                        or web.normalized("https://"+domain+"/") != "https://"+domain+"/"
                        or not web.readable(domain) or type(body["desktop"]) is not bool
                        or body["desktop"] and not self.desktop or len(self.jobs)>=16):
                    raise ValueError()
                key = secrets.token_urlsafe(24)
                self.jobs[key] = dict(owner=owner, query=q, domain=domain, terms=(word,),
                                      desktop=body["desktop"], end=now+120, route=web.network(), running=False)
                return dict(id=key,query=q,domain=domain,keyword=word,desktop=body["desktop"])
            if set(body)!={"id","action"} or type(body["id"]) is not str:
                raise ValueError()
            key=body["id"]
            job=self.jobs.get(key)
            if not job or job["owner"]!=owner:
                raise PermissionError()
            if action=="cancel":
                del self.jobs[key]
                return dict(state="cancelled")
            if action not in ("confirm","preview_export") or job["running"]:
                raise PermissionError()
            job["running"]=True

        def guard():
            if web.network()!=job["route"]:
                raise PermissionError()
            with self.lock:
                if self.jobs.get(key) is not job or time.monotonic()>=job["end"]:
                    raise PermissionError()
        stage = "scope"
        try:
            guard()
            q,terms=job["query"],job["terms"]
            search=Search(owner,key,q,job["domain"],terms,job["route"],guard)
            decisions=[]
            steps=[]
            stage="desktop.open" if job["desktop"] else "scope"
            with self.desktop() if job["desktop"] else nullcontext() as desktop:
                run=HostRun(guard,research=(search,owner,key,q,terms),desktop=desktop)
                targets=["web.excerpt"] + (["desktop.preview_value"] if desktop is not None else [])
                required=run.plan(targets)
                frame=run.frame()
                use_plan=False
                while frame["available"]:
                    guard()
                    frame["available"]=[n for n in frame["available"] if n in required]
                    if not frame["available"]:
                        raise ValueError("unexpected tool")
                    started=time.monotonic()
                    stage="planner"
                    # 只要模型给出无效选择或超限，后续按同一已确认的依赖图执行。
                    if use_plan:
                        step=next(n for n in required if n in frame["available"])
                        actor="dependency"
                    else:
                        step,actor=choose(frame,lambda data: infer(
                            "选择下一步。completed 中的工具已经执行，禁止重复。只能逐字输出 available 数组中的一个完整工具名，不加参数或解释。",json.dumps(data)))
                        use_plan=actor in ("fallback","budget")
                    if actor=="model":
                        decisions.append(step)
                    stage=step
                    frame=run.advance([step])
                    steps.append(dict(tool=step,selectedBy=actor,ms=round((time.monotonic()-started)*1000)))
                stage="review"
                review=run.host_review()
            guard()
            with self.lock:
                if self.jobs.pop(key,None) is not job or time.monotonic()>=job["end"]:
                    raise PermissionError()
            result=dict(state="complete",trace=frame["completed"],decisions=decisions,steps=steps,review=review)
            if run.no_match:
                result.update(state="partial",reason="no_matching_hit",skipped=list(run.skipped))
            elif run.skipped:
                result.update(state="partial",failed=run.skipped[0],skipped=list(run.skipped[1:]))
            if action=="preview_export" and self.copies and result["state"]=="complete" and not job["desktop"]:
                result["export"] = self.copies.offer_excerpt(owner,q,review["web.excerpt"],job["route"])
            return result
        except PermissionError:
            raise
        except (ValueError,KeyError,OSError,RuntimeError) as exc:
            raise StepFailure(stage) from exc
        finally:
            with self.lock:
                self.jobs.pop(key,None)
