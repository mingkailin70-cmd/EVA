import hashlib
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from office_preview import save_copy, PreviewUnavailable
from research_desk import ResearchDesk
import public_web as web

class WordCopyTests(unittest.TestCase):
    def test_ticket_scope_and_single_use(self):
        with tempfile.TemporaryDirectory() as root, patch.object(web,"network",return_value=1), patch("office_preview.save_copy") as save:
            desk=ResearchDesk(root)
            offer=desk.offer_excerpt("alice","query",dict(url="https://docs.python.org/demo",passages=["public"]),1)
            r=dict(action="save",application="Word",id=offer["id"],nonce=offer["wordNonce"])
            for who, body in [("bob",r),("alice",dict(r,nonce=offer["nonce"])),("alice",dict(r,draft="private"))]:
                with self.assertRaises((PermissionError,ValueError)):desk.request(who,body)
            save.assert_not_called()
            desk.request("alice",r)
            self.assertEqual(save.call_args.args[:2],("Word",offer["draft"]))
            for app,token in [("Word",offer["wordNonce"]),("Excel",offer["nonce"]),("PowerPoint",offer["pptNonce"])]:
                with self.assertRaises(PermissionError):desk.request("alice",dict(r,application=app,nonce=token))
            save.assert_called_once()
    def test_publish_verified_docx_only(self):
        with tempfile.TemporaryDirectory() as root:
            def fake(kind,text,keep,*,guard,stage):
                self.assertEqual(kind,"Word");self.assertFalse(keep)
                (stage/"blank.docx").write_bytes(b"source")
                (stage/"copy.docx").write_bytes(b"copy")
                return b"COPY_OK:"+hashlib.sha256(b"source").hexdigest().upper().encode()+b"\nREAD_OK\n"
            with patch("office_preview.deliver",side_effect=fake):
                r=save_copy("Word","synthetic",lambda:None,root)
            p=Path(root)/r["filename"]
            self.assertEqual(p.suffix,".docx")
            self.assertEqual(r["sha256"],hashlib.sha256(p.read_bytes()).hexdigest())
            self.assertEqual(r["original_sha256"],hashlib.sha256(b"source").hexdigest())
            self.assertEqual(list(Path(root).iterdir()),[p])
            with patch("office_preview.deliver",side_effect=ValueError):
                with self.assertRaises(PreviewUnavailable):save_copy("Word","synthetic",lambda:None,root)
            self.assertEqual(list(Path(root).iterdir()),[p])
