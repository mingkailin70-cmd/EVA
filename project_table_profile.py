"""Host-only profile of one explicitly authorized column interval, no source export."""
import re
from local_projects import RegisteredProject
from project_files import Refused
import project_csv as csv
import project_xlsx as xlsx

def deliver_column_profile(project,ticket,file_id,sha256,sheet,column,first,last,current,send_one):
    if (type(project) is not RegisteredProject or not callable(current) or not callable(send_one)
            or not isinstance(file_id,str) or not re.fullmatch(r"[0-9a-f]{24}",file_id)
            or not isinstance(sha256,str) or not re.fullmatch(r"[0-9a-f]{64}",sha256)
            or type(column) is not int or type(first) is not int or type(last) is not int
            or not 1<=column<=min(csv.MAX_COLS,xlsx.MAX_COLUMNS)
            or not 1<=first<=last<=min(csv.MAX_ROWS,xlsx.MAX_ROWS)
            or (sheet is not None and (type(sheet) is not str or not sheet))):
        raise Refused("profile_scope")
    binding=(project.owner,project.key,project.generation,file_id,sha256,sheet,column,first,last)
    def guard():
        project.guard(ticket)
        if current(*binding) is not True:raise PermissionError("profile_scope_changed")
    with project.lock,project.store.lock:
        guard()
        key,gen,catalog=project.store.source_catalog(project.owner)
        candidates=[x["file"] for x in catalog["files"]
                    if x["fileId"]==file_id and x["sha256"]==sha256]
        if (key,gen)!=(project.key,project.generation) or len(candidates)!=1:
            raise Refused("profile_source_changed")
        name=candidates[0]
        if not name.lower().endswith((".csv",".xlsx")):raise Refused("profile_format")
        project.ensure_source(ticket)
        pin=project.files.pin
        source=pin.sources.get(name,{})
        if source.get("sha256")!=sha256:raise Refused("profile_source_changed")
        if "xlsx" in source and source["xlsx"]["sheet"]==sheet:
            rows=source["xlsx"]["cells"];kind="xlsx"
        elif "csv" in source and sheet is None:
            rows=source["csv"];kind="csv"
        else:raise Refused("profile_sheet_changed")
        # 已校验解析器拒绝超限，不用搜索结果的截断摘录。仅计选中坐标。
        cells=[r for r in rows if r["column"]==column and first<=r["row"]<=last]
        distinct={(c.get("valueType","csv_literal"),c["quote"]) for c in cells}
        missing=last-first+1-len(cells)
        # XLSX 原解析器不保留公式/错误的位置；未见字面值不能当空白。
        result=dict(state="selected_interval",format=kind,positions=last-first+1,
                    literalValues=len(cells),duplicateLiteralValues=len(cells)-len(distinct),
                    noLiteralPositions=missing,
                    blankOrAbsent=missing if kind=="csv" else None,
                    unclassifiedNonliteralPositions=missing if kind=="xlsx" else 0,
                    rawNumericLiterals=sum(c.get("valueType")=="number_raw" for c in cells) if kind=="xlsx" else None,
                    numericTextLiterals=sum(bool(xlsx.NUMBER.fullmatch(c["quote"])) for c in cells) if kind=="csv" else None)
        guard()
        # 可信宿主负责会话/授权发送围栏，以免在撤权后投递。
        return send_one(result)
