"""只给本地模型候选编号和统计量，时间由日程引擎计算。"""
from contextlib import closing
from datetime import datetime, timezone
import json

import life
import reschedule


def snapshot(connect, owner, now):
    with closing(connect()) as db:
        db.execute("BEGIN")
        if not life.allowed(db,owner):
            raise ValueError("请先允许当前会话读取记忆。")
        ids = db.execute("""SELECT DISTINCT g.id FROM goals g JOIN goal_steps s ON s.goal_id=g.id
                            JOIN entries e ON e.id=s.entry_id WHERE NOT g.stopped AND NOT e.done
                            ORDER BY g.id DESC LIMIT 13""").fetchall()
        if len(ids)>12:
            raise ValueError("进行中的目标超过 12 个，请按单个目标预览。")
        return [reschedule.preview(db,owner,row[0],now) for row in ids]


def recommend(connect, owner, infer):
    now = datetime.now(timezone.utc)
    before = snapshot(connect,owner,now)
    options = [dict(id=g["id"], moves=len(g["items"]), warnings=len(g["advisories"]),
                    earliest=min(i["due"] for i in g["items"]))
               for g in before if g["items"]]
    if not options:
        return {"note":"未来七天暂无可以自动调整的时段，请查看各目标的提醒。"}
    answer = infer('从候选中选一个优先重排的目标，优先最早可行动的目标，其次调整项多的。仅返回 JSON 对象 {"id":整数}。',
                   json.dumps(options))
    try:
        pick = json.loads(answer)["id"]
        if type(pick) is not int or pick not in {g["id"] for g in options}:
            raise ValueError()
    except (ValueError,KeyError,TypeError) as exc:
        raise ValueError("本机模型未选出有效目标，请按目标预览。") from exc
    if snapshot(connect,owner,now)!=before:
        raise ValueError("日程已变化，请重新检查。")
    g=next(x for x in before if x["id"]==pick)
    return {"id":pick,"count":len(g["items"]),"title":g["title"]}


def card_lines(connect,owner,gid):
    with closing(connect()) as db:
        db.execute("BEGIN")
        g=reschedule.preview(db,owner,gid,datetime.now(timezone.utc))
        rows=db.execute("""SELECT e.content,e.due FROM goal_steps s JOIN entries e ON e.id=s.entry_id
                           WHERE s.goal_id=? AND NOT e.done ORDER BY e.due LIMIT 12""",(gid,))
        lines=[g["title"],"当前安排（北京时间，最多 12 项）"]
        for title,due in rows:
            at=datetime.fromisoformat(due).astimezone(life.BJ).strftime("%m/%d %H:%M") if due else "未安排"
            lines.append(f"{at}  {title}")
        lines.append(f"可调整 {len(g['items'])} 项 · 请在工作台预览和确认")
        return lines
