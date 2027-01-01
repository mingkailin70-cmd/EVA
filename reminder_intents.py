"""仅处理用户明确发出的提醒命令，不从模型回答执行操作。"""
import re
from datetime import datetime, timedelta, timezone

BEIJING = timezone(timedelta(hours=8))
DIGITS = dict(zip("零一二三四五六七八九", range(10))) | {"〇": 0, "两": 2}
NUMBER = r"[0-9零〇一二两三四五六七八九十]{1,3}"
RELATIVE = re.compile(rf"(半小时|({NUMBER})\s*(分钟|小时))\s*后")
_DAY = r"(今天|明天|后天|今晚上?)"
_CLOCK = (rf"(上午|早上|中午|下午|晚上)?\s*"
          rf"({NUMBER})\s*(?:[:：]\s*([0-9]{{2}})|点(?:\s*(半|[一三13]刻|{NUMBER}\s*分))?)")
CALENDAR = re.compile(_DAY + r"\s*" + _CLOCK)
POLITE = r"(?:请\s*)?(?:帮我\s*)?"
REQUEST = re.compile(POLITE + r"(?:提醒我|(?:设|设置|添加|创建)(?:一?个)?提醒)\s*[：:,，]?\s*")
AFTER_TIME = re.compile(r"\s*[,，]?\s*" + POLITE + r"提醒我\s*[,，:：]?\s*")


_FIELD = re.compile(r"(标题|内容|事项|备注|主题|时间|日期时间)\s*(?:[:：]|为|是|写成|设为|定在|填入|写为)\s*(.+)")
_CLAUSES = re.compile(r'「[^「」]*」|“[^“”]*”|"[^"]*"|『[^『』]*』|[，,。；;！!\n]+')
_CONTEXT_RISK = re.compile(r"不|别|勿|禁止|如果|假如|假设|要是|取消|示例|例如|翻译|改写|解释|引用|模拟|测试|提醒|每天|每周|[？?：:]")
_QUOTES = {"「":"」", "“":"”", '"':'"', "『":"』"}


def split_fields(text):
    """Only punctuation outside quoted titles separates fields."""
    start=0
    for match in _CLAUSES.finditer(text):
        if match[0][0] in _QUOTES:
            continue
        yield text[start:match.start()].strip()
        start=match.end()
    yield text[start:].strip()


def field_command(fields):
    """明确创建请求、独立时间和命名事项各一项，顺序不限。"""
    if not 3<=len(fields)<=4 or any("?" in part or "？" in part for part in fields):
        return None
    when=title=None
    requested=False
    for index,part in enumerate(fields):
        if REQUEST.fullmatch(part.removesuffix("吧")):
            if requested:
                return None
            requested=True
            continue
        label=_FIELD.fullmatch(part)
        value=label[2].strip() if label else part
        if label and label[1] not in ("时间","日期时间"):
            if title is not None:
                return None
            if value[:1] in _QUOTES and value.endswith(_QUOTES[value[0]]):
                value=value[1:-1].strip()
            if not value or any(c in value for c in '「」“”"『』') or "提醒我" in value:
                return None
            title=value
            continue
        match=RELATIVE.fullmatch(value) or CALENDAR.fullmatch(value)
        if match:
            if when is not None:
                return None
            when=match
            continue
        # A short introductory clause cannot supply dates, instructions or quoted material.
        if (index or label or not part.startswith("我") or len(part)>32
                or _CONTEXT_RISK.search(part) or any(c in part for c in '「」“”"『』')
                or CALENDAR.search(part) or RELATIVE.search(part)):
            return None
    return (when,title) if requested and when and title else None


def command(text):
    """只从句首解析请求和单个时间，剩余事项不做改写。"""
    request = REQUEST.match(text)
    start = request.end() if request else 0
    when = RELATIVE.match(text, start) or CALENDAR.match(text, start)
    if not when:
        return None
    rest = text[when.end():]
    marker = AFTER_TIME.match(rest)
    if marker:
        title = rest[marker.end():].strip()
    elif request and re.match(r"[\s,，:：]", rest):
        title = re.sub(r"^\s*[,，:：]?\s*", "", rest)
    else:
        return None
    if not title or title.startswith(("或", "还是", "每天", "每周")):
        return None
    if re.match(rf"(?:到|至|[-~～])\s*(?:{NUMBER}|今天|明天|后天|上午|下午|晚上)", title):
        return None
    if title.endswith(("?", "？")) or "提醒我" in title:
        return None
    return when, title


def number(text):
    if text.isascii() and text.isdecimal():
        return int(text)
    if text.count("十") == 1:
        left, right = text.split("十")
        if len(left) <= 1 and len(right) <= 1:
            try:
                tens = DIGITS[left] if left else 1
                units = DIGITS[right] if right else 0
                if tens:
                    return tens * 10 + units
            except KeyError:
                pass
    if text in DIGITS:
        return DIGITS[text]
    raise ValueError("没看懂时间数字，请使用阿拉伯数字。")


def parse(text, now=None):
    text = text.strip()
    now = (now or datetime.now(BEIJING)).astimezone(BEIJING)
    fields=[part for part in split_fields(text) if part]
    named=any(_FIELD.fullmatch(part) for part in fields)
    parts = field_command(fields) if named else command(text)
    if parts is None:
        return None
    m, title = parts
    if m.re is RELATIVE:
        value, digits, unit = m.groups()
        minutes = 30 if value == "半小时" else number(digits) * (60 if unit == "小时" else 1)
        if not 1 <= minutes <= 7 * 24 * 60:
            raise ValueError("相对提醒时间请设在未来 1 分钟至 7 天内。")
        return now + timedelta(minutes=minutes), title.strip()
    return _calendar_due(m, now, now), title.strip()


def _calendar_due(m, anchor, now):
    day, period, digits, numeric_minutes, word_minutes = m.groups()
    hour = number(digits)
    minute = int(numeric_minutes) if numeric_minutes else 0
    if word_minutes:
        if word_minutes == "半":
            minute = 30
        elif word_minutes.endswith("刻"):
            minute = 15 * number(word_minutes[0])
        else:
            minute = number(word_minutes[:-1].strip())
    period = period or ("晚上" if day.startswith("今晚") else None)
    if period:
        if not 1 <= hour <= 12 or (period in ("晚上", "下午") and hour == 12):
            raise ValueError("这个时段有歧义，请改用 24 小时制，例如「明天 00:30 提醒我…」。")
        if period in ("下午", "晚上") or (period == "中午" and hour < 12):
            hour += 12
    if not (0 <= hour < 24 and 0 <= minute < 60):
        raise ValueError("提醒时间无效，请使用 0–23 时、0–59 分。")
    due = (anchor + timedelta(days={"今天": 0, "今晚": 0, "今晚上": 0, "明天": 1, "后天": 2}[day])).replace(
        hour=hour, minute=minute, second=0, microsecond=0)
    if due <= now:
        raise ValueError("这个时间已经过去，请换一个未来时间。")
    return due


SHIFT = re.compile(
    POLITE + r"(?:把?(?:提醒时间|提醒|时间))?\s*(?:"
    rf"(提前|推迟|延后|往前挪|往后挪|往后推)\s*(半小时|({NUMBER})\s*(分钟|小时|天))"
    rf"|(?:改到|改成|改为|调整到|换成)\s*(?P<replacement>(?:{_DAY}\s*)?{_CLOCK}))"
    r"(?:[，, ]+(?:其他|内容|事项|标题)(?:不变|别改|保持不变))?[。！!]?"
)


def shift(text, due, title, now):
    """只调整已验证草稿的时间，保留事项原文。"""
    match = SHIFT.fullmatch(text.strip())
    if not match:
        return None
    if due <= now:
        raise ValueError("提醒时间已过，请重新指定。")
    if replacement := match["replacement"]:
        # Explicit days refer to the current turn; clock-only edits retain the
        # draft's Beijing calendar date, even after a previous midnight shift.
        calendar = CALENDAR.fullmatch(replacement)
        anchor = now.astimezone(BEIJING)
        if calendar is None:
            calendar = CALENDAR.fullmatch("今天" + replacement)
            anchor = due.astimezone(BEIJING)
        return _calendar_due(calendar, anchor, now), title
    direction, value, digits, unit = match.group(1, 2, 3, 4)
    minutes = 30 if value == "半小时" else number(digits) * {"分钟": 1, "小时": 60, "天": 1440}[unit]
    if not 1 <= minutes <= 7 * 24 * 60:
        raise ValueError("请将调整幅度设在 1 分钟至 7 天内。")
    if direction in ("提前", "往前挪"):
        minutes = -minutes
    adjusted = due + timedelta(minutes=minutes)
    if adjusted <= now:
        raise ValueError("提醒时间已过，请重新指定。")
    return adjusted, title
