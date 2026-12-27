from unittest import TestCase
from unittest.mock import patch
import public_web as web
from ports.web.web_session import TextBlocks, WebTools

HTML='''<title>Guide</title>
<p hidden>Hidden fake Python source statement should never be cited.</p>
<div aria-hidden="true"><div><p>Secret fake Python claim in hidden container.</p></div></div>
<div style="color:red; DISPLAY : none !important"><p>CSS fake Python claim explicitly hidden.</p></div>
<p style="visibility:collapse">Collapse fake Python source statement.</p>
<p style="content-visibility:hidden">Content fake Python source statement.</p>
<p style="opacity:0.0">Opacity fake Python source statement.</p>
<div inert><p>Inert fake Python source statement.</p></div>
<details><summary>Closed</summary><p>Closed fake Python source statement.</p></details>
<dialog><p>Dialog fake Python source statement.</p></dialog>
<nav><ul><li>Navigation Python fake claim<li>More hidden</ul></nav>
<p>Visible Python reference statement from ordinary paragraph.</p>
<p>Prefix Python text that exists in the original visible paragraph.<span hidden>Injected fake claim</span>Suffix after hidden text should not join.</p>
<p>Final visible Python paragraph after hidden void element.</p><input hidden>
<details open><p>Open details visible Python source statement.</p></details>'''


class StaticBlocksTests(TestCase):
    def test_both_parsers_exclude_explicit_hidden(self):
        for parser in (web.Article(),TextBlocks()):
            parser.feed(HTML);parser.flush()
            lines=parser.lines if isinstance(parser,TextBlocks) else [s for t,s in parser.blocks if t=="p"]
            self.assertEqual(len(lines),4)
            self.assertTrue(any("Visible Python" in x for x in lines))
            self.assertTrue(any("Open details" in x for x in lines))
            self.assertFalse(any("fake" in x or "Suffix" in x or "Injected" in x for x in lines))

    def test_unclosed_hidden_fail_closed(self):
        for parser in (web.Article(),TextBlocks()):
            parser.feed("<title>Guide</title><p>Visible Python first paragraph</p><div hidden><p>Hidden Python after unclosed tag")
            parser.flush()
            lines=parser.lines if isinstance(parser,TextBlocks) else [s for t,s in parser.blocks if t=="p"]
            self.assertEqual(lines,["Visible Python first paragraph"])

    def test_legacy_actual_excerpt(self):
        def fetch(url,route,guard,events):
            events.append(web.provenance.event(url,HTML.encode(),"TLSv1.3",b"cert",2))
            return HTML
        hit=dict(readable=True,url="https://docs.python.org/a",id=1)
        with patch.object(web,"fetch",side_effect=fetch):
            result=web.inspect_hit(hit,"Python",1,lambda:None,[])
        self.assertTrue(result)
        self.assertTrue(any("Visible Python" in t for t in result))
        self.assertFalse(any("fake" in t or "Suffix" in t for t in result))

    def test_scoped_read_actual_excerpts(self):
        def fetch(url,route,guard,events):
            guard()
            events.append(web.provenance.event(url,HTML.encode(),"TLSv1.3",b"cert",2))
            return HTML
        with patch.object(web,"network",return_value=1),patch.object(web,"fetch",side_effect=fetch):
            tool=WebTools();t=tool.prepare("owner",(),("https://docs.python.org/a",))
            link=next(iter(tool.confirm("owner",t)["links"]))
            page=tool.read("owner",t["id"],link)
            result=tool.passages("owner",t["id"],page["page_id"],["Python"])
        self.assertEqual(result["sources"],[])
        self.assertEqual(len(result["passages"]),4)
        self.assertFalse(any("fake" in t["text"] or "Suffix" in t["text"] for t in result["passages"]))

    def test_css_comments_do_not_hide_visibility_declarations_from_parser(self):
        html='<title>Guide</title><p style="display:/**/none">Hidden fake Python source.</p><div style="visibility /* rule */ : hidden"><p>Hidden fake Python container.</p></div><p style="opacity:/**/0">Hidden fake Python opacity.</p><p>Visible Python reference remains in ordinary paragraph.</p>'
        for parser in (web.Article(),TextBlocks()):
            parser.feed(html);parser.flush()
            lines=parser.lines if isinstance(parser,TextBlocks) else [s for t,s in parser.blocks if t=="p"]
            self.assertEqual(lines,["Visible Python reference remains in ordinary paragraph."])
        def fetch(url,route,guard,events):
            guard()
            events.append(web.provenance.event(url,html.encode(),"TLSv1.3",b"cert",2))
            return html
        with patch.object(web,"network",return_value=1),patch.object(web,"fetch",side_effect=fetch):
            tool=WebTools();t=tool.prepare("owner",(),("https://docs.python.org/a",))
            link=next(iter(tool.confirm("owner",t)["links"]))
            page=tool.read("owner",t["id"],link)
            result=tool.passages("owner",t["id"],page["page_id"],["Python"])
        self.assertEqual([p["text"] for p in result["passages"]],["Visible Python reference remains in ordinary paragraph."])
        self.assertEqual(result["sources"],[])
