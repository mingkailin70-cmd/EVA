import unittest
from unittest.mock import patch

import research
import wiki_read


class WorkbenchTests(unittest.TestCase):
    def setUp(self):
        self.route = patch.object(research, "network", return_value=(7897, b"first"))
        self.net = self.route.start()
        self.addCleanup(self.route.stop)
        self.addCleanup(research._jobs.clear)
        self.t = research.run(dict(action="prepare", query="Bicycle helmet"), "alice")

    def test_approval_bound(self):
        for owner, change in [("bob", {}), ("alice", {"host":"example.org"}), ("alice", {"query":"other"})]:
            with self.assertRaises(ValueError):
                research.run(dict(self.t, action="confirm", **change), owner)

    def test_cancel_single_use(self):
        research.run(dict(self.t, action="cancel"), "alice")
        with self.assertRaises(ValueError):
            research.run(dict(self.t, action="confirm"), "alice")

    def test_network_change(self):
        self.net.return_value = (7897,b"second")
        with patch("http.client.HTTPSConnection.connect") as connect:
            with self.assertRaises(OSError):
                research.run(dict(self.t, action="confirm"), "alice")
            connect.assert_not_called()

    def test_metadata_only(self):
        parser = wiki_read.TextParas()
        parser.feed('<meta name="example"><link href="https://example.org"><p>Example</p>')
        self.assertEqual(parser.paras, ["Example"])
        with self.assertRaises(wiki_read.Refusal):
            parser.feed('<script>')

    def test_wrong_revision(self):
        import json
        data = iter([{"query":{"pages":[{"ns":0,"title":"Test","pageid":1,"lastrevid":3}]}},
                     {"parse":{"title":"Test","pageid":1,"revid":2,"text":"unrelated"}}])
        result = wiki_read.observe("Test","en.wikipedia.org",
            lambda *_:(json.dumps(next(data)).encode(),"application/json"),lambda:None,{})
        self.assertEqual(result["status"],"article_revision_mismatch")
