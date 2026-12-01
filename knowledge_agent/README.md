# Knowledge agent

## What it does

It keeps a small graph of what the fictional Meridian Labs knows about its own
systems: who owns which area, what each source says, and when it said it. The
sources are four invented files in [data/](data/): an org chart, a handbook
page, a ticket export and a chat log.

On each heartbeat (a "tick") it reads the sources again, looks for three kinds
of problem, and asks the person who owns that area:

| Problem | What counts | Example in the data |
|---|---|---|
| Contradiction | Two sources give different values for the same thing | The handbook says the Atlas API allows 500 requests per minute; ticket MER-311 says 1000 |
| Stale | One value, but the newest source or confirmation is more than 180 days old | The handbook says the on-call rotation is weekly, and nothing newer says so |
| Unclear | The only value given is a placeholder such as "TBD" | The guest Wi-Fi password rotation |

The owner is found in the graph (`(:Person)-[:OWNS]->(:Area)`). If nobody owns
the area, nobody is asked and the problem stays on the list. Otherwise the run
pauses until the owner answers. Then the answer is written back: the value they
name is confirmed (who, when, and what they said), the other values are marked
superseded, the sources that had them lose some confidence, and the
contradiction is marked resolved. The next tick has nothing left to ask about it.

Only the owner's answer counts. An answer from anyone else is refused and the
question stays open. A reply that says "not sure", or names more than one of the
known values, changes nothing, and the question comes back on the next tick.

## How to run it

This is the one agent here that needs packages beyond the standard library
(tested on Python 3.13 on Linux):

    pip install -r knowledge_agent/requirements.txt

Then:

    python -m knowledge_agent                  # the demo: two ticks, replies taken from data/answers.json
    python -m knowledge_agent --answers ask    # the same demo, but you type each reply

To see a waiting question survive a restart, run the steps as separate commands:

    python -m knowledge_agent reset
    python -m knowledge_agent tick                                 # asks Wren Okafor, then stops
    python -m knowledge_agent status                               # the graph so far, and the waiting question
    python -m knowledge_agent answer "1000 requests per minute"    # resumes; asks Dana Whitlock, then stops
    python -m knowledge_agent answer "Still weekly."               # resumes and finishes the tick
    python -m knowledge_agent tick                                 # nothing left to ask

`answer "..." --as "Osei Lund"` answers as someone else, and is refused. The
graph and the checkpoints are kept in `knowledge_agent/state/` (ignored by git).
The recorded demo is in [../samples/knowledge_run.txt](../samples/knowledge_run.txt).

## How it works

[tick.py](tick.py) is one LangGraph `StateGraph`. A tick runs:

    START -> ingest -> find_issues -> draft_questions -> ask_owner -> apply_answer -> report -> END

with two branches: `draft_questions` goes straight to `report` when there is
nothing to ask, and `apply_answer` goes back to `ask_owner` while questions remain.

- **ingest** reads each source whose text changed since the last tick. The org
  chart, handbook and tickets are parsed by plain code. The chat log has no
  structure, so the model reads it and proposes facts through a `record_fact`
  tool, and code checks each one (the area exists, the speaker and the date are
  in the log) before it is kept. Every fact reaches the graph through the same
  `add_fact` call. If the model stops early (a cap or an error), the chat log is
  read again on the next tick.
- **find_issues** applies the rules in [rules.py](rules.py) and looks up each owner in the graph.
- **draft_questions** has the model word one question per issue, through a
  `send_question` tool that only accepts a single question of at most 300
  characters. If the model sends nothing usable, a template from code is used.
- **ask_owner** calls LangGraph's `interrupt()`. The run stops there and the
  checkpointer saves it. `Command(resume=...)` brings the reply back in, from
  the same process or a later one. On resume LangGraph runs this node again from
  the top, so it does nothing before `interrupt()` except read the state.
- **apply_answer** reads the reply and writes what it means (see
  [rules.py](rules.py)). It runs once per answer.
- **report** lists what is still open.

The checkpointer is LangGraph's SQLite one (`langgraph.checkpoint.sqlite.SqliteSaver`,
from the `langgraph-checkpoint-sqlite` package), saved to `state/checkpoints.sqlite`.
If that package is missing, the agent falls back to LangGraph's in-memory
checkpointer and says so at the top of its output; a waiting question is then
lost when the process ends. The store and the model are handed to the nodes as
LangGraph run-time context (`context_schema`), so they are never written into a
checkpoint. Every tick uses the same thread id, and a new tick is refused while
a question is waiting.

## The graph

    (:Person)-[:OWNS]->(:Area)
    (:Fact)-[:ABOUT]->(:Area)
    (:Fact)-[:FROM]->(:Source)            each Source starts at confidence 0.8
    (:Fact)-[:CONTRADICTS]->(:Fact)       with the day it was found and the day it was resolved
    (:Fact)-[:CONFIRMED_BY]->(:Person)    with the day and the reply

Both stores in [graph_store.py](graph_store.py) implement one `GraphStore` interface:

- `InMemoryGraphStore`, the default, keeps nodes and relationships in two
  dictionaries and saves them to `state/graph.json`.
- `Neo4jGraphStore` writes the same graph to Neo4j with the official `neo4j`
  driver. Nodes and relationships are written with `MERGE`, so reading a source
  again duplicates nothing, and every value is passed as a query parameter,
  never pasted into the Cypher text. It is used only when `NEO4J_URI`, `NEO4J_USER` and
  `NEO4J_PASSWORD` are all set (`NEO4J_DATABASE` is optional). `--memory` forces
  the in-memory store anyway.

**Point it at an empty database.** The demo and `reset` delete every `Person`,
`Area`, `Source` and `Fact` node in it, and so do the Neo4j tests.

## What is real and what is not

- The LangGraph graph, the pause and resume, the SQLite checkpointer, the
  in-memory graph store, the rules, and the checks on what the model proposes
  all run for real, in the demo and in the tests.
- In fake mode the model's choices are a recorded script ([script.py](script.py)):
  which facts it proposes from the chat log, and how it words each question.
  The recorded run includes one fact filed under an area that does not exist;
  the check refuses it and the model files it again under the right one. With
  `ANTHROPIC_API_KEY` set, the same code calls Claude, but that path has not
  been run against the real API in this repo's tests.
- The replies in the demo are stand-ins from [data/answers.json](data/answers.json).
- In fake mode "today" is fixed at 2026-12-01 so that the run repeats exactly.
  With a real model it is the real date, so more facts will look stale.
- The Neo4j store has a unit test against a stand-in for the driver, which
  checks that no value ever appears in the query text. The tests against a real
  Neo4j server run only when the variables above are set. They have not been
  run against a live server yet, so treat the Cypher as untested until they have.
- The model spend printed in fake mode is an estimate from text length.

## What is not built

- No real wiki, ticket system or chat. The sources are four small files.
- Values are compared as text, ignoring case and spacing, so "500 per minute"
  and "500/min" look like a contradiction. A real version would normalise units,
  or let the model judge whether two values mean the same thing, with code still
  deciding what happens next.
- Replies are read by string matching, not by the model. A reply that names none
  of the known values is stored as a new value (its first clause), which is
  wrong if the owner was asking something back.
- Deleting a line from a source does not delete the fact. Facts are only added or changed.
- Source confidence is recorded but nothing uses it yet to decide anything.
- One question waits at a time, in the order found. People are told apart by
  name only, and anyone at the keyboard can answer as the owner. A real version
  would send the question in chat and check who replied.
- The heartbeat is a command you run. Run it from cron or another scheduler to
  make it regular; there is no long-running process.
- The rules read every fact into Python on each tick. That is fine for a few
  hundred facts; a large graph would need the contradiction check to run as a
  Cypher query.

## Why it is built this way

Code decides; the model drafts. What counts as a contradiction, who gets asked,
and what an answer changes are about 80 lines in [rules.py](rules.py) that a
reader can check and a test can pin down. The model does only the two jobs that
need language, reading free-text chat and wording a question, and code checks
what it hands back. Questions go to the owner because the owner is the person
who can settle the point, and one direct question is cheaper than a guess that
spreads. The state lives outside the process (the graph in its store, the
paused run in the checkpointer) because people answer hours or days later, so
the agent has to be able to stop, be restarted, and carry on from exactly where
it was.

## Where to look

- [rules.py](rules.py): what counts as a problem, and what a reply changes. No model.
- [tick.py](tick.py): the LangGraph graph, the interrupt and the checkpointer.
- [graph_store.py](graph_store.py): the interface and both stores, including the Cypher.
- [ingest.py](ingest.py): the parsers, and the model reading the chat log with its checks.
- [script.py](script.py): what the fake model was recorded to do.
