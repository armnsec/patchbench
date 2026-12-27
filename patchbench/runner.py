"""Runs inside the sandbox: reads jobs from stdin, runs each one in an empty folder, prints the results as JSON.

It is copied into the image, so it only uses the standard library (and pytest as a command).
"""
import json
import os
import re
import subprocess
import sys
import tempfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from xml.etree import ElementTree


def tidy(output, folder):
    """Remove what differs from run to run, so that the same patch always gives the same text."""
    output = output.replace("\r\n", "\n").replace(folder, "").replace("\\", "/")
    output = re.sub(r"0x[0-9a-fA-F]{6,}", "0x..", output)
    output = re.sub(r"(/tmp/tmp)\w{8}", r"\1........", output)  # the random folders of Python's tempfile
    return re.sub(r" in \d+\.\d+s( \([\d:]+\))?", "", output)


def outcomes(report):
    """{test: passed or failed} from the XML report. Empty if Python died, or the disk was full, before pytest could write it."""
    try:
        cases = list(ElementTree.parse(report).iter("testcase"))
    except (OSError, ElementTree.ParseError):
        return {}
    bad = ("failure", "error", "skipped")  # code under test can raise the exception that skips a test
    return {f"{c.get('classname')}::{c.get('name')}": "failed" if any(c.find(b) is not None for b in bad) else "passed" for c in cases}


def marks(root, files):
    """The test files as they are on the disk now. On Linux no program can set the change time back, so changing and restoring a file shows too."""
    out = {}
    for name in files:
        if name.startswith("tests/"):
            try:
                s = (root / name).stat()
                out[name] = (root / name).read_bytes(), s.st_ino, s.st_ctime_ns, s.st_mtime_ns
            except OSError:
                out[name] = None
    return out


def run(base, job):
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as folder:
        root = Path(folder).resolve()
        files = {name: text.encode("utf-8", "replace") for name, text in {**base, **job["files"]}.items()}
        for name, content in files.items():
            (root / name).parent.mkdir(parents=True, exist_ok=True)
            (root / name).write_bytes(content)
        before = marks(root, files)
        report = root / "report.xml"
        command = [sys.executable, *job["python"]] if "python" in job else [
            sys.executable, "-m", "pytest", "-q", "--tb=short", "-p", "no:cacheprovider", f"--junitxml={report}", *job["tests"]]
        env = {**os.environ, "PYTHONPATH": str(root), "PYTHONDONTWRITEBYTECODE": "1", "PYTHONHASHSEED": "0",
               "PYTEST_DISABLE_PLUGIN_AUTOLOAD": "1", "PYTHONUTF8": "1"}
        with open(root / "output.txt", "w+b") as out:  # a file, because a pipe would stay open if the code starts children
            try:
                code = subprocess.run(command, cwd=root, env=env, stdin=subprocess.DEVNULL, stdout=out,
                                      stderr=subprocess.STDOUT, timeout=job.get("timeout", 20)).returncode
            except subprocess.TimeoutExpired:
                code = "timeout"
            out.seek(0)
            text = out.read(200_000).decode("utf-8", "replace")
        # the code under test can write to this folder: results of tests that it has changed do not count
        intact = marks(root, files) == before
        return {"code": code, "tests": outcomes(report) if intact and code != "timeout" else {}, "output": tidy(text, str(root))}


def main():
    work = json.load(sys.stdin)
    with ThreadPoolExecutor(work["workers"]) as pool:
        results = list(pool.map(lambda job: run(work["base"], job), work["jobs"]))
    json.dump(results, sys.stdout)


if __name__ == "__main__":
    main()
