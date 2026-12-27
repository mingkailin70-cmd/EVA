"""Edge 在临时双库中验证新目标归属与旧票失效，不运行模型或提醒守护。"""
from contextlib import closing
from pathlib import Path
from tempfile import TemporaryDirectory
import os, threading
from playwright.sync_api import sync_playwright, expect

with TemporaryDirectory() as tmp:
    root=Path(tmp)
    os.environ.update(EVA_DB=str(root/'goals.db'),EVA_PROJECT_DB=str(root/'projects.db'),
                      EVA_PROJECT_GOALS='1',EVA_NO_MODEL='1',EVA_ENGINE_ASSETS=str(Path.cwd()))
    import server as s
    from local_projects import LocalProjects
    s.initialize()
    projects=[]
    for name in ('Alpha','Beta'):
        d=root/name
        d.mkdir()
        (d/'test.txt').write_text('synthetic file')
        projects.append(s.PROJECTS.register('default',name,str(d)))
    a,b=projects
    s.PROJECTS.select('default',a)
    with closing(s.connect()) as db,db:
        db.execute("INSERT INTO memory_access(session) VALUES('default')")
    http=s.ThreadingHTTPServer(('127.0.0.1',0),s.Handler)
    s.PORT=http.server_port
    origin='http://127.0.0.1:'+str(s.PORT)
    threading.Thread(target=http.serve_forever,daemon=True).start()
    try:
        with sync_playwright() as pw:
            browser=pw.chromium.launch(channel='msedge',chromium_sandbox=True)
            page=browser.new_page()
            page.set_default_timeout(5500)
            errors=[]
            page.on('pageerror',lambda e: errors.append(str(e)))
            page.goto(origin+'/')
            page.check('#goal-bind')
            page.fill('#goal-title','合成预算复盘')
            page.fill('#goal-count','2')
            def click(selector,action):
                with page.expect_response(lambda r:r.url.endswith('/api/project-goals') and
                                           r.request.post_data_json['action']==action) as r:
                    page.click(selector)
                return r.value
            def preview():
                r=click('#goal-preview','preview')
                assert r.ok,r.text()
                expect(page.locator('#goal-items')).to_contain_text('Alpha')
                expect(page.locator('#goal-items')).to_contain_text(a)
            preview()
            other=LocalProjects(s.PROJECT_DB)
            for key in (b,a):other.select('default',key)
            assert click('#goal-confirm','confirm').status==409
            assert not s.PROJECT_GOALS.linked('default',a)
            preview()
            r=click('#goal-confirm','confirm')
            assert r.ok,r.text()
            body=r.request.post_data_json
            assert page.request.post(r.url,headers={'Origin':origin},data=body).status==409
            assert page.request.post(r.url,headers={'Origin':'https://example.invalid'},data=body).status==403
            assert s.PROJECT_GOALS.linked('default',a)==[r.json()['id']]
            with closing(s.connect()) as db:
                assert db.execute('SELECT count(*) FROM entries').fetchone()[0]==2
            assert not errors,errors
            print(browser.version,'switch 409, confirm 200, replay 409, origin 403, one goal and two tasks')
            browser.close()
    finally:
        http.shutdown()
        http.server_close()
        s.PROJECT_GOALS.close()
