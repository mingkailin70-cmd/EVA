import unittest
from hashlib import sha256

from ports.web.origin_summary import editorial_source, compare_origins


class EditorialTests(unittest.TestCase):
    urls = ("https://docs.python.org/3/library/json.html",
            "https://developer.mozilla.org/en-US/docs/Web/JavaScript/Reference/Global_Objects/JSON/parse")
    paths = ("python/cpython/blob/3.15/Doc/library/json.rst",
             "mdn/content/blob/main/files/en-us/web/javascript/reference/global_objects/json/parse/index.md")

    def record(self, i, extra="", path=None):
        url = self.urls[i]
        body = (f'<link rel="canonical" href="{url}">'
                f'<a href="https://github.com/{path or self.paths[i]}">source</a>' + extra)
        return editorial_source(url, body, sha256(body.encode()).hexdigest())

    def compare(self, left="", right=""):
        return compare_origins(self.urls, dict(zip(self.urls, [self.record(0,left), self.record(1,right)])))

    def test_scope(self):
        data = self.compare()
        self.assertEqual(data["status"], "distinct_editorial_sources")
        self.assertFalse(data["factual_independence_verified"])

    def test_shared_standard(self):
        self.assertEqual(self.compare("RFC 8259","rfc8259")["status"], "shared_upstream")
        self.assertEqual(self.compare('<a href="https://example.org/a#b">', '<a href="https://example.org/a">')["status"], "shared_upstream")

    def test_link_between_pages(self):
        self.assertEqual(self.compare(f'<a href="{self.urls[1]}">')["status"], "cross_reference")

    def test_mismatch(self):
        self.assertIsNone(self.record(0,path=self.paths[0]+"x"))
        self.assertIsNone(self.record(1,'<link rel="canonical" href="https://example.org">'))
        self.assertIsNone(editorial_source(self.urls[0],"changed","0"*64))
        self.assertEqual(compare_origins(self.urls,{})["status"], "unknown")
