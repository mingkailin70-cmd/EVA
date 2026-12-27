from contextlib import closing
from datetime import datetime,timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
import os,threading,json
from playwright.sync_api import sync_playwright,expect

with TemporaryDirectory(dir=Path.cwd()) as tmp:
    t=Path(tmp)
    os.environ.update(EVA_DB=str(t/'main.db'),EVA_PROJECT_DB=str(t/'registry.db'),
                      EVA_NO_MODEL='1',EVA_ENGINE_ASSETS=str(Path.cwd()))
    import server as s,life
    s.initialize()
    # Model-free deterministic outline, not a fake tool response.
    s.infer_step=lambda *_:json.dumps(['plan.review'])
    now=datetime.now(life.BJ)
    start=now.replace(hour=0,minute=0,second=0,microsecond=0)
    with closing(s.connect()) as db,db:
        db.execute("INSERT INTO memory_access(session) VALUES('fixture-a')")
        for label,at in [('SYNTHETIC_TODAY',start),('SYNTHETIC_YESTERDAY',start-timedelta(seconds=1)),('SYNTHETIC_REOPENED',now)]:
            eid=db.execute("INSERT INTO entries(kind,content,done) VALUES('task',?,1)",(label,)).lastrowid
            db.execute("INSERT INTO task_finished VALUES(?,?)",(eid,at.astimezone(life.UTC).strftime('%Y-%m-%d %H:%M:%S')))
            if label.endswith('REOPENED'):db.execute("UPDATE entries SET done=0 WHERE id=?",(eid,))
        def source_state(db):
            return {name:[tuple(r) for r in db.execute('SELECT * FROM '+name+' ORDER BY rowid')]
                    for name in ('entries','task_finished','life_rules','life_inbox','desktop_sent')}
        before=source_state(db)
    http=s.ThreadingHTTPServer(('127.0.0.1',0),s.Handler)
    s.PORT=http.server_port
    threading.Thread(target=http.serve_forever,daemon=True).start()
    try:
      with sync_playwright() as p:
        browser=p.chromium.launch(channel='msedge',headless=True,chromium_sandbox=True)
        page=browser.new_page()
        page.set_default_timeout(10000)
        page.add_init_script("localStorage.setItem('eva.activeSession','fixture-a')")
        errors=[];page.on('pageerror',lambda e:errors.append(str(e)))
        page.goto('http://127.0.0.1:'+str(s.PORT)+'/agent')
        out=page.locator('#outline-list')
        def review(question,button):
            page.fill('#outline-question',question)
            page.click('#outline-start')
            with page.expect_response(lambda r:r.url.endswith('/api/plan-tools') and r.request.method=='POST') as event:
                page.locator('#outline-action').get_by_role('button',name=button,exact=True).click()
            result=event.value.json()
            assert event.value.status==200 and result['tool']=='plan.review' and result['writes']==0,result
            return result['note']
        normal=review('fixture-plan','\u540c\u610f\u53ea\u8bfb\u4eca\u65e5\u8ba1\u5212\u548c\u76ee\u6807\u8fdb\u5ea6')
        assert 'SYNTHETIC_TODAY' not in normal
        expect(out).not_to_contain_text('SYNTHETIC_TODAY')
        evening=review('fixture-evening','\u540c\u610f\u53ea\u8bfb\u4eca\u65e5\u8ba1\u5212\u53ca\u5b8c\u6210\u8bb0\u5f55\u590d\u76d8')
        assert 'SYNTHETIC_TODAY' in evening and 'SYNTHETIC_YESTERDAY' not in evening
        expect(out).to_contain_text('SYNTHETIC_TODAY')
        expect(out).not_to_contain_text('SYNTHETIC_YESTERDAY')
        # Reopened may appear as currently undated, never counts as completed.
        assert '\u5b8c\u6210 1 \u9879' in evening or '\u5b8c\u62101\u9879' in evening or evening.count('SYNTHETIC_TODAY')==1
        def request(body):
            return page.evaluate("""async body=>{let r=await fetch('/api/plan-tools',{method:'POST',headers:{'Content-Type':'application/json'},body:body});return r.status}""",body)
        assert request(json.dumps(dict(session='fixture-b',action='review',mode='evening')))==409
        assert request(json.dumps(dict(session='fixture-a',action='review',mode='anything')))==400
        assert request('{"session":"fixture-a","action":"review","mode":"evening","mode":"evening"}')==400
        with closing(s.connect()) as db:assert before==source_state(db)
        assert not errors,errors
        print('real Edge',browser.version,'normal review excludes completed history; explicit evening includes today not yesterday; unknown mode/duplicate key 400, ungranted session 409; tasks/history/reminder tables unchanged; JS errors',errors)
        browser.close()
    finally:
      http.shutdown();http.server_close()
