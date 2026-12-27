const fs=require('node:fs'),vm=require('node:vm'),assert=require('node:assert/strict');
const src=fs.readFileSync('web/project-preview.js','utf8');
const helper=src.slice(src.indexOf('function kbLocation(item){'),src.indexOf('let reportTicket=null;'));
const start=src.indexOf("if(x.completion==='registered_project_kb_search'){");
const end=src.indexOf("if(!['registered_project_preview'",start);
let box;
function put(parent,tag,text){const n={tag,text,children:[]};parent.children.push(n);return n}
function all(n){return [n,...n.children.flatMap(all)]}
const context=vm.createContext({put,$:()=>box});
vm.runInContext(helper+'\nfunction render(x){'+src.slice(start,end)+'}',context);
const items=[
 {ref:'r1',file:'contract.txt',file_id:'id1',content_sha256:'a'.repeat(64),locator:'line',number:1,start:1,end:5,quote:'alpha'},
 {ref:'r2',file:'image.png',file_id:'id2',content_sha256:'b'.repeat(64),locator:'ocr_line',number:2,start:1,end:5,quote:'gamma',ocr:{search_text:'gamma'}}
];
function render(state,missingTerms,partialEvidence){
 box={children:[]};
 context.render({completion:'registered_project_kb_search',observations:[{tool:'project.search_passages',data:{
   method:'lexical_and',matchedFiles:0,matchedPassages:0,items:[],indexedPassages:2,unsupported:[],
   coverage:{state,missingTerms,partialEvidence,termEvidence:[]}
 }}]});
 return all(box)
}
const partialEvidence={items,termEvidence:[{term:'alpha',refs:['r1']},{term:'gamma',refs:['r2']},{term:'bad',refs:['unbound']}]};
for(const state of ['incomplete','no_cross_file_evidence']){
 const missing=state==='incomplete'?['beta']:[];
 const nodes=render(state,missing,partialEvidence);
 assert.ok(nodes.some(n=>n.tag==='h3'&&n.text===(state==='incomplete'?'仅部分词项有原文定位':'词项分别有原文定位（未形成联合证据）')));
 assert.ok(nodes.some(n=>n.tag==='p'&&n.text?.includes('0 个文件、0 段')));
 if(missing.length)assert.ok(nodes.some(n=>n.text?.includes('未匹配词项：beta')));
 assert.ok(nodes.some(n=>n.text?.includes('不支持完整结论')&&n.text.includes('不提供摘录保存')));
 assert.ok(nodes.some(n=>n.text?.includes('OCR机器识别')));
 const links=nodes.filter(n=>n.tag==='a');
 assert.equal(links.length,2);
 assert.equal(links[0].href,'#kb-partial-r1');assert.match(links[0].text,/contract\.txt.*行 1/);
 assert.equal(links[1].href,'#kb-partial-r2');assert.match(links[1].text,/image\.png.*OCR 行 2/);
 assert.equal(nodes.filter(n=>n.id?.startsWith('kb-partial-')).length,2);
 assert.ok(nodes.every(n=>!n.id?.startsWith('kb-source-')));
}
assert.ok(render('incomplete',['beta'],undefined).every(n=>!n.id?.startsWith('kb-partial-')));
console.log('Node VM: incomplete/same-file partial citations distinct, no full-hit claim/export anchor; missing term, source locations and OCR warning shown; unbound ref omitted.');
