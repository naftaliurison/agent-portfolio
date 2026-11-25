# Inbox agent

## What it does

It goes through an invented inbox and calendar for Dana Whitlock, a team lead
at the fictional Meridian Labs. It reads freely. Anything that changes
something (archiving, labelling, replying, adding a calendar entry) goes
through a gate, and the gate looks up how much that kind of action is trusted:

| Rung | What happens |
|---|---|
| `ask_first` | Nothing happens until Dana says yes. |
| `draft_and_tell` | The action is prepared and held. Dana is told, and at the end of the run she keeps or discards each draft. |
| `act_alone` | The action is done at once and only written to the audit log. |

Each kind of action climbs one rung after three clean approvals in a row. One
rejection drops it a rung and resets the count. Each kind also has a ceiling:
replies and calendar entries can never reach `act_alone`.

Every action, whatever the rung, adds one line to an audit log: when, what,
which rung, what Dana decided, what happened, and any change in trust.

## How to run it

    python -m inbox_agent                  # recorded model, scripted stand-in for Dana
    python -m inbox_agent --interactive    # you answer the approvals yourself
    python -m inbox_agent --from-zero      # start every kind of action at ask_first
    python -m inbox_agent --fresh          # forget saved trust and start from the demo seed

Trust is saved between runs in `inbox_agent/state/` (ignored by git), so run it
twice and the second run asks less. The demo starts part-way up the ladder so
that a single run shows all three rungs, one promotion and one rejection. See
the recorded run in [../samples/inbox_run.txt](../samples/inbox_run.txt).

## The limits

- 12 turns and $0.50 per run by default (`--max-turns`, `--budget`).
- The model has seven tools and nothing else: three that read, four that act.
- A calendar entry that clashes with an existing one is refused before anyone
  is asked.
- Replies and calendar entries stop at `draft_and_tell`, however long the streak.
- If Dana declines, the model is told not to retry.

## What is not built

- No real mailbox or calendar. The inbox is `data/inbox.json` and resets every run.
- No undo for `act_alone` actions, and so no way to lose trust at the top rung.
  A real version needs both.
- Trust is per kind of action only. It does not look at who the message is
  from or how risky the content is.
- One person, one inbox. No sign-in, no sharing.
- Approvals happen at the terminal, not in a real notification.

## Where to look

- [trust.py](trust.py): the ladder (60 lines).
- [agent.py](agent.py): the gate, the audit log and the tools.
- [script.py](script.py): what the fake model was recorded to do.
