"""Bounded static XLSX reader. A consented visible sheet, literal cells only."""
import io,re,zipfile
from pathlib import PurePosixPath
from project_documents import (ParseRefused,xml,XML_LIMIT,MAX_DOC_CHARS,CHUNK,
                               MAX_ZIP_ENTRIES,MAX_ZIP_TOTAL)

XLSX_LIMIT=1024*1024
MAX_SHEETS=8
MAX_ROWS=128
MAX_COLUMNS=32
MAX_CELLS=192
MAX_SHARED=1024
S="{http://schemas.openxmlformats.org/spreadsheetml/2006/main}"
R="{http://schemas.openxmlformats.org/officeDocument/2006/relationships}"
REL="{http://schemas.openxmlformats.org/package/2006/relationships}"
CT="{http://schemas.openxmlformats.org/package/2006/content-types}"
MC="{http://schemas.openxmlformats.org/markup-compatibility/2006}"
X15AC="{http://schemas.microsoft.com/office/spreadsheetml/2010/11/ac}"
XR="{http://schemas.microsoft.com/office/spreadsheetml/2014/revision}"
XR6="{http://schemas.microsoft.com/office/spreadsheetml/2016/revision6}"
XR10="{http://schemas.microsoft.com/office/spreadsheetml/2016/revision10}"
X15="{http://schemas.microsoft.com/office/spreadsheetml/2010/11/main}"
XCF="{http://schemas.microsoft.com/office/spreadsheetml/2018/calcfeatures}"
XWCV="{http://schemas.microsoft.com/office/spreadsheetml/2024/workbookCompatibilityVersion}"
GUID=re.compile(r"\{[0-9A-Fa-f]{8}-[0-9A-Fa-f]{4}-[0-9A-Fa-f]{4}-[0-9A-Fa-f]{4}-[0-9A-Fa-f]{12}\}")
CALC_FEATURES={"microsoft.com:RD","microsoft.com:Single","microsoft.com:FV","microsoft.com:CNMTM","microsoft.com:LET_WF","microsoft.com:LAMBDA_WF","microsoft.com:ARRAYTEXT_WF"}
OFFICE_R=R[1:-1]+"/"
PACKAGE_R=REL[1:-1]+"/"
WORKSHEET=re.compile(r"xl/worksheets/sheet[1-9][0-9]{0,2}\.xml")
CELL=re.compile(r"([A-Z]{1,3})([1-9][0-9]{0,5})")
NUMBER=re.compile(r"[+-]?(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+)(?:[Ee][+-]?[0-9]+)?")
TYPES={
 "xl/workbook.xml":"application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml",
 "xl/styles.xml":"application/vnd.openxmlformats-officedocument.spreadsheetml.styles+xml",
 "xl/theme/theme1.xml":"application/vnd.openxmlformats-officedocument.theme+xml",
 "xl/sharedStrings.xml":"application/vnd.openxmlformats-officedocument.spreadsheetml.sharedStrings+xml",
 "xl/calcChain.xml":"application/vnd.openxmlformats-officedocument.spreadsheetml.calcChain+xml",
 "docProps/core.xml":"application/vnd.openxmlformats-package.core-properties+xml",
 "docProps/app.xml":"application/vnd.openxmlformats-officedocument.extended-properties+xml",
}
FIXED={"[Content_Types].xml","_rels/.rels","xl/_rels/workbook.xml.rels",*TYPES}
SHEET_TYPE="application/vnd.openxmlformats-officedocument.spreadsheetml.worksheet+xml"
ROOT_RELS={"xl/workbook.xml":OFFICE_R+"officeDocument",
           "docProps/core.xml":PACKAGE_R+"metadata/core-properties",
           "docProps/app.xml":OFFICE_R+"extended-properties"}
BOOK_RELS={"xl/styles.xml":OFFICE_R+"styles","xl/theme/theme1.xml":OFFICE_R+"theme",
           "xl/sharedStrings.xml":OFFICE_R+"sharedStrings","xl/calcChain.xml":OFFICE_R+"calcChain"}

def fail(reason="xlsx_unsafe_package"):raise ParseRefused(reason)

def grant_ok(grant):
    if not isinstance(grant,dict) or set(grant)!={"name","sheet"}:return False
    name,sheet=grant["name"],grant["sheet"]
    return (isinstance(name,str) and 1<=len(name)<=120 and name.lower().endswith(".xlsx")
            and not any(c in name for c in "\\/:\0") and not any(ord(c)<32 for c in name)
            and isinstance(sheet,str) and 1<=len(sheet)<=31 and not any(c in sheet for c in "[]:*?/\\")
            and not any(ord(c)<32 for c in sheet))

def types_ok(root,names):
    if root.tag!=CT+"Types":fail()
    overrides={};defaults={}
    for item in root:
        if item.tag==CT+"Default":
            ext=item.get("Extension");mime=item.get("ContentType")
            if ext in defaults or (ext,mime) not in {("rels","application/vnd.openxmlformats-package.relationships+xml"),("xml","application/xml")}:fail()
            defaults[ext]=mime
        elif item.tag==CT+"Override":
            part=item.get("PartName","")
            if not part.startswith("/") or part[1:] not in names or part[1:] in overrides:fail()
            name=part[1:];expected=SHEET_TYPE if WORKSHEET.fullmatch(name) else TYPES.get(name)
            if not expected or item.get("ContentType")!=expected:fail("xlsx_content_type")
            overrides[name]=expected
        else:fail()
    needed=names-{"[Content_Types].xml","_rels/.rels","xl/_rels/workbook.xml.rels"}
    if set(overrides)!=needed or "rels" not in defaults:fail("xlsx_content_type")

def relations(root,base,names,allowed,sheets=False):
    if root.tag!=REL+"Relationships":fail()
    result={};targets=set()
    for item in root:
        target=item.get("Target","");rid=item.get("Id")
        if (item.tag!=REL+"Relationship" or item.get("TargetMode","Internal")!="Internal"
                or not rid or len(rid)>80 or rid in result or not target or any(c in target for c in "\\:?#%")
                or any(ord(c)<32 for c in target)):fail("xlsx_external_or_unknown_relationship")
        part=target[1:] if target.startswith("/") else base+target
        path=PurePosixPath(part)
        if path.is_absolute() or ".." in path.parts or str(path)!=part or part not in names or part in targets:fail("xlsx_external_or_unknown_relationship")
        expected=OFFICE_R+"worksheet" if sheets and WORKSHEET.fullmatch(part) else allowed.get(part)
        if not expected or item.get("Type")!=expected:fail("xlsx_external_or_unknown_relationship")
        targets.add(part);result[rid]=part
    return result

def clean_leaf(node,attrs):
    return not len(node) and not (node.text or "").strip() and set(node.attrib)<=set(attrs)

def excel_metadata(root):
    """Accept only the exact inert modern Excel metadata observed in a local workbook.
    Paths, revision identifiers and compatibility markers are never followed or returned."""
    for box in root.findall(MC+"AlternateContent"):
        if box.attrib or (box.text or "").strip() or len(box)!=1:fail("xlsx_active_or_unknown_workbook")
        choice=box[0]
        if choice.tag!=MC+"Choice" or choice.attrib!={"Requires":"x15"} or (choice.text or "").strip() or len(choice)!=1:fail("xlsx_active_or_unknown_workbook")
        node=choice[0];path=node.get("url","")
        if (node.tag!=X15AC+"absPath" or not clean_leaf(node,{"url"}) or set(node.attrib)!={"url"}
            or not 3<=len(path)<=1024 or not re.fullmatch(r"[A-Za-z]",path[0]) or path[1]!=":" or path[2] not in ("\\","/")
            or any(ord(ch)<32 for ch in path) or "://" in path):fail("xlsx_active_or_unknown_workbook")
    if len(root.findall(MC+"AlternateContent"))>1:fail("xlsx_active_or_unknown_workbook")
    for node in root.findall(XR+"revisionPtr"):
        attrs={"revIDLastSave","documentId",XR6+"coauthVersionLast",XR6+"coauthVersionMax",XR10+"uidLastSave"}
        if not clean_leaf(node,attrs):fail("xlsx_active_or_unknown_workbook")
        doc=node.get("documentId","");prefix,_,guid=doc.partition("_")
        # Exact inert revision ID variant emitted by installed Excel when creating a new xlsx.
        if guid.startswith("ncr:1_"):guid=guid.removeprefix("ncr:1_")
        if not re.fullmatch(r"[0-9]{1,8}",prefix) or not GUID.fullmatch(guid):fail("xlsx_active_or_unknown_workbook")
        for name in ("revIDLastSave",XR6+"coauthVersionLast",XR6+"coauthVersionMax"):
            if name in node.attrib and not re.fullmatch(r"[0-9]{1,12}",node.get(name,"")):fail("xlsx_active_or_unknown_workbook")
        if XR10+"uidLastSave" in node.attrib and not GUID.fullmatch(node.get(XR10+"uidLastSave","")):fail("xlsx_active_or_unknown_workbook")
    if len(root.findall(XR+"revisionPtr"))>1:fail("xlsx_active_or_unknown_workbook")
    boxes=root.findall(S+"extLst")
    if len(boxes)>1:fail("xlsx_active_or_unknown_workbook")
    for box in boxes:
        if box.attrib or (box.text or "").strip() or len(box)>3:fail("xlsx_active_or_unknown_workbook")
        seen=set()
        for ext in box:
            uri=ext.get("uri")
            if ext.tag!=S+"ext" or set(ext.attrib)!={"uri"} or uri in seen or len(ext)!=1 or (ext.text or "").strip():fail("xlsx_active_or_unknown_workbook")
            seen.add(uri);v=ext[0]
            if uri=="{140A7094-0E35-4892-8432-C4D2E57EDEB5}":
                if v.tag!=X15+"workbookPr" or not clean_leaf(v,{"chartTrackingRefBase"}) or v.get("chartTrackingRefBase") not in ("0","1","true","false"):fail("xlsx_active_or_unknown_workbook")
            elif uri=="{B58B0392-4F1F-4190-BB64-5DF3571DCE5F}":
                features=set()
                if v.tag!=XCF+"calcFeatures" or v.attrib or (v.text or "").strip() or len(v)>len(CALC_FEATURES):fail("xlsx_active_or_unknown_workbook")
                for f in v:
                    feature=f.get("name")
                    if f.tag!=XCF+"feature" or not clean_leaf(f,{"name"}) or feature not in CALC_FEATURES or feature in features:fail("xlsx_active_or_unknown_workbook")
                    features.add(feature)
            elif uri=="{D14903EA-33C4-47F7-8F05-3474C54BE107}":
                if v.tag!=XWCV+"version" or not clean_leaf(v,{"setVersion"}) or v.get("setVersion")!="2":fail("xlsx_active_or_unknown_workbook")
            else:fail("xlsx_active_or_unknown_workbook")

def check_calc_chain(root):
    # This chain is just a bounded list of formula cell positions; never execute,
    # look up, or return any formula or cached value from it.
    if root.tag!=S+"calcChain" or root.attrib or (root.text or "").strip() or len(root)>MAX_CELLS:fail("xlsx_calc_chain_refused")
    for entry in root:
        if entry.tag!=S+"c" or not clean_leaf(entry,{"r","i","l","s","t","a"}):fail("xlsx_calc_chain_refused")
        cell_position(entry.get("r"))
        if "i" in entry.attrib and not re.fullmatch(r"[1-9][0-9]{0,7}",entry.get("i","")):fail("xlsx_calc_chain_refused")
        if any(entry.get(a) not in ("0","1","true","false") for a in ("l","s","t","a") if a in entry.attrib):fail("xlsx_calc_chain_refused")

def workbook_sheet(root,rel,selected):
    if root.tag!=S+"workbook":fail()
    common={S+x for x in ("fileVersion","workbookPr","bookViews","sheets","definedNames","calcPr","workbookProtection","fileSharing","extLst")}|{MC+"AlternateContent",XR+"revisionPtr"}
    if any(x.tag not in common for x in root):fail("xlsx_active_or_unknown_workbook")
    excel_metadata(root)
    # Do not accept embedded named expressions, external references or extensions.
    if any(len(x) for x in root.findall(S+"definedNames")):fail("xlsx_defined_names_refused")
    sheets=root.findall(S+"sheets")
    if len(sheets)!=1 or not 1<=len(sheets[0])<=MAX_SHEETS:fail("xlsx_sheet_bound")
    names=set();targets=set();chosen=None
    for item in sheets[0]:
        name=item.get("name");target=rel.get(item.get(R+"id"));state=item.get("state","visible")
        if item.tag!=S+"sheet" or not isinstance(name,str) or not grant_ok({"name":"x.xlsx","sheet":name}) or name.casefold() in names or not target or not WORKSHEET.fullmatch(target) or target in targets or state not in ("visible","hidden","veryHidden"):fail("xlsx_sheet_reference")
        names.add(name.casefold());targets.add(target)
        if name==selected:
            if state!="visible":fail("xlsx_hidden_sheet_refused")
            chosen=target
    if targets!={v for v in rel.values() if WORKSHEET.fullmatch(v)} or chosen is None:fail("xlsx_sheet_missing")
    return chosen

def text_item(node):
    # Only the selected cell's actual text; no phonetics/metadata or formatting interpretation.
    pieces=[]
    for item in node:
        if item.tag==S+"t" and len(item)==0:pieces.append(item.text or "")
        elif item.tag==S+"r":
            text=item.findall(S+"t")
            if len(text)!=1 or len(text[0]) or any(x.tag not in (S+"rPr",S+"t") for x in item):fail("xlsx_string_structure")
            pieces.append(text[0].text or "")
        else:fail("xlsx_string_structure")
    return "".join(pieces)

def cell_position(value):
    m=CELL.fullmatch(value or "")
    if not m:fail("xlsx_cell_reference")
    col=0
    for ch in m[1]:col=col*26+ord(ch)-64
    row=int(m[2])
    if not 1<=row<=MAX_ROWS or not 1<=col<=MAX_COLUMNS:fail("xlsx_cell_bound")
    return row,col

def literal(cell,shared):
    kind=cell.get("t","n");vs=cell.findall(S+"v");ins=cell.findall(S+"is")
    if len(vs)>1 or len(ins)>1 or any(len(v) for v in vs):fail("xlsx_cell_structure")
    value=vs[0].text if vs else None
    if kind=="inlineStr":
        if vs or len(ins)!=1:fail("xlsx_cell_structure")
        return "text",text_item(ins[0])
    if ins:fail("xlsx_cell_structure")
    if value is None:return None
    if kind=="s":
        if not re.fullmatch(r"[0-9]{1,4}",value):fail("xlsx_shared_reference")
        i=int(value)
        if not 0<=i<len(shared):fail("xlsx_shared_reference")
        return "text",text_item(shared[i])
    if kind=="n":
        if len(value)>80 or not NUMBER.fullmatch(value):fail("xlsx_numeric_literal")
        return "number_raw",value
    if kind=="b":
        if value not in ("0","1"):fail("xlsx_boolean_literal")
        return "boolean_raw",value
    if kind=="e":
        # Raw error token, not a substantive cell value.
        return None
    # 'str' formula-string caches, date/formatted values and unknown types are not inferred.
    fail("xlsx_cell_type_refused")

def cells(root,shared):
    if root.tag!=S+"worksheet":fail()
    allowed={S+x for x in ("sheetPr","dimension","sheetViews","sheetFormatPr","cols","sheetData","sheetProtection",
                           "autoFilter","mergeCells","pageMargins","pageSetup","printOptions","headerFooter","rowBreaks","colBreaks","phoneticPr")}
    if any(x.tag not in allowed for x in root):fail("xlsx_active_or_unknown_sheet")
    phonetic=root.findall(S+"phoneticPr")
    if len(phonetic)>1:fail("xlsx_active_or_unknown_sheet")
    for node in phonetic:
        if not clean_leaf(node,{"fontId","type"}) or node.get("type")!="noConversion" or not re.fullmatch(r"[0-9]{1,5}",node.get("fontId","")):fail("xlsx_active_or_unknown_sheet")
    if any(x.get("hidden","0") not in ("0","false") for x in root.iter(S+"col")):fail("xlsx_hidden_cell_refused")
    data=root.findall(S+"sheetData")
    if len(data)!=1 or len(data[0])>MAX_ROWS:fail("xlsx_row_bound")
    seen=set();row_seen=set();total=0;formula_count=0;omitted_errors=0;result=[]
    for row in data[0]:
        rownum=row.get("r","")
        if row.tag!=S+"row" or not re.fullmatch(r"[1-9][0-9]{0,5}",rownum) or not 1<=int(rownum)<=MAX_ROWS or rownum in row_seen:fail("xlsx_row_bound")
        if row.get("hidden","0") not in ("0","false"):fail("xlsx_hidden_cell_refused")
        row_seen.add(rownum)
        for cell in row:
            if cell.tag!=S+"c" or any(x.tag not in (S+"f",S+"v",S+"is") for x in cell):fail("xlsx_cell_structure")
            ref=cell.get("r");position=cell_position(ref)
            if position[0]!=int(rownum) or ref in seen:fail("xlsx_cell_reference")
            seen.add(ref)
            if len(seen)>MAX_CELLS:fail("xlsx_cell_bound")
            # Formula text and cached values are never extracted or searched.
            formulas=cell.findall(S+"f")
            if formulas:
                if len(formulas)!=1 or len(formulas[0]):fail("xlsx_cell_structure")
                # 数组/数据表公式的范围成员可能只有缓存值，不是字面常量。
                # 未证实完整范围前保守拒绝，避免把计算结果引用为原值。
                formula_type=formulas[0].get("t","normal")
                if formula_type not in ("normal","shared") or (formula_type=="normal" and "ref" in formulas[0].attrib):
                    fail("xlsx_range_formula_refused")
                # Never evaluate or expose formulas. Obvious external-link/DDE
                # notation or network/process-style formulas are declined as well.
                f=formulas[0].text or ""
                if len(f)>1024 or any(mark in f for mark in ("[","]","|","!","\\","://")) or re.search(r"\b(?:HYPERLINK|WEBSERVICE|RTD|DDE|CALL|EXEC|REGISTER)\s*\(",f,re.I):fail("xlsx_external_formula_refused")
                formula_count+=1;continue
            item=literal(cell,shared)
            if item is None:
                omitted_errors+=int(cell.get("t")=="e");continue
            kind,value=item
            if any(ord(ch)<32 and ch not in "\t\n\r" for ch in value) or len(value)>CHUNK:fail("xlsx_cell_text_bound")
            total+=len(value)
            if total>MAX_DOC_CHARS:fail("xlsx_cell_text_bound")
            if value.strip():result.append(dict(cell=ref,row=position[0],column=position[1],valueType=kind,quote=value))
    if not result:fail("xlsx_no_literal_cells")
    return dict(cells=sorted(result,key=lambda x:(x["row"],x["column"])),omittedFormulas=formula_count,omittedErrors=omitted_errors)

def read(raw,grant):
    if not grant_ok(grant) or not isinstance(raw,bytes) or not 0<len(raw)<=XLSX_LIMIT:fail("xlsx_explicit_scope")
    try:
        with zipfile.ZipFile(io.BytesIO(raw)) as z:
            entries=z.infolist()
            if not 1<=len(entries)<=MAX_ZIP_ENTRIES:fail("xlsx_entry_bound")
            names=set();total=0
            for item in entries:
                n=item.filename;p=PurePosixPath(n)
                if (n in names or item.orig_filename!=n or p.is_absolute() or ".." in p.parts or str(p)!=n
                    or any(c in n for c in "\\:\0") or any(ord(c)<32 for c in n)
                    or item.flag_bits&1 or (item.external_attr>>16)&0o170000==0o120000
                    or not (n in FIXED or WORKSHEET.fullmatch(n))):fail()
                names.add(n);total+=item.file_size
                if total>MAX_ZIP_TOTAL or item.file_size>XML_LIMIT or item.file_size>max(item.compress_size,1)*100:fail("xlsx_decompression_bound")
            required={"[Content_Types].xml","_rels/.rels","xl/workbook.xml","xl/_rels/workbook.xml.rels"}
            if not required<=names:fail()
            def get(name):
                with z.open(name) as f:raw=f.read(XML_LIMIT+1)
                if len(raw)!=z.getinfo(name).file_size:fail()
                return xml(raw)
            types_ok(get("[Content_Types].xml"),names)
            rel_root=relations(get("_rels/.rels"),"",names,ROOT_RELS)
            if "xl/workbook.xml" not in rel_root.values():fail()
            rel=relations(get("xl/_rels/workbook.xml.rels"),"xl/",names,BOOK_RELS,sheets=True)
            if set(rel_root.values())|set(rel.values())!=names-{"[Content_Types].xml","_rels/.rels","xl/_rels/workbook.xml.rels"}:fail()
            path=workbook_sheet(get("xl/workbook.xml"),rel,grant["sheet"])
            if "xl/calcChain.xml" in names:check_calc_chain(get("xl/calcChain.xml"))
            # Only chosen worksheet XML is parsed; shared string table is necessary
            # for its literal cells, but no unreferenced string is extracted/indexed.
            shared=[]
            if "xl/sharedStrings.xml" in names:
                table=get("xl/sharedStrings.xml")
                if table.tag!=S+"sst" or len(table)>MAX_SHARED or any(x.tag!=S+"si" for x in table):fail("xlsx_shared_bound")
                shared=list(table)
            result=cells(get(path),shared)
            return dict(sheet=grant["sheet"],**result)
    except (zipfile.BadZipFile,KeyError,RuntimeError,NotImplementedError,ValueError,OSError) as exc:
        if isinstance(exc,ParseRefused):raise
        raise ParseRefused("xlsx_invalid_package") from None
