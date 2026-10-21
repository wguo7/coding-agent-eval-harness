"""Published per-token prices, USD per million tokens, and the cost of one
response computed from the token counts the API returns."""

from __future__ import annotations

# input, output; cache reads bill at 0.1x input and 5-minute cache writes at
# 1.25x input. Claude Haiku 5.5 has a second rate card for prompts over 100K tokens.
PRICES = {
    "claude-haiku-5-5": {"input": 0.10, "output": 0.50, "long_input": 0.50, "long_output": 2.50},
    "claude-sonnet-5-5": {"input": 2.00, "output": 10.00},
    "claude-opus-5-5": {"input": 4.00, "output": 20.00, "cache_read_ratio": 0.05},
}
LONG_PROMPT = 100_000


def cost(model: str, usage: dict) -> float:
    """usage holds input_tokens, output_tokens, cache_creation_input_tokens and
    cache_read_input_tokens, as returned on each response."""
    p = PRICES[model]
    fresh = usage.get("input_tokens", 0)
    write = usage.get("cache_creation_input_tokens", 0) or 0
    read = usage.get("cache_read_input_tokens", 0) or 0
    out = usage.get("output_tokens", 0)
    prompt = fresh + write + read
    inp, outp = p["input"], p["output"]
    if prompt > LONG_PROMPT and "long_input" in p:
        inp, outp = p["long_input"], p["long_output"]
    read_ratio = p.get("cache_read_ratio", 0.1)
    return (fresh * inp + write * inp * 1.25 + read * inp * read_ratio + out * outp) / 1e6
