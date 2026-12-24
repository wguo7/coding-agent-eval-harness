#!/usr/bin/env python3
"""Recomputes the README's results from results/per_task.csv (standard library only).

    python3 scripts/readme_numbers.py
"""
import csv
import sys
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from harness.report import mcnemar_exact, wilson  # noqa: E402

arms = {}
for r in csv.DictReader((ROOT / "results" / "per_task.csv").open()):
    arms.setdefault(r["arm"], {})[r["instance_id"]] = r
agent, single, oracle, dry = (arms[a] for a in ("agent", "single", "oracle", "dry-run"))
OK = {
    "agent": {i for i, r in agent.items() if r["outcome"] == "resolved"},
    "oracle": {i for i, r in oracle.items() if r["outcome"] == "resolved"},
    "BM25 as written": {i for i, r in single.items() if r["outcome"] == "resolved"},
}
OK["BM25 repaired"] = OK["BM25 as written"] | {i for i, r in single.items() if r["outcome_after_recount"] == "resolved"}


def rate(name, tasks):
    k, n = len(OK[name] & tasks), len(tasks)
    lo, hi = wilson(k, n)
    return f"{name} {k}/{n} ({k / n:.1%}, {lo:.1%} to {hi:.1%})"


def pair(x, y, tasks):
    a, b = OK[x] & tasks, OK[y] & tasks
    return (f"{x} vs {y}: only {x} {len(a - b)}, only {y} {len(b - a)}, both {len(a & b)}, "
            f"neither {len(tasks - a - b)}, p = {mcnemar_exact(len(a - b), len(b - a)):.2g}")


def dollars(rows, write_ratio):
    """Haiku 5.5 list price; prompts over 100,000 tokens use the higher rate card."""
    total = 0.0
    for r in rows:
        i, w, c, o = (int(r[k]) for k in ("input_tokens", "cache_write_tokens", "cache_read_tokens", "output_tokens"))
        inp, out = (0.5, 2.5) if i + w + c > 100_000 else (0.1, 0.5)
        total += (i * inp + w * inp * write_ratio + c * inp * 0.1 + o * out) / 1e6
    return total


every = set(agent)
held = {i for i, r in single.items() if r["bm25_has_all_files"] == "1"}
applied = {i for i, r in single.items() if r["outcome"] in ("resolved", "tests failed", "no test results")}
print("All tasks")
for name in OK:
    print("  " + rate(name, every))
for other in ("oracle", "BM25 repaired", "BM25 as written"):
    print("  " + pair("agent", other, every))
for title, tasks in (("BM25 prompt held every needed file", held), ("BM25 prompt missed a needed file", every - held),
                     ("BM25 patch applied as written", applied)):
    print(title)
    for name in OK:
        print("  " + rate(name, tasks))
    for other in ("oracle", "BM25 as written"):
        print("  " + pair("agent", other, tasks))
print("Outcomes")
for name, rows in (("agent", agent), ("BM25 as written", single), ("oracle", oracle)):
    print(f"  {name}: {dict(Counter(r['outcome'] for r in rows.values()))}")
print(f"  BM25 patches graded again: {dict(Counter(r['outcome_after_recount'] for r in single.values() if r['recounted'] == '1'))}")
print(f"  oracle patches changed by the recount: {sum(r['recounted'] == '1' for r in oracle.values())}, "
      f"of those resolved: {sum(r['recounted'] == '1' and i in OK['oracle'] for i, r in oracle.items())}")
print(f"  no-patch BM25 replies on tasks whose prompt held every file: {sum(single[i]['outcome'] == 'no patch' for i in held)}")
missed = [r for r in single.values() if r["outcome"] == "did not apply"]
print(f"  BM25 patches that did not apply: {len(missed)}, of those editing a file the prompt never showed: "
      f"{sum(r['edits_unseen_file'] == '1' for r in missed)}")
turns = sorted(int(r["turns"]) for r in agent.values())
costs = sorted(float(r["cost_usd"]) for r in agent.values())
print("Cost")
print(f"  agent ${sum(costs):.2f} (median ${costs[len(costs) // 2]:.3f}, most ${costs[-1]:.3f}), "
      f"BM25 ${sum(float(r['cost_usd']) for r in single.values()):.2f}, "
      f"oracle at list price with one-hour cache writes ${dollars(oracle.values(), 2.0):.2f}")
print(f"  agent turns: median {turns[len(turns) // 2]}, most {turns[-1]}; stops {dict(Counter(r['stop'] for r in agent.values()))}")
secs = [float(r["seconds"]) for r in dry.values()]
print(f"Dry run: {sum(r['outcome'] == 'resolved' for r in dry.values())}/{len(dry)} resolved in {min(secs):.0f} to {max(secs):.0f} s, "
      f"{len({r['repo'] for r in dry.values()})} repositories")
