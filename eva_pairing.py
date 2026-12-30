"""Loopback-only lab for an owner-approved phone pairing handshake.

No real account, network exposure, or EVA data is wired into this prototype.
"""
import hashlib
import json
import secrets
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer


class Pairing:
    def __init__(self, clock=time.monotonic):
        self.clock = clock
        # Host task-binding changes must use this same lock. The final read
        # can itself call authorized() or revoke_locally() on this thread.
        self.lock = threading.RLock()
        self.ticket = None
        self.token = None

    @staticmethod
    def digest(value):
        return hashlib.sha256(value.encode("ascii")).digest()

    def issue_locally(self):
        with self.lock:
            code = secrets.token_urlsafe(24)
            self.ticket = (self.digest(code), self.clock() + 120, 5)
            return code

    def claim(self, code):
        if not isinstance(code, str) or len(code) != 32 or not code.isascii():
            code = ""
        with self.lock:
            if not self.ticket:
                return None
            digest, deadline, tries = self.ticket
            if tries <= 0 or self.clock() >= deadline:
                self.ticket = None
                return None
            self.ticket = (digest, deadline, tries - 1)
            if not secrets.compare_digest(digest, self.digest(code)):
                return None
            self.ticket = None
            token = secrets.token_urlsafe(32)
            self.token = (self.digest(token), self.clock() + 900)
            return token

    def authorized(self, value):
        if not isinstance(value, str) or len(value) != 43 or not value.isascii():
            return False
        with self.lock:
            return bool(self.token and self.clock() < self.token[1]
                        and secrets.compare_digest(self.digest(value), self.token[0]))

    def revoke_locally(self):
        with self.lock:
            self.ticket = None
            self.token = None


def lab_server(pairing, *, resolve_task=None, result_offer=None):
    if result_offer is not None:
        from mobile_task_result import ResultOffer
        if type(result_offer) is not ResultOffer or not result_offer.bound_to(pairing, resolve_task):
            raise ValueError("result_binding")
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *_):
            pass

        def reply(self, status, result):
            body = json.dumps(result).encode("utf-8")
            self.send_response(status)
            self.send_header("Cache-Control", "no-store")
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def boundary(self):
            return (self.headers.get("Host") == f"127.0.0.1:{self.server.server_port}"
                    and not self.headers.get("Origin")
                    and self.headers.get("Sec-Fetch-Site") not in ("cross-site", "same-site"))

        def do_POST(self):
            if not self.boundary():
                return self.reply(403, {"error": "forbidden"})
            if self.path != "/pair/claim":
                return self.reply(404, {"error": "not_found"})
            size = self.headers.get("Content-Length", "")
            if (self.headers.get_content_type() != "application/json" or not size.isdigit()
                    or len(size) > 3 or not 0 < int(size) <= 512):
                return self.reply(400, {"error": "invalid_body"})
            try:
                self.connection.settimeout(2)
                data = json.loads(self.rfile.read(int(size)))
            except (ValueError, OSError):
                return self.reply(400, {"error": "invalid_body"})
            token = pairing.claim(data.get("code")) if isinstance(data, dict) else None
            if not token:
                return self.reply(401, {"error": "invalid_pairing"})
            return self.reply(200, {"token": token, "expires_in": 900})

        def do_GET(self):
            if not self.boundary():
                return self.reply(403, {"error": "forbidden"})
            if self.path != "/device/check" and not (self.path == "/device/task" and resolve_task is not None) and not (self.path == "/device/result" and result_offer is not None):
                return self.reply(404, {"error": "not_found"})
            scheme, _, token = self.headers.get("Authorization", "").partition(" ")
            if scheme != "Bearer" or not pairing.authorized(token):
                return self.reply(401, {"error": "unauthorized"})
            if self.path == "/device/result":
                # Trusted host owns the selection/delivery fence; no HTTP offer creation.
                self.connection.settimeout(2)
                with pairing.lock:
                    if not pairing.authorized(token):
                        return self.reply(401, {"error": "unauthorized"})
                    summary = result_offer.take(token)
                    if not pairing.authorized(token):
                        return self.reply(401, {"error": "unauthorized"})
                    if summary is None:
                        return self.reply(404, {"error": "not_found"})
                    return self.reply(200, summary)
            if self.path == "/device/task":
                # 默认关闭；仅允许实验宿主提供已授权的任务回执。
                from mobile_task_view import read_paired_task
                self.connection.settimeout(2)
                return read_paired_task(pairing, token, resolve_task, deliver=self.reply)
            return self.reply(200, {"paired": True, "mode": "synthetic_lab"})
    return ThreadingHTTPServer(("127.0.0.1", 0), Handler)
