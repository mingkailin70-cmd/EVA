"""Explicit coordinate whitespace must never become lexical text matching."""
import unittest
from project_documents import ParseRefused, search

class CoordinateSpacing(unittest.TestCase):
    def test_explicit_coordinate_whitespace_and_malformed(self):
        common=dict(number=1,start=1)
        cell=dict(common,file="budget.xlsx",ref="cell",locator="xlsx_cell",cell="B1",quote="367",content_sha256="cell")
        word=dict(common,file="contract.docx",ref="word",locator="paragraph",quote="\u5355\u5143\u683c : B1 \u5355\u5143\u683c : C1",content_sha256="word")
        for q in ("\u5355\u5143\u683c: B1","\u5355\u5143\u683c : B1","\u5355\u5143\u683c\u3000\uff1a\u3000\uff42\uff11"," \u5355\u5143\u683c: B1 "):
            result=search([word,cell],q)
            self.assertEqual(result["items"],[cell])
            self.assertEqual(result["cellAddress"],"B1")
        self.assertEqual(search([word,cell],"\u5355\u5143\u683c : C1")["items"],[])
        for q in ("\u5355\u5143\u683c : B1:B2","\u5355\u5143\u683c : B 1","\u5355\u5143\u683c :","\u5355\u5143\u683c : B1 extra"):
            with self.assertRaises(ParseRefused):search([word,cell],q)
