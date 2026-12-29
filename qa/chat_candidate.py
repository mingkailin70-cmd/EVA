"""单模型接线抽查。只转发下方合成问题，正式服务保留独立测试会话。
经旧聊天封装会增加系统提示，不能代替原生版本验收。浏览器只核对外发范围。
"""
import json
import os
import tempfile
import threading
import uuid
from urllib.request import Request, urlopen
from playwright.sync_api import sync_playwright, expect

QUESTIONS = ("解释一下日食，简短一点。", "上网查下一次日食的观测资料，给出原始网页链接。")


class Relay:
    status="ready"
    def ready(self):
        return True

    def stream(self, effort, profile, history, user, *, image=None):
        assert image is None
        assert user in QUESTIONS and all(m["role"] in ("user","assistant") for m in history)
        base="http://127.0.0.1:38117"
        prompt=profile+"\n对话记录："+json.dumps(history,ensure_ascii=False)+"\n本轮需求："+user
        assert len(prompt)<=1000
        sid="p1_probe_"+uuid.uuid4().hex[:10]
        req=Request(base+"/api/chat",json.dumps(dict(text=prompt,session=sid,reasoning=effort)).encode(),
                    {"Content-Type":"application/json","Origin":base})
        with urlopen(req,timeout=90) as response:
            for line in response:
                event=json.loads(line)
                if event.get("text"):
                    yield event["text"]
            assert event.get("done") and not event.get("usedMemories")
            print(sid,event["firstMs"],flush=True)


def run():
    import server as s
    s.initialize()
    s.engine=Relay()
    with s.ThreadingHTTPServer(("127.0.0.1",0),s.Handler) as http, sync_playwright() as pw:
        s.PORT=http.server_port
        threading.Thread(target=http.serve_forever,daemon=True).start()
        browser=pw.chromium.launch(channel="msedge",headless=True)
        try:
            page=browser.new_page()
            page.set_default_timeout(90000)
            errors=[]
            actions=[]
            page.on("pageerror",lambda e:errors.append(str(e)))
            page.on("request",lambda r:actions.append(r.post_data_json["action"]) if r.url.endswith("/research-desk") else None)
            page.goto(f"http://127.0.0.1:{s.PORT}/")
            for q in QUESTIONS:
                page.fill("#query",q)
                page.click("#send")
                expect(page.locator("#send")).to_be_enabled(timeout=90000)
                print(page.locator("#chat").inner_text()[-210:],flush=True)
                assert not errors,errors
                expect(page.locator("#query")).to_have_value("",timeout=90000)
                if q==QUESTIONS[0]:
                    assert not page.locator("#chat input").count()
            assert page.locator("#chat input").count()==1
            page.locator("#chat button").first.click()
            expect(page.locator("#chat button").first).to_have_text("确认搜索")
            with page.expect_response("**/api/agent/research-desk"):
                page.locator("#chat button").last.click()
            expect(page.locator("#chat input")).to_have_count(0)
            print(actions,errors)
            assert not errors and actions==["prepare","cancel"]
        finally:
            browser.close()
            http.shutdown()


if __name__=="__main__":
    with tempfile.TemporaryDirectory() as t:
        os.environ.update(EVA_NO_MODEL="1",EVA_DB=t+"/test.db",EVA_PROJECT_DB=t+"/projects.db")
        run()
