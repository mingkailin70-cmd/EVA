from contextlib import closing
from datetime import datetime, timedelta, timezone
import hashlib
import unittest
import goals_local, life
import project_goal_binding as binding
from goal_host import Denied
from tests.test_project_report_stage import ReportStageTest

class EvidenceGoal(unittest.TestCase):
    def setUp(self):
        self.f=f=ReportStageTest();f.setUp();self.addCleanup(f.doCleanups)
        with closing(f.host.connect()) as db,db:
            db.execute("CREATE TABLE entries(id INTEGER PRIMARY KEY,kind,content,done DEFAULT 0,due)")
            goals_local.initialize(db);life.initialize(db);binding.initialize(db)
        self.goals=binding.ProjectGoals(f.store,f.host.connect,self.access)
        self.addCleanup(self.goals.close)
        self.now=datetime.now(timezone.utc)
    def access(self,db,owner):
        row=db.execute("SELECT rev FROM memory_acl_epoch WHERE session=? AND EXISTS(SELECT 1 FROM memory_access WHERE session=?)",(owner,owner)).fetchone()
        return row[0] if row else None
    def count(self):
        with closing(self.f.host.connect()) as db:
            return tuple(db.execute("SELECT count(*) FROM "+t).fetchone()[0] for t in ("goals","entries","goal_projects"))
    def preview(self,title="Verify ALPHA"):
        from project_evidence_goal import EvidenceGoalStage
        offer,refs=self.f.candidate()
        spec=dict(action="preview",title=title,start=(self.now+timedelta(days=2)).date().isoformat(),clock="14:00",count=1,interval=1,steps=["Check source"])
        stage=EvidenceGoalStage(offer,self.goals,"alice",refs,lambda:self.f.live)
        self.addCleanup(stage.cancel)
        view=stage.preview(spec,self.now)
        return stage,view
    def test_host_preview_cancel_then_confirm_once(self):
        registry=self.f.registry
        for confirm in (False,True):
            offer,refs=self.f.candidate()
            base=dict(session="alice",offer=offer.offer_id)
            spec=dict(action="preview",title="Review evidence",
                      start=(self.now+timedelta(days=3)).date().isoformat(),
                      clock="10:30",count=2,interval=2,steps=["Read","Compare"])
            def call(body):
                return registry.goal_request("alice",body,self.goals,self.now)
            preview=call(dict(base,action="evidence_plan",refs=refs,spec=spec))
            self.assertEqual(self.count(),(0,0,0))
            self.assertEqual(len(preview["sources"]),len(refs))
            decision=dict(base,action="evidence_decide",nonce=preview["nonce"],confirmed=confirm)
            with self.assertRaises(Denied):
                call(dict(decision,session="bob"))
            result=call(decision)
            self.assertEqual(self.count(),(1,2,1) if confirm else (0,0,0))
            if confirm:self.assertEqual(result["tasksCreated"],2)
            with self.assertRaises(Denied):call(decision)

    def test_real_evidence_then_explicit_write_and_revoke(self):
        stage,view=self.preview()
        self.assertEqual(self.count(),(0,0,0))
        self.assertEqual(view["writes"],0)
        self.assertEqual(len(view["sources"]),2)
        self.assertEqual({x["sha256"] for x in view["sources"]},{hashlib.sha256((self.f.src/name).read_bytes()).hexdigest() for name in ("a.txt","b.txt")})
        with self.assertRaises(PermissionError):self.goals.decide("alice",view["nonce"],confirm=True,now=self.now)
        result=stage.confirm("alice",view["nonce"],confirmed=True,now=self.now)
        self.assertEqual(self.count(),(1,1,1))
        self.assertEqual(result["writes"],1)
        self.assertEqual(self.goals.linked("alice",view["project"]),[result["id"]])
        with closing(self.f.host.connect()) as db:
            row=db.execute("SELECT content,due FROM entries").fetchone()
            self.assertIn("Check source",row[0])
            self.assertEqual(row[1],view["items"][0]["due"])
        with self.assertRaises((PermissionError,Denied)):stage.confirm("alice",view["nonce"],confirmed=True,now=self.now)
        stage,view=self.preview("Second ALPHA")
        with closing(self.f.host.connect()) as db,db:
            db.execute("DELETE FROM memory_access WHERE session='alice'")
        with self.assertRaises((PermissionError,Denied)):stage.confirm("alice",view["nonce"],confirmed=True,now=self.now)
        self.assertEqual(self.count(),(1,1,1))
    def test_changed_user_intent_cancelled(self):
        stage,view=self.preview()
        self.f.live=False
        with self.assertRaises((PermissionError,Denied)):stage.confirm("alice",view["nonce"],confirmed=True,now=self.now)
        self.assertEqual(self.count(),(0,0,0))
    def test_late_scope_failure_rolls_back_real_transaction(self):
        stage,view=self.preview()
        calls=iter((True,True,False))
        stage.current=lambda:next(calls)
        with self.assertRaises((PermissionError,Denied)):
            stage.confirm("alice",view["nonce"],confirmed=True,now=self.now)
        self.assertEqual(self.count(),(0,0,0))
    def test_cancel_and_other_owner(self):
        stage,view=self.preview()
        with self.assertRaises((PermissionError,Denied)):
            stage.confirm("bob",view["nonce"],confirmed=True,now=self.now)
        self.assertEqual(stage.confirm("alice",view["nonce"],confirmed=False,now=self.now)["state"],"cancelled")
        self.assertEqual(self.count(),(0,0,0))
        with self.assertRaises((PermissionError,Denied)):
            stage.confirm("alice",view["nonce"],confirmed=True,now=self.now)