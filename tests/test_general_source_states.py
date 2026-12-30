import unittest
from unittest.mock import patch
import public_web as web
from research_desk import ResearchDesk


class GeneralSourceStatesTests(unittest.TestCase):
    def setUp(self):
        self.desk = ResearchDesk()
        self.requests = []
        self.first = ["https://docs.python.org/a", "https://runoob.com/a",
                      "https://docs.python.org/a...", "https://docs.python.org/a?q=x",
                      "https://docs.python.org/中", "https://www.baidu.com/link?url=x"]
        self.second = ["https://docs.python.org/a", "https://docs.python.org/b",
                       "https://developer.mozilla.org/a"]
        self.enterContext(patch.object(web, "network", return_value=1))
        self.enterContext(patch.object(web, "fetch", self.fetch))
        self.key = self.desk.request("owner", dict(action="prepare", query="Python"))["id"]

    def fetch(self, url, route, guard, events):
        guard()
        self.requests.append(url)
        if url.startswith(web.ENGINES["Bing"]):
            links = self.first if len(self.requests)==1 else self.second
            html = "<title>Results</title>" + "".join(
                f'<h2><a href="{u}">Reference</a></h2>' for u in links)
        else:
            body = ("Python reference includes implementation details for public readers."
                    if "python.org" in url else "Other unrelated reference materials for public readers.")
            html = f"<title>Reference</title><p>{body}</p>"
        events.append(web.provenance.event(url, html.encode(), "TLSv1.3", b"fixture", 1))
        return html

    def call(self, action, **kw):
        return self.desk.request("owner", dict(id=self.key, action=action, **kw))

    def test_cross_round_states_and_receipted_body(self):
        first = self.call("search", query="Python")
        hits = {h["url"]: h for h in first["hits"]}
        reasons = (None, "unsupported_host", "truncated_url", "query_url",
                   "non_ascii_url", "provider_redirect")
        for url, reason in zip(self.first, reasons):
            hit=hits[url]
            self.assertEqual(hit["read_reason"], reason)
            self.assertEqual(hit["eligible"], reason is None)
            self.assertEqual(hit["read_state"], "candidate" if reason is None else "unreadable")
            self.assertNotIn("provider_opaque", hit)
        nonce=self.call("followup_prepare", query="Python reference")["nonce"]
        self.assertEqual(len(self.requests), 1)
        follow=self.call("followup", nonce=nonce)
        hits={h["url"]:h for h in follow["hits"]}
        a,b,c=(hits[u] for u in self.second)
        self.assertEqual(a["seen_queries"], ["Python","Python reference"])
        self.assertEqual(b["duplicate_publisher_of"], a["id"])
        self.assertIsNone(c["duplicate_publisher_of"])
        self.assertEqual(len(self.requests),2)
        selected=self.call("select", ids=[b["id"],c["id"]], term="Python")
        self.assertEqual(len(self.requests),2)
        result=self.call("read", nonce=selected["nonce"])
        self.assertEqual([p["read_state"] for p in result["pages"]],
                         ["matched_original","no_matching_original"])
        self.assertEqual(result["pages"][1]["read_reason"],"no_matching_paragraph")
        self.assertEqual(result["status"],"insufficient_distinct_observations")
        self.assertEqual(result["sources"],[])
        self.assertTrue(all(p["evidence"]["trust"]=="unverified_proxy" for p in result["pages"]))
        self.assertEqual(len(self.requests),4)

    def test_unapproved_still_blocked(self):
        hits=self.call("search", query="Python")["hits"]
        bad=next(h for h in hits if h["url"]==self.first[1])
        with self.assertRaises(PermissionError):
            self.call("select",ids=[bad["id"]],term="Python")
        self.assertEqual(len(self.requests),1)

    def test_missing_link_is_not_promoted(self):
        self.assertEqual(web.candidate_reason(self.first[0],True,approved_only=True,has_link=False),
                         "source_link_missing")
        self.assertEqual(web.candidate_reason(self.first[0],False,approved_only=True),
                         "search_receipt_missing")
