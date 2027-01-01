"""Actual WinRT static OCR + local document evidence -> confirmed DOCX."""
from contextlib import closing
import hashlib
import json
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
import zipfile
from xml.etree import ElementTree as ET

from PIL import Image, ImageDraw, ImageFont
from goal_host import GoalHost, Denied
from local_projects import LocalProjects
import project_port as pp
from project_agent_stage import confirm_knowledge
from tool_run import ToolRun
from project_report import TempOutput
from kb_excerpt_copy import ExcerptCopy, capture_image


def png(path):
    image=Image.new("RGB",(900,320),"white")
    font=ImageFont.truetype(r"C:\Windows\Fonts\arial.ttf",56)
    draw=ImageDraw.Draw(image)
    draw.text((35,35),"ALPHA 2026",font=font,fill="black")
    draw.text((35,175),"UNSELECTED 9999",font=font,fill="black")
    image.save(path,format="PNG")


class PNGExcerpt(unittest.TestCase):
    def setUp(self):
        self.tmp=TemporaryDirectory(dir=Path(__file__).resolve().parents[1])
        self.addCleanup(self.tmp.cleanup)
        root=Path(self.tmp.name)
        self.root=root/"project";self.root.mkdir()
        self.source=self.root/"photo.png";png(self.source)
        self.text=self.root/"contract.txt";self.text.write_text("ALPHA written record",encoding="utf8")
        self.original={p:p.read_bytes() for p in (self.source,self.text)}
        def db():
            return sqlite3.connect(root/"host.sqlite")
        self.host=GoalHost(db);self.host.fence_connect=db
        self.store=LocalProjects(root/"project.sqlite")
        with closing(db()) as conn,conn:
            conn.executescript("""CREATE TABLE memory_access(session TEXT PRIMARY KEY);
                INSERT INTO memory_access VALUES('alice');
                CREATE TABLE memory_acl_epoch(session TEXT PRIMARY KEY,rev INTEGER);
                INSERT INTO memory_acl_epoch VALUES('alice',1);""")
        key=self.store.register("alice","synthetic",str(self.root),ocr_names=(self.source.name,))
        self.store.select("alice",key)
        self.host.bind_project("alice",self.store.open_selected("alice"))
        self.addCleanup(self.host.bind_project,"alice",None)
        self.out=TemporaryDirectory(prefix="eva-report-output-");self.addCleanup(self.out.cleanup)
        self.dest=Path(self.out.name)

    def prepare(self):
        rid=self.host.prepare("alice",goal=pp.KB_GOAL,question="ALPHA",scope=pp.SCOPE)["requestId"]
        cp=ExcerptCopy(TempOutput(str(self.dest)));self.addCleanup(cp.cancel)
        def dispatch(stage):
            run=ToolRun(stage.steps(),stage.steps(),stage.guard)
            run.dispatch(run.plan([pp.KB_SEARCH]))
        def emit(raw,code,first):
            first(lambda:1)
            return json.loads(raw),code
        body,_=confirm_knowledge(self.host,"alice",rid,20,dispatch,emit,export=cp)
        items=body["observations"][0]["data"]["items"]
        photo=next(i for i in items if i["locator"]=="ocr_line")
        text=next(i for i in items if i["file"]==self.text.name)
        self.assertIn("ALPHA",photo["quote"])
        self.assertEqual(photo["content_sha256"],hashlib.sha256(self.original[self.source]).hexdigest())
        return cp,photo,text

    def test_real_image_text_evidence_written_and_verified(self):
        cp,photo,text=self.prepare()
        with patch("kb_excerpt_copy.capture_image",wraps=capture_image) as fresh:
            preview=cp.preview("alice",[photo["ref"],text["ref"]],checklist={"topic":"ALPHA","pending":"human review"})
            self.assertEqual(fresh.call_count,1)
        self.assertFalse(list(self.dest.iterdir()))
        with self.assertRaises(PermissionError):self.source.write_bytes(b"other")
        saved=cp.confirm("alice",preview["token"])
        self.assertEqual(saved["state"],"saved");self.assertEqual(saved["writes"],1)
        path=self.dest/saved["filename"];raw=path.read_bytes()
        self.assertEqual(hashlib.sha256(raw).hexdigest(),saved["sha256"])
        ns={"w":"http://schemas.openxmlformats.org/wordprocessingml/2006/main"}
        with zipfile.ZipFile(path) as z:
            self.assertIsNone(z.testzip())
            doc=ET.fromstring(z.read("word/document.xml"))
            actual="\n".join("".join(p.itertext()) for p in doc.findall(".//w:p",ns))
        for row in (photo,text):
            for value in (row["ref"],row["content_sha256"],row["quote"]):self.assertIn(value,actual)
        self.assertIn("原图900x320",actual)
        self.assertIn(",".join(str(v) for v in photo["ocr"]["box"]),actual)
        self.assertIn("机器转录未人工核对, 无置信度",actual)
        self.assertNotIn("UNSELECTED 9999",actual)
        self.assertEqual({p:p.read_bytes() for p in self.original},self.original)
        with self.assertRaises(Denied):cp.confirm("alice",preview["token"])
        print("actual WinRT OCR/verified multi-source DOCX",photo["quote"],photo["ocr"]["box"],len(raw),saved["sha256"])

    def test_fresh_mismatch_fails_no_export(self):
        cp,photo,text=self.prepare()
        def mismatch(raw):
            fresh=capture_image(raw)
            fresh["lines"][photo["number"]-1]["text"]="unexpected OCR"
            return fresh
        with patch("kb_excerpt_copy.capture_image",side_effect=mismatch):
            with self.assertRaises(Denied):cp.preview("alice",[photo["ref"],text["ref"]])
        self.assertFalse(list(self.dest.iterdir()))

    def test_changed_source_before_preview_denied(self):
        cp,photo,text=self.prepare()
        self.source.write_bytes(b"replaced after original read")
        with self.assertRaises((Denied,ValueError)):
            cp.preview("alice",[photo["ref"],text["ref"]])
        self.assertFalse(list(self.dest.iterdir()))

if __name__=="__main__":
    unittest.main(verbosity=2)
