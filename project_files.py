"""受控 Windows 顶层目录：可信宿主路径，持有只读句柄，不接受模型路径。"""
from pathlib import Path
import ctypes as c,msvcrt,os,re,time,hashlib
from ctypes import wintypes as w
import project_documents as docs
import image_ocr as ocr
import pdf_ocr as pdfocr
import project_xlsx as xlsx
import project_pptx as pptx
import project_csv as csv_data
class Refused(ValueError):pass
k=c.WinDLL("kernel32",use_last_error=True)
def api(name,returns,*args):
 f=getattr(k,name);f.restype=returns;f.argtypes=list(args);return f
Open=api("CreateFileW",w.HANDLE,w.LPCWSTR,w.DWORD,w.DWORD,w.LPVOID,w.DWORD,w.DWORD,w.HANDLE)
Close=api("CloseHandle",w.BOOL,w.HANDLE)
Final=api("GetFinalPathNameByHandleW",w.DWORD,w.HANDLE,w.LPWSTR,w.DWORD,w.DWORD)
class Info(c.Structure):
 _fields_=[("attrs",w.DWORD),("creation",w.FILETIME),("access",w.FILETIME),("write",w.FILETIME),
           ("volume",w.DWORD),("highSize",w.DWORD),("lowSize",w.DWORD),("links",w.DWORD),("high",w.DWORD),("low",w.DWORD)]
InfoOf=api("GetFileInformationByHandle",w.BOOL,w.HANDLE,c.POINTER(Info))
def digest(b):return hashlib.sha256(b).hexdigest()
def info(handle):
 i=Info()
 if not InfoOf(handle,c.byref(i)):raise Refused("no_file_identity")
 return i
def identity(handle):
 i=info(handle);return digest(f"{i.volume}:{i.high}:{i.low}".encode())
def open_checked(path,is_dir=False,*,metadata_only=False):
 # 与既有夹具同一 NTFS 句柄防护：不允许重解析点、硬链、替换或错误最终路径。
 h=Open(str(path),0x80 if is_dir or metadata_only else 0x80000000,3 if is_dir else 7 if metadata_only else 1,None,3,0x02200000,None)
 if h==c.c_void_p(-1).value:raise Refused("open_failed")
 try:
  i=info(h)
  if i.attrs&0x400:raise Refused("reparse_refused")
  if bool(i.attrs&0x10)!=is_dir or not is_dir and i.links!=1:raise Refused("non_regular_or_link")
  buf=c.create_unicode_buffer(32768);n=Final(h,buf,len(buf),0)
  if not 0<n<len(buf) or os.path.normcase(buf.value)!=os.path.normcase("\\\\?\\"+str(path)):raise Refused("path_identity_mismatch")
  return h
 except BaseException:Close(h);raise

def approved_root(raw):
 p=Path(raw)
 if not p.is_absolute() or not re.fullmatch(r"[a-zA-Z]:",p.drive) or ".." in p.parts or p==Path(p.anchor):
  raise Refused("local_folder_required")
 # 检查每级父目录，防止穿过上游junction；不自动resolve跟随链接。
 p=Path(os.path.abspath(p))
 for parent in reversed((p,*p.parents[:-1])):
  h=open_checked(parent,True);Close(h)
 return p

class PinnedFiles:
 """短期快照：仅固定顶层只读句柄；有界UTF8或静态DOCX正文，不执行文档。"""
 def __init__(self,root,ocr_names=(),ocr_cache=None,pdf_grant=None,pdf_cache=None,guard=None,*,xlsx_grant=None,pptx_grant=None,csv_grant=None):
  guard=guard or (lambda:None);guard()
  if pdf_grant is not None and not pdfocr.grant_ok(pdf_grant):raise Refused('pdf_explicit_scope')
  if pdf_cache is not None and (not isinstance(pdf_cache,dict) or pdf_cache.get('grant')!=pdf_grant):raise Refused('pdf_cache_scope')
  self.pdf_grant=pdf_grant;self.pdf_witness=None
  if xlsx_grant is not None and not xlsx.grant_ok(xlsx_grant):raise Refused('xlsx_explicit_scope')
  self.xlsx_grant=dict(xlsx_grant) if xlsx_grant is not None else None;self.xlsx_source=None
  if pptx_grant is not None and not pptx.grant_ok(pptx_grant):raise Refused("pptx_explicit_scope")
  self.pptx_grant=dict(pptx_grant) if pptx_grant is not None else None;self.pptx_seen=False
  if csv_grant is not None and not csv_data.grant_ok(csv_grant):raise Refused("csv_explicit_scope")
  self.csv_grant=dict(csv_grant) if csv_grant is not None else None;self.csv_seen=False
  if not isinstance(ocr_names,(tuple,list)) or len(ocr_names)>1 or any(not ocr.basename(n) for n in ocr_names):raise Refused('ocr_explicit_filename_required')
  if ocr_cache is not None and set(ocr_cache)!=set(ocr_names):raise Refused('ocr_cache_scope')
  self.ocr_names=tuple(ocr_names);self.ocr_images={}
  self.root=approved_root(root);self.dir=None;self.handles={};self.sources={};self.closed=False
  try:
   self.dir=open_checked(self.root,True);self.root_identity=identity(self.dir);self.stamp=self._stamp()
   names=self.stamp[1]
   if len(names)>32:raise Refused("too_many_entries")
   self.skipped=0;self.unsupported=[];total=0
   for name in names:
    guard()
    path=self.root/name
    stat=path.lstat()
    if stat.st_file_attributes&0x400:raise Refused("reparse_refused")
    suffix=path.suffix.lower()
    image_allowed=suffix=='.png' and name in self.ocr_names
    pdf_allowed=suffix=='.pdf' and self.pdf_grant is not None and name==self.pdf_grant['name']
    xlsx_allowed=suffix=='.xlsx' and self.xlsx_grant is not None and name==self.xlsx_grant['name']
    pptx_allowed=suffix==".pptx" and self.pptx_grant is not None and name==self.pptx_grant["name"]
    csv_allowed=suffix==".csv" and self.csv_grant is not None and name==self.csv_grant["name"]
    if csv_allowed and not path.is_file():raise Refused("csv_non_regular")
    if pptx_allowed and not path.is_file():raise Refused("pptx_non_regular")
    if xlsx_allowed and not path.is_file():raise Refused('xlsx_non_regular')
    if pdf_allowed and not path.is_file():raise Refused('pdf_non_regular')
    if image_allowed and not path.is_file():raise Refused('ocr_non_regular')
    if (suffix not in (".txt",".md",".docx") and not image_allowed and not pdf_allowed and not xlsx_allowed and not pptx_allowed and not csv_allowed) or not path.is_file():
     reason=("subdirectory_not_read" if not path.is_file() else
             ('pdf_ocr_not_approved' if self.pdf_grant else "pdf_parser_unavailable") if suffix==".pdf" else
             "active_document_refused" if suffix in (".docm",".dotm",".doc") else 'image_ocr_not_approved' if suffix=='.png' and self.ocr_names else "unsupported_format")
     self.unsupported.append({"file":name,"reason":reason});self.skipped+=1;continue
    h=open_checked(path)
    try:
     instance=identity(h);fd=msvcrt.open_osfhandle(h,os.O_RDONLY|os.O_BINARY);h=None
     f=os.fdopen(fd,"rb",buffering=0);self.handles[name]=f
     limit=pdfocr.PDF_LIMIT if pdf_allowed else ocr.PNG_LIMIT if image_allowed else xlsx.XLSX_LIMIT if xlsx_allowed else pptx.PPTX_LIMIT if pptx_allowed else csv_data.CSV_LIMIT if csv_allowed else docs.DOCX_LIMIT if suffix==".docx" else docs.TXT_LIMIT
     raw=f.read(limit+1)
     guard()
     total+=len(raw)
     if len(raw)>limit or total>docs.TOTAL_LIMIT:raise Refused("project_byte_bound")
     if pdf_allowed:
      try:
       raw_sha=digest(raw)
       if pdf_cache is None:observation=pdfocr.capture(raw,self.pdf_grant)
       else:
        if pdf_cache['sha256']!=raw_sha or pdf_cache['instance']!=instance:raise Refused('pdf_changed_reapprove')
        observation=pdfocr.clean(raw,self.pdf_grant,pdf_cache['observation'])
       self.pdf_witness={'grant':self.pdf_grant,'sha256':raw_sha,'instance':instance,'observation':observation}
      except pdfocr.Refused as e:raise Refused(str(e)) from None
      text='';segments=[]
     elif image_allowed:
      try:
       raw_sha=digest(raw)
       if ocr_cache is None:observation=ocr.capture(raw)
       else:
        old=ocr_cache[name]
        if old['sha256']!=raw_sha or old['instance']!=instance:raise Refused('ocr_image_changed_reapprove')
        observation=ocr.clean(raw,old['observation'])
       self.ocr_images[name]={'sha256':raw_sha,'instance':instance,'observation':observation}
      except ocr.Refused as e:raise Refused(str(e)) from None
      text='';segments=[]
     elif xlsx_allowed:
      try:sheet=xlsx.read(raw,self.xlsx_grant)
      except docs.ParseRefused as e:raise Refused(str(e)) from None
      self.xlsx_source={"file":name,"sheet":sheet["sheet"],"literalCells":len(sheet["cells"]),
                        "omittedFormulas":sheet["omittedFormulas"],"omittedErrors":sheet["omittedErrors"]}
      text="";segments=[]
     elif csv_allowed:
      try:cells=csv_data.read(raw,self.csv_grant)
      except docs.ParseRefused as e:raise Refused(str(e)) from None
      self.csv_seen=True;text="";segments=[]
     elif pptx_allowed:
      try:segments=pptx.read(raw,self.pptx_grant)
      except docs.ParseRefused as e:raise Refused(str(e)) from None
      self.pptx_seen=True;text=""
     elif suffix==".docx":
      try:segments=docs.docx_segments(raw)
      except docs.ParseRefused as e:raise Refused(str(e)) from None
      text=""
     else:
      if any(x<32 and x not in (9,10,13) for x in raw):raise Refused("bounded_utf8_required")
      try:text=raw.decode("utf-8-sig")
      except UnicodeError:raise Refused("bounded_utf8_required") from None
      segments=[("line",i,value) for i,value in enumerate(text.splitlines(),1)]
     self.sources[name]={"instance":instance,"sha256":digest(raw),"text":text,"segments":segments}
     if image_allowed:self.sources[name]['ocr']=self.ocr_images[name]['observation']
     if pdf_allowed:self.sources[name]['pdf_ocr']=self.pdf_witness['observation']
     if xlsx_allowed:self.sources[name]['xlsx']=sheet
     if csv_allowed:self.sources[name]['csv']=cells
    finally:
     if h is not None:Close(h)
   guard()
   if set(self.ocr_names)!=set(self.ocr_images):raise Refused('ocr_image_missing_reapprove')
   if self.pdf_grant is not None and self.pdf_witness is None:raise Refused('pdf_missing_reapprove')
   if self.xlsx_grant is not None and self.xlsx_source is None:raise Refused('xlsx_missing_reapprove')
   if self.pptx_grant is not None and not self.pptx_seen:raise Refused("pptx_missing_reapprove")
   if self.csv_grant is not None and not self.csv_seen:raise Refused("csv_missing_reapprove")
   if self._stamp()!=self.stamp:raise Refused("directory_changed")
   if not self.sources:raise Refused("no_supported_text")
  except BaseException:self.close();raise
 def _stamp(self):
  return self.root.stat().st_mtime_ns,tuple(sorted(os.listdir(self.root)))
 def current(self):
  try:return not self.closed and self._stamp()==self.stamp
  except OSError:return False
 def manifest(self):
  result={"root_instance":self.root_identity,"entries":list(self.stamp[1]),"skipped":self.skipped,
          "files":[[name,x["instance"],x["sha256"]] for name,x in sorted(self.sources.items())]}
  if self.ocr_images:result['ocr_images']=self.ocr_images
  if self.pdf_witness:result['pdf_ocr']=self.pdf_witness
  if self.xlsx_grant:result['xlsx_grant']=self.xlsx_grant;result['xlsx_source']=self.xlsx_source
  if self.pptx_grant:result["pptx_grant"]=self.pptx_grant
  if self.csv_grant:result["csv_grant"]=self.csv_grant
  return result
 def close(self):
  self.closed=True
  for f in self.handles.values():f.close()
  self.handles.clear()
  if self.dir:Close(self.dir);self.dir=None

