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

    def test_mixed_sources_keep_ambiguous_rows_without_choosing_winner(self):
        separator = "</w:t></w:r></w:p><w:p><w:r><w:t>"
        rows = documents("采购预算 100元" + separator + "采购预算 120元")
        result = docs.search(rows, "采购预算")
        self.assertEqual(len(result["items"]), 3)
        self.assertNotIn("amountReviews", result["comparison"])
        chosen = [r for r in result["items"] if r["file"].endswith(".xlsx") or r["number"] == 1]
        review, = docs.budget_reviews(chosen)
        self.assertEqual({e["ref"] for e in review["entries"]}, {r["ref"] for r in chosen})

    def test_mixed_sources_duplicate_amount_is_one_observation(self):
        rows = documents("采购预算 100元</w:t></w:r></w:p><w:p><w:r><w:t>采购预算 100.00元")
        result = docs.search(rows, "采购预算")
        self.assertEqual(len(result["items"]), 3)
        review, = result["comparison"]["amountReviews"]
        self.assertEqual(len(review["entries"]), 2)

    def test_periods_only_from_complete_displayed_rows(self):
        word = dict(locator="docx_table_cell_paragraph", table=1, row=2, cell=1,
                    file_id="a", content_sha256="a"*64)
        excel = dict(locator="xlsx_cell", sheet="预算", cell="A2", valueType="text",
                     file_id="b", content_sha256="b"*64)
        def entry(base, text, ref, **extra):
            return dict(base, quote=text, start=1, end=len(text), ref=ref, **extra)
        amounts = [entry(word, "采购预算 100元", "w"), entry(excel, "采购预算 120元", "x")]
        a = entry(word, "预算期间：2025年度", "a", cell=2)
        b = entry(excel, "预算期间：2026年度", "b", cell="B2")
        mismatches = []
        self.assertEqual(docs.budget_reviews(amounts+[a,b], period_mismatches=mismatches), [])
        self.assertEqual({p["ref"] for p in mismatches[0]["periods"]}, {"a","b"})
        for extra in ([a], [a,dict(b,cell="B3")], [a,b,dict(a,ref="c")],
                      [a,b,dict(amounts[0],row=3,ref="d"),dict(a,row=3,quote=b["quote"],ref="e")]):
            with self.subTest(extra=extra):
                reasons = []
                review, = docs.budget_reviews(amounts+extra, period_mismatches=reasons)
                self.assertEqual(reasons, [])
                self.assertEqual({e["ref"] for e in review["entries"]}, {"w","x"})
        # 未选期间不得参与预览，也不为缺少期间的金额自动背书。
        self.assertEqual(len(docs.budget_reviews(amounts)), 1)

    def test_different_scope_currency_or_equal_amount(self):
        for other in ("采购预算100.00元", "2025年采购预算120元", "甲项目采购预算120元",
                      "采购预算120美元", "采购预算120万元", "采购预算120元（含税）",
                      "采购预算120元/月", "采购预算120元至150元"):
            with self.subTest(other=other):
                self.assertNotIn("amountReviews", docs.search(documents(excel=other), "采购预算")["comparison"])

    def test_ten_thousand_yuan_requires_matching_units_and_scope(self):
        word="2026年采购预算 100万元"
        def reviews(excel):
            return docs.budget_reviews(documents(word,excel))
        review,=reviews("2026年采购预算 120万元")
        self.assertEqual((review["metric"],review["unit"]),("2026年采购预算","万元"))
        self.assertEqual({e["amount"] for e in review["entries"]},{"100","120"})
        for other in ("2026年采购预算100.00万元","2026年采购预算120元","2026年采购预算120万美元",
                      "2025年采购预算120万元","甲项目2026年采购预算120万元","2026年采购预算120万元/月"):
            with self.subTest(other=other):
                self.assertEqual(reviews(other),[])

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

class SplitBudgetReview(unittest.TestCase):
    def test_selected_three_sources_and_format_boundaries(self):
        import zipfile
        from kb_excerpt_copy import split_budget_review
        from tests.test_xlsx_numeric_copy import fixture as numeric
        grant = {"name":"budget.xlsx", "sheet":"Budget"}
        word = next(r for r in documents() if r["file"]=="contract.docx")
        def sample(label="采购预算（元）", amount="120", extra="", **opts):
            out = io.BytesIO()
            with zipfile.ZipFile(io.BytesIO(numeric(**opts))) as source, zipfile.ZipFile(out,"w") as target:
                for name in source.namelist():
                    data = source.read(name)
                    if name.endswith("sheet1.xml"):
                        data = data.replace(b"unchanged",label.encode()).replace(b"12.5",amount.encode())
                        data = data.replace(b'<c r="C1"><v>2</v></c>',extra.encode())
                    target.writestr(name,data)
            raw = out.getvalue()
            pin = SimpleNamespace(sources={"budget.xlsx":dict(instance="b",sha256=docs.sha(raw),
                                           xlsx=project_xlsx.read(raw,grant))})
            rows = docs.passages("one_project","one_snapshot",pin)
            return [word,rows[0],rows[1]],raw
        large,book = sample(label="采购预算（万元）")
        large[0]=next(r for r in documents(word="采购预算 100万元") if r["file"]=="contract.docx")
        review,=split_budget_review(large,book,grant)
        self.assertEqual((review["unit"],review["labelRef"]),("万元",large[1]["ref"]))
        self.assertEqual({e["ref"] for e in review["entries"]},{large[0]["ref"],large[2]["ref"]})
        rows,raw = sample()
        with self.assertRaises(docs.ParseRefused):
            docs.search(rows, "单元格:B1:B8")
        indexed = rows + [dict(word, quote="单元格:B1")]
        for query in ("单元格:B1", "单元格：b1"):
            result = docs.search(indexed, query)
            self.assertEqual(result["items"], [rows[2]])
            self.assertEqual(result["cellAddress"], "B1")
        self.assertEqual(docs.search(indexed, "单元格:B2")["items"], [])
        review, = split_budget_review(rows[::-1],raw,grant)
        self.assertEqual(review["labelRef"],rows[1]["ref"])
        self.assertEqual({e["ref"]:e["amount"] for e in review["entries"]},
                         {word["ref"]:"100",rows[2]["ref"]:"120"})
        self.assertEqual(split_budget_review(rows[1:],raw,grant),[])
        for field in ("number","file_id","content_sha256","sheet","cell"):
            self.assertFalse(split_budget_review(rows[:2]+[dict(rows[2],**{field:"other"})],raw,grant))
        for opts in (dict(amount="100.00"),dict(label="采购预算（万元）"),dict(label="2025年采购预算（元）"),
                     dict(format_id=14),dict(format_id=10),dict(styled=True),dict(extra='<c r="C1"><v>2</v></c>')):
            with self.subTest(opts=opts):
                self.assertFalse(split_budget_review(*sample(**opts),grant))
