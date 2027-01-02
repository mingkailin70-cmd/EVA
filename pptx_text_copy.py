"""静态 PPTX 新副本：只替换一处明确选择的普通文本，不启动 Office。"""
from copy import copy
import hashlib
import io
import os
import posixpath
import re
import zipfile
from pathlib import Path
from xml.parsers import expat
from xml.sax.saxutils import escape
from file_copy_port import FileCopy
from project_pptx import P,A,R,REL,CT,MAIN,SLIDE,read,MAX_SLIDES,fail
from project_documents import xml

RURI=R[1:-1]+"/"
MIME="application/vnd.openxmlformats-officedocument."
PRES=MIME+"presentationml."
PARTS={
    "ppt/presentation.xml":(MAIN,RURI+"officeDocument"),
    "ppt/presProps.xml":(PRES+"presProps+xml",RURI+"presProps"),
    "ppt/viewProps.xml":(PRES+"viewProps+xml",RURI+"viewProps"),
    "ppt/tableStyles.xml":(PRES+"tableStyles+xml",RURI+"tableStyles"),
    "docProps/app.xml":(MIME+"extended-properties+xml",RURI+"extended-properties"),
    "docProps/core.xml":("application/vnd.openxmlformats-package.core-properties+xml","http://schemas.openxmlformats.org/package/2006/relationships/metadata/core-properties"),
}
for directory,kind,mime in (("slides","slide",SLIDE),("slideLayouts","slideLayout",PRES+"slideLayout+xml"),("slideMasters","slideMaster",PRES+"slideMaster+xml"),("theme","theme",MIME+"theme+xml")):
    for i in range(1,MAX_SLIDES+1):PARTS[f"ppt/{directory}/{kind}{i}.xml"]=(mime,RURI+kind)
BLOCK={"hlinkClick","hlinkMouseOver","hlinkHover","timing","transition","oleObj","graphicFrame","pic","grpSp","cxnSp","contentPart","control","controls","videoFile","audioFile","wavAudioFile","quickTimeFile","media","sndAc","custShow","custShowLst","externalData","altChunk","AlternateContent","extLst"}
XML_ROOTS={"ppt/presentation.xml":P+"presentation","ppt/presProps.xml":P+"presentationPr","ppt/viewProps.xml":P+"viewPr","ppt/tableStyles.xml":A+"tblStyleLst",
    "docProps/app.xml":"{http://schemas.openxmlformats.org/officeDocument/2006/extended-properties}Properties",
    "docProps/core.xml":"{http://schemas.openxmlformats.org/package/2006/metadata/core-properties}coreProperties"}
NS={P,A,R,"{http://schemas.openxmlformats.org/officeDocument/2006/extended-properties}",
    "{http://schemas.openxmlformats.org/package/2006/metadata/core-properties}","{http://schemas.openxmlformats.org/officeDocument/2006/docPropsVTypes}",
    "{http://purl.org/dc/elements/1.1/}","{http://purl.org/dc/terms/}","{http://www.w3.org/2001/XMLSchema-instance}","{http://www.w3.org/XML/1998/namespace}"}
TEXT_NS=A[1:-1]+"|"
P_NS=P[1:-1]+"|"

def native_presprops_nodes(node):
    # 仅独占原生PowerPoint本次输出中的三个固定、无执行的默认属性。
    specs={
        "{E76CE94A-603C-4142-B9EB-6D1370010A27}":("{http://schemas.microsoft.com/office/powerpoint/2010/main}discardImageEditData","0"),
        "{D31A062A-798A-4329-ABDD-BBA856620510}":("{http://schemas.microsoft.com/office/powerpoint/2010/main}defaultImageDpi","220"),
        "{FD5EFAAD-0ECE-453E-9831-46B23BE46B34}":("{http://schemas.microsoft.com/office/powerpoint/2012/main}chartTrackingRefBased","0"),
    }
    boxes=node.findall(P+"extLst")
    if not boxes:return set()
    if len(boxes)!=1 or node.attrib or (node.text or "").strip() or [e.tag for e in node] != [P+"extLst"]:
        fail("native_ppt_presprops")
    box=boxes[0]
    if box.attrib or len(box)!=3:fail("native_ppt_presprops")
    for ext in box:
        uri=ext.get("uri")
        if ext.tag!=P+"ext" or ext.attrib!={"uri":uri} or uri not in specs or len(ext)!=1:
            fail("native_ppt_presprops")
        tag,val=specs.pop(uri);leaf=ext[0]
        if leaf.tag!=tag or leaf.attrib!={"val":val} or len(leaf):fail("native_ppt_presprops")
    if specs or any((e.text or "").strip() or (e.tail or "").strip() for e in box.iter()):fail("native_ppt_presprops")
    return set(box.iter())


def package(raw,slide,shape,*,native_generated=False):
    # 复用既有 ZIP、大小、路径、哈希、外部关系及可见页检查。
    read(raw,dict(name="copy.pptx",slide=slide,sha256=hashlib.sha256(raw).hexdigest()))
    with zipfile.ZipFile(io.BytesIO(raw)) as z:
        names=set(z.namelist())
        docs={n:xml(z.read(n)) for n in names}
        types=docs["[Content_Types].xml"]
        declared=set()
        defaults={}
        for el in types:
            if el.tag==CT+"Override":
                n=el.get("PartName","")
                if not n.startswith("/") or n[1:] not in PARTS or n[1:] not in names or n[1:] in declared or el.get("ContentType")!=PARTS[n[1:]][0]:fail("pptx_copy_part_type")
                declared.add(n[1:])
            elif el.tag==CT+"Default":
                ext=el.get("Extension")
                if ext in defaults or {"rels":"application/vnd.openxmlformats-package.relationships+xml","xml":"application/xml"}.get(ext)!=el.get("ContentType"):fail("pptx_copy_part_type")
                defaults[ext]=el.get("ContentType")
            else:fail("pptx_copy_part_type")
        if declared!=names&set(PARTS) or "_rels/.rels" not in names or "rels" not in defaults:fail("pptx_copy_part_type")
        book={};referenced=set()
        for n,node in docs.items():
            if n=="[Content_Types].xml":continue
            if n not in declared:
                # Only standard relationship files for declared passive XML parts.
                if n=="_rels/.rels":prefix=""
                else:
                    p,sep,t=n.rpartition("/_rels/")
                    if not sep or not t.endswith(".rels") or p+"/"+t[:-5] not in declared:fail("pptx_copy_part")
                    prefix=p
                if node.tag!=REL+"Relationships":fail("pptx_copy_rel")
                ids=set()
                for el in node:
                    target=el.get("Target","")
                    dest=posixpath.normpath(target[1:] if target.startswith("/") else posixpath.join(prefix,target))
                    rid=el.get("Id")
                    if (el.tag!=REL+"Relationship" or set(el.attrib)-{"Id","Type","Target","TargetMode"} or not rid or rid in ids
                        or dest not in declared or el.get("Type")!=PARTS[dest][1] or el.get("TargetMode","Internal")!="Internal"):
                        fail("pptx_copy_rel")
                    ids.add(rid);referenced.add(dest)
                    if n=="ppt/_rels/presentation.xml.rels" and el.get("Type")==RURI+"slide":book[rid]=dest
                continue
            expected=XML_ROOTS.get(n)
            if expected is None:
                category=n.split("/")[1]
                expected={"slides":P+"sld","slideLayouts":P+"sldLayout","slideMasters":P+"sldMaster","theme":A+"theme"}.get(category)
            if node.tag!=expected:fail("pptx_copy_part_root")
            native_metadata=native_presprops_nodes(node) if native_generated and n=="ppt/presProps.xml" else set()
            for el in node.iter():
                if el in native_metadata:continue
                local=el.tag.rsplit("}",1)[-1]
                if (el.tag[:-len(local)] not in NS or local in BLOCK or
                    any(k.rsplit("}",1)[-1]=="action" or (k.startswith("{") and k.split("}")[0]+"}" not in NS) for k in el.attrib)):
                    fail("pptx_copy_complex")
        if referenced!=declared:fail("pptx_copy_unreferenced")
        pres=docs["ppt/presentation.xml"]
        ids=[el.get(R+"id") for el in pres.find(P+"sldIdLst")]
        part=book[ids[slide-1]]
        selected=docs[part]
        tree=selected.find(P+"cSld/"+P+"spTree")
        shapes=tree.findall(P+"sp")
        options=[];seen=set()
        if len(shapes)>32:fail("pptx_copy_shape_bound")
        for i,sp in enumerate(shapes):
            nv=sp.find(P+"nvSpPr/"+P+"cNvPr")
            sid=nv.get("id") if nv is not None else None
            if not sid or not re.fullmatch(r"[1-9][0-9]{0,8}",sid) or sid in seen:fail("pptx_copy_shape_id")
            seen.add(sid)
            if shape is not None and sid!=shape:continue
            try:old=ordinary_text(sp,nv,native_generated=native_generated)
            except ValueError:
                if shape is not None:raise
                continue
            options.append((sid,i,old))
        if shape is None:
            if not options or len(options)>16:fail("pptx_copy_choice_bound")
            return [(sid,old[:80]) for sid,_,old in options]
        if len(options)!=1:fail("pptx_copy_shape_id")
        _,index,old=options[0]
        return part,index,old

def ordinary_text(sp,nv,*,native_generated=False):
    if nv.get("hidden","0") not in ("false","0"):fail("pptx_copy_hidden")
    props=sp.find(P+"nvSpPr/"+P+"cNvSpPr")
    if props is None or props.get("txBox") not in ("1","true"):fail("pptx_copy_textbox_only")
    if [e.tag for e in sp]!=[P+"nvSpPr",P+"spPr",P+"txBody"]:fail("pptx_copy_shape")
    body=sp.find(P+"txBody")
    if [e.tag for e in body]!=[A+"bodyPr",A+"lstStyle",A+"p"] or len(body.find(A+"lstStyle")):fail("pptx_copy_single_paragraph")
    para=body.find(A+"p")
    if native_generated and len(para.findall(A+"r"))>1:
        # 原生编辑混合语言文本时可能拆成连续run；只能是单段普通文本，拒绝特殊格式或字段。
        seq=list(para)
        end=None
        if seq and seq[-1].tag==A+"endParaRPr":end=seq[-1];seq=seq[:-1]
        if not 1<=len(seq)<=16 or any(e.tag!=A+"r" for e in seq):fail("native_ppt_run_scope")
        def font(node):
            if len(node) or set(node.attrib)-{"lang","altLang","sz"} or (node.text or "").strip() or (node.tail or "").strip():fail("native_ppt_run_scope")
            for k,v in node.attrib.items():
                if k=="sz":
                    if not re.fullmatch(r"[1-9][0-9]{0,5}",v):fail("native_ppt_run_scope")
                elif not re.fullmatch(r"[A-Za-z]{2,8}(?:-[A-Za-z0-9]{1,8}){0,3}",v):fail("native_ppt_run_scope")
        if end is not None:font(end)
        pieces=[]
        for run in seq:
            if run.attrib or (run.text or "").strip() or (run.tail or "").strip() or [e.tag for e in run] not in ([A+"t"],[A+"rPr",A+"t"]):fail("native_ppt_run_scope")
            if len(run)==2:font(run[0])
            t=run[-1]
            if t.attrib or len(t) or (t.tail or "").strip() or not t.text or any(ord(c)<32 for c in t.text):fail("native_ppt_run_scope")
            pieces.append(t.text)
        text="".join(pieces)
        if not text.strip() or len(text)>512:fail("native_ppt_run_scope")
        return text
    if [e.tag for e in para] not in ([A+"r"],[A+"r",A+"endParaRPr"],[A+"pPr",A+"r"],[A+"pPr",A+"r",A+"endParaRPr"]):fail("pptx_copy_single_run")
    run=para.find(A+"r")
    if [e.tag for e in run] not in ([A+"t"],[A+"rPr",A+"t"]):fail("pptx_copy_single_run")
    t=run.find(A+"t")
    if len(t) or t.attrib or not t.text or not t.text.strip() or len(t.text)>512 or any(ord(c)<32 for c in t.text):fail("pptx_copy_text")
    return t.text

def slide_number(slide):
    if type(slide) is not str or not re.fullmatch(r"[1-9][0-9]?",slide) or not 1<=int(slide)<=MAX_SLIDES:raise ValueError("pptx_slide")
    return int(slide)

def replace(raw,slide,shape,expected,new):
    part,index,old=package(raw,slide,shape)
    if old!=expected:raise PermissionError("pptx_copy_source_changed")
    with zipfile.ZipFile(io.BytesIO(raw)) as source:
        before=source.read(part)
        parser=expat.ParserCreate(namespace_separator="|")
        stack=[];shape_index=-1;starts=[];ends=[]
        prefix=[P_NS+"sld",P_NS+"cSld",P_NS+"spTree"]
        target=prefix+[P_NS+"sp",P_NS+"txBody",TEXT_NS+"p",TEXT_NS+"r",TEXT_NS+"t"]
        def start(name,attrs):
            nonlocal shape_index
            if stack==prefix and name==P_NS+"sp":shape_index+=1
            stack.append(name)
            if stack==target and shape_index==index:starts.append(parser.CurrentByteIndex)
        def end(name):
            if stack==target and shape_index==index:ends.append(parser.CurrentByteIndex)
            stack.pop()
        parser.StartElementHandler=start;parser.EndElementHandler=end
        parser.Parse(before,True)
        if len(starts)!=1 or len(ends)!=1:fail("pptx_copy_position")
        a=before.find(b">",starts[0])+1;b=ends[0]
        # A plain text node: refuse markup instead of reserializing the slide.
        if not 0<a<=b or before[b:b+2]!=b"</" or b"<" in before[a:b]:fail("pptx_copy_position")
        changed=before[:a]+escape(new).encode("utf-8")+before[b:]
        buf=io.BytesIO()
        with zipfile.ZipFile(buf,"w") as output:
            output.comment=source.comment
            for info in source.infolist():output.writestr(copy(info),changed if info.filename==part else source.read(info))
        result=buf.getvalue()
        with zipfile.ZipFile(io.BytesIO(result)) as check:
            if check.namelist()!=source.namelist() or check.read(part)!=changed or any(check.read(n)!=source.read(n) for n in source.namelist() if n!=part):fail("pptx_copy_part_changed")
    if package(result,slide,shape)!=(part,index,new):fail("pptx_copy_readback")
    return result

class PptxTextCopy(FileCopy):
    enable_flag="EVA_PPTX_TEXT_COPY"
    def __init__(self,owner,root,source,target,current,slide,shape,new,listed_sha=None):
        if os.environ.get(self.enable_flag)!="1":raise PermissionError("pptx_text_disabled")
        if type(shape) is not str or not re.fullmatch(r"[1-9][0-9]{0,8}",shape):raise ValueError("pptx_text_target")
        slide=slide_number(slide)
        if type(new) is not str or not new.strip() or len(new.encode("utf-16-le"))//2>512 or any(ord(c)<32 for c in new):raise ValueError("pptx_text_value")
        super().__init__(owner,root,source,target,current)
        if Path(source).suffix.casefold()!=".pptx":raise ValueError("pptx_text_only")
        instance,raw=self.read_source()
        if instance!=self.source_id or hashlib.sha256(raw).hexdigest()!=self.sha:raise PermissionError("source_changed")
        if listed_sha is not None and self.sha!=listed_sha:raise PermissionError("pptx_copy_choice_changed")
        self.slide=slide;self.shape=shape;self.new=new
        _,_,self.old=package(raw,self.slide,self.shape)
        if self.old==new:raise ValueError("pptx_text_unchanged")

    def preview(self,owner):
        return dict(super().preview(owner),slide=self.slide,shape=self.shape,old=self.old,new=self.new,method="openxml_static_no_powerpoint")

    def output_bytes(self,raw):
        self.guard()
        body=replace(raw,self.slide,self.shape,self.old,self.new)
        self.guard()
        return body
