"""Explicit keyword grammar and real consent-bound KB sources, no model."""
import hashlib,json,sqlite3,tempfile,unittest
from contextlib import closing
from pathlib import Path
from unittest.mock import patch
import project_documents as docs
import project_port as pp
from project_files import PinnedFiles
from local_projects import LocalProjects
from agent_loop import AgentLoop
from goal_host import GoalHost,Denied
from tests.test_project_kb_cross_doc import docx,digest

class KeywordGrammar(unittest.TestCase):
    def test_delimiters_and_old_whitespace(self):
        for q in ("预算 合同","预算，合同","预算、合同","预算; 合同","预算；合同","预算 , 合同"):
            with self.subTest(q=q):self.assertEqual(docs.terms(q),["预算","合同"])
        self.assertEqual(docs.terms("budget, contract;review"),["budget","contract","review"])
        self.assertEqual(docs.terms("  ＢＵＤＧＥＴ budget  "),["budget"])
        self.assertEqual(docs.terms("预算合同如何审批"),["预算合同如何审批"])
        self.assertEqual(docs.terms("x/y 5.2 v-1"),["x/y","5.2","v-1"])
    def test_quotes_literal_terms(self):
        for q in ('"风险 清单" 验收','“风险 清单”、验收',"'风险 清单';验收","‘风险 清单’，验收","＂风险 清单＂ 验收"):
            with self.subTest(q=q):self.assertEqual(docs.terms(q),["风险 清单","验收"])
        self.assertEqual(docs.terms('"预算，合同"'),["预算,合同"])
        self.assertEqual(docs.terms('"risk register";contract'),["risk register","contract"])
        self.assertEqual(docs.terms('"alpha  beta"'),["alpha  beta"])
        self.assertEqual(docs.terms("don't O’Connor"),["don't","o’connor"])
        self.assertEqual(docs.terms('"don\'t panic"'),["don't panic"])
    def test_malformed_syntax_refused(self):
        bad=[',预算','预算，','预算,,合同','预算、 、合同','；','""','“ ”','"预算','预算"合同"','“预算"','预算”','"预算"合同','"foo“bar"','‘未闭合']
        for q in bad:
            with self.subTest(q=q):self.assertRaises(docs.ParseRefused,docs.terms,q)
    def test_bounds_unchanged(self):
        self.assertEqual(len(docs.terms('a,b,c,d,e,f')),6)
        self.assertEqual(docs.terms('a,a,a,a,a,a,a'),['a']) # same unique-term contract
        self.assertEqual(docs.terms('x'*40),['x'*40])
        self.assertEqual(docs.terms('"'+('x'*19)+' '+('y'*20)+'"'),['x'*19+' '+'y'*20])
        for q in ('a,b,c,d,e,f,g','x'*41,'x '*41,'budget\ncontract','a\tb'):
            with self.subTest(q=q):self.assertRaises(docs.ParseRefused,docs.terms,q)
    def test_explicit_ocr_phrase_uses_original_line(self):
        row=dict(file="ocr.png",ref="x",number=1,start=1,quote="风险 清单",ocr={"search_text":"风险清单"})
        self.assertEqual(docs.search([row],'风险清单')["items"],[row]) # legacy OCR compact
        self.assertEqual(docs.search([row],'"风险 清单"')["items"],[row])
        self.assertEqual(docs.search([row],'"风 险"')["items"],[])
    def test_conflict_phrase_not_created_between_fields(self):
        def source(value):
            return dict(kind="决策",date="2026-12-26",topic="包装纸张",value=value,source=dict(ref=value,file=value+".txt",file_id="id",line=1,content_sha256="a"*64,quote="2026-12-26|决策|包装纸张|"+value))
        rows=[source("哑光纸"),source("亮面纸")]
        self.assertEqual(len(docs.registered_conflicts(rows,"包装纸张 哑光纸")[0]),1)
        self.assertEqual(docs.registered_conflicts(rows,'"包装纸张 哑光纸"')[0],[])

class ActualKeywordKB(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory(prefix="kb-query-terms-",dir=Path(__file__).resolve().parents[1]);self.addCleanup(self.temp.cleanup)
        self.root=Path(self.temp.name)/"synthetic";self.root.mkdir()
        self.main=Path(self.temp.name)/"main.sqlite";self.reg=Path(self.temp.name)/"project.sqlite"
        self.a=self.root/"budget.txt";self.a.write_text("预算审批 budget approval\n风险 清单 初稿 risk register\n",encoding="utf-8")
        self.b=self.root/"contract.docx";docx(self.b,"合同待签 contract draft alpha beta")
        self.c=self.root/"acceptance.md";self.c.write_text("验收已完成\n风险修改记录与清单\n红色，蓝色\n",encoding="utf-8")
        self.store=LocalProjects(self.reg);self.key=self.store.register("alice","synthetic-only",str(self.root));self.store.select("alice",self.key)
        with closing(self.connect()) as db,db:
            db.execute("CREATE TABLE memory_access(session TEXT PRIMARY KEY)")
            db.executemany("INSERT INTO memory_access VALUES(?)",[("alice",),("bob",)])
        self.host=GoalHost(self.connect);self.frames=[]
        def plan(frame,stop):
            self.frames.append(frame)
            return json.dumps(dict(tool=pp.KB_SEARCH,args={}))
        self.loop=AgentLoop(self.connect,plan,goal_grant=self.host.grant)
    def tearDown(self):self.host.bind_project("alice",None)
    def connect(self):
        db=sqlite3.connect(self.main);db.row_factory=sqlite3.Row;return db
    def prepare(self,query):
        self.host.bind_project("alice",self.store.open_selected("alice"))
        return self.host.prepare("alice",goal=pp.KB_GOAL,question=query,scope=pp.SCOPE)["requestId"]
    def confirm(self,rid,owner="alice"):
        def emit(raw,code,commit):
            if commit:commit(lambda:1);raw=json.loads(raw)
            return raw,code
        return self.host.confirm(self.loop,owner,rid,20,emit)
    def query(self,query):
        body,code=self.confirm(self.prepare(query))
        self.assertEqual(code,200,body)
        self.assertEqual(body["state"],"read_only");self.assertEqual(body["writes"],0)
        return body["observations"][0]["data"]
    def check_sources(self,result):
        self.assertEqual(result["method"],"lexical_cross_document_evidence")
        by={r["ref"]:r for r in result["items"]}
        for item in result["coverage"]["termEvidence"]:
            self.assertTrue(item["refs"])
            for ref in item["refs"]:
                r=by[ref];self.assertIn(item["term"],docs.key(r["quote"]))
                self.assertEqual(r["content_sha256"],digest(self.root/r["file"]))
                self.assertEqual(r["number"],2 if r["file"]=="budget.txt" and "风险" in r["quote"] else 1)
                self.assertEqual(r["end"]-r["start"]+1,len(r["quote"]))
        self.assertNotIn(str(self.root),json.dumps(result,ensure_ascii=False))
        return set(by)

    def test_punctuation_matches_same_sources_as_legacy_space(self):
        original=self.query("预算 合同");refs=self.check_sources(original)
        for q in ("预算，合同","预算、合同","预算;合同","预算； 合同","budget,contract"):
            with self.subTest(q=q):
                result=self.query(q);self.assertEqual(self.check_sources(result),refs)
                self.assertEqual({x["file"] for x in result["items"]},{self.a.name,self.b.name})
        self.assertNotIn("budget approval",json.dumps(self.frames,ensure_ascii=False))
    def test_phrase_real_exact_and_cross_document(self):
        single=self.query('“风险 清单”')
        self.assertEqual(single["method"],"lexical_and")
        self.assertEqual([p["file"] for p in single["items"]],[self.a.name])
        self.assertIn("风险 清单",single["items"][0]["quote"])
        for q in ('"风险 清单" 验收','“风险 清单”、验收',"'风险 清单';验收"):
            result=self.query(q);self.check_sources(result)
            self.assertEqual({x["file"] for x in result["items"]},{self.a.name,self.c.name})
            self.assertEqual([x["term"] for x in result["coverage"]["termEvidence"]],["风险 清单","验收"])
        result=self.query('"risk register",contract')
        self.check_sources(result);self.assertEqual({x["file"] for x in result["items"]},{self.a.name,self.b.name})
    def test_quoted_punctuation_and_noncontiguous_phrase(self):
        result=self.query('"红色，蓝色"')
        self.assertEqual([x["file"] for x in result["items"]],[self.c.name])
        self.assertEqual(self.query('"风险清单"')["items"],[]) # no fabricated Chinese segmentation
        proposal=self.query('"预算 合同"')
        self.assertEqual(proposal["items"],[]) # phrase not assembled across docs
    def test_malformed_rejected_before_file_read(self):
        self.host.bind_project("alice",self.store.open_selected("alice"))
        with patch.object(PinnedFiles,"__init__",side_effect=AssertionError("must not read")):
            for q in ('预算，','"风险 清单','预算,,合同'):
                with self.subTest(q=q):
                    self.assertRaises(Denied,self.host.prepare,"alice",goal=pp.KB_GOAL,question=q,scope=pp.SCOPE)
        self.assertEqual(self.frames,[])
    def test_input_change_revokes_old_ticket_and_bound_query(self):
        old=self.prepare("预算，合同")
        self.assertTrue(self.host.revoke("alice",old)) # same action as input-change UI
        current=self.prepare('“风险 清单”、验收')
        with self.assertRaises(Denied):self.confirm(old)
        with self.assertRaises(Denied):self.confirm(current,"bob")
        body,code=self.confirm(current);self.assertEqual(code,200)
        self.assertEqual([x["term"] for x in body["observations"][0]["data"]["coverage"]["termEvidence"]],["风险 清单","验收"])
        with self.assertRaises(Denied):self.confirm(current)
    def test_reindex_invalidates_previous_ticket_and_version(self):
        before=self.query("预算，合同");old={p["file"]:p for p in before["items"]}
        rid=self.prepare("预算、合同")
        self.a.write_text("预算改版 budget approval\n风险 清单 初稿 risk register\n",encoding="utf-8")
        self.store.refresh("alice",self.key)
        with self.assertRaises(Denied):self.confirm(rid)
        fresh=self.query("预算、合同");by={p["file"]:p for p in fresh["items"]}
        self.assertNotEqual(by[self.a.name]["ref"],old[self.a.name]["ref"])
        self.assertNotEqual(by[self.a.name]["content_sha256"],old[self.a.name]["content_sha256"])
        self.assertNotEqual(by[self.b.name]["ref"],old[self.b.name]["ref"])
        self.assertEqual(by[self.b.name]["content_sha256"],old[self.b.name]["content_sha256"])
