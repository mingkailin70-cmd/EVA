"""Offline Edge contract test. Synthetic API data, downloads stay in the test profile."""
import base64
import hashlib
from pathlib import Path
import unittest
from project_report import render_report_docx


class ReportCard(unittest.TestCase):
    def test_docx_bytes_and_single_confirmation(self):
        from playwright.sync_api import sync_playwright
        text="本地测试\n\n合成材料"
        digest=hashlib.sha256(text.encode()).hexdigest()
        raw=render_report_docx(text,digest)
        web=Path(__file__).resolve().parents[1]/"web"
        writes=[]
        def route(r):
            url=r.request.url
            if url=="https://eva.invalid/":
                return r.fulfill(path=web/"agent.html",content_type="text/html; charset=utf-8")
            if url=="https://eva.invalid/project-preview.js":
                return r.fulfill(path=web/"project-preview.js",content_type="application/javascript")
            if url=="https://eva.invalid/api/agent/project-preview":
                if r.request.post_data_json["action"]=="prepare_report":
                    return r.fulfill(json=dict(state="await_consent",requestId="sample",note="preview"))
                report=dict(saveAvailable=True,token="sample-token-000",outputDirectory="test",text=text,
                            sourceCount=1,taskCount=0,conflictCount=0,sha256=digest)
                return r.fulfill(json=dict(completion="registered_project_weekly_report",report=report))
            if url=="https://eva.invalid/api/agent/report":
                writes.append(r.request.post_data_json)
                return r.fulfill(json=dict(state="saved",filename="sample.docx",bytes=len(raw),
                    sha256=hashlib.sha256(raw).hexdigest(),docxBase64=base64.b64encode(raw).decode(),
                    format="application/vnd.openxmlformats-officedocument.wordprocessingml.document"))
            return r.abort()
        with sync_playwright() as playwright:
            browser=playwright.chromium.launch(channel="msedge",headless=True,chromium_sandbox=True,
                args=["--disable-background-networking","--disable-sync","--disable-component-update"])
            try:
                ctx=browser.new_context(service_workers="block")
                ctx.route("**/*",route)
                ctx.add_init_script("localStorage.setItem('eva.activeSession','sample')")
                page=ctx.new_page()
                page.set_default_timeout(4000)
                page.goto("https://eva.invalid/")
                page.locator("#report-draft").click()
                page.locator("#project-confirm").click()
                self.assertEqual(page.locator("#report-text").text_content(),text)
                self.assertEqual(writes,[])
                page.locator("#report-save-docx").click()
                with page.expect_download() as event:
                    page.locator("#report-download").click()
                self.assertEqual(event.value.path().read_bytes(),raw)
                self.assertTrue(page.locator("#report-save").is_disabled())
                self.assertEqual(writes,[dict(session="sample",action="save_docx",token="sample-token-000")])
            finally:
                browser.close()
