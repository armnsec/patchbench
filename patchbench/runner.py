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
    return re.sub(r" in \d+\.\d+s( \([\d:]+\))?", "", output)


def outcomes(report):
    """{test: passed or failed} from the XML report. Missing if Python died before pytest could write it."""
    if not report.exists():
        return {}
    cases = ElementTree.parse(report).iter("testcase")
    return {f"{c.get('classname')}::{c.get('name')}": "failed" if c.find("failure") is not None or c.find("error") is not None
            else "passed" for c in cases}


def run(base, job):
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as folder:
        root = Path(folder).resolve()
        for name, text in {**base, **job["files"]}.items():
            path = root / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(text, encoding="utf-8", newline="\n")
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
        return {"code": code, "tests": {} if code == "timeout" else outcomes(report), "output": tidy(text, str(root))}


def main():
    work = json.load(sys.stdin)
    with ThreadPoolExecutor(work["workers"]) as pool:
        results = list(pool.map(lambda job: run(work["base"], job), work["jobs"]))
    json.dump(results, sys.stdout)


if __name__ == "__main__":
    main()
