import hashlib
from pathlib import Path
import tempfile
import unittest
import os
from file_copy_port import FileCopy, filename

class CopyTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.source = self.root / "source.txt"
        self.source.write_bytes("测试源文件".encode())
        self.allowed = True
    def tearDown(self): self.tmp.cleanup()
    def job(self): return FileCopy("alice",self.root,"source.txt","copy.txt",lambda owner:self.allowed and owner=="alice")
    def test_success(self):
        j=self.job(); p=j.preview("alice")
        result=j.confirm("alice",p["token"])
        self.assertEqual(result["sha256"],hashlib.sha256(self.source.read_bytes()).hexdigest())
        self.assertEqual(self.source.read_bytes(),(self.root/"copy.txt").read_bytes())
        with self.assertRaises(PermissionError): j.confirm("alice",p["token"])
    def test_cancel_owner_revoke(self):
        j=self.job(); p=j.preview("alice")
        with self.assertRaises(PermissionError): j.confirm("bob",p["token"])
        j.cancel("alice")
        with self.assertRaises(PermissionError): j.confirm("alice",p["token"])
        j=self.job(); p=j.preview("alice"); self.allowed=False
        with self.assertRaises(PermissionError): j.confirm("alice",p["token"])
        self.assertFalse((self.root/"copy.txt").exists())
    def test_changed_and_no_overwrite(self):
        j=self.job(); p=j.preview("alice"); self.source.write_bytes(b"changed")
        with self.assertRaises(PermissionError): j.confirm("alice",p["token"])
        j=self.job(); p=j.preview("alice"); target=self.root/"copy.txt"; target.write_bytes(b"occupied")
        with self.assertRaises(FileExistsError): j.confirm("alice",p["token"])
        self.assertEqual(target.read_bytes(),b"occupied")
    def test_links_and_names(self):
        for n in ("../a.txt","a:stream.txt","CON.txt","a.exe","a.txt "):
            with self.assertRaises(ValueError): filename(n)
        os.link(self.source,self.root/"linked.txt")
        with self.assertRaises(ValueError): self.job()
