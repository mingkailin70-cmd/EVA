{
'use strict';
const $=id=>document.getElementById(id),owner=()=>localStorage.getItem('eva.activeSession');
// storage 事件只通知其他页面，本页也要清理旧任务和待确认票据。
function registryChanged(){
 window.dispatchEvent(new Event('eva.projectRegistryChanged'));
 try{localStorage.setItem('eva.projectRegistryChanged',String(Date.now()))}catch(_){}
}
let ticket=null,gen=0,registrySeq=0,registryBusy=false;
let selectedIndexKey=null,indexJob=null,indexPoll=null,indexSeq=0,indexStarting=false,indexReadRetries=0
const activeIndex=j=>j&&['accepted','reading','indexing'].includes(j.state)
function showIndexJob(j){
 const previous=indexJob;indexJob=j
 const state=$('index-job-status'),cancel=$('index-job-cancel'),start=$('project-refresh')
 cancel.hidden=!activeIndex(j);cancel.disabled=indexStarting
 start.disabled=registryBusy||indexStarting||activeIndex(j)||!selectedIndexKey||$('project-picker').value!==selectedIndexKey
 if(!j||j.state==='none'){state.textContent='仅明确选择项目并确认后，可以后台重新索引。';return}
 const labels={accepted:'已受理，准备读取',reading:'正在有界读取登记文件',indexing:'正在核对并原子更新索引',completed:'已完成，索引版本已更新',cancelled:'已取消，未提交新索引',interrupted:'上次任务未提交，已中断；不会自动重放',failed:'未完成，原索引保持',unknown:'无法确认上次版本，请核对登记并重新明确授权'}
 const reasons={source_requires_review:'来源变化或不可读，请核对本机文件、登记和授权。',source_scope_reapproval:'原登记授权范围失效（目录或明确批准的图片、PDF、Excel、PPTX、CSV 来源变化或缺失）；请重新明确批准原范围，普通刷新不能替代批准。未提交新索引。',authorization_or_selection_changed:'会话许可或项目选择已变化。',read_unavailable:'本机读取暂不可用。',local_store_busy:'本机记录暂忙，未自动重试索引。',restart_no_commit:'旧授权不会跨重启复用。',execution_not_active:'任务已结束，未提交索引，需重新确认。',registration_changed:'原登记代次已发生变化。',selection_changed:'已切换项目。',user_cancelled:'用户已取消。'}
 state.textContent=(labels[j.state]||'状态未知')+'。'+(reasons[j.reason]||'')+(j.state==='completed'?' 结构记录 '+j.records+' 条，知识索引 '+j.passages+' 段。'+(j.resultCurrent===false?' 当前登记版本已另行改变，此处是历史任务回执。':''):'')+(j.updated?' · '+new Date(j.updated).toLocaleString('zh-CN',{timeZone:'Asia/Shanghai'}):'')
 if(j.sourceChanges){
  const c=j.sourceChanges,labels={added:'新增',removed:'删除',modified:'内容修改',replaced:'文件替换',unchanged:'未变'}
  state.append(document.createElement('br'),document.createTextNode('本次登记版本核对（仅已索引来源，实际读取 SHA-256）：'+Object.keys(labels).map(k=>labels[k]+' '+c.counts[k]).join('、')+'。不代表此后原文未变。'))
  for(const f of c.files){const item=document.createElement('span');item.textContent=labels[f.state]+'：'+f.file+' · 旧 SHA-256 '+(f.oldSha256||'无')+' · 新 SHA-256 '+(f.newSha256||'无');state.append(document.createElement('br'),item)}
 }else if(j.sourceChangesUnavailable){state.append(document.createElement('br'),document.createTextNode('版本变更收据无法核对，不展示可疑元数据。'))}
 if(activeIndex(previous)&&!activeIndex(j)&&previous.job===j.job){
  // 刷新请求等待期间可能开始新的读取，终态再次清理本页旧展示与票据。
  const old=ticket;clear('索引任务已结束，旧预览已清除，请重新确认读取。');if(old)post(old.s,'revoke',old.id).catch(()=>{});
  registryChanged();loadRegistry()
 }
}
function clearIndexJob(){
 ++indexSeq;clearTimeout(indexPoll);indexJob=null;indexReadRetries=0
 $('index-job-status').textContent='请先选择本会话已登记项目。';$('index-job-cancel').hidden=true
}
async function indexRequest(s,action,key,job){
 const r=await fetch('/api/projects',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({session:s,action,projectId:key,...(job?{job}:{})})})
 const x=await r.json();if(!r.ok&&!(action==='index_cancel'&&x.job)){const err=Error(x.error||'重索引状态暂不可用');err.status=r.status;throw err}
 return x.job
}
async function loadIndexJob(){
 clearTimeout(indexPoll)
 const s=owner(),key=selectedIndexKey,rev=++indexSeq
 if(!s||!key||$('project-picker').value!==key){clearIndexJob();return}
 try{
  const j=await indexRequest(s,'index_status',key)
  if(rev!==indexSeq||s!==owner()||key!==selectedIndexKey)return
  indexReadRetries=0;showIndexJob(j)
  if(activeIndex(j))indexPoll=setTimeout(loadIndexJob,1000)
 }catch(e){
   if(rev===indexSeq){
     if((e.status===503||e.status===409||!e.status)&&activeIndex(indexJob)&&indexReadRetries<3){
       indexReadRetries++;$('index-job-status').textContent='任务状态暂未核实，正在重新读取（不会重试索引）。';indexPoll=setTimeout(loadIndexJob,800)
     }else{indexJob=null;$('index-job-status').textContent=e.message+' 请刷新核对实际任务。';$('index-job-cancel').hidden=true}
   }
 }
}
async function startIndexJob(){
 const s=owner(),key=selectedIndexKey;if(registryBusy||indexStarting||activeIndex(indexJob)||!s||!key||$('project-picker').value!==key)return
 if(!confirm('再次同意仅在后台重新读取当前已选择的登记项目并更新索引？关闭此页面后仍可继续，原文件不修改；取消或授权失效会在提交前停止。服务重启不自动重试；来源已变化时旧引用拒绝读取，新版本提交后旧引用同样失效。'))return
 const old=ticket;clear('已清除此前的预览。请在项目索引状态中查看进度。');if(old)post(old.s,'revoke',old.id).catch(()=>{})
 registryChanged()
 indexStarting=true;const rev=++indexSeq
 $('project-refresh').disabled=true
 try{
   const j=await indexRequest(s,'index_start',key)
   if(rev!==indexSeq||s!==owner()||key!==selectedIndexKey)return
   indexStarting=false;showIndexJob(j)
   indexPoll=setTimeout(loadIndexJob,500)
 }catch(e){if(rev===indexSeq)$('index-job-status').textContent=e.message+' 请刷新核对。'}
 finally{indexStarting=false;if(rev===indexSeq&&!activeIndex(indexJob))$('project-refresh').disabled=false}
}
$('index-job-cancel').onclick=async()=>{
 const s=owner(),key=selectedIndexKey,j=indexJob;if(!activeIndex(j)||!s||!key)return
 $('index-job-cancel').disabled=true;clearTimeout(indexPoll)
 try{
  const actual=await indexRequest(s,'index_cancel',key,j.job)
  if(s===owner()&&key===selectedIndexKey)showIndexJob(actual)
 }catch(e){$('index-job-status').textContent=e.message+' 尚无法确认取消结果。';loadIndexJob()}
 finally{$('index-job-cancel').disabled=false}
}
$('project-picker').onchange=()=>{clearIndexJob();$('project-refresh').disabled=$('project-picker').value!==selectedIndexKey;if($('project-picker').value===selectedIndexKey)loadIndexJob()}

const registryStatus=text=>{$('project-registry-status').textContent=text};
async function projectAction(session,action,id){
 const r=await fetch('/api/projects',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({session,action,...(id?{projectId:id}:{})})});
 const x=await r.json();if(!r.ok)throw Error(x.error||'项目登记暂不可用');return x;
}
function unsupportedLabel(reason){return ({subdirectory_not_read:'子目录不遍历',pdf_parser_unavailable:'PDF未单独授权或不支持安全OCR',pdf_ocr_not_approved:'PDF未单独授权指定页',active_document_refused:'旧版或主动文档不读',image_ocr_not_approved:'图片OCR未单独授权',unsupported_format:'不支持格式'})[reason]||reason}
let pairRev=0;
function clearPair(){
 pairRev++;
 $('pair-state').textContent='';
 $('pair-options').replaceChildren();
 $('pair-weekly-result').replaceChildren();
 $('pair-today-result').replaceChildren();
 $('pair-confirm').hidden=true;
 $('pair-confirm').onclick=null;
}
for(const id of ['pair-a','pair-b','pair-details','pair-compare','pair-weekly','pair-today'])$(id).onchange=clearPair;
addEventListener('eva.projectRegistryChanged',clearPair);
addEventListener('storage',e=>{
 if(!e.key||['eva.activeSession','eva.accessChanged','eva.projectRegistryChanged'].includes(e.key))clearPair();
});
$('pair-preview').onclick=async()=>{
 clearPair();
 const session=owner(),rev=pairRev,state=$('pair-state'),projects=[$('pair-a').value,$('pair-b').value];
 if(!session||projects[0]===projects[1]){state.textContent='请选择两个不同项目。';return}
 async function send(action,args){
  try{
   const response=await fetch('/api/project-goals',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({session,action,...args})});
   const data=await response.json();
   if(!response.ok)throw Error();
   if(rev===pairRev&&session===owner())return data;
  }catch{if(rev===pairRev)state.textContent='授权、项目或日程已变化，请重新预览。'}
 }
 const compare=$('pair-compare').checked,weekly=$('pair-weekly').checked,today=$('pair-today').checked,details=$('pair-details').checked||compare||weekly||today;
 const ticket=await send('pair_preview',{projects,details,compare,weekly,today});
 if(!ticket||rev!==pairRev||ticket.details!==details||ticket.compare!==compare||ticket.weekly!==weekly||ticket.today!==today)return;
 const label=ticket.names.map((name,i)=>name+' ['+projects[i]+']').join(' 与 ');
 state.textContent=label+'。60 秒内确认，只比较明确绑定且同一分钟的任务。';
 $('pair-confirm').textContent=details?'确认只读时间、名称和任务ID':'确认只读两项目的未完成任务时间';
 if(compare){
  state.textContent+='将比较首个明确的一对一未来冲突，计算改期时也会读取两个项目以外的个人待办与周期规则占用，不写计划。';
  $('pair-confirm').textContent='确认只读两项目详情和个人日程占用';
 }
 if(weekly)state.textContent+='将按登记关联复盘两项目本周进度及下周待办，含目标和任务名称与ID，只读，不涉及外部日历。';
 if(today)state.textContent+='将只读查看今日登记任务、当前完成状态、到期/未定事项及同分钟冲突；不涉及外部日历。';
 if(details)state.textContent+='。详情最多20个时间点、每侧每点10项，仅本机显示，不传模型。';
 $('pair-confirm').hidden=false;
 $('pair-confirm').onclick=async()=>{
  $('pair-confirm').hidden=true;
  $('pair-confirm').onclick=null;
  const result=await send('pair_confirm',{token:ticket.token});
  if(!result||rev!==pairRev)return;
  const lines=result.conflicts.map(x=>new Date(x.minute).toLocaleString('zh-CN')+' · 两项目分别有 '+x.counts.join('、')+' 项任务');
  if(details){
   for(let i=0;i<result.conflicts.length;i++){
    const row=result.conflicts[i];
    if(!row.tasks)continue;
    lines[i]+=' | '+row.tasks.map((side,j)=>ticket.names[j]+': '+side.map(t=>'#'+t.id+' '+t.title+(t.titleTruncated?'…':'')).join('；')+(row.counts[j]>side.length?' (另'+(row.counts[j]-side.length)+'项)':'')).join(' | ');
   }
   if(result.detailTimesOmitted)lines.push('另'+result.detailTimesOmitted+'个时间点仅显示数量');
  }
  state.textContent=label+' · '+(lines.join('；')||'未发现同分钟冲突');
  if(compare)showAlternatives(result.alternatives,ticket.names);
  if(weekly)showWeeklyPair(result.weekly,ticket.names);
  if(today)showTodayPair(result.today,ticket.names);
 };
};
function showTodayPair(result,names){
 const box=$('pair-today-result');box.replaceChildren();
 const add=(tag,text)=>{const n=document.createElement(tag);n.textContent=text;box.append(n);return n};
 if(!result)return;
 const clock=t=>new Date(t).toLocaleString('zh-CN',{timeZone:'Asia/Shanghai'});
 add('h3','今日双项目日程简报');
 add('p','北京时间 '+result.date+' · 核对时刻 '+clock(result.captured)+'。按登记计划日期和当前完成状态，不代表实际执行时间或外部日历。');
 for(const [i,p] of result.projects.entries()){
  const c=p.counts;
  add('h4',names[i]+' · 今日 '+c.today+' 项，已完 '+c.done+' 项，未完 '+c.pending+' 项');
  add('p','今天已逾期 '+c.overdueToday+' 项；此前逾期转入 '+c.carryOver+' 项；未定时 '+c.undated+' 项。');
  const labels={today:'今日计划',carry_over:'此前逾期',undated:'未定时'};
  for(const task of p.items)add('p',labels[task.category]+' · '+(task.done?'当前已完':'当前未完')+' · 目标 #'+task.goalId+' / 任务 #'+task.id+' '+task.title+(task.titleTruncated?'…':'')+' · '+(task.due?clock(task.due):'未定时'));
  if(p.unresolved.length)add('p','登记来源待核目标：'+p.unresolved.map(x=>'#'+x).join('、')+'，不计入统计。');
  if(p.omitted)add('p','另有 '+p.omitted+' 项未展开，总数仍包含。');
 }
 add('h4','今日登记同分钟冲突 '+result.conflictTimeCount+' 处（仅未完成事项）');
 for(const row of result.conflicts)add('p',clock(row.minute)+' · '+row.tasks.map((side,i)=>names[i]+' '+side.map(x=>'#'+x.id+' '+x.title+(x.titleTruncated?'…':'')).join('、')+(row.counts[i]>side.length?'（另 '+(row.counts[i]-side.length)+' 项）':'')).join(' | '));
 if(result.conflictTimesOmitted)add('p','另有 '+result.conflictTimesOmitted+' 个冲突时点未展开。');
 add('p','同分钟是登记时间冲突，不代表实际活动重叠；未自动联查或调整。');
 const close=add('button','关闭今日简报');close.type='button';close.onclick=()=>box.replaceChildren();
}
function showWeeklyPair(result,names){
 const box=$('pair-weekly-result');box.replaceChildren();
 const add=(tag,text)=>{const n=document.createElement(tag);n.textContent=text;box.append(n);return n};
 if(!result)return;
 add('h3','双项目周度复盘');
 add('p','本周 '+result.thisWeek+' 至 '+result.nextWeek+'（不含）；下周至 '+result.endExclusive+'（不含）。按北京计划日期及当前完成状态统计，不代表实际完成日期或外部日历。');
 for(const [i,p] of result.projects.entries()){
  const c=p.counts;
  add('h4',names[i]+' · 目标累计完成 '+c.done+'/'+c.total);
  add('p','本周计划 '+c.thisWeekDue+' 项，其中当前已完成 '+c.thisWeekDone+' 项；逾期 '+c.overdue+' 项，本周剩余 '+c.thisWeekPending+' 项，未定时 '+c.undated+' 项，下周待办 '+c.nextWeekPending+' 项。');
  for(const g of p.goals)add('p','目标 #'+g.id+' '+g.title+' · '+g.done+'/'+g.total);
  if(p.unresolved.length)add('p','来源待核目标：'+p.unresolved.map(x=>'#'+x).join('、')+'，不计入已核实统计。');
  const labels={overdue:'先处理逾期',this_week:'本周剩余',undated:'先确认日期',next_week:'下周待办'};
  for(const task of p.priorities)add('p',labels[task.reason]+' · 目标 #'+task.goalId+' / 任务 #'+task.id+' '+task.title+' · '+(task.due?new Date(task.due).toLocaleString('zh-CN',{timeZone:'Asia/Shanghai'}):'未定时'));
  if(p.omitted)add('p','另有 '+p.omitted+' 项待办未展开；总数仍包含。');
  if(c.overdue||c.thisWeekPending||c.undated)add('p','延期风险：先核对逾期、本周剩余和未定时任务；未自动安排下周。');
 }
 const cancel=add('button','关闭周度复盘');cancel.type='button';cancel.onclick=()=>box.replaceChildren();
}
function showAlternatives(result,names){
 const box=$('pair-options');box.replaceChildren();
 const add=(tag,text)=>{const n=document.createElement(tag);n.textContent=text;box.append(n);return n};
 if(!result||result.status!=='proposal_only'){add('p','没有可比较的一对一未来冲突。');return}
 const clock=t=>new Date(t).toLocaleString('zh-CN',{timeZone:'Asia/Shanghai'});
 add('p','仅比较 '+clock(result.minute)+' 的冲突。按本地登记时段估算：未来7天、07:00—22:00，每项30分钟；外部日历未知。');
 const status=add('p','请选择一个备选方案，或者取消。');
 const picks=[];
 for(const option of result.options){
  const name=names[option.side];
  if(option.status!=='proposal_only'){add('p',name+'：未找到可展示的完整避冲方案。');continue}
  add('p',name+' · 目标 #'+option.goalId+' · '+option.items.length+' 项拟调整，'+option.completedPreserved+' 项已完成保留，'+option.unresolved+' 项仍待核；另一项目不改。');
  for(const item of option.items){
   const reason=({registered_conflict_or_outside_window:'登记冲突或超出时段',not_scheduled:'未安排',past_slot:'原时段已过'})[item.reason]||item.reason;
   add('p','#'+item.id+' '+item.title+(item.titleTruncated?'…':'')+'：'+(item.before?clock(item.before):'未安排')+' → '+clock(item.due)+'（'+reason+'）');
  }
  const button=add('button','选择 '+name+' 方案（不写入）');picks.push(button);
  button.type='button';button.onclick=()=>{for(const b of picks)b.disabled=true;status.textContent='已选择 '+name+' 的本次只读方案，尚未改期。如需执行，请另行进入目标改期确认。'};
 }
 const cancel=add('button','取消本次比较');cancel.type='button';cancel.onclick=()=>{box.replaceChildren();$('pair-state').textContent='已取消比较，未改日程。';};
}
function displayRegistry(data){
 clearPair();
 $('pair-box').hidden=!data.pairEnabled||data.projects.length<2;
 for(const id of ['pair-a','pair-b'])$(id).replaceChildren(new Option('请选择项目',''),...data.projects.map(p=>new Option(p.name,p.id)));

 const picker=$('project-picker');picker.replaceChildren();
 for(const p of data.projects){const o=document.createElement('option');o.value=p.id;o.textContent=p.name+' · '+p.records+' 条结构记录'+(p.kbIndexed?' · '+p.passages+' 段知识索引':' · 知识库待重索引');picker.append(o)}
 if(data.selected)picker.value=data.selected;
 const selected=data.projects.find(x=>x.id===data.selected);
 if(selectedIndexKey!==(selected?.id||null)){clearIndexJob();selectedIndexKey=selected?.id||null}
 registryStatus(selected?'当前已选择：'+selected.name+'；结构记录未纳入 '+selected.omitted+' 行，未解析 '+selected.unsupported+' 个文件/目录。'+
  (selected.kbIndexed?' 上次登记知识索引 '+selected.passages+' 段（未核对原文件是否改变）。'+(selected.unsupportedFiles||[]).map(x=>x.file+'（'+unsupportedLabel(x.reason)+'）').join('；'):' 知识库需要明确重新索引。'):
  (data.projects.length?'请选择已登记项目。':'暂无本会话已登记项目。'));
 for(const id of ['project-select','project-remove'])$(id).disabled=registryBusy||!picker.options.length;
 $('project-refresh').disabled=registryBusy||!selectedIndexKey||activeIndex(indexJob);loadIndexJob();
}
async function loadRegistry(){
 const s=owner(),rev=++registrySeq;
 if(!s){displayRegistry({projects:[]});return}
 try{const x=await projectAction(s,'list');if(rev===registrySeq&&s===owner())displayRegistry(x)}
 catch(e){if(rev===registrySeq&&s===owner())registryStatus(e.message)}
}
async function registryChange(action){
 const s=owner(),id=$('project-picker').value;
 if(!s||!id||registryBusy)return;
 if(action==='refresh'&&!confirm('重新读取此已授权目录并更新索引？旧项目引用将失效。'))return;
 if(action==='remove'&&!confirm('撤回此项目目录授权并删除本机索引？原始文件不会删除。'))return;
 registryChanged()
 const old=ticket;clear('正在更新项目登记…');if(old)post(old.s,'revoke',old.id).catch(()=>{});
 registryBusy=true;const rev=++registrySeq;
 for(const k of ['project-select','project-refresh','project-remove','project-read','project-review','kb-search','report-draft'])$(k).disabled=true;
 try{const x=await projectAction(s,action,id);if(rev===registrySeq&&s===owner()){registryBusy=false;displayRegistry(x);$('project-status').textContent=action==='remove'?'项目索引已移除，源文件保留。':'登记已更新，请重新预览。'}}
 catch(e){if(rev===registrySeq&&s===owner())registryStatus(e.message)}
 finally{registryBusy=false;registryChanged();$('project-read').disabled=$('project-review').disabled=$('kb-search').disabled=$('report-draft').disabled=false;loadRegistry()}
}
$('project-select').onclick=()=>registryChange('select');
$('project-refresh').onclick=startIndexJob;
$('project-remove').onclick=()=>registryChange('remove');

function showOwner(){
 const id=owner();$('project-registration-code').textContent=id||'尚未选择';let label='已选对话';
 try{const sessions=JSON.parse(localStorage.getItem('eva.sessions'));label=sessions?.find(x=>x.id===id)?.label||label}catch(_){}
 $('project-owner').textContent=id?'本次只读范围：'+label+' · 项目名称将在授权确认时显示。':'尚未选择对话，请从主页选择并授权。';
}
showOwner();loadRegistry();
if(location.hash==='#today-review'&&!$('project-review-question').value.trim()){
 $('project-review-question').value='结合当前已选择登记项目与今天剩余待办，核对需要确认的事项。'
 $('project-review-scope').value='今天';$('project-review-memory').checked=false;$('project-review-experience').checked=false
 $('review-launch-panel').hidden=false;$('review-launch-status').textContent='来自今日关注，仅填写只读复盘目标。请核对当前项目选择，尚未读取原文；必须独立预览并确认。'
}

// A local, one-navigation hint from the suggestion card. Never a permission or evidence grant.
let launchHint=null,launchSeq=0;
function clearLaunch(message=''){
 launchHint=null;++launchSeq;
 $('review-launch-panel').hidden=!message;$('review-launch-status').textContent=message;
 $('review-launch-sources').replaceChildren()
}
async function checkLaunch(hint,initial=false){
 const rev=++launchSeq;
 if(!hint||hint.owner!==owner()||!/^[a-f0-9]{64}$/.test(hint.signature||'')){
  clearLaunch('建议导航线索已失效，请自行填写目标。');return false
 }
 try{
  const res=await fetch('/api/proactive',{cache:'no-store'}),d=await res.json();
  if(rev!==launchSeq)return false;
  if(hint.owner!==owner()){clearLaunch();return false}
  const card=res.ok&&d.enabled&&!d.quiet&&d.cards.find(c=>c.kind==='conflict'&&c.signature===hint.signature);
  if(!card){clearLaunch('原主动建议已变化、已读或已暂停。请核对待办，或另行填写新目标。');return false}
  launchHint=hint;const panel=$('review-launch-panel'),list=$('review-launch-sources');
  panel.hidden=false;list.replaceChildren();
  $('review-launch-status').textContent='来自刚核对的本地主动冲突建议。此处仅作导航线索，非本次复盘证据；结果以独立确认后重新读取为准。尚未读取项目原文或长期记忆。';
  for(const source of card.sources)put(list,'li',source.id+(source.kind==='rule'?('号周期'+({reminder:'提醒',brief:'简报',evening:'回顾',plan:'行动建议'})[source.ruleKind]):'号待办')+' · '+source.title+' · '+new Date(Date.parse(source.due)+8*3600000).toISOString().slice(0,16).replace('T',' ')+' 北京时间');
  if(initial&&!$('project-review-question').value.trim()&&!ticket){
   $('project-review-question').value='结合我的项目分歧偏好与所选日程，核对登记项目和提醒冲突，给出下一步只读建议。';
   $('project-review-scope').value='未来7天';
   $('project-review-memory').checked=false;$('project-review-experience').checked=false
  }
  return true
 }catch(_){if(rev===launchSeq)clearLaunch('无法核对原建议，请自行检查待办。');return false}
}
try{
 const raw=sessionStorage.getItem('eva.reviewLaunch');sessionStorage.removeItem('eva.reviewLaunch');
 if(raw&&location.hash==='#project-title')checkLaunch(JSON.parse(raw),true)
}catch(_){clearLaunch()}

function put(parent,tag,text){const n=document.createElement(tag);n.textContent=text;parent.append(n);return n}
function kbLocation(item){
 return (item.locator==='csv_cell'?item.file+' · CSV 第 '+item.row+' 行 · 第 '+item.column+' 列 · 字面值':item.file+' · '+(item.locator==='xlsx_cell'?'工作表 '+item.sheet+' · 单元格 '+item.cell+' · 行 ':item.locator==='pdf_ocr_line'?'PDF 第 '+item.page+' 页 OCR 行 ':item.locator==='ocr_line'?'OCR 行 ':item.locator==='pptx_table_cell_paragraph'?'幻灯片 '+item.slide+' 页 XML表格 '+item.table+' 行 '+item.row+' 单元格 '+item.cell+' · 静态段 ':/^pptx_slide_[0-9]+_paragraph$/.test(item.locator)?'幻灯片第 '+item.locator.split('_')[2]+' 页 · 静态文本段落 ':item.locator==='docx_table_cell_paragraph'?'正文直系表格 '+item.table+' · XML行 '+item.row+' · XML单元格 '+item.cell+' · 格内段落 '+item.cellParagraph+' · 正文全局段落 ':item.locator==='docx_table_unmapped_paragraph'?'复杂表格未定位 · 正文全局段落 ':item.locator==='paragraph'?'正文段落 ':'行 ')+item.number)+
     ' · 字符 '+item.start+'–'+item.end
}
function kbSourceLink(parent,by,ref,prefix='kb-source-'){
 const item=by.get(ref);if(!item)return;
 const a=put(parent,'a','查看 '+kbLocation(item)+' ');a.href='#'+prefix+ref
}
function showPartialEvidence(box,coverage,prefix='kb-partial-'){
 const partial=coverage?.partialEvidence;
 if(!['incomplete','no_cross_file_evidence'].includes(coverage?.state)||!partial?.items?.length)return;
 const by=new Map(partial.items.map(item=>[item.ref,item]));
 put(box,'h3',coverage.state==='incomplete'?'仅部分词项有原文定位':'词项分别有原文定位（未形成联合证据）');
 put(box,'p','以下只显示各词项的字面命中。没有满足全部条件的结果，不支持完整结论或跨文档关系，也不提供摘录保存。');
 const terms=put(box,'ul','');
 for(const entry of partial.termEvidence){
  const row=put(terms,'li',entry.term+'：');
  for(const ref of entry.refs)kbSourceLink(row,by,ref,prefix)
 }
 const detail=put(box,'ol','');
 for(const item of partial.items){
  const row=put(detail,'li',kbLocation(item));row.id=prefix+item.ref;
  put(row,'small','文件 '+item.file_id+' · 内容版本 SHA-256 '+item.content_sha256+' · 来源 '+item.ref);
  put(row,'blockquote',item.quote).className='kb-quote';
  if(item.ocr)put(row,'small','OCR机器识别，未经人工核对；引擎未提供置信度。');
 }
}
let reportTicket=null;
async function reportPost(s,action,token){
 const res=await fetch('/api/agent/report',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({session:s,action,token})});
 return res.json()
}
function discardReport(){const t=reportTicket;reportTicket=null;if(t)reportPost(t.s,'cancel',t.token).catch(()=>{})}
function clear(message=''){discardReport();$('project-results').replaceChildren();$('project-status').textContent=message;$('project-confirm').hidden=$('project-cancel').hidden=true;$('project-read').disabled=$('project-review').disabled=$('kb-search').disabled=$('report-draft').disabled=false;ticket=null;++gen}
async function post(session,action,id,extra={}){const r=await fetch('/api/agent/project-preview',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({session,action,...(id?{requestId:id}:{}),...extra})});return r.json()}
async function prepare(action,extra={}){
 if(registryBusy)return;
 clear();const rev=gen,s=owner();
 if(!s){clear('请先在主页选择会话并授权。');return}
 $('project-read').disabled=$('project-review').disabled=$('kb-search').disabled=$('report-draft').disabled=true;$('project-status').textContent='正在核对本会话的项目登记与授权…';
 try{const x=await post(s,action,null,extra);if(rev!==gen||s!==owner())return;
 if(x.state!=='await_consent'){clear(x.note||'未授权');return}
 ticket={s,id:x.requestId};$('project-status').textContent=x.note;
 $('project-confirm').textContent=action==='prepare_report'?'同意读取项目来源及待办并预览周报（不保存）':action==='prepare_kb'?'同意仅本次检索登记项目关键词':action==='prepare_personal_review'?'同意仅本次读取相关确认记忆、项目及所选日程':(action==='prepare_review'?'同意仅本次读取项目及所选日程':'同意仅本次读取原记录');
 $('project-confirm').hidden=$('project-cancel').hidden=false;
 }catch(_){if(rev===gen)clear('未收到授权。')}
}
$('project-read').onclick=()=>{clearLaunch();prepare('prepare_project')};
$('report-draft').onclick=()=>{clearLaunch();prepare('prepare_report')};
$('kb-search').onclick=()=>{
 const question=$('kb-query').value.trim();
 if(!question){clear('请输入要检索的本地关键词。');return}
 clearLaunch();prepare('prepare_kb',{question})
}
$('kb-query').oninput=()=>{
 const old=ticket;if(old){clear('关键词已变化，请重新预览确认。');post(old.s,'revoke',old.id).catch(()=>{})}
};
$('project-review').onclick=async()=>{
 if(launchHint){$('project-review').disabled=true;const ok=await checkLaunch(launchHint);$('project-review').disabled=false;if(!ok){clear('原建议已失效，不自动提交复盘。请重新输入目标。');$('project-review-question').value='';return}}
 const question=$('project-review-question').value.trim(),scope=$('project-review-scope').value;
 if(!question){clear('请填写本次具体目标。');return}
 prepare($('project-review-memory').checked?'prepare_personal_review':'prepare_review',
         {question,scope,...($('project-review-experience').checked?{useExperience:true}:{})})
}
$('project-review-question').oninput=$('project-review-scope').onchange=$('project-review-memory').onchange=$('project-review-experience').onchange=()=>{
 const t=ticket;if(!t)return;clear('目标、日程或记忆授权范围已变化，请重新预览确认。');post(t.s,'revoke',t.id).catch(()=>{})
};
$('project-confirm').onclick=async()=>{
 const t=ticket,rev=gen;if(!t||t.s!==owner())return;
 if(launchHint){$('project-confirm').disabled=true;const ok=await checkLaunch(launchHint);$('project-confirm').disabled=false;if(!ok){
  clear('原建议已失效，本次复盘确认已取消。');post(t.s,'revoke',t.id).catch(()=>{});return
 }}
 if(rev!==gen||t!==ticket||t.s!==owner())return;
 $('project-confirm').hidden=true;$('project-status').textContent='正在核对登记原文和内容版本…';
 try{
  const x=await post(t.s,'confirm',t.id);if(rev!==gen||t.s!==owner())return;clear(x.note||'本次只读结果（已登记原文）');$('project-review-experience').checked=false;
  if(x.completion==='registered_project_weekly_report'&&x.report){
   const box=$('project-results'),d=x.report;
   const canSave=d.saveAvailable===true&&typeof d.token==='string'&&d.token.length>=12&&typeof d.outputDirectory==='string';
   reportTicket=canSave?{s:t.s,token:d.token}:null;
   put(box,'h3','周报草稿（待人工核对，尚未写文件）');
   put(box,'p','登记来源 '+d.sourceCount+' 条；待办 '+d.taskCount+' 项；待核冲突 '+d.conflictCount+' 项。'+(canSave?' 保存目录 '+d.outputDirectory:' 未配置获准保存目录，仅可预览。'));
   const preview=put(box,'pre',d.text);preview.style.whiteSpace='pre-wrap';preview.id='report-text';
   const draft=reportTicket;
   const save=put(box,'button','确认保存 TXT');save.type='button';save.id='report-save';
   const word=put(box,'button','确认保存 Word 文档');word.type='button';word.id='report-save-docx';
   const cancel=put(box,'button','取消草稿');cancel.type='button';cancel.id='report-discard';
   const status=put(box,'p','');status.setAttribute('role','status');status.id='report-save-status';
   cancel.onclick=()=>{if(reportTicket===draft&&preview.isConnected){clear('已取消周报草稿，未写入文件。')}};
   if(!canSave){save.disabled=word.disabled=true;status.textContent='未配置获准目录，仅可预览。';return}
   async function saveReport(action){
    if(!draft||draft!==reportTicket||draft.s!==owner()||!preview.isConnected||preview.textContent!==d.text)return;
    reportTicket=null;save.disabled=word.disabled=cancel.disabled=true;
    try{const result=await reportPost(draft.s,action,draft.token);
     if(draft.s!==owner()||!preview.isConnected)return;
     if(result.state!=='saved'){status.textContent=result.note||'保存未确认，不自动重试。';return}
     status.textContent='已保存并读回 '+result.filename+' · SHA-256 '+result.sha256;
     const data=action==='save_docx'?Uint8Array.from(atob(result.docxBase64),c=>c.charCodeAt(0)):new TextEncoder().encode(result.text);
     if(data.length!==result.bytes)throw Error('size');
     const dl=put(box,'button','下载已保存的周报');dl.type='button';dl.id='report-download';
     dl.onclick=()=>{
      if(draft.s!==owner()||!preview.isConnected)return;
      const u=URL.createObjectURL(new Blob([data],{type:result.format}));
      const a=document.createElement('a');a.href=u;a.download=result.filename;a.click();setTimeout(()=>URL.revokeObjectURL(u),1000)}
    }catch(_){status.textContent='保存回执未确认，请核查指定目录，不会自动重试。'}
   }
   save.onclick=()=>saveReport('save');
   word.onclick=()=>saveReport('save_docx');
   return
  }
  if(x.completion==='registered_project_kb_search'){
   const d=x.observations.find(o=>o.tool==='project.search_passages').data,box=$('project-results'),by=new Map(d.items.map(item=>[item.ref,item]));
   put(box,'h3',d.cellAddress?'本次单元格坐标检索 · 已登记原文':'本次关键词检索 · 已登记原文');
   if(d.cellAddress)put(box,'p','单元格 '+d.cellAddress+'：仅匹配本次结果范围内获准工作表的字面索引，命中 '+d.matchedPassages+' 条，展示 '+d.items.length+' 条。');
   else put(box,'p',(d.method==='lexical_cross_document_evidence'?'跨文件词项证据：':'词法 AND 匹配：')+d.matchedFiles+' 个文件、'+d.matchedPassages+' 段，展示 '+d.items.length+' 段；索引 '+d.indexedPassages+' 段。'+(d.truncated?' 结果有界，未展示全部。':''));
   if(Number.isInteger(d.matchedContentVersions)&&Number.isInteger(d.shownContentVersions)&&d.matchedContentVersions>0&&d.matchedContentVersions<=d.matchedFiles&&d.shownContentVersions<=d.matchedContentVersions){
     put(box,'p','命中文件按原始 SHA-256 区分为 '+d.matchedContentVersions+' 种字节版本，展示 '+d.shownContentVersions+' 种。相同摘要的文件副本不作为额外独立来源，不同摘要也不证明来源独立。');
    }
    put(box,'p','出处是本次实际读取的文件快照，不代表文档内容已经核实。若原文变更或删除，须重新索引和检索；这里不启动Office或打开外链。');
   if(d.method==='lexical_cross_document_evidence'){
    put(box,'p','没有单段包含所有词项；以下是各词项分别定位的原文证据，不表示来源独立、同一对象或跨文档结论。');
    const map=put(box,'ul','');for(const entry of d.coverage.termEvidence){const row=put(map,'li',entry.term+'：');for(const ref of entry.refs)kbSourceLink(row,by,ref)}
   }else if(!d.items.length&&d.cellAddress){put(box,'p','该坐标未命中字面索引；不代表单元格不存在、空白或为零，也不读取公式缓存。');}
   else if(!d.items.length){put(box,'p','没有同时包含所有关键词的段落，也未找到完整的跨文件词项证据。');if(d.coverage?.missingTerms?.length)put(box,'p','未匹配词项：'+d.coverage.missingTerms.join('、'));showPartialEvidence(box,d.coverage)}
   if(d.comparison?.state==='parallel_evidence_only'){
    put(box,'p','同主题跨文件原文并列：优先每份文件一段；不自动判定一致、冲突或独立来源。');
    const groups=put(box,'ul','');
    for(const file of d.comparison.files){const row=put(groups,'li',file.file+' · 匹配 '+file.matchedPassages+' 段 ');for(const ref of file.refs)kbSourceLink(row,by,ref)}
   }
   for(const mismatch of d.comparison?.periodMismatches||[]){
    const line=put(box,'p',mismatch.metric+'期间不同，未比较金额。');
    for(const p of mismatch.periods){put(line,'span',' '+p.year+'年度 ');kbSourceLink(line,by,p.ref)}
   }
   for(const review of d.comparison?.amountReviews||[]){
    const line=put(box,'p',review.metric+'金额不同，请核对期间和口径。');
    for(const entry of review.entries){
     put(line,'span',' '+entry.amount+review.unit+' ');
     kbSourceLink(line,by,entry.ref);
    }
   }
   const hits=put(box,'ol',''),detail=put(box,'ol','');
   for(const item of d.items){
    const where=kbLocation(item);
    const row=put(hits,'li',where+' '),link=put(row,'a','查看对应原文快照');link.href='#kb-source-'+item.ref;
    const source=put(detail,'li',where);source.id='kb-source-'+item.ref;
    put(source,'small','文件 '+item.file_id+' · 内容版本 SHA-256 '+item.content_sha256+' · 来源 '+item.ref);
    const quote=put(source,'blockquote',item.quote);quote.className='kb-quote';
    if(item.locator==='xlsx_cell')put(source,'small',({text:'表格原始文字',number_raw:'原始存储数值（未解释日期/格式）',boolean_raw:'原始布尔值（0/1）'})[item.valueType]||'表格字面值');
    if(item.ocr){
     const o=item.ocr;if(item.locator==='pdf_ocr_line')put(source,'p','PDF 第 '+item.page+' 页（PDF页面 '+o.pageWidth+'×'+o.pageHeight+' DIP；实际渲染SHA-256 '+o.render_sha256+'）。');put(source,'p','OCR机器识别，未经人工核对；引擎未提供置信度。实际栅格 '+o.width+'×'+o.height+' 像素；该行框(x,y,w,h)：'+o.box.join(', '));
     const ns='http://www.w3.org/2000/svg',svg=document.createElementNS(ns,'svg');svg.setAttribute('viewBox','0 0 '+o.width+' '+o.height);svg.setAttribute('width','240');svg.setAttribute('role','img');svg.setAttribute('aria-label','原图尺寸与OCR定位示意，不是截图');
     const rect=document.createElementNS(ns,'rect');rect.setAttribute('x',o.box[0]);rect.setAttribute('y',o.box[1]);rect.setAttribute('width',o.box[2]);rect.setAttribute('height',o.box[3]);rect.setAttribute('fill','none');rect.setAttribute('stroke','red');rect.setAttribute('stroke-width','4');svg.appendChild(rect);source.appendChild(svg);
    }

   }
   for(const p of d.pdfNoTextPages||[])put(box,'p',p.file+' PDF 第 '+p.page+' 页 OCR 未识别文本，不代表该页无内容；原文件 SHA-256 '+p.content_sha256+' · 渲染 SHA-256 '+p.render_sha256);
   for(const x of d.xlsxSources||[])put(box,'p','表格 '+x.file+' · 工作表 '+x.sheet+' · 字面单元格 '+x.literalCells+'；未索引公式/缓存 '+x.omittedFormulas+'，错误单元格 '+x.omittedErrors+'。其他工作表不读取正文；数值未格式化或计算。');
   if(d.unsupported.length)put(box,'p','未解析：'+d.unsupported.map(z=>z.file+'（'+unsupportedLabel(z.reason)+'）').join('；'));
   if(d.conflicts?.length){
    put(box,'h3','同日同题已登记决策冲突（未解决）');
    for(const c of d.conflicts){put(box,'p',c.date+' · '+c.topic+' · 不自动选择胜出决策');const ul=put(box,'ol','');for(const r of c.statements){const n=put(ul,'li',r.file+' 第'+r.line+'行');n.id='kb-conflict-'+r.ref;put(n,'small','版本 SHA-256 '+r.content_sha256+' · 来源 '+r.ref);put(n,'blockquote',r.quote)}}
    if(d.conflictsTruncated)put(box,'p','冲突展示有界，未展示全部。');
   }
   return
  }
  if(!['registered_project_preview','registered_project_agenda_review','registered_personal_project_review'].includes(x.completion))return;
  const d=x.observations.find(o=>o.tool==='project.preview_records').data,box=$('project-results'),by=new Map(d.records.map(x=>[x.ref,x]));
  function link(parent,key,text){const a=put(parent,'a',text);a.href='#source-'+key}
  if(x.completion==='registered_personal_project_review'){
   put(box,'h3','本次相关的已确认记忆');
   const memory=x.observations.find(o=>o.tool==='memory.recall').data,ul=put(box,'ul','');
   for(const item of memory.items){const n=put(ul,'li',item.text);n.id='memory-source-'+item.id;put(n,'small',item.source)}
   if(!memory.items.length)put(ul,'li','没有匹配且有确认来源的记忆，不推断偏好。');
   if(memory.omitted)put(box,'p','未使用的旧来源不明或超出范围记录：'+memory.omitted+' 条。');
   const a=put(box,'a','返回主页查看、纠正或删除长期记忆');a.href='/#memory-heading';
  }
  put(box,'h3','摘要 · 登记原文');
  const summaries=put(box,'ul','');
  for(const key of d.summaries){const n=put(summaries,'li',by.get(key).quote+' ');link(n,key,'查看原记录')}
  if(!d.summaries.length)put(summaries,'li','没有登记的摘要。');
  put(box,'h3','时间线 · 事件、决策及出处');
  const records=put(box,'ol','');
  for(const r of d.records){const n=put(records,'li',r.file+' 第'+r.line+'行：'+r.quote);n.id='source-'+r.ref;put(n,'small','记录 '+r.ref+' · 文件 '+r.file_id+' · 内容版本 '+r.content_sha256)}
  put(box,'h3','待核对的冲突');
  const conflicts=put(box,'ul','');
  for(const c of d.conflicts){const n=put(conflicts,'li','未解决，请核对：');for(const key of c.refs)link(n,key,by.get(key).quote+' ')}
  if(!d.conflicts.length)put(conflicts,'li','当前登记记录无待核对冲突。');
  put(box,'p','未纳入的未确认记录：'+d.excluded+' 条')
  if(x.completion==='registered_project_agenda_review'||x.completion==='registered_personal_project_review'){
   put(box,'h3','本次实际日程观察');
   function taskSource(ul,t){
    const n=put(ul,'li',t.id+'号待办 · '+t.title+' · '+new Date(Date.parse(t.due)+8*3600000).toISOString().slice(0,16).replace('T',' ')+' 北京时间 ');
    const a=put(n,'a','去主页核对当前待办');a.href='/#task-'+t.id
   }
   for(const ob of x.observations){
    if(ob.tool==='tasks.list'){
     const ul=put(box,'ul','');if(!ob.data.items.length)put(ul,'li','所选范围无已登记未到期提醒。');
     for(const t of ob.data.items)taskSource(ul,t);
    }
    if(ob.tool==='tasks.conflicts'){
     put(box,'p',ob.data.text);
     if(ob.data.sources?.length){
      const ul=put(box,'ul','');for(const t of ob.data.sources)taskSource(ul,t);
      if(ob.data.periodicCount)put(box,'p','同一时刻另有 '+ob.data.periodicCount+' 条周期提醒。')
      if(ob.data.sourceCount>ob.data.sources.length)put(box,'p','同组仅展示前 '+ob.data.sources.length+' 项。')
     }
    }
   }
   put(box,'p','本次复盘未联网，未使用外部搜索结果，可信外部引用 0 条。');
   put(box,'h3','有限复盘建议');
   for(const n of x.reviewNotes||[]){const p=put(box,'p',n.text+' ');for(const key of n.refs||[])link(p,key,'查看对应记录 ');for(const id of n.memoryRefs||[]){const a=put(p,'a','查看确认记忆 ');a.href='#memory-source-'+id}}
   if(x.experience){
    put(box,'h3','本次流程经验参考');
    put(box,'p',x.experience.note);
    if(x.experience.state==='considered')put(box,'p','经验 #'+x.experience.id+' · '+x.experience.label+
      ' · '+(x.experience.match==='exact'?'相同目标':'相似目标主题')+' · 来源任务 '+x.experience.sourceRequest+' · '+x.experience.sourceTime)
   }
   put(box,'p','实际工具顺序：'+x.observedTools.join(' → '));
   for(const e of x.toolErrors||[])put(box,'p','本次 '+e.tool+' 未取得完整证据，已尝试其他只读工具；不补造结果。');
   if(x.feedbackToken)feedbackForm(box,t.s,x)

  }
 }catch(_){if(rev===gen)clear('未收到只读结果。')}
}
// Only an actual completed host response provides a signed, short-lived feedback receipt.
const experienceLabels={'tasks.list':'优先查看所选日程待办列表','tasks.conflicts':'优先核对所选日程同分钟冲突'};
let experienceSeq=0;
async function expAction(s,action,extra={}){
 const response=await fetch('/api/experiences',{method:'POST',headers:{'Content-Type':'application/json'},
  body:JSON.stringify({session:s,action,...extra})});
 const data=await response.json();if(!response.ok)throw Error(data.error||'反馈操作未完成');return data;
}
function ratingSelect(parent,value=''){
 const select=put(parent,'select','');select.setAttribute('aria-label','用户评价');
 for(const [key,label] of [['','请选择评价'],['correct','正确'],['incorrect','不正确']]){
  const o=put(select,'option',label);o.value=key
 }
 select.value=value;return select
}
function reasonInput(parent,value=''){
 const input=put(parent,'textarea','');input.maxLength=160;input.rows=2;
 input.placeholder='说明原因（1–160字）';input.setAttribute('aria-label','反馈原因');input.value=value;return input
}
function feedbackForm(box,s,result){
 const form=put(box,'section','');form.id='experience-feedback';
 put(form,'h3','评价本次结果');
 put(form,'p','系统已交付只读结果。实际成功观察：'+result.observedTools.join(' → ')+'；未取得：'+
  ((result.toolErrors||[]).map(e=>e.tool).join('、')||'无记录')+'。以下是你的评价，不改变既有结果。');
 const rating=ratingSelect(form),reason=reasonInput(form),save=put(form,'button','保存本人反馈'),status=put(form,'p','');
 status.setAttribute('role','status');
 save.onclick=async()=>{
  if(s!==owner()||!rating.value||!reason.value.trim()){status.textContent='请选择评价并填写原因。';return}
  save.disabled=true;
  try{
   await expAction(s,'save',{token:result.feedbackToken,rating:rating.value,reason:reason.value});
   if(s!==owner())return;
   status.textContent='已保存反馈，尚未启用任何经验。可在下方单独确认。';
   rating.disabled=reason.disabled=true;
   $('experience-manager').open=true;loadExperience();
  }catch(e){if(s===owner()){save.disabled=false;status.textContent=e.message}}
 }
}
async function loadExperience(){
 const s=owner(),rev=++experienceSeq,list=$('experience-list'),status=$('experience-status');
 list.replaceChildren();if(!s){status.textContent='请先选择会话。';return}
 try{
  const data=await expAction(s,'list');if(rev!==experienceSeq||s!==owner())return;
  status.textContent=data.items.length?'反馈与流程经验 · '+data.items.length+' 条':'尚无本人反馈。';
  for(const item of data.items){
   const row=put(list,'section','');row.className='experience-row';row.id='experience-'+item.id;
   put(row,'h4','反馈 #'+item.id+' · '+(item.rating==='correct'?'本人认为正确':'本人认为不正确'));
   put(row,'p','来源任务 '+item.request_id+' · '+item.completed_at+' · '+item.scope+
       ' · 系统状态：'+(item.result_state==='read_only_completed'?'实际交付只读结果':item.result_state));
   put(row,'p','成功观察：'+item.tools.join(' → ')+'；未取得：'+(item.tool_errors.map(e=>e.tool+' '+e.state).join('、')||'无记录'));
   put(row,'p','本人反馈原因：'+item.reason);
   put(row,'p',(item.active?'经验已启用：'+experienceLabels[item.preferred_tool]:'经验未启用或已撤销')+
      (item.eligible?'':'（当前会话未授权或项目登记来源已改变，本次不可使用）'));
   const choice=put(row,'select','');choice.setAttribute('aria-label','选择只读经验');
   for(const [key,label] of Object.entries(experienceLabels)){const o=put(choice,'option',label);o.value=key}
   if(item.preferred_tool)choice.value=item.preferred_tool;
   const apply=put(row,'button','确认启用所选流程经验'),stop=put(row,'button','撤回经验');
   stop.className='quiet';stop.disabled=!item.active;apply.disabled=!item.eligible;
   const rating=ratingSelect(row,item.rating),reason=reasonInput(row,item.reason);
   const amend=put(row,'button','更正反馈（停用旧经验）'),remove=put(row,'button','删除反馈与经验');
   remove.className='quiet';amend.className='quiet';
   async function change(action,extra={}){
    if(s!==owner())return;for(const control of row.querySelectorAll('button,textarea,select'))control.disabled=true;
    try{
     await expAction(s,action,{id:item.id,version:item.version,...extra});
     if(s===owner())loadExperience()
    }catch(e){if(s===owner()){await loadExperience();status.textContent=e.message}}
   }
   apply.onclick=()=>change('activate',{tool:choice.value});
   stop.onclick=()=>change('revoke');
   amend.onclick=()=>change('correct',{rating:rating.value,reason:reason.value});
   remove.onclick=()=>{if(confirm('删除这条反馈与经验？原任务结果不改变。'))change('delete')};
  }
 }catch(e){if(rev===experienceSeq&&s===owner())status.textContent=e.message}
}
$('experience-refresh').onclick=loadExperience;loadExperience();
$('project-cancel').onclick=()=>{const t=ticket;clear('已取消本次展示。');$('project-review-experience').checked=false;if(t)post(t.s,'revoke',t.id).catch(()=>{})}
window.addEventListener('storage',e=>{if(['eva.activeSession','eva.accessChanged','eva.projectRegistryChanged'].includes(e.key)||e.key===null){$('project-cancel').click();$('project-review-memory').checked=false;$('project-review-experience').checked=false;clearLaunch();showOwner();loadRegistry();
if(location.hash==='#today-review'&&!$('project-review-question').value.trim()){
 $('project-review-question').value='结合当前已选择登记项目与今天剩余待办，核对需要确认的事项。'
 $('project-review-scope').value='今天';$('project-review-memory').checked=false;$('project-review-experience').checked=false
 $('review-launch-panel').hidden=false;$('review-launch-status').textContent='来自今日关注，仅填写只读复盘目标。请核对当前项目选择，尚未读取原文；必须独立预览并确认。'
}
loadExperience()}});


}
