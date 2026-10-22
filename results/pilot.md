| Arm | Tasks | Resolved | Rate | 95% interval | Cost | Cost per task |
|---|---|---|---|---|---|---|
| agent | 10 | 7 | 70.0% | 39.7% to 89.2% | $0.05 | $0.0054 |
| single | 10 | 2 | 20.0% | 5.7% to 51.0% | $0.03 | $0.0030 |

Paired, 10 tasks: agent only 5, single-shot only 0, both 2, neither 3; exact McNemar p = 0.0625

Agent stops: done 10; turns median 10, max 21

Agent tokens: cache_creation_input_tokens 174,272, cache_read_input_tokens 852,915, input_tokens 236, output_tokens 46,352

| Repository | agent | single |
|---|---|---|
| django/django | 0/1 | 0/1 |
| matplotlib/matplotlib | 0/1 | 0/1 |
| psf/requests | 1/1 | 1/1 |
| pytest-dev/pytest | 1/1 | 0/1 |
| scikit-learn/scikit-learn | 1/1 | 0/1 |
| sphinx-doc/sphinx | 2/2 | 0/2 |
| sympy/sympy | 2/3 | 1/3 |

Grading errors: single/sphinx-doc__sphinx-8435, single/django__django-11630, single/sympy__sympy-14308, single/pytest-dev__pytest-9359
