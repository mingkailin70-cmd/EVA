import hashlib,io,tempfile,unittest,zipfile
from pathlib import Path
from project_documents import ParseRefused
from project_pptx import read
from project_files import PinnedFiles,Refused
from local_projects import LocalProjects
import project_documents as docs

P="http://schemas.openxmlformats.org/presentationml/2006/main"
A="http://schemas.openxmlformats.org/drawingml/2006/main"
R="http://schemas.openxmlformats.org/officeDocument/2006/relationships"
REL="http://schemas.openxmlformats.org/package/2006/relationships"
CT="http://schemas.openxmlformats.org/package/2006/content-types"
def slide(text,show="1"):
 return f'<p:sld xmlns:p="{P}" xmlns:a="{A}" show="{show}"><p:cSld><p:spTree><p:sp><p:nvSpPr><p:cNvPr id="1" name="visible"/></p:nvSpPr><p:txBody><a:p><a:r><a:t>{text}</a:t></a:r><a:fld><a:t>FIELD_PRIVATE</a:t></a:fld></a:p></p:txBody></p:sp><p:sp><p:nvSpPr><p:cNvPr id="2" name="hidden" hidden="1"/></p:nvSpPr><p:txBody><a:p><a:r><a:t>HIDDEN_SHAPE</a:t></a:r></a:p></p:txBody></p:sp></p:spTree></p:cSld></p:sld>'
def fixture(extra=None,external=False,hidden=False,compression=zipfile.ZIP_DEFLATED):
 mime="application/vnd.openxmlformats-officedocument.presentationml."
 entries={
 "[Content_Types].xml":f'<Types xmlns="{CT}"><Override PartName="/ppt/presentation.xml" ContentType="{mime}presentation.main+xml"/><Override PartName="/ppt/slides/slide1.xml" ContentType="{mime}slide+xml"/><Override PartName="/ppt/slides/slide2.xml" ContentType="{mime}slide+xml"/></Types>',
 "ppt/presentation.xml":f'<p:presentation xmlns:p="{P}" xmlns:r="{R}"><p:sldIdLst><p:sldId id="256" r:id="rId2"/><p:sldId id="257" r:id="rId1"/></p:sldIdLst></p:presentation>',
 "ppt/_rels/presentation.xml.rels":f'<Relationships xmlns="{REL}"><Relationship Id="rId1" Type="{R}/slide" Target="slides/slide1.xml"/><Relationship Id="rId2" Type="{R}/slide" Target="slides/slide2.xml"/></Relationships>',
 "ppt/slides/slide1.xml":slide("OTHER_SLIDE"),
 "ppt/slides/slide2.xml":slide("BUDGET_SELECTED", "0" if hidden else "1"),
 "ppt/notesSlides/notesSlide1.xml":"NOTES_PRIVATE",
 "ppt/media/image1.png":b"NOT_READ"}
 if external:entries["ppt/slides/_rels/slide2.xml.rels"]=f'<Relationships xmlns="{REL}"><Relationship Id="rId1" Type="{R}/hyperlink" Target="https://example.invalid" TargetMode="External"/></Relationships>'
 entries.update(extra or {})
 f=io.BytesIO()
 with zipfile.ZipFile(f,"w",compression) as z:
  for name,value in entries.items():z.writestr(name,value)
 return f.getvalue()
def grant(raw,slide=1):return dict(name="report.pptx",slide=slide,sha256=hashlib.sha256(raw).hexdigest())

class PPTX(unittest.TestCase):
 def test_scope_and_order(self):
  raw=fixture()
  self.assertEqual(read(raw,grant(raw)),[("pptx_slide_1_paragraph",1,"BUDGET_SELECTED")])
  self.assertEqual(read(raw,grant(raw,2))[0][2],"OTHER_SLIDE")
  self.assertRaises(ParseRefused,read,raw,dict(grant(raw),sha256="0"*64))
  self.assertRaises(ParseRefused,read,raw,grant(raw,3))
 def test_refuse(self):
  for raw in (fixture(external=True),fixture(hidden=True),fixture({"ppt/vbaProject.bin":b"X"}),fixture({"../other":"x"}),fixture({"ppt/media/bomb.png":"a"*200000})):
   self.assertRaises(ParseRefused,read,raw,grant(raw))
 def test_allowed_compression(self):
  raw=fixture(compression=zipfile.ZIP_STORED)
  self.assertEqual(read(raw,grant(raw))[0][2],"BUDGET_SELECTED")
  raw=fixture(compression=zipfile.ZIP_BZIP2)
  with self.assertRaisesRegex(ParseRefused,"pptx_compression"):
   read(raw,grant(raw))

 def test_registry_and_source(self):
  raw=fixture()
  with tempfile.TemporaryDirectory(dir=Path.cwd()) as t:
   p=Path(t);root=p/"files";root.mkdir();(root/"report.pptx").write_bytes(raw);(root/"other.pptx").write_bytes(raw)
   db=LocalProjects(p/"registry.db")
   key=db.register("alice","report",str(root),pptx_grant=grant(raw))
   db.select("alice",key)
   pin=PinnedFiles(str(root),pptx_grant=grant(raw))
   try:
    rows=docs.passages(key,"epoch",pin)
    self.assertEqual(len(rows),1);self.assertEqual(rows[0]["content_sha256"],grant(raw)["sha256"])
    self.assertEqual(rows[0]["locator"],"pptx_slide_1_paragraph")
    self.assertEqual(rows[0]["number"],1)
    self.assertEqual(rows[0]["quote"],"BUDGET_SELECTED")
   finally:pin.close()
   db.refresh("alice",key)
   (root/"report.pptx").write_bytes(fixture(hidden=True))
   self.assertRaises(Refused,db.refresh,"alice",key)
if __name__=="__main__":unittest.main()
