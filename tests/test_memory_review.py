from contextlib import closing
from datetime import datetime, timedelta, timezone
import sqlite3
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import life
import memory_review
import session_memory


class MemoryReviewTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.connect = lambda: sqlite3.connect(Path(tmp.name) / "test.sqlite")
        self.db = self.connect()
        self.db.row_factory = sqlite3.Row
        self.addCleanup(self.db.close)
        self.db.executescript("""
            CREATE TABLE entries(id INTEGER PRIMARY KEY AUTOINCREMENT,kind TEXT,content TEXT,review_at TEXT,done INTEGER);
            CREATE TABLE messages(id INTEGER PRIMARY KEY,session TEXT,role TEXT,content TEXT,created TEXT DEFAULT CURRENT_TIMESTAMP);
        """)
        life.initialize(self.db)
        session_memory.initialize(self.db)
        self.db.execute("INSERT INTO memory_access VALUES('a')")
        self.review = memory_review.Suggestions(self.connect)
        self.text = "我的学习目标是摄影"

    def say(self):
        self.db.execute("INSERT INTO messages(session,role,content) VALUES('a','user',?)", (self.text,))
        self.db.commit()
        return self.review.automatic("a", self.text)

    def test_forgotten_source_stays_out_until_explicit_restatement(self):
        item = self.say()
        result, status = self.review.decide("a",item["token"],"confirm")
        self.assertEqual(status,200)
        self.db.execute("DELETE FROM entries WHERE id=?", (result["id"],))
        self.db.commit()
        review = memory_review.Suggestions(self.connect)
        self.assertIsNone(review.automatic("a",self.text))
        _,status = review.suggest("a",self.text,lambda *_: self.fail("stale input sent"))
        self.assertEqual(status,409)
        self.assertIsNotNone(self.say())
        self.assertFalse(self.db.execute("SELECT 1 FROM entries").fetchone())

    def test_expired_value_needs_fresh_confirmation(self):
        self.db.execute("INSERT INTO entries(kind,content,review_at) VALUES('memory',?,'2001-01-01T00:00:00+00:00')",(self.text,))
        item = self.say()
        self.assertIsNone(item["previous"])
        with patch.object(life.semantic_local,"scores",return_value={}):
            self.assertFalse(life.recall(self.db,"a","学习目标"))
            self.assertEqual(self.review.decide("a",item["token"],"confirm")[1],200)
            self.assertEqual(life.recall(self.db,"a","学习目标"),[self.text])
            self.assertFalse(life.recall(self.db,"b","学习目标"))
            self.assertIsNone(self.say())

    def test_next_day_reconfirmed_value_survives_expired_twin_until_revocation(self):
        old = self.text
        self.db.execute("INSERT INTO entries(kind,content,review_at) VALUES('memory',?,'2001-01-01T00:00:00+00:00')",(old,))
        self.text = "我的学习目标是绘画"
        self.assertEqual(self.review.decide("a",self.say()["token"],"confirm")[1],200)
        self.text = old
        result,status = self.review.decide("a",self.say()["token"],"confirm")
        self.assertEqual(status,200)
        tomorrow = datetime.now(timezone.utc) + timedelta(days=1)
        with closing(self.connect()) as db, db, patch.object(life.semantic_local,"scores",return_value={}):
            db.row_factory = sqlite3.Row
            db.execute("INSERT INTO memory_access VALUES('b')")
            recalled = life.recall(db,"b","学习目标")
            self.assertEqual(recalled,[old])
            snap = session_memory.chat_snapshot(db,"b",recalled,"",[],tomorrow)
            self.assertEqual(snap[1],result["reviewAt"])
            self.assertTrue(session_memory.chat_valid(db,"b",snap,tomorrow))
            self.assertFalse(session_memory.chat_valid(db,"b",snap,datetime.fromisoformat(result["reviewAt"])))
            db.execute("DELETE FROM memory_access WHERE session='b'")
            self.assertFalse(session_memory.chat_valid(db,"b",snap,tomorrow))
            db.execute("DELETE FROM entries WHERE id=?",(result["id"],))
            self.assertEqual(life.recall(db,"a","学习目标"),[])
            stale = session_memory.chat_snapshot(db,"a",recalled,"",[],tomorrow)
            self.assertFalse(session_memory.chat_valid(db,"a",stale,tomorrow))

    def test_correction_invalidates_older_source_and_pending_token(self):
        first = self.say()
        self.assertEqual(self.review.decide("a",first["token"],"confirm")[1],200)
        original = self.text
        self.text = "我的学习目标是绘画"
        edit = self.say()
        self.assertEqual(edit["previous"],original)
        self.assertEqual(self.review.decide("a",edit["token"],"confirm")[1],200)
        with patch.object(life.semantic_local,"scores",return_value={}):
            self.assertEqual(life.recall(self.db,"a","学习目标"),[self.text])
        self.text = original
        token = self.say()["token"]
        self.db.execute("DELETE FROM memory_access WHERE session='a'")
        self.db.execute("INSERT INTO memory_access VALUES('a')")
        self.db.commit()
        self.assertEqual(self.review.decide("a",token,"confirm")[1],409)
        self.assertIsNone(self.review.automatic("a",self.text))

    def test_corrected_older_goal_reaches_next_day_brief_after_reopen(self):
        import profile_local

        first = self.text
        self.db.execute("INSERT INTO memory_access VALUES('b')")
        for self.text in (first, "我的健身目标是游泳", "我的求职目标是做设计师", "我的学习目标是绘画"):
            item = self.say()
            result,status = self.review.decide("a",item["token"],"confirm")
            self.assertEqual(status,200)
        self.assertEqual(item["previous"],first)
        with closing(self.connect()) as db, patch.object(profile_local, "datetime", wraps=datetime) as clock:
            clock.now.return_value = datetime.now(timezone.utc) + timedelta(days=1)
            self.assertEqual(life.goals(db,"b"),[self.text, "我的求职目标是做设计师"])
            goals = next(g["items"] for g in profile_local.profile(db,"b")["groups"] if g["label"]=="当前目标")
            self.assertEqual(goals[0]["text"],self.text)
            self.assertEqual(life.goals(db,None),[])
            db.execute("DELETE FROM entries WHERE id=?",(result["id"],))
            self.assertEqual(life.goals(db,"b"),["我的求职目标是做设计师", "我的健身目标是游泳"])
            clock.now.return_value += timedelta(days=30)
            self.assertEqual(life.goals(db,"b"),[])

    def test_conflict_keeps_confirmed_value_until_fresh_correction(self):
        import json
        old = self.text
        self.review.decide("a", self.say()["token"], "confirm")
        first, second, other = "我的学习目标是美术", "我的学习目标是音乐", "我的健身目标是跑步"
        self.text = "。".join((first, second, other))
        self.assertIsNone(self.say())
        for selected in ([], [first], [second, first, other]):
            output = json.dumps([dict(kind="goal", evidence=v, summary=v) for v in selected])
            result, status = self.review.suggest("a", self.text, lambda *_: output)
            self.assertEqual(status, 200)
            self.assertEqual(result["diagnostic"], "conflicting_values")
            self.assertEqual([p["text"] for p in result["items"]], [other] if other in selected else [])
        self.text = second
        item = self.say()
        self.assertEqual(item["previous"], old)
        self.assertEqual(self.review.decide("a", item["token"], "confirm")[1], 200)
        self.assertEqual(life.goals(self.db, "a"), [second])

    def test_alias_conflict_and_identical_restatement(self):
        self.text = "我最喜欢的饮品是茶；我最喜欢的饮料是水"
        self.assertIsNone(self.say())
        self.text = "我的预算是三千。我的预算是三千"
        self.assertIsNotNone(self.say())

    def test_preference_corrected_or_revoked_while_ranking(self):
        self.text = "我最喜欢的饮料是牛奶"
        old = self.text
        self.assertEqual(self.review.decide("a", self.say()["token"], "confirm")[1], 200)
        self.text = "我最喜欢的饮料是豆浆"
        change = self.say()

        def correct(_, rows):
            self.assertEqual([r["content"] for r in rows], [old])
            self.assertEqual(self.review.decide("a", change["token"], "confirm")[1], 200)
            return {rows[0]["id"]: 1.0}

        def revoke(_, rows):
            self.assertEqual([r["content"] for r in rows], [self.text])
            with closing(self.connect()) as db, db:
                db.execute("DELETE FROM memory_access WHERE session='a'")
            return {rows[0]["id"]: 1.0}

        for update in (correct, revoke):
            with patch.object(life.semantic_local, "scores", side_effect=update):
                self.assertEqual(life.recall(self.db, "a", "饮料"), [])

    def test_duplicate_text_does_not_evict_distinct_active_memories(self):
        now = datetime.now(timezone.utc)
        same = "我喜欢散步"
        others = ["我喜欢画画", "我喜欢摄影"]
        self.db.executemany("INSERT INTO entries(kind,content,review_at) VALUES('memory',?,?)",
                            [(v,None) for v in others] + [(same,None), (same,None),
                            (same,(now-timedelta(days=1)).isoformat())])
        with patch.object(life.semantic_local,"scores",return_value={}):
            values = life.recall(self.db,"a","我的长期记忆")
        self.assertCountEqual(values,[same,*others])
        self.assertIsNone(session_memory.expires(self.db,values,now=now,owner="a"))
        self.db.execute("DELETE FROM memory_access WHERE session='a'")
        self.assertEqual(session_memory.expires(self.db,values,now=now,owner="a"),now.isoformat())

    def test_recall_and_snapshot_compare_instants_across_offsets(self):
        now = datetime.now(timezone.utc)
        west = timezone(-timedelta(hours=8))
        end = (now+timedelta(hours=1)).astimezone(west)
        self.db.execute("INSERT INTO entries(kind,content,review_at) VALUES('memory',?,?)",
                        (self.text,end.isoformat()))
        with patch.object(life.semantic_local,"scores",return_value={}):
            self.assertEqual(life.recall(self.db,"a","我的长期记忆"),[self.text])
        snap = session_memory.chat_snapshot(self.db,"a",[self.text],"",[],now)
        self.assertTrue(session_memory.chat_valid(self.db,"a",snap,now))
        self.assertFalse(session_memory.chat_valid(self.db,"a",snap,end))

    def test_offset_context_legacy_deadlines_and_purge(self):
        east, west = timezone(timedelta(hours=8)), timezone(-timedelta(hours=7))
        now = datetime(2027,1,1,1,30,tzinfo=east)
        end = now + timedelta(hours=1)
        later = (now + timedelta(hours=2)).astimezone(west)
        session_memory.remember(self.db,"a","note",now)
        self.assertEqual(session_memory.epoch(self.db,"a")[2],
                         (now.astimezone(timezone.utc)+timedelta(hours=8)).isoformat())
        self.db.execute("UPDATE working_notes SET expires=?",(later.isoformat(),))
        self.db.execute("INSERT INTO context_expiry VALUES('a',?)",(end.isoformat(),))
        self.db.execute("INSERT INTO messages(session,role,content) VALUES('a','user','hi')")
        session_memory.purge(self.db,now)
        note = session_memory.working(self.db,"a",now)
        history = session_memory.history(self.db,"a",now)
        self.assertEqual(note,"note")
        self.assertTrue(history)
        before, deadline, guarded = session_memory.chat_snapshot(self.db,"a",[],note,history,now)
        self.assertTrue(guarded)
        self.assertEqual(deadline,end.astimezone(timezone.utc).isoformat())
        session_memory.protect(self.db,"a",before,later.isoformat(),now)
        self.assertTrue(session_memory.history(self.db,"a",end-timedelta(microseconds=1)))
        self.assertFalse(session_memory.history(self.db,"a",end.astimezone(west)))
        session_memory.purge(self.db,end.astimezone(west))
        self.assertFalse(session_memory.history(self.db,"a",end))
        self.assertEqual(session_memory.working(self.db,"a",end),"note")
        session_memory.purge(self.db,later.astimezone(east))
        self.assertFalse(self.db.execute("SELECT 1 FROM working_notes").fetchone())

    def test_missing_memory_in_eastern_zone_expires_immediately(self):
        now = datetime(2027,1,2,0,1,tzinfo=timezone(timedelta(hours=8)))
        snap = session_memory.chat_snapshot(self.db,"a",["missing"],"",[],now)
        self.assertEqual(snap[1],now.astimezone(timezone.utc).isoformat())
        self.assertFalse(session_memory.chat_valid(self.db,"a",snap,now))

    def test_cross_session_goal_alias_correction_and_stream_revocation(self):
        import profile_local
        old = "学习目标：素描"
        self.db.execute("INSERT INTO memory_access VALUES('b')")
        self.db.execute("INSERT INTO entries(kind,content) VALUES('memory',?)",(old,))
        self.db.commit()
        now = datetime.now(timezone.utc)
        first = session_memory.chat_snapshot(self.db,"b",[old],"",[],now)
        self.assertTrue(session_memory.chat_valid(self.db,"b",first,now))
        item = self.say()
        self.assertEqual(item["previous"],old)
        result,status = self.review.decide("a",item["token"],"confirm")
        self.assertEqual(status,200)
        self.assertFalse(session_memory.chat_valid(self.db,"b",first,now))
        with closing(self.connect()) as db, db, patch.object(life.semantic_local,"scores",return_value={}):
            db.row_factory = sqlite3.Row
            life.initialize(db)
            self.assertEqual(life.recall(db,"b","我的学习目标"),[self.text])
            current = session_memory.chat_snapshot(db,"b",[self.text],"",[],now)
            db.execute("DELETE FROM memory_access WHERE session='b'")
            db.execute("INSERT INTO memory_access VALUES('b')")
            self.assertFalse(session_memory.chat_valid(db,"b",current,now))
            db.execute("DELETE FROM entries WHERE id=?",(result["id"],))
            life.initialize(db)
            self.assertIsNone(profile_local.learning_goal(db,"b"))
            self.assertEqual(life.recall(db,"b","学习目标"),[])

    def test_legacy_goal_alias_cannot_reappear_after_current_value_deleted(self):
        import profile_local
        self.db.execute("DROP TRIGGER profile_insert")
        self.db.execute("INSERT INTO entries(kind,content) VALUES('memory','学习目标:速写')")
        current = self.db.execute("INSERT INTO entries(kind,content) VALUES('memory',?)",(self.text,)).lastrowid
        self.db.execute("INSERT INTO profile_current VALUES('study',?)",(current,))
        life.initialize(self.db)
        self.assertEqual(life.goals(self.db,"a"),[self.text])
        self.db.execute("DELETE FROM entries WHERE id=?",(current,))
        life.initialize(self.db)
        self.assertIsNone(profile_local.learning_goal(self.db,"a"))
        self.assertEqual(life.goals(self.db,"a"),[])

    def test_expiration_during_review(self):
        item = self.say()
        self.db.execute("INSERT INTO context_expiry VALUES('a','2001-01-01T00:00:00+00:00')")
        self.db.commit()
        self.assertEqual(self.review.decide("a",item["token"],"confirm")[1],409)
        self.assertIsNone(self.review.automatic("a",self.text))

    def test_latest_rejects_expired_offset_even_if_wall_clock_is_later(self):
        self.say()
        now = datetime.now(timezone.utc)
        east = (now-timedelta(minutes=10)).astimezone(timezone(timedelta(hours=8)))
        west = (now+timedelta(minutes=10)).astimezone(timezone(-timedelta(hours=7)))
        self.db.execute("INSERT INTO working_notes VALUES('a','note',?)", (west.isoformat(),))
        self.assertEqual(memory_review.latest(self.db, "a")[1], self.text)
        self.db.execute("INSERT INTO context_expiry VALUES('a',?)", (east.isoformat(),))
        self.assertIsNone(memory_review.latest(self.db, "a"))
        self.db.execute("UPDATE context_expiry SET expires='malformed'")
        self.assertIsNone(memory_review.latest(self.db, "a"))
