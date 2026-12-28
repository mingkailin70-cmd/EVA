import io
from types import SimpleNamespace
import unittest

import project_documents as docs
import project_xlsx
from tests.test_project_kb_cross_doc import docx
from tests.test_project_kb_xlsx import fixture, GRANT


def documents(word="采购预算 100元（合同草案）", excel="采购预算 120元（预算表）"):
    buffer = io.BytesIO()
    docx(buffer, word)
    raw = buffer.getvalue()
    book = fixture(value=excel)
    pin = SimpleNamespace(sources={
        "contract.docx": dict(instance="a", sha256=docs.sha(raw), segments=docs.docx_segments(raw)),
        "budget.xlsx": dict(instance="b", sha256=docs.sha(book), xlsx=project_xlsx.read(book, GRANT)),
    })
    return docs.passages("one_project", "one_snapshot", pin)


class BudgetReview(unittest.TestCase):
    def test_review_only_references_displayed_rows(self):
        result = docs.search(documents(), "采购预算")
        review, = result["comparison"]["amountReviews"]
        self.assertEqual((review["status"], review["metric"], review["unit"]),
                         ("needs_review", "采购预算", "元"))
        sources = {r["ref"]: r for r in result["items"]}
        rows = {e["amount"]: sources[e["ref"]] for e in review["entries"]}
        self.assertEqual((rows["100"]["file"], rows["100"]["number"]), ("contract.docx", 1))
        self.assertEqual((rows["120"]["sheet"], rows["120"]["cell"]), ("预算", "A1"))
        self.assertNotIn("conflicts", result)

    def test_different_scope_currency_or_equal_amount(self):
        for other in ("采购预算100.00元", "2025年采购预算120元", "甲项目采购预算120元",
                      "采购预算120美元", "采购预算120万元", "采购预算120元（含税）",
                      "采购预算120元/月", "采购预算120元至150元"):
            with self.subTest(other=other):
                self.assertNotIn("amountReviews", docs.search(documents(excel=other), "采购预算")["comparison"])

    def test_no_extra_evidence_for_filtered_partial_or_single_file(self):
        rows = documents()
        for query in ("采购预算 100", "采购预算 付款确认", "合同草案 预算表"):
            self.assertNotIn("comparison", docs.search(rows, query))
        self.assertNotIn("comparison", docs.search([r for r in rows if r["file"] == "budget.xlsx"], "采购预算"))

    def test_grouped_amounts_keep_original_notation(self):
        word = "采购预算：1,234,567.80元（合同草案）"
        def compare(other):
            rows = documents(word, "采购预算" + other + "元")
            return docs.search(rows, "采购预算")["comparison"].get("amountReviews")
        review, = compare("1,234,568")
        self.assertEqual({e["amount"] for e in review["entries"]}, {"1,234,567.80", "1,234,568"})
        for value in ("1234567.8", "12,34", "1,,234", "1,000,00", "10,000,000,000,000,000",
                      "1,234.001", "::100", "1,234美元至100"):
            with self.subTest(value=value):
                self.assertIsNone(compare(value))
