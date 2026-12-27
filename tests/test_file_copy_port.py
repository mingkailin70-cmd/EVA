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

    def test_published_identity_must_match_even_for_identical_bytes(self):
        from unittest.mock import patch
        from file_copy_port import read_pinned
        job = self.job()
        token = job.preview("alice")["token"]
        def replaced(root, name):
            path = root / name
            path.rename(root / "original-copy.txt")
            path.write_bytes(self.source.read_bytes())
            return read_pinned(root, name)
        with patch("file_copy_port.read_pinned", replaced):
            with self.assertRaisesRegex(OSError, "copy_result_unknown"):
                job.confirm("alice", token)
        with self.assertRaises(PermissionError):
            job.confirm("alice", token)

    def test_cancel_before_commit_cleans_exclusive_stage(self):
        job = self.job()
        token = job.preview("alice")["token"]
        job.current = lambda owner: not any(self.root.glob(".eva-*.tmp"))
        with self.assertRaises(PermissionError):
            job.confirm("alice", token)
        self.assertEqual(list(self.root.iterdir()), [self.source])
