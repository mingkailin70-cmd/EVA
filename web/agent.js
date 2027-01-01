
'use strict';
const $ = id => document.getElementById(id);
const session = crypto.randomUUID();
let activeId = null;
let decisionBusy = false;
const writeStatus = text => { $('agent-status').textContent = text; };
function put(parent, kind, text){
  const n=document.createElement(kind); n.textContent=text; parent.append(n); return n;
}
async function post(path,payload,keepalive=false){
  const res=await fetch(path,{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({session,...payload}),redirect:'error',keepalive});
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
    let check=false;
    decisionBusy=true;yes.disabled=no.disabled=true;$('agent-start').disabled=true;
    try{
      const r=await post('/api/agent/decision',{proposal:d.proposal,action});
      check=action!=='dismiss' && ['verify_required','unverified'].includes(r.state);
      writeStatus(r.text || r.note || r.error || '请刷新待办核对。');
    }catch(_){
      check=action!=='dismiss';
      writeStatus('连接中断，未收到结果，请核对待办。');
    }finally{
      decisionBusy=false;
      if(check){
        yes.textContent='核对改期结果';
        yes.onclick=()=>decide('status');
        yes.disabled=false;
        no.hidden=true;
        box.querySelector('h3').textContent='改期结果待核对';
      }else box.replaceChildren();
      $('agent-start').disabled=false;
    }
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

// 公开查询和桌面写入分别确认，草稿内容由服务端保留。
let webTicket=null, noteReceipt=null, generation=0;
const invokeWeb=async body=>{
  const r=await post('/api/agent/research',body);
  if(r.error)throw Error(r.error);
  return r;
};
function resetWeb(message=''){
  const old=webTicket;
  webTicket=null;
  noteReceipt=null;
  $('undo-note').hidden=true;
  $('write-note').disabled=$('undo-note').disabled=false;
  generation++;
  if(old)invokeWeb({action:'cancel',id:old.id}).catch(()=>{});
  $('web-state').textContent=message;
  $('links').replaceChildren();
  $('evidence').replaceChildren();
  $('draft').textContent='';
  $('prepare').disabled=false;
  $('note-preview').hidden=$('send-web').hidden=$('cancel-web').hidden=true;
}
$('visual').onchange=$('terms').oninput=$('engine').onchange=()=>resetWeb();
$('cancel-web').onclick=()=>resetWeb('已停止，已发送的请求无法撤回。');
$('prepare').onclick=async()=>{
  resetWeb();
  const rev=generation;
  $('prepare').disabled=true;
  try{
    const t=await invokeWeb({action:'prepare',query:$('terms').value,engine:$('engine').value,rank:true,visual:$('visual').checked});
    if(rev!==generation)return;
    webTicket=t;
    $('web-state').textContent='发送至 '+t.engine+'：'+t.query+'。按顺序搜索，未命中或受限时尝试下一个所选引擎。模型未选中时按站点和排名选取，最多读取四家公开站点，正文不足时本地 Edge 离线读图。';
    $('cancel-web').hidden=$('send-web').hidden=false;
  }catch(e){if(rev===generation)resetWeb(e.message);}
};
$('send-web').onclick=async()=>{
  const rev=generation;
  $('send-web').hidden=true;
  $('web-state').textContent='检索中，正在检查可读来源…';
  try{
    const r=await invokeWeb({...webTicket,action:'confirm'});
    if(rev!==generation)return;
    $('cancel-web').hidden=true;
    $('prepare').disabled=false;
    $('web-state').textContent=r.evidence.length?'找到匹配正文，均为未核验来源。HTTPS 及响应摘要可追溯，代理上游未独立验证，可信引用 0 条。':
      r.hits.length?'找到搜索结果，缺少支持完整问题的正文依据。':'未取得可用结果，请更换搜索站点。';
    for(const msg of r.notices)put($('evidence'),'p',msg);
    if(r.comparison){
      put($('evidence'),'p','资料对照建议 · '+r.comparison.relation+'（非已验证事实） · '+r.comparison.fact);
      for(const q of r.comparison.quotes)put($('evidence'),'blockquote',q);
    }else if(r.evidence.length)put($('evidence'),'p',r.evidence.length===1?'仅一份原文':'未证实共同结论');
    if(r.observation)put($('evidence'),'p','本地读图（仅供参考） · '+r.observation.text+' · '+r.observation.url);
    for(const h of r.hits){
      const row=put($('links'),'li','');
      const a=put(row,'a',h.id+'. '+h.title+' · '+h.host);
      const state={
        candidate:'仅发现链接，未读取正文',
        unreadable:'未能取得可用正文',
        no_matching_original:'已读取，未找到匹配段落',
        matched_original:r.evidence.some(item=>item.id===h.id)?
          '已摘录匹配段落，事实未核验':'正文匹配，未列入引用'
      }[h.read_state];
      const reason={
        truncated_url:'地址不完整',provider_redirect:'搜索站跳转链接',
        unsupported_host:'站点不在读取范围内',non_ascii_url:'地址编码不受支持',
        query_url:'地址含查询参数',fetch_failed:'读取失败',
        search_receipt_missing:'缺少搜索回执',article_receipt_missing:'缺少正文回执',
        article_receipt_invalid:'正文回执无效',missing_or_blocked_title:'标题缺失或页面受限'
      }[h.read_reason];
      if(state)put(row,'small',' · '+state+(reason?'（'+reason+'）':''));
      if(Number.isInteger(h.duplicate_publisher_of))
        put(row,'small',' · 与第 '+h.duplicate_publisher_of+' 条同一发布方，不作为独立来源');
      a.href=h.url;a.rel='noopener noreferrer';a.target='_blank';
    }
    for(const item of r.evidence){
      const proof=item.receipt;
      put($('evidence'),'p','候选 '+item.id+' · '+item.title+' · '+proof.tls+'（未核验）');
      put($('evidence'),'small','响应版本 SHA-256 '+proof.body_sha256+' · '+proof.observed_at);
      put($('evidence'),'small','搜索摘要 '+proof.search_sha256+' · 摘录摘要 '+proof.excerpt_sha256);
      put($('evidence'),'blockquote',item.text);
      const a=put($('evidence'),'a','打开未核验原文 · '+item.host);
      a.href=item.url;a.target='_blank';a.rel='noopener noreferrer';
    }
    $('draft').textContent=r.draft;
    $('note-preview').hidden=!r.draft;
  }catch(e){if(rev===generation)resetWeb(e.message);}
};
async function note(action){
  const rev=generation;
  if(action==='undo'&&!noteReceipt)return;
  $('write-note').disabled=$('undo-note').disabled=true;
  try{
    const r=await invokeWeb(action==='undo'?{action,receipt:noteReceipt}:{action,id:webTicket?.id});
    if(rev!==generation)return;
    noteReceipt=r.state==='read_back'&&typeof r.receipt==='string'?r.receipt:null;
    $('undo-note').hidden=!noteReceipt;
    $('note-state').textContent=r.state==='read_back'?'写入并读回成功，请自行另存。':'已撤销，窗口保留。';
  }catch(e){if(rev===generation)$('note-state').textContent=e.message;}
  finally{if(rev===generation)$('write-note').disabled=$('undo-note').disabled=false;}
}
$('write-note').onclick=()=>note('note');
$('undo-note').onclick=()=>note('undo');

for(const app of ['Word','Excel']){
  $(app).onclick=async()=>{
    const keep=$('keep').checked;
    if(!confirm('确认向新建的 '+app+' 写入上方草稿并读回？'+(keep?'保留文档供另存。':'随后关闭，不保存。')))return;
    $('note-preview').hidden=true;
    $('note-state').textContent='正在读回…';
    try{
      const r=await invokeWeb({action:app,id:webTicket?.id,keep});
      $('note-state').textContent=app+(r.state==='opened'?' 已读回，文档保留。':' 已读回并关闭，未保存。');
    }catch(e){$('note-state').textContent=e.message;}
  };
}

{
  const mode=$('flow-mode'),run=$('flow-run'),cancel=$('flow-cancel'),save=$('flow-save');
  const state=$('flow-state'),out=$('flow-output');
  const question=$('flow-question');
  let rev=0,ticket,preview,stage='prepare';
  async function call(body){
    const data=await post('/api/agent/workflow',body);
    if(data.error)throw Error(data.error);
    return data;
  }
  function reset(message=''){
    rev++;
    if(ticket)call({...ticket,action:'cancel'}).catch(()=>{});
    ticket=preview=null;
    save.hidden=cancel.hidden=true;
    mode.disabled=run.disabled=false;
    out.replaceChildren();state.textContent=message;
    stage='prepare';
    question.hidden=mode.value!=='custom';
    question.disabled=false;
    run.textContent=question.hidden?'确认范围并运行':'生成计划';
    $('flow-scope').textContent=!question.hidden?'可组合 PolyStrata 发布、本机配置、目标数量、未来七天日程与周末测试。先由本机模型规划，确认后才调用工具。':[
      mode.value==='hardware'?'':'通过当前代理访问 GitHub 公开仓库 simplexai-labs/PolyStrata 最新发布。',
      mode.value==='release'?'':'仅读本机 CPU、内存、NVIDIA 显卡和构建版本，硬件信息不外发。',
      mode.value==='weekend'?'查看周末待办占用，预览后另行确认写入。':'',
      '不安装升级。'
    ].join('');
  }
  mode.onchange=question.oninput=()=>reset();
  cancel.onclick=()=>reset('已取消，已发出的请求无法撤回。');
  reset();
  run.onclick=async()=>{
    if(stage==='prepare')reset();
    const seq=rev;
    mode.disabled=question.disabled=run.disabled=true;cancel.hidden=false;
    state.textContent='正在处理…';
    try{
      if(stage==='prepare'){
        const custom=mode.value==='custom';
        const t=await call(custom?{action:'plan',question:question.value}:{action:'prepare',mode:mode.value});
        const token={id:t.id,mode:t.mode};
        if(seq!==rev){await call({...token,action:'cancel'});return;}
        ticket=token;
        stage='confirm';
        if(custom){
          const steps=Object.values(t.tools);
          if(t.tools['release.latest'])steps.push('经现有代理访问 GitHub 上 simplexai-labs/PolyStrata 最新发布，仅发送固定请求');
          state.textContent='计划范围 · '+steps.join(' · ')+'。仅预览，不写入。';
          run.textContent='确认计划并执行';
          run.disabled=false;
          return;
        }
      }
      const data=await call({...ticket,action:stage});
      if(seq!==rev)return;
      const describe=names=>names.map(n=>data.labels?.[n]||n).join('、')||'暂无';
      if(data.state==='paused'){
        state.textContent='读取中断。已完成 '+describe(data.completed)+'。待处理 '+describe(data.pending||[])+
          '。继续时会核对已有结果，重新读取发生变化的部分。';
        if(data.retriesLeft)state.textContent+=' 当前授权内还可尝试 '+data.retriesLeft+' 次。';
        stage='resume';run.textContent='继续未完成步骤';run.disabled=false;return;
      }
      stage='prepare';question.disabled=false;
      run.textContent=question.hidden?'确认范围并运行':'生成计划';
      const r=data.results,s=r['release.latest'],h=r['device.summary'];
      state.textContent=(data.planner==='model'?'模型规划':'按已确认范围使用默认顺序')+' · '+data.trace.map(n=>data.labels?.[n]||n).join(' → ');
      if(data.recovery){
        const {retained,refreshed}=data.recovery;
        if(retained.length)put(out,'p','沿用上次结果 · '+describe(retained));
        if(refreshed.length)put(out,'p','数据已变化，重新核对 · '+describe(refreshed));
      }
      if(s){
        const a=put(out,'a',s.tag+' · GitHub 发布记录');
        a.href=s.url;a.target='_blank';a.rel='noopener noreferrer';
        put(out,'p',s.excerpt);
        put(out,'small',s.updated+' · '+s.tls+' · 单源，代理上游 IP 未独立核验');
      }
      if(h)put(out,'p',[h.cpu,h.ramGiB+' GiB',h.gpu,h.vram,'驱动 '+h.driver,'本机版本 '+h.installed].join(' · '));
      if(r['agenda.load'])put(out,'p','未来七天待办 '+r['agenda.load'].count+' 条，同分钟冲突 '+r['agenda.load'].conflicts+' 处');
      if(r['goals.load'])put(out,'p','活动目标 '+r['goals.load'].count+' 个');
      if(r['focus.suggest'])put(out,'strong',r['focus.suggest']);
      if(r['release.compare'])put(out,'p',r['release.compare']);
      preview=r['weekend.preview'];
      if(preview){
        put(out,'strong',preview.title+' · '+preview.local+' 北京时间');
        put(out,'p','按待办时间前后各留一小时。五分钟内可确认，尚未写入。');
        save.hidden=false;
      }else{ticket=null;cancel.hidden=true;}
      mode.disabled=run.disabled=false;
    }catch(e){if(seq===rev)reset(e.message);}
  };
  save.onclick=async()=>{
    save.hidden=cancel.hidden=true;
    mode.disabled=question.disabled=run.disabled=true;
    try{
      const r=await call({...ticket,action:'commit',preview});
      state.textContent='已创建并读回提醒 #'+r.entry;
    }catch(e){state.textContent=e.message+' 请先核对待办。';}
    finally{ticket=null;mode.disabled=question.disabled=run.disabled=false;}
  };
}

{
  const endpoint='/api/agent/combined';
  fetch(endpoint,{redirect:'error',cache:'no-store'}).then(r=>r.json()).then(cap=>{
    $('combined-test').hidden=cap.desktopPreview!==true;
    $('native-panel').hidden=cap.nativePreview!==true;
    if(cap.nativeWrite===true){
      $('native-heading').textContent='本机窗口预览与明确写入';
      $('native-description').textContent='仅限本机选择自有草稿控件，网页只发起预览。写入必须在本机授权窗核对旧值和新值，再明确确认一次并切回原目标；网页不能授权写入。';
    }
  }).catch(()=>{});
  const start=$('combined-start'), cancel=$('combined-cancel');
  const status=$('combined-state'), result=$('combined-result');
  const inputs=['query','domain','keyword','desktop'].map(k=>$('combined-'+k));
  let id=null, generation=0;
  function clear(message){
    generation++;
    id=null;
    inputs.forEach(i=>i.disabled=false);
    cancel.hidden=true;
    start.disabled=false;
    start.textContent='预览范围';
    status.textContent=message;
  }
  cancel.onclick=()=>{
    const key=id;
    clear('已停止显示结果，已发出的请求无法撤回。');
    if(key)post(endpoint,{action:'cancel',id:key}).catch(()=>{});
  };
  start.onclick=async()=>{
    const current=++generation;
    const [q,d,k,t]=inputs;
    const body=id?{action:'confirm',id}:{action:'prepare',query:q.value.trim(),domain:d.value.trim(),keyword:k.value.trim(),desktop:t.checked};
    result.replaceChildren();
    start.disabled=true;
    inputs.forEach(i=>i.disabled=true);
    status.textContent=id?'正在读取…':'正在核对范围…';
    try{
      const r=await post(endpoint,body);
      if(current!==generation)return;
      const labels={scope:'授权核对',planner:'模型选择',review:'最终核对','desktop.open':'连接测试窗口','web.search':'搜索','web.read':'检查命中','web.excerpt':'核对摘录','desktop.inspect':'读取测试控件','desktop.preview_value':'预览变更'};
      if(r.error)return clear(r.stage?(labels[r.stage]||'当前任务')+' · '+r.error:r.error);
      if(body.action==='prepare'){
        id=r.id;
        status.textContent='发送至 Bing：'+r.query+'。只读取 '+r.domain+' 的一条匹配结果，核对“'+r.keyword+'”。'+(r.desktop?'同时预览自建窗口。':'');
        cancel.hidden=false;
        start.disabled=false;
        start.textContent='确认并执行';
        return;
      }
      clear((r.state==='partial'?'部分完成 · ':'')+r.trace.map(n=>labels[n]||n).join(' → '));
      if(r.reason==='no_matching_hit'){
        put(result,'p','指定网站没有标题匹配的可读结果，已跳过原页读取和摘录。请调整关键词或网站后重新确认。');
      }else if(r.state==='partial'){
        put(result,'p',labels[r.failed]+'超时，已跳过'+r.skipped.map(n=>labels[n]).join('、')+'。没有自动重试，请重新确认后再检索。');
      }
      const details=put(result,'details','');
      put(details,'summary','查看步骤选择和耗时');
      const actors={dependency:'依赖顺序',model:'模型选择',fallback:'默认顺序',budget:'推理超限，使用依赖顺序'};
      for(const step of r.steps){
        put(details,'p',labels[step.tool]+(step.tool===r.failed?'（超时）':'')+' · '+actors[step.selectedBy]+' · '+step.ms+' ms');
      }
      const obs=r.review['web.excerpt'];
      if(obs && !r.reason)put(result,'p',obs.passages.length?'单页观察，代理上游未独立核验。':'没有匹配的原文，无法引用。');
      if(obs?.url){
        const link=put(result,'a','打开原页 · '+new URL(obs.url).hostname);
        link.href=obs.url;
        link.rel='noopener noreferrer';
        link.target='_blank';
      }
      obs?.passages.forEach(v=>put(result,'blockquote',v));
      if(r.review['desktop.preview_value'])put(result,'p','已预览自建窗口，未写入。');
    }catch{if(current===generation)clear('连接中断，请重新核对。');}
  };
}

{
  const query=$('desk-query'), status=$('desk-status'), out=$('desk-output');
  const next=$('desk-next'), cancel=$('desk-cancel'), term=$('desk-term'), terms=$('desk-terms');
  const send=body=>post('/api/agent/research-desk',body,body.action==='cancel');
  let id, nonce, version=0, action='prepare', lastQuery='', readers=[];
  const more=$('desk-more'),moreQuery=$('desk-more-query'),morePreview=$('desk-more-preview');
  const suggestions=$('desk-suggestions');
  function offerQueries(q){
    suggestions.replaceChildren();
    // 只根据已确认的原始用户词与宿主批准的域名生成建议，不读取搜索结果文本。
    if(/(?:site:|:\/\/|\bOR\b|[|])/i.test(q))return;
    const words=q.toLowerCase().split(/[^a-z0-9.-]+/);
    const aliases={'developer.mozilla.org':['mdn'],'www.w3.org':['w3c']};
    const candidates=readers.filter(host=>words.includes(host)||(aliases[host]||[]).some(word=>words.includes(word)))
      .map(host=>q+' site:'+host).filter(value=>value.length<=100).slice(0,2);
    if(!candidates.length)return;
    put(suggestions,'p','按原词中的站点限定 Bing（仅填入，可编辑，不发送）：');
    for(const candidate of candidates){
      const button=put(suggestions,'button',candidate);button.type='button';button.className='quiet';
      button.onclick=()=>{if(['select','baidu'].includes(action)&&!morePreview.disabled)moreQuery.value=candidate;};
    }
  }
  let discardDraft=null;
  function revokeDraft(){
    if(discardDraft)discardDraft();
  }
  query.addEventListener('input',revokeDraft);
  function offerOffice(key, result){
    const box=put(out,'details','');
    put(box,'summary','查看将送入 Word 或 Excel 的完整草稿');
    put(box,'pre',result.draft);
    const msg=put(box,'p','确认后仅在所选应用的新空文档中写入、读回并关闭，不保存。若应用正在使用则停止。');
    const buttons=[];
    if(result.copies)msg.textContent='检查草稿不保存。另存会在宿主指定目录生成一个新文件，关闭后重新打开核对。只能选择一次。';
    for(const [application,save] of [['Word',false],['Excel',false],...Object.keys(result.copies||{}).map(app=>[app,true])]){
      const button=put(box,'button',save?'确认另存 '+(application==='ExcelRows'?'Excel 分行表格':application==='ExcelTable'?'Excel 三列摘录':application)+' 副本':'确认用 '+application+' 检查草稿');
      buttons.push(button);
      button.onclick=async()=>{
        if(button.disabled || !box.isConnected)return;
        discardDraft=null;
        buttons.forEach(b=>b.disabled=true);
        query.disabled=next.disabled=true;
        msg.textContent='正在检查独立文档…';
        try{
          const reply=await send({id:key,action:save?'save':'office',nonce:save?result.copies[application]:result.nonce,application});
          msg.textContent=save && reply.state==='saved' && reply.application===application
            ? '已重新打开并核对副本 '+reply.filename
            : reply.state==='checked' && reply.application===application
            ? application+' 已读回一致的文本，临时文档已关闭，未保存。'
            : reply.error || '未核实执行结果。';
        }catch{msg.textContent='未收到应用回执，请核对应用状态，不会自动重发。';}
        finally{query.disabled=next.disabled=false;}
      };
    }
    const discard=put(box,'button','放弃草稿');
    discard.className='quiet';
    buttons.push(discard);
    discard.onclick=discardDraft=()=>{
      discardDraft=null;
      box.remove();
      send({action:'cancel',id:key}).catch(()=>{});
    };

  }
  function reset(message, keep=false){
    version++;
    $('desk-alt-term')?.remove();
    if(!keep) out.replaceChildren();
    status.textContent=message;
    id=nonce=null;
    action='prepare';
    query.disabled=next.disabled=false;
    next.textContent='预览搜索词';
    terms.hidden=cancel.hidden=more.hidden=true;
    moreQuery.value='';morePreview.disabled=false;lastQuery='';readers=[];suggestions.replaceChildren();
    term.value='';
    $('desk-visual').checked=false;$('desk-cache-retry').checked=false;
  }
  // 页面离开或会话切换时，使用当前页面原有session撤销旧任务；已发请求无法撤回。
  function revokeResearch(message){
    const old=id;
    revokeDraft();
    reset(message);
    if(old)send({id:old,action:'cancel'}).catch(()=>{});
  }
  window.addEventListener('pagehide',()=>revokeResearch('页面已离开。已发出的请求无法撤回。'));
  window.addEventListener('storage',e=>{if(!e.key||e.key==='eva.activeSession')revokeResearch('会话已切换。已发出的请求无法撤回。');});
  cancel.onclick=()=>revokeResearch('本页已取消。已发出的请求无法撤回。');
  morePreview.onclick=async()=>{
    if(!id||!['select','baidu'].includes(action))return;
    const q=moreQuery.value.trim().replace(/\s+/g,' ');
    if(q.length<2||q===lastQuery||q.includes('://')){status.textContent='请手动输入不同的公开检索词。';return;}
    const stamp=version;next.disabled=morePreview.disabled=true;
    try{
      const r=await send({id,action:'followup_prepare',query:q});
      if(stamp!==version)return;
      if(r.error)return reset(r.error);
      if(r.query!==q||r.engine!=='Bing'){send({id,action:'cancel'}).catch(()=>{});return reset('第二轮范围未核实。');}
      nonce=r.nonce;action='followup';
      status.textContent='第一轮发现保留。仅在再次确认后向 Bing 发送公开词「'+r.query+'」。';
      next.textContent='确认第二轮搜索';next.disabled=false;more.hidden=terms.hidden=true;
    }catch{if(stamp===version)reset('第二轮未核实，不会自动重试。');}
  };
  next.onclick=async()=>{
    const stamp=version;
    const body={action,id};
    if(action==='prepare'){
      if(query.value.trim().length<2){status.textContent='请填写至少两个字符。';return;}
      revokeDraft();
      delete body.id;
      body.query=query.value.trim();
      out.replaceChildren();
    }else if(action==='search') body.query=query.value;
    else if(action==='select'){
      const selected=[...out.querySelectorAll('input:checked')];
      if(!selected.length || selected.length>2 || new Set(selected.map(n=>n.dataset.publisher)).size!==selected.length || !term.value.trim()){
        status.textContent='请选择一至两个不同发布方的原页，并填写关键词。';return;
      }
      body.ids=selected.map(n=>n.value);
      body.term=term.value.trim();
      if($('desk-visual').checked)body.visual=true;
      if($('desk-cache-retry').checked){if(selected.length!==1){status.textContent='备用词仅支持单页。';return;}body.cache_retry=true;}
    }else if(action==='cache_retry'){
      const alt=$('desk-alt-term').value.trim();
      if(!alt||alt.toLowerCase()===term.value.trim().toLowerCase()){status.textContent='请输入不同的备用词。';return;}
      body.nonce=nonce;body.term=alt;
    }else body.nonce=nonce;
    next.disabled=query.disabled=true;more.hidden=true;
    status.textContent=action==='search'?'正在检索…':action==='read'?'正在读取已选原页…':'正在核对范围…';
    try{
      const r=await send(body);
      if(stamp!==version){
        if(body.action==='prepare'&&r.id)send({id:r.id,action:'cancel'}).catch(()=>{});
        return;
      }
      if(r.error)return reset(r.error);
      if(action==='cache_retry'){
        put(out,'p','原词未匹配；备用词 '+r.term+'（同页缓存、未联网、仅供参考）');
        for(const part of r.passages)put(out,'blockquote',part.text+' / SHA-256 '+part.sha256);
        put(out,'small','原页 SHA-256 '+r.body_sha256);
        $('desk-alt-term')?.remove();
        return reset(r.passages.length?'备用词匹配完成。':'备用词仍未匹配。',true);
      }
      cancel.hidden=false;
      next.disabled=false;
      out.replaceChildren();
      if(action==='prepare'){
        id=r.id;query.value=r.query;
        status.textContent='将发送到 Bing 的内容为「'+r.query+'」。60 秒内有效。';
        readers=r.readers;
        const sites=put(out,'details','');
        put(sites,'summary','可申请读取正文的站点（'+r.readers.length+'）');
        put(sites,'p',r.readers.join('、'));
        put(sites,'p','搜索后仍需选择具体原页并确认。其他站点只展示链接，域名不同也可能来自同一发布方。');
        next.textContent='确认搜索';action='search';
      }else if(action==='search'||action==='followup'||action==='reselect'){
        lastQuery=r.queries[r.queries.length-1];
        for(const q of r.queries)put(out,'p','已观察查询：'+q+' / 搜索响应 SHA-256 '+r.search_receipts[q].digest+'（未核代理）');
        more.hidden=r.rounds>=2;morePreview.disabled=false;
        if(r.rounds===1)offerQueries(lastQuery);else suggestions.replaceChildren();
        for(const hit of r.hits){
          const label=put(out,'label','');
          if(hit.eligible){
            const box=put(label,'input','');
            box.type='checkbox';box.value=hit.id;box.dataset.publisher=hit.publisher;
          }
          put(label,'span',hit.title+(hit.truncated?' · 地址疑似截断，请提供完整网址':hit.eligible?'':' · 仅发现'));
          put(label,'small',hit.url);
          put(label,'small','首次命中：'+hit.query+'；观察轮次：'+hit.seen_queries.join(' / '));
        }
        if(!r.hits.some(h=>h.eligible)){
          if(!r.fallback || r.fallback.query!==lastQuery || r.fallback.engine!=='百度'){
            send({id,action:'cancel'}).catch(()=>{});
            return reset('没有可读取的匹配页，未生成引用。',true);
          }
          // 原查询已完整结束，补检须单独确认，预览不发请求。
          nonce=r.fallback.nonce;
          status.textContent='Bing 无可读结果。是否另向百度发送公开词「'+r.fallback.query+'」？仅发现，不读取正文。';
          next.textContent='确认百度补检';action='baidu';
          return;
        }
        terms.hidden=false;
        status.textContent='选择一至两个发布方。此时尚未读取正文。';
        next.textContent='预览原页';action='select';
      }else if(action==='baidu'){
        if(r.discovery_only!==true || r.engine!=='百度' || !Array.isArray(r.hits))return reset('百度结果未核实。');
        for(const hit of r.hits){
          put(out,'p',hit.title+(hit.truncated?' · 地址疑似截断，请提供完整网址':' · 仅发现'));
          put(out,'small',hit.url);
          if(hit.separately_readable)offerVerification(out,hit.url,lastQuery.length<=60?lastQuery:'');
        }
        return reset(r.hits.length?'百度补检完成，仅发现；正文另行确认，未生成引用。':'百度没有合格结果，未生成引用。',true);
      }else if(action==='select'){
        terms.hidden=true;
        nonce=r.nonce;
        status.textContent='只读取以下原页，查找「'+r.term+'」。';
        if(r.visual)status.textContent+=' 若正文未命中，允许同页离线后台截图与本机OCR；不发新网络请求，不产生正文引用。';
        for(const url of r.urls) put(out,'p',url);
        const reselect=put(out,'button','返回候选，重新选择（不重新搜索）');
        reselect.type='button';reselect.className='quiet';
        reselect.onclick=()=>{
          if(action!=='read'||next.disabled)return;
          reselect.disabled=true;action='reselect';next.click();
        };
        next.textContent='确认读取';action='read';
      }else{
        for(const page of r.pages){
          const link=put(out,'a',page.url);
          link.href=page.url;link.target='_blank';link.rel='noopener noreferrer';
          offerVerification(out,page.url,term.value);
          if(!page.passages.length) put(out,'p','没有匹配的正文段落。');
          for(const text of page.passages) put(out,'blockquote',text);
          if(page.visual){
            const observation=page.visual;
            put(out,'p','后台同页OCR辅助：'+(observation.state==='visual_observed'?'机器识别，未核实':observation.state==='visual_no_match'?'未匹配':'不可用')+'；不作为正文或可信引用。');
            for(const line of observation.lines)put(out,'p',line.text);
            if(observation.screenshot_sha256)put(out,'small','截图 SHA-256 '+observation.screenshot_sha256);
          }
          if(page.evidence){
            const e=page.evidence;
            const info=put(out,'div','');
            const toggle=put(info,'button','查看来源记录');
            toggle.className='quiet';
            const record=put(info,'div','');
            record.hidden=true;
            record.style.overflowWrap='anywhere';
            put(record,'p',e.query+' · '+e.observed_at+' · '+e.tls+' · 代理上游未核验');
            put(record,'p','搜索响应 SHA-256 '+e.search_sha256);
            put(record,'p','原页响应 SHA-256 '+e.body_sha256);
            e.excerpt_sha256.forEach((hash,i)=>put(record,'p','摘录 '+(i+1)+' SHA-256 '+hash));
            toggle.onclick=()=>{record.hidden=!record.hidden;toggle.textContent=record.hidden?'查看来源记录':'收起来源记录';};
          }
        }
        if(r.cache_retry){
          nonce=r.cache_retry.nonce;action='cache_retry';
          put(out,'p','原词未匹配，可在原授权剩余时间内输入一次备用词。');
          const alt=put(out,'input','');alt.id='desk-alt-term';alt.maxLength=60;
          next.textContent='确认仅在同页缓存查词';next.disabled=false;
          status.textContent='原词未匹配，等待备用词；不联网。';
          return;
        }
        if(r.draft)offerOffice(id,r);
        if(r.overlapping_passage_content)put(out,'p','两个页面存在重复匹配句，不计作两份不同证据。');
        reset((r.status==='two_distinct_publisher_observations'?'两个发布方均有匹配段落。':'缺少两个不同发布方的匹配正文。')+'代理上游及结论一致性未核验，仅供参考。',true);
      }
    }catch{if(stamp===version)reset('工作台连接中断。请重新预览，不会自动重试。');}
  };
}

{
  const start=$('native-start'), cancel=$('native-cancel'), status=$('native-state');
  const send=body=>post('/api/agent/native-preview',body);
  let task=null, generation=0;
  function finish(message){
    const id=task;
    task=null;
    cancel.hidden=true;
    start.disabled=false;
    status.textContent=message;
    if(id)send({action:'cancel',id}).catch(()=>{});
  }
  cancel.onclick=async()=>{
    const id=task;
    if(!id)return;
    task=null;cancel.hidden=true;start.disabled=true;
    status.textContent='正在撤回，若已提交写入请自行核对。';
    try{
      const r=await send({action:'cancel',id});
      if(r.state!=='cancelled')throw Error();
      status.textContent=r.writes===0?'已撤回，未写入。':'请求已撤回；已提交的变更无法撤回，请核对目标。';
    }catch{status.textContent='撤回结果未知，请核对目标。';}
    finally{start.disabled=false;}
  };
  window.addEventListener('storage',e=>{if(e.key&&e.key!=='eva.activeSession')return;
    generation++;
    if(task)cancel.onclick();});
  window.addEventListener('pagehide',()=>{
    generation++;
    const id=task;task=null;start.disabled=false;cancel.hidden=true;
    if(id)fetch('/api/agent/native-preview',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({session,action:'cancel',id}),keepalive:true,redirect:'error'}).catch(()=>{});
  });
  start.onclick=async()=>{
    start.disabled=true;
    const rev=++generation;
    let id;
    try{
      const grant=await send({action:'confirm'});
      // 申请返回前可能已经切换会话，迟到的授权只能撤销。
      if(rev!==generation){
        if(grant.id)send({action:'cancel',id:grant.id}).catch(()=>{});
        if(!task)finish('会话已变化，原申请已失效。');
        return;
      }
      if(grant.state!=='await_native'||!grant.id)return finish(grant.error||'授权未完成。');
      id=task=grant.id;
      cancel.hidden=false;
      status.textContent='从任务栏打开「EVA 本机窗口授权」，选择本次任务，点「指定已安装的记事本」。等窗口提示后，5 秒内切到自有草稿。';
      while(task===id){
        await new Promise(resolve=>setTimeout(resolve,1000));
        if(task!==id)return;
        const result=await send({action:'status',id});
        if(task!==id)return;
        if(result.state==='complete' && result.review?.state==='read_only' && result.review.writes===0)
          return finish('\u672c\u673a\u8bfb\u53d6\u5b8c\u6210\uff0c\u672a\u5199\u5165\uff0c\u539f\u6587\u53ea\u5728\u672c\u673a\u6388\u6743\u7a97\u5c55\u793a\u3002');
        if(result.state==='complete' && result.review?.writes===0)
          return finish(result.review.changed?'已预览差异，未写入。':'内容一致，未写入。');
        if(result.state==='read_back'&&result.writes===1)return finish('已写入一次并读回核对。撤回授权不会恢复旧文字，请在草稿中自行核对。');
        if(result.state==='cancelled')return finish(result.writes===0?'本机已撤回，未写入。':'本机已撤回；若已提交写入，请核对目标。');
        if(result.state==='revoking')status.textContent='本机正在撤回，请等待结果。';
        if(result.state==='write_uncertain')return finish('写入结果未知，请核对目标；不会自动重试。');
        if(result.state==='await_local_write')status.textContent='已预览，等待本机明确确认；网页不能写入。';
        if(['checking_write','writing'].includes(result.state))status.textContent='本机已确认，正在核对并写回；请勿切换目标。';
        if(!['await_native','running','await_local_write','checking_write','writing','revoking'].includes(result.state))
          return finish(result.writes===0?'窗口授权失败或已失效，未写入。':'结果未知，请核对目标；不会自动重试。');
      }
    }catch{if((!id&&!task)||task===id)finish('状态不可用，请自行核对目标，不会自动重试。');}
  };
}

// 每次确认只消费当前步骤的宿主票据。下一步不继承上一步的权限或文本。
{
  const names={'web.search':'公开网页','project.search_passages':'项目原文','plan.review':'今日计划'};
  const question=$('outline-question'),start=$('outline-start'),stop=$('outline-stop');
  const status=$('outline-status'),list=$('outline-list'),panel=$('outline-action');
  const owner=()=>localStorage.getItem('eva.activeSession');
  let active=null;
  function reset(){
    const old=active;
    active=null;
    old?.revoke?.();
    old?.dropCopy?.();
    old?.dropExcerpt?.();
    list.replaceChildren(); panel.replaceChildren();
    start.disabled=false; stop.hidden=true;
    status.textContent='已清空。已发出的请求无法撤回。';
  }
  window.addEventListener('eva.projectRegistryChanged',()=>{if(active)reset();});
  // 离开页面时清空旧结果，并尽力撤销未提交票据；宿主仍按原期限兜底。
  window.addEventListener('pagehide',()=>{if(active)reset();});
  stop.onclick=reset;
  question.oninput=reset;
  window.addEventListener('storage',e=>{
    if(active && (!e.key || ['eva.activeSession','eva.accessChanged','eva.projectRegistryChanged'].includes(e.key)))reset();
  });
  function button(label,fn){
    const b=put(panel,'button',label);
    b.onclick=fn;
    return b;
  }
  function field(label,max,initial=''){
    const input=put(put(panel,'label',label),'input','');
    input.maxLength=max; input.value=initial;
    return input;
  }
  function show(job){
    if(active!==job)return;
    panel.replaceChildren();
    const key=job.steps[job.index];
    if(!key){
      status.textContent='已结束。各项结果和未完成原因见上方。';
      start.disabled=false;
      if(job.copy){
        put(panel,'p','可选 · 仅保存下方公开摘录，不包含项目或日程。60 秒内有效。');
        put(panel,'pre',job.copy.draft).style.whiteSpace='pre-wrap';
        if(job.copy.tableNonce && job.copy.table){
          put(panel,'p','Excel 结构化摘录（3 列，逐格文本）精确预览：');
          const table=put(panel,'table','');
          for(const row of JSON.parse(job.copy.table)){
            const tr=put(table,'tr','');
            for(const value of row)put(tr,'td',value).style.whiteSpace='pre-wrap';
          }
        }
        for(const [application,nonce] of Object.entries({Excel:job.copy.nonce,ExcelRows:job.copy.rowsNonce,ExcelTable:job.copy.tableNonce,PowerPoint:job.copy.pptNonce,Word:job.copy.wordNonce}).filter(([,token])=>token)){
        button('确认另存为新 '+(application==='ExcelRows'?'Excel 分行表格':application==='ExcelTable'?'Excel 三列摘录':application)+' 副本',async()=>{
          if(!job.copy || active!==job || owner()!==job.owner)return;
          const {id}=job.copy;
          job.copy=null;
          job.dropCopy=null;
          for(const b of panel.querySelectorAll('button'))b.disabled=true;
          status.textContent='已提交另存，清空页面不能撤回已提交的文件操作。';
          let note='结果未核实，请检查输出目录，不会自动重发。';
          try{
            const r=await post('/api/agent/research-desk',{action:'save',application,id,nonce});
            if(r.state==='saved')note='已重新打开并核对 '+r.filename+' · SHA-256 '+r.sha256;
            else if(r.error)note=r.error;
          }catch{}
          if(active===job)status.textContent=note;
        });
        }
      }
      return;
    }
    const row=list.children[job.index], web=key==='web.search', kb=key==='project.search_passages';
    const api=web?'/api/agent/combined':'/api/agent/project-preview';
    const current=()=>active===job && owner()===job.owner;
    status.textContent='当前步骤 · '+names[key];
    function next(note,ok=false,state=ok?'ok':'failed',count=0){
      if(!current())return;
      put(row,'p',note);
      if(!ok&&job.queue){job.revoke?.();job.queue=null;}
      if(!job.queue||job.index===job.steps.length-1)job.revoke=null;
      job.results.push({state,count:Math.min(99,count)});
      job.index++;
      // 缺失上游结果时暂停。只有用户确认独立的剩余步骤才能提前执行。
      if(!ok)job.blocked=true;
      if(!job.blocked || job.index===job.steps.length)return show(job);
      panel.replaceChildren();
      status.textContent='前序步骤未完成。请选择不依赖缺失结果的下一项，或停止并清空。';
      if(job.steps.length-job.index>1){
        const at=job.index;
        const suggest=button('让本地模型建议剩余顺序',async()=>{
          suggest.disabled=true;
          try{
            const res=await fetch('/api/agent/outline',{method:'POST',redirect:'error',
              headers:{'Content-Type':'application/json'},
              body:JSON.stringify({order:job.steps,results:job.results})});
            const r=await res.json();
            if(!current()||at!==job.index||!suggest.isConnected)return;
            const remaining=job.steps.slice(at);
            if(!res.ok||!Array.isArray(r.steps)||r.steps.length!==remaining.length||
                remaining.some(n=>!r.steps.includes(n)))throw Error();
            status.textContent='模型建议：'+r.steps.map(n=>names[n]).join(' → ')+'。请确认下一项可独立执行。';
            const choices=[...panel.querySelectorAll('[data-next]')];
            for(const name of r.steps)panel.append(choices.find(b=>b.dataset.next===name));
          }catch{
            if(current()&&suggest.isConnected)status.textContent='建议不可用，请手动选择独立步骤。';
          }
        });
      }
      for(let i=job.index;i<job.steps.length;i++){
        button('独立继续 · '+names[job.steps[i]],()=>{
          if(!current())return;
          list.insertBefore(list.children[i],list.children[job.index]);
          job.steps.splice(job.index,0,job.steps.splice(i,1)[0]);
          show(job);
        }).dataset.next=job.steps[i];
      }
    }
    const skip=()=>button('跳过此项',()=>{job.revoke?.();next('已跳过',false,'skipped');});
    async function run(payload){
      panel.replaceChildren();
      status.textContent='正在核对 '+names[key];
      try{
        const r=await post(web||kb?api:'/api/plan-tools',payload);
        if(kb&&r.excerptOffer){
          const cancel=()=>post(api,{session:job.owner,action:'excerpt_cancel',offer:r.excerptOffer},true).catch(()=>{});
          if(!current()){cancel();return;}
          job.dropExcerpt=cancel;
        }
        if(web&&r.export){
          const drop=()=>post('/api/agent/research-desk',{action:'cancel',id:r.export.id},true).catch(()=>{});
          if(!current()){drop();return;}
          job.copy=r.export;
          job.dropCopy=drop;
        }
        if(!current())return;
        if(r.error)return next(r.error);
        if(web){
          const obs=r.review?.['web.excerpt'];
          if(!obs?.passages?.length)return next('未取得匹配正文，不能引用。',false,'empty');
          put(row,'p',obs.url);
          offerVerification(row,obs.url,job.keyword);
          for(const text of obs.passages)put(row,'blockquote',text);
          next('单页观察，代理上游未经独立核实。',true,'ok',obs.passages.length);
        }else if(kb){
          if(r.completion!=='registered_project_kb_search')return next(['not_delivered','unavailable'].includes(r.state)&&typeof r.note==='string'?r.note:'未获本次检索结果。');
          const data=r.observations.find(o=>o.tool===key).data;
          if(data.selectedSources){
            put(row,'p','结果仅限所选登记文件；原已批准项目整体仍参与版本校验，不是物理仅读取所选文件。');
            for(const source of data.selectedSources)put(row,'p',source.file+' · SHA-256 '+source.sha256);
          }
          if(data.coverage?.missingTerms?.length)put(row,'p',(data.selectedSources?'所选文件':'')+'未匹配词项：'+data.coverage.missingTerms.join('、'));
          showPartialEvidence(row,data.coverage,'outline-kb-partial-');
          if(data.truncated)put(row,'p','仅展示部分匹配结果，请缩小检索范围以核对其余内容。');
          for(const p of data.pdfNoTextPages||[])put(row,'p',p.file+' PDF 第 '+p.page+' 页 OCR 未识别文本，不代表该页无内容；原文件 SHA-256 '+p.content_sha256+' · 渲染 SHA-256 '+p.render_sha256);
          if(data.method==='word_pair')put(row,'p',data.budgetStatus==='equal'?
            '同名预算、同单位的两笔金额数值相等。期间和统计口径仍需核对。':data.budgetDifference?
            '同名预算、同单位的两笔金额不同，请核对期间和口径。':'仅列出四格原文。无法确认预算名称、金额格式和单位均可比，请人工核对。');
          if(data.cellAddress)put(row,'p','单元格 '+data.cellAddress+'：仅匹配本次结果范围内获准工作表的字面索引，不匹配正文或公式缓存。');
          if(r.excerptOffer)offerExcerpt(row,job,r.excerptOffer,data.items,current,api,data.method,!data.selectedSources);
          if(data.comparison?.state==='parallel_evidence_only')put(row,'p','同主题跨文件证据：优先展示 '+data.comparison.shownFiles+' / '+data.matchedFiles+' 份文件；不推断一致、冲突或独立来源。');
          const lines=new Map();
          for(const mismatch of data.comparison?.periodMismatches||[]){
            put(row,'p',mismatch.metric+'期间不同，未比较金额。');
            for(const p of mismatch.periods)sourceButton(row,lines,p.ref,p.year+'年度');
          }
          for(const review of data.comparison?.amountReviews||[]){
            put(row,'p',review.metric+'金额不同，请核对期间和口径。点击金额定位原文。');
            for(const entry of review.entries){
              const item=data.items.find(item=>item.ref===entry.ref);
              if(item)sourceButton(row,lines,entry.ref,entry.amount+(entry.unit||review.unit)+(entry.normalizedYuan!==undefined?' (折算 '+entry.normalizedYuan+'元)':'')+' · '+item.file);
            }
          }
          for(const item of data.items){
            const where=item.locator==='csv_cell'?'CSV 第 '+item.row+' 行 · 第 '+item.column+' 列 · 字面值':item.locator==='xlsx_cell'?'工作表 '+item.sheet+' · 单元格 '+item.cell:
              item.locator==='pdf_ocr_line'?'PDF 第 '+item.page+' 页 OCR 行 '+item.number:
              item.locator==='ocr_line'?'OCR 行 '+item.number:
              item.locator==='pptx_table_cell_paragraph'?'幻灯片 '+item.slide+' 页 XML表格 '+item.table+' 行 '+item.row+' 单元格 '+item.cell+' · 静态段 '+item.number:
              /^pptx_slide_[0-9]+_paragraph$/.test(item.locator)?'幻灯片第 '+item.locator.split('_')[2]+' 页 · 静态文本段 '+item.number:
              item.locator==='docx_table_cell_paragraph'?'正文直系表格 '+item.table+' · XML行 '+item.row+' · XML单元格 '+item.cell+' · 格内段落 '+item.cellParagraph+' · 正文全局段落 '+item.number:
              item.locator==='docx_table_unmapped_paragraph'?'复杂表格未定位 · 正文全局段落 '+item.number:
              (item.locator==='paragraph'?'正文段落 ':'行 ')+item.number;
            const source=put(row,'p',item.file+' · '+where+' · 字符 '+item.start+'–'+item.end+'：'+item.quote+' / SHA-256 '+item.content_sha256+' / 来源 '+item.ref);
            bindSource(lines,item.ref,source);
              // OCR 是机器转录而不是已人工核实的原文；保留实际栅格及行框证据。
              if(item.ocr){
                const o=item.ocr;
                put(row,'p','OCR机器识别，未经人工核对；引擎未提供置信度。实际栅格 '+o.width+'×'+o.height+' 像素，行框(x,y,w,h)：'+o.box.join(', '));
                if(item.locator==='pdf_ocr_line')put(row,'p','PDF 实际渲染 SHA-256 '+o.render_sha256);
              }
          }
            // 登记冲突是独立来源证据；不能因另一条原文未单独命中关键词而隐藏。
            if(data.conflicts?.length){
              put(row,'h4','同日同题已登记决策冲突（未解决）');
              for(const conflict of data.conflicts){
                put(row,'p',conflict.date+' · '+conflict.topic+' · 不自动选择胜出决策');
                for(const source of conflict.statements)put(row,'p',source.file+' · 行 '+source.line+'：'+source.quote+' / SHA-256 '+source.content_sha256+' / 来源 '+source.ref);
              }
              if(data.conflictsTruncated)put(row,'p','冲突展示有界，未展示全部。');
            }
          // 部分线索不能当成完整依据继续串行任务，重排只传状态和展示数量。
          const count=data.items.length;
          const partial=data.truncated||data.coverage?.partialEvidence?.items?.length||
            data.coverage?.state==='terms_only_not_joined';
          const note=data.cellAddress?
            (count?'坐标字面索引已匹配。':'该坐标未命中字面索引；不代表单元格不存在、空白或为零。'):
            partial?'检索结果不完整，不能据此作完整判断。':
            count?'本地快照，跨文件匹配不代表同一结论。':'未找到匹配段落。';
          next(note+(data.conflicts?.length?' 另有已登记决策冲突，待核对。':''),
            count>0&&!partial,partial?'partial':count?'ok':'empty',count);
        }else if(r.tool===key && r.writes===0)next(r.note,true,'ok',r.cards||0);
        else next('未取得只读预览。');
      }catch{next('请求失败，未自动重试。');}
    }
    // 自动执行仅消费本轮逐项确认的票据。失败后销毁未执行授权。
    if(job.queue?.has(key)){
      const payload=job.queue.get(key);
      job.queue.delete(key);
      return run(payload);
    }
    if(!web&&!job.owner)put(panel,'p','请先在主页选择会话并授权。');
    else if(web||kb){
      const q=field(web?'仅向 Bing 发送以下公开词':'本地项目关键词',web?100:80);
      if(kb)put(panel,'small',document.getElementById('coordinate-help').textContent);
      const d=web&&field('限定原页域名',100,'docs.python.org'), k=web&&field('原页关键词',60);
      let limiting=false,catalog=null,choices=[],scopeBox=null;
      if(kb)button('限定结果文件（仍核验整个登记项目）',async()=>{
        if(limiting)return;
        limiting=true;scopeBox=put(panel,'fieldset','');
        put(scopeBox,'legend','限定本次结果：请选择2–3份已登记文件');
        put(scopeBox,'p','只读对照两份 Word：勾选两个 DOCX，检索词填 Word对照:1/3/1/2，依次指定两份文件相同的 XML 表号、行号、科目格和金额格。仅支持普通单段表格，不导出。');
        put(scopeBox,'p','仍会读取原已批准项目整体进行版本一致性校验；若只允许物理读取所选文件，请取消本次操作。');
        const resetScope=put(scopeBox,'button','恢复全项目结果');
        resetScope.onclick=()=>{limiting=false;catalog=null;choices=[];scopeBox.remove();};
        const box=scopeBox;
        try{
          const r=await post('/api/projects',{action:'kb_sources',session:job.owner});
          if(!current()||!box.isConnected)return;
          if(r.state!=='registered_sources'||!Array.isArray(r.files))throw Error();
          catalog=r;
          for(const file of r.files){
            const label=put(box,'label','');const check=put(label,'input','');check.type='checkbox';
            put(label,'span',file.file+' · SHA-256 '+file.sha256);
            choices.push({check,file});
            fileNoticeControls(box,job.owner,current,r.generation,file);
          }
        }catch{if(box.isConnected)put(box,'p','登记文件清单无法确认，请取消或明确恢复全项目结果。')}
      });
      button('核对本步范围',async()=>{
        const chosen=choices.filter(x=>x.check.checked).map(x=>({fileId:x.file.fileId,sha256:x.file.sha256}));
        if(limiting&&(!catalog||chosen.length<2||chosen.length>3)){
          status.textContent='请先确认登记清单，并选择2–3份文件；不会自动改为全项目结果。';return;
        }
        const selection=limiting?{sourceSelection:{generation:catalog.generation,files:chosen}}:{};
        const body=web?{action:'prepare',query:q.value.trim(),domain:d.value.trim(),keyword:k.value.trim(),desktop:false}:
          {session:job.owner,action:'prepare_kb',question:q.value.trim(),...selection};
        panel.replaceChildren();
        try{
          const r=await post(api,body);
          const id=web?r.id:r.requestId;
          const revoke=()=>post(api,web?{action:'cancel',id}:{session:job.owner,action:'revoke',requestId:id},true).catch(()=>{});
          if(!current()){if(id)revoke();return;}
          if(!id||r.error||kb&&r.state!=='await_consent')return next(r.error||r.note||'未取得授权票据。');
          if(web)job.keyword=r.keyword;
          job.revoke=revoke;
          put(panel,'p',web?'向 Bing 发送「'+r.query+'」，仅读取 '+r.domain+' 中匹配「'+r.keyword+'」的一页。':r.note+' · '+body.question);
          button('同意仅本次读取',()=>run(web?{action:'preview_export',id}:{session:job.owner,action:'confirm',requestId:id}));
          if(web && job.owner && job.steps.join(',')==='web.search,project.search_passages,plan.review'){
            button('同时预览后续只读范围',()=>{
              panel.replaceChildren();
              const local=field('仅在本机检索项目关键词',80);
              button('获取项目范围',async()=>{
                const question=local.value.trim();
                panel.replaceChildren();
                const path='/api/agent/project-preview';
                try{
                  const scope=await post(path,{session:job.owner,action:'prepare_kb',question});
                  const requestId=scope.requestId;
                  const clear=()=>{revoke();if(requestId)post(path,{session:job.owner,action:'revoke',requestId},true).catch(()=>{});};
                  if(!current()){clear();return;}
                  if(!requestId||scope.state!=='await_consent')throw Error();
                  job.revoke=clear;
                  const checks=[
                    '向 Bing 发送「'+r.query+'」，读取 '+r.domain+' 匹配「'+r.keyword+'」的一页',
                    scope.note+' · 本地检索「'+question+'」',
                    '只读今日计划与目标进度，不写入日程'
                  ].map(text=>{
                    const label=put(panel,'label','');
                    const box=put(label,'input','');
                    box.type='checkbox';label.append(text);return box;
                  });
                  put(panel,'p','按上列顺序执行，项目检索不完整、未命中或失败即暂停。文件导出另行确认。');
                  const go=button('确认并连续执行三项只读任务',()=>{
                    if(!current()||!go.isConnected||checks.some(c=>!c.checked))return;
                    job.queue=new Map([
                      ['project.search_passages',{session:job.owner,action:'confirm',requestId}],
                      ['plan.review',{session:job.owner,action:'review'}]
                    ]);
                    run({action:'preview_export',id});
                  });
                  go.disabled=true;
                  for(const c of checks)c.onchange=()=>{go.disabled=checks.some(x=>!x.checked);};
                  skip();
                }catch{if(current()){revoke();next('本地项目范围不可用，未执行。');}}
              });
              skip();
            });
          }
          skip();
        }catch{next('范围核对失败，未执行。');}
      });
    }else{
      button('同意只读今日计划和目标进度',()=>run({session:job.owner,action:'review'}));
      button('同意只读今日计划及完成记录复盘',()=>run({session:job.owner,action:'review',mode:'evening'}));
    }
    skip();
  }
  start.onclick=async()=>{
    reset();
    const job=active={owner:owner(),index:0,results:[]};
    start.disabled=true;stop.hidden=false;
    status.textContent='本地模型正在规划，尚未执行…';
    try{
      const res=await fetch('/api/agent/outline',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({question:question.value}),redirect:'error'});
      const r=await res.json();
      if(active!==job)return;
      if(!res.ok){reset();status.textContent=r.error||'无法规划';return;}
      if(r.state==='clarify'){reset();status.textContent=r.note;question.focus();return;}
      job.steps=r.steps;
      for(const key of r.steps)put(list,'li',names[key]);
      show(job);
    }catch{if(active===job){reset();status.textContent='规划失败，未执行。';}}
  };
}

// 搜索命中只预填地址，重新核对和确认前不发请求。
function offerVerification(box,link,word){
  const b=put(box,'button','单独核验此原页');
  b.onclick=()=>{
    const url=$('direct-url');
    url.closest('details').open=true;
    url.value=link;
    url.dispatchEvent(new Event('input'));
    if(!$('direct-term').disabled)$('direct-term').value=word;
    if(!$('direct-origin').disabled)$('direct-origin').checked=false;
    url.focus();
  };
}
{
  const verify=$('direct-origin');
  const url=$('direct-url'), term=$('direct-term'), next=$('direct-next'), stop=$('direct-stop');
  const status=$('direct-state'), out=$('direct-output');
  const send=body=>post('/api/agent/research-desk',body,body.action==='cancel'||body.action==='compare_cancel');
  const compareStart=$('compare-start'),compareReview=$('compare-review'),compareStop=$('compare-stop');
  const compareState=$('compare-state'),compareOut=$('compare-output');
  let ticket=null, generation=0, comparison=null, compareTimer=null;
  function compareControls(){
    compareStart.disabled=!!comparison||!!ticket;
    compareStop.hidden=compareReview.hidden=!comparison;
    if(comparison){verify.checked=true;verify.disabled=term.disabled=true;}
  }
  function endCompare(message){
    const old=comparison;comparison=null;clearTimeout(compareTimer);
    if(old)send({action:'compare_cancel',id:old.id}).catch(()=>{});
    compareOut.replaceChildren();compareState.textContent=message;
    reset(message);compareControls();
  }
  compareStart.onclick=async()=>{
    if(ticket||comparison)return;
    const g=generation;compareStart.disabled=true;
    try{
      const r=await send({action:'compare_start',term:term.value.trim()});
      if(g!==generation){if(r.id)send({action:'compare_cancel',id:r.id}).catch(()=>{});return;}
      if(r.error){compareState.textContent=r.error;return;}
      r.observed=0;comparison=r;term.value=r.term;compareControls();
      compareTimer=setTimeout(()=>{if(comparison===r)endCompare('比较已过期并清空。');},r.seconds*1000);
      compareState.textContent='比较任务已建立：'+r.term+'。每次输入一个原站网址并单独确认，不自动联网。';
    }catch{compareState.textContent='比较任务未建立。';}
    finally{compareControls();}
  };
  compareStop.onclick=()=>endCompare('已结束比较并清空。');
  compareReview.onclick=async()=>{
    if(!comparison||ticket)return;
    const c=comparison;
    if(!c.observed){
      compareState.textContent='当前尚未收到成功读取的原站页面。请先逐页确认读取，再查看比较；比较任务仍有效。';
      return;
    }
    compareReview.disabled=true;
    try{
      const r=await send({action:'compare_review',id:c.id});
      if(comparison!==c)return;
      compareOut.replaceChildren();
      if(r.error){endCompare(r.error);return;}
      compareState.textContent='原站观察：'+r.observations.length+' 页；候选来源对 '+r.candidate_pairs.length+'。不同发布方并不证明来源独立，内容一致性和事实尚未核验。';
      const matched=r.observations.filter(o=>o.trust==='origin_tls'&&o.excerpts.length).length;
      if(matched<2)put(compareOut,'p',matched===0?'已读取页面，但没有匹配的原站摘录，证据不足。':'仅有一份匹配的原站摘录，证据不足，不能双源比较。');
      else if(!r.candidate_pairs.length)put(compareOut,'p','已有两份或更多匹配摘录，可逐页对照；但下列排除依据使它们不能组成双源候选，不属于独立可信证据。');
      else put(compareOut,'p','候选对只供比较摘录，来源独立性及事实均未证实。');
      if(!matched && r.recovery?.state==='no_matching_origin_excerpt'){
        put(compareOut,'p','可换一组公开关键词再查。请先预览外发内容，确认后才会搜索。');
        const retry=put(compareOut,'button','修改搜索关键词');
        retry.type='button';
        retry.onclick=()=>{
          if(comparison!==c || ticket)return;
          $('terms').focus();
        };
      }
      for(const o of r.observations){
        put(compareOut,'p',o.publisher+' · '+o.url+' · '+o.trust);
        put(compareOut,'small','正文 SHA-256 '+o.body_sha256+' · '+o.observed_at);
        if(!o.excerpts.length)put(compareOut,'p',o.trust==='origin_tls'?'本页未取得匹配的原站摘录。':'未取得经核对的原站摘录，不计入双源候选。');
        for(const [i,text] of o.excerpts.entries()){
          put(compareOut,'blockquote',text);
          put(compareOut,'small','摘录 SHA-256 '+o.excerpt_sha256[i]);
        }
      }
      for(const check of r.origin_checks||[]){
        const reason={unknown:'缺少逐页编辑出处',shared_upstream:'两页有共同链接或标准编号，暂不独立计数',cross_reference:'两页存在引用关系',distinct_editorial_sources:'两页指向不同编辑仓库，未发现共同链接'};
        put(compareOut,'p',check.urls.join(' / ')+' · '+reason[check.status]+'。事实独立性未证实。');
        for(const source of check.editorial_sources)put(compareOut,'small',source);
        if(check.directions?.length)put(compareOut,'p','按上方页面顺序，链接方向 '+check.directions.join('、'));
        if(check.common_standards?.length)put(compareOut,'p','两页均提及 '+check.common_standards.join('、')+'，需另核对与陈述的关系。');
        if(check.shared_link_count)put(compareOut,'small','共同链接路径 '+check.shared_link_count+' 个，最多展示三个路径指纹 '+check.link_fingerprints.join(' / '));
      }
      const excluded={same_publisher:'同一发布方',same_body:'正文完全相同',same_excerpt:'摘录完全相同',shared_passage:'命中片段重合，可能转载',declared_same_canonical:'网页声明相同 canonical 文档，不计入双源候选（上游未核实）'};
      for(const item of r.exclusions||[])put(compareOut,'p',excluded[item.reason]+'，已排除该对：'+item.urls.join(' / '));
      if(r.review){
        const pick=put(put(compareOut,'label','对照来源'),'select','');
        for(const [i,pair] of r.candidate_pairs.entries())put(pick,'option',pair.join(' / ')).value=i;
        const claim=put(put(compareOut,'label','待核陈述'),'input','');
        claim.maxLength=240;
        claim.placeholder='填入一条有明确范围的陈述';
        put(compareOut,'p','仅将这句话和所选两页的摘录交给本机模型，不联网、不写入聊天。');
        const check=put(compareOut,'button','确认让本机模型比较原文');
        check.type='button';
        const answer=put(compareOut,'div','');
        answer.setAttribute('role','status');
        check.onclick=async()=>{
          if(comparison!==c||ticket||check.disabled||!claim.value.trim())return;
          check.disabled=pick.disabled=claim.disabled=true;
          answer.textContent='正在比较…';
          try{
            const result=await send({action:'compare_claim',id:c.id,review:r.review,pair:Number(pick.value),claim:claim.value.trim()});
            if(comparison!==c||!answer.isConnected)return;
            if(result.error){answer.textContent=result.error+' 请重新查看来源。';return;}
            const label={agree:'两页摘录均'+result.evidence[0]?.label+'该陈述',conflict:'两页摘录意见冲突',insufficient:'摘录不足，无法作双源判断'};
            const caveat={shared_upstream:'检测到共同链接或标准编号，不作为两份独立证据。',cross_reference:'一页引用了另一页，不能独立计数。'};
            answer.textContent='模型判断：'+label[result.verdict]+'。'+(caveat[result.origin_status]||'来源独立性及事实未核实。');
            for(const e of result.evidence){
              put(answer,'p',e.label+' · '+e.url);
              put(answer,'blockquote',e.excerpt);
              put(answer,'small','摘录 SHA-256 '+e.sha256);
            }
          }catch{answer.textContent='比较中断，请重新查看来源。';}
        };
      }
    }catch{if(comparison===c)compareState.textContent='比较结果未核实。';}
    finally{compareReview.disabled=false;}
  };
  function reset(message){
    generation++;
    const old=ticket; ticket=null;
    if(old)send({action:'cancel',id:old.id}).catch(()=>{});
    url.disabled=term.disabled=next.disabled=verify.disabled=false;
    verify.checked=false;
    stop.hidden=true; next.textContent='核对范围'; status.textContent=message;
    out.replaceChildren();
    compareControls();
  }
  stop.onclick=()=>comparison?endCompare('已取消比较；已发送请求无法收回。'):reset('已取消；已发送请求无法收回。');
  url.oninput=()=>reset('输入已修改，请重新核对。');
  term.oninput=()=>comparison?endCompare('关键词已改变，比较已清空。'):reset('输入已修改，请重新核对。');
  window.addEventListener('pagehide',()=>endCompare('页面已离开，原比较已清空。'));
  window.addEventListener('storage',e=>{if(!e.key||e.key==='eva.activeSession')endCompare('会话已切换。');});
  next.onclick=async()=>{
    const g=generation, old=ticket;
    if(comparison)compareOut.replaceChildren();
    next.disabled=url.disabled=term.disabled=verify.disabled=compareStart.disabled=true;
    stop.hidden=false;
    try{
      const r=await send(old?{action:'direct_read',id:old.id,nonce:old.nonce}:
        comparison?{action:'compare_prepare',id:comparison.id,url:url.value.trim()}:
        {action:verify.checked?'prepare_origin':'prepare_url',url:url.value.trim(),term:term.value.trim()});
      if(g!==generation){
        if(!old&&r.id)send({action:'cancel',id:r.id}).catch(()=>{});
        return;
      }
      if(r.error){if(comparison)endCompare(r.error);else reset(r.error);return;}
      if(!old){
        ticket=r;
        status.textContent=(r.verify?'向 Google Public DNS 查询域名并直连公网 IP。':'使用现有代理。')+'只读取 '+r.url+'，匹配关键词 '+r.term+'；60 秒内确认。';
        compareControls();
        next.textContent='确认读取';next.disabled=false;
        return;
      }
      ticket=null;
      if(comparison)comparison.observed++;
      reset(r.sources?.length?'已核对原站连接与摘录。仅单源，未核实结论。':r.trust==='origin_tls'?'原站核验完成，未命中关键词。':'公开原页观察，来源未经独立验证，不作为可信引用。');
      for(const page of r.pages){
        const a=put(out,'a',page.url);
        a.href=page.url;a.target='_blank';a.rel='noopener noreferrer';
        if(page.receipt.peer)put(out,'p','对端 '+page.receipt.peer+' · '+page.receipt.observed_at+' · 无跳转');
        for(const part of page.passages)put(out,'blockquote',part.text+' / SHA-256 '+part.sha256);
        put(out,'p','原页 SHA-256 '+page.receipt.digest+' / '+page.receipt.tls);
        if(page.navigation?.length){
          put(out,'p','同源候选链接（目标内容未核验；只填入新的原站读取预览，不自动访问）：');
          const anchorGeneration=generation, anchorOwner=localStorage.getItem('eva.activeSession');
          for(const link of page.navigation){
            const button=put(out,'button',link);
            button.onclick=()=>{
              if(generation!==anchorGeneration||anchorOwner!==localStorage.getItem('eva.activeSession')||comparison)return;
              url.value=link;
              url.dispatchEvent(new Event('input'));
              verify.checked=true;
              url.focus();
            };
          }
        }
        if(!page.passages.length)put(out,'p','没有匹配段落。');
      }
    }catch{if(g===generation)reset('读取未核实，不自动重试。');}
  };
}

// 仅传当前会话和短时 ID，不携带路径、文件名或本机确认令牌。
{
  const start=$('file-copy-start'), directory=$('directory-create-start'), cancel=$('file-copy-cancel'), status=$('file-copy-state');
  let task=null, busy=false, scopeVersion=0;
  const scopeMessage='项目或授权范围已变更，旧回执已清除；若已提交，请在本机核对，不自动重试。';
  const finish=msg=>{task=null;busy=false;start.disabled=false;directory.disabled=false;cancel.disabled=true;status.textContent=msg;};
  async function poll(job){
    if(task!==job)return;
    if(localStorage.getItem('eva.activeSession')!==job.owner){await stop();return;}
    try{
      const r=await post('/api/agent/file-copy',{session:job.owner,action:'status',id:job.id});
      if(task!==job)return;
      if(r.state==='renamed'||r.state==='rename_undone'){finish('\u540c\u76ee\u5f55\u6539\u540d\u5df2\u8bfb\u56de\u6821\u9a8c\uff0cSHA-256\uff1a'+r.sha256);return;}
      if(r.state==='copy_undone'){finish('副本已改为恢复名称，未删除。SHA-256：'+r.sha256);return;}
      if(r.state==='copied'){finish('已创建新副本，SHA-256：'+r.sha256);return;}
      if(r.state==='created'){finish('新空目录已创建并核对。');return;}
      if(r.state==='cancelled'){finish('已取消申请，未创建文件或目录。');return;}
      if(r.state!=='await_native'){finish('状态未核实或申请已取消，不自动重试。');return;}
      setTimeout(()=>poll(job),500);
    }catch{if(task===job)finish('状态未核实，不自动重试。');}
  }
  async function stop(){
    const job=task, version=scopeVersion;
    if(!job)return;
    task=null;
    try{
      const r=await post('/api/agent/file-copy',{session:job.owner,action:'cancel',id:job.id});
      finish(version!==scopeVersion?scopeMessage:(r.state==='cancelled'?'已取消申请。':'状态未核实；已提交操作不能撤回。'));
    }catch{finish(version!==scopeVersion?scopeMessage:'状态未核实；已提交操作不能撤回。');}
  }
  const offer=async(action)=>{
    if(busy||task)return;
    const owner=localStorage.getItem('eva.activeSession');
    if(!owner){finish('请先选择已授权会话及登记目录。');return;}
    const version=scopeVersion;
    busy=true;start.disabled=true;directory.disabled=true;
    try{
      const r=await post('/api/agent/file-copy',{session:owner,action});
      if(version!==scopeVersion){
        if(r.state==='await_native'&&r.id)await post('/api/agent/file-copy',{session:owner,action:'cancel',id:r.id});
        finish(scopeMessage);return;
      }
      if(r.state!=='await_native'||!r.id){finish('本机选择器或登记目录未授权。');return;}
      task={owner,id:r.id};
      cancel.disabled=false;
      status.textContent='请手动打开本机选择器并核对此次操作：'+r.id;
      poll(task);
    }catch{finish(version!==scopeVersion?scopeMessage:'申请未核实，不自动重试。');}
  };
  function scopeChanged(){
    scopeVersion++;
    // 旧成功回执是历史，不留在当前项目/权限的工作台。若未提交则取消；不撤销已提交效果。
    const job=task;task=null;cancel.disabled=true;status.textContent=scopeMessage;
    if(job){
      post('/api/agent/file-copy',{session:job.owner,action:'cancel',id:job.id},true).catch(()=>{}).finally(()=>finish(scopeMessage));
    }else if(!busy)finish(scopeMessage);
  }
  addEventListener('pagehide',scopeChanged);
  addEventListener('eva.projectRegistryChanged',scopeChanged);
  addEventListener('storage',e=>{if(e.key===null||['eva.activeSession','eva.accessChanged','eva.projectRegistryChanged'].includes(e.key))scopeChanged();});
  start.onclick=()=>offer('offer');
  directory.onclick=()=>offer('offer_directory');
  cancel.onclick=stop;
}

// 未知域：浏览器只发短时任务申请、状态、取消；人工网址及独立确认留在本机窗口。
{
  const start=$('unknown-start'),cancel=$('unknown-cancel'),state=$('unknown-state'),out=$('unknown-output');
  let task=null,gen=0;
  const endpoint='/api/agent/unknown-native';
  function revoke(id){
    return fetch(endpoint,{method:'POST',headers:{'Content-Type':'application/json'},
      body:JSON.stringify({session,action:'cancel',id}),redirect:'error',keepalive:true}).catch(()=>{});
  }
  function stop(message){
    gen++;
    const old=task;task=null;
    start.disabled=false;cancel.hidden=true;out.replaceChildren();state.textContent=message;
    if(old)revoke(old.id);
  }
  function comparisonForm(job,first,second){
    put(out,'h3','两份公开数据原值对照（不证明独立或真实）');
    const controls=[];
    const picks=[first,second].map((result,i)=>{
      const group=put(out,'fieldset','');
      put(group,'legend','来源 '+(i+1)+'：'+result.url);
      put(group,'small','正文 SHA-256 '+result.receipt.digest+' / '+result.receipt.observed_at);
      const select=put(group,'select','');
      select.setAttribute('aria-label','来源 '+(i+1)+' 观察位置');controls.push(select);
      const choose=put(select,'option','请选择已观察的原位置');choose.value='';
      result.passages.forEach((part,index)=>{
        const position=Number.isInteger(part.table)?'表 '+part.table+' 行 '+part.row:Number.isInteger(part.line)?'物理行 '+part.line:part.json_pointer;
        const opt=put(select,'option',position+': '+(part.headers?part.headers.join(' | ')+' → ':'')+part.text);
        opt.value=String(index);
      });
      let column=null;
      if(['literal_physical_lines','html_table_rows'].includes(result.data_observation)){
        put(group,'p',result.data_observation==='html_table_rows'?'请按上述完整列头明确选择从1开始的列号。':'请指定此物理行内从1开始的列号：CSV分隔列或TXT空白分隔字段，不识别跨行记录。');
        column=put(group,'input','');column.type='number';column.min='1';column.max='256';column.setAttribute('aria-label','来源 '+(i+1)+' 列号');controls.push(column);
      }
      return ()=>({index:select.value===''?-1:Number(select.value),column:column?Number(column.value):null});
    });
    put(out,'p','你确认两个选定值表示相同观测量、时期和单位时，填写共同条件。系统不验证这些声明，不自动换算；不确定可留空。');
    const inputs={};
    for(const [key,label] of Object.entries({quantity:'观测量',period:'时期/地点/条件',unit:'单位（无单位请明确填写）'})){
      const element=put(out,'label',label+' '),input=put(element,'input','');
      input.maxLength=80;inputs[key]=input;controls.push(input);
    }
    const compare=put(out,'button','对照选定原值'),answer=put(out,'div','');
    compare.type='button';let revision=0;
    for(const control of controls)control.addEventListener('input',()=>{revision++;answer.replaceChildren();});
    compare.onclick=async()=>{
      if(task!==job||document.hidden)return;
      const stamp=++revision;compare.disabled=true;answer.replaceChildren();
      try{
        const r=await post(endpoint,{action:'compare_data',id:job.id,selection:picks.map(fn=>fn()),
          conditions:Object.fromEntries(Object.entries(inputs).map(([k,v])=>[k,v.value]))});
        if(task!==job||document.hidden||stamp!==revision)return;
        if(r.state!=='compared'){stop('观察已经失效或范围不符；不自动重读。');return;}
        const label={literal_equal:'所选原值字面相同，不代表口径相同。',literal_different:'所选原值字面不同，不能据此判定真实数据冲突。',insufficient:'位置或完整证据不足，不作字面对照。'};
        const contextLabels={explicit_metadata_difference:'原文明确口径的文字不同，不能作为同口径数据；待核。',metadata_labels_agree:'已定位的明确口径标签字面一致；实际时期、地点、方法仍需核实。',metadata_pending:'缺少足够原文口径证据；即使用户声明相同，仍待核。'};
        put(answer,'p',contextLabels[r.context_status]||contextLabels.metadata_pending);
        // 先列出不一致的字段，避免把相同数值误读为同口径。
        const fields={unit:'单位',quantity:'观测量',metric:'指标',statistical_method:'统计方法',statistical_interval:'统计区间',period:'时期',year:'年份',month:'月份',date:'日期',
            station:'站点',site:'站点',station_id:'站点编号',site_id:'站点编号',station_name:'站点名称',site_name:'站点名称',station_code:'站点代码',site_code:'站点代码'};
        if(r.context_differences?.length){
          const labels=new Set(r.context_differences.map(k=>fields[k]||k));
          put(answer,'p','须核对字段：'+[...labels].join('、')+'。请对照下方原表及声明。');
        }
        const idLabels={station_id:'Station ID',site_id:'Site ID',station_code:'Station Code',site_code:'Site Code'};
        for(const missing of r.context_missing||[]){
          const field=idLabels[missing.kind]||fields[missing.kind]||missing.kind;
          put(answer,'p','来源 '+missing.side+' 缺少'+field+'：'+(missing.status==='empty'?'明确说明列为空。':'本次选定表行或值列标题未见明确说明。')+'待核，不判定同口径。');
        }
        if(r.metadata_columns?.length){
          put(answer,'p','来源 '+r.metadata_columns.join('、')+' 选中了说明列，请改选观测值列。当前只展示原文，不比较观测值。');
        }else{
          put(answer,'p',label[r.literal_relation||r.comparison]);
        }
        put(answer,'p','用户声明：'+r.conditions.quantity+' / '+r.conditions.period+' / '+r.conditions.unit);
        const contradictory=r.upstream_warnings?.some(x=>x.status==='conflicting');
        const directions=new Set(r.direct_upstream_observed?.map(x=>x.direction));
        let relation='来源关系未知。';
        if(contradictory) relation='原文上游声明矛盾，来源链待核；以下精确网址匹配只表示候选关系。';
        else if(directions.size===2) relation='两份表格的上游列相互指向，不能视为独立证据。';
        else if(directions.size) relation='一份表格的上游列指向另一份的原网址，可能存在转引。';
        else if(r.shared_upstream_observed) relation='明确转载/上游列字面相同，可能同源。';
        else if(r.overlap?.length) relation='两份材料有重合，可能同源。';
        put(answer,'p',relation+' 不作为独立可信引用。');
        const overlapLabels={
          same_upstream_document:'两份上游声明指向同一 HTTPS 文档地址，页内位置可能不同。未访问该地址，仍需核对原始记录。',
          same_host:'两份材料来自同一主机。',
          same_physical_line:'两份文件所选的整行原文相同。行号可不同，仍需核对是否共用数据源。',
          same_body:'两次读取的正文摘要完全相同。',
          same_table_row:'两份表的列头和整行文字都相同，不能仅凭网址不同算作两次独立观测。'
        };
        for(const reason of r.overlap||[]) put(answer,'p',overlapLabels[reason]);
        put(answer,'p','原站读取回执只说明此次读取，不能证明原始数据独立采集。');
        const upstreamLabels={placeholder:'上游列含占位符，不能据此判断来源是否相同。',conflicting:'同一观察的明确上游列文字互相矛盾，来源待核，不能确定转引链。',partial:'明确上游列有空值及非空值，来源声明不完整，待核。',empty:'上游列为空，来源待核。',repeated:'重复上游文字只算同一可能关系，不是多份独立来源。'};
        for(const warning of r.upstream_warnings||[]){
          put(answer,'p','来源 '+warning.side+'：'+upstreamLabels[warning.status]);
          put(answer,'p',warning.source_url+' 表 '+warning.table+' 行 '+warning.row+' / '+warning.columns.map(c=>'列 '+c.column+' '+c.header+'：'+(c.value||'（空）')).join('；'));
          put(answer,'small','正文 SHA-256 '+warning.body_sha256+' / 列头 SHA-256 '+warning.header_sha256+' / 行 SHA-256 '+warning.passage_sha256);
        }
        for(const link of r.direct_upstream_observed||[]){
          const columns=link.locations||[{column:link.column,header:link.header}];
          put(answer,'p',(contradictory?'原文上游候选方向 ':'原文上游方向 ')+link.direction+'：'+link.source_url+' 表 '+link.table+' 行 '+link.row+' '+columns.map(c=>'列 '+c.column+' '+c.header).join(' / ')+' → '+link.target_url);
          put(answer,'small','上游列头 SHA-256 '+link.header_sha256+' / 行 SHA-256 '+link.passage_sha256+' / 对方正文 SHA-256 '+link.target_body_sha256);
        }
        for(const value of r.observations){
          if(!value)continue;
          const location=Number.isInteger(value.table)?'表 '+value.table+' 行 '+value.row+' 列 '+value.column+'（'+value.header+'）':value.json_pointer??('物理行 '+value.line+' 列 '+value.column);
          put(answer,'p',value.url+' / '+value.observed_at+' / '+location);
          if(value.header_sha256)put(answer,'small','列头 SHA-256 '+value.header_sha256);
          if(value.header_path){
            put(answer,'p','所选列的表头位置：'+value.header_path.map(h=>'行 '+h.row+' 格 '+h.cell+' '+h.text).join(' / '));
            put(answer,'small','双层表头结构 SHA-256 '+value.header_structure_sha256);
          }
          for(const item of value.context||[])put(answer,'p','同一表 '+value.table+' 行 '+value.row+' 列 '+item.column+' '+item.header+(item.origin==='column_header'?'（观测值列标题，统计方法原文）':'：'+(item.value||'（空）')));
          put(answer,'blockquote',value.value);
          put(answer,'small','正文 SHA-256 '+value.body_sha256+' / 观察 SHA-256 '+value.passage_sha256);
        }
      }catch{if(task===job)stop('对照状态未核实，不自动重试。');}
      finally{compare.disabled=false;}
    };
  }
  async function offerSecond(job){
    if(task!==job||document.hidden)return;
    const stamp=++gen;
    task={id:job.id};
    out.replaceChildren();state.textContent='准备第二份数据的独立本机确认；原任务期限不延长。';
    try{
      const r=await post(endpoint,{action:'offer_data_second',id:job.id});
      if(stamp!==gen||document.hidden){if(r.id)revoke(r.id);return;}
      if(r.state!=='await_native'||r.id!==job.id){stop('原观察已失效；不自动重读。');return;}
      state.textContent='请手动打开已有本机选择器，选择 '+r.id+'，明确输入并确认第二个数据地址。';
      poll(task);
    }catch{if(stamp===gen)stop('第二份申请未核实，不自动重发。');}
  }
  async function poll(job){
    if(task!==job)return;
    if(document.hidden){stop('页面已切换，授权已撤回；已发送请求无法收回。');return;}
    try{
      const r=await post(endpoint,{action:'status',id:job.id});
      if(task!==job)return;
      if(r.state==='await_native'||r.state==='reading'){
        if(r.state==='reading')state.textContent='已本机确认，仅本次读取；不自动重试。';
        setTimeout(()=>poll(job),1000);return;
      }
      if(r.state==='observed'&&r.result?.sources?.length===0){
        if(!job.observed){
          job.observed=true;
          const result=r.result;
          state.textContent='未知发布方原站观察，非可信引用；事实未核验。';
          put(out,'p',result.url);
          put(out,'p','本次为单页观察。同一平台的不同报告、共同通知或互相引用，不自动证明资料独立采集；未知发布方不计入可信双源判断。');
          if(result.data_selector==='first_two_fields_year_month')put(out,'p','按指定首两字段的年、月整数匹配，不判断字段真实含义。');
          if(result.data_observation==='literal_physical_lines')put(out,'p','仅展示数据文件的原始物理行，不解析表头、公式或跨行记录，也不认定来源可信。');
          if(result.data_observation==='json_scalar_fields')put(out,'p','JSON: \u53ea\u663e\u793a\u5339\u914d\u5b57\u6bb5\uff0c\u4f4d\u7f6e\u4e3aJSON Pointer\uff0c\u4e0d\u4ee3\u8868\u539f\u59cb\u5b57\u8282\u533a\u95f4\u6216\u72ec\u7acb\u4e8b\u5b9e\u3002');
          if(result.data_observation==='html_table_rows')put(out,'p','仅显示静态单层或明确两层表头且正文行列完整的矩形表格；隐藏结构、复杂合并或缺表头均不推断。没有匹配时不能据此认定原页无数据。');
          if(result.data_observation==='embedded_json_scalar'){
            put(out,'p','公开静态嵌入JSON：明确ID '+result.embedded_id+'；仅指定标量，不执行脚本、不枚举其他数据。');
            put(out,'small','嵌入数据 SHA-256 '+result.embedded_sha256+' / '+result.embedded_bytes+' B');
          }
          if(result.data_observation==='html_section_paragraphs'){
            const heading=result.section_heading;
            put(out,'p','\u539fHTML\u9759\u6001\u7ae0\u8282\uff1a'+result.section_selector+' / '+result.section_state+'\uff1b\u975e\u771f\u5b9e\u6d4f\u89c8\u5668\u53ef\u89c1\u6027\u3002');
            if(heading){
              put(out,'p',heading.tag+' '+heading.text+' / \u8d77\u59cb\u6807\u7b7e '+heading.line+':'+heading.column+' / SHA-256 '+heading.sha256);
              put(out,'p','\u663e\u793a '+result.passages.length+' / '+result.section_total+' \u4e2a\u9759\u6001\u6bb5\u843d\uff0c\u7565\u8fc7 '+result.section_omitted+' \u4e2a\u9690\u85cf\u6216\u4e0d\u660e\u6bb5\u843d\u3002\u884c\u5217\u662f\u539fHTML\u8d77\u59cb\u6807\u7b7e\u4f4d\u7f6e\uff0c\u6587\u5b57\u4e3a\u7a7a\u767d\u89c4\u8303\u5316\u6458\u5f55\u3002');
              const filter=put(out,'input','');filter.type='search';filter.maxLength=60;filter.placeholder='\u672c\u5730\u8fc7\u6ee4\u5df2\u663e\u793a\u6bb5\u843d';
              const rows=result.passages.map(part=>{
                const row=put(out,'blockquote',part.section_paragraph+' / '+part.source_line+':'+part.source_column+' / '+part.text+' / SHA-256 '+part.sha256+(part.paragraph_sha256?' / \u6574\u6bb5 SHA-256 '+part.paragraph_sha256+' / '+part.start+'-'+part.end:''));
                return {row,text:part.text};
              });
              const count=put(out,'small',rows.length+' / '+rows.length);
              filter.oninput=()=>{
                if(task!==job||!out.contains(filter))return;
                const term=filter.value.trim().toLocaleLowerCase();let shown=0;
                for(const item of rows){item.row.hidden=!!term&&!item.text.toLocaleLowerCase().includes(term);if(!item.row.hidden)shown++;}
                count.textContent=shown+' / '+rows.length+' / \u4ec5\u672c\u5730\u8fc7\u6ee4\uff0c\u672a\u65b0\u8bfb\u7f51\u9875';
              };
            }else put(out,'p','\u672a\u6838\u5b9e\u552f\u4e00\u9759\u6001\u6807\u9898\uff0c\u4e0d\u663e\u793a\u5176\u4ed6\u7ae0\u8282\u3002');
          }else for(const part of result.passages){
            if(Number.isInteger(part.table)){
              put(out,'p','原页表 '+part.table+' 行 '+part.row+'（从1开始，含头行）');
              part.headers.forEach((header,i)=>{
                put(out,'blockquote','列 '+(i+1)+' '+header+'：'+part.values[i]);
                if(part.header_paths?.[i])put(out,'small','表头位置 '+part.header_paths[i].map(p=>'行 '+p.row+' 格 '+p.cell).join(' / '));
              });
              put(out,'small','列头 SHA-256 '+part.header_sha256+' / 行 SHA-256 '+part.sha256);
              if(part.header_structure_sha256)put(out,'small','双层表头结构 SHA-256 '+part.header_structure_sha256);
              continue;
            }
            if(typeof part.json_pointer==='string'){
              put(out,'blockquote',part.json_pointer+' ['+part.json_type+'] '+part.text+' / SHA-256 '+part.sha256);
              if(part.value_sha256)put(out,'small','\u6574\u4e2a\u5b57\u6bb5 SHA-256 '+part.value_sha256+' / '+part.start+'-'+part.end);
              continue;
            }
            if(Array.isArray(part.definition_pair)&&part.definition_pair.length===2){
              put(out,'small','HTML 词条对：下列两段分别规范化，非单段逐字引文');
              for(const item of part.definition_pair){
                put(out,'blockquote',item.tag+' / HTML '+item.line+':'+item.column+' / '+item.text+' / SHA-256 '+item.sha256);
              }
              continue;
            }
            if(part.ordered_step)put(out,'small','HTML 有序列表第 '+part.ordered_step.number+' 项 · 源码位置 '+part.ordered_step.line+':'+part.ordered_step.column+'（按源码顺序）');
            if(Number.isInteger(part.text_block)&&part.block_sha256){
              put(out,'blockquote','\u63d0\u53d6\u6587\u672c\u5757 '+part.text_block+' / \u89c4\u8303\u5316\u5b57\u7b26 '+part.start+'-'+part.end+' / '+part.text+' / SHA-256 '+part.sha256);
              put(out,'small','\u6574\u63d0\u53d6\u5757 SHA-256 '+part.block_sha256+' / \u975eHTML\u884c\u5217\u6216\u5b57\u8282\u504f\u79fb');
              continue;
            }
            const where=Number.isInteger(part.line)?'原文第 '+part.line+' 行':'';
            const span=part.line_sha256?'（节选，第 '+part.start+'–'+part.end+' 个字符）':'';
            put(out,'blockquote',(where?where+span+'：':'')+part.text+' / SHA-256 '+part.sha256);
            if(part.line_sha256)put(out,'small','完整行 SHA-256 '+part.line_sha256);
          }
          put(out,'small','原页 SHA-256 '+result.receipt.digest+' / '+result.receipt.tls);
          if(result.navigation_parent){
            const parent=result.navigation_parent;
            put(out,'p','\u94fe\u63a5\u6765\u81ea '+parent.parent_url+' / SHA-256 '+parent.parent_body_sha256);
            put(out,'p',parent.title+' / SHA-256 '+parent.title_sha256+' / '+parent.url);
          }
          if(result.navigation?.length){
            put(out,'p','同源候选地址（未访问）：选择后必须在新的本机窗口内重新输入关键词并确认。');
            if(result.navigation_scope==='static_anchor_text')put(out,'p','\u539fHTML\u4e2d\u672a\u663e\u5f0f\u9690\u85cf\u7684\u9759\u6001\u951a\u6587\u5b57\uff0c\u4e0d\u4fdd\u8bc1\u771f\u5b9e\u89c6\u56fe\u53ef\u89c1\u6027\u3002\u76ee\u6807\u4ecd\u9700\u672c\u673a\u72ec\u7acb\u786e\u8ba4\u3002');
            result.navigation.forEach((link,index)=>{
              const detail=result.navigation_details?.[index];
              const title=detail?.url===link?detail.title+' / '+link:link;
              const button=put(out,'button',title);
              button.onclick=()=>offerNavigation(job,index);
            });
          }
          if(result.data_selector==='exact_json_pointer')put(out,'p','按用户明确输入的单一JSON Pointer定位；不通配、不追踪字段链接、不选择容器。');
          if(!result.passages.length&&result.data_observation!=='html_section_paragraphs')put(out,'p',(result.data_selector==='exact_json_pointer'||result.data_observation==='embedded_json_scalar')?'指定路径没有定位到标量；可能不存在或是对象/数组。':'没有匹配段落。');
          if(r.first_result)comparisonForm(job,r.first_result,result);
          else if(r.comparison_available){
            const button=put(out,'button','明确读取第二份公开数据用于对照');
            button.type='button';button.onclick=()=>offerSecond(job);
          }
          if(result.visual){
            const v=result.visual;
            const labels={visual_unavailable:'离线视觉读取未完成，不自动重试。',visual_no_match:'同页离线OCR没有匹配行。',visual_observed:'同页离线OCR视觉辅助，机器识别未复核，不作为原文或可信引用。'};
            put(out,'p',labels[v.state]||labels.visual_unavailable);
            for(const line of v.lines)put(out,'blockquote',line.text);
            if(v.screenshot_sha256)put(out,'small','截图 SHA-256 '+v.screenshot_sha256);
          }
        }
        setTimeout(()=>poll(job),1000);return;
      }
      stop(r.error||'读取未完成，不自动重试。');
    }catch{if(task===job)stop('状态未核实；不自动重试。');}
  }
  async function offerNavigation(job,index){
    if(task!==job||document.hidden)return;
    const stamp=++gen;
    task={id:job.id}; // 旧轮询失效，取消按钮在新任务返回之前仍然有效。
    out.replaceChildren();state.textContent='正在准备新的本机确认，未访问目标页。';
    try{
      const r=await post(endpoint,{action:'offer_navigation',id:job.id,index});
      if(stamp!==gen||document.hidden){if(r.id)revoke(r.id);return;}
      if(r.state!=='await_native'||!r.id){stop(r.error||'本机选择器未授权。');return;}
      task={id:r.id};cancel.hidden=false;
      state.textContent='请手动打开本机选择器，选择任务 '+r.id+'，重新输入关键词并明确确认候选地址。';
      poll(task);
    }catch{if(stamp===gen)stop('候选未核实，不自动重发。');}
  }
  start.onclick=async()=>{
    if(task||document.hidden)return;
    const stamp=++gen;start.disabled=true;out.replaceChildren();
    try{
      const r=await post(endpoint,{action:'offer'});
      if(stamp!==gen||document.hidden){if(r.id)revoke(r.id);return;}
      if(r.state!=='await_native'||!r.id){stop(r.error||'本机选择器未授权。');return;}
      task={id:r.id};cancel.hidden=false;
      state.textContent='请手动打开已有本机选择器，选择申请 '+r.id+'，输入网址和词，再明确确认。';
      poll(task);
    }catch{if(stamp===gen)stop('申请未核实，不自动重发。');}
  };
  cancel.onclick=()=>stop('已取消并清空；已发送请求无法收回。');
  window.addEventListener('pagehide',()=>stop('页面已离开。'));
  window.addEventListener('storage',e=>{if(!e.key||e.key==='eva.activeSession')stop('会话已切换。');});
  document.addEventListener('visibilitychange',()=>{if(document.hidden)stop('页面已切换。');});
}

// 顶层文件信息只展示给用户，不接收任意路径，也不送入模型。
{
  const start=$('file-list-start'),versions=$('file-index-status'),status=$('file-list-state'),out=$('file-list-result');
  let generation=0;
  const busy=value=>{start.disabled=versions.disabled=$('file-notice-start').disabled=value;};
  const clear=()=>{generation++;out.replaceChildren();busy(false);status.textContent='请重新明确读取当前登记目录。';};
  addEventListener('eva.projectRegistryChanged',clear);
  addEventListener('storage',e=>{if(e.key===null||['eva.activeSession','eva.accessChanged','eva.projectRegistryChanged'].includes(e.key))clear();});
  async function read(checkVersions){
    const owner=localStorage.getItem('eva.activeSession'),rev=++generation;
    out.replaceChildren();busy(true);
    if(!owner){clear();return;}
    status.textContent=checkVersions?'正在核对已登记原件的摘要。':'正在读取已登记目录的顶层信息。';
    try{
      const r=await post('/api/projects',{session:owner,action:checkVersions?'kb_source_status':'file_list'});
      if(rev!==generation||owner!==localStorage.getItem('eva.activeSession'))return;
      if(checkVersions){
        if(r.state!=='registered_source_status'){status.textContent=r.error||'登记版本未核实。';return;}
        const states={unchanged:'原件与登记摘要一致',modified:'同一原件内容已变化',missing:'原路径缺失',replaced:'原路径身份已替换，未读新摘要',unavailable:'暂不可核对，未获新摘要'};
        for(const item of r.files){
          const li=document.createElement('li');
          li.textContent=item.file+' ｜ '+(states[item.state]||'未核实')+' ｜ 登记 SHA-256 '+item.indexedSha256+(item.observedSha256?' ｜ 本次 SHA-256 '+item.observedSha256:'');
          out.append(li);
        }
        status.textContent='只读核对，显示 '+r.files.length+' 个已登记文件，省略 '+r.omitted+' 项；未更新索引。若原件已变化，请核对登记授权后明确刷新索引。';
        return;
      }
      if(r.state!=='observed_directory'){status.textContent=r.error||'目录信息未核实。';return;}
      for(const item of r.files){
        const li=document.createElement('li');
        li.textContent=item.kind==='directory'?item.name+'（子目录，未打开）':item.name+' · '+item.bytes+' B';
        out.append(li);
      }
      status.textContent='读取时的顶层快照：'+r.files.length+' 项；省略 '+r.omitted+' 项。';
    }catch{if(rev===generation)status.textContent='文件状态未核实，不自动重试。';}
    finally{if(rev===generation)busy(false);}
  }
  $('file-notice-start').onclick=async()=>{
    const owner=localStorage.getItem('eva.activeSession'),rev=++generation;
    const current=()=>rev===generation&&owner===localStorage.getItem('eva.activeSession');
    out.replaceChildren();
    if(!owner){clear();return;}
    busy(true);
    status.textContent='正在读取当前项目登记清单。';
    try{
      const r=await post('/api/projects',{session:owner,action:'kb_sources'});
      if(!current())return;
      if(r.state!=='registered_sources'||!Array.isArray(r.files))throw Error();
      for(const file of r.files){
        const li=put(out,'li',file.file+' · SHA-256 '+file.sha256);
        fileNoticeControls(li,owner,current,r.generation,file);
      }
      status.textContent=r.files.length?'请选择一个文件。预览不会启动检查。':'当前项目没有登记文件。';
    }catch{if(current())status.textContent='无法读取登记清单，请核对项目和会话授权。';}
    finally{if(current())busy(false);}
  };
  start.onclick=()=>read(false);
  versions.onclick=()=>{if(confirm('仅对当前已登记且仍为原身份的安全文件读取字节摘要。不会打开或解析新文件、不会写入或刷新索引。是否继续？'))read(true);};
}

// 只提交本次已展示的引用编号。原文与本机输出目录均由宿主核对。
// 每一组结果独立绑定原文，避免同一引用在检索区与保存预览间跳错位置。
function sourceButton(parent,lines,ref,title){
  const button=put(parent,'button',title);
  button.type='button';
  button.onclick=()=>lines.get(ref)?.focus();
}
function bindSource(lines,ref,node){
  node.tabIndex=-1;
  node.classList.add('excerpt-source');
  lines.set(ref,node);
}

function offerExcerpt(row,job,offer,items,current,api,method,canJoin=false){
  function position(item){
    const ext=item.file.split('.').pop().toLowerCase();
    if(ext==='txt'||ext==='md')return '行 '+item.number;
    if(ext==='docx'&&item.locator==='paragraph')return '段落 '+item.number;
    if(ext==='docx'&&item.locator==='docx_table_cell_paragraph')return '表格 '+item.table+' XML行 '+item.row+' XML单元格 '+item.cell+' 格内段落 '+item.cellParagraph+'（仅普通矩形表可摘录，预览核对）';
    if(ext==='xlsx'&&item.locator==='xlsx_cell')return [item.sheet,item.cell,item.valueType].join(' · ');
    if(ext==='pdf'&&item.locator==='pdf_ocr_line')
      return 'PDF 第 '+item.page+' 页 OCR (机器转录未核对,无置信度) 行 '+item.number;
    if(ext==='pptx'&&item.locator==='pptx_table_cell_paragraph')return '幻灯片 '+item.slide+' 页 XML表格 '+item.table+' 行 '+item.row+' 单元格 '+item.cell+'（静态，非渲染）';
    const slide=/^pptx_slide_([1-9][0-9]*)_paragraph$/.exec(item.locator);
    if(ext==='pptx'&&slide)
      return '幻灯片 '+slide[1]+' 页 静态段落 '+item.number+' 字符 '+item.start+'-'+item.end;
    return '';
  }
  const allowed=items.map(item=>({item,location:position(item)})).filter(x=>x.location);
  if(!allowed.length)return;
  const box=put(row,'fieldset','');
  put(box,'legend','另存本机 DOCX 摘录（选 1–3 条）');
  const choices=allowed.map(({item,location})=>{
    const label=put(box,'label','');
    const check=put(label,'input','');
    check.type='checkbox';
    put(label,'span',[item.file,location,item.quote].join(' · '));
    return {check,ref:item.ref,item,location};
  });
  const status=put(box,'p','仅限本次资料；从授权准备起最多 60 秒，合并按较早期限，合并或预览不会延长。过期请重新检索。');
  const preview=put(box,'button','预览 DOCX 保存范围');
  const cancel=put(box,'button','放弃摘录');
  const send=(action,extra)=>post(api,{session:job.owner,offer,action,...extra});
  // 用户主动关联本次完整命中，不将待核项当作检索结论。
  let mode,topic,pending;
  if(method==='lexical_and'&&new Set(allowed.map(x=>x.item.file)).size>=2){
    const modeLabel=put(box,'label','副本类型 ');
    mode=put(modeLabel,'select','');
    put(mode,'option','普通摘录').value='excerpt';
    put(mode,'option','资料核查清单').value='checklist';
    const fields=put(box,'div','');fields.hidden=true;
    const topicLabel=put(fields,'label','核查主题（用户录入）');
    topic=put(topicLabel,'textarea','');topic.rows=1;topic.maxLength=80;
    const pendingLabel=put(fields,'label','待补/待核项（用户录入，未核实）');
    pending=put(pendingLabel,'textarea','');pending.rows=1;pending.maxLength=160;
    put(fields,'p','待核项不是检索结论，不证明资料不存在或来源独立。');
    mode.onchange=()=>{fields.hidden=mode.value!=='checklist'};
  }
  let dropped=false;
  if(canJoin&&method==='lexical_and'){
    const group=put(box,'div','');
    const input=put(put(group,'label','同一项目追加一次检索 '),'input','');
    input.maxLength=80;
    put(group,'small',document.getElementById('coordinate-help').textContent);
    const add=put(group,'button','核对第二次读取范围');
    const dropFirst=job.dropExcerpt;
    let abortSecond=null;
    // 每次获准的辅助票只撤销一次，迟到回执不能重复取消。
    const dropSecond=()=>{const abort=abortSecond;abortSecond=null;abort?.()};
    job.dropExcerpt=()=>{job.dropExcerpt=null;dropFirst();dropSecond()};
    add.onclick=async()=>{
      const question=input.value.trim();
      if(!question||!current()||dropped)return;
      input.disabled=add.disabled=preview.disabled=true;
      try{
        const ticket=await post(api,{session:job.owner,action:'prepare_kb',question});
        if(ticket.state!=='await_consent'||!ticket.requestId)throw Error();
        const requestId=ticket.requestId;
        abortSecond=()=>post(api,{session:job.owner,action:'revoke',requestId},true).catch(()=>{});
        if(!current()||dropped){dropSecond();return}
        put(group,'p',ticket.note+' · '+question+'。两次结果合并待选，仍按较早期限失效，不自动保存。');
        const yes=put(group,'button','同意第二次读取并合并');
        yes.onclick=async()=>{
          if(!current()||dropped)return;
          yes.disabled=true;
          try{
            const r=await post(api,{session:job.owner,action:'confirm',requestId});
            const secondOffer=r.excerptOffer;
            if(!secondOffer)throw Error();
            abortSecond=()=>post(api,{session:job.owner,action:'excerpt_cancel',offer:secondOffer},true).catch(()=>{});
            if(!current()||dropped){dropSecond();return}
            const data=r.observations.find(o=>o.tool==='project.search_passages').data;
            if((await send('excerpt_join',{secondOffer})).state!=='joined')throw Error();
            if(!current()||dropped){dropSecond();return}
            abortSecond=null; // 已合并，主票取消即可，不再重复取消别名票。
            const unique=new Map([...items,...data.items].map(i=>[i.ref,i]));
            box.remove();
            put(row,'p','两次独立检索已合并，同一引用仅保留一次。请重新选择摘录并核对来源。');
            offerExcerpt(row,job,offer,[...unique.values()],current,api,method);
          }catch{
            job.dropExcerpt?.();
            if(current()&&!dropped)status.textContent='未能合并两次完整命中，已放弃本次摘录，请重新检索。';
          }
        };
      }catch{
        if(current()&&!dropped){
          status.textContent='未取得第二次读取范围，可继续使用第一次结果。';
          input.disabled=add.disabled=preview.disabled=false;
        }
      }
    };
    group.dataset.secondQuery='';
  }
  cancel.onclick=()=>{
    dropped=true;
    job.dropExcerpt?.();
    job.dropExcerpt=null;
    box.remove();
  };
  preview.onclick=async()=>{
    const selected=choices.filter(x=>x.check.checked);
    const refs=selected.map(x=>x.ref);
    const checklist=mode?.value==='checklist'?{topic:topic.value.trim(),pending:pending.value.trim()}:null;
    if(checklist&&(!checklist.topic||!checklist.pending||new Set(selected.map(x=>x.item.file)).size<2)){
      status.textContent='请输入核查主题和待核项，并从至少两份文件选择原文。';return;
    }
    if(!refs.length||refs.length>3){status.textContent='请选择 1–3 条摘录。';return;}
    box.querySelector('[data-second-query]')?.remove();
    choices.forEach(x=>x.check.disabled=true);
    if(mode)mode.disabled=topic.disabled=pending.disabled=true;
    preview.disabled=true;
    try{
      const result=await send('excerpt_preview',checklist?{refs,checklist}:{refs});
      if(!current()||dropped)return;
      if(result.state!=='await_save')throw Error();
      status.textContent='将所选 '+refs.length+' 条摘录及来源保存到 '+result.directory+' / '+result.filename+'。不会覆盖已有文件。授权仍按原期限，预览不延长；过期请重新检索。';
      if(checklist){
        if(result.checklist?.topic!==checklist.topic||result.checklist?.pending!==checklist.pending)throw Error();
        const summary=put(box,'section','');
        put(summary,'h4','资料核查清单预览（待人工核对）');
        put(summary,'p','核查主题（用户录入）：'+result.checklist.topic);
        put(summary,'p','待补/待核项（用户录入，未核实）：'+result.checklist.pending);
        // 仅定位本次已选原文，不重新读文件，也不向副本追加推断。
        const lines=new Map();
        function locate(ref,title){
          const choice=selected.find(c=>c.ref===ref);
          sourceButton(summary,lines,ref,title+' · '+choice.item.file+' · '+choice.location);
        }
        for(const review of result.amountReviews||[]){
          put(summary,'p',review.metric+'金额不同。仅凭所选摘录无法确认期间和口径一致，请核对后再判断是否冲突。（仅预览提示，点击金额定位原文）');
          for(const e of review.entries)locate(e.ref,e.amount+(e.unit||review.unit)+(e.normalizedYuan!==undefined?' (折算 '+e.normalizedYuan+'元)':''));
          if(review.labelRef){
            const label=selected.find(c=>c.ref===review.labelRef).item;
            locate(review.labelRef,'金额单位来自 '+label.sheet+'!'+label.cell);
          }
        }
        put(summary,'p','下列原文为用户选择的并列资料，不证明该待核项不存在或来源独立。');
        const list=put(summary,'ol','');
        for(const choice of selected){
          const item=choice.item,li=put(list,'li',[item.file,choice.location,item.quote].join(' · '));
          bindSource(lines,item.ref,li);
          put(li,'small','引用 '+item.ref+' · SHA-256 '+item.content_sha256);
        }
      }
      preview.hidden=true;
      const save=put(box,'button','确认保存一次 DOCX 副本');
      save.onclick=async()=>{
        save.disabled=cancel.disabled=true;
        status.textContent='正在核对来源与写入授权…';
        try{
          const done=await send('excerpt_confirm',{token:result.token});
          if(!current()||dropped)return;
          // 已确认保存的票据已消费，下一任务无需撤销。
          if(done.state==='saved')job.dropExcerpt=null;
          status.textContent=done.state==='saved'?'已保存并回读 '+done.filename+' · SHA-256 '+done.sha256:
            done.state==='unverified'?'副本状态待核对，请检查目标目录，未重试。':'未获保存确认，请核对目录。';
        }catch{status.textContent='回执丢失，请先检查目标目录，未重试。';}
      };
    }catch{status.textContent='预览失效或资料已变化，请重新检索。';}
  };
}

function fileNoticeControls(box,owner,current,generation,file){
  const row=put(box,'div','');
  const live=()=>current() && row.isConnected;
  const call=(action,data)=>post('/api/projects',{session:owner,action:'notice_'+action,...data});
  let token=null,preview=null,timer=null,observer=null;
  function detach(){
    clearTimeout(timer);
    observer?.disconnect();
    window.removeEventListener('pagehide',abandon);
    token=preview=null;
  }
  function abandon(){
    const old=token,nonce=preview;
    detach();
    if(!old&&!nonce)return;
    const revoke=old?{action:'notice_revoke',token:old}:{action:'notice_decide',nonce,confirmed:false};
    post('/api/projects',{session:owner,...revoke},true).catch(()=>{});
    row.replaceChildren();
    if(live())start();
  }
  function track(value,pending=false){
    detach();
    if(pending)preview=value;
    else token=value;
    window.addEventListener('pagehide',abandon);
    observer=new MutationObserver(()=>{if(!live())abandon();});
    observer.observe(document.body,{childList:true,subtree:true});
    timer=setTimeout(()=>{
      if((pending?preview:token)!==value)return;
      abandon();
      if(live())end('检查授权已到期。');
    },60000);
  }
  function button(text,fn){
    const b=put(row,'button',text);
    b.type='button';
    b.onclick=async()=>{
      if(!live()||b.disabled)return;
      const buttons=[...row.querySelectorAll('button')];
      buttons.forEach(el=>el.disabled=true);
      try{await fn();}
      catch{
        if(token||preview)abandon();
        if(live()){
          row.replaceChildren();
          put(row,'p','未能核实操作。授权最长持续 60 秒，请稍后重试。');
          start();
        }
      }
    };
  }
  function end(message){
    detach();
    row.replaceChildren();
    put(row,'small',message);
    start();
  }
  function controls(message,receipt){
    row.replaceChildren();
    put(row,'p',message);
    if(receipt){
      button('标为已读',async()=>{
        const a=await call('ack',{token,receipt});
        if(!a.opened)throw Error();
        if(live())end('已读，检查结束。');
      });
    }else if(receipt!==false)button('查看检查结果',async()=>{
      const requested=token;
      const r=await call('check',{token});
      if(!live()||token!==requested)return;
      if(r.state==='unread')controls(r.content,r.receipt_key);
      else if(r.state==='pending')controls('通知暂未送达。只能在本次 60 秒授权内重查，静默期结束前若授权已过期，需重新申请。');
      else if(r.state==='no_notice')controls('本次没有可展示的通知。检查已消耗，不会持续监控。',false);
      else throw Error();
    });
    button('结束并撤销',async()=>{
      const r=await call('revoke',{token});
      if(r.state!=='revoked')throw Error();
      if(live())end('已撤销。');
    });
  }
  function start(){
    button('预览一次变化检查',async()=>{
      const p=await call('preview',{generation,fileId:file.fileId,sha256:file.sha256});
      if(!live()){
        if(p.nonce)await call('decide',{nonce:p.nonce,confirmed:false});
        return;
      }
      if(p.state!=='preview'||p.generation!==generation||p.fileId!==file.fileId||p.sha256!==file.sha256||p.mode!=='metadata'||!p.nonce)throw Error();
      track(p.nonce,true);
      row.replaceChildren();
      put(row,'p',file.file+' · 确认后 60 秒内点击查看，检查一次文件元数据变化。只在本地显示，不读取正文。');
      for(const confirmed of [false,true])button(confirmed?'确认开始检查':'取消',async()=>{
        const r=await call('decide',{nonce:p.nonce,confirmed});
        if(!live()||preview!==p.nonce){
          if(r.token)await call('revoke',{token:r.token});
          return;
        }
        if(!confirmed&&r.state==='dismissed')return end('已取消。');
        if(r.state!=='enrolled'||!r.token)throw Error();
        track(r.token);
        controls('请在 60 秒内查看，首次查看即执行一次检查。');
      });
    });
  }
  start();
}
