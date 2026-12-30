"""Use the existing genuine NTFS/SQLite index-receipt fixture."""
import unittest
from unittest.mock import patch

import test_project_index_receipt as fixture
from goal_host import Denied
from project_content_relations import deliver_content_relations


class RelationsTests(unittest.TestCase):
    def setUp(self):
        f = fixture.IndexReceiptTests("test_actual_changed_added_deleted_replaced_same_metadata")
        f.setUp()
        self.addCleanup(f.doCleanups)
        self.addCleanup(f.tearDown)
        self.f = f

    def read(self):
        values = []
        deliver_content_relations(self.f.jobs, "alice", self.f.key,
                                  lambda result: (values.append(result), 1)[1])
        return values[0]

    def test_real_same_bytes_and_duplicate_groups(self):
        f = self.f
        folder = f.folder
        (folder/"duplicateA.txt").write_bytes(b"duplicate")
        (folder/"duplicateB.txt").write_bytes(b"duplicate")
        f.run_job()
        (folder/"same.txt").rename(folder/"renamed.txt")
        (folder/"duplicateA.txt").rename(folder/"duplicateNew1.txt")
        (folder/"duplicateB.txt").rename(folder/"duplicateNew2.txt")
        (folder/"gone.txt").unlink()
        (folder/"different.txt").write_bytes(b"distinct")
        j, status = f.run_job()
        original = status["sourceChanges"]
        result = self.read()
        groups = {g["relation"]: g for g in result["groups"]}
        self.assertEqual(groups["one_to_one_changes"]["removed"], ["same.txt"])
        self.assertEqual(groups["one_to_one_changes"]["added"], ["renamed.txt"])
        self.assertEqual(groups["one_to_one_changes"]["sha256"], f.initial["same.txt"])
        self.assertEqual(groups["ambiguous_changes"]["removed"], ["duplicateA.txt", "duplicateB.txt"])
        self.assertEqual(groups["ambiguous_changes"]["added"], ["duplicateNew1.txt", "duplicateNew2.txt"])
        self.assertEqual(result["targetGeneration"], j["target_gen"])
        self.assertEqual(f.jobs.status("alice", f.key)["sourceChanges"], original)
        self.assertNotIn(str(folder), repr(result))
        self.assertNotIn("different.txt", repr(result))
        self.assertNotIn("gone.txt", repr(result))

    def test_unavailable_and_generation_fence(self):
        f = self.f
        self.assertEqual(self.read(), {"state": "unavailable", "groups": []})
        (f.folder/"same.txt").rename(f.folder/"renamed.txt")
        f.run_job()
        old_status, old_commit = f.jobs.bound_status("alice", f.key)
        f.run_job()
        sent = []
        with patch.object(f.jobs, "bound_status", return_value=(old_status, old_commit)):
            with self.assertRaises(Denied):
                deliver_content_relations(f.jobs, "alice", f.key, lambda r: (sent.append(r), 1)[1])
        self.assertEqual(sent, [])
        self.assertEqual(self.read()["groups"], [])
        with self.assertRaises(Denied):
            deliver_content_relations(f.jobs, "bob", f.key, lambda r: 1)

    def test_revoked_and_regranted_receipt_is_unavailable(self):
        from contextlib import closing
        f = self.f
        (f.folder/"same.txt").rename(f.folder/"renamed.txt")
        f.run_job()
        old_status, old_commit = f.jobs.bound_status("alice", f.key)
        with f.host.access_change("alice",False):
            with closing(f.connect()) as db,db:
                db.execute("DELETE FROM memory_access WHERE session='alice'")
                db.execute("UPDATE memory_acl_epoch SET rev=rev+1 WHERE session='alice'")
        with self.assertRaises(Denied):
            self.read()
        with f.host.access_change("alice",True):
            with closing(f.connect()) as db,db:
                db.execute("INSERT INTO memory_access VALUES('alice')")
                db.execute("UPDATE memory_acl_epoch SET rev=rev+1 WHERE session='alice'")
        self.assertEqual(self.read(), {"state":"unavailable","groups":[]})
        sent = []
        with patch.object(f.jobs, "bound_status", return_value=(old_status, old_commit)):
            with self.assertRaises(Denied):
                deliver_content_relations(f.jobs, "alice", f.key, lambda r: (sent.append(r), 1)[1])
        self.assertEqual(sent, [])
