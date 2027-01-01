"""已选日历范围与提问不一致时先提示，不把文字交给工具去猜。"""
import re
import unicodedata

# 明示滚动窗口、日内条件和当前表单没有的日期不能默认为整天。
_ROLLING = re.compile(
    r"(?:滚动\s*(?:窗口|范围)?\s*(?:168|[七7])\s*(?:小时|h|天)"
    r"|(?:从现在起|从此刻起|以现在为起点)\s*(?:的|未来|接下来)?\s*(?:168\s*(?:小时|h)|[七7]\s*天)"
    r"|(?<!\d)168\s*(?:个?小时|h\b|hours?\b)|rolling\s+(?:168\s*(?:h|hours?)|(?:seven|7)\s*days?)\b)"
)
# “同一时段”描述重叠关系，句中的其他时间条件仍需检查。
_SAME_PERIOD = re.compile(r"同\s*一\s*时段")
_SUBDAY = re.compile(
    r"(?:凌晨|清晨|早上|上午|中午|下午|傍晚|晚上|今晚|今早|明早"
    r"|(?:[0-9]{1,2}|[零〇一二三四五六七八九十两]{1,3})\s*(?:点(?:半|钟)?|时(?:整)?)(?!间)"
    r"|(?<!\d)[0-9]{1,2}\s*:\s*[0-5][0-9](?!\d)"
    r"|\b(?:morning|afternoon|evening|tonight|midday|noon|midnight|a\.?m\.?|p\.?m\.?)\b)"
)
# 以活动为参照的时段没有可推导的时钟，不猜用户作息，也不返回整天。
_RELATIVE_SUBDAY = re.compile(
    r"(?:"
    r"(?:上班|下班|上课|下课|开工|收工|起床|睡觉|出门|到家|吃饭|早餐|早饭|午饭|午餐|晚饭|晚餐|"
    r"开会|散会|会议(?:开始|结束))\s*(?:之[前后]|以[前后]|[前后])"
    r"|(?:睡前|饭前|饭后|餐前|餐后)"
    r"|\b(?:before|after)\s+(?:(?:my|the)\s+)?(?:work(?:\s+(?:starts|ends))?|"
    r"starting work|finishing work|getting off work|class|school|lunch|dinner|breakfast|bedtime|waking up)\b"
    r")"
)
_OTHER = re.compile(
    r"(?:周末|(?:上|下|这|本)(?:星期|礼拜|周)|(?:星期|礼拜|周)[一二三四五六日天]|工作日|昨天|昨日|后天|下周|下个月|本月|这个月"
    r"|(?<!\d)\d{1,2}\s*月\s*\d{1,2}\s*[日号]|(?<!\d)\d{4}-\d{1,2}-\d{1,2}(?!\d)"
    r"|\b(?:weekends?|weekdays?|yesterday|next week|next month|monday|tuesday|wednesday|thursday|friday|saturday|sunday)\b)"
)
_SCOPES = {
    "今天": re.compile(r"(?:今天|今日|今儿|\btoday\b)"),
    "明天": re.compile(r"(?:明天|明日|明儿|\btomorrow\b)"),
    "未来7天": re.compile(r"(?:(?:未来|接下来的|接下来|往后)\s*(?:[七7]\s*(?:个自然日|天)|一周)|\bnext (?:seven|7)(?:-day|\s+days?)\b)"),
}
_LABELS = {"今天":"今天剩余时段","明天":"明天全天","未来7天":"未来7个自然日（含今天）"}

def clarification(question, scope):
    text = " ".join(unicodedata.normalize("NFKC", question).casefold().split())
    dates = [name for name, pattern in _SCOPES.items() if pattern.search(re.sub(r"含\s*(?:今天|今日)", "", text) if name=="今天" and _SCOPES["未来7天"].search(text) else text)]
    if len(dates)>1 or (dates and dates[0]!=scope):
        return ("date_scope_conflict",
                "问题中的日期与页面范围不一致，或提到了多个日期。请把两处调整为同一个范围后再试。当前选择："+_LABELS[scope]+"。")
    if _ROLLING.search(text):
        return ("rolling_range_not_supported",
                "目前只按北京时间的自然日查询；未来7个自然日含今天，不等于从现在起的168小时。本次未查询。")
    if _SUBDAY.search(_SAME_PERIOD.sub(" ", text)) or _RELATIVE_SUBDAY.search(text):
        return ("time_slice_not_supported",
                "目前不能按日内时段筛选。若接受查询整段范围，请去掉具体时间限制后重试。本次未查询。")
    if _OTHER.search(text):
        return ("date_range_not_supported",
                "目前只支持今天剩余时段、明天全天、未来7个自然日（含今天）。请选其中一个范围后重试。本次未查询。")
    return None