import unittest
from hashlib import sha256

from ports.web.origin_summary import editorial_source, compare_origins, declared_same_canonical


class EditorialTests(unittest.TestCase):
    urls = ("https://docs.python.org/3/library/json.html",
            "https://developer.mozilla.org/en-US/docs/Web/JavaScript/Reference/Global_Objects/JSON/parse")
    paths = ("python/cpython/blob/3.15/Doc/library/json.rst",
             "mdn/content/blob/main/files/en-us/web/javascript/reference/global_objects/json/parse/index.md")

    def record(self, i, extra="", path=None):
        url = self.urls[i]
        body = (f'<head><link rel="canonical" href="{url}"></head>'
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

    def test_distinct_resources_are_not_cross_references(self):
        url=self.urls[1]
        for other in (url+"/",url.lower(),url+"?year=2024",url.replace("https:", "http:"),
                      url.replace(".org/",".org:8443/")):
            with self.subTest(url=other):
                result=self.compare(f'<a href="{other}">')
                self.assertEqual(result["status"],"distinct_editorial_sources")
                self.assertFalse(result["factual_independence_verified"])
        alias=url.replace(".org/",".org:443/")+"#section"
        self.assertEqual(self.compare(f'<a href="{alias}">')["status"],"cross_reference")

    def test_mismatch(self):
        self.assertIsNone(self.record(0,path=self.paths[0]+"x")["source"])
        self.assertIsNone(self.record(1,'<link rel="canonical" href="https://example.org">')["repo"])
        self.assertIsNone(editorial_source(self.urls[0],"changed","0"*64))
        self.assertEqual(compare_origins(self.urls,{})["status"], "unknown")

    def test_standards_and_link_privacy(self):
        check=self.compare('ECMA-404 <a href="https://example.org/doc?key=secret">',
                           'ecma 404 <a href="https://example.org/doc#chapter">')
        self.assertEqual(check["common_standards"],["ECMA 404"])
        self.assertEqual(check["shared_link_count"],0)
        self.assertNotIn("secret",str(check))
        self.assertNotIn("example.org",str(check))

    def test_two_way_links(self):
        check=self.compare(f'<a href="{self.urls[1]}">',f'<a href="{self.urls[0]}">')
        self.assertEqual(set(check["directions"]),{"A→B","B→A"})
        self.assertFalse(check["factual_independence_verified"])

    def test_no_repository_does_not_hide_overlap(self):
        urls=["https://example.org/doc","https://example.net/page"]
        def page(u,s):
            return editorial_source(u,s,sha256(s.encode()).hexdigest())
        result=compare_origins(urls,{u:page(u,"RFC 8259") for u in urls})
        self.assertEqual(result["status"],"shared_upstream")
        result=compare_origins(urls,{u:page(u,"No references") for u in urls})
        self.assertEqual(result["status"],"unknown")

    def test_canonical_is_pair_specific_and_never_fetches(self):
        third="https://example.org/third"
        records={}
        for url,target in zip((*self.urls,third),(self.urls[1],self.urls[1],third)):
            html=f'<head><link rel="canonical" href="{target}"></head>'
            records[url]=editorial_source(url,html,sha256(html.encode()).hexdigest())
        self.assertTrue(declared_same_canonical(self.urls,records))
        for url in self.urls:
            self.assertFalse(declared_same_canonical((url,third),records))

    def test_body_cannot_reopen_head_or_establish_editorial_identity(self):
        url=self.urls[0]
        link=f'<link rel="canonical" href="{url}">'
        for fragment in (f'<body><head>{link}</head>',f'<head><template>{link}</template></head>',
                         f'<head>{link}{link}</head>'):
            html=fragment+f'<a href="https://github.com/{self.paths[0]}">source</a>'
            record=editorial_source(url,html,sha256(html.encode()).hexdigest())
            self.assertIsNone(record["canonical_declaration"])
            self.assertIsNone(record["repo"])

    def test_mdn_filename_must_be_exact(self):
        for suffix in ("indexXmd", "index/md", "index-md"):
            record = self.record(1, path=self.paths[1].replace("index.md", suffix))
            self.assertIsNone(record["source"])
            self.assertIsNone(record["repo"])

    def test_inert_and_ambiguous_links_are_not_page_citations(self):
        url = self.urls[1]
        for fragment in (f'<template><a href="{url}"></a></template>',
                         f'<noscript><a href="{url}"></a></noscript>',
                         f'<a href="/other" href="{url}"></a>'):
            with self.subTest(fragment=fragment):
                result = self.compare(fragment)
                self.assertNotEqual(result["status"], "cross_reference")
                self.assertFalse(result["factual_independence_verified"])
                active = self.compare(fragment + f'<a href="{url}"></a>')
                self.assertEqual(active["directions"], ["A→B"])

    def test_inactive_standard_mentions_do_not_imply_shared_sources(self):
        for fragment in ("<!--RFC 8259-->", "<script>RFC 8259</script>",
                         "<style>/* RFC 8259 */</style>", '<div title="RFC 8259"></div>',
                         "<p hidden>RFC 8259</p>", "<template><span>RFC 8259</span></template>"):
            with self.subTest(fragment=fragment):
                result = self.compare(fragment, "RFC 8259")
                self.assertEqual(result["common_standards"], [])
                self.assertFalse(result["factual_independence_verified"])
                self.assertEqual(self.compare(fragment + "<p>RFC 8259</p>", "rfc8259")["common_standards"], ["RFC 8259"])

    def test_relative_reference_uses_explicit_document_base(self):
        def record(base):
            html = f'<head>{base}</head><a href="report#part">read</a>'
            return editorial_source(self.urls[0],html,sha256(html.encode()).hexdigest())
        base = '<base href="https://example.org/data/">'
        other = self.record(1,'<a href="https://example.org/data/report">read</a>')
        def compare(left):
            return compare_origins(self.urls,dict(zip(self.urls,[left,other])))
        self.assertEqual(compare(record(base))["shared_link_count"],1)
        for invalid in (base+base, '<base href="/relative/">', '<template>'+base+'</template>',
                        '<base href="https://example.org/data/" href="/other/">'):
            self.assertEqual(compare(record(invalid))["shared_link_count"],0)
        self.assertFalse(compare(record(base))["factual_independence_verified"])
