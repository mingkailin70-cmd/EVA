import builtins
import io
import pathlib
import socket
import subprocess
import unittest
from unittest.mock import patch
import xml.etree.ElementTree as ET
import zipfile

import project_documents as docs
from kb_excerpt_docx import render_excerpt_docx, TITLE, MAX_DOCX_BYTES

def record(quote,ref="a"*64,sha="b"*64,locator="样例.docx 正文第1段"):
    return dict(quote=quote,ref=ref,content_sha256=sha,locator=locator)

class OfflineExcerptDocx(unittest.TestCase):
    def test_two_source_exact_roundtrip_and_package(self):
        first=record('  中文𠀀 🚀 & <tag> "引号" =SUM(1,2)\n下一行\t保留  ')
        second=record("第二份来源：<w:fldChar/> & <![CDATA[literal]]>","c"*64,"d"*64,"表格 1 · XML行 2 · 格 3")
        raw=render_excerpt_docx([first,second])
        self.assertIs(type(raw),bytes);self.assertLessEqual(len(raw),MAX_DOCX_BYTES)
        self.assertEqual(raw,render_excerpt_docx([first,second]))
        expected=[TITLE]
        for source in (first,second):
            expected.extend(("来源位置："+source["locator"],"文件 SHA-256："+source["content_sha256"],"引用："+source["ref"],source["quote"]))
        self.assertEqual(docs.docx_segments(raw),[("paragraph",i,text) for i,text in enumerate(expected,1)])
        with zipfile.ZipFile(io.BytesIO(raw)) as z:
            self.assertEqual(z.namelist(),["[Content_Types].xml","_rels/.rels","word/document.xml"])
            rel=ET.fromstring(z.read("_rels/.rels"))
            self.assertEqual(len(rel),1);self.assertEqual(rel[0].get("Target"),"word/document.xml")
            self.assertIsNone(rel[0].get("TargetMode"))
            body=ET.fromstring(z.read("word/document.xml"))
            self.assertTrue(all(e.tag.rsplit("}",1)[-1] in {"document","body","p","r","t","br","tab","sectPr"} for e in body.iter()))
    def test_reject_invalid_and_duplicate_refs(self):
        good=record("证据")
        for x in ([],[good]*4,[good,good], [{"quote":"only"}], [dict(good,path="x")],
                  [dict(good,ref="a"*63)], [dict(good,content_sha256="Z"*64)],
                  [dict(good,quote=" ")], [dict(good,quote="甲"*1001)], [dict(good,locator="乙"*241)],
                  [dict(good,locator="one\nline")], [dict(good,quote=1)], "path"):
            with self.subTest(x=str(x)[:80]),self.assertRaises(ValueError):
                render_excerpt_docx(x)
    def test_reject_control_or_unsafe_unicode(self):
        for ch in ("\0","\x1b","\x7f","\x85","\r","\ud800","\ufffe","\U0010ffff","\u202e",
                   "\u200b","\u200d","\ufeff","\u2028","\u2029","\ue000"):
            with self.subTest(ch=ascii(ch)),self.assertRaises(ValueError):
                render_excerpt_docx([record("a"+ch+"b")])
    def test_no_io_and_exact_bounds(self):
        row=record("甲"*1000)
        # 所有I/O已禁止；仅生成内存字节。
        with patch.object(builtins,"open",side_effect=AssertionError("open")), \
             patch.object(pathlib.Path,"open",side_effect=AssertionError("path open")), \
             patch.object(socket,"socket",side_effect=AssertionError("socket")), \
             patch.object(subprocess,"Popen",side_effect=AssertionError("process")):
            raw=render_excerpt_docx([row])
        self.assertEqual(docs.docx_segments(raw)[-1][2],row["quote"])

if __name__=="__main__":
    unittest.main()
