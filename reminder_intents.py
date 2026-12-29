"""仅处理用户明确发出的提醒命令，不从模型回答执行操作。"""
import re
from datetime import datetime, timedelta, timezone

BEIJING = timezone(timedelta(hours=8))
DIGITS = dict(zip("零一二三四五六七八九", range(10))) | {"〇": 0, "两": 2}
NUMBER = r"[0-9零〇一二两三四五六七八九十]{1,3}"
RELATIVE = re.compile(rf"(半小时|({NUMBER})\s*(分钟|小时))\s*后")
CALENDAR = re.compile(
    rf"(今天|明天|后天|今晚上?)\s*(上午|早上|中午|下午|晚上)?\s*"
    rf"({NUMBER})\s*(?:[:：]\s*([0-9]{{2}})|点(?:\s*(半|[一三13]刻|{NUMBER}\s*分))?)"
)
POLITE = r"(?:请\s*)?(?:帮我\s*)?"
REQUEST = re.compile(POLITE + r"(?:提醒我|(?:设|设置|添加|创建)(?:一?个)?提醒)\s*[：:,，]?\s*")
AFTER_TIME = re.compile(r"\s*[,，]?\s*" + POLITE + r"提醒我\s*[,，:：]?\s*")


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
    parts = command(text)
    if parts is None:
        return None
    m, title = parts
    if m.re is RELATIVE:
        value, digits, unit = m.groups()
        minutes = 30 if value == "半小时" else number(digits) * (60 if unit == "小时" else 1)
        if not 1 <= minutes <= 7 * 24 * 60:
            raise ValueError("相对提醒时间请设在未来 1 分钟至 7 天内。")
        return now + timedelta(minutes=minutes), title.strip()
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
    due = (now + timedelta(days={"今天": 0, "今晚": 0, "今晚上": 0, "明天": 1, "后天": 2}[day])).replace(
        hour=hour, minute=minute, second=0, microsecond=0)
    if due <= now:
        raise ValueError("这个时间已经过去，请换一个未来时间。")
    return due, title.strip()

SHIFT = re.compile(
    rf"(?:请|帮我)?(?:把提醒)?(提前|推迟|延后|往前挪|往后挪|往后推)"
    rf"\s*(半小时|({NUMBER})\s*(分钟|小时|天))"
    r"(?:[，, ]+(?:其他|内容|事项|标题)(?:不变|别改|保持不变))?[。！!]?"
)


def shift(text, due, title, now):
    """只调整已验证草稿的时间，保留事项原文。"""
    match = SHIFT.fullmatch(text.strip())
    if not match:
        return None
    direction, value, digits, unit = match.groups()
    minutes = 30 if value == "半小时" else number(digits) * {"分钟": 1, "小时": 60, "天": 1440}[unit]
    if not 1 <= minutes <= 7 * 24 * 60:
        raise ValueError("请将调整幅度设在 1 分钟至 7 天内。")
    if direction in ("提前", "往前挪"):
        minutes = -minutes
    adjusted = due + timedelta(minutes=minutes)
    if due <= now or adjusted <= now:
        raise ValueError("提醒时间已过，请重新指定。")
    return adjusted, title
