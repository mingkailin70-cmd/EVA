"""Host-only handoff from literal-key observation to a confirmed new Word report."""
from contextlib import ExitStack, closing
import hashlib
import json
import secrets
import sqlite3
import time
from project_numeric_compare import deliver_keyed_numeric_comparison
from project_report import TempOutput, MAX_REPORT_BYTES
from file_copy_port import pinned_bytes

def _digest(raw):
    return hashlib.sha256(raw).hexdigest()

def _draft(project, result, output, format_name="docx"):
    pin=project.files.pin
    _,_,catalog=project.store.source_catalog(project.owner)
    sources=[]
    lines=["Keyed numeric comparison (literal source cells)",
           "Metric: "+result["metric"]+" | Declared unit: "+result["unit"]+" (not verified)",
           "Delta = right - left; unresolved keys have no inferred values."]
    if result["alignment"]=="explicit_key_sum":
        lines.extend(["Mode: SUM of all selected literal numeric rows sharing exactly the same text key.",
                      "No partial group totals. Rows missing a key or numeric value remain unresolved; not a full ledger balance."])
    for side,sel in (("Left",result["leftSelection"]),("Right",result["rightSelection"])):
        matches=[f["file"] for f in catalog["files"] if (f["fileId"],f["sha256"])==sel[:2]]
        if len(matches)!=1:raise PermissionError("comparison_source_changed")
        name=matches[0];source=pin.sources[name]
        if source["sha256"]!=sel[1]:raise PermissionError("comparison_source_changed")
        sources.append((name,source["instance"],source["sha256"]))
        selector=sel[2]
        # PPTX引用是授权页、XML表格及行列，不推断显示坐标或测量单位。
        location=(f"PowerPoint slide: {selector[0]} | XML table: {selector[1]}"
                  if type(selector) is tuple else "Word table: "+str(selector)
                  if type(selector) is int else "Sheet: "+json.dumps(selector,ensure_ascii=False))
        lines.extend([side+": "+json.dumps(name,ensure_ascii=False)+" | File ID: "+sel[0],
                      "SHA256: "+sel[1],
                      location+" | key column "+str(sel[3])+
                      " | value column "+str(sel[4])+" | rows "+str(sel[5])+"-"+str(sel[6])])
    lines.append("Results:")
    for pair in result["pairs"]:
        label=json.dumps(pair.get("key"),ensure_ascii=False)
        line=(label+" | "+pair["state"]+" | left rows "+str(pair["leftRows"])+
              " | right rows "+str(pair["rightRows"]))
        if pair["state"] in ("equal","different"):
            line+=" | left="+pair["left"]+" | right="+pair["right"]+" | delta="+pair["delta"]
        lines.append(line)
    text="\n".join(lines);raw=text.encode("utf8")
    if not 1<=len(raw)<=MAX_REPORT_BYTES:raise ValueError("report_bytes_limit")
    digest=_digest(raw)
    extra={}
    if format_name=="xlsx":
        from keyed_report_xlsx import sheets, digest as book_digest, render
        book=sheets(result,[name for name,_,_ in sources])
        digest=book_digest(book)
        # Preview verifies that the exact approved structured workbook renders and reads back.
        render(book,digest)
        extra=dict(format="xlsx",sheets=book)
    # Bind the approved draft to exact selections, versions and output directory.
    binding=(project.owner,project.key,project.generation,result["leftSelection"],
             result["rightSelection"],result["metric"],result["unit"],digest,
             str(output.root),output.instance,project.knowledge_version())
    return {"text":text,"sha256":digest,"binding":binding,**extra},sources

def preview(project,ticket,left,right,metric,unit,current,output,*,format_name="docx",alignment="explicit_text_key"):
    if type(output) is not TempOutput or format_name not in ("docx","xlsx"):raise PermissionError("report_output_scope")
    def make(result):
        draft,_=_draft(project,result,output,format_name)
        # Tickets use object identity. Closing/reopening the project invalidates
        # every outstanding preview, even if the inputs are byte-identical.
        with project.lock:
            project.guard(ticket)
            now = time.monotonic()
            pending = project.pending_reports
            for token, (_, expiry) in list(pending.items()):
                if now >= expiry:
                    del pending[token]
            if len(pending) >= 32:
                raise PermissionError("report_preview_limit")
            nonce = secrets.token_urlsafe(24)
            pending[nonce] = (draft["binding"], min(ticket.expires, now + 60))
            draft["binding"] += (nonce,)
        return draft
    return deliver_keyed_numeric_comparison(project,ticket,left,right,metric,unit,current,make,alignment=alignment)

def save(project,ticket,left,right,metric,unit,current,output,approved_binding,approved,*,format_name="docx",alignment="explicit_text_key"):
    """Recompute after approval and retain both NTFS source handles through publication."""
    if type(output) is not TempOutput or not callable(approved) or format_name not in ("docx","xlsx"):raise PermissionError("report_output_scope")
    scope=(project.owner,project.key,project.generation,left,right,metric,unit,alignment)
    def publish(result):
        draft,sources=_draft(project,result,output,format_name)
        binding=draft["binding"]
        if (type(approved_binding) is not tuple or len(approved_binding) != len(binding)+1
                or approved_binding[:-2] != binding[:-1]
                or type(approved_binding[-1]) is not str):
            raise PermissionError("report_binding_changed")
        if approved_binding[-2] != binding[-1]:
            raise PermissionError("report_source_registry_changed")
        nonce = approved_binding[-1]
        pin=project.files.pin
        with ExitStack() as stack:
            # 双源持有原实例，防止确认后、写入前发生替换或修改。
            for name,instance,expected in sources:
                actual,raw=stack.enter_context(pinned_bytes(pin.root,name))
                if (actual,_digest(raw))!=(instance,expected):
                    raise PermissionError("comparison_source_changed")
            project.guard(ticket)
            # Claim before calling untrusted/reentrant approval logic. A denial,
            # exception or uncertain write requires a fresh preview and decision.
            with project.lock:
                project.guard(ticket)
                grant = project.pending_reports.pop(nonce, None)
                if grant is None or grant[0] != binding or time.monotonic() >= grant[1]:
                    raise PermissionError("report_preview_invalid")
            if current(*scope) is not True or approved(*approved_binding) is not True:
                raise PermissionError("report_scope_changed")
            project.guard(ticket)
            if current(*scope) is not True:raise PermissionError("report_scope_changed")
            project.guard(ticket)
            if time.monotonic() >= grant[1]:raise PermissionError("report_preview_expired")
            # 登记库仍须是原预览版本，防止切换回来后重新激活旧授权。
            with closing(project.store.connect()) as registry:
                registry.execute("PRAGMA busy_timeout=0")
                try:
                    registry.execute("BEGIN IMMEDIATE")
                except sqlite3.OperationalError:
                    raise PermissionError("report_source_registry_unavailable") from None
                project.guard(ticket)
                if project.knowledge_version() != binding[-1]:
                    raise PermissionError("report_source_registry_changed")
                if time.monotonic() >= grant[1]:raise PermissionError("report_preview_expired")
                if format_name=="xlsx":
                    return output.save_comparison_xlsx(draft["sheets"],draft["sha256"],pin.root,draft["text"])
                return output.save_docx(draft["text"],draft["sha256"],pin.root)
    return deliver_keyed_numeric_comparison(project,ticket,left,right,metric,unit,current,publish,alignment=alignment)