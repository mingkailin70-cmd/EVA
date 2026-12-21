import sys,asyncio,json,time,ctypes as C
from pathlib import Path

from edge_offline_host import offline_dom
from playwright.async_api import async_playwright
from ctypes import wintypes as W
import os
class Entry(C.Structure):
 _fields_=[('size',W.DWORD),('cnt',W.DWORD),('pid',W.DWORD),('heap',C.c_size_t),('mod',W.DWORD),('threads',W.DWORD),('parent',W.DWORD),('priority',W.LONG),('flags',W.DWORD),('exe',W.WCHAR*260)]
k=C.WinDLL('kernel32')
k.CreateToolhelp32Snapshot.restype=W.HANDLE
def tree():
 h=W.HANDLE(k.CreateToolhelp32Snapshot(2,0))
 e=Entry();e.size=C.sizeof(e)
 ok=k.Process32FirstW(h,C.byref(e));r={}
 while ok:
  r[e.pid]=(e.parent,e.exe)
  ok=k.Process32NextW(h,C.byref(e))
 k.CloseHandle(h)
 return r
async def run(mode):
 start=time.monotonic(); stages={};seen={os.getpid()};record={}
 def watch():
  r=tree()
  while True:
   found={p for p,(a,_) in r.items() if a in seen}-seen
   if not found:break
   seen.update(found);record.update({i:r[i][1] for i in found})
  return sorted(set(record)&set(r))
 def obs(stage,_):
  watch();stages[stage]=round((time.monotonic()-start)*1000)
  if (mode=='cancel' and stage=='opened') or (mode=='during' and stage=='launch_requested'):
   asyncio.get_running_loop().call_later(.12,task.cancel)
 task=asyncio.create_task(offline_dom('fixture','fixture',deadline=start+(3 if mode=='timeout' else 12),delay=int(mode!='normal'),observe=obs))
 while not task.done():
  watch();await asyncio.sleep(.03)
 try:
  r=await task
  status='fixture' if r['body']=='EVA offline browser fixture' and r['url']=='about:blank' else 'invalid'
 except (asyncio.CancelledError,Exception) as exc: status=type(exc).__name__
 await asyncio.sleep(1)
 return dict(mode=mode,stages=stages,status=status,children=record,alive=watch())
async def main():
 result=[]
 for mode in ['normal','cancel','timeout','during']:
  item=await run(mode);result.append(item);print(item,flush=True)
  Path('edge-check.json').write_text(json.dumps(result,indent=2))
  if item['alive']:break
asyncio.run(main())
