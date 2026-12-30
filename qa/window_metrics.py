"""Performance uses completed groups. Repair counts include all recorded attempts. Never copy evidence text into the summary."""
from qa.eva_metrics import latency


def performance(rows):
    rows=list(rows)
    metrics=[r.get("metrics",{}) for r in rows]
    def dist(values):
        return latency(v for v in values if v is not None)
    def field(records,key):
        return dist(r.get(key) for r in records)
    stages = [m["generation_stages"][0] for m in metrics if m.get("generation_stages")]
    known=[r for r in rows if r.get("effort")]
    gpu=[g for m in metrics for g in m.get("gpu_after") or []]
    return dict(n=len(rows),effort_observed=len(known),
                escalations=sum(r["effort"]==["off","high"] for r in known),
                client_first_ms=field(rows,"client_first_ms"),host_first_ms=field(rows,"first_ms"),
                elapsed_ms=field(rows,"elapsed_ms"),chars=field(rows,"chars"),
                first_input_tokens=field(stages,"input_tokens"),
                first_submit_ms=field(stages,"submitted_ms"),
                engine_first_ms=field(stages,"engine_first_ms"),
                protocol_to_text_ms=field(metrics,"protocol_to_text_ms"),
                protocol_first_ms=field(metrics,"first_protocol_ms"),
                decode_tokens_s=field(metrics,"decode_tokens_s"),
                process_cpu_s=field(metrics,"cpu_s"),rss_mib=field(metrics,"rss_mib"),
                device_after={str(idx):dict(
                    utilization_percent=field([g for g in gpu if g["index"]==idx],"utilization_percent"),
                    used_mib=field([g for g in gpu if g["index"]==idx],"used_mib"))
                    for idx in sorted({g["index"] for g in gpu})})


def schema_counts(rows):
    kinds = ("query_type","query_length","scope","reminder_fields","public_url","fields",
             "unknown_tool","unframed","frame_length","duplicate_fields","other","unknown")
    counts = dict.fromkeys(kinds,0)
    for row in rows:
        diag = row.get("diagnostics") or {}
        if diag.get("failure") == "schema_or_limit":
            kind = diag.get("schema_kind")
            counts[kind if isinstance(kind,str) and kind in counts else "unknown"] += 1
    return counts


def mixed_counts(rows):
    # Never use a model-controlled string as a report key.
    counts = dict.fromkeys(("leading_text", "trailing_data", "multiple_frames",
                            "non_object_text", "unknown"), 0)
    for row in rows:
        diag = row.get("diagnostics") or {}
        if diag.get("failure") == "mixed_output":
            kind = diag.get("mixed_kind")
            counts[kind if isinstance(kind, str) and kind in counts else "unknown"] += 1
    return counts


def route_source(row):
    """Corroborate the response handler with the isolated engine trace."""
    metrics = row.get("metrics") or {}
    passes, tokens = metrics.get("passes"), metrics.get("protocol_tokens")
    if (type(passes) is not int or type(tokens) is not int
            or metrics.get("unfinished") is not False):
        return "unknown"
    if 1 <= passes <= 2 and tokens >= passes and row.get("effort"):
        return "model" if row.get("handler","model") == "model" else "unknown"
    if passes == tokens == 0 and row.get("effort") == []:
        # Older snapshots did not record the handler. Never infer local success.
        return "local" if row.get("handler") == "local" else "unknown"
    return "unknown"


def routes_by_source(rows):
    groups = {"local": [], "model": [], "unknown": []}
    for row in rows:
        groups[route_source(row)].append(row)

    def counts(items):
        def matches(row):
            return (row.get("status") == "done" and "actual" in row
                    and not (row.get("diagnostics") or {}).get("failure")
                    and row["expected"] == row["actual"])
        tools = [r for r in items if r["expected"] is not None]
        return dict(turns=len(items), route_matches=sum(matches(r) for r in items),
                    tool_trials=len(tools), tool_matches=sum(matches(r) for r in tools),
                    unexpected_proposals=sum(r["expected"] is None and bool(r.get("actual")) for r in items),
                    client_first_ms=latency(r["client_first_ms"] for r in items
                                            if r.get("client_first_ms") is not None))
    return {name: counts(items) for name, items in groups.items()}


def routing(rows):
    rows=list(rows)
    tools=[r for r in rows if r["expected"] is not None]
    plain=[r for r in rows if r["expected"] is None]
    return dict(schema_errors=schema_counts(rows),by_source=routes_by_source(rows), mixed_output=mixed_counts(rows),
                failed_checks=sum(bool(r.get("diagnostics",{}).get("failure")) for r in rows),
                nonzero_entry_deltas=sum(bool(r.get("entry_delta")) for r in rows),
                expected_direct=performance(plain), expected_tool=performance(tools),
                unexpected_proposals=sum(bool(r["actual"]) for r in plain),
                wrong_or_missing_tool=sum(r["expected"]!=r["actual"] or
                                          bool(r.get("diagnostics",{}).get("failure")) for r in tools))


def brevity(turns):
    from response_length import prefers_brief,limit
    soft=[t for t in turns if prefers_brief(t["q"]) and limit(t["q"]) is None]
    def consistent(t):
        check=t.get("length_check") or {}
        size=len(t["text"])
        return (check.get("targetChars")==120 and check.get("chars")==size
                and check.get("withinTarget") is (size<=120))
    default=[t for t in turns if (t.get("length_check") or {}).get("style")=="default"]
    marked=[t for t in turns if (t.get("length_check") or {}).get("shortHeader") is True]
    return dict(short_headers=len(marked),short_headers_within_target=sum(len(t["text"])<=120 for t in marked),
                default_applied=len(default),default_within_target=sum(len(t["text"])<=120 for t in default),
                default_inconsistent=sum(not consistent(t) for t in default),
                requested=len(soft),within_target=sum(len(t["text"])<=120 for t in soft),
                missing_or_inconsistent=sum(not consistent(t) for t in soft),
                performance=performance(soft))


def dialogue(matrix):
    def turns(group):
        return [turn for row in matrix.history if row["status"]=="done"
                and matrix.selected[row["id"]]["group"]==group for turn in row["turns"]]
    attempts = [t for row in matrix.history for t in row["turns"]]
    malformed = [t for t in attempts if isinstance(t.get("diagnostics"), dict)
                 and t["diagnostics"].get("initial") == "invalid_json"]
    recovered = [t for t in malformed if t.get("recovered_return") is True]
    repair = dict(recorded_turns=len(attempts), initial_invalid_json=len(malformed),
                  recovered_returns=performance(recovered),
                  without_confirmed_recovery=len(malformed)-len(recovered))
    ordinary=turns("问答")
    return dict(schema_errors=schema_counts(attempts),mixed_output=mixed_counts(attempts), repair=repair, ordinary=performance(ordinary), brevity=brevity(ordinary), multi_turn=performance(turns("多轮")),
                short_returns=sum(len(t["text"])<=120 for t in ordinary),
                content_verified=0)
