import hashlib,json,zipfile,tempfile
from pathlib import Path
from unittest.mock import patch
import xml.etree.ElementTree as ET
from research_desk import ResearchDesk
import public_web as web
S='{http://schemas.openxmlformats.org/spreadsheetml/2006/main}'
with tempfile.TemporaryDirectory() as t,patch.object(web,'network',return_value=1):
 root=Path(t);desk=ResearchDesk(root)
 offer=desk.offer_excerpt('alice','synthetic',dict(url='https://docs.python.org/demo',passages=['第一行 𠀀','=1+1\n+SUM(1,2)\n-8\n@SUM(1,2)\n\n尾行\n']),1)
 req=dict(action='save',application='ExcelRows',id=offer['id'],nonce=offer['rowsNonce'])
 for owner,bad in [('bob',req),('alice',dict(req,nonce=offer['nonce'])),('alice',dict(req,draft='private'))]:
  try:desk.request(owner,bad)
  except (PermissionError,ValueError):pass
  else:raise AssertionError('unsafe accepted')
 assert not list(root.iterdir());result=desk.request('alice',req);files=list(root.iterdir());assert len(files)==1
 f=files[0];assert f.suffix=='.xlsx' and hashlib.sha256(f.read_bytes()).hexdigest()==result['sha256']
 lines=offer['draft'].split('\n');assert result['rows']==len(lines)
 with zipfile.ZipFile(f) as z:
  sheet=ET.fromstring(z.read('xl/worksheets/sheet1.xml'));assert not list(sheet.iter(S+'f'))
  shared=ET.fromstring(z.read('xl/sharedStrings.xml'));strings=[''.join(n.text or '' for n in item.iter(S+'t')) for item in shared]
  cells={}
  for c in sheet.iter(S+'c'):
   assert c.get('r').startswith('A');v=c.find(S+'v')
   if v is not None:
    assert c.get('t')=='s';cells[c.get('r')]=strings[int(v.text)]
  actual=[cells.get('A'+str(i),'') for i in range(1,len(lines)+1)];assert actual==lines,(actual,lines)
 for app,token in [('ExcelRows',offer['rowsNonce']),('Excel',offer['nonce']),('Word',offer['wordNonce'])]:
  try:desk.request('alice',dict(req,application=app,nonce=token))
  except PermissionError:pass
  else:raise AssertionError('replay accepted')
 assert list(root.iterdir())==files
 print(json.dumps({'state':result['state'],'application':result['application'],'rows':result['rows'],'sha256':result['sha256'],'original_sha256':result['original_sha256'],'rows_exact':True,'formula_cells':0,'one_file':True,'repeat_denied':True},ensure_ascii=False))
