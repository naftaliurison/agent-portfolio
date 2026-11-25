"""Re-record the sample runs in samples/ from the fake model.

    python scripts/record_samples.py

A test compares these files with a fresh run, so they cannot drift from the code.
"""
from __future__ import annotations

import contextlib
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


if __name__ == "__main__":
    samples = ROOT / "samples"
    samples.mkdir(exist_ok=True)
    for name, text in record().items():
        (samples / name).write_text(text, encoding="utf-8", newline="\n")
        print(f"wrote samples/{name}")
