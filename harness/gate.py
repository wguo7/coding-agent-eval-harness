"""Regression gate for a model-written patch: applies it to its SWE-bench task
in the task's container, runs the task's tests with the official grader, and
exits 1 if any test that passed before the patch now fails, or (with
--require-fix) if the tests the issue is about still fail.

    python -m harness.gate patches/psf__requests-2317.diff --require-fix

The file name, minus .diff, is the SWE-bench Lite instance id.
"""

from __future__ import annotations

import argparse
import subprocess
import sys
from pathlib import Path

from harness.run import ROOT, grade, image_for, load_tasks


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("patches", nargs="+")
    ap.add_argument("--require-fix", action="store_true")
    a = ap.parse_args()
    tasks, _ = load_tasks(with_prompts=False)
    run_dir = ROOT / "runs" / "gate"
    run_dir.mkdir(parents=True, exist_ok=True)
    failed = 0
    for p in map(Path, a.patches):
        iid = p.name.removesuffix(".diff")
        if iid not in tasks:
            print(f"{p}: {iid} is not a SWE-bench Lite instance id")
            failed += 1
            continue
        # The grader pulls images for the host's platform; on an arm64 host,
        # fetch the x86 image first.
        subprocess.run(["docker", "pull", "-q", "--platform", "linux/amd64", image_for(tasks[iid])], capture_output=True)
        g = grade(run_dir, "gate", "gate", iid, p.read_text(), "gate")
        status = g.get("tests_status", {})
        broken = status.get("PASS_TO_PASS", {}).get("failure", [])
        unfixed = status.get("FAIL_TO_PASS", {}).get("failure", [])
        ok = not g.get("error") and not broken and not (a.require_fix and unfixed)
        print(f"{iid}: {'PASS' if ok else 'FAIL'}; {len(broken)} previously passing tests broken, "
              f"{len(unfixed)} issue tests still failing" + (f"; {g['error']}" if g.get("error") else ""))
        for t in broken[:20]:
            print(f"  broken: {t}")
        failed += not ok
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
