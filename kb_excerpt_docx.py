"""纯本机静态 DOCX 字节渲染器。调用方负责授权、证据核验及发布；不注册工具。"""
import io
import re
import unicodedata
import zipfile
from xml.sax.saxutils import escape

MAX_QUOTE = 1000
MAX_LOCATOR = 240
MAX_TEXT_BYTES = 16384
MAX_DOCX_BYTES = 32768
HEX = re.compile(r"[0-9a-f]{64}\Z")
XML_DECL = '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
TYPES = XML_DECL + ('<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
    '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
    '<Default Extension="xml" ContentType="application/xml"/>'
    '<Override PartName="/word/document.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"/>'
    '</Types>')
RELS = XML_DECL + ('<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
    '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="word/document.xml"/>'
    '</Relationships>')
TITLE = "本地资料摘录（仅供核对，非已验证事实）"

def _text(value, limit, multiline=False):
    if type(value) is not str or not 1 <= len(value) <= limit or not value.strip():
        raise ValueError("excerpt_text_bound")
    for ch in value:
        n=ord(ch)
        if multiline and ch in "\n\t":
            continue
        # 拒绝控制、格式控制、代理、私用、未分配和Unicode非字符。
        if unicodedata.category(ch).startswith("C") or n & 0xffff in (0xfffe,0xffff) or 0xfdd0 <= n <= 0xfdef:
            raise ValueError("excerpt_unsafe_character")
        # 行/段分隔符不作为隐式排版指令；仅明确 LF/tab 映射。
        if ch in "\u2028\u2029":
            raise ValueError("excerpt_unsafe_character")
    return value

def _paragraph(text):
    parts=[]
    for piece in re.split(r"(\n|\t)",text):
        if piece=="\n":parts.append("<w:br/>")
        elif piece=="\t":parts.append("<w:tab/>")
        elif piece:parts.append('<w:t xml:space="preserve">'+escape(piece)+'</w:t>')
    return "<w:p><w:r>"+"".join(parts)+"</w:r></w:p>"

def checklist_lines(checklist):
    # 用户录入的核查事项不是检索结论，不能证明资料不存在。
    if type(checklist) is not dict or set(checklist)!={"topic","pending"}:
        raise ValueError("checklist_schema")
    return ["资料核查主题（用户录入）："+_text(checklist["topic"],80),
            "待补/待核项（用户录入，未核实）："+_text(checklist["pending"],160),
            "下列原文为用户选择的并列资料，不证明该待核项不存在或来源独立。"]


def render_excerpt_docx(sources, *, checklist=None):
    """已审定1–3条证据：quote/ref/content_sha256/locator。返回静态DOCX bytes。
    无路径参数，仅验证结构/字符/边界；不证明来源真实性或授权。
    """
    if type(sources) not in (list,tuple) or not 1<=len(sources)<=3:
        raise ValueError("excerpt_count_bound")
    lines=[TITLE];refs=set()
    if checklist is not None:
        if len(sources)<2:raise ValueError("checklist_count_bound")
        lines.extend(checklist_lines(checklist))
    for item in sources:
        if type(item) is not dict or set(item)!={"quote","ref","content_sha256","locator"}:
            raise ValueError("excerpt_schema")
        ref,sha=item["ref"],item["content_sha256"]
        if (type(ref) is not str or type(sha) is not str or not HEX.fullmatch(ref)
                or not HEX.fullmatch(sha) or ref in refs):
            raise ValueError("excerpt_reference")
        refs.add(ref)
        quote=_text(item["quote"],MAX_QUOTE,True)
        locator=_text(item["locator"],MAX_LOCATOR)
        lines.extend(("来源位置："+locator,"文件 SHA-256："+sha,"引用："+ref,quote))
    if sum(len(line.encode("utf-8")) for line in lines)>MAX_TEXT_BYTES:
        raise ValueError("excerpt_byte_bound")
    body="".join(_paragraph(line) for line in lines)
    document=XML_DECL+'<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"><w:body>'+body+'<w:sectPr/></w:body></w:document>'
    out=io.BytesIO()
    with zipfile.ZipFile(out,"w",compression=zipfile.ZIP_STORED) as package:
        for name,text in (("[Content_Types].xml",TYPES),("_rels/.rels",RELS),("word/document.xml",document)):
            package.writestr(zipfile.ZipInfo(name),text.encode("utf-8"))
    raw=out.getvalue()
    if len(raw)>MAX_DOCX_BYTES:raise ValueError("excerpt_docx_bound")
    return raw
