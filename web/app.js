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
      row.append(label)
      if(item.sourceMessage)lifeNode(row,'small','来源：已保存用户消息 #'+item.sourceMessage+'，原话：'+item.evidence)
      if(item.previous)lifeNode(row,'p','同类旧记忆：'+item.previous+'；确认后替换，不保留为当前事实。')
      panel.append(row)
      if(!item.token)continue
      const yes=document.createElement('button'),no=document.createElement('button')
      yes.textContent=item.previous?'确认替换':'确认记住';no.textContent='不保存'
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
  const instruction=line('p','只修改这条提醒：'+plan.time+' → '+plan.newTime+'。5 分钟内确认有效。')
  const apply=line('button','确认改期')
  const dismiss=line('button','保持原样')
  apply.type=dismiss.type='button'
  dismiss.className='quiet'
  const owner=session
  function offerCheck(message){
    instruction.textContent='只读取这次改期的回执，不会重复提交。'
    apply.textContent='核对改期结果'
    apply.onclick=()=>decide('status')
    dismiss.hidden=true
    apply.disabled=false
    el('metric').textContent=message
  }
  async function decide(action){
    if(taskBusy||switching||streaming||session!==owner)return
    apply.disabled=dismiss.disabled=true
    taskBusy=true;sessionBusy(true)
    try{
      const response=await post('/api/tasks/decision',{session:owner,proposal:plan.proposal,action})
      const result=await response.json()
      if(action!=='dismiss' && (response.status>=500 || result.state==='unverified')){
        offerCheck(result.text || result.error || '暂时无法核对改期结果。')
        return
      }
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
      if(action!=='dismiss')offerCheck('没有收到结果。核对只读取回执，不会再次改期。')
      else {clearPlan();el('metric').textContent='未收到取消结果，请刷新待办。'}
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
  for(const id of ['personal-refresh','session-picker','new-session','send','inspect-tasks','suggest-memory','access'])el(id).disabled=value||(id==='access'&&el(id).indeterminate)
}
async function switchSession(next){
  if(streaming||switching||taskBusy||next===session)return
  clearToolCard()
  clearWeek();resetSuggestions();clearPlan();el('goal-bind').checked=false;clearGoalDraft('会话已切换，请重新预览目标。');switching=true;sessionBusy(true)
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

function memoryOriginText(x){
  if(!x)return '既有保存条目 · 原始来源未记录'
  const title={user_message:'用户确认原话',manual:'用户手动登记',corrected:'用户手动纠正'}[x.origin]||'本机确认'
  const sessionLabel=sessions.find(s=>s.id===x.source_session)?.label||'已保存对话'
  const evidence=x.source_message?' · '+sessionLabel+' 用户消息 #'+x.source_message+' · '+(x.source_created?beijing(x.source_created.replace(' ','T')+'Z').slice(0,16)+' 北京时间':'') :''
  return title+evidence+' · 确认 '+beijing(x.confirmed_at).slice(0,16)+' 北京时间'
}
let followedTaskHash=''
function render(){
  let active=0
  for(const [kind,id] of [['task','tasks'],['memory','memories']]){
    const list=el(id);list.replaceChildren()
    const keyword=kind==='memory'?el('memory-filter').value.trim().toLowerCase():'';
    for(const row of entries.filter(e=>e.kind===kind&&(!keyword||e.content.toLowerCase().includes(keyword)))){
      const li=document.createElement('li'),label=document.createElement('span'),button=document.createElement('button')
      if(kind==='task'){li.id='task-'+row.id;if(!row.done)active++}
      label.className=row.done?'done':'';label.textContent=row.content
      if(kind==='memory'){
        const origin=memoryOriginText(row.origin)
        const meta=document.createElement('small');meta.className='muted';meta.textContent=origin+(row.superseded?' · 已被替换，不参与检索':'')
        label.append(meta)
      }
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
  if(/^#task-\d+$/.test(location.hash)){
    const target=el(location.hash.slice(1))
    if(target&&followedTaskHash!==location.hash){followedTaskHash=location.hash;target.scrollIntoView({block:'center'})}
  }
}
// 切换会话、撤权或修改记录时立即清除旧建议，废弃在途响应。
let personalSeq=0,accessPending=false,stateSeq=0
let todayProjectSeq=0,todayProjectTimer=null
function clearTodayProject(message='点击后查看当前登记索引状态。'){
  todayProjectSeq++;clearTimeout(todayProjectTimer)
  el('today-project-status').textContent=message
  el('today-project-review').hidden=true
  el('today-project-check').disabled=true
}
function renderTodayFocus(focus){
  const list=el('today-focus');list.replaceChildren()
  for(const item of (focus||[]).slice(0,3)){
    const row=lifeNode(list,'li','')
    lifeNode(row,'strong',item.title)
    lifeNode(row,'span',item.reason)
    const sources=lifeNode(row,'div','');sources.className='focus-source-links'
    for(const ref of item.refs||[]){
      if(!Number.isInteger(ref.id)||ref.id<=0)continue
      const a=lifeNode(sources,'a',ref.kind==='task'?'待办 #'+ref.id:ref.kind==='goal'?'目标 #'+ref.id:'周期提醒 #'+ref.id)
      a.href=ref.kind==='task'?'#task-'+ref.id:ref.kind==='goal'?'#goal-'+ref.id:'#rule-'+ref.id
      a.className='quiet'
    }
    if(item.kind==='conflict'){
      const listed=(item.refs||[]).filter(ref=>Number.isInteger(ref.id)&&ref.id>0)
      const tasks=new Set(listed.filter(ref=>ref.kind==='task').map(ref=>ref.id))
      if(Number.isInteger(item.sourceCount)&&item.sourceCount>listed.length)
        lifeNode(sources,'small','已展示 '+listed.length+' / '+item.sourceCount+' 条登记来源，未展示其余来源。')
      const goals=(item.goalRefs||[]).filter(g=>tasks.has(g.task_id)&&Number.isInteger(g.goal_id)&&g.goal_id>0)
      if(goals.length){
        lifeNode(sources,'small','以下是已登记的目标归属，不代表项目关联：')
        for(const g of goals){
          const a=lifeNode(sources,'a','目标 #'+g.goal_id+' · '+g.title+'（待办 #'+g.task_id+'）')
          a.href='#goal-'+g.goal_id;a.className='quiet'
        }
      }
    }
    if(item.kind==='watch'&&item.sourceIds?.length)
      lifeNode(sources,'small','共 '+item.sourceIds.length+' 项登记待办') 
  }
}
window.addEventListener('storage',e=>{
  if(['eva.projectRegistryChanged','eva.accessChanged','eva.activeSession'].includes(e.key)){
    if(el('goal-bind').checked){
      el('goal-bind').checked=false
      clearGoalDraft('项目或会话授权已变化，请重新预览。')
    }
    document.querySelectorAll('.goal-attention').forEach(p=>p.remove())
    clearTodayProject('登记或授权状态有变化，请重新刷新核对。')
    if(e.key==='eva.projectRegistryChanged')el('today-project-check').disabled=!el('access').checked||el('access').indeterminate
  }
})
el('today-project-check').onclick=async()=>{
  if(accessPending||el('access').indeterminate||!el('access').checked||switching)return
  const owner=session
  clearTodayProject('正在核对本会话所选项目登记状态…')
  const seq=todayProjectSeq
  try{
    const result=await req('/api/projects',{session:owner,action:'today_status'})
    if(seq!==todayProjectSeq||owner!==session||accessPending||!el('access').checked||el('access').indeterminate)return
    if(result.state==='indexed_metadata'){
      el('today-project-status').textContent=result.name+' · 上次登记索引 '+result.records+' 条结构记录、'+(result.kbIndexed?result.passages+' 段知识索引':'知识库待重索引')+'；未纳入 '+result.omitted+' 行。未读取原文、未核对是否已改变，也不判断项目和日程之间存在关联。'
      const states={accepted:' 后台重索引已受理。',reading:' 后台正读取已登记资料，当前仍是上次提交索引。',indexing:' 后台正核对索引提交，当前为已提交版本。',interrupted:' 上次索引任务中断，未自动重放。',failed:' 上次索引任务未完成，需核对后明确重试。',cancelled:' 上次索引任务已取消。',unknown:' 上次索引任务结果无法确认，需明确核对。',completed:result.refreshResultCurrent?' 后台索引任务已完成，当前为其已提交登记版本。':' 历史索引任务已完成，当前登记后来已变化。'}
      el('today-project-status').textContent+=states[result.refreshState]||''
      el('today-project-review').hidden=false
    }else el('today-project-status').textContent='当前会话没有已选登记项目。请先到项目工作台选择。'
    todayProjectTimer=setTimeout(()=>{if(seq===todayProjectSeq){clearTodayProject('登记状态预览已过期，请重新点击核对。');el('today-project-check').disabled=!el('access').checked||el('access').indeterminate}},30000)
  }catch(e){
    if(seq===todayProjectSeq&&owner===session){clearTodayProject(e.message+' 未展示预览。')}
  }finally{if(owner===session&&(seq===todayProjectSeq||seq+1===todayProjectSeq))el('today-project-check').disabled=!el('access').checked||el('access').indeterminate||accessPending}
}

function clearPersonal(message='正在读取建议…'){
  clearGoalSources()
  personalSeq++
  for(const id of ['plan-summary','plan-steps','today-focus','profile-info','profile-groups'])el(id).replaceChildren()
  clearTodayProject()
  el('personal-status').textContent=message
}
async function refreshPersonal(){
  if(accessPending||el('access').indeterminate)return
  const owner=session,seq=++personalSeq
  try{
    const {profile,plan}=await req('/api/personal?session='+encodeURIComponent(owner))
    if(owner!==session||seq!==personalSeq||el('access').indeterminate)return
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
        for(const item of group.items){const row=lifeNode(list,'li',item.text);lifeNode(row,'small',memoryOriginText(item.origin))}
      }
    }
    el('profile-info').textContent=profile.allowed
      ?(groups.childElementCount?'来自已确认的记忆，可在下方更正或删除。':'暂无可展示的已确认记忆。')
      :'个人画像来自已确认的记忆。在对话区允许读取长期记忆后可查看。'
    el('profile-groups').replaceChildren(groups)
    el('plan-summary').textContent=plan.summary
    el('plan-steps').replaceChildren(steps)
    renderTodayFocus(plan.focus)
    el('today-project-check').disabled=!profile.allowed||accessPending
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
  if(seq===stateSeq&&!accessPending){
    const wasUnknown=el('access').indeterminate
    if(d.memoryAccessPending){
      pendingAccessView()
    }else{
      setAccessState(d.memoryAccess)
      accessInfo()
      if(wasUnknown)el('metric').textContent=el('access-info').textContent
    }
  }
  el('access').disabled=streaming||switching||taskBusy||el('access').indeterminate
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

// 只接受宿主返回的提议。正文、历史消息和网页片段均不能触发操作。
let toolEpoch=0, disposeToolCard=()=>{}, askFromCard=null, pendingDraft=null, pendingReceipt=null
// 只跨页发布会话的随机轮次号。查询、票据、提议内容均不进入本地存储。
function turnKey(owner){return 'eva.chatTurn.'+owner}
function markTurn(owner){
  try{
    const id=crypto.randomUUID()
    localStorage.setItem(turnKey(owner),id)
    return id
  }catch(_){return null}
}
function sameTurn(owner,id){
  try{return !!id&&localStorage.getItem(turnKey(owner))===id}
  catch(_){return false}
}
let withdrawSearch=null
function clearToolCard(keepDraft=false){
  withdrawSearch=null
  ++toolEpoch
  pendingReceipt=null
  askFromCard=null
  pendingDraft=null
  disposeToolCard(keepDraft===true)
  disposeToolCard=()=>{}
}
window.addEventListener('pagehide',()=>clearToolCard())
window.addEventListener('eva.projectRegistryChanged',clearToolCard)
window.addEventListener('storage',e=>{
  if(!e.key||e.key===turnKey(session)||['eva.activeSession','eva.projectRegistryChanged','eva.accessChanged'].includes(e.key))clearToolCard()
})
el('access').addEventListener('change',()=>clearToolCard())
function chatSources(box,call,current,query,ranked){
  const choices=new Map(), observed=new Set()
  let task=null,busy=false,closed=false,reportEnabled=false
  const live=()=>!closed&&current()
  const pane=lifeNode(box,'div','')
  const status=lifeNode(pane,'p','')
  status.setAttribute('role','status')
  const controls=lifeNode(pane,'div','')
  const button=(parent,label,fn)=>{
    const b=lifeNode(parent,'button',label)
    b.type='button'
    b.onclick=async()=>{
      if(!live()||busy)return
      busy=true
      try{await fn(b)}catch(e){
        if(live())status.textContent='未核实结果。'+e.message
      }finally{busy=false}
    }
    return b
  }
  function close(){
    closed=true
    if(task)call({action:'compare_cancel',id:task}).catch(()=>{})
  }
  async function preview(){
    const r=await call({action:'report_preview',id:task})
    if(!live())return
    if(r.state==='no_matching_origin_excerpt'){
      status.textContent=r.message
      return
    }
    if(r.state!=='preview'||r.writes!==0||!r.nonce)throw Error('没有有效预览。')
    controls.replaceChildren()
    lifeNode(controls,'pre',r.text)
    status.textContent='尚未写入。将新建 Word 文档，位置为 '+r.directory
    const decide=async confirmed=>{
      controls.replaceChildren()
      status.textContent=confirmed?'正在保存并读回文档。':'正在取消。'
      const result=await call({action:'report_decide',id:task,nonce:r.nonce,confirmed})
      if(!live())return
      if(!confirmed&&result.state==='cancelled')status.textContent='已取消，未创建文档。'
      else if(confirmed&&result.state==='saved'&&result.writes===1&&result.path&&/^[a-f0-9]{64}$/i.test(result.sha256)){
        status.textContent='已保存并读回 Word 文档。'+result.path+' · SHA-256 '+result.sha256
        close()
      }else status.textContent='保存状态未核实，请先检查输出目录，避免重复写入。'
    }
    button(controls,'确认新建 Word 文档',()=>decide(true))
    button(controls,'取消保存',()=>decide(false))
  }
  // 复用工作台原站证据核验，不另发网络请求或生成无来源的结论。
  async function reviewOrigins(){
    if(!task||controls.childElementCount)return
    const r=await call({action:'compare_review',id:task})
    if(!live())return
    if(!Array.isArray(r.observations)||!Array.isArray(r.candidate_pairs))throw Error('没有有效原站核对结果。')
    const panel=lifeNode(controls,'div','')
    const done=button(panel,'关闭来源核验',()=>{controls.replaceChildren();status.textContent='已关闭核验，可继续读取其他来源。'})
    lifeNode(panel,'p','已观察 '+r.observations.length+' 页；候选来源对 '+r.candidate_pairs.length+'。不同发布方不等于独立事实来源。')
    for(const o of r.observations){
      lifeNode(panel,'p',o.publisher+' · '+o.url+' · '+o.trust)
      lifeNode(panel,'small','正文 SHA-256 '+o.body_sha256+' · '+o.observed_at)
      if(!o.excerpts.length)lifeNode(panel,'p','暂无匹配摘录，不能作为候选证据。')
      for(const [i,text] of o.excerpts.entries()){
        lifeNode(panel,'blockquote',text)
        lifeNode(panel,'small','摘录 SHA-256 '+o.excerpt_sha256[i])
      }
    }
    const reasons={unknown:'缺少逐页编辑出处',shared_upstream:'共同上游链接或标准编号，不能独立计数',cross_reference:'存在相互引用关系，不能独立计数',distinct_editorial_sources:'不同编辑来源，未发现共同链接（事实独立性仍未核实）'}
    for(const check of r.origin_checks||[]){
      lifeNode(panel,'p',check.urls.join(' / ')+' · '+(reasons[check.status]||'来源独立性未核实'))
      for(const source of check.editorial_sources||[])lifeNode(panel,'small',source)
      if(check.common_standards?.length)lifeNode(panel,'small','共同标准编号 '+check.common_standards.join('、'))
      if(check.shared_link_count)lifeNode(panel,'small','共同链接路径 '+check.shared_link_count+' 个')
    }
    const excluded={same_publisher:'同一发布方',same_body:'正文完全相同',same_excerpt:'摘录完全相同',shared_passage:'命中摘录重合，可能转载',declared_same_canonical:'声明同一 canonical 页面'}
    for(const o of r.exclusions||[])lifeNode(panel,'p','排除：'+(excluded[o.reason]||o.reason)+' · '+o.urls.join(' / '))
    if(!r.review||!r.candidate_pairs.length){
      lifeNode(panel,'p','目前没有可用于双源陈述核验的候选对。可关闭核验后逐页确认其他原站。')
      return
    }
    const pick=lifeNode(lifeNode(panel,'label','比较来源对 '),'select','')
    pick.setAttribute('aria-label','比较来源对')
    lifeNode(pick,'option','请选择两份来源').value=''
    r.candidate_pairs.forEach((urls,i)=>{lifeNode(pick,'option',urls.join(' / ')).value=String(i)})
    const claim=lifeNode(lifeNode(panel,'label','待核陈述 '),'input','')
    claim.setAttribute('aria-label','待核陈述');claim.maxLength=240;claim.placeholder='输入有明确范围的一条陈述'
    lifeNode(panel,'p','确认后只把该陈述与所选两页已观察摘录交给本机模型。不会重新联网或写入文件。')
    const answer=lifeNode(panel,'div','');answer.setAttribute('role','status')
    const confirm=button(panel,'确认比较两页原文',async()=>{
      if(!pick.value||!claim.value.trim())return
      confirm.disabled=pick.disabled=claim.disabled=true
      answer.textContent='正在核对…'
      try{
        const result=await call({action:'compare_claim',id:task,review:r.review,pair:Number(pick.value),claim:claim.value.trim()})
        if(!live()||!answer.isConnected)return
        if(result.writes!==0||result.claim_proven!==false||result.factual_independence_verified!==false||result.publisher_independence_verified!==false||!Array.isArray(result.evidence))throw Error('结果证据未核实。')
        const labels={agree:'两页摘录均'+result.evidence[0]?.label+'该陈述',conflict:'两页摘录对该陈述意见冲突',insufficient:'摘录不足，无法作双源判断'}
        if(!labels[result.verdict])throw Error('未核实比较结果。')
        answer.textContent='模型判断：'+labels[result.verdict]+'。'+(reasons[result.origin_status]||'来源独立性未核实')+'；事实未证实。'
        if(reportEnabled)lifeNode(answer,'p','关闭来源核验后，可预览含本次陈述核验的 Word 报告；保存仍需另行确认。')
        for(const e of result.evidence){
          lifeNode(answer,'p',e.label+' · '+e.url)
          lifeNode(answer,'blockquote',e.excerpt)
          lifeNode(answer,'small','摘录 SHA-256 '+e.sha256+' · 正文 SHA-256 '+e.body_sha256)
        }
      }catch{if(live())answer.textContent='未核实比较结果，请关闭后重新查看来源；未自动重试。'}
    })
    confirm.disabled=true
    pick.onchange=claim.oninput=()=>{confirm.disabled=!pick.value||!claim.value.trim()}
  }
  function add(row,url,id){
    const prepare=async (reason='')=>{
      if(controls.childElementCount){status.textContent='请先处理当前预览。';return}
      if(!task){
        const started=await call({action:'compare_start',term:query})
        task=started.id
        reportEnabled=started.reportEnabled===true
        if(!live()){close();return}
      }
      const t=await call({action:'compare_prepare',id:task,url})
      if(!live())return
      if(t.verify!==true||t.url!==url||t.term!==query)throw Error('原页范围不一致。')
      status.textContent=reason+'确认后将访问 '+url+'，在本机匹配“'+query+'”。'
      button(controls,'确认读取此原页',async()=>{
        controls.replaceChildren()
        const r=await call({action:'direct_read',id:t.id,nonce:t.nonce})
        if(!live())return
        const page=r.pages?.[0]
        if(r.status!=='explicit_url_observed'||r.trust!=='origin_tls'||page?.url!==url)throw Error('无法验证来源。')
        observed.add(url)
        b.remove()
        for(const part of page.passages)lifeNode(row,'blockquote',part.text)
        status.textContent=page.passages.length?'已读原页，摘录内容尚未核实。':'原页没有匹配摘录，可换一个来源。'
        if(!page.passages.length&&observed.size<4){
          const remaining=ranked.map(key=>choices.get(key)).filter(x=>x&&!observed.has(x.url))
          const next=remaining.find(x=>new URL(x.url).hostname!==new URL(url).hostname)||remaining[0]
          if(next){
            await next.prepare('本页未命中。已按标题匹配选出另一候选，尚未访问。')
            return
          }
        }
        if(!pane.querySelector('[data-origin-review]'))button(pane,'查看多源核验',reviewOrigins).dataset.originReview='true'
        if(page.passages.length&&!reportEnabled)status.textContent+=' 本机未开启报告输出。'
        if(reportEnabled&&page.passages.length&&!pane.querySelector('[data-report]')){
          button(pane,'预览原页摘录报告',async()=>{if(!controls.childElementCount)await preview()}).dataset.report='preview'
        }
      })
      button(controls,'取消读取',async()=>{
        const cancelled=await call({action:'cancel',id:t.id})
        if(!live()||!cancelled.cancelled)return
        controls.replaceChildren()
        status.textContent='已取消读取。'
      })
    }
    const b=button(row,'核对原页',()=>prepare())
    choices.set(id,{url,prepare})
  }
  return {add,close}
}
function citationPlan(box,offer,refs,current,call,save,note,setCleanup){
  const start=lifeNode(box,'button','根据引用安排待办')
  start.type='button'
  start.onclick=()=>{
    if(!current()||save?.disabled)return
    start.remove()
    save?.remove()
    note.textContent='引用仅供参考。请填写自己的安排，预览后再决定是否加入日程。'
    const panel=lifeNode(box,'div','')
    function field(name,type,value=''){
      const node=lifeNode(lifeNode(panel,'label',name+' '),'input','')
      node.type=type
      node.value=value
      node.setAttribute('aria-label',name)
      return node
    }
    const title=field('计划名称','text')
    const day=field('开始日期','date')
    const clock=field('北京时间','time')
    const gap=field('间隔天数','number','1')
    gap.min='1';gap.max='30'
    const steps=lifeNode(panel,'textarea','')
    steps.placeholder='每行一项待办，最多 12 项'
    steps.setAttribute('aria-label','计划步骤')
    const run=lifeNode(box,'button','预览引用计划')
    run.type='button'
    run.onclick=async()=>{
      if(!current()||run.disabled)return
      const names=steps.value.split(/\r?\n/).map(x=>x.trim()).filter(Boolean)
      const spec={action:'preview',title:title.value.trim(),start:day.value,clock:clock.value,
        interval:Number(gap.value),count:names.length,steps:names}
      if(!spec.title||!spec.start||!spec.clock||!gap.checkValidity()||!spec.interval||!names.length||names.length>12){
        note.textContent='请核对名称、日期、时间、间隔和步骤。'
        return
      }
      run.disabled=true
      try{
        const r=await call({action:'evidence_plan',offer,refs,spec})
        if(!current())return
        if(!r.nonce||r.writes!==0||r.items?.length!==names.length||!r.sources?.length)throw Error()
        const decide=confirmed=>call({action:'evidence_decide',offer,nonce:r.nonce,confirmed})
        setCleanup(()=>decide(false).catch(()=>{}))
        panel.replaceChildren()
        note.textContent='项目 '+r.projectName+' · 以下待办尚未添加（北京时间）'
        for(const src of r.sources){
          const scope=r.comparison?' · 文件 ID '+src.fileId+' · '+(src.sheet??'CSV')+
            ' · 行 '+src.firstRow+'–'+src.lastRow+' · 键列 '+src.keyColumn+' · 数值列 '+src.valueColumn:''
          lifeNode(panel,'small',src.file+' · SHA-256 '+src.sha256+scope)
        }
        if(r.comparison)for(const pair of r.comparison.pairs){
          const why={ambiguous_key:'键重复',unmatched_key:'单侧缺失',missing_or_nontext_key:'缺少文本键'}
          const value=pair.delta!=null?pair.right+' − '+pair.left+' = '+pair.delta:(why[pair.state]||'无法核实数值')
          lifeNode(panel,'p','计划依据 第 '+pair.index+' 对 · '+(pair.key??'缺少文本键')+' · '+value+
            ' · 左行 '+(pair.leftRows.join(', ')||'无')+' · 右行 '+(pair.rightRows.join(', ')||'无'))
        }
        for(const item of r.items)lifeNode(panel,'p',beijing(item.due)+' · '+item.title+(item.conflict?' · 时间有冲突':''))
        const abort=lifeNode(box,'button','取消计划')
        abort.type='button'
        const finish=async confirmed=>{
          if(!current()||run.disabled)return
          run.disabled=abort.disabled=true
          setCleanup(null)
          try{
            const done=await decide(confirmed)
            if(!current())return
            if(confirmed){
              if(done.writes!==1||done.tasksCreated!==names.length||!done.id)throw Error()
              note.textContent='已创建目标 #'+done.id+'，添加 '+done.tasksCreated+' 项待办。'
              refresh(false).catch(()=>notify('请刷新日程核对。'))
            }else{
              if(done.state!=='cancelled'||done.writes!==0)throw Error()
              note.textContent='已取消计划，未添加待办。'
            }
          }catch{if(current())note.textContent='未核实处理结果，请检查日程，未自动重试。'}
          run.remove();abort.remove()
        }
        abort.onclick=()=>finish(false)
        run.textContent='确认加入日程'
        run.onclick=()=>finish(true)
        run.disabled=false
      }catch{if(current())note.textContent='未获得计划预览，请核对日期和资料授权后重新发起。'}
    }
  }
  return start
}
function compareCard(box,p,current,call){
  const status=lifeNode(box,'p','只读比较 · '+p.query)
  status.setAttribute('role','status')
  const body=lifeNode(box,'div','')
  const run=lifeNode(box,'button','选择登记表格')
  const cancel=lifeNode(box,'button','取消')
  run.type=cancel.type='button'
  cancel.onclick=()=>{if(current())clearToolCard()}
  let id,readScope,format,reportNonce,cleanupGoal
  const release=()=>{
    cleanupGoal?.();cleanupGoal=null
    if(reportNonce)call({reportNonce,confirmed:false},'/api/chat/compare').catch(()=>{})
    reportNonce=null
    if(id)call({requestId:id,confirmed:false},'/api/chat/compare').catch(()=>{})
    id=null
  }
  function form(files){
    function field(parent,name,options){
      const label=lifeNode(parent,'label',name+' ')
      const control=lifeNode(label,options?'select':'input','')
      control.setAttribute('aria-label',name)
      if(options){
        lifeNode(control,'option','请选择').value=''
        for(const [value,text] of options)lifeNode(control,'option',text).value=value
      }
      return control
    }
    const mode=field(body,'对齐方式',[['explicit_position','按行位置'],['explicit_text_key','按文本键'],['explicit_key_sum','按文本键分组求和']])
    const metric=field(body,'指标'),unit=field(body,'单位')
    function source(side){
      const group=lifeNode(body,'fieldset','')
      lifeNode(group,'legend',side+'表 · 行列从 1 开始')
      const file=field(group,side+'文件',files.map(f=>[f.fileId,f.file]))
      const sheet=field(group,side+'工作表')
      const cols=['键列','数值列','起始行','结束行'].map(name=>field(group,side+name))
      for(const c of cols){c.type='number';c.min='1'}
      sheet.disabled=true
      file.onchange=()=>{sheet.disabled=!/\.xlsx$/i.test(files.find(f=>f.fileId===file.value)?.file||'')}
      mode.addEventListener('change',()=>{cols[0].disabled=mode.value==='explicit_position'})
      return ()=>{
        const selected=files.find(f=>f.fileId===file.value)
        const [keyColumn,valueColumn,firstRow,lastRow]=cols.map(c=>Number(c.value))
        if(!selected||(!sheet.disabled&&!sheet.value.trim())||lastRow<firstRow||
           cols.some(c=>!c.disabled&&(!Number.isInteger(+c.value)||+c.value<1))||
           (!cols[0].disabled&&keyColumn===valueColumn))throw Error('请核对'+side+'表的文件、工作表及行列。')
        const value={fileId:selected.fileId,sha256:selected.sha256,sheet:sheet.disabled?null:sheet.value.trim(),valueColumn,firstRow,lastRow}
        if(!cols[0].disabled)value.keyColumn=keyColumn
        return value
      }
    }
    const left=source('左'),right=source('右')
    return ()=>{
      if(!mode.value||!metric.value.trim()||!unit.value.trim())throw Error('请选择对齐方式并填写指标和单位。')
      const scope={alignment:mode.value,metric:metric.value.trim(),unit:unit.value.trim(),left:left(),right:right()}
      if(scope.left.fileId===scope.right.fileId)throw Error('请选择两个不同文件。')
      return scope
    }
  }
  run.onclick=async()=>{
    if(run.disabled||!current())return
    run.disabled=true
    try{
      if(!readScope){
        const catalog=await call({action:'kb_sources'},'/api/projects')
        if(!current())return
        const files=catalog.files.filter(f=>/\.(csv|xlsx)$/i.test(f.file))
        if(files.length<2)throw Error('当前项目需登记至少两份 CSV 或 XLSX 表格。')
        readScope=form(files)
        run.textContent='核对比较范围'
      }else if(!id){
        const scope=readScope()
        for(const c of body.querySelectorAll('input,select'))c.disabled=true
        pendingDraft=null
        const r=await call({...scope,tool:p.tool,draftToken:p.draftToken,query:p.query},'/api/chat/prepare')
        id=r.requestId
        if(!current()){release();return}
        if(!id||r.state!=='await_consent'||r.alignment!==scope.alignment||r.writes!==0)throw Error('未核实比较范围。')
        status.textContent=r.left.file+' 与 '+r.right.file+' · '+r.note
        if(r.reportEnabled||r.goalEnabled||r.analysisEnabled){
          format=lifeNode(lifeNode(body,'label','比较后预览报告 '),'select','')
          format.setAttribute('aria-label','报告格式')
          const outputs=[['','仅比较']]
          if(r.reportEnabled)outputs.push(['docx','Word'],['xlsx','Excel'])
          if(r.goalEnabled)outputs.push(['goal','选择差异安排待办'])
          if(r.analysisEnabled)outputs.push(['analysis','比较后继续分析'])
          for(const [key,name] of outputs){
            lifeNode(format,'option',name).value=key
          }
        }
        run.textContent='确认只读比较'
      }else{
        const requestId=id
        id=null
        run.remove()
        if(format)format.disabled=true
        const goal=format?.value==='goal', analysis=format?.value==='analysis'
        const compare=data=>call(data,'/api/chat/compare')
        const r=await compare({requestId,confirmed:true,...(goal?{goalPlan:true}:analysis?{analyze:true}:{format:format?.value||undefined})})
        const analysisOffer=r.analysisOffer
        if(analysisOffer)cleanupGoal=()=>compare({action:'analysis_cancel',analysisOffer}).catch(()=>{})
        const goalOffer=r.goalOffer?.id
        if(goalOffer)cleanupGoal=()=>compare({action:'goal_cancel',goalOffer}).catch(()=>{})
        reportNonce=r.report?.nonce
        if(!current()){release();return}
        if(r.state!=='literal_comparison'||r.writes!==0||!Array.isArray(r.pairs))throw Error('未核实比较结果。')
        status.textContent=r.metric+' · 右表减左表，单位由你指定为 '+r.unit+'，未自动核验。'
        body.replaceChildren()
        r.pairs.forEach((pair,index)=>{
          const key=pair.key??('第 '+(index+1)+' 对')
          const why={ambiguous_key:'键重复',unmatched_key:'单侧缺失',missing_or_nontext_key:'缺少文本键'}
          lifeNode(body,'p',key+' · '+(pair.delta!=null?pair.right+' − '+pair.left+' = '+pair.delta:(why[pair.state]||'无法核实数值')))
        })
        if(analysisOffer){
          const q=lifeNode(body,'input','')
          q.setAttribute('aria-label','继续分析问题');q.placeholder='例如：哪些项目减少？'
          const ask=lifeNode(body,'button','核对分析范围');ask.type='button'
          const note=lifeNode(body,'p','只分析已确认结果，不读取其他文件。')
          ask.onclick=async()=>{
            if(!current()||ask.disabled||!q.value.trim())return
            ask.disabled=true;q.disabled=true
            try{
              const p=await compare({action:'analysis_preview',analysisOffer,question:q.value.trim()})
              if(!current())return
              if(p.state==='unsupported'){note.textContent='该问题超出已比较结果的支持范围。';return}
              if(p.state!=='await_confirmation'||!p.nonce||p.writes!==0)throw Error()
              note.textContent=p.label+' · '+p.note
              ask.textContent='确认只读分析';ask.disabled=false
              ask.onclick=async()=>{
                if(!current()||ask.disabled)return
                ask.disabled=true
                try{
                  const a=await compare({action:'analysis_decide',analysisOffer,nonce:p.nonce,confirmed:true})
                  if(!current())return
                  if(a.state!=='literal_analysis'||a.writes!==0||a.unitVerified!==false)throw Error()
                  note.textContent='已核算 · 单位由你指定为 '+a.unit+'；不能比较项 '+a.counts.uncomparable+' 项 · 可比较净差 '+a.totals.netComparable
                  for(const [kind,rows] of Object.entries(a.rows)){
                    const names={increases:'增加',decreases:'减少',unchanged:'未变化',uncomparable:'不能比较'}
                    lifeNode(body,'p',names[kind]+' '+rows.length+' 项'+(a.totals[kind]!=null?' · 合计 '+a.totals[kind]:''))
                    for(const row of rows)lifeNode(body,'p',(row.key??'第 '+row.index+' 对')+' · '+(row.delta!=null?row.delta:row.state)+' · 左行 '+(row.leftRows??row.leftRow??'—')+' / 右行 '+(row.rightRows??row.rightRow??'—'))
                  }
                }catch{if(current())note.textContent='分析未核实，请重新比较。'}
              }
            }catch{if(current())note.textContent='未取得有效分析范围，请重新比较。'}
          }
        }
        if(goalOffer){
          const selected=[]
          const note=lifeNode(body,'p','请勾选 1 至 3 项差异作为计划依据。')
          for(const item of r.goalOffer.choices){
            const row=lifeNode(body,'label','第 '+item.index+' 对 · '+(item.key??'缺少文本键'))
            const check=lifeNode(row,'input','')
            check.type='checkbox'
            selected.push([item.index,check])
          }
          const adapter=async data=>{
            if(data.action==='evidence_decide')return compare({action:'goal_decide',goalOffer,nonce:data.nonce,confirmed:data.confirmed})
            const indices=selected.filter(([,node])=>node.checked).map(([index])=>index)
            const result=await compare({action:'goal_preview',goalOffer,indices,spec:data.spec})
            return {...result,sources:result.comparison.sources}
          }
          const start=citationPlan(body,goalOffer,[],current,adapter,null,note,fn=>{cleanupGoal=fn})
          start.disabled=true
          start.addEventListener('click',()=>{for(const [,node] of selected)node.disabled=true})
          for(const [,node] of selected)node.onchange=()=>{
            const count=selected.filter(([,n])=>n.checked).length
            start.disabled=count<1||count>3
          }
        }else if(goal)lifeNode(body,'p','没有可用于计划的差异。')
        if(reportNonce&&r.report.format===format?.value){
          lifeNode(body,'pre',r.report.text)
          const note=lifeNode(body,'p','仅预览，尚未写入 · '+r.report.directory)
          const save=lifeNode(body,'button','确认保存比较报告')
          save.type='button'
          save.onclick=async()=>{
            if(!current()||!reportNonce||save.disabled)return
            save.disabled=true
            const nonce=reportNonce
            reportNonce=null
            try{
              const receipt=await call({reportNonce:nonce,confirmed:true},'/api/chat/compare')
              if(!current())return
              if(receipt.state!=='saved'||receipt.writes!==1||!receipt.path||!/^[a-f0-9]{64}$/i.test(receipt.sha256))throw Error()
              note.textContent='已保存并读回比较报告 · '+receipt.path+' · SHA-256 '+receipt.sha256
              save.remove()
            }catch{if(current())note.textContent='保存结果未核实，请检查目录，未自动重试。'}
          }
        }
        cancel.textContent='关闭'
      }
    }catch(e){
      if(current()){
        status.textContent=e.message
        if(id||body.querySelector('select:disabled')){release();run.remove();cancel.textContent='关闭'}
      }
    }finally{run.disabled=false}
  }
  return release
}
// 用户明确申请本机文件选择；完成后可另外确认只读刚创建的同一副本。
function fileWorkbenchCard(box,p,owner,current,call){
  const status=lifeNode(box,'p','本机文件操作：'+p.query+'。仅申请选择，不自动操作文件。')
  status.setAttribute('role','status')
  const body=lifeNode(box,'div','')
  const start=lifeNode(box,'button','打开本机文件工作台'), close=lifeNode(box,'button','取消')
  start.type=close.type='button'
  let task=null,phase='new',pending=null,pendingAction='artifact_decide',closed=false
  const api='/api/agent/file-copy'
  const request=data=>call(data,api)
  const live=()=>!closed&&current()
  function release(){
    closed=true
    const data=task&&pending?{action:pendingAction,id:task,nonce:pending,confirmed:false}:
      task&&phase==='await_native'?{action:'cancel',id:task}:null
    if(data)fetch(api,{method:'POST',keepalive:true,redirect:'error',headers:{'Content-Type':'application/json'},body:JSON.stringify({...data,session:owner})}).catch(()=>{})
    pending=null
  }
  close.onclick=()=>{if(live())clearToolCard()}
  function offerRead(){
    const first=lifeNode(lifeNode(body,'label','起始行/段 '),'input','')
    first.type='number';first.min='1';first.max='1024';first.value='1'
    const count=lifeNode(lifeNode(body,'label','读取数量（最多8）'),'input','')
    count.type='number';count.min='1';count.max='8';count.value='4'
    const preview=lifeNode(body,'button','预览读取刚生成的副本');preview.type='button'
    preview.onclick=async()=>{
      if(!live()||preview.disabled)return
      if(!first.checkValidity()||!count.checkValidity()||!Number.isInteger(+first.value)||!Number.isInteger(+count.value))return
      preview.disabled=first.disabled=count.disabled=true
      try{
        const r=await request({action:'artifact_prepare',id:task,first:+first.value,count:+count.value})
        if(!live()){if(r.nonce)request({action:'artifact_decide',id:task,nonce:r.nonce,confirmed:false}).catch(()=>{});return}
        if(r.state!=='await_confirmation'||!r.nonce||r.writes!==0||r.registered!==false)throw Error('未取得可信读取预览。')
        pending=r.nonce;pendingAction='artifact_decide'
        lifeNode(body,'p','只读取 '+r.file+' · SHA-256 '+r.sha256+' · 第 '+r.first+' 起 '+r.count+' 行/段，不自动登记。')
        const yes=lifeNode(body,'button','确认只读此副本'),no=lifeNode(body,'button','取消读取');yes.type=no.type='button'
        const decide=async confirmed=>{
          if(!live()||!pending||yes.disabled)return
          yes.disabled=no.disabled=true
          const nonce=pending;pending=null
          try{
            const out=await request({action:'artifact_decide',id:task,nonce,confirmed})
            if(!live())return
            if(!confirmed){status.textContent='已取消后续读取，原已创建的副本不变。';return}
            if(out.state!=='literal_copy_readback'||out.writes!==0||out.registered!==false||out.sha256!==r.sha256||!Array.isArray(out.observations))throw Error('未核实读取结果。')
            status.textContent='已核验生成副本版本并读取明确范围，未登记、未写入。'
            for(const item of out.observations){lifeNode(body,'p',(item.locator==='line'?'第 '+item.number+' 行':'第 '+item.number+' 段')+' · '+out.file);lifeNode(body,'blockquote',item.quote);lifeNode(body,'small','摘录 SHA-256 '+item.sha256+(item.truncated?' · 已截断':''))}
            offerReport()
          }catch(e){if(live())status.textContent='读取范围已失效或未核实：'+e.message}
        }
        yes.onclick=()=>decide(true);no.onclick=()=>decide(false)
      }catch(e){if(live())status.textContent='未获得读取预览：'+e.message}
    }
  }
  function offerReport(){
    const button=lifeNode(body,'button','预览选段整理报告（Word）');button.type='button'
    button.onclick=async()=>{
      if(!live()||button.disabled)return
      button.disabled=true
      try{
        const r=await request({action:'artifact_report_prepare',id:task})
        if(!live()){if(r.nonce)request({action:'artifact_report_decide',id:task,nonce:r.nonce,confirmed:false}).catch(()=>{});return}
        if(r.state!=='await_confirmation'||!r.nonce||r.writes!==0||r.registered!==false)throw Error('未取得可信报告预览。')
        pending=r.nonce;pendingAction='artifact_report_decide'
        lifeNode(body,'pre',r.text)
        lifeNode(body,'small','Word SHA-256 '+r.docxSha256+' · 尚未保存')
        const yes=lifeNode(body,'button','确认保存Word报告'),no=lifeNode(body,'button','取消报告');yes.type=no.type='button'
        const decide=async confirmed=>{
          if(!live()||!pending||yes.disabled)return
          yes.disabled=no.disabled=true
          const nonce=pending;pending=null
          try{
            const out=await request({action:'artifact_report_decide',id:task,nonce,confirmed})
            if(!live())return
            if(!confirmed){status.textContent='已取消报告，未保存新文件。';return}
            if(out.state!=='saved'||out.writes!==1||out.readbackVerified!==true||out.sha256!==r.docxSha256||out.registered!==false)throw Error('保存结果未核实，不自动重试。')
            status.textContent='已保存并核验Word报告 · SHA-256 '+out.sha256
            const link=lifeNode(body,'a','下载已核验Word报告');link.download=out.filename;link.href='data:application/vnd.openxmlformats-officedocument.wordprocessingml.document;base64,'+out.docxBase64
          }catch(e){if(live())status.textContent='报告未核实或授权失效：'+e.message}
        }
        yes.onclick=()=>decide(true);no.onclick=()=>decide(false)
      }catch(e){if(live())status.textContent='未获得报告预览：'+e.message}
    }
  }
  async function poll(){
    if(!live()||phase!=='await_native')return
    try{
      const r=await request({action:'status',id:task})
      if(!live())return
      if(r.state==='await_native'){setTimeout(poll,500);return}
      phase=r.state;close.textContent='关闭'
      if(r.state==='copied'&&r.writes===1&&/^[a-f0-9]{64}$/i.test(r.sha256)){
        status.textContent='已创建并核对新副本 · SHA-256 '+r.sha256
        if(r.artifactAvailable===true)offerRead()
      }else if(['renamed','rename_undone','copy_undone'].includes(r.state)&&r.writes===1)status.textContent='本机文件操作已核对 · SHA-256 '+r.sha256
      else if(r.state==='cancelled'&&r.writes===0)status.textContent='已取消，未写入。'
      else status.textContent='状态未核实，不自动重试。'
    }catch(e){if(live()){phase='unknown';status.textContent='状态未核实：'+e.message}}
  }
  start.onclick=async()=>{
    if(!live()||start.disabled)return
    start.disabled=true
    try{
      const r=await call({tool:p.tool,draftToken:p.draftToken,query:p.query},'/api/chat/prepare')
      task=r.id;phase=r.state
      if(!live()){if(task)request({action:'cancel',id:task}).catch(()=>{});return}
      if(r.state!=='await_native'||r.writes!==0||!task)throw Error('未核实本机选择任务。')
      status.textContent='请在本机选择器中选择并确认文件、操作，尚未写入。'
      poll()
    }catch(e){if(live())status.textContent=e.message}
  }
  return release
}
function showToolCard(p,owner,turn){
  const contract=p.contract
  if(!contract||!['public','project','agenda','review','week','reminder','file_workbench'].includes(contract.adapter))return
  const web=contract.adapter==='public', kb=contract.adapter==='project'
  const week=contract.adapter==='week', reminder=contract.adapter==='reminder'
  const agenda=contract.adapter==='agenda', schema=contract.input_schema
  clearToolCard()
  const box=lifeNode(el('chat'),'section','')
  box.className='line assistant'
  const epoch=toolEpoch
  const current=()=>epoch===toolEpoch&&box.isConnected&&session===owner&&!switching&&sameTurn(owner,turn)
  pendingDraft=()=>current()?p.draftToken:undefined
  const api=web?'/api/agent/research-desk':kb?'/api/agent/project-preview':reminder?'/api/chat/reminder':'/api/chat/agenda'
  const call=async (data,path=api)=>{
    const signal=AbortSignal.timeout(contract.timeout*1000)
    try{
      const response=await fetch(path,{method:'POST',redirect:'error',signal,
        headers:{'Content-Type':'application/json'},body:JSON.stringify({...data,session:owner})})
      const result=await response.json()
      if(!response.ok)throw Error(result.error||'请求失败。')
      return result
    }catch(error){
      if(signal.aborted)throw Error('等待回执超时，执行状态未知，请先核对。')
      throw error
    }
  }
  let ticket=null, approvedQuery=null
  function release(){
    const t=ticket
    ticket=null
    if(t)fetch(api,{method:'POST',keepalive:true,redirect:'error',
      headers:{'Content-Type':'application/json'},
      body:JSON.stringify(web?{session:owner,action:'cancel',id:t}:{session:owner,action:'revoke',requestId:t})
    }).catch(()=>{})
  }
  let confirmedReceipt,sources,releaseComparison,dropCitation,agendaReceipt,completionNonce
  const discardCard=data=>fetch('/api/chat/discard',{method:'POST',keepalive:true,redirect:'error',
    headers:{'Content-Type':'application/json'},body:JSON.stringify({session:owner,...data})
  }).catch(()=>{})
  disposeToolCard=keep=>{
    dropCitation?.()
    if(agendaReceipt)call({action:'cancel',receiptToken:agendaReceipt},'/api/chat/agenda-followup').catch(()=>{})
    agendaReceipt=null
    if(completionNonce)call({action:'cancel',nonce:completionNonce},'/api/chat/task-complete').catch(()=>{})
    completionNonce=null
    releaseComparison?.()
    sources?.close()
    if(!keep){
      if(confirmedReceipt)discardCard({receiptToken:confirmedReceipt})
      else if(p.draftToken)discardCard({draftToken:p.draftToken})
    }
    release()
    box.remove()
  }
  if(p.tool==='project.compare_values'){
    releaseComparison=compareCard(box,p,current,call)
    return
  }
  if(p.tool==='project.file_workbench'){
    releaseComparison=fileWorkbenchCard(box,p,owner,current,call)
    return
  }
  const msg=lifeNode(box,'p',web?'仅向 Bing 发送核对后的公开词，请移除私人信息。':
    reminder?'申请时间 · '+p.reminder.when+'（'+p.reminder.weekday+'，北京时间） · '+p.reminder.title+'。仅提醒一次，确认后添加到本机待办。':
    kb?'在已登记项目中检索。':week?'下周复习 · '+p.dateLabel+'，先核对三个时段，不创建待办。':agenda?'范围为'+p.dateLabel+'（北京时间）。'+(p.tool==='tasks.list'?'只展示尚未到期的单次定时待办；为后续冲突核对固定本机周期提醒摘要，不展示周期正文。':'只读单次待办及相同时段的周期提醒，核对单次待办的冲突，不自动改期。'):'只读复盘 '+p.dateLabel+' 的日程与目标，不修改安排。')
  const input=lifeNode(box,'input','')
  input.hidden=!web&&!kb
  input.setAttribute('aria-label',p.permission)
  input.maxLength=schema.maxLength*2
  input.value=p.query
  const run=lifeNode(box,'button',web||kb?'核对范围':reminder?'确认添加提醒':week?'打开复习时段':agenda?'同意读取'+p.query+'的待办':'同意只读复盘')
  const edit=lifeNode(box,'button','修改范围')
  edit.hidden=true
  edit.type='button'
  edit.onclick=async()=>{
    if(!current()||!ticket||run.disabled)return
    run.disabled=true
    edit.hidden=true
    withdrawSearch=null
    const old=ticket
    ticket=null
    approvedQuery=null
    try{
      const r=await call(web?{action:'cancel',id:old}:{action:'revoke',requestId:old})
      if(!current())return
      if(web?r.cancelled!==true:r.state!=='revoked')throw Error()
      msg.textContent='旧请求已撤销，修改后请重新核对。'
      run.textContent='核对范围'
      input.disabled=run.disabled=false
      input.focus()
    }catch(_){
      if(current()){
        msg.textContent='未能核实旧请求的状态，已停止。请重新提问。'
        run.remove()
        pendingDraft=null
      }
    }
  }
  input.oninput=()=>{if(current())pendingDraft=null}
  const cancel=lifeNode(box,'button','取消')
  run.type=cancel.type='button'
  cancel.onclick=()=>{if(current())clearToolCard()}
  run.onclick=async()=>{
    if(!current()||run.disabled||streaming||switching)return
    run.disabled=true
    input.disabled=true
    const query=web?input.value.trim().replace(/\s+/g,' '):input.value.trim()
    try{
      if((web||kb)&&!ticket){
        const length=Array.from(query).length
        if(length<schema.minLength||length>schema.maxLength||(web&&query.includes('://'))){
          msg.textContent=web?'请输入 2–100 字公开关键词，不含网址。':'请输入 1–80 字项目检索词。'
          run.disabled=input.disabled=false
          return
        }
        input.value=query
        const original=pendingDraft?.()===p.draftToken&&p.draftToken&&query===p.query
        const r=original
          ?await call({tool:p.tool,draftToken:p.draftToken,query},'/api/chat/prepare')
          :await call(web?{action:'prepare',query}:{action:'prepare_kb',question:query})
        pendingDraft=null
        ticket=web?r.id:r.requestId
        if(!current()){release();return}
        if(!ticket||(web?r.query!==query:r.state!=='await_consent'))throw Error(r.note||'未取得匹配的读取范围。')
        approvedQuery=query
        if(web)withdrawSearch=async()=>{
          if(!current()||!ticket||run.disabled)return
          run.disabled=true
          const r=await call({action:'revise_search',id:ticket})
          if(!current())return
          ticket=null
          if(!r.cancelled||!r.draftToken)throw Error('未能撤销搜索请求。')
          return r.draftToken
        }
        edit.hidden=false
        msg.textContent=web?'确认向 Bing 发送「'+query+'」？不会自动打开网页。':r.note+' · '+query
        run.textContent=web?'确认搜索':'同意本次读取'
        run.disabled=false
        return
      }
      withdrawSearch=null
      const id=ticket
      edit.hidden=true
      pendingDraft=null
      if(id&&approvedQuery!==query)throw Error('查询内容已变化，请重新发起。')
      if(reminder){
        cancel.textContent='关闭'
        const r=await call({action:'confirm',query:p.query,draftToken:p.draftToken})
        confirmedReceipt=r.receiptToken
        if(!current()){
          if(confirmedReceipt)discardCard({receiptToken:confirmedReceipt})
          return
        }
        if(!Number.isSafeInteger(r.id)||!((r.state==='created'&&r.writes===1)||(r.state==='already_exists'&&r.writes===0)))
          throw Error('未核对写入状态，请刷新待办。')
        if(typeof r.when!=='string'||!/^\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}$/.test(r.when)||
           r.when.slice(0,16)!==p.reminder.when.slice(0,16)||(r.writes&&r.when!==p.reminder.when))
          throw Error('无法核对实际提醒时间，请刷新待办。')
        pendingReceipt=()=>current()?r.receiptToken:undefined
        msg.textContent=(r.writes?'已添加提醒':'同一分钟已有相同提醒，未重复添加')+' #'+r.id+' · 实际时间 '+r.when+'（北京时间） · '+p.reminder.title
        await refresh(false).catch(()=>notify('请刷新待办核对。'))
        return
      }
      msg.textContent='正在读取，关闭卡片无法撤回已发出的请求。'
      cancel.textContent='关闭'
      const r=await call(web?{action:'search',id,query}:kb?{action:'confirm',requestId:id}:
        {tool:p.tool,draftToken:p.draftToken,scope:p.query})
      if(kb&&r.excerptOffer)call({action:'excerpt_cancel',offer:r.excerptOffer}).catch(()=>{})
      if(!current())return
      if(!contract.output_schema.required.every(key=>Object.hasOwn(r,key)))throw Error('回执字段不完整。')
      if(web){
        if(r.queries?.length!==1||r.queries[0]!==approvedQuery||!Object.hasOwn(r.search_receipts||{},approvedQuery))throw Error('未获得对应的搜索回执。')
        function showHits(r,query){
          let count=0
          if(Array.from(query).length<=60)sources=chatSources(box,call,current,query,
            r.title_match_hint?.query===query?r.title_match_hint.candidate_ids:[])
          for(const hit of r.hits||[]){
            let url
            try{url=new URL(hit.url)}catch{continue}
            if(url.protocol!=='https:'||url.username||url.password||!hit.seen_queries?.includes(query)&&hit.query!==query)continue
            count++
            const row=lifeNode(box,'p','')
            const a=lifeNode(row,'a',count+'. '+(hit.title||url.hostname))
            a.href=url.href;a.target='_blank';a.rel='noopener noreferrer'
            lifeNode(row,'small',' · '+url.hostname)
            const cue=hit.title_overlap?.find(o=>o.query===query&&o.title===hit.title)
            if(cue?.query_terms>0&&Number.isInteger(cue.matched_terms)){
              lifeNode(row,'small',' · 标题匹配 '+cue.matched_terms+'/'+cue.query_terms+' 个检索词片段，正文未核实')
            }
            sources?.add(row,hit.url,hit.id)
          }
          return count
        }
        const count=showHits(r,query)
        msg.textContent=count?'Bing 返回 '+count+' 条可展示链接，尚未核验原页。':'未找到可展示结果，未切换搜索引擎。'
        const refine=lifeNode(box,'button','换一组公开检索词')
        refine.type='button'
        refine.onclick=()=>{
          if(!current()||!ticket||refine.disabled)return
          refine.disabled=true
          const field=lifeNode(box,'input','')
          field.value=query
          field.maxLength=100
          field.setAttribute('aria-label','新的公开检索词')
          field.select()
          const review=lifeNode(box,'button','预览新检索词')
          review.type='button'
          const note=lifeNode(box,'p','仅填写可公开的关键词，确认前不会发送。')
          let preview
          review.onclick=async()=>{
            if(!current()||!ticket||review.disabled)return
            const q=field.value.trim().replace(/\s+/g,' ')
            if(!preview&&(q===query||Array.from(q).length<2||q.includes('://'))){
              note.textContent='请填写不同的公开检索词，不含网址。'
              return
            }
            review.disabled=field.disabled=true
            askFromCard=null
            try{
              if(!preview){
                preview=await call({action:'followup_prepare',id:ticket,query:q})
                if(!current())return
                if(preview.query!==q||preview.engine!=='Bing'||!preview.nonce)throw Error('范围未核实。')
                note.textContent='仅向 Bing 发送「'+q+'」，不会自动读取原页。'
                review.textContent='确认补充搜索'
                review.disabled=false
                return
              }
              if(q!==preview.query)throw Error('内容已变化。')
              const next=await call({action:'followup',id:ticket,nonce:preview.nonce})
              if(!current())return
              if(next.queries?.length!==2||next.queries[0]!==query||next.queries[1]!==q||
                !Object.hasOwn(next.search_receipts||{},q))throw Error('未核实补充搜索回执。')
              sources?.close()
              note.textContent='补充搜索「'+q+'」返回 '+showHits(next,q)+' 条可展示链接，正文未核实。'
              if(next.discovery_progress?.state==='no_new_candidate_urls'){
                note.textContent+=' 没有新增链接，重复结果不能作为独立证据。'
              }
              release()
            }catch(e){
              if(current()){note.textContent=e.message+' 未自动重试。';release()}
            }
          }
        }
        if(!count)askFromCard=()=>false
        if(count){
          const label=lifeNode(box,'label','')
          const check=lifeNode(label,'input','')
          check.type='checkbox'
          label.append('下条消息仅追问前 '+Math.min(count,10)+' 条标题（临时，不联网、不保存）')
          askFromCard=text=>{
            if(!current()||!check.checked||!ticket)return false
            refine.disabled=true
            check.disabled=true
            askFromCard=null
            const field=el('query')
            field.value=''
            lifeNode(box,'p','追问 · '+text)
            const reply=lifeNode(box,'p','正在本机分析标题，关闭即可放弃结果。')
            call({action:'ask_titles',id:ticket,question:text}).then(result=>{
              if(!current())return
              if(result.state!=='titles_only'||result.writes!==0||!result.text)throw Error('没有可展示的回答。')
              reply.textContent='仅依据标题，未核验原页 · '+result.text
            }).catch(e=>{
              if(current())reply.textContent='未完成标题追问。'+e.message
            }).finally(()=>{
              ticket=null
              if(current())el('chat').scrollTop=el('chat').scrollHeight
            })
            return true
          }
        }
      }else if(kb){
        if(r.completion!=='registered_project_kb_search')throw Error(r.note||'未取得项目原文。')
        const d=r.observations.find(o=>o.tool===p.tool).data
        msg.textContent=d.items.length?'以下仅为匹配片段，可能截断、分散或存在冲突，请核对原件。':'无完整匹配。'
        for(const item of d.items)lifeNode(box,'p',item.file+' · '+item.ref+' · '+item.quote)
        ticket=null // one-shot read already consumed
        if(d.items.some(a=>d.items.some(b=>a.file_id!==b.file_id&&a.file!==b.file))){
          const panel=lifeNode(box,'div','')
          lifeNode(panel,'p','可选择两份文件的原文对照一条陈述，不自动解决已有冲突。')
          const select=(name)=>{
            const node=lifeNode(lifeNode(panel,'label',name+' '),'select','')
            node.setAttribute('aria-label',name)
            lifeNode(node,'option','请选择已展示片段').value=''
            d.items.forEach((item,i)=>{lifeNode(node,'option',item.file+' · '+item.quote.slice(0,90)).value=String(i)})
            return node
          }
          const left=select('左侧项目片段'),right=select('右侧项目片段')
          const claim=lifeNode(panel,'input','');claim.setAttribute('aria-label','待核项目陈述');claim.maxLength=240
          const go=lifeNode(panel,'button','预览项目原文对照');go.type='button';go.disabled=true
          const note=lifeNode(panel,'p','选择不同文件的两条原文，并输入有明确范围的陈述。')
          function valid(){
            const a=d.items[Number(left.value)],b=d.items[Number(right.value)]
            return left.value!==''&&right.value!==''&&a.file_id!==b.file_id&&a.file!==b.file&&!!claim.value.trim()
          }
          left.onchange=right.onchange=claim.oninput=()=>{go.disabled=!valid()}
          go.onclick=async()=>{
            if(!current()||go.disabled||!valid()||ticket)return
            go.disabled=left.disabled=right.disabled=claim.disabled=true;askFromCard=null
            const selected=[d.items[Number(left.value)],d.items[Number(right.value)]]
            try{
              const v=await call({action:'prepare_kb_followup',question:approvedQuery,followup:{mode:'compare_claim',question:claim.value.trim(),refs:selected.map(x=>x.ref)}})
              ticket=v.requestId
              if(!current()){release();return}
              if(v.state!=='await_consent'||!ticket)throw Error('未核实授权范围。')
              note.textContent=v.note
              go.textContent='确认重新读取并对照';go.disabled=false
              go.onclick=async()=>{
                if(!current()||go.disabled||!ticket)return
                go.disabled=true
                try{
                  const res=await call({action:'confirm',requestId:ticket})
                  if(!current())return
                  const reply=res.reply
                  if(res.state!=='read_only'||res.completion!=='project_passage_answer'||res.writes!==0||!reply)throw Error('未获有效回执。')
                  if(reply.state==='invalid'){note.textContent=reply.text;return}
                  if(reply.state!=='compared'||reply.claim_proven!==false||reply.factual_independence_verified!==false||reply.sources?.length!==2||reply.sources.some((src,i)=>src.ref!==selected[i].ref||src.file!==selected[i].file||src.file_id!==selected[i].file_id||src.content_sha256!==selected[i].content_sha256||!src.quote||!selected[i].quote.startsWith(src.quote)))throw Error('出处未核实。')
                  const labels={agree:'两份片段均'+reply.sources[0].label+'该陈述',conflict:'两份片段对该陈述冲突',insufficient:'片段不足，不能作双份判断'}
                  note.textContent=(labels[reply.verdict]||'未核实结论')+'。'+reply.text+(reply.sameContent?' 两文件内容SHA相同，不作独立来源。':'')+(reply.sourceConflictCount||reply.conflictsTruncated?' 已登记冲突仍未解决。':'')
                  for(const src of reply.sources){
                    lifeNode(panel,'p',src.label+' · '+src.file+' · '+src.quote)
                    lifeNode(panel,'small','文件 SHA-256 '+src.content_sha256+' · 位置 '+JSON.stringify(src.location))
                  }
                }catch(e){if(current())note.textContent='对照未核实，请重新检索。'+e.message}
                finally{release();go.remove()}
              }
            }catch(e){release();if(current())note.textContent='未核实对照范围。'+e.message}
          }
        }
        if(d.items.length&&!d.conflicts?.length&&!d.conflictsTruncated){
          const items=d.items.slice(0,6)
          const label=lifeNode(box,'label','')
          const check=lifeNode(label,'input','')
          check.type='checkbox'
          label.append('用前 '+items.length+' 条片段追问一次（需再次确认，仅本机，不保存）')
          askFromCard=text=>{
            if(!current()||!check.checked)return false
            askFromCard=null
            check.disabled=true
            el('query').value=''
            lifeNode(box,'p','追问 · '+text)
            const status=lifeNode(box,'p','正在核对项目与可用范围…')
            const followup={question:text,refs:items.map(item=>item.ref)}
            call({action:'prepare_kb_followup',question:approvedQuery,followup}).then(r=>{
              ticket=r.requestId
              if(!current()){release();return}
              if(!ticket||r.state!=='await_consent')throw Error(r.note||'未获得本次读取范围。')
              status.textContent=r.note
              const confirm=lifeNode(box,'button','确认重新读取并回答')
              confirm.type='button'
              confirm.onclick=async()=>{
                if(!current()||!ticket||confirm.disabled)return
                confirm.disabled=true
                status.textContent='正在本机核对原文并回答…'
                try{
                  const result=await call({action:'confirm',requestId:ticket})
                  if(result.excerptOffer){
                    dropCitation=()=>call({action:'excerpt_cancel',offer:result.excerptOffer}).catch(()=>{})
                    if(!current()){dropCitation();return}
                  }
                  if(!current())return
                  const reply=result.reply
                  if(result.completion!=='project_passage_answer'||result.writes!==0||
                     result.state!=='read_only'||!reply?.text||!Array.isArray(reply.sources))
                    throw Error('未获得有效回执。')
                  if(['insufficient','invalid'].includes(reply.state)){status.textContent=reply.text;return}
                  if(reply.state!=='cited'||!reply.sources.length||reply.sources.some(src=>{
                    const item=items[src.number-1]
                    return !item||item.ref!==src.ref||item.file!==src.file||!src.quote||!item.quote.startsWith(src.quote)
                  }))throw Error('出处与原片段不一致。')
                  status.textContent='本机模型解读，请对照原文 · '+reply.text
                  for(const src of reply.sources)lifeNode(box,'p','['+src.number+'] '+src.file+' · '+src.quote)
                  if(result.excerptOffer){
                    const refs=[...new Set(reply.sources.map(src=>src.ref))]
                    const note=lifeNode(box,'p','仅保存已引用的原文，不包含模型解读。')
                    const save=lifeNode(box,'button','预览引用副本')
                    save.type='button'
                    const plan=!el('goal-bind-box').hidden&&refs.length<=3?
                      citationPlan(box,result.excerptOffer,refs,current,call,save,note,fn=>{dropCitation=fn}):null
                    let preview
                    save.onclick=async()=>{
                      if(!current()||save.disabled)return
                      save.disabled=true
                      plan?.remove()
                      const offer=result.excerptOffer
                      try{
                        if(!preview){
                          preview=await call({action:'excerpt_preview',offer,refs})
                          if(!current())return
                          if(preview.state!=='await_save'||preview.writes!==0||!preview.token||!preview.sha256)throw Error()
                          note.textContent='仅保存原文引用 · '+preview.filename+' · '+preview.directory
                          save.textContent='确认保存引用副本'
                          save.disabled=false
                          return
                        }
                        const done=await call({action:'excerpt_confirm',offer,token:preview.token})
                        if(!current())return
                        if(done.state!=='saved'||done.writes!==1||done.filename!==preview.filename||done.sha256!==preview.sha256||
                           !/^[a-f0-9]{64}$/i.test(done.sha256))throw Error()
                        dropCitation=null
                        save.remove()
                        note.textContent='已保存并读回引用副本 · '+done.filename+' · SHA-256 '+done.sha256
                      }catch{
                        if(current())note.textContent=preview?.token?'保存状态未核实，请检查目标目录，未自动重试。':'无法核实引用，请重新检索。'
                      }
                    }
                  }
                }catch(e){
                  if(current())status.textContent='追问未完成。'+e.message
                }finally{
                  release()
                  confirm.remove()
                  if(current())el('chat').scrollTop=el('chat').scrollHeight
                }
              }
              el('chat').scrollTop=el('chat').scrollHeight
            }).catch(e=>{
              release()
              if(current())status.textContent='未完成范围核对。'+e.message
            })
            return true
          }
        }
      }else{
        if(r.state!=='preview_only'||r.tool!==p.tool||r.writes!==0||r.scope!==p.query)throw Error('未核实本次只读结果。')
        if(week)openWeekSettings()
        if(p.tool==='tasks.suggest_move'){
          if(!r.plan||r.plan.text!==r.note)throw Error('改期建议与回执不符。')
          showPlan(r.plan)
        }
        msg.textContent=r.note||'未取得复盘结果。'
        if(['tasks.list','tasks.conflicts'].includes(p.tool)&&typeof r.agendaReceipt==='string'){
          agendaReceipt=r.agendaReceipt
          const next=lifeNode(box,'button','基于已读日程预览错开冲突');next.type='button'
          next.onclick=async()=>{
            if(!current()||next.disabled||!agendaReceipt)return
            next.disabled=true
            try{
              const out=await call({action:'prepare',receiptToken:r.agendaReceipt},'/api/chat/agenda-followup')
              agendaReceipt=null
              if(!current()){
                if(out.plan?.proposal)call({proposal:out.plan.proposal,action:'dismiss'},'/api/tasks/decision').catch(()=>{})
                return
              }
              if(out.state!=='preview_only'||out.scope!==r.scope||out.writes!==0||out.plan?.text!==out.note)throw Error('回执不符。')
              showPlan(out.plan);msg.textContent=out.note+' 尚未改期。'
            }catch(e){if(current())msg.textContent='原日程已失效，请重新查询：'+e.message}
          }
          if(p.tool==='tasks.list'&&Array.isArray(r.taskOptions)&&r.taskOptions.length){
            const select=lifeNode(lifeNode(box,'label','选择已读待办（最多20条）'),'select','')
            const placeholder=lifeNode(select,'option','请选择明确任务');placeholder.value=''
            for(const item of r.taskOptions){const opt=lifeNode(select,'option','#'+item.id+' · '+item.due+' · '+item.title);opt.value=String(item.id)}
            const complete=lifeNode(box,'button','预览标记完成');complete.type='button'
            complete.onclick=async()=>{
              if(!current()||complete.disabled||!agendaReceipt||!select.value)return
              const selected=Number(select.value);if(!Number.isSafeInteger(selected))return
              complete.disabled=select.disabled=next.disabled=true
              try{
                const offer=await call({action:'prepare',receiptToken:agendaReceipt,taskId:selected},'/api/chat/task-complete')
                agendaReceipt=null
                if(!current()){if(offer.nonce)call({action:'cancel',nonce:offer.nonce},'/api/chat/task-complete').catch(()=>{});return}
                if(offer.state!=='await_confirmation'||offer.writes!==0||offer.task?.id!==selected||!offer.nonce)throw Error('完成回执不符。')
                completionNonce=offer.nonce
                lifeNode(box,'p','只标记完成 #'+offer.task.id+' · '+offer.task.due+'（北京时间） · '+offer.task.title+'，不直接发送通知。')
                const yes=lifeNode(box,'button','确认标记完成'),no=lifeNode(box,'button','取消完成');yes.type=no.type='button'
                const decide=async confirm=>{
                  if(!current()||!completionNonce||yes.disabled)return
                  yes.disabled=no.disabled=true
                  const nonce=completionNonce;completionNonce=null
                  try{
                    const out=await call({action:confirm?'confirm':'cancel',nonce},'/api/chat/task-complete')
                    if(!current())return
                    if(!confirm){msg.textContent='已取消完成，未修改待办。';return}
                    if(out.state!=='verified'||out.done!==true||out.taskId!==selected||out.writes!==1)throw Error('结果未核实。')
                    msg.textContent='已标记完成并读回核对 · 待办 #'+selected+'。'
                    await refresh(false).catch(()=>notify('请刷新待办核对。'))
                  }catch(e){if(current())msg.textContent='完成状态未核实，请刷新待办，不自动重试：'+e.message}
                }
                yes.onclick=()=>decide(true);no.onclick=()=>decide(false)
              }catch(e){if(current())msg.textContent='已读任务失效或未核实：'+e.message}
            }
          }
        }
      }
    }catch(e){
      if(current())msg.textContent=e.message+' 未自动重试。'
    }finally{
      if(run.disabled){if(!current()||!askFromCard)release();run.remove();cancel.textContent='关闭'}
      if(current())el('chat').scrollTop=el('chat').scrollHeight
    }
  }
}
el('ask').addEventListener('submit',async e=>{
  e.preventDefault()
  const text=el('query').value.trim()
  if(!text||streaming||switching||taskBusy)return
  if(askFromCard?.(text))return
  const receiptToken=pendingReceipt?.()
  let draftToken=pendingDraft?.()
  if(withdrawSearch){
    const withdraw=withdrawSearch
    try{
      const token=await withdraw()
      if(withdraw!==withdrawSearch||!token)return
      if(el('query').value.trim()!==text){
        clearToolCard()
        return
      }
      draftToken=token
    }catch(e){
      if(withdraw===withdrawSearch){clearToolCard();notify(e.message)}
      return
    }
  }
  clearToolCard(!!draftToken||!!receiptToken)
  const requestEpoch=toolEpoch
  const turn=markTurn(session)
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
      body:JSON.stringify({text,session:current,reasoning:el('effort').value,draftToken,receiptToken})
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
        if(data.discard){
          target.textContent=data.error
          clearToolCard()
          resetSuggestions()
          metric.textContent='已停止展示，问题已保留。'
          return
        }
        if(data.error)throw Error(data.error)
        if(data.cancelled){stopped();break}
        if(data.reasoning)effort=({off:'直接回答',low:'低强度思考',high:'高强度思考'})[data.reasoning]||'正在生成'
        if(data.cancelToken){
          enableStop(data.cancelToken)
          metric.textContent=data.ahead?'已排队，提交时前方有 '+data.ahead+' 条请求。':'准备回答…'
        }
        if(data.starting)metric.textContent='准备本机模型…'
        if(data.replaceText===true)target.textContent=''
        if(data.text){target.textContent+=data.text;metric.textContent=effort+'…'}
        if(data.taskPlan)showPlan(data.taskPlan)
        if(data.done){
          if(el('access').checked)showContext(data,current)
          if(data.clarificationToken&&!data.toolProposal&&current===session&&requestEpoch===toolEpoch&&sameTurn(current,turn)){
            const draftToken=data.clarificationToken
            pendingDraft=()=>sameTurn(current,turn)&&session===current?draftToken:undefined
            const choices=lifeNode(target,'span','')
            choices.className='scope-choices'
            choices.setAttribute('role','group')
            choices.setAttribute('aria-label','填入时间范围，发送后再核对提议')
            let filled=''
            for(const scope of data.scopeChoices||[]){
              const button=lifeNode(choices,'button','填入'+scope)
              button.type='button'
              button.className='quiet'
              button.onclick=()=>{
                if(streaming||switching||requestEpoch!==toolEpoch||pendingDraft?.()!==draftToken)return
                const query=el('query')
                if(!query.value||query.value===filled){
                  query.value=filled=scope
                  query.dispatchEvent(new Event('input',{bubbles:true}))
                }else metric.textContent='输入框已有内容，已保留。清空后可点选范围。'
                query.focus()
              }
            }
            disposeToolCard=keep=>{
              choices.remove()
              if(!keep)fetch('/api/chat/discard',{method:'POST',keepalive:true,redirect:'error',
                headers:{'Content-Type':'application/json'},body:JSON.stringify({session:current,draftToken})}).catch(()=>{})
            }
          }
          if(data.toolProposal&&current===session&&requestEpoch===toolEpoch){
            if(sameTurn(current,turn))showToolCard(data.toolProposal,current,turn)
            else target.textContent+=' 无法确认当前会话轮次，已取消提议。'
          }
          done=true;stop.disabled=true
          metric.textContent=data.model+(data.rounds?" · "+data.rounds+" 轮规划":"")+(data.tools?.length?' · '+data.tools.join(' → '):'')+' · 首字（含排队）'+(data.firstMs/1000).toFixed(2)+' 秒'+
            (data.memorySaved===false?' · 未写入长期记忆':'')
          if(data.lengthCheck?.withinLimit===false)metric.textContent+=' · 超过指定字数，已保留完整答复'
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
let reminderSeq=0
async function refreshReminders(){
  const seq=++reminderSeq
  const list=el('reminders');
  try {
    const {reminders}=await req('/api/reminders');
    if(seq!==reminderSeq)return
    list.replaceChildren();
    for(const reminder of reminders){
      const row=document.createElement('li'), label=document.createElement('span'), ack=document.createElement('button');
      label.textContent=reminder.content;
      ack.textContent='已读'; ack.className='quiet';
      ack.onclick=async()=>{
        if(ack.disabled)return
        ack.disabled=true
        const unknown='未能核对已读结果，请查看最新提醒列表。'
        try{
          const response=await post('/api/reminders/ack',{id:reminder.id,due:reminder.due})
          const receipt=await response.json()
          if(receipt?.ok===false&&(response.status===404||response.ok))
            notify('提醒状态已变化，本次未标记已读。请核对最新列表。')
          else if(!response.ok||receipt?.ok!==true)notify(unknown)
        }catch{notify(unknown)}
        // Only reconcile with a fresh read; never replay an uncertain write.
        await refreshReminders()
      };
      row.append(label,ack);list.append(row)
    }
    if(!reminders.length){const row=document.createElement('li');row.className='muted';row.textContent='暂无未读提醒';list.append(row)}
  } catch(e) {
    if(seq===reminderSeq)list.textContent='暂时无法加载提醒';
  }
}
// Separate suggestion inbox: no OS banner and no calendar mutation.
let proactiveSeq=0, proactiveBusy=false
async function refreshProactive(){
  if(proactiveBusy)return
  const seq=++proactiveSeq,node=el('proactive'),list=el('proactive-cards')
  try{
    const d=await req('/api/proactive')
    if(seq!==proactiveSeq)return
    node.checked=d.enabled;node.indeterminate=false;node.disabled=false
    el('proactive-status').textContent=!d.enabled?'已关闭主动建议。':d.quiet?'免打扰时段，建议暂停。':
      d.cards.length?'当前有 '+d.cards.length+' 条本地建议。':'已开启，暂无新的建议。'
    list.replaceChildren()
    for(const card of d.cards){
      const row=lifeNode(list,'li',''),body=lifeNode(row,'span','');body.className='proactive-body'
      lifeNode(body,'strong',card.title+' · '+card.count+' 项')
      for(const source of card.sources)lifeNode(body,'small',source.id+(source.kind==='rule'?('号周期'+({reminder:'提醒',brief:'简报',evening:'回顾',plan:'行动建议'})[source.ruleKind]):'号待办')+' · '+source.title+(source.due?' · '+beijing(source.due).slice(0,16):''))
      lifeNode(body,'small',card.reason+(card.count>card.sources.length?'（仅展示前 '+card.sources.length+' 项）':''))
      const actions=lifeNode(row,'div','');actions.className='proactive-actions'
      if(card.kind==='conflict'){
        const review=lifeNode(actions,'button','复盘');review.className='quiet'
        review.onclick=()=>{
          // Navigation hint only. No task body, no consent, no model or network action.
          try{sessionStorage.setItem('eva.reviewLaunch',JSON.stringify({owner:session,signature:card.signature}))}
          catch(_){notify('无法保留跳转线索，请从工作台自行打开项目复盘。');return}
          location.assign('/agent#project-title')
        }
      }else{
        const link=lifeNode(actions,'a','查看待办');link.href='#todos'
      }
      const ack=lifeNode(actions,'button','已读');ack.className='quiet'
      ack.onclick=async()=>{
        ack.disabled=true
        try{await req('/api/proactive',{kind:card.kind,signature:card.signature})}
        catch(e){notify(e.message)}
        finally{await refreshProactive()}
      }
    }
  }catch(e){if(seq===proactiveSeq){node.disabled=true;node.indeterminate=true;list.replaceChildren()
    el('proactive-status').textContent='状态暂未核实，等待重新读取。'}}
}
el('proactive').onchange=async()=>{
  const node=el('proactive'),enabled=node.checked
  proactiveBusy=true;proactiveSeq++;node.disabled=true;node.indeterminate=true
  el('proactive-cards').replaceChildren();el('proactive-status').textContent='正在更新授权…'
  try{await req('/api/proactive',{enabled})}
  catch(e){notify('建议开关未确认更新，请核对读回状态。')}
  finally{proactiveBusy=false;await refreshProactive()}
}
let previewSeq=0
for(const [button,kind] of [['morning-preview','brief'],['evening-preview','evening']]){
  el(button).onclick=async()=>{
    const seq=++previewSeq;el('brief-preview').textContent='正在读取当前登记待办…'
    try{const data=await req('/api/proactive/'+kind);if(seq===previewSeq)el('brief-preview').textContent=data.text}
    catch(e){if(seq===previewSeq)el('brief-preview').textContent='预览失败，请重试。'}
  }
}
function setAccessState(value){
  if(typeof value!=='boolean')throw Error('未收到有效授权状态。')
  const input=el('access')
  input.checked=value;input.indeterminate=false
}
function accessInfo(message){
  el('access-info').textContent=message||(el('access').checked
    ?'当前已允许本对话读取相关记忆。'
    :'当前已关闭后续记忆读取，历史消息仍会保留。')
}
function pendingAccessView(){
  el('access').indeterminate=true
  accessInfo('另一页面正在更新授权，尚未确认结果。请稍后点击刷新建议与画像核对。')
  el('metric').textContent=el('access-info').textContent
  clearPersonal('授权更新中，旧建议已清除。')
  resetSuggestions()
}
el('access').onchange=async()=>{
  clearWeek()
  try{localStorage.setItem('eva.accessChanged',String(Date.now()))}catch(_){}
  const input=el('access'),enabled=input.checked,owner=session
  accessPending=true;stateSeq++;clearPersonal();resetSuggestions()
  // 请求未完成时显示待定，不把用户点击当作已提交的授权。
  input.checked=!enabled;input.indeterminate=true
  accessInfo('正在更新授权，等待本机确认…')
  el('metric').textContent='正在更新授权…'
  taskBusy=true;sessionBusy(true)
  try{
    const data=await req('/api/memory/access',{session:owner,enabled})
    setAccessState(data.memoryAccess)
    accessInfo()
    el('metric').textContent=el('access-info').textContent
  }catch(e){
    // POST 失败并不等于旧状态仍然有效；用同一会话 GET 读回，不自动重试写入。
    let message='权限未能更新，当前状态暂未核实。请刷新建议与画像后再操作。'
    try{
      const state=await req('/api/state?session='+encodeURIComponent(owner))
      if(state.memoryAccessPending){
        pendingAccessView()
        return
      }
      setAccessState(state.memoryAccess)
      message='权限未能更新。读回：当前'+(input.checked?'仍允许读取记忆':'已关闭记忆读取')+'。如需变更，请重新点击授权开关。'
    }catch(_){input.indeterminate=true}
    accessInfo(message)
    el('metric').textContent=message
    clearPersonal('本次未更新授权，旧建议已清除。')
    return
  }finally{accessPending=false;taskBusy=false;sessionBusy(false)}
  refreshPersonal()
  refreshGoals()
}
let desktopBusy=false,desktopEpoch=0
function showDesktop(enabled,prefix=''){
  const node=el('desktop')
  if(typeof enabled!=='boolean')throw Error('暂时无法核对桌面提醒状态')
  node.checked=enabled;node.indeterminate=false;node.disabled=false
  el('desktop-state').textContent=prefix+(enabled?
    '已开启。22:00 至次日 07:00 静默；系统可能隐藏横幅，是否已送达以实际显示为准。未读提醒请查看收件箱。':
    '已关闭桌面提示，提醒仍会进入收件箱。')
}
el('desktop').onchange=async e=>{
  const node=e.target,desired=node.checked
  desktopBusy=true;++desktopEpoch;node.disabled=true
  el('desktop-state').textContent='正在更新桌面提醒设置…'
  try{
    const response=await req('/api/desktop',{enabled:desired})
    showDesktop(response.desktop)
  }catch(_){
    // 响应丢失不表示写入失败；只读回，不重试写入。
    try{showDesktop((await req('/api/life')).desktop,'更新结果未确认，已重新核对：')}
    catch(_){
      node.indeterminate=true;node.disabled=true
      el('desktop-state').textContent='暂时无法核对当前设置，等待刷新后再操作。提醒仍会进入收件箱。'
    }
  }finally{desktopBusy=false;++desktopEpoch}
}
const cadence=el('cadence')
Array.from('一二三四五六日').forEach((x,i)=>cadence.add(new Option('每周'+x,String(i))))
for(let d=1;d<=31;d++)cadence.add(new Option(`每月 ${d} 日（无该日跳过）`,`monthly:${d}`))
cadence.add(new Option('每月月末','monthly:last'))
el('rule-kind').onchange=()=>{
  const kind=el('rule-kind').value
  for(const option of cadence.options)if(option.value.startsWith('monthly:'))option.disabled=kind!=='reminder'
  if(kind!=='reminder'&&cadence.value.startsWith('monthly:'))cadence.value='daily'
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
  const seq=++briefSeq,epoch=desktopEpoch
  try{
    const d=await req('/api/life')
    if(seq!==briefSeq)return
    el('brief-stamp').textContent=d.day+' · 北京时间'
    if(!desktopBusy&&epoch===desktopEpoch)showDesktop(d.desktop)
    const stats=el('counts'),body=el('brief-details'),rules=el('rules')
    stats.replaceChildren();body.replaceChildren();rules.replaceChildren()
    for(const [title,n] of [['已逾期',d.late.length],['今日剩余',d.today.length],['明日',d.tomorrow.length],['今日完成',d.completed.length],['未定时间',d.open]]){
      const item=lifeNode(stats,'div','');lifeNode(item,'strong',n);lifeNode(item,'span',title)
    }
    const recurringToday=d.recurringToday||[], recurringTomorrow=d.recurringTomorrow||[]
    const next=[d.today[0],recurringToday[0]].filter(Boolean).sort()[0]
    el('priority').textContent=d.conflicts.length?'发现 '+d.conflicts.length+' 处同分钟冲突 · '+d.conflicts[0]:
      d.late.length?'优先处理 · '+d.late[0]:next?'接下来 · '+next:'今天没有剩余的定时待办或周期提醒。'
    for(const [title,items] of [['同分钟冲突',d.conflicts],['已逾期',d.late],['今天',d.today],['今日周期提醒（预计入箱）',recurringToday],['明天',d.tomorrow],['明日周期提醒（预计入箱）',recurringTomorrow],['今日完成',d.completed]]){
      if(!items.length)continue
      lifeNode(body,'h3',title)
      const list=lifeNode(body,'ul','')
      for(const text of items)lifeNode(list,'li',text)
    }
    if(!body.childElementCount)lifeNode(body,'p','暂无定时日程或今日完成记录。')
    for(const rule of d.rules){
      const row=lifeNode(rules,'li',''),info=lifeNode(row,'span',rule.label)
      row.id='rule-'+rule.id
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
// 跟进来源附在现有目标卡；只在用户主动查看时读取当前登记元数据。
let goalSourceSeq=0
const goalSourceBox=el('goal-source-box'),goalSourceButton=el('goal-source-check'),goalSourceStatus=el('goal-source-status')
const sourceStateText={
  current:'当前：登记版本及文件元数据一致（未重新计算内容哈希）',
  stale:'过期：来源变化或暂无法核实，重读原文需另行授权',
  missing:'缺失：当前登记或原文件已找不到，不能复用旧引用',
  revoked:'当前项目或授权已失效',
  legacy:'历史目标：没有保存来源绑定'
}
function goalSourceAllowed(){
  return !goalSourceBox.hidden&&!accessPending&&!el('access').indeterminate&&el('access').checked
}
function clearGoalSources(message='点击查看所选项目关联目标的来源状态。',allowRetry=false){
  goalSourceSeq++
  goalList.querySelectorAll('.goal-source-review').forEach(n=>n.remove())
  goalSourceStatus.textContent=message
  goalSourceButton.disabled=!allowRetry||!goalSourceAllowed()
}
function showGoalSources(card,item){
  const box=lifeNode(card,'div','');box.className='goal-source-review'
  lifeNode(box,'strong','跟进来源 · '+(sourceStateText[item.state]||'未核实'))
  if(!Array.isArray(item.sources)||item.state==='revoked'||item.state==='legacy')return
  for(const src of item.sources){
    if(typeof src.fileId!=='string'||typeof src.sha256!=='string')throw Error('invalid source')
    lifeNode(box,'p',(src.file||'原来源')+' · 文件 ID '+src.fileId+' · SHA-256 '+src.sha256+
      ' · '+(sourceStateText[src.state]||'未核实'))
  }
  const selection=item.selection
  if(item.kind==='citation'&&Array.isArray(selection)){
    const labels={locator:'位置类型',number:'序号',start:'开始',end:'结束',row:'行',column:'列',sheet:'工作表',cell:'单元格',page:'页',slide:'幻灯片',table:'表',shape:'形状',paragraph:'段'}
    for(const ref of selection){
      const place=Object.entries(ref.location||{}).filter(([k,v])=>labels[k]&&(typeof v==='number'||typeof v==='string'))
        .map(([k,v])=>labels[k]+' '+v).join(' · ')
      lifeNode(box,'p','文件 ID '+ref.fileId+' · 原引用 '+ref.ref+(place?' · '+place:''))
    }
  }else if(item.kind==='comparison'&&selection){
    lifeNode(box,'p',selection.alignment==='explicit_key_sum'?'原明确分组求和':'原按文本键比较')
    for(const [i,src] of (selection.scopes||[]).entries()){
      lifeNode(box,'p',(i===0?'左来源':'右来源')+' · 文件 ID '+src.fileId+' · '+(src.sheet??'CSV')+
        ' · 行 '+src.firstRow+'–'+src.lastRow+' · 键列 '+src.keyColumn+' · 数值列 '+src.valueColumn)
    }
    const states={different:'原差异项',not_comparable:'原无法核实数值',unmatched_key:'原单侧缺失',ambiguous_key:'原键重复',missing_or_nontext_key:'原缺少文本键'}
    for(const pair of selection.items||[]){
      lifeNode(box,'p','原选择 第 '+pair.index+' 对 · '+(states[pair.state]||'未核实')+
        ' · 左行 '+(pair.leftRows.join(', ')||'无')+' · 右行 '+(pair.rightRows.join(', ')||'无'))
    }
  }
  lifeNode(box,'small','仅显示原来源标识及位置，不打开正文。计划时间见上方实际待办。')
}
goalSourceButton.onclick=async()=>{
  if(!goalSourceAllowed()||switching)return
  clearGoalSources('正在只读核对所选项目的跟进来源…')
  const owner=session,seq=goalSourceSeq
  const current=()=>seq===goalSourceSeq&&owner===session&&goalSourceAllowed()&&!switching
  try{
    const data=await req('/api/project-goals',{session:owner,action:'sources'})
    if(!current())return
    if(data.state==='revoked'){clearGoalSources('当前项目或授权已失效，请重新核对登记。');return}
    if(data.state!=='reviewed'||!Array.isArray(data.items)||data.items.length>16)throw Error('invalid list')
    let shown=0
    for(const item of data.items){
      if(!Number.isInteger(item.goalId)||item.goalId<1)throw Error('invalid goal')
      const card=el('goal-'+item.goalId)
      if(card&&goalList.contains(card)){showGoalSources(card,item);shown++}
    }
    goalSourceStatus.textContent=beijing().slice(0,16)+' 北京时间 · '+
      (shown?'已查看 '+shown+' 个目标的跟进来源。':'未找到当前所选项目可显示的跟进目标。')+
      (shown<data.items.length?'部分目标未在当前日程列表核实，请刷新。':'')+
      (data.truncated?'仅返回最近16项，其余未展示。':'')+
      ' 当前仅指登记版本及元数据一致，未重新计算内容哈希。'
  }catch(_){
    if(current())clearGoalSources('来源状态未核实，请刷新后再查看。',true)
  }finally{if(current())goalSourceButton.disabled=false}
}
window.addEventListener('eva.projectRegistryChanged',()=>clearGoalSources('所选项目已变化，请重新查看来源。',true))
window.addEventListener('storage',e=>{
  if(!e.key||['eva.activeSession','eva.accessChanged','eva.projectRegistryChanged'].includes(e.key))
    clearGoalSources('项目或会话授权已变化，旧来源已清除，请重新查看。',e.key==='eva.projectRegistryChanged')
})
el('access').addEventListener('change',()=>clearGoalSources('授权已变化，旧来源已清除。'))
window.addEventListener('pagehide',()=>clearGoalSources())

let goalSeq=0,goalEditing=0,goalBusy=false,goalDraft=null,goalTimer
el('goal-start').value=beijing(Date.now()+86400000).slice(0,10)
function cancelGoalTicket(draft){
  return req(draft.url||'/api/goals',{action:'cancel_goal',session:draft.owner,token:draft.token})
}
function clearGoalDraft(message,consuming=false){
  const old=goalDraft,rev=++goalEditing
  clearTimeout(goalTimer)
  goalDraft=null
  el('goal-draft').hidden=true
  el('goal-items').replaceChildren()
  goalStatus.textContent=message
  if(!old||consuming)return Promise.resolve(null)
  return cancelGoalTicket(old).catch(()=>{
    if(rev===goalEditing)goalStatus.textContent='未核实旧预览撤销，请勿再提交，重新预览。'
    return null
  })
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
el('goal-cancel').onclick=async()=>{
  if(goalBusy||!goalDraft)return
  const pending=clearGoalDraft('正在撤销预览…'),rev=goalEditing
  const result=await pending
  if(rev!==goalEditing||!result)return
  goalStatus.textContent=result.cancelled?'已撤销旧预览，未添加待办。':'旧预览已失效或已提交，请刷新核对。'
}
goalForm.onsubmit=async e=>{
  e.preventDefault()
  if(goalBusy||switching||el('goal-preview').disabled)return
  const fields=goalFields()
  if(!fields.title){clearGoalDraft('请填写目标。');return}
  clearGoalDraft('正在检查日程…')
  const owner=session,rev=goalEditing,expires=Date.now()+300000
  el('goal-preview').disabled=true
  try{
    const url=el('goal-bind').checked?'/api/project-goals':'/api/goals'
    const {items,token,project,projectName}=await req(url,{action:'preview',session:owner,...fields})
    if(rev!==goalEditing||owner!==session||switching||!token||items.length!==fields.count){
      if(token)await cancelGoalTicket({owner,token,url}).catch(()=>{})
      if(rev===goalEditing&&owner===session&&!switching)throw Error('预览不完整，请重试。')
      return
    }
    if(project)lifeNode(el('goal-items'),'li','绑定项目：'+projectName+' · '+project)
    el('goal-confirm').textContent=project?'确认绑定项目并添加待办':'确认添加'
    for(const item of items){
      const row=lifeNode(el('goal-items'),'li','')
      lifeNode(row,'time',beijing(item.due).slice(0,16))
      lifeNode(row,'span',item.title)
      if(item.conflict)lifeNode(row,'strong','时间冲突').className='goal-warning'
    }
    const conflicts=items.filter(item=>item.conflict).length
    goalDraft={token,fields,expires,owner,url}
    goalStatus.textContent='共 '+items.length+' 次，预览 5 分钟内有效。'+(conflicts?'有 '+conflicts+' 次时间冲突，仍可确认添加。':'未发现时间冲突。')
    el('goal-draft').hidden=false
    goalTimer=setTimeout(()=>clearGoalDraft('预览已过期，请重新预览。'),expires-Date.now())
  }catch(err){if(rev===goalEditing)clearGoalDraft(err.message)}
  finally{el('goal-preview').disabled=goalBusy}
}
async function changeGoal(url,data,message){
  if(goalBusy)return
  lockGoals(true)
  clearGoalDraft('正在更新计划…',data.action==='confirm')
  try{
    await req(url,data)
    if(data.action==='confirm'){el('goal-bind').checked=false;el('goal-title').value='';el('goal-steps').value=''}
    goalStatus.textContent=message
    try{await refresh(false);await refreshGoals()}
    catch{goalStatus.textContent=message+' 工作台刷新失败，请刷新页面。';await refreshGoals()}
  }catch(err){goalStatus.textContent=err.message;await refreshGoals()}
  finally{lockGoals(false)}
}
el('goal-confirm').onclick=()=>{
  if(goalBusy||switching||!goalDraft)return
  if(goalDraft.owner!==session||Date.now()>=goalDraft.expires||JSON.stringify(goalFields())!==JSON.stringify(goalDraft.fields)){
    clearGoalDraft('计划已变化或过期，请重新预览。');return
  }
  changeGoal(goalDraft.url,{action:'confirm',session:goalDraft.owner,token:goalDraft.token},'已添加到待办，可在下方跟踪进度。')
}
async function previewGoalAttention(g,box){
  if(goalBusy||switching)return
  document.querySelectorAll('.goal-attention').forEach(p=>p.remove())
  const owner=session,revision=weekRevision
  lockGoals(true)
  const panel=lifeNode(box,'div','正在核对本目标登记记录…')
  panel.className='move-preview goal-attention';panel.setAttribute('role','status')
  try{
    const data=await req('/api/plan-tools',{action:'goal_attention',session:owner,id:g.id})
    if(owner!==session||revision!==weekRevision||!panel.isConnected)return
    const a=data.goal_attention,p=a.progress,e=a.evidence
    panel.textContent='目标 #'+a.id+' '+a.title+' · '+p.done+'/'+p.total+' 已完成，逾期 '+p.overdue+' 项，未定时 '+p.undated+' 项。'
    const note={registered_unchanged:'最近两次后台回顾的登记状态无变化，且与当前记录一致；不等于实际未开展工作。',not_established:'没有足够的可比登记回顾，不能判断长期停滞。',completed:'登记任务已全部标记完成。'}
    lifeNode(panel,'p',note[e.status])
    if(e.checked)lifeNode(panel,'p','最近一次登记回顾 '+beijing(e.checked).slice(0,16)+' · '+e.checks+' 次检查。')
    lifeNode(panel,'p','依据登记时间与当前完成状态排序；不推断实际完成时间或外部日历。'+(data.quiet?'当前免打扰，只有您主动打开的只读预览；':'')+'不会创建提醒或改变计划。')
    for(const item of a.priorities){
      const reason={overdue:'先核对逾期未完成',undated:'确定时间',upcoming:'后续到期待办'}
      lifeNode(panel,'p',reason[item.reason]+' · 任务 #'+item.id+' '+item.title+' · '+(item.due?beijing(item.due).slice(0,16):'未安排'))
    }
  }catch(e){if(panel.isConnected)panel.textContent=e.message}
  finally{
    if(panel.isConnected){
      const close=lifeNode(panel,'button','关闭关注预览，返回原计划');close.type='button';close.onclick=()=>panel.remove()
    }
    lockGoals(false)
  }
}
let moveTicket=null
// 同会话的新预览会使其他标签页的旧票失效，仅同步界面，不共享票据。
let moveTabs
try{moveTabs=new BroadcastChannel('eva-plan-move')}catch{} // 不支持时仍由服务端复核。
if(moveTabs)moveTabs.onmessage=({data})=>{
  if(data?.owner!==session)return
  // 下周复习和改期共用同一会话的预览名额，已提交的操作不受影响。
  if(weekToken){
    weekToken=null
    el('week-confirm').hidden=true
    el('week-status').textContent='另一标签页已申请新的排期预览，请重新预览。'
  }
  const panel=document.querySelector('.move-preview[data-reschedule]')
  if(!panel)return
  moveTicket=null
  panel.remove()
  goalStatus.textContent='另一标签页已申请新的排期预览，请重新预览。'
}
// 离开工作台或废弃预览时，尽力撤销未提交票据，不改时间。
function cancelMove(ticket){
  if(ticket===moveTicket)moveTicket=null
  return fetch('/api/goals',{method:'POST',headers:{'Content-Type':'application/json'},
    body:JSON.stringify({action:'cancel_move',session:ticket.owner,token:ticket.token}),keepalive:true,redirect:'error'})
}
function discardMove(ticket=moveTicket){
  if(ticket)cancelMove(ticket).catch(()=>{})
}
async function previewMove(g,box){
  if(goalBusy||switching)return
  clearWeek()
  const owner=session,revision=weekRevision
  lockGoals(true)
  const panel=lifeNode(box,'div','正在核对未来七天的空档…')
  panel.className='move-preview'
  panel.dataset.reschedule=''
  panel.setAttribute('role','status')
  try{
    const data=await req('/api/goals',{action:'review_move',session:owner,id:g.id})
    const ticket=data.token?{owner,token:data.token}:null
    moveTabs?.postMessage({owner})
    if(owner!==session||revision!==weekRevision||!panel.isConnected){discardMove(ticket);return}
    moveTicket=ticket
    const reasons={not_scheduled:'原来未安排',past_slot:'原时段已过',registered_conflict_or_outside_window:'时间冲突或超出可用时段'}
    const format=t=>t?beijing(t).slice(0,16):'未安排'
    panel.textContent=data.items.length?'以下调整尚未保存，已完成的任务保持不变。':'没有可调整的任务。'
    lifeNode(panel,'p','本预览仅根据本机已登记提醒计算未来七天 07:00–22:00 的时段，每项按 30 分钟估算；未核对外部日历或实际空闲时间。')
    lifeNode(panel,'p','目标：'+data.title+' · 本次建议调整 '+data.items.length+' 项。确认后仅修改下列待办的提醒时间，其他待办和周期计划不变。')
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
        moveTicket=null
        clearWeek()
        changeGoal('/api/goals',{action:'confirm_move',session:owner,token:data.token},'已更新待办时间。')
      }
    }
    const cancel=lifeNode(panel,'button','关闭预览')
    cancel.type='button';cancel.className='quiet'
    cancel.onclick=async()=>{
      if(goalBusy||switching||owner!==session||revision!==weekRevision)return
      if(!data.token){clearWeek();return}
      lockGoals(true)
      try{
        const response=await cancelMove(ticket)
        const result=await response.json()
        if(!response.ok)throw Error(result.error||'HTTP '+response.status)
        if(owner===session&&revision===weekRevision){
          clearWeek()
          goalStatus.textContent=result.cancelled?'预览已撤销，未修改待办。':'预览已失效或已提交，请刷新核对待办。'
        }
      }catch(err){
        if(owner===session&&revision===weekRevision){
          clearWeek()
          goalStatus.textContent='关闭结果未确认，请刷新核对待办。'
        }
      }finally{lockGoals(false)}
    }
  }catch(err){panel.textContent=err.message}
  finally{lockGoals(false)}
}
function renderGoalWatch(box,g){
  let panel=box.querySelector('[data-watch-panel]')
  if(!panel){panel=lifeNode(box,'div','');panel.dataset.watchPanel=String(g.id);panel.setAttribute('role','status')}
  panel.replaceChildren()
  const w=g.watch,states={active:'跟踪中',cancelled:'已取消复查',completed:'上次复查因当时目标已完成而结束',stopped:'目标已停止，复查结束',expired:'跟踪期已结束',source_changed:'原记录缺失，复查已停止'}
  panel.dataset.watchActive=w?.state==='active'?'1':'0'
  const fmt=t=>t?beijing(t).slice(0,16):'—'
  if(w){
    lifeNode(panel,'p','后台进度复查：'+(states[w.state]||'状态未知')+' · '+w.checks+'/7 次').className='muted'
    if(w.state==='completed'&&!g.stopped&&g.done<g.total&&g.items.length===g.total){
      lifeNode(panel,'p','当前目标已重新开启，已完成 '+g.done+'/'+g.total+'；未自动开启新一轮复查。').className='muted'
    }
    if(w.summary){
      const a=w.summary
      if(a.recordsChanged===true)lifeNode(panel,'p','较上次复查，登记记录已变化（待办成员、完成状态或时间）；不等同于完成进度增加。').className='muted'
      lifeNode(panel,'p','上次复查 '+fmt(w.checked)+'：完成 '+a.done+'/'+a.total+'、逾期 '+a.overdue+'、未定时间 '+a.undated+'。'+(a.sincePreviousDone===null?'':(' 较上次完成数 '+(a.sincePreviousDone>=0?'+':'')+a.sincePreviousDone+'。'))).className='muted'
      lifeNode(panel,'p','依据本目标已登记待办 ID：'+a.sourceIds.join('、')+'。仅为检查时快照。').className='muted'
    }
    else if(w.state==='active')lifeNode(panel,'p','等待首次后台检查。').className='muted'
    if(w.state==='active')lifeNode(panel,'p','下次复查 '+fmt(w.nextDue)+'；最长跟踪至 '+fmt(w.expires)+'（北京时间）').className='muted'
  }
  if(w?.state==='active'){
    const b=lifeNode(panel,'button','取消后台复查');b.type='button';b.className='quiet';b.disabled=goalBusy
    b.onclick=()=>watchAction(g,'watch_cancel')
  }else if(!g.stopped&&g.done<g.total&&g.items.length===g.total){
    const b=lifeNode(panel,'button','跟踪目标进度（7天）');b.type='button';b.className='quiet';b.disabled=goalBusy
    b.onclick=()=>{if(window.confirm('开启本地后台复查：首次符合免打扰时段时检查，此后每天北京时间09:00，最多7次或7天。仅检查已登记任务，不自动提醒、改期或通知。随时可单独取消。'))watchAction(g,'watch_start')}
  }
}
async function watchAction(g,action){
  if(goalBusy)return
  lockGoals(true);goalSeq++
  try{
    await req('/api/goals',{action,id:g.id,revision:g.watch?.revision||null})
    goalStatus.textContent=action==='watch_start'?'已开启目标后台复查；不会发送系统通知。':'已取消后台复查，原目标计划保持不变。'
  }catch(e){goalStatus.textContent=e.message+' 请刷新核对实际状态。'}
  finally{lockGoals(false);await refreshGoals()}
}
let watchPoll=0
async function refreshGoalWatches(){
  if(goalBusy||document.hidden||!goalList.querySelector('[data-watch-active="1"]'))return
  const seq=++watchPoll,rev=goalSeq
  try{
    const {goals}=await req('/api/goals')
    if(goalBusy||seq!==watchPoll||rev!==goalSeq)return
    for(const g of goals){
      const panel=goalList.querySelector('[data-watch-panel="'+String(g.id)+'"]')
      if(panel)renderGoalWatch(panel.parentElement,g)
    }
  }catch{}
}

async function refreshGoals(){
  clearGoalSources()
  const owner=session,seq=++goalSeq
  try{
    const {goals,projectBinding}=await req('/api/goals')
    if(seq!==goalSeq||owner!==session)return
    el('goal-bind-box').hidden=!projectBinding
    goalSourceBox.hidden=!projectBinding
    goalSourceButton.disabled=!goalSourceAllowed()
    goalList.replaceChildren()
    for(const g of goals){
      const box=lifeNode(goalList,'article',''),head=lifeNode(box,'div','')
      box.id='goal-'+g.id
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
      renderGoalWatch(box,g)
      if(!g.stopped&&g.done<g.total){
        box.dataset.goalId=String(g.id)
        const card=lifeNode(box,'button','打开桌面计划卡')
        card.type='button'
        card.className='quiet'
        card.onclick=()=>planTool('open',g.id)
        const attention=lifeNode(box,'button','关注与下一步（只读）')
        attention.type='button';attention.className='quiet';attention.onclick=()=>previewGoalAttention(g,box)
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
refreshProactive();setInterval(refreshProactive,5000);setInterval(refreshGoalWatches,10000);
refresh(true).catch(e=>notify(e.message));health();setInterval(health,15000)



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
  if(item.sourceMessage)lifeNode(box,'small','来源：本会话已保存用户消息 #'+item.sourceMessage+'，原话：'+item.evidence)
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
      box.textContent='没有找到标题、版本及同次证据均匹配的可读正文。可信引用 0 条。'
      return
    }
    lifeNode(box,'h3',r.title)
    lifeNode(box,'p',r.body)
    lifeNode(box,'small','候选页 '+r.receipt.source_id+' · 响应摘要 '+r.receipt.body_sha256+' · 摘录摘要 '+r.receipt.excerpt_sha256)
    const a=lifeNode(box,'a','查看对应修订 '+r.revid)
    a.href=r.url;a.target='_blank';a.rel='noopener noreferrer'
    lifeNode(box,'p','代理读取，未独立核验上游，可信引用 0 条。修订链接由返回的修订号生成，未另行访问核验。')
  }catch(e){if(version===wikiEpoch)resetWiki(e.message)}
}

async function planTool(action,id){
  if(taskBusy||switching||streaming||goalBusy)return
  const status=el('dynamic-status'),owner=session
  taskBusy=true
  sessionBusy(true)
  status.style.whiteSpace='pre-line'
  status.textContent=action==='review'?'正在核对日程与目标…':action==='recommend'?'正在检查冲突和可用时间…':'正在更新桌面卡片…'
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
el('plan-review').onclick=()=>planTool('review')
el('dynamic').onclick=()=>planTool('recommend')
el('card-close').onclick=()=>planTool('close')
