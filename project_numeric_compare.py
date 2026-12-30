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

def deliver_numeric_comparison(project, ticket, left, right, metric, unit, current, send_one):
    """Compare two explicitly aligned row intervals (right minus left), never join by assumption."""
    def selection(value):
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
    left, right = selection(left), selection(right)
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
        selections=[]
        for name,sel in zip(names,(left,right)):
            source=project.files.pin.sources.get(name,{})
            if source.get("sha256")!=sel[1]:
                raise Refused("comparison_source_changed")
            if sel[2] is None and "csv" in source:
                rows,kind=source["csv"],"csv"
            elif "xlsx" in source and source["xlsx"]["sheet"]==sel[2]:
                rows,kind=source["xlsx"]["cells"],"xlsx"
            else:
                raise Refused("comparison_sheet_changed")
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
