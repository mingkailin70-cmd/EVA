"""已登记序号步骤与实际完成的只读联动，禁止从“次数”或自由文本猜依赖。"""
from contextlib import closing
from datetime import datetime,timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
from urllib.request import Request,urlopen
import json,os,sys,threading
from playwright.sync_api import sync_playwright,expect
BASELINE='--baseline' in sys.argv
with TemporaryDirectory(dir=Path.cwd()) as tmp:
    t=Path(tmp)
    os.environ.update(EVA_DB=str(t/'main.db'),EVA_PROJECT_DB=str(t/'registry.db'),EVA_PROJECT_GOALS='0',EVA_NO_MODEL='1',EVA_ENGINE_ASSETS=str(Path.cwd()))
    import server as s,life
    s.initialize()
    with closing(s.connect()) as db,db:db.execute("INSERT INTO memory_access(session) VALUES('alice')")
    http=s.ThreadingHTTPServer(('127.0.0.1',0),s.Handler);s.PORT=http.server_port
    threading.Thread(target=http.serve_forever,daemon=True).start()
    url='http://127.0.0.1:'+str(s.PORT)
    def call(path,payload=None,raw=False):
        req=Request(url+path,data=None if payload is None else json.dumps(payload).encode(),headers={'Content-Type':'application/json','Origin':url})
        with urlopen(req,timeout=7) as response:
            data=response.read()
            assert response.status==200
            if raw:return [json.loads(x) for x in data.splitlines()]
            return json.loads(data)
    def goal(action,**kw):return call('/api/goals',dict(action=action,session='alice',**kw))
    def progress():
        events=call('/api/chat',dict(text='目标进度',session='alice',reasoning='auto'),raw=True)
        assert events[-1]['model']=='本机目标进度'
        return events[0]['text']
    def brief():return call('/api/proactive/brief')['text']
    def plan():return call('/api/personal?session=alice')['plan']
    now=datetime.now(life.BJ);minute=now.replace(second=0,microsecond=0)
    assert minute.hour<20,now
    early=minute+timedelta(minutes=10);later=minute+timedelta(hours=2)
    tomorrow=minute+timedelta(days=1)
    def create(title,steps=None):
        kwargs=dict(title=title,start=tomorrow.date().isoformat(),clock='09:00',interval=1,count=3)
        if steps is not None:kwargs['steps']=steps
        ticket=goal('preview',**kwargs);return goal('confirm',token=ticket['token'])['id']
    def snapshot():
        with closing(s.connect()) as db:
            return {n:[tuple(r) for r in db.execute('SELECT * FROM '+n+' ORDER BY rowid')] for n in ('entries','goals','goal_steps','schedule_version','task_finished','goal_watches','reminder_inbox','life_inbox','desktop_sent')}
    try:
        main=create('SYNTHETIC_RELEASE',['第 1/3 步：准备稿件','第 2/3 步：业务复核','第 3/3 步：整理材料'])
        repeated=create('SYNTHETIC_PRACTICE')
        malformed=create('SYNTHETIC_DUPLICATE',['第 1/3 步：甲','第 1/3 步：乙','第 3/3 步：丙'])
        free=create('SYNTHETIC_FREE',['先准备','分析结果','最后整理'])
        with closing(s.connect()) as db,db:
            def entries(gid):return [r[0] for r in db.execute('SELECT entry_id FROM goal_steps WHERE goal_id=? ORDER BY entry_id',(gid,))]
            ids=entries(main)
            # 合成已经改期的登记记录：第二步先到期，第一仍未完成。
            for eid,at in zip(ids,(later,early,tomorrow)):
                db.execute('UPDATE entries SET due=? WHERE id=?',(at.astimezone(life.UTC).isoformat(),eid))
            for gid,delta in ((repeated,20),(malformed,30),(free,40)):
                for i,eid in enumerate(entries(gid)):
                    at=minute+timedelta(minutes=delta+i*3)
                    db.execute('UPDATE entries SET due=? WHERE id=?',(at.astimezone(life.UTC).isoformat(),eid))
        initial=snapshot()
        p0,b0,d0=progress(),brief(),plan()
        focus=lambda data:next(x for x in data['focus'] if x['kind']=='next')
        assert '业务复核' in p0 and '业务复核' in b0 and focus(d0)['refs']==[{'kind':'task','id':ids[1]}]
        before_reason=focus(d0)['reason']
        assert snapshot()==initial
        if BASELINE:
            assert not any('前序' in x for x in (p0,b0,before_reason))
            print(json.dumps(dict(status='baseline_gap',progress=p0,brief=b0,focus=focus(d0),read_only=True),ensure_ascii=True))
        else:
            import goal_watch
            with closing(s.connect()) as db:
                notes=goal_watch.ordered_step_notes(db)
                assert set(notes)==set(ids[1:]),notes
                assert all('前序第1步未完成' in x for x in notes.values())
            next_line=lambda txt:next(x for x in txt.splitlines() if x.startswith('接下来：'))
            assert '前序第1步未完成' in next_line(p0)
            assert '执行顺序待协调' in b0 and '前序第1步未完成' in b0
            assert '前序第1步未完成' in before_reason and '不代表依赖' in before_reason
            with sync_playwright() as pw:
                browser=pw.chromium.launch(channel='msedge',headless=True,chromium_sandbox=True)
                page=browser.new_page();page.set_default_timeout(6000)
                page.add_init_script("localStorage.setItem('eva.activeSession','alice')")
                errors=[];page.on('pageerror',lambda e:errors.append(str(e)))
                page.goto(url)
                card=page.locator('#today-focus li').filter(has_text='业务复核')
                expect(card).to_have_count(1)
                expect(card).to_contain_text('前序第1步未完成')
                expect(card).to_contain_text('不代表依赖')
                assert snapshot()==initial
                assert call('/api/entries/update',dict(action='complete',id=ids[0]))['ok']
                completed=snapshot()
                p1,b1,d1=progress(),brief(),plan()
                assert '业务复核' in next_line(p1) and '前序' not in next_line(p1)
                assert '前序第1步未完成' not in b1 and '前序第2步未完成' in b1
                after_reason=focus(d1)['reason']
                assert focus(d1)['refs']==[{'kind':'task','id':ids[1]}] and '前序' not in after_reason
                with closing(s.connect()) as db:
                    assert set(goal_watch.ordered_step_notes(db))=={ids[2]}
                    assert '前序第2步未完成' in goal_watch.ordered_step_notes(db)[ids[2]]
                page.reload()
                card=page.locator('#today-focus li').filter(has_text='业务复核')
                expect(card).to_have_count(1);expect(card).not_to_contain_text('前序')
                assert snapshot()==completed and not errors
                assert all(not completed[k] for k in ('reminder_inbox','life_inbox','desktop_sent','goal_watches'))
                version=browser.version;browser.close()
            print(json.dumps(dict(status='pass',edge=version,ids=ids,before=dict(progress=p0,brief=b0,focus=d0['focus']),after=dict(progress=p1,brief=b1,focus=d1['focus']),sequences='only exact complete unique step numbering; no count/free/duplicate inference',explicit_completion_only=True,read_only=True,notifications=0,model=0,js_errors=errors),ensure_ascii=True))
    finally:
        http.shutdown();http.server_close()
