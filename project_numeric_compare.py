"""Explicit cross-file literal numeric comparison, trusted host only."""
import re
from decimal import Decimal, localcontext
from local_projects import RegisteredProject
from project_files import Refused

# 仅接受有限的小数原值，不猜测单位或显示格式。
NUMBER = re.compile(r"[+-]?(?:[0-9]{1,40}(?:\.[0-9]{0,40})?|\.[0-9]{1,40})")

def _number(cell, kind):
    if cell is None:
        return None
    if kind == "xlsx" and cell.get("valueType") != "number_raw":
        return None
    value = cell["quote"]
    if not NUMBER.fullmatch(value) or sum(c.isdigit() for c in value) > 40:
        return None
    return Decimal(value)

def _position_selection(value):
    if type(value) is not tuple or len(value) != 6:
        raise Refused("comparison_scope")
    file_id, sha256, sheet, col, first, last = value
    if (type(file_id) is not str or not re.fullmatch("[0-9a-f]{24}", file_id)
        or type(sha256) is not str or not re.fullmatch("[0-9a-f]{64}", sha256)
        or sheet is not None and (type(sheet) is not str or not 1 <= len(sheet) <= 31)
        or any(type(v) is not int for v in (col, first, last))
        or not 1 <= col <= 32 or not 1 <= first <= last <= 128
        or last-first >= 32):
        raise Refused("comparison_scope")
    return value

def _pinned_sources(project,ticket,left,right,*,literal_tables=False):
    """Must run under the existing project and store locks."""
    key,gen,catalog=project.store.source_catalog(project.owner)
    if (key,gen)!=(project.key,project.generation):
        raise Refused("comparison_generation")
    names=[]
    for file_id,sha256,*_ in (left,right):
        matches=[f["file"] for f in catalog["files"]
                 if f["fileId"]==file_id and f["sha256"]==sha256]
        if len(matches)!=1:
            raise Refused("comparison_source_changed")
        names.append(matches[0])
    project.ensure_source(ticket)
    sources=[]
    for name,sel in zip(names,(left,right)):
        source=project.files.pin.sources.get(name,{})
        if source.get("sha256")!=sel[1]:
            raise Refused("comparison_source_changed")
        if sel[2] is None and "csv" in source:
            rows,kind=source["csv"],"csv"
        elif "xlsx" in source and source["xlsx"]["sheet"]==sel[2]:
            rows,kind=source["xlsx"]["cells"],"xlsx"
        elif literal_tables and type(sel[2]) is int and name.lower().endswith(".docx"):
            from file_copy_port import read_pinned
            from project_documents import docx_segments, ParseRefused, sha
            instance,raw=read_pinned(project.files.pin.root,name)
            if (instance,sha(raw))!=(source["instance"],source["sha256"]):
                raise Refused("comparison_source_changed")
            try:
                segments=docx_segments(raw,literal_only=True,literal_tables=True,single=True,
                                       table_selection=sel[2:])
            except ParseRefused as exc:
                raise Refused(str(exc)) from None
            rows=[]
            for loc,_,quote in segments:
                match=re.fullmatch(r"docx_table_(\d+)_(\d+)_(\d+)_1",loc)
                if not match or int(match[1])!=sel[2]:raise Refused("word_table_scope")
                rows.append(dict(row=int(match[2]),column=int(match[3]),quote=quote))
            kind="docx"
        elif literal_tables and type(sel[2]) is tuple and name.lower().endswith(".pptx"):
            from file_copy_port import read_pinned
            from project_documents import ParseRefused, sha
            from project_pptx import read as read_pptx
            slide,table=sel[2]
            pin=project.files.pin
            grant=pin.pptx_grant
            if grant != dict(name=name,slide=slide,sha256=sel[1],tables=True):
                raise Refused("comparison_sheet_changed")
            instance,raw=read_pinned(pin.root,name)
            if (instance,sha(raw))!=(source["instance"],source["sha256"]):
                raise Refused("comparison_source_changed")
            try:
                segments=read_pptx(raw,grant,table_selection=(table,*sel[3:]))
            except ParseRefused as exc:
                raise Refused(str(exc)) from None
            rows=[]
            for loc,_,quote in segments:
                match=re.fullmatch(r"pptx_slide_(\d+)_table_(\d+)_(\d+)_(\d+)_paragraph",loc)
                if not match or (int(match[1]),int(match[2]))!=(slide,table):
                    raise Refused("pptx_table_scope")
                rows.append(dict(row=int(match[3]),column=int(match[4]),quote=quote))
            kind="pptx"
        else:
            raise Refused("comparison_sheet_changed")
        sources.append((rows,kind))
    return gen,sources

def deliver_numeric_comparison(project, ticket, left, right, metric, unit, current, send_one):
    """Compare two explicitly aligned row intervals (right minus left), never join by assumption."""
    left, right = _position_selection(left), _position_selection(right)
    if (type(project) is not RegisteredProject or not callable(current) or not callable(send_one)
        or left[0] == right[0] or left[5]-left[4] != right[5]-right[4]
        or any(type(v) is not str or not v.strip() or v != v.strip()
               or len(v)>80 or any(ord(c)<32 for c in v) for v in (metric, unit))):
        raise Refused("comparison_scope")
    # 宿主须明确确认两组位置、指标、单位及逐行对应关系。
    binding=(project.owner,project.key,project.generation,left,right,metric,unit,"explicit_position")
    def guard():
        project.guard(ticket)
        if current(*binding) is not True:
            raise PermissionError("comparison_scope_changed")
        project.guard(ticket)
    with project.lock, project.store.lock:
        guard()
        gen,sources=_pinned_sources(project,ticket,left,right)
        selections=[]
        for (rows,kind),sel in zip(sources,(left,right)):
            selected={}
            for c in rows:
                if c["column"]==sel[3] and sel[4]<=c["row"]<=sel[5]:
                    if c["row"] in selected:
                        raise Refused("comparison_ambiguous")
                    selected[c["row"]]=c
            selections.append((selected,kind))
        pairs=[]
        with localcontext() as ctx:
            ctx.prec=100
            for offset in range(left[5]-left[4]+1):
                lr,rr=left[4]+offset,right[4]+offset
                a,b=(_number(rows.get(row),kind) for (rows,kind),row in zip(selections,(lr,rr)))
                pair=dict(leftRow=lr,rightRow=rr,state="not_comparable")
                if a is not None and b is not None:
                    pair.update(state="equal" if a==b else "different",left=format(a,"f"),
                                right=format(b,"f"),delta=format(b-a,"f"))
                pairs.append(pair)
        result=dict(state="literal_comparison",alignment="explicit_position",metric=metric,unit=unit,
                    unitVerified=False,generation=gen,leftSelection=left,rightSelection=right,pairs=pairs)
        guard()
        return send_one(result)

def deliver_keyed_numeric_comparison(project, ticket, left, right, metric, unit, current, send_one, *, alignment="explicit_text_key"):
    """Compare explicitly selected text keys and literal numeric cells across two files.

    Selection: (file_id, sha256, sheet_or_table, key_col, value_col, first_row, last_row).
    CSV uses None, XLSX a sheet name, DOCX a 1-based table integer, PPTX
    an explicit (registered slide, XML table) tuple. Literal keys compare
    exactly; numeric/formula XLSX keys are
    not interpreted or converted from a displayed format.
    """
    def selection(value):
        if type(value) is not tuple or len(value)!=7:
            raise Refused("comparison_scope")
        fid,sha,sheet,k,v,first,last=value
        _position_selection((fid,sha,None if type(sheet) in (int,tuple) else sheet,v,first,last))
        if type(sheet) is int and not 1<=sheet<=128:raise Refused("comparison_scope")
        if type(sheet) is tuple and (len(sheet)!=2 or any(type(n) is not int for n in sheet)
                                    or not 1<=sheet[0]<=32 or not 1<=sheet[1]<=128):
            raise Refused("comparison_scope")
        if type(k) is not int or not 1<=k<=32 or k==v:
            raise Refused("comparison_scope")
        return value
    left,right=selection(left),selection(right)
    if (type(alignment) is not str or alignment not in ("explicit_text_key","explicit_key_sum") or type(project) is not RegisteredProject or not callable(current) or not callable(send_one)
        or left[0]==right[0]
        or any(type(v) is not str or not v.strip() or v!=v.strip()
               or len(v)>80 or any(ord(c)<32 for c in v) for v in (metric,unit))):
        raise Refused("comparison_scope")
    binding=(project.owner,project.key,project.generation,left,right,metric,unit,alignment)
    def guard():
        project.guard(ticket)
        if current(*binding) is not True:
            raise PermissionError("comparison_scope_changed")
        project.guard(ticket)

    with project.lock,project.store.lock:
        guard()
        gen,sources=_pinned_sources(project,ticket,left,right,literal_tables=True)
        indices=[]; missing=[]
        for side,((rows,kind),sel) in enumerate(zip(sources,(left,right))):
            _,_,_,k,v,first,last=sel
            cells={}
            for c in rows:
                pos=(c["row"],c["column"])
                if first<=pos[0]<=last and pos[1] in (k,v):
                    if pos in cells:
                        raise Refused("comparison_ambiguous")
                    cells[pos]=c
            by_key={}
            for row in range(first,last+1):
                key_cell=cells.get((row,k))
                if key_cell is None or (kind=="xlsx" and key_cell.get("valueType")!="text"):
                    missing.append(dict(state="missing_or_nontext_key",
                                        leftRows=[row] if side==0 else [],
                                        rightRows=[row] if side==1 else []))
                    continue
                # 仅按原文精确匹配，不去空格、不改大小写、不模糊合并。
                key=key_cell["quote"]
                by_key.setdefault(key,[]).append((row,_number(cells.get((row,v)),kind)))
            indices.append(by_key)
        a,b=indices
        pairs=[]
        with localcontext() as ctx:
            ctx.prec=100
            for key in dict.fromkeys((*a,*b)):
                l,r=a.get(key,[]),b.get(key,[])
                pair=dict(key=key,leftRows=[x[0] for x in l],rightRows=[x[0] for x in r],
                          state="not_comparable")
                if alignment=="explicit_text_key" and (len(l)>1 or len(r)>1):
                    pair["state"]="ambiguous_key"
                elif not l or not r:
                    pair["state"]="unmatched_key"
                elif all(value is not None for _,value in (*l,*r)):
                    # 仅明确许可求和的模式合并重复键；整组必须有完整数值，不能把未知当零。
                    x,y=(sum((value for _,value in group),Decimal(0)) for group in (l,r)) if alignment=="explicit_key_sum" else (l[0][1],r[0][1])
                    pair.update(state="equal" if x==y else "different",left=format(x,"f"),
                                right=format(y,"f"),delta=format(y-x,"f"))
                pairs.append(pair)
        result=dict(state="literal_comparison",alignment=alignment,metric=metric,unit=unit,
                    unitVerified=False,generation=gen,leftSelection=left,rightSelection=right,
                    pairs=pairs+missing)
        guard()
        return send_one(result)
