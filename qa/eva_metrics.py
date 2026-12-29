"""离线计分。按冻结题号和证据类型汇总，不把未执行、错路由或无核验计为成功。"""
import json
import math
from collections import Counter, defaultdict
from statistics import median


def latency(samples):
    values = sorted(samples)
    if not values:
        return {"n": 0}
    return {"n": len(values), "p50": median(values),
            "p95": values[math.ceil(.95*len(values))-1], "max": values[-1]}


def summarize(manifest, rows):
    groups = defaultdict(list)
    specs = {}
    for item in manifest:
        key = item["id"]
        if key in specs:
            raise ValueError("duplicate case")
        specs[key] = item
        groups[item["group"]].append(key)
    records = {}
    for row in rows:
        key = row["id"]
        if key not in specs or key in records:
            raise ValueError("unknown or repeated result")
        if row["status"] not in ("blocked","done","error"):
            raise ValueError("missing status")
        for k in ("first_ms","elapsed_ms"):
            v = row.get(k)
            if v is not None and (type(v) not in (int,float) or not math.isfinite(v) or v<0):
                raise ValueError("invalid duration")
        if row.get("verified") is True:
            if (row["status"]!="done" or not row.get("evidence") or
                specs[key].get("expected") and not row.get("executed")):
                raise ValueError("missing completion evidence")
        records[key] = row

    def score(keys):
        counts=Counter(planned=len(keys))
        first,elapsed=[],[]
        for key in keys:
            row=records.get(key)
            if row is None:
                counts["missing"]+=1
                continue
            counts[row["status"]]+=1
            if row["status"]=="blocked":
                continue
            counts["attempted"]+=1
            counts["executed"]+=int(row.get("executed") is True)
            counts["verified"]+=int(row.get("verified") is True)
            if "expected" in specs[key]:
                counts["route_trials"]+=1
                if (row["status"]=="done" and "actual" in row and not row.get("diagnostics",{}).get("failure")
                        and row["actual"]==specs[key]["expected"]):
                    counts["route_matches"]+=1
            if row["status"]=="done":
                if row.get("first_ms") is not None:
                    first.append(row["first_ms"])
                if row.get("elapsed_ms") is not None:
                    elapsed.append(row["elapsed_ms"])
        fields="planned missing blocked attempted done error route_trials route_matches executed verified"
        return {**{k:counts[k] for k in fields.split()},"first_ms":latency(first),"elapsed_ms":latency(elapsed)}
    return {"all":score(specs), "by_group":{k:score(ids) for k,ids in groups.items()}}


def route_manifest(cases):
    return [dict(id=i, group=expected or "direct", expected=expected)
            for i,(_,_,expected) in enumerate(cases,1)]


if __name__=="__main__":
    import sys
    from qa.eva_baseline import cases
    manifest=list(cases())
    rows=[json.loads(line) for line in sys.stdin if line.strip()]
    print(json.dumps(summarize(manifest,rows),ensure_ascii=False,indent=2))
