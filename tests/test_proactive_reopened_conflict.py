from contextlib import closing
from datetime import datetime
from pathlib import Path
from tempfile import TemporaryDirectory
import sqlite3,unittest
import life,proactive

class ReopenedConflict(unittest.TestCase):
    def setUp(self):
        tmp=TemporaryDirectory();self.addCleanup(tmp.cleanup)
        self.path=Path(tmp.name)/'synthetic.db'
        self.now=datetime(2026,12,28,8,tzinfo=life.BJ)
        with closing(self.connect()) as db,db:
            db.execute("CREATE TABLE entries(id INTEGER PRIMARY KEY,kind TEXT,content TEXT,due TEXT,done INTEGER DEFAULT 0,created TEXT DEFAULT CURRENT_TIMESTAMP)")
            life.initialize(db)
            # 已有正式旧版回执表仅两个字段。
            db.execute("CREATE TABLE proactive_conflict_seen(slot TEXT PRIMARY KEY, signature TEXT NOT NULL)")
            db.execute("INSERT INTO proactive_conflict_seen VALUES('2026-12-28 03:00','legacy-fixed')")
            proactive.initialize(db);proactive.initialize(db)
            proactive.configure(db,True)
            self.assertEqual(tuple(db.execute("SELECT * FROM proactive_conflict_seen").fetchone()),('2026-12-28 03:00','legacy-fixed',0))
            self.assertEqual([r[1] for r in db.execute("PRAGMA table_info(proactive_conflict_seen)")],['slot','signature','generation'])
            for label,clock,done in [('A','09:00',0),('B','09:00',0),('C','09:00',1),('D','10:00',0),('E','10:00',0)]:
                db.execute("INSERT INTO entries(kind,content,due,done) VALUES('task',?,?,?)",(label,f'2026-12-28T{clock}:00+08:00',done))
    def connect(self):
        db=sqlite3.connect(self.path);db.row_factory=sqlite3.Row;return db
    def tick(self):
        proactive.collect(self.connect,self.now)
        with closing(self.connect()) as db:return next((x for x in proactive.view(db,self.now)['cards'] if x['kind']=='conflict'),None)
    def receipt(self,slot):
        with closing(self.connect()) as db:return tuple(db.execute('SELECT signature,generation FROM proactive_conflict_seen WHERE slot=?',(slot,)).fetchone())
    def update(self,id,done):
        with closing(self.connect()) as db,db:
            db.execute('BEGIN IMMEDIATE')
            was=db.execute('SELECT done FROM entries WHERE id=?',(id,)).fetchone()[0]
            db.execute('UPDATE entries SET done=? WHERE id=?',(done,id))
            if was==1 and done==0:proactive.entry_reopened(db,id,self.now)
    def ack(self,signature):
        with closing(self.connect()) as db,db:
            db.execute('BEGIN IMMEDIATE');return proactive.dismiss(db,'conflict',signature,self.now)
    def test_exact_restored_group_migration_and_rollback(self):
        ab=self.tick();self.assertEqual([r['id'] for r in ab['sources']],[1,2])
        self.assertTrue(self.ack(ab['signature']))
        de=self.tick();self.assertEqual([r['id'] for r in de['sources']],[4,5])
        self.assertTrue(self.ack(de['signature']));self.assertIsNone(self.tick())
        self.assertEqual(self.receipt('2026-12-28 01:00'),(ab['signature'],0))
        # C 恢复组成不同组 ABC，不更新原 AB 回执代次。
        self.update(3,0);abc=self.tick()
        self.assertEqual([r['id'] for r in abc['sources']],[1,2,3])
        self.assertNotEqual(abc['signature'],ab['signature'])
        self.assertEqual(self.receipt('2026-12-28 01:00'),(ab['signature'],0))
        self.update(3,1);self.assertIsNone(self.tick())
        self.assertFalse(self.ack(abc['signature']))
        self.assertEqual(self.receipt('2026-12-28 01:00'),(ab['signature'],0))
        self.update(1,1);self.assertIsNone(self.tick())
        # 代次必须和真实恢复事务一起回滚。
        with closing(self.connect()) as db:
            db.execute('BEGIN IMMEDIATE')
            db.execute('UPDATE entries SET done=0 WHERE id=1')
            proactive.entry_reopened(db,1,self.now)
            self.assertEqual(db.execute('SELECT generation FROM proactive_conflict_seen WHERE slot=?',('2026-12-28 01:00',)).fetchone()[0],1)
            db.rollback()
            self.assertEqual(db.execute('SELECT done FROM entries WHERE id=1').fetchone()[0],1)
        self.assertEqual(self.receipt('2026-12-28 01:00'),(ab['signature'],0))
        self.update(1,0);fresh=self.tick()
        self.assertEqual([x['id'] for x in fresh['sources']],[1,2]);self.assertNotEqual(fresh['signature'],ab['signature'])
        self.assertEqual(self.receipt('2026-12-28 01:00'),(ab['signature'],1))
        self.assertFalse(self.ack(ab['signature']))
        self.update(1,0);self.assertEqual(self.tick()['signature'],fresh['signature'])
        self.assertTrue(self.ack(fresh['signature']));self.assertIsNone(self.tick())
        self.assertEqual(self.receipt('2026-12-28 01:00'),(fresh['signature'],1))
        self.assertEqual(self.receipt('2026-12-28 02:00'),(de['signature'],0))
        # 标题或同一分钟的时间表示不是恢复事件。
        with closing(self.connect()) as db,db:
            db.execute("UPDATE entries SET content='new-title',due='2026-12-28T01:00:30+00:00' WHERE id=1")
            proactive.initialize(db)
        self.assertIsNone(self.tick())
        self.assertEqual(self.receipt('2026-12-28 01:00'),(fresh['signature'],1))
        self.assertEqual(self.receipt('2026-12-28 02:00'),(de['signature'],0))
        with closing(self.connect()) as db:
            for table in ('life_inbox','desktop_sent'):self.assertEqual(db.execute('SELECT count(*) FROM '+table).fetchone()[0],0)

if __name__=='__main__':unittest.main()
