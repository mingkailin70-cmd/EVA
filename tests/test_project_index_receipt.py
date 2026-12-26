"""Real NTFS and separate SQLite receipts, no model, network or private sources."""
import hashlib, json, os, sqlite3, tempfile, unittest
from contextlib import closing
from pathlib import Path
from unittest.mock import patch

import index_jobs as ij
from goal_host import GoalHost, Denied
from local_projects import LocalProjects
from project_files import PinnedFiles
import project_port as pp

def sha(path):return hashlib.sha256(path.read_bytes()).hexdigest()

class IndexReceiptTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory(prefix="index-receipt-",dir=Path(__file__).resolve().parents[1])
        self.addCleanup(self.temp.cleanup)
        self.folder=Path(self.temp.name)/"synthetic";self.folder.mkdir()
        self.dbpath=Path(self.temp.name)/"main.sqlite";self.regpath=Path(self.temp.name)/"projects.sqlite"
        for name in ("same.txt","edited.txt","gone.txt","identity.md"):
            (self.folder/name).write_text("old-content-"+name,encoding="utf-8")
        self.initial={x.name:sha(x) for x in self.folder.iterdir()}
        self.store=LocalProjects(self.regpath);self.key=self.store.register("alice","test-project",str(self.folder))
        self.store.select("alice",self.key)
        self.host=GoalHost(self.connect)
        with closing(self.connect()) as db,db:
            db.executescript("""CREATE TABLE memory_access(session TEXT PRIMARY KEY);
               CREATE TABLE memory_acl_epoch(session TEXT PRIMARY KEY,rev INTEGER NOT NULL);
               INSERT INTO memory_access VALUES('alice'),('bob');
               INSERT INTO memory_acl_epoch VALUES('alice',1),('bob',1);""")
            ij.initialize(db);ij.initialize(db)
        self.jobs=ij.IndexJobs(self.connect,self.fence,self.host,self.store)
    def tearDown(self):self.host.bind_project("alice",None)
    def connect(self):
        d=sqlite3.connect(self.dbpath,timeout=2);d.row_factory=sqlite3.Row;return d
    def fence(self):
        d=sqlite3.connect(self.dbpath,timeout=0);d.row_factory=sqlite3.Row;return d
    def run_job(self):
        j,response=self.jobs.start("alice",self.key)
        self.assertEqual(response["state"],"accepted")
        self.assertNotIn("sourceChanges",response)
        self.jobs.run(j)
        result=self.jobs.status("alice",self.key)
        self.assertEqual(result["state"],"completed",result)
        self.assertTrue(result["resultCurrent"])
        return j,result
    def alter(self):
        edited=self.folder/"edited.txt";st=edited.stat()
        edited.write_text("new-content-edited.txt",encoding="utf-8")
        os.utime(edited,ns=(st.st_atime_ns,st.st_mtime_ns)) # same size+mtime, different SHA
        self.assertEqual(edited.stat().st_size,st.st_size);self.assertEqual(edited.stat().st_mtime_ns,st.st_mtime_ns)
        replaced=self.folder/"identity.md";before=replaced.stat()
        new=Path(self.temp.name)/"replacement.tmp";new.write_bytes(replaced.read_bytes())
        os.utime(new,ns=(before.st_atime_ns,before.st_mtime_ns));os.replace(new,replaced)
        (self.folder/"gone.txt").unlink()
        (self.folder/"added.md").write_text("new-document-synthetic",encoding="utf-8")

    def test_actual_changed_added_deleted_replaced_same_metadata(self):
        self.host.bind_project("alice",self.store.open_selected("alice"))
        old_ticket=self.host.prepare("alice",goal=pp.KB_GOAL,question="old-content",scope=pp.SCOPE)["requestId"]
        self.alter();j,result=self.run_job()
        c=result["sourceChanges"]
        self.assertEqual(c["counts"],dict(added=1,removed=1,modified=1,replaced=1,unchanged=1))
        self.assertEqual(c["baseGeneration"],j["base_gen"]);self.assertEqual(c["targetGeneration"],j["target_gen"])
        by={x["file"]:x for x in c["files"]}
        self.assertEqual(set(by),{"added.md","gone.txt","identity.md","edited.txt"})
        for name,row in by.items():
            self.assertEqual(row["oldSha256"],self.initial.get(name))
            self.assertEqual(row["newSha256"],sha(self.folder/name) if (self.folder/name).exists() else None)
        self.assertEqual(by["identity.md"]["oldSha256"],by["identity.md"]["newSha256"])
        self.assertNotEqual(by["edited.txt"]["oldSha256"],by["edited.txt"]["newSha256"])
        self.assertNotIn(str(self.folder),json.dumps(c))
        self.assertNotIn("old-content",json.dumps(c));self.assertNotIn("new-document-synthetic",json.dumps(c))
        with self.assertRaises(Denied):self.host.check(("alice",old_ticket),"ready")
        status,commit=self.jobs.bound_status("alice",self.key)
        self.assertEqual(status,result)
        sent=[];commit(lambda:(sent.append(True),1)[1]);self.assertEqual(sent,[True])

    def test_no_change_and_superseded_receipt(self):
        self.alter();j,first=self.run_job()
        old_response,old_commit=self.jobs.bound_status("alice",self.key)
        k,second=self.run_job()
        self.assertEqual(second["sourceChanges"]["counts"]["unchanged"],4)
        self.assertEqual(second["sourceChanges"]["files"],[])
        self.assertEqual(first["sourceChanges"]["targetGeneration"],second["sourceChanges"]["baseGeneration"])
        sent=[]
        with self.assertRaises(Denied):old_commit(lambda:(sent.append(True),1)[1])
        self.assertEqual(sent,[])

    def test_restart_before_commit_clears_staged_receipt(self):
        self.alter();j,_=self.jobs.start("alice",self.key)
        self.jobs.stage(j,"reading")
        old=self.jobs.registration_manifest("alice",self.key,j["base_gen"])
        pin,data=self.store.prepare_refresh("alice",self.key,j["base_gen"],j["target_gen"],lambda:None)
        self.jobs.stage(j,"indexing",ij.source_changes(old,pin.manifest(),j["base_gen"],j["target_gen"]))
        pin.close();self.jobs.execution.release()
        restarted=ij.IndexJobs(self.connect,self.fence,self.host,self.store)
        with patch("project_files.PinnedFiles.__init__",side_effect=AssertionError("no source read during recovery")):
            restarted.recover()
            status=restarted.status("alice",self.key)
        self.assertEqual(status["state"],"interrupted")
        self.assertNotIn("sourceChanges",status)
        with closing(self.connect()) as db:
            self.assertIsNone(restarted.row(db,"alice",self.key)["source_changes"])

    def test_restart_after_project_commit_recovers_current_receipt(self):
        self.alter();j,_=self.jobs.start("alice",self.key)
        self.jobs.stage(j,"reading")
        old=self.jobs.registration_manifest("alice",self.key,j["base_gen"])
        pin,data=self.store.prepare_refresh("alice",self.key,j["base_gen"],j["target_gen"],lambda:None)
        receipt=ij.source_changes(old,pin.manifest(),j["base_gen"],j["target_gen"])
        self.jobs.stage(j,"indexing",receipt)
        self.store.commit_refresh("alice",self.key,j["base_gen"],j["target_gen"],pin,data)
        pin.close();self.jobs.execution.release()
        restarted=ij.IndexJobs(self.connect,self.fence,self.host,self.store)
        with patch("project_files.PinnedFiles.__init__",side_effect=AssertionError("no source read in status/recovery")):
            restarted.recover();result=restarted.status("alice",self.key)
            status,commit=restarted.bound_status("alice",self.key)
            commit(lambda:1)
        self.assertEqual(result["state"],"completed")
        self.assertEqual(result["sourceChanges"],receipt)
        self.assertEqual(status,result)

    def test_acl_revoke_regrant_and_cross_owner(self):
        self.alter();self.run_job();status,commit=self.jobs.bound_status("alice",self.key)
        self.assertIn("sourceChanges",status)
        with self.host.access_change("alice",False):
            with closing(self.connect()) as db,db:
                db.execute("DELETE FROM memory_access WHERE session='alice'")
                db.execute("UPDATE memory_acl_epoch SET rev=rev+1 WHERE session='alice'")
        with self.assertRaises(Denied):self.jobs.status("alice",self.key)
        with self.assertRaises(Denied):self.jobs.status("bob",self.key)
        with self.host.access_change("alice",True):
            with closing(self.connect()) as db,db:
                db.execute("INSERT INTO memory_access VALUES('alice')")
                db.execute("UPDATE memory_acl_epoch SET rev=rev+1 WHERE session='alice'")
        status=self.jobs.status("alice",self.key)
        self.assertTrue(status["resultCurrent"])
        self.assertNotIn("sourceChanges",status)
        sent=[]
        with self.assertRaises(Denied):commit(lambda:(sent.append(True),1)[1])
        self.assertEqual(sent,[])

    def test_cancel_and_failed_staging_never_display_receipt(self):
        self.alter()
        j,_=self.jobs.start("alice",self.key);self.jobs.stage(j,"reading")
        old=self.jobs.registration_manifest("alice",self.key,j["base_gen"])
        pin,data=self.store.prepare_refresh("alice",self.key,j["base_gen"],j["target_gen"],lambda:None)
        receipt=ij.source_changes(old,pin.manifest(),j["base_gen"],j["target_gen"])
        self.jobs.stage(j,"indexing",receipt)
        status=self.jobs.status("alice",self.key)
        self.assertNotIn("sourceChanges",status) # active and unpublished
        status,code=self.jobs.cancel("alice",self.key,j["job"])
        pin.close();self.jobs.execution.release()
        self.assertEqual(code,200);self.assertEqual(status["state"],"cancelled")
        self.assertNotIn("sourceChanges",self.jobs.status("alice",self.key))
        with closing(self.connect()) as db:
            self.assertIsNone(self.jobs.row(db,"alice",self.key)["source_changes"])

    def test_failure_with_changed_source_clears_staged_receipt(self):
        self.alter()
        j,_=self.jobs.start("alice",self.key)
        original=self.store.commit_refresh
        def fail(*a,**k):raise ij.Refused("source_changed_refresh_required")
        with patch.object(self.store,"commit_refresh",fail):
            self.jobs.run(j)
        status=self.jobs.status("alice",self.key)
        self.assertEqual(status["state"],"failed");self.assertNotIn("sourceChanges",status)
        with closing(self.connect()) as db:
            self.assertIsNone(self.jobs.row(db,"alice",self.key)["source_changes"])

    def test_selection_and_sync_refresh_hide_old_receipt(self):
        self.alter();self.run_job()
        _,commit=self.jobs.bound_status("alice",self.key)
        second=Path(self.temp.name)/"other";second.mkdir();(second/"two.txt").write_text("other",encoding="utf-8")
        other=self.store.register("alice","other",str(second))
        self.jobs.select("alice",other)
        self.assertEqual(self.jobs.status("alice",other),{"state":"none"})
        with self.assertRaises(Denied):self.jobs.status("alice",self.key)
        with self.assertRaises(Denied):commit(lambda:1)
        self.jobs.select("alice",self.key);self.store.refresh("alice",self.key)
        status=self.jobs.status("alice",self.key)
        self.assertFalse(status["resultCurrent"]);self.assertNotIn("sourceChanges",status)

    def test_corrupt_receipt_never_exposes_path_or_wrong_hash(self):
        self.alter();self.run_job()
        with closing(self.connect()) as db,db:
            r=self.jobs.row(db,"alice",self.key);receipt=json.loads(r["source_changes"])
            receipt["files"][0]["file"]="C:\\secret\\file.txt"
            db.execute("UPDATE project_index_jobs SET source_changes=? WHERE owner='alice'",(json.dumps(receipt),))
        status=self.jobs.status("alice",self.key)
        self.assertNotIn("sourceChanges",status);self.assertTrue(status["sourceChangesUnavailable"])
        self.assertNotIn("secret",str(status))

    def test_legacy_schema_and_legacy_completed_job_migrate_idempotently(self):
        old=Path(self.temp.name)/"old-main.sqlite"
        with closing(sqlite3.connect(old)) as db,db:
            db.executescript("""CREATE TABLE project_index_jobs(owner TEXT,project TEXT,job TEXT,base_gen TEXT,target_gen TEXT,
                acl_epoch INTEGER,state TEXT,created TEXT,updated TEXT,reason TEXT,records INTEGER,passages INTEGER,PRIMARY KEY(owner,project));
                INSERT INTO project_index_jobs VALUES('alice','old','job','base','target',1,'completed','created','updated',NULL,3,4);""")
            ij.initialize(db);ij.initialize(db)
            self.assertEqual([x[1] for x in db.execute("PRAGMA table_info(project_index_jobs)")].count("source_changes"),1)
            self.assertEqual(db.execute("SELECT state,records,passages,source_changes FROM project_index_jobs").fetchone(),("completed",3,4,None))
