"""Version-scoped QA checkpoints. A turn never inherits another window's draft."""
from collections import defaultdict
import json
from pathlib import Path
from uuid import uuid4

from qa.dialogue_matrix import Matrix
from qa import window_metrics
from qa.eva_metrics import route_manifest, summarize
from qa.native_chat_batch import FOLLOWUPS, DEV_TURNS, length_summary, EXPECTED_SCOPES
from qa.passage_checks import PassageChecks

SCOPE = "synthetic-development"


def completed(suite, revision, paths, *, attempts=None):
    groups = defaultdict(list)
    for index,(owner,_,_) in enumerate(suite,1):
        groups[owner].append(index)
    selected = {}
    for path in sorted(paths):
        lines = path.read_text("utf8").splitlines()
        if not lines or json.loads(lines[0]) != dict(revision=revision,scope=SCOPE):
            raise ValueError("development evidence mismatch")
        rows = {}
        for line in lines[1:]:
            row = json.loads(line)
            if "id" not in row:
                continue
            key = row["id"]
            if type(key) is not int or not 1<=key<=len(suite) or key in rows:
                raise ValueError("invalid turn id")
            _,question,expected = suite[key-1]
            if row["status"]=="done" and (row["q"]!=question or row["expected"]!=expected):
                raise ValueError("development scenario changed")
            if row["status"] not in ("done","error"):
                raise ValueError("invalid status")
            rows[key] = row
        if attempts is not None:
            attempts.extend(rows.values())
        for ids in groups.values():
            if all(i in rows and rows[i]["status"]=="done" for i in ids):
                if any(i in selected for i in ids):
                    raise ValueError("duplicate group")
                # A completed wrong route must remain a failure, never retest it to improve the score.
                selected.update((i,rows[i]) for i in ids)
    return selected


def route_history(suite, attempts, selected):
    """Count every observation, including partial groups. File names are unordered UUIDs."""
    routes = [r for r in attempts if r["id"] <= len(suite)]
    observed = {r["id"] for r in routes}
    failed = set()
    errors = mismatches = 0
    for row in routes:
        key = row["id"]
        if row["status"] != "done":
            errors += 1
        elif ("actual" not in row or row["actual"] != suite[key-1][2]
              or row.get("diagnostics", {}).get("failure") or row.get("error")
              or row.get("entries_changed")):
            mismatches += 1
        else:
            continue
        failed.add(key)
    complete = observed.intersection(selected)
    return dict(planned=len(suite), recorded_attempts=len(routes), distinct_turns=len(observed),
                repeated_attempts=len(routes)-len(observed), errors=errors, mismatches=mismatches,
                incomplete_turns=sorted(observed-complete), failed_turns=sorted(failed),
                complete_without_observed_failure=len(complete-failed),
                mixed_output=window_metrics.mixed_counts(routes))


def plan(directory, revision, *, attempts=None):
    directory = Path(directory)
    selected = completed(DEV_TURNS,revision,directory.glob("*.jsonl"),attempts=attempts)
    matrix = Matrix(directory/"dialogue.json")
    return selected,matrix


def date_summary(selected):
    results = {i:selected[i].get("date_audit") for i in EXPECTED_SCOPES if i in selected}
    return dict(planned=len(EXPECTED_SCOPES),completed=len(results),
                matched=sum(v=="matched" for v in results.values()),
                failed_ids=[i for i,v in results.items() if v!="matched"],
                missing_ids=[i for i in EXPECTED_SCOPES if i not in results])


def summary(directory,revision):
    attempts = []
    selected,matrix = plan(directory,revision,attempts=attempts)
    checks=PassageChecks(directory,revision).summary()
    routes=[row for i,row in selected.items() if i<=len(FOLLOWUPS)]
    return dict(revision=revision, passage_checks=checks,length_controls=length_summary(selected),
                date_checks=date_summary(selected),
                followup_stats=window_metrics.routing(routes),
                followup_history=route_history(FOLLOWUPS,attempts,selected),
                dialogue_stats=window_metrics.dialogue(matrix),
                complete_groups_only=summarize(route_manifest(FOLLOWUPS),routes),
                dialogue=matrix.summary(), finished=not checks["missing"] and len(selected)==len(DEV_TURNS) and
                matrix.remaining==0)


def run(directory,revision):
    from contextlib import redirect_stdout
    import tempfile
    from qa.native_chat_batch import batch
    directory = Path(directory)
    selected,matrix = plan(directory,revision)
    checks=PassageChecks(directory,revision)
    if not checks.summary()["missing"] and len(selected)==len(DEV_TURNS) and matrix.remaining==0:
        return
    directory.mkdir(parents=True,exist_ok=True)
    with (directory/(uuid4().hex+".jsonl")).open("x",encoding="utf8") as log, \
         redirect_stdout(log), tempfile.TemporaryDirectory() as tmp:
        print(json.dumps(dict(revision=revision,scope=SCOPE)),flush=True)
        batch(Path(tmp),followups=len(selected)<len(DEV_TURNS),matrix=matrix,skip=frozenset(selected),passages=checks)
