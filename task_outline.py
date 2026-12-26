"""模型只提议只读工具顺序。这里不签发授权，也不接收工具参数。"""
import json
from planner_route import TokenLimit

TOOLS = ("web.search", "project.search_passages", "plan.review")
PROMPT = """按用户明确要求选择工具并排序。web.search 查公开网页，project.search_passages 查本地项目文件，plan.review 复盘日程或目标进度。仅输出 JSON 字符串数组，每项必须是 available 中的工具名，按执行顺序、不重复、不带参数。不要补充未要求的操作。需求含糊、未指明要读取的资料或无法处理就输出 []。用户需求如下：\n"""


def outline(data, infer):
    question = data.get("question")
    if (set(data) != {"question"} or not isinstance(question, str)
            or not question.strip() or len(question) > 360):
        raise ValueError()
    raw = json.dumps(dict(available=TOOLS, completed=[]))
    try:
        reply = infer(PROMPT + question.strip(), raw)
    except TokenLimit as exc:
        raise ValueError() from exc
    if not isinstance(reply, str):
        raise ValueError()
    try:
        steps = json.loads(reply)
    except RecursionError as exc:
        raise ValueError() from exc
    if steps == []:
        return dict(steps=[], state="clarify", writes=0,
                    note="需要查公开网页、检索本地项目，还是复盘日程？请补充对象和目标后重新拆解。")
    if (type(steps) is not list or not 1 <= len(steps) <= len(TOOLS)
            or any(step not in TOOLS for step in steps) or len(set(steps)) != len(steps)):
        raise ValueError()
    return dict(steps=steps, selectedBy="model", writes=0)
