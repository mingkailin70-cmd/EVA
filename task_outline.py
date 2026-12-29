"""模型只提议只读工具顺序。这里不签发授权，也不接收工具参数。"""
import json
from planner_route import TokenLimit

TOOLS = ("web.search", "project.search_passages", "plan.review")
PROMPT = """按用户明确要求选择工具并排序。web.search 查公开网页，project.search_passages 查本地项目文件，plan.review 复盘日程、目标进度或今日完成记录（具体范围交由用户确认）。仅输出 JSON 字符串数组，每项必须是 available 中的工具名，按执行顺序、不重复、不带参数。不要补充未要求的操作。需求含糊、未指明要读取的资料或无法处理就输出 []。用户需求如下：\n"""


def _remaining(data):
    # 浏览器进度仅用于建议，不是宿主执行凭据。拒绝正文、错误详情和额外字段。
    if set(data) != {"order", "results"}:
        raise ValueError()
    order, results = data["order"], data["results"]
    if (type(order) is not list or type(results) is not list
            or not 0 < len(results) < len(order) <= len(TOOLS)
            or any(t not in TOOLS for t in order) or len(set(order)) != len(order)):
        raise ValueError()
    completed = []
    for name, row in zip(order, results):
        if type(row) is not dict or set(row) != {"state", "count"}:
            raise ValueError()
        state, count = row["state"], row["count"]
        if (state not in ("ok", "empty", "failed", "skipped", "partial")
                or (state == "partial" and name != "project.search_passages")
                or type(count) is not int or not 0 <= count <= 99
                or (state not in ("ok", "partial") and count != 0)):
            raise ValueError()
        completed.append(f"{name} {state} {count}")
    return order[len(results):], completed


def outline(data, infer):
    if "results" in data:
        allowed, completed = _remaining(data)
        prompt = ("只对 available 的全部剩余工具排序。completed 表示已结束的工具、状态和结果数量。"
                  "partial 表示仅部分匹配或展示不全，不能视为完整依据。上游检索不完整、失败、为空或跳过时，先做不依赖资料的日程复盘 plan.review（若可用），"
                  "其余尽量保持原顺序。不得重试。只返回 JSON 字符串数组。")
    else:
        return _initial(data, infer)
    return _propose(prompt, allowed, completed, infer)


def _initial(data, infer):
    question = data.get("question")
    if (set(data) != {"question"} or not isinstance(question, str)
            or not question.strip() or len(question) > 360):
        raise ValueError()
    return _propose(PROMPT + question.strip(), TOOLS, [], infer)


def _propose(prompt, allowed, completed, infer):
    raw = json.dumps(dict(available=allowed, completed=completed))
    try:
        reply = infer(prompt, raw)
    except TokenLimit as exc:
        raise ValueError() from exc
    if not isinstance(reply, str):
        raise ValueError()
    # 只接受完整的单个 JSON 代码块，不从说明文字中搜取局部指令。
    reply = reply.strip()
    if reply.startswith("```json\n") and reply.endswith("\n```"):
        reply = reply[8:-4]
    try:
        steps = json.loads(reply)
    except RecursionError as exc:
        raise ValueError() from exc
    if steps == [] and not completed:
        return dict(steps=[], state="clarify", writes=0,
                    note="需要查公开网页、检索本地项目，还是复盘日程？请补充对象和目标后重新拆解。")
    if (type(steps) is not list or not 1 <= len(steps) <= len(allowed)
            or (completed and len(steps) != len(allowed))
            or any(step not in allowed for step in steps) or len(set(steps)) != len(steps)):
        raise ValueError()
    return dict(steps=steps, selectedBy="model", writes=0)
