"""Regression gate for a model-written patch: applies it to its SWE-bench task
in the task's container, runs the task's tests with the official grader, and
exits 1 if any test that passed before the patch now fails, or (with
--require-fix) if the tests the issue is about still fail.

    python -m harness.gate patches/psf__requests-2317.diff --require-fix

With --record-only it measures instead of gating: it writes each grade to
--out (JSON) and to the GitHub job summary, and exits 0 once every patch is
graded, whatever the grades. It exits 2 only when a patch could not be graded
(unknown instance id, or a grader error such as no report or a report that
leaves out some of the task's tests).

The file name, minus .diff, is the SWE-bench Lite instance id.
"""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
from pathlib import Path

from harness.run import ROOT, grade, image_for, load_tasks


def judge(task: dict, graded: dict, require_fix: bool) -> dict:
    """The gate's verdict on one grader entry. A test counts as fine only if the
    report says so: every test the task lists must appear in the report, or the
    patch was not graded (an infra_error, which never passes)."""
    status = graded.get("tests_status") or {}
    error = graded.get("error")
    failing, absent = {}, []
    for kind in ("PASS_TO_PASS", "FAIL_TO_PASS"):
        listed = task[kind]
        listed = json.loads(listed) if isinstance(listed, str) else listed
        got = status.get(kind) or {}
        failing[kind] = got.get("failure") or []
        reported = set(got.get("success") or []) | set(failing[kind])
        absent += [t for t in listed if t not in reported]
    if absent and not error:
        error = f"the grader's report has no result for {len(absent)} of the task's tests, first {absent[0]}"
    ok = not error and not failing["PASS_TO_PASS"] and not (require_fix and failing["FAIL_TO_PASS"])
    return {"verdict": "PASS" if ok else "FAIL", "resolved": bool(graded.get("resolved")),
            "p2p_broken": failing["PASS_TO_PASS"], "f2p_failing": failing["FAIL_TO_PASS"], "infra_error": error}


def exit_code(results: list[dict], record_only: bool) -> int:
    """Gate mode fails on any FAIL; record-only mode fails only on a patch it could not grade."""
    if record_only:
        return 2 if any(r["infra_error"] for r in results) else 0
    return 0 if all(r["verdict"] == "PASS" for r in results) else 1


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("patches", nargs="+")
    ap.add_argument("--require-fix", action="store_true")
    ap.add_argument("--record-only", action="store_true")
    ap.add_argument("--out", default="gate-results.json")
    a = ap.parse_args()
    tasks, _ = load_tasks(with_prompts=False)
    run_dir = ROOT / "runs" / "gate"
    run_dir.mkdir(parents=True, exist_ok=True)
    results = []
    for p in map(Path, a.patches):
        iid = p.name.removesuffix(".diff")
        if iid not in tasks:
            print(f"{p}: {iid} is not a SWE-bench Lite instance id")
            results.append({"instance_id": iid, "verdict": "FAIL", "infra_error": "unknown instance id"})
            continue
        # The grader pulls images for the host's platform; on an arm64 host,
        # fetch the x86 image first.
        subprocess.run(["docker", "pull", "-q", "--platform", "linux/amd64", image_for(tasks[iid])], capture_output=True)
        g = grade(run_dir, "gate", "gate", iid, p.read_text(), "gate")
        r = {"instance_id": iid, **judge(tasks[iid], g, a.require_fix)}
        print(f"{iid}: {r['verdict']}; {len(r['p2p_broken'])} previously passing tests broken, "
              f"{len(r['f2p_failing'])} issue tests still failing" + (f"; {r['infra_error']}" if r["infra_error"] else ""))
        for t in r["p2p_broken"][:20]:
            print(f"  broken: {t}")
        results.append(r)
    if a.record_only:
        Path(a.out).write_text(json.dumps(results, indent=1) + "\n")
        if summary := os.environ.get("GITHUB_STEP_SUMMARY"):
            with open(summary, "a") as f:
                f.write("| Instance | Grade | Previously passing tests broken | Issue tests still failing | Error |\n"
                        "|---|---|---|---|---|\n")
                for r in results:
                    f.write(f"| {r['instance_id']} | {r['verdict']} | {len(r.get('p2p_broken', []))} | "
                            f"{len(r.get('f2p_failing', []))} | {r['infra_error'] or ''} |\n")
    return exit_code(results, a.record_only)


if __name__ == "__main__":
    sys.exit(main())
