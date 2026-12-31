"""Synthetic local Office packages and mocked host-owned native handles; no Office launch."""
import hashlib
import io
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock
import zipfile
from xml.etree import ElementTree as ET

from ports.desktop.office_text_read import verify_word_paragraph, verify_powerpoint_shape
from tests import test_project_kb_cross_doc as word_fixture
from tests import test_project_pptx as ppt_fixture
from project_pptx import P, A, REL, R


def pptx():
    result=io.BytesIO()
    with zipfile.ZipFile(io.BytesIO(ppt_fixture.fixture())) as old, zipfile.ZipFile(result,"w",zipfile.ZIP_DEFLATED) as out:
        for name in old.namelist():
            if name.startswith(("ppt/notesSlides/","ppt/media/")):
                continue
            value=old.read(name)
            if name=="[Content_Types].xml":
                root=ET.fromstring(value)
                ET.SubElement(root, "{"+ppt_fixture.CT+"}Default",Extension="rels",ContentType="application/vnd.openxmlformats-package.relationships+xml")
                value=ET.tostring(root)
            elif name.startswith("ppt/slides/"):
                root=ET.fromstring(value)
                tree=root.find(P+"cSld/"+P+"spTree")
                tree.remove(tree.findall(P+"sp")[1])
                sp=tree.find(P+"sp")
                ET.SubElement(sp.find(P+"nvSpPr"),P+"cNvSpPr",txBox="1")
                sp.insert(1,ET.Element(P+"spPr"))
                body=sp.find(P+"txBody")
                body.insert(0,ET.Element(A+"bodyPr"))
                body.insert(1,ET.Element(A+"lstStyle"))
                par=body.find(A+"p")
                par.remove(par.find(A+"fld"))
                value=ET.tostring(root)
            out.writestr(name,value)
        out.writestr("_rels/.rels",f'<Relationships xmlns="{REL[1:-1]}"><Relationship Id="r1" Type="{R[1:-1]}/officeDocument" Target="ppt/presentation.xml"/></Relationships>')
    return result.getvalue()


class NativeOfficeRead(unittest.TestCase):
    def setUp(self):
        tmp=TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root=Path(tmp.name)

    def word(self):
        path=self.root/"copy.docx"
        word_fixture.docx(path,"approved paragraph")
        raw=path.read_bytes()
        doc=Mock(FullName=str(path),ReadOnly=True,Saved=True)
        doc.Application.Visible=False
        doc.Application.Documents.Count=1
        doc.Paragraphs.Count=1
        doc.Paragraphs.Item.return_value.Range.Text="approved paragraph\r"
        return path,raw,doc

    def slides(self):
        path=self.root/"copy.pptx"
        raw=pptx();path.write_bytes(raw)
        doc=Mock(FullName=str(path),ReadOnly=-1,Saved=-1)
        doc.Application.Visible=0
        doc.Application.Presentations.Count=1
        doc.Slides.Count=2
        slide=doc.Slides.Item.return_value
        slide.SlideIndex=1;slide.SlideShowTransition.Hidden=0
        shape=slide.Shapes.Item.return_value
        shape.Id=1;shape.Visible=-1;shape.HasTextFrame=-1
        shape.TextFrame.HasText=-1
        shape.TextFrame.TextRange.Text="BUDGET_SELECTED"
        return path,raw,doc

    def test_word_selected_only(self):
        path,raw,doc=self.word()
        args=(self.root,path.name,hashlib.sha256(raw).hexdigest(),1,doc)
        self.assertEqual(verify_word_paragraph(*args,lambda:True),dict(state="text_observed",writes=0,paragraph=1,text="approved paragraph"))
        doc.Paragraphs.Item.assert_called_once_with(1)
        self.assertEqual(path.read_bytes(),raw)
        doc.Paragraphs.Item.return_value.Range.Text="private\r"
        with self.assertRaisesRegex(PermissionError,"native_text_mismatch"):
            verify_word_paragraph(*args,lambda:True)

    def test_pptx_selected_only(self):
        path,raw,doc=self.slides()
        args=(self.root,path.name,hashlib.sha256(raw).hexdigest(),1,"1",doc)
        self.assertEqual(verify_powerpoint_shape(*args,lambda:True),dict(state="text_observed",writes=0,slide=1,shape="1",text="BUDGET_SELECTED"))
        doc.Slides.Item.assert_called_once_with(1)
        self.assertEqual(path.read_bytes(),raw)
        doc.Slides.Item.return_value.Shapes.Item.return_value.Id=2
        with self.assertRaisesRegex(PermissionError,"shape_scope"):
            verify_powerpoint_shape(*args,lambda:True)

    def test_guard_and_wrong_copy(self):
        path,raw,doc=self.word()
        args=(self.root,path.name,hashlib.sha256(raw).hexdigest(),1,doc)
        with self.assertRaises(PermissionError):
            verify_word_paragraph(*args,lambda:False)
        doc.Paragraphs.Item.assert_not_called()
        doc.FullName=str(self.root/"different.docx")
        with self.assertRaisesRegex(PermissionError,"document_scope"):
            verify_word_paragraph(*args,lambda:True)
        doc.Paragraphs.Item.assert_not_called()
        doc.FullName=str(path)
        original=doc.Paragraphs.Item.return_value
        def switch(n):
            doc.ReadOnly=False
            return original
        doc.Paragraphs.Item.side_effect=switch
        with self.assertRaisesRegex(PermissionError,"document_scope"):
            verify_word_paragraph(*args,lambda:True)

    def test_hash_and_mutation(self):
        path,raw,doc=self.slides()
        args=(self.root,path.name,hashlib.sha256(raw).hexdigest(),1,"1",doc)
        with self.assertRaisesRegex(PermissionError,"copy_hash"):
            verify_powerpoint_shape(self.root,path.name,"0"*64,1,"1",doc,lambda:True)
        doc.Slides.Item.assert_not_called()
        original=doc.Slides.Item.return_value
        def change(n):
            path.write_bytes(raw+b"x")
            return original
        doc.Slides.Item.side_effect=change
        with self.assertRaisesRegex(PermissionError,"copy_changed"):
            verify_powerpoint_shape(*args,lambda:True)