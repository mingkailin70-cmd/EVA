"""Actual isolated Edge dynamic evidence review. All navigation is locally fulfilled."""
import unittest
from ports.web.live_dom import LiveDOMObservation
from ports.web.live_dom_review import LiveDOMReview
from source_receipt import event,digest

URL="https://synthetic.invalid/eva-review"
HTML="""<!doctype html><title>Catalog</title><main><h1>Catalog</h1>
<p id="alpha">almanac first candidate</p><p hidden>almanac hidden marker</p>
<p id="other" style="opacity:0">almanac invisible marker</p>
</main><script>setTimeout(()=>{
 const block=document.createElement('p');block.id='dynamic';
 block.textContent='almanac live candidate';document.querySelector('main').append(block);
},40)</script><img src="https://external.invalid/not-authorized.png">"""


class LiveReviewTests(unittest.TestCase):
    def test_actual_edge_locators_rendered_change_reload_and_stable_receipt(self):
        from playwright.sync_api import sync_playwright
        with sync_playwright() as pw:
            browser=pw.chromium.launch(channel="msedge",chromium_sandbox=True,headless=True,
                timeout=10000,args=["--disable-background-networking","--disable-sync",
                                    "--no-first-run","--disable-component-update"])
            try:
                ctx=browser.new_context(service_workers="block",accept_downloads=False,
                                        viewport={"width":800,"height":540})
                requests=[]
                def route(r):
                    requests.append(r.request.url)
                    if r.request.url==URL:
                        r.fulfill(status=200,content_type="text/html",body=HTML)
                    else:r.abort()
                ctx.route("**/*",route)
                page=ctx.new_page();page.goto(URL,timeout=5000)
                page.get_by_text("almanac live candidate").wait_for(timeout=3000)
                cdp=ctx.new_cdp_session(page)
                receipt=event(URL,HTML.encode(),"TLSv1.3",b"synthetic-only",1,"article")
                active=True
                def enroll(cls=LiveDOMReview):
                    frame=cdp.send("Page.getFrameTree")["frameTree"]["frame"]
                    bound=("test-page",frame["id"],frame["loaderId"],URL,receipt["digest"])
                    return cls(cdp,*bound[:3],URL,HTML,receipt,["almanac"],
                               lambda live,b:active and live is cdp and b==bound)
                # Old API remains exact; this is not a source receipt.
                self.assertEqual(enroll(LiveDOMObservation).observe()["lines"],
                                 [{"text":"almanac first candidate"},{"text":"almanac live candidate"}])
                job=enroll();before=job.preview()
                self.assertEqual(before["state"],"rendered_preview")
                self.assertEqual(before["sources"],[])
                self.assertEqual(before["trust"],"rendered_unverified")
                self.assertEqual(before["body_sha256"],receipt["digest"])
                for row in before["lines"]:
                    self.assertEqual(row["text_sha256"],digest(row["text"].encode()))
                    self.assertEqual(page.locator(row["locator"]).inner_text(),row["text"])
                    self.assertNotIn("#",row["locator"])
                self.assertNotIn("hidden marker",str(before))
                self.assertNotIn("invisible marker",str(before))
                # Real authored same-document mutation; original loader ID is unchanged.
                page.evaluate("document.querySelector('#dynamic').textContent='almanac updated candidate'")
                self.assertEqual(cdp.send("Page.getFrameTree")["frameTree"]["frame"]["loaderId"],job.binding[2])
                denied=job.confirm(before["nonce"],confirmed=True,send_one=lambda _:self.fail("old rendered data delivered"))
                self.assertEqual(denied["state"],"rendered_changed")
                self.assertEqual(denied["lines"],[])
                self.assertEqual(denied["sources"],[])
                with self.assertRaises(PermissionError):
                    job.confirm(before["nonce"],confirmed=True,send_one=lambda _:self.fail("replay"))
                fresh=enroll();p=fresh.preview()
                self.assertNotEqual(p["rendered_snapshot_sha256"],before["rendered_snapshot_sha256"])
                sent=[]
                done=fresh.confirm(p["nonce"],confirmed=True,send_one=lambda x:(sent.append(x),1)[1])
                self.assertEqual(done["state"],"delivered")
                self.assertEqual(len(sent),1)
                self.assertEqual(sent[0]["state"],"rendered_confirmed")
                self.assertEqual(sent[0]["lines"],p["lines"])
                self.assertEqual(sent[0]["rendered_snapshot_sha256"],p["rendered_snapshot_sha256"])
                self.assertIn("almanac updated candidate",str(sent))
                self.assertEqual(sent[0]["sources"],[])
                # The challenge cannot be promoted to a stale source or bypassed.
                blocked=enroll();q=blocked.preview()
                page.evaluate("document.title='Sign in'")
                rejected=blocked.confirm(q["nonce"],confirmed=True,send_one=lambda _:self.fail("blocked delivered"))
                self.assertEqual(rejected["state"],"rendered_unavailable")
                self.assertEqual(rejected["lines"],[])
                page.evaluate("document.title='Catalog'")
                changed=enroll();q=changed.preview()
                page.reload(timeout=5000)
                self.assertNotEqual(cdp.send("Page.getFrameTree")["frameTree"]["frame"]["loaderId"],changed.binding[2])
                denied=changed.confirm(q["nonce"],confirmed=True,send_one=lambda _:self.fail("reloaded evidence delivered"))
                self.assertEqual(denied["state"],"rendered_page_changed")
                self.assertEqual(denied["lines"],[])
                page.get_by_text("almanac live candidate").wait_for(timeout=3000)
                revoked=enroll();q=revoked.preview();active=False
                with self.assertRaises(PermissionError):
                    revoked.confirm(q["nonce"],confirmed=True,send_one=lambda _:self.fail("revoked evidence delivered"))
                self.assertEqual(set(requests),{URL,"https://external.invalid/not-authorized.png"})
                ctx.close()
            finally:
                browser.close()


if __name__=="__main__":
    unittest.main()
