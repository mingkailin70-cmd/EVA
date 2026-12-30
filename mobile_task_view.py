"""Project a host-authorized task receipt for a paired read-only client.

This is not a grant issuer or a session store. The host must resolve the
current device token to exactly one authorized session/run, then supply that
run's actual receipt. Never query the global task DB from this module.
"""
from dataclasses import dataclass
import re

_ID = re.compile(r"[A-Za-z0-9_-]{1,64}")
_STATES = {
    "running": "running",
    "stopping": "stopping",
    "cancelled": "cancelled",
    "read_only": "finished_read_only",
    "read_incomplete": "incomplete",
    "await_confirmation": "await_confirmation",
    "clarification_required": "clarification_required",
    "busy": "unavailable",
    "budget_exhausted": "incomplete",
    "rejected": "rejected",
    "not_authorized": "unavailable",
    "verify_required": "verify_required",
}


@dataclass(frozen=True)
class TaskReceipt:
    """Trusted host adapter boundary, not a payload accepted from the phone."""
    session: str
    run_id: str
    result: dict


def project_task(receipt, *, session, run_id):
    """Return only a scoped status, not raw observations, paths or tokens."""
    if (not isinstance(receipt, TaskReceipt)
            or not isinstance(session, str) or not _ID.fullmatch(session)
            or not isinstance(run_id, str) or not _ID.fullmatch(run_id)
            or receipt.session != session or receipt.run_id != run_id
            or type(receipt.result) is not dict):
        return None
    state = receipt.result.get("state")
    if not isinstance(state, str) or state not in _STATES:
        return {"runId": run_id, "status": "unknown"}
    # 只展示宿主明确记录的状态；缺少写入证据不推断任务已执行。
    status = _STATES[state]
    if state == "read_only" and (type(receipt.result.get("writes")) is not int
                                 or receipt.result["writes"] != 0):
        status = "verify_required"
    return {"runId": run_id, "status": status}


def read_paired_task(pairing, token, resolve, *, deliver=None):
    """resolve(token) returns (session, run_id, TaskReceipt) or None.

    resolve is provided by the existing host's authorization/session layer.
    The resolver must be local, bounded and repeatable. Host binding changes
    must share pairing.lock with final validation and response delivery.
    Without deliver this returns a snapshot only, not permission to send it later.
    """
    if deliver is None:
        deliver = lambda status, data: (status, data)
    if not pairing.authorized(token):
        return deliver(401, {"error": "unauthorized"})
    try:
        selection = resolve(token)
    except Exception:
        return deliver(503, {"error": "unavailable"})
    if not pairing.authorized(token):
        return deliver(401, {"error": "unauthorized"})
    if type(selection) is not tuple or len(selection) != 3:
        return deliver(404, {"error": "not_found"})
    session, run_id, receipt = selection
    if project_task(receipt, session=session, run_id=run_id) is None:
        return deliver(404, {"error": "not_found"})
    with pairing.lock:
        if not pairing.authorized(token):
            return deliver(401, {"error": "unauthorized"})
        try:
            current = resolve(token)
        except Exception:
            return deliver(503, {"error": "unavailable"})
        if not pairing.authorized(token):
            return deliver(401, {"error": "unauthorized"})
        if type(current) is not tuple or len(current) != 3 or current[:2] != (session, run_id):
            return deliver(404, {"error": "not_found"})
        view = project_task(current[2], session=session, run_id=run_id)
        if view is None:
            return deliver(404, {"error": "not_found"})
        return deliver(200, view)
