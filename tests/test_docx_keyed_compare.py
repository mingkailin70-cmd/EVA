import hashlib
import tempfile
import unittest
import zipfile
from pathlib import Path
from xml.etree import ElementTree as ET
from project_files import Refused
from project_documents import docx_segments, ParseRefused
from project_numeric_compare import deliver_keyed_numeric_comparison
from local_projects import LocalProjects
from project_report import TempOutput
import keyed_comparison_report as report
from tests.test_project_kb_xlsx import fixture, GRANT
from kb_excerpt_docx import TYPES, RELS

def table(rows, *, merged=False, nested=False):
    def cell(text, special=False):
        props='<w:tcPr><w:gridSpan w:val="2"/></w:tcPr>' if special and merged else ''
        child=table([("nested secret","800")]) if special and nested else ''
        return '<w:tc>'+props+'<w:p><w:r><w:t>'+text+'</w:t></w:r></w:p>'+child+'</w:tc>'
    return ('<w:tbl><w:tblGrid><w:gridCol w:w="1000"/><w:gridCol w:w="1000"/></w:tblGrid>'+
            ''.join('<w:tr>'+cell(k,i==0)+cell(v)+'</w:tr>' for i,(k,v) in enumerate(rows))+'</w:tbl>')

def word(path, *, special=''):
    body='<w:p><w:r><w:t>Unselected paragraph</w:t></w:r></w:p>'
    body+=table([("B","22"),("A","13"),("D","8"),("D","9"),("F","4"),("ONLYWORD","9"),("H"," ")])
    body+=table([("wrong table","600")],merged=True)
    body+=table([("nested","700")],nested=True)
    body+=special
    with zipfile.ZipFile(path,"w",compression=zipfile.ZIP_STORED) as z:
        z.writestr("[Content_Types].xml",TYPES)
        z.writestr("_rels/.rels",RELS)
        z.writestr("word/document.xml",'<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"><w:body>'+body+'</w:body></w:document>')
    return path.read_bytes()

class WordKeyedComparison(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        root=Path(self.tmp.name);folder=root/"project";folder.mkdir()
        self.doc=folder/"budget.docx";word(self.doc)
        self.csv=folder/"a.csv";self.csv.write_bytes(b"A,10\nB,20\nD,2\nF,3\nONLYCSV,1\nH,2\n")
        self.book=folder/GRANT["name"]
        cells=[]
        for n,(k,v) in enumerate([("A","15"),("B","22"),("F",None),("D","12"),("H","1")],1):
            val=f'<c r="B{n}"><v>{v}</v></c>' if v is not None else f'<c r="B{n}"><f>1+1</f><v>999998</v></c>'
            cells.append(f'<row r="{n}"><c r="A{n}" t="inlineStr"><is><t>{k}</t></is></c>{val}</row>')
        self.book.write_bytes(fixture(sheet='<sheetData>'+''.join(cells)+'</sheetData>'))
        self.original={p:p.read_bytes() for p in folder.iterdir()}
        self.store=LocalProjects(root/"db.sqlite")
        key=self.store.register("alice","project",str(folder),csv_grant={"name":"a.csv","sha256":hashlib.sha256(self.csv.read_bytes()).hexdigest()},xlsx_grant=GRANT)
        self.store.select("alice",key);self.p=self.store.open_selected("alice");self.addCleanup(self.p.close)
        _,_,catalog=self.store.source_catalog("alice")
        f={x["file"]:x for x in catalog["files"]}
        def sel(n,loc,end):
            d=f[n];return (d["fileId"],d["sha256"],loc,1,2,1,end)
        self.w=sel(self.doc.name,1,7);self.c=sel(self.csv.name,None,6);self.x=sel(self.book.name,GRANT["sheet"],5)
        self.out=tempfile.TemporaryDirectory(prefix="eva-report-output-")
        self.addCleanup(self.out.cleanup);self.output=TempOutput(self.out.name)
        self.current=lambda *_:True

    def call(self,l,r,current=None):
        return deliver_keyed_numeric_comparison(self.p,self.p.ticket,l,r,"amount","USD",current or self.current,lambda x:x)

    def test_csv_and_xlsx_word_with_confirmed_report(self):
        a=self.call(self.c,self.w);b=self.call(self.w,self.x)
        pairs={p["key"]:p for p in a["pairs"] if "key" in p}
        self.assertEqual((pairs["A"]["leftRows"],pairs["A"]["rightRows"],pairs["A"]["delta"]),([1],[2],"3"))
        self.assertEqual(pairs["B"]["delta"],"2")
        self.assertEqual(pairs["D"]["state"],"ambiguous_key")
        self.assertEqual(pairs["H"]["state"],"not_comparable")
        by={p["key"]:p for p in b["pairs"] if "key" in p}
        self.assertEqual(by["A"]["delta"],"2");self.assertEqual(by["B"]["state"],"equal")
        self.assertEqual(by["F"]["state"],"not_comparable")
        self.assertNotIn("999998",str(b));self.assertNotIn("nested secret",str(b))
        self.assertEqual((b["leftSelection"],b["rightSelection"]),(self.w,self.x))
        args=(self.p,self.p.ticket,self.w,self.x,"amount","USD",self.current,self.output)
        draft=report.preview(*args);saved=report.save(*args,draft["binding"],lambda *s:s==draft["binding"])
        path=Path(saved["path"]);raw=path.read_bytes()
        self.assertEqual(hashlib.sha256(raw).hexdigest(),saved["sha256"])
        self.assertIn("Word table: 1",draft["text"]);self.assertIn(self.w[1],draft["text"]);self.assertIn(self.x[1],draft["text"])
        with zipfile.ZipFile(path) as z:
            self.assertIsNone(z.testzip());xml=ET.fromstring(z.read("word/document.xml"))
        ns={"w":"http://schemas.openxmlformats.org/wordprocessingml/2006/main"}
        self.assertEqual("\n".join("".join(p.itertext()) for p in xml.findall(".//w:p",ns)),draft["text"])
        self.assertEqual(self.original,{p:p.read_bytes() for p in self.original})
        print("WORD-XLSX DOCX bytes",len(raw),"sha256",saved["sha256"])

    def test_merged_nested_missing_and_wrong_selector(self):
        for table_no,end in ((2,1),(3,1),(4,1),(1,8)):
            with self.subTest(table=table_no,end=end),self.assertRaises(Refused):
                self.call(self.c,self.w[:2]+(table_no,1,2,1,end))
        with self.assertRaises(Refused):self.call(self.c,self.w[:2]+("1",)+self.w[3:])
        with self.assertRaises(Refused):self.call(self.w,self.x[:2]+(1,)+self.x[3:])

    def test_refusal_of_fields_and_hidden(self):
        for value in ('<w:p><w:fldSimple w:instr="SUM(ABOVE)"><w:r><w:t>999999</w:t></w:r></w:fldSimple></w:p>',
                      '<w:p><w:r><w:rPr><w:vanish/></w:rPr><w:t>hidden</w:t></w:r></w:p>'):
            path=Path(self.tmp.name)/"bad.docx"
            raw=word(path,special=value)
            with self.assertRaises(ParseRefused):docx_segments(raw,literal_only=True,literal_tables=True,single=True,table_selection=(1,1,2,1,7))

    def test_no_delivery_on_revoked_or_stale(self):
        args=(self.p,self.p.ticket,self.w,self.x,"amount","USD",self.current,self.output)
        draft=report.preview(*args)
        with self.assertRaises(PermissionError):report.save(*args,draft["binding"],lambda *_:False)
        self.p.close()
        self.doc.write_bytes(self.original[self.doc]+b"changed")
        fresh=self.store.open_selected("alice");self.addCleanup(fresh.close)
        args=(fresh,fresh.ticket,self.w,self.x,"amount","USD",self.current,self.output)
        with self.assertRaises((PermissionError,Refused)):report.save(*args,draft["binding"],lambda *_:True)
        self.assertFalse(list(Path(self.out.name).iterdir()))