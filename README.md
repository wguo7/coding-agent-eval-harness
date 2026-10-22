# coding-agent-eval-harness

A harness that measures whether letting a coding agent search, edit and run tests in a loop fixes more real bugs than asking the same model for a patch in one shot. It runs both approaches (the two arms of the comparison) on SWE-bench Lite (300 GitHub issues from 12 Python projects) and grades every patch with the official SWE-bench test harness.

The agent works through an MCP server. The server's tools (search, read, edit, apply a patch, run Python, run tests, show the diff) execute inside the task's own Docker container, which has no network access and capped memory and CPU. It is a standard MCP server over stdio, so other MCP clients can connect to it; this harness's own loop is the only client tested so far.

## Run it

```sh
uv venv --python 3.12 .venv && uv pip install -r requirements.txt pytest
.venv/bin/python -m pytest -q tests                      # unit tests, no Docker or API needed

# Free dry run: a scripted policy applies each task's reference fix through the
# MCP tools, and the official grader scores it. Checks the whole pipeline.
.venv/bin/python -m harness.run --run-id dry --ids psf__requests-1963 --policy scripted-gold --arms agent

# Paid run: both arms on 10 random tasks, stopping once measured spend reaches $5.
ANTHROPIC_API_KEY=... .venv/bin/python -m harness.run --run-id pilot --sample 10 --kill-usd 5
.venv/bin/python -m harness.report pilot
```

## How it works

`harness/run.py` takes one task at a time. It pulls the task's SWE-bench image, runs the agent in a container made from it, takes `git diff` of tracked files as the agent's patch, gets the single-shot patch, grades both with `swebench.harness.run_evaluation`, and deletes the image. Results append to `runs/RUN_ID/results.jsonl`, and a rerun skips finished tasks.

The agent arm (`harness/agent.py`) is a plain loop over the Messages API: the model calls tools until it replies without one, runs out of turns (60), spends its per-task budget ($0.50), or its prompt passes 95,000 tokens. Every turn's token counts and tool calls are logged, and cost is computed from the returned token counts at the published price (`harness/pricing.py`). Scratch files the agent writes, such as a script to reproduce the bug, are untracked, so they stay out of the patch.

The single-shot arm (`harness/single_shot.py`) sends SWE-bench's own BM25 prompt for the task (the issue plus about 13,000 tokens of files ranked by BM25 against it) and grades the patch in the reply. Both arms use the same model and settings.

`harness/report.py` gives each arm's resolve rate with a 95% Wilson interval, the paired comparison on tasks both arms ran with an exact McNemar test, cost per task, and why the agent stopped.

## Regression gate

`harness/gate.py` is built to check a model-written patch before it merges. It applies the patch to its task's container, runs the task's tests with the official grader, and exits 1 if any test that passed before the patch now fails, or, with `--require-fix`, if the issue's own tests still fail. The `patch-gate` job in `.github/workflows/ci.yml` runs it on every pull request that adds or changes a file under `patches/`.

The `gate-selftest` job checks the gate itself on every push: the reference fix for `pytest-dev__pytest-11143` (in `tests/gate/pass/`) must pass, and the same fix with its one added condition negated (in `tests/gate/fail/`) must fail with previously passing tests broken. That task's tests need no network, so a failure means the gate or the patch, not an outside service. Run locally, the reference fix passed (exit 0) and the broken one failed (exit 1) with 2 previously passing tests broken. The workflow has not yet run on GitHub.

## Dry run

The scripted policy applied the reference fix for one task from each of the 12 repositories through the MCP tools, and the official grader marked all 12 resolved, at 42 to 133 seconds per task. One grade first failed because conda activation broke partway through under x86 emulation and the tests ran in the wrong Python. The runner now grades again when the grader returns no test results.

## Results

A 10-task pilot ran on 21 October 2026: ten SWE-bench Lite tasks drawn at random (seed 0) from seven repositories, with Claude Haiku 5.5 at medium effort in both arms.

| Arm | Resolved | 95% Wilson interval | Cost for all 10 tasks |
|---|---|---|---|
| Agent | 7 of 10 | 39.7% to 89.2% | $0.054 |
| Single-shot | 2 of 10 | 5.7% to 51.0% | $0.030 |

The agent fixed five tasks the single-shot arm missed, and the single-shot arm fixed none the agent missed. With ten tasks that difference is not significant (exact McNemar p = 0.0625). The agent's runs were short: a median of 10 turns, at most 21, and its largest prompt was about 34,000 tokens. Most of its input was read from the prompt cache, which is why a task cost about half a cent.

On these ten tasks the gap lines up with retrieval. The BM25 prompt contained the file the reference fix edits on only 2 of the 10 tasks, and on those two each arm resolved one. On the other eight the agent, which finds files with its own search, resolved six and the single-shot arm one. That one single-shot fix was a correct patch to a file the prompt never showed; the model may have recalled the code from training, though one patch cannot show that. Of the single-shot arm's other seven misses there, four patches failed to apply, one reply had no patch, and two patches applied but failed the tests. When five of those requests were sent again, the model declined three times, saying the file it needed was not in the prompt. Two tasks with the file present are too few to separate retrieval from the other differences between the arms. The report now prints this split for every run, so the full run will measure it on many more tasks.

The full 300-task run has not been done yet, so these numbers describe ten tasks and nothing wider.

## Limits

SWE-bench's images are x86-64. On an Apple silicon Mac they run under emulation, which is slow and occasionally flaky, and each image is 3 to 5 GB, so the runner stops when the host has less than 25 GB free. The agent's sandbox has no network, so a few repository tests that need the network (the requests tests call an outside HTTP service) fail inside it whatever the patch. The grader's containers keep Docker's default network, so this limits what the agent can check, not how its patch is scored.
