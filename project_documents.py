"""Bounded static project documents. No Office, macros, network or extracted zip files."""
import io, zipfile, xml.etree.ElementTree as ET
from pathlib import PurePosixPath
import hashlib,unicodedata,json
import re
from decimal import Decimal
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


def refuse_hidden_docx(root):
    # 静态提取无法可靠求解隐藏属性的样式继承；存在有效隐藏声明就拒绝本文件。
    tags={W+name for name in ("vanish","webHidden","specVanish")}
    if any(node.tag in tags and node.get(W+"val","true") not in ("0","false","off")
           for node in root.iter()):
        raise ParseRefused("hidden_docx_text")


def plain_table_paragraphs(table, *, single=False):
    # 仅允许普通矩形表，等宽或逐列宽度明示且匹配。坐标始终是XML位置，不推算合并或屏幕单元格。
    def tags(node, names):return all(x.tag in {W+n for n in names} for x in node)
    if not tags(table,("tblPr","tblGrid","tr")):return set()
    unsupported={W+n for n in ("tbl","gridSpan","hMerge","vMerge","cellMerge","gridBefore","gridAfter",
                               "tblPrChange","trPrChange","tcPrChange","pPrChange","rPrChange","drawing","pict","hyperlink")}
    if any(x is not table and x.tag in unsupported for x in table.iter()):return set()
    grids=table.findall(W+"tblGrid");rows=table.findall(W+"tr")
    if len(grids)!=1 or not rows or not tags(grids[0],("gridCol",)):return set()
    widths=[x.get(W+"w","") for x in grids[0]]
    if not widths or any(not re.fullmatch(r"[1-9][0-9]{0,5}",w) for w in widths):return set()
    nonuniform=len(set(widths))!=1
    # 不等宽仅接受每列明示正值及逐格精确匹配，仍只定位 XML 物理单元格。
    if nonuniform and any(len(col) or set(col.attrib)!={W+"w"} for col in grids[0]):return set()
    items=set()
    for row in rows:
        if not tags(row,("trPr","tc")):return set()
        for prop in row.findall(W+"trPr"):
            if not tags(prop,("trHeight","cantSplit","tblHeader","jc")):return set()
        cells=row.findall(W+"tc")
        if len(cells)!=len(widths):return set()
        for column,cell in enumerate(cells):
            if not tags(cell,("tcPr","p")):return set()
            props=cell.findall(W+"tcPr")
            if nonuniform and (len(props)!=1 or len(props[0].findall(W+"tcW"))!=1):return set()
            for prop in props:
                if not tags(prop,("tcW","tcBorders","shd","tcMar","vAlign","noWrap")):return set()
                for width in prop.findall(W+"tcW"):
                    if width.get(W+"type")!="dxa" or width.get(W+"w")!=widths[column]:return set()
                    if nonuniform and (len(width) or set(width.attrib)!={W+"type",W+"w"}):return set()
            paragraphs=cell.findall(W+"p")
            if not paragraphs or (single and len(paragraphs)!=1):return set()
            for p in paragraphs:
                if not tags(p,("pPr","r")):return set()
                if any(not tags(run,("rPr","t","tab","br")) for run in p.findall(W+"r")):return set()
                # 不把属性子树或未知包装的文字当作原始单元格正文。
                props=p.findall(W+"pPr")+[x for run in p.findall(W+"r") for x in run.findall(W+"rPr")]
                if any(x.tag in {W+n for n in ("p","r","t","tab","br")} for prop in props for x in prop.iter()):return set()
                items.add(p)
    return items


def docx_segments(raw, *, literal_only=False, literal_tables=False, single=False, table_selection=None):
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
            # 仅检查标准本地样式部件，不跟随任意关系目标或读取其他文档。
            styles=("word/styles.xml","word/stylesWithEffects.xml")
            if "word/_rels/document.xml.rels" in seen:
                relationships=read_xml("word/_rels/document.xml.rels")
                for rel in relationships:
                    kind=(rel.get("Type") or "").rsplit("/",1)[-1]
                    if kind not in ("styles","stylesWithEffects"):continue
                    target="word/"+kind+".xml"
                    if (rel.get("Target") not in (kind+".xml","/"+target)
                            or rel.get("TargetMode","Internal")!="Internal" or target not in seen):
                        raise ParseRefused("hidden_docx_style_scope")
            for name in styles:
                if name in seen:refuse_hidden_docx(read_xml(name))
            refuse_hidden_docx(document)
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
    # Export requires literal body text, never a cached field result.
    if literal_only and any(e.tag in {W+n for n in ("fldSimple","fldChar","instrText","sdt")}
                            for e in body.iter()):
        raise ParseRefused("docx_literal_export_required")
    paragraphs=list(body.iter(W+"p"))
    if len(paragraphs)>256:raise ParseRefused("docx_paragraph_bound")
    # 顶层表格的 XML 物理行、单元格；合并格非屏幕列号，嵌套/包装结构不猜位置。
    table_locations={}
    # 每棵表格子树只扫描一次，深层嵌套也不重复遍历。
    pending=[body]
    while pending:
        node=pending.pop()
        if node.tag==W+"tbl":
            table_locations.update((p,"docx_table_unmapped_paragraph") for p in node.iter(W+"p"))
        else:
            pending.extend(node)
    for t,table in enumerate(body.findall(W+"tbl"),1):
        for r,row in enumerate(table.findall(W+"tr"),1):
            for c,cell in enumerate(row.findall(W+"tc"),1):
                for n,p in enumerate(cell.findall(W+"p"),1):
                    table_locations[p]=f"docx_table_{t}_{r}_{c}_{n}"
    direct=set(body.findall(W+"p"))
    if table_selection is not None:
        # 仅接受明确指定的普通表格行列，拒绝无法定位的表格。
        if not (literal_only and literal_tables and single and type(table_selection) is tuple
                and len(table_selection)==5 and all(type(n) is int for n in table_selection)):
            raise ParseRefused("word_table_scope")
        table_no,key_col,val_col,first,last=table_selection
        tables=body.findall(W+"tbl")
        if not (1<=table_no<=len(tables) and 1<=key_col<=32 and 1<=val_col<=32
                and key_col!=val_col and 1<=first<=last<=128 and last-first<32):
            raise ParseRefused("word_table_scope")
        table=tables[table_no-1]
        allowed=plain_table_paragraphs(table,single=True)
        if not allowed:raise ParseRefused("word_table_ambiguous")
        rows=table.findall(W+"tr")
        if last>len(rows) or max(key_col,val_col)>len(rows[0].findall(W+"tc")):
            raise ParseRefused("word_table_scope")
        direct={p for r in rows[first-1:last] for c in (key_col,val_col)
                for p in r.findall(W+"tc")[c-1].findall(W+"p")}
        if not direct<=allowed:raise ParseRefused("word_table_ambiguous")
    elif literal_only and literal_tables:
        for table in body.findall(W+"tbl"):direct.update(plain_table_paragraphs(table, single=single))
    segments=[];count=0
    for number,p in enumerate(paragraphs,1):
        if literal_only and p not in direct:continue
        if sum(1 for _ in p.iter(W+"p"))!=1:raise ParseRefused("nested_docx_paragraph")
        text="".join((e.text or "") if e.tag==W+"t" else
                     "\t" if e.tag==W+"tab" else "\n" if e.tag==W+"br" else "" for e in p.iter())
        count+=len(text)
        if count>MAX_DOC_CHARS:raise ParseRefused("docx_text_bound")
        if text.strip():segments.append((table_locations.get(p,"paragraph"),number,text))
    if not segments and table_selection is None:raise ParseRefused("docx_no_body_text")
    return segments


def passages(project,generation,pin):
    result=[]
    for name,x in sorted(pin.sources.items()):
        fid=sha((project+"\0"+name).encode())[:24]
        if 'csv' in x:
            for cell in x['csv']:
                quote=cell['quote'];row=cell['row'];col=cell['column']
                ref=sha("\0".join((project,generation,fid,x['instance'],x['sha256'],'csv_cell',str(row),str(col),quote)).encode())
                result.append(dict(ref=ref,file=name,file_id=fid,content_sha256=x['sha256'],locator='csv_cell',
                    row=row,column=col,valueType='literal_text',number=row,start=1,end=len(quote),quote=quote))
                if len(result)>MAX_PASSAGES:raise ParseRefused("project_passage_bound")
            continue
        if 'xlsx' in x:
            sheet=x['xlsx']['sheet']
            for cell in x['xlsx']['cells']:
                quote=cell['quote'];pos=cell['cell'];kind=cell['valueType']
                ref=sha("\0".join((project,generation,fid,x['instance'],x['sha256'],'xlsx_cell',sheet,pos,kind,quote)).encode())
                result.append(dict(ref=ref,file=name,file_id=fid,content_sha256=x['sha256'],locator='xlsx_cell',
                    sheet=sheet,cell=pos,valueType=kind,number=cell['row'],start=1,end=len(quote),quote=quote))
                if len(result)>MAX_PASSAGES:raise ParseRefused("project_passage_bound")
            continue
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
                location={"locator":kind}
                if kind.startswith("docx_table_") and kind!="docx_table_unmapped_paragraph":
                    t,r,c,n=map(int,kind.split("_")[2:])
                    location=dict(locator="docx_table_cell_paragraph",table=t,row=r,cell=c,cellParagraph=n)
                if (match:=re.fullmatch(r"pptx_slide_([1-9][0-9]*)_table_([1-9][0-9]*)_([1-9][0-9]*)_([1-9][0-9]*)_paragraph",kind)):
                    slide,t,r,c=map(int,match.groups())
                    location=dict(locator="pptx_table_cell_paragraph",slide=slide,table=t,row=r,cell=c)
                result.append(dict(ref=ref,file=name,file_id=fid,content_sha256=x["sha256"],
                     number=number,start=start+1,end=start+len(quote),quote=quote,**location))
                if len(result)>MAX_PASSAGES:raise ParseRefused("project_passage_bound")
                if start+CHUNK>=len(text):break
    if not result:raise ParseRefused("no_indexable_text")
    return result


def key(value):return unicodedata.normalize("NFKC",value).casefold()


# Explicit user syntax only: whitespace or listed punctuation separates terms.
# Quoted phrases retain their internal whitespace/punctuation; no language inference.
SEPARATORS=frozenset(",;，；、")
QUOTES={'"':'"', "'":"'", "“":"”", "‘":"’", "＂":"＂", "＇":"＇"}
QUOTE_MARKS=set(QUOTES)|set(QUOTES.values())
APOSTROPHES={"'","’","＇"}

def terms(query):
    if not isinstance(query,str) or not 1<=len(query.strip())<=80 or any(ord(c)<32 for c in query):
        raise ParseRefused("keyword_bound")
    tokens=[];i=0;pending=False
    while i<len(query):
        ch=query[i]
        if ch.isspace():i+=1;continue
        if ch in SEPARATORS:
            # Whitespace around an explicit separator is fine; missing items are not.
            if not tokens or pending:raise ParseRefused("keyword_bound")
            pending=True;i+=1;continue
        if ch in QUOTES:
            end=query.find(QUOTES[ch],i+1)
            if end<0:raise ParseRefused("keyword_bound")
            token=query[i+1:end].strip();i=end+1
            if not token or (i<len(query) and not query[i].isspace() and query[i] not in SEPARATORS):
                raise ParseRefused("keyword_bound")
            # Do not guess at nested/mismatched quote syntax; a word-internal
            # apostrophe still remains literal inside an explicit phrase.
            if any(mark in QUOTE_MARKS and not (mark in APOSTROPHES and 0<j<len(token)-1
                    and token[j-1].isalnum() and token[j+1].isalnum())
                    for j,mark in enumerate(token)):raise ParseRefused("keyword_bound")
        else:
            start=i
            while i<len(query) and not query[i].isspace() and query[i] not in SEPARATORS:
                mark=query[i]
                # Keep ordinary contractions/possessives as unquoted words, not syntax.
                if mark in QUOTE_MARKS and not (mark in APOSTROPHES and i>start and i+1<len(query)
                        and query[i-1].isalnum() and query[i+1].isalnum()):
                    raise ParseRefused("keyword_bound")
                i+=1
            token=query[start:i]
        tokens.append(key(token));pending=False
    if pending:raise ParseRefused("keyword_bound")
    words=list(dict.fromkeys(tokens))
    if not 1<=len(words)<=6 or any(not 1<=len(word)<=40 for word in words):
        raise ParseRefused("keyword_bound")
    return words


def source_version_counts(matched, shown):
    # 仅当前已授权检索的原始文件 SHA；不同字节版本不代表独立来源。
    digests=[r.get("content_sha256") for r in matched]
    if not digests or any(not isinstance(x,str) or len(x)!=64 or any(c not in "0123456789abcdef" for c in x) for x in digests):
        return {}
    return {"matchedContentVersions":len(set(digests)),
            "shownContentVersions":len({r["content_sha256"] for r in shown})}


def partial_term_evidence(words, partial):
    """Only literal, individually located evidence; never a complete match or export."""
    items={};terms_found=[]
    for word in words:
        candidates=[(score,row) for score,row,covered in partial if word in covered]
        if not candidates:continue
        _,row=min(candidates,key=lambda x:(-x[0],x[1]["file"],x[1].get("page",0),
                   x[1]["number"],x[1]["start"],x[1]["ref"]))
        # Actual registered rows have a verified digest and coordinates; no fabricated citation.
        digest=row.get("content_sha256")
        if (not isinstance(digest,str) or len(digest)!=64 or
                any(c not in "0123456789abcdef" for c in digest) or
                not isinstance(row.get("locator"),str) or not isinstance(row.get("file_id"),str)):
            continue
        items.setdefault(row["ref"],row);terms_found.append({"term":word,"refs":[row["ref"]]})
    if not items:return {}
    # At most one citation per bounded query term (<=6); omitted from regular items.
    return {"partialEvidence":{"items":list(items.values()),"termEvidence":terms_found}}


_BUDGET_LINE = re.compile(
    r"(?P<metric>[\u4e00-\u9fffA-Za-z0-9_-]{0,36}预算)[ \t]*(?:[：:][ \t]*)?"
    r"(?P<amount>(?:[0-9]{1,16}|[1-9][0-9]{0,2}(?:,[0-9]{3}){1,5})(?:\.[0-9]{1,2})?)[ \t]*(?P<unit>万元|元)"
    r"(?:（(?:合同草案|预算表)）)?[。]?"
)


def _shown_row_budget_period(amount, shown):
    # 仅本次已展示的同一原文件同表同行明确年度字段，不推断文件名及隐藏内容。
    if amount.get("locator") == "docx_table_cell_paragraph":
        def same(row):
            return (row.get("locator") == amount["locator"] and row.get("table") == amount["table"]
                    and row.get("row") == amount["row"] and row.get("cell") != amount["cell"])
    elif amount.get("locator") == "xlsx_cell":
        address = re.fullmatch(r"[A-Z]+([1-9][0-9]*)", amount["cell"])
        if not address:
            return None
        def same(row):
            other = re.fullmatch(r"[A-Z]+([1-9][0-9]*)", str(row.get("cell", "")))
            return (row.get("locator") == amount["locator"] and row.get("sheet") == amount["sheet"]
                    and row.get("cell") != amount["cell"] and other and other[1] == address[1]
                    and row.get("valueType") == "text")
    else:
        return None
    labels = [row for row in shown
              if row["file_id"] == amount["file_id"] and row["content_sha256"] == amount["content_sha256"]
              and same(row) and row.get("start") == 1 and row.get("end") == len(row["quote"])
              and row["quote"].strip().startswith("预算期间")]
    if len(labels) != 1:
        return None
    match = re.fullmatch(r"预算期间[：:][ \t]*([0-9]{4})年度", labels[0]["quote"].strip())
    return {"year": match[1], "ref": labels[0]["ref"]} if match else None


def budget_reviews(shown, *, period_mismatches=None):
    # 只比较已展示原文中的完整预算行，保留期间等前缀，不根据文件名推断归属。
    groups = {}
    cross_unit = {}
    for row in shown:
        if row.get("locator") == "xlsx_cell" and row.get("valueType") == "text":
            kind = "excel"
        elif (row.get("locator") in {"paragraph", "docx_table_cell_paragraph"}
              and row.get("start") == 1 and len(row["quote"]) < CHUNK):
            kind = "word"
        else:
            continue
        match = _BUDGET_LINE.fullmatch(row["quote"].strip())
        # 只对格式正确的千分位去逗号比较，引用保留原文。
        if match and len(match["amount"].split(".")[0].replace(",", "")) <= 16:
            metric, unit, value = match["metric"], match["unit"], match["amount"]
            groups.setdefault((metric, unit), []).append((kind, row, value))
            # 仅比较明示人民币的同科目；普通“元”不自动认定币种。
            if re.fullmatch(r"人民币[一-鿿]{0,30}预算", metric) and not re.search(
                    r"元|币|镑|铢|卢布|法郎|里拉|克朗|林吉特|比索|里亚尔|卢比", metric[3:]):
                cross_unit.setdefault(metric, []).append((kind, row, value, unit))
    reviews = []
    for (metric, unit), entries in groups.items():
        if not any(kind == "word" for kind, _, _ in entries):
            continue
        # 先核对原始两条，去重后再判断会丢失同金额的其他年度。
        if period_mismatches is not None and len(entries) == 2 and {e[0] for e in entries} == {"word", "excel"}:
            periods = [_shown_row_budget_period(row, shown) for _, row, _ in entries]
            if all(periods) and periods[0]["year"] != periods[1]["year"]:
                period_mismatches.append({"metric": metric, "periods": periods})
                continue
        # 同一来源给出多个金额时只展示原文，不挑一条与另一文件比较。
        # 同字节副本和同值重复行不增加出处，原文列表保持完整。
        for field in ("file_id", "content_sha256"):
            grouped = {}
            for item in entries:
                _, row, value = item
                amount = Decimal(value.replace(",", ""))
                grouped.setdefault(row[field], {}).setdefault(amount, item)
            if len(grouped) < 2 or any(len(values) != 1 for values in grouped.values()):
                entries = []
                break
            entries = [next(iter(values.values())) for values in grouped.values()]
        if len({Decimal(value.replace(",", "")) for _, _, value in entries}) < 2:
            continue
        # 仅提示字面金额不同，原引用留在 items，不新增决策冲突或选定正确值。
        reviews.append({"metric": metric, "unit": unit, "status": "needs_review",
                        "entries": [{"ref": row["ref"], "amount": value} for _, row, value in entries]})
    # 不改同单位/表格原规则；只补两个不同 Word 原文的明确跨单位情形。
    for metric, entries in cross_unit.items():
        if ({kind for kind, _, _, _ in entries} != {"word"}
                or {unit for _, _, _, unit in entries} != {"元", "万元"}):
            continue
        seen_refs = {row["ref"] for _, row, _, _ in entries}
        if any(row["quote"].strip().startswith(metric) and row["ref"] not in seen_refs for row in shown):
            continue
        by_file = {}
        for _, row, value, unit in entries:
            by_file.setdefault(row["file_id"], {}).setdefault((Decimal(value.replace(",", "")), unit), (row, value, unit))
        if len(by_file) != 2 or any(len(values) != 1 for values in by_file.values()):
            continue
        chosen = [next(iter(values.values())) for values in by_file.values()]
        if len({row["content_sha256"] for row, _, _ in chosen}) != 2:
            continue
        normalized = [Decimal(value.replace(",", "")) * (10000 if unit == "万元" else 1)
                      for _, value, unit in chosen]
        if normalized[0] == normalized[1]:
            continue
        reviews.append({"metric": metric, "unit": "元", "status": "needs_review",
                        "entries": [{"ref": row["ref"], "amount": value, "unit": unit,
                                     "normalizedYuan": format(yuan, "f")}
                                    for (row, value, unit), yuan in zip(chosen, normalized)]})
    return reviews


def word_coordinates(query):
    text=key(query.strip())
    if not text.startswith("word对照"):
        return None
    match=re.fullmatch(r"word对照\s*:\s*([1-9][0-9]{0,2})/([1-9][0-9]{0,2})/([1-9][0-9]{0,2})/([1-9][0-9]{0,2})",text)
    if not match or match[3]==match[4]:
        raise ParseRefused("invalid_word_coordinates")
    return tuple(map(int,match.groups()))


def word_budget_status(pairs):
    """只比较宿主已逐格核准的两组原文，不生成新引用，不跨单位换算。"""
    if len(pairs)!=2 or len({label["content_sha256"] for label,_ in pairs})!=2:
        return "insufficient"
    concepts, amounts = set(), set()
    for label, amount in pairs:
        metric = label["quote"].strip(" \t")
        literal = amount["quote"].strip(" \t")
        match = _BUDGET_LINE.fullmatch(metric+" "+literal)
        if (not match or match["metric"]!=metric
                or not re.fullmatch(re.escape(match["amount"])+r"[ \t]*"+match["unit"],literal)
                or len(match["amount"].split(".")[0].replace(",",""))>16):
            return "insufficient"
        concepts.add((metric,match["unit"]))
        amounts.add(Decimal(match["amount"].replace(",","")))
    if len(concepts) != 1:
        return "insufficient"
    return "equal" if len(amounts) == 1 else "different"


def related_term_evidence(words, partial, exact):
    """Additional literal evidence outside the full-match content versions.

    The registered KB has already pinned/rechecked every row. Do not turn
    these excerpts into complete matches, an export offer or a joint fact.
    """
    if len(words)<2:return {}
    def version(row):
        digest=row.get("content_sha256")
        if (isinstance(digest,str) and re.fullmatch("[0-9a-f]{64}",digest)
                and isinstance(row.get("file_id"),str) and isinstance(row.get("locator"),str)):
            return digest
        return None
    full_versions={version(row) for _,row in exact}
    if None in full_versions:return {}
    # 每个字节版本至少保留最优的一条；副本不提升独立来源数量。
    candidates={}
    def rank(entry):
        score,row,covered=entry
        return (-len(covered),-score,row["file"],row.get("page",0),
                row["number"],row["start"],row["ref"])
    for entry in partial:
        _,row,covered=entry
        digest=version(row)
        if not digest or digest in full_versions or len(covered)==len(words):continue
        if digest not in candidates or rank(entry)<rank(candidates[digest]):candidates[digest]=entry
    if not candidates:return {}
    selected=sorted(candidates.values(),key=rank)[:MAX_RESULTS]
    return {"relatedEvidence":{
        "state":"partial_terms_only_not_joined",
        "items":[row for _,row,_ in selected],
        "termEvidence":[{"term":word,"refs":[row["ref"] for _,row,covered in selected if word in covered]}
                         for word in words if any(word in covered for _,_,covered in selected)],
        "matchedContentVersions":len(candidates),"shownContentVersions":len(selected),
        "truncated":len(selected)<len(candidates)}}


def search(rows,query):
    words=terms(query)
    # 明确坐标只匹配已获准工作表的索引位置，不从文档正文猜测地址。
    normalized=key(query.strip())
    address = re.fullmatch(r"单元格\s*:\s*([a-z]{1,3}[1-9][0-9]{0,6})",normalized)
    if not address and re.match(r"单元格\s*:",normalized):
        raise ParseRefused("invalid_cell_address")
    matches=[];partial=[]
    for row in rows:
        if address:
            if row.get("locator")=="xlsx_cell" and row["cell"]==address[1].upper():
                matches.append((1,row))
            continue
        quote=key(row["quote"])
        content=key(row.get('ocr',{}).get('search_text',row["quote"]))
        # Preserve legacy compact OCR for single terms; explicit whitespace in a
        # phrase is matched literally against its actual displayed source line.
        evidence={w:quote if any(ch.isspace() for ch in w) else content for w in words}
        covered=[w for w in words if w in evidence[w]]
        if len(covered)==len(words):matches.append((sum(min(evidence[w].count(w),8) for w in covered),row))
        # Separate cross-file term evidence must visibly occur in the original quote.
        literal=[w for w in words if w in quote]
        if literal:partial.append((sum(min(quote.count(w),8) for w in literal),row,literal))
    matches.sort(key=lambda x:(-x[0],x[1]["file"],x[1].get('page',0),x[1]["number"],x[1]["start"]))
    # 跨文件比较先保障每份文件一条最佳原文，再补充其余高分证据。
    by_file={}
    for _,row in matches:by_file.setdefault(row["file"],[]).append(row)
    # 同内容的多个文件仍可定位，但优先列出不同内容。
    distinct={}
    for hits in by_file.values():
        row=hits[0]
        distinct.setdefault(row.get("content_sha256") or row["file"],row)
    found=list(distinct.values())[:MAX_RESULTS]
    chosen={row["ref"] for row in found};counts={row["file"]:1 for row in found}
    for _,row in matches:
        if len(found)==MAX_RESULTS:break
        if row["ref"] in chosen or counts.get(row["file"],0)>=3:continue
        counts[row["file"]]=counts.get(row["file"],0)+1;found.append(row)
    result={"items":found,"matchedPassages":len(matches),"matchedFiles":len(by_file),
            "truncated":len(found)<len(matches),"method":"lexical_and",
            **source_version_counts([row for _,row in matches],found)}
    if len({r.get('content_sha256') for r in found if r.get('content_sha256')})>1:
        # 只显示本次回传的原文引用；不推断文字相等、冲突或来源独立性。
        groups={}
        for row in found:groups.setdefault(row["file"],[]).append(row["ref"])
        result["comparison"]={"state":"parallel_evidence_only","shownFiles":len(groups),
            "files":[{"file":name,"matchedPassages":len(by_file[name]),"refs":refs}
                     for name,refs in groups.items()]}
        mismatches = None if result["truncated"] else []
        if reviews := budget_reviews(found, period_mismatches=mismatches):
            result["comparison"]["amountReviews"] = reviews
        if mismatches:
            result["comparison"]["periodMismatches"] = mismatches
    if address:
        result["cellAddress"]=address[1].upper()
        return result
    if matches:
        # Preserve full matches and export scope; extra contextual material is host-only.
        return {**result,**related_term_evidence(words,partial,matches)}
    if len(words)<2:return result

    # No passage contains all terms. Show separately sourced term evidence only
    # when it actually spans files; no inferred relationship between the texts.
    present={w for _,_,covered in partial for w in covered}
    missing=[w for w in words if w not in present]
    if missing:
        return {**result,"coverage":{"state":"incomplete","missingTerms":missing,"termEvidence":[],
                    **partial_term_evidence(words,partial)}}
    chosen=[];remaining=set(words)
    while remaining:
        options=[(score,row,covered) for score,row,covered in partial if remaining.intersection(covered)]
        if not options:break
        score,row,covered=min(options,key=lambda x:(
            -len(remaining.intersection(x[2])),-x[0],x[1]["file"],x[1].get('page',0),x[1]["number"],x[1]["start"],x[1]["ref"]))
        chosen.append((row,covered));remaining.difference_update(covered)
    if not remaining and len({row["file"] for row,_ in chosen})==1:
        # 高分原文可能集中在一个文件；已有其他文件的真实命中时，从该文件开始重新覆盖。
        primary=chosen[0][0]["file"]
        primary_sha=chosen[0][0].get("content_sha256")
        # 同一内容的文件副本不作为本次额外来源；也不推断不同内容的语义独立性。
        outside=[x for x in partial if x[1]["file"]!=primary and primary_sha
                 and x[1].get("content_sha256") and x[1]["content_sha256"]!=primary_sha]
        if outside:
            _,row,covered=min(outside,key=lambda x:(
                -len(x[2]),-x[0],x[1]["file"],x[1].get('page',0),x[1]["number"],x[1]["start"],x[1]["ref"]))
            selected=[(row,covered)];remaining=set(words)-set(covered)
            for row,covered in chosen:
                if remaining.intersection(covered):
                    selected.append((row,covered));remaining.difference_update(covered)
            chosen=selected
    if remaining or len(chosen)>MAX_RESULTS or len({row["file"] for row,_ in chosen})<2:
        return {**result,"coverage":{"state":"no_cross_file_evidence","missingTerms":[],"termEvidence":[],
                    **partial_term_evidence(words,partial)}}
    return {"items":[row for row,_ in chosen],"matchedPassages":len(partial),
            "matchedFiles":len({row["file"] for _,row,_ in partial}),
            "truncated":len(chosen)<len(partial),"method":"lexical_cross_document_evidence",
            **source_version_counts([row for _,row,_ in partial],[row for row,_ in chosen]),
            "coverage":{"state":"terms_only_not_joined","missingTerms":[],
                        "termEvidence":[{"term":w,"refs":[row["ref"] for row,covered in chosen if w in covered]} for w in words]}}


def registered_conflicts(rows,query):
    """Expose only already registered, explicit same-date and same-topic decisions.
    Text similarity cannot create a conflict or choose a winning statement."""
    words=terms(query);grouped={}
    for row in rows:
        if row["kind"]=="决策":grouped.setdefault((row["date"],row["topic"]),[]).append(row)
    conflicts=[]
    for (day,topic),group in sorted(grouped.items()):
        if len({x["value"] for x in group})<2:continue
        # The exact registered topic must match at least one query term;
        # remaining terms must actually occur in that topic or those decisions.
        fields=[key(topic),*(key(x["value"]) for x in group)]
        if not any(w in key(topic) for w in words) or not all(any(w in field for field in fields) for w in words):continue
        statements=[]
        for x in group:
            source=x["source"]
            statements.append({k:source[k] for k in ("ref","file","file_id","line","content_sha256","quote")})
        conflicts.append({"status":"unresolved","date":day,"topic":topic,"statements":statements})
    return conflicts[:4],len(conflicts)>4
