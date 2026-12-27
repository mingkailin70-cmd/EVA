from contextlib import closing
from datetime import datetime,timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
from urllib.request import Request,urlopen
from urllib.error import HTTPError
import json,os,threading,sqlite3
from playwright.sync_api import sync_playwright,expect
with TemporaryDirectory(dir=Path.cwd()) as tmp:
    t=Path(tmp)
    os.environ.update(EVA_DB=str(t/'main.db'),EVA_PROJECT_DB=str(t/'registry.db'),EVA_PROJECT_GOALS='1',EVA_NO_MODEL='1',EVA_ENGINE_ASSETS=str(Path.cwd()))
    import server as s,life
    s.initialize()
    with closing(s.connect()) as db,db:
        db.executemany('INSERT INTO memory_access(session) VALUES(?)',[('alice',),('bob',)])
    ids=[]
    for name,owner in [('A','alice'),('B','alice'),('C','bob')]:
        folder=t/name;folder.mkdir();(folder/'data.txt').write_text('synthetic fixture',encoding='utf8')
        ids.append(s.PROJECTS.register(owner,'SYNTHETIC_PROJECT_'+name,str(folder)))
    a,b,c=ids
    http=s.ThreadingHTTPServer(('127.0.0.1',0),s.Handler);s.PORT=http.server_port
    threading.Thread(target=http.serve_forever,daemon=True).start()
    url='http://127.0.0.1:'+str(s.PORT)
    def post(payload,owner='alice'):
        req=Request(url+'/api/project-goals',data=json.dumps(dict(payload,session=owner)).encode(),headers={'Content-Type':'application/json','Origin':url})
        try:
            with urlopen(req,timeout=6) as response:return response.status,json.load(response)
        except HTTPError as e:return e.code,json.load(e)
    now=datetime.now(life.BJ);start=now.replace(hour=0,minute=0,second=0,microsecond=0)
    assert start+timedelta(minutes=5)<now<start+timedelta(hours=20)
    tomorrow=start+timedelta(days=1,hours=9)
    today_future=start+timedelta(hours=21)
    def bound(owner,key,label,count):
        s.PROJECTS.select(owner,key)
        status,preview=post(dict(action='preview',title=label,start=tomorrow.date().isoformat(),clock='09:00',interval=1,count=count),owner)
        assert status==200,(status,preview)
        status,result=post(dict(action='confirm',token=preview['token']),owner)
        assert status==200 and result['ok'],(status,result)
        return result['id']
    def snapshot():
        out={}
        for dbpath in (t/'main.db',t/'registry.db'):
            with closing(sqlite3.connect(dbpath)) as db:
                tables=[r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'")]
                out[dbpath.name]={k:db.execute('SELECT * FROM "'+k+'" ORDER BY rowid').fetchall() for k in tables}
        return out
    try:
        ga=bound('alice',a,'ALPHA TODAY',6);gb=bound('alice',b,'BETA TODAY',4);gc=bound('bob',c,'UNAPPROVED_THIRD',1)
        with closing(s.connect()) as db,db:
            def tasks(gid):return [r[0] for r in db.execute('SELECT entry_id FROM goal_steps WHERE goal_id=? ORDER BY entry_id',(gid,))]
            ea,eb=tasks(ga),tasks(gb)
            # Midnight boundary: first due instant stored with explicit UTC offset, local day must be used.
            fixtures=[
                (ea[0],'A_DONE_TODAY',start+timedelta(hours=1),1),
                (ea[1],'A_OVERDUE_TODAY',start+timedelta(minutes=5),0),
                (ea[2],'A_TODAY_CONFLICT',today_future,0),
                (ea[3],'A_PRIOR_OVERDUE',start-timedelta(minutes=5),0),
                (ea[4],'A_UNDATED',None,0),
                (ea[5],'A_TOMORROW_SECRET',tomorrow,0),
                (eb[0],'B_TODAY_CONFLICT',today_future,0),
                (eb[1],'B_DONE_TODAY',today_future,1),
                (eb[2],'B_UNDATED',None,0),
                (eb[3],'B_TOMORROW_SECRET',tomorrow,0),
            ]
            for eid,title,when,done in fixtures:
                if when is not None:when=when.astimezone(life.UTC)
                db.execute('UPDATE entries SET content=?,due=?,done=? WHERE id=?',(title,when.isoformat() if when else None,done,eid))
            db.execute("INSERT INTO entries(kind,content,due) VALUES('task','UNBOUND_SECRET',?)",(today_future.isoformat(),))
        before=snapshot()
        assert post(dict(action='pair_preview',projects=[a,c],details=True,today=True))[0]==409
        assert post(dict(action='pair_preview',projects=[a,b],details=False,today=True))[0]==409
        code,ticket=post(dict(action='pair_preview',projects=[a,b],details=True,today=True))
        assert code==200 and ticket['today'] is True and 'conflicts' not in ticket
        assert post(dict(action='pair_confirm',token=ticket['token']),'bob')[0]==409
        code,result=post(dict(action='pair_confirm',token=ticket['token']))
        assert code==200 and result['writes']==0,(code,result)
        today=result['today'];pa,pb=today['projects']
        assert today['date']==start.date().isoformat() and today['timezone']=='Asia/Shanghai'
        assert pa['counts']==dict(today=3,done=1,pending=2,overdueToday=1,carryOver=1,undated=1),pa
        assert pb['counts']==dict(today=2,done=1,pending=1,overdueToday=0,carryOver=0,undated=1),pb
        assert {x['id'] for x in pa['items']}==set(ea[:5]) and {x['id'] for x in pb['items']}==set(eb[:3])
        assert today['conflictTimeCount']==1 and len(result['conflicts'])==1
        row=result['conflicts'][0]
        assert [[task['id'] for task in side] for side in row['tasks']]==[[ea[2]],[eb[0]]],row
        assert all(secret not in json.dumps(result) for secret in ('UNAPPROVED_THIRD','UNBOUND_SECRET','A_TOMORROW_SECRET','B_TOMORROW_SECRET'))
        assert post(dict(action='pair_confirm',token=ticket['token']))[0]==409
        assert snapshot()==before
        with sync_playwright() as pw:
            browser=pw.chromium.launch(channel='msedge',headless=True,chromium_sandbox=True)
            page=browser.new_page();errors=[];requests=[]
            page.on('pageerror',lambda e:errors.append(str(e)))
            page.on('request',lambda req:requests.append(req.post_data_json['action']) if req.url.endswith('/api/project-goals') else None)
            page.add_init_script("localStorage.setItem('eva.activeSession','alice')")
            page.goto(url+'/agent');page.set_default_timeout(5000)
            page.select_option('#pair-a',a);page.select_option('#pair-b',b);page.check('#pair-today')
            page.click('#pair-preview')
            box=page.locator('#pair-today-result');expect(box).to_be_empty()
            page.click('#pair-confirm')
            expect(box).to_contain_text('今日双项目日程简报')
            expect(box).to_contain_text(start.date().isoformat())
            expect(box).to_contain_text('A_DONE_TODAY')
            expect(box).to_contain_text('A_OVERDUE_TODAY')
            expect(box).to_contain_text('A_PRIOR_OVERDUE')
            expect(box).to_contain_text('A_UNDATED')
            expect(box).to_contain_text('B_DONE_TODAY')
            expect(box).to_contain_text('登记同分钟冲突 1 处')
            expect(box).to_contain_text('不代表实际活动重叠')
            expect(box).to_contain_text('不代表实际执行时间')
            assert all(secret not in box.inner_text()+page.locator('#pair-state').inner_text() for secret in ('UNAPPROVED_THIRD','UNBOUND_SECRET','A_TOMORROW_SECRET','B_TOMORROW_SECRET'))
            assert 'token' not in today
            box.get_by_role('button',name='关闭今日简报').click();expect(box).to_be_empty()
            assert requests==['pair_preview','pair_confirm'],requests
            assert not errors
            version=browser.version;browser.close()
        assert snapshot()==before
        print(json.dumps(dict(status='pass',edge=version,tables=sum(len(x) for x in before.values()),today=today,requests=requests,unchanged=True),ensure_ascii=True))
    finally:
        http.shutdown();http.server_close();s.PROJECT_GOALS.close()
