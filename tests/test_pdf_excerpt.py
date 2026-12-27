from contextlib import closing
from hashlib import sha256
from tempfile import TemporaryDirectory
from pathlib import Path
import unittest,zipfile
from unittest.mock import patch
from tests.test_project_agent_stage import KnowledgeStageTest
from project_agent_stage import confirm_knowledge
from project_report import TempOutput
from kb_excerpt_copy import ExcerptCopy,capture_pdf
from goal_host import Denied
from project_files import Refused

def fixture(path,value="EVIDENCE ALPHA 2026"):
    stream=f"BT /F1 30 Tf 50 120 Td ({value}) Tj ET".encode()
    objects=[b"<< /Type /Catalog /Pages 2 0 R >>", b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 450 240] /Resources << /Font << /F1 4 0 R >> >> /Contents 5 0 R >>",b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",b"<< /Length "+str(len(stream)).encode()+b" >>\nstream\n"+stream+b"\nendstream"]
    raw=b"%PDF-1.4\n"; offsets=[]
    for n,obj in enumerate(objects,1):
        offsets.append(len(raw));raw+=str(n).encode()+b" 0 obj\n"+obj+b"\nendobj\n"
    start=len(raw);raw+=b"xref\n0 6\n0000000000 65535 f \n"+b"".join(f"{n:010d} 00000 n \n".encode() for n in offsets)
    raw+=b"trailer\n<< /Size 6 /Root 1 0 R >>\nstartxref\n"+str(start).encode()+b"\n%%EOF\n"
    path.write_bytes(raw)
class PDFExcerpt(unittest.TestCase):
    def setUp(self):
        self.fx=KnowledgeStageTest();self.fx.setUp();self.addCleanup(self.fx.doCleanups)
        self.fx.host.fence_connect=self.fx.connect
        with closing(self.fx.connect()) as db,db:
            db.executescript("CREATE TABLE memory_acl_epoch(session TEXT PRIMARY KEY,rev INTEGER); INSERT INTO memory_acl_epoch VALUES('alice',1);")
        self.folder=TemporaryDirectory(prefix='eva-report-output-');self.addCleanup(self.folder.cleanup)
        self.dest=Path(self.folder.name);self.source=self.fx.root/'alice'/'scan.pdf'
        fixture(self.source)
    def prepare(self):
        self.fx.store.select('alice',self.fx.store.register('alice','pdf',str(self.source.parent),pdf_grant=dict(name='scan.pdf',first=1,last=1)))
        cp=ExcerptCopy(TempOutput(str(self.dest)));self.addCleanup(cp.cancel)
        body,_=confirm_knowledge(self.fx.host,'alice',self.fx.prepare('2026'),20,self.fx.dispatch,self.fx.emit,export=cp)
        item=body['observations'][0]['data']['items'][0]
        self.assertEqual(item['locator'],'pdf_ocr_line')
        return cp,item
    def test_fresh_capture_and_output(self):
        cp,item=self.prepare(); raw=self.source.read_bytes()
        with patch("kb_excerpt_copy.capture_pdf",wraps=capture_pdf) as fresh:
            p=cp.preview('alice',[item['ref']]);self.assertEqual(fresh.call_count,1)
        self.assertFalse(list(self.dest.iterdir()))
        with self.assertRaises(PermissionError):self.source.write_bytes(b'changed')
        result=cp.confirm('alice',p['token'])
        self.assertEqual(result['state'],'saved')
        with zipfile.ZipFile(self.dest/result['filename']) as z:
            xml=z.read('word/document.xml').decode()
            for expected in (item['quote'],item['ref'],item['content_sha256'],item['ocr']['render_sha256'],'\u673a\u5668\u8f6c\u5f55\u672a\u4eba\u5de5\u6838\u5bf9','\u65e0\u7f6e\u4fe1\u5ea6'):
                self.assertIn(expected,xml)
        self.assertEqual(raw,self.source.read_bytes())
    def test_ocr_failure_refused(self):
        cp,item=self.prepare()
        with patch("kb_excerpt_copy.capture_pdf",side_effect=ValueError):
            with self.assertRaises(Denied):cp.preview('alice',[item['ref']])
        self.assertFalse(list(self.dest.iterdir()))


    def test_source_changed_before_preview(self):
        cp,item=self.prepare()
        fixture(self.source,"OTHER 2027")
        with self.assertRaises((Denied,Refused)):cp.preview('alice',[item['ref']])
        self.assertFalse(list(self.dest.iterdir()))
    def test_fresh_witness_disagrees(self):
        cp,item=self.prepare()
        def changed(raw,grant):
            observation=capture_pdf(raw,grant)
            observation["pages"][0]["lines"][0]["text"]="unverified"
            return observation
        with patch("kb_excerpt_copy.capture_pdf",side_effect=changed):
            with self.assertRaises(Denied):cp.preview('alice',[item['ref']])
        self.assertFalse(list(self.dest.iterdir()))
