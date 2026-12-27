import sqlite3
from contextlib import closing
from datetime import datetime, timezone, timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

import goals_local
import life
import project_goal_binding as binding
from local_projects import LocalProjects


class BindingTest(TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        self.projects = LocalProjects(root/'registry.db')
        self.connect = lambda: sqlite3.connect(root/'schedule.db')
        self.now = datetime.now(timezone.utc)
        self.epoch = 1
        self.host = binding.ProjectGoals(self.projects, self.connect, lambda db,owner:self.epoch)
        self.ids = []
        for name, owner in [('A','alice'),('B','alice'),('C','bob')]:
            folder = root/name
            folder.mkdir()
            (folder/'task.txt').write_text('synthetic document',encoding='utf8')
            self.ids.append(self.projects.register(owner,name,str(folder)))
        self.a,self.b,self.c = self.ids
        self.projects.select('alice',self.a)
        with closing(self.connect()) as db,db:
            db.execute('CREATE TABLE entries(id INTEGER PRIMARY KEY,kind,content,done DEFAULT 0,due)')
            goals_local.initialize(db)
            life.initialize(db)
            db.execute("INSERT INTO goals(title,total) VALUES('A',1)")
            binding.initialize(db)

    def preview(self, title='A'):
        spec=dict(action='preview',title=title,start=(self.now+timedelta(days=2)).date().isoformat(),
                  clock='14:00',interval=1,count=2)
        result=self.host.preview('alice',self.a,spec,self.now)
        self.assertNotIn('token',result)
        self.assertEqual(result['projectName'],'A')
        return result['nonce']

    def decide(self, nonce, owner='alice', confirm=True):
        return self.host.decide(owner,nonce,confirm=confirm,now=self.now)

    def test_binding_history_replay(self):
        token=self.preview()
        self.assertRaises(PermissionError,self.decide,token,'bob')
        gid=self.decide(token)['id']
        self.assertRaises(PermissionError,self.decide,token)
        self.projects.select('alice',self.b)
        self.assertEqual(self.host.linked('alice',self.b),[])
        self.projects.select('alice',self.a)
        again=binding.ProjectGoals(self.projects,self.connect,lambda db,owner:1)
        self.assertEqual(again.linked('alice',self.a),[gid])
        self.assertRaises(PermissionError,again.linked,'bob',self.a)
        self.projects.refresh('alice',self.a)
        self.assertEqual(again.linked('alice',self.a),[])

    def test_revoke_switch_cancel(self):
        t=self.preview()
        self.epoch=2
        self.assertRaises(PermissionError,self.decide,t)
        t=self.preview()
        self.projects.select('alice',self.b)
        self.assertRaises(PermissionError,self.decide,t)
        self.projects.select('alice',self.a)
        t=self.preview()
        self.assertTrue(self.decide(t,confirm=False)['cancelled'])
        self.assertRaises(PermissionError,self.decide,t)
        self.assertEqual(self.host.linked('alice',self.a),[])

    def test_atomic_failure(self):
        t=self.preview()
        with closing(self.connect()) as db,db:
            db.execute("CREATE TRIGGER refuse BEFORE INSERT ON goal_projects BEGIN SELECT RAISE(ABORT,'fixture'); END")
        self.assertRaises(sqlite3.IntegrityError,self.decide,t)
        with closing(self.connect()) as db:
            for table,want in [('entries',0),('goal_steps',0),('goal_projects',0),('goals',1)]:
                self.assertEqual(db.execute('SELECT count(*) FROM '+table).fetchone()[0],want)

    def test_expiry_and_removed_project(self):
        from unittest.mock import patch
        import time
        token=self.preview()
        with patch('project_goal_binding.time.monotonic',return_value=time.monotonic()+301):
            self.assertRaises(PermissionError,self.decide,token)
        token=self.preview()
        self.projects.remove('alice',self.a)
        self.assertRaises(PermissionError,self.decide,token)
        self.assertRaises(PermissionError,self.host.linked,'alice',self.a)
        with closing(self.connect()) as db:
            self.assertEqual(db.execute('SELECT count(*) FROM entries').fetchone()[0],0)
