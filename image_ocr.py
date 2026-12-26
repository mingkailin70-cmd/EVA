"""Static OCR of explicitly registered own PNG bytes, using installed Windows OCR."""
from pathlib import Path
from tempfile import TemporaryDirectory
import hashlib,json,math,re,struct,subprocess,zlib
PNG_LIMIT=2*1024*1024
ENGINE_SHA="d3ff0688cc9e6ae5da973742286be259a1ba5903c0047d2214ababbb51091022"
class Refused(ValueError):pass
def sha(raw):return hashlib.sha256(raw).hexdigest()
def basename(name):
    return isinstance(name,str) and 1<=len(name)<=120 and Path(name).name==name and not any(c in name for c in "\\/:\0") and not any(ord(c)<32 for c in name) and name.lower().endswith(".png")
def png_size(raw):
    if not isinstance(raw,bytes) or not 45<=len(raw)<=PNG_LIMIT or raw[:8]!=b"\x89PNG\r\n\x1a\n":raise Refused("invalid_static_png")
    p=8;nchunks=0;size=None;idat=False;ended=False
    while p<len(raw):
        if p+12>len(raw):raise Refused("truncated_png")
        n,kind=struct.unpack_from(">I4s",raw,p);end=p+12+n
        if end>len(raw) or nchunks>=256:raise Refused("png_chunk_bound")
        data=raw[p+8:p+8+n]
        if zlib.crc32(kind+data)!=struct.unpack_from(">I",raw,p+8+n)[0]:raise Refused("png_crc")
        nchunks+=1
        if kind==b"IHDR":
            if size or nchunks!=1 or n!=13:raise Refused("png_ihdr")
            w,h,depth,color,comp,fil,interlace=struct.unpack(">IIBBBBB",data)
            if not (0<w<=2048 and 0<h<=2048 and w*h<=2100000 and depth==8 and color in (0,2,6) and comp==fil==interlace==0):raise Refused("png_dimensions_or_format")
            size=(w,h)
        elif kind==b"IDAT":idat=True
        elif kind==b"IEND":
            if n or end!=len(raw) or not idat:raise Refused("png_iend")
            ended=True
        elif kind not in (b"sRGB",b"gAMA",b"pHYs",b"cHRM",b"tRNS"):
            raise Refused("png_metadata_or_active_format_refused")
        p=end
    if not size or not ended:raise Refused("png_incomplete")
    return size
def compact(s):
    return re.sub(r"(?<=[\u3400-\u9fff0-9])\s+(?=[\u3400-\u9fff0-9])","",s)
def clean(raw,witness):
    w,h=png_size(raw)
    return clean_lines(witness,w,h)
def clean_lines(witness,w,h):
    if not isinstance(witness,dict) or witness.get("engine")!="Windows.Media.Ocr" or witness.get("language")!="zh-Hans-CN" or witness.get("confidenceAvailable") is not False or (witness.get("width"),witness.get("height"))!=(w,h):
        raise Refused("ocr_witness_invalid")
    lines=witness.get("lines")
    if not isinstance(lines,list) or not 1<=len(lines)<=64:raise Refused("ocr_no_text_or_line_bound")
    out=[]
    for l in lines:
        if not isinstance(l,dict) or not isinstance(l.get("text"),str) or not 1<=len(l["text"])<=256 or any(ord(c)<32 for c in l["text"]):raise Refused("ocr_line_bound")
        words=l.get("words")
        if not isinstance(words,list) or not 1<=len(words)<=64:raise Refused("ocr_word_bound")
        ws=[]
        for word in words:
            if not isinstance(word,dict) or not isinstance(word.get("text"),str) or not 1<=len(word["text"])<=64:raise Refused("ocr_word_invalid")
            box=word.get("box")
            if not isinstance(box,list) or len(box)!=4 or any(type(x) not in (int,float) or not math.isfinite(x) for x in box):raise Refused("ocr_box_invalid")
            x,y,bw,bh=box
            if not (x>=0 and y>=0 and bw>0 and bh>0 and x+bw<=w and y+bh<=h):raise Refused("ocr_box_outside")
            ws.append({"text":word["text"],"box":[x,y,bw,bh]})
        x=min(q["box"][0] for q in ws);y=min(q["box"][1] for q in ws)
        right=max(q["box"][0]+q["box"][2] for q in ws);bottom=max(q["box"][1]+q["box"][3] for q in ws)
        out.append({"text":l["text"],"words":ws,"box":[x,y,right-x,bottom-y]})
    return {"engine":"Windows.Media.Ocr","language":"zh-Hans-CN","width":w,"height":h,"confidenceAvailable":False,"uncertainty":"machine_read_unreviewed","lines":out}
def capture(raw):
    png_size(raw)
    exe=Path(__file__).resolve().with_name("OcrWin.exe")
    if not exe.is_file() or sha(exe.read_bytes())!=ENGINE_SHA:raise Refused("ocr_component_unavailable")
    with TemporaryDirectory(prefix="eva-ocr-input-") as d:
        path=Path(d)/"approved.png";path.write_bytes(raw)
        try:p=subprocess.run([str(exe),str(path)],capture_output=True,timeout=10,check=True,creationflags=getattr(subprocess,"CREATE_NO_WINDOW",0))
        except (OSError,subprocess.SubprocessError) as e:raise Refused("ocr_component_failed") from None
        if len(p.stdout)>512000:raise Refused("ocr_output_bound")
        try:decoded=json.loads(p.stdout.decode("utf8"))
        except (UnicodeError,ValueError):raise Refused("ocr_output_invalid") from None
        return clean(raw,decoded)
