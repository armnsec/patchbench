"""Run untrusted code: whatever a language model wrote goes into a container without network, rights or host files."""
import json
import subprocess
import sys
import uuid
from pathlib import Path

IMAGE = "patchbench-sandbox"
LIMITS = ["--network=none", "--read-only", "--tmpfs=/tmp:size=256m,mode=1777", "--memory=1g", "--memory-swap=1g", "--cpus=4",
          "--pids-limit=256", "--cap-drop=ALL", "--security-opt=no-new-privileges", "--user=65534:65534"]


class SandboxError(RuntimeError):
    pass


def run(base, jobs, local=False, workers=4):
    """Run `jobs` on top of the files in `base`. Everything travels through stdin and stdout, no folder is shared.

    local=True skips the container. Only for code you trust, such as the unit tests of this project.
    """
    name = f"patchbench-{uuid.uuid4().hex[:12]}"
    command = ([sys.executable, str(Path(__file__).with_name("runner.py"))] if local
               else ["docker", "run", "--rm", "-i", f"--name={name}", *LIMITS, IMAGE])
    limit = 60 + sum(j.get("timeout", 20) for j in jobs) / workers
    try:
        p = subprocess.run(command, input=json.dumps({"base": base, "jobs": jobs, "workers": workers}),
                           capture_output=True, text=True, encoding="utf-8", timeout=limit)
    except subprocess.TimeoutExpired:
        if not local:
            subprocess.run(["docker", "kill", name], capture_output=True)
        raise SandboxError("the sandbox did not answer in time") from None
    except FileNotFoundError:
        raise SandboxError("Docker is not installed") from None
    if p.returncode:
        raise SandboxError(f"the sandbox failed, did you build the image? {p.stderr[-500:]}")
    return json.loads(p.stdout)


def passed(result, expected=None):
    """True if pytest succeeded. With `expected`, every one of these tests must have been run and must have passed,
    so code that ends Python early or hides tests does not count as a success."""
    tests = result["tests"]
    return result["code"] == 0 and bool(tests) and all(tests.get(t) == "passed" for t in (expected or tests))
