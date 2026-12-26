"""有界工具编排。模型只提供顺序，授权范围和依赖始终由宿主决定。"""
import json
import re
from tool_policy import permitted


def execute(steps, infer, guard):
    labels = permitted("workflow", propose=True)
    if not steps or not steps.keys() <= labels.keys():
        raise ValueError("工具未登记")
    graph = {name: {"用途": labels[name], "依赖": deps} for name,(deps,_) in steps.items()}
    # 无效计划只允许一次纠正，不把模型生成的参数带进工具。
    prompt = "按依赖为本次已授权的工具排序，每个恰好一次。只输出 JSON 字符串数组，不带参数或解释。"
    planner = "host"
    for attempt in range(2):
        guard()
        raw = infer(prompt,json.dumps(graph,ensure_ascii=False))
        guard()
        try:
            order = json.loads(re.sub(r"^```(?:json)?\s*|\s*```$", "", raw.strip()))
            if type(order)!=list or len(order)!=len(steps) or set(order)!=steps.keys():
                raise ValueError()
            if any(not set(steps[n][0])<=set(order[:i]) for i,n in enumerate(order)):
                raise ValueError()
            planner = "model"
            break
        except (ValueError,TypeError):
            order = list(steps)
            prompt += ' 上次格式或顺序不正确。只列出输入对象的全部键，先输出无依赖项，格式如 ["a","b"]。'
    results = {}
    while order:
        ready = next((n for n in order if set(steps[n][0]) <= results.keys()),None)
        if not ready:
            raise ValueError("工具依赖无法满足")
        guard()
        deps, fn = steps[ready]
        results[ready] = fn(*(results[n] for n in deps))
        order.remove(ready)
    guard()
    return dict(planner=planner,trace=list(results),results=results)
