# coding-agent-eval-harness

A harness that measures whether letting a coding agent search, edit and run tests in a loop fixes more real bugs than asking the same model for a patch in one shot. It runs both approaches (the two arms of the comparison) on SWE-bench Lite (300 GitHub issues from 12 Python projects) and grades every patch with the official SWE-bench test harness.

The agent works through an MCP (Model Context Protocol) server. The server's tools (search, read, edit, apply a patch, run Python, run tests, show the diff) execute inside the task's own Docker container, which has no network access and capped memory and CPU. It is a standard MCP server over stdio, so other MCP clients can connect to it. This harness's own loop is the only client tested so far.

## Run it

```sh
uv venv --python 3.12 .venv && uv pip install -r requirements.txt pytest
.venv/bin/python -m pytest -q tests                      # unit tests, no Docker or API needed

# Free dry run: a scripted policy applies each task's reference fix (the patch
# from the original pull request) through the
# MCP tools, and the official grader scores it. Checks the whole pipeline.
.venv/bin/python -m harness.run --run-id dry --ids psf__requests-1963 --policy scripted-gold --arms agent

# Paid run: both arms on 10 random tasks, stopping once measured spend reaches $5.
ANTHROPIC_API_KEY=... .venv/bin/python -m harness.run --run-id pilot --sample 10 --kill-usd 5
.venv/bin/python -m harness.report pilot
```

## How it works

`harness/run.py` takes one task at a time. It pulls the task's SWE-bench image, runs the agent in a container made from it, takes `git diff` of tracked files as the agent's patch, gets the single-shot patch, grades both with `swebench.harness.run_evaluation`, and deletes the image. Results append to `runs/RUN_ID/results.jsonl`, and a rerun skips finished tasks.

The agent arm (`harness/agent.py`) is a plain loop over the Messages API: the model calls tools until it replies without one, runs out of turns (60), spends its per-task budget (default $0.50; the full run used $0.10), or its prompt passes 95,000 tokens. Every turn's token counts and tool calls are logged, and cost is computed from the returned token counts at the published price (`harness/pricing.py`). Scratch files the agent writes, such as a script to reproduce the bug, are untracked, so they stay out of the patch.

The single-shot arm (`harness/single_shot.py`) sends SWE-bench's own BM25 prompt for the task: the issue plus about 13,000 tokens of repository files ranked against it by BM25, a keyword-matching retrieval score and grades the patch in the reply. Both arms use the same model at the same effort setting. Only the agent arm gets tools and more than one turn.

`harness/report.py` gives each arm's resolve rate with a 95% Wilson interval, the paired comparison on tasks both arms ran with an exact McNemar test, cost per task, and why the agent stopped.

## Regression gate

`harness/gate.py` is built to check a model-written patch before it merges. It applies the patch to its task's container, runs the task's tests with the official grader, and exits 1 if any test that passed before the patch now fails, or, with `--require-fix`, if the issue's own tests still fail. The `patch-gate` job in `.github/workflows/ci.yml` runs it on every pull request that adds or changes a file under `patches/`. On 24 October 2026 it ran on two pull requests, each adding one agent patch from the full run. It passed the patch for `django__django-11099` ([run](https://github.com/wguo7/coding-agent-eval-harness/actions/runs/40130761744)). It failed the patch for `django__django-13660`, which broke 2 previously passing tests in Django's shell command tests ([run](https://github.com/wguo7/coding-agent-eval-harness/actions/runs/40130765753)). Each job took under 2 minutes.

The `gate-selftest` job checks the gate itself on every push: the reference fix for `pytest-dev__pytest-11143` (in `tests/gate/pass/`) must pass, and the same fix with its one added condition negated (in `tests/gate/fail/`) must fail with previously passing tests broken. That task's tests need no network, so a failure means the gate or the patch, not an outside service. Run locally, the reference fix passed (exit 0) and the broken one failed (exit 1) with 2 previously passing tests broken. On GitHub's runners on 24 October 2026 the job took 2 minutes 13 seconds and gave the same two results.

## Dry run

The scripted policy applied the reference fix for one task from each of the 12 repositories through the MCP tools, and the official grader marked all 12 resolved, at 42 to 133 seconds per task. One grade first failed because conda activation broke partway through under x86 emulation and the tests ran in the wrong Python. The runner now grades again when the grader returns no test results.

## Results

The full run covered all 300 SWE-bench Lite tasks on 22 and 23 October 2026, with Claude Haiku 5.5 at medium effort in both arms (`effort` is the API setting for how much the model reasons before it answers). Cost is computed from the token counts the API returned, at the published price checked on 23 October 2026: per million tokens, $0.10 for input, $0.125 for cache writes, $0.01 for cache reads and $0.50 for output. No prompt passed 100,000 tokens, where a higher price starts.

| Arm | Resolved | 95% Wilson interval | Cost for all 300 tasks |
|---|---|---|---|
| Agent | 202 of 300 (67.3%) | 61.8% to 72.4% | $1.45 |
| Single-shot | 91 of 300 (30.3%) | 25.4% to 35.8% | $0.88 |

Paired by task, the agent fixed 117 tasks the single-shot arm missed, and the single-shot arm fixed 6 the agent missed. Both fixed 85 and neither fixed 92 (exact McNemar p = 8.4 x 10^-28). The agent took a median of 8 turns (at most 52) and spent a median of $0.003 per task (at most $0.062). It finished on its own on 299 tasks and reached the 95,000-token prompt limit on one. The $0.10 per-task budget set for this run never stopped it.

The BM25 prompt held every file the reference fix edits on 99 of the 300 tasks. These groups were not assigned at random, so tasks where BM25 finds every file may also differ in difficulty. On those 99 the agent resolved 79 (70.8% to 86.5%) and the single-shot arm 60 (50.8% to 69.7%): 21 tasks were fixed only by the agent and 2 only by the single-shot arm (p = 6.6 x 10^-5). On the other 201, where the prompt missed at least one needed file, the agent resolved 123 (61.2%, 54.3% to 67.7%) and the single-shot arm 31 (15.4%, 11.1% to 21.1%): 96 fixed only by the agent and 4 only by the single-shot arm (p = 6.4 x 10^-24). Most of the gap comes from that second group.

Of the single-shot arm's 209 misses, 85 patches did not apply (every grader log for these reports the failed apply), 50 replies held no patch (all on tasks whose prompt lacked a needed file), and 67 patches applied and failed the tests. The other 7 produced no test results. The agent returned an empty patch on 4 tasks. Most of those 85 are a retrieval failure too: 68 edit a file the prompt never showed, so the model wrote the patch against code it could not see. Part of the gap therefore measures how often a one-shot reply yields a usable patch at all. Restricted to the 165 tasks where the single-shot patch applied, the agent resolved 115 and the single-shot arm 91: 30 tasks were fixed only by the agent and 6 only by the single-shot arm (p = 7.0 x 10^-5).

Four grades from the Mac could not be trusted, so they were graded again on GitHub's x86 runners, which need no emulation ([run](https://github.com/wguo7/coding-agent-eval-harness/actions/runs/40142420554), 24 October 2026). The numbers above include those grades. Three were single-shot grades where the compiler crashed while the grader rebuilt astropy or scikit-learn under emulation, so the package failed to import. The fourth was an agent patch for `sympy__sympy-11870`, whose tests ran past the grader's 30-minute limit on the Mac. On x86 the astropy patch resolved its task. The other three ran their tests normally and failed them, each leaving one issue test failing. Eight further grades produced no test results (7 single-shot, 1 agent); in each, the test log shows the patch breaking the run through a syntax or indentation error or an exception raised in the file it edits. Those count as unresolved.

A 10-task pilot ran first, on 21 October, to measure cost before the full run. It gave agent 7 of 10 and single-shot 2 of 10; `results/pilot.md` keeps it, and `results/full.md` holds the full report, including results for each repository.

## Limits

SWE-bench's images are x86-64. On an Apple silicon Mac they run under emulation, which is slow and occasionally flaky, and each image is 3 to 5 GB, so the runner stops when the host has less than 25 GB free. The agent's sandbox has no network, so a few repository tests that need the network (the requests tests call an outside HTTP service) fail inside it whatever the patch. The grader's containers keep Docker's default network, so this limits what the agent can check, not how its patch is scored.
