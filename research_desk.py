"""两段式公开检索。搜索确认与原页确认分别消费，模型不接收票据和 URL。"""
import office_preview
import public_web
import secrets
import threading
import time
from urllib.parse import urlsplit
from ports.web.web_session import WebTools

from host_run import HostRun
from ports.web.general_research import GeneralBingSession, prepare_queries


def execute(stage, target):
    run = HostRun(stage.guard, stage=stage)
    run.advance(run.plan([target]))
    return run.host_review()


def office_draft(query, pages):
    """只复制本次选中原页的匹配段落。首行固定为文本，避免表格执行公式。"""
    lines = ["公开资料摘录（未核验，仅供参考）", "搜索词：" + query]
    for page in pages:
        if page["passages"]:
            lines.extend(["", page["url"], *page["passages"]])
    if len(lines) > 2:
        return "\n".join(lines)


class ResearchDesk:
    def __init__(self, copy_dir=None):
        self.copy_dir = office_preview.output_root(copy_dir) if copy_dir else None
        self.jobs = {}
        self.lock = threading.Lock()

    def offer_excerpt(self, owner, query, page, route):
        """仅宿主可登记本轮公开摘录，不接受前端提供的文件内容。"""
        if not self.copy_dir or not page.get("passages"):
            return None
        draft = office_draft(query, [page])
        key, nonce, ppt = (secrets.token_urlsafe(24) for _ in range(3))
        with self.lock:
            now = time.monotonic()
            self.jobs = {k:j for k,j in self.jobs.items() if j["until"] > now}
            if len(self.jobs) >= 16:
                return None
            self.jobs[key] = dict(owner=owner, state="office", draft=draft, nonce=None,
                                  copies={"Excel":nonce,"PowerPoint":ppt}, route=route, until=now+60)
        return dict(id=key, nonce=nonce, pptNonce=ppt, draft=draft)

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
            return dict(id=key, query=ticket["queries"][0], engine="Bing", readers=sorted(public_web.READERS))
        except Exception:
            with self.lock:
                self.jobs.pop(key, None)
            raise

    def prepare_url(self, owner, url, term, *, verify=False):
        # Explicit user URL only, same reviewed reader allowlist as staged discovery.
        if (type(url) is not str or public_web.normalized(url) != url
                or not url.isascii() or urlsplit(url).query
                or public_web.approved_reader_publisher(urlsplit(url).hostname) is None
                or type(term) is not str or not 1 <= len(term.strip()) <= 60
                or any(ord(c) < 32 for c in term)):
            raise ValueError("unsupported_public_url_or_term")
        tool = WebTools()
        ticket = tool.prepare(owner, (), (url,))
        key, nonce = secrets.token_urlsafe(24), secrets.token_urlsafe(24)
        with self.lock:
            now = time.monotonic()
            self.jobs = {k:j for k,j in self.jobs.items() if j["until"] > now}
            if len(self.jobs) >= 16:
                raise PermissionError()
            self.jobs[key] = dict(owner=owner, state="direct_read", until=now+60,
                                  tool=tool, ticket=ticket, nonce=nonce, url=url, term=term.strip(),verify=verify)
        return dict(id=key, nonce=nonce, url=url, term=term.strip(),verify=verify)

    def read_url(self, owner, key, job, nonce):
        tool, ticket, url = job["tool"], job["ticket"], job["url"]
        try:
            if nonce != job["nonce"]:
                raise PermissionError()
            links = tool.confirm(owner, ticket)["links"]
            if tuple(links.values()) != (url,):
                raise PermissionError()
            page = tool.read(owner, ticket["id"], next(iter(links)),verify_origin=job["verify"])
            receipt = page["receipt"]
            if (page["url"] != url or page["origin"] != {"kind":"explicit_url","url":url}
                    or (not job["verify"] and not public_web.provenance.valid(receipt,url,"article"))):
                raise ValueError("direct_receipt")
            parts = tool.passages(owner,ticket["id"],page["page_id"],[job["term"]])
            if (parts["url"] != url or parts["body_sha256"] != receipt["digest"]
                    or any(public_web.provenance.digest(p["text"].encode()) != p["sha256"]
                           for p in parts["passages"])):
                raise ValueError("passage_receipt")
            with self.lock:
                if self.jobs.get(key) is not job or job["until"] <= time.monotonic():
                    raise PermissionError()
                del self.jobs[key]
            sources=[]
            if job["verify"] and parts["passages"]:
                if receipt.get("trust")!="origin_tls" or receipt["url"]!=url or receipt["redirects"]!=0:
                    raise PermissionError()
                sources.append(dict(url=url,body_sha256=receipt["digest"],observed_at=receipt["observed_at"],
                                    excerpt_sha256=[p["sha256"] for p in parts["passages"]]))
            return dict(status="explicit_url_observed",trust=receipt["trust"],sources=sources,
                        pages=[dict(url=url,passages=parts["passages"],receipt=receipt)])
        finally:
            try:
                tool.cancel(owner,ticket["id"])
            except PermissionError:
                pass
            with self.lock:
                if self.jobs.get(key) is job:
                    del self.jobs[key]

    def request(self, owner, payload):
        action = payload.get("action")
        if action == "prepare" and set(payload)=={"action","query"}:
            return self.prepare(owner, payload["query"])
        if action in ("prepare_url","prepare_origin") and set(payload)=={"action","url","term"}:
            return self.prepare_url(owner,payload["url"],payload["term"],verify=action=="prepare_origin")
        fields = {"direct_read":{"nonce"}, "search":{"query"}, "select":{"ids","term"}, "read":{"nonce"}, "cancel":set(),
                  "office":{"nonce","application"}, "save":{"nonce","application"}}
        if not isinstance(action,str) or action not in fields or set(payload) != {"action","id"} | fields[action]:
            raise ValueError()
        key = payload["id"]
        if not isinstance(key,str):
            raise ValueError()
        with self.lock:
            job = self.jobs.get(key)
            if not job or job["owner"] != owner or job["until"] <= time.monotonic():
                raise PermissionError()
            if action in ("office", "save"):
                app = payload["application"]
                if job["state"] != "office" or app not in (("Word","Excel") if action=="office" else ("Excel","PowerPoint")):
                    raise PermissionError()
                expected = job["nonce"] if action == "office" else job["copies"].get(app)
                if not expected or payload["nonce"] != expected:
                    raise PermissionError()
                # 先消费再启动，超时或结果未知均不得自动重发。
                del self.jobs[key]
            elif action == "cancel":
                del self.jobs[key]
            elif job["state"] != action:
                raise PermissionError()
            else:
                job["state"] = "running"
        # 外部 I/O 和取消回调始终在任务表锁外。
        if action == "cancel":
            if "url" in job:
                try:
                    job["tool"].cancel(owner, job["ticket"]["id"])
                except PermissionError:
                    pass
            if job.get("scope"):
                job["scope"].cancel()
            return dict(cancelled=True)
        if action == "direct_read":
            return self.read_url(owner,key,job,payload["nonce"])
        if action in ("office", "save"):
            def before_open():
                if public_web.network() != job["route"] or time.monotonic() >= job["until"]:
                    raise PermissionError()
            before_open()
            if action == "save":
                return office_preview.save_copy(payload["application"], job["draft"], before_open, self.copy_dir)
            return office_preview.check_draft(payload["application"], job["draft"], before_open)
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
                    dict(url=o["url"], passages=[p["text"] for p in o["passages"]],
                         evidence=dict(query=o["query"], trust=o["trust"], tls=o["receipt"]["tls"],
                                       observed_at=o["receipt"]["observed_at"],
                                       search_sha256=o["search_sha256"], body_sha256=o["body_sha256"],
                                       excerpt_sha256=[p["sha256"] for p in o["passages"]]))
                    for o in review["observations"]])
                draft = office_draft(query, result["pages"])
                if draft:
                    if self.copy_dir:
                        result["copies"] = {"Excel": secrets.token_urlsafe(24)}
                    result.update(draft=draft, nonce=secrets.token_urlsafe(24))
            scope.guard()
            with self.lock:
                if self.jobs.get(key) is not job or time.monotonic() >= job["until"]:
                    raise PermissionError()
                if action == "read":
                    if draft:
                        # 不保留原始网页。桌面只收到展示过的纯文本。
                        self.jobs[key] = dict(owner=owner, state="office", draft=draft,
                                              nonce=result["nonce"], copies=result.get("copies", {}), route=scope.route,
                                              until=min(job["until"], time.monotonic()+60))
                    else:
                        del self.jobs[key]
                else:
                    job["state"] = "select" if action == "search" else "read"
                return result
        except Exception:
            with self.lock:
                self.jobs.pop(key,None)
            if "url" in job:
                try:
                    job["tool"].cancel(owner, job["ticket"]["id"])
                except PermissionError:
                    pass
            if job.get("scope"):
                job["scope"].cancel()
            raise
