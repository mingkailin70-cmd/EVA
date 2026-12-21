import unittest
from agent_loop import AgentLoop
from p3_web import Hit
from verified_https import Page
from article_provider import Provider

Q="How to dry a wool sweater"
U="https://www.example.org/wool"
def run(html,fail=False):
    def read(url,**kw):
        if fail: raise ValueError("non_public_destination")
        return Page(U,html,(url,U))
    p=Provider(lambda *a,**k:[Hit("wool",U)],{"www.example.org"},reader=read)
    a=AgentLoop(None,None)
    return a.run_web_research("fixture","fixture-12345",Q,Q,provider=p)[0]["observations"][0]["data"]
class TestArticle(unittest.TestCase):
    def test_source_passage(self):
        r=run("<title>Care</title><main><nav>dry wool sweater nonsense.</nav><article><p>Dry the wool sweater flat on a towel.</p></article></main>")
        self.assertEqual(r["sources"][0]["passage"],"Dry the wool sweater flat on a towel.")
    def test_no_semantic_body_no_source(self):
        self.assertEqual(run("<title>Care</title><div>Dry the wool sweater flat on a towel.</div>")["sources"],[])
    def test_reader_block_keeps_links(self):
        r=run("",True)
        self.assertEqual(len(r["results"]),1)
        self.assertEqual(r["sources"],[])
