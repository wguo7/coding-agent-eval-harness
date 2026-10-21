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
