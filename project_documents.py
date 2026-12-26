"""Bounded static project documents. No Office, macros, network or extracted zip files."""
import io, zipfile, xml.etree.ElementTree as ET
from pathlib import PurePosixPath
import hashlib,unicodedata,json
import image_ocr as ocr

TXT_LIMIT=16384
DOCX_LIMIT=1024*1024
TOTAL_LIMIT=4*1024*1024
XML_LIMIT=512*1024
MAX_ZIP_ENTRIES=128
MAX_ZIP_TOTAL=4*1024*1024
MAX_DOC_CHARS=24000
MAX_PASSAGES=256
CHUNK=320
OVERLAP=40
MAX_RESULTS=8
W="{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
CT="{http://schemas.openxmlformats.org/package/2006/content-types}"
DOCX_TYPE="application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"

class ParseRefused(ValueError):pass


def sha(raw):return hashlib.sha256(raw).hexdigest()


def xml(data):
    if not 0<len(data)<=XML_LIMIT:raise ParseRefused("xml_bound")
    try:text=data.decode("utf-8-sig")
    except UnicodeError:raise ParseRefused("xml_utf8_required") from None
    if any(s in text.upper() for s in ("<!DOCTYPE","<!ENTITY")):raise ParseRefused("xml_dtd_refused")
    try:return ET.fromstring(text)
    except ET.ParseError:raise ParseRefused("invalid_xml") from None


def docx_segments(raw):
    if not 0<len(raw)<=DOCX_LIMIT:raise ParseRefused("docx_size_bound")
    try:
        with zipfile.ZipFile(io.BytesIO(raw)) as z:
            entries=z.infolist()
            if not 0<len(entries)<=MAX_ZIP_ENTRIES:raise ParseRefused("docx_entry_bound")
            seen=set();total=0
            for item in entries:
                name=item.filename;canon=PurePosixPath(name)
                if (name in seen or not name or item.orig_filename!=name or canon.is_absolute() or ".." in canon.parts
                        or "\\" in name or ":" in name or any(ord(c)<32 for c in name)
                        or str(canon)!=name.rstrip("/") or item.flag_bits&1
                        or (item.external_attr>>16)&0o170000==0o120000):
                    raise ParseRefused("unsafe_docx_package")
                seen.add(name);total+=item.file_size
                low=name.casefold()
                if total>MAX_ZIP_TOTAL or item.file_size>MAX_ZIP_TOTAL or item.file_size>max(item.compress_size,1)*100:
                    raise ParseRefused("docx_decompression_bound")
                if ("vbaproject" in low or low.startswith(("word/embeddings/","word/activex/"))
                        or low.endswith((".bin",".exe",".dll",".js"))):
                    raise ParseRefused("active_docx_package")
            def read_xml(name):
                info=z.getinfo(name)
                if info.file_size>XML_LIMIT:raise ParseRefused("xml_bound")
                with z.open(info) as f:
                    data=f.read(XML_LIMIT+1)
                if len(data)!=info.file_size:raise ParseRefused("xml_incomplete")
                return xml(data)
            types=read_xml("[Content_Types].xml")
            if types.tag!=CT+"Types" or not any(e.tag==CT+"Override" and e.get("PartName")=="/word/document.xml"
                    and e.get("ContentType")==DOCX_TYPE for e in types):
                raise ParseRefused("docx_content_type")
            if any("macroenabled" in (e.get("ContentType") or "").casefold() or
                   "vba" in (e.get("ContentType") or "").casefold() for e in types):
                raise ParseRefused("macro_refused")
            document=read_xml("word/document.xml")
    except (zipfile.BadZipFile,KeyError,RuntimeError,NotImplementedError,ValueError,OSError) as exc:
        if isinstance(exc,ParseRefused):raise
        raise ParseRefused("invalid_docx") from None
    if document.tag!=W+"document":raise ParseRefused("invalid_document")
    body=document.find(W+"body")
    if body is None:raise ParseRefused("missing_document_body")
    # Ignore relationship targets entirely. No images, fields, hyperlinks or external references are fetched.
    if any(e.tag in {W+name for name in ("object","altChunk","control","ins","del","moveFrom","moveTo")}
           for e in body.iter()):
        raise ParseRefused("active_or_unreviewed_docx_body")
    paragraphs=list(body.iter(W+"p"))
    if len(paragraphs)>256:raise ParseRefused("docx_paragraph_bound")
    segments=[];count=0
    for number,p in enumerate(paragraphs,1):
        if sum(1 for _ in p.iter(W+"p"))!=1:raise ParseRefused("nested_docx_paragraph")
        text="".join((e.text or "") if e.tag==W+"t" else
                     "\t" if e.tag==W+"tab" else "\n" if e.tag==W+"br" else "" for e in p.iter())
        count+=len(text)
        if count>MAX_DOC_CHARS:raise ParseRefused("docx_text_bound")
        if text.strip():segments.append(("paragraph",number,text))
    if not segments:raise ParseRefused("docx_no_body_text")
    return segments


def passages(project,generation,pin):
    result=[]
    for name,x in sorted(pin.sources.items()):
        fid=sha((project+"\0"+name).encode())[:24]
        if 'pdf_ocr' in x:
            for page in x['pdf_ocr']['pages']:
                for number,line in enumerate(page['lines'],1):
                    quote=line['text'];meta=dict(engine=page['engine'],language=page['language'],width=page['width'],height=page['height'],box=line['box'],words=line['words'],confidence=None,uncertainty=page['uncertainty'],search_text=ocr.compact(quote),page=page['page'],pageWidth=page['pageWidth'],pageHeight=page['pageHeight'],render_sha256=page['render_sha256'])
                    ref=sha("\0".join((project,generation,fid,x['instance'],x['sha256'],'pdf_ocr_line',str(page['page']),str(number),quote,json.dumps(meta,ensure_ascii=False,sort_keys=True))).encode())
                    result.append(dict(ref=ref,file=name,file_id=fid,content_sha256=x['sha256'],locator='pdf_ocr_line',page=page['page'],number=number,start=1,end=len(quote),quote=quote,ocr=meta))
                    if len(result)>MAX_PASSAGES:raise ParseRefused('project_passage_bound')
            continue
        if 'ocr' in x:
            obs=x['ocr']
            for number,line in enumerate(obs['lines'],1):
                quote=line['text'];meta=dict(engine=obs['engine'],language=obs['language'],width=obs['width'],height=obs['height'],box=line['box'],words=line['words'],confidence=None,uncertainty=obs['uncertainty'],search_text=ocr.compact(quote))
                ref=sha("\0".join((project,generation,fid,x['instance'],x['sha256'],'ocr_line',str(number),quote,json.dumps(meta,ensure_ascii=False,sort_keys=True))).encode())
                result.append(dict(ref=ref,file=name,file_id=fid,content_sha256=x['sha256'],locator='ocr_line',number=number,start=1,end=len(quote),quote=quote,ocr=meta))
                if len(result)>MAX_PASSAGES:raise ParseRefused('project_passage_bound')
            continue
        for kind,number,text in x["segments"]:
            if not text.strip():continue
            for start in range(0,len(text),CHUNK-OVERLAP):
                quote=text[start:start+CHUNK]
                if not quote.strip():continue
                ref=sha("\0".join((project,generation,fid,x["instance"],x["sha256"],kind,str(number),str(start),quote)).encode())
                result.append(dict(ref=ref,file=name,file_id=fid,content_sha256=x["sha256"],
                     locator=kind,number=number,start=start+1,end=start+len(quote),quote=quote))
                if len(result)>MAX_PASSAGES:raise ParseRefused("project_passage_bound")
                if start+CHUNK>=len(text):break
    if not result:raise ParseRefused("no_indexable_text")
    return result


def key(value):return unicodedata.normalize("NFKC",value).casefold()


def terms(query):
    if not isinstance(query,str) or not 1<=len(query.strip())<=80 or any(ord(c)<32 for c in query):
        raise ParseRefused("keyword_bound")
    words=list(dict.fromkeys(key(x) for x in query.split()))
    if not 1<=len(words)<=6 or any(not 1<=len(word)<=40 for word in words):
        raise ParseRefused("keyword_bound")
    return words


def search(rows,query):
    words=terms(query)
    matches=[]
    for row in rows:
        content=key(row.get('ocr',{}).get('search_text',row["quote"]))
        if all(w in content for w in words):
            score=sum(min(content.count(w),8) for w in words)
            matches.append((score,row))
    matches.sort(key=lambda x:(-x[0],x[1]["file"],x[1].get('page',0),x[1]["number"],x[1]["start"]))
    found=[];counts={}
    for _,row in matches:
        n=counts.get(row["file"],0)
        if n>=3:continue
        counts[row["file"]]=n+1;found.append(row)
        if len(found)==MAX_RESULTS:break
    return {"items":found,"matchedPassages":len(matches),"matchedFiles":len({row["file"] for _,row in matches}),
            "truncated":len(found)<len(matches),"method":"lexical_and"}
