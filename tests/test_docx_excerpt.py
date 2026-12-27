import hashlib, tempfile, zipfile, unittest
from pathlib import Path
from contextlib import closing
from tests.test_project_agent_stage import KnowledgeStageTest
from tests.test_project_kb_cross_doc import docx
from goal_host import Denied
from project_files import Refused
from kb_excerpt_copy import ExcerptCopy
from project_report import TempOutput
from project_agent_stage import confirm_knowledge

class DocxExportTests(unittest.TestCase):
    def setUp(self):
        self.fx=KnowledgeStageTest()
        self.fx.setUp()
        self.addCleanup(self.fx.doCleanups)
        self.fx.host.fence_connect=self.fx.connect
        with closing(self.fx.connect()) as db,db:
            db.executescript("CREATE TABLE memory_acl_epoch(session TEXT PRIMARY KEY,rev INTEGER); INSERT INTO memory_acl_epoch VALUES('alice',1);")
        self.folder=tempfile.TemporaryDirectory(prefix='eva-report-output-')
        self.addCleanup(self.folder.cleanup)
        self.dest=Path(self.folder.name)
        self.source=self.fx.root/'alice'/'sample.docx'

    def prepare(self, kind='plain'):
        text='unique_literal_9382'
        if kind=='field':
            text='</w:t></w:r><w:fldSimple w:instr="DATE"><w:r><w:t>'+text+'</w:t></w:r></w:fldSimple><w:r><w:t>'
        docx(self.source,text)
        self.fx.store.refresh('alice',self.fx.store.selected('alice'))
        copy=ExcerptCopy(TempOutput(str(self.dest)))
        self.addCleanup(copy.cancel)
        rid=self.fx.prepare('unique_literal_9382')
        body,_=confirm_knowledge(self.fx.host,'alice',rid,20,self.fx.dispatch,self.fx.emit,export=copy)
        item=body['observations'][0]['data']['items'][0]
        self.assertEqual(item['locator'],'paragraph')
        return copy,item

    def test_pinned_literal_and_save(self):
        copy,item=self.prepare()
        original=self.source.read_bytes()
        preview=copy.preview('alice',[item['ref']])
        self.assertFalse(list(self.dest.iterdir()))
        with self.assertRaises(PermissionError):self.source.write_bytes(b'changed')
        result=copy.confirm('alice',preview['token'])
        self.assertEqual(result['state'],'saved')
        with zipfile.ZipFile(self.dest/result['filename']) as saved:
            xml=saved.read('word/document.xml').decode()
            for s in ('unique_literal_9382',item['ref'],hashlib.sha256(original).hexdigest(),'sample.docx',str(item['number'])):
                self.assertIn(s,xml)
        self.assertEqual(self.source.read_bytes(),original)

    def test_source_update_between_delivery_and_preview(self):
        copy,item=self.prepare()
        docx(self.source,'changed')
        with self.assertRaises((Denied,Refused)):copy.preview('alice',[item['ref']])
        self.assertFalse(list(self.dest.iterdir()))

    def test_cached_field_refused(self):
        copy,item=self.prepare('field')
        with self.assertRaises(Denied):copy.preview('alice',[item['ref']])
        self.assertFalse(list(self.dest.iterdir()))
