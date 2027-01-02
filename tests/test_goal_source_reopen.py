import hashlib,json,os,sqlite3,unittest
from pathlib import Path
from contextlib import closing
from datetime import datetime,timedelta,timezone
from unittest.mock import patch

from tests import test_project_report_stage as fixture
from tests import test_grouped_ledger as grouped
from project_evidence_goal import EvidenceGoalStage
import project_goal_binding as binding
import project_goal_sources as sources
from project_files import Refused
from local_projects import LocalProjects
import goals_local,life
from project_numeric_compare import deliver_keyed_numeric_comparison


class SourceReopenTest(unittest.TestCase):
    def setUp(self):
        self.f=fixture.ReportStageTest();self.f.setUp();self.addCleanup(self.f.doCleanups)
        self.connect=self.f.host.connect
        with closing(self.connect()) as db,db:
            db.execute("CREATE TABLE entries(id INTEGER PRIMARY KEY,kind,content,done DEFAULT 0,due)")
            goals_local.initialize(db);life.initialize(db)
            # 实际旧四字段表迁移，保留原目标。
            db.execute("CREATE TABLE goal_projects(goal_id INTEGER PRIMARY KEY,owner TEXT NOT NULL,project TEXT NOT NULL,generation TEXT NOT NULL)")
            self.project=self.f.store.selected("alice")
            _,gen,_=self.f.store.source_catalog("alice")
            db.execute("INSERT INTO goals(id,title,total) VALUES(99,'Legacy fixture',1)")
            db.execute("INSERT INTO goal_projects VALUES(99,'alice',?,?)",(self.project,gen))
            binding.initialize(db);binding.initialize(db)
            db.execute("INSERT INTO memory_access VALUES('bob')")
            db.execute("INSERT INTO memory_acl_epoch VALUES('bob',1)")
        self.goals=binding.ProjectGoals(self.f.store,self.connect,self.access)
        self.addCleanup(self.goals.close)
        self.now=datetime.now(timezone.utc)

    def access(self,db,owner):
        row=db.execute("SELECT rev FROM memory_acl_epoch WHERE session=? AND EXISTS(SELECT 1 FROM memory_access WHERE session=?)",(owner,owner)).fetchone()
        return row[0] if row else None

    def spec(self,title="Follow original source"):
        return dict(action="preview",title=title,start=(self.now+timedelta(days=4)).date().isoformat(),
                    clock="10:30",count=1,interval=1,steps=["Review source"])

    def rows(self):
        with closing(self.connect()) as db:
            db.row_factory=sqlite3.Row
            return {t:[dict(r) for r in db.execute("SELECT * FROM "+t)]
                    for t in ("goals","entries","goal_steps","goal_projects")}

    def stage(self):
        offer,refs=self.f.candidate();s=EvidenceGoalStage(offer,self.goals,"alice",refs,lambda:self.f.live)
        self.addCleanup(s.cancel);return s

    def test_real_binding_reopen_changed_missing_revoked(self):
        before=self.rows()
        s=self.stage(); view=s.preview(self.spec(),self.now)
        self.assertEqual(self.rows(),before)
        created=s.confirm("alice",view["nonce"],confirmed=True,now=self.now)
        gid=created["id"];actual=self.rows()
        b=next(x for x in actual["goal_projects"] if x["goal_id"]==gid)
        raw=b["evidence"]; d=json.loads(raw)
        self.assertNotIn("ALPHA",raw);self.assertNotIn("quote",raw)
        self.assertEqual(d["kind"],"citation")
        self.assertEqual({x["ref"] for x in d["selection"]},set(created["sourceRefs"]))
        self.assertTrue(all(x["location"]["locator"]=="line" and x["location"]["number"]==1 for x in d["selection"]))
        self.assertEqual(len(actual["entries"]),1);self.assertEqual(len(actual["goal_steps"]),1)
        self.goals.close();self.f.host.bind_project("alice",None)
        reopened=binding.ProjectGoals(LocalProjects(self.f.store.path),self.connect,self.access)
        self.addCleanup(reopened.close)
        # 真重新打开，任何新正文读取均强制失败；只允许metadata-only文件属性读取。
        real=sources.open_checked
        used=[]
        def meta(path,is_dir=False,**kw):
            if not is_dir:self.assertIs(kw.get("metadata_only"),True)
            used.append((Path(path).name,is_dir,kw.get("metadata_only")))
            return real(path,is_dir,**kw)
        history={}
        with patch("project_goal_sources.open_checked",side_effect=meta),patch("local_projects.PinnedFiles",side_effect=AssertionError("new document read")):
            current=reopened.source_status("alice",self.project,gid)
            self.assertEqual(current["state"],"current");self.assertFalse(current["contentRehashed"])
            self.assertEqual(reopened.source_status("alice",self.project,99),{"state":"legacy"})
            self.assertEqual(reopened.source_status("bob",self.project,gid),{"state":"revoked"})
            self.assertEqual(self.rows(),actual)
            history["reopened"]=current
            listed=reopened.source_statuses("alice",self.project)
            self.assertEqual({x["state"] for x in listed["items"]},{"current","legacy"})
            self.assertEqual(listed["state"],"reviewed")
            history["reopened_list"]=listed
            # Still same file, same byte length and last-write restored: NTFS ChangeTime must catch it.
            a=self.f.src/"a.txt"; old=a.stat()
            a.write_text("ALPHA changed",encoding="utf8")
            self.assertEqual(a.stat().st_size,old.st_size)
            os.utime(a,ns=(old.st_atime_ns,old.st_mtime_ns))
            stale=reopened.source_status("alice",self.project,gid)
            self.assertEqual(stale["state"],"stale")
            self.assertEqual(next(x for x in stale["sources"] if x["file"]=="a.txt")["state"],"stale")
            self.assertNotIn("ALPHA changed",str(stale))
            history["edited_without_refresh_same_size_and_mtime"]=stale
            (self.f.src/"b.txt").unlink()
            missing=reopened.source_status("alice",self.project,gid)
            self.assertEqual(missing["state"],"missing")
            self.assertEqual(next(x for x in missing["sources"] if x["file"]=="b.txt")["state"],"missing")
            history["deleted_before_refresh"]=missing
        # Only an explicitly user-authorized ordinary refresh may read the modified source.
        reopened.projects.refresh("alice",self.project)
        with patch("local_projects.PinnedFiles",side_effect=AssertionError("new document read")):
            refreshed=reopened.source_status("alice",self.project,gid)
            self.assertEqual(refreshed["state"],"missing")
            self.assertEqual({x["state"] for x in refreshed["sources"]},{"missing","stale"})
            history["after_explicit_refresh"]=refreshed
            listed=reopened.source_statuses("alice",self.project)
            self.assertEqual({x["state"] for x in listed["items"]},{"missing","legacy"})
            history["historical_list"]=listed
        with closing(self.connect()) as db,db:db.execute("DELETE FROM memory_access WHERE session='alice'")
        with patch("project_goal_sources.status",side_effect=AssertionError("revoked must not inspect sources")):
            revoked=reopened.source_status("alice",self.project,gid)
            self.assertEqual(revoked,{"state":"revoked"})
            self.assertEqual(reopened.source_statuses("alice",self.project),{"state":"revoked"})
        history["revoked"]=revoked
        self.assertEqual(self.rows(),actual)
        self.assertTrue(used)
        if os.getenv("EVA_SOURCE_REOPEN_EVIDENCE"):
            Path(os.environ["EVA_SOURCE_REOPEN_EVIDENCE"]).write_text(json.dumps(dict(before=before,created=created,persisted=actual,history=history,metadata_calls=used),indent=2,ensure_ascii=False),encoding="utf8")

    def test_cancel_and_atomic_rollback(self):
        before=self.rows()
        s=self.stage();v=s.preview(self.spec(),self.now)
        self.assertEqual(s.confirm("alice",v["nonce"],confirmed=False,now=self.now)["writes"],0)
        self.assertEqual(self.rows(),before)
        s=self.stage();v=s.preview(self.spec(),self.now)
        with closing(self.connect()) as db,db:
            db.execute("CREATE TRIGGER reject_bound BEFORE INSERT ON goal_projects WHEN NEW.evidence IS NOT NULL BEGIN SELECT RAISE(ABORT,'fixture'); END")
        with self.assertRaises(sqlite3.IntegrityError):
            s.confirm("alice",v["nonce"],confirmed=True,now=self.now)
        self.assertEqual(self.rows(),before)

    def test_wrong_project_or_invalid_stored_record(self):
        s=self.stage();v=s.preview(self.spec(),self.now)
        result=s.confirm("alice",v["nonce"],confirmed=True,now=self.now)
        gid=result["id"]
        with closing(self.connect()) as db,db:
            db.execute("UPDATE goal_projects SET evidence=? WHERE goal_id=?",('{"quote":"untrusted"}',gid))
        self.assertEqual(self.goals.source_status("alice",self.project,gid),dict(state="stale",goalId=gid))
        self.assertEqual(self.goals.source_status("bob",self.project,gid),{"state":"revoked"})

    def test_registry_removal_and_selection_scope(self):
        s=self.stage();v=s.preview(self.spec(),self.now)
        gid=s.confirm("alice",v["nonce"],confirmed=True,now=self.now)["id"]
        otherdir=self.f.src.parent/"other";otherdir.mkdir();(otherdir/"x.txt").write_text("synthetic other",encoding="utf8")
        other=self.f.store.register("alice","other",str(otherdir))
        self.f.store.select("alice",other)
        self.assertEqual(self.goals.source_status("alice",self.project,gid),{"state":"revoked"})
        self.f.store.select("alice",self.project)
        self.assertEqual(self.goals.source_status("alice",other,gid),{"state":"revoked"})
        self.f.store.remove("alice",self.project)
        self.assertEqual(self.goals.source_status("alice",self.project,gid),{"state":"revoked"})

    def test_numeric_bridge_compatible_structured_only(self):
        f=grouped.GroupedLedgerTest();f.setUp();self.addCleanup(f.doCleanups)
        p=f.p
        scope=(p.owner,p.key,p.generation,f.left,f.right,"amount","USD","explicit_key_sum")
        def consume(result):
            _,_,cat=p.store.source_catalog("alice")
            views=[]
            for sel in (f.left,f.right):
                x=next(x for x in cat["files"] if x["fileId"]==sel[0])
                views.append(dict(**x,sheet=sel[2],keyColumn=sel[3],valueColumn=sel[4],firstRow=sel[5],lastRow=sel[6]))
            pairs=[dict(index=i,**r) for i,r in enumerate(result["pairs"],1) if r.get("key") in ("D","F")]
            self.assertEqual(pairs[0]["delta"],"7")
            return sources.bind_comparison(p,dict(alignment="explicit_key_sum",sources=views,pairs=pairs))
        b=deliver_keyed_numeric_comparison(p,p.ticket,f.left,f.right,"amount","USD",lambda *actual:actual==scope,consume,alignment="explicit_key_sum")
        d=json.loads(b.text)
        self.assertEqual(d["selection"]["items"][0]["leftRows"],[3,4])
        self.assertEqual(d["selection"]["items"][0]["rightRows"],[2,3])
        for prohibited in ("delta","USD","amount","quote","999998",'\"key\"','\"left\"','\"right\"'):
            self.assertNotIn(prohibited,b.text)
        self.assertEqual(d["selection"]["items"][1]["state"],"not_comparable")
        self.assertEqual(d["kind"],"comparison")

        # Same new ProjectGoals integration #41 can use, without patching #41 yet.
        business=Path(f.tmp.name)/"numeric-schedule.db"
        connect=lambda:sqlite3.connect(business)
        with closing(connect()) as db,db:
            db.execute("CREATE TABLE entries(id INTEGER PRIMARY KEY,kind,content,done DEFAULT 0,due)")
            goals_local.initialize(db);life.initialize(db);binding.initialize(db)
        g=binding.ProjectGoals(p.store,connect,lambda db,owner:1)
        self.addCleanup(g.close)
        version=p.knowledge_version()
        def guard():
            p.guard(p.ticket)
            if p.knowledge_version()!=version:raise PermissionError()
        v=g.preview("alice",p.key,self.spec("Review difference"),self.now,evidence=b)
        with self.assertRaises(PermissionError):
            g.decide("alice",v["nonce"],confirm=True,now=self.now)
        with closing(connect()) as db:
            self.assertEqual(db.execute("SELECT count(*) FROM goals").fetchone()[0],0)
        v=g.preview("alice",p.key,self.spec("Review difference"),self.now,evidence=b)
        result=g.decide("alice",v["nonce"],confirm=True,now=self.now,commit_guard=guard)
        g.close();p.close()
        reopened=binding.ProjectGoals(LocalProjects(f.p.store.path),connect,lambda db,owner:1)
        self.addCleanup(reopened.close)
        state=reopened.source_status("alice",f.p.key,result["id"])
        self.assertEqual(state["state"],"current")
        self.assertEqual(state["kind"],"comparison")
        self.assertEqual(state["selection"]["items"][0]["leftRows"],[3,4])
        with closing(connect()) as db:
            record=db.execute("SELECT evidence FROM goal_projects").fetchone()[0]
            self.assertNotIn('"delta"',record)
            self.assertEqual(db.execute("SELECT count(*) FROM entries").fetchone()[0],1)

    def test_same_bytes_replacement_and_refresh_invalidate(self):
        s=self.stage();v=s.preview(self.spec(),self.now)
        gid=s.confirm("alice",v["nonce"],confirmed=True,now=self.now)["id"]
        self.f.host.bind_project("alice",None)
        self.assertEqual(self.goals.source_status("alice",self.project,gid)["state"],"current")
        a=self.f.src/"a.txt";old=a.stat();raw=a.read_bytes()
        replacement=self.f.src/"replacement.tmp";replacement.write_bytes(raw)
        os.utime(replacement,ns=(old.st_atime_ns,old.st_mtime_ns));os.replace(replacement,a)
        stale=self.goals.source_status("alice",self.project,gid)
        self.assertEqual(stale["state"],"stale")
        self.assertEqual(next(x for x in stale["sources"] if x["file"]=="a.txt")["state"],"stale")
        self.f.store.refresh("alice",self.project)
        refreshed=self.goals.source_status("alice",self.project,gid)
        self.assertEqual(refreshed["state"],"stale")
        self.assertEqual({x["state"] for x in refreshed["sources"]},{"stale"})
        self.assertTrue(any(x["id"]==gid for x in self.rows()["goals"]))
