"""宿主绑定函数、范围和依赖。模型只选择已授权的工具名称。"""
from graphlib import TopologicalSorter


def validate_batch(names, allowed, done=()):
    if (type(names) is not list or len(names)>len(allowed)
            or any(type(n) is not str or n not in allowed or n in done for n in names)
            or len(set(names))!=len(names)):
        raise ValueError("工具未授权或重复")


def _dependency_order(graph):
    # graphlib 会补入未登记的前置节点，先校验以免隐式扩大授权。
    for deps in graph.values():
        validate_batch(list(deps), graph)
    return list(TopologicalSorter(graph).static_order())


def _required(graph, targets, order, done):
    validate_batch(targets, graph)
    needed = set(targets).difference(done)
    for name in reversed(order):
        if name in needed:
            needed.update(d for d in graph[name] if d not in done)
    return [name for name in order if name in needed]


def dependency_plan(graph, targets, allowed):
    """先核对依赖图，再检查每个必需工具的授权范围。"""
    names = _required(graph, targets, _dependency_order(graph), ())
    validate_batch(names, allowed)
    return names


class ToolRun:
    def __init__(self, allowed, steps, guard):
        self.guard = guard
        self.results = {}
        validate_batch(list(steps),allowed)
        self.steps = {k:(tuple(deps),fn) for k,(deps,fn) in steps.items()}
        if any(not callable(fn) for deps,fn in self.steps.values()):
            raise ValueError("工具不可用")
        self._graph = {k:deps for k,(deps,fn) in self.steps.items()}
        self.default = _dependency_order(self._graph)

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
        return _required(self._graph, targets, self.default, self.results)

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
