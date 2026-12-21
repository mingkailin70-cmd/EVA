from time import monotonic
from unittest import TestCase
from browser_provider import BrowserProvider, SearchObservation
from p3_web import Hit, run_web

Q = "how to rinse wool"
H = (Hit("Wool guide", "https://example.org/wool"),)

class ReceiptTests(TestCase):
    def test_recapture_required_for_identical_query(self):
        calls=[]
        def browser(q, *, request_id, deadline):
            if not calls:
                calls.append(SearchObservation(q, request_id, monotonic(), H))
                return calls[0]
            return SearchObservation(q, calls[0].request_id, monotonic(), H)
        p=BrowserProvider(browser)
        self.assertEqual(run_web(Q, None, p)["status"], "confirmation_required")
        self.assertFalse(calls)
        r=run_web(Q, Q, p)
        self.assertEqual(r["status"], "discovery_only")
        self.assertEqual(r["sources"], [])
        self.assertEqual(run_web(Q, Q, p)["results"], [])

    def test_old_capture_with_current_id_cannot_be_reused(self):
        old=monotonic()-1
        def browser(q, *, request_id, deadline):
            return SearchObservation(q, request_id, old, H)
        self.assertEqual(run_web(Q, Q, BrowserProvider(browser))["results"], [])

