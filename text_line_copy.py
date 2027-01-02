"""UTF-8 普通文本指定行编辑，只创建已确认的新副本。"""
import codecs
import hashlib
import os
from pathlib import Path
import re
import unicodedata
from file_copy_port import FileCopy

MAX_TEXT_BYTES=64*1024
MAX_LINES=1024
MAX_LINE_BYTES=2048
BREAKS=re.compile(rb"\r\n|\r|\n")


def safe_text(text, *, source=False):
    # 不把控制/双向格式/隐式换行等不可见字符当成普通预览内容。
    for ch in text:
        if ch in ('\t','\r','\n') and (source or ch=='\t'):continue
        if unicodedata.category(ch).startswith('C') or ch in ('\u2028','\u2029'):
            raise ValueError('text_copy_unsupported_character')


def rows(raw):
    if not 0<len(raw)<=MAX_TEXT_BYTES:raise ValueError('text_copy_size')
    offset=3 if raw.startswith(codecs.BOM_UTF8) else 0
    body=raw[offset:]
    if not body:raise ValueError('text_copy_empty')
    try:text=body.decode('utf-8',errors='strict')
    except UnicodeError:raise ValueError('text_copy_utf8_only') from None
    safe_text(text,source=True)
    result=[];begin=offset
    for m in BREAKS.finditer(raw,offset):
        result.append((begin,m.start(),m.end()))
        begin=m.end()
        if len(result)>MAX_LINES:raise ValueError('text_copy_line_bound')
    # 文件末尾已有换行时不虚构可编辑的新行。
    if begin<len(raw):result.append((begin,len(raw),len(raw)))
    if not result or len(result)>MAX_LINES:raise ValueError('text_copy_line_bound')
    return offset,result


class TextLineCopy(FileCopy):
    def __init__(self,owner,root,source,target,current,line,new):
        if os.environ.get('EVA_TEXT_LINE_COPY')!='1':raise PermissionError('text_copy_disabled')
        if Path(source).suffix.casefold()!='.txt':raise ValueError('text_copy_txt_only')
        if type(line) is not int or not 1<=line<=MAX_LINES or type(new) is not str:
            raise ValueError('text_copy_explicit_line')
        safe_text(new)
        changed=new.encode('utf-8')
        if len(changed)>MAX_LINE_BYTES:raise ValueError('text_copy_line_size')
        super().__init__(owner,root,source,target,current)
        instance,raw=self.read_source()
        if instance!=self.source_id or hashlib.sha256(raw).hexdigest()!=self.sha:raise PermissionError('source_changed')
        bom,lines=rows(raw)
        if line>len(lines):raise ValueError('text_copy_line_missing')
        a,b,end=lines[line-1];old=raw[a:b]
        if len(old)>MAX_LINE_BYTES or old==changed or (not changed and b==end):
            raise ValueError('text_copy_line_size_same_or_unterminated_empty')
        self.line,self.old,self.new=line,old.decode('utf-8'),new
        self.position=(a,b,end);self.bom=bom;self.changed=changed

    def preview(self,owner):
        return dict(super().preview(owner),method='text_line_copy',line=self.line,
                    old=self.old,new=self.new,encoding='UTF-8 BOM' if self.bom else 'UTF-8')

    def output_bytes(self,raw):
        self.guard();bom,lines=rows(raw)
        if bom!=self.bom or len(lines)<self.line or lines[self.line-1]!=self.position:
            raise PermissionError('text_copy_source_changed')
        a,b,end=self.position
        if raw[a:b]!=self.old.encode('utf-8'):raise PermissionError('text_copy_source_changed')
        output=raw[:a]+self.changed+raw[b:]
        ob,ol=rows(output)
        if ob!=bom or len(ol)!=len(lines):raise ValueError('text_copy_readback')
        # 保留BOM、全部原始换行和未选中行的精确字节；仅指定一行变化。
        for i,((s,e,t),(ns,ne,nt)) in enumerate(zip(lines,ol),1):
            expect=self.changed if i==self.line else raw[s:e]
            if output[ns:ne]!=expect or output[ne:nt]!=raw[e:t]:raise ValueError('text_copy_readback')
        self.guard();return output

    def copy_undo_allowed(self):
        # 仅本次新副本、原有SHA/身份绑定的可恢复改名，不删除原件。
        return type(self) is TextLineCopy

    def confirm(self,owner,token):
        return dict(super().confirm(owner,token),method='text_line_copy',readbackVerified=True)
