"""Deterministic literal XLSX renderer for the existing keyed comparison report."""
from hashlib import sha256
import io
import json
import zipfile
from xml.sax.saxutils import escape

import project_xlsx as x
from kb_excerpt_docx import XML_DECL, _text

MAX_BYTES=262144
MAX_PREVIEW_BYTES=32768
RESULT_HEADER=["Key","State","Left rows","Right rows","Left literal","Right literal","Delta literal"]
SOURCE_HEADER=["Side","File","File ID","SHA256","Locator","Key column","Value column","First row","Last row"]
RESULT_ROWS=x.MAX_CELLS//len(RESULT_HEADER)-1


def sheets(result,source_names):
    # 原有数值比较结论原样导出；长小数保留文本，不交给Excel15位数值精度舍入。
    source_rows=[]
    for side,name,sel in zip(("Left","Right"),source_names,(result["leftSelection"],result["rightSelection"])):
        selector=sel[2]
        location=(f"PowerPoint slide: {selector[0]} | XML table: {selector[1]}" if type(selector) is tuple
                  else "Word table: "+str(selector) if type(selector) is int
                  else "CSV" if selector is None else "Sheet: "+selector)
        source_rows.append([side,name,sel[0],sel[1],location,*map(str,sel[3:])])
    metadata=[
        ["Metric","Declared unit","Unit verified","Alignment","Delta rule"],
        [result["metric"],result["unit"],"No",result["alignment"],"right minus left"],
        SOURCE_HEADER,*source_rows,
    ]
    if result["alignment"]=="explicit_key_sum":
        metadata.extend([["Rule","SUM of all selected literal numeric rows sharing exactly the same text key"],
                         ["Limit","No partial group totals; missing key or value unresolved; not a full ledger balance"]])
    rows=[]
    for pair in result["pairs"]:
        rows.append([pair.get("key",""),pair["state"],
                     ",".join(map(str,pair["leftRows"])),",".join(map(str,pair["rightRows"])),
                     pair.get("left",""),pair.get("right",""),pair.get("delta","")])
    return [{"name":"Sources","rows":metadata}]+[
        {"name":f"Results{index//RESULT_ROWS+1}","rows":[RESULT_HEADER,*rows[index:index+RESULT_ROWS]]}
        for index in range(0,max(1,len(rows)),RESULT_ROWS)]


def digest(book):
    if type(book) is not list or not 2<=len(book)<=x.MAX_SHEETS:
        raise ValueError("comparison_workbook_bound")
    for index,sheet in enumerate(book):
        name="Sources" if index==0 else f"Results{index}"
        if (type(sheet) is not dict or set(sheet)!={"name","rows"} or sheet["name"]!=name
                or type(sheet["rows"]) is not list or not 1<=len(sheet["rows"])<=x.MAX_ROWS):
            raise ValueError("comparison_workbook_structure")
        count=0
        for row in sheet["rows"]:
            if type(row) is not list or not 1<=len(row)<=x.MAX_COLUMNS:
                raise ValueError("comparison_workbook_structure")
            for value in row:
                if type(value) is not str or "\r" in value:raise ValueError("comparison_workbook_text")
                if value:
                    _text(value,x.CHUNK,True)
                    count+=1
        if not 1<=count<=x.MAX_CELLS:raise ValueError("comparison_workbook_bound")
    raw=json.dumps({"schema":"eva_comparison_xlsx_v1","sheets":book},
                   ensure_ascii=False,separators=(",",":")).encode("utf-8")
    if len(raw)>MAX_PREVIEW_BYTES:raise ValueError("comparison_workbook_bound")
    return sha256(raw).hexdigest()


def render(book,expected):
    if digest(book)!=expected:raise ValueError("comparison_workbook_digest")
    ns=x.S[1:-1];rel_ns=x.R[1:-1]
    types='<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
    types+=f'<Override PartName="/xl/workbook.xml" ContentType="{x.TYPES["xl/workbook.xml"]}"/>'
    root_rel=f'<Relationship Id="rId1" Type="{x.OFFICE_R}officeDocument" Target="xl/workbook.xml"/>'
    sheets_xml=[];book_rel=[];entries={}
    for i,sheet in enumerate(book,1):
        name=sheet["name"]
        sheets_xml.append(f'<sheet name="{name}" sheetId="{i}" r:id="rId{i}"/>')
        part=f"xl/worksheets/sheet{i}.xml"
        types+=f'<Override PartName="/{part}" ContentType="{x.SHEET_TYPE}"/>'
        book_rel.append(f'<Relationship Id="rId{i}" Type="{x.OFFICE_R}worksheet" Target="worksheets/sheet{i}.xml"/>')
        rows=[]
        for r,row in enumerate(sheet["rows"],1):
            cells=[]
            for col,value in enumerate(row,1):
                if not value:continue
                letters=(chr(64+col) if col<=26 else "A"+chr(64+col-26))
                # inlineStr明确是字面文本，包括=、+、-、@开头的来源键，绝不生成公式。
                cells.append(f'<c r="{letters}{r}" t="inlineStr"><is><t xml:space="preserve">{escape(value)}</t></is></c>')
            rows.append(f'<row r="{r}">'+''.join(cells)+'</row>')
        auto=f'<autoFilter ref="A1:G{len(sheet["rows"])}"/>' if i>1 else ""
        entries[part]=XML_DECL+f'<worksheet xmlns="{ns}"><sheetData>'+''.join(rows)+'</sheetData>'+auto+'</worksheet>'
    entries.update({
        "[Content_Types].xml":XML_DECL+f'<Types xmlns="{x.CT[1:-1]}">{types}</Types>',
        "_rels/.rels":XML_DECL+f'<Relationships xmlns="{x.REL[1:-1]}">{root_rel}</Relationships>',
        "xl/workbook.xml":XML_DECL+f'<workbook xmlns="{ns}" xmlns:r="{rel_ns}"><sheets>'+''.join(sheets_xml)+'</sheets></workbook>',
        "xl/_rels/workbook.xml.rels":XML_DECL+f'<Relationships xmlns="{x.REL[1:-1]}">'+''.join(book_rel)+'</Relationships>',
    })
    stream=io.BytesIO()
    with zipfile.ZipFile(stream,"w",compression=zipfile.ZIP_STORED) as z:
        for name,data in entries.items():
            z.writestr(zipfile.ZipInfo(name),data.encode("utf-8"))
    raw=stream.getvalue()
    if len(raw)>MAX_BYTES:raise ValueError("comparison_workbook_bound")
    with zipfile.ZipFile(io.BytesIO(raw)) as z:
        if z.testzip() or set(z.namelist())!=set(entries):
            raise ValueError("comparison_workbook_readback")
    # 每个可见工作表均用既有严格静态读取器核对位置、类型和字面值。
    for sheet in book:
        got=x.read(raw,{"name":"comparison.xlsx","sheet":sheet["name"]})
        expected_cells={(r,c):value for r,row in enumerate(sheet["rows"],1)
                        for c,value in enumerate(row,1) if value}
        actual={(cell["row"],cell["column"]):cell["quote"] for cell in got["cells"] if cell["valueType"]=="text"}
        if (actual!=expected_cells or got["omittedFormulas"] or got["omittedErrors"]
                or len(actual)!=len(got["cells"])):
            raise ValueError("comparison_workbook_readback")
    return raw
