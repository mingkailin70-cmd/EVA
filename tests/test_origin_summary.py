from copy import deepcopy
from dataclasses import replace
from unittest import TestCase

from source_receipt import event, digest
from ports.web.origin_summary import summarize, ConfirmedRead


class OriginSummaryTests(TestCase):
    owner, session, task, term = "alice", "s", "t", "Python"

    def record(self, url, key, text, *, verify=True, body=None):
        consent = ConfirmedRead(self.owner, self.session, self.task, key, url, self.term, verify)
        receipt = event(url, body or text.encode(), "TLSv1.3", b"cert", 12, "article")
        if verify:
            receipt.update(trust="origin_tls", peer="8.8.8.8", addresses=["8.8.8.8"],
                           resolver="dns.google", redirects=0)
        p = dict(text=text, sha256=digest(text.encode()))
        source = dict(url=url, body_sha256=receipt["digest"], observed_at=receipt["observed_at"],
                      excerpt_sha256=[p["sha256"]])
        return consent, dict(status="explicit_url_observed", trust=receipt["trust"],
                             sources=[source] if verify else [],
                             pages=[dict(url=url, receipt=receipt, passages=[p])])

    def compare(self, records, current=lambda *_: True):
        return summarize(self.owner, self.session, self.task, self.term, records, current)

    def test_distinct_transport_not_fact(self):
        a = self.record("https://docs.python.org/3/", "a", "Python language guide")
        b = self.record("https://developer.mozilla.org/en-US/", "b", "Python different passage")
        result = self.compare([a,b])
        self.assertEqual(result["status"], "distinct_publisher_origin_observations")
        self.assertEqual(len(result["candidate_pairs"]), 1)
        self.assertFalse(result["publisher_independence_verified"])
        self.assertFalse(result["claim_proven"])
        self.assertFalse(result["semantic_agreement_evaluated"])

    def test_same_publisher_or_body_or_excerpt(self):
        expected = iter(["same_publisher","same_body","same_excerpt"])
        for a,b in [
            (self.record("https://www.fuzhou.gov.cn/a", "a", "Python alpha"),
             self.record("https://wlj.fuzhou.gov.cn/b", "b", "Python beta")),
            (self.record("https://docs.python.org/a", "a", "Python alpha", body=b"same"),
             self.record("https://developer.mozilla.org/b", "b", "Python beta", body=b"same")),
            (self.record("https://docs.python.org/a", "a", "Python same", body=b"a"),
             self.record("https://developer.mozilla.org/b", "b", "Python same", body=b"b")),
        ]:
            summary = self.compare([a,b])
            self.assertEqual(summary["candidate_pairs"], [])
            reason = summary["exclusions"][0]["reason"]
            self.assertEqual(reason, next(expected))

    def test_proxy_remains_proxy(self):
        a = self.record("https://docs.python.org/a", "a", "Python alpha")
        b = self.record("https://developer.mozilla.org/b", "b", "Python beta", verify=False)
        r = self.compare([a,b])
        self.assertEqual(r["candidate_pairs"], [])
        self.assertEqual(r["observations"][1]["trust"], "unverified_proxy")

    def test_bad_source_or_receipt_or_passage(self):
        a = self.record("https://docs.python.org/a", "a", "Python alpha")
        for field in ("source_hash", "private_ip", "passage", "wrong_url", "proxy"):
            c,r = deepcopy(a)
            if field == "source_hash": r["sources"][0]["body_sha256"] = "0"*64
            if field == "private_ip": r["pages"][0]["receipt"].update(peer="127.0.0.1",addresses=["127.0.0.1"])
            if field == "passage": r["pages"][0]["passages"][0]["text"] = "Python forged"
            if field == "wrong_url": r["pages"][0]["url"] = "https://www.w3.org/"
            if field == "proxy": c = replace(c,verify=False)
            with self.subTest(field=field), self.assertRaises(ValueError):
                self.compare([(c,r)])

    def test_scope_replay_revoked(self):
        a = self.record("https://docs.python.org/a","a","Python alpha")
        b = self.record("https://developer.mozilla.org/b","a","Python beta")
        with self.assertRaises(PermissionError): self.compare([a,b])
        with self.assertRaises(PermissionError): self.compare([(replace(a[0],task="other"),a[1])])
        calls = iter([True,True,False])
        with self.assertRaises(PermissionError): self.compare([a], lambda *_: next(calls))

    def test_reprinted_sentence_with_different_context(self):
        a = self.record("https://docs.python.org/a","a","Intro. Python 3.14 supports this feature. More.")
        b = self.record("https://developer.mozilla.org/b","b","Other. PYTHON  3.14 supports this feature.")
        result = self.compare([a,b])
        self.assertEqual(result["candidate_pairs"], [])
        self.assertEqual(len(result["overlapping_pairs"]),1)
        self.assertEqual(result["observations"][0]["excerpts"],[a[1]["pages"][0]["passages"][0]["text"]])

    def test_negative_not_equivalent_and_proxy_excluded(self):
        a = self.record("https://docs.python.org/a","a","Python 支持该功能。")
        b = self.record("https://developer.mozilla.org/b","b","Python 不支持该功能。")
        result = self.compare([a,b])
        self.assertEqual(result["overlapping_pairs"],[])
        self.assertFalse(result["claim_proven"])
        c = self.record("https://docs.python.org/a","c","Python proxy only",verify=False)
        self.assertEqual(self.compare([c])["observations"][0]["excerpts"],[])


    def test_reprint_with_prefix_suffix_or_clipped_sentence(self):
        a=self.record("https://docs.python.org/a","a","Python supports pattern matching in the current release and this feature is documented.")
        b=self.record("https://developer.mozilla.org/b","b","Reprinted guide: Python supports pattern matching in the current release and this feature is documented with examples.")
        r=self.compare([a,b])
        self.assertEqual(r["candidate_pairs"],[])
        self.assertEqual(len(r["overlapping_pairs"]),1)
        self.assertFalse(r["claim_proven"])

    def test_keyword_not_enough_for_long_overlap(self):
        a=self.record("https://docs.python.org/a","a","First source: Python language features differ from other implementations of compilers.")
        b=self.record("https://developer.mozilla.org/b","b","Second source: Python documentation covers practical examples of browser interoperability.")
        r=self.compare([a,b])
        self.assertEqual(r["overlapping_pairs"],[])
        self.assertEqual(len(r["candidate_pairs"]),1)
        self.assertFalse(r["publisher_independence_verified"])


    def test_long_shared_material_can_have_conflicting_context(self):
        a=self.record("https://docs.python.org/a","a","The claim is correct: Python pattern matching syntax appears in the release guide with many examples.")
        b=self.record("https://developer.mozilla.org/b","b","The claim is not correct: Python pattern matching syntax appears in the release guide with many examples.")
        r=self.compare([a,b])
        self.assertEqual(r["candidate_pairs"],[])
        self.assertEqual(len(r["overlapping_pairs"]),1)
        self.assertIn("not correct",r["observations"][1]["excerpts"][0])
        self.assertFalse(r["semantic_agreement_evaluated"])
        self.assertFalse(r["claim_proven"])
