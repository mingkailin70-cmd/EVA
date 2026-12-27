"""Ordinary named-style inherited numeric format, no Office or file writes."""
import io
import hashlib
import unittest
import zipfile

from tests.test_xlsx_numeric_copy import fixture
from xlsx_numeric_copy import value,numeric_copy
from project_documents import ParseRefused


def inherited_fixture(format_id, ref="0"):
    stream=io.BytesIO()
    with zipfile.ZipFile(io.BytesIO(fixture())) as before,zipfile.ZipFile(stream,"w") as out:
        for info in before.infolist():
            data=before.read(info)
            if info.filename=="xl/styles.xml":
                base=(f'<cellStyleXfs count="1"><xf numFmtId="{format_id}" fontId="0" '
                      'fillId="0" borderId="0"/></cellStyleXfs>').encode()
                data=data.replace(b'<cellXfs count="1">',base+b'<cellXfs count="1">')
                data=data.replace(b'<xf numFmtId="0" fontId="0"/>',
                                  b'<xf numFmtId="0" fontId="0" xfId="REF" applyNumberFormat="0"/>'.replace(b"REF",ref.encode()))
            out.writestr(info,data)
    return stream.getvalue()


class InheritedNumberFormatTests(unittest.TestCase):
    grant=dict(name="source.xlsx",sheet="Budget")

    def test_invalid_style_reference_is_rejected(self):
        for ref in ("1", "-1", "", "bad", "0000000"):
            with self.subTest(ref=ref), self.assertRaisesRegex(ParseRefused, "xlsx_edit_default_numeric_format"):
                value(inherited_fixture(0,ref), self.grant, "B1")

    def test_inherited_date_refused(self):
        raw=inherited_fixture(14)
        with self.assertRaisesRegex(ParseRefused,"xlsx_edit_default_numeric_format"):
            value(raw,self.grant,"B1")
        with self.assertRaisesRegex(ParseRefused,"xlsx_edit_default_numeric_format"):
            numeric_copy(raw,self.grant,"B1","12.5","0")

    def test_inherited_general_preserves_original_and_other_parts(self):
        raw=inherited_fixture(0)
        old=hashlib.sha256(raw).hexdigest()
        output=numeric_copy(raw,self.grant,"B1","12.5","0")
        self.assertEqual(hashlib.sha256(raw).hexdigest(),old)
        self.assertEqual(value(output,self.grant,"B1")[1],"0")
        with zipfile.ZipFile(io.BytesIO(raw)) as a,zipfile.ZipFile(io.BytesIO(output)) as b:
            self.assertEqual(a.namelist(),b.namelist())
            for name in a.namelist():
                expected=a.read(name)
                if name=="xl/worksheets/sheet1.xml":
                    expected=expected.replace(b"<v>12.5</v>",b"<v>0</v>")
                self.assertEqual(expected,b.read(name))


if __name__=="__main__":
    unittest.main()
