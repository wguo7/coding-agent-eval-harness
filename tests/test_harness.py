import asyncio
import os
import sys
from pathlib import Path
import subprocess
import textwrap

import pytest

from harness import pricing
from harness.agent import ScriptedPolicy, run_agent
from harness.mcp_server import build_server, truncate
from harness.sandbox import LocalSandbox
from harness.single_shot import extract_patch


@pytest.fixture
def repo(tmp_path):
    (tmp_path / "pkg").mkdir()
    (tmp_path / "pkg" / "mod.py").write_text("def add(a, b):\n    return a - b\n")
    (tmp_path / "test_mod.py").write_text("from pkg.mod import add\n\ndef test_add():\n    assert add(2, 3) == 5\n")
    for cmd in (["git", "init", "-q"], ["git", "add", "."],
                ["git", "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-qm", "init"]):
        subprocess.run(cmd, cwd=tmp_path, check=True)
    return tmp_path


def call(server, name, **args):
    out = asyncio.run(server.call_tool(name, args))
    return "\n".join(getattr(b, "text", "") for b in out.content)


def test_extract_patch_from_tags_fence_and_bare():
    diff = "--- a/x.py\n+++ b/x.py\n@@ -1 +1 @@\n-a\n+b\n"
    assert extract_patch(f"Here:\n<patch>\n{diff}</patch>") == diff
    assert extract_patch(f"```diff\n{diff}```") == diff
    assert extract_patch(f"Explanation first.\n{diff}") == diff
    assert extract_patch("no patch here") == ""


def test_cost_uses_cache_rates_and_long_prompt_card():
    u = {"input_tokens": 50_000, "output_tokens": 0}
    assert pricing.cost("claude-haiku-5-5", u) == pytest.approx(50_000 * 0.10 / 1e6)
    u = {"input_tokens": 0, "cache_read_input_tokens": 50_000, "cache_creation_input_tokens": 10_000,
         "output_tokens": 1_000}
    assert pricing.cost("claude-haiku-5-5", u) == pytest.approx((5_000 * 0.10 + 12_500 * 0.10 + 1_000 * 0.5) / 1e6)
    u = {"input_tokens": 200_000, "output_tokens": 1_000}
    assert pricing.cost("claude-haiku-5-5", u) == pytest.approx((200_000 * 0.5 + 1_000 * 2.5) / 1e6)


def test_truncate_keeps_head_and_tail():
    t = truncate("a" * 100 + "b" * 100, limit=60)
    assert t.startswith("a" * 40) and t.endswith("b" * 20) and "140 characters cut" in t


def test_edit_requires_exactly_one_match(repo):
    s = build_server(LocalSandbox(repo))
    assert "edited" in call(s, "edit_file", path="pkg/mod.py", old_text="a - b", new_text="a + b")
    assert "found 0 times" in call(s, "edit_file", path="pkg/mod.py", old_text="a - b", new_text="x")
    (repo / "pkg" / "two.py").write_text("x = 1\nx = 1\n")
    assert "found 2 times" in call(s, "edit_file", path="pkg/two.py", old_text="x = 1", new_text="y")
    assert "created" in call(s, "edit_file", path="pkg/new.py", old_text="", new_text="z = 0\n")


def test_search_read_patch_and_diff(repo, monkeypatch):
    # run_tests calls `python -m pytest`; point `python` at this interpreter.
    monkeypatch.setenv("PATH", f"{Path(sys.executable).parent}:{os.environ['PATH']}")
    s = build_server(LocalSandbox(repo))
    assert "pkg/mod.py:2:" in call(s, "search", pattern="return a")
    assert "     1  def add" in call(s, "read_file", path="pkg/mod.py")
    diff = textwrap.dedent("""\
        --- a/pkg/mod.py
        +++ b/pkg/mod.py
        @@ -1,2 +1,2 @@
         def add(a, b):
        -    return a - b
        +    return a + b
        """)
    assert "exit code 0" in call(s, "apply_patch", diff=diff)
    assert "+    return a + b" in call(s, "show_diff")
    assert "exit code 0" in call(s, "run_tests", target="test_mod.py")


def test_untracked_scratch_files_stay_out_of_the_patch(repo):
    box = LocalSandbox(repo)
    (repo / "repro.py").write_text("print(1)\n")
    assert box.diff() == ""


def test_scripted_agent_loop_over_stdio(repo, tmp_path_factory, monkeypatch):
    """The real loop, talking to the real MCP server process over stdio,
    with the server pointed at the local repository."""
    monkeypatch.setenv("HARNESS_LOCAL_ROOT", str(repo))
    policy = ScriptedPolicy([("edit_file", {"path": "pkg/mod.py", "old_text": "a - b", "new_text": "a + b"}),
                             ("run_tests", {"target": "test_mod.py"})])
    log = tmp_path_factory.mktemp("logs") / "t.jsonl"
    res = asyncio.run(run_agent({"instance_id": "t", "problem_statement": "add subtracts"}, "unused", policy, log))
    assert res.stop == "done" and len(res.turns) == 3
    assert "+    return a + b" in LocalSandbox(repo).diff()


def test_wilson_and_mcnemar():
    from harness.report import mcnemar_exact, wilson

    lo, hi = wilson(43, 100)
    assert 0.335 < lo < 0.34 and 0.525 < hi < 0.53
    assert mcnemar_exact(0, 0) == 1.0
    assert mcnemar_exact(10, 0) == pytest.approx(2 / 1024)
    assert mcnemar_exact(5, 5) == 1.0


def test_report_pairs_arms():
    from harness.report import summarize

    rows = [{"arm": arm, "instance_id": f"t{i}", "repo": "r", "resolved": ok, "cost_usd": 0.01, "stop": "done",
             "turns": 3, "usage": {"output_tokens": 10}}
            for i, (a_ok, s_ok) in enumerate([(1, 0), (1, 1), (0, 0), (1, 0)])
            for arm, ok in (("agent", bool(a_ok)), ("single", bool(s_ok)))]
    text = summarize(rows)
    assert "agent only 2, single-shot only 0, both 1, neither 1" in text
    assert "| agent | 4 | 3 | 75.0% |" in text


def test_grade_never_reads_a_stale_report(tmp_path, monkeypatch):
    """A second grading of the same task must not pick up the first one's
    report when the second produces none (swebench skips instances that
    already have a report)."""
    import json as _json

    from harness import run

    calls = []

    def fake_run(cmd, cwd, **kw):
        calls.append(cmd)
        if len(calls) == 1:  # only the first grading writes a report
            gid = cmd[cmd.index("-id") + 1]
            d = Path(cwd) / "logs" / "run_evaluation" / gid / "m" / "t"
            d.mkdir(parents=True)
            (d / "report.json").write_text(_json.dumps({"t": {"resolved": True, "tests_status": {}}}))

    monkeypatch.setattr(run.subprocess, "run", fake_run)
    assert run.grade(tmp_path, "r", "a", "t", "diff\n", "m", attempts=1)["resolved"] is True
    second = run.grade(tmp_path, "r", "a", "t", "other diff\n", "m", attempts=1)
    assert second["resolved"] is False and "no report" in second["error"]


def test_gate_fails_on_an_incomplete_report():
    """A report that leaves out a test category, or a listed test, is not a pass."""
    from harness.gate import exit_code, judge
    task = {"PASS_TO_PASS": '["a", "b"]', "FAIL_TO_PASS": '["c"]'}  # the dataset stores JSON strings

    def report(p2p, f2p):
        return {"resolved": True, "tests_status": {"PASS_TO_PASS": p2p, "FAIL_TO_PASS": f2p}}

    good_p2p, good_f2p = {"success": ["a", "b"], "failure": []}, {"success": ["c"], "failure": []}
    assert judge(task, report(good_p2p, good_f2p), True)["verdict"] == "PASS"
    incomplete = [
        {"resolved": True},
        {"resolved": True, "tests_status": {}},
        {"resolved": True, "tests_status": {"FAIL_TO_PASS": good_f2p}},
        {"resolved": True, "tests_status": {"PASS_TO_PASS": good_p2p}},
        report({}, good_f2p),
        report({"success": ["a"], "failure": []}, good_f2p),
    ]
    for graded in incomplete:
        r = judge(task, graded, False)
        assert r["verdict"] == "FAIL" and "no result for" in r["infra_error"]
        assert exit_code([r], record_only=False) == 1 and exit_code([r], record_only=True) == 2
    broken = judge(task, report({"success": ["a"], "failure": ["b"]}, good_f2p), False)
    assert broken["verdict"] == "FAIL" and broken["p2p_broken"] == ["b"] and broken["infra_error"] is None
    unfixed = report(good_p2p, {"success": [], "failure": ["c"]})
    assert judge(task, unfixed, True)["verdict"] == "FAIL"
    assert judge(task, unfixed, False)["verdict"] == "PASS"


def test_gate_main_fails_when_the_grader_returns_no_categories(tmp_path, monkeypatch):
    from harness import gate
    diff = tmp_path / "t.diff"
    diff.write_text("diff\n")
    monkeypatch.setattr(gate, "ROOT", tmp_path)
    monkeypatch.setattr(gate, "load_tasks", lambda with_prompts: ({"t": {"PASS_TO_PASS": ["a"], "FAIL_TO_PASS": ["c"]}}, {}))
    monkeypatch.setattr(gate, "image_for", lambda task: "image")
    monkeypatch.setattr(gate.subprocess, "run", lambda *a, **kw: None)
    monkeypatch.setattr(gate, "grade", lambda *a, **kw: {"resolved": True, "tests_status": {}})
    monkeypatch.setattr("sys.argv", ["gate", str(diff), "--require-fix"])
    assert gate.main() == 1


def test_gate_exit_code_rule():
    from harness.gate import exit_code
    graded_fail = [{"verdict": "PASS", "infra_error": None}, {"verdict": "FAIL", "infra_error": None}]
    assert exit_code(graded_fail, record_only=False) == 1
    assert exit_code(graded_fail, record_only=True) == 0
    ungraded = graded_fail + [{"verdict": "FAIL", "infra_error": "no report"}]
    assert exit_code(ungraded, record_only=True) == 2
    assert exit_code([{"verdict": "PASS", "infra_error": None}], record_only=False) == 0


def test_recount_hunks_fixes_counts_only():
    from harness.single_shot import recount_hunks
    bad = ("--- a/f.py\n+++ b/f.py\n@@ -10,2 +10,2 @@ def f():\n a\n-b\n+c\n\n d\n"
           "--- a/g.py\n+++ b/g.py\n@@ -1 +1,9 @@\n-x\n+y\n")
    assert recount_hunks(bad) == ("--- a/f.py\n+++ b/f.py\n@@ -10,4 +10,4 @@ def f():\n a\n-b\n+c\n \n d\n"
                                  "--- a/g.py\n+++ b/g.py\n@@ -1,1 +1,1 @@\n-x\n+y\n")
    good = "--- a/f.py\n+++ b/f.py\n@@ -1,2 +1,2 @@\n a\n-b\n+c\n"
    assert recount_hunks(good) == good
    assert recount_hunks("") == ""


def test_reclaim_disk_without_colima_and_prunes_only_on_request(monkeypatch):
    from harness import run
    calls = []

    def fake(cmd, **kw):
        calls.append(cmd)
        return subprocess.CompletedProcess(cmd, 0, stdout="Build Cache 9.5GB\n", stderr="")
    monkeypatch.setattr(run.subprocess, "run", fake)
    monkeypatch.setattr(run.shutil, "which", lambda name: None)
    run.reclaim_disk()
    assert [c[:3] for c in calls] == [["docker", "system", "df"]]
    run.reclaim_disk(prune_build_cache=True)
    assert calls[-1] == ["docker", "buildx", "prune", "-af"]
