from tests import test_project_goal_binding as binding
from local_projects import LocalProjects
import unittest


class SelectionLifecycle(unittest.TestCase):
    def setUp(self):
        self.f=binding.BindingTest()
        self.f.setUp()
        self.addCleanup(self.f.doCleanups)
        self.addCleanup(self.f.host.close)

    def test_cross_instance_switch_away_and_back_revokes_preview(self):
        nonce=self.f.preview('synthetic-switch')
        another=LocalProjects(self.f.projects.path)
        another.select('alice',self.f.b)
        another.select('alice',self.f.a)
        with self.assertRaises(PermissionError):
            self.f.decide(nonce)

    def test_failed_preview_retires_old_binding(self):
        nonce=self.f.preview('synthetic-original')
        with self.assertRaises(PermissionError):
            self.f.host.preview('alice',self.f.c,dict(action='preview',title='new'),self.f.now)
        with self.assertRaises(PermissionError):
            self.f.decide(nonce)

    def test_unrelated_registry_commit_conservatively_revokes(self):
        t=self.f.preview('synthetic-other-write')
        self.f.projects.select('bob',self.f.c)
        with self.assertRaises(PermissionError):self.f.decide(t)
        self.assertEqual(self.f.host.pending,{})

    def test_same_observer_across_worker_threads_and_close(self):
        from concurrent.futures import ThreadPoolExecutor
        with ThreadPoolExecutor(max_workers=1) as pool:
            t=pool.submit(self.f.preview,'synthetic-threaded').result()
        o=self.f.host.pending['alice'][6]
        with ThreadPoolExecutor(max_workers=1) as pool:
            g=pool.submit(self.f.decide,t).result()
        self.assertEqual(self.f.host.linked('alice',self.f.a),[g['id']])
        from sqlite3 import ProgrammingError
        with self.assertRaises(ProgrammingError):o.execute('PRAGMA data_version')
        t=self.f.preview('synthetic-close')
        o=self.f.host.pending['alice'][6]
        self.f.host.close()
        with self.assertRaises(ProgrammingError):o.execute('PRAGMA data_version')
        with self.assertRaises(PermissionError):self.f.decide(t)
        with self.assertRaises(PermissionError):self.f.preview('synthetic-after-close')

    def test_idle_expiry_releases_observer(self):
        import sqlite3
        self.f.host.ttl=0.15
        nonce=self.f.preview()
        observer,timer=self.f.host.pending["alice"][6::2]
        timer.join(3)
        self.assertFalse(timer.is_alive())
        self.assertFalse(self.f.host.pending)
        self.assertRaises(sqlite3.ProgrammingError,observer.execute,"SELECT 1")
        self.assertRaises(PermissionError,self.f.decide,nonce)
