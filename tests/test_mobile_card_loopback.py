"""Targeted client integration using existing lab; synthetic data only."""
import json
from pathlib import Path
import subprocess
import threading
import unittest

from eva_pairing import Pairing, lab_server
from mobile_task_view import TaskReceipt


class CardLoopback(unittest.TestCase):
    def test_client_contract(self):
        pairing = Pairing()
        token = pairing.claim(pairing.issue_locally())
        count = 0

        def resolve(current):
            nonlocal count
            self.assertEqual(current, token)
            count += 1
            # Each request reads the binding twice. Revoke at final validation.
            if count == 8:
                pairing.revoke_locally()
            state = ("running", "await_confirmation", "read_only", "running")[(count - 1) // 2]
            return "s", "r", TaskReceipt("s", "r", {"state": state, "writes": 0})

        with lab_server(pairing, resolve_task=resolve) as server:
            worker = threading.Thread(target=server.serve_forever, daemon=True)
            worker.start()
            try:
                script = Path(__file__).with_name("mobile-task-card.test.mjs")
                result = subprocess.run(["node", str(script), "--fixture"],
                    input=json.dumps({"origin": f"http://127.0.0.1:{server.server_port}", "token": token}),
                    text=True, capture_output=True, timeout=12)
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertIn("actual loopback PASS", result.stdout)
                self.assertEqual(count, 8)
            finally:
                server.shutdown()
                worker.join(timeout=3)

    def test_result_only_from_matched_local_offer_and_consumed_once(self):
        from http.client import HTTPConnection
        from mobile_task_result import ResultOffer
        pairing = Pairing()
        token = pairing.claim(pairing.issue_locally())
        receipt = TaskReceipt("s", "r", {"state":"read_only", "writes":0, "observations":["private"]})
        def resolve(_):
            return "s", "r", receipt
        offer = ResultOffer(pairing, token, resolve, "sample", lambda *_: True)
        for device, resolver in [(Pairing(),resolve), (pairing,lambda _:resolve(None))]:
            with self.assertRaises(ValueError):
                lab_server(device, resolve_task=resolver, result_offer=offer)
        with lab_server(pairing, resolve_task=resolve, result_offer=offer) as server:
            worker = threading.Thread(target=server.serve_forever, daemon=True)
            worker.start()
            try:
                for credential, status in [("invalid",401),(token,200),(token,404)]:
                    conn = HTTPConnection("127.0.0.1", server.server_port, timeout=3)
                    try:
                        conn.request("GET","/device/result",headers={"Authorization":"Bearer "+credential})
                        response=conn.getresponse()
                        self.assertEqual(response.status,status)
                        self.assertEqual(response.getheader("Cache-Control"),"no-store")
                        body=json.loads(response.read())
                        if status==200:
                            self.assertEqual(body,dict(runId="r",status="finished_read_only",approvedSummary="sample"))
                        else:
                            self.assertEqual(set(body),{"error"})
                    finally:
                        conn.close()
            finally:
                server.shutdown()
                worker.join(timeout=3)
