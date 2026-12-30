import unittest
from eva_pairing import Pairing
from mobile_task_view import TaskReceipt
from mobile_task_result import ResultOffer


class TestResultOffer(unittest.TestCase):
    def setUp(self):
        self.now = [0]
        self.pairing = Pairing(lambda: self.now[0])
        self.token = self.pairing.claim(self.pairing.issue_locally())
        self.receipt = TaskReceipt("s", "r", {"state": "read_only", "writes": 0,
                                           "observations": ["private content"]})
        self.selection = ("s", "r", self.receipt)

    def resolve(self, token):
        return self.selection

    def grant(self, confirm=lambda *_: True, resolve=None):
        return ResultOffer(self.pairing, self.token, resolve or self.resolve,
                           "approved result", confirm)

    def test_only_local_approval_and_once(self):
        with self.assertRaises(PermissionError):
            self.grant(lambda *_: False)
        expected = self.pairing.digest(self.token).hex()[:16]
        offer = self.grant(lambda s, r, text, recipient:
                           (s, r, text, recipient) == ("s", "r", "approved result", expected))
        self.assertEqual(offer.take(self.token), {"runId": "r", "status": "finished_read_only",
                                                 "approvedSummary": "approved result"})
        self.assertIsNone(offer.take(self.token))

    def test_consent_cannot_follow_replacement_device(self):
        expected = self.pairing.digest(self.token).hex()[:16]
        self.token = self.pairing.claim(self.pairing.issue_locally())
        with self.assertRaises(PermissionError):
            self.grant(lambda s, r, text, recipient: recipient == expected)
        with self.assertRaises(PermissionError):
            self.grant(lambda s, r, text: True)

    def test_revoke_pair_replace_expire(self):
        offer = self.grant()
        self.pairing.revoke_locally()
        self.assertIsNone(offer.take(self.token))
        self.token = self.pairing.claim(self.pairing.issue_locally())
        offer = self.grant()
        other = self.pairing.claim(self.pairing.issue_locally())
        self.assertIsNone(offer.take(other))
        self.token = other
        offer = self.grant()
        self.now[0] = 60
        self.assertIsNone(offer.take(self.token))

    def test_task_change_and_unknown(self):
        offer = self.grant()
        self.selection = ("s", "r", TaskReceipt("s", "r", dict(self.receipt.result)))
        self.assertIsNone(offer.take(self.token))
        self.selection = ("s", "r", self.receipt)
        offer = self.grant()
        self.receipt.result["state"] = "running"
        self.assertIsNone(offer.take(self.token))
        with self.assertRaises(PermissionError):
            self.grant()

    def test_revoke_during_resolution_and_clear(self):
        calls = [0]
        def resolve(_):
            calls[0] += 1
            if calls[0] == 3:
                self.pairing.revoke_locally()
            return self.selection
        offer = self.grant(resolve=resolve)
        self.assertIsNone(offer.take(self.token))
        self.token = self.pairing.claim(self.pairing.issue_locally())
        offer = self.grant()
        offer.clear()
        self.assertIsNone(offer.take(self.token))

    def test_invalid_summary_and_nonzero_writes(self):
        for text in ("", "x"*1025, "x\x00"):
            with self.assertRaises(PermissionError):
                ResultOffer(self.pairing, self.token, self.resolve, text, lambda *_: True)
        self.receipt.result["writes"] = 1
        with self.assertRaises(PermissionError):
            self.grant()
