from contextlib import closing
from datetime import datetime,timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
import json,os,threading,sqlite3
from playwright.sync_api import sync_playwright,expect
with TemporaryDirectory(dir=Path.cwd()) as tmp:
    t=Path(tmp)
    os.environ.update(EVA_DB=str(t/'main.db'),EVA_PROJECT_DB=str(t/'registry.db'),
                      EVA_NO_MODEL='1',EVA_PROJECT_GOALS='1',EVA_ENGINE_ASSETS=str(Path.cwd()))
    import server as s,life,goal_watch,proactive
    s.initialize()
    now=datetime.now(life.BJ)
    assert proactive.quiet(now),'acceptance requires actual quiet hours; no clock override'
    past=(now-timedelta(days=2)).replace(hour=9,minute=0,second=0,microsecond=0)
    folder=t/'project';folder.mkdir();(folder/'data.txt').write_text('synthetic fixture',encoding='utf8')
    project=s.PROJECTS.register('default','SYNTHETIC_PROJECT',str(folder));s.PROJECTS.select('default',project)
    with closing(s.PROJECTS.connect()) as registry:
        gen=registry.execute('SELECT gen FROM projects WHERE id=?',(project,)).fetchone()[0]
    with closing(s.connect()) as db,db:
        db.execute("INSERT INTO memory_access(session) VALUES('default')")
        for gid,label,total in [(1,'SYNTHETIC_SELECTED',5),(2,'SYNTHETIC_NO_HISTORY',1),(3,'SYNTHETIC_PROJECT_BOUND',1)]:
            db.execute('INSERT INTO goals(id,title,total) VALUES(?,?,?)',(gid,label,total))
        db.execute('INSERT INTO goal_projects(goal_id,owner,project,generation) VALUES(?,?,?,?)',(3,'default',project,gen))
        def add(gid,label,at,done=0):
            eid=db.execute("INSERT INTO entries(kind,content,due,done) VALUES('task',?,?,?)",
                            (label,at.isoformat() if at else None,done)).lastrowid
            db.execute('INSERT INTO goal_steps VALUES(?,?)',(gid,eid));return eid
        recent=add(1,'RECENT_OVERDUE',now-timedelta(days=1))
        future=add(1,'UPCOMING',now+timedelta(days=2))
        oldest=add(1,'OLDEST_OVERDUE',now-timedelta(days=4))
        undated=add(1,'UNDATED',None)
        done=add(1,'COMPLETED',now-timedelta(days=3),1)
        other=add(2,'OTHER_PERSONAL',now+timedelta(days=1))
        bound=add(3,'BOUND_PROJECT_TASK',now-timedelta(days=1))
        goal_watch.change(db,dict(action='watch_start',id=1,revision=None),past)
    # Only existing watch collector on temporary database, before acceptance snapshot.
    goal_watch.collect(s.connect,past)
    goal_watch.collect(s.connect,past+timedelta(days=1))
    def snapshot():
        out={}
        for path in (t/'main.db',t/'registry.db'):
            with closing(sqlite3.connect(path)) as db:
                names=[r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'")]
                out[path.name]={n:db.execute('SELECT * FROM "'+n+'" ORDER BY rowid').fetchall() for n in names}
        return out
    before=snapshot()
    http=s.ThreadingHTTPServer(('127.0.0.1',0),s.Handler);s.PORT=http.server_port
    threading.Thread(target=http.serve_forever,daemon=True).start()
    try:
        with sync_playwright() as pw:
            browser=pw.chromium.launch(channel='msedge',headless=True,chromium_sandbox=True)
            page=browser.new_page();page.set_default_timeout(6000)
            page.add_init_script("localStorage.setItem('eva.activeSession','default')")
            errors=[];posts=[]
            page.on('pageerror',lambda e:errors.append(str(e)))
            page.on('request',lambda r:posts.append((r.url.rsplit('/',1)[1],r.post_data_json)) if r.method=='POST' else None)
            page.goto('http://127.0.0.1:'+str(s.PORT)+'/')
            card=page.locator('#goal-1')
            btn=card.get_by_role('button',name='关注与下一步（只读）')
            with page.expect_response(lambda r:r.url.endswith('/api/plan-tools') and r.request.method=='POST') as resp:btn.click()
            response=resp.value;data=response.json()
            assert response.status==200 and data['writes']==0 and data['quiet'] is True and 'token' not in data,data
            a=data['goal_attention'];assert a['id']==1
            assert a['progress']['done']==1 and a['progress']['total']==5 and a['progress']['overdue']==2
            assert a['evidence']['status']=='registered_unchanged' and a['evidence']['checks']==2,a
            assert [row['id'] for row in a['priorities']]==[oldest,recent,undated,future]
            assert 'OTHER_PERSONAL' not in json.dumps(data) and 'BOUND_PROJECT_TASK' not in json.dumps(data)
            panel=card.locator('.goal-attention')
            expect(panel).to_contain_text('最近两次后台回顾')
            expect(panel).to_contain_text('不等于实际未开展工作')
            expect(panel).to_contain_text('当前免打扰')
            expect(panel).to_contain_text('逾期 2 项')
            ordered=panel.inner_text()
            assert ordered.index('OLDEST_OVERDUE')<ordered.index('RECENT_OVERDUE')<ordered.index('UNDATED')<ordered.index('UPCOMING')
            panel.get_by_role('button',name='关闭关注预览，返回原计划').click()
            expect(panel).to_have_count(0)
            expect(card).to_contain_text('COMPLETED')
            card2=page.locator('#goal-2')
            with page.expect_response(lambda r:r.url.endswith('/api/plan-tools') and r.request.method=='POST') as resp2:
                card2.get_by_role('button',name='关注与下一步（只读）').click()
            assert resp2.value.status==200 and resp2.value.json()['goal_attention']['evidence']['status']=='not_established'
            expect(card2.locator('.goal-attention')).to_contain_text('不能判断长期停滞')
            card2.locator('.goal-attention').get_by_role('button',name='关闭关注预览，返回原计划').click()
            # Normal own selected project-bound goal is intentionally unavailable via personal review.
            card3=page.locator('#goal-3')
            with page.expect_response(lambda r:r.url.endswith('/api/plan-tools') and r.request.method=='POST') as resp3:
                card3.get_by_role('button',name='关注与下一步（只读）').click()
            assert resp3.value.status==409 and 'goal_attention' not in resp3.value.json()
            card3.locator('.goal-attention').get_by_role('button',name='关闭关注预览，返回原计划').click()
            assert [(path,p['action']) for path,p in posts]==[('plan-tools','goal_attention')]*3,posts
            assert not errors,errors
            version=browser.version;browser.close()
        assert snapshot()==before
        print(json.dumps(dict(status='pass',edge=version,quiet=data['quiet'],attention=a,ordinary_no_history=200,project_bound_refused=409,requests=posts,table_count=sum(len(v) for v in before.values()),unchanged=True),ensure_ascii=True))
    finally:
        http.shutdown();http.server_close();s.PROJECT_GOALS.close()
