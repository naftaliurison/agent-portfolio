# Agent portfolio

Three small AI agents, each short enough to read in ten minutes and each built
around one question that matters once an agent can act: *how much may it do on
its own, and who says yes?* Every agent runs from the command line. By default
a fake model replays a recorded script, so you can run everything with no API
key and no cost; set `ANTHROPIC_API_KEY` and the same code calls a real Claude
model. All data is invented, for a fictional company called Meridian Labs.

| Agent | What it shows | Who has the last word | Run it | Sample run |
|---|---|---|---|---|
| [Inbox agent](inbox_agent/README.md) | A tool-calling loop where each kind of action sits on a trust ladder: ask first, then draft and tell, then act alone. Every action is written to an audit log. | The person, until a kind of action has earned its way up | `python -m inbox_agent` | [inbox_run.txt](samples/inbox_run.txt) |
| [Ticket-to-pull-request agent](ticket_agent/README.md) | Given an issue, it changes a temporary copy of a small repo, runs the tests, and writes a patch and a summary. | A person approves before the patch touches the repo | `python -m ticket_agent` | [ticket_run.txt](samples/ticket_run.txt) |
| [In-thread agent](thread_agent/README.md) | In a simulated chat thread it does multi-step work, then holds its proposed change as a card. | Only the person who asked, only inside a time window, and only if the world has not changed | `python -m thread_agent --scenario all` | [thread_run.txt](samples/thread_run.txt) |

## What this is, and is not

**It is** a set of clean rebuilds of patterns I have used in real work:
bounded tool loops, earned autonomy, human approval before a change lands, and
re-checking the world before acting. I wrote every line here from scratch for
this repository, on invented data.

**It is not** code from any employer, and it is not production software. There
is no real mailbox, calendar, chat app or pull-request system behind these: the
"world" each agent acts on is a small JSON file or a folder in this repo. The
point is the control logic around the model, which is the part that is hard to
get right and easy to read here.

**About the fake model.** In fake mode the model's *choices* are a recorded
script. Everything that happens in response is real code running for real: the
caps, the trust ladder, the approvals, the test runs, the patch, the re-check.
The live path uses the same loop. It has a unit test against a stand-in for
the API client, but it has not been run against the real API in this repo's
tests, because the tests are meant to run with no key.

## Run it

Needs Python 3.10 or newer (tested on 3.12 on Windows and 3.13 on Linux). Fake mode needs nothing else.

    python -m inbox_agent
    python -m ticket_agent
    python -m thread_agent --scenario all

    python -m unittest discover -s tests     # 51 tests, no API key needed

To use a real model: `pip install anthropic`, set `ANTHROPIC_API_KEY`, and run
the same commands. The default model is `claude-opus-5-5`; set `AGENT_MODEL` to
change it. Add `--fake` to any command to force the recorded script even when a
key is set.

## The limits every agent shares

All three use one loop, in [core/loop.py](core/loop.py) (about 100 lines):

- **Turn cap.** The loop ends after a fixed number of model calls.
- **Dollar cap.** Spend is added up after every call, and no new call starts
  once it reaches the budget. One call can overshoot the cap; the next never
  starts.
- **Tool list.** The model can only use the tools handed to that run. A call to
  anything else is refused and reported back to it.
- **Tool failures are data.** A failing tool does not crash the run; the model
  is told what went wrong.

## Layout

    core/           the shared loop and the fake / real model wrapper
    inbox_agent/    agent 1, with its invented inbox and calendar
    ticket_agent/   agent 2, with the sample repo and the issue it fixes
    thread_agent/   agent 3, with its invented release calendar
    samples/        recorded runs, so you can see each agent work without running it
    tests/          tests for all of the above
    scripts/        record_samples.py re-records samples/ (a test fails if they drift)

Built by Naftali Urison. My larger project uses the same ideas: **Nod**, an AI
teammate you can try in your browser on an invented sample company, at
[naftaliurison.com](https://naftaliurison.com).
