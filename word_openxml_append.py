"""Optional static OpenXML append, strict plain DOCX only; never starts Office."""
import hashlib,io,zipfile,os
from xml.parsers import expat
from xml.sax.saxutils import escape
from pathlib import Path
from file_copy_port import FileCopy
from project_documents import docx_segments,xml,W,CT,DOCX_TYPE,ParseRefused

REL="{http://schemas.openxmlformats.org/package/2006/relationships}"
R="http://schemas.openxmlformats.org/officeDocument/2006/relationships/"
ROOT={"word/document.xml":R+"officeDocument", "docProps/core.xml":"http://schemas.openxmlformats.org/package/2006/relationships/metadata/core-properties", "docProps/app.xml":R+"extended-properties"}
WORD={"word/"+name:R+rel for name,rel in (("styles.xml","styles"),("settings.xml","settings"),("webSettings.xml","webSettings"),("fontTable.xml","fontTable"),("theme/theme1.xml","theme"))}
WORD["word/stylesWithEffects.xml"]="http://schemas.microsoft.com/office/2007/relationships/stylesWithEffects"
TYPES={"word/document.xml":DOCX_TYPE,"docProps/core.xml":"application/vnd.openxmlformats-package.core-properties+xml","docProps/app.xml":"application/vnd.openxmlformats-officedocument.extended-properties+xml","word/theme/theme1.xml":"application/vnd.openxmlformats-officedocument.theme+xml"}
for filename,kind in (("styles","styles"),("stylesWithEffects","stylesWithEffects"),("settings","settings"),("webSettings","webSettings"),("fontTable","fontTable")):
    TYPES["word/"+filename+".xml"]="application/vnd.openxmlformats-officedocument.wordprocessingml."+kind+"+xml"
SAFE_PARTS=set(TYPES)|{"[Content_Types].xml","_rels/.rels","word/_rels/document.xml.rels"}
# No fields, external/embedded assets, templates, data bindings, protection, revision or nested structures.
FORBIDDEN={"object","altChunk","control","ins","del","moveFrom","moveTo","fldSimple","fldChar","instrText","drawing","pict","hyperlink","subDoc","customXml","sdt","smartTag","attachedTemplate","mailMerge","saveThroughXslt","attachedSchema","dataBinding","trackRevisions","documentProtection","writeProtection","updateFields","externalData","headerReference","footerReference","odso","linkStyles","numPicBullet","oleObject","recipientData"}
FORMAT={"pPr","rPr","pStyle","rStyle","rFonts","b","bCs","i","iCs","u","color","sz","szCs","lang","jc","spacing","ind","keepNext","keepLines","pageBreakBefore","widowControl","contextualSpacing","rtl","bidi","sectPr","pgSz","pgMar","cols","docGrid"}


def plain_paragraphs(raw, *, native_generated=False):
    # 输入校验始终维持既有白名单。只有新启动 Word 写出的隔离结果可校验默认空分隔符部件。
    types_allowed, word_allowed = TYPES.copy(), WORD.copy()
    allowed_parts = set(SAFE_PARTS)
    note_parts = {}
    if native_generated:
        for kind in ("footnote", "endnote"):
            name = "word/"+kind+"s.xml"
            note_parts[name] = kind
            types_allowed[name] = "application/vnd.openxmlformats-officedocument.wordprocessingml."+kind+"s+xml"
            word_allowed[name] = R+kind+"s"
            allowed_parts.add(name)
    # Existing bounded ZIP/XML, macro/hidden-style checks remain mandatory.
    docx_segments(raw,literal_only=True)
    with zipfile.ZipFile(io.BytesIO(raw)) as z:
        names=set(z.namelist())
        if not {"[Content_Types].xml","_rels/.rels","word/document.xml"}<=names or not names<=allowed_parts:
            raise ParseRefused("word_append_package")
        roots={name:xml(z.read(name)) for name in names}
        expected_roots={"word/document.xml":W+"document","word/styles.xml":W+"styles","word/stylesWithEffects.xml":W+"styles","word/settings.xml":W+"settings","word/webSettings.xml":W+"webSettings","word/fontTable.xml":W+"fonts","word/theme/theme1.xml":"{http://schemas.openxmlformats.org/drawingml/2006/main}theme","docProps/core.xml":"{http://schemas.openxmlformats.org/package/2006/metadata/core-properties}coreProperties","docProps/app.xml":"{http://schemas.openxmlformats.org/officeDocument/2006/extended-properties}Properties"}
        expected_roots.update({name: W+kind+"s" for name,kind in note_parts.items()})
        if any(roots[name].tag!=tag for name,tag in expected_roots.items() if name in roots):raise ParseRefused("word_append_package")
        for name,kind in note_parts.items():
            if name not in roots:continue
            # Word 自动生成脚注/尾注的两个空分隔符；拒绝任何真实注释、引用或额外内容。
            root=roots[name]
            if len(root)!=2:raise ParseRefused("native_word_notes_content")
            for node,(typ,num) in zip(root,(("separator","-1"),("continuationSeparator","0"))):
                if node.tag!=W+kind or node.attrib!={W+"type":typ,W+"id":num} or [p.tag for p in node]!=[W+"p"]:
                    raise ParseRefused("native_word_notes_content")
                p=node[0]
                if [e.tag for e in p]!=[W+"pPr",W+"r"] or [e.tag for e in p[1]]!=[W+typ] or len(p[1][0]) or p[1][0].attrib:
                    raise ParseRefused("native_word_notes_content")
                if any(e.tag not in {W+x for x in FORMAT} for e in p[0].iter()) or any((e.text or "").strip() for e in node.iter()):
                    raise ParseRefused("native_word_notes_content")
        types=roots["[Content_Types].xml"]
        declared={};defaults={}
        for node in types:
            if node.tag==CT+"Override":
                part=node.get("PartName","")[1:];mime=node.get("ContentType")
                if node.get("PartName")!="/"+part or part in declared or types_allowed.get(part)!=mime or part not in names:raise ParseRefused("word_append_type")
                declared[part]=mime
            elif node.tag==CT+"Default":
                ext=node.get("Extension");mime=node.get("ContentType")
                if ext in defaults or {"rels":"application/vnd.openxmlformats-package.relationships+xml","xml":"application/xml"}.get(ext)!=mime:raise ParseRefused("word_append_type")
                defaults[ext]=mime
            else:raise ParseRefused("word_append_type")
        if set(declared)!=names&set(types_allowed) or "rels" not in defaults:raise ParseRefused("word_append_type")
        for name,allowed,prefix in (("_rels/.rels",ROOT,""),("word/_rels/document.xml.rels",word_allowed,"word/")):
            targets=set();ids=set()
            if name in roots:
                root=roots[name]
                if root.tag!=REL+"Relationships":raise ParseRefused("word_append_relationship")
                for node in root:
                    target=node.get("Target","");rid=node.get("Id");part=target[1:] if target.startswith("/") else prefix+target
                    if (node.tag!=REL+"Relationship" or not rid or rid in ids or part in targets or part not in names
                            or node.get("TargetMode","Internal")!="Internal" or allowed.get(part)!=node.get("Type") or part not in allowed):
                        raise ParseRefused("word_append_relationship")
                    ids.add(rid);targets.add(part)
            if targets!=names&set(allowed):raise ParseRefused("word_append_relationship")
        for name,node in roots.items():
            if name.startswith("word/") and any(x.tag.startswith(W) and x.tag[len(W):] in FORBIDDEN for x in node.iter()):
                raise ParseRefused("word_append_active_or_complex")
        document=roots["word/document.xml"]
        if [x.tag for x in document]!=[W+"body"]:raise ParseRefused("word_append_plain_only")
        body=document.find(W+"body")
        lines=[];seen_section=False
        for element in body:
            if element.tag==W+"sectPr":
                if seen_section or any(x.tag not in {W+y for y in FORMAT} for x in element.iter()):raise ParseRefused("word_append_section")
                seen_section=True;continue
            if element.tag!=W+"p" or seen_section:raise ParseRefused("word_append_plain_only")
            pieces=[]
            for child in element:
                if child.tag not in (W+"r",W+"pPr"):raise ParseRefused("word_append_plain_only")
                if child.tag==W+"r":
                    for item in child:
                        if item.tag==W+"t" and not len(item):pieces.append(item.text or "")
                        elif item.tag==W+"rPr" and all(x.tag in {W+y for y in FORMAT} for x in item.iter()):pass
                        else:raise ParseRefused("word_append_plain_only")
                elif any(x.tag not in {W+y for y in FORMAT} for x in child.iter()):raise ParseRefused("word_append_plain_only")
            text="".join(pieces)
            if any(ord(c)<32 for c in text):raise ParseRefused("word_append_plain_only")
            lines.append(text)
        if not 1<=len(lines)<=16 or not any(x.strip() for x in lines) or len("\n".join(lines))>1200:raise ParseRefused("word_append_plain_bound")
        return tuple(lines)


def append_xml(raw, old, append):
    # Preserve every existing XML byte. Expat supplies the UTF-8 byte offset of final
    # sectPr or closing body, never a regex over arbitrary source content.
    uri=W[1:-1]
    with zipfile.ZipFile(io.BytesIO(raw)) as original:
        before=original.read("word/document.xml")
        parser=expat.ParserCreate(namespace_separator="|")
        stack=[];at=[]
        def start(name,attrs):
            if stack==[uri+"|document",uri+"|body"] and name==uri+"|sectPr":
                at.append(parser.CurrentByteIndex)
            stack.append(name)
        def end(name):
            if stack==[uri+"|document",uri+"|body"] and not at:
                at.append(parser.CurrentByteIndex)
            stack.pop()
        parser.StartElementHandler=start;parser.EndElementHandler=end
        parser.Parse(before,True)
        if len(at)!=1 or before[at[0]:at[0]+1]!=b"<":
            raise ParseRefused("word_append_position")
        fragment=(f'<w:p xmlns:w="{uri}"><w:r><w:t xml:space="preserve">'
                  +escape(append)+'</w:t></w:r></w:p>').encode("utf-8")
        changed=before[:at[0]]+fragment+before[at[0]:]
        stream=io.BytesIO()
        with zipfile.ZipFile(stream,"w") as output:
            output.comment=original.comment
            for info in original.infolist():
                # Copy uncompressed part bytes; container metadata/offsets may differ.
                from copy import copy
                output.writestr(copy(info),changed if info.filename=="word/document.xml" else original.read(info))
        result=stream.getvalue()
        with zipfile.ZipFile(io.BytesIO(result)) as verify:
            if verify.namelist()!=original.namelist() or any(verify.read(n)!=original.read(n)
                    for n in verify.namelist() if n!="word/document.xml") or verify.read("word/document.xml")!=changed:
                raise ParseRefused("word_append_part_changed")
    if plain_paragraphs(result)!=old+(append,):raise ParseRefused("word_append_readback")
    return result


class OpenXmlWordAppend(FileCopy):
    enable_flag = "EVA_WORD_OPENXML_APPEND_COPY"

    def __init__(self,owner,root,source,target,current,append):
        if os.environ.get(self.enable_flag)!="1":raise PermissionError("openxml_append_disabled")
        if (type(append) is not str or not append.strip() or len(append.encode("utf-16-le"))//2>512
                or any(ord(c)<32 for c in append)):
            raise ValueError("word_append_text")
        super().__init__(owner,root,source,target,current)
        if Path(self.source).suffix.casefold()!=".docx":raise ValueError("word_append_docx_only")
        instance,raw=self.read_source()
        if instance!=self.source_id or hashlib.sha256(raw).hexdigest()!=self.sha:raise PermissionError("source_changed")
        self.lines=plain_paragraphs(raw)
        # Keep enough room for the single appended paragraph and post-write validation.
        if len(self.lines)>=16 or len("\n".join(self.lines))+len(append)+1>1200:raise ValueError("word_append_text_bound")
        self.append=append

    def preview(self,owner):
        return dict(super().preview(owner),original="\n".join(self.lines),append=self.append,method="openxml_static_no_word")

    def output_bytes(self,raw):
        if plain_paragraphs(raw)!=self.lines:raise PermissionError("source_changed")
        self.guard()
        result=append_xml(raw,self.lines,self.append)
        self.guard()
        return result
