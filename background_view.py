"""在无网、无脚本的独立 Edge 渲染同次响应。禁止页面另取资源。"""
import subprocess
import sys
from pathlib import Path


def screenshot(html):
    python = Path(sys.base_prefix)/"python.exe"
    proc = subprocess.run([python,"-E","-P","-B",__file__],input=html.encode(),capture_output=True,
                          timeout=21,creationflags=subprocess.CREATE_NO_WINDOW)
    if proc.returncode or not proc.stdout.startswith(b"\x89PNG"):
        raise OSError("后台 Edge 未能读取页面")
    return proc.stdout


def observe(html, terms, guard):
    """Render only the approved bytes; callers bind the body digest and scope."""
    import image_ocr
    from source_receipt import digest
    guard()
    result = dict(channel="offline_background_ocr", state="visual_unavailable",
                  trust="visual_unreviewed", lines=[], sources=[])
    try:
        png = screenshot(html)
        guard()
        observed = image_ocr.capture(png)
    except (OSError, ValueError, subprocess.SubprocessError):
        guard()
        return result
    guard()
    normalize = lambda text: "".join(text.casefold().split())
    lines = [dict(text=x["text"], box=x["box"]) for x in observed["lines"]
             if all(normalize(t) in normalize(x["text"]) for t in terms)][:8]
    return dict(result, state="visual_observed" if lines else "visual_no_match",
                lines=lines, width=observed["width"], height=observed["height"],
                screenshot_sha256=digest(png), confidence_available=False)


if __name__ == "__main__":
    from playwright.sync_api import sync_playwright
    html = sys.stdin.buffer.read().decode()
    with sync_playwright() as pw:
        browser = pw.chromium.launch(channel="msedge",chromium_sandbox=True,timeout=10000)
        try:
            ctx = browser.new_context(offline=True,java_script_enabled=False,service_workers="block",
                                      viewport={"width":800,"height":540},accept_downloads=False)
            ctx.route("**/*",lambda route: route.abort())
            page = ctx.new_page()
            page.set_content("""<meta http-equiv="Content-Security-Policy"
                content="default-src 'none'; style-src 'unsafe-inline'; base-uri 'none'; form-action 'none'">
                <style>nav,aside,footer,form,[role=navigation]{display:none!important}</style>"""+html,
                timeout=4500)
            block = page.locator('main h1,article h1,h1:visible').first
            if block.count():
                block.scroll_into_view_if_needed(timeout=1500)
            sys.stdout.buffer.write(page.screenshot(timeout=3000))
        finally:
            browser.close()

