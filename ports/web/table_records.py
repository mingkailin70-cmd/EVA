"""仅提取具有明确一层列头的静态HTML表格；无合并或位置推断。"""
import os,re,json
from ports.web.static_blocks import StaticBlocks,hidden
from source_receipt import digest


def enabled():
    return os.environ.get("EVA_EXPLICIT_PUBLIC_TABLE")=="1"


def selector(term):
    return type(term) is str and term.strip().startswith("table:") and term.strip()[6:].strip()


def serial(values):
    return json.dumps(values,ensure_ascii=False,separators=(",",":"))


class TableBlocks(StaticBlocks):
    ignored=StaticBlocks.ignored|{"head"}
    structure={"table","thead","tbody","tfoot","tr","td","th"}
    def __init__(self,term,guard):
        super().__init__()
        self.term=term.casefold();self.guard=guard
        self.count=self.nodes=self.depth=0
        self.table=None;self.row=None;self.cell=None;self.hits=[]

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
            else:self.table=dict(index=self.count,bad=False,rows=[])
            self.depth+=1
            return
        if self.depth!=1:return
        t=self.table
        if tag=="tfoot":t["bad"]=True
        elif tag=="tr":
            if len(t["rows"])>=512:raise ValueError("table_row_bound")
            if self.row is not None:t["bad"]=True
            self.row=[];self.cell=None
        elif tag in ("td","th"):
            if (self.row is None or self.cell is not None or len(self.row)>=32
                    or any(fields.get(k,"1")!="1" for k in ("rowspan","colspan")) or "headers" in fields):
                t["bad"]=True;return
            scope=(fields.get("scope") or "").lower()
            if scope not in ("","row","col"):t["bad"]=True
            self.cell=[tag,scope,[]]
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
            kind,scope,parts=self.cell
            text=" ".join("".join(parts).split())
            if len(text)>256 or re.search(r"[\x00-\x1f\x7f-\x9f]",text):self.table["bad"]=True
            self.row.append((kind,scope,text));self.cell=None
        elif tag=="tr":
            if self.row is None or self.cell is not None:self.table["bad"]=True
            else:self.table["rows"].append(self.row)
            self.row=self.cell=None

    def finish_table(self):
        t=self.table
        rows=t["rows"]
        if t["bad"] or len(rows)<2:return
        header=rows[0]
        names=[c[2] for c in header]
        if (not names or any(k!="th" or s=="row" or not v for k,s,v in header)
                or len({v.casefold() for v in names})!=len(names)):return
        if any(len(row)!=len(header) or any((k=="th" and (i!=0 or s=="col")) or (k=="td" and s)
               for i,(k,s,v) in enumerate(row)) or not any(k=="td" for k,s,v in row) for row in rows[1:]):return
        h=serial(names);hs=digest(h.encode())
        for i,row in enumerate(rows[1:],2):
            values=[c[2] for c in row]
            if len(self.hits)>=4:return
            if not any(self.term in v.casefold() for v in values):continue
            raw=serial(values)
            if len(raw)>2048:continue
            self.hits.append(dict(table=t["index"],row=i,headers=names,header_sha256=hs,
                                  values=values,text=raw,sha256=digest(raw.encode())))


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
