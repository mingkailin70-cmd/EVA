"""Explicit, bounded classic static PDF pages rendered by installed WinRT, OCR only."""
from pathlib import Path
from tempfile import TemporaryDirectory
import hashlib,json,math,re,subprocess
import image_ocr
PDF_LIMIT=4*1024*1024
ENGINE_SHA="f1a040c05a61f38f60494630cc68e438225d1986d3c558924d8743401c22f408"
MEMORY_LIMIT=536870912
class Refused(ValueError):pass
def sha(raw):return hashlib.sha256(raw).hexdigest()
def grant_ok(value):
    if not isinstance(value,dict) or set(value)!={"name","first","last"}:return False
    n=value["name"];a=value["first"];b=value["last"]
    return isinstance(n,str) and 1<=len(n)<=120 and Path(n).name==n and not any(c in n for c in "\\/:\0") and not any(ord(c)<32 for c in n) and n.lower().endswith(".pdf") and type(a) is int and type(b) is int and 1<=a<=b<=32 and b-a+1<=3
FORBIDDEN=set(b"javascript js openaction aa a action launch uri gotoe gotor submitform importdata richmedia rendition movie sound embeddedfile embeddedfiles filespec fileattachment acroform xfa annots annot encrypt objstm xref xrefstm prev collection metadata f ffilter fdecodeparms 3d u3d jbig2decode jpxdecode".split())
def static_pdf(raw):
    """Conservative classic xref subset, not a general sanitizer or PDF interpreter."""
    if not isinstance(raw,bytes) or not 64<=len(raw)<=PDF_LIMIT or not re.match(rb"%PDF-1\.[0-7](?:\r\n|\r|\n)",raw):raise Refused("pdf_static_size_header")
    last=re.search(rb"startxref\s+(\d{1,12})\s+%%EOF\s*\Z",raw)
    if not last or raw.count(b"startxref")!=1 or raw.count(b"%%EOF")!=1:raise Refused("pdf_classic_only")
    idx=int(last.group(1))
    if idx<8 or idx>=last.start() or raw[idx:idx+4]!=b"xref":raise Refused("pdf_classic_xref_required")
    trailer=raw.find(b"trailer",idx+4,last.start())
    if trailer<0:raise Refused("pdf_trailer_missing")
    tail=raw[trailer:last.start()]
    if not re.search(rb"/Root\s+\d+\s+\d+\s+R\b",tail):raise Refused("pdf_root_missing")
    # Conservative raw PDF name scan, including #xx escaped names. Object streams
    # and encryption are refused, so this is deliberately a limited static subset.
    for token in re.findall(rb"/([^\x00\t\n\f\r ()<>\[\]{}/%]+)",raw):
        if len(token)>256:continue
        decoded=re.sub(rb"#([0-9A-Fa-f]{2})",lambda m:bytes([int(m.group(1),16)]),token).lower()
        if decoded in FORBIDDEN:raise Refused("pdf_active_or_unsupported_feature")
    rows=[x.strip() for x in raw[idx+4:trailer].splitlines() if x.strip()]
    i=0;objects={};seen=set()
    while i<len(rows):
        hit=re.fullmatch(rb"(\d{1,8})\s+(\d{1,8})",rows[i]);i+=1
        if not hit:raise Refused("pdf_xref_structure")
        first,count=map(int,hit.groups())
        if first+count>128 or count<1 or i+count>len(rows):raise Refused("pdf_object_bound")
        for k in range(count):
            entry=re.fullmatch(rb"(\d{10})\s+(\d{5})\s+([nf])",rows[i+k])
            num=first+k
            if not entry or num in seen:raise Refused("pdf_xref_entry")
            seen.add(num)
            off,gen,typ=entry.groups()
            if typ==b"n":
                off=int(off);gen=int(gen)
                if off>=idx or not re.match(rb"%d\s+%d\s+obj\b"%(num,gen),raw[off:off+64]):raise Refused("pdf_xref_target")
                objects[num]=gen
        i+=count
    if not objects or len(objects)>127:raise Refused("pdf_object_bound")
    headers=[(int(a),int(b)) for a,b in re.findall(rb"(?m)^(\d{1,8})\s+(\d{1,5})\s+obj\b",raw[:idx])]
    if len(headers)!=len(objects) or set(headers)!=set(objects.items()):raise Refused("pdf_unindexed_or_duplicate_object")
    return True
def finite(x):return type(x) in (int,float) and math.isfinite(x)
def clean(raw,g,witness):
    static_pdf(raw)
    if not grant_ok(g):raise Refused("pdf_explicit_scope")
    if not isinstance(witness,dict) or witness.get("engine")!="Windows.Data.Pdf+Windows.Media.Ocr" or witness.get("language")!="zh-Hans-CN" or witness.get("confidenceAvailable") is not False or witness.get("first")!=g["first"] or witness.get("last")!=g["last"]:
        raise Refused("pdf_witness_invalid")
    count=witness.get("pageCount");peak=witness.get("peakProcessMemoryBytes")
    if type(count) is not int or not g["last"]<=count<=32 or witness.get("processMemoryLimitBytes")!=MEMORY_LIMIT or type(peak) is not int or not 0<peak<=MEMORY_LIMIT:raise Refused("pdf_resource_witness_invalid")
    pages=witness.get("pages")
    if not isinstance(pages,list) or [p.get("page") for p in pages if isinstance(p,dict)]!=list(range(g["first"],g["last"]+1)) or len(pages)!=g["last"]-g["first"]+1:raise Refused("pdf_page_witness_mismatch")
    out=[];pixels=0
    for p in pages:
        w,h=p.get("width"),p.get("height")
        if type(w) is not int or type(h) is not int or not (0<w<=2048 and 0<h<=2048 and w*h<=2100000):raise Refused("pdf_raster_bound")
        pixels+=w*h
        if pixels>6000000:raise Refused("pdf_total_raster_bound")
        pw,ph=p.get("pageWidth"),p.get("pageHeight")
        if not finite(pw) or not finite(ph) or not (32<=pw<=2000 and 32<=ph<=2000):raise Refused("pdf_page_size")
        rw,rh=p.get("requestedWidth"),p.get("requestedHeight")
        if type(rw) is not int or type(rh) is not int or not (0<rw<=1000 and 0<rh<=1000 and rw*rh<=900000):raise Refused("pdf_render_request_bound")
        rs=p.get("render_sha256");length=p.get("render_bytes")
        if not isinstance(rs,str) or not re.fullmatch("[0-9a-f]{64}",rs) or type(length) is not int or not 0<length<=8*1024*1024:raise Refused("pdf_render_witness")
        lines=p.get("lines")
        if type(lines) is list and not lines:
            # PDF 单页可能真实未识别文字；严格接受封存引擎或原规范缓存的空页见证，不生成引用。
            fields={"page","pageWidth","pageHeight","requestedWidth","requestedHeight","width","height","render_sha256","render_bytes","lines"}
            cached={"engine":"Windows.Data.Pdf+Windows.Media.Ocr","language":"zh-Hans-CN","confidenceAvailable":False,"uncertainty":"machine_read_unreviewed"}
            top={"engine","language","confidenceAvailable","first","last","pageCount","processMemoryLimitBytes","peakProcessMemoryBytes","totalPixels","pages"}
            if (type(p.get("page")) is not int or set(witness)!=top or
                (set(p)!=fields and (set(p)!=fields|cached.keys() or any(p[k]!=v for k,v in cached.items())))):
                raise Refused("pdf_empty_page_witness_invalid")
            obs=dict(cached,width=w,height=h,lines=[])
        else:
            try:obs=image_ocr.clean_lines({"engine":"Windows.Media.Ocr","language":"zh-Hans-CN","confidenceAvailable":False,"width":w,"height":h,"lines":lines},w,h)
            except image_ocr.Refused as e:raise Refused(str(e)) from None
        obs.update(page=p["page"],pageWidth=pw,pageHeight=ph,requestedWidth=rw,requestedHeight=rh,render_sha256=rs,render_bytes=length,engine="Windows.Data.Pdf+Windows.Media.Ocr")
        out.append(obs)
    if witness.get("totalPixels")!=pixels:raise Refused("pdf_pixels_mismatch")
    if not any(p["lines"] for p in out):raise Refused("ocr_no_text_or_line_bound")
    return {"engine":"Windows.Data.Pdf+Windows.Media.Ocr","language":"zh-Hans-CN","confidenceAvailable":False,"pageCount":count,"first":g["first"],"last":g["last"],"processMemoryLimitBytes":MEMORY_LIMIT,"peakProcessMemoryBytes":peak,"totalPixels":pixels,"pages":out}
def capture(raw,g):
    if not grant_ok(g):raise Refused("pdf_explicit_scope")
    static_pdf(raw)
    exe=Path(__file__).resolve().with_name("PdfOcrWin.exe")
    if not exe.is_file() or exe.stat().st_size>100000 or sha(exe.read_bytes())!=ENGINE_SHA:raise Refused("pdf_component_unavailable")
    with TemporaryDirectory(prefix="eva-pdf-ocr-input-") as d:
        path=Path(d)/"approved.pdf";path.write_bytes(raw)
        try:p=subprocess.run([str(exe),str(path),str(g["first"]),str(g["last"])],capture_output=True,timeout=15,check=True,creationflags=getattr(subprocess,"CREATE_NO_WINDOW",0))
        except (OSError,subprocess.SubprocessError):raise Refused("pdf_component_failed") from None
        if len(p.stdout)>1024000:raise Refused("pdf_output_bound")
        try:out=json.loads(p.stdout.decode("utf8"))
        except (ValueError,UnicodeError):raise Refused("pdf_output_invalid") from None
        return clean(raw,g,out)
