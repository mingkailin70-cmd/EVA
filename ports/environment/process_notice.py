"""Host-only bridge between an explicitly approved process and notice candidates."""
from datetime import datetime, timezone
import threading
import time

from ports.environment.process_lifecycle import ProcessObservation
from ports.event_notice import pending_notices


class ProcessNotice:
    """One approved watch; no background loop, delivery, persistent claim or PID scan.

    Host supplies a live authorization predicate for the entire immutable grant,
    and an explicit subscription predicate for the same watch and event status.
    A candidate is not a delivery receipt; host must recheck and atomically claim.
    """

    def __init__(self, owner, session, task, authorized, subscribed, *,
                 watch_id, source_revision, pid, started, seconds=60):
        if not callable(authorized) or not callable(subscribed):
            raise ValueError("invalid_process_notice_scope")
        self.binding = (owner, session, task, watch_id, source_revision, pid, started)
        self.authorized = authorized
        self.subscribed = subscribed
        self._lock = threading.RLock()
        self._closed = False
        self._terminal = None
        self._observation = ProcessObservation(
            owner, session, task, lambda *_: self._active(),
            watch_id=watch_id, source_revision=source_revision,
            pid=pid, started=started, seconds=seconds)

    def _active(self):
        try:
            return not self._closed and self.authorized(*self.binding) is True
        except Exception:
            return False

    def _check(self):
        if not self._active() or time.monotonic() >= self._observation.until:
            self.close()
            raise PermissionError("process_notice_scope_expired")

    def _permitted(self, watch_id, revision, status):
        if (watch_id, revision) != self.binding[3:5] or not self._active():
            return False
        try:
            subscribed = self.subscribed(*self.binding, status) is True
        except Exception:
            subscribed = False
        return subscribed and self._active()

    def poll(self, *, claimed=(), enabled=False):
        """Read only when enabled. Retain first final result inside the live scope."""
        with self._lock:
            self._check()
            if enabled is not True:
                return []
            if self._terminal is None:
                event = self._observation.observe()
                self._check()
                if event["status"] == "running":
                    return []
                # Final evidence already belongs to the pinned original OS handle.
                # Do not re-open a PID after it terminates or its identity is lost.
                self._observation.close()
                self._terminal = event
            return self.pending(claimed=claimed, enabled=True)

    def pending(self, *, now=None, claimed=(), enabled=False):
        """Recheck an already sealed event without another OS observation."""
        with self._lock:
            self._check()
            if enabled is not True or self._terminal is None:
                return []
            event = self._terminal
            notices = pending_notices(
                (event,), now=now or datetime.now(timezone.utc), claimed=claimed,
                enabled=True,
                authorized=lambda wid, rev: self._permitted(wid, rev, event["status"]))
            self._check()
            return notices

    def close(self):
        with self._lock:
            self._closed = True
            self._terminal = None
            self._observation.close()

    def __enter__(self):
        self._check()
        return self

    def __exit__(self, *_):
        self.close()
