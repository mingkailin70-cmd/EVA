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
