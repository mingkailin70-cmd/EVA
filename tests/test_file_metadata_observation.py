"""Real synthetic NTFS registration, metadata-only checks."""
import os
from pathlib import Path
from unittest.mock import patch
import unittest
from tests import test_project_index_receipt as fixture
from ports.environment.file_metadata_observation import FileMetadataObservation
import project_files as pf

class MetadataTests(unittest.TestCase):
    setUp = fixture.IndexReceiptTests.setUp
    tearDown = fixture.IndexReceiptTests.tearDown
    connect = fixture.IndexReceiptTests.connect
    fence = fixture.IndexReceiptTests.fence
    def observation(self, name="edited.txt"):
        key, gen, catalog = self.store.source_catalog("alice")
        row = next(x for x in catalog["files"] if x["file"] == name)
        self.active = True
        return FileMetadataObservation(self.store, "alice", "test-session", "test-task",
                  key, gen, row["fileId"], row["sha256"], "test-watch", lambda *_: self.active)

    def test_same_size_change_and_reverted_metadata(self):
        path = self.folder / "edited.txt"
        for revert, status in ((False, "metadata_changed"), (True, "unchanged")):
            with self.observation() as obs:
                before = path.stat()
                path.write_bytes((b"Y" if revert else b"X") * before.st_size)
                os.utime(path, ns=(before.st_atime_ns, before.st_mtime_ns if revert
                                   else before.st_mtime_ns + 2000000000))
                with patch("project_files.PinnedFiles.__init__", side_effect=AssertionError("no file content read")):
                    result = obs.observe(lambda x: x)
                self.assertEqual(result["status"], status)
                self.assertEqual(set(result), {"status","watch_id","source_revision","observed_at","observation"})
                self.assertTrue(obs.closed)
                with self.assertRaises(PermissionError): obs.observe(lambda x:x)

    def test_replacement_and_revocation(self):
        path = self.folder / "identity.md"
        with self.observation("identity.md") as obs:
            replacement = Path(self.temp.name)/"other.tmp"
            replacement.write_bytes(path.read_bytes())
            os.rename(path, Path(self.temp.name)/"old.tmp")
            os.rename(replacement, path)
            self.assertEqual(obs.observe(lambda x:x)["status"], "source_changed")
        with self.observation() as obs:
            self.active = False
            with self.assertRaises(PermissionError): obs.observe(lambda _:self.fail("revoked"))
            self.assertTrue(obs.closed)

    def test_metadata_access_and_revoke_during_io(self):
        real = pf.Open
        def checked(path, access, share, *args):
            self.assertEqual(access, 0x80)
            self.assertEqual(share, 3 if Path(path).is_dir() else 7)
            return real(path, access, share, *args)
        with patch("project_files.Open", side_effect=checked):
            with self.observation() as obs:
                from ports.environment import file_metadata_observation as mod
                real_stamp = mod.stamp
                def revoke(handle):
                    val = real_stamp(handle)
                    self.active = False
                    return val
                with patch.object(mod, "stamp", side_effect=revoke):
                    with self.assertRaises(PermissionError): obs.observe(lambda _:self.fail("revoked"))
                self.assertTrue(obs.closed)

    def test_delivery_cannot_reenter_observation(self):
        with self.observation() as obs:
            def deliver(result):
                with self.assertRaises(PermissionError):
                    obs.observe(lambda _: self.fail("repeated delivery"))
                return result["status"]
            self.assertEqual(obs.observe(deliver), "unchanged")
            self.assertTrue(obs.closed)

    def test_removed_registration_fails_closed(self):
        with self.observation() as obs:
            self.store.remove("alice", self.key)
            with self.assertRaises(PermissionError): obs.observe(lambda _:self.fail("removed"))
            self.assertTrue(obs.closed)