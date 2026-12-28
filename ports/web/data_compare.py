"""同一次明确授权任务的两条原始数据观察；不推断单位、独立性或事实真假。"""
import csv,os,re
from datetime import date
from urllib.parse import urlsplit
from source_receipt import digest,valid


# 仅明确的元数据列名，不能根据值形状、近义标题或网址猜测口径。
CONTEXT={
    "unit":"unit","units":"unit","单位":"unit",
    "quantity":"quantity","metric":"metric","观测量":"quantity",
    "statistical method":"statistical_method","统计方法":"statistical_method",
    "statistical interval":"statistical_interval","统计区间":"statistical_interval",
    "period":"period","时期":"period","date":"date","日期":"date",
    "year":"year","年份":"year","month":"month","月份":"month",
    "site":"site","站点":"site","station":"station",
    "site name":"site_name","site_name":"site_name","站点名称":"site_name",
    "station name":"station_name","station_name":"station_name",
    "site id":"site_id","site_id":"site_id","站点编号":"site_id",
    "station id":"station_id","station_id":"station_id",
    "site code":"site_code","site_code":"site_code",
    "station code":"station_code","station_code":"station_code",
    "upstream":"upstream","republished from":"upstream","转载来源":"upstream","上游来源":"upstream",
}


# 只认明确选中的这几种完整列名，不扫描值列的自由文本或猜统计方法。
STATISTICAL_VALUE_HEADERS={"月均","月末","monthly mean","month-end"}
STATION_FIELDS={"site","station","site_name","station_name","site_id","station_id","site_code","station_code"}


def table_context(p,column):
    context=[dict(kind=CONTEXT[label.casefold()],header=label,column=i,value=raw)
            for i,(label,raw) in enumerate(zip(p["headers"],p["values"]),1)
            if label.casefold() in CONTEXT]
    label=p["headers"][column-1]
    if label.casefold() in STATISTICAL_VALUE_HEADERS:
        context.append(dict(kind="statistical_method",header=label,column=column,value=label,origin="column_header"))
    return context


def upstream_placeholder(value):
    # 只识别整格占位符，保留出版者名称中的相同字样。
    return value.strip().casefold() in {"n/a","unknown","not available","未知","不详","未提供","—","-"}


def context_state(left,right,conditions):
    def fields(v):
        out={}
        for item in (v or {}).get("context",[]):
            if item["value"].strip():out.setdefault(item["kind"],set()).add(item["value"])
        return out
    a,b=fields(left),fields(right)
    shared=any(not upstream_placeholder(v) for v in a.get("upstream",set()) & b.get("upstream",set()))
    a.pop("upstream",None);b.pop("upstream",None)
    differences=[]
    for kind in sorted(a.keys()|b.keys()):
        av,bv=a.get(kind,set()),b.get(kind,set())
        if len(av)>1 or len(bv)>1 or av and bv and av!=bv:
            differences.append(kind)
    # 用户声明不能把原文明确的不同单位强行归为同一单位。
    if conditions["unit"].strip() and any(
        value!=conditions["unit"].strip() for value in a.get("unit",set())|b.get("unit",set())
    ) and "unit" not in differences:
        differences.append("unit")
    if conditions["quantity"].strip() and any(
        value!=conditions["quantity"].strip() for value in a.get("quantity",set())|b.get("quantity",set())
    ) and "quantity" not in differences:
        differences.append("quantity")
    # 只核对明确的 ISO 标签或分列年月，无法对齐的精度及自由文本保留待核。
    declared=conditions["period"].strip()
    iso=r"[0-9]{4}(?:-(?:0[1-9]|1[0-2])(?:-(?:0[1-9]|[12][0-9]|3[01]))?)?"
    same_period=False
    if re.fullmatch(iso,declared):
        # 用每年或每月的首日校验日历合法性，不改变原始时期精度。
        try:
            date.fromisoformat(declared + {4:"-01-01",7:"-01"}.get(len(declared),""))
        except ValueError:
            if differences:return "explicit_metadata_difference",differences,bool(shared)
            return "metadata_pending",[],bool(shared)
        expected={"period":declared,"date":declared,"year":declared[:4],"month":declared[5:7]}
        same_period=bool({"period","date"} & a.keys() or len(declared)==7 and {"year","month"}<=a.keys())
        for kind,label in expected.items():
            for value in a.get(kind,set())|b.get(kind,set()):
                if value==label:
                    continue
                same_period=False
                pattern=r"0[1-9]|1[0-2]" if kind=="month" else iso
                if len(value)==len(label) and re.fullmatch(pattern,value) and kind not in differences:
                    differences.append(kind)
    if differences:return "explicit_metadata_difference",differences,bool(shared)
    # 只有两侧原文都明确提供量、单位和时期，才能说这些标签字面一致。
    # 其他未证口径、采集方法及独立性仍待核。
    required={"quantity","unit"}
    incomplete=any(i["kind"]!="upstream" and not i["value"].strip()
                       for side in (left,right) for i in (side or {}).get("context",[]))
    enough=(not incomplete and a==b and required<=a.keys() and same_period
            and a["quantity"]=={conditions["quantity"].strip()} and a["unit"]=={conditions["unit"].strip()}
            and all(v.strip() for v in conditions.values()))
    return ("metadata_labels_agree" if enough else "metadata_pending"),[],bool(shared)


def one_sided_context_missing(left,right):
    # 仅核对两份已选静态原表的明确字段，不猜其他列或异构文档的含义。
    if not all(v is not None and "table" in v for v in (left,right)):return []
    missing=[]
    rows=[row.get("context",[]) for row in (left,right)]
    def check(label,kinds):
        fields=[[i for i in row if i["kind"] in kinds] for row in rows]
        if not any(fields):return
        for side,items in zip("AB",fields):
            if not any(i["value"].strip() for i in items):
                missing.append(dict(side=side,kind=label,status="empty" if items else "absent"))

    # 一侧无站点信息时只提示一次。已列站名的两侧仍需分别检查编号。
    check("station",STATION_FIELDS)
    if not missing:
        for field in ("station_id","site_id","station_code","site_code"):
            check(field,{field})
    for field in ("statistical_method","statistical_interval","quantity","metric","unit","period","date","year","month"):
        check(field,{field})
    return missing


def enabled():
    return os.environ.get("EVA_PUBLIC_DATA_COMPARE")=="1"


def is_data(result):
    return result.get("data_observation") in ("literal_physical_lines","json_scalar_fields","html_table_rows")


def value(result,selection):
    # 只能选择宿主已有的完整观察，禁止客户端传入正文、回执或自造值。
    if type(selection) is not dict or set(selection)!={"index","column"}:
        raise ValueError()
    index,column=selection["index"],selection["column"]
    r=result["receipt"]
    if (not is_data(result) or result.get("sources")!=[] or r.get("trust")!="origin_tls"
            or r.get("redirects")!=0 or not valid(dict(r,trust="unverified_proxy"),result["url"],"article")
            or type(index) is not int or not 0<=index<len(result["passages"])):
        return None
    p=result["passages"][index]
    if any(k in p for k in ("start","end","value_sha256","line_sha256")) or digest(p["text"].encode())!=p["sha256"]:
        return None
    if result["data_observation"]=="json_scalar_fields":
        if column is not None or type(p.get("json_pointer")) is not str:return None
        raw=p["text"];where={"json_pointer":p["json_pointer"],"json_type":p["json_type"]}
    elif result["data_observation"]=="html_table_rows":
        from ports.web.table_records import serial,enabled
        if (not enabled() or type(column) is not int or type(p.get("table")) is not int or type(p.get("row")) is not int
                or not 1<=column<=len(p["values"])==len(p["headers"]) or serial(p["values"])!=p["text"]
                or digest(serial(p["headers"]).encode())!=p["header_sha256"]):return None
        raw=p["values"][column-1]
        if not raw:return None
        where=dict(table=p["table"],row=p["row"],column=column,header=p["headers"][column-1],header_sha256=p["header_sha256"],context=table_context(p,column))
        # 两层表头必须连同原始位置一起核验，不能只留下拼接后的列名。
        if "header_paths" in p or "header_structure_sha256" in p:
            paths=p.get("header_paths")
            if (not isinstance(paths,list) or len(paths)!=len(p["headers"])
                    or digest(serial(paths).encode())!=p.get("header_structure_sha256")):
                return None
            where.update(header_path=paths[column-1],header_structure_sha256=p["header_structure_sha256"])
    else:
        if type(column) is not int or not 1<=column<=256 or type(p.get("line")) is not int:return None
        try:
            is_csv=urlsplit(result["url"]).path.lower().endswith(".csv")
            fields=next(csv.reader([p["text"]],strict=True)) if is_csv else p["text"].split()
        except (csv.Error,StopIteration):
            return None
        # 只解释所选物理行，不宣称它是一个跨行CSV记录。
        if column>len(fields) or not fields[column-1]:return None
        raw=fields[column-1];where={"line":p["line"],"column":column,"line_format":"csv" if is_csv else "text","filled_fields":sum(bool(f.strip()) for f in fields)}
    return dict(url=result["url"],observed_at=r["observed_at"],body_sha256=r["digest"],
                passage_sha256=p["sha256"],original=p["text"],value=raw,**where)


def direct_upstream(left,right):
    # 只认双方当前已核回执中完整且精确一致的原URL，不追链接、不猜简称、域名或变体。
    if left is None or right is None or left["url"]==right["url"]:return []
    links=[]
    for source,target,direction in ((left,right,"A→B"),(right,left,"B→A")):
        matches=[item for item in source.get("context",[]) if item["kind"]=="upstream" and item["value"]==target["url"]]
        if matches:
            # 同一方向、同一目标只是一条可能关系，保留所有原列位置而不重复计数。
            item=matches[0]
            links.append(dict(direction=direction,source_url=source["url"],target_url=target["url"],
                              table=source["table"],row=source["row"],column=item["column"],header=item["header"],
                              locations=[dict(column=m["column"],header=m["header"]) for m in matches],
                              body_sha256=source["body_sha256"],passage_sha256=source["passage_sha256"],
                              header_sha256=source["header_sha256"],target_body_sha256=target["body_sha256"]))
    return links


def upstream_documents(row):
    # 仅比较明示的 HTTPS 地址，不访问链接。路径及查询串逐字保留，锚点仍见原列。
    docs=set()
    for item in (row or {}).get("context",[]):
        if item["kind"]!="upstream":continue
        url=item["value"].partition("#")[0]
        match=re.fullmatch(r"https://([a-z0-9-]+(?:\.[a-z0-9-]+)+)(?::443)?(/[^\s\\]*)?",url,re.I|re.ASCII)
        if match:
            docs.add((match[1].lower(),match[2] or "/"))
    return docs


def upstream_warnings(left,right):
    # 上游声明自身不完整或文字矛盾，与原数值口径分开标记。
    warnings=[]
    for side,source in zip("AB",(left,right)):
        items=[i for i in (source or {}).get("context",[]) if i["kind"]=="upstream"]
        values={i["value"] for i in items if i["value"].strip()}
        named={v for v in values if not upstream_placeholder(v)}
        if len(named)>1:state="conflicting"
        elif named!=values:state="placeholder"
        elif items and not values:state="empty"
        elif any(not i["value"].strip() for i in items):state="partial"
        elif len(items)>1:state="repeated"
        else:continue
        warnings.append(dict(side=side,source_url=source["url"],table=source["table"],row=source["row"],
                             status=state,columns=[dict(column=i["column"],header=i["header"],value=i["value"]) for i in items],
                             body_sha256=source["body_sha256"],passage_sha256=source["passage_sha256"],header_sha256=source["header_sha256"]))
    return warnings


def compare(first,second,selection,conditions):
    if type(conditions) is not dict or set(conditions)!={"quantity","period","unit"} or any(
        type(v) is not str or len(v)>80 or any(ord(c)<32 for c in v) for v in conditions.values()):
        raise ValueError()
    if type(selection) is not list or len(selection)!=2:raise ValueError()
    left,right=(value(result,pick) for result,pick in zip((first,second),selection))
    metadata,differences,shared=context_state(left,right,conditions)
    literal=("literal_equal" if left["value"]==right["value"] else "literal_different") if left is not None and right is not None else "insufficient"
    complete=left is not None and right is not None and all(v.strip() for v in conditions.values()) and not differences
    # 共同条件来自用户声明，不从数据格式/相似字段推断。
    status="insufficient"
    # 元数据列的字面值可保留供核对，但不能替代观测值。
    metadata_columns=[side for side,row in zip("AB",(left,right))
                      if row and row.get("header","").casefold() in CONTEXT]
    if complete and not metadata_columns:
        status=literal
    direct=direct_upstream(left,right)
    # 整页不同也可能复用一行数据。仅标明重合，不据此认定转载方向。
    overlap=[]
    if not shared and upstream_documents(left) & upstream_documents(right):
        overlap.append("same_upstream_document")
    if urlsplit(first["url"]).hostname==urlsplit(second["url"]).hostname:
        overlap.append("same_host")
    if first["receipt"]["digest"]==second["receipt"]["digest"]:
        overlap.append("same_body")
    if (left and right and "table" in left and "table" in right
            and left["header_sha256"]==right["header_sha256"]
            and left["passage_sha256"]==right["passage_sha256"]):
        overlap.append("same_table_row")
    # 单列数值巧合不算整行重合。截断行在 value 中已拒绝。
    if (left and right and "line" in left and "line" in right
            and left["passage_sha256"]==right["passage_sha256"]
            and left["filled_fields"]>1 and right["filled_fields"]>1
            and left["line_format"]==right["line_format"]):
        overlap.append("same_physical_line")
    same=bool(shared or direct or overlap)
    return dict(state="compared",comparison=status,literal_relation=literal,context_status=metadata,
                metadata_columns=metadata_columns,context_differences=differences,context_missing=one_sided_context_missing(left,right),
                shared_upstream_observed=shared,direct_upstream_observed=direct,
                upstream_warnings=upstream_warnings(left,right),
                observations=[left,right],overlap=overlap,conditions=conditions,
                relation="possible_shared_source" if same else "unknown",
                sources=[],publisher_independence_verified=False,claim_proven=False)
