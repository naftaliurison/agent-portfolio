"""Graph memory for the knowledge agent: one interface, two stores.

The graph has four kinds of node and five kinds of relationship:

    (:Person {name, role})-[:OWNS]->(:Area {name})
    (:Fact {id, subject, attribute, value, observed_at, ref, status, confirmed_on})-[:ABOUT]->(:Area)
    (:Fact)-[:FROM]->(:Source {id, kind, title, confidence, digest})
    (:Fact)-[:CONTRADICTS {found_on, resolved_on}]->(:Fact)
    (:Fact)-[:CONFIRMED_BY {at, answer}]->(:Person)

InMemoryGraphStore keeps that graph in two dictionaries and saves it as JSON.
Neo4jGraphStore keeps it in Neo4j through the official driver, using
parameterised Cypher only. Nothing outside this file can tell them apart.
"""
from __future__ import annotations

import json
import os
import re
from abc import ABC, abstractmethod
from collections import Counter
from dataclasses import asdict, dataclass
from pathlib import Path

DEFAULT_CONFIDENCE = 0.8
KEY = {"Person": "name", "Area": "name", "Source": "id", "Fact": "id"}


def slug(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")


@dataclass(frozen=True)
class Fact:
    subject: str  # the Area it is about, e.g. "Atlas API"
    attribute: str  # e.g. "rate limit"
    value: str
    source: str  # a Source id, e.g. "handbook"
    observed_at: str  # ISO date the source said it
    ref: str = ""  # where in the source: a ticket number, who said it in chat
    status: str = "open"  # open | confirmed | superseded
    confirmed_on: str = ""  # ISO date an owner confirmed it

    @property
    def id(self) -> str:
        # One value per source, subject and attribute: a source that changes its mind updates this fact.
        return f"{self.source}/{slug(self.subject)}/{slug(self.attribute)}"

    @property
    def fresh_as_of(self) -> str:
        return max(self.observed_at, self.confirmed_on)


class GraphStore(ABC):
    """What the agent may do to its memory. Every write is idempotent: nothing is ever created twice."""

    name = "?"

    @abstractmethod
    def add_person(self, name: str, role: str) -> None: ...

    @abstractmethod
    def set_owner(self, area: str, person: str) -> None:
        """Person OWNS area. Replaces any earlier owner of that area."""

    @abstractmethod
    def add_source(self, source_id: str, kind: str, title: str, digest: str = "") -> None: ...

    @abstractmethod
    def add_fact(self, fact: Fact) -> str:
        """Write a fact as a source states it. Returns "new", "changed" or "same".
        A changed value reopens the fact; the same value keeps its status."""

    @abstractmethod
    def link_contradiction(self, fact_a: str, fact_b: str, today: str) -> None: ...

    @abstractmethod
    def resolve_contradictions(self, subject: str, attribute: str, today: str) -> None: ...

    @abstractmethod
    def confirm(self, fact_id: str, person: str, today: str, answer: str) -> None: ...

    @abstractmethod
    def supersede(self, fact_id: str) -> None: ...

    @abstractmethod
    def set_confidence(self, source_id: str, confidence: float) -> None: ...

    @abstractmethod
    def facts(self) -> list[Fact]: ...

    @abstractmethod
    def sources(self) -> dict[str, dict]: ...

    @abstractmethod
    def areas(self) -> list[str]: ...

    @abstractmethod
    def owner_of(self, area: str) -> str | None: ...

    @abstractmethod
    def contradictions(self) -> list[dict]:
        """Every CONTRADICTS edge: {"a", "b", "found_on", "resolved_on"}, resolved_on "" while open."""

    @abstractmethod
    def counts(self) -> dict[str, int]:
        """How many of each node label and relationship type."""

    @abstractmethod
    def clear(self) -> None: ...

    def save(self) -> None:
        """Make the writes so far durable. Neo4j commits each write as it happens."""

    def close(self) -> None:
        pass


class InMemoryGraphStore(GraphStore):
    """A small property graph in two dicts, saved as JSON. Same shape as the Neo4j graph."""

    name = "in memory, saved as JSON (graph.json in the state folder)"

    def __init__(self, path: Path | str | None = None):
        self.path = Path(path) if path else None
        self.nodes: dict[str, dict] = {}  # "Fact:handbook/atlas-api/rate-limit" -> {"label": "Fact", ...}
        self.edges: dict[str, dict] = {}  # "Fact:... FROM Source:handbook" -> {"type": "FROM", ...}
        if self.path and self.path.exists():
            data = json.loads(self.path.read_text(encoding="utf-8"))
            for node in data["nodes"]:
                self.nodes[f"{node['label']}:{node[KEY[node['label']]]}"] = node
            for edge in data["edges"]:
                self.edges[f"{edge['from']} {edge['type']} {edge['to']}"] = edge

    def _merge(self, label: str, ident: str, **on_create) -> tuple[str, dict, bool]:
        key = f"{label}:{ident}"
        created = key not in self.nodes
        if created:
            self.nodes[key] = {"label": label, KEY[label]: ident, **on_create}
        return key, self.nodes[key], created

    def _relate(self, a: str, rel: str, b: str, **on_create) -> dict:
        key = f"{a} {rel} {b}"
        if key not in self.edges:
            self.edges[key] = {"type": rel, "from": a, "to": b, **on_create}
        return self.edges[key]

    def _edges(self, rel: str, a: str | None = None, b: str | None = None) -> list[dict]:
        return [e for e in self.edges.values()
                if e["type"] == rel and a in (None, e["from"]) and b in (None, e["to"])]

    def add_person(self, name, role):
        self._merge("Person", name)[1]["role"] = role

    def set_owner(self, area, person):
        area_key = self._merge("Area", area)[0]
        for edge in self._edges("OWNS", b=area_key):
            del self.edges[f"{edge['from']} OWNS {area_key}"]
        self._relate(self._merge("Person", person)[0], "OWNS", area_key)

    def add_source(self, source_id, kind, title, digest=""):
        self._merge("Source", source_id, confidence=DEFAULT_CONFIDENCE)[1].update(
            kind=kind, title=title, digest=digest)

    def add_fact(self, fact):
        key, node, created = self._merge("Fact", fact.id)
        outcome = "new" if created else "same" if node["value"] == fact.value else "changed"
        node.update(subject=fact.subject, attribute=fact.attribute, value=fact.value,
                    observed_at=fact.observed_at, ref=fact.ref)
        if outcome != "same":
            node.update(status="open", confirmed_on="")
        self._relate(key, "ABOUT", self._merge("Area", fact.subject)[0])
        self._relate(key, "FROM", self._merge("Source", fact.source, confidence=DEFAULT_CONFIDENCE)[0])
        return outcome

    def link_contradiction(self, fact_a, fact_b, today):
        a, b = sorted([f"Fact:{fact_a}", f"Fact:{fact_b}"])
        self._relate(a, "CONTRADICTS", b, found_on=today)["resolved_on"] = ""

    def resolve_contradictions(self, subject, attribute, today):
        for edge in self._edges("CONTRADICTS"):
            fact = self.nodes[edge["from"]]
            if (fact["subject"], fact["attribute"]) == (subject, attribute) and not edge["resolved_on"]:
                edge["resolved_on"] = today

    def confirm(self, fact_id, person, today, answer):
        self.nodes[f"Fact:{fact_id}"].update(status="confirmed", confirmed_on=today)
        self._relate(f"Fact:{fact_id}", "CONFIRMED_BY", self._merge("Person", person)[0]).update(
            at=today, answer=answer)

    def supersede(self, fact_id):
        self.nodes[f"Fact:{fact_id}"]["status"] = "superseded"

    def set_confidence(self, source_id, confidence):
        self.nodes[f"Source:{source_id}"]["confidence"] = confidence

    def facts(self):
        found = []
        for key, node in sorted(self.nodes.items()):
            if node["label"] == "Fact":
                source = self.nodes[self._edges("FROM", a=key)[0]["to"]]["id"]
                fields = {name: node[name] for name in ("subject", "attribute", "value", "observed_at",
                                                        "ref", "status", "confirmed_on")}
                found.append(Fact(source=source, **fields))
        return found

    def sources(self):
        return {node["id"]: {name: node.get(name) for name in ("kind", "title", "confidence", "digest")}
                for _, node in sorted(self.nodes.items()) if node["label"] == "Source"}

    def areas(self):
        return sorted(node["name"] for node in self.nodes.values() if node["label"] == "Area")

    def owner_of(self, area):
        owners = [self.nodes[edge["from"]]["name"] for edge in self._edges("OWNS", b=f"Area:{area}")]
        return owners[0] if owners else None

    def contradictions(self):
        return [{"a": edge["from"].removeprefix("Fact:"), "b": edge["to"].removeprefix("Fact:"),
                 "found_on": edge["found_on"], "resolved_on": edge["resolved_on"]}
                for _, edge in sorted(self.edges.items()) if edge["type"] == "CONTRADICTS"]

    def counts(self):
        labels = Counter(node["label"] for node in self.nodes.values())
        return dict(labels + Counter(edge["type"] for edge in self.edges.values()))

    def clear(self):
        self.nodes, self.edges = {}, {}
        if self.path:
            self.path.unlink(missing_ok=True)

    def save(self):
        if self.path:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            data = {"nodes": [self.nodes[k] for k in sorted(self.nodes)],
                    "edges": [self.edges[k] for k in sorted(self.edges)]}
            self.path.write_text(json.dumps(data, indent=1) + "\n", encoding="utf-8")


class Neo4jGraphStore(GraphStore):
    """The same graph in Neo4j. Every value travels as a query parameter, never inside the Cypher text."""

    name = "Neo4j"

    SCHEMA = [
        "CREATE CONSTRAINT person_name IF NOT EXISTS FOR (n:Person) REQUIRE n.name IS UNIQUE",
        "CREATE CONSTRAINT area_name IF NOT EXISTS FOR (n:Area) REQUIRE n.name IS UNIQUE",
        "CREATE CONSTRAINT source_id IF NOT EXISTS FOR (n:Source) REQUIRE n.id IS UNIQUE",
        "CREATE CONSTRAINT fact_id IF NOT EXISTS FOR (n:Fact) REQUIRE n.id IS UNIQUE",
    ]

    def __init__(self, uri: str = "", user: str = "", password: str = "", database: str | None = None,
                 driver=None):
        if driver is None:
            from neo4j import GraphDatabase  # imported here so the in-memory store needs no install

            driver = GraphDatabase.driver(uri, auth=(user, password))
            driver.verify_connectivity()
        self.driver, self.database = driver, database
        for statement in self.SCHEMA:
            self._write(statement)

    def _write(self, query: str, **params) -> list:
        return self.driver.execute_query(query, params, database_=self.database).records

    def _read(self, query: str, **params) -> list:
        return self.driver.execute_query(query, params, routing_="r", database_=self.database).records

    def add_person(self, name, role):
        self._write("MERGE (p:Person {name: $name}) SET p.role = $role", name=name, role=role)

    def set_owner(self, area, person):
        self._write("""
            MERGE (a:Area {name: $area})
            MERGE (p:Person {name: $person})
            WITH a, p
            OPTIONAL MATCH (:Person)-[old:OWNS]->(a)
            DELETE old
            WITH DISTINCT a, p
            MERGE (p)-[:OWNS]->(a)""", area=area, person=person)

    def add_source(self, source_id, kind, title, digest=""):
        self._write("""
            MERGE (s:Source {id: $id})
              ON CREATE SET s.confidence = $confidence
            SET s.kind = $kind, s.title = $title, s.digest = $digest""",
                    id=source_id, confidence=DEFAULT_CONFIDENCE, kind=kind, title=title, digest=digest)

    def add_fact(self, fact):
        records = self._write("""
            MERGE (s:Source {id: $source})
              ON CREATE SET s.confidence = $confidence
            MERGE (a:Area {name: $subject})
            MERGE (f:Fact {id: $id})
            WITH f, s, a, f.value AS before
            SET f.subject = $subject, f.attribute = $attribute, f.value = $value,
                f.observed_at = $observed_at, f.ref = $ref,
                f.status = CASE WHEN before = $value THEN f.status ELSE 'open' END,
                f.confirmed_on = CASE WHEN before = $value THEN f.confirmed_on ELSE '' END
            MERGE (f)-[:ABOUT]->(a)
            MERGE (f)-[:FROM]->(s)
            RETURN CASE WHEN before IS NULL THEN 'new' WHEN before = $value THEN 'same' ELSE 'changed' END
                   AS outcome""", id=fact.id, confidence=DEFAULT_CONFIDENCE, **asdict(fact))
        return records[0]["outcome"]

    def link_contradiction(self, fact_a, fact_b, today):
        a, b = sorted([fact_a, fact_b])
        self._write("""
            MATCH (a:Fact {id: $a})
            MATCH (b:Fact {id: $b})
            MERGE (a)-[r:CONTRADICTS]->(b)
              ON CREATE SET r.found_on = $today
            SET r.resolved_on = ''""", a=a, b=b, today=today)

    def resolve_contradictions(self, subject, attribute, today):
        self._write("""
            MATCH (:Fact {subject: $subject, attribute: $attribute})-[r:CONTRADICTS]->(:Fact)
            WHERE r.resolved_on = ''
            SET r.resolved_on = $today""", subject=subject, attribute=attribute, today=today)

    def confirm(self, fact_id, person, today, answer):
        self._write("""
            MATCH (f:Fact {id: $id})
            MERGE (p:Person {name: $person})
            SET f.status = 'confirmed', f.confirmed_on = $today
            MERGE (f)-[c:CONFIRMED_BY]->(p)
            SET c.at = $today, c.answer = $answer""", id=fact_id, person=person, today=today, answer=answer)

    def supersede(self, fact_id):
        self._write("MATCH (f:Fact {id: $id}) SET f.status = 'superseded'", id=fact_id)

    def set_confidence(self, source_id, confidence):
        self._write("MATCH (s:Source {id: $id}) SET s.confidence = $confidence", id=source_id, confidence=confidence)

    def facts(self):
        records = self._read("""
            MATCH (f:Fact)-[:FROM]->(s:Source)
            RETURN f.subject AS subject, f.attribute AS attribute, f.value AS value, s.id AS source,
                   f.observed_at AS observed_at, f.ref AS ref, f.status AS status,
                   f.confirmed_on AS confirmed_on
            ORDER BY f.id""")
        return [Fact(**record.data()) for record in records]

    def sources(self):
        records = self._read("""
            MATCH (s:Source)
            RETURN s.id AS id, s.kind AS kind, s.title AS title, s.confidence AS confidence, s.digest AS digest
            ORDER BY s.id""")
        return {r["id"]: {k: r[k] for k in ("kind", "title", "confidence", "digest")} for r in records}

    def areas(self):
        return [r["name"] for r in self._read("MATCH (a:Area) RETURN a.name AS name ORDER BY name")]

    def owner_of(self, area):
        records = self._read("MATCH (p:Person)-[:OWNS]->(:Area {name: $area}) RETURN p.name AS name LIMIT 1",
                             area=area)
        return records[0]["name"] if records else None

    def contradictions(self):
        records = self._read("""
            MATCH (fa:Fact)-[r:CONTRADICTS]->(fb:Fact)
            RETURN fa.id AS a, fb.id AS b, r.found_on AS found_on, r.resolved_on AS resolved_on
            ORDER BY a, b""")
        return [record.data() for record in records]

    def counts(self):
        nodes = self._read("""
            MATCH (n) WHERE n:Person OR n:Area OR n:Source OR n:Fact
            RETURN labels(n)[0] AS kind, count(*) AS total""")
        edges = self._read("""
            MATCH ()-[r:OWNS|ABOUT|FROM|CONTRADICTS|CONFIRMED_BY]->()
            RETURN type(r) AS kind, count(*) AS total""")
        return {record["kind"]: record["total"] for record in [*nodes, *edges]}

    def clear(self):
        self._write("MATCH (n) WHERE n:Person OR n:Area OR n:Source OR n:Fact DETACH DELETE n")

    def close(self):
        self.driver.close()


def open_store(state_dir: Path, memory_only: bool = False) -> GraphStore:
    """Neo4j when NEO4J_URI, NEO4J_USER and NEO4J_PASSWORD are all set; otherwise in memory."""
    uri, user, password = (os.environ.get(name) for name in ("NEO4J_URI", "NEO4J_USER", "NEO4J_PASSWORD"))
    if uri and user and password and not memory_only:
        return Neo4jGraphStore(uri, user, password, database=os.environ.get("NEO4J_DATABASE") or None)
    return InMemoryGraphStore(Path(state_dir) / "graph.json")
