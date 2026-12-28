import unittest
from project_documents import ParseRefused, split_word_budget_difference, word_coordinates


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
        self.assertTrue(split_word_budget_difference([first,pair("1100元")]))
        for other in (pair("1000.00元"),pair("1100万元"),pair("1100"),pair("1100元","年度预算"),
                      pair("1100元",sha="A"),pair("约1100元"),pair("1100元（合同草案）")):
            self.assertFalse(split_word_budget_difference([first,other]))
