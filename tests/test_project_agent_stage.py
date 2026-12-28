import hashlib
import json
import sqlite3
import tempfile
import unittest
from contextlib import closing
from pathlib import Path

import project_port as pp
from goal_host import GoalHost, Denied
from local_projects import LocalProjects
from project_agent_stage import confirm_knowledge, KnowledgeStage
from tool_run import ToolRun


class KnowledgeStageTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="agent-kb-", dir=Path(__file__).resolve().parents[1])
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.store = LocalProjects(self.root / "projects.sqlite")
        self.host = GoalHost(self.connect)
        with closing(self.connect()) as db, db:
            db.execute("CREATE TABLE memory_access(session TEXT PRIMARY KEY)")
            db.executemany("INSERT INTO memory_access VALUES(?)", [("alice",), ("bob",)])
        for who, label in (("alice", "alpha private evidence"), ("bob", "beta unrelated evidence")):
            folder = self.root / who
            folder.mkdir()
            (folder / "contract.txt").write_text(label, encoding="utf8")
            self.store.select(who, self.store.register(who, who, str(folder)))
        self.addCleanup(self.host.bind_project, "alice", None)

    def connect(self):
        return sqlite3.connect(self.root / "main.sqlite")

    def prepare(self, query="alpha"):
        self.host.bind_project("alice", self.store.open_selected("alice"))
        return self.host.prepare("alice", goal=pp.KB_GOAL, question=query, scope=pp.SCOPE)["requestId"]

    def emit(self, raw, code, first):
        self.assertIsNotNone(first)
        first(lambda: 1)
        return json.loads(raw), code

    def dispatch(self, stage):
        run = ToolRun(stage.steps(), stage.steps(), stage.guard)
        run.dispatch(run.plan([pp.KB_SEARCH]))
        self.assertNotIn("private evidence", str(run.results))
        self.assertEqual(run.results[pp.KB_SEARCH]["matchedFiles"], 1)

    def test_exact_source_and_consumed_ticket(self):
        rid = self.prepare()
        body, code = confirm_knowledge(self.host, "alice", rid, 20, self.dispatch, self.emit)
        self.assertEqual(code, 200)
        self.assertEqual(body["writes"], 0)
        item = body["observations"][0]["data"]["items"][0]
        self.assertEqual(item["quote"], "alpha private evidence")
        self.assertEqual(item["content_sha256"], hashlib.sha256((self.root/"alice"/"contract.txt").read_bytes()).hexdigest())
        self.assertNotIn("beta", str(body))
        with self.assertRaises(Denied):
            confirm_knowledge(self.host, "alice", rid, 20, self.dispatch, self.emit)

    def test_cross_session_and_unconfirmed(self):
        rid = self.prepare()
        with self.assertRaises(PermissionError):
            KnowledgeStage(self.host.grant("alice", rid), "alice", "alpha", pp.SCOPE)
        with self.assertRaises(Denied):
            confirm_knowledge(self.host, "bob", rid, 20, self.dispatch, self.emit)

    def test_revocation_after_dispatch(self):
        rid = self.prepare()
        def revoke(stage):
            self.dispatch(stage)
            self.host.revoke("alice", rid)
        with self.assertRaises(PermissionError):
            confirm_knowledge(self.host, "alice", rid, 20, revoke, self.emit)

    def test_change_after_dispatch_before_send(self):
        other = self.root / "other"
        other.mkdir()
        (other / "contract.txt").write_text("alpha alternate", encoding="utf8")
        alternate = self.store.register("alice", "alternate", str(other))
        rid = self.prepare()
        def changed(raw, code, first):
            source = self.root/"alice"/"contract.txt"
            with self.assertRaises(PermissionError):
                source.write_text("changed", encoding="utf8")
            self.store.select("alice", alternate)
            first(lambda: self.fail("stale data emitted"))
        with self.assertRaises(Denied):
            confirm_knowledge(self.host, "alice", rid, 20, self.dispatch, changed)

    def test_delivery_rechecks_registry_and_regrant(self):
        self.host.fence_connect=self.connect
        with closing(self.connect()) as db,db:
            db.executescript("CREATE TABLE memory_acl_epoch(session TEXT PRIMARY KEY,rev INTEGER); INSERT INTO memory_acl_epoch VALUES('alice',1);")
        other=LocalProjects(self.store.path)
        a=other.selected('alice')
        folder=self.root/'second'
        folder.mkdir()
        (folder/'b.txt').write_text('other',encoding='utf8')
        b=other.register('alice','second',str(folder))
        sent=[]
        for mode in ('switch','regrant','valid'):
            rid=self.prepare()
            def deliver(raw,code,first, *, mode=mode):
                if mode=='switch':
                    other.select('alice',b)
                    other.select('alice',a)
                elif mode=='regrant':
                    with closing(self.connect()) as db,db:
                        db.execute("DELETE FROM memory_access WHERE session='alice'")
                        db.execute("INSERT INTO memory_access VALUES('alice')")
                        db.execute("UPDATE memory_acl_epoch SET rev=rev+2 WHERE session='alice'")
                first(lambda:sent.append(mode) or 1)
            if mode=='valid':
                confirm_knowledge(self.host,'alice',rid,20,self.dispatch,deliver)
            else:
                with self.assertRaises(Denied):
                    confirm_knowledge(self.host,'alice',rid,20,self.dispatch,deliver)
        self.assertEqual(sent,['valid'])

    def test_join_releases_files_at_earlier_deadline_without_request(self):
        from kb_excerpt_copy import ExcerptCopy
        from project_report import TempOutput
        import time
        self.host.fence_connect=self.connect
        with closing(self.connect()) as db,db:
            db.executescript("CREATE TABLE memory_acl_epoch(session TEXT PRIMARY KEY,rev INTEGER); INSERT INTO memory_acl_epoch VALUES('alice',1);")
        with tempfile.TemporaryDirectory(prefix="eva-report-output-") as folder:
            primary,early=(ExcerptCopy(TempOutput(folder)) for _ in range(2))
            for copy,query in ((early,"alpha"),(primary,"private")):
                self.addCleanup(copy.cancel)
                confirm_knowledge(self.host,"alice",self.prepare(query),20,self.dispatch,self.emit,export=copy)
            early.until=time.monotonic()+0.25
            old=primary.timer
            primary.join(early)
            self.assertEqual(primary.until,early.until)
            self.assertTrue(old.finished.is_set())
            primary.timer.join(timeout=2)
            self.assertEqual(primary.state,"closed")
            self.assertEqual(early.state,"closed")

    def test_excerpt_copy_only_after_delivery_and_separate_consent(self):
        from kb_excerpt_copy import ExcerptCopy
        from project_report import TempOutput
        import zipfile
        self.host.fence_connect=self.connect
        with closing(self.connect()) as db,db:
            db.executescript("CREATE TABLE memory_acl_epoch(session TEXT PRIMARY KEY,rev INTEGER); INSERT INTO memory_acl_epoch VALUES('alice',1);")
        folder=tempfile.TemporaryDirectory(prefix="eva-report-output-")
        self.addCleanup(folder.cleanup)
        root=Path(folder.name)
        output=TempOutput(folder.name)
        other=LocalProjects(self.store.path)
        a=other.selected('alice')
        second=self.root/'sibling'
        second.mkdir()
        (second/'b.txt').write_text('not selected')
        b=other.register('alice','second',str(second))
        for mode in ("undelivered","cancel","switch","regrant","reserved_expiry","existing","valid"):
            copy=ExcerptCopy(output)
            if mode=="reserved_expiry":
                import time
                from unittest.mock import patch
                copy.deadline=time.monotonic()+5
            self.addCleanup(copy.cancel)
            rid=self.prepare()
            if mode=="undelivered":
                with self.assertRaises(Denied):
                    confirm_knowledge(self.host,"alice",rid,20,self.dispatch,lambda raw,code,first:first(lambda:0),export=copy)
                self.assertEqual(copy.state,"closed")
                continue
            body,_=confirm_knowledge(self.host,"alice",rid,20,self.dispatch,self.emit,export=copy)
            item=body["observations"][0]["data"]["items"][0]
            offer=copy.preview("alice",[item["ref"]])
            path=root/offer["filename"]
            self.assertFalse(path.exists())
            with self.assertRaises(Denied):copy.confirm("bob",offer["token"])
            with self.assertRaises(Denied):copy.confirm("alice",rid)
            if mode=="cancel":copy.cancel()
            if mode=="switch":
                other.select("alice",b)
                other.select("alice",a)
            if mode=="regrant":
                with closing(self.connect()) as db,db:
                    db.execute("UPDATE memory_acl_epoch SET rev=rev+2")
            if mode=="reserved_expiry":
                # 模拟请求进入后到发布前跨过预留期限，读票仍然有效。
                with patch("kb_excerpt_copy.time.monotonic",return_value=copy.deadline):
                    with self.assertRaises(Denied):copy.confirm("alice",offer["token"])
                self.assertFalse(path.exists())
            elif mode=="existing":
                path.write_bytes(b"existing")
                with self.assertRaises(FileExistsError):copy.confirm("alice",offer["token"])
                self.assertEqual(path.read_bytes(),b"existing")
                path.unlink()
            elif mode=="valid":
                result=copy.confirm("alice",offer["token"])
                self.assertEqual(result["state"],"saved")
                self.assertEqual(hashlib.sha256(path.read_bytes()).hexdigest(),offer["sha256"])
                with zipfile.ZipFile(path) as doc:
                    xml=doc.read("word/document.xml").decode()
                    for key in ("ref","content_sha256","quote"):self.assertIn(item[key],xml)
            else:
                with self.assertRaises(Denied):copy.confirm("alice",offer["token"])
                self.assertFalse(path.exists())
            with self.assertRaises(Denied):copy.confirm("alice",offer["token"])
        self.assertEqual(len(list(root.iterdir())),1)
