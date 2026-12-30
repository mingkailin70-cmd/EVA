"""One-shot host-only projection of a locally approved read-only task summary."""
import secrets
from threading import Lock
from weakref import ref

from mobile_task_view import project_task


def _finished(selection):
    if type(selection) is not tuple or len(selection) != 3:
        return False
    session, run_id, receipt = selection
    view = project_task(receipt, session=session, run_id=run_id)
    return view is not None and view["status"] == "finished_read_only"


def _same(a, b):
    return _finished(b) and a[:2] == b[:2] and a[2] is b[2]


class ResultOffer:
    """Trusted host only; no route, store, or automatic extraction of task data."""

    def __init__(self, pairing, token, resolve, summary, confirm_local, seconds=60):
        if (type(summary) is not str or not summary.strip()
                or len(summary.encode("utf-8")) > 1024
                or any(ord(c) < 32 and c != "\n" for c in summary)
                or type(seconds) is not int or not 1 <= seconds <= 60
                or not callable(confirm_local)):
            raise PermissionError("invalid_summary_offer")
        self._lock = Lock()
        self._offer = None
        self._pairing = pairing
        self._resolve = resolve
        deadline = pairing.clock() + seconds
        try:
            if not pairing.authorized(token):
                raise PermissionError("device_unauthorized")
            selection = resolve(token)
            if not _finished(selection) or not pairing.authorized(token):
                raise PermissionError("task_not_read_only")
            session, run_id, _ = selection
            # Host must display exact summary, device and task, and verify owner consent.
            # A per-pairing fingerprint identifies the recipient without
            # handing the approval UI a reusable bearer credential.
            recipient = pairing.digest(token).hex()[:16]
            if confirm_local(session, run_id, summary, recipient) is not True:
                raise PermissionError("summary_not_approved")
            if (not pairing.authorized(token) or pairing.clock() >= deadline
                    or not _same(selection, resolve(token))
                    or not pairing.authorized(token)):
                raise PermissionError("offer_expired")
            self._offer = (pairing.digest(token), session, run_id, ref(selection[2]), summary, deadline)
        except Exception:
            self.clear()
            raise PermissionError("summary_unavailable") from None

    def bound_to(self, pairing, resolve):
        return self._pairing is pairing and self._resolve is resolve

    def clear(self):
        with self._lock:
            self._offer = None

    def take(self, token):
        """Consumes once even on failure. Host must fence actual response delivery."""
        with self._lock:
            offer, self._offer = self._offer, None
        if offer is None:
            return None
        digest, session, run_id, receipt_ref, summary, deadline = offer
        try:
            if (not self._pairing.authorized(token)
                    or not secrets.compare_digest(digest, self._pairing.digest(token))
                    or self._pairing.clock() >= deadline
                    or not _same((session, run_id, receipt_ref()), self._resolve(token))
                    or not self._pairing.authorized(token)
                    or self._pairing.clock() >= deadline):
                return None
            return {"runId": run_id, "status": "finished_read_only",
                    "approvedSummary": summary}
        except Exception:
            return None
