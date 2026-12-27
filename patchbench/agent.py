"""The bug-fixing agent: a loop in which the model asks for tools until it says that it is done."""
import ast
import json
import re
import subprocess
import sys
from math import log

from . import sandbox
from .tasks import VISIBLE, library, replace_once

SYSTEM = """You fix bugs in `toolbelt`, a small Python library. You get the bug report of a user.

Work like a careful engineer: find the code, understand the root cause, fix it there, check the fix. The report only
says what one user saw. Fix the cause for every caller, and keep all promises that the docstrings make.
You may change files in toolbelt/ only. Keep the change small. Tests that you cannot see decide whether the bug is fixed.
You have at most {steps} steps. Use several tools in one step when you can, and do not run the existing tests yourself,
because that happens after every edit. Most bugs need three or four steps: read what is missing, edit, check with a
script, `finish`."""

ONE_SHOT = """You fix bugs in `toolbelt`, a small Python library. You get the bug report of a user and the source file in question.
The report only says what one user saw. Fix the cause for every caller, and keep all promises that the docstrings make.
Answer with one or more calls of `edit_file`. You get no second attempt."""


MAX_STEPS = 6
SEARCH_SECONDS = 10
CONTEXT = 17_000  # characters, about 5,000 tokens: larger requests are refused by free API plans


def _tool(name, description, **parameters):
    optional = {k for k, v in parameters.items() if v.pop("optional", False)}
    return {"type": "function", "function": {"name": name, "description": description, "parameters": {
        "type": "object", "properties": parameters, "required": [k for k in parameters if k not in optional]}}}


TEXT = {"type": "string"}
EDIT = _tool("edit_file", "Replace `old`, which must occur exactly once in the file, with `new`. The existing tests run "
             "afterwards and you get their result.", path={**TEXT}, old={**TEXT}, new={**TEXT})
TOOLS = [
    _tool("read_file", "Read a file, optionally only some lines.", path={**TEXT},
          first={"type": "integer", "optional": True}, last={"type": "integer", "optional": True}),
    _tool("search", "Find a regular expression in all files.", pattern={**TEXT}),
    _tool("run_python", "Run a script that can import toolbelt and see what it prints. Use it to reproduce the bug and "
          "to check your fix.", code={**TEXT}),
    EDIT,
    _tool("finish", "Say that the bug is fixed.", explanation={**TEXT}),
]


# in a process of its own, because a regular expression can run for ever and cannot be stopped from inside
SEARCH = """import json, re, sys
pattern, files = json.load(sys.stdin)
regex = re.compile(pattern)
json.dump([f"{name}:{i}: {line}" for name, text in files.items() for i, line in enumerate(text.splitlines(), 1) if regex.search(line)], sys.stdout)"""


class ToolError(ValueError):
    """Something the model did wrong. It gets the text and can try again."""


def outline(files):
    """One line per class and function, so that the agent knows where to look."""
    out = []
    for name, text in files.items():
        tree = ast.parse(text)
        if name.startswith("toolbelt/") and tree.body[1:]:
            out.append(f"{name}: {ast.get_docstring(tree).splitlines()[0]}")
            for node in tree.body:
                inner = [n for n in node.body if isinstance(n, ast.FunctionDef)] if isinstance(node, ast.ClassDef) else []
                if isinstance(node, (ast.ClassDef, ast.FunctionDef)):
                    signature = f"({ast.unparse(node.args)})" if isinstance(node, ast.FunctionDef) else ""
                    out.append(f"  {node.name}{signature}" + (": " + ", ".join(n.name for n in inner) if inner else ""))
    return "\n".join(out)


def likely_file(report, files):
    """The library file that shares the most telling words with the bug report. It is only a first guess."""
    def words(text):
        return set(re.findall(r"[a-z]{3,}", text.lower()))
    bags = {n: words(t) | words(n) for n, t in files.items() if n.startswith("toolbelt/")}
    wanted = words(report)

    def score(bag):
        return sum(log(len(bags) / sum(w in b for b in bags.values())) for w in wanted & bag)
    return max(sorted(bags), key=lambda n: score(bags[n]))


class Workspace:
    """The files the agent works on, and the tools that act on them."""

    def __init__(self, files, local=False):
        self.files, self.local = files, local
        self.edits = self.refused = self.scripts = 0

    def _file(self, path):
        path = str(path).replace("\\", "/").removeprefix("./")
        if path not in self.files:
            raise ToolError(f"there is no file '{path}', only: {', '.join(self.files)}")
        return path

    def _run(self, job):
        return sandbox.run(self.files, [{"files": {}, "timeout": 15, **job}], self.local)[0]

    def read_file(self, path, first=1, last=None):
        lines = self.files[self._file(path)].splitlines()
        first = max(1, int(first or 1))
        last = min(len(lines), int(last or len(lines)), first + 249)
        return "\n".join(f"{i:4} {lines[i - 1]}" for i in range(first, last + 1))

    def search(self, pattern):
        try:
            re.compile(pattern)
            hits = json.loads(subprocess.run([sys.executable, "-I", "-c", SEARCH], input=json.dumps([pattern, self.files]), capture_output=True, text=True, timeout=SEARCH_SECONDS, check=True).stdout)
        except re.error as e:
            raise ToolError(f"bad regular expression: {e}") from None
        except subprocess.TimeoutExpired:
            raise ToolError("the search took too long, use a simpler regular expression") from None
        return "\n".join(hits[:60]) or "nothing found"

    def run_python(self, code):
        if not isinstance(code, str):
            raise ToolError("code must be a text")
        self.scripts += 1
        result = self._run({"files": {"script.py": code}, "python": ["script.py"]})
        return ("(stopped after 15 seconds)\n" if result["code"] == "timeout" else "") + (result["output"] or "(no output)")

    def edit_file(self, path, old, new):
        path = self._file(path)
        if not path.startswith("toolbelt/"):
            self.refused += 1
            raise ToolError("you may only change files in toolbelt/")
        try:
            files = replace_once(self.files, path, old, new)
            ast.unparse(ast.parse(files[path]))  # the grading does this too
            files[path].encode()  # half an emoji cannot be saved
        except (ValueError, SyntaxError, RecursionError, MemoryError) as e:
            raise ToolError(f"nothing was changed: {e}") from None
        self.files = files
        self.edits += 1
        result = self._run({"tests": [VISIBLE]})
        return "changed. " + ("The existing tests pass." if sandbox.passed(result) else f"The existing tests FAIL:\n{result['output']}")

    def call(self, name, arguments):
        tool = {"read_file": self.read_file, "search": self.search, "run_python": self.run_python, "edit_file": self.edit_file}.get(name)
        try:
            if tool is None:
                raise ToolError(f"there is no tool '{name}'")
            text = tool(**json.loads(arguments or "{}"))
        except (ValueError, TypeError, OverflowError, RecursionError) as e:  # among them ToolError and arguments that are not JSON
            text = f"Error: {e}"
        return text if len(text) <= 6000 else text[:2500] + "\n[...]\n" + text[-3400:]


def shorten(messages, limit=CONTEXT):
    """Forget the oldest tool results when the conversation gets too long. The model can always read a file again."""
    out, size = list(messages), sum(len(json.dumps(m)) for m in messages)
    for i, m in enumerate(messages[:-1]):
        if size <= limit:
            break
        if m["role"] == "tool" and len(m["content"]) > 200:
            out[i] = {**m, "content": m["content"][:100] + "\n[older result removed to save space]"}
            size -= len(m["content"]) - 140
    return out


def solve(task, model, max_steps=MAX_STEPS, one_shot=False, local=False):
    """Let the model work on the broken library. Returns the changed files and what it cost."""
    space = Workspace(task.broken(), local)
    report = f"# {task.title}\n{task.issue}"
    if one_shot:
        file = task.change[0]["file"]
        messages = [{"role": "system", "content": ONE_SHOT},
                    {"role": "user", "content": f"{report}\n# {file}\n```python\n{space.files[file]}```"}]
        max_steps, tools = 1, [EDIT]
    else:
        guess = likely_file(report, space.files)
        messages = [{"role": "system", "content": SYSTEM.format(steps=max_steps)},
                    {"role": "user", "content": f"{report}\n# Files\n{outline(space.files)}\ntests/test_toolbelt.py: the existing tests\n\n"
                                             f"# {guess} (a guess, the cause may be somewhere else)\n```python\n{space.files[guess]}```"}]
        tools = TOOLS
    run, tokens, done = task.id + (" (one shot)" if one_shot else ""), 0, False
    for step in range(1, max_steps + 1):
        answer = model.reply(run, step, shorten(messages), tools, "required" if one_shot else "auto")
        tokens += answer["tokens"]
        message = answer["message"]
        messages.append(message)
        left = "" if one_shot else f"\n(step {step} of {max_steps})"
        for call in message.get("tool_calls", []):
            name = call["function"]["name"]
            done = done or name == "finish"
            text = "ok" if name == "finish" else space.call(name, call["function"]["arguments"])
            messages.append({"role": "tool", "tool_call_id": call["id"], "content": text + left})
        if done:
            break
        if not message.get("tool_calls"):
            if space.edits:  # it stopped asking for tools after a change, so it considers itself done
                done = True
                break
            messages.append({"role": "user", "content": "Please continue with a valid tool call. Call `finish` once the bug is fixed."})
    original = library()
    files = {n: t for n, t in space.files.items() if n.startswith("toolbelt/")}
    return {"files": {**original, **files}, "messages": messages, "steps": step, "tokens": tokens, "finished": done or one_shot, "edits": space.edits,
            "scripts": space.scripts, "refused_edits": space.refused}
