import unittest
from unittest.mock import patch
from urllib.parse import urlsplit
import public_web as web
from research_desk import ResearchDesk

class ReaderUnification(unittest.TestCase):
    def setUp(self):
        self.calls=[]
        self.hosts=list(sorted(web.READERS))
        self.desk=ResearchDesk()
        self.enterContext(patch.object(web,'network',return_value=(8123,b'route')))
        self.enterContext(patch.object(web,'fetch',side_effect=self.fetch))
        self.key=self.desk.request('owner',dict(action='prepare',query='reference'))['id']

    def fetch(self,url,route,guard,events):
        guard(); self.calls.append(url)
        if urlsplit(url).hostname=='cn.bing.com':
            html=''.join(f'<h2><a href="https://{h}/reference">reference {h}</a></h2>' for h in self.hosts)
        elif getattr(self,"distinct",False):
            topic="regional transport timetables" if urlsplit(url).hostname=="www.fujian.gov.cn" else "PowerShell scripting commands"
            html=f'<title>Public Reference</title><p>Reference guide for {topic}.</p>'
        else:
            html=f'<title>Public Reference</title><p>Public reference content from the requested reader: {url}.</p>'
        events.append(web.provenance.event(url,html.encode(),'TLSv1.3',b'fixture',1))
        return html

    def call(self,action,**kw):
        return self.desk.request('owner',dict(id=self.key,action=action,**kw))

    def test_all_exact_reviewed_readers(self):
        self.assertEqual(set(web.READERS),set(self.hosts))
        hits=self.call('search',query='reference')['hits']
        self.assertEqual({urlsplit(h['url']).hostname for h in hits if h['eligible']},web.READERS)
        self.assertEqual(len(self.calls),1)

    def test_new_official_readers_evidence_not_verified(self):
        self.distinct=True
        hits=self.call('search',query='reference')['hits']
        by_host={urlsplit(h['url']).hostname:h['id'] for h in hits}
        proposal=self.call('select',ids=[by_host['learn.microsoft.com'],by_host['www.fujian.gov.cn']],term='reference')
        data=self.call('read',nonce=proposal['nonce'])
        self.assertEqual(len(self.calls),3)
        self.assertEqual(data['sources'],[])
        self.assertEqual(data['status'],'two_distinct_publisher_observations')

    def test_shared_template_with_distinct_urls_is_not_corroboration(self):
        hits=self.call('search',query='reference')['hits']
        by_host={urlsplit(h['url']).hostname:h['id'] for h in hits}
        proposal=self.call('select',ids=[by_host['learn.microsoft.com'],by_host['www.fujian.gov.cn']],term='reference')
        data=self.call('read',nonce=proposal['nonce'])
        self.assertTrue(data['overlapping_passage_content'])
        self.assertEqual(data['status'],'insufficient_distinct_observations')
        self.assertEqual(data['sources'],[])

    def test_same_city_publisher_cannot_count_twice(self):
        hits=self.call('search',query='reference')['hits']; by_host={urlsplit(h['url']).hostname:h['id'] for h in hits}
        with self.assertRaises(PermissionError): self.call('select',ids=[by_host['www.fuzhou.gov.cn'],by_host['wlj.fuzhou.gov.cn']],term='reference')
        self.assertEqual(len(self.calls),1)

    def test_unknown_subdomain_and_other_gov_are_discovery_only(self):
        self.hosts=['docs.python.org','evil.python.org','other.gov.cn','other.edu.cn','unlisted.example.com']
        hits=self.call('search',query='reference')['hits']; by_host={urlsplit(h['url']).hostname:h for h in hits}
        self.assertTrue(by_host['docs.python.org']['eligible'])
        for h in self.hosts[1:]: self.assertFalse(by_host[h]['eligible'])
        with self.assertRaises(PermissionError): self.call('select',ids=[by_host['other.gov.cn']['id']],term='reference')
        self.assertEqual(len(self.calls),1)
