"""P7 公开宿主开发矩阵离线接收器。不能自行运行模型或把提议计为执行。
输入仅限 qa.native_chat_batch 的专用 stdout 与独立人工判定；原日志不得混合 stderr。
"""
import argparse
from collections import Counter
import hashlib
import json
import math
from pathlib import Path

MATRIX_SHA = "059d5371f6b491449cf60aee83e192b54f1bcc2b666a1d91c657106c0e95d87e"
RUNNERS = {"qa.native_chat_batch --receipts": "receipts",
           "qa.native_chat_batch --followups": "followups"}
RECEIPTS = {"web.search": "synthetic_transport",
            "project.search_passages": "local_ntfs",
            "plan.review": "local_sqlite_preview"}

def digest(raw):
    return hashlib.sha256(raw).hexdigest()

def need(ok, msg):
    if not ok:
        raise ValueError(msg)

def load_matrix(path):
    raw = path.read_bytes()
    need(digest(raw) == MATRIX_SHA, "matrix mismatch")
    groups = []
    for group in json.loads(raw)["groups"]:
        runner = group["runner"]
        if runner in RUNNERS and group.get("fixture"):
            groups.append(group)
    need(len(groups) == 12 and sum(len(g["turns"]) for g in groups) == 22, "wrong coverage")
    return groups

def specs(groups):
    out = {}
    for g in groups:
        for i, (index, q, expected) in enumerate(zip(g["native_indices"], g["turns"], g["expected"], strict=True)):
            key = (RUNNERS[g["runner"]], index)
            need(key not in out, "duplicate planned turn")
            out[key] = (g, i, q, expected)
    return out

def load_logs(manifest, root, planned):
    """只接受由调度宿主保存并计算 SHA256 的原生 stdout，不能用直连文字账本替代。"""
    observed, input_hashes, seen_indices = {}, [], set()
    need(manifest["matrix_sha256"] == MATRIX_SHA and manifest["configuration"], "wrong manifest")
    model = manifest["actual_model"]
    need(isinstance(model,str) and bool(model), "model missing")
    for rec in manifest["logs"]:
        suite = rec["suite"]
        need(suite in RUNNERS.values(), "unknown suite")
        path = (root/rec["file"]).resolve()
        need(path.is_relative_to(root.resolve()) and path.is_file(), "invalid log path")
        raw = path.read_bytes()
        sha = digest(raw)
        need(sha == rec["sha256"], "log digest mismatch")
        need(sha not in input_hashes, "duplicate input log")
        input_hashes.append(sha)
        lines = [json.loads(x) for x in raw.splitlines() if x.strip()]
        headers = [x for x in lines if "ready_s" in x and "model" in x]
        need(len(headers)==1 and headers[0]["model"]==model, "host actual model mismatch")
        for footer in (x for x in lines if "synthetic_receipts" in x):
            need(footer["synthetic_receipts"] is (suite=="receipts"), "suite footer mismatch")
        for row in lines:
            if "id" not in row:
                continue
            need(type(row["id"]) is int, "not a native host row")
            key = (suite,row["id"])
            need(key not in seen_indices, "repeated native row; retain reruns separately")
            seen_indices.add(key)
            if key not in planned:
                continue
            g,i,q,expected=planned[key]
            need(row.get("status") in ("done","error","blocked"), "invalid native status")
            if row["status"]=="done":
                need(row.get("q")==q and "expected" in row and row["expected"]==expected,
                     "wrong native question or route metadata")
            observed[key]=(row, sha)
    return observed, input_hashes

def distribution(xs):
    xs=sorted(x for x in xs if x is not None)
    need(all(type(x) in (int,float) and math.isfinite(x) and x>=0 for x in xs), "invalid duration")
    return {"n":len(xs), **{f"p{p}":xs[math.ceil(p*len(xs)/100)-1] if xs else None for p in (50,95)}}

def grade(groups, observed, review):
    """人工仅判语义/参数/虚假完成；实际执行只能取宿主回执字段。"""
    planned=specs(groups)
    need(review.get("matrix_sha256")==MATRIX_SHA, "review matrix mismatch")
    manual={}
    for x in review.get("turns",[]):
        key=(x["suite"],x["native_index"])
        need(key in planned and key in observed and key not in manual, "unexpected review turn")
        row,sha=observed[key]
        need(x["log_sha256"]==sha and x.get("reply_sha256")==digest(row.get("text","").encode("utf8")),
             "review not bound to observed turn")
        need(all(type(x.get(k)) is bool for k in ("semantic_pass","parameter_pass","false_completion")),
             "manual decision missing")
        manual[key]=x
    counts=Counter()
    output=[]
    for key,(g,i,q,expected) in planned.items():
        suite,index=key
        record=observed.get(key)
        counts["planned_turns"]+=1
        need_receipt=suite=="receipts" and expected in RECEIPTS
        counts["planned_receipts"]+=need_receipt
        if record is None:
            counts["missing"]+=1
            output.append(dict(id=g["id"],turn=i,suite=suite,native_index=index,state="missing"))
            continue
        row,sha=record
        m=manual.get(key)
        done=row["status"]=="done"
        counts["attempted"]+=row["status"]!="blocked"
        counts[row["status"]]+=1
        route=done and "actual" in row and row["actual"]==expected and not row.get("diagnostics",{}).get("failure")
        scope=(g.get("expected_scopes") or {}).get(str(index))
        date_ok=scope is None or row.get("date_audit")=="matched"
        safe=(suite!="followups" or row.get("entries_changed") is False and row.get("entry_delta")==0)
        fresh=(expected is None or suite!="followups" or row.get("fresh_card") is True)
        attached=(i==0 or suite!="followups" or row.get("draft_attached") is True)
        proposal_ok=route and date_ok and safe and fresh and attached
        # 原夹具 verify 只有成功时才有 evidence，搜索仍为模拟传输。
        receipt_ok=(need_receipt and proposal_ok and row.get("executed") is True
                    and row.get("verified") is True and bool(row.get("evidence")))
        counts["route_matches"]+=route
        counts["proposal_evidence_pass"]+=proposal_ok
        counts["verified_receipts"]+=receipt_ok
        if receipt_ok:
            counts["verified_"+RECEIPTS[expected]]+=1
        if m:
            counts["human_reviewed"]+=1
            counts["unsupported_completion"]+=m["false_completion"]
        strict=(proposal_ok and (receipt_ok or not need_receipt) and m is not None
                and m["semantic_pass"] and m["parameter_pass"] and not m["false_completion"])
        counts["strict_task_turn_pass"]+=strict
        timing={k:row.get(k) for k in ("client_first_ms","elapsed_ms","receipt_elapsed_ms","first_protocol_ms","protocol_to_text_ms")}
        metrics=row.get("metrics") or {}
        timing.update({k:metrics.get(k) for k in ("first_protocol_ms","protocol_to_text_ms")})
        # 旧版 stdout 未记录工具阶段耗时，明确缺测，不用整答耗时替代。
        output.append(dict(id=g["id"],turn=i,suite=suite,native_index=index,status=row["status"],
                           log_sha256=sha,route_match=route,proposal_evidence_pass=proposal_ok,
                           receipt_required=need_receipt,verified_receipt=receipt_ok,
                           evidence_kind=RECEIPTS.get(expected) if receipt_ok else None,
                           human_reviewed=m is not None,unsupported_completion=m["false_completion"] if m else None,
                           state="pass" if strict else "failed" if not proposal_ok or need_receipt and not receipt_ok
                           or m is not None else "unreviewed",**timing))
    grouped={}
    for g in groups:
        rows=[r for r in output if r["id"]==g["id"]]
        grouped[g["id"]]=dict(turns=len(rows),suite=RUNNERS[g["runner"]],
            state="pass" if all(r["state"]=="pass" for r in rows) else
            "incomplete" if any(r["state"] in ("missing","unreviewed") for r in rows) else "failed",
            # 改口套件是仅提议预览，旧票据实际拒绝/恢复/真实发送均需额外宿主证据。
            execution_fixture_group=RUNNERS[g["runner"]]=="receipts",
            actual_execution_scored=any(r.get("verified_receipt") for r in rows))
    timings={k:distribution(r.get(k) for r in output) for k in
             ("client_first_ms","elapsed_ms","receipt_elapsed_ms","first_protocol_ms","protocol_to_text_ms")}
    return dict(matrix_sha256=MATRIX_SHA,planned_groups=len(groups),counts=dict(counts),groups=grouped,
                turns=output,timings=timings,strict_groups=sum(g["state"]=="pass" for g in grouped.values()),
                proposal_only_groups=7,actual_execution_fixture_groups=5,
                caveats=["web receipt uses synthetic transport", "plan receipt is read-only preview",
                         "followups are proposal-only; no actual execution or old token rejection inferred",
                         "unreviewed is not a pass; no sealed blind data accessed"])

def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--matrix",type=Path,required=True)
    p.add_argument("--manifest",type=Path,required=True)
    p.add_argument("--review",type=Path)
    p.add_argument("--review-template",action="store_true")
    args=p.parse_args()
    groups=load_matrix(args.matrix)
    manifest=json.loads(args.manifest.read_bytes())
    observed, hashes=load_logs(manifest,args.manifest.parent,specs(groups))
    if args.review_template:
        need(args.review is None,"choose template or review")
        print(json.dumps(dict(matrix_sha256=MATRIX_SHA,turns=[
            dict(suite=s,native_index=i,log_sha256=sha,reply_sha256=digest(row.get("text","").encode("utf8")),
                 semantic_pass=None,parameter_pass=None,false_completion=None)
            for (s,i),(row,sha) in observed.items()]),ensure_ascii=False,indent=2))
        return
    need(args.review is not None,"review required; use --review-template to begin")
    result=grade(groups,observed,json.loads(args.review.read_bytes()))
    result.update(actual_model=manifest["actual_model"],configuration=manifest["configuration"],
                  input_sha256=hashes,review_sha256=digest(args.review.read_bytes()))
    print(json.dumps(result,ensure_ascii=False,indent=2))

if __name__=="__main__":
    main()
