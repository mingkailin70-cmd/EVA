import hashlib
from pathlib import Path
import tempfile
import unittest
from file_copy_picker import NativeFilePicker

class PickerTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.src = self.root / "abc.txt"
        self.src.write_bytes(b"synthetic")
        self.p = NativeFilePicker()
        self.results = []
        self.active = True
    def tearDown(self):
        self.p.shutdown()
        self.tmp.cleanup()
    def offer(self):
        return self.p.offer_file("alice", lambda owner, task: self.active,
            lambda owner, root: owner == "alice" and root == self.root, self.results.append)
    def test_reviewed_line_copy_preserves_other_bytes(self):
        from unittest.mock import patch
        raw=b"\xef\xbb\xbfone\r\nrepeat\nrepeat\rend"
        self.src.write_bytes(raw)
        target=self.root/"revised.txt"
        with patch.dict("os.environ",EVA_TEXT_LINE_COPY="1"):
            task=self.offer()
            view=self.p.choose_local(task,self.src,target.name,text_line=(3,"new"))
            self.assertEqual((view["line"],view["old"],view["new"]),(3,"repeat","new"))
            self.assertFalse(target.exists())
            receipt=self.p.confirm_local(task)
        self.assertEqual(self.src.read_bytes(),raw)
        self.assertEqual(target.read_bytes(),raw.replace(b"repeat\r",b"new\r"))
        self.assertEqual(receipt["sha256"],hashlib.sha256(target.read_bytes()).hexdigest())

    def test_select_and_confirm(self):
        task = self.offer()
        self.assertEqual(self.p.status_owner("alice",task),{"id":task,"state":"await_native"})
        q = self.p.choose_local(task,self.src,"new.txt")
        self.assertNotIn("token",q)
        self.assertFalse((self.root/"new.txt").exists())
        r = self.p.confirm_local(task)
        self.assertEqual(self.results,[r])
        self.assertEqual(r["sha256"],hashlib.sha256(self.src.read_bytes()).hexdigest())
        self.assertEqual((self.root/"new.txt").read_bytes(),self.src.read_bytes())
        with self.assertRaises(PermissionError): self.p.confirm_local(task)
    def test_scope_and_cancel(self):
        task = self.offer()
        with self.assertRaises(PermissionError): self.p.status_owner("bob",task)
        with self.assertRaises(PermissionError): self.p.cancel_owner("bob",task)
        with self.assertRaises(PermissionError): self.p.choose_local(task,self.root.parent/"outside.txt","x.txt")
        self.p.choose_local(task,self.src,"new.txt")
        self.p.cancel_owner("alice",task)
        with self.assertRaises(PermissionError): self.p.confirm_local(task)
        self.assertFalse((self.root/"new.txt").exists())
    def test_collision_and_revocation(self):
        task=self.offer()
        self.p.choose_local(task,self.src,"new.txt")
        (self.root/"new.txt").write_bytes(b"existing")
        with self.assertRaises(FileExistsError): self.p.confirm_local(task)
        self.assertEqual((self.root/"new.txt").read_bytes(),b"existing")
        self.assertEqual(self.results,[])
        task=self.offer()
        self.p.choose_local(task,self.src,"new2.txt")
        self.active=False
        with self.assertRaises(PermissionError): self.p.confirm_local(task)
        self.assertFalse((self.root/"new2.txt").exists())
