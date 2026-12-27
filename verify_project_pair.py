from contextlib import closing
from datetime import datetime,timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
from urllib.request import Request,urlopen
from urllib.error import HTTPError
import json,os,threading

with TemporaryDirectory(dir=Path.cwd()) as tmp:
    t=Path(tmp)
    os.environ.update(EVA_DB=str(t/'main.db'),EVA_PROJECT_DB=str(t/'registry.db'),
                      EVA_PROJECT_GOALS='1',EVA_NO_MODEL='1',EVA_ENGINE_ASSETS=str(Path.cwd()))
    import server as s,life
    from project_files import Refused
    s.initialize();assert s.PROJECT_GOALS is not None
    with closing(s.connect()) as db,db:
        db.executemany('INSERT INTO memory_access(session) VALUES(?)',[('alice',),('bob',)])
    ids=[]
    for name,owner in [('A','alice'),('B','alice'),('C','bob')]:
        folder=t/name;folder.mkdir();(folder/'data.txt').write_text('synthetic '+name,encoding='utf8')
        ids.append(s.PROJECTS.register(owner,'SYNTHETIC_PROJECT_'+name,str(folder)))
    a,b,c=ids
    assert len(set(ids))==3
    def no_document(*args):raise AssertionError('document content access must not occur')
    s.PROJECTS.open_selected=no_document
    http=s.ThreadingHTTPServer(('127.0.0.1',0),s.Handler);s.PORT=http.server_port
    threading.Thread(target=http.serve_forever,daemon=True).start()
    url='http://127.0.0.1:'+str(s.PORT)
    def post(path,payload):
        req=Request(url+path,data=json.dumps(payload).encode(),headers={'Content-Type':'application/json','Origin':url})
        try:
            with urlopen(req,timeout=6) as response:return response.status,json.load(response)
        except HTTPError as e:return e.code,json.load(e)
    due=datetime.now(life.BJ).replace(second=0,microsecond=0)+timedelta(days=1)
    def bound(owner,key,label):
        s.PROJECTS.select(owner,key)
        status,preview=post('/api/project-goals',dict(session=owner,action='preview',title=label,
            start=due.date().isoformat(),clock=due.strftime('%H:%M'),interval=1,count=1))
        assert status==200 and preview['project']==key,(status,preview)
        status,result=post('/api/project-goals',dict(session=owner,action='confirm',token=preview['token']))
        assert status==200 and result['ok'],(status,result)
        return result['id']
    try:
        ga=bound('alice',a,'SYNTHETIC_GOAL_A')
        gb=bound('alice',b,'SYNTHETIC_GOAL_B')
        gc=bound('bob',c,'SYNTHETIC_GOAL_C')
        def pair(action,owner='alice',**args):
            return post('/api/project-goals',dict(action='pair_'+action,session=owner,**args))
        def preview():
            code,r=pair('preview',projects=[a,b])
            assert code==200,(code,r)
            return r['token']
        for keys in ([a,a],[a,c],[a,b,c]):
            assert pair('preview',projects=keys)[0]==409
        token=preview()
        assert pair('confirm','bob',token=token)[0]==409
        code,result=pair('confirm',token=token)
        assert code==200 and len(result['conflicts'])==1,(code,result)
        assert pair('confirm',token=token)[0]==409
        token=preview()
        s.PROJECTS.select('alice',a);s.PROJECTS.select('alice',b)
        assert pair('confirm',token=token)[0]==409
        from playwright.sync_api import sync_playwright,expect
        from unittest.mock import patch
        with closing(s.connect()) as db,db:
            def entry(gid):
                return db.execute("SELECT entry_id FROM goal_steps WHERE goal_id=?",(gid,)).fetchone()[0]
            ea,eb=entry(ga),entry(gb)
            assert result['conflicts'][0]['counts']==[1,1]
            db.execute('UPDATE entries SET due=? WHERE id=?',(due.isoformat(),eb))
        with sync_playwright() as pw:
            browser=pw.chromium.launch(channel='msedge',chromium_sandbox=True)
            page=browser.new_page()
            errors=[]
            page.on('pageerror',lambda e:errors.append(str(e)))
            page.add_init_script("localStorage.setItem('eva.activeSession','alice')")
            page.goto(url+'/agent')
            page.set_default_timeout(4000)
            page.select_option('#pair-a',a);page.select_option('#pair-b',b)
            page.click('#pair-preview');page.click('#pair-confirm')
            out=page.locator('#pair-state')
            expect(out).to_contain_text('1、1 项任务')
            assert 'SYNTHETIC_PROJECT_C' not in page.locator('#pair-box').text_content()
            page.select_option('#pair-b','')
            expect(out).to_be_empty()
            assert not errors
            browser.close()
        original=s.Handler.send_goal_frame
        def change_before_byte(handler,frame,commit):
            with closing(s.connect()) as db,db:
                db.execute('UPDATE entries SET done=1 WHERE id=?',(eb,))
            return original(handler,frame,commit)
        token=preview()
        with patch.object(s.Handler,'send_goal_frame',change_before_byte):
            assert pair('confirm',token=token)[0]==409
        assert pair('confirm',token=preview())[1]['conflicts']==[]
        token=preview()
        with closing(s.connect()) as db,db:
            db.execute("DELETE FROM memory_access WHERE session='alice'")
        assert pair('confirm',token=token)[0]==409
        print('Edge pair preview, mixed offsets, scoped conflict, stale delivery, revoked ACL, replay and completion passed')
    finally:
        http.shutdown();http.server_close();s.PROJECT_GOALS.close()
