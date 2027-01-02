"""New end-to-end host capability: authorized real comparisons -> actual goals."""
from contextlib import closing
from datetime import datetime,timedelta,timezone
from pathlib import Path
import hashlib,json,sqlite3,os,unittest

from chat_capabilities import PendingDrafts,checked_proposal
from chat_numeric_compare import TOOL,prepare_chat_comparison,ChatComparisons
from goal_host import Denied
import goals_local,life,project_goal_binding
from project_files import Refused
from tests import test_grouped_ledger as grouped_fixture


class NumericEvidenceGoalTest(unittest.TestCase):
    def setUp(self):
        self.f=grouped_fixture.GroupedLedgerTest();self.f.setUp();self.addCleanup(self.f.doCleanups)
        self.store=self.f.p.store
        self.path=Path(self.f.tmp.name)/"goals.sqlite"
        self.live=True; self.epoch=1
        with closing(self.connect()) as db,db:
            db.execute("create table entries(id integer primary key,kind,content,done default 0,due)")
            db.execute("create table grant_state(owner primary key,epoch)")
            db.execute("insert into grant_state values('alice',1)")
            goals_local.initialize(db);life.initialize(db);project_goal_binding.initialize(db)
        self.goals=project_goal_binding.ProjectGoals(self.store,self.connect,self.access)
        self.addCleanup(self.goals.close)
        self.drafts=PendingDrafts()
        self.now=datetime.now(timezone.utc)

    def connect(self):return sqlite3.connect(self.path)
    def access(self,db,owner):
        row=db.execute("select epoch from grant_state where owner=?",(owner,)).fetchone()
        return row[0] if row else None
    def current(self,owner,epoch):
        return self.live and owner=="alice" and epoch==self.epoch

    def snapshot(self):
        with closing(self.connect()) as db:
            db.row_factory=sqlite3.Row
            return {t:[dict(r) for r in db.execute("select * from "+t)]
                    for t in ("goals","entries","goal_projects","goal_steps")}

    def payload(self,alignment="explicit_key_sum"):
        query="Check selected ledger rows"
        def sel(x):
            return dict(zip(("fileId","sha256","sheet","keyColumn","valueColumn","firstRow","lastRow"),x))
        payload=dict(draftToken=self.drafts.issue("alice",checked_proposal({"tool":TOOL,"query":query}),self.epoch),
                     query=query,left=sel(self.f.left),right=sel(self.f.right),metric="amount",unit="USD",alignment=alignment)
        return payload

    def prepare(self,alignment="explicit_key_sum"):
        o,v=prepare_chat_comparison(self.store,self.drafts,"alice",self.epoch,self.payload(alignment),current=self.current)
        self.addCleanup(o.cancel)
        return o,v

    def offer(self,alignment="explicit_key_sum"):
        o,v=self.prepare(alignment)
        result,stage=o.confirm("alice",v["requestId"],True,lambda r:r,goal_host=self.goals)
        self.assertEqual(result["writes"],0)
        self.assertEqual(self.snapshot(),{t:[] for t in self.snapshot()})
        self.assertIs(o.goal_stage,stage)
        return o,result,stage

    def spec(self,title="Review selected difference"):
        return dict(action="preview",title=title,start=(self.now+timedelta(days=4)).date().isoformat(),
                    clock="13:45",count=2,interval=3,steps=["Check source rows","Discuss adjustment"])

    def indices(self,r,*keys):
        return [next(i for i,item in enumerate(r["pairs"],1) if item.get("key")==k) for k in keys]

    def test_real_grouped_comparison_to_plan(self):
        o,r,stage=self.offer()
        selected=self.indices(r,"D","F")
        before=self.snapshot()
        self.assertEqual([p["key"] for p in stage.choices("alice") if p.get("key") in ("D","F")],["D","F"])
        # The visible response is mutable, but host holds a separate frozen result.
        r["pairs"][selected[0]-1]["delta"]="999999"
        view=stage.preview("alice",selected,self.spec(),self.now)
        self.assertEqual(self.snapshot(),before)
        a,b=view["comparison"]["pairs"]
        self.assertEqual((a["key"],a["left"],a["right"],a["delta"],a["leftRows"],a["rightRows"]),
                         ("D","5","12","7",[3,4],[2,3]))
        self.assertEqual(b["state"],"not_comparable");self.assertNotIn("delta",b)
        self.assertEqual(view["comparison"]["sources"][0]["sha256"],self.f.left[1])
        self.assertEqual(view["comparison"]["sources"][1]["sha256"],self.f.right[1])
        with self.assertRaises(Denied):stage.confirm("bob",view["nonce"],confirmed=True,now=self.now)
        with self.assertRaises(Denied):stage.confirm("alice","old-nonce",confirmed=True,now=self.now)
        result=stage.confirm("alice",view["nonce"],confirmed=True,now=self.now)
        actual=self.snapshot()
        status=self.goals.source_statuses("alice",stage.project.key)
        self.assertEqual([(s["kind"],s["state"]) for s in status["items"]],[("comparison","current")])
        self.assertEqual(result["comparison"],view["comparison"])
        self.assertEqual((result["writes"],result["tasksCreated"]),(1,2))
        self.assertEqual([len(actual[t]) for t in ("goals","entries","goal_projects","goal_steps")],[1,2,1,2])
        self.assertEqual(actual["goal_projects"][0]["project"],self.f.p.key)
        self.assertEqual({x["due"] for x in actual["entries"]},{x["due"] for x in view["items"]})
        self.assertEqual({x["entry_id"] for x in actual["goal_steps"]},{x["id"] for x in actual["entries"]})
        with self.assertRaises(Denied):stage.confirm("alice",view["nonce"],confirmed=True,now=self.now)
        self.assertEqual(self.snapshot(),actual)
        self.assertEqual({p:p.read_bytes() for p in self.f.original},self.f.original)
        self.assertTrue(o.project.closed)
        evidence=dict(before=before,preview=view,receipt=result,readback=actual,
                      source_sha256={p.name:hashlib.sha256(v).hexdigest() for p,v in self.f.original.items()})
        if os.getenv("EVA_NUMERIC_GOAL_EVIDENCE"):
            Path(os.environ["EVA_NUMERIC_GOAL_EVIDENCE"]).write_text(json.dumps(evidence,indent=2,ensure_ascii=False),encoding="utf8")

    def test_cancel_and_replay(self):
        o,r,s=self.offer()
        before=self.snapshot()
        with self.assertRaises(Denied):s.preview("alice",self.indices(r,"A"),self.spec(),self.now)
        v=s.preview("alice",self.indices(r,"D"),self.spec(),self.now)
        self.assertEqual(s.confirm("alice",v["nonce"],confirmed=False,now=self.now)["writes"],0)
        with self.assertRaises(Denied):s.confirm("alice",v["nonce"],confirmed=True,now=self.now)
        self.assertEqual(self.snapshot(),before);self.assertTrue(o.project.closed)

    def test_revoked_and_host_epoch_changed(self):
        o,r,s=self.offer()
        v=s.preview("alice",self.indices(r,"D"),self.spec(),self.now)
        before=self.snapshot()
        self.live=False
        with self.assertRaises(Denied):s.confirm("alice",v["nonce"],confirmed=True,now=self.now)
        self.assertEqual(self.snapshot(),before);self.assertTrue(o.project.closed)

    def test_original_sqlite_acl_revoked(self):
        o,r,s=self.offer()
        v=s.preview("alice",self.indices(r,"D"),self.spec(),self.now)
        before=self.snapshot()
        with closing(self.connect()) as db,db:db.execute("delete from grant_state")
        with self.assertRaises(PermissionError):s.confirm("alice",v["nonce"],confirmed=True,now=self.now)
        self.assertEqual(self.snapshot(),before)

    def test_late_scope_rolls_back_both(self):
        o,r,s=self.offer()
        v=s.preview("alice",self.indices(r,"D"),self.spec(),self.now)
        before=self.snapshot()
        calls=iter((True,True,False))
        o.current=lambda *_:next(calls)
        with self.assertRaises(Denied):s.confirm("alice",v["nonce"],confirmed=True,now=self.now)
        self.assertEqual(self.snapshot(),before);self.assertTrue(o.project.closed)

    def test_keyed_mode_selection_and_independent_confirmation(self):
        o,r,s=self.offer("explicit_text_key")
        v=s.preview("alice",self.indices(r,"D"),self.spec(),self.now)
        self.assertEqual(v["comparison"]["pairs"][0]["state"],"ambiguous_key")
        self.assertNotIn("delta",v["comparison"]["pairs"][0])
        result=s.confirm("alice",v["nonce"],confirmed=True,now=self.now)
        self.assertEqual(result["comparison"],v["comparison"])
        self.assertEqual(len(self.snapshot()["entries"]),2)

    def test_register_version_changes_and_stale_source(self):
        o,r,s=self.offer()
        v=s.preview("alice",self.indices(r,"D"),self.spec(),self.now)
        before=self.snapshot()
        # Registration observer detects even a later select-away/back transaction.
        with closing(self.store.connect()) as db,db:
            db.execute("update projects set name=name||' revised' where id=?",(self.f.p.key,))
        with self.assertRaises((Denied,PermissionError,Refused)):s.confirm("alice",v["nonce"],confirmed=True,now=self.now)
        self.assertEqual(self.snapshot(),before);self.assertTrue(o.project.closed)

    def test_comparison_failed_delivery_and_exclusive_report(self):
        o,v=self.prepare()
        with self.assertRaises(PermissionError):
            o.confirm("alice",v["requestId"],True,lambda r:r,goal_host=self.goals,report_output=self.f.output)
        with self.assertRaises(RuntimeError):
            o.confirm("alice",v["requestId"],True,lambda r:(_ for _ in ()).throw(RuntimeError("delivery failed")),goal_host=self.goals)
        self.assertTrue(o.project.closed);self.assertIsNone(o.goal_stage)


    def test_registry_goal_offer_and_one_shot_host_decision(self):
        registry=ChatComparisons()
        def delivered():
            v=registry.prepare(self.store,self.drafts,"alice",self.epoch,self.payload(),self.current)
            r=registry.decide("alice",v["requestId"],True,lambda x:x,goal_host=self.goals)
            self.addCleanup(lambda: [registry._drop_report("alice",s) for s in list(registry.reports.values())])
            return r,r["goalOffer"]["id"]
        r,offer=delivered()
        before=self.snapshot()
        sel=self.indices(r,"D")
        with self.assertRaises(PermissionError):registry.goal_preview("bob",offer,sel,self.spec(),self.now)
        v=registry.goal_preview("alice",offer,sel,self.spec(),self.now)
        self.assertEqual(self.snapshot(),before)
        with self.assertRaises(PermissionError):registry.report_decision("alice",v["nonce"],True)
        self.assertEqual(registry.goal_cancel("alice",offer)["writes"],0)
        with self.assertRaises(PermissionError):registry.goal_decision("alice",offer,v["nonce"],True,self.now)
        r,older=delivered()
        r,offer=delivered()
        with self.assertRaises(PermissionError):registry.goal_preview("alice",older,sel,self.spec(),self.now)
        v=registry.goal_preview("alice",offer,sel,self.spec(),self.now)
        result=registry.goal_decision("alice",offer,v["nonce"],True,self.now)
        self.assertEqual(result["comparison"]["pairs"][0]["delta"],"7")
        self.assertEqual(len(self.snapshot()["entries"]),2)
        self.assertFalse(registry.reports)

    def test_pinned_source_cannot_be_overwritten(self):
        o,r,s=self.offer()
        v=s.preview("alice",self.indices(r,"D"),self.spec(),self.now)
        p=next(x for x in self.f.original if x.suffix==".csv")
        with self.assertRaises(PermissionError):
            p.write_bytes(self.f.original[p])
        self.assertEqual(p.read_bytes(),self.f.original[p])
        s.confirm("alice",v["nonce"],confirmed=False,now=self.now)
        self.assertTrue(o.project.closed)
    def test_shared_registry_report_is_not_a_goal_offer(self):
        registry=ChatComparisons()
        v=registry.prepare(self.store,self.drafts,"alice",self.epoch,self.payload(),self.current)
        r=registry.decide("alice",v["requestId"],True,lambda row:row,output=self.f.output,fmt="xlsx")
        self.assertIn("report",r)
        with self.assertRaises(PermissionError):
            registry.goal_preview("alice",r["report"]["nonce"],[2],self.spec(),self.now)
        self.assertEqual(registry.report_decision("alice",r["report"]["nonce"],False)["writes"],0)
        self.assertFalse(list(Path(self.f.out.name).iterdir()))
        self.assertFalse(registry.reports)
