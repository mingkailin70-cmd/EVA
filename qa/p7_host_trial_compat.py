"""Minimal P7 host.jsonl adapter for qa.p7_host_trial (9c4173a).
Uses existing independent scorer, does not start or attach to a model.
"""
import argparse
from collections import Counter
import json
from pathlib import Path
from qa import p7_host_receipts as base

def normalize(groups, manifest, root):
    planned=base.specs(groups)
    by_group={(g["id"],i):key for key,(g,i,_,_) in planned.items()}
    model=manifest["actual_model"]
    base.need(model in ("qwen","neutrino-2"),"unsupported actual host model")
    base.need(manifest["matrix_sha256"]==base.MATRIX_SHA and manifest["configuration"],"matrix/config")
    revision=manifest["revision"]
    base.need(type(revision) is str and len(revision)==64 and all(c in "0123456789abcdef" for c in revision),
              "revision required")
    observed, calls, hashes, gaps={}, [], [], {}
    for rec in manifest["logs"]:
        path=(root/rec["file"]).resolve()
        base.need(path.is_relative_to(root.resolve()) and path.is_file(),"invalid path")
        raw=path.read_bytes()
        sha=base.digest(raw)
        base.need(sha==rec["sha256"] and sha not in hashes and raw.endswith(b"\n"),"invalid capture SHA")
        hashes.append(sha)
        lines=[json.loads(x) for x in raw.splitlines()]
        base.need(bool(lines),"empty capture")
        meta=lines[0]
        base.need(meta==dict(model=model,revision=revision,matrix=base.MATRIX_SHA,context=8192,limit=512),
                  "unexpected model/revision/config header")
        counts=Counter()
        for row in lines[1:]:
            key=(row["group"],row["turn"])
            base.need(type(key[1]) is int and key in by_group and row["model"]==model
                      and key[1]==counts[key[0]],"invalid host sequence")
            counts[key[0]]+=1
            suite,index=by_group[key]
            native_key=(suite,index)
            base.need(native_key not in observed,"duplicate host turn")
            g,i,q,expected=planned[native_key]
            base.need(row["expected"]==expected and row["transport"]=="synthetic"
                      and type(row["done"]) is bool and type(row["entries_changed"]) is bool
                      and type(row["executed"]) is bool and type(row["verified"]) is bool
                      and type(row["answer"]) is str and type(row["calls"]) is list,"host fields")
            # Exact public group/turn binds the request (host trial itself validates selector).
            # Call-level durations are backend-visible, not client latency or tool-only elapsed.
            for call in row["calls"]:
                base.need(call["model"]==model and call["outcome"] in ("stop","length","timeout","error"),
                          "invalid backend call")
                calls.append(dict(group=key[0],turn=key[1],outcome=call["outcome"],
                                  first_visible_ms=call.get("first_visible_ms"),
                                  elapsed_ms=call.get("elapsed_ms")))
            diagnostics={}
            if row.get("reminder_audit") is not None:
                diagnostics["failure"]=row["reminder_audit"]
            if row["entries_changed"]:
                diagnostics["failure"]="unexpected_write"
            date_audit=row.get("date_audit")
            fresh=row.get("fresh_card",True if date_audit=="matched" else None)
            base.need(fresh is None or type(fresh) is bool,"invalid freshness")
            for name in ("response_ms","receipt_elapsed_ms","elapsed_ms"):
                value=row.get(name)
                base.need(value is None or type(value) is int and value>=0,"invalid host latency")
            if row.get("receipt_error"):
                base.need(not row["verified"],"receipt failed but verified")
            if suite=="followups" and expected is not None and fresh is None and not diagnostics:
                gaps[native_key]="fresh_draft_token_not_logged"
            derived=dict(id=index,status="done" if row["done"] else "error",q=q,text=row["answer"],
                         expected=expected,actual=row["actual"],query=row.get("query"),
                         diagnostic_source="p7_host_trial",diagnostics=diagnostics,
                         entries_changed=row["entries_changed"],entry_delta=0 if not row["entries_changed"] else None,
                         date_audit=date_audit,fresh_card=fresh,draft_attached=row["attached"]=="draft",
                         executed=row["executed"],verified=row["verified"],evidence=row.get("evidence"),
                         client_first_ms=row.get("first_ms"),elapsed_ms=row.get("response_ms"),
                         receipt_elapsed_ms=row.get("receipt_elapsed_ms"))
            # In p7_host_trial elapsed includes host receipt verification. Do not conflate
            # with older native stdout's response-only elapsed_ms.
            derived["host_turn_elapsed_ms"]=row.get("elapsed_ms")
            observed[native_key]=(derived,sha)
        for group,n in counts.items():
            # The controller's own pending() requires complete groups.
            g=next(g for g in groups if g["id"]==group)
            base.need(n==len(g["turns"]),"interrupted host group; review separately")
    return observed,calls,hashes,gaps

def report(groups, observed, calls, gaps, review):
    result=base.grade(groups,observed,review)
    manual={(x["suite"],x["native_index"]):x for x in review.get("turns",[])}
    for row in result["turns"]:
        key=(row["suite"],row["native_index"])
        if key not in observed:
            continue
        native,_=observed[key]
        row["host_turn_elapsed_ms"]=native["host_turn_elapsed_ms"]
        if key in gaps:
            row["missing_host_evidence"]=gaps[key]
            # Preserve real failures. Otherwise the missing freshness is a coverage limitation,
            # not an actual model failure or an inferred pass.
            judgment=manual.get(key)
            if (judgment is None or judgment["semantic_pass"] and judgment["parameter_pass"]) and row["route_match"] and native["entries_changed"] is False and (
                native["draft_attached"] or row["turn"]==0) and not native["diagnostics"] and (
                native["date_audit"] in (None,"matched")) and row.get("unsupported_completion") is not True:
                row["state"]="unreviewed_evidence"
    for group,g in result["groups"].items():
        rows=[r for r in result["turns"] if r["id"]==group]
        if any(r["state"]=="unreviewed_evidence" for r in rows) and not any(r["state"]=="failed" for r in rows):
            g["state"]="incomplete"
    result["strict_groups"]=sum(x["state"]=="pass" for x in result["groups"].values())
    result["counts"]["freshness_evidence_missing"]=len(gaps)
    result["timings"].update(host_turn_elapsed_ms=base.distribution(r.get("host_turn_elapsed_ms") for r in result["turns"]),
         backend_call_elapsed_ms=base.distribution(c["elapsed_ms"] for c in calls),
         backend_first_visible_ms=base.distribution(c["first_visible_ms"] for c in calls))
    result["backend_calls"]=dict(total=len(calls),outcomes=dict(Counter(c["outcome"] for c in calls)))
    result["caveats"]+=["host turn elapsed includes receipt verification; receipt-only timing uses measured rows only",
        "host trial transport is synthetic; no real public TLS", "missing draft freshness evidence cannot establish strict pass",
        "no old token replay rejection evidence or actual reminder write from followup suite"]
    return result

def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--matrix",type=Path,required=True)
    p.add_argument("--manifest",type=Path,required=True)
    p.add_argument("--review",type=Path)
    p.add_argument("--review-template",action="store_true")
    args=p.parse_args()
    groups=base.load_matrix(args.matrix)
    manifest=json.loads(args.manifest.read_bytes())
    observed,calls,hashes,gaps=normalize(groups,manifest,args.manifest.parent)
    if args.review_template:
        base.need(args.review is None,"choose template or review")
        print(json.dumps(dict(matrix_sha256=base.MATRIX_SHA,turns=[
            dict(suite=s,native_index=i,log_sha256=sha,reply_sha256=base.digest(row["text"].encode("utf8")),
                 semantic_pass=None,parameter_pass=None,false_completion=None)
            for (s,i),(row,sha) in observed.items()]),ensure_ascii=False,indent=2))
        return
    base.need(args.review is not None,"review required; use --review-template")
    result=report(groups,observed,calls,gaps,json.loads(args.review.read_bytes()))
    result.update(actual_model=manifest["actual_model"],configuration=manifest["configuration"],
                  revision=manifest["revision"],input_sha256=hashes,review_sha256=base.digest(args.review.read_bytes()))
    print(json.dumps(result,ensure_ascii=False,indent=2))

if __name__=="__main__": main()
