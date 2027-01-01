"""Trusted controller for one metadata observation per explicit user decision."""
from contextlib import closing
from threading import RLock, Timer
import secrets
import time

from goal_host import Denied


class FileNoticeSession:
    """One local workspace session. Never accept paths, callbacks or events from a client."""

    def __init__(self, jobs, owner, *, clock=time.monotonic):
        self.jobs, self.owner, self.clock = jobs, owner, clock
        self.lock = RLock()
        self.pending = self.active = self.watch = self.timer = None

    def _scope(self, generation, file_id, digest):
        jobs, owner = self.jobs, self.owner
        with closing(jobs.db(True)) as db:
            version = jobs.epoch(db, owner)
        if version is None or owner in jobs.host.access_pending:
            raise Denied()
        project, gen, catalog = jobs.store.source_catalog(owner)
        if generation != gen or not any((f["fileId"], f["sha256"]) == (file_id, digest)
                                         for f in catalog["files"]):
            raise Denied()
        return (project, generation, file_id, digest, version)

    def preview(self, generation, file_id, digest):
        if any(type(s) is not str or not 0 < len(s) <= 128 for s in (generation, file_id, digest)):
            raise Denied()
        with self.lock, self.jobs.host.lock, self.jobs.store.lock:
            if self.active is not None:
                raise Denied()
            scope = self._scope(generation, file_id, digest)
            nonce = secrets.token_hex(24)
            self.pending = (nonce, self.clock()+60, scope)
            return dict(state="preview", nonce=nonce, generation=generation,
                        fileId=file_id, sha256=digest, mode="metadata", seconds=60)

    def decide(self, nonce, *, confirmed):
        with self.lock, self.jobs.host.lock, self.jobs.store.lock:
            if type(nonce) is not str or not self.pending or self.pending[0] != nonce:
                raise Denied()
            _, until, scope = self.pending
            self.pending = None
            if confirmed is not True:
                return dict(state="dismissed")
            if self.clock() >= until or self._scope(*scope[1:4]) != scope:
                raise Denied()
            token = secrets.token_hex(24)
            expected = (self.owner, self.owner, token, *scope[:4])
            def current(*binding):
                return self.active == token and binding[:-1] == expected
            def approve(mode, binding):
                return mode == "metadata" and self.clock() < until and current(*binding)
            self.active = token
            try:
                self.watch = self.jobs.enroll_file_notice(
                    *expected, mode="metadata", approved=approve, current=current,
                    subscribed=lambda binding, status: current(*binding),
                    enabled=lambda: self.active == token)
                if self.watch.epoch != scope[-1]:
                    raise Denied()
                # An abandoned preview must not pin native handles indefinitely.
                self.timer = Timer(60, self._expire, args=(token,))
                self.timer.daemon = True
                self.timer.start()
            except BaseException:
                self.close()
                raise
            return dict(state="enrolled", token=token)

    def _expire(self, token):
        with self.lock:
            if self.active == token and self.watch and not self.watch.captured:
                self.close()

    def _authorized(self, token):
        if type(token) is not str or token != self.active or not self.watch:
            raise Denied()
        return self.watch

    def check(self, token):
        with self.lock:
            watch = self._authorized(token)
            try:
                return watch.check_inbox() or dict(state="no_notice")
            except (PermissionError, Denied):
                self.close()
                raise
            finally:
                if watch.captured and watch.observer is not None:
                    watch.observer.close()

    def acknowledge(self, token, receipt):
        if type(receipt) is not str or not receipt:
            raise Denied()
        with self.lock:
            result = self._authorized(token).inbox_item(acknowledge=receipt)
            if not result:
                raise Denied()
            return result

    def revoke(self, token):
        with self.lock:
            self._authorized(token)
            self.close()
            return dict(state="revoked")

    def close(self):
        with self.lock:
            self.pending = self.active = None
            if self.timer is not None:
                self.timer.cancel()
                self.timer = None
            if self.watch is not None:
                self.watch.close()
                self.watch = None
