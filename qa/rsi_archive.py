"""P8 read-only failure archive for committed, aggregate development telemetry.

Repeat counts describe versions of a benchmark, not independent test cases.
No access to raw answers, user state, model workers, authorization or activation.
"""
import json
import re
import subprocess

from qa.local_regression import ROOT, digest, git

SUGGESTIONS = {
    "route_mismatch": "隔离比较工具选择前的意图判别，分别统计误触发和漏触发。",
    "draft_context_missing": "在改口和省略指代的变体上重放草稿承接，校验撤权与过期后拒绝复用。",
    "length_overrun": "对相同信息量的不同限字表达比较压缩策略，核对要点与否定条件。",
    "missing_required_terms": "对照要点缺失与同义改写，先人工区分评分误差与真实遗漏。",
    "passage_mismatch": "隔离核对检索候选与原文定位，区分未召回与引用偏差。",
}
NAME = re.compile(r"qa/evidence/routing-([a-f0-9]{7,64})-([0-9]+)\.json")


def check(ok):
    if not ok:
        raise ValueError("invalid or inconsistent development evidence")


def number(value):
    check(type(value) is int and 0 <= value <= 10**6)
    return value


def measure(errors, observed, planned):
    check(number(errors) <= number(observed) <= number(planned))
    return dict(failures=errors, observed=observed, planned=planned)


def extract(raw):
    data = json.loads(raw)
    rev = data["revision"]
    check(re.fullmatch("[0-9a-f]{64}", rev))
    sources = {v for k,v in data["source_sha256"].items() if k.endswith(".jsonl")}
    check(sources and all(re.fullmatch("[0-9a-f]{64}", s) for s in sources))
    r, p, limits = data["routes"], data["passage_checks"], data["length_controls"]
    trials = number(r["route_trials"])
    check(0 < trials == number(r["attempted"]))
    check(number(r["executed"]) == number(r["verified"]) == 0)
    check("entries_changed" not in data or number(data["entries_changed"]) == 0)
    checks = limits["checks"]
    check(len(checks) == number(limits["attempted"]) == len({number(x["id"]) for x in checks}))
    for x in checks:
        check(x["within"] is (number(x["chars"]) <= number(x["cap"])))
    metrics = {
        "route_mismatch": measure(trials-number(r["route_matches"]), trials, r["planned"]),
        "passage_mismatch": measure(number(p["attempted"])-number(p["exact_matches"]),
                                    p["attempted"], p["planned"]),
        "length_overrun": measure(sum(not x["within"] for x in checks), len(checks), limits["planned"]),
        "missing_required_terms": measure(sum(number(x["missing_terms"]) > 0 for x in checks),
                                          len(checks), limits["planned"]),
    }
    if "conversation_checks" in data:
        c = data["conversation_checks"]
        ids = c["missing_context_ids"]
        check(len(ids) == len(set(ids)) and all(1 <= number(i) <= r["planned"] for i in ids))
        metrics["draft_context_missing"] = measure(len(ids), c["draft_observed"], c["draft_required"])
    return dict(revision=rev, source_digest=digest(raw), metrics=metrics), sources


def archive(snapshots):
    versions, owners = {}, {}
    for raw in snapshots:
        record, sources = extract(raw)
        rev = record["revision"]
        for source in sources:
            check(owners.setdefault(source, rev) == rev)
        versions.setdefault(rev, {})[record["source_digest"]] = (record, sources)
    check(versions)
    records = []
    for rev, snapshots_by_hash in sorted(versions.items()):
        # Prefix snapshots are cumulative. Never count a failed prefix twice
        # or let an unrelated rerun silently replace a failed window.
        ordered = sorted(snapshots_by_hash.values(), key=lambda x:len(x[1]))
        for (prev,a), (nxt,b) in zip(ordered, ordered[1:]):
            check(a < b)
            for key, old in prev["metrics"].items():
                cur = nxt["metrics"][key]
                check(old["planned"] == cur["planned"] and
                      0 <= cur["failures"]-old["failures"] <= cur["observed"]-old["observed"])
        current = ordered[-1][0]
        current["superseded"] = [item["source_digest"] for item,_ in ordered[:-1]]
        records.append(current)
    issues = {}
    for key, advice in SUGGESTIONS.items():
        values = [r["metrics"][key] for r in records if key in r["metrics"]]
        affected = sum(v["failures"] > 0 for v in values)
        issues[key] = dict(affected_versions=affected, measured_versions=sum(v["observed"]>0 for v in values),
                           failed_observations=sum(v["failures"] for v in values),
                           observations=sum(v["observed"] for v in values),
                           proposed_experiment=advice if affected >= 2 else None)
    return dict(scope="development_aggregate_only", activation_allowed=False, release_evidence=False,
                interpretation="各版本可能复用相同题目。失败类别可重叠，缺测不计通过，建议需隔离重放和独立验收。",
                versions=records, issues=issues)


def build():
    commit = git("rev-parse","HEAD")
    files = git("ls-tree","-r","--name-only",commit,"--","qa/evidence").splitlines()
    snapshots = []
    for name in files:
        match = NAME.fullmatch(name)
        if match:
            raw = subprocess.check_output(["git","show",commit+":"+name], cwd=ROOT, timeout=8)
            doc = json.loads(raw)
            check(doc["revision"].startswith(match[1]) and doc["routes"]["route_trials"] == int(match[2]))
            snapshots.append(raw)
    return archive(snapshots)


if __name__ == "__main__":
    print(json.dumps(build(), ensure_ascii=False, indent=2))
