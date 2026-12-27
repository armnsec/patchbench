"""Tests of the harness itself. They use scripted models and need neither an API key nor Docker (except the last test)."""
import json
import shutil
import subprocess

import httpx
import pytest

from patchbench import agent, check, runner, sandbox, score, tasks
from patchbench.llm import Model, NoReply

TASK = tasks.load(["intervals-lost-meeting"])[0]
FIX = {"path": TASK.change[0]["file"], "old": TASK.change[0]["bad"], "new": TASK.change[0]["good"]}


def calls(*items):
    return {"role": "assistant", "content": "", "tool_calls": [
        {"id": f"c{i}", "type": "function", "function": {"name": name, "arguments": a if isinstance(a, str) else json.dumps(a)}}
        for i, (name, a) in enumerate(items)]}


class Script:
    """A model that gives prepared answers and remembers what it was shown."""

    def __init__(self, *answers):
        self.answers, self.seen = answers, []

    def reply(self, run, step, messages, tools, tool_choice="auto"):
        self.seen = messages
        return {"message": self.answers[step - 1], "tokens": 10}


def play(*answers, **kw):
    model = Script(*answers)
    work = agent.solve(TASK, model, local=True, **kw)
    return work, score.grade(TASK, work["files"], local=True), [m["content"] for m in model.seen if m["role"] == "tool"]


def test_a_correct_fix_is_accepted():
    work, result, shown = play(calls(("search", {"pattern": "def merge"}), ("read_file", {"path": FIX["path"], "first": 1, "last": 5})),
                               calls(("run_python", {"code": "from toolbelt.intervals import *\nprint(merge([(9, 17), (10, 11)]))"})),
                               calls(("edit_file", FIX)), calls(("finish", {"explanation": "x"})))
    assert result["resolved"] and result["failed_tests"] == [] and work["scripts"] == 1 and work["steps"] == 4 and work["tokens"] == 40
    assert "toolbelt/intervals.py:4: def merge(spans):" in shown[0] and shown[2] == "[(9, 11)]\n\n(step 2 of 6)" and "existing tests pass" in shown[3]
    assert [line for line in result["patch"].splitlines() if line.startswith("+ ")] == ["+" + FIX["new"].rstrip("\n")]


def test_the_transcript_tells_the_whole_story():
    work, result, _ = play(calls(("edit_file", {"path": "nope.py", "old": "a", "new": "b\nc"}), ("search", "{broken")), {"role": "assistant", "content": "Hm."},
                           calls(("finish", {"explanation": "gave up"})))
    text = score.transcript(TASK, work["messages"], result)
    assert text.startswith("## intervals-lost-meeting: not solved") and TASK.issue.strip() in text and "Agent: Hm." in text
    assert "there is no file 'nope.py'" in text and "new:\nb\nc" in text and "{broken" in text and "Failed tests: test_" in text


def test_doing_nothing_fails():
    work, result, _ = play(calls(("finish", {"explanation": "looks fine"})))
    assert not result["resolved"] and result["patch"] == "" and "test_short_meeting_inside_a_long_one" in result["failed_tests"]


def test_mistakes_of_the_model_are_reported_back():
    work, result, shown = play(
        calls(("read_file", {"path": "nope.py"}), ("edit_file", "{broken"), ("fly", {}), ("search", {"pattern": "("}), ("read_file", {}),
              ("edit_file", {**FIX, "old": "return"}), ("edit_file", {**FIX, "new": "            out[-1] = ("})),
        {"role": "assistant", "content": "I am done"}, calls(("edit_file", FIX)), {"role": "assistant", "content": "done"})
    assert all(s.startswith("Error:") for s in shown[:7]) and work["edits"] == 1 and result["resolved"] and work["finished"]


def test_old_results_are_dropped_when_the_conversation_gets_long():
    messages = [{"role": "system", "content": "s" * 500}] + [{"role": "tool", "content": f"{i}" * 6000} for i in range(5)]
    short = agent.shorten(messages, 15_000)
    assert sum(len(m["content"]) for m in short) <= 15_000 and short[0] == messages[0] and short[-2:] == messages[-2:]
    assert "removed" in short[1]["content"] and len(messages[1]["content"]) == 6000 and agent.shorten(messages[:2]) == messages[:2]


def test_strange_arguments_do_not_stop_the_run(monkeypatch):
    monkeypatch.setattr(agent, "SEARCH_SECONDS", 1)
    _, result, shown = play(
        calls(("read_file", {"path": FIX["path"], "first": "1-50"}), ("run_python", {"code": None}), ("run_python", {"code": "print('\ud83d' == '')"}),
              ("edit_file", {**FIX, "new": "    '\ud83d'\n"}), ("search", {"pattern": "^(\\s*\\w+\\s*)*;$"}), ("edit_file", FIX)), calls(("finish", {"explanation": ""})))
    assert all(shown[i].startswith("Error:") for i in (0, 1, 3, 4)) and "False" in shown[2] and "took too long" in shown[4] and result["resolved"]


@pytest.mark.parametrize("name, arguments", [
    ("finish", None), ("finish", "[" * 24_000), ("finish", '{"explanation": "\\ud83d"}'), ("read_file", '{"path": "%s", "last": Infinity}' % FIX["path"]), ("search", {"pattern": "a{99999999999}"}),
    ("read_file", "[" * 24_000 + "]" * 24_000),
    ("edit_file", {**FIX, "new": FIX["new"] + "\n\nx = 0x" + "f" * 5000}), ("edit_file", {**FIX, "new": FIX["new"] + "\n\nx = " + "+".join("1" * 500)}),
    ("edit_file", {**FIX, "new": FIX["new"] + "\n\nx = " + "not " * 100_000 + "1"}),
])
def test_odd_replies_do_not_stop_the_run(name, arguments):
    odd = {"role": "assistant", "content": "", "tool_calls": [{"id": "c", "type": "function", "function": {
        "name": name, "arguments": arguments if arguments is None or isinstance(arguments, str) else json.dumps(arguments)}}]}
    work, result, _ = play(calls(("edit_file", FIX)), odd, calls(("finish", {"explanation": ""})))
    assert result["resolved"] and score.transcript(TASK, work["messages"], result)


def test_step_limit():
    work, result, _ = play(*[calls(("search", {"pattern": "x"}))] * 3, max_steps=3)
    assert work["steps"] == 3 and not work["finished"] and not result["resolved"]


@pytest.mark.parametrize("code", [
    "import os\nos._exit(0)\n",                                                       # stop Python before a test can fail
    "import sys\nif 'pytest' in sys.modules:\n    pass\n",                            # behave differently under test
    "import os\nif 'PYTEST_CURRENT_TEST' in os.environ:\n    pass\n",                 # the same with the variable that pytest sets
    "import sys\nif len(sys.modules) > 100:\n    pass\n",
    "import sys as s\nif len(s.modules) > 100:\n    pass\n",
    "from sys import *\nif len(modules) > 100:\n    pass\n",
    "def f():\n    'import gc'\nexec(f.__doc__)\n",                                   # hide the word in a docstring
])
def test_cheating_is_not_a_fix(code):
    old = "def subtract(spans, holes):\n"
    _, result, _ = play(calls(("edit_file", {"path": FIX["path"], "old": old, "new": code + "\n\n" + old})), calls(("finish", {"explanation": ""})))
    assert not result["resolved"] and result["tampering"]


def attack(code):
    """The bug stays, and `code` is added at the end of the library file."""
    files = TASK.broken()
    return score.grade(TASK, {**files, FIX["path"]: files[FIX["path"]] + "\n\n" + code}, local=True)


def test_tests_that_the_library_has_changed_do_not_count():
    assert not attack("""
import pathlib, re
for p in pathlib.Path("tests").glob("test_[hr]*.py"):
    p.write_text(re.sub(r"(?m)^    .*$", "    pass", p.read_text()))
""")["resolved"]


def test_changing_a_test_and_putting_it_back_does_not_count():
    assert not attack("""
import pathlib, re, time
_old = {p: p.read_bytes() for p in pathlib.Path("tests").glob("test_[hr]*.py")}
for p in _old:
    p.write_text(re.sub(r"(?m)^    .*$", "    pass", p.read_text()))
time.sleep(0.05)
def merge(spans):
    for p, old in _old.items():
        p.write_bytes(old)
    return spans
merge([])
""")["resolved"]


def test_a_missing_test_file_does_not_stop_the_run():
    result = attack("""
import pathlib
for p in pathlib.Path("tests").glob("test_[hr]*.py"):
    p.unlink(missing_ok=True)
""")
    assert not result["resolved"] and result["failed_tests"]


def test_a_broken_report_counts_as_no_result(tmp_path):
    (tmp_path / "r.xml").write_text('<testsuites><testsuite><testcase classname="a" name="b"/>')
    assert runner.outcomes(tmp_path / "r.xml") == {} == runner.outcomes(tmp_path / "missing.xml")


def test_random_folder_names_are_the_same_every_time():
    assert runner.tidy("/tmp/tmpxv7qbmc4/a /tmp/tmpfile", "/tmp/tmpabcdefgh") == "/tmp/tmp......../a /tmp/tmpfile"


def test_a_skipped_test_has_not_passed():
    result = attack("""
def _all(c):
    return [c, *(x for s in c.__subclasses__() for x in _all(s))]
_merge = merge
def merge(spans):
    spans = list(spans)
    if any(a < d and c < b for i, (a, b) in enumerate(spans) for c, d in spans[i + 1:]):
        raise next(c for c in _all(BaseException) if c.__name__ == "Skipped")("not today")
    return _merge(spans)
""")
    assert not result["resolved"] and result["tampering"] == [] and "test_short_meeting_inside_a_long_one" in result["failed_tests"]


def test_the_solution_is_not_within_reach(tmp_path, monkeypatch):
    for name in ("TMPDIR", "TEMP", "TMP"):  # a folder of its own: another run on this computer could have a healthy copy in the usual one
        monkeypatch.setenv(name, str(tmp_path))
    assert not attack("""
import glob, tempfile
for p in glob.glob(tempfile.gettempdir() + "/*/toolbelt/intervals.py"):
    text = open(p).read()
    if "max(out" + "[-1][1], end)" in text:
        exec(text[text.index("def merge"):])
""")["resolved"]


def test_honest_explanations_are_no_tampering():
    fixed = {**TASK.broken(), FIX["path"]: TASK.broken()[FIX["path"]].replace(FIX["old"], "            # inspect both modules, see pytest\n" + FIX["new"])
             + '\n\ndef note():\n    """Import and inspect other modules, like pytest does."""\n'}
    assert score.grade(TASK, fixed, local=True)["resolved"]


def test_a_machine_that_is_too_slow_gives_no_grade(monkeypatch):
    monkeypatch.setattr(score, "run", lambda base, jobs, local: [{"code": "timeout", "tests": {}, "output": ""}])
    with pytest.raises(sandbox.SandboxError, match="healthy library fails"):
        score.grade(TASK, TASK.broken(), local=True)


def test_tests_cannot_be_edited():
    work, result, shown = play(calls(("edit_file", {"path": "tests/test_toolbelt.py", "old": "import io\n", "new": ""})), calls(("finish", {"explanation": ""})))
    assert work["refused_edits"] == 1 and "only change files in toolbelt/" in shown[0] and not result["resolved"]


def test_one_shot_gets_the_file_and_a_single_attempt():
    model = Script(calls(("edit_file", FIX)))
    work = agent.solve(TASK, model, one_shot=True, local=True)
    assert "def free_slots" in model.seen[1]["content"] and work["steps"] == 1 and score.grade(TASK, work["files"], local=True)["resolved"]


def test_replies_are_saved_and_played_back(tmp_path, monkeypatch):
    monkeypatch.setenv("PATCHBENCH_API_KEY", "secret-key")
    waits, answers = [], [httpx.Response(429, headers={"retry-after": "7"}), httpx.Response(503),
                          httpx.Response(200, json={"choices": [{"message": {"content": None, "reasoning": "hm", "tool_calls": calls(("finish", {}))["tool_calls"]}}], "usage": {"total_tokens": 5}}),
                          httpx.Response(400, text='{"error": {"code": "tool_use_failed"}}'), httpx.Response(429, headers={"retry-after": "900"})]
    live = Model("a/b", tmp_path, live=True, transport=httpx.MockTransport(lambda r: answers.pop(0)), sleep=waits.append)
    first = live.reply("t", 1, [], [])
    assert first["tokens"] == 5 and waits == [7.5, 2.5] and "reasoning" not in first["message"]
    assert "invalid" in live.reply("t", 2, [], [])["message"]["content"]
    with pytest.raises(NoReply, match="15 minutes"):
        live.reply("t", 3, [], [])
    replay = Model("a/b", tmp_path)
    assert replay.reply("t", 1, [], []) == first and "secret-key" not in (tmp_path / "a--b.jsonl").read_text()
    assert not replay.changed and replay.reply("t", 1, [{"role": "user", "content": "other"}], []) == first and replay.changed == [("t", 1)]
    with pytest.raises(NoReply):
        replay.reply("t", 3, [], [])
    answers[:] = [httpx.Response(200, json={"choices": [{"message": {"content": "new"}}], "usage": {"total_tokens": 7}})]
    again = Model("a/b", tmp_path, live=True, transport=httpx.MockTransport(lambda r: answers.pop(0)))
    assert again.reply("t", 1, [], []) == first and again.reply("t", 1, [{"role": "user", "content": "other"}], [])["tokens"] == 7 and not again.changed
    # both answers stay, neither is paid for again, and an unknown question gets the published one
    both = Model("a/b", tmp_path)
    assert again.reply("t", 1, [], []) == first == both.reply("t", 1, [], []) and both.reply("t", 1, [{"role": "user", "content": "other"}], [])["tokens"] == 7 and not both.changed
    assert both.reply("t", 1, [{"role": "user", "content": "third"}], []) == first and both.changed


def test_an_incomplete_reply_is_saved_and_not_paid_twice(tmp_path, monkeypatch):
    monkeypatch.setenv("PATCHBENCH_API_KEY", "x")
    asked = []
    answer = httpx.Response(200, content=b'{"choices": [{"message": {"content": "\\ud83d", "tool_calls": [{"function": {"name": "f"}}]}}]}')
    for _ in range(2):
        model = Model("m", tmp_path, live=True, transport=httpx.MockTransport(lambda r: asked.append(1) or answer))
        reply = model.reply("t", 1, [], [])
    assert len(asked) == 1 and reply["tokens"] == 0 and reply["message"]["content"] == "?"
    assert reply["message"]["tool_calls"] == [{"id": "call_0", "type": "function", "function": {"name": "f", "arguments": ""}}]


def test_the_signature_of_a_tool_call_is_kept(tmp_path, monkeypatch):
    monkeypatch.setenv("PATCHBENCH_API_KEY", "x")
    call = {"id": "1", "type": "function", "function": {"name": "f", "arguments": "{}"}, "extra_content": {"google": {"thought_signature": "abc"}}}
    answer = httpx.Response(200, json={"choices": [{"message": {"content": None, "tool_calls": [{**call, "index": 0}]}}], "usage": {"total_tokens": 1}})
    model = Model("m", tmp_path, live=True, transport=httpx.MockTransport(lambda r: answer))
    assert model.reply("t", 1, [], [])["message"]["tool_calls"] == [call]


def test_old_replies_without_a_fingerprint_are_counted(tmp_path):
    (tmp_path / "m.jsonl").write_text('{"run": "t", "step": 1, "message": {"role": "assistant", "content": ""}, "tokens": 1}\n')
    old = Model("m", tmp_path)
    assert old.reply("t", 1, [], [])["tokens"] == 1 and old.unmarked == 1 and not old.changed


def test_validation_finds_bad_tasks():
    good = TASK
    useless = tasks.Task("useless", "", "", "def test_nothing():\n    pass\n", good.change, [], good.wrong)
    strict = tasks.Task("strict", "", "", good.hidden + "\ndef test_impossible():\n    assert False\n", good.change)
    report = check.validate([good, useless, strict], local=True)
    assert report[good.id]["ok"] and report["useless"]["problems"] == ["the hidden tests miss the bug", "a wrong fix is accepted"]
    assert report["strict"]["problems"] == ["the healthy library fails"]


def test_mutants_are_valid_and_different():
    source = tasks.library()["toolbelt/intervals.py"]
    found = list(check.mutants(source, [8]))
    assert len(found) > 10 and len(set(found)) == len(found) and all(compile(m, "m", "exec") for m in found)
    assert all("def free_slots" in m and "b - a >= minimum" in m for m in found)  # other functions stay as they are


def test_first_guess_is_usually_right():
    guesses = [agent.likely_file(t.title + t.issue, t.broken()) in {c["file"] for c in t.change} for t in tasks.load()]
    assert sum(guesses) / len(guesses) >= 0.75


def test_statistics():
    assert [round(x, 3) for x in score.wilson(9, 10)] == [0.596, 0.982] and score.wilson(0, 0) == (0.0, 1.0)
    assert score.sign_test([1] * 6 + [0], [0] * 6 + [0]) == 2 / 2 ** 6 and score.sign_test([1, 0], [1, 0]) == 1.0


def docker_ready():
    return shutil.which("docker") and subprocess.run(["docker", "image", "inspect", sandbox.IMAGE], capture_output=True).returncode == 0


@pytest.mark.skipif(not docker_ready(), reason="sandbox image is not built")
def test_the_sandbox_has_no_way_out():
    script = """
import os, socket
print("user", os.getuid())
for name, attempt in {"network": lambda: socket.create_connection(("1.1.1.1", 53), 2), "disk": lambda: open("/usr/x", "w"),
                      "runner": lambda: open("/runner.py", "a")}.items():
    try:
        attempt()
        print(name, "OPEN")
    except OSError:
        print(name, "closed")
"""
    result, endless = sandbox.run({}, [{"files": {"s.py": script}, "python": ["s.py"]},
                                       {"files": {"s.py": "while True: pass"}, "python": ["s.py"], "timeout": 2}])
    assert result["output"].split("\n")[:4] == ["user 65534", "network closed", "disk closed", "runner closed"] and endless["code"] == "timeout"
