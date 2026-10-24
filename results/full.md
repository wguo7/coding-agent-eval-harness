| Arm | Tasks | Resolved | Rate | 95% interval | Cost | Cost per task |
|---|---|---|---|---|---|---|
| agent | 300 | 202 | 67.3% | 61.8% to 72.4% | $1.45 | $0.0048 |
| single | 300 | 91 | 30.3% | 25.4% to 35.8% | $0.88 | $0.0029 |

Paired, 300 tasks: agent only 117, single-shot only 6, both 85, neither 92; exact McNemar p = 8.42e-28

BM25 prompt held every file the reference fix edits on 99 of 300 tasks; on those, agent 79, single-shot 60

Agent stops: done 299, context 1; turns median 8, max 52

Agent tokens: cache_creation_input_tokens 4,557,679, cache_read_input_tokens 25,454,829, input_tokens 6,386, output_tokens 1,255,273

| Repository | agent | single |
|---|---|---|
| astropy/astropy | 3/6 | 3/6 |
| django/django | 90/114 | 46/114 |
| matplotlib/matplotlib | 14/23 | 4/23 |
| mwaskom/seaborn | 2/4 | 1/4 |
| pallets/flask | 0/3 | 0/3 |
| psf/requests | 6/6 | 2/6 |
| pydata/xarray | 2/5 | 1/5 |
| pylint-dev/pylint | 3/6 | 2/6 |
| pytest-dev/pytest | 10/17 | 5/17 |
| scikit-learn/scikit-learn | 16/23 | 7/23 |
| sphinx-doc/sphinx | 8/16 | 5/16 |
| sympy/sympy | 48/77 | 15/77 |

Unresolved, no patch in the reply: agent 4, single 50

Unresolved, grader wrote no report (usually a patch that did not apply): single 85

Unresolved, patch applied but the tests produced no results: agent 1, single 7; single/django__django-11630, single/sympy__sympy-20212, agent/django__django-11905, single/django__django-11905, single/pytest-dev__pytest-6116, single/django__django-15320, single/django__django-14411, single/pytest-dev__pytest-11143
