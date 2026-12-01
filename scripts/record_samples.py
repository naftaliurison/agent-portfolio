"""Re-record the sample runs in samples/ from the fake model.

    python scripts/record_samples.py

A test compares these files with a fresh run, so they cannot drift from the code.
The knowledge agent's sample needs LangGraph (pip install -r knowledge_agent/requirements.txt);
without it, that one sample is skipped.
"""
from __future__ import annotations

import contextlib
import importlib
import io
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from inbox_agent.__main__ import main as inbox_main  # noqa: E402
from thread_agent.__main__ import main as thread_main  # noqa: E402
from ticket_agent.__main__ import main as ticket_main  # noqa: E402


def capture(command: str, main, argv: list[str]) -> str:
    buffer = io.StringIO()
    with contextlib.redirect_stdout(buffer):
        main(argv)
    return f"$ {command}\n\n{buffer.getvalue()}"


def record() -> dict[str, str]:
    """Run each agent with the fake model and return {sample file name: text}."""
    with tempfile.TemporaryDirectory() as tmp:
        files = {
            "inbox_run.txt": capture(
                "python -m inbox_agent --fake --fresh",
                inbox_main, ["--fake", "--fresh", "--state-dir", f"{tmp}/state"]),
            "ticket_run.txt": capture(
                "python -m ticket_agent --fake --approve no",
                ticket_main, ["--fake", "--approve", "no", "--out", f"{tmp}/out"]),
            "thread_run.txt": capture(
                "python -m thread_agent --fake --scenario all",
                thread_main, ["--fake", "--scenario", "all"]),
        }
        for name in ("ISSUE-142.patch", "ISSUE-142.summary.md"):
            files[f"ticket_{name}"] = (Path(tmp) / "out" / name).read_text(encoding="utf-8")
    return files


def record_knowledge() -> dict[str, str]:
    """The knowledge agent's demo, on the in-memory graph. Needs LangGraph and its SQLite checkpointer."""
    importlib.import_module("langgraph.checkpoint.sqlite")  # raises ModuleNotFoundError when not installed
    from knowledge_agent.__main__ import main as knowledge_main

    with tempfile.TemporaryDirectory() as tmp:
        return {"knowledge_run.txt": capture(
            "python -m knowledge_agent --fake",
            knowledge_main, ["--fake", "--memory", "--state-dir", f"{tmp}/state"])}


if __name__ == "__main__":
    samples = ROOT / "samples"
    samples.mkdir(exist_ok=True)
    files = record()
    try:
        files.update(record_knowledge())
    except ModuleNotFoundError as error:
        print(f"skipped samples/knowledge_run.txt: {error.name} is not installed "
              "(pip install -r knowledge_agent/requirements.txt)")
    for name, text in files.items():
        (samples / name).write_text(text, encoding="utf-8", newline="\n")
        print(f"wrote samples/{name}")
