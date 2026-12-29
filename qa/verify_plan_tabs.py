from contextlib import closing
from datetime import datetime,timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
import os,threading,json,sys
from playwright.sync_api import sync_playwright,expect
with TemporaryDirectory(dir=Path.cwd()) as tmp:
    t=Path(tmp)
    os.environ.update(EVA_DB=str(t/'main.db'),EVA_PROJECT_DB=str(t/'registry.db'),EVA_NO_MODEL='1',EVA_PROJECT_GOALS='0',EVA_ENGINE_ASSETS=str(Path.cwd()))
    import server as s,life,weekly_review
    s.initialize()
    folder=t/'synthetic-project';folder.mkdir();(folder/'fixture.txt').write_text('synthetic project',encoding='utf8')
    project=s.PROJECTS.register('default','SYNTHETIC_PROJECT',str(folder))
    s.PROJECTS.select('default',project)
    now=datetime.now(life.BJ);due=now.replace(second=0,microsecond=0)+timedelta(minutes=3)
    tables=('entries','goals','goal_steps','life_rules','life_inbox','desktop_sent','reminder_inbox','schedule_version')
    def state(db):return {n:[tuple(r) for r in db.execute('SELECT * FROM '+n+' ORDER BY rowid')] for n in tables}
    with closing(s.connect()) as db,db:
        db.execute("INSERT INTO memory_access(session) VALUES('default')")
        db.execute("INSERT INTO entries(kind,content) VALUES('memory','我的学习目标是英语')")
        for gid in (1,2):
            db.execute("INSERT INTO goals(id,title,total) VALUES(?,'SYNTHETIC_GOAL',1)",(gid,))
            eid=db.execute("INSERT INTO entries(kind,content,due,done) VALUES('task',?,?,0)",('SYNTHETIC_TASK',due.astimezone(life.UTC).isoformat())).lastrowid
            db.execute("INSERT INTO goal_steps VALUES(?,?)",(gid,eid))
        before=state(db)
    http=s.ThreadingHTTPServer(('127.0.0.1',0),s.Handler);s.PORT=http.server_port
    threading.Thread(target=http.serve_forever,daemon=True).start()
    try:
      with sync_playwright() as p:
        browser=p.chromium.launch(channel='msedge',headless=True,chromium_sandbox=True)
        context=browser.new_context()
        context.add_init_script("localStorage.setItem('eva.activeSession','default')")
        errors=[];posts=[]
        addr='http://127.0.0.1:'+str(s.PORT)+'/'
        a,b=context.new_page(),context.new_page()
        for page in (a,b):
            page.on('pageerror',lambda e:errors.append(str(e)))
            page.on('request',lambda r:posts.append(json.loads(r.post_data)) if r.method=='POST' and r.url.endswith('/api/goals') else None)
            page.goto(addr)
        def preview(page):
            with page.expect_response(lambda r:r.url.endswith('/api/goals') and r.request.method=='POST' and r.request.post_data_json['action']=='review_move') as ev:
                page.locator('#goal-1').get_by_role('button',name='预览重排',exact=True).click()
            assert ev.value.status==200
            t=ev.value.json()['token'];assert t
            panel=page.locator('#goal-1 .move-preview')
            expect(panel.get_by_role('button',name='确认调整（5 分钟内有效）')).to_be_visible()
            return t,panel
        x,pa=preview(a)
        y,pb=preview(b)
        assert x!=y and x not in weekly_review._pending and y in weekly_review._pending
        # 取消 B 当前票据，A 旧票永远不能再生效。
        with b.expect_response(lambda r:r.url.endswith('/api/goals') and r.request.post_data_json['action']=='cancel_move') as ev:
            pb.get_by_role('button',name='关闭预览').click()
        assert ev.value.json()['cancelled'] is True
        expect(pb).to_have_count(0)
        a.wait_for_timeout(500)
        stale=pa.get_by_role('button',name='确认调整（5 分钟内有效）').count()!=0
        print('same selected synthetic project',project,'Edge',browser.version,'A stale confirmation visible after B preview+cancel:',stale,'A/B ticket invalid',x not in weekly_review._pending,y not in weekly_review._pending,flush=True)
        # 重新申请必须产生不同的票据，并可正常撤销。
        z,pz=preview(a)
        assert z not in (x,y) and z in weekly_review._pending
        # 复习与改期共用同会话的预览名额，跨类型也应同步失效。
        b.locator("#week-panel summary").click()
        with b.expect_response(lambda r:r.url.endswith("/api/goals") and r.request.post_data_json["action"]=="review_week") as ev:
            b.locator("#week-preview").click()
        assert ev.value.status==200,ev.value.text()
        week=ev.value.json()["token"]
        assert z not in weekly_review._pending and week in weekly_review._pending
        expect(b.locator("#week-confirm")).to_be_visible()
        expect(pz).to_have_count(0,timeout=2000)
        z,pz=preview(a)
        assert week not in weekly_review._pending and z in weekly_review._pending
        expect(b.locator("#week-confirm")).to_be_hidden(timeout=2000)
        print("move -> week -> move: superseded confirmations hidden")
        with a.expect_response(lambda r:r.url.endswith('/api/goals') and r.request.post_data_json['action']=='cancel_move') as ev:
            pz.get_by_role('button',name='关闭预览').click()
        assert ev.value.json()['cancelled'] is True
        with closing(s.connect()) as db:assert before==state(db)
        assert not errors and not any(v['action']=='confirm_move' for v in posts)
        print('fresh authorization',z not in (x,y),'new ticket cancelled',z not in weekly_review._pending,'8 tables unchanged',not errors,'actions',[v['action'] for v in posts],flush=True)
        browser.close()
        assert not stale,'stale A confirm UI still visible'
    finally:
        http.shutdown();http.server_close()

