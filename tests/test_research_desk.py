import unittest
from unittest.mock import patch
import public_web as web
from research_desk import ResearchDesk


class DeskTests(unittest.TestCase):
    def setUp(self):
        self.desk = ResearchDesk()
        self.calls = []
        self.network = 1
        self.enterContext(patch.object(web, "network", lambda: self.network))
        self.enterContext(patch.object(web, "fetch", self.fetch))
        self.key = self.desk.request("owner", dict(action="prepare",query="Python"))["id"]

    def fetch(self,url,route,guard,events):
        self.calls.append(url)
        if len(self.calls)==1:
            text=''.join(f'<h2><a href="https://{host}/test">Python reference</a></h2>'
                         for host in ("docs.python.org","developer.mozilla.org"))
        else:
            text=f"<title>Reference</title><p>Python reference and examples for the public page at {url}.</p>"
        events.append(web.provenance.event(url,text.encode(),"TLSv1.3",b"test",1))
        return text

    def call(self,action,**kw):
        return self.desk.request("owner",dict(id=self.key,action=action,**kw))

    def select(self):
        hits=self.call("search",query="Python")["hits"]
        self.assertEqual(len(self.calls),1)
        self.assertEqual(len(hits),2)
        return self.call("select",ids=[h["id"] for h in hits],term="Python")

    def test_two_publishers(self):
        proposal=self.select()
        self.assertEqual(len(self.calls),1)
        data=self.call("read",nonce=proposal["nonce"])
        self.assertEqual(data["status"],"two_distinct_publisher_observations")
        self.assertEqual(data["sources"],[])
        with self.assertRaises(PermissionError):
            self.call("read",nonce=proposal["nonce"])
        self.assertEqual(len(self.calls),3)

    def test_cancelled(self):
        self.call("cancel")
        with self.assertRaises(PermissionError):
            self.call("search",query="Python")
        self.assertFalse(self.calls)

    def test_changed_route(self):
        proposal=self.select()
        self.network+=1
        with self.assertRaises(OSError):
            self.call("read",nonce=proposal["nonce"])
        self.assertEqual(len(self.calls),1)

    def test_mismatch(self):
        with self.assertRaises(PermissionError):
            self.desk.request("other",dict(id=self.key,action="search",query="Python"))
        with self.assertRaises(PermissionError):
            self.call("search",query="private")
        self.assertFalse(self.calls)

    def test_cancel_in_flight(self):
        def cancel(*args):
            self.call("cancel")
            return self.fetch(*args)
        with patch.object(web,"fetch",cancel), self.assertRaises(PermissionError):
            self.call("search",query="Python")
        self.assertEqual(len(self.calls),1)
        self.assertFalse(self.desk.jobs)

    def test_exclude_boilerplate(self):
        from ports.web.web_session import TextBlocks
        parser=TextBlocks()
        parser.feed("<head><title>Python</title></head><div role='navigation'><div><p>Python</p></div></div>"
                    "<aside><p>Python menu</p></aside><p>Real <code>Python</code> documentation.</p>")
        self.assertEqual(parser.lines,["Real Python documentation."])
