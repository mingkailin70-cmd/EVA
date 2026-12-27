import hashlib
import json
import sqlite3
import tempfile
import unittest
import zipfile
from pathlib import Path
from contextlib import closing

from agent_loop import AgentLoop
from goal_host import GoalHost, Denied
from local_projects import LocalProjects
import project_documents as docs
import project_port as pp


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def docx(path,text):
    types='<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types"><Override PartName="/word/document.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"/></Types>'
    body='<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"><w:body><w:p><w:r><w:t>'+text+'</w:t></w:r></w:p></w:body></w:document>'
    with zipfile.ZipFile(path,"w",compression=zipfile.ZIP_STORED) as z:
        z.writestr("[Content_Types].xml",types)
        z.writestr("word/document.xml",body)


class CrossDocumentKB(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory(prefix="kb-test-",dir=Path(__file__).resolve().parents[1])
        self.addCleanup(self.tmp.cleanup)
        self.root=Path(self.tmp.name)/"project";self.root.mkdir()
        self.dbpath=Path(self.tmp.name)/"main.sqlite"
        self.regpath=Path(self.tmp.name)/"projects.sqlite"
        self.a=self.root/"design.txt"
        self.a.write_text("技术原型源文件：合成样例甲\n2026-12-26|决策|包装纸张|哑光纸\n",encoding="utf-8")
        self.b=self.root/"review.docx"
        docx(self.b,"验收清单来源：合成样例乙")
        self.c=self.root/"review.md"
        self.c.write_text("2026-12-26|决策|包装纸张|亮面纸\n2026-12-27|决策|包装纸张|再生纸\n",encoding="utf-8")
        self.store=LocalProjects(self.regpath)
        self.project=self.store.register("alice","Synthetic-only",str(self.root))
        self.store.select("alice",self.project)
        with closing(self.connect()) as db,db:
            db.execute("CREATE TABLE memory_access(session TEXT PRIMARY KEY)")
            db.execute("INSERT INTO memory_access VALUES('alice')")
            db.execute("INSERT INTO memory_access VALUES('bob')")
        self.host=GoalHost(self.connect)
        self.frames=[]
        def planner(frame,stop):
            self.frames.append(frame)
            return json.dumps({"tool":pp.KB_SEARCH,"args":{}})
        self.loop=AgentLoop(self.connect,planner,goal_grant=self.host.grant)

    def tearDown(self):
        self.host.bind_project("alice",None)

    def connect(self):
        db=sqlite3.connect(self.dbpath)
        db.row_factory=sqlite3.Row
        return db

    def prepare(self,query):
        self.host.bind_project("alice",self.store.open_selected("alice"))
        out=self.host.prepare("alice",goal=pp.KB_GOAL,question=query,scope=pp.SCOPE)
        self.assertEqual(out["state"],"await_consent")
        self.assertNotIn("合成样例",str(out))
        return out["requestId"]

    def confirm(self,rid,owner="alice",before=None):
        def emit(raw,code,send):
            if before:before()
            if send:
                self.assertEqual(type(raw),bytes)
                send(lambda:1)
                raw=json.loads(raw)
            return raw,code
        return self.host.confirm(self.loop,owner,rid,20,emit)

    def search(self,query):
        body,code=self.confirm(self.prepare(query))
        self.assertEqual(code,200)
        self.assertEqual(body["state"],"read_only")
        self.assertEqual(body["completion"],"registered_project_kb_search")
        self.assertEqual(body["writes"],0)
        self.assertEqual([o["tool"] for o in body["observations"]],[pp.KB_SEARCH])
        return body["observations"][0]["data"]

    def test_cross_document_exact_sources(self):
        result=self.search("技术原型 验收清单")
        self.assertEqual(result["method"],"lexical_cross_document_evidence")
        self.assertEqual(result["coverage"]["state"],"terms_only_not_joined")
        by={p["ref"]:p for p in result["items"]}
        self.assertEqual(set(p["file"] for p in by.values()),{self.a.name,self.b.name})
        self.assertEqual({x["term"] for x in result["coverage"]["termEvidence"]},{"技术原型","验收清单"})
        for t in result["coverage"]["termEvidence"]:
            self.assertTrue(t["refs"])
            for ref in t["refs"]:
                p=by[ref]
                self.assertIn(t["term"],docs.key(p["quote"]))
                self.assertEqual(p["content_sha256"],digest(self.root/p["file"]))
                self.assertEqual(p["start"],1)
                self.assertEqual(p["number"],1)
                self.assertEqual(p["end"],len(p["quote"]))
                self.assertEqual(p["locator"],"paragraph" if p["file"].endswith(".docx") else "line")
        self.assertNotIn(str(self.root),json.dumps(result,ensure_ascii=False))
        self.assertNotIn("合成样例甲",json.dumps(self.frames,ensure_ascii=False))
        self.assertNotIn("合成样例乙",json.dumps(self.frames,ensure_ascii=False))
        self.assertEqual(result["conflicts"],[])

    def test_lower_rank_cross_file_still_covers_terms(self):
        # Both high-scoring lines are in one TXT; a weaker DOCX still has literal evidence.
        self.a.write_text("alpha alpha alpha\nbeta beta beta\n",encoding="utf8")
        docx(self.b,"alpha source")
        self.store.refresh("alice",self.project)
        result=self.search("alpha beta")
        self.assertEqual(result["method"],"lexical_cross_document_evidence")
        self.assertEqual(result["coverage"]["state"],"terms_only_not_joined")
        self.assertEqual(result["matchedFiles"],2)
        by={p["ref"]:p for p in result["items"]}
        self.assertEqual({p["file"] for p in by.values()},{self.a.name,self.b.name})
        for t in result["coverage"]["termEvidence"]:
            self.assertTrue(t["refs"])
            for ref in t["refs"]:
                row=by[ref]
                self.assertIn(t["term"],docs.key(row["quote"]))
                self.assertEqual(row["content_sha256"],digest(self.root/row["file"]))
        self.assertFalse(result["conflicts"])
        self.assertEqual({x["term"] for x in result["coverage"]["termEvidence"]},{"alpha","beta"})

    def test_cross_file_reselection_keeps_all_three_terms(self):
        self.a.write_text("alpha alpha alpha alpha\nbeta beta beta beta\ngamma gamma gamma gamma\n",encoding="utf8")
        docx(self.b,"alpha gamma source")
        self.store.refresh("alice",self.project)
        result=self.search("alpha beta gamma")
        self.assertEqual(result["coverage"]["state"],"terms_only_not_joined")
        self.assertEqual(len(result["items"]),2)
        by={p["ref"]:p for p in result["items"]}
        self.assertEqual({p["file"] for p in by.values()},{self.a.name,self.b.name})
        for t in result["coverage"]["termEvidence"]:
            self.assertTrue(t["refs"])
            for ref in t["refs"]:
                self.assertIn(t["term"],docs.key(by[ref]["quote"]))
        self.assertEqual({x["term"] for x in result["coverage"]["termEvidence"]},{"alpha","beta","gamma"})

    def test_exact_duplicate_file_not_used_as_extra_source(self):
        self.a.write_text("alpha alpha alpha\nbeta beta beta\n",encoding="utf8")
        duplicate=self.root/"duplicate.txt"
        duplicate.write_bytes(self.a.read_bytes())
        self.store.refresh("alice",self.project)
        result=self.search("alpha beta")
        self.assertEqual(result["coverage"]["state"],"no_cross_file_evidence")
        self.assertFalse(result["items"])
        self.assertEqual(digest(self.a),digest(duplicate))
        full=self.search("alpha")
        self.assertEqual(full["matchedFiles"],2)
        self.assertNotIn("comparison",full)

    def test_full_match_comparison_keeps_low_rank_file_and_exact_sources(self):
        # Three high frequency files exhaust the old eight-passage quota.
        for i in range(3):
            path=self.root/f"high{i}.txt"
            path.write_text("\n".join(f"budget budget budget amount {n}" for n in range(3)),encoding="utf8")
        low=self.root/"low.txt"
        low.write_text("budget amount 900",encoding="utf8")
        self.store.refresh("alice",self.project)
        result=self.search("budget")
        self.assertEqual(result["method"],"lexical_and")
        self.assertEqual(result["matchedFiles"],4)
        self.assertTrue(result["truncated"])
        self.assertEqual(len(result["items"]),8)
        by={p["ref"]:p for p in result["items"]}
        self.assertEqual({r["file"] for r in by.values()},{"high0.txt","high1.txt","high2.txt","low.txt"})
        self.assertEqual(result["comparison"]["state"],"parallel_evidence_only")
        self.assertEqual(result["comparison"]["shownFiles"],4)
        groups=result["comparison"]["files"]
        self.assertEqual(sum(g["matchedPassages"] for g in groups),10)
        self.assertEqual({ref for g in groups for ref in g["refs"]},set(by))
        for item in by.values():
            self.assertEqual(item["content_sha256"],digest(self.root/item["file"]))
            self.assertEqual(item["quote"],(self.root/item["file"]).read_text("utf8").splitlines()[item["number"]-1])
        self.assertEqual(result["conflicts"],[])
        self.assertNotIn("900",json.dumps(self.frames,ensure_ascii=False))
        self.assertNotIn("low.txt",json.dumps(self.frames,ensure_ascii=False))

    def test_hidden_docx_not_indexed(self):
        from project_files import Refused
        w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"
        rootrel="http://schemas.openxmlformats.org/package/2006/relationships"
        relbase="http://schemas.openxmlformats.org/officeDocument/2006/relationships/"
        types='<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types"><Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/><Default Extension="xml" ContentType="application/xml"/><Override PartName="/word/document.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"/><Override PartName="/word/styles.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.styles+xml"/></Types>'
        rootrels=f'<Relationships xmlns="{rootrel}"><Relationship Id="rId1" Type="{relbase}officeDocument" Target="word/document.xml"/></Relationships>'
        stylerels=f'<Relationships xmlns="{rootrel}"><Relationship Id="rId1" Type="{relbase}styles" Target="styles.xml"/></Relationships>'
        def write_doc(runprops,styles="",relationship=stylerels):
            body=f'<w:document xmlns:w="{w}"><w:body><w:p><w:r><w:t>visible memo</w:t></w:r><w:r><w:rPr>{runprops}</w:rPr><w:t>hiddensecret123</w:t></w:r></w:p></w:body></w:document>'
            with zipfile.ZipFile(self.b,"w",compression=zipfile.ZIP_STORED) as z:
                z.writestr("[Content_Types].xml",types)
                z.writestr("_rels/.rels",rootrels)
                z.writestr("word/document.xml",body)
                z.writestr("word/_rels/document.xml.rels",relationship)
                z.writestr("word/styles.xml",f'<w:styles xmlns:w="{w}">{styles}</w:styles>')
        for props,styles in (('<w:vanish/>',''),('<w:webHidden w:val="true"/>',''),
          ('<w:rStyle w:val="Hidden"/>','<w:style w:type="character" w:styleId="Hidden"><w:rPr><w:vanish/></w:rPr></w:style>'),
          ('<w:rStyle w:val="Child"/>','<w:style w:type="character" w:styleId="Parent"><w:rPr><w:vanish/></w:rPr></w:style><w:style w:type="character" w:styleId="Child"><w:basedOn w:val="Parent"/></w:style>'),
          ('','<w:docDefaults><w:rPrDefault><w:rPr><w:vanish/></w:rPr></w:rPrDefault></w:docDefaults>')):
            with self.subTest(props=props):
                write_doc(props,styles)
                # Real registration refresh must fail closed before hidden content can be indexed.
                try:self.store.refresh("alice",self.project)
                except Refused as exc:self.assertIn("hidden_docx",str(exc))
                else:
                    observed=self.search("hiddensecret123")
                    self.fail("hidden DOCX indexed: "+str([x["quote"] for x in observed["items"]]))
        for target in ("other.xml","https://example.invalid/style.xml"):
            with self.subTest(target=target):
                write_doc("",relationship=stylerels.replace('Target="styles.xml"',f'Target="{target}"'))
                with self.assertRaisesRegex(Refused,"hidden_docx_style_scope"):
                    self.store.refresh("alice",self.project)
        # Simulate a legacy registration made before the guard, then use real new read path.
        from unittest.mock import patch
        write_doc('<w:vanish/>')
        with patch.object(docs,"refuse_hidden_docx",lambda *_:None):
            self.store.refresh("alice",self.project)
        try:
            result,code=self.confirm(self.prepare("hiddensecret123"))
        except (Denied,Refused):pass
        else:
            self.assertNotEqual(code,200)
            self.assertNotIn("hiddensecret123",str(result))
        write_doc('<w:vanish w:val="0"/>')
        self.store.refresh("alice",self.project)
        self.assertEqual(self.search("hiddensecret123")["items"][0]["quote"],"visible memohiddensecret123")

    def test_exact_and_precedes_cross_file(self):
        result=self.search("包装纸张 哑光纸")
        self.assertEqual(result["method"],"lexical_and")
        self.assertEqual(result["matchedPassages"],1)
        self.assertEqual(len(result["items"]),1)
        self.assertIn("哑光纸",result["items"][0]["quote"])
        self.assertEqual(len(result["conflicts"]),1)
        c=result["conflicts"][0]
        self.assertEqual((c["date"],c["topic"],c["status"]),("2026-12-26","包装纸张","unresolved"))
        self.assertEqual({s["file"] for s in c["statements"]},{self.a.name,self.c.name})
        self.assertEqual(len(c["statements"]),2)
        for s in c["statements"]:
            self.assertEqual(s["content_sha256"],digest(self.root/s["file"]))
            self.assertEqual(s["quote"],(self.root/s["file"]).read_text(encoding="utf-8").splitlines()[s["line"]-1])
        self.assertNotIn("再生纸",str(c))
        self.assertFalse(result["conflictsTruncated"])

    def test_conflict_does_not_cross_date(self):
        self.assertEqual(self.search("包装纸张 再生纸")["conflicts"],[])

    def test_incomplete_terms_never_claim_coverage(self):
        result=self.search("技术原型 不存在项目内容")
        self.assertEqual(result["method"],"lexical_and")
        self.assertEqual(result["items"],[])
        self.assertEqual(result["coverage"]["missingTerms"],["不存在项目内容"])

    def test_same_file_separate_lines_not_cross_file(self):
        # These terms coexist only in the same file, in different lines.
        result=self.search("亮面纸 再生纸")
        self.assertEqual(result["method"],"lexical_and")
        self.assertEqual(result["items"],[])
        self.assertEqual(result["coverage"]["state"],"no_cross_file_evidence")

    def test_cross_file_ocr_compact_only_not_literal_evidence(self):
        rows=[
          dict(file="image.png",ref="a",number=1,start=1,quote="ab cd",ocr={"search_text":"abcd"}),
          dict(file="doc.txt",ref="b",number=1,start=1,quote="efgh")]
        self.assertEqual(docs.search(rows,"abcd")["items"],[rows[0]])  # unchanged exact OCR
        result=docs.search(rows,"abcd efgh")
        self.assertEqual(result["items"],[])
        self.assertEqual(result["coverage"]["missingTerms"],["abcd"])

    def test_version_update_sha_and_conflict_resolution(self):
        first=self.search("技术原型 验收清单")
        old={x["file"]:x for x in first["items"]}
        oldgen=self.store.open_selected("alice")
        generation=oldgen.generation;oldgen.close()
        stale=self.prepare("技术原型 验收清单")
        self.a.write_text("技术原型源文件：新合成样例甲\n2026-12-26|决策|包装纸张|亮面纸\n",encoding="utf-8")
        self.store.refresh("alice",self.project)
        with self.assertRaises(Denied):self.confirm(stale)
        new=self.search("技术原型 验收清单")
        by={x["file"]:x for x in new["items"]}
        self.assertEqual(by[self.a.name]["content_sha256"],digest(self.a))
        self.assertNotEqual(by[self.a.name]["content_sha256"],old[self.a.name]["content_sha256"])
        self.assertNotEqual(by[self.a.name]["ref"],old[self.a.name]["ref"])
        self.assertNotEqual(by[self.b.name]["ref"],old[self.b.name]["ref"])
        self.assertEqual(by[self.b.name]["content_sha256"],old[self.b.name]["content_sha256"])
        now=self.store.open_selected("alice")
        self.assertNotEqual(generation,now.generation);now.close()
        self.assertEqual(self.search("包装纸张 亮面纸")["conflicts"],[])

    def test_source_deleted_before_consent_read_no_stale_data(self):
        rid=self.prepare("技术原型 验收清单")
        self.b.unlink()
        body,code=self.confirm(rid)
        self.assertNotEqual(code,200)
        self.assertEqual(body["observations"],[])
        self.store.refresh("alice",self.project)
        result=self.search("技术原型 验收清单")
        self.assertEqual(result["items"],[])
        self.assertEqual(result["coverage"]["missingTerms"],["验收清单"])

    def test_directory_change_before_first_response_byte_rejects(self):
        rid=self.prepare("技术原型 验收清单")
        new=self.root/"inserted.txt"
        with self.assertRaises(Denied):
            self.confirm(rid,before=lambda:new.write_text("新增未授权内容",encoding="utf-8"))

    def test_acl_revoked_before_first_byte_rejects(self):
        rid=self.prepare("技术原型 验收清单")
        def revoke():
            with self.host.access_change("alice",False):
                with closing(self.connect()) as db,db:
                    db.execute("DELETE FROM memory_access WHERE session='alice'")
        with self.assertRaises(Denied):self.confirm(rid,before=revoke)
        with self.assertRaises(Denied):self.confirm(rid)

    def test_cross_owner_ticket_and_replay(self):
        rid=self.prepare("技术原型 验收清单")
        with self.assertRaises(Denied):self.confirm(rid,"bob")
        body,code=self.confirm(rid)
        self.assertEqual(code,200)
        with self.assertRaises(Denied):self.confirm(rid)

    def test_selected_project_removal_invalidates(self):
        rid=self.prepare("技术原型 验收清单")
        self.store.remove("alice",self.project)
        with self.assertRaises(Denied):self.confirm(rid)

    def test_persisted_passage_tamper_rejected(self):
        with closing(self.store.connect()) as db,db:
            db.execute("UPDATE project_passages SET body='{}' WHERE project=? AND pos=0",(self.project,))
        body,code=self.confirm(self.prepare("技术原型 验收清单"))
        self.assertNotEqual(code,200)
        self.assertEqual(body["observations"],[])
