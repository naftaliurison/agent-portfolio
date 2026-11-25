# Ticket-to-pull-request agent

## What it does

You give it an issue. It makes a temporary copy of a small repository, reads
the code, adds tests that show the bug, fixes it, and runs the tests until they
pass. Then the harness (not the model) runs the tests once more and writes two
files: a patch and a short summary for the reviewer. Nothing reaches the real
repository unless a person says yes.

The repository here is [sample_repo/](sample_repo/), a tiny invented billing
module with a real bug: it assumes every month has 30 days. The issue is
[issues/ISSUE-142.md](issues/ISSUE-142.md).

## How to run it

    python -m ticket_agent                 # asks you at the end whether to apply the patch
    python -m ticket_agent --approve no    # never applies; just writes the patch and summary
    python -m ticket_agent --allow list_files,read_file,run_tests   # take the write tool away

The patch and summary land in `ticket_agent/out/` (ignored by git). If you
approve, the sample repo is changed for real; `git checkout ticket_agent/sample_repo`
puts the bug back. The recorded run is in
[../samples/ticket_run.txt](../samples/ticket_run.txt), with the
[patch](../samples/ticket_ISSUE-142.patch) and the
[summary](../samples/ticket_ISSUE-142.summary.md) it produced.

## The limits

- 12 turns and $0.50 per run by default (`--max-turns`, `--budget`).
- Four tools: list files, read a file, write a file, run the tests. No shell.
  The recorded run includes the model asking for a shell and being refused.
- Reads and writes cannot leave the temporary copy.
- "Run the tests" is one fixed command. The model cannot pass its own.
- If the tests fail at the end, the patch is kept for inspection but is not
  offered for applying.
- Before applying, each file is compared with what it was when the copy was
  taken. If the repo has moved on, nothing is applied.

## What is not built

- No real pull request. The output is a patch file and a summary, which is
  what a pull request would carry. Opening one on a code host is a small step
  from here and deliberately left out.
- The temporary copy is a folder, not a sandbox. The tests it runs are ordinary
  Python and could do anything Python can. For code you do not trust, this
  needs a container.
- Python repositories with `unittest` only. One issue at a time.
- The test output shown to the model is trimmed to counts, failing test names
  and error lines. A harder bug would need the full traceback.
- No retry if the model runs out of turns; it stops and says so.

## Where to look

- [agent.py](agent.py): the temporary copy, the four tools, the patch and the apply check.
- [script.py](script.py): what the fake model was recorded to do.
