"""The ticket agent: read an issue, change a temporary copy of the repo, prove it with tests.

The model never touches the real repository. It gets four tools that work on a
throwaway copy. When the loop ends, this file (not the model) runs the tests
once more, writes a patch and a summary, and only a person's yes copies the
change back.
"""
from __future__ import annotations

import difflib
import os
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Callable

from core.loop import Limits, Result, Tool, run_loop

HERE = Path(__file__).parent
SAMPLE_REPO = HERE / "sample_repo"
ALL_TOOLS = ["list_files", "read_file", "write_file", "run_tests"]
_SKIP = shutil.ignore_patterns("__pycache__", "*.pyc", ".git")

SYSTEM = (
    "You fix one issue in a small Python repository. You work in a private copy: read the "
    "code, add a test that shows the bug, make the smallest change that fixes it, and run the "
    "tests until they pass. Use only the tools you are given. Finish with a short summary of "
    "the cause and the fix for the reviewer."
)


def snapshot(root: Path) -> dict[str, str]:
    """Every source file under root as {relative path: text}, in the same order on every OS."""
    files = {}
    # Path ordering is case-insensitive on Windows and case-sensitive elsewhere, so sort on an
    # explicit key: otherwise list_files (and the recorded samples) differ between machines.
    for path in sorted(root.rglob("*"), key=lambda p: p.relative_to(root).as_posix().lower()):
        if path.is_file() and path.suffix != ".pyc" and not {"__pycache__", ".git"} & set(path.parts):
            files[path.relative_to(root).as_posix()] = path.read_text(encoding="utf-8")
    return files


def summarise_tests(output: str, passed: bool) -> str:
    """Boil unittest output down to the lines that matter: counts, failing tests, reasons."""
    ran = re.search(r"Ran (\d+) tests?", output)
    lines = [f"{'PASS' if passed else 'FAIL'}: ran {ran.group(1) if ran else 0} tests"]
    for line in output.splitlines():
        failing = re.match(r"(FAIL|ERROR): (\w+)", line)
        if failing:
            lines.append(f"{failing.group(1)}: {failing.group(2)}")
        elif re.match(r"\w+(Error|Exception)\b", line):
            lines.append("  " + line.strip())
    return "\n".join(lines)


class Workspace:
    """A temporary copy of the repo. All of the agent's reading and writing happens here."""

    def __init__(self, repo: Path = SAMPLE_REPO):
        self.repo = Path(repo).resolve()
        self._tmp = tempfile.mkdtemp(prefix="ticket-agent-")
        self.dir = Path(self._tmp).resolve() / "repo"
        shutil.copytree(self.repo, self.dir, ignore=_SKIP)
        self.baseline = snapshot(self.dir)  # what the repo looked like when copied

    def _path(self, relative: str) -> Path:
        path = (self.dir / relative).resolve()
        if self.dir not in path.parents:
            raise ValueError("that path is outside the working copy")
        return path

    def list_files(self) -> str:
        return "\n".join(snapshot(self.dir))

    def read_file(self, path: str) -> str:
        return self._path(path).read_text(encoding="utf-8")

    def write_file(self, path: str, content: str) -> str:
        target = self._path(path)
        target.parent.mkdir(parents=True, exist_ok=True)
        if not content.endswith("\n"):
            content += "\n"
        target.write_text(content, encoding="utf-8", newline="\n")
        return f"Wrote {path} ({len(content.splitlines())} lines) in the working copy."

    def run_tests(self) -> tuple[bool, str]:
        """The one command the agent may run. It cannot pass its own command line."""
        done = subprocess.run(
            [sys.executable, "-m", "unittest", "discover", "-s", "tests"],
            cwd=self.dir, capture_output=True, text=True, timeout=120,
            env={**os.environ, "PYTHONDONTWRITEBYTECODE": "1"},
        )
        passed = done.returncode == 0
        return passed, summarise_tests(done.stdout + done.stderr, passed)

    def changes(self) -> dict[str, tuple[str | None, str]]:
        """{path: (text before or None for a new file, text now)} for files that differ."""
        now = snapshot(self.dir)
        return {path: (self.baseline.get(path), text)
                for path, text in now.items() if self.baseline.get(path) != text}

    def patch(self) -> str:
        parts: list[str] = []
        for path, (before, after) in self.changes().items():
            parts += difflib.unified_diff(
                (before or "").splitlines(keepends=True), after.splitlines(keepends=True),
                fromfile=f"a/{path}" if before is not None else "/dev/null", tofile=f"b/{path}")
        return "".join(parts)

    def apply_to(self, repo: Path | None = None) -> list[str]:
        """Copy the changed files back. Refuses if the repo moved on since the copy was taken."""
        repo = Path(repo or self.repo)
        current, changes = snapshot(repo), self.changes()
        for path, (before, _) in changes.items():
            if current.get(path) != before:
                raise RuntimeError(f"{path} changed in the repo after the agent copied it; nothing applied")
        for path, (_, after) in changes.items():
            target = repo / path
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(after, encoding="utf-8", newline="\n")
        return list(changes)

    def close(self) -> None:
        shutil.rmtree(self._tmp, ignore_errors=True)


def build_tools(workspace: Workspace, allowed: list[str]) -> list[Tool]:
    text = {"type": "string"}
    every = [
        Tool("list_files", "List the files in the repository.", {}, workspace.list_files),
        Tool("read_file", "Read one file.", {"path": text}, workspace.read_file),
        Tool("write_file", "Create or replace one file with the full new content.",
             {"path": text, "content": text}, workspace.write_file),
        Tool("run_tests", "Run the repository's test suite.", {}, lambda: workspace.run_tests()[1]),
    ]
    return [tool for tool in every if tool.name in allowed]


def solve(model, issue_text: str, workspace: Workspace, limits: Limits,
          allowed: list[str] | None = None, say: Callable[[str], None] = print) -> Result:
    tools = build_tools(workspace, allowed or ALL_TOOLS)
    return run_loop(model, SYSTEM, f"Please fix this issue.\n\n{issue_text}", tools, limits, say)


def write_summary(issue_id: str, title: str, workspace: Workspace, result: Result, limits: Limits,
                  allowed: list[str], model_label: str, tests_passed: bool, tests_report: str) -> str:
    rows = []
    for path, (before, after) in workspace.changes().items():
        diff = list(difflib.ndiff((before or "").splitlines(), after.splitlines()))
        added = sum(line.startswith("+ ") for line in diff)
        removed = sum(line.startswith("- ") for line in diff)
        rows.append(f"- `{path}` (+{added} / -{removed}){' new file' if before is None else ''}")
    return "\n".join([
        f"# {issue_id}: proposed change",
        "",
        f"**Issue:** {title}",
        f"**Tests after the change:** {tests_report.splitlines()[0]} (run by the harness, not reported by the model)",
        f"**Status:** {'ready for review' if tests_passed else 'NOT ready: tests fail'}",
        "",
        "## Files changed",
        *(rows or ["- none"]),
        "",
        "## What the agent says it did",
        result.text or "(no summary)",
        "",
        "## How the run was bounded",
        f"- Model: {model_label}",
        f"- Turns: {result.turns} of {limits.max_turns}",
        f"- Spend: ${result.cost_usd:.4f} of ${limits.budget_usd:.2f}",
        f"- Allowed tools: {', '.join(allowed)}",
        f"- Calls to tools outside that list, refused: {result.refused_calls}",
        f"- Loop ended because: {result.stop}",
        "",
    ])
