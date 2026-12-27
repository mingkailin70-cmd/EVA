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
