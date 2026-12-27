"""仅在获准的简单工作簿副本中修改普通数值。"""
import hashlib,io,os,zipfile
from copy import copy
from decimal import Decimal,InvalidOperation
from xml.parsers import expat
from file_copy_port import FileCopy,read_pinned
from project_documents import ParseRefused,xml
import project_xlsx as x

def value(raw,grant,cell):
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
        matches=[c for c in sheet.iter(x.S+"c") if c.get("r")==cell]
        if len(matches)!=1:raise ParseRefused("xlsx_edit_cell_required")
        c=matches[0];v=c.find(x.S+"v")
        if (set(c.attrib)-{"r","s","t"} or c.get("s","0")!="0" or c.get("t","n")!="n"
                or len(c)!=1 or v is None or v.attrib or len(v) or v.text is None):
            raise ParseRefused("xlsx_edit_plain_numeric_cell")
        expected=next((i for i in observed["cells"] if i["cell"]==cell),None)
        if not expected or expected["valueType"]!="number_raw" or expected["quote"]!=v.text:
            raise ParseRefused("xlsx_edit_plain_numeric_cell")
        return path,v.text,observed

def numeric_copy(raw,grant,cell,old,new):
    path,actual,before=value(raw,grant,cell)
    if actual!=old:raise PermissionError("xlsx_edit_source_changed")
    with zipfile.ZipFile(io.BytesIO(raw)) as z:
        body=z.read(path);ns=x.S[1:-1]+"|"
        parser=expat.ParserCreate(namespace_separator="|")
        stack=[];start=[];end=[];target=False
        def opened(name,attrs):
            nonlocal target
            if stack==[ns+"worksheet",ns+"sheetData",ns+"row"] and name==ns+"c":
                target=attrs.get("r")==cell
            if target and stack==[ns+"worksheet",ns+"sheetData",ns+"row",ns+"c"] and name==ns+"v":
                start.append(parser.CurrentByteIndex)
            stack.append(name)
        def closed(name):
            nonlocal target
            if target and name==ns+"v":end.append(parser.CurrentByteIndex)
            if target and name==ns+"c":target=False
            stack.pop()
        parser.StartElementHandler=opened;parser.EndElementHandler=closed
        parser.Parse(body,True)
        if len(start)!=1 or len(end)!=1:raise ParseRefused("xlsx_edit_position")
        left=body.find(b">",start[0])+1;right=end[0]
        if left<=start[0] or body[left:right]!=old.encode("ascii"):
            raise ParseRefused("xlsx_edit_position")
        changed=body[:left]+new.encode("ascii")+body[right:]
        stream=io.BytesIO()
        with zipfile.ZipFile(stream,"w") as output:
            output.comment=z.comment
            for info in z.infolist():
                output.writestr(copy(info),changed if info.filename==path else z.read(info))
        result=stream.getvalue()
        with zipfile.ZipFile(io.BytesIO(result)) as check:
            if check.namelist()!=z.namelist() or check.read(path)!=changed or any(check.read(n)!=z.read(n) for n in z.namelist() if n!=path):
                raise ParseRefused("xlsx_edit_part_changed")
    _,actual,after=value(result,grant,cell)
    expected={**before,"cells":[{**c,"quote":new} if c["cell"]==cell else c for c in before["cells"]]}
    if actual!=new or after!=expected:raise ParseRefused("xlsx_edit_readback")
    return result

class NumericXlsxCopy(FileCopy):
    def __init__(self,owner,root,source,target,current,sheet,cell,new):
        if os.environ.get("EVA_XLSX_NUMERIC_COPY")!="1":raise PermissionError("xlsx_edit_disabled")
        if type(new) is not str or len(new)>40 or not x.NUMBER.fullmatch(new):raise ValueError("xlsx_edit_numeric_literal")
        try:d=Decimal(new)
        except InvalidOperation:raise ValueError("xlsx_edit_numeric_literal") from None
        if not d.is_finite() or len(d.as_tuple().digits)>15 or not -100<=d.as_tuple().exponent<=100:
            raise ValueError("xlsx_edit_numeric_bound")
        self.grant={"name":source,"sheet":sheet};x.cell_position(cell)
        self.cell,self.new=cell,new
        if not x.grant_ok(self.grant):raise ValueError("xlsx_edit_scope")
        super().__init__(owner,root,source,target,current)
        instance,raw=read_pinned(self.root,self.source)
        if instance!=self.source_id or hashlib.sha256(raw).hexdigest()!=self.sha:raise PermissionError("source_changed")
        _,self.old,_=value(raw,self.grant,self.cell)
        if self.old==self.new:raise ValueError("xlsx_edit_same")
    def preview(self,owner):
        return dict(super().preview(owner),method="xlsx_numeric_static",sheet=self.grant["sheet"],cell=self.cell,old=self.old,new=self.new)
    def output_bytes(self,raw):
        self.guard()
        output=numeric_copy(raw,self.grant,self.cell,self.old,self.new)
        self.guard()
        return output
