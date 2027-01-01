"""Read-only paired P7 coverage. Never merge captures from different runtime revisions."""
import json
import re
from qa.p7_host_receipts import digest, need, load_matrix
from qa.p7_host_trial_compat import normalize, report
from qa.p7_window import MATRIX, DIGEST


def collect(root, revision, model, groups):
    need(model in ("qwen","neutrino-2"), "unknown model")
    logs, resources = [], []
    for path in sorted(root.glob("pilot-*/host.jsonl")):
        need(path.resolve().is_relative_to(root.resolve()), "capture outside lab")
        raw = path.read_bytes()
        need(raw and raw.endswith(b"\n"),"unfinished capture")
        header = json.loads(raw.splitlines()[0])
        if header["revision"] != revision or header["model"] != model:
            continue
        need(header["matrix"] == DIGEST,"matrix mismatch")
        summary = path.with_name("summary.json")
        need(summary.is_file() and summary.resolve().parent==path.parent.resolve(), "missing resource summary")
        payload = summary.read_bytes()
        info = json.loads(payload)
        need(info["model"]==model, "summary model mismatch")
        stats = info["resources"]
        resources.append(dict(window=path.parent.name,summary_sha256=digest(payload),
                              setup_seconds=info["setup_seconds"],samples=stats["samples"],
                              system_ram_mib=stats["ram_used_mib"].get("max"),
                              system_vram_mib={k:v["used_mib"].get("max") for k,v in stats["devices"].items()}))
        logs.append(dict(file=path.relative_to(root).as_posix(),sha256=digest(raw)))
    manifest=dict(actual_model=model,revision=revision,matrix_sha256=DIGEST,
                  configuration="host/8192/512/off",logs=logs)
    observed,calls,_,gaps=normalize(groups,manifest,root)
    result=report(groups,observed,calls,gaps,dict(matrix_sha256=DIGEST,turns=[]))
    return dict(manifest=manifest,windows=resources,counts=result["counts"],timings=result["timings"],
                groups=sorted({row["id"] for row in result["turns"] if row["state"]!="missing"}))


def paired(root, revision, groups):
    need(re.fullmatch("[a-f0-9]{64}",revision),"invalid revision")
    arms={m:collect(root,revision,m,groups) for m in ("neutrino-2","qwen")}
    a,b=(set(arm["groups"]) for arm in arms.values())
    return dict(revision=revision,paired_groups=sorted(a&b),arms=arms,
                complete_capture=len(a&b)==len(groups)==12,independent_review_required=True)


if __name__=="__main__":
    from qa.p7_host_trial import revision
    print(json.dumps(paired(MATRIX.parent,revision(),load_matrix(MATRIX)),ensure_ascii=False,indent=2))
