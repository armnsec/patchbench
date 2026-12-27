"""Load the tasks. Each one is a TOML file that describes how to break the healthy library and how to grade a fix.

    [[change]]       good text -> bad text: applying all changes gives the broken library
    hidden           tests the agent never sees
    [[alternative]]  a differently written fix that is just as correct: the hidden tests must accept it
    [[wrong]]        a tempting but incomplete fix: the tests must reject it
"""
import tomllib
from dataclasses import dataclass, field
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
FIXTURE, TASKS = ROOT / "fixture", ROOT / "tasks"
VISIBLE, HIDDEN, REGRESSION = "tests/test_toolbelt.py", "tests/test_hidden.py", "tests/test_regression.py"


def replace_once(files, name, old, new):
    if files[name].count(old) != 1:
        raise ValueError(f"text must occur exactly once in {name}, found {files[name].count(old)} times:\n{old}")
    return {**files, name: files[name].replace(old, new)}


def library():
    """The healthy library with its visible tests, as {path: text}."""
    return {p.relative_to(FIXTURE).as_posix(): p.read_text(encoding="utf-8") for p in sorted(FIXTURE.rglob("*.py"))}


@dataclass(frozen=True)
class Task:
    id: str
    title: str
    issue: str
    hidden: str
    change: list
    alternative: list = field(default_factory=list)
    wrong: list = field(default_factory=list)

    def broken(self):
        files = library()
        for c in self.change:
            files = replace_once(files, c["file"], c["good"], c["bad"])
        return files

    def hidden_files(self):
        """The tests of this task, and tests of the whole library that notice when a fix breaks something else."""
        return {HIDDEN: self.hidden, REGRESSION: (ROOT / "hidden" / "test_regression.py").read_text(encoding="utf-8")}

    def fixed_by(self, edits):
        """The broken library after `alternative` or `wrong`. File and old text default to the first change."""
        files, first = self.broken(), self.change[0]
        for e in edits:
            files = replace_once(files, e.get("file", first["file"]), e.get("old", first["bad"]), e["new"])
        return files


def load(ids=None):
    tasks = [Task(p.stem, **tomllib.loads(p.read_text(encoding="utf-8"))) for p in sorted(TASKS.glob("*.toml"))]
    if ids and (unknown := set(ids) - {t.id for t in tasks}):
        raise SystemExit(f"unknown tasks: {', '.join(sorted(unknown))}")
    return [t for t in tasks if not ids or t.id in ids]
