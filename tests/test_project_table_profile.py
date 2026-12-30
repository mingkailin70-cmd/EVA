import hashlib,tempfile,unittest
from pathlib import Path
from local_projects import LocalProjects
from project_files import Refused
from project_table_profile import deliver_column_profile
from tests.test_project_kb_xlsx import fixture,GRANT

class Profile(unittest.TestCase):
 def setUp(self):
    self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup)
    root=Path(self.tmp.name);self.folder=root/"project";self.folder.mkdir()
    self.store=LocalProjects(root/"project.db")
 def register(self,name,raw,**grant):
    (self.folder/name).write_bytes(raw)
    key=self.store.register("alice","project",str(self.folder),**grant)
    self.store.select("alice",key);p=self.store.open_selected("alice");self.addCleanup(p.close)
    _,_,catalog=self.store.source_catalog("alice")
    source=next(x for x in catalog["files"] if x["file"]==name)
    return p,source
 def call(self,p,f,sheet,first,last,current=lambda *_:True):
    return deliver_column_profile(p,p.ticket,f["fileId"],f["sha256"],sheet,2,first,last,current,lambda d:d)
 def test_csv_selected_interval(self):
    raw=b"secret_a,12\r\nsecret_b,12\r\nsecret_c,\r\nsecret_d,x\r\nsecret_e,-3\r\n"
    p,f=self.register("a.csv",raw,csv_grant={"name":"a.csv","sha256":hashlib.sha256(raw).hexdigest()})
    d=self.call(p,f,None,1,5)
    self.assertEqual((d["positions"],d["literalValues"],d["duplicateLiteralValues"],d["blankOrAbsent"],d["numericTextLiterals"]),(5,4,1,1,3))
    self.assertNotIn("secret",str(d));self.assertNotIn("-3",str(d))
    with self.assertRaises(Refused):self.call(p,f,"wrong",1,5)
    with self.assertRaises(PermissionError):self.call(p,f,None,1,5,lambda *_:False)
 def test_xlsx_formula_and_error_are_not_blanks(self):
    sheet='<sheetData><row r="1"><c r="A1"><v>99</v></c><c r="B1"><v>7</v></c></row><row r="2"><c r="B2"><f>SUM(1,1)</f><v>999998</v></c></row><row r="3"><c r="B3" t="e"><v>#DIV/0!</v></c></row><row r="4"><c r="B4"><v>7</v></c></row></sheetData>'
    p,f=self.register(GRANT["name"],fixture(sheet=sheet),xlsx_grant=GRANT)
    d=self.call(p,f,GRANT["sheet"],1,4)
    self.assertEqual((d["literalValues"],d["duplicateLiteralValues"],d["rawNumericLiterals"],d["blankOrAbsent"],d["unclassifiedNonliteralPositions"]),(2,1,2,None,2))
    self.assertNotIn("999998",str(d));self.assertNotIn("DIV",str(d))
    with self.assertRaises(Refused):self.call(p,f,GRANT["sheet"],0,4)
 def test_revocation_while_guarding(self):
    raw=b"a,1\n"
    p,f=self.register("a.csv",raw,csv_grant={"name":"a.csv","sha256":hashlib.sha256(raw).hexdigest()})
    called=[]
    def current(*a):
        called.append(a);return len(called)==1
    with self.assertRaises(PermissionError):self.call(p,f,None,1,1,current)
    self.assertEqual(len(called),2)
