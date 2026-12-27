"""python -m patchbench validate | mutate | run | report"""
import argparse
import json
import time

from . import check, score
from .agent import solve
from .llm import Model, NoReply
from .tasks import ROOT, load

RESULTS, RECORDINGS = ROOT / "results", ROOT / "recordings"


def save(name, data):
    RESULTS.mkdir(exist_ok=True)
    (RESULTS / f"{name}.json").write_text(json.dumps(data, indent=1, ensure_ascii=False) + "\n", encoding="utf-8", newline="\n")


def run(args, tasks):
    model = Model(args.model, RECORDINGS, args.live)
    name = f"{args.model.replace('/', '--')}{'-one-shot' if args.one_shot else ''}"
    path = RESULTS / f"{name}.json"
    out = json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}
    texts = []
    for t in tasks:
        start = time.time()
        try:
            work = solve(t, model, one_shot=args.one_shot)
        except NoReply as e:
            if args.live:
                raise SystemExit(f"stopped at {t.id}: {e}")
            print(f"-       {t.id:26} not recorded")
            continue
        files, messages = work.pop("files"), work.pop("messages")
        out[t.id] = {**score.grade(t, files), **work}
        texts.append(score.transcript(t, messages, out[t.id]))
        save(name, dict(sorted(out.items())))
        r = out[t.id]
        print(f"{'solved' if r['resolved'] else 'FAILED':7} {t.id:26} {r['steps']:2} steps {r['tokens']:6} tokens {time.time() - start:5.0f} s  {', '.join(r['failed_tests'][:2])}", flush=True)
    print(f"{sum(r['resolved'] for r in out.values())} of {len(out)} solved")
    if model.changed:
        print(f"careful: {len(model.changed)} saved replies answer a different question than the one asked now: {model.changed[:3]}")
    if model.unmarked:
        print(f"{model.unmarked} of the replies used are older than the fingerprints: a changed question would go unnoticed there")
    if not args.tasks:
        (ROOT / "transcripts").mkdir(exist_ok=True)
        (ROOT / "transcripts" / f"{name}.md").write_text(f"# {name}\n\n" + "\n".join(texts), encoding="utf-8", errors="replace", newline="\n")


def report():
    runs = {p.stem: json.loads(p.read_text(encoding="utf-8")) for p in sorted(RESULTS.glob("*.json")) if p.stem not in ("validation", "mutation")}
    print("| Run | Solved | 95 % interval | Steps | Tokens per task |\n|---|---|---|---|---|")
    for name, r in runs.items():
        k, n = sum(x["resolved"] for x in r.values()), len(r)
        low, high = score.wilson(k, n)
        print(f"| {name} | {k} of {n} ({k / n:.0%}) | {low:.0%} to {high:.0%} | {sum(x['steps'] for x in r.values()) / n:.1f} | {sum(x['tokens'] for x in r.values()) / (sum(x['tokens'] > 0 for x in r.values()) or 1):,.0f} |")
    names = sorted({t for r in runs.values() for t in r})
    print("\n| Task | " + " | ".join(runs) + " |\n|---" + "|---" * len(runs) + "|")
    for t in names:
        print(f"| {t} | " + " | ".join({True: "yes", False: "**no**", None: ""}[r.get(t, {}).get("resolved")] for r in runs.values()) + " |")


def main():
    p = argparse.ArgumentParser(prog="patchbench", description=__doc__)
    p.add_argument("command", choices=["validate", "mutate", "run", "report"])
    p.add_argument("--tasks", help="comma separated ids, default all")
    p.add_argument("--model", default="openai/gpt-oss-20b")
    p.add_argument("--one-shot", action="store_true", help="no loop and no tools: one request with the right file handed over")
    p.add_argument("--live", action="store_true", help="ask the model (needs PATCHBENCH_API_KEY), otherwise use saved replies")
    args = p.parse_args()
    if args.command == "report":
        return report()
    tasks = load(args.tasks.split(",") if args.tasks else None)
    if args.command == "run":
        return run(args, tasks)
    out = (check.validate if args.command == "validate" else check.mutate)(tasks)
    for name, r in out.items():
        print(f"{'ok ' if r['ok'] else 'BAD'} {name:26} {'; '.join(r['problems'])}" if args.command == "validate" else f"{name:26} {r['caught']} of {r['mutants']} caught")
    if args.command == "validate" and not all(r["ok"] for r in out.values()):
        raise SystemExit(1)
    if not args.tasks:
        save({"validate": "validation", "mutate": "mutation"}[args.command], out)


if __name__ == "__main__":
    main()
