from contextlib import closing
from datetime import datetime,timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
from urllib.request import Request,urlopen
from urllib.error import HTTPError
import json,os,threading,subprocess,sys
from playwright.sync_api import sync_playwright,expect
with TemporaryDirectory(dir=Path.cwd()) as tmp:
    t=Path(tmp)
    os.environ.update(EVA_DB=str(t/'main.db'),EVA_PROJECT_DB=str(t/'registry.db'),EVA_PROJECT_GOALS='1',EVA_NO_MODEL='1',EVA_ENGINE_ASSETS=str(Path.cwd()))
    import server as s,life,proactive
    # 固定隔离业务时钟，避免夜间验收落入静默时段，不改系统时间。
    class Daytime(datetime):
        @classmethod
        def now(cls,tz=None):
            value=datetime.now(life.BJ).replace(hour=14,minute=0,second=0,microsecond=0)
            return value.astimezone(tz) if tz else value.replace(tzinfo=None)
    s.datetime=proactive.datetime=life.datetime=Daytime
    s.initialize()
    with closing(s.connect()) as db,db:
        db.execute("INSERT INTO memory_access(session) VALUES('alice')")
        proactive.configure(db,True)
    ids=[]
    for name in ('A','B'):
        folder=t/name;folder.mkdir();(folder/'data.txt').write_text('synthetic fixture',encoding='utf8')
        ids.append(s.PROJECTS.register('alice','SYNTHETIC_PROJECT_'+name,str(folder)))
    a,b=ids
    http=s.ThreadingHTTPServer(('127.0.0.1',0),s.Handler);s.PORT=http.server_port
    threading.Thread(target=http.serve_forever,daemon=True).start()
    url='http://127.0.0.1:'+str(s.PORT)
    def call(path,payload=None):
        req=Request(url+path,data=None if payload is None else json.dumps(payload).encode(),headers={'Content-Type':'application/json','Origin':url})
        try:
            with urlopen(req,timeout=6) as response:return response.status,json.load(response)
        except HTTPError as e:return e.code,json.load(e)
    def ok(path,payload=None):
        code,data=call(path,payload);assert code==200,(code,data);return data
    def pair(action,**kw):return ok('/api/project-goals',dict(action=action,session='alice',**kw))
    now=Daytime.now(life.BJ);due=now.replace(second=0,microsecond=0)+timedelta(minutes=20)
    assert 7<=now.hour<21 and due.date()==now.date()
    tomorrow=(now+timedelta(days=1)).date().isoformat()
    def bound(key,label):
        s.PROJECTS.select('alice',key)
        ticket=pair('preview',title=label,start=tomorrow,clock='09:00',interval=1,count=1)
        return pair('confirm',token=ticket['token'])['id']
    def state():
        with closing(s.connect()) as db:
            return {n:[tuple(r) for r in db.execute('SELECT * FROM '+n+' ORDER BY rowid')] for n in ('entries','goals','goal_steps','goal_projects','schedule_version','task_finished','proactive_cards','proactive_conflict_seen','life_inbox','reminder_inbox','desktop_sent')}
    def conflict():return next((c for c in ok('/api/proactive')['cards'] if c['kind']=='conflict'),None)
    def assert_zero_notifications(snapshot):
        assert all(not snapshot[k] for k in ('life_inbox','reminder_inbox','desktop_sent'))
    try:
        ga=bound(a,'A_REOPEN');gb=bound(b,'B_REOPEN')
        with closing(s.connect()) as db,db:
            ea,eb=(db.execute('SELECT entry_id FROM goal_steps WHERE goal_id=?',(g,)).fetchone()[0] for g in (ga,gb))
            db.execute('UPDATE entries SET due=? WHERE id IN (?,?)',(due.astimezone(life.UTC).isoformat(),ea,eb))
        proactive.collect(s.connect);first=conflict();assert first and [x['id'] for x in first['sources']]==[ea,eb]
        slot=due.astimezone(life.UTC).strftime('%Y-%m-%d %H:%M')
        initial=state()
        with sync_playwright() as p:
            browser=p.chromium.launch(channel='msedge',headless=True,chromium_sandbox=True)
            ctx=browser.new_context();ctx.add_init_script("localStorage.setItem('eva.activeSession','alice')")
            page=ctx.new_page();work=ctx.new_page();errors=[];posts=[]
            for pg in (page,work):
                pg.on('pageerror',lambda e:errors.append(str(e)))
                pg.on('request',lambda req:posts.append((req.url.split('/')[-1],req.post_data_json)) if req.method=='POST' and req.url.startswith(url) else None)
            page.goto(url+'/agent');page.set_default_timeout(6000)
            page.select_option('#pair-a',a);page.select_option('#pair-b',b);page.check('#pair-today')
            work.goto(url);work.set_default_timeout(6000)
            def read_pair(count):
                before=state()
                page.click('#pair-preview')
                box=page.locator('#pair-today-result');expect(box).to_be_empty()
                with page.expect_response(lambda r:r.url.endswith('/api/project-goals') and r.request.post_data_json.get('action')=='pair_confirm') as e:page.click('#pair-confirm')
                assert e.value.status==200
                result=e.value.json()
                expect(box).to_contain_text(f'登记同分钟冲突 {count} 处')
                assert result['today']['conflictTimeCount']==count and result['writes']==0
                assert state()==before
                box.get_by_role('button',name='关闭今日简报').click();expect(box).to_be_empty()
                return result['today']
            initial_today=read_pair(1)
            row=work.locator('#proactive-cards li').filter(has_text='同分钟提醒冲突')
            expect(row).to_have_count(1)
            with work.expect_response(lambda r:r.url.endswith('/api/proactive') and r.request.method=='POST') as e:row.get_by_role('button',name='已读').click()
            assert e.value.status==200
            expect(row).to_have_count(0)
            after_ack=state();assert after_ack['proactive_conflict_seen']==[(slot,first['signature'],0)]
            assert conflict() is None
            task=work.locator(f'#task-{eb}')
            with work.expect_response(lambda r:r.url.endswith('/api/entries/update')) as e:task.get_by_role('button',name='完成',exact=True).click()
            assert e.value.status==200
            expect(task.get_by_role('button',name='恢复',exact=True)).to_be_visible()
            proactive.collect(s.connect)
            assert conflict() is None
            completed_today=read_pair(0)
            after_complete=state()
            assert after_complete['proactive_conflict_seen']==[(slot,first['signature'],0)]
            with work.expect_response(lambda r:r.url.endswith('/api/entries/update')) as e:task.get_by_role('button',name='恢复',exact=True).click()
            assert e.value.status==200
            expect(task.get_by_role('button',name='完成',exact=True)).to_be_visible()
            # 同一 slot、同一记录，显式恢复是新业务变化；检查现有回执是否阻断。
            proactive.collect(s.connect)
            reopened_today=read_pair(1)
            assert [[r['id'] for r in side] for side in reopened_today['conflicts'][0]['tasks']]==[[ea],[eb]]
            after_reopen=state();assert after_reopen['entries']==initial['entries'] and not after_reopen['task_finished']
            fresh=conflict()
            with closing(s.connect()) as db:
                members=[tuple(r) for r in db.execute('SELECT id,created FROM entries WHERE id IN (?,?) AND done=0 ORDER BY id',(ea,eb))]
            restored_signature=proactive._digest(['conflict-v2',slot,members])
            assert restored_signature==first['signature']
            assert fresh and fresh['signature']!=first['signature']
            new=fresh['signature']
            assert after_reopen['proactive_conflict_seen']==[(slot,first['signature'],1)]
            assert [x['id'] for x in fresh['sources']]==[ea,eb]
            assert call('/api/proactive',dict(kind='conflict',signature=first['signature']))[0]==409
            # 重复恢复已经未完成的任务不增加代次，也不产生第三个签名。
            assert ok('/api/entries/update',dict(action='reopen',id=eb))['ok']
            proactive.collect(s.connect)
            assert conflict()['signature']==new
            assert state()['proactive_conflict_seen']==[(slot,first['signature'],1)]
            work.reload()
            row=work.locator('#proactive-cards li').filter(has_text='同分钟提醒冲突')
            expect(row).to_have_count(1)
            with work.expect_response(lambda r:r.url.endswith('/api/proactive') and r.request.method=='POST') as e:row.get_by_role('button',name='已读').click()
            assert e.value.status==200
            expect(row).to_have_count(0)
            ack=state()
            assert ack['proactive_conflict_seen']==[(slot,new,1)] and conflict() is None
            # 真正新 Python 进程重新打开同一临时 SQLite，而非进程内缓存。
            script="""import json,sqlite3,sys,proactive
def connect():
    db=sqlite3.connect(sys.argv[1]);db.row_factory=sqlite3.Row;return db
from datetime import datetime
proactive.clock=lambda:datetime.fromisoformat(sys.argv[2])
proactive.collect(connect)
with connect() as db:print(json.dumps(proactive.view(db)))
"""
            result=subprocess.run([sys.executable,'-B','-c',script,str(t/'main.db'),now.isoformat()],check=True,capture_output=True,text=True,timeout=20)
            assert json.loads(result.stdout)['cards']==[]
            restarted=state()
            assert all(restarted[k]==ack[k] for k in ack if k!="proactive_cards")
            assert not restarted["proactive_cards"]
            assert_zero_notifications(ack);assert not errors
            updates=[p for n,p in posts if n=='update']
            assert updates==[{'id':eb,'action':'complete'},{'id':eb,'action':'reopen'}],updates
            print(json.dumps(dict(status='pass',edge=browser.version,ids=[ea,eb],slot=slot,old_signature=first['signature'],restored_membership_signature=restored_signature,returned_new_signature=new,initial=initial_today,completed=completed_today,reopened=reopened_today,receipt_after_reopen=after_reopen['proactive_conflict_seen'],ack_after_reopen=ack['proactive_conflict_seen'],old_signature_409=True,duplicate_reopen_unchanged=True,restart_no_cards=True,explicit_ui_updates=updates,read_only_pair_snapshots=True,notifications=0,js_errors=errors),ensure_ascii=True))
            browser.close()
    finally:
        http.shutdown();http.server_close();s.PROJECT_GOALS.close()
