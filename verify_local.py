from pathlib import Path
import os,tempfile,json,threading
from datetime import datetime,timezone,timedelta
from contextlib import closing
from playwright.sync_api import sync_playwright
os.environ.update(EVA_NO_MODEL='1',EVA_ENGINE_ASSETS=os.environ.get('EVA_ENGINE_ASSETS',str(Path(__file__).resolve().parent)))
import session_memory
import server as s,workspace_loop as w
Path('state').mkdir(exist_ok=True)
work=tempfile.TemporaryDirectory(dir='state')
s.DB=Path(work.name)/'private.sqlite'
s.initialize()
now=datetime.now(timezone.utc)
passed=[]
def check(key,v):
 assert v,key
 passed.append(key)
 print(key,flush=True)
with closing(s.connect()) as db,db:
 db.execute("insert into memory_access values('a')")
 db.execute("insert into entries(kind,content) values('memory','我的学习目标是学吉他')")
 db.execute("insert into messages(role,content,session) values('user','旧消息','a')")
 session_memory.remember(db,'a','明天试课',now)
 check('note isolation',not session_memory.working(db,'b',now) and session_memory.working(db,'a',now)=='明天试课')
 check('expiry',not session_memory.working(db,'a',now+timedelta(hours=8)))
 session_memory.purge(db,now+timedelta(hours=9))
 check('expired removed',not db.execute('select * from working_notes').fetchone())
 args=dict(action='preview',title='练吉他',start=(now+timedelta(days=2)).date().isoformat(),clock='14:00',count=2,interval=2)
 token=s.goals_local.change(db,args,now)['token']
 s.goals_local.change(db,dict(action='confirm',token=token),now)
with closing(s.connect()) as db,db:
 db.execute("update entries set content='我的学习目标是读英语' where kind='memory'")
 check('history fence',not session_memory.history(db,'a',now))
check('corrected goal','读英语' in w.run(s.connect,'a','学习目标')['text'])
check('permission',w.run(s.connect,'b','学习目标')['state']=='incomplete')
check('planner',w.run(s.connect,'a','请帮我看看',lambda _,frame:'[]' if json.loads(frame)['observations'] else '["today.brief","goals.progress"]')['tools']==['today.brief','goals.progress'])
for answer in ('["shell.run"]','["today.brief","today.brief"]','["memory.goals"]','not json'):
 check('refused '+answer,w.run(s.connect,'b','请帮我看看',lambda *_:answer)['state']=='incomplete')
check('explicit read only',w.run(s.connect,'a','删除目标进度')['state']=='incomplete')
with closing(s.connect()) as db,db:
 db.execute("delete from memory_access")
check('revoke',w.run(s.connect,'a','学习目标')['state']=='incomplete')
with closing(s.connect()) as db,db:
 db.execute("insert into memory_access values('a')")
 db.execute("update entries set review_at=? where kind='memory'",((now+timedelta(hours=1)).isoformat(),))
 db.execute("insert into messages(role,content,session) values('assistant','回忆','a')")
 session_memory.protect(db,'a',session_memory.epoch(db,'a'),session_memory.expires(db,['我的学习目标是读英语']),now)
 check('expiry fence',session_memory.history(db,'a',now) and not session_memory.history(db,'a',now+timedelta(hours=2)))
 rows=s.life.recall(db,'a','我的学习目标是什么')
 check('real BGE encoder',s.life.semantic_local.status=='ready' and '我的学习目标是读英语' in rows)
 stamp=session_memory.epoch(db,'a')
 db.execute("delete from memory_access")
 db.execute("insert into messages(role,content,session) values('assistant','撤权时的在途回复','a')")
 session_memory.protect(db,'a',stamp,None,now)
 check('inflight revoked',not session_memory.history(db,'a',now))
 db.execute("delete from messages where role='assistant'")
http=s.ThreadingHTTPServer(('127.0.0.1',0),s.Handler)
s.PORT=http.server_port
base='http://127.0.0.1:'+str(s.PORT)
threading.Thread(target=http.serve_forever,daemon=True).start()
try:
 with sync_playwright() as p:
  browser=p.chromium.launch(channel='msedge',chromium_sandbox=True,headless=True)
  page=browser.new_page()
  page.on('pageerror',lambda err:print('pageerror',err))
  page.goto(base)
  def send(text):
   page.locator('#query').fill(text)
   with page.expect_response(lambda r:r.url.endswith('/api/chat'),timeout=5000) as pending:
    page.locator('#send').click(timeout=4000)
   data=[json.loads(x) for x in pending.value.text().splitlines()]
   page.locator("#send:enabled").wait_for(state="visible",timeout=4000)
   return data
  a,b=send("助理：结合目标进度和今日简报，今天先做什么？")
  check('Edge three tools',len(b['tools'])==3 and '练吉他' in a['text'] and '0/2' in a['text'])
  check('Edge rendered', '练吉他' in page.locator('#chat').inner_text())
  check('Edge remember','8 小时' in send('临时记住：白色杯子')[0]['text'])
  check('Edge recall','白色杯子' in send('查看临时记忆')[0]['text'])
  send('清空临时记忆')
  check('Edge clear','白色杯子' not in send('查看临时记忆')[0]['text'])
  page.locator('#week-panel summary').click()
  page.locator('#week-preview').click()
  page.locator('#week-status').filter(has_text='允许').wait_for(timeout=5000)
  check('weekly requires permission',page.locator('#week-confirm').is_hidden())
  with page.expect_response('**/api/memory/access'):
   page.check('#access')
  page.fill('#query','结合我的学习目标和日程，给下周安排三次复习。')
  page.click('#send')
  page.wait_for_selector('#week-confirm:visible')
  check('weekly authorized goal','读英语' in page.inner_text('#week-status'))
  page.locator('#week-slots input').nth(1).fill('18:30')
  check('weekly change invalidates',page.locator('#week-confirm').is_hidden())
  page.click('#week-preview')
  page.wait_for_selector('#week-confirm:visible')
  check('weekly revised preview','18:30' in page.inner_text('#week-status'))
  with closing(s.connect()) as db:
   check('no writes from reads',db.execute('select count(*) from entries').fetchone()[0]==3 and db.execute('select count(*) from messages').fetchone()[0]==1)
  page.click('#week-confirm')
  page.locator('#week-status').filter(has_text='已添加').wait_for(timeout=5000)
  page.wait_for_load_state('networkidle')
  page.reload()
  page.locator('#goal-list').filter(has_text='读英语').wait_for(timeout=5000)
  check('weekly persisted',len(page.request.get(base+'/api/goals').json()['goals'])==2)
  with closing(s.connect()) as db,db:
   db.execute("UPDATE entries SET due='2020-01-01T00:00:00+00:00' WHERE kind='task' AND id=(SELECT min(entry_id) FROM goal_steps)")
  page.wait_for_load_state('networkidle')
  page.reload()
  card=page.locator('#goal-list article').filter(has_text='练吉他')
  card.get_by_text('预览重排').click(timeout=5000)
  apply=card.get_by_text('确认调整',exact=False)
  apply.wait_for(timeout=5000)
  with closing(s.connect()) as db:
   check('move preview no write',db.execute("SELECT count(*) FROM entries WHERE due LIKE '2020-%'").fetchone()[0]==1)
  with page.expect_response(lambda r:r.url.endswith('/api/goals') and r.request.method=='POST') as moved:
   apply.click(timeout=5000)
  check('move approved',moved.value.json().get('ok'))
  with closing(s.connect()) as db:
   check('move persisted',not db.execute("SELECT id FROM entries WHERE due LIKE '2020-%'").fetchone())
  version=browser.version
  page.wait_for_load_state('networkidle')
  browser.close()
finally:
 http.shutdown();http.server_close()
with closing(s.connect()) as db:
 check('weekly three tasks',db.execute('select count(*) from entries').fetchone()[0]==6)
work.cleanup()
Path('local-result.json').write_text(json.dumps(dict(checks=passed,edge=version,model=False,tools=b,example=a),ensure_ascii=False,indent=2),encoding='utf8')

