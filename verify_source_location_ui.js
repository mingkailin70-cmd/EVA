const fs=require('node:fs'),vm=require('node:vm'),assert=require('node:assert/strict');
const src=fs.readFileSync('web/project-preview.js','utf8');
const helper=src.slice(src.indexOf('function kbLocation(item){'),src.indexOf('let reportTicket=null;'));
const start=src.indexOf("if(x.completion==='registered_project_kb_search'){");
const end=src.indexOf("if(!['registered_project_preview'",start);
const renderer=src.slice(start,end);
let box;
function put(parent,tag,text){const n={tag,text,children:[]};parent.children.push(n);return n}
function flatten(n){return [n,...n.children.flatMap(flatten)]}
const context=vm.createContext({put,$:()=>box});
vm.runInContext(helper+'\nfunction render(x){'+renderer+'}',context);
const items=[
 {ref:'r1',file:'summary.txt',file_id:'id1',content_sha256:'a'.repeat(64),locator:'line',number:2,start:1,end:10,quote:'topic'},
 {ref:'r2',file:'summary-copy.md',file_id:'id2',content_sha256:'a'.repeat(64),locator:'line',number:2,start:1,end:10,quote:'topic'},
 {ref:'r3',file:'summary.docx',file_id:'id3',content_sha256:'b'.repeat(64),locator:'docx_table_cell_paragraph',table:1,row:2,cell:3,cellParagraph:4,number:5,start:1,end:10,quote:'approval'}
];
function render(method){
 box={children:[]};
 context.render({completion:'registered_project_kb_search',observations:[{tool:'project.search_passages',data:{
   method,matchedFiles:3,matchedPassages:3,matchedContentVersions:2,shownContentVersions:2,indexedPassages:3,
   items,unsupported:[],comparison:method==='lexical_and'?{state:'parallel_evidence_only',files:[{file:'summary.txt',matchedPassages:1,refs:['r1']},{file:'summary-copy.md',matchedPassages:1,refs:['r2']},{file:'summary.docx',matchedPassages:1,refs:['r3']}]}:undefined,
   coverage:{termEvidence:[{term:'topic',refs:['r1','r2']},{term:'approval',refs:['r3']}]}
 }}]});
 return flatten(box)
}
for(const method of ['lexical_and','lexical_cross_document_evidence']){
 const nodes=render(method);
 const links=nodes.filter(n=>n.tag==='a'&&n.text.startsWith('查看 '));
 assert.equal(links.length,3);
 assert.equal(links[0].href,'#kb-source-r1');assert.match(links[0].text,/summary\.txt.*行 2/);
 assert.equal(links[1].href,'#kb-source-r2');assert.match(links[1].text,/summary-copy\.md.*行 2/);
 assert.equal(links[2].href,'#kb-source-r3');assert.match(links[2].text,/summary\.docx.*XML行 2.*XML单元格 3.*正文全局段落 5/);
 assert.ok(nodes.some(n=>n.text?.includes('2 种字节版本')&&n.text.includes('不同摘要也不证明来源独立')));
 assert.equal(nodes.filter(n=>['kb-source-r1','kb-source-r2','kb-source-r3'].includes(n.id)).length,3);
}
const links={children:[]};context.kbSourceLink(links,new Map(),'unbound');assert.equal(links.children.length,0);
const xlsx=context.kbLocation({file:'sheet.xlsx',locator:'xlsx_cell',sheet:'Metrics',cell:'C3',number:3,start:1,end:2});
assert.match(xlsx,/sheet\.xlsx.*Metrics.*C3/);
console.log('Node VM: duplicate SHA notice, explicit exact/term links with unique anchors and document/table/sheet positions; unbound link refused.');
