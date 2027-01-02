"""仅从宿主已核验副本读取回执整理原文报告，复用既有Word渲染及只写新文件。"""
from project_report import TempOutput, sha, render_report_docx
from copy_artifact_read import COPY_READ
from tool_run import ToolRun

COPY_REPORT="project.copy_report_preview"

def report_preview(readback, guard):
    result={}
    def observe():
        guard()
        if (readback.get("state")!="literal_copy_readback" or readback.get("writes")!=0
                or readback.get("registered") is not False or not readback.get("observations")):
            raise PermissionError("copy_report_dependency")
        return dict(state="literal_copy_readback",observations=len(readback["observations"]),writes=0,registered=False)
    def build(dependency):
        if dependency!=readback["toolReceipt"]["result"]:raise PermissionError("copy_report_dependency")
        lines=["副本选段整理报告（仅已确认摘录，未核实其事实）",
               "副本："+readback["file"],"副本 SHA-256："+readback["sha256"],
               "原件 SHA-256："+readback["sourceSha256"],"已选范围：第 "+str(readback["first"])+" 起 "+str(readback["count"])+" 行/段",""]
        for row in readback["observations"]:
            if sha(row["quote"].encode("utf8"))!=row["sha256"]:raise PermissionError("copy_report_quote")
            lines.extend(["第 "+str(row["number"])+(" 行" if row["locator"]=="line" else " 段")+("（已截断）" if row["truncated"] else ""),
                          row["quote"],"摘录 SHA-256："+row["sha256"],""])
        lines.append("仅整理以上明确授权的文字；不代表原文陈述真实、完整或已获批准。")
        text="\n".join(lines);digest=sha(text.encode("utf8"))
        # 预览即校验Word可渲染，但不分配目录或创建文件。
        raw=render_report_docx(text,digest)
        result.update(state="await_confirmation",text=text,sha256=digest,docxSha256=sha(raw),bytes=len(raw),
                      sourceCount=len(readback["observations"]),writes=0,registered=False)
        return dict(state="awaiting_confirmation",sources=len(readback["observations"]),writes=0)
    steps={COPY_READ:((),observe),COPY_REPORT:((COPY_READ,),build)}
    run=ToolRun(steps,steps,guard);run.dispatch(run.plan([COPY_REPORT]))
    result["toolReceipt"]=dict(completed=list(run.results),result=run.results[COPY_REPORT])
    guard()
    return result

def report_save(root,readback,preview,guard):
    if report_preview(readback,guard)!=preview:raise PermissionError("copy_report_preview_changed")
    guard()
    output=TempOutput.create()
    guard()
    saved=output.save_docx(preview["text"],preview["sha256"],root)
    # 保存结果不明不得自动重试；仅实际磁盘写入与回读才可报完成。
    try:guard()
    except Exception:return dict(state="unverified",registered=False)
    if (saved.get("state")!="saved" or saved.get("writes")!=1 or saved.get("sha256")!=preview["docxSha256"]
            or saved.get("report_sha256")!=preview["sha256"] or saved.get("bytes")!=preview["bytes"]):
        return dict(state="unverified",registered=False)
    return dict(saved,registered=False,readbackVerified=True,toolReceipt=preview["toolReceipt"])
