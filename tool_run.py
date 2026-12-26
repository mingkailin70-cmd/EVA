"""宿主绑定函数、范围和依赖。模型只选择已授权的工具名称。"""
from graphlib import TopologicalSorter


def validate_batch(names, allowed, done=()):
    if (type(names) is not list or len(names)>len(allowed)
            or any(type(n) is not str or n not in allowed or n in done for n in names)
            or len(set(names))!=len(names)):
        raise ValueError("工具未授权或重复")


class ToolRun:
    def __init__(self, allowed, steps, guard):
        self.guard = guard
        self.results = {}
        validate_batch(list(steps),allowed)
        self.steps = {k:(tuple(deps),fn) for k,(deps,fn) in steps.items()}
        graph = {}
        for k,(deps,fn) in self.steps.items():
            validate_batch(list(deps),self.steps)
            if not callable(fn):
                raise ValueError("工具不可用")
            graph[k] = deps
        # 执行任何工具前拒绝循环，包括有独立可运行节点的图。
        self.default = list(TopologicalSorter(graph).static_order())

    def dispatch(self, names):
        validate_batch(names,self.steps,self.results)
        ready = set(self.results)
        for name in names:
            if not ready.issuperset(self.steps[name][0]):
                raise ValueError("工具依赖未满足")
            ready.add(name)
        for name in names:
            self.guard()
            deps,fn = self.steps[name]
            value = fn(*(self.results[d] for d in deps))
            self.guard()
            self.results[name] = value
