"""Single-shot baseline: one model call, no tools. The prompt is SWE-bench's
own BM25 retrieval prompt (princeton-nlp/SWE-bench_Lite_bm25_13K): the issue
plus about 13K tokens of files retrieved by BM25, and an instruction to answer
with a patch. The model's patch is extracted and graded as is.
"""

from __future__ import annotations

import re

from harness import pricing

_FENCES = [
    re.compile(r"<patch>\s*\n(.*?)</patch>", re.S),
    re.compile(r"```(?:diff|patch)\s*\n(.*?)```", re.S),
]


def extract_patch(text: str) -> str:
    """The first <patch> block or diff code fence; failing those, everything
    from the first 'diff --git' or '--- ' header on."""
    for rx in _FENCES:
        m = rx.search(text)
        if m:
            return _ensure_newline(m.group(1))
    m = re.search(r"^(diff --git |--- )", text, re.M)
    return _ensure_newline(text[m.start():]) if m else ""


_HUNK = re.compile(r"^@@ -(\d+)(?:,\d+)? \+(\d+)(?:,\d+)? @@(.*)$")


def recount_hunks(patch: str) -> str:
    """Rewrites each hunk header's line counts from the lines under it, the
    usual way a model-written diff fails to apply. Lines and start numbers are
    left as written; a blank line inside a hunk is read as a blank context line."""
    lines = patch.rstrip("\n").split("\n")
    out: list[str] = []
    i = 0
    while i < len(lines):
        m = _HUNK.match(lines[i])
        if not m:
            out.append(lines[i])
            i += 1
            continue
        body = []
        i += 1
        while i < len(lines) and not _HUNK.match(lines[i]) and not lines[i].startswith("diff --git ") and not (
                lines[i].startswith("--- ") and i + 1 < len(lines) and lines[i + 1].startswith("+++ ")):
            body.append(" " if lines[i] == "" else lines[i])
            i += 1
        old = sum(l[:1] in " -" for l in body)
        new = sum(l[:1] in " +" for l in body)
        out.append(f"@@ -{m.group(1)},{old} +{m.group(2)},{new} @@{m.group(3)}")
        out.extend(body)
    return "\n".join(out) + "\n" if patch else patch


def _ensure_newline(p: str) -> str:
    return p if p.endswith("\n") or not p else p + "\n"


def run_single_shot(client, model: str, prompt: str, effort: str = "medium") -> tuple[str, dict, float, str]:
    r = client.messages.create(
        model=model,
        max_tokens=16000,
        messages=[{"role": "user", "content": prompt}],
        output_config={"effort": effort},
    )
    text = "".join(b.text for b in r.content if b.type == "text")
    usage = r.usage.model_dump()
    return extract_patch(text), usage, pricing.cost(model, usage), text


def files_in_prompt(prompt: str, patch: str) -> tuple[int, int]:
    """How many of the files a reference patch edits appear in a BM25 prompt."""
    files = re.findall(r"^diff --git a/(\S+)", patch, re.M)
    return sum(f"[start of {f}]" in prompt for f in files), len(files)


def run_cli_single_shot(model: str, prompt: str, effort: str = "medium", timeout: int = 900) -> tuple[str, dict, float, str]:
    """The same one-call baseline through the `claude -p` CLI on a Claude
    subscription instead of the API: no tools, an empty system prompt, no
    settings or CLAUDE.md files, and the API arm's 16,000-token output cap.
    The CLI still adds about 600 tokens of environment notes (date, working
    directory). ANTHROPIC_API_KEY is removed so the call never bills the API."""
    import json
    import os
    import subprocess
    import tempfile

    env = {k: v for k, v in os.environ.items() if k != "ANTHROPIC_API_KEY"}
    env["CLAUDE_CODE_MAX_OUTPUT_TOKENS"] = "16000"
    cmd = ["claude", "-p", "--model", model, "--effort", effort, "--tools", "", "--system-prompt", "",
           "--setting-sources", "", "--strict-mcp-config", "--no-session-persistence", "--output-format", "json"]
    with tempfile.TemporaryDirectory() as cwd:
        r = subprocess.run(cmd, input=prompt, capture_output=True, text=True, env=env, cwd=cwd, timeout=timeout)
    out = json.loads(r.stdout)
    if out.get("is_error"):
        raise RuntimeError(f"claude -p failed: {out.get('subtype')} {out.get('api_error_status')}")
    text = out.get("result") or ""
    usage = {k: v for k, v in out["usage"].items() if isinstance(v, (int, dict)) and k != "iterations"}
    return extract_patch(text), usage, pricing.cost(model, usage), text
