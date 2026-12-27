from pathlib import Path
import os,tempfile,threading,json,hashlib,zipfile
from contextlib import closing
from playwright.sync_api import sync_playwright,expect
root=Path(__file__).resolve().parents[1]
def table_doc(path):
 w='http://schemas.openxmlformats.org/wordprocessingml/2006/main'
 r='http://schemas.openxmlformats.org/package/2006/relationships'
 t='<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types"><Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/><Default Extension="xml" ContentType="application/xml"/><Override PartName="/word/document.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"/></Types>'
 rel=f'<Relationships xmlns="{r}"><Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="word/document.xml"/></Relationships>'
 def para(text):return f'<w:p><w:r><w:t>{text}</w:t></w:r></w:p>'
 nested='<w:tbl><w:tblPr/><w:tblGrid><w:gridCol w:w="1500"/></w:tblGrid><w:tr><w:tc>'+para('nestedbudget 500')+'</w:tc></w:tr></w:tbl>'
 body=f'<w:document xmlns:w="{w}"><w:body>'+para('project heading')+'<w:tbl><w:tblPr/><w:tblGrid><w:gridCol w:w="2000"/><w:gridCol w:w="2000"/></w:tblGrid><w:tr><w:tc>'+para('name')+'</w:tc><w:tc>'+para('value')+'</w:tc></w:tr><w:tr><w:tc>'+para('budget')+'</w:tc><w:tc>'+para('celltitle')+para('budgetamount 900')+nested+para('')+'</w:tc></w:tr></w:tbl>'+para('after table')+'</w:body></w:document>'
 with zipfile.ZipFile(path,'w',compression=zipfile.ZIP_STORED) as z:
  z.writestr('[Content_Types].xml',t);z.writestr('_rels/.rels',rel);z.writestr('word/document.xml',body)
with tempfile.TemporaryDirectory(dir=root) as tmp:
 base=Path(tmp);os.environ.update(EVA_DB=str(base/'main.db'),EVA_PROJECT_DB=str(base/'registry.db'),EVA_NO_MODEL='1',EVA_ENGINE_ASSETS=str(root))
 import server as s
 import project_documents as docs
 from unittest.mock import patch
 s.initialize()
 s.infer_step=lambda *_:json.dumps(['project.search_passages'])
 def unexpected(*args):raise AssertionError('single consented KB must not invoke planner')
 s.AGENT._planner=unexpected
 d=base/'synthetic';d.mkdir();f=d/'budget.docx';table_doc(f)
 project=s.PROJECTS.register('alice','synthetic',str(d));s.PROJECTS.select('alice',project)
 legacy_dir=base/'legacy';legacy_dir.mkdir();table_doc(legacy_dir/'budget.docx')
 parse=docs.docx_segments
 with patch.object(docs,'docx_segments',lambda raw:[('paragraph',n,text) for _,n,text in parse(raw)]):
  legacy=s.PROJECTS.register('alice','legacy',str(legacy_dir))
 with closing(s.connect()) as db,db:db.execute("insert into memory_access(session) values('alice')")
 http=s.ThreadingHTTPServer(('127.0.0.1',0),s.Handler);s.PORT=http.server_port
 threading.Thread(target=http.serve_forever,daemon=True).start()
 try:
  with sync_playwright() as p:
   browser=p.chromium.launch(channel='msedge',chromium_sandbox=True)
   page=browser.new_context().new_page();page.add_init_script("localStorage.setItem('eva.activeSession','alice')");page.set_default_timeout(7000)
   errors=[];page.on('pageerror',lambda e:errors.append(str(e)))
   page.goto('http://127.0.0.1:'+str(s.PORT)+'/agent')
   expect(page.locator('#project-picker option')).to_have_count(2)
   box=page.locator('#project-results');out=page.locator('#outline-list');panel=page.locator('#outline-action')
   def search(q):
    page.fill('#kb-query',q);page.click('#kb-search');expect(page.locator('#project-confirm')).to_be_visible()
    with page.expect_response(lambda r:r.url.endswith('/project-preview') and r.request.post_data_json.get('action')=='confirm') as resp:page.click('#project-confirm')
    assert resp.value.status==200,resp.value.text()
    return resp.value.json()['observations'][0]['data']['items']
   def outline(q):
    page.fill('#outline-question',q);page.click('#outline-start');panel.locator('input').fill(q)
    panel.get_by_role('button',name='核对本步范围').click()
    with page.expect_response(lambda r:r.url.endswith('/project-preview') and r.request.post_data_json.get('action')=='confirm') as resp:panel.get_by_role('button',name='同意仅本次读取').click()
    assert resp.value.status==200,resp.value.text()
    return resp.value.json()['observations'][0]['data']['items']
   def check(x):
    print('locator',x['locator'],'global_paragraph',x['number'],'table',x.get('table'),'row',x.get('row'),'cell',x.get('cell'),'cellParagraph',x.get('cellParagraph'))
    assert x['quote']=='budgetamount 900'
    assert x['content_sha256']==hashlib.sha256(f.read_bytes()).hexdigest()
    assert x['locator']=='docx_table_cell_paragraph', 'Word table source has only flattened paragraph locator'
    assert (x['table'],x['row'],x['cell'],x['cellParagraph'],x['number'])==(1,2,2,2,6)
   x=search('budgetamount')[0];check(x)
   label='表格 1 · XML行 2 · XML单元格 2 · 格内段落 2'
   expect(box.locator('#kb-source-'+x['ref'])).to_contain_text(label);expect(box.locator('#kb-source-'+x['ref'])).to_contain_text(x['content_sha256'])
   a=outline('budgetamount')[0];check(a);assert a['ref']==x['ref']
   expect(out).to_contain_text(label);expect(out).to_contain_text(x['ref']);expect(out).to_contain_text(x['content_sha256'])
   n=search('nestedbudget')[0];assert n['locator']=='docx_table_unmapped_paragraph' and 'table' not in n
   expect(box.locator('#kb-source-'+n['ref'])).to_contain_text('复杂表格未定位')
   h=search('heading')[0];assert h['locator']=='paragraph' and h['number']==1
   print('normal_ui_and_unified_source_match',True,'nested_conservative',True,'heading_paragraph',True,'edge',browser.version,'pageerrors',errors)
   page.select_option('#project-picker',legacy)
   with page.expect_response('**/api/projects') as switched:page.click('#project-select')
   assert switched.value.status==200
   page.fill('#kb-query','budgetamount');page.click('#kb-search')
   expect(page.locator('#project-confirm')).to_be_visible()
   with page.expect_response(lambda r:r.url.endswith('/project-preview') and r.request.post_data_json.get('action')=='confirm') as stale:page.click('#project-confirm')
   assert stale.value.status!=200 and not stale.value.json().get('observations'),stale.value.text()
   expect(box).not_to_contain_text('budgetamount 900')
   refresh=page.locator('#project-refresh');expect(refresh).to_be_enabled()
   page.once('dialog',lambda d:d.accept());refresh.click()
   expect(page.locator('#index-job-status')).to_contain_text('已完成，索引版本已更新',timeout=20000)
   fresh=search('budgetamount')[0];assert fresh['locator']=='docx_table_cell_paragraph'
   expect(box.locator('#kb-source-'+fresh['ref'])).to_contain_text(label)
   print('legacy_index_refused_until_refresh',True,'new_location_after_refresh',True)
   assert not errors
   browser.close()
 finally:http.shutdown();http.server_close()
