import assert from "node:assert/strict";
import {test} from "node:test";
import {readFileSync} from "node:fs";
import {mountMobileTaskCard} from "../web/mobile-task-card.mjs";
const tick=()=>new Promise(r=>setImmediate(r));
class E {
 constructor(doc){this.ownerDocument=doc;this.children=[];this.attrs={};this.textContent="";}
 append(...c){this.children.push(...c);}
 setAttribute(k,v){this.attrs[k]=v;}
 addEventListener(){} removeEventListener(){} remove(){}
}
function mount(origin="http://127.0.0.1:12345"){
 const d={defaultView:{location:{origin},addEventListener(){},removeEventListener(){}}};
 d.createElement=()=>new E(d);const root=new E(d),view=mountMobileTaskCard(root),card=root.children[0];
 return {view,card,status:()=>card.children[1].textContent};
}
const creds={token:"a".repeat(43),runId:"r",expiresIn:60};
const reply=(status,data)=>({status,json:async()=>data});
if(process.argv.includes("--fixture")){
 const {origin,token}=JSON.parse(readFileSync(0,"utf8")),m=mount(origin);
 try {
  assert(m.view.enable({...creds,token}));
  for(let i=0;i<60&&m.status()==="正在读取状态…";i++)await new Promise(r=>setTimeout(r,50));
  assert.equal(m.status(),"运行中");
  for(const label of ["等待电脑端确认","只读任务已完成","配对已失效，请在电脑端重新配对。"]){await m.view.refresh();assert.equal(m.status(),label);}
  console.log("actual loopback PASS");
 }finally{m.view.dispose();}
}else{
test("default, lab origin, bearer and accessible status",async()=>{
 const m=mount(),other=mount("http://192.168.1.1:1234"),original=fetch;let n=0;
 globalThis.fetch=async(u,o)=>{n++;assert.equal(u,"http://127.0.0.1:12345/device/task");assert.equal(o.headers.Authorization,"Bearer "+creds.token);assert.equal(o.cache,"no-store");assert.equal(o.redirect,"error");assert.equal(o.method,"GET");return reply(200,{runId:"r",status:"running"});};
 try{assert(m.card.hidden);assert(!other.view.enable(creds));assert(!m.view.enable({...creds,expiresIn:901}));assert.equal(n,0);assert(m.view.enable(creds));await tick();assert.equal(m.status(),"运行中");assert.equal(m.card.children[1].attrs.role,"status");}
 finally{m.view.dispose();other.view.dispose();globalThis.fetch=original;}
});
test("statuses, invalid response, missing and revoked clear old state",async()=>{
 const m=mount(),original=fetch;let r=reply(200,{runId:"r",status:"finished_read_only"}),n=0;globalThis.fetch=async()=>{n++;return r;};
 try{m.view.enable(creds);await tick();assert.equal(m.status(),"只读任务已完成");
 for(const [data,label] of [[{runId:"r",status:"await_confirmation"},"等待电脑端确认"],[{runId:"r",status:"cancelled"},"已取消"],[{runId:"r",status:"unknown"},"状态未知"],[{runId:"r",status:"unavailable"},"暂不可用"],[{runId:"r",status:"exited"},"状态未知"],[{runId:"other",status:"finished_read_only"},"状态未知"],[{runId:"r",status:"running",token:"private"},"状态未知"],[null,"状态未知"]]){r=reply(200,data);await m.view.refresh();assert.equal(m.status(),label);}
 for(const s of [404,503]){r=reply(s,{});await m.view.refresh();assert.equal(m.status(),"暂不可用");}
 r=reply(401,{});await m.view.refresh();assert.match(m.status(),/失效/);const k=n;await m.view.refresh();assert.equal(n,k);
 }finally{m.view.dispose();globalThis.fetch=original;}
});
test("switch, late reply, disable and expiry",async()=>{
 const m=mount(),original=fetch;let old,n=0;globalThis.fetch=()=>++n===1?new Promise(r=>old=r):Promise.resolve(reply(200,{runId:"new",status:"running"}));
 try{m.view.enable(creds);m.view.enable({...creds,runId:"new"});await tick();assert.equal(m.status(),"运行中");old(reply(200,{runId:"r",status:"finished_read_only"}));await tick();assert.equal(m.status(),"运行中");m.view.disable();assert(m.card.hidden);assert.equal(m.status(),"");m.view.enable({...creds,runId:"new",expiresIn:.03});await new Promise(r=>setTimeout(r,60));assert.match(m.status(),/失效/);}
 finally{m.view.dispose();globalThis.fetch=original;}
});
}
