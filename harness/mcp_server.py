"""MCP server that gives a coding agent search, read, edit, patch and test
tools over one repository inside a sandbox container.

Run as a stdio MCP server; the container name comes from the command line:

    python -m harness.mcp_server CONTAINER_NAME
    HARNESS_LOCAL_ROOT=/path/to/checkout python -m harness.mcp_server -   # no sandbox

Any MCP client can drive it (the agent loop in harness/agent.py, or Claude
Code with `claude mcp add`). Outputs are truncated so one tool call cannot
flood the model's context.
"""

from __future__ import annotations

import json
import os
import shlex
import sys

from mcp.server.mcpserver import MCPServer

from harness.sandbox import ExecResult, LocalSandbox, Sandbox

MAX_OUTPUT = 12_000  # characters returned per call
TEST_TIMEOUT = 600


def truncate(text: str, limit: int = MAX_OUTPUT) -> str:
    if len(text) <= limit:
        return text
    head = limit * 2 // 3
    tail = limit - head
    return f"{text[:head]}\n... [{len(text) - limit} characters cut] ...\n{text[-tail:]}"


def fmt(r: ExecResult) -> str:
    status = "timed out" if r.timed_out else f"exit code {r.code}"
    return truncate(f"[{status}]\n{r.output}")


def build_server(box: Sandbox) -> MCPServer:
    server = MCPServer(
        name="repo-tools",
        instructions="Tools over a Python repository checked out at /testbed inside a sandbox with no network.",
    )

    @server.tool()
    def search(pattern: str, path: str = ".", glob: str = "*.py") -> str:
        """Search file contents with an extended regular expression (grep -E).
        Returns matching lines as path:line:text, at most 200 lines."""
        cmd = (f"grep -rnE --include={shlex.quote(glob)} -e {shlex.quote(pattern)} -- {shlex.quote(path)} "
               f"| head -200")
        return fmt(box.exec(cmd, timeout=60))

    @server.tool()
    def find_files(name_pattern: str, path: str = ".") -> str:
        """List files whose name matches a shell glob, for example 'test_*.py'. At most 200 paths."""
        cmd = f"find {shlex.quote(path)} -name {shlex.quote(name_pattern)} -not -path '*/.git/*' | head -200"
        return fmt(box.exec(cmd, timeout=60))

    @server.tool()
    def read_file(path: str, start_line: int = 1, end_line: int = 200) -> str:
        """Read lines start_line..end_line (1-based, inclusive) of a file, with line numbers."""
        start_line = max(1, start_line)
        end_line = max(start_line, min(end_line, start_line + 499))
        cmd = f"awk 'NR>={start_line} && NR<={end_line} {{printf \"%6d  %s\\n\", NR, $0}}' {shlex.quote(path)}"
        return fmt(box.exec(cmd, timeout=30))

    @server.tool()
    def edit_file(path: str, old_text: str, new_text: str) -> str:
        """Replace one exact occurrence of old_text with new_text in a file.
        Fails, changing nothing, if old_text occurs zero times or more than once.
        To create a new file, pass an empty old_text and a path that does not exist."""
        script = (
            "import sys, json, os\n"
            "a = json.load(sys.stdin)\n"
            "p, old, new = a['path'], a['old'], a['new']\n"
            "if old == '':\n"
            "    if os.path.exists(p): sys.exit('file exists; pass old_text to edit it')\n"
            "    os.makedirs(os.path.dirname(p) or '.', exist_ok=True)\n"
            "    open(p, 'w').write(new); print('created', p); sys.exit(0)\n"
            "s = open(p).read()\n"
            "n = s.count(old)\n"
            "if n != 1: sys.exit(f'old_text found {n} times; it must occur exactly once')\n"
            "open(p, 'w').write(s.replace(old, new, 1)); print('edited', p)\n"
        )
        payload = json.dumps({"path": path, "old": old_text, "new": new_text})
        return fmt(box.exec(f"python3 -c {shlex.quote(script)}", timeout=30, stdin=payload))

    @server.tool()
    def apply_patch(diff: str) -> str:
        """Apply a unified diff (as produced by git diff) to the repository with git apply."""
        return fmt(box.exec("git apply --recount -v -", timeout=30, stdin=diff))

    @server.tool()
    def run_python(code: str) -> str:
        """Run a Python snippet in the repository's environment (for example, to reproduce a bug). 120 s limit."""
        return fmt(box.exec("python -", timeout=120, stdin=code))

    @server.tool()
    def run_tests(target: str) -> str:
        """Run tests. target is a pytest node or path such as 'tests/test_x.py::test_y',
        or, for Django, a test label such as 'admin_views.tests.AdminViewBasicTest'
        (run with tests/runtests.py). 600 s limit."""
        if box.exec("test -f tests/runtests.py", timeout=10).code == 0:
            cmd = f"./tests/runtests.py --verbosity 2 --settings=test_sqlite --parallel 1 {shlex.quote(target)}"
        elif box.exec("test -f bin/test && grep -q sympy setup.py", timeout=10).code == 0:
            cmd = f"python bin/test -C {shlex.quote(target)}"
        else:
            cmd = f"python -m pytest -q -p no:cacheprovider {shlex.quote(target)}"
        return fmt(box.exec(cmd, timeout=TEST_TIMEOUT))

    @server.tool()
    def show_diff() -> str:
        """Show the current changes to tracked files (git diff). This diff is what gets submitted."""
        return truncate(box.diff() or "(no changes)")

    return server


def main() -> None:
    if os.environ.get("HARNESS_LOCAL_ROOT"):
        box: Sandbox = LocalSandbox(os.environ["HARNESS_LOCAL_ROOT"])
    else:
        box = Sandbox(image="")
        box.name = sys.argv[1]  # attach to an already running container
    build_server(box).run("stdio")


if __name__ == "__main__":
    main()
