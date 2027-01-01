"""Actual structured comparison workbook, literal precision and approval fencing."""
import hashlib
from pathlib import Path
import tempfile
import unittest
import zipfile
from xml.etree import ElementTree as ET

from local_projects import LocalProjects
from project_report import TempOutput
from project_xlsx import read as read_xlsx
import keyed_comparison_report as report
from tests import test_project_kb_xlsx as xlsx


class KeyedWorkbookTests(unittest.TestCase):
    def fixture(self,a,b):
        temp=tempfile.TemporaryDirectory(dir=Path(__file__).resolve().parents[1])
        self.addCleanup(temp.cleanup)
        root=Path(temp.name);folder=root/"synthetic";folder.mkdir()
        left=folder/"a.csv"
        left.write_text("".join(f"{k},{v}\n" for k,v in a),encoding="utf8")
        right=folder/xlsx.GRANT["name"]
        body=[]
        for n,(k,v) in enumerate(b,1):
            body.append(f'<row r="{n}"><c r="A{n}" t="inlineStr"><is><t>{k}</t></is></c><c r="B{n}"><v>{v}</v></c></row>')
        right.write_bytes(xlsx.fixture(sheet='<sheetData>'+''.join(body)+'</sheetData>'))
        originals={p:p.read_bytes() for p in (left,right)}
        store=LocalProjects(root/"registry.sqlite")
        key=store.register("alice","synthetic",str(folder),
                 csv_grant={"name":left.name,"sha256":hashlib.sha256(left.read_bytes()).hexdigest()},
                 xlsx_grant=xlsx.GRANT)
        store.select("alice",key)
        p=store.open_selected("alice");self.addCleanup(p.close)
        _,_,catalog=store.source_catalog("alice")
        files={x["file"]:x for x in catalog["files"]}
        l,r=files[left.name],files[right.name]
        sels=((l["fileId"],l["sha256"],None,1,2,1,len(a)),
              (r["fileId"],r["sha256"],xlsx.GRANT["sheet"],1,2,1,len(b)))
        out=tempfile.TemporaryDirectory(prefix="eva-report-output-")
        self.addCleanup(out.cleanup)
        args=(p,p.ticket,*sels,"amount","USD",lambda *_:True,TempOutput(out.name))
        return args,Path(out.name),originals

    def cells(self,path,sheet):
        parsed=read_xlsx(path.read_bytes(),{"name":"comparison.xlsx","sheet":sheet})
        self.assertEqual(parsed["omittedFormulas"],0)
        self.assertEqual(parsed["omittedErrors"],0)
        self.assertTrue(all(c["valueType"]=="text" for c in parsed["cells"]))
        return {(c["row"],c["column"]):c["quote"] for c in parsed["cells"]}

    def test_exact_decimal_formula_shaped_key_and_format_bound_confirmation(self):
        args,out,originals=self.fixture(
            [("=1+1","12345678901234567890.1234"),("A","10")],
            [("A","12"),("=1+1","12345678901234567890.1235")])
        draft=report.preview(*args,format_name="xlsx")
        self.assertEqual(draft["format"],"xlsx")
        self.assertEqual(draft["sheets"][1]["rows"][1],
                         ["=1+1","different","1","2","12345678901234567890.1234","12345678901234567890.1235","0.0001"])
        self.assertFalse(list(out.iterdir()))
        # An XLSX confirmation can never authorize a DOCX (or vice versa).
        with self.assertRaises(PermissionError):
            report.save(*args,draft["binding"],lambda *_:True)
        self.assertFalse(list(out.iterdir()))
        result=report.save(*args,draft["binding"],lambda *b:b==draft["binding"],format_name="xlsx")
        path=Path(result["path"])
        self.assertEqual(path.suffix,".xlsx")
        self.assertEqual(result["writes"],1)
        self.assertEqual(hashlib.sha256(path.read_bytes()).hexdigest(),result["sha256"])
        actual=self.cells(path,"Results1")
        self.assertEqual(actual[(2,1)],"=1+1")
        self.assertEqual(actual[(2,5)],"12345678901234567890.1234")
        self.assertEqual(actual[(2,7)],"0.0001")
        meta=self.cells(path,"Sources")
        self.assertEqual(meta[(2,2)],"USD")
        self.assertEqual(meta[(2,3)],"No")
        self.assertEqual(meta[(4,4)],args[2][1])
        self.assertEqual(meta[(5,4)],args[3][1])
        with zipfile.ZipFile(path) as z:
            self.assertIsNone(z.testzip())
            root=ET.fromstring(z.read("xl/worksheets/sheet2.xml"))
            ns={"s":"http://schemas.openxmlformats.org/spreadsheetml/2006/main"}
            self.assertIsNone(root.find(".//s:f",ns))
            cell=root.find(".//s:c[@r='A2']",ns)
            self.assertEqual(cell.attrib["t"],"inlineStr")
        with self.assertRaises(PermissionError):
            report.save(*args,draft["binding"],lambda *_:True,format_name="xlsx")
        self.assertEqual(len(list(out.iterdir())),1)
        self.assertEqual({p:p.read_bytes() for p in originals},originals)
        print("Literal XLSX",result["bytes"],result["sha256"])

    def test_full_64_unmatched_rows_bounded_sheets_exact_and_no_unapproved_output(self):
        args,out,_=self.fixture([(f"L{i}","1") for i in range(32)],
                                [(f"R{i}","2") for i in range(32)])
        draft=report.preview(*args,format_name="xlsx")
        self.assertEqual([s["name"] for s in draft["sheets"]],["Sources","Results1","Results2","Results3"])
        with self.assertRaises(PermissionError):
            report.save(*args,draft["binding"],lambda *_:False,format_name="xlsx")
        self.assertFalse(list(out.iterdir()))
        fresh=report.preview(*args,format_name="xlsx")
        result=report.save(*args,fresh["binding"],lambda *_:True,format_name="xlsx")
        path=Path(result["path"])
        rows=[]
        for name in ("Results1","Results2","Results3"):
            actual=self.cells(path,name)
            for r in sorted({r for r,_ in actual if r>1}):
                self.assertEqual(actual[(r,2)],"unmatched_key")
                self.assertNotIn((r,5),actual)
                self.assertNotIn((r,6),actual)
                self.assertNotIn((r,7),actual)
                rows.append(actual[(r,1)])
        self.assertEqual(len(rows),64)
        self.assertEqual(set(rows),{f"{s}{i}" for s in "LR" for i in range(32)})


if __name__=="__main__":
    unittest.main()
