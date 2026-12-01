"""The rules. Plain code, no model: what counts as a problem, and what an owner's reply changes.

  contradiction  two or more sources give different values for the same subject and attribute
  unclear        the only value anyone gives is a placeholder such as "TBD"
  stale          one value, but the newest source or confirmation is older than STALE_AFTER_DAYS

A reply that names exactly one of the known values confirms it. A reply that
names none is taken as a new value from the owner. A reply that names several,
or says the owner is not sure, changes nothing and the issue is asked again on
the next tick.
"""
from __future__ import annotations

import re
from collections import defaultdict
from datetime import date

from .graph_store import Fact, GraphStore, slug

STALE_AFTER_DAYS = 180
UNCLEAR_VALUES = {"tbd", "tba", "unknown", "?", "n/a"}
UNSURE = ("not sure", "don't know", "do not know", "no idea", "ask someone else")
CONFIDENCE_DROP = 0.2
ANSWERS = "answers"  # the Source id for values an owner gives that no document had


def norm(text: str) -> str:
    return " ".join(text.lower().split())


def evidence(claim: dict) -> str:
    ref = f" ({claim['ref']})" if claim["ref"] else ""
    return f'{claim["source"]}{ref} says "{claim["value"]}" ({claim["observed_at"]})'


def find_issues(facts: list[Fact], today: str) -> list[dict]:
    """At most one issue per subject and attribute. Superseded facts are history and never count."""
    groups: dict[tuple[str, str], list[Fact]] = defaultdict(list)
    for fact in facts:
        if fact.status != "superseded":
            groups[(fact.subject, fact.attribute)].append(fact)

    issues = []
    for (subject, attribute), group in sorted(groups.items()):
        values = {norm(fact.value) for fact in group}
        newest = max(fact.fresh_as_of for fact in group)
        age = (date.fromisoformat(today) - date.fromisoformat(newest)).days
        if len(values) > 1:
            kind = "contradiction"
        elif values <= UNCLEAR_VALUES:
            kind = "unclear"
        elif age > STALE_AFTER_DAYS:
            kind = "stale"
        else:
            continue
        issues.append({
            "key": f"{slug(subject)}/{slug(attribute)}", "kind": kind, "subject": subject,
            "attribute": attribute, "age_days": age,
            "claims": [{"fact": f.id, "value": f.value, "source": f.source, "ref": f.ref,
                        "observed_at": f.observed_at} for f in group],
        })
    return issues


def read_reply(text: str, claims: list[dict]) -> tuple[str | None, str]:
    """Returns (value, how it was read). A value of None means the reply settles nothing."""
    said = norm(text)
    if not said:
        return None, "the reply was empty"
    if any(phrase in said for phrase in UNSURE):
        return None, "the owner was not sure"
    values = list(dict.fromkeys(claim["value"] for claim in claims))
    named = [v for v in values if re.search(rf"(?<!\w){re.escape(norm(v))}(?!\w)", said)]
    if len(named) > 1:
        return None, "the reply names more than one value"
    if named:
        return named[0], "names a value a source already had"
    new = re.split(r"[.;]\s|\n", text.strip())[0].strip(" .;")
    return (new, "a new value from the owner") if new else (None, "the reply gave no value")


def lowered(confidence: float) -> float:
    return round(max(0.0, confidence - CONFIDENCE_DROP), 2)


def settle(store: GraphStore, issue: dict, owner: str, reply: str, today: str) -> dict:
    """Write what the owner's reply means into the graph. Returns a record of what changed."""
    value, how = read_reply(reply, issue["claims"])
    change = {"key": issue["key"], "kind": issue["kind"], "subject": issue["subject"],
              "attribute": issue["attribute"], "owner": owner, "value": value, "how": how,
              "superseded": [], "confidence": []}
    if value is None:
        return change

    winners = [c for c in issue["claims"] if norm(c["value"]) == norm(value)]
    losers = [c for c in issue["claims"] if norm(c["value"]) != norm(value)]
    if not winners:
        fact = Fact(issue["subject"], issue["attribute"], value, ANSWERS, today, ref=owner)
        store.add_fact(fact)
        store.add_source(ANSWERS, "answer", "Answers from area owners")
        winners = [{"fact": fact.id}]
    for claim in winners:
        store.confirm(claim["fact"], owner, today, reply)

    confidence = {sid: s["confidence"] for sid, s in store.sources().items()}
    for claim in losers:
        store.supersede(claim["fact"])
        change["superseded"].append(f'{claim["source"]} "{claim["value"]}"')
    for source in dict.fromkeys(claim["source"] for claim in losers):
        store.set_confidence(source, lowered(confidence[source]))
        change["confidence"].append({"source": source, "was": confidence[source], "now": lowered(confidence[source])})
    if issue["kind"] == "contradiction":
        store.resolve_contradictions(issue["subject"], issue["attribute"], today)
    store.save()
    return change
