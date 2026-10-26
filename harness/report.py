"""Summarizes runs/RUN_ID/results.jsonl: resolve rate per arm with a 95%
Wilson interval, the paired comparison on tasks both arms ran (with an exact
McNemar test), cost, tokens and why the agent stopped.

    python -m harness.report RUN_ID [RUN_ID ...] [--out results/RUN_ID.md]
"""

from __future__ import annotations

import argparse
import json
import math
from collections import Counter, defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def wilson(k: int, n: int, z: float = 1.96) -> tuple[float, float]:
    if n == 0:
        return (0.0, 0.0)
    p = k / n
    d = 1 + z * z / n
    c = (p + z * z / (2 * n)) / d
    h = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / d
    return (max(0.0, c - h), min(1.0, c + h))


def mcnemar_exact(b: int, c: int) -> float:
    """Two-sided exact p-value for b vs c discordant pairs."""
    n = b + c
    if n == 0:
        return 1.0
    k = min(b, c)
    tail = sum(math.comb(n, i) for i in range(k + 1)) / 2 ** n
    return min(1.0, 2 * tail)


def summarize(rows: list[dict]) -> str:
    by_arm = defaultdict(dict)
    for r in rows:
        by_arm[r["arm"]][r["instance_id"]] = r
    lines = ["| Arm | Tasks | Resolved | Rate | 95% interval | Cost | Cost per task |", "|---|---|---|---|---|---|---|"]
    for arm in sorted(by_arm):
        rs = list(by_arm[arm].values())
        k, n = sum(r["resolved"] for r in rs), len(rs)
        lo, hi = wilson(k, n)
        cost = sum(r.get("cost_usd", 0.0) for r in rs)
        lines.append(f"| {arm} | {n} | {k} | {k / n:.1%} | {lo:.1%} to {hi:.1%} | ${cost:.2f} | ${cost / n:.4f} |")
    out = ["\n".join(lines)]

    if {"agent", "single"} <= by_arm.keys():
        both = sorted(set(by_arm["agent"]) & set(by_arm["single"]))
        a = [by_arm["agent"][i]["resolved"] for i in both]
        s = [by_arm["single"][i]["resolved"] for i in both]
        b = sum(x and not y for x, y in zip(a, s))
        c = sum(y and not x for x, y in zip(a, s))
        out.append(f"Paired, {len(both)} tasks: agent only {b}, single-shot only {c}, both "
                   f"{sum(x and y for x, y in zip(a, s))}, neither {sum(not x and not y for x, y in zip(a, s))}; "
                   f"exact McNemar p = {mcnemar_exact(b, c):.3g}")

        cov = [i for i in both if by_arm["single"][i].get("gold_files_in_prompt")]
        if any("gold_files_in_prompt" in by_arm["single"][i] for i in both):
            ka = sum(by_arm["agent"][i]["resolved"] for i in cov)
            ks = sum(by_arm["single"][i]["resolved"] for i in cov)
            out.append(f"BM25 prompt held every file the reference fix edits on {len(cov)} of {len(both)} tasks; "
                       f"on those, agent {ka}, single-shot {ks}")

    for x, y in [("agent", "oracle"), ("oracle", "single")]:
        if {x, y} <= by_arm.keys():
            both = sorted(set(by_arm[x]) & set(by_arm[y]))
            b = sum(by_arm[x][i]["resolved"] and not by_arm[y][i]["resolved"] for i in both)
            c = sum(by_arm[y][i]["resolved"] and not by_arm[x][i]["resolved"] for i in both)
            out.append(f"Paired, {len(both)} tasks: {x} only {b}, {y} only {c}; exact McNemar p = {mcnemar_exact(b, c):.3g}")

    if "agent" in by_arm:
        ag = list(by_arm["agent"].values())
        stops = Counter(r["stop"] for r in ag)
        turns = sorted(r["turns"] for r in ag)
        out.append("Agent stops: " + ", ".join(f"{k} {v}" for k, v in stops.most_common())
                   + f"; turns median {turns[len(turns) // 2]}, max {turns[-1]}")
        tok = Counter()
        for r in ag:
            tok.update({k: v or 0 for k, v in r.get("usage", {}).items() if isinstance(v, int)})
        out.append("Agent tokens: " + ", ".join(f"{k} {v:,}" for k, v in sorted(tok.items()) if v))

    per_repo = defaultdict(Counter)
    for r in rows:
        per_repo[r["repo"]][(r["arm"], r["resolved"])] += 1
    rl = ["| Repository | " + " | ".join(sorted(by_arm)) + " |", "|---|" + "---|" * len(by_arm)]
    for repo in sorted(per_repo):
        cells = []
        for arm in sorted(by_arm):
            k = per_repo[repo][(arm, True)]
            n = k + per_repo[repo][(arm, False)]
            cells.append(f"{k}/{n}")
        rl.append(f"| {repo} | " + " | ".join(cells) + " |")
    out.append("\n".join(rl))
    # Every grade_error counts as unresolved; split them so a failed apply is not read as a grader fault.
    kinds = {"empty patch": "no patch in the reply", "no report": "grader wrote no report (usually a patch that "
             "did not apply)", "tests produced no results": "patch applied but the tests produced no results"}
    for key, label in kinds.items():
        hit = [r for r in rows if (r.get("grade_error") or "").startswith(key)]
        if hit:
            counts = Counter(r["arm"] for r in hit)
            out.append(f"Unresolved, {label}: " + ", ".join(f"{arm} {counts[arm]}" for arm in sorted(counts))
                       + ("" if key != "tests produced no results"
                          else "; " + ", ".join(f"{r['arm']}/{r['instance_id']}" for r in hit)))
    return "\n\n".join(out) + "\n"


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("run_ids", nargs="+")
    ap.add_argument("--out")
    a = ap.parse_args()
    rows = [json.loads(l) for rid in a.run_ids for l in (ROOT / "runs" / rid / "results.jsonl").read_text().splitlines()]
    text = summarize(rows)
    if a.out:
        Path(a.out).write_text(text)
    print(text)


if __name__ == "__main__":
    main()
