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

    def restore(self, checkpoint, valid):
        """只恢复当前授权图内仍有效且依赖完整的只读观察。"""
        self.guard()
        validate_batch(list(checkpoint), self.steps, self.results)
        retained = set()
        for name in self.default:
            if name in checkpoint and retained.issuperset(self.steps[name][0]):
                if valid(name, checkpoint[name]):
                    retained.add(name)
        self.guard()
        for name in list(checkpoint):
            if name not in retained:
                del checkpoint[name]
        self.results.update(checkpoint)

    def plan(self, targets):
        """从已授权的目标反推必需工具，略过已有结果和无关分支。"""
        validate_batch(targets, self.steps)
        needed = set(targets).difference(self.results)
        for name in reversed(self.default):
            if name in needed:
                needed.update(d for d in self.steps[name][0] if d not in self.results)
        return [name for name in self.default if name in needed]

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
