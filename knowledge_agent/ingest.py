"""Reading the sources into the graph.

Three sources have structure and are parsed by plain code. The chat log has
none, so the model reads it and proposes facts through one tool, and code checks
each proposal against the log before it is kept. Either way a fact reaches the
graph through the same call, store.add_fact.

A source whose text has not changed since the last tick is skipped, so the
model only reads the chat log again when the log changes.
"""
from __future__ import annotations

import csv
import hashlib
import io
import json
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable

from core.loop import Limits, Tool, run_loop

from .graph_store import Fact, GraphStore

DATA = Path(__file__).parent / "data"

CHAT_SYSTEM = (
    "You read a team chat log from Meridian Labs and record facts about its systems that someone "
    "states as true now. Call record_fact once per fact: the area it is about (one of the known "
    "areas), a short attribute in lower case, the value, who said it and the date they said it. "
    "Skip questions, plans and guesses. When you are done, say how many facts you recorded."
)


@dataclass
class Reading:
    kind: str
    title: str
    facts: list[Fact] = field(default_factory=list)
    note: str = ""
    cost: float = 0.0
    complete: bool = True  # False: read it again on the next tick


def read_org_chart(source: str, text: str, store: GraphStore, make_model) -> Reading:
    data = json.loads(text)
    for person in data["people"]:
        store.add_person(person["name"], person["role"])
        for area in person["owns"]:
            store.set_owner(area, person["name"])
    owned = sum(len(person["owns"]) for person in data["people"])
    return Reading("org chart", data["title"], note=f"{len(data['people'])} people, {owned} areas owned")


def read_wiki(source: str, text: str, store: GraphStore, make_model) -> Reading:
    title = re.search(r"^# (.+)$", text, re.M).group(1)
    edited = re.search(r"^Last edited: (\d{4}-\d{2}-\d{2})", text, re.M).group(1)
    lines = re.findall(r"^- (.+?) \| (.+?) \| (.+)$", text, re.M)
    return Reading("wiki page", title, [Fact(s.strip(), a.strip(), v.strip(), source, edited) for s, a, v in lines])


def read_tickets(source: str, text: str, store: GraphStore, make_model) -> Reading:
    facts: dict[str, Fact] = {}
    for row in sorted(csv.DictReader(io.StringIO(text)), key=lambda row: row["closed"]):
        fact = Fact(row["area"], row["attribute"], row["value"], source, row["closed"], ref=row["id"])
        facts[fact.id] = fact  # a later ticket about the same thing replaces an earlier one
    return Reading("ticket export", "Closed tickets", list(facts.values()))


def read_chat(source: str, text: str, store: GraphStore, make_model) -> Reading:
    """The model proposes; code checks the area, the speaker and the date against the log."""
    areas = {area.lower(): area for area in store.areas()}
    speakers = set(re.findall(r"^\[[^\]]+\] ([^:]+):", text, re.M))
    dates = set(re.findall(r"^\[(\d{4}-\d{2}-\d{2})", text, re.M))
    facts: list[Fact] = []
    refused: list[str] = []

    def problem(area: str, value: str, said_by: str, said_on: str) -> str:
        if area.lower() not in areas:
            return f"unknown area '{area}'; use one of: {', '.join(sorted(areas.values()))}"
        if said_by not in speakers:
            return f"{said_by} does not speak in this log"
        if said_on not in dates:
            return f"no message on {said_on}"
        if not 0 < len(value.strip()) <= 80:
            return "the value must be 1 to 80 characters"
        return ""

    def record_fact(area: str, attribute: str, value: str, said_by: str, said_on: str) -> str:
        if found := problem(area, value, said_by, said_on):
            refused.append(found)
            raise ValueError(found)  # the loop hands this back to the model, which may try again
        facts.append(Fact(areas[area.lower()], attribute.strip().lower(), value.strip(), source, said_on,
                          ref=said_by))
        return "Recorded."

    string = {"type": "string"}
    tool = Tool("record_fact", "Record one fact stated in the chat log.",
                {"area": string, "attribute": string, "value": string, "said_by": string, "said_on": string},
                record_fact)
    in_use = sorted({f"{fact.subject}: {fact.attribute}" for fact in store.facts()})
    task = (f"Known areas: {', '.join(sorted(areas.values()))}\n"
            f"Attributes already in use (reuse these names where they fit): {'; '.join(in_use)}\n\n"
            f"Chat log:\n{text}")
    result = run_loop(make_model(f"extract:{source}"), CHAT_SYSTEM, task, [tool],
                      Limits(max_turns=6, budget_usd=0.10), say=lambda line: None)
    note = f"read by the model: {len(facts) + len(refused)} proposed, {len(refused)} refused"
    if refused:
        note += f" ({'; '.join(reason.split(';')[0] for reason in refused)})"
    if result.stop != "done":
        note += f"; stopped early ({result.stop}), so it is read again next tick"
    return Reading("chat log", "#platform chat", facts, note, result.cost_usd, complete=result.stop == "done")


# Read in this order: the org chart first, so the chat check knows the areas.
SOURCES: list[tuple[str, Callable[..., Reading]]] = [
    ("org_chart.json", read_org_chart),
    ("handbook.md", read_wiki),
    ("tickets.csv", read_tickets),
    ("chat_platform.txt", read_chat),
]


def ingest_sources(store: GraphStore, folder: Path, make_model) -> tuple[list[dict], float]:
    """Read every source whose text changed since the last tick. Returns (one entry per source, model spend)."""
    seen = store.sources()
    report, spend = [], 0.0
    for name, reader in SOURCES:
        text = (folder / name).read_text(encoding="utf-8")
        source = Path(name).stem.replace("_", "-")
        digest = hashlib.sha256(text.encode("utf-8")).hexdigest()[:16]
        if source in seen and seen[source]["digest"] == digest:
            report.append({"source": source, "status": "unchanged"})
            continue
        reading = reader(source, text, store, make_model)
        outcomes = [store.add_fact(fact) for fact in reading.facts]
        store.add_source(source, reading.kind, reading.title, digest if reading.complete else "")
        spend += reading.cost
        report.append({"source": source, "status": "changed" if source in seen else "new",
                       "facts": len(outcomes), "new": outcomes.count("new"),
                       "changed": outcomes.count("changed"), "note": reading.note})
    store.save()
    return report, spend
