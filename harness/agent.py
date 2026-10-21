"""The agent loop: a model calls the MCP server's tools until it stops, runs
out of turns, or reaches its cost budget. The submitted patch is whatever
`git diff` shows in the sandbox at the end.

The loop is written out by hand rather than using an SDK tool runner so that
it can stop on a cost budget and log every turn's token counts.
"""

from __future__ import annotations

import json
import os
import sys
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Protocol

from mcp import ClientSession
from mcp.client.stdio import StdioServerParameters, stdio_client

from harness import pricing

SYSTEM = """You are fixing a bug in a Python repository, checked out at /testbed inside a sandbox with no network access.
Use the tools to find the relevant code, reproduce the problem, change the source, and check the fix by running the relevant tests.
Edit only source files needed for the fix; do not edit existing tests. Your submission is the git diff of tracked files when you stop.
When the fix is done, reply with a one-paragraph summary and no tool calls."""


@dataclass
class Turn:
    usage: dict
    cost: float
    tool_calls: list
    stop_reason: str
    seconds: float


@dataclass
class AgentResult:
    instance_id: str
    patch: str
    stop: str  # "done", "turns", "budget", "context", "refusal", "error"
    turns: list = field(default_factory=list)

    @property
    def cost(self) -> float:
        return sum(t.cost for t in self.turns)

    def totals(self) -> dict:
        keys = ["input_tokens", "output_tokens", "cache_creation_input_tokens", "cache_read_input_tokens"]
        return {k: sum((t.usage.get(k) or 0) for t in self.turns) for k in keys}


class Policy(Protocol):
    model: str

    def respond(self, system: str, tools: list, messages: list) -> tuple[list, str, dict]:
        """Returns (content blocks as dicts, stop_reason, usage dict)."""


class AnthropicPolicy:
    def __init__(self, model: str = "claude-haiku-5-5", effort: str = "medium", max_tokens: int = 16000):
        import anthropic

        self.client = anthropic.Anthropic()
        self.model, self.effort, self.max_tokens = model, effort, max_tokens

    def respond(self, system, tools, messages):
        r = self.client.messages.create(
            model=self.model,
            max_tokens=self.max_tokens,
            system=system,
            tools=tools,
            messages=messages,
            output_config={"effort": self.effort},
            cache_control={"type": "ephemeral"},
        )
        blocks = [b.model_dump(exclude_none=True) for b in r.content]
        return blocks, r.stop_reason, r.usage.model_dump()


class ScriptedPolicy:
    """Plays back a fixed list of tool calls with no model, for dry runs that
    exercise the sandbox, the MCP server and the grader at no cost."""

    model = "scripted"

    def __init__(self, calls: list[tuple[str, dict]]):
        self.calls = list(calls)

    def respond(self, system, tools, messages):
        names = {t["name"] for t in tools}
        if not self.calls:
            return [{"type": "text", "text": "done"}], "end_turn", {}
        name, args = self.calls.pop(0)
        assert name in names, f"tool {name} not offered by the server"
        block = {"type": "tool_use", "id": f"call_{len(self.calls)}", "name": name, "input": args}
        return [block], "tool_use", {}


async def run_agent(instance: dict, container: str, policy: Policy, log_path: Path,
                    max_turns: int = 60, budget_usd: float = 0.50, max_prompt_tokens: int = 95_000) -> AgentResult:
    """max_prompt_tokens stays under 100K so Claude Haiku 5.5 bills at its lower rate card."""
    local = {k: os.environ[k] for k in ("HARNESS_LOCAL_ROOT",) if k in os.environ}
    params = StdioServerParameters(command=sys.executable, args=["-m", "harness.mcp_server", container],
                                   cwd=str(Path(__file__).resolve().parent.parent), env=local or None)
    result = AgentResult(instance["instance_id"], "", "turns")
    log = log_path.open("w")
    async with stdio_client(params) as (read, write):
        async with ClientSession(read, write) as session:
            await session.initialize()
            listed = await session.list_tools()
            tools = [{"name": t.name, "description": t.description or "", "input_schema": t.input_schema}
                     for t in listed.tools]
            messages = [{"role": "user", "content": f"<issue>\n{instance['problem_statement']}\n</issue>"}]
            for _ in range(max_turns):
                t0 = time.time()
                try:
                    blocks, stop_reason, usage = policy.respond(SYSTEM, tools, messages)
                except Exception as e:  # API errors end the task; the patch so far is still graded
                    result.stop = "error"
                    log.write(json.dumps({"error": repr(e)}) + "\n")
                    break
                spent = pricing.cost(policy.model, usage) if policy.model in pricing.PRICES else 0.0
                calls = [b for b in blocks if b.get("type") == "tool_use"]
                messages.append({"role": "assistant", "content": blocks})
                outputs = []
                for c in calls:
                    r = await session.call_tool(c["name"], c["input"])
                    text = "\n".join(getattr(x, "text", "") for x in r.content)
                    outputs.append({"type": "tool_result", "tool_use_id": c["id"], "content": text,
                                    "is_error": bool(r.is_error)})
                turn = Turn(usage, spent, [{"name": c["name"], "input": c["input"]} for c in calls], stop_reason,
                            round(time.time() - t0, 2))
                result.turns.append(turn)
                log.write(json.dumps({**turn.__dict__,
                                      "outputs": [o["content"][:2000] for o in outputs]}) + "\n")
                log.flush()
                if stop_reason == "refusal":
                    result.stop = "refusal"
                    break
                if not calls:
                    result.stop = "done"
                    break
                messages.append({"role": "user", "content": outputs})
                prompt = sum((usage.get(k) or 0) for k in
                             ("input_tokens", "cache_creation_input_tokens", "cache_read_input_tokens"))
                if result.cost >= budget_usd:
                    result.stop = "budget"
                    break
                if prompt >= max_prompt_tokens:
                    result.stop = "context"
                    break
    log.close()
    return result
