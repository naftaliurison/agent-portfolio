"""The inbox agent: an invented inbox, a gate in front of every action, an audit log.

The model reads freely. Anything that changes the world (archive, label, reply,
calendar entry) goes through Gate.request, which looks up the rung for that
kind of action and then asks, drafts or acts, and writes one audit line.
"""
from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Callable

from core.loop import Limits, Result, Tool, run_loop

from .trust import TrustLadder

DATA = Path(__file__).parent / "data"

SYSTEM = (
    "You handle the inbox and calendar of Dana Whitlock, Platform lead at Meridian Labs. "
    "Read the inbox and calendar, then deal with each message: archive what needs no reply, "
    "label what Dana must handle herself, reply where the answer is already in the calendar, "
    "and add calendar entries that do not clash. Every action passes a gate that may ask Dana, "
    "hold it as a draft, or do it. If Dana declines something, leave it and move on. "
    "Finish with a short summary of what you did and what is waiting for her."
)


class Inbox:
    """The invented world. These methods are the real effects."""

    def __init__(self, data: dict | None = None):
        data = data or json.loads((DATA / "inbox.json").read_text(encoding="utf-8"))
        self.messages = {m["id"]: dict(m, archived=False, labels=[]) for m in data["messages"]}
        self.calendar = [dict(e) for e in data["calendar"]]
        self.sent: list[dict] = []

    def message(self, message_id: str) -> dict:
        if message_id not in self.messages:
            raise ValueError(f"no message with id {message_id}")
        return self.messages[message_id]

    def clash(self, day: str, start: str, end: str) -> dict | None:
        for event in self.calendar:
            if event["day"] == day and start < event["end"] and event["start"] < end:
                return event
        return None


class AuditLog:
    """One JSON line per action, appended to a file and kept in memory."""

    def __init__(self, path: Path | None, clock: Callable[[], datetime]):
        self.path, self.clock, self.entries = path, clock, []

    def write(self, **fields) -> None:
        entry = {"at": self.clock().strftime("%Y-%m-%dT%H:%M:%SZ"), **fields}
        self.entries.append(entry)
        if self.path:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            with self.path.open("a", encoding="utf-8") as handle:
                handle.write(json.dumps(entry) + "\n")


def simulated_clock(start: str = "2026-03-02T09:00:00") -> Callable[[], datetime]:
    """A clock that moves one second per reading, so recorded runs repeat exactly."""
    now = [datetime.fromisoformat(start).replace(tzinfo=timezone.utc)]

    def tick() -> datetime:
        now[0] += timedelta(seconds=1)
        return now[0]

    return tick


class ScriptedApprover:
    """Stands in for the person in unattended runs. Says yes unless told otherwise."""

    def __init__(self, answers: dict[str, bool] | None = None):
        self.answers = answers or {}

    def decide(self, question: str, key: str) -> bool:
        return self.answers.get(key, True)


class ConsoleApprover:
    """Asks the person at the terminal."""

    def decide(self, question: str, key: str) -> bool:
        return input(f"    {question} [y/N] ").strip().lower() in ("y", "yes")


class Gate:
    def __init__(self, trust: TrustLadder, approver, audit: AuditLog,
                 say: Callable[[str], None] = print):
        self.trust, self.approver, self.audit, self.say = trust, approver, audit, say
        self.drafts: list[tuple] = []

    def request(self, kind: str, target: str, summary: str, effect: Callable[[], None]) -> str:
        """Returns the sentence the model is told about what happened."""
        level = self.trust.level(kind)
        if level == "act_alone":
            effect()
            self.say(f"    DONE   {summary}")
            self._log(kind, target, summary, level, "not needed", "done", None)
            return "Done."
        if level == "draft_and_tell":
            self.drafts.append((kind, target, summary, effect))
            self.say(f"    DRAFT  {summary} (held; Dana reviews drafts at the end)")
            self._log(kind, target, summary, level, "pending review", "drafted", None)
            return "Held as a draft. Dana reviews drafts at the end of the run."
        approved = self.approver.decide(f"May I {summary}?", f"{kind}:{target}")
        change = self.trust.record(kind, approved)
        self.say(f"    ASK    May I {summary}? -> {'yes' if approved else 'no'}")
        if approved:
            effect()
        self._log(kind, target, summary, level, "approved" if approved else "declined",
                  "done" if approved else "not done", change)
        return "Dana approved. Done." if approved else "Dana declined. Not done; do not retry."

    def review_drafts(self) -> None:
        """End of run: the person keeps or discards each held draft."""
        drafts, self.drafts = self.drafts, []
        for kind, target, summary, effect in drafts:
            kept = self.approver.decide(f"Keep this draft: {summary}?", f"{kind}:{target}")
            change = self.trust.record(kind, kept)
            if kept:
                effect()
            self.say(f"    {'KEPT   ' if kept else 'DISCARD'} {summary}")
            self._log(kind, target, summary, "draft_and_tell", "kept" if kept else "discarded",
                      "done" if kept else "not done", change)

    def _log(self, kind, target, summary, level, decision, outcome, change) -> None:
        if change:
            self.say(f"           trust: {change}")
        self.audit.write(kind=kind, target=target, summary=summary, level=level,
                         decision=decision, outcome=outcome, trust_change=change)


def build_tools(inbox: Inbox, gate: Gate) -> list[Tool]:
    text = {"type": "string"}

    def list_messages() -> str:
        rows = [f"{m['id']}  {m['from']}  |  {m['subject']}"
                for m in inbox.messages.values() if not m["archived"]]
        return f"{len(rows)} messages\n" + "\n".join(rows)

    def read_message(message_id: str) -> str:
        m = inbox.message(message_id)
        return f"From: {m['from']}\nSubject: {m['subject']}\n\n{m['body']}"

    def list_calendar() -> str:
        rows = [f"{e['day']} {e['start']}-{e['end']}  {e['title']}" for e in inbox.calendar]
        return f"{len(rows)} entries\n" + "\n".join(rows)

    def archive_message(message_id: str) -> str:
        m = inbox.message(message_id)
        return gate.request("archive", message_id, f"archive {message_id} ({m['subject']})",
                            lambda: m.update(archived=True))

    def label_message(message_id: str, label: str) -> str:
        m = inbox.message(message_id)
        return gate.request("label", message_id, f"label {message_id} as '{label}' ({m['subject']})",
                            lambda: m["labels"].append(label))

    def send_reply(message_id: str, body: str) -> str:
        m = inbox.message(message_id)
        return gate.request("send_reply", message_id, f"reply to {message_id} ({m['from']}): \"{body}\"",
                            lambda: inbox.sent.append({"to": m["from"], "re": m["subject"], "body": body}))

    def create_event(title: str, day: str, start: str, end: str) -> str:
        clash = inbox.clash(day, start, end)
        if clash:
            raise ValueError(f"clashes with '{clash['title']}' {clash['start']}-{clash['end']}")
        event = {"id": f"e{len(inbox.calendar) + 1}", "title": title, "day": day, "start": start, "end": end}
        return gate.request("create_event", f"{day} {start}", f"add '{title}' on {day} {start}-{end}",
                            lambda: inbox.calendar.append(event))

    return [
        Tool("list_messages", "List the messages in the inbox.", {}, list_messages),
        Tool("read_message", "Read one message in full.", {"message_id": text}, read_message),
        Tool("list_calendar", "List this week's calendar entries.", {}, list_calendar),
        Tool("archive_message", "Archive a message that needs no reply.", {"message_id": text}, archive_message),
        Tool("label_message", "Put a label on a message.", {"message_id": text, "label": text}, label_message),
        Tool("send_reply", "Reply to a message in Dana's name.", {"message_id": text, "body": text}, send_reply),
        Tool("create_event", "Add a calendar entry. Day is YYYY-MM-DD, times are HH:MM.",
             {"title": text, "day": text, "start": text, "end": text}, create_event),
    ]


def run(model, inbox: Inbox, gate: Gate, limits: Limits, say: Callable[[str], None] = print) -> Result:
    result = run_loop(model, SYSTEM, "Please go through today's inbox.", build_tools(inbox, gate), limits, say)
    return result
