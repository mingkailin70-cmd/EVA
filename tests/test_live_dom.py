"""Actual isolated Edge, in-memory authored dynamic fixture; zero external IO."""
import unittest
from ports.web.live_dom import LiveDOMObservation
import source_receipt as sr

URL = "https://synthetic.invalid/dynamic"
HTML = """<!doctype html><title>Catalog</title><main id="content"><h1>Catalog</h1></main>
<script>
setTimeout(()=>{
 const root=document.getElementById('content');
 root.innerHTML='<h1>Catalog</h1><p>almanac live generated candidate</p>'+
 '<p hidden>almanac hidden text</p><p style="opacity:0">almanac invisible opacity</p>'+
 '<p id="covered">almanac covered text</p>';
 const r=document.getElementById('covered').getBoundingClientRect();
 const o=document.createElement('div');
 Object.assign(o.style,{position:'fixed',left:r.left+'px',top:r.top+'px',
 width:r.width+'px',height:r.height+'px',background:'white',zIndex:999});
 document.body.append(o);
},50);
</script><img src="https://external.invalid/unapproved.png">"""

class LiveDOMTest(unittest.TestCase):
    def test_same_page_live_body_and_revocation(self):
        from playwright.sync_api import sync_playwright
        with sync_playwright() as pw:
            browser = pw.chromium.launch(channel="msedge", chromium_sandbox=True, headless=True, timeout=10000,
                     args=["--disable-background-networking","--disable-sync","--no-first-run","--disable-component-update"])
            try:
                ctx=browser.new_context(service_workers="block",accept_downloads=False,viewport={"width":800,"height":540})
                requested=[]
                def route(r):
                    requested.append(r.request.url)
                    if r.request.url == URL:
                        r.fulfill(status=200,content_type="text/html",body=HTML)
                    else:
                        r.abort()
                ctx.route("**/*",route)
                page=ctx.new_page()
                page.goto(URL,timeout=5000)
                page.get_by_text("almanac live generated candidate").wait_for(timeout=3000)
                self.assertEqual(requested,[URL,"https://external.invalid/unapproved.png"])
                original=ctx.new_cdp_session(page)
                frame=original.send("Page.getFrameTree")["frameTree"]["frame"]
                # This is explicitly a synthetic receipt: interception is not TLS evidence.
                receipt=sr.event(URL,HTML.encode(),"TLSv1.3",b"synthetic-only",1,"article")
                active=True
                def enroll(cdp=original):
                    binding=("p",frame["id"],frame["loaderId"],URL,receipt["digest"])
                    return LiveDOMObservation(cdp,*binding[:3],URL,HTML,receipt,["almanac"],
                                              lambda live,b:active and live is cdp and b==binding)
                watch=enroll()
                got=watch.observe()
                self.assertEqual(got["state"],"rendered_observed",got)
                self.assertEqual(got["lines"],[{"text":"almanac live generated candidate"}],got)
                self.assertEqual(got["sources"],[])
                self.assertEqual(got["trust"],"rendered_unverified")
                self.assertEqual(got["body_sha256"],receipt["digest"])
                with self.assertRaises(PermissionError):watch.observe()
                class Revoke:
                    def send(self,method,params):
                        nonlocal active
                        result=original.send(method,params)
                        if method=="Runtime.evaluate":active=False
                        return result
                revoked=enroll(Revoke())
                with self.assertRaises(PermissionError):revoked.observe()
                active=True
                page.evaluate("document.title='Sign in'")
                self.assertEqual(enroll().observe()["state"],"rendered_unavailable")
                page.evaluate("document.title='Catalog'")
                changed=enroll()
                page.reload(timeout=5000)
                with self.assertRaises(PermissionError):changed.observe()
                self.assertEqual(set(requested),{URL,"https://external.invalid/unapproved.png"})
                ctx.close()
            finally:
                browser.close()


class LiveDOMGuardTest(unittest.TestCase):
    """No browser or network. Simulate CDP transitions at each read boundary."""

    def setUp(self):
        self.frame = dict(id="frame", loaderId="loader", url=URL)
        self.calls = []
        self.active = True
        self.receipt = sr.event(URL, HTML.encode(), "TLSv1.3", b"fixture", 1, "article")

    def send(self, method, params):
        self.calls.append(method)
        if method == "Page.getFrameTree":
            return {"frameTree": {"frame": self.frame.copy()}}
        if method == "Page.createIsolatedWorld":
            self.on_world()
            return {"executionContextId": 3}
        if method == "Runtime.evaluate":
            self.on_read()
            return {"result": {"value": ["almanac candidate"]}}
        self.fail(method)

    def on_world(self):
        pass

    def on_read(self):
        pass

    def enroll(self, current=None):
        return LiveDOMObservation(self, "page", "frame", "loader", URL, HTML,
                                  self.receipt, ["almanac"], current or (lambda *_: self.active))

    def test_changed_loader_during_world_creation_blocks_dom_read(self):
        self.on_world = lambda: self.frame.update(loaderId="new")
        with self.assertRaises(PermissionError):
            self.enroll().observe()
        self.assertNotIn("Runtime.evaluate", self.calls)

    def test_fragment_only_navigation_at_read_discards_answer(self):
        self.on_read = lambda: self.frame.update(urlFragment="#private")
        with self.assertRaises(PermissionError):
            self.enroll().observe()
        self.assertIn("Runtime.evaluate", self.calls)

    def test_revocation_after_read_discards_answer(self):
        self.on_read = lambda: setattr(self, "active", False)
        with self.assertRaises(PermissionError):
            self.enroll().observe()

    def test_lease_expiry_during_current_blocks_send(self):
        from unittest.mock import patch
        clock = [0]
        checks = []
        def current(*_):
            if self.calls == ["Page.getFrameTree"]:
                checks.append(True)
                if len(checks) == 2:
                    clock[0] = 11
            return True
        with patch("ports.web.live_dom.monotonic", side_effect=lambda: clock[0]):
            with self.assertRaises(PermissionError):
                self.enroll(current).observe()
        self.assertEqual(self.calls, ["Page.getFrameTree"])

    def test_same_page_still_returns_only_matched_text(self):
        self.assertEqual(self.enroll().observe()["lines"], [{"text": "almanac candidate"}])
