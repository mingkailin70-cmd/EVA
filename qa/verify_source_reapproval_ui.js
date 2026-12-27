const fs=require('node:fs'), vm=require('node:vm'), assert=require('node:assert/strict');
const src=fs.readFileSync('web/project-preview.js','utf8');
const fragment=src.slice(src.indexOf('function showIndexJob(j){'),src.indexOf('function clearIndexJob(){'));
const elements=new Map([['index-job-status',{textContent:''}],['index-job-cancel',{}],['project-refresh',{}],['project-picker',{value:'synthetic'}]]);
const context=vm.createContext({
  $:id=>elements.get(id),indexJob:null,registryBusy:false,indexStarting:false,selectedIndexKey:'synthetic',
  activeIndex:j=>Boolean(j&&['accepted','reading','indexing'].includes(j.state)),
  document:{createElement(){throw Error('Unexpected DOM');},createTextNode(){throw Error('Unexpected DOM');}}
});
vm.runInContext(fragment,context);
context.showIndexJob({state:'failed',reason:'source_scope_reapproval'});
const reapprove=elements.get('index-job-status').textContent;
assert.match(reapprove,/CSV/);
assert.match(reapprove,/PPTX/);
assert.match(reapprove,/普通刷新不能替代批准/);
assert.match(reapprove,/原索引保持/);
assert.equal(elements.get('index-job-cancel').hidden,true);
context.showIndexJob({state:'failed',reason:'source_requires_review'});
const general=elements.get('index-job-status').textContent;
assert.match(general,/核对本机文件、登记和授权/);
assert.doesNotMatch(general,/原登记授权范围失效/);
context.showIndexJob({state:'failed',reason:'PRIVATE_PATH_NEVER_LEAK'});
assert.doesNotMatch(elements.get('index-job-status').textContent,/PRIVATE_PATH/);
assert.match(src,/来源已变化时旧引用拒绝读取/);
console.log('Node VM: scope failure renders CSV/PPTX reapproval, prior index retained; generic failure distinct; unknown reason not echoed; old reference warning corrected.');
