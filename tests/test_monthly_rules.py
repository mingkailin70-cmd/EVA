import sqlite3
import unittest
from contextlib import closing
from datetime import datetime
from pathlib import Path
from tempfile import TemporaryDirectory

import life
from qa.check_v11623_rollback import check_rules


class MonthlyRules(unittest.TestCase):
    def test_february_and_quiet_hours(self):
        rule = dict(kind="reminder", cadence="monthly:last", clock="23:00",
                    quiet=True, created="2026-01-01T00:00:00+08:00")
        for year, day in ((2027, 28), (2028, 29)):
            now = datetime(year, 2, 27, tzinfo=life.BJ)
            self.assertEqual(list(life.occurrences(rule, now)), [
                (datetime(year, 2, day, 23, tzinfo=life.BJ), datetime(year, 3, 1, 7, tzinfo=life.BJ))])
            self.assertFalse(list(life.occurrences(dict(rule, cadence="monthly:31"), now)))

    def test_older_release_rejects_unknown_rules_without_editing(self):
        with TemporaryDirectory() as folder:
            path = Path(folder)/"fixture.db"
            with closing(sqlite3.connect(path)) as db:
                with self.assertRaises(sqlite3.Error):
                    check_rules(path)
                db.execute("CREATE TABLE life_rules(cadence TEXT)")
                db.execute("INSERT INTO life_rules VALUES('weekdays')")
                db.commit()
                check_rules(path)
                db.execute("INSERT INTO life_rules VALUES('monthly:last')")
                db.commit()
                with self.assertRaises(RuntimeError):
                    check_rules(path)
                self.assertEqual(db.execute("SELECT count(*) FROM life_rules").fetchone()[0], 2)
