// 依赖 app.js 的会话和请求方法，切换会话或修改时段会作废旧预览。
let weekToken=null,weekRevision=0
function clearWeek(){
  discardMove()
  // 同一会话只保留最近一次排期预览。
  document.querySelectorAll('.move-preview').forEach(panel=>panel.remove())
  weekToken=null
  weekRevision++
  el('week-status').textContent=''
  el('week-confirm').hidden=true
}
const weekFields=[0,2,4].map((day,i)=>{
  const line=lifeNode(el('week-slots'),'div','')
  const select=lifeNode(line,'select','')
  select.setAttribute('aria-label','第'+(i+1)+'次复习日期')
  Array.from('一二三四五六日').forEach((v,n)=>select.add(new Option('下周'+v,String(n))))
  select.value=String(day)
  const clock=lifeNode(line,'input','')
  clock.setAttribute('aria-label','第'+(i+1)+'次复习起点')
  clock.type='time';clock.min='07:00';clock.max='21:00';clock.value='19:00'
  return ()=>select.value+' '+clock.value
})
el('week-slots').oninput=clearWeek
async function weekly(confirm){
  const token=weekToken,owner=session
  if(confirm&&!token)return
  clearWeek()
  const revision=weekRevision
  const status=el('week-status')
  el('week-preview').disabled=true
  for(const field of el('week-slots').querySelectorAll('input,select'))field.disabled=confirm
  try{
    const data=await req('/api/goals',confirm?{action:'confirm_week',token,session:owner}:
      {action:'review_week',slots:weekFields.map(read=>read()),session:owner})
    if(!confirm)moveTabs?.postMessage({owner})
    if(revision!==weekRevision||owner!==session)return
    if(confirm){
      status.textContent='已添加三条复习待办。'
      await refresh(false).catch(()=>notify('已保存，请刷新工作台。'))
    }else{
      weekToken=data.token
      status.textContent=data.items.map(x=>beijing(x.due).slice(0,16)+' '+x.title+(x.shifted?'（已避开提醒）':'')).join('\n')+'\n请在 5 分钟内确认。'
      el('week-confirm').hidden=false
    }
  }catch(e){if(revision===weekRevision)status.textContent=e.message}
  finally{
    el('week-preview').disabled=false
    for(const field of el('week-slots').querySelectorAll('input,select'))field.disabled=false
  }
}
el('week-preview').onclick=()=>weekly(false)
el('week-confirm').onclick=()=>weekly(true)

// 只识别明确的下周三次复习请求，不把其他日期或否定句套用到默认时段。
function openWeeklyRequest(text){
  const q=text.replace(/[，。！？、,\s]/g,'')
  if(!/^(?:助理：)?(?:请)?(?:结合(?:我的)?学习目标和日程)?(?:帮我|给我|给)?(?:下周安排|安排下周|下星期安排|安排下星期)(?:三|3)次复习$/.test(q))return false
  const panel=el('week-panel')
  panel.open=true
  panel.scrollIntoView({block:'center'})
  el('query').value=''
  if(!el('week-preview').disabled)weekly(false)
  return true
}
