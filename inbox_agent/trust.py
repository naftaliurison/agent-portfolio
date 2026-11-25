"""The trust ladder: how much the agent may do on its own, per kind of action.

Three rungs, lowest first:

  ask_first       Nothing happens until the person says yes.
  draft_and_tell  The action is prepared and held. The person is told, and at
                  the end of the run keeps or discards each draft.
  act_alone       The action is done at once and only written to the audit log.

A kind of action climbs one rung after PROMOTE_AFTER clean approvals in a row.
One rejection drops it one rung and resets the streak. Each kind also has a
ceiling it can never climb past (replies never go out unseen, for example).
"""
from __future__ import annotations

import json
from pathlib import Path

LEVELS = ["ask_first", "draft_and_tell", "act_alone"]
PROMOTE_AFTER = 3


class TrustLadder:
    def __init__(self, rungs: dict, path: Path | None = None):
        self.rungs = rungs  # {kind: {"level", "streak", "ceiling"}}
        self.path = path

    @classmethod
    def load(cls, path: Path, seed: dict) -> "TrustLadder":
        if path.exists():
            return cls(json.loads(path.read_text(encoding="utf-8")), path)
        return cls(json.loads(json.dumps(seed)), path)

    def level(self, kind: str) -> str:
        return self.rungs[kind]["level"]

    def record(self, kind: str, clean: bool) -> str | None:
        """Count one approval or rejection. Returns a note if the rung changed."""
        rung = self.rungs[kind]
        here = LEVELS.index(rung["level"])
        note = None
        if not clean:
            rung["streak"] = 0
            if here > 0:
                rung["level"] = LEVELS[here - 1]
                note = f"{kind} demoted to {rung['level']}"
        else:
            rung["streak"] += 1
            if rung["streak"] >= PROMOTE_AFTER and here < LEVELS.index(rung["ceiling"]):
                rung["level"] = LEVELS[here + 1]
                rung["streak"] = 0
                note = f"{kind} promoted to {rung['level']}"
        self.save()
        return note

    def save(self) -> None:
        if self.path:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            self.path.write_text(json.dumps(self.rungs, indent=2) + "\n", encoding="utf-8")

    def table(self) -> list[str]:
        return [f"  {kind:<13} {rung['level']:<15} streak {rung['streak']}  (ceiling {rung['ceiling']})"
                for kind, rung in self.rungs.items()]
