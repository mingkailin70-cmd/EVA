import assert from "node:assert/strict"
import {readFileSync} from "node:fs"
import {test} from "node:test"
import {runInNewContext} from "node:vm"

const source=readFileSync(new URL("../web/app.js",import.meta.url),"utf8")
const req=source.slice(source.indexOf("async function req("),source.indexOf("function bubble("))
const start=source.indexOf("let reminderSeq=")
const inbox=source.slice(start<0?source.indexOf("async function refreshReminders("):start,
                         source.indexOf("// Separate suggestion inbox"))
class Element {
  children=[]
  append(...children){this.children.push(...children)}
  replaceChildren(){this.children=[]}
}
function fixture(status,body){
  const list=new Element(), notices=[], writes=[]
  const current={id:3,due:"2026-01-02T01:00:00Z",content:"fixture"}
  let reads=0
  const refresh=runInNewContext(req+inbox+"\nrefreshReminders",{
    el:()=>list,document:{createElement:()=>new Element()},notify:text=>notices.push(text),
    fetch:async()=>({ok:true,json:async()=>({reminders:++reads===1?[current]:[]})}),
    post:async(url,data)=>{
      writes.push([url,data.id,data.due])
      if(status===0)throw Error("offline")
      return {ok:status===200,status,json:async()=>body}
    }
  })
  return {refresh,list,notices,writes}
}
for(const [status,body,expected] of [
  [404,{ok:false},/状态已变化/],[200,{ok:false},/状态已变化/],
  [200,{},/未能核对/],[0,null,/未能核对/],[200,{ok:true},null]
])test("inbox acknowledgement "+status+" "+JSON.stringify(body),async()=>{
  const {refresh,list,notices,writes}=fixture(status,body)
  await refresh()
  await list.children[0].children[1].onclick()
  assert.deepEqual(writes,[["/api/reminders/ack",3,"2026-01-02T01:00:00Z"]])
  if(expected)assert.match(notices[0],expected)
  else assert.deepEqual(notices,[])
  assert.equal(list.children[0].textContent,"暂无未读提醒")
})

test("a slow earlier poll cannot resurrect a stale unread row",async()=>{
  const list=new Element()
  let release
  const stale=new Promise(resolve=>{release=resolve})
  let calls=0
  const refresh=runInNewContext(req+inbox+"\nrefreshReminders",{
    el:()=>list,document:{createElement:()=>new Element()},
    fetch:async()=>++calls===1?stale:{ok:true,json:async()=>({reminders:[]})}
  })
  const first=refresh()
  await refresh()
  release({ok:true,json:async()=>({reminders:[{id:1,content:"stale"}]})})
  await first
  assert.equal(list.children[0].textContent,"暂无未读提醒")
})
