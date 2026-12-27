import json
import tempfile
import unittest
from unittest.mock import patch

import office_preview
from research_desk import ResearchDesk


class ExcelTableTests(unittest.TestCase):
    def test_separate_confirmation_for_bound_cells(self):
        page = dict(url="https://docs.python.org/demo", passages=["=1+1", "00123"])
        with tempfile.TemporaryDirectory() as out, patch("public_web.network",return_value=1):
            desk = ResearchDesk(out)
            offer = desk.offer_excerpt("test", "JSON", page, 1)
            table = offer["table"]
            self.assertEqual(office_preview.table_count(table), 3)
            self.assertEqual(json.loads(table)[1], ["JSON", page["url"], "=1+1"])
            req = dict(action="save", application="ExcelTable", id=offer["id"], nonce=offer["tableNonce"])
            with patch.object(office_preview,"save_copy",return_value={"state":"saved"}) as save:
                with self.assertRaises(PermissionError):
                    desk.request("test",dict(req,nonce=offer["rowsNonce"]))
                with self.assertRaises(ValueError):
                    desk.request("test",dict(req,table="changed"))
                save.assert_not_called()
                desk.request("test",req)
                with self.assertRaises(PermissionError):
                    desk.request("test",req)
                save.assert_called_once()
                self.assertEqual(save.call_args.args[:2], ("ExcelTable", table))

    def test_refuse_hidden_or_oversized_columns(self):
        for row in [["q","url"], ["q","url","a","extra"], ["q","url","𠀀"*2049]]:
            with self.assertRaises(ValueError):
                office_preview.table_count(json.dumps([["Query","Source URL","Excerpt"],row]))
