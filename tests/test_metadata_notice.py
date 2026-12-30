"""Synthetic real registered file -> authorized pending metadata notices."""
from datetime import datetime, timezone
import os
from pathlib import Path
import unittest
from goal_watch import eligible
from ports.environment.file_metadata_observation import FileMetadataObservation
from ports.event_notice import pending_metadata_notices, pending_notices, pending_file_notices
from tests import test_project_index_receipt as fixture


class MetadataNoticeTest(unittest.TestCase):
    def test_registered_file_to_notice(self):
        f = fixture.IndexReceiptTests("test_no_change_and_superseded_receipt")
        f.setUp()
        self.addCleanup(f.doCleanups)
        self.addCleanup(f.tearDown)
        key, gen, catalog = f.store.source_catalog("alice")
        active = True
        watches, observations = {}, []

        def enroll(name):
            item = next(x for x in catalog["files"] if x["file"] == name)
            wid = "w-" + item["fileId"]
            binding = ("alice", "session", "task", key, gen, item["fileId"], item["sha256"], wid)
            watches[wid] = binding
            return FileMetadataObservation(f.store, *binding,
                       lambda *args: active and watches.get(args[-1]) == args)

        with enroll("edited.txt") as watch:
            path = f.folder / "edited.txt"
            before = path.stat()
            os.utime(path, ns=(before.st_atime_ns, before.st_mtime_ns + 2000000000))
            watch.observe(observations.append)
        with enroll("identity.md") as watch:
            path = f.folder / "identity.md"
            replacement = Path(f.temp.name) / "replacement.tmp"
            replacement.write_bytes(path.read_bytes())
            os.rename(path, Path(f.temp.name) / "original.tmp")
            os.rename(replacement, path)
            watch.observe(observations.append)
        self.assertEqual([o["status"] for o in observations], ["metadata_changed", "source_changed"])
        def authorized(wid, rev):
            return active and wid in watches and rev == gen and f.store.current("alice", key, gen)
        now = datetime.now(timezone.utc)
        subscribed = {(o["watch_id"], o["status"]) for o in observations}
        args = dict(now=now, enabled=True, authorized=authorized,
                    subscribed=lambda wid, status: (wid, status) in subscribed)
        notices = pending_metadata_notices(observations, **args)
        self.assertEqual(len(notices), 2)
        expected = {"receipt_key","watch_id","status","observed_at","delivery","ready","content"}
        self.assertTrue(all(set(n)==expected for n in notices))
        self.assertEqual(next(n for n in notices if n["status"]=="metadata_changed")["content"],
                         "授权登记文件的元数据发生变化，尚未核实文件内容。")
        self.assertTrue(all(n["ready"] == (eligible(now)==now) for n in notices))
        self.assertEqual(pending_metadata_notices(observations*2, **args), notices)
        self.assertEqual(pending_metadata_notices(observations, claimed=[n["receipt_key"] for n in notices], **args), [])
        self.assertEqual(pending_notices(observations, now=now, authorized=lambda *_:True, enabled=True), [])
        self.assertEqual(pending_file_notices(observations, now=now, authorized=lambda *_:True, subscribed=lambda *_:True, enabled=True), [])
        self.assertEqual(len(pending_metadata_notices(observations+[dict(observations[0],status="unchanged")], **args)),1)
        self.assertEqual(pending_metadata_notices([dict(observations[0],path="private")], **args),[])
        subscribed.clear()
        self.assertEqual(pending_metadata_notices(observations, **args), [])
        subscribed.update((o["watch_id"],o["status"]) for o in observations)
        def revoke_during_subscription(*_):
            nonlocal active
            active=False
            return True
        self.assertEqual(pending_metadata_notices(observations, **{**args,"subscribed":revoke_during_subscription}), [])
        self.assertEqual(pending_metadata_notices(observations, **args), [])
        active=True
        f.store.remove("alice",key)
        self.assertEqual(pending_metadata_notices(observations, **args), [])
