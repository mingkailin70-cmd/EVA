from contextlib import closing
from datetime import datetime,timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
import os,threading,json
from playwright.sync_api import sync_playwright,expect
# 使用合成目标核对改期预览，取消后业务表必须保持原样。
with TemporaryDirectory(dir=Path.cwd()) as tmp:
    t=Path(tmp)
    os.environ.update(EVA_DB=str(t/'main.db'),EVA_PROJECT_DB=str(t/'registry.db'),
        EVA_NO_MODEL='1',EVA_PROJECT_GOALS='0',EVA_ENGINE_ASSETS=str(Path.cwd()))
    import server as s,life
    s.initialize()
    now=datetime.now(life.BJ);due=now.replace(second=0,microsecond=0)+timedelta(minutes=3)
    assert due.date()==now.date(),'fixture requires today future slot'
    tables=('entries','goals','goal_steps','life_rules','life_inbox','desktop_sent','reminder_inbox','schedule_version')
    def state(db):return {n:[tuple(r) for r in db.execute('SELECT * FROM '+n+' ORDER BY rowid')] for n in tables}
    with closing(s.connect()) as db,db:
        db.execute("INSERT INTO memory_access(session) VALUES('default')")
        for gid,name,n in [(1,'SYNTHETIC_GOAL_SELECTED',2),(2,'SYNTHETIC_GOAL_OTHER',1)]:
            db.execute("INSERT INTO goals(id,title,total) VALUES(?,?,?)",(gid,name,n))
        def add(gid,label,at,done=0):
            eid=db.execute("INSERT INTO entries(kind,content,due,done) VALUES('task',?,?,?)",
                (label,at.astimezone(life.UTC).isoformat(),done)).lastrowid
            db.execute("INSERT INTO goal_steps VALUES(?,?)",(gid,eid));return eid
        chosen=add(1,'SYNTHETIC_TASK_SELECTED',due)
        completed=add(1,'SYNTHETIC_TASK_COMPLETED',now-timedelta(days=1),1)
        other=add(2,'SYNTHETIC_TASK_OTHER',due)
        before=state(db)
    http=s.ThreadingHTTPServer(('127.0.0.1',0),s.Handler);s.PORT=http.server_port
    threading.Thread(target=http.serve_forever,daemon=True).start()
    try:
      with sync_playwright() as p:
        browser=p.chromium.launch(channel='msedge',headless=True,chromium_sandbox=True)
        page=browser.new_page();page.set_default_timeout(6000)
        page.add_init_script("localStorage.setItem('eva.activeSession','default')")
        errors=[];posts=[];page.on('pageerror',lambda e:errors.append(str(e)))
        page.on('request',lambda r:posts.append(json.loads(r.post_data)) if r.method=='POST' and r.url.endswith('/api/goals') else None)
        addr='http://127.0.0.1:'+str(s.PORT)+'/'
        page.goto(addr)
        card=page.locator('#today-focus li').filter(has_text='同一分钟')
        link=card.locator('a[href="#goal-1"]')
        expect(link).to_have_count(1)
        link.click()
        assert page.url==addr+'#goal-1' and not posts
        target=page.locator('#goal-1')
        with page.expect_response(lambda r:r.url.endswith('/api/goals') and r.request.method=='POST') as ev:
            target.get_by_role('button',name='预览重排',exact=True).click()
        assert ev.value.status==200,ev.value.json()
        preview=ev.value.json()
        assert preview['id']==1 and len(preview['items'])==1 and preview['items'][0]['id']==chosen,preview
        assert preview['items'][0]['reason']=='registered_conflict_or_outside_window'
        assert preview['completed_preserved']==[str(completed)] and preview['items'][0]['before']!=preview['items'][0]['due']
        panel=target.locator('.move-preview')
        for text in ('以下调整尚未保存','每项按 30 分钟估算','未核对外部日历或实际空闲时间',
                     '目标：SYNTHETIC_GOAL_SELECTED','本次建议调整 1 项','其他待办和周期计划不变',
                     'SYNTHETIC_TASK_SELECTED','时间冲突或超出可用时段'):
            expect(panel).to_contain_text(text)
        expect(panel.locator('time')).to_contain_text('→')
        expect(panel).not_to_contain_text('SYNTHETIC_TASK_OTHER')
        with closing(s.connect()) as db:assert before==state(db)
        with page.expect_response(lambda r:r.url.endswith('/api/goals') and r.request.method=='POST') as ev:
            panel.get_by_role('button',name='关闭预览',exact=True).click()
        assert ev.value.status==200 and ev.value.json()['cancelled']
        expect(page.locator('#goal-status')).to_contain_text('预览已撤销，未修改待办。')
        assert [p['action'] for p in posts]==['review_move','cancel_move'],posts
        with closing(s.connect()) as db:assert before==state(db)
        assert not errors,errors
        print('real Edge',browser.version,'conflict target link same page, actual review_move proposed selected goal only; reason and before/after visible, 30-minute/7-day/07-22 local basis and external limits, 1 changed/other unaffected; cancel acknowledged; 8 synthetic SQLite source tables equal pre/post, only preview+cancel, JS errors',errors)
        browser.close()
    finally:
        http.shutdown();http.server_close()
