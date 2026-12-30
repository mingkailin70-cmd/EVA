import json
import threading
import unittest
from urllib.request import Request, build_opener, ProxyHandler
from urllib.error import HTTPError
from eva_pairing import Pairing, lab_server
from mobile_task_view import TaskReceipt, project_task, read_paired_task


class MobileTaskTests(unittest.TestCase):
    def test_projection_and_scope(self):
        result = {"state": "read_only", "writes": 0, "observations": [{"private": "secret"}],
                  "token": "secret", "note": "private path"}
        receipt = TaskReceipt("session1", "run1", result)
        self.assertEqual(project_task(receipt, session="session1", run_id="run1"),
                         {"runId": "run1", "status": "finished_read_only"})
        self.assertIsNone(project_task(receipt, session="session2", run_id="run1"))
        self.assertIsNone(project_task(receipt, session="session1", run_id="run2"))
        result["writes"] = 1
        self.assertEqual(project_task(receipt, session="session1", run_id="run1")["status"],
                         "verify_required")
        result["state"] = "unrecognized"
        self.assertEqual(project_task(receipt, session="session1", run_id="run1")["status"],
                         "unknown")

    def test_unavailable_resolver_and_default_disabled(self):
        p = Pairing()
        token = p.claim(p.issue_locally())
        def unavailable(_):
            raise RuntimeError("private detail")
        self.assertEqual(read_paired_task(p, token, unavailable),
                         (503, {"error": "unavailable"}))
        with lab_server(p) as server:
            thread = threading.Thread(target=server.serve_forever, daemon=True)
            thread.start()
            try:
                request = Request(f"http://127.0.0.1:{server.server_port}/device/task",
                                  headers={"Authorization": "Bearer " + token})
                with self.assertRaises(HTTPError) as raised:
                    build_opener(ProxyHandler({})).open(request, timeout=3)
                with raised.exception as exc:
                    self.assertEqual(exc.code, 404)
            finally:
                server.shutdown()
                thread.join(timeout=3)

    def test_pair_revoke_during_read(self):
        p = Pairing()
        token = p.claim(p.issue_locally())
        def resolve(_):
            p.revoke_locally()
            return ("s", "r", TaskReceipt("s", "r", {"state": "running"}))
        self.assertEqual(read_paired_task(p, token, resolve), (401, {"error": "unauthorized"}))

    def test_final_binding_and_current_status(self):
        p = Pairing()
        token = p.claim(p.issue_locally())
        def selection(session, run, state="running"):
            return session, run, TaskReceipt(session, run, {"state": state})
        first = selection("s", "r")
        for changed in (None, selection("other", "r"), selection("s", "another")):
            reads = iter((first, changed))
            self.assertEqual(read_paired_task(p, token, lambda _: next(reads)),
                             (404, {"error": "not_found"}))
        reads = iter((first, selection("s", "r", "cancelled")))
        self.assertEqual(read_paired_task(p, token, lambda _: next(reads)),
                         (200, {"runId": "r", "status": "cancelled"}))

    def test_paired_fixture_http(self):
        now = [0]
        p = Pairing(lambda: now[0])
        token = p.claim(p.issue_locally())
        result = {"state": "running", "observations": ["private"]}
        def resolve(current):
            if current != token:  # synthetic host's fixed authorized binding
                return None
            return ("s", "r", TaskReceipt("s", "r", result))
        with lab_server(p, resolve_task=resolve) as server:
            thread = threading.Thread(target=server.serve_forever, daemon=True)
            thread.start()
            def get(current=None, path="/device/task", **headers):
                if current:
                    headers["Authorization"] = "Bearer " + current
                req = Request(f"http://127.0.0.1:{server.server_port}"+path, headers=headers)
                try:
                    with build_opener(ProxyHandler({})).open(req, timeout=4) as response:
                        self.assertEqual(response.headers["Cache-Control"], "no-store")
                        return response.status, json.load(response)
                except HTTPError as exc:
                    with exc:
                        return exc.code, json.load(exc)
            try:
                self.assertEqual(get()[0], 401)
                self.assertEqual(get(token, Origin="https://outside.invalid")[0], 403)
                self.assertEqual(get(token), (200, {"runId": "r", "status": "running"}))
                result.update(state="await_confirmation", proposal={"token": "hidden"})
                self.assertEqual(get(token), (200, {"runId": "r", "status": "await_confirmation"}))
                result.update(state="read_only", writes=0)
                self.assertEqual(get(token), (200, {"runId": "r", "status": "finished_read_only"}))
                self.assertEqual(get(token, "/device/task?run=other")[0], 404)
                replacement = p.claim(p.issue_locally())
                self.assertEqual(get(token)[0], 401)
                self.assertEqual(get(replacement)[0], 404)
                now[0] = 900
                self.assertEqual(get(replacement)[0], 401)
            finally:
                server.shutdown()
                thread.join(timeout=3)


if __name__ == "__main__":
    unittest.main()
