import unittest
from unittest.mock import patch
import background_view as view
import source_receipt as sr

URL="https://example.org/article"
HTML="""<title>Offline sample</title><main><h1>Catalog</h1>
<p>almanac visible factual-looking candidate</p>
<p style='opacity:0'>almanac hidden opacity</p>
<p aria-hidden='true'>almanac hidden aria</p>
<p style='display:none'>almanac hidden display</p>
<p inert>almanac hidden inert</p>
<p><span>almanac visible partial</span><span hidden>hidden child</span></p>
<form><p>almanac hidden form</p></form>
<script>document.querySelector('main').innerHTML='<p>almanac javascript executed</p>';</script>
<img src='https://invalid.example/no-network.png'></main>"""

def receipt(html):
    return sr.event(URL,html.encode(),"TLSv1.3",b"test-cert",1,"article")

class Dom(unittest.TestCase):
    def test_explicit_denial_and_revocation(self):
        with patch.object(view,"_render_child") as child:
            with self.assertRaises(PermissionError):
                view.observe_dom(HTML,["almanac"],lambda:False,url=URL,receipt=receipt(HTML))
            child.assert_not_called()
            child.return_value.returncode=0
            child.return_value.stdout=b'["almanac"]'
            with self.assertRaises(PermissionError):
                view.observe_dom(HTML,["almanac"],iter([True,False]).__next__,url=URL,receipt=receipt(HTML))
            child.assert_called_once()

    def test_private_url_fields(self):
        with patch.object(view,"_render_child") as child:
            for bad in ("https://user:secret@example.org/", "https://@example.org/", URL+"?secret=1"):
                got=view.observe_dom(HTML,["almanac"],lambda:None,url=bad,receipt=receipt(HTML))
                self.assertIsNone(got["url"])
                self.assertNotIn("secret",repr(got))
            child.assert_not_called()
            child.return_value.returncode=0
            child.return_value.stdout=b'["almanac"]'
            url=URL+"?token=secret#private"
            event=sr.event(url,HTML.encode(),"TLSv1.3",b"test-cert",1,"article")
            got=view.observe_dom(HTML,["almanac"],lambda:True,url=url,receipt=event)
            self.assertEqual(got["url"],URL)
            self.assertEqual(got["state"],"rendered_observed")
            self.assertNotIn("secret",repr(got))

    def test_real_visible(self):
        got=view.observe_dom(HTML,["almanac"],lambda:None,url=URL,receipt=receipt(HTML))
        self.assertEqual(got["state"],"rendered_observed",got)
        self.assertEqual(got["lines"],[{"text":"almanac visible factual-looking candidate"}])
        self.assertEqual(got["sources"],[])
        self.assertEqual(got["trust"],"rendered_unverified")
    def test_real_challenge(self):
        html="<title>Sign in</title><main><p>almanac</p><input type=password></main>"
        self.assertEqual(view.observe_dom(html,["almanac"],lambda:None,url=URL,receipt=receipt(html))["state"],"rendered_unavailable")
    def test_hash_and_guard(self):
        with patch.object(view,"_render_child") as child:
            self.assertEqual(view.observe_dom(HTML,["almanac"],lambda:None,url=URL,receipt=receipt("wrong"))["state"],"rendered_unavailable")
            child.assert_not_called()
        with self.assertRaises(PermissionError):
            view.observe_dom(HTML,["almanac"],lambda:(_ for _ in ()).throw(PermissionError()),url=URL,receipt=receipt(HTML))
if __name__=="__main__": unittest.main()
