from unittest import TestCase
from unittest.mock import patch
from tests import test_unknown_reader
from ports.web.unknown_reader import UnknownRead
import origin_reader
from source_receipt import digest

class UnknownVisualTests(TestCase):
    def setUp(self):
        self.f=test_unknown_reader.UnknownTests();self.f.setUp();self.addCleanup(self.f.doCleanups)

    def page(self,url,route,guard,*,explicit_host):
        _,r=self.f.fixture(url,route,guard,explicit_host=explicit_host)
        html='<title>Fixture</title><div>Python visual</div>'
        r.update(digest=digest(html.encode()),bytes=len(html.encode()))
        return html,r

    def reader(self,visual=False):
        return UnknownRead("alice","s","task",self.f.current,self.f.url,"Python",visual=visual)

    def test_default_without_visual(self):
        with patch.object(origin_reader,"_read",side_effect=self.page),patch("background_view.screenshot") as screen:
            x=self.reader()
            r=x.confirm("alice",x.proposal)
            self.assertNotIn("visual",r);screen.assert_not_called()

    def test_visual_bound_to_body_and_unreviewed(self):
        with patch.object(origin_reader,"_read",side_effect=self.page) as read,patch("background_view.screenshot",return_value=b"pixels") as screen,patch("image_ocr.capture",return_value=dict(lines=[dict(text="Python visual",box=[1,2,3,4])],width=800,height=540)):
            x=self.reader(True);r=x.confirm("alice",x.proposal)
            self.assertEqual(r["passages"],[])
            self.assertEqual(r["sources"],[])
            v=r["visual"]
            self.assertEqual(v["trust"],"visual_unreviewed")
            self.assertEqual(v["body_sha256"],r["receipt"]["digest"])
            self.assertEqual(v["screenshot_sha256"],digest(b"pixels"))
            self.assertEqual(v["lines"][0]["text"],"Python visual")
            screen.assert_called_once();read.assert_called_once()

    def test_cancel_discards_visual(self):
        x=self.reader(True)
        def cancel(_):
            x.cancel("alice");return b"pixels"
        with patch.object(origin_reader,"_read",side_effect=self.page),patch("background_view.screenshot",side_effect=cancel),patch("image_ocr.capture") as ocr:
            with self.assertRaises(PermissionError):x.confirm("alice",x.proposal)
            ocr.assert_not_called()

    def test_body_mismatch_no_render(self):
        def mismatch(*a,**kw):
            html,r=self.page(*a,**kw);r["digest"]="0"*64
            return html,r
        with patch.object(origin_reader,"_read",side_effect=mismatch),patch("background_view.screenshot") as screen:
            x=self.reader(True);r=x.confirm("alice",x.proposal)
            self.assertEqual(r["visual"]["state"],"visual_unavailable")
            screen.assert_not_called()


    def test_challenge_no_visual(self):
        def challenge(*a,**kw):
            html,r=self.page(*a,**kw)
            html='<title>Fixture</title><input type="password"><div>Python visual</div>'
            r["digest"]=digest(html.encode())
            return html,r
        with patch.object(origin_reader,"_read",side_effect=challenge),patch("background_view.screenshot") as screen:
            x=self.reader(True)
            with self.assertRaisesRegex(OSError,"challenge"):x.confirm("alice",x.proposal)
            screen.assert_not_called()
