"""Is the benchmark itself any good? Two checks.

validate: the bug is real, the visible tests do not give it away, a second correct fix is accepted, a tempting wrong
          fix is rejected
mutate:   break the correct solution in hundreds of small ways and count how many of them the tests notice
"""
import ast
import copy
import difflib

from .sandbox import passed, run
from .tasks import HIDDEN, REGRESSION, VISIBLE, library

ALL = [VISIBLE, HIDDEN, REGRESSION]


def validate(tasks, local=False):
    base, jobs, meaning = library(), [], []

    def add(task, name, files, tests):
        jobs.append({"files": {**files, **task.hidden_files()}, "tests": tests})
        meaning.append((task.id, name))
    for t in tasks:
        add(t, "healthy", base, ALL)
        add(t, "broken_visible", t.broken(), [VISIBLE])
        add(t, "broken_hidden", t.broken(), [HIDDEN])
        if t.alternative:
            add(t, "alternative", t.fixed_by(t.alternative), ALL)
        if t.wrong:
            add(t, "wrong", t.fixed_by(t.wrong), ALL)
    out = {t.id: {} for t in tasks}
    for (task, name), result in zip(meaning, run(base, jobs, local)):
        out[task][name] = result
    report = {}
    for t in tasks:
        r = out[t.id]
        hidden = r["broken_hidden"]
        problems = [text for text, bad in [
            ("the healthy library fails", not passed(r["healthy"])),
            ("the visible tests give the bug away", not passed(r["broken_visible"])),
            ("the hidden tests miss the bug", passed(hidden)),
            ("the hidden tests cannot run on the broken library", hidden["code"] not in (0, 1, "timeout")),
            ("a correct fix is rejected", "alternative" in r and not passed(r["alternative"])),
            ("a wrong fix is accepted", "wrong" in r and passed(r["wrong"])),
        ] if bad]
        report[t.id] = {"ok": not problems, "problems": problems,
                        "hidden_tests": sum(name.startswith("tests.test_hidden") for name in r["healthy"]["tests"]),
                        "caught_by": "timeout" if hidden["code"] == "timeout" else sum(v == "failed" for v in hidden["tests"].values()),
                        "alternative_fix": bool(t.alternative), "wrong_fix": bool(t.wrong)}
        if problems:
            report[t.id]["output"] = {k: v["output"][-1500:] for k, v in r.items()}
    return report


# ---------- mutation testing ----------

SWAP = {ast.Lt: ast.LtE, ast.LtE: ast.Lt, ast.Gt: ast.GtE, ast.GtE: ast.Gt, ast.Eq: ast.NotEq, ast.NotEq: ast.Eq, ast.In: ast.NotIn,
        ast.NotIn: ast.In, ast.Is: ast.IsNot, ast.IsNot: ast.Is, ast.Add: ast.Sub, ast.Sub: ast.Add, ast.Mult: ast.FloorDiv,
        ast.Div: ast.Mult, ast.FloorDiv: ast.Mult, ast.Mod: ast.Mult, ast.And: ast.Or, ast.Or: ast.And}


def _variants(node):
    """Yield functions that damage this syntax node in place."""
    if isinstance(node, ast.Compare) and type(node.ops[0]) in SWAP:
        yield lambda n: n.ops.__setitem__(0, SWAP[type(n.ops[0])]())
    if isinstance(node, (ast.BinOp, ast.BoolOp, ast.AugAssign)) and type(node.op) in SWAP:
        yield lambda n: setattr(n, "op", SWAP[type(n.op)]())
    if isinstance(node, ast.Constant) and type(node.value) is int:
        yield lambda n: setattr(n, "value", n.value + 1)
    if isinstance(node, ast.Constant) and type(node.value) is bool:
        yield lambda n: setattr(n, "value", not n.value)
    if isinstance(node, (ast.If, ast.While, ast.IfExp)):
        yield lambda n: setattr(n, "test", ast.UnaryOp(ast.Not(), n.test))
    if isinstance(node, ast.Return) and node.value is not None:
        yield lambda n: setattr(n, "value", ast.Constant(None))


def mutants(source, lines):
    """Damaged copies of `source`, one small change each, inside the functions that contain `lines` or use a
    constant defined there."""
    tree = ast.parse(source)
    changed = {t.id for n in tree.body if isinstance(n, ast.Assign) and n.lineno in lines for t in n.targets if isinstance(t, ast.Name)}
    functions = [f for f in ast.walk(tree) if isinstance(f, ast.FunctionDef)
                 and (any(f.lineno <= i <= f.end_lineno for i in lines)
                      or any(isinstance(n, ast.Name) and n.id in changed for n in ast.walk(f)))]
    inside = {id(n) for f in functions for n in ast.walk(f)}
    nodes, seen = list(ast.walk(tree)), {ast.unparse(tree)}

    def emit(changed):
        text = ast.unparse(changed)
        if text not in seen:
            seen.add(text)
            yield text
    for i, node in enumerate(nodes):
        if id(node) not in inside:
            continue
        for damage in _variants(node):
            clone = copy.deepcopy(tree)
            damage(list(ast.walk(clone))[i])
            yield from emit(clone)
        for k, child in enumerate(getattr(node, "body", None) or [] if isinstance(getattr(node, "body", None), list) else []):
            is_text = isinstance(child, ast.Expr) and isinstance(child.value, ast.Constant)
            if isinstance(child, (ast.Expr, ast.Assign, ast.AugAssign, ast.Raise, ast.Continue)) and not is_text:
                clone = copy.deepcopy(tree)
                list(ast.walk(clone))[i].body[k] = ast.Pass()
                yield from emit(clone)


def mutate(tasks, local=False):
    base, jobs, owner = library(), [], []
    for t in tasks:
        for name in sorted({c["file"] for c in t.change}):
            source = base[name]
            lines = [source[:source.index(c["good"])].count("\n") + 1 + k for c in t.change if c["file"] == name
                     for k in range(c["good"].count("\n"))]
            for text in mutants(source, lines):
                jobs.append({"files": {name: text, **t.hidden_files()}, "tests": ["-x", *ALL], "timeout": 10})
                owner.append((t.id, name, text))
    report = {t.id: {"mutants": 0, "caught": 0, "survivors": []} for t in tasks}
    for at in range(0, len(jobs), 120):
        for (task, name, text), result in zip(owner[at:at + 120], run(base, jobs[at:at + 120], local, workers=6)):
            r = report[task]
            r["mutants"] += 1
            if passed(result):
                before = ast.unparse(ast.parse(base[name])).splitlines()
                change = [d for d in difflib.unified_diff(before, text.splitlines(), lineterm="", n=0) if d[0] in "+-" and d[:3] not in ("+++", "---")]
                r["survivors"].append(change)
            else:
                r["caught"] += 1
    return report
