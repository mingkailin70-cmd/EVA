"""从可信宿主的授权进程观测生成待通知结果；本模块不写库、不调度、不发送。"""
from datetime import datetime, timezone, timedelta
from hashlib import sha256
import json
import re

from goal_watch import eligible

_TERMINAL = {
    "completed": "监测的程序已正常退出。",
    "failed": "监测的程序已异常退出。",
    "exited_unknown": "监测的程序已退出，但无法核实退出结果。",
}
_ANOMALY = {
    "unavailable": "暂时无法核验监测程序状态。",
    "source_changed": "监测目标身份发生变化，需重新授权核验。",
}
# 宿主生成的不透明标识；不允许路径、命令行、自由文本进入通知。
_ID = re.compile(r"[A-Za-z0-9_.:-]{1,128}\Z")
_MAX_AGE = timedelta(hours=24)


def _utc(value):
    if isinstance(value, str):
        value = datetime.fromisoformat(value)
    if not isinstance(value, datetime) or value.utcoffset() is None:
        raise ValueError("timezone-aware timestamp required")
    return value.astimezone(timezone.utc)


def _key(watch_id, revision, category):
    raw = json.dumps(["process-notice-v1", watch_id, revision, category],
                     separators=(",", ":")).encode("utf-8")
    return sha256(raw).hexdigest()


def _delivery(observed, now):
    delivery = eligible(observed)
    ready = delivery <= now and eligible(now) == now
    return (delivery if ready else max(delivery, eligible(now))), ready


def pending_notices(observations, *, now, authorized, claimed=(), enabled=False):
    """返回候选列表。authorized(id, revision) 须由宿主实时复核，claimed 为持久回执键。

    enabled 由现有用户通知设置提供。宿主必须在真正交付前重新检查授权、
    免打扰及设置，并以 receipt_key 原子申领；本函数不会替宿主写入或申领。
    """
    now = _utc(now)
    if enabled is not True:
        return []
    seen = set(claimed)
    candidates = {}
    conflicts = set()
    for event in observations:
        # ProcessLifecycle has no observation tag. File and unknown tagged
        # sources must not enter the process authorization or receipt domain.
        if not isinstance(event, dict) or "observation" in event or "target_revision" in event:
            continue
        wid, rev = event.get("watch_id"), event.get("source_revision")
        if not all(isinstance(v, str) and _ID.fullmatch(v) for v in (wid, rev)):
            continue
        status = event.get("status")
        if not isinstance(status, str) or status not in (*_TERMINAL, *_ANOMALY):
            continue
        # 宿主授权判断失败则不产生任何待通知数据。
        try:
            observed = _utc(event.get("observed_at"))
            if authorized(wid, rev) is not True:
                continue
        except Exception:
            continue
        if not timedelta(0) <= now - observed <= _MAX_AGE:
            continue
        code = event.get("exit_code")
        # 状态必须与可验证退出码一致；不可访问不得伪报退出。
        if code is not None and (type(code) is not int or not 0 <= code <= 0xffffffff):
            continue
        if (status == "completed" and code != 0
                or status == "failed" and (code is None or code == 0)
                or status not in ("completed", "failed") and code is not None):
            continue
        category = "terminal" if status in _TERMINAL else status
        key = _key(wid, rev, category)
        if key in seen:
            continue
        delivery, ready = _delivery(observed, now)
        item = {"receipt_key": key, "watch_id": wid, "status": status,
                "observed_at": observed.isoformat(), "delivery": delivery.isoformat(),
                "ready": ready, "content": (_TERMINAL | _ANOMALY)[status]}
        if code is not None:
            item["exit_code"] = code
        # 同一监测修订的冲突终态不能任选其一。
        previous = candidates.get(key)
        if previous and (previous["status"], previous.get("exit_code")) != (status, code):
            conflicts.add(key)
        if previous is None or item["observed_at"] < previous["observed_at"]:
            candidates[key] = item
    return sorted((v for k, v in candidates.items() if k not in conflicts),
                  key=lambda v: (v["delivery"], v["receipt_key"]))

_FILE_CONTENT = {
    "content_changed": "已授权登记文件的内容版本发生变化。",
    "source_changed": "已授权登记文件来源已失效或替换，请核对。",
}
_FILE_FIELDS = {"status", "watch_id", "source_revision", "target_revision",
                "observed_at", "observation"}


def pending_file_notices(observations, *, now, authorized, subscribed, claimed=(), enabled=False):
    """Host-only trusted receipts. authorized(id, base, target) validates current binding
    and current target receipt; subscribed(id, status) checks explicit opt-in.
    Host rechecks both before atomic claim and delivery using the original binding.
    """
    now = _utc(now)
    if enabled is not True:
        return []
    seen, candidates, conflicts = set(claimed), {}, set()
    for event in observations:
        if (not isinstance(event, dict) or set(event) != _FILE_FIELDS
                or event["observation"] != "registered_refresh_receipt"):
            continue
        wid, base, target = (event[k] for k in ("watch_id", "source_revision", "target_revision"))
        status = event["status"]
        if (not all(isinstance(v, str) and _ID.fullmatch(v) for v in (wid, base, target))
                or base == target or not isinstance(status, str)
                or status not in (*_FILE_CONTENT, "unchanged", "unavailable")):
            continue
        try:
            observed = _utc(event["observed_at"])
            if (not timedelta(0) <= now - observed <= _MAX_AGE
                    or authorized(wid, base, target) is not True):
                continue
        except Exception:
            continue
        # 同次刷新仅允许一个状态，冲突拒绝；重复回执不重复生成候选。
        key = sha256(json.dumps(["file-notice-v1", wid, base, target],
                                 separators=(",", ":")).encode("utf-8")).hexdigest()
        if key in seen:
            continue
        previous = candidates.get(key)
        if previous and previous[0] != status:
            conflicts.add(key)
        if previous is None or observed < previous[1]:
            candidates[key] = (status, observed, wid, base, target)
    out = []
    for key, (status, observed, wid, base, target) in candidates.items():
        if key in conflicts or status not in _FILE_CONTENT:
            continue
        try:
            if (authorized(wid, base, target) is not True
                    or subscribed(wid, status) is not True):
                continue
        except Exception:
            continue
        delivery, ready = _delivery(observed, now)
        out.append(dict(receipt_key=key, watch_id=wid, status=status,
                        observed_at=observed.isoformat(), delivery=delivery.isoformat(),
                        ready=ready, content=_FILE_CONTENT[status]))
    return sorted(out, key=lambda item: (item["delivery"], item["receipt_key"]))

_METADATA_CONTENT = {
    "metadata_changed": "授权登记文件的元数据发生变化，尚未核实文件内容。",
    "source_changed": "授权登记文件的来源标识发生变化，请重新核对授权。",
}
_METADATA_FIELDS = {"status", "watch_id", "source_revision", "observed_at", "observation"}


def pending_metadata_notices(observations, *, now, authorized, subscribed,
                             claimed=(), enabled=False):
    """Host-only one-shot watch. Host rechecks current authorization and subscription
    under its delivery fence before atomic claim/delivery. No content claim."""
    now = _utc(now)
    if enabled is not True:
        return []
    seen, candidates, conflicts = set(claimed), {}, set()
    for event in observations:
        if (not isinstance(event, dict) or set(event) != _METADATA_FIELDS
                or event["observation"] != "file_metadata_only"):
            continue
        wid, rev = event["watch_id"], event["source_revision"]
        status = event["status"]
        if (not all(isinstance(v, str) and _ID.fullmatch(v) for v in (wid, rev))
                or not isinstance(status, str)
                or status not in (*_METADATA_CONTENT, "unchanged", "unavailable")):
            continue
        try:
            observed = _utc(event["observed_at"])
            if (not timedelta(0) <= now - observed <= _MAX_AGE
                    or authorized(wid, rev) is not True):
                continue
        except Exception:
            continue
        # Distinct namespace; conflicting outcomes for the same one-shot watch fail closed.
        key = sha256(json.dumps(["metadata-notice-v1", wid, rev],
                                 separators=(",", ":")).encode("utf-8")).hexdigest()
        if key in seen:
            continue
        previous = candidates.get(key)
        if previous and previous[0] != status:
            conflicts.add(key)
        if previous is None or observed < previous[1]:
            candidates[key] = (status, observed, wid, rev)
    out = []
    for key, (status, observed, wid, rev) in candidates.items():
        if key in conflicts or status not in _METADATA_CONTENT:
            continue
        try:
            if (authorized(wid, rev) is not True or subscribed(wid, status) is not True
                    or authorized(wid, rev) is not True):
                continue
        except Exception:
            continue
        delivery, ready = _delivery(observed, now)
        out.append(dict(receipt_key=key, watch_id=wid, status=status,
                        observed_at=observed.isoformat(), delivery=delivery.isoformat(),
                        ready=ready, content=_METADATA_CONTENT[status]))
    return sorted(out, key=lambda item: (item["delivery"], item["receipt_key"]))
