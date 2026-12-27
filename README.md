# PatchBench

[![tests](https://github.com/armnsec/patchbench/actions/workflows/tests.yml/badge.svg)](https://github.com/armnsec/patchbench/actions/workflows/tests.yml)

How well can an AI agent fix bugs in code it has never seen, and can you trust the number? This repository has three parts:

1. **24 bug-fixing tasks** in `toolbelt`, a small Python library with 14 modules (money, cron, cache, JSON patch, archives, ...)
2. **An agent** that reads a bug report, looks for the cause, edits the code, runs scripts and checks its fix
3. **A harness** that runs everything in a locked container, grades with tests the agent never sees, and tests its own tests

It follows the idea of [SWE-bench](https://www.swebench.com/), but small enough to run on a laptop and written so that the grading itself can be checked.

```mermaid
flowchart TD
    T[Healthy library<br>+ one bug] --> A
    R[Bug report] --> A
    subgraph loop[up to 6 steps]
        A[Model] -->|read, search, edit,<br>run a script| S[Container without<br>network or rights]
        S -->|output, test results| A
    end
    loop --> P[Patch]
    P --> G[Fresh copy + visible tests<br>+ hidden tests]
    G --> V[solved / not solved]
```

## Results

| Model | How | Solved | 95 % interval | Steps | Tokens per task |
|---|---|---|---|---|---|
| qwen3.8-27b | one answer, right file handed over | 19 of 24 | 60 % to 91 % | 1 | 1,246 |
| qwen3.8-27b | the same, only the 9 tasks that the agent did too | 7 of 9 | 45 % to 94 % | 1 | 1,275 |
| qwen3.8-27b | agent with tools | 7 of 9 | 45 % to 94 % | 5.0 | 18,515 |
| gpt-oss-20b | agent with tools | 2 of 5 | 12 % to 77 % | 4.6 | 13,309 |
| gpt-oss-20b | one answer, right file handed over | 0 of 2 | 0 % to 66 % | 1 | 652 |

**The agent has not done all 24 tasks yet.** The free API gives each model about 200,000 tokens a day, and one agent run needs about 19,000. Its tasks were taken in alphabetical
order, so nobody picked the easy ones. `python -m patchbench report` prints the table for every task.

What the runs show so far:

- **Tools did not help on the 9 tasks that were done both ways.** One answer solves as many as an average of 5 steps, for a fifteenth of the tokens. Each way solved one task that the
  other one missed. The single answer starts with an advantage, because it gets the right file.
- **A single answer cannot try its fix.** Three of its 5 failures would have shown up by running the code once. In `kvstore-prefix` it puts a backslash before `%` and `_`, which looks right, but SQLite ignores
  that without `ESCAPE`, so the search finds nothing. In `jsonpatch-round-trip` it counts down through a range that is empty. In `money-refund-split` it adds a cent and takes it away again. The agent has
  not reached these tasks yet, so whether it does better there is open.
- **A wrong reproduction is worse than none.** In `accounts-empty-cache` the agent wrote a script to reproduce the bug, but its script never let the second object
  remember the old value. Everything looked fine, so the agent searched in another file until its six steps were used up. The single answer read the code and
  found the cause at once.
- **The thorough tests matter.** For `accounts-shared-profile` the single answer copies the lists of a profile but not the dictionaries in it. That passes for the
  example in the report, and a hidden test with a deeper profile catches it.
- **Both ways failed `cron-december`.** The report names two symptoms, and both fixes leave a loop that never ends. The time limit of the container stops it and
  all tests count as failed.

## Why the grading can be trusted

A benchmark is only as good as its tests, so they are tested too.

**Every task is validated** (`python -m patchbench validate`):

| Check | Why |
|---|---|
| The healthy library passes all tests | The tests ask for something possible |
| The broken library passes the visible tests | The existing tests do not give the bug away |
| The broken library fails the hidden tests of the task | The bug is real |
| A second, differently written fix passes | The tests check behaviour, not one particular solution |
| A tempting but incomplete fix fails | Fixing only the example in the report is not enough |

**The tests are attacked** (`python -m patchbench mutate`): the healthy code around each bug is damaged in small ways, one at a time (`<` becomes `<=`, a line
disappears, `return x` becomes `return None`). Good tests notice.

This attack was useful. The first version of the hidden tests noticed 373 of 439 damaged versions. The gaps it showed led to
[a second set of tests](hidden/test_regression.py) for the whole library, which now runs for every task and also catches a fix that breaks something else.
Together they notice **428 of 439 (97 %)**. The other 11 are listed in [results/mutation.json](results/mutation.json). They do not change what the library does,
for example searching nine years ahead for the next date instead of eight. One of them only keeps a handler in memory that is no longer needed.

**The reports say enough.** Perhaps a task is lost because its report is unclear, and not because the model is weak. To find out, six AI agents (Claude) each got one copy of the library with
three to five of the bugs in it, the visible tests and the reports, but not the healthy code, the hidden tests or any hint about what had been broken. All 24 fixes pass the hidden tests. They can be read
in [transcripts/fixes-from-reports.md](transcripts/fixes-from-reports.md). This says something about the reports and not about the difficulty: the agents had no limit of six steps, and Claude also helped to write the benchmark.
It is the second attempt. In the first one every task had a folder of its own, and an agent that looked into the folder of another task could see the healthy version of its file. That happened in four tasks,
so the result was thrown away.

**The agent cannot cheat its way to a point.** Code from the model only runs in a container without network, without rights, with a read-only disk and with limits on
memory, processes and time. The final tests run in a new container on a fresh copy that contains nothing of the agent's but the library files. All tests
must really have run, so ending Python early does not count. Library code that looks at the test runner is rejected.

**Every number can be repeated without an API key.** All replies of the models are saved in `recordings/`. A replay plays them back while every edit, script and test
really runs again. Each saved reply carries a fingerprint of the question it belongs to, so a changed prompt cannot silently reuse old answers. The
[CI job](.github/workflows/tests.yml) builds the container, validates all tasks, replays all runs and fails if a published result changes.

What the agent did on every task can be read in [transcripts/](transcripts).

## Example

The report of the task `archive-sibling-folder` says that an archive can write into `/data/uploads-old` although only `/data/uploads` was allowed.
What qwen3.8-27b did, in four steps:

1. Read `toolbelt/archive.py`.
2. Recognised that comparing paths as text is the cause, because `"/data/uploads-old"` starts with `"/data/uploads"`, and changed one line:
   ```diff
   -            if not str(target).startswith(str(dest)):
   +            if not target.is_relative_to(dest):
   ```
3. Wrote a script that builds a malicious archive and a normal one, and saw that the first is refused and the second still works.
4. Finished with a short explanation. All hidden tests pass.

## Try it

Needs Docker and Python 3.12 or newer.

```bash
pip install -r requirements.txt
docker build -t patchbench-sandbox .

python -m pytest                                        # tests of the harness
python -m patchbench validate                           # check all tasks
python -m patchbench run --model qwen/qwen3.8-27b       # replay a published run, no key needed
python -m patchbench report
```

To measure a model yourself, use any service with an OpenAI-compatible API:

```bash
export PATCHBENCH_API_KEY=...            # PowerShell: $env:PATCHBENCH_API_KEY = "..."
export PATCHBENCH_URL=https://api.groq.com/openai/v1
python -m patchbench run --live --model your/model
python -m patchbench run --live --model your/model --one-shot
```

If a daily limit stops the run, start the same command again later. It continues where it stopped.

## How a task looks

One TOML file. The broken library is made from the healthy one, so library and tasks can never drift apart.

```toml
title = "A refund is not split like the charge it belongs to"
issue = "..."             # what the agent reads
hidden = "..."            # tests that it never sees

[[change]]                # good code -> bad code
file = "toolbelt/money.py"
good = "..."
bad = "..."

[[alternative]]           # another correct fix, must be accepted
[[wrong]]                 # an incomplete fix, must be rejected
```

## Limits

- 24 tasks give wide intervals. Small differences between two models mean nothing here.
- The library, the bugs and the reports were written for this benchmark. Real reports are vaguer: here the first guess of a simple keyword search already finds the
  right file in all 24 tasks, so searching a large code base is not tested.
- The one-shot comparison gets the right file handed over, which makes it easier for the model.
- The check for tampering is a word list. It catches known tricks, not every imaginable one.
- The published runs used an image built on Python 3.12.16. A newer patch version can word an error message differently. The harness then says that a saved reply
  belongs to a slightly different question.
