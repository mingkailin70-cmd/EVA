"""Offline EVA browser-host candidate. Never accepts a URL or performs discovery."""
from asyncio import wait_for
from time import monotonic
from playwright.async_api import async_playwright

async def offline_dom(approved_id, request_id, *, deadline, delay=0, observe=lambda *_: None):
    if not request_id or approved_id != request_id:
        raise PermissionError("request_not_confirmed")
    remaining = deadline - monotonic()
    if remaining <= 0:
        raise TimeoutError("request_expired")
    async with async_playwright() as p:
        observe("driver_ready", request_id)
        remaining = deadline - monotonic()
        if remaining <= 0:
            raise TimeoutError("request_expired_before_launch")
        observe("launch_requested", request_id)
        browser = await p.chromium.launch(channel="msedge", headless=True,
                                          chromium_sandbox=True, timeout=remaining*1000)
        try:
            observe("launch_returned", request_id)
            async def read():
                context = await browser.new_context(offline=True, service_workers="block")
                await context.route("**/*", lambda route: route.abort())
                page = await context.new_page()
                observe("opened", request_id)
                await page.set_content("<main>EVA offline browser fixture</main>")
                if delay:
                    await page.wait_for_selector("#never-present", timeout=0)
                return {"request_id":request_id,"body":await page.locator("main").inner_text(),
                        "url":page.url,"mode":"offline_fixture"}
            return await wait_for(read(), timeout=max(0, deadline-monotonic()))
        finally:
            await browser.close()
            observe("closed", request_id)

