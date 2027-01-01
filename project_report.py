"""Bounded report draft and new UTF-8 file only, no Office/app/overwrite."""
from pathlib import Path
from datetime import datetime,timedelta,timezone
import os,tempfile,secrets,hashlib,msvcrt
from project_files import approved_root,open_checked,Close,identity,Refused

MAX_REPORT_BYTES=32768
MAX_REPORT_DOCX_BYTES=262144
class WriteUncertain(RuntimeError):pass
def sha(raw):return hashlib.sha256(raw).hexdigest()

def build(body,project_name,scope):
    if body.get("state")!="read_only" or body.get("completion")!="registered_project_weekly_report":
        raise ValueError("report_requires_actual_observations")
    data={o["tool"]:o["data"] for o in body.get("observations",[])}
    preview=data.get("project.preview_records");agenda=data.get("tasks.list")
    if not preview or not agenda or agenda.get("truncated") or "project.summary_counts" not in data:
        raise ValueError("report_evidence_incomplete")
    if len(preview["records"])>24 or len(agenda["items"])>20:
        raise ValueError("report_limit")
    by={r["ref"]:r for r in preview["records"]}
    lines=["项目周报 / 工作总结草稿（只读观察，待人工核对）","项目："+project_name,
           "日程范围："+scope,"",
           "一、已登记项目摘要（非自动推断；以下为登记原文）"]
    for ref in preview["summaries"]:
        x=by[ref];lines.append("- "+x["quote"]+" [来源 "+ref+"]")
    if not preview["summaries"]:lines.append("- 暂无已登记摘要。")
    lines+=["","二、已登记事件与记录（不等同于本周已完成工作）"]
    for x in preview["records"]:
        lines.append("- "+x["quote"])
        lines.append("  原记录："+x["file"]+" 第"+str(x["line"])+"行；文件ID "+x["file_id"]+"；SHA-256 "+x["content_sha256"]+"；来源 "+x["ref"])
    if not preview["records"]:lines.append("- 暂无已登记原记录。")
    lines+=["","三、待核对分歧（不擅自认定最终决定）"]
    for conflict in preview["conflicts"]:
        lines.append("- 未解决："+ " / ".join(by[ref]["quote"]+" [来源 "+ref+"]" for ref in conflict["refs"]))
    if not preview["conflicts"]:lines.append("- 当前登记记录未发现结构化冲突；不代表真实情况无冲突。")
    lines.append("未确认或非结构化记录排除："+str(preview["excluded"])+" 条。")
    lines+=["","四、"+scope+"已登记待办（待核对，未改日程）"]
    for x in agenda["items"]:
        due="未定"
        if x["due"]:
            try:
                value=datetime.fromisoformat(x["due"])
                if value.tzinfo is None:raise ValueError("naive due")
                due=value.astimezone(timezone(timedelta(hours=8))).strftime("%Y-%m-%d %H:%M:%S")+"（北京时间）"
            except (ValueError,TypeError):due=str(x["due"])+"（原登记时刻，待核对）"
        lines.append("- "+x["title"]+"；到期 "+due+"；待办ID "+str(x["id"]))
    if not agenda["items"]:lines.append("- 所选范围内未登记待办。")
    conflict=data.get("tasks.conflicts")
    if conflict is not None:
        lines+=["","日程冲突观察："+str(conflict["text"])]
    lines+=["","五、整理建议","- 先核对上述来源与待确认分歧，再安排待办优先级。",
            "- 本稿不代表任务已经完成、决策已经批准或实际日历无冲突；不生成未经证实的结论。",""]
    text="\n".join(lines)
    raw=text.encode("utf8")
    if not 1<=len(raw)<=MAX_REPORT_BYTES:raise ValueError("report_bytes_limit")
    return {"text":text,"sha256":sha(raw),"bytes":len(raw),"sourceCount":len(preview["records"]),
            "taskCount":len(agenda["items"]),"conflictCount":len(preview["conflicts"])},preview

def render_report_docx(text, expected):
    """Render only the existing bounded, already-approved report text."""
    from kb_excerpt_docx import _text, _paragraph, XML_DECL, TYPES, RELS
    import io,zipfile
    from xml.etree import ElementTree as ET
    if type(text) is not str:raise ValueError("report_text")
    raw=text.encode("utf8")
    if not 1<=len(raw)<=MAX_REPORT_BYTES or sha(raw)!=expected:
        raise ValueError("report_digest_mismatch")
    _text(text,MAX_REPORT_BYTES,True)
    lines=text.split("\n")
    w="{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
    doc=XML_DECL+'<w:document xmlns:w="'+w[1:-1]+'"><w:body>'+''.join(_paragraph(line) for line in lines)+'<w:sectPr/></w:body></w:document>'
    stream=io.BytesIO()
    with zipfile.ZipFile(stream,"w",compression=zipfile.ZIP_STORED) as package:
        for name,data in (("[Content_Types].xml",TYPES),("_rels/.rels",RELS),("word/document.xml",doc)):
            package.writestr(zipfile.ZipInfo(name),data.encode("utf8"))
    payload=stream.getvalue()
    if len(payload)>MAX_REPORT_DOCX_BYTES:raise ValueError("report_docx_bound")
    # 校验段落顺序、正文和空行不变。
    with zipfile.ZipFile(io.BytesIO(payload)) as package:
        if package.namelist()!=["[Content_Types].xml","_rels/.rels","word/document.xml"] or package.testzip():
            raise ValueError("report_docx_package")
        if package.read("[Content_Types].xml")!=TYPES.encode("utf8") or package.read("_rels/.rels")!=RELS.encode("utf8"):
            raise ValueError("report_docx_package")
        root=ET.fromstring(package.read("word/document.xml"))
        if root.tag!=w+"document" or len(root)!=1 or root[0].tag!=w+"body":
            raise ValueError("report_docx_structure")
        body=root[0]
        if not len(body) or body[-1].tag!=w+"sectPr":raise ValueError("report_docx_structure")
        observed=[]
        for p in list(body)[:-1]:
            if p.tag!=w+"p" or len(p)!=1 or p[0].tag!=w+"r":raise ValueError("report_docx_structure")
            parts=[]
            for n in p[0]:
                if n.tag==w+"t" and not len(n):parts.append(n.text or "")
                elif n.tag==w+"tab" and not len(n) and not n.text:parts.append("\t")
                else:raise ValueError("report_docx_structure")
            observed.append("".join(parts))
        if observed!=lines:raise ValueError("report_docx_text_readback")
    return payload

class TempOutput:
    """Only a trusted host-provided dedicated local temporary directory."""
    @classmethod
    def create(cls):
        """Host-only allocation. Keep the same pinned directory through review and save."""
        parent = approved_root(str(Path(tempfile.gettempdir()).absolute()))
        root = Path(tempfile.mkdtemp(prefix="eva-report-output-", dir=parent))
        try:
            return cls(str(root))
        except Exception:
            try:
                root.rmdir()
            except OSError:
                pass
            raise

    def __init__(self,raw):
        self.root=approved_root(raw)
        temp=approved_root(str(Path(tempfile.gettempdir()).absolute()))
        if self.root.parent!=temp or not self.root.name.startswith("eva-report-output-"):
            raise Refused("dedicated_temp_output_required")
        h=open_checked(self.root,True)
        try:self.instance=identity(h)
        finally:Close(h)
    def save(self,text,expected,project_root):
        raw=text.encode("utf8")
        if not 1<=len(raw)<=MAX_REPORT_BYTES or sha(raw)!=expected:raise ValueError("report_digest_mismatch")
        return self._save(raw,text,project_root,"txt","text/plain; charset=utf-8",MAX_REPORT_BYTES)

    def save_docx(self,text,expected,project_root):
        raw=render_report_docx(text,expected)
        result=self._save(raw,text,project_root,"docx","application/vnd.openxmlformats-officedocument.wordprocessingml.document",MAX_REPORT_DOCX_BYTES)
        import base64
        return dict(result,report_sha256=expected,docxBase64=base64.b64encode(raw).decode("ascii"))

    def save_comparison_xlsx(self,sheets,expected,project_root,text):
        from keyed_report_xlsx import render,MAX_BYTES
        raw=render(sheets,expected)
        result=self._save(raw,text,project_root,"xlsx","application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",MAX_BYTES)
        return dict(result,report_sha256=expected)

    def _save(self,raw,text,project_root,extension,mime,limit):
        source=Path(project_root)
        if self.root==source or self.root in source.parents or source in self.root.parents:raise Refused("output_overlaps_source")
        # Deny-delete pinned destination directory during exclusive file creation/readback.
        root=approved_root(str(self.root));h=open_checked(root,True)
        path=None;created=False;fileid=None
        try:
            if identity(h)!=self.instance:raise Refused("output_directory_changed")
            name="EVA-report-"+secrets.token_hex(12)+"."+extension;path=root/name
            fd=os.open(path,os.O_WRONLY|os.O_CREAT|os.O_EXCL|os.O_BINARY,0o600);created=True
            try:
                fileid=identity(msvcrt.get_osfhandle(fd))
                with os.fdopen(fd,"wb") as f:
                    fd=None;f.write(raw);f.flush();os.fsync(f.fileno())
            finally:
                if fd is not None:os.close(fd)
            read=open_checked(path)
            try:
                if identity(read)!=fileid:raise Refused("output_file_changed")
                rd=msvcrt.open_osfhandle(read,os.O_RDONLY|os.O_BINARY);read=None
                with os.fdopen(rd,"rb") as f:actual=f.read(limit+1)
            finally:
                if read is not None:Close(read)
            if actual!=raw:raise ValueError("report_readback_mismatch")
            return {"state":"saved","filename":name,"path":str(path),"sha256":sha(actual),"bytes":len(actual),
                    "text":text,"format":mime,"writes":1}
        except BaseException as exc:
            # Never report zero writes unless cleanup of our exact file is verified.
            if created and path is not None:
                try:
                    if path.exists():
                        if fileid is None:raise WriteUncertain("cannot_verify_partial_file")
                        check=open_checked(path)
                        try:same=identity(check)==fileid
                        finally:Close(check)
                        if not same:raise WriteUncertain("cannot_verify_partial_file")
                        path.unlink()
                    if path.exists():raise WriteUncertain("cannot_verify_partial_file")
                except (OSError,ValueError) as error:raise WriteUncertain("cannot_verify_partial_file") from error
            raise
        finally:Close(h)

