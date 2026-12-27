import unittest
from unittest.mock import patch
from tool_policy import permitted,TOOLS
import session_memory
import workspace_loop as w
import tempfile,server
from pathlib import Path

class Policy(unittest.TestCase):
    def test_catalog(self):
        self.assertEqual(len(TOOLS),17)
        self.assertEqual(len(permitted('agenda')),3)
        self.assertEqual(len(permitted('agenda',propose=True)),4)
        self.assertFalse(set(permitted('agenda',propose=True)) & set(permitted('workspace',memory=True)))
    def test_no_implicit_grant(self):
        for value in (False,None,1,"true"):
            self.assertFalse(set(permitted('workspace',memory=value)) & {'memory.goals','memory.recall'})
    def test_revoke_during_read(self):
        with tempfile.TemporaryDirectory() as folder,patch.object(server,'DB',Path(folder)/'test.sqlite'):
            server.initialize()
            with server.closing(server.connect()) as db,db:
                db.execute("insert into memory_access values('a')")
            def revoke(*_):
                with server.closing(server.connect()) as db,db:
                    db.execute('delete from memory_access')
                return ['private-fixture']
            with patch.object(w.profile_local,'active_goals',revoke):
                reply=w.run(server.connect,'a','学习目标')
                self.assertEqual(reply['state'],'incomplete')
                self.assertNotIn('private-fixture',str(reply))

    def test_replan(self):
        import json,threading
        with tempfile.TemporaryDirectory() as folder,patch.object(server,'DB',Path(folder)/'test.sqlite'):
            server.initialize()
            frames=[]
            def plan(_,frame):
                frames.append(json.loads(frame))
                return ['["tasks.list"]','["tasks.conflicts"]','[]'][len(frames)-1]
            q='明天的待办和冲突'
            reply=w.run(server.connect,'a',q,plan)
            self.assertEqual(reply['state'],'read_only')
            self.assertEqual(frames[1]['observations'][0]['count'],0)
            self.assertEqual(frames[2]['pending'],[])
            stop=threading.Event()
            def cancel(*_):
                stop.set()
                return '["tasks.list"]'
            self.assertFalse(w.run(server.connect,'a',q,cancel,stop=stop)['tools'])
            for raw in ('["tasks.list"]','["tasks.preview_reschedule"]','["memory.recall"]','[]'):
                self.assertEqual(w.run(server.connect,'a',q,lambda *_, raw=raw:raw)['state'],'incomplete')
            self.assertFalse(w.run(server.connect,'a','明天15点后的待办',plan)['tools'])

    def test_restart_and_expiry(self):
        from datetime import datetime,timezone,timedelta
        now=datetime.now(timezone.utc)
        with tempfile.TemporaryDirectory() as folder,patch.object(server,'DB',Path(folder)/'test.sqlite'):
            server.initialize()
            with server.closing(server.connect()) as db,db:
                session_memory.remember(db,'a','new',now)
                db.execute("insert into context_expiry values('a',?)",(now.isoformat(),))
            server.initialize()
            with server.closing(server.connect()) as db,db:
                session_memory.purge(db,now)
                self.assertEqual(session_memory.working(db,'a',now),'new')
                self.assertFalse(session_memory.working(db,'b',now))
                session_memory.purge(db,now+timedelta(hours=8))
            server.initialize()
            with server.closing(server.connect()) as db:
                self.assertFalse(session_memory.working(db,'a',now))

    def test_stream_protocol(self):
        import io,json
        handler=object.__new__(server.Handler)
        handler.wfile=io.BytesIO()
        handler.send_response=lambda *_:None
        handler.send_header=lambda *_:None
        handler.end_headers=lambda:None
        with tempfile.TemporaryDirectory() as folder,patch.object(server,'DB',Path(folder)/'temp.sqlite'):
            server.initialize()
            with patch.object(server.ModelPort,'stream',side_effect=[iter(['{"tool":"clock.today","args":{}}']),iter(['{"finish":true}'])]):
                handler.run_tools('a','现在几号了')
            token,text,end=map(json.loads,handler.wfile.getvalue().splitlines())
            self.assertIn('cancelToken',token)
            self.assertIn(chr(10),text['text'])
            self.assertEqual(end['rounds'],2)
            self.assertEqual(end['state'],'read_only')
