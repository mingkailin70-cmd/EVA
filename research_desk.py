"""两段式公开检索。搜索确认与原页确认分别消费，模型不接收票据和 URL。"""
import secrets
import threading
import time

from host_run import HostRun
from ports.web.general_research import GeneralBingSession, prepare_queries


def execute(stage, target):
    run = HostRun(stage.guard, stage=stage)
    run.advance(run.plan([target]))
    return run.host_review()


class ResearchDesk:
    def __init__(self):
        self.jobs = {}
        self.lock = threading.Lock()

    def prepare(self, owner, query):
        key = secrets.token_urlsafe(24)
        job = dict(owner=owner, state="search", until=time.monotonic()+60)

        def current(user, session, task):
            with self.lock:
                return (user == session == owner and task == key and
                        self.jobs.get(key) is job and job["until"] > time.monotonic())

        with self.lock:
            now = time.monotonic()
            self.jobs = {k:j for k,j in self.jobs.items() if j["until"] > now}
            if len(self.jobs) >= 16:
                raise PermissionError()
            self.jobs[key] = job
        try:
            tool, ticket = prepare_queries(owner, [query], session=owner, task=key, current=current)
            job.update(tool=tool, ticket=ticket, current=current)
            return dict(id=key, query=ticket["queries"][0], engine="Bing")
        except Exception:
            with self.lock:
                self.jobs.pop(key, None)
            raise

    def request(self, owner, payload):
        action = payload.get("action")
        if action == "prepare" and set(payload)=={"action","query"}:
            return self.prepare(owner, payload["query"])
        fields = {"search":{"query"}, "select":{"ids","term"}, "read":{"nonce"}, "cancel":set()}
        if not isinstance(action,str) or action not in fields or set(payload) != {"action","id"} | fields[action]:
            raise ValueError()
        key = payload["id"]
        if not isinstance(key,str):
            raise ValueError()
        with self.lock:
            job = self.jobs.get(key)
            if not job or job["owner"] != owner or job["until"] <= time.monotonic():
                raise PermissionError()
            if action == "cancel":
                del self.jobs[key]
            elif job["state"] != action:
                raise PermissionError()
            else:
                job["state"] = "running"
        # 外部 I/O 和取消回调始终在任务表锁外。
        if action == "cancel":
            if job.get("scope"):
                job["scope"].cancel()
            return dict(cancelled=True)
        try:
            query = job["ticket"]["queries"][0]
            if action == "search":
                if payload["query"] != query:
                    raise PermissionError()
                scope = GeneralBingSession(owner,owner,key,job["current"],job["tool"],job["ticket"])
                job.update(scope=scope, until=scope.deadline)
                found = execute(scope.discovery(),"web.general.search.1")["web.general.discovery"]
                hits = [{k:h[k] for k in ("id","url","title","eligible","publisher")} for h in found["hits"]]
                result = dict(hits=hits, sources=[])
            elif action == "select":
                scope = job["scope"]
                ids = payload["ids"]
                if type(ids) is not list or not all(type(x) is str for x in ids):
                    raise ValueError()
                proposal = scope.prepare_sources(owner,ids,[payload["term"]],query)
                job["proposal"] = proposal
                result = dict(nonce=proposal.nonce, urls=[s[1] for s in proposal.selected],term=proposal.terms[0])
            else:
                scope = job["scope"]
                if payload["nonce"] != job["proposal"].nonce:
                    raise PermissionError()
                stage = scope.confirm_sources(owner,job["proposal"])
                review = execute(stage,"web.general.compare")["web.general.compare"]
                result = dict(status=review["status"],sources=[],pages=[
                    dict(url=o["url"], passages=[p["text"] for p in o["passages"]])
                    for o in review["observations"]])
            scope.guard()
            with self.lock:
                if self.jobs.get(key) is not job or time.monotonic() >= job["until"]:
                    raise PermissionError()
                if action == "read":
                    del self.jobs[key]
                else:
                    job["state"] = "select" if action == "search" else "read"
                return result
        except Exception:
            with self.lock:
                self.jobs.pop(key,None)
            if job.get("scope"):
                job["scope"].cancel()
            raise
