"""The in-thread agent: work in a chat thread, hold the change, apply only on the asker's yes.

The model can look things up and can *propose* one change. It has no tool that
changes the calendar. A proposal becomes a held card, and plain code below
decides what happens to it:

  - yes from the asker, inside the time window -> re-check the world, then apply
  - no from the asker                          -> discard
  - yes or no from anyone else                 -> refused, card stays held
  - nothing before the window closes           -> expired
  - the world changed since the proposal       -> not applied (stale)
"""
from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Callable

from core.loop import Limits, Tool, run_loop

DATA = Path(__file__).parent / "data"
YES = {"yes", "y", "yes please", "go ahead", "approve", "approved", "do it"}
NO = {"no", "n", "no thanks", "cancel", "discard", "stop"}

SYSTEM = (
    "You are the release-calendar assistant in Meridian Labs' team chat. When someone asks you "
    "to move a release, look at the calendar, check candidate dates, and propose exactly one "
    "change. You cannot change the calendar yourself: a proposal is held as a card and applied "
    "only if the person who asked says yes. Then reply in the thread in two or three plain "
    "sentences: what you checked, what you proposed, and that nothing has changed yet."
)


class World:
    """The release calendar. `version` goes up every time a release is changed."""

    def __init__(self, data: dict | None = None):
        data = data or json.loads((DATA / "releases.json").read_text(encoding="utf-8"))
        self.releases = {r["id"]: dict(r) for r in data["releases"]}
        self.freezes = data["freezes"]

    def release(self, release_id: str) -> dict:
        if release_id not in self.releases:
            raise ValueError(f"no release with id {release_id}")
        return self.releases[release_id]

    def problems(self, day: str, moving: str | None = None) -> list[str]:
        """Reasons a release cannot go out on `day`. Empty list means the day is clear."""
        found = []
        if date.fromisoformat(day).weekday() >= 5:
            found.append("it is a weekend")
        for freeze in self.freezes:
            if freeze["from"] <= day <= freeze["to"]:
                found.append(f"release freeze ({freeze['reason']})")
        for other in self.releases.values():
            if other["date"] == day and other["id"] != moving:
                found.append(f"{other['name']} already ships that day")
        return found

    def set_date(self, release_id: str, day: str) -> None:
        release = self.release(release_id)
        release["date"], release["version"] = day, release["version"] + 1


@dataclass
class Card:
    id: str
    asker: str
    release_id: str
    old_date: str
    new_date: str
    reason: str
    seen_version: int  # the release's version when the proposal was made
    expires_at: datetime
    status: str = "held"  # held -> applied | discarded | expired | stale

    def render(self, name: str) -> str:
        return "\n".join([
            f"+-- CARD {self.id} (held, nothing changed yet) " + "-" * 14,
            f"| Move {name} from {self.old_date} to {self.new_date}",
            f"| Why: {self.reason}",
            f"| Only {self.asker} can approve: reply yes or no before {self.expires_at:%H:%M}.",
            "+" + "-" * 58,
        ])


class ThreadAgent:
    def __init__(self, world: World, make_model: Callable[[], object],
                 window: timedelta = timedelta(minutes=10), limits: Limits | None = None,
                 say: Callable[[str], None] = print):
        self.world, self.make_model, self.window, self.say = world, make_model, window, say
        self.limits = limits or Limits(max_turns=8, budget_usd=0.25)
        self.card: Card | None = None
        self.cards: list[Card] = []
        self.transcript: list[str] = []

    def post(self, author: str, text: str, at: datetime) -> list[str]:
        """Someone wrote in the thread. Returns what the agent writes back, if anything."""
        self.transcript.append(f"{author}: {text}")
        replies: list[str] = []
        card = self.card

        if card and card.status == "held" and at > card.expires_at:
            card.status = "expired"
            replies.append(f"Card {card.id} expired at {card.expires_at:%H:%M} without a yes from "
                           f"{card.asker}. Nothing was changed. Ask me again if you still want it.")

        word = text.strip().lower().rstrip(".!")
        if card and card.status == "held" and word in YES | NO:
            if author != card.asker:
                replies.append(f"Sorry {author}, only {card.asker} can answer card {card.id}. It stays held.")
            elif word in NO:
                card.status = "discarded"
                replies.append(f"Discarded card {card.id}. Nothing was changed.")
            else:
                replies.append(self._apply(card))
        elif "@agent" in text.lower():
            replies += self._work(author, at)
        return replies

    def _apply(self, card: Card) -> str:
        """The asker said yes. Look at the world again before touching it."""
        release = self.world.release(card.release_id)
        if release["version"] != card.seen_version:
            why = f"{release['name']} was changed after I proposed this (it is now on {release['date']})"
        else:
            why = "; ".join(self.world.problems(card.new_date, moving=card.release_id))
        if why:
            card.status = "stale"
            return (f"I re-checked before applying and did not apply card {card.id}: {why}. "
                    "I changed nothing. Ask me again and I will look afresh.")
        self.world.set_date(card.release_id, card.new_date)
        card.status = "applied"
        return f"Applied card {card.id}: {release['name']} moved from {card.old_date} to {card.new_date}."

    def _work(self, author: str, at: datetime) -> list[str]:
        text = {"type": "string"}
        made: list[Card] = []

        def list_releases() -> str:
            rows = [f"{r['id']}  {r['name']}  {r['date']}  owner {r['owner']}" for r in self.world.releases.values()]
            freezes = [f"freeze {f['from']} to {f['to']} ({f['reason']})" for f in self.world.freezes]
            return f"{len(rows)} releases\n" + "\n".join(rows + freezes)

        def check_date(release_id: str, day: str) -> str:
            found = self.world.problems(day, moving=release_id)
            return f"{day} is blocked: " + "; ".join(found) if found else f"{day} is clear"

        def propose_date_change(release_id: str, new_date: str, reason: str) -> str:
            if self.card and self.card.status == "held":
                raise ValueError(f"card {self.card.id} is still waiting for an answer")
            release = self.world.release(release_id)
            found = self.world.problems(new_date, moving=release_id)
            if found:
                raise ValueError(f"{new_date} is blocked: " + "; ".join(found))
            card = Card(f"c{len(self.cards) + 1}", author, release_id, release["date"], new_date,
                        reason, release["version"], at + self.window)
            self.card = card
            self.cards.append(card)
            made.append(card)
            return (f"Card {card.id} is held. It is applied only if {author} says yes "
                    f"before {card.expires_at:%H:%M}.")

        tools = [
            Tool("list_releases", "List the releases and freeze windows.", {}, list_releases),
            Tool("check_date", "Check whether a release could move to a day (YYYY-MM-DD).",
                 {"release_id": text, "day": text}, check_date),
            Tool("propose_date_change", "Propose moving a release. Creates a held card; changes nothing.",
                 {"release_id": text, "new_date": text, "reason": text}, propose_date_change),
        ]
        task = (f"Today is {at:%A %Y-%m-%d}. The thread so far:\n" + "\n".join(self.transcript)
                + f"\n\nThe latest message is from {author}.")
        # Show the tool calls as the agent works; the final words go into the thread instead.
        quiet = lambda line: None if line.startswith("  agent:") else self.say("      " + line.strip())
        result = run_loop(self.make_model(), SYSTEM, task, tools, self.limits, quiet)
        replies = [result.text or f"(I stopped without an answer: {result.stop}.)"]
        for card in made:
            replies.append(card.render(self.world.release(card.release_id)["name"]))
        return replies
