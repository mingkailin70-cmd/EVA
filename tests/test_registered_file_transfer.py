"""Real local NTFS cross-directory transfer through existing copy/undo primitives."""
from contextlib import closing
from hashlib import sha256
from pathlib import Path
import os
import sqlite3
import tempfile
import unittest
from unittest.mock import patch

from goal_host import GoalHost,Denied
from index_jobs import IndexJobs
from project_files import open_checked,Close,identity
from registered_file_transfer import RegisteredFileTransfer


def file_id(path,directory=False):
    h=open_checked(path,directory)
    try:return identity(h)
    finally:Close(h)


class TransferTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory(dir=Path(__file__).resolve().parents[1])
        self.addCleanup(self.tmp.cleanup)
        root=Path(self.tmp.name)
        self.a=root/"input";self.a.mkdir()
        self.b=root/"approved-output";self.b.mkdir()
        self.source=self.a/"report.txt"
        self.source.write_bytes(b"synthetic document exact bytes")
        self.target=self.b/self.source.name
        self.body=self.source.read_bytes()
        def connect():
            db=sqlite3.connect(root/"acl.sqlite",timeout=2);db.row_factory=sqlite3.Row
            return db
        self.connect=connect
        with closing(connect()) as db,db:
            db.executescript("""CREATE TABLE memory_access(session TEXT PRIMARY KEY);
              CREATE TABLE memory_acl_epoch(session TEXT PRIMARY KEY,rev INTEGER NOT NULL);
              INSERT INTO memory_access VALUES('alice');
              INSERT INTO memory_acl_epoch VALUES('alice',1);""")
        self.host=GoalHost(connect)
        self.jobs=IndexJobs(connect,connect,self.host,None)
        self.registry=dict(source_root=str(self.a),source_root_id=file_id(self.a,True),
            source=self.source.name,source_file_id=file_id(self.source),
            source_sha256=sha256(self.body).hexdigest(),destination_root=str(self.b),
            destination_root_id=file_id(self.b,True),target=self.target.name,revision="grant-1")
        self.enterContext(patch.dict(os.environ,{"EVA_FILE_COPY_UNDO":"1","EVA_FILE_RENAME":"1"}))

    def session(self):
        def registered(*scope):
            return self.registry if scope==("alice","session","task","selection-1") else None
        s=RegisteredFileTransfer(self.jobs,"alice","session","task",registered)
        self.addCleanup(s.close)
        return s

    def test_actual_copy_readback_and_separate_non_destructive_undo(self):
        s=self.session()
        p=s.preview("selection-1")
        self.assertEqual(p["source_directory"],str(self.a))
        self.assertEqual(p["destination_directory"],str(self.b))
        self.assertEqual(p["sha256"],self.registry["source_sha256"])
        self.assertFalse(self.target.exists())
        out=s.confirm(p["token"],confirmed=True)
        self.assertEqual(out["state"],"copied")
        self.assertNotIn("local_copy_receipt",out)
        self.assertEqual(out["sha256"],sha256(self.target.read_bytes()).hexdigest())
        self.assertEqual(self.target.read_bytes(),self.body)
        self.assertNotEqual(file_id(self.target),file_id(self.source))
        self.assertEqual(self.source.read_bytes(),self.body)
        with self.assertRaises(Denied):s.confirm(p["token"],confirmed=True)
        old=file_id(self.target)
        undo=s.preview_undo()
        recovery=self.b/undo["target"]
        self.assertFalse(recovery.exists())
        self.assertTrue(self.target.exists())
        result=s.confirm_undo(undo["token"],confirmed=True)
        self.assertEqual(result["state"],"copy_undone")
        self.assertFalse(self.target.exists())
        self.assertEqual(file_id(recovery),old)
        self.assertEqual(recovery.read_bytes(),self.body)
        self.assertEqual(self.source.read_bytes(),self.body)
        with self.assertRaises(Denied):s.confirm_undo(undo["token"],confirmed=True)

    def test_conflict_and_destination_identity_swap_no_overwrite(self):
        s=self.session();p=s.preview("selection-1")
        self.target.write_bytes(b"occupied")
        with self.assertRaises(FileExistsError):s.confirm(p["token"],confirmed=True)
        self.assertEqual(self.target.read_bytes(),b"occupied")
        self.assertFalse(list(self.b.glob(".eva-*.tmp")))
        self.target.unlink()
        s=self.session();p=s.preview("selection-1")
        moved=self.b.with_name("replaced-output")
        self.b.rename(moved);self.b.mkdir()
        with self.assertRaises(PermissionError):s.confirm(p["token"],confirmed=True)
        self.assertFalse(self.target.exists())
        self.assertEqual(self.source.read_bytes(),self.body)

    def test_replaced_source_rejected_before_preview_and_revocation_before_copy(self):
        original_id=self.registry["source_file_id"]
        old=self.a/"previous.txt";self.source.rename(old)
        self.source.write_bytes(self.body)
        self.assertNotEqual(file_id(self.source),original_id)
        s=self.session()
        with self.assertRaises(PermissionError):s.preview("selection-1")
        self.assertFalse(self.target.exists())
        self.registry["source_file_id"]=file_id(self.source)
        s=self.session();p=s.preview("selection-1")
        with self.host.access_change("alice",False):
            with closing(self.connect()) as db,db:
                db.execute("DELETE FROM memory_access")
                db.execute("UPDATE memory_acl_epoch SET rev=rev+1")
        with patch("file_copy_port.pinned_bytes",side_effect=AssertionError("revoked file read")):
            with self.assertRaises(Denied):s.confirm(p["token"],confirmed=True)
        self.assertFalse(self.target.exists())

    def test_substituted_copy_cannot_be_undone_and_readback_uncertainty(self):
        s=self.session();p=s.preview("selection-1");s.confirm(p["token"],confirmed=True)
        kept=self.b/"previous-copy.txt";self.target.rename(kept)
        self.target.write_bytes(self.body)
        with patch("file_copy_port.msvcrt.open_osfhandle",side_effect=AssertionError("substituted copy read")):
            with self.assertRaises(Denied):s.preview_undo()
        self.assertEqual(self.target.read_bytes(),self.body)
        self.assertEqual(kept.read_bytes(),self.body)
        self.target.unlink()
        s=self.session();p=s.preview("selection-1")
        from file_copy_port import read_pinned
        def uncertain(root,name,*args,**kwargs):
            if root==self.b:raise OSError("synthetic target readback failure")
            return read_pinned(root,name,*args,**kwargs)
        with patch("file_copy_port.read_pinned",side_effect=uncertain):
            with self.assertRaisesRegex(OSError,"copy_result_unknown"):
                s.confirm(p["token"],confirmed=True)
        self.assertTrue(self.target.exists()) # possible write, not claimed zero
        self.assertEqual(self.source.read_bytes(),self.body)
        with self.assertRaises(Denied):s.confirm(p["token"],confirmed=True)


if __name__=="__main__":
    unittest.main()
