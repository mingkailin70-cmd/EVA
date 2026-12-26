import unittest
from unittest.mock import patch

import network_fingerprint as net
import research


class NetworkEpoch(unittest.TestCase):
    def setUp(self):
        self.a = (((1,), (2,)), ((4,), (6,)), ((1,),))
        self.b = (self.a[0], ((4,), (7,)), self.a[2])
        self.sample = self.enterContext(patch.object(net, "snapshot", return_value=self.a))
        self.port = self.enterContext(patch.object(research, "_proxy_port", return_value=8123))
        self.addCleanup(net.invalidate)

    def test_observed_return_needs_fresh_confirmation(self):
        original = research.network()
        self.sample.return_value = tuple(tuple(reversed(rows)) for rows in self.a)
        self.assertEqual(research.network(), original)
        self.sample.return_value = self.b
        self.assertNotEqual(research.network(), original)
        self.sample.return_value = self.a
        self.assertNotEqual(research.network(), original)

    def test_change_during_read(self):
        original = research.network()
        self.sample.side_effect = [self.a, self.b]
        with self.assertRaises(OSError):
            research.network()
        self.sample.side_effect = None
        self.assertNotEqual(research.network(), original)

    def test_proxy_loss_invalidates_old_epoch(self):
        original = research.network()
        self.port.side_effect = [8123, 8124]
        with self.assertRaises(OSError):
            research.network()
        self.port.side_effect = None
        self.assertNotEqual(research.network(), original)
