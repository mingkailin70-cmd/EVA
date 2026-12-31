import unittest
from copy import deepcopy
from unittest.mock import patch
import public_web as web
from ports.web import general_research as general
from research_desk import execute

A="https://docs.python.org/a"
B="https://developer.mozilla.org/b"

class LateResearchReview(unittest.TestCase):
    def setUp(self):
        self.active=True
        self.calls=[]
        self.enterContext(patch.object(web,"network",return_value=1))
        self.enterContext(patch.object(web,"fetch",self.fetch))
        self.current=lambda *args:self.active
        tool,ticket=general.prepare_queries("owner",["first","second"],session="session",task="task",current=self.current)
        self.scope=general.GeneralBingSession("owner","session","task",self.current,tool,ticket)
        self.addCleanup(self.scope.cancel)
        execute(self.scope.discovery(),"web.general.search.2")

    def fetch(self,url,route,guard,events):
        guard()
        self.calls.append(url)
        if url.startswith(web.ENGINES["Bing"]):
            link=A if len(self.calls)==1 else B
            html=f'<title>Fixture</title><h2><a href="{link}">Reference</a></h2>'
        else:
            html=f'<title>Fixture</title><p>Python reference at {url} gives public examples.</p>'
        events.append(web.provenance.event(url,html.encode(),"TLSv1.3",b"fixture",1))
        return html

    def test_late_route_lookup_discards_discovery(self):
        now=0
        self.scope.deadline=10
        def slow_route():
            nonlocal now
            now=10
            return 1
        with patch.object(general.time,"monotonic",lambda:now),patch.object(web,"network",side_effect=slow_route):
            with self.assertRaises(PermissionError):
                self.scope.host_discovery()
        self.assertTrue(self.scope.stop.is_set())
        self.assertEqual(self.scope.hits,{})
        self.assertEqual(len(self.calls),2)

    def test_revocation_during_comparison_projection(self):
        found=self.scope.host_discovery()
        p=self.scope.prepare_sources("owner",[h["id"] for h in found["hits"]],["Python"],"reference")
        execute(self.scope.confirm_sources("owner",p),"web.general.compare")
        self.assertEqual(len(self.scope.host_review()["observations"]),2)
        def copy_then_revoke(value):
            result=deepcopy(value)
            if value is self.scope.comparison:
                self.active=False
            return result
        with patch.object(general,"deepcopy",copy_then_revoke):
            with self.assertRaises(PermissionError):
                self.scope.host_review()
        self.assertTrue(self.scope.stop.is_set())
        self.assertIsNone(self.scope.comparison)
        self.assertEqual(self.scope.reads,{})
        self.assertEqual(len(self.calls),4)

    def test_revocation_during_discovery_projection(self):
        def copy_then_revoke(value):
            result=deepcopy(value)
            if value is self.scope.searches:
                self.active=False
            return result
        with patch.object(general,"deepcopy",copy_then_revoke):
            with self.assertRaises(PermissionError):
                self.scope.host_discovery()
        self.assertTrue(self.scope.stop.is_set())
        self.assertEqual(self.scope.searches,{})
        self.assertEqual(len(self.calls),2)