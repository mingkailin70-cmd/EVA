import hashlib,tempfile,unittest
from pathlib import Path
from unittest.mock import patch
import office_preview as office
import public_web as web
from research_desk import ResearchDesk

class ExcelRowsTests(unittest.TestCase):
    def test_exact_line_and_utf16_bounds(self):
        self.assertEqual(office.rows_count("first\n\nlast\n"),4)
        for bad in ("x\r\ny", "x\0y", "x\n"*256, "𠀀"*2049, "a"*4097, "a\n"*256, ("a"*4096+"\n")*8):
            with self.subTest(bad=len(bad)),self.assertRaises(ValueError):office.rows_count(bad)
    def test_receipt_scope_replay_and_no_format_for_oversize(self):
        with tempfile.TemporaryDirectory() as root,patch.object(web,"network",return_value=1),patch("office_preview.save_copy") as save:
            desk=ResearchDesk(root);page=dict(url="https://docs.python.org/demo",passages=["public\n=1+1"])
            offer=desk.offer_excerpt("alice","q",page,1)
            req=dict(action="save",application="ExcelRows",id=offer["id"],nonce=offer["rowsNonce"])
            for owner,bad in (("bob",req),("alice",dict(req,nonce=offer["nonce"])),("alice",dict(req,draft="private"))):
                with self.assertRaises((ValueError,PermissionError)):desk.request(owner,bad)
            save.assert_not_called();desk.request("alice",req)
            self.assertEqual(save.call_args.args[:2],("ExcelRows",offer["draft"]))
            with self.assertRaises(PermissionError):desk.request("alice",dict(req,application="Word",nonce=offer["wordNonce"]))
            oversized=desk.offer_excerpt("alice","q",dict(page,passages=["a"*4097]),1)
            self.assertIsNone(oversized["rowsNonce"]);self.assertTrue(oversized["nonce"])
    def test_publish_requires_exact_rows_reopen_receipt(self):
        with tempfile.TemporaryDirectory() as root:
            before=hashlib.sha256(b"source").hexdigest();text="a\n=1+1\n"
            def fake(kind,value,keep,*,guard,stage):
                self.assertEqual((kind,value,keep),("ExcelRows",text,False))
                (stage/"blank.xlsx").write_bytes(b"source");(stage/"copy.xlsx").write_bytes(b"copy")
                return b"COPY_OK:"+before.upper().encode()+b"\nREAD_OK\nROWS_OK:2\n"
            with patch("office_preview.deliver",side_effect=fake):
                with self.assertRaises(office.PreviewUnavailable):office.save_copy("ExcelRows",text,lambda:None,root)
            self.assertFalse(list(Path(root).iterdir()))
            def success(*a,**kw):return fake(*a,**kw)+b"ROWS_OK:3\n"
            with patch("office_preview.deliver",side_effect=success):
                r=office.save_copy("ExcelRows",text,lambda:None,root)
            self.assertEqual(r["rows"],3);self.assertEqual(r["original_sha256"],before)
            self.assertEqual(r["sha256"],hashlib.sha256((Path(root)/r["filename"]).read_bytes()).hexdigest())
