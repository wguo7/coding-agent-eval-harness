# Grading audit, full run (23 October 2026)

These are the grades that did not resolve on the Mac, by cause; the x86 regrade below changed one of them. Logs were read in `runs/full/logs` (not committed).

- Single-shot, grader wrote no report: 85. All 85 grader logs report that the patch failed to apply.
  68 of the 85 edit a file the BM25 prompt never showed; 17 edit only files it showed.
- Single-shot, no patch in the reply: 50, all on tasks whose BM25 prompt lacked a file the reference fix edits. Agent: 4.
- Patch applied, tests produced no results: 12 (10 single-shot, 2 agent).
  - Patch broke the test run (syntax or indentation error, or an exception in the edited file): 8. They are single
    django-11630, sympy-20212, django-11905, pytest-6116, django-15320, django-14411, pytest-11143, and agent django-11905.
  - Grader environment: 3 single-shot (compiler crash rebuilding the package under x86 emulation): astropy-6938,
    scikit-learn-25747, scikit-learn-25500. Unknown: agent sympy-11870 (tests past the 30-minute limit on the Mac).
  - Regraded on GitHub's x86 runners, 24 October 2026
    (https://github.com/wguo7/coding-agent-eval-harness/actions/runs/40129809808): astropy-6938 PASS (resolved);
    the other three FAIL with 0 previously passing tests broken and 1 issue test still failing. results.jsonl and
    full.md use these grades. A rerun the same day gave the same four grades
    (https://github.com/wguo7/coding-agent-eval-harness/actions/runs/40142420554).

Final: agent 202/300 (61.8% to 72.4%), single-shot 91/300 (25.4% to 35.8%), paired 117 vs 6, exact McNemar p = 8.4e-28.
On the 165 tasks where the single-shot patch applied: agent 115, single-shot 91, paired 30 vs 6, p = 7.0e-5.

## Hunk-count repair and the oracle arm (26 October 2026)

- `recount_hunks` changed 71 of the 85 single-shot patches that did not apply (only the line counts in hunk headers).
  Graded again on the Mac: 23 resolved, 13 applied and failed, 32 still did not apply, 3 produced no test results.
  Single-shot with the repair: 114/300 (32.7% to 43.6%). Agent only 96, single-shot only 8, p = 2.8e-20.
- Oracle arm, 118 unresolved: 14 replies with no patch, 10 patches that did not apply after the repair, 2 with no test
  results, 92 applied and failed. The 2: django-11905 (exception raised by the edited file, as in the other arms) and
  django-15202 (indentation error). scikit-learn-25500 first failed in the grader's environment on the Mac (scikit-learn
  failed to import after the rebuild under emulation); regraded on GitHub's x86 runners, 4 November 2026
  (https://github.com/wguo7/coding-agent-eval-harness/actions/runs/41900572432), it ran its tests and failed
  test_isotonic_regression_output_predict, so it stays unresolved.
- Oracle 182/300 (55.0% to 66.0%). Agent only 32, oracle only 12, p = 0.0037.
