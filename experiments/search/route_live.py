"""Standalone public fixture only, using the currently configured system HTTPS proxy."""
from pathlib import Path
import urllib.request,urllib.parse,http.client,ssl,json,time,sys,uuid

from agent_loop import AgentLoop
from browser_provider import Hit,SearchObservation
from research_provider import ResearchProvider
from html import unescape
def blocked(*_):raise AssertionError
class Public:
 def __init__(self):self.trace=[];self.body=None
 def get(self,host,path,deadline):
  from network_path import open_request
  t=time.monotonic()
  c,mode=open_request(host,approved=True,deadline=deadline)
  try:
   c.request('GET',path,headers={'User-Agent':'EVA-desktop/1.4','Accept':'application/json','Accept-Encoding':'identity'})
   with c.getresponse() as r:
    row={'mode':mode,'endpoint':host,'code':r.status,'ms':round((time.monotonic()-t)*1000)}
    self.trace.append(row)
    if r.status!=200 or r.headers.get_content_type()!='application/json':raise OSError()
    data=r.read(300001)
    if len(data)>300000 or time.monotonic()>=deadline:raise OSError()
    row['complete_ms']=round((time.monotonic()-t)*1000)
    return json.loads(data)
  finally:c.close()
 def observe(self,q,*,request_id,deadline):
  self.rid=request_id;self.ids={}
  if q=='PolyStrata':
   data=self.get('api.github.com','/search/repositories?q=PolyStrata&per_page=5',deadline)
   for r in data['items']:
    if r['full_name'].lower()=='simplexai-labs/polystrata':self.ids[r['html_url']]=(r['full_name'],r['id'])
  elif q=='chain rust':
   data=self.get('api.stackexchange.com','/2.3/search/advanced?site=bicycles&pagesize=5&order=desc&sort=relevance&q=chain%20rust',deadline)
   if data.get('backoff'):raise OSError()
   for r in data['items']:
    if type(r['question_id']) is int and r['link'].startswith('https://bicycles.stackexchange.com/questions/'):
     self.ids[r['link']]=(unescape(r['title']),r['question_id'])
  else:raise ValueError()
  return SearchObservation(q,request_id,time.monotonic(),tuple(Hit(v[0],u) for u,v in self.ids.items()))
 def read(self,url,*,query,request_id,deadline):
  if self.rid!=request_id or url not in self.ids or self.body is not None:return
  self.body={}
  title,pid=self.ids[url]
  if query=='PolyStrata':
   data=self.get('api.github.com',f'/repositories/{int(pid)}/releases/latest',deadline)
   if data['html_url'].lower().startswith(url.lower()+'/releases/tag/'):
    self.body=dict(source=url,article=data['html_url'],chars=len(data['body']),version=data['tag_name'])
  else:
   rows=self.get('api.stackexchange.com',f'/2.3/questions/{int(pid)}/answers?site=bicycles&filter=withbody&pagesize=2&sort=votes',deadline)['items']
   if rows and rows[0]['question_id']==pid:
    self.body=dict(source=url,chars=len(rows[0]['body']),answer=rows[0]['answer_id'])
  return None # Proxy does not expose origin IP. No verified citation.
if __name__!="__main__" or sys.argv[1:]!=["--allow-public-fixtures"]:
 raise SystemExit("To send the two fixed public queries, use --allow-public-fixtures")
out=[]
for q in ['PolyStrata','chain rust']:
 src=Public()
 data=AgentLoop(blocked,blocked).run_web_research('isolated',uuid.uuid4().hex,q,q,provider=ResearchProvider(src.observe,verified_body=src.read))[0]
 r=data['observations'][0]['data']
 out.append(dict(q=q,steps=src.trace,hits=len(r['results']),status=r['status'],body=src.body,verified_citations=len(r['sources'])))
 print(out[-1])
Path('route-live.json').write_text(json.dumps(out,indent=2))
