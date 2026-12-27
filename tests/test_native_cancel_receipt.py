import unittest
from ports.desktop.registry import PreviewRegistry
from ports.desktop.native_picker import NativePicker
class ReceiptTest(unittest.TestCase):
    def test_receipt_is_not_native_grant(self):
        picker=NativePicker(); registry=PreviewRegistry(picker)
        task=registry.request("alice",{"action":"confirm"})["id"]
        callback=picker.jobs[task][0]
        self.assertTrue(picker.cancel_pending(task))
        self.assertNotIn(task,registry.jobs)
        self.assertEqual(registry.request("alice",{"action":"status","id":task}),{"state":"cancelled","writes":0})
        with self.assertRaises(PermissionError):
            registry.request("bob",{"action":"status","id":task})
        with self.assertRaises(PermissionError):callback(0,None,"id","draft")
        self.assertEqual(registry.request("alice",{"action":"cancel","id":task}),{"state":"cancelled","writes":0})
        with self.assertRaises(PermissionError):
            registry.request("alice",{"action":"status","id":task})
        picker.shutdown()
    def test_uncertain_receipt_and_expiry(self):
        from unittest.mock import patch
        picker=NativePicker(); registry=PreviewRegistry(picker)
        task=registry.request("alice",{"action":"confirm"})["id"]
        registry.jobs[task].writes=None
        self.assertTrue(picker.cancel_pending(task))
        self.assertIsNone(registry.request("alice",{"action":"status","id":task})["writes"])
        with patch("ports.desktop.registry.time.monotonic",return_value=registry.receipts[task][1]+1):
            with self.assertRaises(PermissionError):
                registry.request("alice",{"action":"status","id":task})
        picker.shutdown()
