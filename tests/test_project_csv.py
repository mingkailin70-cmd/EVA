"""CSV grant and literal evidence on real NTFS/SQLite; no Office, network or export."""
import hashlib
from pathlib import Path
import tempfile
import unittest
from contextlib import closing
from tests import test_project_agent_stage as stage_tests
from project_agent_stage import confirm_knowledge
from kb_excerpt_copy import ExcerptCopy
from project_report import TempOutput
from project_csv import read,grant_ok
from project_documents import ParseRefused
from project_files import Refused
from goal_host import Denied

def grant(name,raw):return dict(name=name,sha256=hashlib.sha256(raw).hexdigest())

class CsvProject(unittest.TestCase):
 def test_literal_bound_and_scope(self):
    f=stage_tests.KnowledgeStageTest();f.setUp();self.addCleanup(f.doCleanups)
    f.host.fence_connect=f.connect
    with closing(f.connect()) as db,db:
        db.executescript("CREATE TABLE memory_acl_epoch(session TEXT PRIMARY KEY,rev INTEGER); INSERT INTO memory_acl_epoch VALUES('alice',1);")
    root=f.root/'alice'
    raw=('\ufeffheader,amount\r\n"北区,真实来源",=SUM(1)\r\nsafe,"quoted ""value"""\r\n').encode('utf8')
    name='metrics.csv';source=root/name;source.write_bytes(raw)
    private=root/'other.csv';private.write_bytes(b'OTHER_UNAPPROVED_SECRET')
    g=grant(name,raw)
    unapproved=f.store.register('alice','no-csv',str(root))
    f.store.select('alice',unapproved)
    p=f.store.open_selected('alice')
    with p.lock:
        try:
            result=p.knowledge(p.ticket,'SUM')
            self.assertEqual(result['matchedPassages'],0)
        finally:p.close()
    key=f.store.register('alice','approved-one-csv',str(root),csv_grant=g)
    f.store.select('alice',key)
    folder=tempfile.TemporaryDirectory(prefix='eva-report-output-');self.addCleanup(folder.cleanup)
    dest=Path(folder.name);cp=ExcerptCopy(TempOutput(str(dest)));self.addCleanup(cp.cancel)
    body,code=confirm_knowledge(f.host,'alice',f.prepare('SUM'),20,f.dispatch,f.emit,export=cp)
    self.assertEqual(code,200);self.assertEqual(body['writes'],0)
    item=body['observations'][0]['data']['items'][0]
    self.assertEqual((item['locator'],item['row'],item['column'],item['quote'],item['content_sha256']),('csv_cell',2,2,'=SUM(1)',g['sha256']))
    self.assertEqual(item['valueType'],'literal_text')
    self.assertEqual(item['number'],2)
    # Direct malicious export of this unsupported format must also fail, not only absence of UI.
    with self.assertRaises(Denied):cp.preview('alice',[item['ref']])
    self.assertEqual(list(dest.iterdir()),[])
    p=f.store.open_selected('alice')
    try:
        expected=p.knowledge(p.ticket,'真实来源')['items'][0]
        self.assertEqual((expected['row'],expected['column'],expected['quote']),(2,1,'北区,真实来源'))
        self.assertEqual(p.knowledge(p.ticket,'OTHER_UNAPPROVED_SECRET')['matchedPassages'],0)
        with self.assertRaises(PermissionError):source.write_bytes(b'changed')
    finally:p.close()
    bob=f.store.open_selected('bob')
    try:self.assertEqual(bob.knowledge(bob.ticket,'SUM')['matchedPassages'],0)
    finally:bob.close()
    changed=raw.replace(b'=SUM(1)',b'=SUM(2)')
    source.write_bytes(changed)
    with self.assertRaisesRegex(Refused,'csv_changed_reapprove'):f.store.refresh('alice',key)
    p=f.store.open_selected('alice')
    try:
        with self.assertRaisesRegex(Refused,'csv_changed_reapprove'):p.knowledge(p.ticket,'SUM')
    finally:p.close()
    fresh=f.store.register('alice','new-csv',str(root),csv_grant=grant(name,changed))
    f.store.select('alice',fresh)
    p=f.store.open_selected('alice')
    try:
        latest=p.knowledge(p.ticket,'SUM')['items'][0]
        self.assertEqual(latest['quote'],'=SUM(2)')
        self.assertNotEqual(latest['ref'],item['ref'])
    finally:p.close()
    self.assertEqual(private.read_bytes(),b'OTHER_UNAPPROVED_SECRET')
    print('NTFS/SQLite CSV: explicit one file, physical positions, original literal =SUM, denied direct export, separate projects, old SHA refused before read and refresh, new explicit grant works; output=0')
 def test_strict_csv_parser(self):
    bad=[b'a,\xff',b'"foo\nbar",x',b'"missing',b'a,\x00',('a'*321).encode(),b','.join([b'a']*33),b'a\n'*129]
    for raw in bad:
        with self.subTest(raw=raw[:30]),self.assertRaises(ParseRefused):read(raw,grant('good.csv',raw))
    self.assertFalse(grant_ok(grant('../bad.csv',b'a')))
    vals=read(b'"one ""quote""",=SUM(1),+foo,-4,@name',grant('good.csv',b'"one ""quote""",=SUM(1),+foo,-4,@name'))
    self.assertEqual([x['quote'] for x in vals],['one "quote"','=SUM(1)','+foo','-4','@name'])
 def test_missing_granted_file(self):
    with tempfile.TemporaryDirectory() as root:
        root=Path(root);(root/'ordinary.txt').write_text('literal')
        from project_files import PinnedFiles
        with self.assertRaisesRegex(Refused,'csv_missing_reapprove'):
            PinnedFiles(str(root),csv_grant=grant('absent.csv',b'x'))
