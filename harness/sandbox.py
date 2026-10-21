"""A task's sandbox: one Docker container from the task's SWE-bench image,
with no network, capped memory and CPU, and the repository at /testbed.

Every tool the agent has runs through Sandbox.exec, so nothing the agent does
touches the host.
"""

from __future__ import annotations

import subprocess
import uuid
from dataclasses import dataclass

WORKDIR = "/testbed"
# Commands run in the task's conda env, the same one the grader uses.
ENV_PREFIX = "source /opt/miniconda3/bin/activate testbed 2>/dev/null; cd /testbed; "


@dataclass
class ExecResult:
    code: int
    output: str
    timed_out: bool = False


class Sandbox:
    def __init__(self, image: str, memory: str = "4g", cpus: str = "2", platform: str = "linux/amd64"):
        self.image = image
        self.name = f"harness-{uuid.uuid4().hex[:10]}"
        self.memory = memory
        self.cpus = cpus
        self.platform = platform

    def start(self) -> "Sandbox":
        subprocess.run(
            ["docker", "run", "-d", "--name", self.name, "--network", "none", "--memory", self.memory,
             "--cpus", self.cpus, "--pids-limit", "512", "--platform", self.platform,
             self.image, "sleep", "infinity"],
            check=True, capture_output=True, text=True,
        )
        return self

    def exec(self, cmd: str, timeout: int = 120, stdin: str | None = None) -> ExecResult:
        # `timeout` inside the container kills the command itself; the outer
        # timeout catches a hung docker exec.
        full = ["docker", "exec", "-i", self.name, "bash", "-lc",
                f"{ENV_PREFIX} timeout -k 5 {timeout} bash -c {_quote(cmd)}"]
        try:
            p = subprocess.run(full, input=stdin, capture_output=True, text=True, timeout=timeout + 30,
                               errors="replace")
        except subprocess.TimeoutExpired:
            return ExecResult(124, f"command timed out after {timeout} s", True)
        out = p.stdout + (p.stderr if p.stderr else "")
        return ExecResult(p.returncode, out, p.returncode == 124)

    def diff(self) -> str:
        """The patch the agent produced: changes to tracked files only, so
        scratch scripts the agent wrote to reproduce a bug are left out."""
        r = self.exec("git -c core.fileMode=false diff --no-color HEAD", timeout=60)
        return r.output if r.code == 0 else ""

    def stop(self) -> None:
        subprocess.run(["docker", "rm", "-f", self.name], capture_output=True)

    def __enter__(self) -> "Sandbox":
        return self.start()

    def __exit__(self, *exc) -> None:
        self.stop()


def _quote(s: str) -> str:
    return "'" + s.replace("'", "'\"'\"'") + "'"


class LocalSandbox(Sandbox):
    """Runs commands in a local directory, with no isolation. For tests, and
    for pointing the MCP server at a checkout on the host."""

    def __init__(self, root):
        super().__init__(image="")
        self.root = str(root)

    def start(self) -> "LocalSandbox":
        return self

    def exec(self, cmd: str, timeout: int = 120, stdin: str | None = None) -> ExecResult:
        try:
            p = subprocess.run(["bash", "-c", cmd], cwd=self.root, input=stdin, capture_output=True, text=True,
                               timeout=timeout, errors="replace")
        except subprocess.TimeoutExpired:
            return ExecResult(124, f"command timed out after {timeout} s", True)
        return ExecResult(p.returncode, p.stdout + p.stderr)

    def stop(self) -> None:
        pass
