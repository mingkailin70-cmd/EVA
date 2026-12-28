"""仅提取明确单层或有限双层列头的静态HTML表格；正文不接受合并。"""
import os,re,json
from ports.web.static_blocks import StaticBlocks,hidden
from source_receipt import digest


def enabled():
    return os.environ.get("EVA_EXPLICIT_PUBLIC_TABLE")=="1"


def selector(term):
    return type(term) is str and term.strip().startswith("table:") and term.strip()[6:].strip()


def serial(values):
    return json.dumps(values,ensure_ascii=False,separators=(",",":"))


def grouped_headers(rows,sections,head_count,section_bad):
    # 仅允许两层明确thead。每个上层组连续映射下一层独立列，正文不填补。
    if section_bad or head_count!=1 or sections[:2]!=["thead","thead"] or "thead" in sections[2:]:return None
    if len(rows)<3:return None
    first,second=rows[:2]
    if not first or not second:return None
    if any(k!="th" or not v or " / " in v for k,s,v,c,r in first+second):return None
    labels=[v.casefold() for k,s,v,c,r in first]
    # 根表头不重名，叶表头可在不同父组重复，完整路径仍须唯一。
    if len(set(labels))!=len(labels):return None
    if any(v.casefold() in labels for k,s,v,c,r in second):return None
    if not any(c>1 or r>1 for k,s,v,c,r in first):return None
    if any(c!=1 or r!=1 or s not in ("","col") for k,s,v,c,r in second):return None
    names=[];paths=[];j=0
    for i,(k,s,v,c,r) in enumerate(first,1):
        root=dict(row=1,cell=i,text=v,colspan=c,rowspan=r)
        if r==2:
            if c!=1 or s not in ("","col"):return None
            names.append(v);paths.append([root])
        else:
            if r!=1 or s not in ("","colgroup","col") or (c>1 and s=="col"):return None
            for _ in range(c):
                if j>=len(second):return None
                leaf=second[j][2];j+=1
                names.append(v+" / "+leaf);paths.append([root,dict(row=2,cell=j,text=leaf,colspan=1,rowspan=1)])
    if j!=len(second) or not 1<=len(names)<=32 or len({n.casefold() for n in names})!=len(names):return None
    return names,paths


class TableBlocks(StaticBlocks):
    ignored=StaticBlocks.ignored|{"head"}
    structure={"table","thead","tbody","tfoot","tr","td","th"}
    def __init__(self,term,guard):
        super().__init__()
        self.term=term.casefold();self.guard=guard
        self.count=self.nodes=self.depth=0
        self.table=None;self.row=None;self.cell=None;self.hits=[];self.section=None

    def handle_starttag(self,tag,attrs):
        self.nodes+=1
        if self.nodes%128==0:self.guard()
        if self.nodes>30000:raise ValueError("table_node_bound")
        fields=dict(attrs)
        if tag=="table":
            self.count+=1
            if self.count>32:raise ValueError("table_count_bound")
        blocked=(bool(self.skip) or hidden(tag,fields) or tag in self.ignored
                 or (fields.get("role") or "").strip().lower()=="navigation")
        if blocked and self.depth and tag in self.structure:self.table["bad"]=True
        super().handle_starttag(tag,attrs)
        if blocked or self.skip:return
        if tag=="table":
            if self.depth:self.table["bad"]=True
            else:self.table=dict(index=self.count,bad=False,rows=[],sections=[],head_count=0,section_bad=False);self.section=None
            self.depth+=1
            return
        if self.depth!=1:return
        t=self.table
        if tag=="tfoot":t["bad"]=True
        elif tag in ("thead","tbody"):
            if self.section is not None or self.row is not None:t["section_bad"]=True
            self.section=tag
            t["head_count"]+=int(tag=="thead")
        elif tag=="tr":
            if len(t["rows"])>=512:raise ValueError("table_row_bound")
            if self.row is not None:t["bad"]=True
            self.row=[];self.cell=None
        elif tag in ("td","th"):
            if (self.row is None or self.cell is not None or len(self.row)>=32
                    or "headers" in fields):
                t["bad"]=True;return
            scope=(fields.get("scope") or "").lower()
            c,r=(fields.get(k,"1") for k in ("colspan","rowspan"))
            if (not re.fullmatch(r"[1-9]|[12][0-9]|3[0-2]",c) or r not in ("1","2")
                    or ((c!="1" or r!="1" or scope=="colgroup") and (self.section!="thead" or tag!="th"))
                    or scope not in ("","row","col","colgroup")):
                t["bad"]=True;return
            self.cell=[tag,scope,[],int(c),int(r)]
        elif self.cell and tag=="br":self.cell[2].append(" ")

    def handle_data(self,data):
        if self.depth==1 and self.cell is not None and not self.skip:
            self.cell[2].append(data)

    def handle_endtag(self,tag):
        was_skipped=bool(self.skip)
        super().handle_endtag(tag)
        if was_skipped:return
        if tag=="table" and self.depth:
            self.depth-=1
            if self.depth==0:
                if self.row is not None or self.cell is not None:self.table["bad"]=True
                self.finish_table()
                self.table=self.row=self.cell=None
            return
        if self.depth!=1:return
        if tag in ("td","th"):
            if self.cell is None or self.row is None or self.cell[0]!=tag:
                self.table["bad"]=True;return
            kind,scope,parts,c,r=self.cell
            text=" ".join("".join(parts).split())
            if len(text)>256 or re.search(r"[\x00-\x1f\x7f-\x9f]",text):self.table["bad"]=True
            self.row.append((kind,scope,text,c,r));self.cell=None
        elif tag=="tr":
            if self.row is None or self.cell is not None:self.table["bad"]=True
            else:
                self.table["rows"].append(self.row);self.table["sections"].append(self.section)
            self.row=self.cell=None
        elif tag in ("thead","tbody"):
            if self.section!=tag or self.row is not None:self.table["section_bad"]=True
            self.section=None

    def finish_table(self):
        t=self.table
        rows=t["rows"]
        if t["bad"] or len(rows)<2:return
        header=rows[0];extra={};start=1
        if t["sections"][:2]==["thead","thead"]:
            grouped=grouped_headers(rows,t["sections"],t["head_count"],t["section_bad"] or self.section is not None)
            if grouped is None:return
            names,paths=grouped;start=2
            extra=dict(header_paths=paths,header_structure_sha256=digest(serial(paths).encode()))
        else:
            names=[c[2] for c in header]
            if (not names or any(k!="th" or s not in ("","col") or not v or c!=1 or r!=1 for k,s,v,c,r in header)
                    or len({v.casefold() for v in names})!=len(names)):return
        if any(len(row)!=len(names) or any(c!=1 or r!=1 or (k=="th" and (i!=0 or s not in ("","row"))) or (k=="td" and s)
               for i,(k,s,v,c,r) in enumerate(row)) or not any(k=="td" for k,s,v,c,r in row) for row in rows[start:]):return
        h=serial(names);hs=digest(h.encode())
        for i,row in enumerate(rows[start:],start+1):
            values=[c[2] for c in row]
            if len(self.hits)>=4:return
            if not any(self.term in v.casefold() for v in values):continue
            raw=serial(values)
            if len(raw)>2048:continue
            self.hits.append(dict(table=t["index"],row=i,headers=names,header_sha256=hs,
                                  values=values,text=raw,sha256=digest(raw.encode()),**extra))


def observations(raw,term,guard):
    guard()
    if len(raw.encode("utf8"))>1000000:raise OSError("table_size")
    try:
        p=TableBlocks(term,guard);p.feed(raw);p.close()
        if p.depth:raise ValueError("table_unclosed")
    except (ValueError,RecursionError,UnicodeError) as exc:
        raise OSError("table_unavailable") from exc
    guard()
    return p.hits
