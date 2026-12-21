import json
import threading
import unittest
from concurrent.futures import ThreadPoolExecutor
from urllib.request import Request, build_opener, ProxyHandler
from urllib.error import HTTPError
from eva_pairing import Pairing, lab_server


class PairingTests(unittest.TestCase):
    def test_expiry_attempt_cap_reissue_and_revoke(self):
        now = [0]
        p = Pairing(lambda: now[0])
        expired = p.issue_locally()
        now[0] = 120
        self.assertIsNone(p.claim(expired))
        exhausted = p.issue_locally()
        for _ in range(5):
            self.assertIsNone(p.claim("wrong"))
        self.assertIsNone(p.claim(exhausted))
        token = p.claim(p.issue_locally())
        self.assertTrue(p.authorized(token))
        now[0] += 900
        self.assertFalse(p.authorized(token))
        token = p.claim(p.issue_locally())
        p.revoke_locally()
        self.assertFalse(p.authorized(token))

    def test_local_http_only_and_pairing_race(self):
        p = Pairing()
        code = p.issue_locally()
        with lab_server(p) as server:
            thread = threading.Thread(target=server.serve_forever, daemon=True)
            thread.start()
            def send(path, body=None, **headers):
                opts = {"Content-Type":"application/json", **headers}
                req = Request(f"http://127.0.0.1:{server.server_port}"+path,
                              json.dumps(body).encode() if body else None, opts)
                try:
                    with build_opener(ProxyHandler({})).open(req, timeout=4) as r:
                        return r.status, json.load(r)
                except HTTPError as e:
                    with e:
                        return e.code, json.load(e)
            try:
                self.assertEqual(send("/pair/claim", {"code":code}, Origin="https://outside.invalid")[0], 403)
                self.assertEqual(send("/pair/claim", {"code":code}, Host="outside.invalid")[0], 403)
                self.assertEqual(send("/device/check")[0], 401)
                with ThreadPoolExecutor(max_workers=4) as pool:
                    replies = list(pool.map(lambda _: send("/pair/claim", {"code":code}), range(4)))
                self.assertEqual(sorted(status for status, _ in replies), [200, 401, 401, 401])
                token = next(data["token"] for status, data in replies if status == 200)
                self.assertEqual(send("/device/check", Authorization="Bearer "+token),
                                 (200, {"paired": True, "mode": "synthetic_lab"}))
                self.assertEqual(send("/api/state", Authorization="Bearer "+token)[0], 404)
            finally:
                server.shutdown()
                thread.join(timeout=3)


if __name__ == "__main__":
    unittest.main()
