import unittest
from unittest.mock import patch
from tests import test_project_index_receipt as fixture
from ports.environment.file_refresh_observation import FileRefreshObservation


class FileRefreshTests(unittest.TestCase):
    def setUp(self):
        self.f=fixture.IndexReceiptTests("test_no_change_and_superseded_receipt")
        self.f.setUp()
        self.addCleanup(self.f.doCleanups)
        self.addCleanup(self.f.tearDown)
        self.active=True

    def watch(self,name):
        key,gen,catalog=self.f.store.source_catalog("alice")
        file=next(x for x in catalog["files"] if x["file"]==name)
        binding=("alice","session","task",key,file["fileId"],file["sha256"],gen,"watch")
        return FileRefreshObservation(self.f.jobs,*binding,
                                      lambda *args:self.active and args==binding)

    def test_wrong_hash_in_grant_cannot_enroll(self):
        key,gen,catalog=self.f.store.source_catalog("alice")
        file=catalog["files"][0]
        grant=("alice","session","task",key,file["fileId"],"0"*64,gen,"watch")
        def authorized(*args):
            return args == grant
        with self.assertRaises(PermissionError):
            FileRefreshObservation(self.f.jobs,"alice","session","task",key,
                                   file["fileId"],file["sha256"],gen,"watch",authorized)

    def read(self,watch):
        sent=[]
        with patch("project_files.PinnedFiles.__init__",side_effect=AssertionError("no file reading")):
            watch.observe(lambda result:(sent.append(result),1)[1])
        self.assertEqual(len(sent),1)
        return sent[0]

    def test_modified_replaced_removed_unchanged(self):
        watches={name:self.watch(name) for name in self.f.initial}
        self.f.alter()
        self.f.run_job()
        expected={"same.txt":"unchanged","edited.txt":"content_changed","gone.txt":"source_changed","identity.md":"source_changed"}
        for name,w in watches.items():
            result=self.read(w)
            self.assertEqual(result["status"],expected[name])
            self.assertEqual(set(result),{"status","watch_id","source_revision","target_revision","observed_at","observation"})
            self.assertNotIn(name,str(result))
            with self.assertRaises(PermissionError):self.read(w)

    def test_missing_and_superseded_receipts(self):
        self.assertEqual(self.read(self.watch("edited.txt"))["status"],"unavailable")
        w=self.watch("edited.txt")
        self.f.alter();self.f.run_job();self.f.run_job()
        self.assertEqual(self.read(w)["status"],"unavailable")

    def test_revoked_before_send(self):
        w=self.watch("edited.txt")
        self.f.alter();self.f.run_job()
        original=self.f.jobs.bound_status
        def revoke(*args):
            status,commit=original(*args)
            self.active=False
            return status,commit
        with patch.object(self.f.jobs,"bound_status",side_effect=revoke):
            sent=[]
            with self.assertRaises(PermissionError):w.observe(lambda result:(sent.append(result),1)[1])
            self.assertEqual(sent,[])
