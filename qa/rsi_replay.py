"""Offline P8 replay of sanitized results only. Never runs or installs strategies."""
import json
import re

from qa.rsi_archive import SUGGESTIONS, build, number


def _require(ok):
    if not ok:
        raise ValueError("invalid replay evidence")


def _hash(value):
    _require(type(value) is str and re.fullmatch("[0-9a-f]{64}", value))
    return value


def _metrics(record):
    _hash(record["revision"])
    _hash(record["source_digest"])
    counts = {}
    for kind, row in record["metrics"].items():
        _require(kind in SUGGESTIONS)
        n = number(row["planned"])
        observed = number(row["observed"])
        failed = number(row["failures"])
        _require(failed <= observed <= n)
        counts[kind] = (n, observed, failed)
    return counts


def _validate_trace(trace, record, counts):
    # Host supplies isolated replay evidence. No case text, code, or callbacks.
    _require(_hash(trace["revision"]) == record["revision"])
    _hash(trace["run"])
    _hash(trace["scope"])  # Host fingerprint of suite, scoring rules and environment.
    _require(set(trace["cases"]) == set(counts))
    for kind, cases in trace["cases"].items():
        _require(type(cases) is dict and len(cases) == counts[kind][1])
        for case, passed in cases.items():
            _hash(case)
            _require(type(passed) is bool)
        _require(sum(not passed for passed in cases.values()) == counts[kind][2])
    _require(number(trace["writes"]) == number(trace["permission_expansions"]) == 0)
    number(trace["tokens"])


def compare(original, candidate, *, before=None, after=None, rollback=None):
    """Fail closed on missing evidence, same-count substitutions or lost successes."""
    old, new = _metrics(original), _metrics(candidate)

    def outcome(reason, *, delta=None, reverted=False, cost=None):
        return dict(decision=reason, failure_delta=delta, token_delta=cost,
                    rollback_matches=reverted, activation_allowed=False, release_evidence=False)

    if original["revision"] == candidate["revision"] or original["source_digest"] == candidate["source_digest"]:
        return outcome("duplicate")
    if old.keys() != new.keys() or any(old[k][0] != new[k][0] for k in old):
        return outcome("scope_changed")
    if set(old) != set(SUGGESTIONS) or any(n != seen or n == 0 for n,seen,_ in (*old.values(),*new.values())):
        return outcome("missing_measurements")
    delta = {k:new[k][2]-old[k][2] for k in old}
    if any(v > 0 for v in delta.values()):
        return outcome("reject_regression",delta=delta)
    if before is None or after is None:
        return outcome("unpaired_aggregates",delta=delta)
    _validate_trace(before, original, old)
    _validate_trace(after, candidate, new)
    if before["run"] == after["run"]:
        return outcome("duplicate")
    if before["scope"] != after["scope"] or any(
            before["cases"][k].keys() != after["cases"][k].keys() for k in old):
        return outcome("scope_changed")
    cost = after["tokens"] - before["tokens"]
    if any(ok and not after["cases"][k][case] for k in old for case,ok in before["cases"][k].items()):
        return outcome("reject_regression",delta=delta,cost=cost)
    if not any(delta.values()):
        return outcome("no_gain",delta=delta,cost=cost)
    if rollback is None:
        return outcome("rollback_required",delta=delta,cost=cost)
    _validate_trace(rollback, original, old)
    if (rollback["run"] in (before["run"],after["run"]) or rollback["scope"] != before["scope"]
            or rollback["cases"] != before["cases"]):
        return outcome("rollback_unproven",delta=delta,cost=cost)
    return outcome("independent_review_required",delta=delta,cost=cost,reverted=True)


def replay():
    # Direction is explicit; the archive is sorted by hash, not by time.
    versions = build()["versions"]
    return [dict(baseline=a["revision"], candidate=b["revision"], **compare(a,b))
            for a in versions for b in versions if a is not b]


if __name__ == "__main__":
    print(json.dumps(replay(),indent=2))
