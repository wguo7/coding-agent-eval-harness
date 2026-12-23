"""Runs the agent and the single-shot baseline on SWE-bench Lite tasks, one
task at a time, and grades each patch with the official SWE-bench harness.

Each task's Docker image is pulled, used for the agent's sandbox and for
grading, then deleted, so disk use stays at about one image (4 GB) at a time.
Results append to runs/RUN_ID/results.jsonl; a rerun skips finished tasks.

    python -m harness.run --run-id pilot --sample 10 --model claude-haiku-5-5 --kill-usd 5
    python -m harness.run --run-id dry --ids psf__requests-2317 --policy scripted-gold
    python -m harness.run --run-id oracle --arms oracle   # claude -p on a subscription, no API key

The oracle arm is the single-shot baseline given SWE-bench's oracle prompt (the
issue plus every file the reference fix edits) and run through `claude -p`.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import random
import re
import shutil
import subprocess
import sys
import time
from pathlib import Path

from harness.agent import AnthropicPolicy, ScriptedPolicy, run_agent
from harness.sandbox import Sandbox

ROOT = Path(__file__).resolve().parent.parent
GRADE_TIMEOUT = 1800
MIN_FREE_GB = 25  # refuse to start a task below this much free disk on the host
CACHE_LIMIT_GB = 5
DISK_WAIT_S = 2 * 3600


def free_gb(path: str = "/System/Volumes/Data" if os.path.exists("/System/Volumes/Data") else "/") -> float:
    st = os.statvfs(path)
    return st.f_bavail * st.f_frsize / 1e9


def reclaim_disk(prune_build_cache: bool = False) -> None:
    """On request, empties Docker's whole build cache once it passes
    CACHE_LIMIT_GB. On a Colima VM, trims the VM's filesystem so space from deleted images returns to the host
    (otherwise the VM's disk file only grows)."""
    r = subprocess.run(["docker", "system", "df", "--format", "{{.Type}} {{.Size}}"], capture_output=True, text=True)
    for line in r.stdout.splitlines():
        if line.startswith("Build Cache"):
            m = re.fullmatch(r"([\d.]+)([kMGT]?)B", line.split()[-1])
            gb = float(m.group(1)) * {"": 1e-9, "k": 1e-6, "M": 1e-3, "G": 1, "T": 1e3}[m.group(2)] if m else 0
            if prune_build_cache and gb > CACHE_LIMIT_GB:
                subprocess.run(["docker", "buildx", "prune", "-af"], capture_output=True)  # "builder prune" missed it
    if shutil.which("colima") and subprocess.run(["colima", "status"], capture_output=True).returncode == 0:
        subprocess.run(["colima", "ssh", "--", "sudo", "fstrim", "-a"], capture_output=True)


def load_tasks(with_prompts: bool = True):
    from datasets import load_dataset

    tasks = {r["instance_id"]: r for r in load_dataset("SWE-bench/SWE-bench_Lite", split="test")}
    if not with_prompts:
        return tasks, {}
    prompts = {r["instance_id"]: r["text"] for r in load_dataset("princeton-nlp/SWE-bench_Lite_bm25_13K", split="test")}
    return tasks, prompts


def pull(image: str, attempts: int = 5) -> None:
    """Pulls the x86 image, retrying with a growing wait: Docker Hub pulls fail now and then."""
    for k in range(1, attempts + 1):
        r = subprocess.run(["docker", "pull", "-q", "--platform", "linux/amd64", image], capture_output=True, text=True)
        if r.returncode == 0:
            return
        print(f"PULL failed ({k}/{attempts}) {image}: {r.stderr.strip()[-200:]}", flush=True)
        if k < attempts:
            time.sleep(60 * k)
    raise RuntimeError(f"could not pull {image}")


def image_for(task: dict) -> str:
    from swebench.harness.utils import make_test_spec

    return make_test_spec(task).image


def gold_script(task: dict) -> list[tuple[str, dict]]:
    """Tool calls that apply the reference fix, for a dry run with no model."""
    files = [l[6:] for l in task["patch"].splitlines() if l.startswith("+++ b/")]
    test_files = [l[6:] for l in task["test_patch"].splitlines() if l.startswith("+++ b/")]
    calls: list[tuple[str, dict]] = [
        ("find_files", {"name_pattern": Path(files[0]).name}),
        ("read_file", {"path": files[0], "start_line": 1, "end_line": 40}),
        ("search", {"pattern": "def ", "path": files[0]}),
        ("apply_patch", {"diff": task["patch"]}),
        ("show_diff", {}),
    ]
    if test_files and task["repo"] != "django/django":
        calls.append(("run_tests", {"target": test_files[0]}))
    return calls


def grade(run_dir: Path, run_id: str, arm: str, iid: str, patch: str, model_name: str, attempts: int = 2) -> dict:
    """Grades one patch with swebench.harness.run_evaluation. Returns the
    instance's report entry, or {"resolved": False, "error": ...}.

    A report with no test results means the tests never ran properly (under
    x86 emulation, conda activation occasionally fails and the tests start in
    the wrong Python), so that case is graded again, up to `attempts` times."""
    if not patch.strip():
        return {"resolved": False, "error": "empty patch"}
    preds = run_dir / f"preds_{arm}_{iid}.json"
    preds.write_text(json.dumps([{"instance_id": iid, "model_name_or_path": model_name, "model_patch": patch}]))
    entry: dict = {"resolved": False, "error": "not graded"}
    for attempt in range(1, attempts + 1):
        grade_id = f"{run_id}-{arm}" + (f"-retry{attempt - 1}" if attempt > 1 else "")
        log = run_dir / "grade_logs" / f"{arm}_{iid}_{attempt}.log"
        log.parent.mkdir(exist_ok=True)
        report = run_dir / "logs" / "run_evaluation" / grade_id / model_name / iid / "report.json"
        # swebench skips an instance that already has a report under this id, and a stale report would then be
        # read as this patch's result (a resumed run, or the gate checking a second patch for the same task).
        shutil.rmtree(report.parent, ignore_errors=True)
        (run_dir / "grade_reports").mkdir(exist_ok=True)
        for old in (run_dir / "grade_reports").glob(f"{model_name}.{grade_id}.json"):
            old.unlink()
        with log.open("w") as f:
            subprocess.run([sys.executable, "-m", "swebench.harness.run_evaluation", "-p", str(preds), "-i", iid,
                            "-id", grade_id, "--max_workers", "1", "--report_dir", str(run_dir / "grade_reports")],
                           cwd=run_dir, stdout=f, stderr=subprocess.STDOUT, timeout=GRADE_TIMEOUT + 600)
        if not report.exists():
            entry = {"resolved": False, "error": f"no report; see {log.relative_to(run_dir)}"}
            continue
        entry = json.loads(report.read_text())[iid]
        entry["grade_attempts"] = attempt
        if "tests_status" in entry:
            return entry
        entry["error"] = "tests produced no results"
    return entry


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--run-id", required=True)
    ap.add_argument("--ids", nargs="*", default=[])
    ap.add_argument("--sample", type=int, default=0, help="random tasks, stratified by nothing, seeded")
    ap.add_argument("--seed", type=int, default=0)
    ap.add_argument("--policy", choices=["anthropic", "scripted-gold"], default="anthropic")
    ap.add_argument("--model", default="claude-haiku-5-5")
    ap.add_argument("--effort", default="medium")
    ap.add_argument("--arms", nargs="+", default=["agent", "single"])
    ap.add_argument("--max-turns", type=int, default=60)
    ap.add_argument("--task-budget-usd", type=float, default=0.50)
    ap.add_argument("--kill-usd", type=float, default=5.0, help="stop the run once measured spend reaches this")
    ap.add_argument("--keep-images", action="store_true")
    ap.add_argument("--prune-build-cache", action="store_true",
                    help=f"empty Docker's build cache, other projects' included, once it passes {CACHE_LIMIT_GB} GB")
    a = ap.parse_args()

    tasks, prompts = load_tasks()
    if "oracle" in a.arms:
        from datasets import load_dataset

        oracle = {r["instance_id"]: r["text"] for r in load_dataset("princeton-nlp/SWE-bench_Lite_oracle", split="test")}
    ids = a.ids or sorted(tasks)
    if a.sample:
        ids = random.Random(a.seed).sample(sorted(tasks), a.sample)
    run_dir = ROOT / "runs" / a.run_id
    (run_dir / "transcripts").mkdir(parents=True, exist_ok=True)
    out = run_dir / "results.jsonl"
    done = set()
    spent = 0.0
    if out.exists():
        for line in out.read_text().splitlines():
            r = json.loads(line)
            done.add((r["arm"], r["instance_id"]))
            spent += r.get("cost_usd", 0.0)
    (run_dir / "config.json").write_text(json.dumps({**vars(a), "ids": ids}, indent=1))

    client = None
    if a.policy == "anthropic" and {"agent", "single"} & set(a.arms):
        import anthropic

        client = anthropic.Anthropic()

    for n, iid in enumerate(ids, 1):
        task = tasks[iid]
        todo = [arm for arm in a.arms if (arm, iid) not in done]
        if not todo:
            continue
        if spent >= a.kill_usd:
            print(f"KILL: measured spend ${spent:.2f} reached --kill-usd {a.kill_usd}; stopping before {iid}")
            break
        # Touching runs/RUN_ID/PAUSE stops the run cleanly between tasks; a rerun resumes.
        if (run_dir / "PAUSE").exists():
            print(f"PAUSED before {iid}; remove {run_dir / 'PAUSE'} and rerun to resume")
            break
        if free_gb() < MIN_FREE_GB:
            reclaim_disk(a.prune_build_cache)
            # Host free space also moves with macOS swap, which shrinks on its own; wait for it before giving up.
            waited = 0
            while free_gb() < MIN_FREE_GB and waited < DISK_WAIT_S:
                if waited == 0:
                    print(f"WAIT: {free_gb():.0f} GB free, below {MIN_FREE_GB} GB; rechecking every 5 min")
                time.sleep(300)
                waited += 300
            if free_gb() < MIN_FREE_GB:
                print(f"STOP: {free_gb():.0f} GB free on the host, below {MIN_FREE_GB} GB; stopping before {iid}")
                break
        image = image_for(task)
        pull(image)
        for arm in todo:
            t0 = time.time()
            rec = {"arm": arm, "instance_id": iid, "repo": task["repo"]}
            if arm == "oracle":
                from harness.single_shot import recount_hunks, run_cli_single_shot

                raw, usage, list_cost, reply = run_cli_single_shot(a.model, oracle[iid], a.effort)
                patch = recount_hunks(raw)
                rec.update(raw_patch=raw, recounted=patch != raw)
                # Billed to the subscription, so it does not count toward --kill-usd.
                rec.update(usage=usage, cost_usd=0.0, list_price_usd=list_cost, billing="subscription",
                           stop="done", turns=1, reply=reply)
                model_name = f"oracle-{a.model}"
            elif arm == "single":
                if a.policy != "anthropic":
                    continue
                from harness.single_shot import files_in_prompt, run_single_shot

                patch, usage, cost, reply = run_single_shot(client, a.model, prompts[iid], a.effort)
                found, edited = files_in_prompt(prompts[iid], task["patch"])
                rec.update(usage=usage, cost_usd=cost, stop="done", turns=1, reply=reply,
                           gold_files_in_prompt=found == edited)
                model_name = f"single-{a.model}"
            else:
                policy = (AnthropicPolicy(a.model, a.effort) if a.policy == "anthropic"
                          else ScriptedPolicy(gold_script(task)))
                with Sandbox(image) as box:
                    res = asyncio.run(run_agent(task, box.name, policy, run_dir / "transcripts" / f"{iid}.jsonl",
                                                max_turns=a.max_turns, budget_usd=a.task_budget_usd))
                    patch = box.diff()
                rec.update(usage=res.totals(), cost_usd=res.cost, stop=res.stop, turns=len(res.turns),
                           tool_calls=sum(len(t.tool_calls) for t in res.turns))
                model_name = f"agent-{policy.model}"
            rec["patch_lines"] = patch.count("\n")
            rec["patch"] = patch
            g = grade(run_dir, a.run_id, arm, iid, patch, model_name)
            rec["resolved"] = bool(g.get("resolved"))
            rec["grade_error"] = g.get("error")
            rec["grade_attempts"] = g.get("grade_attempts", 0)
            rec["seconds"] = round(time.time() - t0, 1)
            spent += rec.get("cost_usd", 0.0)
            with out.open("a") as f:
                f.write(json.dumps(rec) + "\n")
            print(f"[{n}/{len(ids)}] {iid} {arm}: resolved={rec['resolved']} stop={rec['stop']} "
                  f"turns={rec['turns']} ${rec.get('cost_usd', 0):.4f} {rec['seconds']}s (run total ${spent:.2f})",
                  flush=True)
        if not a.keep_images:
            subprocess.run(["docker", "rmi", "-f", image], capture_output=True)
            reclaim_disk(a.prune_build_cache)


if __name__ == "__main__":
    main()
