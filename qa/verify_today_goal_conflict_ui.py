from contextlib import closing
from datetime import datetime,timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
import os,sys,threading
from playwright.sync_api import sync_playwright,expect
# 检查冲突卡片的目标归属，不能根据名称猜测项目。
with TemporaryDirectory(dir=Path.cwd()) as tmp:
    t=Path(tmp)
    os.environ.update(EVA_DB=str(t/'main.db'),EVA_PROJECT_DB=str(t/'registry.db'),
        EVA_NO_MODEL='1',EVA_PROJECT_GOALS='0',EVA_ENGINE_ASSETS=str(Path.cwd()))
    import server as s,life
    s.initialize()
    now=datetime.now(life.BJ);due=now.replace(second=0,microsecond=0)+timedelta(minutes=5)
    assert due.date()==now.date(),'fixture must have same-day upcoming slot'
    tables=('entries','goals','goal_steps','life_rules','life_inbox','desktop_sent','reminder_inbox')
    def state(db):return {n:[tuple(r) for r in db.execute('SELECT * FROM '+n+' ORDER BY rowid')] for n in tables}
    names=['<img src=x onerror=alert(1)>','SYNTHETIC_GOAL_B','SYNTHETIC_GOAL_C','SYNTHETIC_GOAL_D']
    with closing(s.connect()) as db,db:
        db.execute("INSERT INTO memory_access(session) VALUES('fixture-a')")
        for gid,name in enumerate(names,1):
            db.execute("INSERT INTO goals(id,title,total) VALUES(?,?,1)",(gid,name))
            eid=db.execute("INSERT INTO entries(kind,content,due) VALUES('task',?,?)",
                (f'SYNTHETIC_TASK_{gid}',due.astimezone(life.UTC).isoformat())).lastrowid
            db.execute("INSERT INTO goal_steps VALUES(?,?)",(gid,eid))
        before=state(db)
    http=s.ThreadingHTTPServer(('127.0.0.1',0),s.Handler);s.PORT=http.server_port
    threading.Thread(target=http.serve_forever,daemon=True).start()
    try:
      with sync_playwright() as p:
        browser=p.chromium.launch(channel='msedge',headless=True,chromium_sandbox=True)
        page=browser.new_page();page.set_default_timeout(6000)
        page.add_init_script("localStorage.setItem('eva.activeSession','fixture-a')")
        errors=[];requests=[];dialogs=[]
        page.on('pageerror',lambda e:errors.append(str(e)))
        page.on('request',lambda r:requests.append((r.method,r.url)))
        def dismiss(d):dialogs.append(d.type);d.dismiss()
        page.on('dialog',dismiss)
        address='http://127.0.0.1:'+str(s.PORT)+'/'
        with page.expect_response(lambda r: '/api/personal?' in r.url and r.status==200) as ev:
            page.goto(address)
        data=ev.value.json()['plan']
        f=next(x for x in data['focus'] if x['kind']=='conflict')
        assert f['sourceCount']==4 and len(f['refs'])==3 and len(f['goalRefs'])==3,f
        card=page.locator('#today-focus li').filter(has_text='同一分钟')
        expect(card).to_have_count(1)
        expect(card).to_contain_text('已展示 3 / 4 条登记来源')
        if '--initial-only' not in sys.argv:
            expect(card).to_contain_text('不代表项目关联')
            for goal in f['goalRefs']:
                g=goal['goal_id']; task=goal['task_id']
                a=card.locator(f'a[href="#goal-{g}"]')
                expect(a).to_have_count(1)
                expect(a).to_contain_text(goal['title'])
                expect(a).to_contain_text('待办 #'+str(task))
                expect(page.locator(f'#goal-{g}')).to_have_count(1)
            expect(card.locator('a[href="#goal-4"]')).to_have_count(0)
            assert not card.locator('img').count() and not dialogs and not errors
            assert page.url==address and not any(m=='POST' and '/api/goals' in u for m,u in requests)
            with closing(s.connect()) as db:assert before==state(db)
            print('real Edge',browser.version,'4 same-minute tasks, API sourceCount=4 refs=3 goalRefs=3; all three exact goal links & task IDs, text-only hostile title, fourth absent disclosed; no project inference/navigation/writes; 7 SQLite source tables unchanged; JS errors',errors)
        browser.close()
    finally:
        http.shutdown();http.server_close()
