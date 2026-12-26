"""Bounded report draft and new UTF-8 file only, no Office/app/overwrite."""
from pathlib import Path
from datetime import datetime,timedelta,timezone
import os,tempfile,secrets,hashlib,msvcrt
from project_files import approved_root,open_checked,Close,identity,Refused

MAX_REPORT_BYTES=32768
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

class TempOutput:
    """Only a trusted host-provided dedicated local temporary directory."""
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
        source=Path(project_root)
        if self.root==source or self.root in source.parents or source in self.root.parents:raise Refused("output_overlaps_source")
        # Deny-delete pinned destination directory during exclusive file creation/readback.
        root=approved_root(str(self.root));h=open_checked(root,True)
        path=None;created=False;fileid=None
        try:
            if identity(h)!=self.instance:raise Refused("output_directory_changed")
            name="EVA-report-"+secrets.token_hex(12)+".txt";path=root/name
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
                with os.fdopen(rd,"rb") as f:actual=f.read(MAX_REPORT_BYTES+1)
            finally:
                if read is not None:Close(read)
            if actual!=raw:raise ValueError("report_readback_mismatch")
            return {"state":"saved","filename":name,"path":str(path),"sha256":sha(actual),"bytes":len(actual),
                    "text":actual.decode("utf8"),"format":"text/plain; charset=utf-8","writes":1}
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

