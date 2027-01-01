import hashlib,tempfile,unittest
from pathlib import Path
from local_projects import LocalProjects
from project_files import Refused
from project_numeric_compare import deliver_keyed_numeric_comparison
from tests.test_project_kb_xlsx import fixture,GRANT

class KeyedCompare(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        root=Path(self.tmp.name);folder=root/"project";folder.mkdir()
        a=b"A,0.1,SECRET\nB,100\nD,2\nD,3\nONLYLEFT,4\n,555\ncase,6\nN,8\nF,10\nOUTSIDE,9900\n"
        rows=[("B","100"),("A","0.3"),("D","12"),("ONLYRIGHT","12"),("Case","20"),("F",None)]
        cells=[]
        for n,(k,v) in enumerate(rows,1):
            val=f'<c r="B{n}"><v>{v}</v></c>' if v is not None else f'<c r="B{n}"><f>1+1</f><v>999998</v></c>'
            cells.append(f'<row r="{n}"><c r="A{n}" t="inlineStr"><is><t>{k}</t></is></c>{val}</row>')
        cells.append('<row r="7"><c r="A7"><v>45292</v></c><c r="B7"><v>9999</v></c></row>')
        cells.append('<row r="8"><c r="A8"><f>1+1</f><v>2</v></c><c r="B8"><v>8888</v></c></row>')
        cells.append('<row r="9"><c r="A9" t="inlineStr"><is><t>N</t></is></c><c r="B9"><v>9</v></c></row>')
        self.csv=folder/"a.csv"
        self.csv.write_bytes(a)
        (folder/GRANT["name"]).write_bytes(fixture(sheet='<sheetData>'+''.join(cells)+'</sheetData>'))
        store=LocalProjects(root/"db.sqlite")
        key=store.register("alice","project",str(folder),csv_grant={"name":"a.csv","sha256":hashlib.sha256(a).hexdigest()},xlsx_grant=GRANT)
        store.select("alice",key);self.p=store.open_selected("alice");self.addCleanup(self.p.close)
        _,_,catalog=store.source_catalog("alice")
        files={f["file"]:f for f in catalog["files"]}
        f,g=files["a.csv"],files[GRANT["name"]]
        self.left=(f["fileId"],f["sha256"],None,1,2,1,9)
        self.right=(g["fileId"],g["sha256"],GRANT["sheet"],1,2,1,9)
    def call(self,left=None,right=None,current=lambda *_:True,send=lambda x:x):
        return deliver_keyed_numeric_comparison(self.p,self.p.ticket,left or self.left,right or self.right,"amount","USD",current,send)
    def test_reordered_duplicates_missing_and_exact(self):
        d=self.call()
        by={p["key"]:p for p in d["pairs"] if "key" in p}
        self.assertEqual((by["A"]["leftRows"],by["A"]["rightRows"],by["A"]["delta"]),([1],[2],"0.2"))
        self.assertEqual(by["B"]["state"],"equal")
        self.assertEqual(by["N"]["delta"],"1")
        self.assertEqual((by["D"]["state"],by["D"]["leftRows"]),("ambiguous_key",[3,4]))
        self.assertNotIn("left",by["D"]);self.assertNotIn("delta",by["D"])
        for key in ("ONLYLEFT","ONLYRIGHT","case","Case"):
            self.assertEqual(by[key]["state"],"unmatched_key")
            self.assertNotIn("left",by[key])
        self.assertEqual(by["F"]["state"],"not_comparable")
        missing=[p for p in d["pairs"] if p["state"]=="missing_or_nontext_key"]
        self.assertEqual([(p["leftRows"],p["rightRows"]) for p in missing],[([6],[]),([],[7]),([],[8])])
        # Version and selection IDs are asserted exactly. Their random hex
        # digits can contain a short fixture value without disclosing a cell.
        self.assertEqual(d["generation"], self.p.generation)
        payload = {k:v for k,v in d.items() if k not in ("generation","leftSelection","rightSelection")}
        for private in ("SECRET","OUTSIDE","9900","999998","45292","555","9999","8888"):
            self.assertNotIn(private,str(payload))
        self.assertFalse(d["unitVerified"])
        self.assertEqual(d["leftSelection"],self.left)
        self.assertEqual(d["rightSelection"],self.right)
    def test_explicit_scope_and_mismatched_hash(self):
        with self.assertRaises(Refused):self.call(left=self.left[:3]+(2,2)+self.left[5:])
        with self.assertRaises(Refused):self.call(right=self.right[:1]+("0"*64,)+self.right[2:])
        with self.assertRaises(Refused):self.call(right=self.right[:5]+(1,34))
        with self.assertRaises(Refused):self.call(right=self.left)
        d=self.call(right=self.right[:5]+(1,2))
        self.assertEqual(next(p for p in d["pairs"] if p.get("key")=="N")["state"],"unmatched_key")
    def test_revocation_at_delivery(self):
        calls=[]
        def current(*scope):calls.append(scope);return len(calls)==1
        with self.assertRaises(PermissionError):self.call(current=current,send=lambda x:self.fail("leaked"))
        self.assertEqual(len(calls),2)
        self.assertEqual(calls[0],calls[1])
        self.assertEqual(calls[0][-1],"explicit_text_key")
    def test_changed_file_denies(self):
        self.csv.write_bytes(b"A,500\n")
        with self.assertRaises((Refused,PermissionError)):self.call(send=lambda x:self.fail("leaked"))
