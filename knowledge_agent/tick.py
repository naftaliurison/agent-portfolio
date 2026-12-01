"""The heartbeat: one LangGraph run over the knowledge graph.

    START -> ingest -> find_issues -> draft_questions ----------------------------> report -> END
                                            |        (nothing to ask)               ^
                                            v                                       |
                                        ask_owner -> apply_answer --(none left)-----+
                                            ^              |
                                            +--(another)---+

ask_owner pauses the run with interrupt() until the owner answers. The
checkpointer saves the paused run, so the answer can arrive minutes or days
later, from another process. On resume LangGraph runs ask_owner again from the
top, so that node does nothing before interrupt() except read the state; the
writes happen in apply_answer, which runs once per answer.
"""
from __future__ import annotations

import sqlite3
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from itertools import combinations
from pathlib import Path
from typing import TypedDict

from langgraph.checkpoint.memory import InMemorySaver
from langgraph.graph import END, START, StateGraph
from langgraph.runtime import Runtime
from langgraph.types import Command, interrupt

from core.loop import Limits, Tool, run_loop

from . import rules
from .graph_store import GraphStore
from .ingest import DATA, ingest_sources

DRAFT_SYSTEM = (
    "You help keep Meridian Labs' internal knowledge correct. You are given one problem in it "
    "(sources disagree, a fact is old, or a value is a placeholder) and the person who owns that area. "
    "Write one short, polite question to that person that says what the sources say and asks for the "
    "right value today. Send it with send_question. Do not answer the question yourself."
)


@dataclass
class Deps:
    """Handed to every node at run time. Not saved in checkpoints."""

    store: GraphStore
    make_model: Callable[[str], object]  # job name -> a model, fake or real
    clock: Callable[[], str]  # today's date, ISO
    sources: Path = DATA


class TickState(TypedDict, total=False):
    today: str
    ingested: list[dict]
    issues: list[dict]
    queue: list[dict]  # issues with an owner and a drafted question, still to ask
    reply: dict
    changes: list[dict]
    left: list[dict]
    spend: float


def fallback_question(issue: dict) -> str:
    """Used when the model sends no usable question."""
    what = f"the {issue['attribute']} of {issue['subject']}"
    values = " or ".join(f'"{v}"' for v in dict.fromkeys(c["value"] for c in issue["claims"]))
    if issue["kind"] == "contradiction":
        return f"Our sources disagree on {what}: {values}. Which is right today?"
    if issue["kind"] == "unclear":
        return f"What is {what}? Our sources only say {values}."
    return f"Is {what} still {values}? Our newest source is {issue['age_days']} days old."


def with_owners(store: GraphStore, issues: list[dict]) -> list[dict]:
    """Who to ask about each issue: a graph lookup, (:Person)-[:OWNS]->(:Area)."""
    return [{**issue, "owner": store.owner_of(issue["subject"])} for issue in issues]


def draft_question(model, issue: dict) -> tuple[str, float]:
    """The model words the question; code checks its shape and falls back to a template."""
    sent: list[str] = []

    def send_question(question: str) -> str:
        text = " ".join(question.split())
        if not text.endswith("?") or len(text) > 300:
            raise ValueError("send one question of at most 300 characters, ending with '?'")
        sent.append(text)
        return "Queued for the owner."

    tool = Tool("send_question", "Queue the question for the area owner.", {"question": {"type": "string"}},
                send_question)
    task = "\n".join([f"Owner: {issue['owner']} (owns {issue['subject']})",
                      f"Problem: {issue['kind']} about the {issue['attribute']} of {issue['subject']}",
                      *[f"- {rules.evidence(claim)}" for claim in issue["claims"]]])
    result = run_loop(model, DRAFT_SYSTEM, task, [tool], Limits(max_turns=3, budget_usd=0.05),
                      say=lambda line: None)
    return (sent[-1] if sent else fallback_question(issue)), result.cost_usd


# ---- the nodes ---------------------------------------------------------------

def ingest(state: TickState, runtime: Runtime[Deps]) -> dict:
    report, spend = ingest_sources(runtime.context.store, runtime.context.sources, runtime.context.make_model)
    return {"ingested": report, "spend": state.get("spend", 0.0) + spend}


def find_issues(state: TickState, runtime: Runtime[Deps]) -> dict:
    store = runtime.context.store
    issues = with_owners(store, rules.find_issues(store.facts(), state["today"]))
    for issue in issues:
        for a, b in combinations(issue["claims"], 2):
            if rules.norm(a["value"]) != rules.norm(b["value"]):
                store.link_contradiction(a["fact"], b["fact"], state["today"])
    store.save()
    return {"issues": issues}


def draft_questions(state: TickState, runtime: Runtime[Deps]) -> dict:
    queue, spend = [], state.get("spend", 0.0)
    for issue in state["issues"]:
        if issue["owner"]:  # nobody owns it: nobody to ask
            question, cost = draft_question(runtime.context.make_model(f"draft:{issue['key']}"), issue)
            queue.append({**issue, "question": question})
            spend += cost
    return {"queue": queue, "spend": spend}


def ask_owner(state: TickState) -> dict:
    issue = state["queue"][0]
    ask = {"key": issue["key"], "to": issue["owner"], "subject": issue["subject"], "question": issue["question"]}
    reply = interrupt(ask)
    while reply.get("from") != issue["owner"]:  # only the owner's answer counts; keep waiting
        reply = interrupt({**ask, "refused": reply.get("from")})
    return {"reply": reply}


def apply_answer(state: TickState, runtime: Runtime[Deps]) -> dict:
    issue, reply = state["queue"][0], state["reply"]
    change = rules.settle(runtime.context.store, issue, issue["owner"], reply["text"], runtime.context.clock())
    return {"queue": state["queue"][1:], "changes": [*state.get("changes", []), change]}


def report(state: TickState, runtime: Runtime[Deps]) -> dict:
    store = runtime.context.store
    return {"left": with_owners(store, rules.find_issues(store.facts(), state["today"]))}


def next_step(state: TickState) -> str:
    return "ask_owner" if state["queue"] else "report"


def build_graph() -> StateGraph:
    graph = StateGraph(TickState, context_schema=Deps)
    for node in (ingest, find_issues, draft_questions, ask_owner, apply_answer, report):
        graph.add_node(node)  # each node is named after its function
    graph.add_edge(START, "ingest")
    graph.add_edge("ingest", "find_issues")
    graph.add_edge("find_issues", "draft_questions")
    graph.add_conditional_edges("draft_questions", next_step, ["ask_owner", "report"])
    graph.add_edge("ask_owner", "apply_answer")
    graph.add_conditional_edges("apply_answer", next_step, ["ask_owner", "report"])
    graph.add_edge("report", END)
    return graph


# ---- running it ----------------------------------------------------------------

def open_checkpointer(state_dir: Path):
    """SQLite when langgraph-checkpoint-sqlite is installed, so a waiting question survives a restart."""
    try:
        from langgraph.checkpoint.sqlite import SqliteSaver
    except ImportError:
        return InMemorySaver(), "in memory only: a waiting question is lost when the process ends"
    state_dir.mkdir(parents=True, exist_ok=True)
    connection = sqlite3.connect(state_dir / "checkpoints.sqlite", check_same_thread=False)
    return SqliteSaver(connection), "SQLite (checkpoints.sqlite in the state folder)"


class KnowledgeAgent:
    """The compiled graph, its checkpointer and its dependencies, behind three verbs."""

    def __init__(self, store: GraphStore, checkpointer, make_model, clock, sources: Path = DATA,
                 thread_id: str = "heartbeat"):
        self.store, self.checkpointer = store, checkpointer
        self.app = build_graph().compile(checkpointer=checkpointer)
        self.config = {"configurable": {"thread_id": thread_id}}
        self.deps = Deps(store, make_model, clock, sources)

    def waiting(self) -> dict | None:
        """The question the run is paused on, if any."""
        interrupts = self.app.get_state(self.config).interrupts
        return interrupts[0].value if interrupts else None

    def state(self) -> dict:
        return self.app.get_state(self.config).values

    def reset(self) -> None:
        """Forget the graph and every saved checkpoint of the heartbeat."""
        self.store.clear()
        self.checkpointer.delete_thread(self.config["configurable"]["thread_id"])

    def tick(self) -> Iterator[tuple[str, dict]]:
        """Start one heartbeat. Yields (node, update) as it goes, and ("ask", question) when it pauses."""
        if self.waiting():
            raise RuntimeError("a question is still waiting for an answer")
        # Every key is given, so a new tick on the same thread starts clean.
        fresh = {"today": self.deps.clock(), "ingested": [], "issues": [], "queue": [], "reply": {},
                 "changes": [], "left": [], "spend": 0.0}
        return self._run(fresh)

    def answer(self, text: str, sender: str | None = None) -> Iterator[tuple[str, dict]]:
        """Resume the paused run with a reply. The sender defaults to the person who was asked."""
        question = self.waiting()
        if question is None:
            raise RuntimeError("no question is waiting")
        return self._run(Command(resume={"from": sender or question["to"], "text": text}))

    def _run(self, value) -> Iterator[tuple[str, dict]]:
        for chunk in self.app.stream(value, self.config, context=self.deps, stream_mode="updates"):
            for node, update in chunk.items():
                yield ("ask", update[0].value) if node == "__interrupt__" else (node, update or {})

    def close(self) -> None:
        connection = getattr(self.checkpointer, "conn", None)
        if connection is not None:
            connection.close()
        self.store.close()
