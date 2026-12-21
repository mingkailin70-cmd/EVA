import unittest
from unittest.mock import patch
from tool_policy import permitted,TOOLS
import workspace_loop as w
import tempfile,server
from pathlib import Path

class Policy(unittest.TestCase):
    def test_catalog(self):
        self.assertEqual(len(TOOLS),10)
        self.assertEqual(len(permitted('agenda')),3)
        self.assertEqual(len(permitted('agenda',propose=True)),4)
        self.assertFalse(set(permitted('agenda',propose=True)) & set(w.CATALOG))
    def test_no_implicit_grant(self):
        for value in (False,None,1,"true"):
            self.assertFalse(set(permitted('workspace',memory=value)) & w.PRIVATE)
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
