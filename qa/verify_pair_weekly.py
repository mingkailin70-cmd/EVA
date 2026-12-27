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
    due=(datetime.now(life.BJ)+timedelta(days=1)).replace(hour=9,minute=0,second=0,microsecond=0)
    now=datetime.now(life.BJ);monday=now.replace(hour=0,minute=0,second=0,microsecond=0)-timedelta(days=now.weekday())
    assert monday+timedelta(days=6,hours=21)>now
    def bound(owner,key,label,count):
        s.PROJECTS.select(owner,key)
        status,preview=post(dict(action='preview',title=label,start=due.date().isoformat(),clock='09:00',interval=1,count=count),owner)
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
        ga=bound('alice',a,'ALPHA WEEK',4);gb=bound('alice',b,'BETA WEEK',2);gc=bound('bob',c,'SECRET OTHER',1)
        with closing(s.connect()) as db,db:
            def tasks(gid):return [r[0] for r in db.execute('SELECT entry_id FROM goal_steps WHERE goal_id=? ORDER BY entry_id',(gid,))]
            ea,eb=tasks(ga),tasks(gb)
            fixtures=[
                (ea[0],'A_DONE_CURRENT',monday+timedelta(hours=1),1),
                (ea[1],'A_OVERDUE',monday-timedelta(days=1),0),
                (ea[2],'A_NEXT_WEEK',monday+timedelta(days=7,hours=9),0),
                (ea[3],'A_NO_DATE',None,0),
                (eb[0],'B_CURRENT_PENDING',monday+timedelta(days=6,hours=21),0),
                (eb[1],'B_NEXT_WEEK',monday+timedelta(days=8,hours=9),0),
            ]
            for eid,title,when,done in fixtures:
                db.execute('UPDATE entries SET content=?,due=?,done=? WHERE id=?',(title,when.isoformat() if when else None,done,eid))
            db.execute("INSERT INTO entries(kind,content,due) VALUES('task','UNBOUND_SECRET',?)",(due.isoformat(),))
        before=snapshot()
        from unittest.mock import patch
        class CrossWeek(datetime):
            @classmethod
            def now(cls, tz=None):
                return now.astimezone(tz) + (timedelta(days=7) if tz is life.BJ else timedelta())
        code,old=post(dict(action='pair_preview',projects=[a,b],details=True,weekly=True))
        assert code==200
        with patch('project_goal_binding.datetime',CrossWeek):
            assert post(dict(action='pair_confirm',token=old['token']))[0]==409
        assert post(dict(action='pair_preview',projects=[a,c],details=True,weekly=True))[0]==409
        assert post(dict(action='pair_preview',projects=[a,b],details=False,weekly=True))[0]==409
        code,ticket=post(dict(action='pair_preview',projects=[a,b],details=True,weekly=True))
        assert code==200 and 'weekly' in ticket and ticket['weekly'] is True and 'conflicts' not in ticket
        assert post(dict(action='pair_confirm',token=ticket['token']),'bob')[0]==409
        code,result=post(dict(action='pair_confirm',token=ticket['token']))
        assert code==200 and result['writes']==0,(code,result)
        weekly=result['weekly'];pa,pb=weekly['projects']
        assert weekly['thisWeek']==monday.date().isoformat()
        assert weekly['basis']=='scheduled_dates_current_status_only'
        assert pa['counts']==dict(done=1,total=4,thisWeekDue=1,thisWeekDone=1,overdue=1,thisWeekPending=0,nextWeekPending=1,undated=1),pa
        assert pb['counts']==dict(done=0,total=2,thisWeekDue=1,thisWeekDone=0,overdue=0,thisWeekPending=1,nextWeekPending=1,undated=0),pb
        assert [x['id'] for x in pa['priorities']]==[ea[1],ea[3],ea[2]]
        assert [x['id'] for x in pb['priorities']]==eb
        assert pa['goals'][0]['sourceIds']==ea and pb['goals'][0]['sourceIds']==eb
        assert 'SECRET OTHER' not in json.dumps(result) and 'UNBOUND_SECRET' not in json.dumps(result)
        assert post(dict(action='pair_confirm',token=ticket['token']))[0]==409
        assert snapshot()==before
        with sync_playwright() as pw:
            browser=pw.chromium.launch(channel='msedge',headless=True,chromium_sandbox=True)
            page=browser.new_page();errors=[];requests=[]
            page.on('pageerror',lambda e:errors.append(str(e)))
            page.on('request',lambda req:requests.append(req.post_data_json['action']) if req.url.endswith('/api/project-goals') else None)
            page.add_init_script("localStorage.setItem('eva.activeSession','alice')")
            page.goto(url+'/agent');page.set_default_timeout(5000)
            page.select_option('#pair-a',a);page.select_option('#pair-b',b);page.check('#pair-weekly')
            page.click('#pair-preview')
            box=page.locator('#pair-weekly-result')
            expect(box).to_be_empty()
            page.click('#pair-confirm')
            expect(box).to_contain_text('ALPHA WEEK');expect(box).to_contain_text('BETA WEEK')
            expect(box).to_contain_text('A_OVERDUE');expect(box).to_contain_text('A_NO_DATE')
            expect(box).to_contain_text('B_NEXT_WEEK')
            expect(box).to_contain_text('不代表实际完成日期')
            assert all(secret not in box.inner_text() for secret in ('SECRET OTHER','UNBOUND_SECRET'))
            box.get_by_role('button',name='关闭周度复盘').click();expect(box).to_be_empty()
            assert requests==['pair_preview','pair_confirm'],requests
            assert not errors
            version=browser.version;browser.close()
        assert snapshot()==before
        print(json.dumps(dict(status='pass',edge=version,tables=sum(len(x) for x in before.values()),weekly=weekly,requests=requests,unchanged=True),ensure_ascii=True))
    finally:
        http.shutdown();http.server_close();s.PROJECT_GOALS.close()
