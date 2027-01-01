"""Local workbench. Only explicitly scheduled rules create inbox items."""
from datetime import datetime, timedelta, timezone
from calendar import monthrange
import re
import sqlite3
import semantic_local
import profile_local
from contextlib import closing

UTC = timezone.utc
BJ = timezone(timedelta(hours=8))
DAYS = {"daily": range(7), "weekdays": range(5), "weekend": (5, 6),
        **{str(i): (i,) for i in range(7)}}
MONTHLY = {f"monthly:{i}": i for i in range(1,32)}
MONTHLY["monthly:last"] = None


def day_matches(cadence, due):
    # 每月指定日不存在时跳过，月末是单独规则。
    if cadence in MONTHLY:
        day=MONTHLY[cadence]
        return due.day==(day if day is not None else monthrange(due.year,due.month)[1])
    return due.weekday() in DAYS[cadence]


def initialize(db):
    db.executescript("""
        CREATE TABLE IF NOT EXISTS life_settings(name TEXT PRIMARY KEY, value TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS desktop_sent(entry INTEGER, due TEXT, PRIMARY KEY(entry,due));
        CREATE TABLE IF NOT EXISTS memory_revision(id INTEGER PRIMARY KEY CHECK(id=1), rev INTEGER NOT NULL);
        INSERT OR IGNORE INTO memory_revision VALUES(1,0);
        CREATE TRIGGER IF NOT EXISTS memory_added AFTER INSERT ON entries WHEN NEW.kind='memory'
        BEGIN UPDATE memory_revision SET rev=rev+1; END;
        CREATE TRIGGER IF NOT EXISTS memory_changed AFTER UPDATE ON entries WHEN OLD.kind='memory'
        BEGIN UPDATE memory_revision SET rev=rev+1; END;
        CREATE TRIGGER IF NOT EXISTS memory_forgotten AFTER DELETE ON entries WHEN OLD.kind='memory'
        BEGIN UPDATE memory_revision SET rev=rev+1; END;
        CREATE TABLE IF NOT EXISTS memory_access(session TEXT PRIMARY KEY);
        CREATE TABLE IF NOT EXISTS life_rules(
            id INTEGER PRIMARY KEY AUTOINCREMENT, kind TEXT NOT NULL, label TEXT NOT NULL,
            cadence TEXT NOT NULL, clock TEXT NOT NULL, quiet INTEGER NOT NULL,
            created TEXT NOT NULL, UNIQUE(kind,label,cadence,clock));
        CREATE TABLE IF NOT EXISTS life_inbox(
            id INTEGER PRIMARY KEY AUTOINCREMENT, rule_id INTEGER NOT NULL, scheduled TEXT NOT NULL,
            delivery TEXT NOT NULL, content TEXT NOT NULL, seen INTEGER NOT NULL DEFAULT 0,
            UNIQUE(rule_id,scheduled));
        CREATE INDEX IF NOT EXISTS life_pending ON life_inbox(seen,delivery);
        CREATE TABLE IF NOT EXISTS task_finished(entry_id INTEGER PRIMARY KEY, at TEXT NOT NULL);
        CREATE TRIGGER IF NOT EXISTS life_done AFTER UPDATE OF done ON entries
        WHEN NEW.kind='task' AND NEW.done<>OLD.done
        BEGIN
            DELETE FROM task_finished WHERE entry_id=NEW.id;
            INSERT INTO task_finished SELECT NEW.id, CURRENT_TIMESTAMP WHERE NEW.done=1;
        END;
        CREATE TRIGGER IF NOT EXISTS life_removed AFTER DELETE ON entries
        WHEN OLD.kind='task' BEGIN DELETE FROM task_finished WHERE entry_id=OLD.id; END;
    """)
    import memory_origin
    memory_origin.initialize(db)
    profile_local.initialize(db)


def plan_text(advice):
    lines = [advice["summary"]]
    for i,step in enumerate(advice["steps"],1):
        lines.append(f"{i}. {step['title']}\n{step['reason']}")
    return "\n".join(lines)


def allowed(db, session):
    return bool(db.execute("SELECT 1 FROM memory_access WHERE session=?", (session,)).fetchone())


def recall(db, session, question, *, topic_filter=None):
    # This gate is checked after queueing, immediately before building model input.
    if not allowed(db,session):
        return []
    terms=set(re.findall(r'[a-z0-9]{2,}',question.lower()))
    for chunk in re.findall(r'[\u3400-\u9fff]+',question):
        terms.update(chunk[i:i+2] for i in range(len(chunk)-1))
    terms -= {'我的','什么','喜欢','今天','明天','一个','可以','帮我','一下','怎么','推荐','还是','告诉','最近','适合','我想','知道','记得'}
    themes=[]
    requested_labels=set()
    if re.search("偏好|爱好|口味",question):requested_labels.add("个人偏好")
    if re.search("约束|预算|限制条件|时间限制|饮食限制",question):requested_labels.add("限制条件")
    if re.search("个人目标|阶段目标|学习目标|健身目标|求职目标",question):requested_labels.add("当前目标")
    generic=bool(re.search("查看.*长期记忆|我的长期记忆|有哪些长期记忆",question))
    for group in [('早餐','晚饭','晚餐','午餐','午饭','口味','吃什么','吃点','吃麻辣','火锅','做菜','菜谱','食谱','饮食','忌口','辣','甜食','吃饭'),
                  ('饮料','饮品','喝什么','咖啡','茶','气泡水'),
                  ('健身','锻炼','运动','减脂','增肌','训练','跑步'),
                  ('求职','简历','找工作','面试','应聘','职业方向','职业发展','开发的工作')]:
        if any(t in question for t in group):
            themes.append(group)
    # 统一用画像的时间点校验，不按带时区的 ISO 字符串字典序预筛。
    rows=db.execute("SELECT id,content FROM entries WHERE kind='memory' ORDER BY id DESC").fetchall()
    active = profile_local.active_ids(db,session)
    rows = [row for row in rows if row["id"] in active and (topic_filter is None or topic_filter(row["content"]))]
    vectors=semantic_local.scores(question,rows)
    ranked=[]
    for row in rows:
        text=row['content'].lower()
        similarity=vectors.get(row['id'],0)
        literal=sum(t in text for t in terms)
        theme=any(any(t in text for t in group) for group in themes)
        category=profile_local._entry_label(db,row["id"],row["content"]) in requested_labels
        if not literal and not theme and not category and not generic and similarity<0.48:
            continue
        score=similarity+min(literal,3)*0.12+0.19*theme+0.24*category
        ranked.append((score,row['id'],row['content']))
    if not ranked:
        return []
    # 语义排序期间可能撤权、到期或原地纠正。仅保留当前仍可用且原文
    # 未变的候选；同 id 的新内容不能沿用旧内容的分数。
    current = set(profile_local._active(db, session)[1])
    # 同文只占一个召回位置。按原文精确去重，不合并限定或否定不同的偏好。
    distinct = dict.fromkeys(text for _, eid, text in sorted(ranked, reverse=True)
                             if (eid, text) in current)
    return list(distinct)[:3]


# Split before forming Chinese bigrams: "我习" and "惯的" should never
# turn unrelated confirmed habits into topical evidence. Keep original text
# untouched for display, including negative preferences and constraints.
_TOPIC_WORDS=re.compile(r"按照|根据|结合|参考|请|本人|自己|我的|你的|我们|你们|我|你|平时|一直|通常|习惯|偏好|喜欢|爱好|倾向|需要|希望|想要|项目|日程|复盘|建议|本次|所选|查看|确认|长期|记忆|给出|下一步|目标|约束|当前|实际|工具|具体|有关|哪些|事项|以及|格式|方式|核对|整理|记录|收纳|安排|登记|准备|选择|使用|采用|清单|原始|文件|数据|复查|清点|分类|按照|计划")
def _topic_fragments(text):
    """Keep contiguous topical phrases; strip only existing filler and grammatical operators."""
    text=_TOPIC_WORDS.sub(" ",text.lower())
    pieces=[]
    for raw in re.findall(r"[\u3400-\u9fff]+|[a-z0-9]{2,}",text):
        # Treat two substantive phrases joined by a conjunction as distinct
        # topics. No business-specific nouns or synonyms are added.
        for chunk in re.split(r"(?<=[\u3400-\u9fff]{2})[和与及或](?=[\u3400-\u9fff]{2})",raw):
            chunk=re.sub(r"^(?:不能吃|不能喝|不吃|不喝|只能吃|只能喝)","",chunk)
            chunk=re.sub(r"^(?:关于|对于|至于|的|把|将|按)","",chunk).rstrip("的")
            chunk=re.sub(r"(?:是什么|有哪些|有何|多少|怎么|如何|什么|吗|相关|有关|方面|两项|两种|各项)+$","",chunk)
            if len(chunk)>=2:pieces.append(chunk)
    # A repeated short fragment contained in a stronger phrase of the same
    # utterance adds no separate evidence (e.g. 摄影作品编号 and 编号).
    pieces=[x for x in pieces if len(x)!=2 or not any(len(y)>2 and x in y for y in pieces)]
    return pieces

def _topic_match(question_parts, memory_parts):
    # A common 2-character suffix inside two longer phrases (e.g. 编号)
    # is not sufficient. Require a contiguous >=3-character Chinese phrase
    # or an entire short fragment aligned to a phrase boundary. English tokens
    # remain exact rather than accepting overlapping substrings.
    for q in question_parts:
        for m in memory_parts:
            if q.isascii() or m.isascii():
                if q==m:return True
                continue
            if min(len(q),len(m))>=3 and any(m.find(q[i:i+3])>=0 for i in range(len(q)-2)):return True
            if len(m)==2 and (q.startswith(m) or q.endswith(m)):return True
            if len(q)==2 and (m.startswith(q) or m.endswith(q)):return True
    return False

def confirmed_recall(db,owner,question):
    """Bounded topical confirmed memory; a shared generic bigram alone is not evidence."""
    import memory_origin
    terms=_topic_fragments(question)
    def relevant(text):return _topic_match(terms,_topic_fragments(text))
    # Filter topical candidates before the existing top-three ranking, so generic
    # distractors cannot evict a relevant confirmed row. Existing ACL stays first.
    values=recall(db,owner,question,topic_filter=relevant)
    ids=profile_local.active_ids(db,owner)
    rows={row[1]:row[0] for row in db.execute("SELECT id,content FROM entries WHERE kind='memory' ORDER BY id") if row[0] in ids}
    items=[];omitted=0
    for text in values:
        eid=rows.get(text)
        meta=memory_origin.get(db,eid) if eid is not None else None
        if not relevant(text) or not meta or meta["origin"] not in ("user_message","manual","corrected") or len(text)>100:
            omitted+=1;continue
        items.append({"id":eid,"text":text,"kind":meta["kind"],"source":memory_origin.describe(db,eid)})
    return {"count":len(items),"confirmed":[{"kind":x["kind"],"text":x["text"]} for x in items],"omitted":omitted}, {"items":items,"omitted":omitted}


def goals(db,session):
    return profile_local.active_goals(db,session)


def readable_rule(rule):
    """Skip malformed stored schedules only for passive reads and inbox scans.
    Mutation and rescheduling checks must still reject unverifiable data.
    """
    if (rule["kind"] not in ("reminder","brief","evening","plan")
            or rule["quiet"] not in (0,1)
            or not isinstance(rule["label"], str)
            or not isinstance(rule["clock"], str)
            or not re.fullmatch(r"(?:[01][0-9]|2[0-3]):[0-5][0-9]",rule["clock"])
            or not (rule["cadence"] in DAYS or
                    (rule["kind"]=="reminder" and rule["cadence"] in MONTHLY))):
        return False
    try:
        return datetime.fromisoformat(rule["created"]).tzinfo is not None
    except (ValueError, TypeError):
        return False


def briefing(db, now, *, step_notes=None):
    if step_notes is None:
        from goal_watch import ordered_step_notes
        step_notes=ordered_step_notes(db)
    now=now.astimezone(BJ)
    start=now.replace(hour=0,minute=0,second=0,microsecond=0)
    end=start+timedelta(days=1)
    def utc(t):
        return t.astimezone(UTC).isoformat()
    due=list(db.execute("""SELECT id,due,content FROM entries WHERE kind='task' AND done=0
        AND due IS NOT NULL AND julianday(due)<julianday(?) ORDER BY julianday(due),id""",(utc(end+timedelta(days=1)),)))
    result={'day':start.date().isoformat(),'late':[], 'today':[], 'tomorrow':[], 'completed':[], 'conflicts':[]}
    slots={}
    for row in due:
        date=datetime.fromisoformat(row['due']).astimezone(BJ)
        bucket='late' if date<now else 'today' if date<end else 'tomorrow'
        note=step_notes.get(row['id'])
        label=f"【{note}】{row['content']}" if note else row['content']
        result[bucket].append(f"{date:%m-%d %H:%M}  {label}")
        if note:result.setdefault('orderPending',[]).append(result[bucket][-1])
        if date>=now:
            slots.setdefault(date.replace(second=0,microsecond=0),[]).append(row['content'])
    # 周期提醒按现有预计入箱时点展示；简报、回顾和行动建议本身不是待办。
    recurring = []
    horizon = end + timedelta(days=1)
    for rule in db.execute("SELECT * FROM life_rules ORDER BY id"):
        if not readable_rule(rule):
            result["invalidRules"] = result.get("invalidRules",0)+1
            continue
        if rule["kind"] != "reminder":
            continue
        for scheduled,delivery in occurrences(rule,now):
            if now <= delivery < horizon:
                recurring.append((delivery,rule['id'],scheduled,rule['label']))
    result['recurringToday'],result['recurringTomorrow']=[],[]
    for delivery,_,scheduled,label in sorted(recurring):
        name='周期提醒 · '+label
        notice=f"（原定 {scheduled:%m-%d %H:%M}，免打扰顺延）" if scheduled!=delivery else ''
        key='recurringToday' if delivery<end else 'recurringTomorrow'
        result[key].append(f"{delivery:%m-%d %H:%M}  {name}{notice}")
        slots.setdefault(delivery.replace(second=0,microsecond=0),[]).append(name)
    result['conflicts']=[f"{k:%m-%d %H:%M}  "+' / '.join(v) for k,v in sorted(slots.items()) if len(v)>1]
    result['completed']=[r[0] for r in db.execute("""SELECT content FROM entries JOIN task_finished f
        ON entries.id=f.entry_id WHERE done=1 AND f.at>=? AND f.at<? ORDER BY f.at DESC""",
        (utc(start)[:19].replace('T',' '),utc(end)[:19].replace('T',' ')))]
    result['open']=db.execute("SELECT count(*) FROM entries WHERE kind='task' AND done=0 AND due IS NULL").fetchone()[0]
    return result


def summary(data, evening=False):
    a,b,c,d=(len(data[k]) for k in ('late','today','tomorrow','completed'))
    parts=[('晚间回顾' if evening else '今日简报')+' · '+data['day'],
           f"已完成 {d} 项，逾期 {a} 项，今日剩余 {b} 项，明日 {c} 项，未定时间 {data['open']} 项。"]
    if data.get("invalidRules"):
        parts.append(f"有 {data['invalidRules']} 条周期计划无法核对，未计入，请检查计划设置。")
    for key,label in [('conflicts','时间冲突'),('late','逾期'),('today','接下来'),('tomorrow','明日'),('completed','今日完成')]:
        if data[key] and (evening or key!='completed'):
            parts.append(label+'：'+'；'.join(x[:90] for x in data[key][:3]))
    for key,label in (('recurringToday','今日周期提醒（预计入箱）'),('recurringTomorrow','明日周期提醒（预计入箱）')):
        rows=data.get(key,())
        if rows:parts.append(label+'：'+'；'.join(x[:160] for x in rows[:3])+(f'；另有 {len(rows)-3} 项' if len(rows)>3 else ''))
    visible={row for key in ('late','today','tomorrow') for row in data[key][:3]}
    hidden=[row for row in data.get('orderPending',()) if row not in visible]
    if hidden:
        parts.append(f'另有 {len(hidden)} 项登记步骤顺序待协调，例如：'+hidden[0][:150])
    if data['conflicts']:
        parts.append('建议先核对冲突，确认后再改期。')
    elif data['late']:
        if data['late'][0] in data.get('orderPending',()):
            parts.append('建议先核对最早逾期事项的登记前序，再决定处理安排。')
        else:parts.append('建议先处理最早逾期的事项，再安排剩余任务。')
    elif evening and data['tomorrow']:
        parts.append('睡前可以先准备明天第一项任务需要的材料。')
    return '\n'.join(parts)


def occurrences(rule, now, *, future_days=8):
    # Beijing has no DST. Catch up the last 24h, including yesterday's quiet hours.
    now=now.astimezone(BJ)
    hour,minute=map(int,rule['clock'].split(':'))
    base=now.replace(hour=hour,minute=minute,second=0,microsecond=0)
    for delta in range(-2,future_days+1):
        due=base+timedelta(days=delta)
        if not day_matches(rule['cadence'],due) or due<datetime.fromisoformat(rule['created']):
            continue
        delivery=due
        if rule['quiet'] and (hour>=22 or hour<7):
            delivery=(due+timedelta(days=int(hour>=22))).replace(hour=7,minute=0)
        if rule['kind']!='reminder' and due.date()!=delivery.date():
            continue
        yield due,delivery


def dashboard(db, now):
    result=briefing(db,now)
    result['rules']=[]
    for row in db.execute("SELECT * FROM life_rules ORDER BY id"):
        # 月期的 31 日可能跨过无该日的月份，只在查看下次送达时扩大范围。
        if not readable_rule(row):
            result['rules'].append({**dict(row),'next':None,'invalid':True})
            continue
        future_days=62 if row['cadence'] in MONTHLY else 8
        upcoming=next((t for _,t in occurrences(row,now,future_days=future_days) if t>now),None)
        result['rules'].append({**dict(row),'next':upcoming.isoformat() if upcoming else None})
    return result


def change(db,p,now):
    if set(p)=={'action','id'} and p['action']=='remove' and type(p['id']) is int:
        return {'ok':bool(db.execute('DELETE FROM life_rules WHERE id=?',(p['id'],)).rowcount)}
    if set(p)!={'kind','label','clock','cadence','quiet'} or type(p['quiet']) is not bool:
        raise ValueError()
    if not all(isinstance(p[k],str) for k in ('label','clock','kind','cadence')):
        raise ValueError()
    label=p['label'].strip()
    if p['kind'] not in ('reminder','brief','evening','plan') or (p['cadence'] not in DAYS and not (p['kind']=='reminder' and p['cadence'] in MONTHLY)):
        raise ValueError()
    if not re.fullmatch(r'(?:[01]\d|2[0-3]):[0-5]\d',p['clock'],re.ASCII):
        raise ValueError()
    if p['kind']!='reminder':
        label={'brief':'今日简报','evening':'晚间回顾','plan':'每日行动建议'}[p['kind']]
        if p['quiet'] and p['clock']>='22:00':
            raise ValueError('简报请设置在 22:00 之前，或取消免打扰。')
    if not 1<=len(label)<=120:
        raise ValueError()
    if db.execute('SELECT count(*) FROM life_rules').fetchone()[0]>=50:
        raise ValueError('最多保留 50 条周期计划。')
    try:
        rule=db.execute('INSERT INTO life_rules(kind,label,clock,cadence,quiet,created) VALUES(?,?,?,?,?,?)',
                        (p['kind'],label,p['clock'],p['cadence'],p['quiet'],now.isoformat())).lastrowid
    except sqlite3.IntegrityError:
        raise ValueError('同一周期计划已存在。') from None
    return {'id':rule}


def collect(connect,now=None):
    now=(now or datetime.now(UTC)).astimezone(BJ)
    with closing(connect()) as db, db:
        if not db.execute('SELECT 1 FROM life_rules LIMIT 1').fetchone():
            return
        db.execute('BEGIN IMMEDIATE')
        for rule in db.execute('SELECT * FROM life_rules').fetchall():
            if not readable_rule(rule):
                continue
            for due,delivery in occurrences(rule,now):
                if not now-timedelta(hours=24)<delivery<=now:
                    continue
                if rule['quiet'] and (now.hour>=22 or now.hour<7):
                    continue
                if rule['kind']!='reminder' and due.date()!=now.date():
                    continue
                key=(rule['id'],due.isoformat())
                if db.execute('SELECT 1 FROM life_inbox WHERE rule_id=? AND scheduled=?',key).fetchone():
                    continue
                content=rule['label']
                if rule['kind']=='plan':
                    import day_plan
                    content=plan_text(day_plan.plan(db,None,now))
                elif rule['kind']!='reminder':
                    content=summary(briefing(db,now),rule['kind']=='evening')
                db.execute('INSERT INTO life_inbox(rule_id,scheduled,delivery,content) VALUES(?,?,?,?)',
                           (*key,delivery.astimezone(UTC).isoformat(),content))
