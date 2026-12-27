from contextlib import closing
from datetime import datetime,timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
from urllib.request import Request,urlopen
from urllib.error import HTTPError
import json,os,threading,hashlib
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
    def bound(owner,key,label):
        s.PROJECTS.select(owner,key)
        status,preview=post(dict(action='preview',title=label,start=due.date().isoformat(),clock='09:00',interval=1,count=1),owner)
        assert status==200,(status,preview)
        status,result=post(dict(action='confirm',token=preview['token']),owner)
        assert status==200 and result['ok'],(status,result)
        return result['id']
    def snapshot():
        out={}
        for dbpath in (t/'main.db',t/'registry.db'):
            import sqlite3
            with closing(sqlite3.connect(dbpath)) as db:
                tables=[r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'")]
                out[dbpath.name]={k:db.execute('SELECT * FROM "'+k+'" ORDER BY rowid').fetchall() for k in tables}
        return out
    try:
        ga=bound('alice',a,'ALPHA DAILY');gb=bound('alice',b,'BETA DAILY');gc=bound('bob',c,'SECRET OTHER')
        with closing(s.connect()) as db:
            ea,eb=(db.execute('SELECT entry_id FROM goal_steps WHERE goal_id=?',(g,)).fetchone()[0] for g in (ga,gb))
        before=snapshot()
        assert post(dict(action='pair_preview',projects=[a,c],details=True,compare=True))[0]==409
        assert post(dict(action='pair_preview',projects=[a,b],details=False,compare=True))[0]==409
        status,ticket=post(dict(action='pair_preview',projects=[a,b],details=True,compare=True))
        assert status==200 and 'alternatives' not in ticket
        assert post(dict(action='pair_confirm',token=ticket['token']),owner='bob')[0]==409
        status,result=post(dict(action='pair_confirm',token=ticket['token']))
        assert status==200,(status,result)
        assert result['writes']==0 and 'SECRET OTHER' not in json.dumps(result)
        assert len(result['conflicts'])==1
        options=result['alternatives']['options']
        assert len(options)==2 and all(x['status']=='proposal_only' for x in options),options
        for i,(gid,eid) in enumerate([(ga,ea),(gb,eb)]):
            option=options[i]
            assert option['goalId']==gid and option['id']==eid and len(option['items'])==1
            item=option['items'][0]
            assert item['id']==eid and datetime.fromisoformat(item['before'])==due
            assert abs(datetime.fromisoformat(item['due'])-due)>=timedelta(minutes=30)
        assert post(dict(action='pair_confirm',token=ticket['token']))[0]==409
        assert snapshot()==before
        with sync_playwright() as pw:
            browser=pw.chromium.launch(channel='msedge',headless=True,chromium_sandbox=True)
            page=browser.new_page();errors=[];requests=[]
            page.on('pageerror',lambda e:errors.append(str(e)))
            page.on('request',lambda req:requests.append(req.post_data_json) if req.url.endswith('/api/project-goals') else None)
            page.add_init_script("localStorage.setItem('eva.activeSession','alice')")
            page.goto(url+'/agent');page.set_default_timeout(5000)
            page.select_option('#pair-a',a);page.select_option('#pair-b',b)
            page.check('#pair-compare');page.click('#pair-preview')
            expect(page.locator('#pair-confirm')).to_contain_text('个人日程占用')
            assert not page.locator('#pair-options').inner_text()
            page.click('#pair-confirm')
            box=page.locator('#pair-options')
            expect(box).to_contain_text('ALPHA DAILY')
            expect(box).to_contain_text('BETA DAILY')
            expect(box).to_contain_text('30')
            expect(box).to_contain_text('07:00')
            assert 'SECRET OTHER' not in box.inner_text()
            assert len(box.get_by_role('button').all())==3
            box.get_by_role('button',name='选择 SYNTHETIC_PROJECT_B 方案（不写入）').click()
            expect(box).to_contain_text('尚未改期')
            box.get_by_role('button',name='取消本次比较').click()
            expect(box).to_be_empty()
            assert [p['action'] for p in requests]==['pair_preview','pair_confirm'],requests
            assert not errors
            version=browser.version;browser.close()
        assert snapshot()==before
        print(json.dumps(dict(status='pass',edge=version,tables=sum(len(x) for x in before.values()),options=options,requests=requests,no_external_notifications=True,no_model=True,unchanged=True),ensure_ascii=True))
    finally:
        http.shutdown();http.server_close();s.PROJECT_GOALS.close()
