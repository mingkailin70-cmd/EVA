from contextlib import closing
from hashlib import sha256
from tempfile import TemporaryDirectory
from pathlib import Path
import unittest,zipfile
from tests.test_project_agent_stage import KnowledgeStageTest
from tests.test_project_kb_xlsx import fixture,GRANT
from project_agent_stage import confirm_knowledge
from project_report import TempOutput
from kb_excerpt_copy import ExcerptCopy
from goal_host import Denied
from project_files import Refused

PLAIN='<sheetData><row r="1"><c r="A1" t="s"><v>0</v></c><c r="B1" s="1"><v>45292</v></c></row></sheetData>'
class XlsxExcerpt(unittest.TestCase):
 def setUp(self):
    self.fx=KnowledgeStageTest();self.fx.setUp();self.addCleanup(self.fx.doCleanups)
    self.fx.host.fence_connect=self.fx.connect
    with closing(self.fx.connect()) as db,db:
        db.executescript("CREATE TABLE memory_acl_epoch(session TEXT PRIMARY KEY,rev INTEGER); INSERT INTO memory_acl_epoch VALUES('alice',1);")
    self.folder=TemporaryDirectory(prefix='eva-report-output-');self.addCleanup(self.folder.cleanup)
    self.dest=Path(self.folder.name);self.source=self.fx.root/'alice'/'budget.xlsx'
 def prepare(self,formulas=False,query='45292'):
    fixture(self.source,sheet=None if formulas else PLAIN)
    self.fx.store.select('alice',self.fx.store.register('alice','xlsx',str(self.source.parent),xlsx_grant=GRANT))
    cp=ExcerptCopy(TempOutput(str(self.dest)));self.addCleanup(cp.cancel)
    body,_=confirm_knowledge(self.fx.host,'alice',self.fx.prepare(query),20,self.fx.dispatch,self.fx.emit,export=cp)
    item=body['observations'][0]['data']['items'][0]
    self.assertEqual(item['locator'],'xlsx_cell')
    return cp,item
 def test_raw_numeric_and_replay(self):
    cp,item=self.prepare(); raw=self.source.read_bytes()
    with self.assertRaises(Denied):cp.preview('bob',[item['ref']])
    p=cp.preview('alice',[item['ref']]);self.assertFalse(list(self.dest.iterdir()))
    with self.assertRaises(PermissionError):self.source.write_bytes(b'changed')
    result=cp.confirm('alice',p['token'])
    with self.assertRaises(Denied):cp.confirm('alice',p['token'])
    self.assertEqual(result['state'],'saved')
    with zipfile.ZipFile(self.dest/result['filename']) as z:
        xml=z.read('word/document.xml').decode()
        for value in ('45292','B1','number_raw',item['sheet'],item['ref'],sha256(raw).hexdigest()):
            self.assertIn(value,xml)
        self.assertNotIn('999998',xml)
    self.assertEqual(self.source.read_bytes(),raw)
 def test_changed_before_preview(self):
    cp,item=self.prepare()
    fixture(self.source,sheet=PLAIN.replace('45292','123'))
    with self.assertRaises((Denied,Refused)):cp.preview('alice',[item['ref']])
    self.assertFalse(list(self.dest.iterdir()))
 def test_formula_sheet_refused(self):
    cp,item=self.prepare(formulas=True)
    with self.assertRaises(Denied):cp.preview('alice',[item['ref']])
    self.assertFalse(list(self.dest.iterdir()))
