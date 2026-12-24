# coding-agent-eval-harness

A harness that measures whether letting a coding agent search, edit and run tests in a loop fixes more real bugs than asking the same model for a patch in one shot. It runs both approaches (the arms of the comparison) on SWE-bench Lite (300 GitHub issues from 12 Python projects) and grades every patch with the official SWE-bench test harness. A third arm, the oracle arm, gives the one-shot model the files that the reference fix (the patch from the original pull request) edits, to separate what the agent loop adds from what better retrieval would add.

The agent works through an MCP (Model Context Protocol) server. The server's tools (search, read, edit, apply a patch, run Python, run tests, show the diff) execute inside the task's own Docker container, which has no network access and capped memory and CPU. It is a standard MCP server over stdio, so other MCP clients can connect to it. This harness's own loop is the only client tested so far.

## Run it

```sh
uv venv --python 3.12 .venv && uv pip install -r requirements.txt pytest
.venv/bin/python -m pytest -q tests                      # unit tests, no Docker or API needed

python3 scripts/readme_numbers.py                        # recompute the results below from results/per_task.csv

# Free dry run (needs Docker and 25 GB of free disk): a scripted policy applies the
# task's reference fix (the patch from the original pull request) through the MCP
# tools, and the official grader scores it. Checks the whole pipeline.
.venv/bin/python -m harness.run --run-id dry --ids pytest-dev__pytest-11143 --policy scripted-gold --arms agent

# Paid run: both arms on 10 random tasks, stopping once measured spend reaches $5.
ANTHROPIC_API_KEY=... .venv/bin/python -m harness.run --run-id pilot --sample 10 --kill-usd 5
.venv/bin/python -m harness.report pilot

# Oracle arm: the one-shot model given the files the reference fix edits, run through
# the claude command line on a Claude subscription (no API key).
.venv/bin/python -m harness.run --run-id oracle --arms oracle
.venv/bin/python -m harness.report pilot oracle
```

## How it works

`harness/run.py` takes one task at a time. It pulls the task's SWE-bench image, runs the agent in a container made from it, takes `git diff` of tracked files as the agent's patch, gets the single-shot patch, grades both with `swebench.harness.run_evaluation`, and deletes the image. Results append to `runs/RUN_ID/results.jsonl`, and a rerun skips finished tasks.

The agent arm (`harness/agent.py`) is a plain loop over the Messages API: the model calls tools until it replies without one, runs out of turns (60), spends its per-task budget (default $0.50; set to $0.10 for the full run), or its prompt passes 95,000 tokens. Every turn's token counts and tool calls are logged, and cost is computed from the returned token counts at the published price (`harness/pricing.py`). Scratch files the agent writes, such as a script to reproduce the bug, are untracked, so they stay out of the patch.

The single-shot arm (`harness/single_shot.py`) sends SWE-bench's own BM25 prompt for the task: the issue plus about 13,000 tokens of repository files ranked against it by BM25, a keyword-matching retrieval score, and grades the patch in the reply. Both arms use the same model at the same effort setting (how much the model reasons before it answers). Only the agent arm gets tools and more than one turn.

The oracle arm (`run_cli_single_shot`) sends SWE-bench's oracle prompt instead: the issue plus the full text of every file the reference fix edits. It runs through the `claude -p` command line on a Claude subscription, with no tools, an empty system prompt, no settings files and the API arm's 16,000-token output limit. The command line still adds about 600 tokens of environment notes, such as the date. Model-written diffs often carry wrong line counts in their hunk headers (`@@ -10,4 +10,5 @@`), and `patch` then rejects them. `recount_hunks` rewrites those counts from the lines under each header. Its only other change is to put back the leading space that a blank context line needs and models often drop. The oracle arm applies it to every reply and keeps the raw patch alongside.

`harness/report.py` gives each arm's resolve rate with a 95% Wilson interval, the paired comparison on tasks both arms ran with an exact McNemar test, cost per task, and why the agent stopped. Given several runs, it also pairs the agent and oracle arms, and the oracle and BM25 arms.

## Regression gate

`harness/gate.py` is built to check a model-written patch before it merges. It applies the patch to its task's container, runs the task's tests with the official grader, and exits 1 if any test that passed before the patch now fails, or, with `--require-fix`, if the issue's own tests still fail. It also exits 1 if the grader's report leaves out any of the task's tests, so an incomplete report cannot pass. The `patch-gate` job in `.github/workflows/ci.yml` runs it on every pull request that adds or changes a file under `patches/`. On 24 October 2026 it ran on two pull requests, each adding one agent patch from the full run. It passed the patch for `django__django-11099` ([run](https://github.com/wguo7/coding-agent-eval-harness/actions/runs/40130761744)). It failed the patch for `django__django-13660`, which broke 2 previously passing tests in Django's shell command tests ([run](https://github.com/wguo7/coding-agent-eval-harness/actions/runs/40130765753)). Each job took under 2 minutes.

The `gate-selftest` job checks the gate itself on every push: the reference fix for `pytest-dev__pytest-11143` (in `tests/gate/pass/`) must pass, and the same fix with its one added condition negated (in `tests/gate/fail/`) must fail with previously passing tests broken. That task's tests need no network, so a failure means the gate or the patch, not an outside service. Run locally, the reference fix passed (exit 0) and the broken one failed (exit 1) with 2 previously passing tests broken. On GitHub's runners on 24 October 2026 the job took 2 minutes 13 seconds and gave the same two results.

## Dry run

The scripted policy applied the reference fix for one task from each of the 12 repositories through the MCP tools, and the official grader marked all 12 resolved, at 42 to 133 seconds per task. The `dry-run` job in `ci.yml` repeats this for `pytest-dev__pytest-11143` on every push. One grade first failed because conda activation broke partway through under x86 emulation and the tests ran in the wrong Python. The runner now grades again when the grader returns no test results.

## Results

The full run covered all 300 SWE-bench Lite tasks on 22 and 23 October 2026, with Claude Haiku 5.5 at medium effort in both API arms. Cost is computed from the token counts the API returned, at the published price checked on 23 October 2026: per million tokens, $0.10 for input, $0.125 for cache writes, $0.01 for cache reads and $0.50 for output. No prompt in those arms passed 100,000 tokens, where a higher price starts. The oracle arm ran on 26 October with the same model and effort on a subscription, so it was not billed per token. At the API price its tokens would have cost about $2.05, counting the command line's one-hour cache writes at twice the input price and including two prompts over 100,000 tokens.

| Arm | Resolved | 95% Wilson interval | Cost for all 300 tasks |
|---|---|---|---|
| Agent | 202 of 300 (67.3%) | 61.8% to 72.4% | $1.45 |
| Single-shot, oracle files, hunk counts repaired | 182 of 300 (60.7%) | 55.0% to 66.0% | subscription (about $2.05 at API price) |
| Single-shot, BM25 files, hunk counts repaired | 114 of 300 (38.0%) | 32.7% to 43.6% | same replies as the BM25 row below |
| Single-shot, BM25 files, as written | 91 of 300 (30.3%) | 25.4% to 35.8% | $0.88 |

Paired by task against the strongest one-shot arm, the oracle arm, the agent fixed 32 tasks the oracle arm missed and the oracle arm fixed 12 the agent missed (exact McNemar p = 0.0037); both fixed 170 and neither 86. Against the BM25 arm with hunk counts repaired, 96 tasks were fixed only by the agent and 8 only by the BM25 arm (p = 2.8 x 10^-20). Against the BM25 arm as written, the split is 117 to 6, with 85 fixed by both and 92 by neither (p = 8.4 x 10^-28).

Most of the gap between the agent and a one-shot BM25 prompt closes when the one-shot model is given the right files. With hunk counts repaired, the oracle prompt raises it from 114 to 182, which closes 68 of the 88 tasks between it and the agent. That is not retrieval alone: the oracle prompt gives whole files and tells the model which files to edit, information neither the agent nor a real user has, and on the 99 tasks where BM25 already held every needed file the oracle arm still resolved 73, against 67 for the BM25 arm with hunk counts repaired and 60 as written. The oracle arm was also run differently, through the command line on 26 October rather than the API on 22 and 23 October (see Limits). The repair was applied differently too: every oracle reply went through it, while for the BM25 arm only the 71 non-applying patches it changed were graded again, and patches that had applied kept their first grade.

The agent took a median of 8 turns (at most 52) and spent a median of $0.003 per task (at most $0.062). It finished on its own on 299 tasks and reached the 95,000-token prompt limit on one. The $0.10 per-task budget set for this run never stopped it.

The BM25 prompt held every file the reference fix edits on 99 of the 300 tasks. These groups were not assigned at random, so tasks where BM25 finds every file may also differ in difficulty. On those 99 the agent resolved 79 (70.8% to 86.5%), the oracle arm 73 and the BM25 single-shot arm as written 60 (50.8% to 69.7%). Against the BM25 arm as written, 21 tasks were fixed only by the agent and 2 only by the single-shot arm (p = 6.6 x 10^-5). On the other 201, where the BM25 prompt missed at least one needed file, the agent resolved 123 (61.2%, 54.3% to 67.7%), the oracle arm 109 and the BM25 single-shot arm as written 31 (15.4%, 11.1% to 21.1%): 96 fixed only by the agent and 4 only by the BM25 arm (p = 6.4 x 10^-24). Against the oracle arm the agent led 8 to 2 on the first group (p = 0.11) and 24 to 10 on the second (p = 0.024).

Of the BM25 single-shot arm's 209 misses as written, 85 patches did not apply (every grader log for these reports the failed apply), 50 replies held no patch (all on tasks whose prompt lacked a needed file), and 67 patches applied and failed the tests. The other 7 produced no test results. The agent returned an empty patch on 4 tasks. Most of those 85 are a retrieval failure too: 68 edit a file the prompt never showed, so the model wrote the patch against code it could not see. Many also had wrong hunk line counts. `recount_hunks` changed 71 of the 85, and graded again, 23 of those resolved, 13 applied and failed, 32 still did not apply and 3 produced no test results; that gives the 114 in the table. Restricted to the 165 tasks where the single-shot patch applied as written, the agent resolved 115 and the single-shot arm 91: 30 tasks were fixed only by the agent and 6 only by the single-shot arm (p = 7.0 x 10^-5). The oracle arm's 118 misses were 14 replies with no patch, 10 patches that did not apply after the recount, 2 with no test results and 92 that applied and failed. The recount changed 122 of its 300 patches, 69 of them in tasks it resolved.

Four grades from the Mac could not be trusted, so they were graded again on GitHub's x86 runners, which need no emulation ([run](https://github.com/wguo7/coding-agent-eval-harness/actions/runs/40142420554), 24 October 2026). The numbers above include those grades. Three were BM25 single-shot grades of patches as written, where the compiler crashed while the grader rebuilt astropy or scikit-learn under emulation, so the package failed to import. The fourth was an agent patch for `sympy__sympy-11870`, whose tests ran past the grader's 30-minute limit on the Mac. On x86 the astropy patch resolved its task. The other three ran their tests normally and failed them, each leaving one issue test failing. The oracle arm hit the same import failure on `scikit-learn__scikit-learn-25500`. Graded again on x86 ([run](https://github.com/wguo7/coding-agent-eval-harness/actions/runs/41900572432), 4 November 2026), its patch ran the tests normally and failed one issue test, so it stays unresolved. Ten further grades produced no test results (7 BM25 single-shot, 2 oracle, 1 agent); in each, the test log shows the patch breaking the run through a syntax or indentation error or an exception raised in the file it edits. Those count as unresolved.

A 10-task pilot ran first, on 21 October, to measure cost before the full run. It gave agent 7 of 10 and single-shot 2 of 10, and `results/pilot.md` keeps it. A pilot of the oracle arm on the same 10 tasks, on 26 October, gave 6 of 10. `results/full.md` holds the full report for the two API arms, and `results/oracle.md` adds the oracle arm, both with results for each repository. `results/per_task.csv` has one row for each arm and task (outcome, tokens, cost, turns), and `scripts/readme_numbers.py` recomputes the counts, intervals, p-values and costs in this section from it.

## Limits

SWE-bench's images are x86-64. On an Apple silicon Mac they run under emulation, which is slow and occasionally flaky, and each image is 3 to 5 GB, so the runner stops when the host has less than 25 GB free. The agent's sandbox has no network, so a few repository tests that need the network (the requests tests call an outside HTTP service) fail inside it whatever the patch. The grader's containers keep Docker's default network, so this limits what the agent can check, not how its patch is scored. Scores for the requests tasks can still change over time, because those tests depend on an outside server. On 23 December 2026 the reference fix for `psf__requests-1963`, which had resolved in October, passed every test for the issue but failed two others, with errors that the server's TLS certificate could not be verified.

The oracle arm ran through the `claude -p` command line rather than the API. The model and effort setting match the API arms, but the command line adds its own short preamble and caches the prompt differently, so its token counts are not directly comparable with the API arms' counts.
