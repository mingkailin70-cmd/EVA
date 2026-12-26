import sqlite3
import unittest
import tempfile
from pathlib import Path
from unittest.mock import patch
import release_plan as p
import server


class Workflow(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        for ctx in [patch.object(server,"DB",Path(tmp.name)/"test.db"),
                    patch.object(p,"network",return_value=(1,b"net")),
                    patch.object(p,"hardware",return_value={"installed":"1","covered":True}),
                    patch.object(p,"release",return_value={"tag":"v2"})]:
            ctx.start()
            self.addCleanup(ctx.stop)
        server.initialize()
        self.addCleanup(p.JOBS.clear)
        self.ticket=self.call("prepare",mode="weekend")

    def call(self,action,owner="a",**kw):
        return p.run(dict(action=action,**kw),owner,server.connect,lambda *_:'["not.allowed"]')

    def test_single(self):
        out=self.call("confirm",**self.ticket)
        self.assertEqual(out["planner"],"host")
        data=dict(**self.ticket,preview=out["results"]["weekend.preview"])
        self.assertEqual(self.call("commit",**data)["state"],"created")
        with self.assertRaises(ValueError):self.call("commit",**data)

    def test_cancel(self):
        with self.assertRaises(ValueError):self.call("confirm","b",**self.ticket)
        self.call("cancel",**self.ticket)
        with self.assertRaises(ValueError):self.call("confirm",**self.ticket)

    def test_changed(self):
        out=self.call("confirm",**self.ticket)
        plan=out["results"]["weekend.preview"]
        with self.assertRaises(ValueError):self.call("commit",preview=dict(plan,title="forged"),**self.ticket)
        with p.closing(server.connect()) as db,db:
            db.execute("INSERT INTO entries(kind,content,due) VALUES('task','test',?)",(plan["due"],))
        with self.assertRaises(ValueError):self.call("commit",preview=plan,**self.ticket)

    def test_offline(self):
        with patch.object(p,"network",side_effect=OSError):
            t=self.call("prepare",mode="hardware")
            self.assertEqual(self.call("confirm",**t)["trace"],["device.summary"])
