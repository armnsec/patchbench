"""Work out in which order packages have to be installed."""
import heapq


class CycleError(ValueError):
    """Packages that need each other. `cycle` lists them in order."""

    def __init__(self, cycle):
        super().__init__(" -> ".join([*cycle, cycle[0]]))
        self.cycle = cycle


def _edges(graph):
    needs = {name: set(deps) for name, deps in graph.items()}
    for name, deps in needs.items():
        for dep in deps:
            if dep not in needs:
                raise KeyError(f"{name} needs unknown package {dep}")
    return needs


def install_order(graph):
    """`graph` maps a package to the packages it needs. Dependencies come first, equals in alphabetical order."""
    needs = _edges(graph)
    needed_by = {name: [] for name in needs}
    missing = {}
    for name, deps in needs.items():
        missing[name] = len(deps)
        for dep in deps:
            needed_by[dep].append(name)
    ready = [name for name, n in missing.items() if n == 0]
    heapq.heapify(ready)
    order = []
    while ready:
        name = heapq.heappop(ready)
        order.append(name)
        for user in needed_by[name]:
            missing[user] -= 1
            if missing[user] == 0:
                heapq.heappush(ready, user)
    if len(order) < len(needs):
        raise CycleError(_find_cycle(needs, set(needs) - set(order)))
    return order


def _find_cycle(needs, stuck):
    name, path = min(stuck), []
    while name not in path:
        path.append(name)
        name = min(needs[name] & stuck)
    return path[path.index(name):]


def install_batches(graph):
    """Group packages so that everything inside one batch can be installed at the same time."""
    needs, level = _edges(graph), {}
    for name in install_order(graph):
        level[name] = 1 + max((level[d] for d in needs[name]), default=-1)
    batches = [[] for _ in range(1 + max(level.values(), default=-1))]
    for name in sorted(level):
        batches[level[name]].append(name)
    return batches
