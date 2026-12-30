import os,tempfile,unittest
from pathlib import Path
from unittest.mock import patch
from file_copy_picker import NativeFilePicker
from file_rename_port import recovery_name
from tests.test_xlsx_numeric_copy import fixture
import project_xlsx as x
import zipfile,io

GATES={"EVA_XLSX_NUMERIC_COPY":"1","EVA_XLSX_TEXT_COPY":"1","EVA_FILE_RENAME":"1","EVA_FILE_COPY_UNDO":"1"}

def text_fixture():
    output=io.BytesIO()
    with zipfile.ZipFile(io.BytesIO(fixture())) as source, zipfile.ZipFile(output,"w") as target:
        for n in source.namelist():
            b=source.read(n)
            if n=="xl/worksheets/sheet1.xml":
                b=b.replace(b"<t>unchanged",b'<t xml:space="preserve">unchanged')
            target.writestr(n,b)
    return output.getvalue()

class OfficeCopyUndo(unittest.TestCase):
    def setUp(self):
        stack=patch.dict(os.environ,GATES)
        stack.start();self.addCleanup(stack.stop)
        self.tmp=tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root=Path(self.tmp.name)
        self.p=NativeFilePicker();self.addCleanup(self.p.shutdown)
        self.results=[]
    def offer(self,scope=("owner","project","generation")):
        return self.p.offer_file("alice",lambda *_:True,lambda *_:True,self.results.append,rename_scope=scope)
    def make(self,text=False):
        source=self.root/"source.xlsx"
        raw=text_fixture() if text else fixture()
        source.write_bytes(raw)
        target=self.root/"new.xlsx";task=self.offer()
        params={"xlsx_text":("Budget","A1","updated")} if text else {"numeric":("Budget","B1","-38.25")}
        self.p.choose_local(task,source,target.name,**params)
        self.assertFalse(target.exists())
        receipt=self.p.confirm_local(task)
        self.assertNotIn("local_copy_receipt",receipt)
        self.assertEqual(source.read_bytes(),raw)
        parsed=x.read(target.read_bytes(),{"name":target.name,"sheet":"Budget"})
        self.assertIn(("A1","updated") if text else ("B1","-38.25"),[(c["cell"],c["quote"]) for c in parsed["cells"]])
        return source,target,raw
    def verify_undo(self,text):
        source,target,original=self.make(text)
        output=target.read_bytes(); recovery=self.root/recovery_name(target.name)
        task=self.offer()
        preview=self.p.choose_local(task,target,recovery.name,rename_mode="copy_undo")
        self.assertEqual(preview["method"],"copy_undo")
        self.assertTrue(target.exists());self.assertFalse(recovery.exists())
        result=self.p.confirm_local(task)
        self.assertEqual(result["state"],"copy_undone")
        self.assertFalse(target.exists());self.assertEqual(recovery.read_bytes(),output)
        self.assertEqual(source.read_bytes(),original)
        self.assertNotIn("local_copy_receipt",result)
        with self.assertRaises(PermissionError):self.p.confirm_local(task)
    def test_numeric_workflow(self):self.verify_undo(False)
    def test_text_workflow(self):self.verify_undo(True)
    def test_changed_output_and_scope(self):
        source,target,original=self.make()
        recovery=self.root/recovery_name(target.name)
        target.write_bytes(target.read_bytes()+b"changed")
        task=self.offer()
        with self.assertRaises(PermissionError):self.p.choose_local(task,target,recovery.name,rename_mode="copy_undo")
        self.p.cancel_owner("alice",task)
        with self.assertRaises(PermissionError):
            self.p.choose_local(self.offer(("other",)),target,recovery.name,rename_mode="copy_undo")
        self.assertFalse(recovery.exists());self.assertEqual(source.read_bytes(),original)
        self.assertTrue(target.read_bytes().endswith(b"changed"))
