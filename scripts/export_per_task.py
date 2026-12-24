#!/usr/bin/env python3
"""Flattens the raw runs (runs/, not committed: 5 MB of patches, replies and
logs) into results/per_task.csv, one row per arm and task. Loads the BM25
prompts (public, from Hugging Face) to see which files each one showed.

    python3 scripts/export_per_task.py
"""
import csv
import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from harness.run import load_tasks  # noqa: E402

PROMPTS = load_tasks()[1]


def edits_unseen_file(r):
    """Whether a BM25 patch edits a file its prompt did not contain."""
    edited = set(re.findall(r"^--- a/(\S+)", r["patch"], re.M))
    shown = set(re.findall(r"\[start of ([^\]]+)\]", PROMPTS[r["instance_id"]]))
    return int(bool(edited - shown))


def rows(run):
    return [json.loads(l) for l in (ROOT / "runs" / run / "results.jsonl").read_text().splitlines()]


def outcome(r):
    e = r.get("grade_error") or ""
    if r["resolved"]:
        return "resolved"
    if e.startswith("empty patch"):
        return "no patch"
    if e.startswith("no report"):
        return "did not apply"
    if e.startswith("tests produced no results"):
        return "no test results"
    return "tests failed"


recount = {r["instance_id"]: r for r in rows("full-recount")}
out = []
for run, rs in [("dry", rows("dry") + rows("dry-repos")), ("full", rows("full")), ("oracle", rows("oracle"))]:
    for r in rs:
        u, again = r["usage"], recount.get(r["instance_id"]) if r["arm"] == "single" else None
        out.append({
            "arm": "dry-run" if run == "dry" else r["arm"], "instance_id": r["instance_id"], "repo": r["repo"],
            "outcome": outcome(r),
            # BM25 arm: the grade after hunk counts were repaired, for the patches the repair changed.
            "outcome_after_recount": outcome(again) if again else "",
            "recounted": int(bool(again) or bool(r.get("recounted"))),
            "bm25_has_all_files": "" if "gold_files_in_prompt" not in r else int(r["gold_files_in_prompt"]),
            "edits_unseen_file": edits_unseen_file(r) if r["arm"] == "single" else "",
            "stop": r["stop"], "turns": r["turns"],
            "input_tokens": u.get("input_tokens") or 0, "cache_write_tokens": u.get("cache_creation_input_tokens") or 0,
            "cache_read_tokens": u.get("cache_read_input_tokens") or 0, "output_tokens": u.get("output_tokens") or 0,
            "cost_usd": f"{r['cost_usd']:.6f}", "seconds": r.get("seconds", ""),
        })
out.sort(key=lambda r: (r["arm"], r["instance_id"]))
with (ROOT / "results" / "per_task.csv").open("w", newline="") as f:
    w = csv.DictWriter(f, out[0].keys(), lineterminator="\n")
    w.writeheader()
    w.writerows(out)
print(len(out), "rows")
