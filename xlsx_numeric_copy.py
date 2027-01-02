"""仅在获准的简单工作簿副本中修改普通数值。"""
import hashlib,io,os,zipfile,re
from copy import copy
from decimal import Decimal,InvalidOperation
from xml.parsers import expat
from xml.sax.saxutils import escape
from file_copy_port import FileCopy
from project_documents import ParseRefused,xml
import project_xlsx as x

def value(raw,grant,cell,*,text=False,for_edit=True):
    observed=x.read(raw,grant)
    if observed["omittedFormulas"] or observed["omittedErrors"]:
        raise ParseRefused("xlsx_edit_formula_or_error")
    with zipfile.ZipFile(io.BytesIO(raw)) as z:
        names=z.namelist()
        paths=[n for n in names if x.WORKSHEET.fullmatch(n)]
        book=xml(z.read("xl/workbook.xml"))
        if (len(paths)!=1 or "xl/calcChain.xml" in names or len(book.find(x.S+"sheets"))!=1
                or book.find(x.S+"workbookProtection") is not None or book.find(x.S+"fileSharing") is not None):
            raise ParseRefused("xlsx_edit_simple_book")
        if "xl/styles.xml" in names:
            styles=xml(z.read("xl/styles.xml"));formats=styles.findall(x.S+"cellXfs")
            if (styles.tag!=x.S+"styleSheet" or len(formats)!=1 or not len(formats[0])
                    or formats[0][0].tag!=x.S+"xf" or formats[0][0].get("numFmtId")!="0"):
                raise ParseRefused("xlsx_edit_default_numeric_format")
            # 单元格即使标为常规，也可能从命名样式继承日期格式。
            xf = formats[0][0]
            bases = styles.findall(x.S + "cellStyleXfs")
            if bases or "xfId" in xf.attrib:
                ref = xf.get("xfId", "0")
                if len(bases) != 1 or len(ref) > 6 or not ref.isascii() or not ref.isdigit():
                    raise ParseRefused("xlsx_edit_default_numeric_format")
                index = int(ref)
                if (index >= len(bases[0]) or bases[0][index].tag != x.S + "xf"
                        or bases[0][index].get("numFmtId") != "0"):
                    raise ParseRefused("xlsx_edit_default_numeric_format")
        path=paths[0];sheet=xml(z.read(path))
        if any(sheet.find(x.S+n) is not None for n in ("sheetProtection","mergeCells","autoFilter")):
            raise ParseRefused("xlsx_edit_protected_or_complex")
        # 预算原值不解释行列继承样式或条件格式。
        if not for_edit and not text and (sheet.find(x.S+"conditionalFormatting") is not None
                or any("style" in col.attrib for col in sheet.iter(x.S+"col"))
                or any("s" in row.attrib for row in sheet.iter(x.S+"row"))):
            raise ParseRefused("xlsx_inherited_format")
        matches=[c for c in sheet.iter(x.S+"c") if c.get("r")==cell]
        if len(matches)!=1:raise ParseRefused("xlsx_edit_cell_required")
        c=matches[0]
        if set(c.attrib)-{"r","s","t"} or c.get("s","0")!="0" or len(c)!=1:
            raise ParseRefused("xlsx_edit_plain_cell")
        if text and c.get("t")=="s":
            strings,refs=shared_info(z,sheet)
            index=refs[cell]
            if for_edit and list(refs.values()).count(index)<2:
                raise ParseRefused("xlsx_shared_old_requires_other_reference")
            old=strings[index]
        elif text:
            # 仅原有单个内联文本节点，不改类型、不接受富文本。
            inline=c[0]
            if c.get("t")!="inlineStr" or inline.tag!=x.S+"is" or inline.attrib or len(inline)!=1:
                raise ParseRefused("xlsx_edit_plain_inline_text_only")
            v=inline[0]
            if (v.tag!=x.S+"t" or set(v.attrib)-{"{http://www.w3.org/XML/1998/namespace}space"}
                    or len(v) or not plain_text(v.text) or v.get("{http://www.w3.org/XML/1998/namespace}space","preserve")!="preserve"):
                raise ParseRefused("xlsx_edit_plain_inline_text_only")
            old=v.text
        else:
            v=c.find(x.S+"v")
            if c.get("t","n")!="n" or v is None or v.attrib or len(v) or v.text is None:
                raise ParseRefused("xlsx_edit_plain_numeric_cell")
            old=v.text
        expected=next((i for i in observed["cells"] if i["cell"]==cell),None)
        if not expected or expected["valueType"]!=("text" if text else "number_raw") or expected["quote"]!=old:
            raise ParseRefused("xlsx_edit_plain_cell")
        return path,old,observed

def plain_text(value):
    # Excel 的 _xNNNN_ 特殊序列及 XML 非法字符不当作普通文本处理。
    return (type(value) is str and bool(value) and value==value.strip() and len(value)<=256 and not value.startswith(("=","+","-","@"))
            and not re.search(r"_x[0-9A-Fa-f]{4}_",value,re.I)
            and all(32<=ord(c)<0xD800 or 0xE000<=ord(c)<=0xFFFD or 0x10000<=ord(c)<=0x10FFFF for c in value))

SHARED="xl/sharedStrings.xml"

def shared_info(z,sheet):
    # 单表已由 value() 约束；此处校验共享表全部引用与明确计数，不碰旧字符串条目。
    if SHARED not in z.namelist():raise ParseRefused("xlsx_shared_missing")
    table=xml(z.read(SHARED))
    if table.tag!=x.S+"sst" or set(table.attrib)!={"count","uniqueCount"} or not 1<=len(table)<=x.MAX_SHARED:
        raise ParseRefused("xlsx_shared_counts")
    strings=[]
    for si in table:
        if si.tag!=x.S+"si" or si.attrib or len(si)!=1 or (si.text or "").strip() or (si.tail or "").strip():
            raise ParseRefused("xlsx_shared_plain_only")
        t=si[0]
        if (t.tag!=x.S+"t" or len(t) or (t.tail or "").strip() or not plain_text(t.text)
                or set(t.attrib)-{"{http://www.w3.org/XML/1998/namespace}space"}
                or t.get("{http://www.w3.org/XML/1998/namespace}space","preserve")!="preserve"):
            raise ParseRefused("xlsx_shared_plain_only")
        strings.append(t.text)
    if (table.text or "").strip() or len(set(strings))!=len(strings):raise ParseRefused("xlsx_shared_unique")
    refs={}
    for c in sheet.iter(x.S+"c"):
        if c.get("t")!="s":continue
        v=c.find(x.S+"v")
        if (len(c)!=1 or v is None or v.attrib or len(v) or not re.fullmatch(r"0|[1-9][0-9]{0,3}",v.text or "")):
            raise ParseRefused("xlsx_shared_index")
        index=int(v.text)
        if not 0<=index<len(strings) or c.get("r") in refs:raise ParseRefused("xlsx_shared_index")
        refs[c.get("r")]=index
    if (set(refs.values())!=set(range(len(strings))) or table.attrib!={"count":str(len(refs)),"uniqueCount":str(len(strings))}):
        raise ParseRefused("xlsx_shared_counts")
    return strings,refs

def append_shared(body,count,new):
    # 保留原所有 si 字节，只修改根 uniqueCount 数字及末尾追加一个独立普通 si。
    parser=expat.ParserCreate(namespace_separator="|")
    top=[];last=[];depth=0
    def opened(name,attrs):
        nonlocal depth
        if depth==0:top.append(parser.CurrentByteIndex)
        depth+=1
    def closed(name):
        nonlocal depth
        depth-=1
        if depth==0:last.append(parser.CurrentByteIndex)
    parser.StartElementHandler=opened;parser.EndElementHandler=closed
    parser.Parse(body,True)
    if len(top)!=1 or len(last)!=1 or body[last[0]:last[0]+2]!=b"</":
        raise ParseRefused("xlsx_shared_position")
    quote=None;end=None
    for pos in range(top[0],last[0]):
        b=body[pos]
        if quote is not None:
            if b==quote:quote=None
        elif b in (34,39):quote=b
        elif b==62:end=pos;break
    if end is None:raise ParseRefused("xlsx_shared_position")
    opening=body[top[0]:end]
    matches=list(re.finditer(rb'\suniqueCount\s*=\s*(["\'])([0-9]+)\1',opening))
    if len(matches)!=1 or matches[0][2]!=str(count).encode():raise ParseRefused("xlsx_shared_position")
    a,b=(top[0]+i for i in matches[0].span(2))
    new_si=(f'<si xmlns="{x.S[1:-1]}"><t>'+escape(new)+'</t></si>').encode("utf-8")
    return body[:a]+str(count+1).encode()+body[b:last[0]]+new_si+body[last[0]:]

def numeric_copy(raw,grant,cell,old,new,*,text=False):
    path,actual,before=value(raw,grant,cell,text=text)
    if actual!=old:raise PermissionError("xlsx_edit_source_changed")
    with zipfile.ZipFile(io.BytesIO(raw)) as z:
        body=z.read(path);ns=x.S[1:-1]+"|"
        shared=None;updates={}
        if text:
            sheet=xml(body)
            selected=next(c for c in sheet.iter(x.S+"c") if c.get("r")==cell)
            if selected.get("t")=="s":
                if not plain_text(new):raise ParseRefused("xlsx_shared_plain_only")
                strings,refs=shared_info(z,sheet)
                previous=refs[cell]
                if new in strings:index=strings.index(new)
                else:
                    if len(strings)>=x.MAX_SHARED:raise ParseRefused("xlsx_shared_bound")
                    index=len(strings)
                    updates[SHARED]=append_shared(z.read(SHARED),len(strings),new)
                shared=(strings,refs,previous,index)
        parser=expat.ParserCreate(namespace_separator="|")
        stack=[];start=[];end=[];target=False
        inline=text and shared is None
        parent=[ns+"worksheet",ns+"sheetData",ns+"row",ns+"c"]+([ns+"is"] if inline else [])
        leaf=ns+("t" if inline else "v")
        def opened(name,attrs):
            nonlocal target
            if stack==[ns+"worksheet",ns+"sheetData",ns+"row"] and name==ns+"c":
                target=attrs.get("r")==cell
            if target and stack==parent and name==leaf:
                start.append(parser.CurrentByteIndex)
            stack.append(name)
        def closed(name):
            nonlocal target
            if target and stack==parent+[leaf] and name==leaf:end.append(parser.CurrentByteIndex)
            if target and name==ns+"c":target=False
            stack.pop()
        parser.StartElementHandler=opened;parser.EndElementHandler=closed
        parser.Parse(body,True)
        if len(start)!=1 or len(end)!=1:raise ParseRefused("xlsx_edit_position")
        left=body.find(b">",start[0])+1;right=end[0]
        if left<=start[0] or right<left or body[right:right+2]!=b"</":
            raise ParseRefused("xlsx_edit_position")
        if shared is not None:
            if body[left:right]!=str(shared[2]).encode():raise ParseRefused("xlsx_shared_position")
            replacement=str(shared[3]).encode()
        elif text:
            if not plain_text(new) or b"<" in body[left:right]:raise ParseRefused("xlsx_edit_position")
            replacement=escape(new).encode("utf-8")
        else:
            if body[left:right]!=old.encode("ascii"):raise ParseRefused("xlsx_edit_position")
            replacement=new.encode("ascii")
        changed=body[:left]+replacement+body[right:]
        updates[path]=changed
        stream=io.BytesIO()
        with zipfile.ZipFile(stream,"w") as output:
            output.comment=z.comment
            for info in z.infolist():
                output.writestr(copy(info),updates[info.filename] if info.filename in updates else z.read(info))
        result=stream.getvalue()
        with zipfile.ZipFile(io.BytesIO(result)) as check:
            if check.namelist()!=z.namelist() or any(check.read(n)!=(updates[n] if n in updates else z.read(n)) for n in z.namelist()):
                raise ParseRefused("xlsx_edit_part_changed")
            if shared is not None:
                strings,refs=shared_info(check,xml(check.read(path)))
                expected_strings=shared[0]+([new] if SHARED in updates else [])
                expected_refs={**shared[1],cell:shared[3]}
                if strings!=expected_strings or refs!=expected_refs:raise ParseRefused("xlsx_shared_readback")
    _,actual,after=value(result,grant,cell,text=text,for_edit=False)
    expected={**before,"cells":[{**c,"quote":new} if c["cell"]==cell else c for c in before["cells"]]}
    if actual!=new or after!=expected:raise ParseRefused("xlsx_edit_readback")
    return result

class XlsxCellCopy(FileCopy):
    text=False
    enable_flag=None
    def __init__(self,owner,root,source,target,current,sheet,cell,new):
        gate=self.enable_flag or ("EVA_XLSX_TEXT_COPY" if self.text else "EVA_XLSX_NUMERIC_COPY")
        if os.environ.get(gate)!="1":raise PermissionError("xlsx_edit_disabled")
        if self.text:
            if not plain_text(new):raise ValueError("xlsx_edit_text_literal")
        else:
            if type(new) is not str or len(new)>40 or not x.NUMBER.fullmatch(new):raise ValueError("xlsx_edit_numeric_literal")
            try:d=Decimal(new)
            except InvalidOperation:raise ValueError("xlsx_edit_numeric_literal") from None
            if not d.is_finite() or len(d.as_tuple().digits)>15 or not -100<=d.as_tuple().exponent<=100:
                raise ValueError("xlsx_edit_numeric_bound")
        self.grant={"name":source,"sheet":sheet};x.cell_position(cell)
        self.cell,self.new=cell,new
        if not x.grant_ok(self.grant):raise ValueError("xlsx_edit_scope")
        super().__init__(owner,root,source,target,current)
        instance,raw=self.read_source()
        if instance!=self.source_id or hashlib.sha256(raw).hexdigest()!=self.sha:raise PermissionError("source_changed")
        _,self.old,_=value(raw,self.grant,self.cell,text=self.text)
        if self.old==self.new:raise ValueError("xlsx_edit_same")
    def preview(self,owner):
        return dict(super().preview(owner),method="xlsx_text_static" if self.text else "xlsx_numeric_static",sheet=self.grant["sheet"],cell=self.cell,old=self.old,new=self.new)
    # 仅允许已验证的副本类型产生本地撤回回执。
    def copy_undo_allowed(self):
        return type(self) in (NumericXlsxCopy,TextXlsxCopy)

    def output_bytes(self,raw):
        self.guard()
        output=numeric_copy(raw,self.grant,self.cell,self.old,self.new,text=self.text)
        self.guard()
        return output


class NumericXlsxCopy(XlsxCellCopy):
    pass


class TextXlsxCopy(XlsxCellCopy):
    text=True
