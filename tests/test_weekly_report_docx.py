import hashlib,tempfile,unittest,zipfile
from pathlib import Path
from unittest.mock import patch
from xml.etree import ElementTree as ET
import project_port as pp
from local_projects import LocalProjects
from project_report import build,TempOutput,render_report_docx
from project_files import Refused
W="{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"

class WeeklyWord(unittest.TestCase):
    def test_real_registry_preview_docx(self):
        with tempfile.TemporaryDirectory(dir=Path(__file__).resolve().parents[1]) as tmp:
            with patch.object(tempfile,"tempdir",tmp):
                root=Path(tmp);folder=root/"project";folder.mkdir()
                record=folder/"records.txt"
                record.write_text("2026-12-30|\u8bf4\u660e|\u9879\u76ee|\u7814\u53d1\u8ba1\u5212 & <A>\n2026-12-30|\u4e8b\u4ef6|\u6d4b\u8bd5|\u5df2\u6838\u5bf9\u6570\u503c",encoding="utf8")
                original=record.read_bytes()
                store=LocalProjects(root/"registry.db")
                key=store.register("alice","\u6d4b\u8bd5\u9879\u76ee",str(folder));store.select("alice",key)
                p=store.open_selected("alice")
                try:
                    port=pp.ProjectPort(pp.Binding(p,p.ticket,p.generation,goal=pp.REPORT_GOAL,question=pp.REPORT_QUESTION,scope="\u672a\u67657\u5929"),None)
                    _,summary=port.call(pp.SUMMARY,{});_,preview=port.call(pp.PREVIEW,{})
                    body=dict(state="read_only",completion="registered_project_weekly_report",
                        observations=[dict(tool="project.summary_counts",data=summary),dict(tool="project.preview_records",data=preview),
                                      dict(tool="tasks.list",data={"items":[{"title":"\u590d\u6838\u6570\u636e","due":"2026-12-31T10:00:00+08:00","id":"synthetic-task"}],"truncated":False})])
                    draft,_=build(body,p.name,"\u672a\u67657\u5929")
                    self.assertEqual(draft["sourceCount"],2)
                    out=root/"eva-report-output-joint";out.mkdir()
                    output=TempOutput(str(out))
                    self.assertEqual(list(out.iterdir()),[])
                    with self.assertRaises(ValueError):
                        output.save_docx(draft["text"],"0"*64,folder)
                    self.assertEqual(list(out.iterdir()),[])
                    p.guard(p.ticket)
                    saved=output.save_docx(draft["text"],draft["sha256"],folder)
                    path=out/saved["filename"];raw=path.read_bytes()
                    self.assertEqual(saved["sha256"],hashlib.sha256(raw).hexdigest())
                    self.assertEqual(saved["report_sha256"],draft["sha256"])
                    self.assertTrue(path.name.endswith(".docx"));self.assertEqual(saved["writes"],1)
                    with zipfile.ZipFile(path) as z:
                        body=ET.fromstring(z.read("word/document.xml"))[0]
                        notes=["".join(x.text or "" for x in row.iter(W+"t")) for row in list(body)[:-1]]
                        self.assertEqual("\n".join(notes),draft["text"])
                        for row in preview["records"]:
                            self.assertIn(row["ref"],draft["text"]);self.assertIn(row["content_sha256"],draft["text"])
                    from docx import Document
                    self.assertEqual([q.text for q in Document(path).paragraphs],draft["text"].split("\n"))
                    self.assertEqual(record.read_bytes(),original)
                    p.guard(p.ticket)
                    plain=output.save(draft["text"],draft["sha256"],folder)
                    self.assertEqual((out/plain["filename"]).read_bytes(),draft["text"].encode("utf8"))
                    self.check_host(root,store,p,output,draft,preview)
                finally:p.close()

    def check_host(self,root,store,p,output,draft,preview):
        import base64,sqlite3
        from contextlib import closing
        from goal_host import GoalHost,Denied
        def connect():return sqlite3.connect(root/"tasks.db")
        with closing(connect()) as db:
            db.executescript("""CREATE TABLE memory_access(session TEXT);
                INSERT INTO memory_access VALUES ('alice');
                CREATE TABLE memory_acl_epoch(session TEXT,rev INTEGER);
                CREATE TABLE schedule_version(id INTEGER,rev INTEGER);
                INSERT INTO schedule_version VALUES(1,2);""")
        host=GoalHost(connect,fence_connect=connect,report_output=output)
        ticket=dict(owner="alice",project=p.key,generation=p.generation,revision=2,acl=0,
                    expires=host.clock()+120,report=draft,preview=preview,output=output)
        host.report_drafts["sample"]=ticket
        with self.assertRaises(Denied):host.report_save("other","sample",store,format_name="docx")
        with self.assertRaises(Denied):host.report_save("alice","sample",store,format_name="pdf")
        saved=host.report_save("alice","sample",store,format_name="docx")
        self.assertEqual(base64.b64decode(saved["docxBase64"],validate=True),Path(saved["path"]).read_bytes())
        self.assertEqual(saved["report_sha256"],draft["sha256"])
        before=set(output.root.iterdir())
        with self.assertRaises(Denied):host.report_save("alice","sample",store)
        host.report_drafts["stale"]=ticket
        with closing(connect()) as db,db:
            db.execute("UPDATE schedule_version SET rev=3")
        with self.assertRaises(Denied):host.report_save("alice","stale",store,format_name="docx")
        self.assertNotIn("stale",host.report_drafts)
        self.assertEqual(set(output.root.iterdir()),before)
    def test_unsafe_and_exact_tabs(self):
        text="first\tsecond\n\nlast\n"
        render_report_docx(text,hashlib.sha256(text.encode()).hexdigest())
        bad="bad\x00"
        with self.assertRaises(ValueError):render_report_docx(bad,hashlib.sha256(bad.encode()).hexdigest())
