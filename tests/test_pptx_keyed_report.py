"""Real OOXML table source -> existing keyed comparison -> confirmed new DOCX."""
import hashlib
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
import zipfile
from xml.etree import ElementTree as ET

from local_projects import LocalProjects
from project_documents import ParseRefused
from project_files import Refused
from project_numeric_compare import deliver_keyed_numeric_comparison
from project_pptx import read
from project_report import TempOutput
import keyed_comparison_report as report
from tests import test_project_pptx as pptx
from tests import test_project_kb_xlsx as xlsx


def slides():
    P,A,R=pptx.P,pptx.A,pptx.R
    def frame(number,rows,*,hidden=False,merged=False):
        def cell(value,attr=""):
            return '<a:tc'+attr+'><a:txBody><a:bodyPr/><a:lstStyle/><a:p><a:r><a:t>'+value+'</a:t></a:r></a:p></a:txBody><a:tcPr/></a:tc>'
        y=number*100000
        h=len(rows)*500000
        attr=' hidden="1"' if hidden else ''
        body='<a:tblPr/><a:tblGrid><a:gridCol w="2000000"/><a:gridCol w="2000000"/></a:tblGrid>'
        for i,(key,value) in enumerate(rows):
            body+='<a:tr h="500000">'+cell(key,' gridSpan="2"' if merged and i==0 else '')+cell(value)+'</a:tr>'
        return (f'<p:graphicFrame><p:nvGraphicFramePr><p:cNvPr id="{number}" name="Table {number}"{attr}/>'
                '<p:cNvGraphicFramePr/><p:nvPr/></p:nvGraphicFramePr>'
                f'<p:xfrm><a:off x="100000" y="{y}"/><a:ext cx="4000000" cy="{h}"/></p:xfrm>'
                '<a:graphic><a:graphicData uri="http://schemas.openxmlformats.org/drawingml/2006/table"><a:tbl>'
                +body+'</a:tbl></a:graphicData></a:graphic></p:graphicFrame>')
    body=frame(2,[("B","22"),("A","13"),("D","8"),("D","9"),("F","4 USD"),("ONLYPPT","9"),("H","")])
    body+=frame(3,[("MERGED_PRIVATE","800")],merged=True)
    body+=frame(4,[("HIDDEN_TABLE_PRIVATE","900")],hidden=True)
    body+=frame(5,[("UNSELECTED_TABLE_PRIVATE","600")])
    heading='<p:sp><p:nvSpPr><p:cNvPr id="1" name="heading"/></p:nvSpPr><p:txBody><a:p><a:r><a:t>HEADING_NOT_SELECTED</a:t></a:r></a:p></p:txBody></p:sp>'
    slide=f'<p:sld xmlns:p="{P}" xmlns:a="{A}" show="1"><p:cSld><p:spTree>{heading}{body}</p:spTree></p:cSld></p:sld>'
    pres=f'<p:presentation xmlns:p="{P}" xmlns:r="{R}"><p:sldIdLst><p:sldId id="256" r:id="rId2"/><p:sldId id="257" r:id="rId1"/></p:sldIdLst><p:sldSz cx="9144000" cy="6858000"/></p:presentation>'
    return pptx.fixture({"ppt/slides/slide2.xml":slide,"ppt/presentation.xml":pres})


class PptxKeyedReportTests(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch.dict(os.environ,{"EVA_PPTX_TABLE_KB":"1"}))
        self.tmp=tempfile.TemporaryDirectory(dir=Path(__file__).resolve().parents[1])
        self.addCleanup(self.tmp.cleanup)
        root=Path(self.tmp.name); folder=root/"synthetic";folder.mkdir()
        self.deck=folder/"report.pptx";raw=slides();self.deck.write_bytes(raw)
        self.grant=dict(pptx.grant(raw),tables=True)
        self.csv=folder/"a.csv";self.csv.write_bytes(b"A,10\nB,20\nD,2\nF,3\nONLYCSV,1\nH,2\n")
        self.book=folder/xlsx.GRANT["name"]
        cells=[]
        for n,(k,v) in enumerate([("A","15"),("B","22"),("F",None),("D","12"),("H","1")],1):
            val=f'<c r="B{n}"><v>{v}</v></c>' if v is not None else f'<c r="B{n}"><f>1+1</f><v>999998</v></c>'
            cells.append(f'<row r="{n}"><c r="A{n}" t="inlineStr"><is><t>{k}</t></is></c>{val}</row>')
        self.book.write_bytes(xlsx.fixture(sheet='<sheetData>'+''.join(cells)+'</sheetData>'))
        self.original={p:p.read_bytes() for p in folder.iterdir()}
        self.store=LocalProjects(root/"registry.sqlite")
        key=self.store.register("alice","synthetic",str(folder),pptx_grant=self.grant,
             csv_grant={"name":self.csv.name,"sha256":hashlib.sha256(self.csv.read_bytes()).hexdigest()},
             xlsx_grant=xlsx.GRANT)
        self.store.select("alice",key)
        self.p=self.store.open_selected("alice")
        self.addCleanup(self.p.close)
        _,_,catalog=self.store.source_catalog("alice")
        files={x["file"]:x for x in catalog["files"]}
        def selection(p,loc,end):
            d=files[p.name];return (d["fileId"],d["sha256"],loc,1,2,1,end)
        self.slide=selection(self.deck,(1,1),7)
        self.c=selection(self.csv,None,6)
        self.x=selection(self.book,xlsx.GRANT["sheet"],5)
        self.out=tempfile.TemporaryDirectory(prefix="eva-report-output-")
        self.addCleanup(self.out.cleanup)
        self.output=TempOutput(self.out.name)
        self.current=lambda *_:True

    def test_slide_to_workbook_persisted_evidence(self):
        from project_xlsx import read
        args = (self.p, self.p.ticket, self.slide, self.x, "amount", "USD", self.current, self.output)
        draft = report.preview(*args, format_name="xlsx")
        self.assertFalse(list(Path(self.out.name).iterdir()))
        saved = report.save(*args, draft["binding"], lambda *b: b == draft["binding"], format_name="xlsx")
        raw = Path(saved["path"]).read_bytes()
        for sheet in draft["sheets"]:
            parsed = read(raw, {"name":"comparison.xlsx", "sheet":sheet["name"]})
            self.assertEqual(parsed["omittedFormulas"], 0)
            cells = {(c["row"],c["column"]):c["quote"] for c in parsed["cells"]}
            for r,row in enumerate(sheet["rows"],1):
                for col,value in enumerate(row,1):
                    self.assertEqual(cells.get((r,col), ""),value)
        self.assertIn("PowerPoint slide: 1 | XML table: 1", str(draft["sheets"][0]))
        self.assertIn(["A","different","2","1","13","15","2"], draft["sheets"][1]["rows"])
        for path,original in self.original.items():
            self.assertEqual(path.read_bytes(),original)

    def compare(self,left,right,current=None):
        return deliver_keyed_numeric_comparison(self.p,self.p.ticket,left,right,
                        "amount","USD",current or self.current,lambda x:x)

    def test_pptx_csv_and_excel_exact_and_confirmed_word(self):
        a=self.compare(self.c,self.slide);b=self.compare(self.slide,self.x)
        by={x["key"]:x for x in a["pairs"] if "key" in x}
        self.assertEqual((by["A"]["leftRows"],by["A"]["rightRows"],by["A"]["delta"]),([1],[2],"3"))
        self.assertEqual(by["B"]["delta"],"2")
        self.assertEqual(by["D"]["state"],"ambiguous_key")
        self.assertEqual(by["F"]["state"],"not_comparable") # no unit conversion
        self.assertEqual(by["H"]["state"],"not_comparable")
        by={x["key"]:x for x in b["pairs"] if "key" in x}
        self.assertEqual(by["A"]["delta"],"2")
        self.assertEqual(by["B"]["state"],"equal")
        self.assertEqual(by["F"]["state"],"not_comparable")
        self.assertFalse(b["unitVerified"])
        args=(self.p,self.p.ticket,self.slide,self.x,"amount","USD",self.current,self.output)
        draft=report.preview(*args)
        self.assertFalse(list(Path(self.out.name).iterdir()))
        saved=report.save(*args,draft["binding"],lambda *x:x==draft["binding"])
        path=Path(saved["path"])
        self.assertEqual(saved["writes"],1)
        self.assertEqual(hashlib.sha256(path.read_bytes()).hexdigest(),saved["sha256"])
        self.assertIn("PowerPoint slide: 1 | XML table: 1 | key column 1 | value column 2",draft["text"])
        self.assertIn(self.slide[1],draft["text"])
        self.assertIn(self.x[1],draft["text"])
        self.assertIn("Declared unit: USD (not verified)",draft["text"])
        with zipfile.ZipFile(path) as z:
            self.assertIsNone(z.testzip())
            root=ET.fromstring(z.read("word/document.xml"))
        ns={"w":"http://schemas.openxmlformats.org/wordprocessingml/2006/main"}
        actual="\n".join("".join(p.itertext()) for p in root.findall(".//w:p",ns))
        self.assertEqual(actual,draft["text"])
        for marker in ("OTHER_SLIDE","HEADING_NOT_SELECTED","MERGED_PRIVATE","HIDDEN_TABLE_PRIVATE","UNSELECTED_TABLE_PRIVATE","999998"):
            self.assertNotIn(marker,actual.split("Results:")[1])
        self.assertEqual({p:p.read_bytes() for p in self.original},self.original)
        print("PPTX-XLSX DOCX readback",saved["bytes"],saved["sha256"])

    def test_scope_bounds_and_existing_default_off(self):
        raw=self.deck.read_bytes()
        self.assertEqual(read(raw,pptx.grant(raw))[0][2],"HEADING_NOT_SELECTED")
        for loc,end,keycol,valcol in (((2,1),1,1,2),((1,2),1,1,2),((1,3),1,1,2),
                                       ((1,5),1,1,2),((1,1),8,1,2),((1,1),1,1,3)):
            with self.subTest(loc=loc,end=end),self.assertRaises(Refused):
                self.compare(self.c,self.slide[:2]+(loc,keycol,valcol,1,end))
        self.compare(self.c,self.slide)
        with patch.dict(os.environ,{"EVA_PPTX_TABLE_KB":"0"}):
            with self.assertRaises(Refused):
                self.compare(self.c,self.slide)

    def test_revoked_before_or_during_delivery_and_stale_deck(self):
        with self.assertRaises(PermissionError):
            self.compare(self.slide,self.x,current=lambda *_:False)
        calls=[]
        def live(*_):
            calls.append(True);return len(calls)==1
        with self.assertRaises(PermissionError):
            self.compare(self.slide,self.x,current=live)
        args=(self.p,self.p.ticket,self.slide,self.x,"amount","USD",self.current,self.output)
        draft=report.preview(*args)
        self.p.close()
        self.deck.write_bytes(pptx.fixture())
        fresh=self.store.open_selected("alice");self.addCleanup(fresh.close)
        args=(fresh,fresh.ticket,self.slide,self.x,"amount","USD",self.current,self.output)
        with self.assertRaises((Refused,PermissionError)):
            report.save(*args,draft["binding"],lambda *_:True)
        self.assertFalse(list(Path(self.out.name).iterdir()))


if __name__=="__main__":
    unittest.main()
