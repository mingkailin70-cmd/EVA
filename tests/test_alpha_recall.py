"""Synthetic user messages through extraction, confirmation and chat retrieval."""
from contextlib import closing
from datetime import datetime, timezone
import json
from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest.mock import patch

import life
import memory_origin
import memory_review
import profile_local
import session_memory


class AlphaRecall(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name) / "synthetic.db"
        self.db = self.connect()
        self.addCleanup(self.db.close)
        self.db.executescript("""
            CREATE TABLE entries(id INTEGER PRIMARY KEY, kind TEXT, content TEXT, review_at TEXT, done INTEGER);
            CREATE TABLE messages(id INTEGER PRIMARY KEY, session TEXT, role TEXT, content TEXT,
                                  created TEXT DEFAULT CURRENT_TIMESTAMP);
        """)
        life.initialize(self.db)
        session_memory.initialize(self.db)
        self.db.execute("INSERT INTO memory_access VALUES('a'),('b')")
        self.review = memory_review.Suggestions(self.connect)
        scores = patch.object(life.semantic_local,"scores",return_value={})
        scores.start()
        self.addCleanup(scores.stop)

    def connect(self):
        db = sqlite3.connect(self.path)
        db.row_factory = sqlite3.Row
        return db

    def propose(self, session, text, kind="constraint"):
        self.db.execute("INSERT INTO messages(session,role,content) VALUES(?,'user',?)",(session,text))
        self.db.commit()
        extraction = json.dumps([dict(kind=kind, evidence=text, summary=text)])
        result, code = self.review.suggest(session,text,lambda *_: extraction)
        self.assertEqual(code,200)
        return result["items"][0]

    def confirm(self, session, item):
        result, code = self.review.decide(session,item["token"],"confirm")
        self.assertEqual(code,200)
        return result["id"]

    def test_budget_correction_does_not_leave_old_value_in_chat(self):
        original, changed = "我的预算是六百元", "我的预算改为四百元"
        question = "我之前说的预算是多少？"
        old_id = self.confirm("a",self.propose("a",original))
        proof = session_memory.chat_snapshot(self.db,"a",[original],"",[],datetime.now(timezone.utc))
        edit = self.propose("b",changed)
        self.assertEqual(life.recall(self.db,"a",question),[original])
        new_id = self.confirm("b",edit)
        with closing(self.connect()) as db, db:
            self.assertEqual(life.recall(db,"a",question),[changed])
            self.assertEqual(edit["previous"],original)
            self.assertEqual(new_id,old_id)
            self.assertFalse(session_memory.chat_valid(db,"a",proof,datetime.now(timezone.utc)))
            self.assertEqual(life.recall(db,"unapproved",question),[])
            db.execute("DELETE FROM entries WHERE id=?",(new_id,))
            profile_local.initialize(db)
            self.assertEqual(life.recall(db,"a",question),[])

    def test_goal_edit_requires_confirmation_and_distinct_scopes_survive(self):
        old = "我的求职目标是产品经理"
        self.confirm("a",self.propose("a",old,"goal"))
        other = "我的学习目标是书法"
        self.confirm("a",self.propose("a",other,"goal"))
        edit = self.propose("b","我的求职目标改成算法工程师","goal")
        self.assertEqual(edit["previous"],old)
        self.assertEqual(self.review.decide("b",edit["token"],"dismiss")[1],200)
        self.assertCountEqual(life.goals(self.db,"a"),[old,other])
        self.assertIsNone(profile_local.slot_of("我朋友的预算改为三百元"))
        self.assertIsNone(profile_local.slot_of("我的旅行预算改为三百元"))

    def test_upgrade_retires_legacy_duplicate_and_preserves_tombstone(self):
        old = self.confirm("a",self.propose("a","我的预算是五百元"))
        self.db.execute("DROP TRIGGER profile_insert")
        text = "我的预算调整为七百元"
        newer = self.db.execute("INSERT INTO entries(kind,content) VALUES('memory',?)",(text,)).lastrowid
        memory_origin.record(self.db,newer,"constraint","manual")
        self.db.execute("UPDATE memory_origin SET confirmed_at='2021-01-01T00:00:00+00:00' WHERE entry_id=?",(old,))
        self.db.execute("INSERT INTO messages(session,role,content) VALUES('a','assistant','old answer')")
        self.db.commit()
        profile_local.initialize(self.db)
        self.assertEqual(life.recall(self.db,"b","预算"),[text])
        self.assertFalse(session_memory.history(self.db,"a",datetime.now(timezone.utc)))
        epoch = session_memory.epoch(self.db,"a")
        profile_local.initialize(self.db)
        self.assertEqual(session_memory.epoch(self.db,"a"),epoch)
        self.db.execute("DELETE FROM entries WHERE id=?",(newer,))
        profile_local.initialize(self.db)
        self.assertEqual(life.recall(self.db,"a","预算"),[])

    def test_newer_manual_goal_alias_supersedes_legacy_goal_across_sessions(self):
        old = self.confirm("a",self.propose("a","我的学习目标是摄影","goal"))
        proof = session_memory.chat_snapshot(self.db,"a",["我的学习目标是摄影"],"",[],datetime.now(timezone.utc))
        # 旧版未将用户手动保存的目标标签纳入单值指针。
        self.db.execute("DROP TRIGGER profile_insert")
        text = "学习目标：速写"
        new = self.db.execute("INSERT INTO entries(kind,content) VALUES('memory',?)",(text,)).lastrowid
        memory_origin.record(self.db,new,"goal","manual")
        self.db.execute("UPDATE memory_origin SET confirmed_at='2021-01-01T00:00:00+00:00' WHERE entry_id=?",(old,))
        self.db.commit()
        with closing(self.connect()) as db, db:
            profile_local.initialize(db)
            self.assertEqual(life.recall(db,"b","我的学习目标是什么"),[text])
            self.assertEqual(profile_local.learning_goal(db,"b"),text)
            self.assertFalse(session_memory.chat_valid(db,"a",proof,datetime.now(timezone.utc)))
            db.execute("DELETE FROM entries WHERE id=?",(new,))
            profile_local.initialize(db)
            self.assertEqual(life.recall(db,"b","我的学习目标是什么"),[])
