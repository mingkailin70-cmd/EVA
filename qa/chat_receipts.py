"""原生模型批次专用。仅限空白临时库、合成项目和截获的搜索传输。"""
from contextlib import closing
import hashlib
import json
from urllib.parse import urlsplit, parse_qs
from urllib.request import Request


class Fixtures:
    def __init__(self, server, tmp, prefix):
        import public_web
        if server.DB.resolve()!=tmp.resolve()/"test.db" or server.PROJECT_DB.resolve()!=tmp.resolve()/"registry.db":
            raise RuntimeError("临时库不匹配")
        self.calls=[]
        self.server=server
        self.owners={prefix+suffix for suffix in ("a","b","c","e","g")}
        directory=tmp/"docs"
        directory.mkdir()
        self.source=directory/"guide.txt"
        self.source.write_bytes("验收标准 记录编号 QA709\n安装步骤 记录编号 QA311\n".encode())
        self.digest=hashlib.sha256(self.source.read_bytes()).hexdigest()
        with closing(server.connect()) as db,db:
            db.executemany("insert into memory_access values(?)",[(owner,) for owner in self.owners])
            db.execute("insert into entries(kind,content) values('task','合成事项')")
        for suffix in ("b","g"):
            owner=prefix+suffix
            project=server.PROJECTS.register(owner,"fixture"+suffix,str(directory))
            server.PROJECTS.select(owner,project)

        def fetch(url,route,guard,events):
            guard()
            parsed=urlsplit(url)
            if parsed.hostname!="cn.bing.com":
                raise PermissionError()
            self.calls.append(parse_qs(parsed.query)["q"][0])
            page='<title>Local test</title><h2><a href="https://docs.python.org/3/">Fixture QA502</a></h2>'
            events.append(public_web.provenance.event(url,page.encode(),"TLSv1.3",b"fixture",1))
            return page

        public_web.network=lambda:1
        public_web.fetch=fetch

    def verify(self,client,base,owner,proposal):
        if owner not in self.owners or not base.startswith("http://127.0.0.1:"):
            raise PermissionError()
        def post(path,**data):
            req=Request(base+"/api/"+path,json.dumps(dict(session=owner,**data)).encode(),
                        {"Origin":base,"Content-Type":"application/json"})
            with client.open(req,timeout=10) as r:
                return json.load(r)
        tool=proposal["tool"]
        query=proposal["query"]
        if tool=="web.search":
            path="agent/research-desk"
            count=len(self.calls)
            job=post(path,action="prepare",query=query)
            try:
                if job["query"]!=query:
                    return {}
                result=post(path,action="search",query=query,id=job["id"])
                matched=(self.calls[count:]==[query] and query in result["search_receipts"] and
                         any(hit["title"]=="Fixture QA502" and hit["query"]==query for hit in result["hits"]))
                receipt="合成传输与搜索回执"
            finally:
                post(path,action="cancel",id=job["id"])
        elif tool=="project.search_passages":
            path="agent/project-preview"
            job=post(path,action="prepare_kb",question=query)
            if job.get("state")!="await_consent":
                return {}
            result=post(path,action="confirm",requestId=job["requestId"])
            expected={"b":"QA709","g":"QA311"}[owner[-1]]
            matched=(result.get("completion")=="registered_project_kb_search" and
                     any(expected in item["quote"] and item["content_sha256"]==self.digest
                         for obs in result["observations"] if obs["tool"]==tool for item in obs["data"]["items"]))
            receipt="临时文件原文和SHA256"
        elif tool=="plan.review":
            result=post("chat/agenda",tool=tool,draftToken=proposal["draftToken"],scope=query)
            matched=(result.get("state")=="preview_only" and result["writes"]==0 and
                     result["tool"]==tool and "目标进度" in result["note"])
            receipt="合成日程只读复盘"
        else:
            raise ValueError()
        with closing(self.server.connect()) as db:
            unchanged=[tuple(r) for r in db.execute("select content,done from entries")]==[("合成事项",0)]
        matched=matched and unchanged and hashlib.sha256(self.source.read_bytes()).hexdigest()==self.digest
        return dict(executed=True,verified=matched,evidence=receipt if matched else None)
