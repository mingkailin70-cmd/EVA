"""Host-only supplement to an already validated index receipt. No source reads."""
from collections import defaultdict


def _relations(status):
    receipt = status.get("sourceChanges")
    if status.get("state") != "completed" or status.get("resultCurrent") is not True or receipt is None:
        return {"state": "unavailable", "groups": []}
    removed, added = defaultdict(list), defaultdict(list)
    for row in receipt["files"]:
        if row["state"] == "removed":
            removed[row["oldSha256"]].append(row["file"])
        elif row["state"] == "added":
            added[row["newSha256"]].append(row["file"])
    # 同字节仅是本次变更中的关联候选，不证明实际发生重命名。
    groups = [
        dict(sha256=sha, removed=sorted(removed[sha]), added=sorted(added[sha]),
             relation="one_to_one_changes" if len(removed[sha]) == len(added[sha]) == 1
             else "ambiguous_changes")
        for sha in sorted(removed.keys() & added.keys())
    ]
    return dict(state="same_bytes_candidates", baseGeneration=receipt["baseGeneration"],
                targetGeneration=receipt["targetGeneration"], groups=groups)


def deliver_content_relations(jobs, owner, project, send_one):
    """Trusted host delivery only. Reuse existing current receipt/ACL first-byte fence.

    send_one consumes metadata already permitted by the original receipt and returns 1
    on successful first-byte delivery. Do not call from model/user-supplied dispatch.
    """
    status, commit = jobs.bound_status(owner, project)
    result = _relations(status)
    # 不返回脱离授权事务的缓存；撤权/新代际会由原 fence 拒绝投递。
    return commit(lambda: send_one(result))
