
'use strict';
const $ = id => document.getElementById(id);
const session = crypto.randomUUID();
let activeId = null;
let decisionBusy = false;
const writeStatus = text => { $('agent-status').textContent = text; };
function put(parent, kind, text){
  const n=document.createElement(kind); n.textContent=text; parent.append(n); return n;
}
async function post(path,payload){
  const res=await fetch(path,{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({session,...payload}),redirect:'error'});
  return res.json();
}
function report(result){
  $('agent-results').dataset.completion=result.completion||'';
  $('agent-results').dataset.observedTools=JSON.stringify((result.observations||[]).map(x=>x.tool));
  writeStatus(result.note || result.error || '已处理。');
  if(result.state==='clarification_required'){
    // 不改用户已选范围或原问题；要求用户调整后重新提交。
    $('agent-results').replaceChildren();
    $('agent-preview').replaceChildren();
    (result.reason==='date_scope_conflict' ? $('agent-scope') : $('agent-question')).focus();
    return;
  }
  for(const item of result.observations || []){
    const d=item.data;
    if(item.tool==='clock.today')put($('agent-results'),'li','北京时间日期：'+d.date);
    if(item.tool==='tasks.conflicts')put($('agent-results'),'li',d.text);
    if(item.tool==='tasks.list'){
      const tag=put($('agent-results'),'li',d.items.length ? '未到期提醒' : '这段时间没有未到期提醒');
      if(d.items.length){
        const ul=put(tag,'ul','');
        for(const task of d.items){
          const t = new Date(task.due);
          const due = Number.isNaN(t.getTime()) ? task.due : new Date(t.getTime()+28800000).toISOString().slice(0,16).replace('T',' ');
          put(ul,'li',due+'（北京时间） '+task.title);
        }
      }
      if(d.truncated)put(tag,'p','仅展示前 20 条。');
    }
  }
  if(result.state!=='await_confirmation')return;
  const d=result.proposal, box=$('agent-preview');
  put(box,'h3','待你确认的改期');
  put(box,'p',d.title+'：'+d.time+' → '+d.newTime+'（北京时间）');
  const yes=put(box,'button','确认改期'), no=put(box,'button','不修改');
  yes.type=no.type='button';no.className='quiet';
  async function decide(action){
    if(decisionBusy)return;
    decisionBusy=true;yes.disabled=no.disabled=true;$('agent-start').disabled=true;
    try{
      const r=await post('/api/agent/decision',{proposal:d.proposal,action});
      writeStatus(r.text || r.note || r.error || '请刷新待办核对。');
    }catch(_){writeStatus('连接中断，不能判断是否已处理，请从原待办页核对。');}
    finally{decisionBusy=false;box.replaceChildren();$('agent-start').disabled=false;}
  }
  yes.onclick=()=>decide('confirm');no.onclick=()=>decide('dismiss');
}
$('agent-run').onsubmit=async e=>{
  e.preventDefault();
  if(activeId||decisionBusy)return;
  const requestId=crypto.randomUUID();
  activeId=requestId;
  $('agent-start').disabled=true;$('agent-stop').hidden=false;$('agent-stop').disabled=false;
  $('agent-results').replaceChildren();$('agent-preview').replaceChildren();
  writeStatus('本机正在规划…');
  try{
    const mode=$('agent-mode').value;
    report(await post('/api/agent/run',{requestId,scope:$('agent-scope').value,mode,
      goal:mode==='inspect'?'agenda-read':'planner',question:$('agent-question').value}));
  }catch(_){writeStatus('本机连接中断，未收到规划结果。');}
  finally{activeId=null;$('agent-start').disabled=false;$('agent-stop').hidden=true;}
};
$('agent-stop').onclick=async()=>{
  const requestId=activeId;
  if(!requestId)return;
  $('agent-stop').disabled=true;
  try{
    const result=await post('/api/agent/cancel',{requestId});
    if(activeId===requestId)writeStatus(result.note || '已请求停止。');
  }catch(_){if(activeId===requestId)writeStatus('没有收到停止确认。');}
};
