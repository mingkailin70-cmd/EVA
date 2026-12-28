import unittest
from project_documents import ParseRefused, word_budget_status, word_coordinates


class WordPair(unittest.TestCase):
    def test_coordinates(self):
        self.assertIsNone(word_coordinates("普通检索"))
        self.assertEqual(word_coordinates("Word对照：1/3/1/2"), (1,3,1,2))
        for value in ("1/3/1/1", "1/0/1/2", "1/3/1/2尾注", ""):
            with self.assertRaises(ParseRefused):
                word_coordinates("Word对照:"+value)

    def test_same_explicit_metric_and_unit(self):
        def pair(amount, metric="采购预算", sha="B"):
            return {"quote":metric,"content_sha256":sha},{"quote":amount}
        first=pair("1,000元",sha="A")
        self.assertEqual(word_budget_status([first,pair("1100元")]), "different")
        self.assertEqual(word_budget_status([first,pair("1000.00元")]), "equal")
        for other in (pair("0.10万元"),pair("1100万元"),pair("1100"),pair("1100元","年度预算"),
                      pair("1100元",sha="A"),pair("约1100元"),pair("1100元（合同草案）")):
            self.assertEqual(word_budget_status([first,other]), "insufficient")
