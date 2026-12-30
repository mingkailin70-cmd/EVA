import hashlib
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock
from ports.desktop.excel_display_read import verify_display
from tests.test_xlsx_numeric_copy import fixture


class NativeReadbackTests(unittest.TestCase):
    def test_display_and_write_none(self):
        with tempfile.TemporaryDirectory() as t:
            root=Path(t); path=root/"copy.xlsx"; raw=fixture(); path.write_bytes(raw)
            wb=Mock(); wb.FullName=str(path); wb.ReadOnly=True
            wb.Application.Visible=False; wb.Application.Workbooks.Count=1
            wb.Worksheets.Count=1; ws=wb.Worksheets.Item.return_value
            ws.Name="Budget"; ws.Range.return_value.HasFormula=False
            ws.Range.return_value.Text="12.50"
            args=(root,path.name,hashlib.sha256(raw).hexdigest(),"Budget",("B1",),wb)
            out=verify_display(*args,lambda:True)
            self.assertEqual(out,{"state":"display_observed","writes":0,"cells":[{"cell":"B1","display_text":"12.50"}]})
            ws.Range.assert_called_once_with("B1")
            self.assertEqual(path.read_bytes(),raw)
            with self.assertRaises(PermissionError):verify_display(*args,lambda:False)
            ws.Range.return_value.HasFormula=None
            with self.assertRaisesRegex(PermissionError,"native_formula"):
                verify_display(*args,lambda:True)
            ws.Range.return_value.HasFormula=False
            def changed(cell):
                wb.ReadOnly=False
                return ws.Range.return_value
            ws.Range.side_effect=changed
            with self.assertRaisesRegex(PermissionError,"workbook_scope"):
                verify_display(*args,lambda:True)
            wb.ReadOnly=True
            wb.Application.Workbooks.Count=2
            with self.assertRaises(PermissionError):verify_display(*args,lambda:True)

    def test_formula_and_source_changed(self):
        with tempfile.TemporaryDirectory() as t:
            root=Path(t); path=root/"copy.xlsx"; raw=fixture(formula=True); path.write_bytes(raw)
            wb=Mock()
            with self.assertRaises(PermissionError):
                verify_display(root,path.name,hashlib.sha256(raw).hexdigest(),"Budget",("B1",),wb,lambda:True)
            wb.Worksheets.Item.assert_not_called()
            with self.assertRaises(PermissionError):
                verify_display(root,path.name,"0"*64,"Budget",("B1",),wb,lambda:True)
