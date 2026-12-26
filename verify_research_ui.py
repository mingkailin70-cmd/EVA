"""用真实 Edge 验证重新授权。只使用合成网页，默认不启动 Office。"""
import argparse
import os
from pathlib import Path
import tempfile
import threading
from playwright.sync_api import sync_playwright, expect


def run(app, tmp, save=False):
    os.environ["EVA_OFFICE_COPY_DIR"] = str(tmp) if save else ""
    os.environ.update(EVA_NO_MODEL="1", EVA_DB=str(tmp/"demo.db"),
                      EVA_PROJECT_DB=str(tmp/"projects.db"))
    import server
    import public_web as web

    calls = []
    route = [1]
    def replay(url, network, guard, events):
        guard()
        calls.append(url)
        if url.startswith(web.ENGINES["Bing"]):
            html = "".join(f'<h2><a href="https://{host}/demo">Python reference</a></h2>'
                           for host in ("learn.microsoft.com", "www.fujian.gov.cn", "other.gov.cn"))
        else:
            html = f"<title>Demo</title><p>Python 演示，测试数据只在本机使用。{url}</p>"
        events.append(web.provenance.event(url, html.encode(), "TLSv1.3", b"fixture", 1))
        return html

    web.fetch = replay
    web.network = lambda: route[0]
    server.initialize()
    http = server.ThreadingHTTPServer(("127.0.0.1", 0), server.Handler)
    server.PORT = http.server_port
    threading.Thread(target=http.serve_forever,daemon=True).start()
    try:
        with sync_playwright() as pw:
            browser = pw.chromium.launch(channel="msedge", chromium_sandbox=True)
            page = browser.new_page()
            page.set_default_timeout(5000)
            errors = []
            page.on("pageerror",lambda e: errors.append(str(e)))
            page.goto(f"http://127.0.0.1:{server.PORT}/agent")
            page.click("#desk summary")
            button = page.locator("#desk-next")
            status = page.locator("#desk-status")
            def select():
                page.fill("#desk-query", "Python")
                button.click()
                expect(button).to_have_text("确认搜索")
                readers=page.locator("#desk-output details")
                readers.locator("summary").click()
                expect(readers).to_contain_text("learn.microsoft.com")
                expect(readers).to_contain_text("www.fujian.gov.cn")
                button.click()
                expect(button).to_have_text("预览原页")
                boxes = page.locator("#desk-output input")
                expect(boxes).to_have_count(2)
                expect(page.locator("#desk-output label").filter(has_text="other.gov.cn")).to_contain_text("仅发现")
                for box in boxes.all():
                    box.check()
                page.fill("#desk-term", "Python")
                button.click()
                expect(button).to_have_text("确认读取")

            select()
            route[0] += 1
            button.click()
            expect(status).to_contain_text("网络变化")
            assert len(calls)==1
            route[0] -= 1
            select()
            assert len(calls)==2
            button.click()
            expect(status).to_contain_text("两个发布方均有匹配段落")
            page.get_by_text("查看来源记录",exact=True).first.click()
            expect(page.get_by_text("原页响应 SHA-256",exact=False).first).to_be_visible()
            page.click("#desk-output summary")
            expect(page.locator("#desk-output pre")).to_contain_text("未核验")
            assert len(calls)==4
            if save:
                import hashlib
                with page.expect_response(lambda r:r.url.endswith("research-desk") and
                                          r.request.post_data_json["action"]=="save",timeout=42000) as saved:
                    page.get_by_text(f"确认另存 {app} 副本",exact=True).click()
                receipt = saved.value.json()
                print(receipt)
                expect(page.locator("#desk-output details p")).to_contain_text("已重新打开")
                target = tmp / receipt["filename"]
                assert hashlib.sha256(target.read_bytes()).hexdigest() == receipt["sha256"]
                request = saved.value.request
                retry = page.request.post(request.url,data=request.post_data_json,
                                          headers={"Origin":f"http://127.0.0.1:{server.PORT}"})
                assert not retry.ok and list(tmp.glob("EVA-*")) == [target]
                print("replay",retry.status)
            elif app:
                page.get_by_text(f"确认用 {app} 检查草稿",exact=True).click()
                expect(page.locator("#desk-output details p")).to_contain_text("未保存",timeout=42000)
            else:
                with page.expect_response(lambda r:r.url.endswith("research-desk") and
                                          r.request.post_data_json["action"]=="cancel") as cancelled:
                    page.fill("#desk-query","新搜索词")
                assert cancelled.value.json()["cancelled"]
                expect(page.locator("#desk-output details")).to_have_count(0)
            assert not errors and len(calls)==4
            print(browser.version, "PASS", app or "edit-revoked", "offline")
            browser.close()
    finally:
        http.shutdown()
        http.server_close()


if __name__=="__main__":
    parser=argparse.ArgumentParser()
    parser.add_argument("--app", choices=("Word","Excel"))
    parser.add_argument("--save-copy",action="store_true")
    args=parser.parse_args()
    if args.save_copy and args.app != "Excel":
        parser.error("--save-copy requires --app Excel")
    with tempfile.TemporaryDirectory() as tmp:
        run(args.app, Path(tmp), args.save_copy)
