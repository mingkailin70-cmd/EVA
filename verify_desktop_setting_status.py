from contextlib import closing
from datetime import datetime,timezone
from pathlib import Path
from tempfile import TemporaryDirectory
import os,sys,threading,json
from playwright.sync_api import sync_playwright,expect
with TemporaryDirectory(dir=Path.cwd()) as tmp:
    t=Path(tmp)
    os.environ.update(EVA_DB=str(t/'main.db'),EVA_PROJECT_DB=str(t/'registry.db'),
                      EVA_NO_MODEL='1',EVA_ENGINE_ASSETS=str(Path.cwd()))
    import server as s,desktop_alert
    s.initialize()
    def state(db):
        return {name:[tuple(r) for r in db.execute('SELECT * FROM '+name+' ORDER BY rowid')]
                for name in ('entries','reminder_inbox','life_inbox','life_rules','desktop_sent')}
    with closing(s.connect()) as db:
        before=state(db)
    http=s.ThreadingHTTPServer(('127.0.0.1',0),s.Handler);s.PORT=http.server_port
    threading.Thread(target=http.serve_forever,daemon=True).start()
    try:
        with sync_playwright() as p:
            browser=p.chromium.launch(channel='msedge',headless=True,chromium_sandbox=True)
            page=browser.new_page()
            page.set_default_timeout(6000)
            errors=[];page.on('pageerror',lambda e:errors.append(str(e)))
            page.goto('http://127.0.0.1:'+str(s.PORT)+'/')
            toggle=page.locator('#desktop'); label=page.locator('#desktop-state')
            expect(toggle).to_be_enabled();expect(toggle).not_to_be_checked()
            expect(label).to_contain_text('已关闭桌面提示')
            if '--initial-only' in sys.argv:
                browser.close()
            else:
                def enabled():
                    with closing(s.connect()) as db:return desktop_alert.enabled(db)
                def refresh():
                    page.evaluate('refreshBrief()')
                other=browser.new_page()
                other.goto('http://127.0.0.1:'+str(s.PORT)+'/')
                expect(other.locator('#desktop')).to_be_enabled()
                other.check('#desktop')
                expect(other.locator('#desktop-state')).to_contain_text('已开启')
                assert enabled()
                refresh()
                expect(toggle).to_be_checked()
                expect(label).to_contain_text('已开启')
                expect(label).to_contain_text('系统可能隐藏横幅')
                expect(label).to_contain_text('07:00')
                posts=[]
                def drop_post(route):
                    receipt=route.fetch()
                    assert receipt.status==200
                    posts.append(receipt.json()['desktop'])
                    route.abort()
                page.route('**/api/desktop',drop_post)
                toggle.uncheck()
                expect(label).to_contain_text('已重新核对')
                expect(label).to_contain_text('已关闭桌面提示')
                expect(toggle).not_to_be_checked();expect(toggle).to_be_enabled()
                assert not enabled() and posts==[False]
                # The server commits the second POST but both POST response and readback fail.
                page.route('**/api/life',lambda route:route.abort())
                toggle.check()
                expect(label).to_contain_text('暂时无法核对当前设置')
                expect(toggle).to_be_disabled()
                assert toggle.evaluate('(node)=>node.indeterminate') and enabled() and posts==[False,True]
                page.unroute('**/api/life')
                page.unroute('**/api/desktop')
                refresh()
                expect(toggle).to_be_enabled();expect(toggle).to_be_checked()
                assert not toggle.evaluate('(node)=>node.indeterminate')
                expect(label).to_contain_text('已开启')
                assert not errors,errors
                with closing(s.connect()) as db:assert state(db)==before
                print('real Edge',browser.version,'initial disabled feedback verified; second-page enable and readback; committed lost POST confirmed by GET, no retry; committed lost POST+GET shows indeterminate/disabled; subsequent GET restores; actual SQLite config final enabled, observed POSTs',posts,'5 source tables unchanged; no notification worker; JS errors',errors)
                browser.close()
    finally:
        http.shutdown();http.server_close()
