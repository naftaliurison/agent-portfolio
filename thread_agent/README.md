# In-thread agent

## What it does

It lives in a simulated team chat thread at the fictional Meridian Labs and
looks after an invented release calendar. Someone mentions `@agent` and asks
for a release to be moved. The agent works through it in several steps (lists
the releases, checks candidate days against freezes and other releases) and
then proposes one change.

The proposal is a **held card**. Nothing has changed at that point. What
happens next is decided by plain code, not by the model:

| What happens in the thread | Result |
|---|---|
| The asker says yes inside the window | The agent re-checks the calendar, then applies the change |
| The asker says no | The card is discarded |
| Anyone else says yes or no | Refused; the card stays held |
| Nobody answers within 10 minutes | The card expires |
| The calendar changed after the proposal | The yes is not applied; the agent says why |

The model has tools to look and to propose. It has no tool that changes the
calendar, so it cannot skip the card.

## How to run it

    python -m thread_agent                    # the main scenario: wrong person's yes, then the asker's yes
    python -m thread_agent --scenario all     # yes, no, expired, stale
    python -m thread_agent --interactive      # type the thread yourself, as  Name: message

All four scenarios are recorded in
[../samples/thread_run.txt](../samples/thread_run.txt).

## The limits

- 8 turns and $0.25 per request.
- Three tools: list releases, check a day, propose a date change.
- One held card per thread. A second proposal is refused until the first is answered.
- A card can only propose a day that is clear when it is made, and the day is
  checked again when the yes arrives.
- Yes and no are matched against a short list of exact words ("yes", "go
  ahead", "no", "cancel" and a few more). A model does not interpret them.

## What is not built

- No real chat app. A thread is a list of (time, person, text) events, and the
  clock in the scenarios is simulated.
- People are told apart by name only. A real version would use the chat
  system's user IDs.
- One kind of change (moving a release date) in one thread. No queue of cards,
  no editing a card.
- Expiry is noticed when the next message arrives; there is no timer that
  posts "expired" on its own.
- In fake mode the agent gives the same recorded answer to any request.

## Where to look

- [agent.py](agent.py): the card, the yes/no handling and the re-check (`post` and `_apply`).
- [scenarios.py](scenarios.py): the four threads and what the fake model was recorded to do.
