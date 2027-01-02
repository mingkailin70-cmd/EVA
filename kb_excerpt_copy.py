"""只从已投递的本机项目摘录生成副本，保存须另行确认。"""
from contextlib import closing, contextmanager
from copy import deepcopy
from hashlib import sha256
import secrets
import sqlite3
import threading
import time

from goal_host import Denied
from kb_excerpt_docx import render_excerpt_docx, checklist_lines
from project_files import Close, identity, open_checked
from project_report import TempOutput
from file_copy_port import read_pinned, staged
from project_documents import budget_reviews, docx_segments
from project_xlsx import read as read_xlsx
from project_pptx import read as read_pptx
from pdf_ocr import capture as capture_pdf
from image_ocr import capture as capture_image


def split_budget_review(rows, raw, grant):
    """只核对用户勾选的 Word 原文和 Excel 同行 A 标签、B 原值。"""
    from xlsx_numeric_copy import value
    from project_documents import ParseRefused

    cells = [r for r in rows if r["locator"] == "xlsx_cell"]
    if len(rows) != 3 or len(cells) != 2:
        return []
    label, amount = sorted(cells, key=lambda r: r["cell"])
    line = label["number"]
    # 单位必须由选中的标签给出，保留原量级，不换算。
    metric, _, suffix = label["quote"].rpartition("（")
    if (label["cell"] != f"A{line}" or amount["cell"] != f"B{line}"
            or label["valueType"] != "text" or amount["valueType"] != "number_raw"
            or any(label[k] != amount[k] for k in ("file_id","content_sha256","sheet","number"))
            or not metric.endswith("预算") or suffix not in ("元）","万元）")):
        return []
    try:
        _, literal, sheet = value(raw, grant, amount["cell"], for_edit=False)
    except ParseRefused:
        return []
    if literal != amount["quote"] or sum(c["row"] == line for c in sheet["cells"]) != 2:
        return []
    # 仅借用现有金额比较规则，合成文本不进入引用或导出。
    word = next(r for r in rows if r["locator"] != "xlsx_cell")
    combined = dict(amount, valueType="text", quote=metric+" "+literal+suffix[:-1])
    reviews = budget_reviews([word, combined])
    for review in reviews:
        review["labelRef"] = label["ref"]
    return reviews


class ExcerptCopy:
    def __init__(self, output):
        if type(output) is not TempOutput:
            raise Denied()
        self.output = output
        # 预留时开始计时，绑定和生成副本不能延长授权。
        self.deadline = time.monotonic()+60
        self.lock = threading.RLock()
        self.state = "new"
        self.second = None
        self.allowed_refs = None

    def bind(self, host, owner, binding, review, *, allowed_refs=None):
        # 仅由已激活的 KnowledgeStage 调用。原读票随后仍须通过首字节检查。
        with self.lock:
            if self.state != "new" or not host.fence_connect:
                raise Denied()
            self.host, self.owner, self.query = host, owner, binding.question
            self.items = deepcopy(review["items"])
            if allowed_refs is not None:
                refs = set(allowed_refs)
                if not refs or not refs <= {row["ref"] for row in self.items}:
                    raise Denied()
                self.allowed_refs = frozenset(refs)
            self.method = review.get("method")
            self.source_scope = binding.source_scope
            self.project = binding.project.store.open_selected(owner, ttl=60)
            if not self.project:
                raise Denied()
            try:
                if (self.project.key, self.project.generation) != (binding.project.key, binding.generation):
                    raise Denied()
                self.stamp = host.knowledge_stamp(owner, self.project)
                self.set_expiry(min(binding.ticket.expires, self.deadline))
                self.state = "bound"
            except Exception:
                self.project.close()
                raise

    def set_expiry(self, until):
        # 持有任务锁，只缩短期限。先启动新计时器，避免启动失败后丢失清理。
        previous = getattr(self, "timer", None)
        if previous and until >= self.until:
            return
        remaining = until - time.monotonic()
        if remaining <= 0:
            raise Denied()
        timer = threading.Timer(remaining, self.cancel)
        timer.daemon = True
        timer.start()
        self.timer, self.until = timer, until
        if previous:
            previous.cancel()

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
            self.second = None
            self.raw = b""
            self.sources = []
            self.project.close()

    def check(self):
        p = self.project
        if (time.monotonic() >= self.until or self.owner in self.host.access_pending
                or self.host.knowledge_stamp(self.owner,p) != self.stamp):
            raise Denied()
        p.guard(p.ticket)

    def join(self, other):
        # 调用方持有登记锁。仅合并同范围的两张已投递读票，不延长任一授权。
        with self.lock, other.lock:
            if (self is other or self.state != "read" or other.state != "read"
                    or self.second or other.second or self.host is not other.host
                    or self.allowed_refs is not None or other.allowed_refs is not None
                    or self.owner != other.owner or self.query == other.query
                    or self.method != "lexical_and" or other.method != self.method
                    or self.source_scope != other.source_scope
                    or self.project.store is not other.project.store
                    or self.project.key != other.project.key
                    or self.project.generation != other.project.generation):
                raise Denied()
            with self.host.lock:
                self.check()
                other.check()
                self.set_expiry(other.until)
                self.second = (other.query, list(other.items))
            other.cancel()

    def reviewed_items(self, query, expected):
        read = self.project.knowledge
        review = (read(self.project.ticket, query, self.source_scope) if self.source_scope
                  else read(self.project.ticket, query))
        if review["items"] != expected or review.get("method") != self.method:
            raise Denied()
        return review["items"]

    def preview(self, owner, refs, *, checklist=None):
        with self.lock:
            if self.state != "read" or owner != self.owner:
                raise Denied()
            try:
                if (type(refs) is not list or not 1 <= len(refs) <= 3
                        or any(type(x) is not str for x in refs) or len(set(refs)) != len(refs)):
                    raise Denied()
                with self.host.lock:
                    self.check()
                if self.allowed_refs is not None and (checklist is not None or not set(refs) <= self.allowed_refs):
                    raise Denied()
                by_ref = {r["ref"]:r for r in self.reviewed_items(self.query, self.items)}
                if self.second:
                    for row in self.reviewed_items(*self.second):
                        by_ref.setdefault(row["ref"], row)
                if any(ref not in by_ref for ref in refs):
                    raise Denied()
                # 清单只关联此次已完整匹配且位于不同文件的引用；标签不触发额外读取。
                if checklist is not None:
                    checklist_lines(checklist)
                    if (self.method != "lexical_and"
                            or len({by_ref[ref]["file_id"] for ref in refs})<2):
                        raise Denied()
                self.sources = []
                verified_pdf = None
                verified_image = None
                workbook = None
                for ref in refs:
                    r = by_ref[ref]
                    name = r["file"]
                    if name.lower().endswith((".txt",".md")):
                        loc = f'{r["file"]} 行 {r["number"]} 字符 {r["start"]}–{r["end"]}'
                    elif name.lower().endswith(".docx") and r["locator"] in ("paragraph","docx_table_cell_paragraph"):
                        pin = self.project.files.pin
                        instance, raw = read_pinned(pin.root,name)
                        if (instance != pin.sources[name]["instance"]
                                or sha256(raw).hexdigest() != r["content_sha256"]):
                            raise Denied()
                        table = r["locator"] == "docx_table_cell_paragraph"
                        kind = f'docx_table_{r["table"]}_{r["row"]}_{r["cell"]}_{r["cellParagraph"]}' if table else "paragraph"
                        try:
                            segments = docx_segments(raw,literal_only=True,literal_tables=True) if table else docx_segments(raw,literal_only=True)
                            paragraphs = {n:t for k,n,t in segments if k == kind}
                        except ValueError:
                            raise Denied() from None
                        if paragraphs.get(r["number"],"")[r["start"]-1:r["end"]] != r["quote"]:
                            raise Denied()
                        loc = (f'{name} 表格 {r["table"]} XML行 {r["row"]} XML单元格 {r["cell"]} 格内段落 {r["cellParagraph"]} 正文全局'
                               if table else f'{name} ')+f'段落 {r["number"]} 字符 {r["start"]}-{r["end"]}'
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
                            workbook = raw, grant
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
                        if not grant or grant["name"] != name or grant["sha256"] != r["content_sha256"]:raise Denied()
                        table = r["locator"]=="pptx_table_cell_paragraph"
                        if table and (not grant.get("tables") or r["slide"]!=grant["slide"]):raise Denied()
                        if not table and r["locator"]!=f"pptx_slide_{grant['slide']}_paragraph":raise Denied()
                        expected_kind=f'pptx_slide_{r["slide"]}_table_{r["table"]}_{r["row"]}_{r["cell"]}_paragraph' if table else r["locator"]
                        instance, raw = read_pinned(pin.root,name)
                        if (instance != pin.sources[name]["instance"]
                                or sha256(raw).hexdigest() != grant["sha256"]):
                            raise Denied()
                        try:
                            segments = read_pptx(raw,grant)
                        except ValueError:
                            raise Denied() from None
                        text = next((text for kind,n,text in segments
                                     if kind==expected_kind and n==r["number"]),None)
                        if (text is None or not 1<=r["start"]<=r["end"]<=len(text)
                                or text[r["start"]-1:r["end"]]!=r["quote"]):
                            raise Denied()
                        loc = (f'{name} 幻灯片 {grant["slide"]} XML表格 {r["table"]} 行 {r["row"]} 单元格 {r["cell"]} ' if table else f'{name} 幻灯片 {grant["slide"]} ')+f'静态段落 {r["number"]} 字符 {r["start"]}-{r["end"]}'
                    elif name.lower().endswith(".png") and r["locator"] == "ocr_line":
                        # 只复核明确登记的原图，缓存OCR不能单独作为导出证据。
                        pin = self.project.files.pin
                        if name not in pin.ocr_names or name not in pin.ocr_images:
                            raise Denied()
                        if verified_image is None:
                            instance, raw = read_pinned(pin.root,name)
                            source = pin.sources[name]
                            if (instance != source["instance"]
                                    or sha256(raw).hexdigest() != r["content_sha256"]):
                                raise Denied()
                            try:
                                fresh = capture_image(raw)
                            except ValueError:
                                raise Denied() from None
                            if fresh != source["ocr"]:
                                raise Denied()
                            verified_image = (name, fresh)
                        image, obs = verified_image
                        if image != name or not 1 <= r["number"] <= len(obs["lines"]):
                            raise Denied()
                        line = obs["lines"][r["number"]-1]
                        if (line["text"] != r["quote"] or r["start"] != 1 or r["end"] != len(line["text"])
                                or line["box"] != r["ocr"]["box"] or line["words"] != r["ocr"]["words"]
                                or (obs["width"],obs["height"]) != (r["ocr"]["width"],r["ocr"]["height"])
                                or r["ocr"]["confidence"] is not None):
                            raise Denied()
                        box = ",".join(str(x) for x in line["box"])
                        loc = (f'{name} PNG OCR 第{r["number"]}行; '
                               f'原图{obs["width"]}x{obs["height"]}, 像素框 {box}; '
                               '机器转录未人工核对, 无置信度')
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
                self.raw = render_excerpt_docx(self.sources, checklist=checklist)
                self.digest = sha256(self.raw).hexdigest()
                self.name = "EVA-"+secrets.token_hex(12)+".docx"
                self.nonce = secrets.token_urlsafe(24)
                # 两轮查询仅核对本次勾选且已重验的引用，不把提示写进用户清单。
                result = dict(token=self.nonce, sources=deepcopy(self.sources), filename=self.name,
                              sha256=self.digest, writes=0)
                if checklist is not None:
                    result["checklist"] = deepcopy(checklist)
                    selected = [by_ref[ref] for ref in refs]
                    reviews = budget_reviews(selected)
                    if not reviews and workbook:
                        reviews = split_budget_review(selected, *workbook)
                    if reviews:
                        result["amountReviews"] = reviews
                with self.host.lock:
                    self.check()
                    self.state = "preview"
                    return result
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

    def confirm(self, owner, nonce, *, return_receipt=False, commit_check=None):
        with self.lock:
            if self.state != "preview" or owner != self.owner or nonce != self.nonce:
                raise Denied()
            self.state = "saving"
        root = self.output.root
        published = False
        receipt = None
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
                            if return_receipt is True:
                                from evidence_version_review import seal_excerpt
                                receipt = seal_excerpt(self)
                            if commit_check is not None and (not callable(commit_check) or commit_check() is not True):
                                raise Denied()
                            published_instance = publish(root/self.name)
                            published = True
                def same_artifact(handle):
                    if identity(handle)!=published_instance:
                        raise OSError("artifact_replaced")
                if read_pinned(root,self.name,source_check=same_artifact)[1] != self.raw:
                    raise OSError()
                if receipt is not None:
                    from dataclasses import replace
                    receipt=replace(receipt,artifact_instance=published_instance)
                result = dict(state="saved",filename=self.name,sha256=self.digest,writes=1)
                # 只有可信宿主可要求内存回执；原HTTP Registry不传此参数。
                return (result,receipt) if return_receipt is True else result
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
            job.offer_id = secrets.token_urlsafe(24)
            self.jobs[owner,job.offer_id] = job
            return job

    def goal_request(self, owner, payload, goals, now):
        from project_evidence_goal import EvidenceGoalStage
        action = payload["action"]
        fields = {"evidence_plan":{"refs","spec"}, "evidence_decide":{"nonce","confirmed"}}
        if (action not in fields or set(payload) != {"session","action","offer"} | fields[action]
                or payload["session"] != owner or type(payload["offer"]) is not str):
            raise Denied()
        with self.lock:
            job = self.jobs.get((owner, payload["offer"]))
        if not job or time.monotonic() >= job.deadline:
            raise Denied()
        if action == "evidence_plan":
            spec = payload["spec"]
            if type(spec) is not dict or spec.get("action") != "preview":
                raise Denied()
            stage = EvidenceGoalStage(job, goals, owner, payload["refs"],
                                      lambda: time.monotonic() < job.deadline)
            review = stage.preview(spec, now)
            job.goal_stage = stage
            return review
        stage = getattr(job, "goal_stage", None)
        if not stage or stage.goals is not goals or type(payload["nonce"]) is not str:
            raise Denied()
        return stage.confirm(owner, payload["nonce"], confirmed=payload["confirmed"], now=now)

    def request(self, owner, payload):
        action = payload["action"]
        fields = {"excerpt_join":{"secondOffer"}, "excerpt_preview":{"refs"}, "excerpt_confirm":{"token"}, "excerpt_cancel":set()}
        extra = {"checklist"} if action=="excerpt_preview" and "checklist" in payload else set()
        if (action not in fields or set(payload)!={"action","session","offer"} | fields[action] | extra
                or type(payload["offer"]) is not str
                or (extra and type(payload["checklist"]) is not dict)):
            raise Denied()
        key = owner,payload["offer"]
        with self.lock:
            job = self.jobs.get(key)
            if not job or time.monotonic()>=job.deadline:
                raise Denied()
            if action=="excerpt_join":
                second=payload["secondOffer"]
                if type(second) is not str:
                    raise Denied()
                other=self.jobs.get((owner,second))
                if not other or time.monotonic()>=other.deadline:
                    raise Denied()
                job.join(other)
                # 第二张票只保留撤销能力；旧页面不可独立预览或提交。
                self.jobs[owner,second]=job
                return dict(state="joined",writes=0)
            if action!="excerpt_cancel" and job.offer_id!=payload["offer"]:
                raise Denied()
            if action=="excerpt_cancel":
                with job.lock:
                    if job.state not in ("read","preview"):
                        raise Denied()
                    job.cancel()
                return dict(state="cancelled",writes=0)
        if action=="excerpt_preview":
            result=job.preview(owner,payload["refs"],checklist=payload.get("checklist"))
            # 页面已有原文。预览只补充本机目标和写票，绝不重复传递原文。
            result.pop("sources")
            return dict(result,directory=str(job.output.root),state="await_save")
        return job.confirm(owner,payload["token"])
