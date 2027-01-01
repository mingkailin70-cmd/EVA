"""Read-only queue snapshot. No dispatch, reservation, quality score or admission."""
from contextlib import redirect_stdout
import hashlib
import io
import json
import re
import subprocess

from qa import model_window as host, p7_report, p7_window as p7
from qa.model_window import require

REVISION = "16f313874fac20575c330258e6dceb32a9b06d873cc9a790bf16181122fe307f"
EVIDENCE = host.TREE / "qa/evidence"


def _read(path):
    require(path.resolve(strict=True) == path and path.is_file(), "redirected checkpoint")
    return path.read_bytes()


def _reference(name, digest):
    raw = _read(EVIDENCE / name)
    require(hashlib.sha256(raw).hexdigest() == digest, "baseline changed")
    data = json.loads(raw)
    require(data["matrix"] == p7.DIGEST, "baseline matrix mismatch")
    return data


def _configuration(path, groups, anchor, *, active):
    raw = _read(path)
    rows = raw.splitlines(keepends=True)
    first = sum(w["attempts"] for w in anchor["windows"])
    require(hashlib.sha256(b"".join(rows[:first])).hexdigest() == anchor["sha256"],
            "missing or changed checkpoint prefix")
    require(active or len(rows) == first, "historical ledger changed")
    windows = set()
    for line in rows:
        row = json.loads(line)
        require(isinstance(row, dict) and re.fullmatch(r"pilot-[0-9a-f]{16}", row["window"]),
                "invalid checkpoint window")
        windows.add(row["window"])
        m = row["metrics"]
        require(isinstance(row["reply"], str) and (m["usable"] or row["reply"] == ""),
                "unexpected reply on failure")
        if active:
            require(m == {"timeout": True, "usable": False} or (
                m["transport"] == "polystrata_gen" and m["effort"] == "off"
                and m["temperature"] is None and m["stream_complete"] is True
                and m["finish_reason"] in ("length", "stop") and type(m["empty"]) is bool
                and m["usable"] is (m["finish_reason"] == "stop" and not m["empty"])
                and "timeout" not in m), "invalid native result")
    for window in windows:
        summary = path.parent / window / "summary.json"
        require(summary.resolve(strict=True) == summary, "redirected window metadata")
    report = p7_report.summarize(path, groups)
    require(report["model"] == anchor["model"] and report["configuration"] == anchor["configuration"],
            "unexpected configuration")
    pending = list(p7.pending(groups, path))
    require(_read(path) == raw, "ledger changed while inspecting")
    remaining = sum(len(group["turns"]) - len(replies) for group, replies in pending)
    failed = {reason:sum(lane[reason] for lane in report["lanes"].values())
              for reason in ("timeout", "length", "empty", "other_failure")}
    return dict(model=report["model"], configuration=report["configuration"], sha256=report["sha256"],
                attempts=len(rows), failed=failed, usable=len(rows)-sum(failed.values()),
                pending_groups=len(pending), pending_turns=remaining,
                skipped_after_failure=sum(len(g["turns"]) for g in groups)-len(rows)-remaining,
                state="historical" if not active else "pending" if pending else "exhausted",
                cursor=dict(group=pending[0][0]["id"], turn=len(pending[0][1])) if active and pending else None)


# Only the completed, reviewed capture may be inspected across runner revisions.
# No code from the historical tree is executed or imported.
CAPTURE = "3a72d05ebc9a142753b1d56e153316e488018553fae6ab80fc4f14a82ef1d7c4"
FINAL_QWEN = "8a28a93fab18e1617ce8c95896c3a3648ceadf4512749b3498c7103cb0da4c24"


def _capture_source(name):
    return subprocess.check_output(["git", "show", CAPTURE+":"+name], cwd=host.TREE, timeout=8)


def completed_groups():
    raw = _read(p7.MATRIX)
    require(hashlib.sha256(raw).hexdigest() == p7.DIGEST, "matrix changed")
    manifest = json.loads(raw)
    for name, expected in manifest["source_sha256"].items():
        if name == "qa/model_window.py":
            expected = "a720c7ebaf60a4948eea0bae95c10b60e351da72c89fc0bed9e3b556a2962943"
        require(hashlib.sha256(_capture_source(name)).hexdigest() == expected, "capture source mismatch")
    return manifest["groups"]


def _verify_completed(report):
    require(report["sha256"] == FINAL_QWEN and report["attempts"] == 43
            and report["state"] == "exhausted" and not report["pending_turns"]
            and not report["pending_groups"] and report["cursor"] is None,
            "incomplete or changed frozen Qwen ledger")
    config = hashlib.sha256(p7.DIGEST.encode())
    for name in ("qa/p7_dialog.py","qa/sse_telemetry.py","qa/p7_window.py",
                 "qa/p7_qwen.py","qa/decode_metrics.py","engine.py"):
        config.update(_capture_source(name))
    require(config.hexdigest() == report["configuration"], "capture configuration mismatch")


def _inventory(*, completed_only=False):
    history = _reference("p7-telemetry-46204ee.json",
                         "c0d77b8369e7374f1742ee41855143df69fc0e61acbcc9496d9f713b71b84ad0")
    native = _reference("qwen-3fc5789-01.json",
                        "ce485ae1350f3c62472e93ad221f81121b96e702b5a812fcc50d08805936e640")
    root = p7.LAB / "results"
    anchors = {root / f"{a['model']}-512-{a['configuration']}.jsonl": a
               for a in [*history["configurations"], native]}
    current = root / f"qwen-512-{native['configuration']}.jsonl"
    if not completed_only:
        require(p7.matrix_path("qwen") == current, "configuration inventory changed; review required")
    require(current in anchors and set(root.glob("*-512-*.jsonl")) == set(anchors),
            "configuration inventory changed; review required")
    groups = completed_groups() if completed_only else p7.frozen()
    reports = [_configuration(path, groups, anchor, active=path == current)
               for path, anchor in anchors.items()]
    if completed_only:
        _verify_completed(next(r for r in reports if r["model"] == "qwen"))
    return reports


def _development():
    # Same implementation as --inspect-development, under the single outer lock.
    # A nested CLI call would try to acquire that lock twice.
    output = io.StringIO()
    with redirect_stdout(output):
        host.development(REVISION, inspect_only=True)
    status = json.loads(output.getvalue())
    batch = status["batch"]
    done, failed, remaining = (batch[k] for k in ("done", "failed", "remaining"))
    require(status["revision"] == REVISION and type(status["finished"]) is bool
            and all(type(n) is int and n >= 0 for n in (done, failed, remaining))
            and done + failed + remaining == batch["selected"] == 31 and done >= 16
            and status["dialogue"]["terminal_failures"] == failed
            and status["dialogue"]["remaining"] == remaining
            and status["finished"] == (remaining == 0), "invalid development checkpoint")
    return dict(revision=REVISION, done=done, failed=failed, remaining=remaining,
                failed_attempts=status["dialogue"]["failed_attempts"])


def inspect_queue():
    with host.exclusive(host.TREE / "state/qa-model-window.lock"):
        reports = _inventory(completed_only=True)
        development = _development()
        native, = (r for r in reports if r["state"] != "historical")
        order = []
        if native["cursor"]:
            order.append(dict(stage="P7", model="qwen", configuration=native["configuration"],
                              matrix=p7.DIGEST, tokens=512, **native["cursor"]))
        if development["remaining"]:
            order.append(dict(stage="P0/P1", revision=REVISION))
        return dict(read_only=True, semantic_scoring=False, matrix=p7.DIGEST,
                    configurations=reports, development=development, order=order)


if __name__ == "__main__":
    try:
        print(json.dumps(inspect_queue(), indent=2))
    except Exception:
        raise SystemExit("Queue unavailable: lock busy or checkpoint verification failed") from None
