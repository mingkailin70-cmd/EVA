"""Explicit static section reading and scope, synthetic HTML only."""
import os
from unittest import TestCase
from unittest.mock import patch
import public_web as web
import origin_reader
from source_receipt import event,digest
from ports.web import section_records
from ports.web.unknown_reader import UnknownRead

URL="https://www.example.org/guide"
HTML="""<title>Fixture manual</title>
<main>
<h2>Overview</h2><p>Overview Python cache is not installation.</p>
<section><h2>Install <em>Python</em></h2>
<p>The installer needs Python and a local cache.</p>
<p hidden>Hidden Python installation evidence.</p>
<p>Mixed <span aria-hidden="true">secret</span> paragraph.</p>
<p>Use the mirror &amp; verify package hashes.</p>
</section>
<p>Outside the closed section, Python cache differs.</p>
<h2>Configuration</h2><p>Configuration Python cache is unrelated.</p>
</main>"""
TERM="section:Install Python"


def receipt(url,html):
    return dict(event(url,html.encode(),"TLSv1.3",b"fixture",1,"article"),trust="origin_tls",redirects=0)


class SectionTests(TestCase):
    def setUp(self):
        self.enterContext(patch.dict(os.environ,{"EVA_STATIC_SECTION_READ":"1"}))
        self.enterContext(patch.object(web,"network",return_value=(1,)))
    def test_exact_unique_heading_positions_and_boundary(self):
        r=section_records.observe(URL,HTML,receipt(URL,HTML),TERM,lambda:None)
        self.assertEqual(r['section_state'],'observed')
        self.assertEqual(r['section_heading'],dict(text='Install Python',tag='h2',line=4,column=10,sha256=digest(b'Install Python')))
        self.assertEqual([p['text'] for p in r['passages']],['The installer needs Python and a local cache.','Use the mirror & verify package hashes.'])
        self.assertEqual([(p['source_line'],p['source_column']) for p in r['passages']],[(5,1),(8,1)])
        self.assertEqual((r['section_total'],r['section_omitted']),(2,2))
        self.assertEqual(r['passages'][1]['sha256'],digest(b'Use the mirror & verify package hashes.'))
        nested='<title>Manual</title><h2>Goal</h2><p>Only direct.</p><h3>Child</h3><p>Child text.</p>'
        r=section_records.observe(URL,nested,receipt(URL,nested),'section:Goal',lambda:None)
        self.assertEqual([p['text'] for p in r['passages']],['Only direct.'])
    def test_ambiguous_missing_invalid_and_unverified(self):
        for html,term,reason in [(HTML+'<h2>Install Python</h2>',TERM,'ambiguous_heading'),(HTML,'section:install Python','heading_not_found'),(HTML.replace('<h2>Install <em>Python</em></h2>','<h2 hidden>Install Python</h2>'),TERM,'heading_not_found'),(HTML.replace('</p>','',1),TERM,'structure_unverified')]:
            with self.subTest(reason=reason):
                r=section_records.observe(URL,html,receipt(URL,html),term,lambda:None)
                self.assertEqual(r['section_state'],reason);self.assertEqual(r['passages'],[])
        r=section_records.observe(URL,HTML+'x',receipt(URL,HTML),TERM,lambda:None)
        self.assertEqual(r['section_state'],'source_unverified');self.assertEqual(r['passages'],[])
        with patch.dict(os.environ,{"EVA_STATIC_SECTION_READ":"0"}):
            with self.assertRaises(PermissionError):section_records.observe(URL,HTML,receipt(URL,HTML),TERM,lambda:None)
    def test_native_exact_once_and_reserved_scope(self):
        def job(url=URL,term=TERM,**kw):return UnknownRead('alice','s','job',lambda *_:True,url,term,**kw)
        with patch.object(origin_reader,'_read') as read:
            with patch.dict(os.environ,{"EVA_STATIC_SECTION_READ":"0"}):
                with self.assertRaises(PermissionError):job()
            for url,term,kw in [(URL,'section:  ' ,{}),(URL,TERM,{'visual':True}),(URL.replace('/guide','/a.csv'),TERM,{})]:
                with self.subTest(term=term),self.assertRaises((ValueError,PermissionError)):job(url,term,**kw)
            read.assert_not_called()
        with patch.object(origin_reader,'_read',return_value=(HTML,receipt(URL,HTML))) as read:
            x=job();read.assert_not_called();r=x.confirm('alice',x.proposal)
            self.assertEqual(r['data_observation'],'html_section_paragraphs');self.assertEqual(r['receipt']['digest'],digest(HTML.encode()))
            self.assertEqual(r['navigation'],[]);self.assertEqual(r['sources'],[]);self.assertFalse(r['claim_proven']);self.assertNotIn('visual',r)
            with self.assertRaises(PermissionError):x.confirm('alice',x.proposal)
            read.assert_called_once()
        with patch.object(origin_reader,'_read') as read:
            x=job();x.cancel('alice')
            with self.assertRaises(PermissionError):x.confirm('alice',x.proposal)
            read.assert_not_called()
