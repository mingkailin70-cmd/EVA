"""Explicit duplicate-key aggregation with source rows and confirmed workbook."""
import hashlib
from pathlib import Path
import tempfile
import unittest
import zipfile
from xml.etree import ElementTree as ET

from local_projects import LocalProjects
from project_numeric_compare import deliver_keyed_numeric_comparison
from project_report import TempOutput
import keyed_comparison_report as report
from tests.test_project_kb_xlsx import fixture,GRANT


class GroupedLedgerTest(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory(dir=Path(__file__).resolve().parents[1])
        self.addCleanup(self.tmp.cleanup)
        root=Path(self.tmp.name)
        folder=root/"project";folder.mkdir()
        csv=folder/"ledger.csv"
        csv.write_bytes(b"A,0.1\nA,0.2\nD,2\nD,3\nF,10\nF,11\n,555\nONLYLEFT,4\nN,-1.25\nN,2.50\nOUTSIDE,9999\n")
        rows=[("A","0.3"),("D","5"),("D","7"),("F","10"),("F",None),("ONLYRIGHT","12"),("N","1.5"),("N","-0.25")]
        cells=[]
        for n,(k,v) in enumerate(rows,1):
            val=f'<c r="B{n}"><v>{v}</v></c>' if v is not None else '<c r="B5"><f>1+1</f><v>999998</v></c>'
            cells.append(f'<row r="{n}"><c r="A{n}" t="inlineStr"><is><t>{k}</t></is></c>{val}</row>')
        book=folder/GRANT["name"]
        book.write_bytes(fixture(sheet='<sheetData>'+''.join(cells)+'</sheetData>'))
        self.original={p:p.read_bytes() for p in (csv,book)}
        store=LocalProjects(root/"registry.sqlite")
        key=store.register("alice","project",str(folder),
            csv_grant={"name":csv.name,"sha256":hashlib.sha256(csv.read_bytes()).hexdigest()},xlsx_grant=GRANT)
        store.select("alice",key)
        self.p=store.open_selected("alice");self.addCleanup(self.p.close)
        _,_,catalog=store.source_catalog("alice")
        files={f["file"]:f for f in catalog["files"]}
        a,b=files[csv.name],files[book.name]
        self.left=(a["fileId"],a["sha256"],None,1,2,1,10)
        self.right=(b["fileId"],b["sha256"],GRANT["sheet"],1,2,1,8)
        self.scopes=[]
        self.out=tempfile.TemporaryDirectory(prefix="eva-report-output-")
        self.addCleanup(self.out.cleanup)
        self.output=TempOutput(self.out.name)

    def current(self,*scope):
        self.scopes.append(scope);return scope[-1]=="explicit_key_sum"

    def args(self,current):
        return (self.p,self.p.ticket,self.left,self.right,"amount","USD",current)

    def test_explicit_group_sum_and_actual_report(self):
        default=deliver_keyed_numeric_comparison(*self.args(lambda *_:True),lambda x:x)
        self.assertEqual(next(x for x in default["pairs"] if x.get("key")=="D")["state"],"ambiguous_key")
        result=deliver_keyed_numeric_comparison(*self.args(self.current),lambda x:x,alignment="explicit_key_sum")
        by={x["key"]:x for x in result["pairs"] if "key" in x}
        self.assertEqual((by["D"]["leftRows"],by["D"]["rightRows"],by["D"]["left"],by["D"]["right"],by["D"]["delta"]),([3,4],[2,3],"5","12","7"))
        self.assertEqual(by["A"]["state"],"equal")
        self.assertEqual(by["N"]["state"],"equal")
        self.assertEqual(by["F"]["state"],"not_comparable")
        self.assertNotIn("delta",by["F"])
        self.assertEqual(by["ONLYLEFT"]["state"],"unmatched_key")
        self.assertTrue(any(x["state"]=="missing_or_nontext_key" for x in result["pairs"]))
        self.assertNotIn("999998",str(result["pairs"]))
        self.assertNotIn("9999",str(result["pairs"]))
        self.assertFalse(result["unitVerified"])
        args=(*self.args(lambda *_:True),self.output)
        draft=report.preview(*args,format_name="xlsx",alignment="explicit_key_sum")
        self.assertFalse(list(Path(self.out.name).iterdir()))
        self.assertEqual(draft["sheets"][0]["rows"][1][3],"explicit_key_sum")
        self.assertIn("not a full ledger balance",str(draft["sheets"][0]["rows"]))
        with self.assertRaises(PermissionError):
            report.save(*args,draft["binding"],lambda *_:True,format_name="xlsx")
        self.assertFalse(list(Path(self.out.name).iterdir()))
        output=report.save(*args,draft["binding"],lambda *x:x==draft["binding"],
                           format_name="xlsx",alignment="explicit_key_sum")
        path=Path(output["path"])
        self.assertEqual(output["writes"],1)
        self.assertEqual(output["sha256"],hashlib.sha256(path.read_bytes()).hexdigest())
        with zipfile.ZipFile(path) as z:
            self.assertIsNone(z.testzip())
            ns={"x":"http://schemas.openxmlformats.org/spreadsheetml/2006/main"}
            for i,sheet in enumerate(draft["sheets"],1):
                table=ET.fromstring(z.read(f"xl/worksheets/sheet{i}.xml"))
                self.assertFalse(table.findall(".//x:f",ns))
                actual={x.attrib["r"]:"".join(x.itertext()) for x in table.findall(".//x:c",ns)}
                expected={chr(65+c)+str(r+1):v for r,row in enumerate(sheet["rows"]) for c,v in enumerate(row) if v}
                self.assertEqual(actual,expected)
        self.assertEqual({p:p.read_bytes() for p in self.original},self.original)
        print("actual grouped XLSX",output["bytes"],output["sha256"],by["D"])
        self.assertTrue(all(scope[-1]=="explicit_key_sum" for scope in self.scopes))

    def test_source_revoked_and_explicit_mode_required(self):
        with self.assertRaises(PermissionError):
            deliver_keyed_numeric_comparison(*self.args(lambda *x:x[-1]=="explicit_text_key"),lambda x:self.fail("leak"),alignment="explicit_key_sum")
        args=(*self.args(lambda *_:True),self.output)
        draft=report.preview(*args,alignment="explicit_key_sum")
        self.assertIn("SUM of all selected literal numeric rows",draft["text"])
        saved=report.save(*args,draft["binding"],lambda *x:x==draft["binding"],alignment="explicit_key_sum")
        path=Path(saved["path"])
        with zipfile.ZipFile(path) as z:
            self.assertIsNone(z.testzip())
            ns={"w":"http://schemas.openxmlformats.org/wordprocessingml/2006/main"}
            doc=ET.fromstring(z.read("word/document.xml"))
            actual="\n".join("".join(p.itertext()) for p in doc.findall(".//w:p",ns))
            self.assertEqual(actual,draft["text"])
        draft=report.preview(*args,alignment="explicit_key_sum")
        changed=next(p for p in self.original if p.suffix==".csv")
        # Real NTFS source handle prevents a concurrent overwrite during live approval.
        with self.assertRaises(PermissionError):
            changed.write_bytes(b"D,800\n")
        self.p.close()
        changed.write_bytes(b"D,800\n")
        with self.assertRaises((ValueError,PermissionError)):
            report.save(*args,draft["binding"],lambda *_:True,alignment="explicit_key_sum")
        self.assertEqual(list(Path(self.out.name).iterdir()),[path])
        print("actual grouped DOCX",saved["bytes"],saved["sha256"])


if __name__=="__main__":
    unittest.main(verbosity=2)
