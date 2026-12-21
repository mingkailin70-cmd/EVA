import unittest
from time import monotonic
from agent_loop import AgentLoop
from browser_provider import SearchObservation
from evidence import BrowserPage
from p3_web import Hit, Receipt
from research_provider import ResearchProvider

Q = "How to dry a wool sweater"
URL = "https://www.example.org/wool"
BODY = "Dry the wool sweater flat on a towel."
def observe(query, *, request_id, deadline):
    return SearchObservation(query, request_id, monotonic(), (Hit("Wool care", URL),))
def read(url, *, query, request_id, deadline):
    assert monotonic() < deadline
    page = BrowserPage(query, "Wool care", url, "Wool care", "", "body_verified", BODY)
    return Receipt(request_id, url, page, True, True, True)
def run(reader):
    agent = AgentLoop(None, None)
    reply, _ = agent.run_web_research("fixture", "fixture-1627", Q, Q, provider=ResearchProvider(observe, verified_body=reader))
    return reply["observations"][0]["data"]

class ResearchIntegration(unittest.TestCase):
    def test_passage_reaches_agent_and_no_reader_keeps_discovery(self):
        good = run(read)
        self.assertEqual(good["status"], "single_source_reference")
        self.assertEqual(good["sources"][0]["passage"], BODY)
        self.assertEqual(good["writes"], 0)
        partial = run(None)
        self.assertEqual(partial["status"], "discovery_only")
        self.assertEqual(partial["results"][0]["url"], URL)
        self.assertFalse(partial["sources"])

    def test_wrong_request_cannot_cite(self):
        def wrong(url, *, query, request_id, deadline):
            return read(url, query=query, request_id="other-request", deadline=deadline)
        self.assertEqual(run(wrong)["sources"], [])

