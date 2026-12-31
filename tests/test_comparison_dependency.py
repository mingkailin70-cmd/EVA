import os,tempfile,unittest
from pathlib import Path
from unittest.mock import patch
from tests.test_xlsx_numeric_copy import fixture
from local_projects import LocalProjects
from file_copy_picker import NativeFilePicker
from file_copy_registry import FileCopyRegistry
from comparison_copy_dependency import capture_comparison,ComparisonWriteCommit
from project_files import Refused
import hashlib,project_xlsx as x

def sha(p):return hashlib.sha256(p.read_bytes()).hexdigest()
class Bound(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory(dir=Path(__file__).resolve().parents[1])
        self.addCleanup(self.temp.cleanup)
        root=Path(self.temp.name);self.folder=root/"p";self.folder.mkdir()
        self.csv=self.folder/"a.csv";self.csv.write_bytes(b"key,38.75\n")
        self.xlsx=self.folder/"b.xlsx";self.xlsx.write_bytes(fixture())
        self.before=(sha(self.csv),sha(self.xlsx))
        self.store=LocalProjects(root/"registry")
        key=self.store.register("alice","project",str(self.folder),csv_grant={"name":"a.csv","sha256":self.before[0]},xlsx_grant={"name":"b.xlsx","sheet":"Budget"})
        self.store.select("alice",key);p=self.store.open_selected("alice")
        try:
            _,gen,catalog=self.store.source_catalog("alice")
            f={c["file"]:c for c in catalog["files"]}
            l=(f["a.csv"]["fileId"],self.before[0],None,2,1,1)
            r=(f["b.xlsx"]["fileId"],self.before[1],"Budget",2,1,1)
            _,self.receipt=capture_comparison(p,p.ticket,l,r,"variance","USD",lambda *a:a==("alice",key,gen,l,r,"variance","USD","explicit_position"))
        finally:p.close()
        self.picker=NativeFilePicker();self.addCleanup(self.picker.shutdown)
        self.registry=FileCopyRegistry(self.picker,self.store,lambda owner:1 if owner=="alice" else None)
        self.gates=patch.dict(os.environ,{"EVA_XLSX_NUMERIC_COPY":"1"});self.gates.start();self.addCleanup(self.gates.stop)
        self.target=self.folder/"out.xlsx"
    def prepare(self,current,**kw):
        task=self.registry.request("alice",{"action":"offer"})["id"]
        q=self.picker.choose_local(task,self.xlsx,self.target.name,numeric=("Budget","C1","-26.25"))
        self.assertEqual(q["new"],"-26.25")
        args=dict(receipt=self.receipt,offset=0,task=task,target=self.target.name,sheet="Budget",cell="C1",current=current);args.update(kw)
        return task,ComparisonWriteCommit(**args)
    def test_drift_after_preview(self):
        task,commit=self.prepare(lambda *_:True)
        self.csv.write_bytes(b"key,99\n")
        with self.assertRaises(PermissionError):self.picker.confirm_local(task,comparison_commit=commit)
        self.assertFalse(self.target.exists());self.assertEqual(sha(self.xlsx),self.before[1])
    def test_same_bytes_replacement(self):
        task,commit=self.prepare(lambda *_:True)
        other=self.folder/"replacement.csv";other.write_bytes(self.csv.read_bytes())
        os.replace(other,self.csv)
        with self.assertRaises(PermissionError):self.picker.confirm_local(task,comparison_commit=commit)
        self.assertFalse(self.target.exists())
    def test_at_publish_handles_and_revocation(self):
        attempted=[]
        def current(*binding):
            if list(self.folder.glob(".eva-*.tmp")):
                with self.assertRaises(OSError):self.csv.write_bytes(b"bad")
                with self.assertRaises(OSError):os.replace(self.xlsx,self.folder/"bad.xlsx")
                attempted.append(True)
                return False
            return True
        task,commit=self.prepare(current)
        with self.assertRaises(PermissionError):self.picker.confirm_local(task,comparison_commit=commit)
        self.assertTrue(attempted);self.assertFalse(self.target.exists())
        self.assertEqual((sha(self.csv),sha(self.xlsx)),self.before)
        self.assertEqual(list(self.folder.glob(".eva-*.tmp")),[])
    def test_native_acl_revoked_during_final_comparison_check(self):
        def current(*binding):
            if list(self.folder.glob(".eva-*.tmp")):
                self.registry.acl=lambda owner:None
            return True
        task,commit=self.prepare(current)
        with self.assertRaises(PermissionError):
            self.picker.confirm_local(task,comparison_commit=commit)
        self.assertIsNone(self.registry.acl("alice"))
        self.assertFalse(self.target.exists())
        self.assertEqual(list(self.folder.glob(".eva-*.tmp")),[])
        self.assertEqual((sha(self.csv),sha(self.xlsx)),self.before)

    def test_numeric_gate_closed_after_preview(self):
        task,commit=self.prepare(lambda *_:True)
        with patch.dict(os.environ,{"EVA_XLSX_NUMERIC_COPY":"0"}):
            with self.assertRaises(PermissionError):
                self.picker.confirm_local(task,comparison_commit=commit)
        self.assertFalse(self.target.exists())

    def test_success_and_binding(self):
        task,commit=self.prepare(lambda *_:True,cell="B1")
        with self.assertRaises(PermissionError):self.picker.confirm_local(task,comparison_commit=commit)
        self.assertFalse(self.target.exists())
        task,commit=self.prepare(lambda *_:True)
        result=self.picker.confirm_local(task,comparison_commit=commit)
        self.assertEqual(result["sha256"],sha(self.target))
        self.assertEqual((sha(self.csv),sha(self.xlsx)),self.before)
        parsed=x.read(self.target.read_bytes(),{"name":"out.xlsx","sheet":"Budget"})
        self.assertIn(("C1","-26.25"),[(c["cell"],c["quote"]) for c in parsed["cells"]])
