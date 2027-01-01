import hashlib
import unittest
from chat_capabilities import PendingDrafts, checked_proposal
from chat_file_workbench import prepare_chat_file_workbench, TOOL
from tests import test_file_scope_lifecycle as fixture


class ChatFileWorkbenchTests(unittest.TestCase):
    setUp = fixture.FileScopeTests.setUp
    switch_back = fixture.FileScopeTests.switch_back

    def issue(self, query="请复制一份备份"):
        d = PendingDrafts()
        return d, {"draftToken": d.issue("alice", checked_proposal({"tool": TOOL, "query": query}), 1), "query": query}

    def offer(self, draft, payload):
        return prepare_chat_file_workbench(self.registry, draft, "alice", 1, payload,
                                           current=lambda owner, epoch: owner == "alice" and epoch == self.epoch)

    def test_real_copy_readback(self):
        self.epoch = 1
        draft, payload = self.issue()
        offer = self.offer(draft, payload)
        self.assertEqual((offer["state"], offer["writes"]), ("await_native", 0))
        self.assertFalse(self.dst.exists())
        with self.assertRaises(PermissionError):
            self.offer(draft, payload)
        preview = self.picker.choose_local(offer["id"], self.src, self.dst.name)
        self.assertNotIn("token", preview)
        self.assertFalse(self.dst.exists())
        self.picker.confirm_local(offer["id"])
        status = self.registry.request("alice", {"action":"status", "id":offer["id"]})
        self.assertEqual(status["state"], "copied")
        self.assertEqual(status["writes"], 1)
        self.assertEqual(self.src.read_bytes(), self.dst.read_bytes())
        self.assertEqual(status["sha256"], hashlib.sha256(self.dst.read_bytes()).hexdigest())
        self.epoch = 2
        with self.assertRaises(PermissionError):
            self.registry.request("alice", {"action":"status", "id":offer["id"]})
        with self.assertRaises(PermissionError):
            self.picker.confirm_local(offer["id"])

    def test_changed_chat_or_project_refuses_commit(self):
        self.epoch = 1
        draft, payload = self.issue()
        offer = self.offer(draft, payload)
        self.picker.choose_local(offer["id"], self.src, self.dst.name)
        self.epoch = 2
        with self.assertRaises(PermissionError):
            self.picker.confirm_local(offer["id"])
        self.assertFalse(self.dst.exists())
        with self.assertRaises(PermissionError):
            self.registry.request("alice", {"action":"status", "id":offer["id"]})
        self.epoch = 1
        draft, payload = self.issue()
        offer = self.offer(draft, payload)
        self.picker.choose_local(offer["id"], self.src, self.dst.name)
        self.switch_back()
        with self.assertRaises(PermissionError):
            self.picker.confirm_local(offer["id"])
        self.assertFalse(self.dst.exists())

    def test_forgery_and_cancel(self):
        self.epoch = 1
        for field in ("path", "owner", "operation", "confirm", "target"):
            d, p = self.issue()
            with self.assertRaises(PermissionError):
                self.offer(d, {**p, field:"fake"})
        draft, payload = self.issue()
        with self.assertRaises(PermissionError):
            self.offer(draft, {**payload, "query":"different"})
        draft, payload = self.issue()
        offer = self.offer(draft,payload)
        with self.assertRaises(PermissionError):
            self.picker.choose_local(offer["id"], self.src.parent.parent / "b" / "note.txt", "outside.txt")
        self.registry.request("alice", {"action":"cancel", "id":offer["id"]})
        with self.assertRaises(PermissionError):
            self.picker.confirm_local(offer["id"])
        self.assertFalse(self.dst.exists())


if __name__ == "__main__":
    unittest.main()
