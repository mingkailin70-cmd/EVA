"""Offline development checks. Run with system python -B -m qa.local_regression.

Only the fixed synthetic suites below may execute. Prior evidence is compared,
never used in place of execution or for release acceptance.
"""
import argparse
import hashlib
import importlib.metadata
import json
import os
from pathlib import Path
import platform
import re
import shutil
import subprocess
import sys
import time
import uuid

ROOT = Path(__file__).resolve().parents[1]
DEV = ROOT.parent.parent / "runtime/eva/Scripts/python.exe"
OUT = ROOT / "state/local-regression"
SUITES = {
    "receipts": ("tests/test_claim_streaming.py", "chat_capabilities.py",
                 "reminder_preview.py", "agent_loop.py"),
    "length": ("tests/test_response_length.py", "response_length.py"),
    "weekly": ("tests/test_weekly_report_docx.py", "project_report.py", "local_projects.py",
               "project_port.py", "project_files.py", "server.py"),
    "edge": ("tests/test_report_card.py", "web/agent.html", "web/project-preview.js",
             "project_report.py", "project_files.py"),
    "planner": ("tests/test_agent_admission.py", "tests/test_tool_policy.py",
                "tests/test_review_recovery.py", "agent_loop.py", "tool_policy.py"),
    "reminders": ("tests/test_reminder_clock.py", "tests/test_reminder_preview.py",
                  "reminders.py", "desktop_alert.py", "reminder_preview.py", "life.py"),
    "memory": ("tests/test_memory_review.py", "session_memory.py", "memory_review.py",
               "profile_local.py", "memory_proposals.py", "life.py"),
    "comparison": ("tests/test_keyed_comparison_report.py", "keyed_comparison_report.py",
                   "local_projects.py", "project_files.py", "project_report.py",
                   "project_numeric_compare.py", "file_copy_port.py",
                   "tests/test_project_keyed_compare.py", "tests/test_docx_keyed_compare.py"),
    "source": ("tests/test_source_reapproval.py", "local_projects.py", "project_files.py"),
    "scheduler": ("tests/test_evaluation_dispatch.py", "tests/test_evaluation_queue.py",
                  "qa/evaluation_dispatch.py", "qa/evaluation_queue.py", "qa/model_window.py",
                  "qa/p7_window.py"),
    "workflow": ("tests/test_workflow.py", "release_plan.py"),
    "brief": ("tests/test_brief_recovery.py", "day_plan.py", "proactive.py", "life.py"),
    "inbox": ("tests/test_file_notice_outbox.py", "tests/test_process_notice_outbox.py",
              "index_jobs.py", "ports/event_notice.py", "ports/environment/file_notice_watch.py",
              "ports/environment/file_notice_session.py",
              "ports/environment/file_notice_outbox.py", "ports/environment/process_notice_outbox.py"),
    "workspace": ("tests/test_workspace_flows.py", "qa/verify_notice_workspace.py",
                  "qa/verify_chat_tools.py", "chat_project_adapter.py", "chat_web_adapter.py",
                  "qa/verify_scope_revision.py", "web/agent.js", "web/agent.html", "web/app.js",
                  "web/index.html", "server.py", "ports/environment/notice_actions.py",
                  "ports/environment/file_notice_session.py", "ports/environment/file_notice_outbox.py",
                  "chat_capabilities.py", "date_scope.py"),
    "scope": ("tests/test_chat_agenda.py", "tests/test_chat_capabilities.py",
              "chat_capabilities.py", "date_scope.py", "server.py"),
    "artifact": ("tests/test_evidence_version_review.py", "tests/test_png_ocr_evidence.py",
                 "tests/test_kb_excerpt_docx.py", "evidence_version_review.py", "kb_excerpt_copy.py"),
    "replay": ("tests/test_rsi_archive.py", "tests/test_rsi_replay.py",
               "qa/rsi_archive.py", "qa/rsi_replay.py"),
    "node": ("tests/mobile-task-card.test.mjs", "web/mobile-task-card.mjs",
             "tests/reminder-ack.test.mjs", "web/app.js"),
}


def test_files(key):
    return [name for name in SUITES[key] if name.startswith("tests/")]


def select(changes):
    chosen = set()
    for name in changes:
        matches = {k for k, files in SUITES.items() if name in files}
        if not matches:
            return list(SUITES)
        chosen.update(matches)
    return [k for k in SUITES if not chosen or k in chosen]


def digest(data):
    return hashlib.sha256(data).hexdigest()


def git(*args):
    return subprocess.check_output(["git", *args], cwd=ROOT, stderr=subprocess.DEVNULL,
                                   timeout=15).decode("utf-8", "replace").strip("\n")


def fingerprint(scope, files, root=ROOT):
    hashes = {p: digest((root / p).read_bytes()) if (root / p).is_file() else None
              for p in sorted(files)}
    return digest(json.dumps([scope, hashes], sort_keys=True).encode())


def environment():
    versions = {}
    for package in ("python-docx", "lxml", "playwright"):
        try:
            versions[package] = importlib.metadata.version(package)
        except importlib.metadata.PackageNotFoundError:
            versions[package] = None
    for key, program in (("node", shutil.which("node")), ("dev", DEV)):
        try:
            version = subprocess.check_output([str(program), "--version"], timeout=5,
                                              stderr=subprocess.DEVNULL, text=True).strip()
            versions[key] = version if re.fullmatch(r"(Python |v)[0-9.]+", version) else None
        except (OSError, subprocess.SubprocessError):
            versions[key] = None
    return dict(os=platform.system(), release=platform.release(), python=platform.python_version(),
                dependencies=versions)


def failure_locations(data, command):
    # Only emit names present in the static test sources. Do not copy exception
    # messages, subtest parameters, paths from tracebacks or stdout into evidence.
    methods = set(re.findall(rb"(?m)^(?:FAIL|ERROR): (test_[A-Za-z0-9_]+) \(", data))
    if not methods:
        return []
    locations = []
    for key in SUITES:
        for name in test_files(key):
            if name not in command or not name.endswith(".py"):
                continue
            source = (ROOT / name).read_bytes()
            for lineno, line in enumerate(source.splitlines(), 1):
                match = re.match(rb"\s*(?:async )?def (test_[A-Za-z0-9_]+)\(", line)
                if match and match[1] in methods:
                    locations.append(f"{name}:{lineno}")
    return locations


def execute(command, timeout, node=False):
    start = time.monotonic()
    env = {k: v for k, v in os.environ.items() if not k.upper().startswith(
        ("EVA_", "PYTHON", "NODE_", "DEBUG", "PWDEBUG"))}
    code, count, skipped = None, 0, 0
    locations = []
    try:
        child = subprocess.Popen(command, cwd=ROOT, env=env, stdin=subprocess.DEVNULL,
                                 stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
        try:
            data = child.communicate(timeout=timeout)[0]
        except subprocess.TimeoutExpired:
            if os.name == "nt":
                try:
                    subprocess.run(["taskkill", "/PID", str(child.pid), "/T", "/F"],
                                   capture_output=True, timeout=5)
                except (OSError, subprocess.SubprocessError):
                    pass
            child.kill()
            child.wait(timeout=5)
            child.stdout.close()
            raise
        code = child.returncode
        if code and not node:
            locations = failure_locations(data, command)
        found = re.search(rb"(?m)^# tests (\d+)" if node else rb"(?m)^Ran (\d+) tests? in ", data)
        count = int(found[1]) if found else 0
        skip = re.search(rb"(?m)^# skipped (\d+)" if node else rb"skipped=(\d+)", data)
        skipped = int(skip[1]) if skip else 0
        if code and (b"ModuleNotFoundError" in data or b"Executable doesn't exist" in data):
            status = "missing_dependency"
        elif code or not count:
            status = "failed"
        elif skipped:
            status = "skipped"
        elif node:
            # TAP TODO and cancelled cases do not prove a passing check.
            totals = {name: re.findall(rb"(?m)^# "+name+rb" (\d+)\r?$", data)
                      for name in (b"tests", b"pass", b"fail", b"cancelled", b"skipped", b"todo")}
            passed = all(values == [str(count if name in (b"tests", b"pass") else 0).encode()]
                         for name, values in totals.items())
            status = "passed" if passed else "failed"
        elif (len(re.findall(rb"(?m)^Ran \d+ tests? in ", data)) != 1
              or not re.search(rb"(?m)^OK\r?$", data)
              or re.search(rb"(?m)^(?:FAILED|OK \()", data)):
            status = "failed"
        else:
            status = "passed"
    except subprocess.TimeoutExpired:
        status = "timeout"
    except FileNotFoundError:
        status = "missing_dependency"
    except OSError:
        status = "failed"
    return dict(status=status, exit_code=code, tests=count, skipped=skipped, failure_candidates=locations,
                elapsed_ms=round((time.monotonic()-start)*1000))


def snapshot():
    changes = sorted(set(git("diff", "--name-only", "--no-renames", "-z", "HEAD").split("\0") +
                         git("ls-files", "--others", "--exclude-standard", "-z").split("\0")) - {""})
    chosen = select(changes)
    known = {p for group in SUITES.values() for p in group} | {
        "qa/local_regression.py", "tests/test_local_regression.py"}
    meta = dict(commit=git("rev-parse", "HEAD"), change_count=len(changes),
                diff=fingerprint(changes, set(changes) & known), environment=environment(),
                suites=chosen, sample_version=fingerprint({}, [test for k in chosen for test in test_files(k)]),
                unknown_changes=bool(set(changes)-known))
    meta["key"] = fingerprint(meta, known)
    return meta


def comparable(previous, current):
    return (bool(current.get("key")) and not current["unknown_changes"]
            and previous.get("key") == current["key"] and previous.get("passed") is True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--timeout", type=int, default=90)
    args = parser.parse_args()
    if not 1 <= args.timeout <= 600:
        parser.error("timeout must be 1..600")
    report = snapshot()
    report["started_utc"] = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
    OUT.mkdir(parents=True, exist_ok=True)
    latest = OUT / "latest.json"
    try:
        old = json.loads(latest.read_bytes())
    except (OSError, ValueError):
        old = {}
    report["prior_comparable"] = isinstance(old, dict) and comparable(old, report)
    results = {}
    for key in report["suites"]:
        cases = test_files(key)
        if key == "node":
            command = ["node", "--test", "--test-reporter=tap", *cases]
        else:
            command = [str(DEV) if key == "receipts" else sys.executable, "-B", "-X", "utf8",
                       "-m", "unittest", *cases]
        results[key] = execute(command, args.timeout, key == "node")
    report["results"] = results
    report["stable"] = snapshot()["key"] == report["key"]
    report["passed"] = report["stable"] and all(r["status"] == "passed" for r in results.values())
    report["run"] = uuid.uuid4().hex
    data = json.dumps(report, sort_keys=True, indent=2)
    (OUT / (report["run"]+".json")).write_text(data, encoding="utf-8")
    latest.write_text(data, encoding="utf-8")
    print(json.dumps(dict(run=report["run"], stable=report["stable"], results=results)))
    return 0 if report["passed"] else 1


if __name__ == "__main__":
    sys.exit(main())
