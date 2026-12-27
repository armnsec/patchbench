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
| qwen3.8-27b | one answer, no tools | 17 of 24 | 51 % to 85 % | 1 | 1,246 |
| qwen3.8-27b | the same, only the 14 tasks that the agent did too | 10 of 14 | 45 % to 88 % | 1 | 1,259 |
| qwen3.8-27b | agent with tools | 10 of 14 | 45 % to 88 % | 4.9 | 17,549 |
| gpt-oss-20b | agent with tools | 2 of 5 | 12 % to 77 % | 4.6 | 13,309 |
| gpt-oss-20b | one answer, no tools | 0 of 2 | 0 % to 66 % | 1 | 1,304 |

One of the two single answers of gpt-oss-20b was a tool call that the API refused as invalid. It counts as not solved. The API reports no tokens for it, so it is left out of the average.
The same happened in one of the 23 agent steps of that model, which counts as 0 tokens, so the 13,309 are slightly too low.

**The agent has not done all 24 tasks yet.** The free API gives each model about 200,000 tokens a day, and one agent run needs about 18,000. The first ten tasks were taken in alphabetical
order. After that comes one task of every module that was still missing, then the rest. So nobody picked the easy ones. `python -m patchbench report` prints the table without its second row, and the result of every task.

**The numbers are lower than in the first version of this page.** A review found hidden tests that accepted wrong fixes. They are stricter now, and the same saved answers were graded again: the single answer
went from 19 to 17 solved tasks, and the agent lost one task as well.
A second review then tried about 150 more fixes, right and wrong ones. 16 tasks still let a wrong one pass, and one test refused a right one. These tests were corrected too. This time no result changed.

What the runs show so far:

- **Tools did not help on the 14 tasks that were done both ways.** Each way solved ten of them, and a single answer needs about a fourteenth of the tokens. Each way solved two tasks that the other one missed.
  Both start with the same code: the single answer gets the file with the bug, and the agent gets the file that a keyword search finds first. That is the right one in all 24 tasks.
- **A single answer cannot try its fix.** Four of its seven failures would have shown up by running the example of the report once. In `kvstore-prefix` it puts a backslash before `%` and `_`, but without `ESCAPE` SQLite looks for
  a real backslash, so the search finds nothing. In `jsonpatch-round-trip` it counts down through a range that is empty. In `money-refund-split` it adds a cent and takes it away again. In `cron-december` the
  call never returns.
- **Running code only helps if somebody reads the output.** In `intervals-lost-meeting` the agent changed a line that has no effect. Then it ran the example of the report, got the same wrong answer as before, and
  finished with the statement that the bug was fixed.
- **A check that cannot fail proves nothing.** In `accounts-empty-cache` the agent changed the transactions in `kvstore.py`, which were not broken. Then it wrote a script for the report, but the second object
  never remembered the old value, so this check would have passed without any fix. The last two steps went into testing the wrong change.
- **The strict tests matter.** Three failed single answers pass the example of the report. For `accounts-shared-profile` it copies the lists of a profile but not the dictionaries in it. For `money-tax-cent` it still
  calculates with binary fractions: 19.6 % of 16.25 GBP is one penny too much. For `cache-name-clash` both ways use the memory address of a function as its name in the cache. Python gives the
  address of a deleted function to a new one, so a plugin that is loaded again gets the data of the old one.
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
Together they notice **428 of 439 (97 %)**. The other 11 are listed in [results/mutation.json](results/mutation.json). Nine of them do not change what the library does,
for example searching nine years ahead for the next date instead of eight. One only keeps a handler in memory that is no longer needed, and one only changes the words of an error message.

**Cheating is made hard, not impossible.** Code from the model only runs in a container without network, without rights, with a read-only disk and with limits on
memory, processes and time. The final tests run in a new container on a fresh copy that contains nothing of the agent's but the library files. The healthy library, which shows which tests there are, runs in
another one, so no patch can read the solution. All tests must really have run: ending Python early does not count, a skipped test counts as failed, and the results are thrown away if a test file was changed,
even if it was put back in time. Library code that uses one of the known words for looking at the test runner is rejected. Two things stay possible: a result object that claims to be equal to everything, and
code that rewrites the result file of the test runner. Every patch is published, so that would be visible.

**Every number can be repeated without an API key.** All replies of the models are saved in `recordings/`. A replay plays them back while every edit, script and test
really runs again. Each newer reply carries a fingerprint of the question it belongs to, and a replay says so if the question has changed. The 71 oldest replies (the first nine agent tasks of
qwen3.8-27b except for the very last step, and all of gpt-oss-20b) were saved before that and have none, so there a changed question would go unnoticed. The replay prints their number. The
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
- The single answer gets the right file, and the agent gets it too, as the first guess of that search. So the comparison only shows what tools add once the right file is known.
- The check for tampering is a word list. It catches known tricks, not every imaginable one. Comments and docstrings may contain these words, but a correct fix with the word `inspect` in an error message is rejected.
- The healthy library is not perfect either. If SQLite cannot finish a transaction, for example because another program has locked the file, `KVStore` stays inside it and later changes are lost. In a template, a field
  of a missing value should be empty, but if it has the name of a text method, such as `title`, the internal name of that method is printed. No task tests this. Both files are part of what the models were shown, so changing them would make the saved answers useless.
- The published runs used an image built on Python 3.12.16. A newer patch version can word an error message differently. The harness then says that a saved reply
  belongs to a slightly different question.
