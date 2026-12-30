import hashlib,tempfile,unittest
from pathlib import Path
from local_projects import LocalProjects
from project_files import Refused
from project_numeric_compare import deliver_numeric_comparison
from tests.test_project_kb_xlsx import fixture,GRANT

class Compare(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        root=Path(self.tmp.name);folder=root/"project";folder.mkdir()
        a=b"item,0.1,SECRET\nnext,999999999999999999999999999999,hidden\nother,10\nblank,\n"
        s='<sheetData><row r="1"><c r="B1"><v>0.3</v></c></row><row r="2"><c r="B2"><v>1000000000000000000000000000000</v></c></row><row r="3"><c r="B3"><f>1+1</f><v>999998</v></c></row><row r="4"><c r="B4" t="b"><v>1</v></c></row></sheetData>'
        (folder/"a.csv").write_bytes(a)
        (folder/GRANT["name"]).write_bytes(fixture(sheet=s))
        store=LocalProjects(root/"db.sqlite")
        key=store.register("alice","project",str(folder),csv_grant={"name":"a.csv","sha256":hashlib.sha256(a).hexdigest()},xlsx_grant=GRANT)
        store.select("alice",key);self.p=store.open_selected("alice");self.addCleanup(self.p.close)
        _,_,catalog=store.source_catalog("alice")
        f={x["file"]:x for x in catalog["files"]}
        self.left=(f["a.csv"]["fileId"],f["a.csv"]["sha256"],None,2,1,4)
        g=f[GRANT["name"]];self.right=(g["fileId"],g["sha256"],GRANT["sheet"],2,1,4)
    def call(self,left=None,right=None,current=lambda *_:True,send=lambda x:x,unit="USD"):
        return deliver_numeric_comparison(self.p,self.p.ticket,left or self.left,right or self.right,"amount",unit,current,send)
    def test_exact_and_missing(self):
        d=self.call()
        self.assertEqual([p["state"] for p in d["pairs"]],["different","different","not_comparable","not_comparable"])
        self.assertEqual([p.get("delta") for p in d["pairs"]],["0.2","1",None,None])
        self.assertFalse(d["unitVerified"])
        self.assertNotIn("SECRET",str(d));self.assertNotIn("999998",str(d))
    def test_wrong_scope(self):
        for l,r in [(self.left,self.left),(self.left,self.right[:5]+(3,)),(self.left,self.right[:2]+("wrong",)+self.right[3:])]:
            with self.assertRaises(Refused):self.call(l,r)
        with self.assertRaises(Refused):self.call(unit="")
        with self.assertRaises(Refused):self.call(right=self.right[:1]+("0"*64,)+self.right[2:])
    def test_revocation(self):
        calls=[]
        def current(*scope):
            calls.append(scope);return len(calls)==1
        with self.assertRaises(PermissionError):self.call(current=current,send=lambda x:self.fail("leaked"))
        self.assertEqual(len(calls),2)
        self.assertEqual(calls[0],calls[1])
