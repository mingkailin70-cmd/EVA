"""Content-version count and exact links over real authorized project sources."""
import hashlib
import json
from pathlib import Path
import unittest

from tests import test_project_kb_cross_doc as base


class SourceLocationCoverage(unittest.TestCase):
    def setUp(self):
        self.f=base.CrossDocumentKB()
        self.f.setUp()
        self.addCleanup(self.f.doCleanups)
        self.addCleanup(self.f.tearDown)

        self.a=self.f.root/"summary.txt"
        self.b=self.f.root/"summary-copy.md"
        self.c=self.f.root/"summary.docx"
        self.a.write_bytes(b"duplicate topic\n")
        self.b.write_bytes(self.a.read_bytes())
        base.docx(self.c,"duplicate topic approval")
        self.f.store.refresh("alice",self.f.project)

    def test_exact_duplicate_files_and_other_project_isolation(self):
        d=self.f.search("duplicate topic")
        self.assertEqual(d["matchedFiles"],3)
        self.assertEqual(d["matchedContentVersions"],2)
        self.assertEqual(d["shownContentVersions"],2)
        by={i["file"]:i for i in d["items"]}
        self.assertEqual(set(by),{self.a.name,self.b.name,self.c.name})
        self.assertEqual(by[self.a.name]["content_sha256"],by[self.b.name]["content_sha256"])
        self.assertNotEqual(by[self.a.name]["ref"],by[self.b.name]["ref"])
        self.assertNotEqual(by[self.a.name]["file_id"],by[self.b.name]["file_id"])
        for file,item in by.items():
            self.assertEqual(item["number"],1)
            self.assertEqual(item["start"],1)
            self.assertEqual(item["end"],len(item["quote"]))
            self.assertEqual(item["content_sha256"],hashlib.sha256((self.f.root/file).read_bytes()).hexdigest())
        self.assertEqual(by[self.c.name]["locator"],"paragraph")
        self.assertEqual(by[self.a.name]["locator"],"line")
        self.assertNotIn(str(self.f.root),json.dumps(d))
        # Same basename, new project: neither file-id nor hash from old scope is returned.
        other=self.f.root.parent/"other"
        other.mkdir()
        (other/self.a.name).write_bytes(b"duplicate topic other-project-only\n")
        key=self.f.store.register("alice","other synthetic",str(other))
        self.f.store.select("alice",key)
        e=self.f.search("duplicate topic")
        self.assertEqual(e["matchedFiles"],1)
        self.assertEqual(e["matchedContentVersions"],1)
        new=e["items"][0]
        self.assertEqual(new["file"],self.a.name)
        self.assertNotIn(new["ref"],{x["ref"] for x in d["items"]})
        self.assertNotIn(new["file_id"],{x["file_id"] for x in d["items"]})
        self.assertNotIn("matchedContentVersions",json.dumps(self.f.frames))

    def test_cross_term_metadata_counts_only_authorized_actual_matches(self):
        # Existing matching rules stay unchanged: no all-term passage, two distinct byte sources.
        base.docx(self.c,"approval only")
        self.f.store.refresh("alice",self.f.project)
        d=self.f.search("topic approval")
        self.assertEqual(d["method"],"lexical_cross_document_evidence")
        self.assertEqual(d["matchedFiles"],3)
        self.assertEqual(d["matchedContentVersions"],2)
        self.assertEqual(d["shownContentVersions"],2)
        refs={x["ref"]:x for x in d["items"]}
        for group in d["coverage"]["termEvidence"]:
            for ref in group["refs"]:
                self.assertIn(group["term"],refs[ref]["quote"])
        self.assertEqual(len(refs),2)
        self.assertNotIn("matchedContentVersions",json.dumps(self.f.frames))


if __name__=="__main__":
    unittest.main()
