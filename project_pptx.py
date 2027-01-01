"""Bounded PPTX text reader: one explicitly authorized slide, no rendering or Office."""
import hashlib
import io
import os
import re
import zipfile
import zlib
from pathlib import PurePosixPath
from project_documents import ParseRefused, xml, XML_LIMIT, MAX_DOC_CHARS, MAX_ZIP_ENTRIES, MAX_ZIP_TOTAL

P="{http://schemas.openxmlformats.org/presentationml/2006/main}"
A="{http://schemas.openxmlformats.org/drawingml/2006/main}"
R="{http://schemas.openxmlformats.org/officeDocument/2006/relationships}"
REL="{http://schemas.openxmlformats.org/package/2006/relationships}"
CT="{http://schemas.openxmlformats.org/package/2006/content-types}"
MAIN="application/vnd.openxmlformats-officedocument.presentationml.presentation.main+xml"
SLIDE="application/vnd.openxmlformats-officedocument.presentationml.slide+xml"
PPTX_LIMIT=1024*1024
MAX_SLIDES=32
MAX_PARAGRAPHS=128
SLIDE_PART=re.compile(r"ppt/slides/slide[1-9][0-9]{0,2}\.xml")

def fail(reason="pptx_unsafe_package"):
    raise ParseRefused(reason)

def grant_ok(g):
    return (isinstance(g,dict) and (set(g)=={"name","slide","sha256"} or (set(g)=={"name","slide","sha256","tables"} and g["tables"] is True))
            and isinstance(g["name"],str) and 1<=len(g["name"])<=120
            and g["name"].lower().endswith(".pptx") and not any(c in g["name"] for c in "\\/:\0")
            and not any(ord(c)<32 for c in g["name"]) and type(g["slide"]) is int
            and 1<=g["slide"]<=MAX_SLIDES and isinstance(g["sha256"],str)
            and re.fullmatch(r"[a-f0-9]{64}",g["sha256"]) is not None)

def plain_table(frame,table,pres,*,selection=None):
    # 只承认显式非隐藏、页内正向矩形直系图形框；坐标为XML行列，非渲染结果。
    def tags(node,ns,names):return all(x.tag in {ns+n for n in names} for x in node)
    identity=frame.find(P+"nvGraphicFramePr/"+P+"cNvPr")
    size=pres.find(P+"sldSz");transform=frame.find(P+"xfrm")
    if identity is None or identity.get("hidden","0") not in ("0","false") or size is None or transform is None or transform.attrib:return []
    if [x.tag for x in frame]!=[P+"nvGraphicFramePr",P+"xfrm",A+"graphic"]:return []
    off=transform.find(A+"off");ext=transform.find(A+"ext")
    if off is None or ext is None or [x.tag for x in transform]!=[A+"off",A+"ext"]:return []
    attrs=[off.get("x",""),off.get("y",""),ext.get("cx",""),ext.get("cy",""),size.get("cx",""),size.get("cy","")]
    if not all(re.fullmatch(r"[0-9]{1,9}",v) for v in attrs):return []
    x,y,w,h,sw,sh=map(int,attrs)
    if min(w,h,sw,sh)<=0 or x+w>sw or y+h>sh:return []
    if not tags(table,A,("tblPr","tblGrid","tr")) or any(not tags(pr,A,("tableStyleId",)) for pr in table.findall(A+"tblPr")):return []
    grids=table.findall(A+"tblGrid");rows=table.findall(A+"tr")
    if len(grids)!=1 or not rows or not tags(grids[0],A,("gridCol",)) or any(set(x.attrib)!={"w"} or len(x) for x in grids[0]):return []
    widths=[c.get("w","") for c in grids[0]]
    if not widths or any(not re.fullmatch(r"[1-9][0-9]{0,8}",v) for v in widths):return []
    nonuniform=len(set(widths))!=1
    # 不等宽只允许列宽和、行高和与显式图框准确匹配，仍仅定位 XML 物理行列。
    if nonuniform and (frame.attrib or set(off.attrib)!={"x","y"} or len(off)
                       or set(ext.attrib)!={"cx","cy"} or len(ext) or sum(map(int,widths))!=w):return []
    if len(rows)*len(widths)>MAX_PARAGRAPHS:return []
    result=[];height=0
    for i,row in enumerate(rows,1):
        if set(row.attrib)!={"h"} or not re.fullmatch(r"[1-9][0-9]{0,8}",row.get("h","")) or not tags(row,A,("tc",)) or len(row)!=len(widths):return []
        height+=int(row.get("h"))
        for j,cell in enumerate(row,1):
            if cell.attrib or not tags(cell,A,("txBody","tcPr")) or len(cell.findall(A+"tcPr"))>1:return []
            if any(not tags(pr,A,("lnL","lnR","lnT","lnB","noFill","solidFill")) for pr in cell.findall(A+"tcPr")):return []
            bodies=cell.findall(A+"txBody")
            if len(bodies)!=1 or not tags(bodies[0],A,("bodyPr","lstStyle","p")):return []
            if any(len(el) for el in bodies[0] if el.tag in (A+"bodyPr",A+"lstStyle")):return []
            paras=bodies[0].findall(A+"p")
            if len(paras)!=1 or not tags(paras[0],A,("pPr","r","endParaRPr")):return []
            para=paras[0];runs=para.findall(A+"r")
            if len(runs)>1 or any(len(el) for el in para if el.tag in (A+"pPr",A+"endParaRPr")):return []
            if not runs:continue
            run=runs[0];values=run.findall(A+"t")
            if len(values)!=1 or len(values[0]) or not tags(run,A,("rPr","t")) or any(len(el) for el in run.findall(A+"rPr")):return []
            text=values[0].text or ""
            if any(ord(c)<32 and c not in "\t\n\r" for c in text):return []
            if text.strip():result.append((i,j,text))
    if nonuniform and height!=h:return []
    if selection is not None:
        # 仅使用经同一张普通表结构验证的明确XML行列，拒绝越界。
        key_col,val_col,first,last=selection
        if last>len(rows) or max(key_col,val_col)>len(widths):return []
        result=[(r,c,t) for r,c,t in result if first<=r<=last and c in (key_col,val_col)]
    return result


def read(raw,g,*,table_selection=None):
    if not grant_ok(g):fail("pptx_explicit_scope")
    if table_selection is not None:
        if (not g.get("tables") or type(table_selection) is not tuple
                or len(table_selection)!=5 or any(type(v) is not int for v in table_selection)):
            fail("pptx_table_scope")
        table_no,key_col,val_col,first,last=table_selection
        if (not 1<=table_no<=128 or not 1<=key_col<=32 or not 1<=val_col<=32
                or key_col==val_col or not 1<=first<=last<=128 or last-first>=32):
            fail("pptx_table_scope")
    if g.get("tables") and os.environ.get("EVA_PPTX_TABLE_KB")!="1":fail("pptx_table_mode_disabled")
    if not 0<len(raw)<=PPTX_LIMIT or hashlib.sha256(raw).hexdigest()!=g["sha256"]:
        fail("pptx_changed_reapprove")
    try:
        with zipfile.ZipFile(io.BytesIO(raw)) as z:
            entries=z.infolist(); names=set(); total=0
            if not 0<len(entries)<=MAX_ZIP_ENTRIES:fail("pptx_entry_bound")
            for item in entries:
                n=item.filename;p=PurePosixPath(n);low=n.casefold()
                if (not n or item.orig_filename!=n or p.is_absolute() or ".." in p.parts
                        or str(p)!=n or "\\" in n or ":" in n or any(ord(c)<32 for c in n)
                        or low in names or item.flag_bits&1 or (item.external_attr>>16)&0o170000==0o120000):
                    fail()
                # 只接受常规 Office 包的存储与 Deflate 格式。
                if item.compress_type not in (zipfile.ZIP_STORED,zipfile.ZIP_DEFLATED):
                    fail("pptx_compression")
                names.add(low);total+=item.file_size
                if (total>MAX_ZIP_TOTAL or item.file_size>MAX_ZIP_TOTAL
                        or item.file_size>max(item.compress_size,1)*100):fail("pptx_decompression_bound")
                if any(part in low for part in ("vbaproject","/embeddings/","/activex/","/externallinks/")) or low.endswith((".bin",".exe",".dll",".js",".vbs")):
                    fail("pptx_active_package")
            def part(n):
                info=z.getinfo(n)
                if info.file_size>XML_LIMIT:fail("xml_bound")
                with z.open(info) as f:b=f.read(XML_LIMIT+1)
                if len(b)!=info.file_size:fail("xml_incomplete")
                return xml(b)
            types=part("[Content_Types].xml")
            if types.tag!=CT+"Types":fail()
            overrides={}
            for el in types:
                content=el.get("ContentType","").lower()
                if any(x in content for x in ("macroenabled","vba","activex","oleobject")):fail("pptx_active_package")
                if el.tag==CT+"Override":
                    key=el.get("PartName","")
                    if key in overrides:fail()
                    overrides[key]=content
                elif el.tag!=CT+"Default":fail()
            if overrides.get("/ppt/presentation.xml")!=MAIN:fail("pptx_content_type")
            # 只核对关系元数据，不跟随链接或读取备注和媒体。
            book={}
            for item in entries:
                n=item.filename
                if not n.casefold().endswith(".rels"):continue
                rels=part(n)
                if rels.tag!=REL+"Relationships":fail()
                seen=set()
                for rel in rels:
                    rid=rel.get("Id");target=rel.get("Target","")
                    if (rel.tag!=REL+"Relationship" or not rid or rid in seen
                            or rel.get("TargetMode","Internal")!="Internal" or not target
                            or any(c in target for c in "\\:?#%") or any(ord(c)<32 for c in target)):
                        fail("pptx_external_or_unknown_relationship")
                    seen.add(rid)
                    if n=="ppt/_rels/presentation.xml.rels" and rel.get("Type")==R[1:-1]+"/slide":
                        target=target.lstrip("/") if target.startswith("/") else "ppt/"+target
                        if not SLIDE_PART.fullmatch(target) or target in book.values():fail()
                        book[rid]=target
            pres=part("ppt/presentation.xml")
            if pres.tag!=P+"presentation":fail()
            slide_list=pres.find(P+"sldIdLst")
            if slide_list is None or not 1<=len(slide_list)<=MAX_SLIDES or g["slide"]>len(slide_list):
                fail("pptx_slide_bound")
            ids=[e.get(R+"id") for e in slide_list if e.tag==P+"sldId"]
            if len(ids)!=len(slide_list) or len(set(ids))!=len(ids) or set(ids)!=set(book):fail()
            selected=book[ids[g["slide"]-1]]
            if overrides.get("/"+selected)!=SLIDE:fail("pptx_content_type")
            root=part(selected)
    except (zipfile.BadZipFile,zlib.error,EOFError,KeyError,RuntimeError,NotImplementedError,ValueError,OSError) as exc:
        if isinstance(exc,ParseRefused):raise
        fail("invalid_pptx")
    if root.tag!=P+"sld" or root.get("show","1") not in ("1","true"):
        fail("pptx_hidden_slide")
    tree=root.find(P+"cSld/"+P+"spTree")
    if tree is None:fail()
    segments=[];count=0;number=0
    for shape in tree.findall(P+"sp") if table_selection is None else ():
        identity=shape.find(P+"nvSpPr/"+P+"cNvPr")
        if identity is None or identity.get("hidden","0") not in ("0","false"):continue
        body=shape.find(P+"txBody")
        if body is None:continue
        # Plain text runs in ordinary top-level text shapes only. Skip fields,
        # groups, tables, comments, hidden shapes, masters and embedded objects.
        for paragraph in body.findall(A+"p"):
            number+=1
            if number>MAX_PARAGRAPHS:fail("pptx_paragraph_bound")
            text="".join((r.findtext(A+"t") or "") if r.tag==A+"r" else "\n" if r.tag==A+"br" else ""
                         for r in paragraph)
            if any(ord(c)<32 and c not in "\t\n\r" for c in text):fail()
            count+=len(text)
            if count>MAX_DOC_CHARS:fail("pptx_text_bound")
            if text.strip():segments.append((f"pptx_slide_{g['slide']}_paragraph",number,text))
    if g.get("tables"):
        # 保留旧段落编号，显式表格模式才读取页内直系图形框表格。
        table_no=0
        for frame in tree.findall(P+"graphicFrame"):
            data=frame.find(A+"graphic/"+A+"graphicData")
            if data is None or data.get("uri")!="http://schemas.openxmlformats.org/drawingml/2006/table":continue
            table_no+=1
            if table_selection is not None and table_no!=table_selection[0]:continue
            tables=data.findall(A+"tbl")
            if len(tables)!=1 or len(data)!=1:continue
            for row,col,text in plain_table(frame,tables[0],pres,
                    selection=table_selection[1:] if table_selection is not None else None):
                number+=1;count+=len(text)
                if number>MAX_PARAGRAPHS:fail("pptx_paragraph_bound")
                if count>MAX_DOC_CHARS:fail("pptx_text_bound")
                segments.append((f"pptx_slide_{g['slide']}_table_{table_no}_{row}_{col}_paragraph",number,text))
    if not segments:fail("pptx_table_scope" if table_selection is not None else "pptx_no_selected_text")
    return segments
