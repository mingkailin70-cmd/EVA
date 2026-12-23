// 使用服务约定的 UTC+8；浏览器隐私设置可能把 Intl 时区强制成 UTC。
function beijing(iso=Date.now()){
  return new Date(new Date(iso).getTime()+8*3600000).toISOString().slice(0,19).replace('T',' ')
}
const el = id=>document.getElementById(id)
const post=(url,body)=>fetch(url,{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(body)})
let originalMemory=null
let entries=[],streaming=false,editingMemory=null,switching=false
let sessions=[{id:'default',label:'原有对话'}],session='default'
try{
  const saved=JSON.parse(localStorage.getItem('eva.sessions'))
  if(Array.isArray(saved)){
    const seen=new Set(['default'])
    for(const item of saved){
      if(!item||typeof item.id!=='string'||!/^[-_a-zA-Z0-9]{1,64}$/.test(item.id)||seen.has(item.id)||typeof item.label!=='string')continue
      seen.add(item.id);sessions.push({id:item.id,label:item.label.slice(0,40)})
    }
  }
  const selected=localStorage.getItem('eva.activeSession')
  if(sessions.some(row=>row.id===selected))session=selected
}catch(_){}
const sessionDrafts=new Map()

// 计划只保存在当前页面；不能把模型文本或待办标题当作指令执行。
let taskBusy=false

let lastUserText=''
function resetSuggestions(){
  el('auto-memory').replaceChildren()
  el('auto-memory').hidden=true
  el('used-memory').hidden=true
  el('used-memory').querySelector('ul').replaceChildren()
  el('suggestions').replaceChildren()
}
el('suggest-memory').onclick=async()=>{
  if(streaming||switching||taskBusy)return
  if(!lastUserText){notify('当前会话还没有已保存的消息。');return}
  taskBusy=true;sessionBusy(true);resetSuggestions()
  const owner=session,source=lastUserText,panel=el('suggestions')
  panel.textContent='正在提取本机建议，尚未保存…'
  try{
    const result=await req('/api/memory/suggest',{session:owner,selected:source,optedIn:true})
    panel.textContent=result.text
    if(result.items.length){
      const evidence=document.createElement('p')
      evidence.textContent='所选原话：'+source
      panel.append(evidence)
    }
    for(const item of result.items){
      const row=document.createElement('div'),label=document.createElement('p')
      const kind={preference:'偏好',goal:'阶段目标',constraint:'当前约束',hypothesis:'推测，仅展示'}[item.kind]
      label.textContent=kind+'：'+item.text+(item.days?'（30 天后停用，待复核）':'')
      row.append(label);panel.append(row)
      if(!item.token)continue
      const yes=document.createElement('button'),no=document.createElement('button')
      yes.textContent='确认记住';no.textContent='不保存'
      no.className='quiet';yes.type=no.type='button';row.append(yes,no)
      async function decide(action){
        if(owner!==session||streaming||switching||taskBusy)return
        taskBusy=true;sessionBusy(true);yes.disabled=no.disabled=true
        try{
          const out=await req('/api/memory/decision',{session:owner,token:item.token,action})
          row.textContent=out.state==='verified'?'已保存：'+item.text:'已忽略，没有写入。'
          await refresh(false).catch(()=>notify('请刷新记忆列表核对。'))
        }catch(e){row.textContent=e.message+' 请先刷新核对。'}
        finally{taskBusy=false;sessionBusy(false)}
      }
      yes.onclick=()=>decide('confirm');no.onclick=()=>decide('dismiss')
    }
  }catch(e){panel.textContent=e.message}
  finally{taskBusy=false;sessionBusy(false)}
}

function clearPlan(){
  const panel=el('task-plan')
  panel.hidden=true
  panel.replaceChildren()
}
function showPlan(plan){
  clearPlan()
  const panel=el('task-plan')
  panel.hidden=false
  function line(tag,text){
    const node=document.createElement(tag)
    node.textContent=text
    panel.append(node)
    return node
  }
  line('strong',plan.text)
  if(!plan.time)return
  line('p',plan.time+'（北京时间）共 '+plan.together+' 条，包括：'+plan.other)
  line('p','待办 #'+plan.taskId+'：'+plan.title)
  if(!plan.proposal)return
  line('p','只修改这条提醒：'+plan.time+' → '+plan.newTime+'。5 分钟内确认有效。')
  const apply=line('button','确认改期')
  const dismiss=line('button','保持原样')
  apply.type=dismiss.type='button'
  dismiss.className='quiet'
  const owner=session
  async function decide(action){
    if(taskBusy||switching||streaming||session!==owner)return
    apply.disabled=dismiss.disabled=true
    taskBusy=true;sessionBusy(true)
    try{
      const response=await post('/api/tasks/decision',{session:owner,proposal:plan.proposal,action})
      const result=await response.json()
      if(!response.ok){
        if(result.review)showPlan(result.review)
        else clearPlan()
        el('metric').textContent=result.error||'请重新检查待办。'
      }else{
        clearPlan()
        el('metric').textContent=result.state==='verified'?
          '已核对：待办 #'+result.taskId+' 的提醒已改到 '+plan.newTime+'（北京时间）。':result.text
      }
      await refresh(false).catch(()=>notify('待办列表暂未刷新，请手动刷新。'))
    }catch(_){
      clearPlan()
      el('metric').textContent='没有收到确认结果，请先刷新核对，不要重复提交。'
    }finally{taskBusy=false;sessionBusy(false)}
  }
  apply.onclick=()=>decide('confirm')
  dismiss.onclick=()=>decide('dismiss')
}
el('inspect-tasks').onclick=async()=>{
  if(streaming||switching||taskBusy)return
  taskBusy=true;sessionBusy(true)
  try{
    const plan=await req('/api/tasks/inspect',{session,scope:'未来7天'})
    showPlan(plan)
    el('metric').textContent='只检查本机提醒是否在同一分钟，不代表活动时间重叠。'
    el('task-plan').scrollIntoView?.({block:'nearest'})
  }catch(e){clearPlan();notify(e.message)}
  finally{taskBusy=false;sessionBusy(false)}
}

function sessionControls(){
  const picker=el('session-picker');picker.replaceChildren()
  for(const row of sessions){const opt=document.createElement('option');opt.value=row.id;opt.textContent=row.label;picker.append(opt)}
  picker.value=session
}
function sessionBusy(value){
  for(const id of ['personal-refresh','session-picker','new-session','send','inspect-tasks','suggest-memory','access'])el(id).disabled=value
}
async function switchSession(next){
  if(streaming||switching||taskBusy||next===session)return
  clearWeek();resetSuggestions();clearPlan();switching=true;sessionBusy(true)
  resetWiki()
  req('/api/plan-tools',{session,action:'close'}).catch(()=>{})
  el('dynamic-status').textContent=''
  el('wiki-q').value=''
  const previous=session;sessionDrafts.set(previous,el('query').value);session=next
  try{
    await refresh(true)
    el('metric').textContent=''
    try{localStorage.setItem('eva.sessions',JSON.stringify(sessions));localStorage.setItem('eva.activeSession',session)}catch(_){}
    el('query').value=sessionDrafts.get(session)||'';el('query').focus()
  }catch(e){session=previous;notify(e.message)}
  finally{sessionControls();switching=false;sessionBusy(false)}
}
sessionControls()
el('session-picker').onchange=e=>switchSession(e.target.value)
el('new-session').onclick=async()=>{
  if(streaming||switching||taskBusy)return
  const id=crypto.randomUUID()
  sessions.push({id,label:'对话 '+sessions.length})
  await switchSession(id)
  if(session!==id){sessions=sessions.filter(row=>row.id!==id);sessionControls()}
}
const localDay=beijing().slice(0,10)
el('date').textContent=localDay+' 星期'+'日一二三四五六'[new Date(localDay+'T00:00:00Z').getUTCDay()]
function notify(text){el('notice').textContent=text;el('notice').hidden=false}
async function req(url,data){const res=data?await post(url,data):await fetch(url);const out=await res.json();if(!res.ok)throw Error(out.error||'暂时无法连接');return out}
function bubble(role,txt){const p=document.createElement('p');p.className='line '+role;p.textContent=txt;el('chat').append(p);el('chat').scrollTop=el('chat').scrollHeight;return p}

let forgetPending=null,forgetBusy=false
function closeForget(){
  const previous=forgetPending;forgetPending=null
  el('forget-panel').hidden=true
  if(previous?.button.isConnected)previous.button.focus()
  else el('memory-filter').focus()
}
function openForget(row,button){
  if(forgetBusy)return
  forgetPending={id:row.id,expected:row.content,button}
  el('forget-text').textContent='将从长期记忆和搜索移除：'+row.content
  el('forget-panel').hidden=false
  el('forget-cancel').focus()
  el('forget-panel').scrollIntoView?.({block:'nearest'})
}
el('forget-cancel').onclick=()=>{if(!forgetBusy)closeForget()}
el('forget-panel').addEventListener('keydown',e=>{
  if(e.key==='Escape'&&!forgetBusy){e.preventDefault();closeForget()}
})
el('forget-confirm').onclick=async()=>{
  if(!forgetPending||forgetBusy)return
  const {id,expected}=forgetPending
  forgetBusy=true;el('forget-confirm').disabled=el('forget-cancel').disabled=true
  try{
    await req('/api/entries/update',{id,action:'forget',confirmed:true,expected})
    if(editingMemory===id)resetMemoryForm()
    closeForget()
    await refresh(false)
    resetSuggestions()
    if(entries.some(row=>row.kind==='memory'&&row.id===id)){notify('删除尚未核对，请刷新后重试。');return}
    notify('已核对：该条记忆已删除。')
  }catch(e){closeForget();notify(e.message+' 请刷新后核对。')}
  finally{forgetBusy=false;el('forget-confirm').disabled=el('forget-cancel').disabled=false}
}

function render(){
  let active=0
  for(const [kind,id] of [['task','tasks'],['memory','memories']]){
    const list=el(id);list.replaceChildren()
    const keyword=kind==='memory'?el('memory-filter').value.trim().toLowerCase():'';
    for(const row of entries.filter(e=>e.kind===kind&&(!keyword||e.content.toLowerCase().includes(keyword)))){
      const li=document.createElement('li'),label=document.createElement('span'),button=document.createElement('button')
      if(kind==='task'&&!row.done)active++
      label.className=row.done?'done':'';label.textContent=row.content
      if(row.review_at){
        const small=document.createElement('small')
        small.className='muted'
        small.textContent=Date.parse(row.review_at)<=Date.now()?'已停用，编辑保存后再启用 30 天':'需复核：'+beijing(row.review_at).slice(0,10)
        label.append(small)
      }
      if(row.due){const small=document.createElement('small');small.className='muted';small.textContent=' · '+beijing(row.due).slice(0,16)+' 北京时间';label.append(small)}
      button.className='quiet';button.textContent=kind==='memory'?'忘记':row.done?'恢复':'完成'
      button.type='button'
      button.addEventListener('click',async()=>{
        if(kind==='memory'){openForget(row,button);return}
        try{await req('/api/entries/update',{id:row.id,action:row.done?'reopen':'complete'});await refresh(false)}catch(e){notify(e.message)}
      })
      li.append(label);
      if(kind==='memory'){
        const edit=document.createElement('button');edit.type='button';edit.className='quiet';edit.textContent='编辑';
        edit.onclick=()=>{
          originalMemory=row.content;editingMemory=row.id;el('memtext').value=row.content;el('memory-submit').textContent='保存修改';
          el('memory-cancel').hidden=false;el('memtext').focus();
        };
        li.append(edit);
      }
      li.append(button);list.append(li)
    }
    if(!list.children.length){const li=document.createElement('li');li.className='muted';li.textContent=kind==='task'?'暂无待办':keyword?'没有匹配的记忆':'暂无已保存记忆';list.append(li)}
  }
  el('count').textContent=active+' 件未完成'
}
// 切换会话、撤权或修改记录时立即清除旧建议，废弃在途响应。
let personalSeq=0,accessPending=false,stateSeq=0
function clearPersonal(message='正在读取建议…'){
  personalSeq++
  for(const id of ['plan-summary','plan-steps','profile-info','profile-groups'])el(id).replaceChildren()
  el('personal-status').textContent=message
}
async function refreshPersonal(){
  if(accessPending)return
  const owner=session,seq=++personalSeq
  try{
    const {profile,plan}=await req('/api/personal?session='+encodeURIComponent(owner))
    if(owner!==session||seq!==personalSeq)return
    if(profile.allowed!==el('access').checked)throw Error('access changed')
    const steps=document.createDocumentFragment(),groups=document.createDocumentFragment()
    for(const item of plan.steps){
      const row=lifeNode(steps,'li','')
      lifeNode(row,'strong',item.title)
      lifeNode(row,'span',item.reason)
    }
    if(profile.allowed){
      for(const group of profile.groups){
        if(!group.items.length)continue
        lifeNode(groups,'h3',group.label)
        const list=lifeNode(groups,'ul','')
        for(const item of group.items)lifeNode(list,'li',item.text)
      }
    }
    el('profile-info').textContent=profile.allowed
      ?(groups.childElementCount?'来自已确认的记忆，可在下方更正或删除。':'暂无可展示的已确认记忆。')
      :'个人画像来自已确认的记忆。在对话区允许读取长期记忆后可查看。'
    el('profile-groups').replaceChildren(groups)
    el('plan-summary').textContent=plan.summary
    el('plan-steps').replaceChildren(steps)
    el('personal-status').textContent=beijing().slice(11,16)+' 已更新 · 仅供参考，未修改日程'
  }catch(_){
    if(owner===session&&seq===personalSeq)clearPersonal('建议与画像读取失败，请刷新重试。')
  }
}
el('personal-refresh').onclick=()=>refresh(false).catch(e=>notify(e.message))
async function refresh(chat){
  const requested=session,seq=++stateSeq
  clearPersonal()
  let d
  try{d=await req('/api/state?session='+encodeURIComponent(requested))}
  catch(e){
    if(seq===stateSeq)clearPersonal('更新失败，请刷新重试。')
    throw e
  }
  if(requested!==session)return
  if(seq!==stateSeq&&!chat)return
  entries=d.entries;render()
  if(seq===stateSeq&&!accessPending)el('access').checked=d.memoryAccess===true
  el('access').disabled=streaming||switching||taskBusy
  refreshBrief()
  if(seq===stateSeq){refreshPersonal();refreshGoals()}
  lastUserText=[...d.messages].reverse().find(m=>m.role==='user')?.content||''
  if(chat){el('chat').replaceChildren();if(!d.messages.length)bubble('assistant','你好，我是 EVA。问我一个问题，或在右边添加待办。');for(const row of d.messages)bubble(row.role,row.content)}
}
function runtimeSummary(data){
  if(!data)return {service:'不可达',mode:'未知',model:'未知',badge:'本地服务不可达'};
  const deep=data.models?.deep||{};
  const onDemand=data.modelMode==='on-demand';
  let model='未就绪，提醒与待办仍可用';
  if(deep.ready)model=deep.name+' 已就绪';
  else if(deep.status==='loading')model='正在加载原 Qwen4';
  else if(deep.status==='exited')model='模型已退出，等待恢复';
  else if(onDemand)model='未加载，等待模型问答';
  const generation=data.generation
  if(generation?.phase==='stopping')model+=' · 已停止输出，正在收尾'
  else if(generation?.phase==='running'&&deep.ready)model+=' · 正在回答'
  if(generation?.waiting)model+=' · '+generation.waiting+' 条等待中'
  return {service:'在线（仅本机）',mode:onDemand?'按需加载':'启动预热',model,badge:model};
}
async function health(){
  let data=null;
  try{data=await req('/api/health')}catch(_){}
  const hp=runtimeSummary(data);
  el('health').textContent=hp.badge;
  if(!el('runtime-service'))return;
  el('runtime-service').textContent=hp.service;
  el('runtime-mode').textContent=hp.mode;
  el('runtime-model').textContent=hp.model;
  el('runtime-check').textContent=beijing().slice(-8)+' 北京时间';
}
function resetMemoryForm(){
  editingMemory=null;el('memory').reset();el('memory-submit').textContent='记住';el('memory-cancel').hidden=true;
}
el('memory-cancel').addEventListener('click',resetMemoryForm);
el('memory-filter').addEventListener('input',render);
el('memory').addEventListener('submit',async e=>{
  e.preventDefault();
  const content=el('memtext').value, submit=el('memory-submit');submit.disabled=true;
  try{
    if(editingMemory===null)await req('/api/entries',{kind:'memory',content});
    else await req('/api/entries/update',{action:'edit_memory',id:editingMemory,content,expected:originalMemory});
    resetSuggestions();resetMemoryForm();await refresh(false);
  }catch(e){notify(e.message)}
  finally{submit.disabled=false}
});
for(const [form,kind,input] of [['task','task','tasktext']]){
  el(form).addEventListener('submit',async e=>{e.preventDefault();const due=kind==='task'&&el('due').value?new Date(el('due').value+'+08:00').toISOString():null;try{await req('/api/entries',{kind,content:el(input).value,due});el(form).reset();await refresh(false)}catch(e){notify(e.message)}})
}
for(const b of document.querySelectorAll('.example'))b.addEventListener('click',()=>{el('query').value=b.textContent;el('query').focus()})

el('ask').addEventListener('submit',async e=>{
  e.preventDefault()
  const text=el('query').value.trim()
  if(!text||streaming||switching||taskBusy)return
  if(openWeeklyRequest(text))return
  const range=text.match(/今天|明天|未来[七7]天/)
  if(!text.startsWith('助理：') && range && /待办|提醒/.test(text) && /冲突|撞时间|重叠/.test(text) &&
     !/删除|添加|新建|提醒我|调整|修改|移动|取消|(?<!不)改期/.test(text)){
    return inspectAgenda(text,range[0].replace('七','7'))
  }
  const metric=el('metric'),stop=el('stop'),controller=new AbortController()
  const current=session
  let done=false,cancelled=false,closed=false,effort='正在生成'
  resetSuggestions();clearPlan();streaming=true;sessionBusy(true);metric.textContent='正在连接本机…'
  bubble('user',text)
  const target=bubble('assistant','')

  function stopped(){
    cancelled=true
    target.textContent='已停止，本轮未保存。'
    metric.textContent='问题已保留，可修改后再发。'
  }
  function enableStop(token){
    stop.hidden=false;stop.disabled=false;el('send').hidden=true
    stop.onclick=async()=>{
      stop.disabled=true
      metric.textContent='正在请求停止…'
      const control=new AbortController()
      const timer=setTimeout(()=>control.abort(),5000)
      try{
        const res=await fetch('/api/chat/cancel',{
          method:'POST',signal:control.signal,redirect:'error',
          headers:{'Content-Type':'application/json'},
          body:JSON.stringify({session:current,cancelToken:token})
        })
        const {state}=await res.json()
        if(closed||done||cancelled)return
        if((res.status===202&&state==='stopping')||(res.status===200&&state==='cancelled')){
          stopped()
          // 先确认服务端不再写入，再中断本次读取。
          controller.abort()
        }else if(res.status===409&&state==='too_late'){
          metric.textContent='回答正在保存，请稍候。'
        }else throw Error('未确认停止')
      }catch(_){
        if(!closed&&!done&&!cancelled){
          metric.textContent='停止未确认，可重试或等待回答。'
          stop.disabled=false
        }
      }finally{clearTimeout(timer)}
    }
  }
  try{
    const res=await fetch('/api/chat',{
      method:'POST',signal:controller.signal,headers:{'Content-Type':'application/json'},
      body:JSON.stringify({text,session:current,reasoning:el('effort').value})
    })
    if(!res.ok)throw Error((await res.json()).error)
    const reader=res.body.getReader(),decoder=new TextDecoder()
    let pending=''
    while(!cancelled&&!done){
      const chunk=await reader.read()
      if(chunk.done)break
      pending+=decoder.decode(chunk.value,{stream:true})
      const lines=pending.split('\n');pending=lines.pop()
      for(const line of lines){
        if(!line||cancelled||done)continue
        const data=JSON.parse(line)
        if(data.error)throw Error(data.error)
        if(data.cancelled){stopped();break}
        if(data.reasoning)effort=({off:'直接回答',low:'低强度思考',high:'高强度思考'})[data.reasoning]||'正在生成'
        if(data.cancelToken){
          enableStop(data.cancelToken)
          metric.textContent=data.ahead?'已排队，提交时前方有 '+data.ahead+' 条请求。':'准备回答…'
        }
        if(data.starting)metric.textContent='准备本机模型…'
        if(data.text){target.textContent+=data.text;metric.textContent=effort+'…'}
        if(data.taskPlan)showPlan(data.taskPlan)
        if(data.done){
          if(el('access').checked)showContext(data,current)
          done=true;stop.disabled=true
          metric.textContent=data.model+(data.rounds?" · "+data.rounds+" 轮规划":"")+(data.tools?.length?' · '+data.tools.join(' → '):'')+' · 首字（含排队）'+(data.firstMs/1000).toFixed(2)+' 秒'+
            (data.memorySaved===false?' · 未写入长期记忆':'')
          if(el('query').value.trim()===text)el('query').value=''
        }
        el('chat').scrollTop=el('chat').scrollHeight
      }
    }
    if(!done&&!cancelled)throw Error('回答未完整返回，请刷新会话确认。')
    if(done)await refresh(false).catch(()=>notify('已保存回答，侧栏暂未刷新。'))
  }catch(err){
    if(!cancelled&&!done){
      target.textContent=target.textContent||err.message
      metric.textContent='请先刷新会话确认，再决定是否重试。';notify(err.message)
    }
  }finally{
    closed=true;stop.hidden=true;stop.onclick=null;el('send').hidden=false
    streaming=false;sessionBusy(false)
  }
})
async function refreshReminders(){
  const list=el('reminders');
  try {
    const {reminders}=await req('/api/reminders');
    list.replaceChildren();
    for(const reminder of reminders){
      const row=document.createElement('li'), label=document.createElement('span'), ack=document.createElement('button');
      label.textContent=reminder.content;
      ack.textContent='已读'; ack.className='quiet';
      ack.onclick=async()=>{
        ack.disabled=true;
        try{await req('/api/reminders/ack',{id:reminder.id,due:reminder.due});await refreshReminders()}
        catch(e){notify(e.message);ack.disabled=false}
      };
      row.append(label,ack);list.append(row)
    }
    if(!reminders.length){const row=document.createElement('li');row.className='muted';row.textContent='暂无未读提醒';list.append(row)}
  } catch(e) {
    list.textContent='暂时无法加载提醒';
  }
}
el('access').onchange=async()=>{
  clearWeek()
  const input=el('access'),enabled=input.checked
  accessPending=true;stateSeq++;clearPersonal()
  if(!enabled)resetSuggestions()
  taskBusy=true;sessionBusy(true)
  try{
    const data=await req('/api/memory/access',{session,enabled})
    input.checked=data.memoryAccess
    if(!input.checked)resetSuggestions()
    el('metric').textContent=input.checked?'已允许本对话读取相关记忆。':'已关闭后续记忆读取，历史消息仍会保留。'
  }catch(e){
    input.checked=!enabled
    clearPersonal('授权状态未确认，请刷新重试。')
    notify(e.message)
    return
  }finally{accessPending=false;taskBusy=false;sessionBusy(false)}
  refreshPersonal()
}
let desktopBusy=false
el('desktop').onchange=async e=>{
  const node=e.target
  desktopBusy=true;node.disabled=true
  try{
    const response=await req('/api/desktop',{enabled:node.checked})
    node.checked=response.desktop
    el('desktop-state').textContent=node.checked?'已开启，提示内容仅为“有新提醒”。':'已关闭，提醒仍会进入收件箱。'
  }catch(err){node.checked=!node.checked;el('desktop-state').textContent=err.message}
  finally{desktopBusy=false;node.disabled=false}
}
const cadence=el('cadence')
Array.from('一二三四五六日').forEach((x,i)=>cadence.add(new Option('每周'+x,String(i))))
el('rule-kind').onchange=()=>{
  const kind=el('rule-kind').value
  el('rule-label').hidden=el('rule-label').disabled=kind!=='reminder'
  el('rule-clock').value=kind==='evening'?'21:00':'08:00'
}
el('rule-form').onsubmit=async event=>{
  event.preventDefault()
  el('save-rule').disabled=true
  try{
    await req('/api/life',{kind:el('rule-kind').value,cadence:cadence.value,clock:el('rule-clock').value,
        label:el('rule-label').disabled?'':el('rule-label').value,quiet:el('quiet').checked})
    el('rule-label').value=''
    el('rule-status').textContent='已保存，计划到期后自动进入提醒收件箱。'
    await refreshBrief()
  }catch(e){el('rule-status').textContent=e.message}
  finally{el('save-rule').disabled=false}
}
function lifeNode(box,tag,value){
  const n=document.createElement(tag);n.textContent=value;box.append(n);return n
}
let briefSeq=0
async function refreshBrief(){
  const seq=++briefSeq
  try{
    const d=await req('/api/life')
    if(seq!==briefSeq)return
    el('brief-stamp').textContent=d.day+' · 北京时间'
    if(!desktopBusy){
      el('desktop').disabled=false
      el('desktop').checked=d.desktop
    }
    const stats=el('counts'),body=el('brief-details'),rules=el('rules')
    stats.replaceChildren();body.replaceChildren();rules.replaceChildren()
    for(const [title,n] of [['已逾期',d.late.length],['今日剩余',d.today.length],['明日',d.tomorrow.length],['今日完成',d.completed.length],['未定时间',d.open]]){
      const item=lifeNode(stats,'div','');lifeNode(item,'strong',n);lifeNode(item,'span',title)
    }
    el('priority').textContent=d.conflicts.length?'发现 '+d.conflicts.length+' 处同分钟冲突 · '+d.conflicts[0]:
      d.late.length?'优先处理 · '+d.late[0]:d.today.length?'接下来 · '+d.today[0]:'今天没有剩余的定时待办。'
    for(const [title,items] of [['同分钟冲突',d.conflicts],['已逾期',d.late],['今天',d.today],['明天',d.tomorrow],['今日完成',d.completed]]){
      if(!items.length)continue
      lifeNode(body,'h3',title)
      const list=lifeNode(body,'ul','')
      for(const text of items)lifeNode(list,'li',text)
    }
    if(!body.childElementCount)lifeNode(body,'p','暂无定时日程或今日完成记录。')
    for(const rule of d.rules){
      const row=lifeNode(rules,'li',''),info=lifeNode(row,'span',rule.label)
      const name=Array.from(cadence.options).find(x=>x.value===rule.cadence).text
      lifeNode(info,'small',name+' '+rule.clock+(rule.quiet?' · 免打扰':'')+' · 下次 '+(rule.next?beijing(rule.next).slice(5,16):'待定'))
      const del=lifeNode(row,'button','停止');del.className='quiet'
      del.onclick=async()=>{
        if(!confirm('停止「'+rule.label+'」后续提醒？已入箱记录会保留。'))return
        try{await req('/api/life',{action:'remove',id:rule.id});el('rule-status').textContent='已停止计划。';await refreshBrief()}
        catch(e){el('rule-status').textContent=e.message}
      }
    }
    if(!d.rules.length)lifeNode(rules,'li','还没有周期计划。')
  }catch(e){if(seq===briefSeq)el('brief-stamp').textContent='简报刷新失败，请重试。'}
}
const goalForm=el('goal-form'), goalStatus=el('goal-status'), goalList=el('goal-list')
let goalSeq=0,goalEditing=0,goalBusy=false,goalDraft=null,goalTimer
el('goal-start').value=beijing(Date.now()+86400000).slice(0,10)
function clearGoalDraft(message){
  goalEditing++
  clearTimeout(goalTimer)
  goalDraft=null
  el('goal-draft').hidden=true
  el('goal-items').replaceChildren()
  goalStatus.textContent=message
}
function goalFields(){
  const steps=el('goal-steps').value.split(/\r?\n/).map(line=>line.trim()).filter(Boolean)
  return {...(steps.length?{steps}:{}),title:el('goal-title').value.trim(),start:el('goal-start').value,clock:el('goal-clock').value,
    interval:Number(el('goal-interval').value),count:Number(el('goal-count').value)}
}
function lockGoals(busy){
  goalBusy=busy
  for(const control of el('goals').querySelectorAll('input,button,textarea'))control.disabled=busy
}
el('goal-split').onclick=async()=>{
  if(goalBusy||!goalForm.reportValidity())return
  const {title,count}=goalFields()
  if(el('goal-steps').value.trim()&&!confirm('用新计划替换现有草稿？'))return
  clearGoalDraft('正在用本机模型拆解目标，尚未写入待办…')
  lockGoals(true)
  try{
    const result=await req('/api/goals',{action:'draft',title,count})
    el('goal-steps').value=result.steps.join('\n')
    goalStatus.textContent='已生成 '+count+' 步，可逐行编辑，再预览日期。'
  }catch(err){goalStatus.textContent=err.message}
  finally{lockGoals(false)}
}
goalForm.oninput=()=>clearGoalDraft('预览后确认，才会添加到待办。')
el('goal-cancel').onclick=()=>clearGoalDraft('已取消预览，未添加待办。')
goalForm.onsubmit=async e=>{
  e.preventDefault()
  if(goalBusy||el('goal-preview').disabled)return
  const fields=goalFields()
  if(!fields.title){goalStatus.textContent='请填写目标。';return}
  clearGoalDraft('正在检查日程…')
  const rev=goalEditing,expires=Date.now()+300000
  el('goal-preview').disabled=true
  try{
    const {items,token}=await req('/api/goals',{action:'preview',...fields})
    if(rev!==goalEditing)return
    if(!token||items.length!==fields.count)throw Error('预览不完整，请重试。')
    for(const item of items){
      const row=lifeNode(el('goal-items'),'li','')
      lifeNode(row,'time',beijing(item.due).slice(0,16))
      lifeNode(row,'span',item.title)
      if(item.conflict)lifeNode(row,'strong','时间冲突').className='goal-warning'
    }
    const conflicts=items.filter(item=>item.conflict).length
    goalDraft={token,fields,expires}
    goalStatus.textContent='共 '+items.length+' 次，预览 5 分钟内有效。'+(conflicts?'有 '+conflicts+' 次时间冲突，仍可确认添加。':'未发现时间冲突。')
    el('goal-draft').hidden=false
    goalTimer=setTimeout(()=>clearGoalDraft('预览已过期，请重新预览。'),expires-Date.now())
  }catch(err){if(rev===goalEditing)clearGoalDraft(err.message)}
  finally{el('goal-preview').disabled=goalBusy}
}
async function changeGoal(url,data,message){
  if(goalBusy)return
  lockGoals(true)
  clearGoalDraft('正在更新计划…')
  try{
    await req(url,data)
    if(data.action==='confirm'){el('goal-title').value='';el('goal-steps').value=''}
    goalStatus.textContent=message
    try{await refresh(false);await refreshGoals()}
    catch{goalStatus.textContent=message+' 工作台刷新失败，请刷新页面。';await refreshGoals()}
  }catch(err){goalStatus.textContent=err.message;await refreshGoals()}
  finally{lockGoals(false)}
}
el('goal-confirm').onclick=()=>{
  if(goalBusy||!goalDraft)return
  if(Date.now()>=goalDraft.expires||JSON.stringify(goalFields())!==JSON.stringify(goalDraft.fields)){
    clearGoalDraft('计划已变化或过期，请重新预览。');return
  }
  changeGoal('/api/goals',{action:'confirm',token:goalDraft.token},'已添加到待办，可在下方跟踪进度。')
}
async function previewMove(g,box){
  if(goalBusy||switching)return
  clearWeek()
  const owner=session,revision=weekRevision
  lockGoals(true)
  const panel=lifeNode(box,'div','正在核对未来七天的空档…')
  panel.className='move-preview'
  panel.setAttribute('role','status')
  try{
    const data=await req('/api/goals',{action:'review_move',session:owner,id:g.id})
    if(owner!==session||revision!==weekRevision||!panel.isConnected)return
    const reasons={not_scheduled:'原来未安排',past_slot:'原时段已过',registered_conflict_or_outside_window:'时间冲突或超出可用时段'}
    const format=t=>t?beijing(t).slice(0,16):'未安排'
    panel.textContent=data.items.length?'以下调整尚未保存，已完成的任务保持不变。':'没有可调整的任务。'
    for(const item of data.items){
      lifeNode(panel,'p',item.title+'（'+(reasons[item.reason]||'调整时段')+'）')
      lifeNode(panel,'time',format(item.before)+' → '+format(item.due))
    }
    for(const note of data.advisories){
      const task=g.items.find(x=>String(x.id)===String(note.task_id))
      lifeNode(panel,'p',(task?.title||'待办')+(note.kind==='overdue'?'已逾期':'没有合适空档，暂不调整')).className='goal-warning'
    }
    if(data.token&&data.items.length){
      const apply=lifeNode(panel,'button','确认调整（5 分钟内有效）')
      apply.type='button'
      apply.onclick=()=>{
        if(goalBusy||switching||owner!==session||revision!==weekRevision)return
        clearWeek()
        changeGoal('/api/goals',{action:'confirm_move',session:owner,token:data.token},'已更新待办时间。')
      }
    }
    const cancel=lifeNode(panel,'button','关闭预览')
    cancel.type='button';cancel.className='quiet';cancel.onclick=clearWeek
  }catch(err){panel.textContent=err.message}
  finally{lockGoals(false)}
}
async function refreshGoals(){
  const seq=++goalSeq
  try{
    const {goals}=await req('/api/goals')
    if(seq!==goalSeq)return
    goalList.replaceChildren()
    for(const g of goals){
      const box=lifeNode(goalList,'article',''),head=lifeNode(box,'div','')
      head.className='heading'
      lifeNode(head,'h3',g.title)
      lifeNode(head,'span',(g.stopped?'已停止 · ':g.done===g.total?'已完成 · ':'')+g.done+' / '+g.total).className='badge'
      const bar=lifeNode(box,'progress','')
      bar.max=Math.max(g.total,1);bar.value=g.done;bar.setAttribute('aria-label',g.title+'完成进度')
      const list=lifeNode(box,'ul','')
      for(const item of g.items){
        const row=lifeNode(list,'li',''),label=lifeNode(row,'label','')
        label.className='opt'
        if(!g.stopped){
          const check=lifeNode(label,'input','')
          check.type='checkbox';check.checked=!!item.done;check.disabled=goalBusy
          check.onchange=()=>changeGoal('/api/entries/update',{id:item.id,action:item.done?'reopen':'complete'},'已更新目标进度。')
        }
        lifeNode(label,'span',item.title).className=item.done?'done':''
        lifeNode(row,'time',beijing(item.due).slice(0,16))
      }
      if(!g.stopped&&g.done<g.total){
        box.dataset.goalId=String(g.id)
        const card=lifeNode(box,'button','打开桌面计划卡')
        card.type='button'
        card.className='quiet'
        card.onclick=()=>planTool('open',g.id)
        const move=lifeNode(box,'button','预览重排')
        move.type='button';move.className='quiet';move.disabled=goalBusy
        move.onclick=()=>previewMove(g,box)
        const stop=lifeNode(box,'button','停止计划')
        stop.type='button';stop.className='quiet goal-stop';stop.disabled=goalBusy
        stop.onclick=()=>{
          if(!goalBusy&&window.confirm('停止后，未完成的待办将移除，已完成记录保留。'))
            changeGoal('/api/goals',{action:'stop',id:g.id},'已停止计划。')
        }
      }
    }
  }catch{if(seq===goalSeq)goalList.textContent='无法读取目标，请刷新页面。'}
}
setInterval(()=>{refreshBrief();if(!switching)refreshPersonal()},60000)
window.addEventListener('pagehide',()=>{clearPersonal();clearWeek()})
window.addEventListener('pageshow',e=>{if(e.persisted)refresh(true).catch(()=>notify('请刷新页面'))})
refreshReminders();setInterval(refreshReminders,5000);
refresh(true).catch(e=>notify(e.message));health();setInterval(health,15000)



async function inspectAgenda(text,scope){
  const requestId=crypto.randomUUID(),owner=session,stop=el('stop'),metric=el('metric')
  resetSuggestions();clearPlan();taskBusy=true;sessionBusy(true)
  bubble('user',text)
  const target=bubble('assistant','正在核对待办与提醒冲突…')
  metric.textContent='日程 Agent · 只读'
  stop.hidden=false;stop.disabled=false;el('send').hidden=true
  stop.onclick=async()=>{
    stop.disabled=true
    try{await post('/api/agent/cancel',{session:owner,requestId})}
    catch(_){notify('停止请求未确认，请等待结果。')}
  }
  try{
    const res=await post('/api/agent/run',{session:owner,requestId,question:text,scope,mode:'inspect',goal:'agenda-read'})
    const r=await res.json()
    if(!res.ok||r.completion!=='verified_agenda_goal'){
      target.textContent=r.note||r.error||'日程检查未完成，请重试。'
      return
    }
    const lines=[scope+' · 未到期的单次提醒（北京时间）']
    for(const item of r.observations){
      if(item.tool==='tasks.list')for(const x of item.data.items)lines.push(beijing(x.due).slice(5,16)+'  '+x.title)
      if(item.tool==='tasks.conflicts')lines.push(item.data.text)
    }
    target.textContent=lines.join('\n')
    if(el('query').value.trim()===text)el('query').value=''
  }catch(_){target.textContent='日程读取失败，请检查本机服务。'}
  finally{
    metric.textContent='日程 Agent · 只读结果不写入对话历史'
    stop.hidden=true;stop.onclick=null;el('send').hidden=false
    taskBusy=false;sessionBusy(false)
  }
}

function showContext(data,owner){
  const used=el('used-memory'), box=el('auto-memory')
  if(data.usedMemories?.length){
    used.hidden=false
    for(const value of data.usedMemories)lifeNode(used.querySelector('ul'),'li',value)
  }
  const item=data.memoryProposal
  if(!item?.token)return
  box.hidden=false
  lifeNode(box,'strong',item.previous?'更新这条长期记忆？':'要记住这句话吗？')
  if(item.previous)lifeNode(box,'p','原内容：'+item.previous)
  lifeNode(box,'p',item.text+(item.days?'（30 天后停用）':''))
  const ok=lifeNode(box,'button',item.previous?'确认替换':'确认记住')
  const no=lifeNode(box,'button','不保存')
  no.className='quiet'
  async function decide(action){
    if(streaming||taskBusy||switching||owner!==session)return
    taskBusy=true;sessionBusy(true);ok.disabled=no.disabled=true
    try{
      const result=await req('/api/memory/decision',{session:owner,token:item.token,action})
      box.textContent=result.state==='verified'?'已核对并保存。':'已忽略，没有保存。'
      await refresh(false)
    }catch(err){box.textContent=err.message}
    finally{taskBusy=false;sessionBusy(false)}
  }
  ok.onclick=()=>decide('confirm')
  no.onclick=()=>decide('dismiss')
}

let wikiTicket=null,wikiEpoch=0
function resetWiki(message=''){
  ++wikiEpoch
  const t=wikiTicket
  wikiTicket=null
  if(t)req('/api/research',{session:t.session,id:t.id,action:'cancel'}).catch(()=>{})
  el('wiki-stop').hidden=el('wiki-go').hidden=true
  el('wiki-prepare').disabled=false
  el('wiki-result').textContent=message
}
el('wiki-q').oninput=()=>resetWiki()
el('wiki-stop').onclick=()=>resetWiki('已停止，已发出的请求无法撤回。')
el('wiki-prepare').onclick=async()=>{
  resetWiki()
  const version=wikiEpoch,owner=session
  el('wiki-prepare').disabled=true
  try{
    const t=await req('/api/research',{session:owner,action:'prepare',query:el('wiki-q').value})
    if(version!==wikiEpoch||owner!==session)return
    wikiTicket={...t,session:owner}
    el('wiki-result').textContent='即将发送至 '+t.host+' · '+t.query
    el('wiki-go').hidden=el('wiki-stop').hidden=false
  }catch(e){if(version===wikiEpoch)resetWiki(e.message)}
}
el('wiki-go').onclick=async()=>{
  const t=wikiTicket,version=wikiEpoch,box=el('wiki-result')
  if(!t||t.session!==session)return
  el('wiki-go').hidden=true
  box.textContent='正在查找并核对页面版本…'
  try{
    const r=await req('/api/research',{...t,action:'confirm'})
    if(version!==wikiEpoch||t.session!==session)return
    wikiTicket=null
    resetWiki()
    if(r.status!=='unverified_body'){
      box.textContent='没有找到标题和版本均匹配的可读正文。'
      return
    }
    lifeNode(box,'h3',r.title)
    lifeNode(box,'p',r.body)
    const a=lifeNode(box,'a','查看对应修订 '+r.revid)
    a.href=r.url;a.target='_blank';a.rel='noopener noreferrer'
    lifeNode(box,'p','代理读取，未独立核验上游。链接由修订号生成，点击后访问维基百科。')
  }catch(e){if(version===wikiEpoch)resetWiki(e.message)}
}

async function planTool(action,id){
  if(taskBusy||switching||streaming||goalBusy)return
  const status=el('dynamic-status'),owner=session
  taskBusy=true
  sessionBusy(true)
  status.textContent=action==='recommend'?'正在检查冲突和可用时间…':'正在更新桌面卡片…'
  try{
    const r=await req('/api/plan-tools',{session:owner,action,id})
    if(owner!==session)return
    if(r.id){
      const box=goalList.querySelector('[data-goal-id="'+r.id+'"]')
      if(!box)throw Error('目标列表已变化，请刷新页面。')
      status.textContent='建议先调整「'+r.title+'」，预计 '+r.count+' 项。以下预览以最新日程为准。'
      await previewMove({id:r.id,items:[]},box)
      box.scrollIntoView({block:'nearest'})
    }else status.textContent=r.note||(r.state==='opened'?'桌面卡片已打开，显示当前计划快照。':'桌面卡片已关闭。')
  }catch(e){status.textContent=e.message}
  finally{taskBusy=false;sessionBusy(false)}
}
el('dynamic').onclick=()=>planTool('recommend')
el('card-close').onclick=()=>planTool('close')
