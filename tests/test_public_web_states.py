from unittest import TestCase
from unittest.mock import patch
import public_web as web


def fetch_html(html):
    def fetch(url,route,guard,events):
        guard()
        events.append(web.provenance.event(url,html.encode(),"TLSv1.3",b"cert",2))
        return html
    return fetch


class SourceStateTests(TestCase):
    def test_search_distinguishes_duplicate_candidates_and_unreadable_urls(self):
        html="""<h2><a href="https://docs.python.org/a">Original guide</a></h2>
        <h2><a href="https://docs.python.org/b">Another guide</a></h2>
        <h2><a href="https://unknown.example.com/a">Unapproved</a></h2>
        <h2><a href="https://docs.python.org/a?q=1">Query URL</a></h2>
        <h2><a href="https://docs.python.org/c...">Truncated</a></h2>"""
        with patch.object(web,"fetch",side_effect=fetch_html(html)):
            hits=web.find("Python","Bing",1,lambda:None,[])
        self.assertEqual(len(hits),5)
        self.assertEqual(hits[1]["duplicate_publisher_of"],hits[0]["id"])
        self.assertEqual(hits[1]["url"],"https://docs.python.org/b")
        self.assertEqual([h["read_state"] for h in hits],
                         ["candidate","candidate","unreadable","unreadable","unreadable"])
        self.assertEqual([h["read_reason"] for h in hits[2:]],
                         ["unsupported_host","query_url","truncated_url"])

    def test_article_matching_and_no_match_preserve_return_contract(self):
        hit=dict(readable=True,url="https://docs.python.org/a",id=1)
        html="<title>Guide</title><p>Python reference statement from the ordinary visible paragraph.</p>"
        for query,expected in (("Python","matched_original"),("absent","no_matching_original")):
            events=[]
            with patch.object(web,"fetch",side_effect=fetch_html(html)):
                result=web.inspect_hit(hit,query,1,lambda:None,events)
            self.assertEqual(hit["read_state"],expected)
            self.assertEqual(bool(result),query=="Python")
            self.assertEqual(events[0]["source_id"],1)

    def test_missing_receipt_and_failed_fetch_do_not_become_evidence(self):
        hit=dict(readable=True,url="https://docs.python.org/a",id=1)
        with patch.object(web,"fetch",return_value="<title>Guide</title>"):
            self.assertIsNone(web.inspect_hit(hit,"Python",1,lambda:None,[]))
        self.assertEqual(hit["read_reason"],"article_receipt_missing")
        with patch.object(web,"fetch",side_effect=OSError("offline")):
            with self.assertRaises(OSError):
                web.inspect_hit(hit,"Python",1,lambda:None,[])
        self.assertEqual(hit["read_reason"],"fetch_failed")

    def test_blocked_title_is_unreadable(self):
        hit=dict(readable=True,url="https://docs.python.org/a",id=1)
        with patch.object(web,"fetch",side_effect=fetch_html("<title>Access denied</title>")):
            self.assertIsNone(web.inspect_hit(hit,"Python",1,lambda:None,[]))
        self.assertEqual(hit["read_reason"],"missing_or_blocked_title")
