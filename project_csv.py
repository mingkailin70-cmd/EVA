"""One explicitly approved UTF-8 CSV; literal fields only, no formula execution."""
import csv
import hashlib
import io
import re
import unicodedata
from project_documents import ParseRefused

CSV_LIMIT=65536
MAX_ROWS=128
MAX_COLS=32
MAX_CELLS=128
MAX_CELL_CHARS=320

def grant_ok(g):
    return (isinstance(g,dict) and set(g)=={"name","sha256"}
            and isinstance(g["name"],str) and 1<=len(g["name"])<=120
            and g["name"].lower().endswith(".csv")
            and not any(c in g["name"] for c in "\\/:\0")
            and not any(ord(c)<32 for c in g["name"]) and isinstance(g["sha256"],str)
            and re.fullmatch(r"[a-f0-9]{64}",g["sha256"]) is not None)

def read(raw,g):
    if not grant_ok(g):raise ParseRefused("csv_explicit_scope")
    if not 0<len(raw)<=CSV_LIMIT or hashlib.sha256(raw).hexdigest()!=g["sha256"]:
        raise ParseRefused("csv_changed_reapprove")
    try:
        source=io.StringIO(raw.decode("utf-8-sig"),newline="")
        reader=csv.reader(source,strict=True)
        cells=[]
        for row,fields in enumerate(reader,1):
            # 禁止跨物理行的字段，保证每条来源位置可精确复核。
            if reader.line_num!=row or row>MAX_ROWS or len(fields)>MAX_COLS:
                raise ParseRefused("csv_row_column_bound")
            for col,quote in enumerate(fields,1):
                if (len(quote)>MAX_CELL_CHARS or any(unicodedata.category(c) in ("Cc","Cf","Cs") for c in quote)):
                    raise ParseRefused("csv_cell_bound")
                if not quote.strip():continue
                cells.append(dict(row=row,column=col,quote=quote))
                if len(cells)>MAX_CELLS:raise ParseRefused("csv_cell_count_bound")
        return cells
    except (UnicodeError,csv.Error) as e:
        raise ParseRefused("csv_bounded_utf8_required") from e
