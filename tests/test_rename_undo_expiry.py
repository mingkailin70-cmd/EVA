import hashlib
import os
import time
from types import SimpleNamespace
import unittest
from unittest.mock import patch
from tests.test_file_scope_lifecycle import FileScopeTests

class RenameUndoExpiryTest(unittest.TestCase):
    setUp=FileScopeTests.setUp
    request=FileScopeTests.request
    preview=FileScopeTests.preview

    @patch.dict(os.environ, EVA_FILE_RENAME="1", EVA_FILE_FIND="1")
    def test_find_rename_receipt_expiry_after_undo_preview(self):
        # Real registered-root search and NTFS rename, not a synthetic write.
        task=self.request("offer")["id"]
        root,matches=self.picker.find_files_local(task,"source")
        self.assertEqual(len(matches),1)
        self.picker.choose_local(task,root/matches[0]["name"],self.dst.name,
                                 rename_mode="rename",listed=matches[0]["_listed"])
        self.assertTrue(self.src.exists())
        self.assertFalse(self.dst.exists())
        receipt=self.picker.confirm_local(task)
        self.assertEqual(receipt["state"],"renamed")
        self.assertEqual(receipt["sha256"],hashlib.sha256(self.dst.read_bytes()).hexdigest())
        self.assertFalse(self.src.exists())
        # Old receipt may expire while the next confirmation dialog is open.
        offset=0
        real=time.monotonic
        clock=SimpleNamespace(monotonic=lambda:real()+offset)
        with patch("file_copy_picker.time",clock):
            task=self.request("offer")["id"]
            root,matches=self.picker.find_files_local(task,"copy")
            self.assertEqual(len(matches),1)
            view=self.picker.choose_local(task,root/matches[0]["name"],self.src.name,
                                          rename_mode="undo",listed=matches[0]["_listed"])
            self.assertEqual(view["method"],"rename_undo")
            self.assertFalse(self.src.exists())
            self.assertEqual(self.dst.read_bytes(),b"synthetic")
            offset=61
            with self.assertRaises(PermissionError):
                self.picker.confirm_local(task)
        self.assertFalse(self.src.exists())
        self.assertEqual(self.dst.read_bytes(),b"synthetic")
        with self.assertRaises(PermissionError):
            self.picker.confirm_local(task)
        print("real NTFS rename preserved after expired undo",receipt["sha256"])