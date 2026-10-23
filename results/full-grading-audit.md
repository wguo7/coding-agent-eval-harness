# Grading audit, full run (23 October 2026)

Every grade below counts as unresolved in `full.md`. Logs were read in `runs/full/logs` (not committed).

- Single-shot, grader wrote no report: 85. All 85 grader logs report that the patch failed to apply.
  68 of the 85 edit a file the BM25 prompt never showed; 17 edit only files it showed.
- Single-shot, no patch in the reply: 50, all on tasks whose BM25 prompt lacked a file the reference fix edits. Agent: 4.
- Patch applied, tests produced no results: 12 (10 single-shot, 2 agent).
  - Patch broke the test run (syntax or indentation error, or an exception in the edited file): 8. They are single
    django-11630, sympy-20212, django-11905, pytest-6116, django-15320, django-14411, pytest-11143, and agent django-11905.
  - Grader environment: 3 single-shot. The compiler crashed while rebuilding the package under x86 emulation, and
    the package then failed to import. They are astropy-6938 (it failed the same way on two regrades), scikit-learn-25747
    and scikit-learn-25500.
  - Unknown: agent sympy-11870. Its tests passed the 30-minute limit in three of four attempts
    (two in the run, two in a regrade); in the other, the test process exited with no output.

Counting the 4 environment and unknown grades as resolved: agent 203/300 (62.2% to 72.7%), single-shot 93/300
(26.0% to 36.4%), paired 118 vs 8, exact McNemar p = 3.2e-26.
On the 165 tasks where the single-shot patch applied: agent 115, single-shot 90, paired 31 vs 6, p = 4.1e-5.
