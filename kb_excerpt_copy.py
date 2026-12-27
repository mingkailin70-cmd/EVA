"""受信本机宿主专用，未注册 HTTP 或模型工具。只从已投递的项目摘录生成副本。"""
from contextlib import closing, contextmanager
from copy import deepcopy
from hashlib import sha256
import os
import secrets
import sqlite3
import ctypes as ct
from ctypes import wintypes as wt
import msvcrt
import threading
import time

from goal_host import Denied
from kb_excerpt_docx import render_excerpt_docx
from project_files import Close, Open, api, identity, open_checked
from project_report import TempOutput
from file_copy_port import read_pinned
from project_documents import docx_segments
from project_xlsx import read as read_xlsx
from project_pptx import read as read_pptx
from pdf_ocr import capture as capture_pdf


_set_info = api("SetFileInformationByHandle",wt.BOOL,wt.HANDLE,wt.DWORD,wt.LPVOID,wt.DWORD)


class Rename(ct.Structure):
    _fields_ = [("replace",wt.DWORD),("root",wt.HANDLE),("length",wt.DWORD),("name",wt.WCHAR*512)]


@contextmanager
def staged(root, raw):
    # 独占同卷临时文件，按句柄改名，避免复核后临时文件被替换。
    path = root / (".eva-" + secrets.token_hex(16) + ".tmp")
    handle = Open(str(path),0xC0010000,0,None,1,0x80,None)
    if handle == ct.c_void_p(-1).value:
        raise ct.WinError(ct.get_last_error())
    try:
        fd = msvcrt.open_osfhandle(handle,os.O_RDWR | os.O_BINARY)
    except Exception:
        Close(handle)
        raise
    with os.fdopen(fd,"w+b") as f:
        renamed = False
        def publish(target):
            nonlocal renamed
            name = str(target)
            info = Rename(0,None,len(name.encode("utf-16-le")),name)
            if not _set_info(handle,3,ct.byref(info),ct.sizeof(info)):
                raise ct.WinError(ct.get_last_error())
            renamed = True
        try:
            f.write(raw)
            f.flush()
            os.fsync(fd)
            f.seek(0)
            if f.read()!=raw:
                raise Denied()
            yield publish
        finally:
            if not renamed:
                flag=wt.BOOL(1)
                if not _set_info(handle,4,ct.byref(flag),ct.sizeof(flag)):
                    raise ct.WinError(ct.get_last_error())


class ExcerptCopy:
    def __init__(self, output):
        if type(output) is not TempOutput:
            raise Denied()
        self.output = output
        self.lock = threading.RLock()
        self.state = "new"

    def bind(self, host, owner, binding, review):
        # 仅由已激活的 KnowledgeStage 调用。原读票随后仍须通过首字节检查。
        with self.lock:
            if self.state != "new" or not host.fence_connect:
                raise Denied()
            self.host, self.owner, self.query = host, owner, binding.question
            self.items = deepcopy(review["items"])
            self.project = binding.project.store.open_selected(owner, ttl=60)
            if not self.project:
                raise Denied()
            try:
                if (self.project.key, self.project.generation) != (binding.project.key, binding.generation):
                    raise Denied()
                self.stamp = host.knowledge_stamp(owner, self.project)
                self.until = min(binding.ticket.expires, time.monotonic()+60)
                self.state = "bound"
                self.timer = threading.Timer(60, self.cancel)
                self.timer.daemon = True
                self.timer.start()
            except Exception:
                self.project.close()
                raise

    def delivered(self):
        if self.state != "bound":
            raise Denied()
        self.state = "read"

    def cancel(self):
        with self.lock:
            if self.state in ("closed", "new"):
                self.state = "closed"
                return
            self.state = "closed"
            self.timer.cancel()
            self.items.clear()
            self.raw = b""
            self.sources = []
            self.project.close()

    def check(self):
        p = self.project
        if (time.monotonic() >= self.until or self.owner in self.host.access_pending
                or self.host.knowledge_stamp(self.owner,p) != self.stamp):
            raise Denied()
        p.guard(p.ticket)

    def preview(self, owner, refs):
        with self.lock:
            if self.state != "read" or owner != self.owner:
                raise Denied()
            try:
                if (type(refs) is not list or not 1 <= len(refs) <= 3
                        or any(type(x) is not str for x in refs) or len(set(refs)) != len(refs)):
                    raise Denied()
                with self.host.lock:
                    self.check()
                actual = self.project.knowledge(self.project.ticket,self.query)["items"]
                if actual != self.items:
                    raise Denied()
                by_ref = {r["ref"]:r for r in actual}
                if any(ref not in by_ref for ref in refs):
                    raise Denied()
                self.sources = []
                verified_pdf = None
                for ref in refs:
                    r = by_ref[ref]
                    name = r["file"]
                    if name.lower().endswith((".txt",".md")):
                        loc = f'{r["file"]} 行 {r["number"]} 字符 {r["start"]}–{r["end"]}'
                    elif name.lower().endswith(".docx") and r["locator"] == "paragraph":
                        pin = self.project.files.pin
                        instance, raw = read_pinned(pin.root,name)
                        if (instance != pin.sources[name]["instance"]
                                or sha256(raw).hexdigest() != r["content_sha256"]):
                            raise Denied()
                        try:
                            paragraphs = {n:t for kind,n,t in docx_segments(raw,literal_only=True)
                                          if kind == "paragraph"}
                        except ValueError:
                            raise Denied() from None
                        if paragraphs.get(r["number"],"")[r["start"]-1:r["end"]] != r["quote"]:
                            raise Denied()
                        loc = f'{name} 段落 {r["number"]} 字符 {r["start"]}-{r["end"]}'
                    elif name.lower().endswith(".xlsx") and r["locator"] == "xlsx_cell":
                        pin = self.project.files.pin
                        grant = pin.xlsx_grant
                        if grant != {"name":name,"sheet":r["sheet"]}:
                            raise Denied()
                        instance, raw = read_pinned(pin.root,name)
                        if (instance != pin.sources[name]["instance"]
                                or sha256(raw).hexdigest() != r["content_sha256"]):
                            raise Denied()
                        try:
                            sheet = read_xlsx(raw,grant)
                        except ValueError:
                            raise Denied() from None
                        # 导出只接受所授权工作表的原始常量，不导出公式或缓存结果。
                        cell = next((c for c in sheet["cells"] if c["cell"]==r["cell"]),None)
                        if (sheet["omittedFormulas"] or sheet["omittedErrors"] or cell is None
                                or cell["row"]!=r["number"] or cell["valueType"]!=r["valueType"]
                                or r["start"]!=1 or r["end"]!=len(cell["quote"]) or cell["quote"]!=r["quote"]):
                            raise Denied()
                        loc = f'{name} 工作表 {r["sheet"]} 单元格 {r["cell"]} 原始值 {r["valueType"]}'
                    elif name.lower().endswith(".pptx"):
                        # Only the existing explicitly approved, visible slide may be excerpted.
                        pin = self.project.files.pin
                        grant = pin.pptx_grant
                        if (not grant or grant["name"] != name or grant["sha256"] != r["content_sha256"]
                                or r["locator"] != f"pptx_slide_{grant['slide']}_paragraph"):
                            raise Denied()
                        instance, raw = read_pinned(pin.root,name)
                        if (instance != pin.sources[name]["instance"]
                                or sha256(raw).hexdigest() != grant["sha256"]):
                            raise Denied()
                        try:
                            segments = read_pptx(raw,grant)
                        except ValueError:
                            raise Denied() from None
                        text = next((text for kind,n,text in segments
                                     if kind==r["locator"] and n==r["number"]),None)
                        if (text is None or not 1<=r["start"]<=r["end"]<=len(text)
                                or text[r["start"]-1:r["end"]]!=r["quote"]):
                            raise Denied()
                        loc = f'{name} 幻灯片 {grant["slide"]} 静态段落 {r["number"]} 字符 {r["start"]}-{r["end"]}'
                    elif name.lower().endswith(".pdf") and r["locator"] == "pdf_ocr_line":
                        # Fresh sealed rendering/OCR: a cached observation alone is never an export witness.
                        pin = self.project.files.pin
                        grant = pin.pdf_grant
                        if not grant or grant["name"] != name or not grant["first"] <= r["page"] <= grant["last"]:
                            raise Denied()
                        if verified_pdf is None:
                            instance, raw = read_pinned(pin.root,name)
                            if (instance != pin.sources[name]["instance"]
                                    or sha256(raw).hexdigest() != r["content_sha256"]):
                                raise Denied()
                            try:
                                fresh = capture_pdf(raw,grant)
                            except ValueError:
                                raise Denied() from None
                            cached = pin.sources[name]["pdf_ocr"]
                            if fresh["pages"] != cached["pages"] or fresh["pageCount"] != cached["pageCount"]:
                                raise Denied()
                            verified_pdf = fresh
                        page = next((p for p in verified_pdf["pages"] if p["page"] == r["page"]),None)
                        if not page or not 1 <= r["number"] <= len(page["lines"]):
                            raise Denied()
                        line = page["lines"][r["number"]-1]
                        if (line["text"] != r["quote"] or r["start"] != 1 or r["end"] != len(line["text"])
                                or line["box"] != r["ocr"]["box"] or page["render_sha256"] != r["ocr"]["render_sha256"]):
                            raise Denied()
                        box = ",".join(str(x) for x in line["box"])
                        loc = (f'{name} PDF \u7b2c{r["page"]}\u9875 OCR \u7b2c{r["number"]}\u884c; '
                               f'\u683c\u6805{page["width"]}x{page["height"]}, \u6846 {box}; '
                               f'\u673a\u5668\u8f6c\u5f55\u672a\u4eba\u5de5\u6838\u5bf9, \u65e0\u7f6e\u4fe1\u5ea6')
                        # The exact raster digest is preserved separately in the same locator.
                        loc += "; renderSHA256="+page["render_sha256"]
                    else:
                        raise Denied()
                    self.sources.append(dict(ref=ref,quote=r["quote"],locator=loc,content_sha256=r["content_sha256"]))
                self.raw = render_excerpt_docx(self.sources)
                self.digest = sha256(self.raw).hexdigest()
                self.name = "EVA-"+secrets.token_hex(12)+".docx"
                self.nonce = secrets.token_urlsafe(24)
                with self.host.lock:
                    self.check()
                    self.state = "preview"
                    return dict(token=self.nonce, sources=deepcopy(self.sources), filename=self.name,
                                sha256=self.digest, writes=0)
            except Exception:
                self.cancel()
                raise

    @contextmanager
    def fence(self):
        p = self.project
        with self.host.lock, p.lock, p.store.lock, closing(sqlite3.connect(p.store.path,timeout=0)) as registry, closing(self.host.fence_connect()) as db:
            registry.execute("BEGIN IMMEDIATE")
            db.execute("BEGIN IMMEDIATE")
            self.check()
            yield

    def confirm(self, owner, nonce):
        with self.lock:
            if self.state != "preview" or owner != self.owner or nonce != self.nonce:
                raise Denied()
            self.state = "saving"
        root = self.output.root
        published = False
        try:
            h = open_checked(root,True)
            try:
                with self.lock, self.host.lock:
                    if self.state != "saving" or identity(h) != self.output.instance:
                        raise Denied()
                    self.check()
                    source = self.project.files.pin.root
                    if root.is_relative_to(source) or source.is_relative_to(root):
                        raise Denied()
                with staged(root,self.raw) as publish:
                    with self.lock:
                        if self.state != "saving":
                            raise Denied()
                        with self.fence():
                            publish(root/self.name)
                            published = True
                if read_pinned(root,self.name)[1] != self.raw:
                    raise OSError()
                return dict(state="saved",filename=self.name,sha256=self.digest,writes=1)
            finally:
                Close(h)
        except Exception:
            if published:
                return dict(state="unverified",filename=self.name)
            raise
        finally:
            self.cancel()

class ExcerptRegistry:
    """只接收可信宿主的目录。读回执和单次写票分别校验。"""
    def __init__(self, directory):
        self.output = TempOutput(directory)
        self.lock = threading.Lock()
        self.jobs = {}

    def reserve(self, owner):
        with self.lock:
            self.jobs = {k:v for k,v in self.jobs.items()
                         if v.state != "closed" and time.monotonic()<v.deadline}
            if len(self.jobs)>=16:
                return None
            job = ExcerptCopy(self.output)
            job.deadline = time.monotonic()+60
            job.offer_id = secrets.token_urlsafe(24)
            self.jobs[owner,job.offer_id] = job
            return job

    def request(self, owner, payload):
        action = payload["action"]
        fields = {"excerpt_preview":{"refs"}, "excerpt_confirm":{"token"}, "excerpt_cancel":set()}
        if (action not in fields or set(payload)!={"action","session","offer"} | fields[action]
                or type(payload["offer"]) is not str):
            raise Denied()
        key = owner,payload["offer"]
        with self.lock:
            job = self.jobs.get(key)
            if not job or time.monotonic()>=job.deadline:
                raise Denied()
        if action=="excerpt_cancel":
            with job.lock:
                if job.state not in ("read","preview"):
                    raise Denied()
                job.cancel()
            return dict(state="cancelled",writes=0)
        if action=="excerpt_preview":
            result=job.preview(owner,payload["refs"])
            # 页面已有原文。预览只补充本机目标和写票，绝不重复传递原文。
            result.pop("sources")
            return dict(result,directory=str(job.output.root),state="await_save")
        return job.confirm(owner,payload["token"])
