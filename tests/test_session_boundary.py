import sqlite3
import unittest
from datetime import datetime, timedelta, timezone

import session_memory as memory


class SessionBoundary(unittest.TestCase):
    def setUp(self):
        self.now = datetime(2026, 12, 21, tzinfo=timezone.utc)
        self.db = sqlite3.connect(":memory:")
        self.addCleanup(self.db.close)
        self.db.row_factory = sqlite3.Row
        self.db.executescript("""
            CREATE TABLE messages(id INTEGER PRIMARY KEY, session, role, content);
            CREATE TABLE memory_access(session);
            CREATE TABLE memory_revision(id, rev);
            INSERT INTO memory_revision VALUES(1, 0);
        """)
        memory.initialize(self.db)

    def test_replace_during_generation_with_identical_expiry(self):
        memory.remember(self.db, "a", "old", self.now)
        before = memory.epoch(self.db, "a")
        memory.remember(self.db, "a", "new", self.now)
        self.db.execute("INSERT INTO messages VALUES(NULL,'a','assistant','old')")
        memory.protect(self.db, "a", before, None, self.now)
        self.assertEqual(memory.history(self.db, "a", self.now), [])
        self.assertEqual(memory.working(self.db, "a", self.now), "new")

    def test_clear_removes_only_previous_expiry_for_current_session(self):
        for owner in ("a", "b"):
            self.db.execute("INSERT INTO context_expiry VALUES(?,?)", (owner, self.now.isoformat()))
            self.db.execute("INSERT INTO messages VALUES(NULL,?,'assistant','old')", (owner,))
        memory.remember(self.db, "a", "", self.now)
        self.db.execute("INSERT INTO messages VALUES(NULL,'a','assistant','new')")
        memory.purge(self.db, self.now)
        self.assertEqual(memory.history(self.db, "a", self.now), [{"role":"assistant","content":"new"}])
        self.assertEqual(memory.history(self.db, "b", self.now), [])
