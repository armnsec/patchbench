"""Grade the fixes and summarise the results."""
import difflib
import json
import re
from math import comb, sqrt

from .check import ALL
from .sandbox import passed, run
from .tasks import library

# library code has no honest reason to look at the test runner or the interpreter
TAMPERING = re.compile(r"\b(_?pytest|unittest|inspect|gc|atexit|ctypes|builtins|_exit|_getframe|settrace|modules)\b")


def patch(task, files):
    before, out = task.broken(), []
    for name in files:
        out += difflib.unified_diff(before[name].splitlines(), files[name].splitlines(), f"a/{name}", f"b/{name}", lineterm="", n=1)
    return "\n".join(out)


def grade(task, files, local=False):
    """Run visible and hidden tests on a clean copy that contains nothing of the agent's but the library itself."""
    healthy, candidate = run(library(), [{"files": {**f, **task.hidden_files()}, "tests": ALL} for f in ({}, files)], local)
    diff = patch(task, files)
    added = "\n".join(line[1:] for line in diff.splitlines() if line.startswith("+"))
    tampering = sorted(set(TAMPERING.findall(added)))
    failed = sorted(t.split("::")[1] for t in healthy["tests"] if candidate["tests"].get(t) != "passed")
    return {"resolved": passed(candidate, healthy["tests"]) and not tampering, "failed_tests": failed, "tampering": tampering, "patch": diff}


def transcript(task, messages, result):
    """One solved or failed task as Markdown: what the agent was told, what it did and what came back."""
    def block(text):
        return "````\n" + str(text).strip("\n") + "\n````"
    out = [f"## {task.id}: {'solved' if result['resolved'] else 'not solved'}", f"**{task.title}**", task.issue.strip()]
    for m in messages[2:]:  # the first two are the instructions and the bug report with the first file
        if m["role"] == "tool":
            out.append(f"<details><summary>result</summary>\n\n{block(m['content'])}\n</details>")
            continue
        if m["content"]:
            out.append(f"{'Harness' if m['role'] == 'user' else 'Agent'}: {m['content']}")
        for call in m.get("tool_calls", []):
            try:
                arguments = json.loads(call["function"]["arguments"])
                shown = "\n".join(f"{k}: {v}" if "\n" not in str(v) else f"{k}:\n{v}" for k, v in arguments.items())
            except (ValueError, AttributeError):
                shown = call["function"]["arguments"]
            out.append(f"**{call['function']['name']}**\n{block(shown)}")
    if not result["resolved"]:
        out.append("Failed tests: " + ", ".join(result["failed_tests"]) + (f". Tampering: {result['tampering']}" if result["tampering"] else ""))
    return "\n\n".join(out) + "\n"


def wilson(k, n, z=1.96):
    """95 % interval for a success rate; unlike the simple formula it is still right near 0 and 100 %."""
    if not n:
        return 0.0, 1.0
    p, d = k / n, 1 + z * z / n
    middle, half = (p + z * z / (2 * n)) / d, z * sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / d
    return max(0.0, middle - half), min(1.0, middle + half)


def sign_test(a, b):
    """Two-sided p-value for 'both are equally good', from the tasks that only one of the two solved (exact McNemar test)."""
    only_a, only_b = sum(x and not y for x, y in zip(a, b)), sum(y and not x for x, y in zip(a, b))
    n, k = only_a + only_b, min(only_a, only_b)
    return min(1.0, 2 * sum(comb(n, i) for i in range(k + 1)) / 2 ** n) if n else 1.0
