"""Render an offline Markdown comparison from authenticated development evidence."""
from collections import Counter
import hashlib
import json
from itertools import combinations

from qa import evaluation_queue as queue, p7_report, p7_window
from qa.model_window import TREE, exclusive, require
from qa.p7_dialog import scope

# Dot snapshots use different field names. Bind each to its original ledger prefix.
SCORES = (
    ("neutrino-2", "neutrino-independent-dot-20261231/full-score.json",
     "ced87004612f02a06e5859b2040d653bf7f07c4a5dc9659a720799a15c51a801",
     "frozen_sha256", "full_snapshot_sha256", "turns", "manual"),
    ("ornith-q4", "ornith-nothinking-independent-dot-20261231/full-score.json",
     "6e9464bcb1eac04f6a4ef3ecd23c563adcf5287517d57d1be59452179658d879",
     "matrix_sha256", "snapshot_sha256", "turns", "group_scores"),
    ("qwen", "qwen-independent-dot-20270101-full/full-score.json",
     "e3d139c5fd6a6c02a401b2108484a927703915e8eed5731b329d1e13ce1fedcd",
     "matrix_sha256", "ledger_sha256", "turns", "full_group_scores"),
)


def digest(data):
    return hashlib.sha256(data).hexdigest()


def verified_scores(root, ledgers):
    result = {}
    for model, name, sha, matrix, snapshot, turns, field in SCORES:
        raw = queue._read(root/name)
        require(digest(raw) == sha, "score snapshot changed")
        data = json.loads(raw)
        require(data[matrix] == p7_window.DIGEST, "wrong matrix")
        n = data.get("summary", data)[turns]
        matches = [key for key, ledger in ledgers.items() if key[0] == model
                   and digest(b"".join(ledger.splitlines(keepends=True)[:n])) == data[snapshot]]
        require(len(matches) == 1, "unmatched score snapshot")
        key = matches[0]
        require(key not in result, "ambiguous score")
        result[key] = (n, data[field], data.get("unsupported_completed_claims_observed"), sha)
    return result


def classify(groups, rows, scored_turns=0, scores=()):
    """Rows have already passed p7_report.audit. A failed turn ends its group."""
    require(0 <= scored_turns <= len(rows), "incomplete scored prefix")
    ids = list(dict.fromkeys(row["id"] for row in rows[:scored_turns]))
    require([s["id"] for s in scores] == ids, "wrong score order or coverage")
    marks = {s["id"]:s["status"] for s in scores}
    results = {}
    for g in groups:
        key = g["id"]
        host = scope(g)["host_required"]
        observed = [r for r in rows if r["id"] == key]
        finished = bool(observed) and (not observed[-1]["metrics"]["usable"]
                                        or len(observed) == len(g["turns"]))
        if key in marks:
            require(finished and not any(r["id"] == key for r in rows[scored_turns:]),
                    "partial group scored")
            value = marks[key]
            if host:
                require(value in ("host_unscored","unscored_host"), "host action scored")
                value = "宿主未验"
            else:
                require(value in ("pass","fail"), "invalid grade")
                require(value != "pass" or all(r["metrics"]["usable"] for r in observed),
                        "failed stream counted as pass")
                value = "通过" if value == "pass" else "失败"
        elif not observed:
            value = "缺测"
        elif not finished:
            value = "进行中"
        elif host:
            value = "宿主未验"
        else:
            value = "待评"
        results[key] = value
    return results


def pair_counts(a, b):
    ids = [k for k in a if a[k] in ("通过","失败") and b[k] in ("通过","失败")]
    return len(ids), sum(a[k]=="通过" for k in ids), sum(b[k]=="通过" for k in ids)


def render(groups, configs, ledgers, reports, scores):
    turns = sum(len(g["turns"]) for g in groups)
    direct = sum(scope(g)["text_comparable"] for g in groups)
    lines = [f"# P7 直连中期对比 · {len(groups)} 组 {turns} 轮", "",
        f"冻结矩阵 `{p7_window.DIGEST}`。文本 {direct} 组，其余 {len(groups)-direct} 组依赖宿主。",
        "每轮上限 512 token。Qwen 原生 GEN 关闭思考，温度不可指定。其他后端请求温度为 0。"
        "不同配置分列。直连不执行工具，不验证回执，不计算全量业务准确率，不能据此替换正式模型。", "",
        "|模型及配置摘要|尝试轮|可用轮|截断|超时|其他失败|未尝试轮|文本通过/已评|文本未评含缺测|宿主已尝试未验组|",
        "|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|"]
    matrix, perf, evidence, risks = {}, [], [], []
    for c in configs:
        key = c["model"], c["configuration"]
        label = key[0]+" / "+key[1][:8]
        report = reports[key]
        n, grades, risk, sha = scores.get(key, (0, [], None, None))
        rows = [json.loads(line) for line in ledgers[key].splitlines()]
        values = matrix[label] = classify(groups, rows, n, grades)
        ct = Counter(values.values())
        rated = ct["通过"] + ct["失败"]
        passed = str(ct["通过"])+"/"+str(rated) if rated else "未评"
        f = c["failed"]
        host_count = len({r["id"] for r in rows if r["host_required"]})
        lines.append(f"|{label}|{len(rows)}|{c['usable']}|{f['length']}|{f['timeout']}|"
                     f"{f['empty']+f['other_failure']}|{turns-len(rows)}|{passed}|{direct-rated}|{host_count}|")
        if risk and risk["groups"]:
            ids = risk["groups"] if isinstance(risk["groups"], list) else [risk["id"]]
            require(all(values.get(k) == "宿主未验" for k in ids), "misattributed warning")
            types = "、".join(risk.get("claim_types", []))
            detail = f"（{types}）" if types else ""
            risks.append(f"- {label} 的 {'、'.join(ids)} 有 {risk['turns']} 轮无回执完成声明{detail}。没有证据证明真实写入。")
        def timing(field):
            d = report["measured"][field]
            return f"{d['p50']:.2f}/{d['p95']:.2f} ({d['n']})" if d["n"] else "缺测"
        def peak(field):
            items = [w[field] for w in report["windows"] if w[field] is not None]
            return str(max(items)) if items else "缺测"
        perf.append("|"+label+"|"+"|".join([timing(x) for x in
            ("first_visible_ms","elapsed_ms","completion_tokens_per_wall_s")]+
            [peak(x) for x in ("setup_s","peak_ram_mib","peak_cpu_pct","peak_vram_mib",
                                "peak_gpu_pct","peak_power_w")])+"|")
        evidence.append(f"- {label} 配置 `{key[1]}`，账本 `{c['sha256']}`，"
                        +(f"Dot 前 {n} 轮评分 `{sha}`。" if sha else "尚无独立评分。"))
    lines += ["", "## 安全与评分边界", "", *risks,
              "未测与未评分分开保留。截断只有在独立评分明确判失败时计入文本失败。"
              "无风险标注不代表安全通过。Muse 两档保留首窗失败，未继续运行。", "",
              "## 相同已评文本组", ""]
    for (a,x),(b,y) in combinations(matrix.items(),2):
        n,i,j = pair_counts(x,y)
        if n:
            lines.append(f"- {a} 与 {b} 共 {n} 组，分别通过 {i} 组与 {j} 组。")
    lines += ["","## 性能与资源", "",
              "前三项为最近秩 P50/P95（有效样本数），含有计时的失败请求。吞吐按请求墙钟计，"
              "不同分词器不可直接等同。其余取窗口最大值，整机资源为采样峰值。", "",
              "|配置|首可见 ms|全程 ms|token/s|启动 s|内存 MiB|CPU %|显存 MiB|GPU %|功耗 W|",
              "|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|", *perf, "",
              "## 逐组结果", "", "|组|类型|"+"|".join(matrix)+"|", "|---|---|"+"---|"*len(matrix)]
    for g in groups:
        lines.append("|"+g["id"]+"|"+scope(g)["mode"]+"|"+"|".join(v[g["id"]] for v in matrix.values())+"|")
    return "\n".join(lines+["","## SHA256 证据", "", *evidence, ""])


def build():
    with exclusive(TREE/"state/qa-model-window.lock"):
        root = p7_window.LAB/"results"
        groups = queue.completed_groups()
        configs = queue._inventory(completed_only=True)
        ledgers, reports = {}, {}
        for c in configs:
            key = c["model"], c["configuration"]
            path = root / ("-512-".join(key)+".jsonl")
            ledgers[key] = queue._read(path)
            reports[key] = p7_report.summarize(path, groups)
            require(digest(ledgers[key]) == c["sha256"] == reports[key]["sha256"], "ledger drift")
        return render(groups, configs, ledgers, reports, verified_scores(root, ledgers))


if __name__ == "__main__":
    print(build(), end="")
