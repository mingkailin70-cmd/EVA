"""Bounded PPTX text reader: one explicitly authorized slide, no rendering or Office."""
import hashlib
import io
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
    return (isinstance(g,dict) and set(g)=={"name","slide","sha256"}
            and isinstance(g["name"],str) and 1<=len(g["name"])<=120
            and g["name"].lower().endswith(".pptx") and not any(c in g["name"] for c in "\\/:\0")
            and not any(ord(c)<32 for c in g["name"]) and type(g["slide"]) is int
            and 1<=g["slide"]<=MAX_SLIDES and isinstance(g["sha256"],str)
            and re.fullmatch(r"[a-f0-9]{64}",g["sha256"]) is not None)

def read(raw,g):
    if not grant_ok(g):fail("pptx_explicit_scope")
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
    for shape in tree.findall(P+"sp"):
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
    if not segments:fail("pptx_no_selected_text")
    return segments
