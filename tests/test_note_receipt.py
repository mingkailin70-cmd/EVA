import hashlib
from pathlib import Path
import tempfile,time,unittest
from unittest.mock import patch
import note_window as n,web_tools as w

class NoteReceiptTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        n._pending.clear();self.addCleanup(n._pending.clear)
        self.path=Path(self.tmp.name)/"fixture.txt";self.path.touch()
        self.target=(101,202,303,"EVA-fixture",("notepad.exe",123))
        self.text="synthetic draft";self.digest=hashlib.sha256(self.text.encode()).hexdigest()
    def grant(self,owner="alice",receipt="new-receipt",end=None):
        n._pending[owner]=(time.monotonic()+60 if end is None else end,self.target,self.digest,self.path,receipt)
    def test_stale_and_cross_owner_receipts_do_not_consume_new(self):
        self.grant()
        with patch.object(n,"_write") as write:
            for owner,p in (("alice",{"action":"undo","id":"old-search"}),("alice",{"action":"undo","receipt":"old-receipt"}),("bob",{"action":"undo","receipt":"new-receipt"}),("alice",{"action":"undo","receipt":None}),("alice",{"action":"undo","receipt":"new-receipt","id":"old"})):
                with self.assertRaises(ValueError):w.run(p,owner,None)
            self.assertIn("alice",n._pending);write.assert_not_called()
    def test_matching_receipt_undo_only_once_with_sha(self):
        self.grant()
        with patch.object(n,"_send",return_value=0),patch.object(n,"_read",return_value=self.text),patch.object(n,"_write") as write:
            self.assertEqual(w.run({"action":"undo","receipt":"new-receipt","session":"alice"},"alice",None),{"state":"undone"})
            write.assert_called_once_with(self.target,self.text,"")
            with self.assertRaises(ValueError):n.undo("alice","new-receipt")
    def test_user_edit_saved_file_expiry_or_identity_change(self):
        with patch.object(n,"_send",return_value=0),patch.object(n,"_read",return_value="user changed"),patch.object(n,"_write") as write:
            self.grant();self.assertRaises(ValueError,n.undo,"alice","new-receipt")
            self.grant(end=0);self.assertRaises(ValueError,n.undo,"alice","new-receipt")
            self.path.write_text("saved");self.grant();self.assertRaises(ValueError,n.undo,"alice","new-receipt")
            self.path.write_text("");self.grant();write.assert_not_called()
        with patch.object(n,"_notepad",return_value=("notepad.exe",124)),patch.object(n,"_write") as write:
            self.assertRaises(ValueError,n.undo,"alice","new-receipt");write.assert_not_called()
    def test_synthetic_deliver_receipt_generated_after_readback(self):
        with patch.object(n.tempfile,"gettempdir",return_value=self.tmp.name),patch.object(n,"_windows",side_effect=[{},{101:202}]),patch.object(n,"_text",side_effect=lambda *a:next(Path(self.tmp.name).glob("EVA-*.txt")).stem),patch.object(n,"_editor",return_value=303),patch.object(n,"_notepad",return_value=("notepad.exe",123)),patch.object(n.subprocess,"Popen") as launch,patch.object(n,"_write") as write:
            result=n.deliver("alice",self.text)
            self.assertEqual(result["state"],"read_back");self.assertEqual(result["value_sha256"],self.digest)
            self.assertEqual(n._pending["alice"][4],result["receipt"])
            self.assertEqual(n._pending["alice"][1][-1],("notepad.exe",123));launch.assert_called_once();write.assert_called_once()
        n._pending.clear()
        with patch.object(n.tempfile,"gettempdir",return_value=self.tmp.name),patch.object(n,"_windows",side_effect=[{},{101:202}]),patch.object(n,"_text",side_effect=lambda *a:sorted(Path(self.tmp.name).glob("EVA-*.txt"),key=lambda x:x.stat().st_mtime_ns)[-1].stem),patch.object(n,"_editor",return_value=303),patch.object(n,"_notepad",return_value=("notepad.exe",123)),patch.object(n.subprocess,"Popen"),patch.object(n,"_write",side_effect=OSError("read-back failed")):
            self.assertRaises(OSError,n.deliver,"alice",self.text);self.assertNotIn("alice",n._pending)
