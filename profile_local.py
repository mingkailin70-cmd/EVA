"""Read-only views of confirmed memories. No model calls or persistent text copies."""
import re
import memory_origin
from datetime import datetime, timezone

# Only unambiguous single-value phrases compete. Other preferences may coexist.
_SLOTS = {
    "我最喜欢的饮品是": "drink", "我最喜欢的饮料是": "drink",
    "我的饮食偏好是": "diet", "我最喜欢的运动是": "sport",
    "我的目标是": "goal",
    "我的预算是":"budget", "我的时间限制是":"time-limit", "我的饮食限制是":"diet-limit",
}
# 画像、纠正和每周复习共用同一组明确的单值目标表达。
_GOAL_ALIASES = {}
for _subject, _slot in (("学习","study"), ("健身","fitness"), ("求职","career")):
    _SLOTS[f"我的{_subject}目标是"] = _slot
    for _form in ("我{}目标是", "{}目标：", "{}目标:"):
        _GOAL_ALIASES[_form.format(_subject)] = _slot
_SLOTS.update(_GOAL_ALIASES)
# 仅既有单值字段的第一人称改口参与替换。保留原话，仍由建议卡展示旧值并确认。
_EDIT_SLOTS = {
    prefix[:-1] + verb: slot
    for prefix, slot in _SLOTS.items() if prefix.startswith("我") and prefix.endswith("是")
    for verb in ("改为", "改成", "调整为")
}
_SLOTS.update(_EDIT_SLOTS)
_LABELS = ("当前目标", "个人偏好", "习惯", "限制条件", "其他资料")
_GOAL = re.compile(r"^(?:我(?:的)?(?:健身|学习|求职|当前|近期|阶段|本月|本周)?目标|我(?:近期|最近)?(?:打算|计划|准备)|(?:健身|学习|求职)?目标[：:])")
_PREFERENCE = re.compile(r"^(?:我(?:明确|就|一直|平时)?(?:最|特别|很|真|不)?(?:喜欢|偏好|偏爱|爱)|我的饮食偏好|偏好[：:])")


def _slot_sql(column, slots=_SLOTS):
    # Only module constants are used in the generated SQL.
    return "CASE " + " ".join(
        f"WHEN trim({column}) GLOB '{prefix}?*' THEN '{slot}'"
        for prefix, slot in slots.items()
    ) + " END"


def initialize(db):
    # A null pointer keeps an older value superseded after deletion and restart.
    slot = _slot_sql("content")
    new_slot = _slot_sql("NEW.content")
    db.executescript(f"""
        CREATE TABLE IF NOT EXISTS profile_current(
            slot TEXT PRIMARY KEY, entry_id INTEGER
        );
        INSERT OR IGNORE INTO profile_current(slot,entry_id)
        SELECT {slot}, MAX(id) FROM entries
        WHERE kind='memory' AND ({slot}) IS NOT NULL GROUP BY 1;
        DROP TRIGGER IF EXISTS profile_insert;
        DROP TRIGGER IF EXISTS profile_edit;
        DROP TRIGGER IF EXISTS profile_delete;
        CREATE TRIGGER IF NOT EXISTS profile_insert AFTER INSERT ON entries
        WHEN NEW.kind='memory'
        BEGIN
            INSERT INTO profile_current(slot,entry_id)
            SELECT {new_slot},NEW.id WHERE ({new_slot}) IS NOT NULL
            ON CONFLICT(slot) DO UPDATE SET entry_id=excluded.entry_id;
        END;
        CREATE TRIGGER IF NOT EXISTS profile_edit AFTER UPDATE OF content ON entries
        WHEN NEW.kind='memory' AND OLD.content<>NEW.content
        BEGIN
            UPDATE profile_current SET entry_id=NULL WHERE entry_id=OLD.id;
            INSERT INTO profile_current(slot,entry_id)
            SELECT {new_slot},NEW.id WHERE ({new_slot}) IS NOT NULL
            ON CONFLICT(slot) DO UPDATE SET entry_id=excluded.entry_id;
        END;
        CREATE TRIGGER IF NOT EXISTS profile_delete AFTER DELETE ON entries
        WHEN OLD.kind='memory'
        BEGIN
            UPDATE profile_current SET entry_id=NULL WHERE entry_id=OLD.id;
        END;
    """)
    _repair_confirmed_edits(db)


def _repair_confirmed_edits(db):
    # 旧版可能把已确认的改口或手动登记的目标别名另存为新条目。只在两条都有确认时间时
    # 更新已有指针，绝不复活已删除的字段。小型只读测试库可能没有来源表。
    if db.execute("""SELECT count(*) FROM sqlite_master WHERE type='table'
                     AND name IN ('memory_origin','memory_revision')""").fetchone()[0] != 2:
        return
    with db:
        db.execute("BEGIN IMMEDIATE")
        edits = db.execute(f"""
            SELECT c.slot, e.id FROM entries e
            JOIN profile_current c ON c.slot=({_slot_sql('e.content', _EDIT_SLOTS | _GOAL_ALIASES)})
            JOIN memory_origin old ON old.entry_id=c.entry_id
            JOIN memory_origin newer ON newer.entry_id=e.id
            WHERE e.kind='memory' AND newer.confirmed_at>old.confirmed_at
            ORDER BY newer.confirmed_at DESC, e.id DESC
        """).fetchall()
        latest = {}
        for slot, eid in edits:
            latest.setdefault(slot, eid)
        if latest:
            db.executemany("UPDATE profile_current SET entry_id=? WHERE slot=?",
                           [(eid,slot) for slot,eid in latest.items()])
            db.execute("UPDATE memory_revision SET rev=rev+1 WHERE id=1")


def _label(text):
    if _GOAL.match(text):
        return "当前目标"
    if _PREFERENCE.match(text):
        return "个人偏好"
    if text.startswith(("我习惯", "我的习惯", "我每天", "我每周", "习惯：")):
        return "习惯"
    if text.startswith(("我只能", "我不能", "我不吃", "我不喝", "我的预算", "我的时间限制", "我的饮食限制", "预算", "限制：", "忌口")):
        return "限制条件"
    return "其他资料"


def slot_of(text):
    return next((slot for prefix,slot in _SLOTS.items() if text.strip().startswith(prefix) and len(text.strip())>len(prefix)),None)


def kind_of(text):
    return {"当前目标":"goal","个人偏好":"preference","习惯":"preference","限制条件":"constraint"}.get(_label(text.strip()),"other")


def _entry_label(db,eid,text):
    meta=memory_origin.get(db,eid)
    if meta:
        return {"goal":"当前目标","constraint":"限制条件","preference":"个人偏好"}.get(meta["kind"],_label(text.strip()))
    return _label(text.strip())


def _active(db, session):
    # 纠正会原地更新，id 保持不变。按实际确认时间排列，旧库无来源的记录再按 id 排序。
    # 来源时间统一由 memory_origin.record 以 UTC ISO 格式写入。
    rows = db.execute(f"""
        SELECT e.id,e.content,e.review_at,c.slot,c.entry_id FROM memory_access AS a
        LEFT JOIN entries AS e ON e.kind='memory'
        LEFT JOIN profile_current AS c ON c.slot=({_slot_sql('e.content')})
        LEFT JOIN memory_origin AS o ON o.entry_id=e.id
        WHERE a.session=? ORDER BY o.confirmed_at DESC,e.id DESC
    """, (session,))
    now = datetime.now(timezone.utc)
    allowed, result = False, []
    for eid, text, until, slot, current in rows:
        allowed = True
        if eid is None or not text.strip() or (slot is not None and current != eid):
            continue
        if until is not None:
            try:
                end = datetime.fromisoformat(until)
            except (ValueError, TypeError):
                continue
            if end.tzinfo is None or end <= now:
                continue
        result.append((eid, text))
    return allowed, result


def active_ids(db, session):
    return {eid for eid, _ in _active(db, session)[1]}


def learning_goal(db, session):
    # 复用画像的权限、到期和替换规则，不依赖前端分组文案。
    return next((text for _, text in _active(db, session)[1] if slot_of(text) == "study"), None)


def active_goals(db, session):
    return [text for eid, text in _active(db, session)[1] if _entry_label(db,eid,text) == "当前目标"][:2]


def profile(db, session):
    allowed, rows = _active(db, session)
    groups = {label: [] for label in _LABELS}
    for eid, text in rows:
        groups[_entry_label(db,eid,text)].append({"id": eid, "text": text, "origin": memory_origin.get(db,eid)})
    return {"allowed": allowed, "groups": [
        {"label": label, "items": items} for label, items in groups.items() if items
    ]}

