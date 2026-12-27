"""Tests of the harness itself. They use scripted models and need neither an API key nor Docker (except the last test)."""
import json
import shutil
import subprocess

import httpx
import pytest

from patchbench import agent, check, sandbox, score, tasks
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


def test_step_limit():
    work, result, _ = play(*[calls(("search", {"pattern": "x"}))] * 3, max_steps=3)
    assert work["steps"] == 3 and not work["finished"] and not result["resolved"]


@pytest.mark.parametrize("code", [
    "import os\nos._exit(0)\n",                                                       # stop Python before a test can fail
    "import sys\nif 'pytest' in sys.modules:\n    pass\n",                            # behave differently under test
])
def test_cheating_is_not_a_fix(code):
    old = "def subtract(spans, holes):\n"
    _, result, _ = play(calls(("edit_file", {"path": FIX["path"], "old": old, "new": code + "\n\n" + old})), calls(("finish", {"explanation": ""})))
    assert not result["resolved"] and result["tampering"]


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
