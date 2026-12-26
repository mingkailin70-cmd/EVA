import unittest
from hashlib import sha256
from host_run import HostRun

URL = "https://example.org/article"
class Web:
    changed = False
    title = "test"

    def search(self, owner, key, query):
        return dict(receipt=dict(digest="s"), hits=[dict(title=self.title,link="1",url=URL)])

    def read(self, owner, key, link):
        origin = dict(kind="bing_candidate", query="test", search_sha256="s", url=URL)
        return dict(origin=origin, page_id="p", url=URL,receipt=dict(digest="d"))

    def passages(self, owner, key, page, terms):
        part=dict(text="test",sha256=sha256(b"test").hexdigest())
        return dict(url=URL, page_id=page,body_sha256="x" if self.changed else "d",passages=[part])

class Desktop:
    def guard(self):
        pass

    def steps(self):
        return {"desktop.inspect": ((),lambda: "private"),
                "desktop.preview_value": (("desktop.inspect",), lambda old: {"writes":0})}

class Tests(unittest.TestCase):
    def setUp(self):
        self.web = Web()
        self.active = True
        def guard():
            if not self.active:
                raise PermissionError()
        self.run = HostRun(guard,research=(self.web,"owner","id","test",["test"]),desktop=Desktop())
        self.order = ["web.search","desktop.inspect","web.read","desktop.preview_value","web.excerpt"]

    def test_interleave(self):
        for name in self.order:
            self.assertIn(name,self.run.frame()["available"])
            self.assertNotIn("private",str(self.run.advance([name])))
        review=self.run.host_review()
        self.assertEqual(review["web.excerpt"]["sources"],[])
        self.assertEqual(review["web.excerpt"]["passages"],["test"])
        self.assertEqual(review["desktop.preview_value"]["writes"],0)
        self.assertNotIn("private",str(review))

    def test_mismatch(self):
        self.web.changed=True
        with self.assertRaises(ValueError):
            self.run.advance(self.order)
        with self.assertRaises(ValueError):
            self.run.host_review()

    def test_revoke(self):
        self.run.advance(self.order)
        self.active=False
        with self.assertRaises(PermissionError):
            self.run.host_review()
        self.active=True
        with self.assertRaises(ValueError):
            self.run.host_review()

    def test_no_write(self):
        with self.assertRaises(ValueError):
            self.run.advance(["desktop.inspect","desktop.confirm"])

    def test_discovery(self):
        self.web.title="other"
        self.run.advance(self.order)
        self.assertEqual(self.run.host_review()["web.excerpt"]["state"],"discovery_only")

    def test_timeout_replan_only_independent_steps(self):
        from host_run import ResearchTimeout
        from unittest.mock import Mock
        self.web.search=Mock(side_effect=ResearchTimeout)
        frame=self.run.advance(["web.search"])
        self.assertEqual(frame,dict(completed=[],available=["desktop.inspect"]))
        with self.assertRaises(ValueError):
            self.run.plan(["web.excerpt"])
        self.assertEqual(self.run.plan(["desktop.preview_value"]),["desktop.inspect","desktop.preview_value"])
        with self.assertRaises(ValueError):
            self.run.advance(["web.search"])
        self.web.search.assert_called_once()

    def test_revoke_after_timeout_discards_desktop(self):
        from host_run import ResearchTimeout
        from unittest.mock import Mock
        self.run.advance(["desktop.inspect","desktop.preview_value"])
        self.web.search=Mock(side_effect=ResearchTimeout)
        self.run.advance(["web.search"])
        self.active=False
        with self.assertRaises(PermissionError):
            self.run.host_review()
