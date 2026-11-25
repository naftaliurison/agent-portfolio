"""Run the inbox agent:  python -m inbox_agent  [--fake] [--interactive] [--fresh]"""
from __future__ import annotations

import argparse
import json
from datetime import datetime, timezone
from pathlib import Path

from core.loop import Limits
from core.model import FakeModel, choose_model

from .agent import DATA, AuditLog, ConsoleApprover, Gate, Inbox, ScriptedApprover, run, simulated_clock
from .script import ANSWERS, SCRIPT
from .trust import LEVELS, TrustLadder


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="inbox_agent", description=__doc__)
    parser.add_argument("--fake", action="store_true", help="use the recorded script even if an API key is set")
    parser.add_argument("--interactive", action="store_true", help="you answer the approvals yourself")
    parser.add_argument("--fresh", action="store_true", help="forget saved trust and audit log first")
    parser.add_argument("--from-zero", action="store_true", help="start every kind of action at ask_first")
    parser.add_argument("--state-dir", default=str(Path(__file__).parent / "state"))
    parser.add_argument("--max-turns", type=int, default=12)
    parser.add_argument("--budget", type=float, default=0.50, help="dollar cap for the run")
    args = parser.parse_args(argv)

    state = Path(args.state_dir)
    trust_path, audit_path = state / "trust.json", state / "audit.jsonl"
    if args.fresh or args.from_zero:
        trust_path.unlink(missing_ok=True)
        audit_path.unlink(missing_ok=True)
    seed = json.loads((DATA / "trust_seed.json").read_text(encoding="utf-8"))
    if args.from_zero:
        seed = {kind: {"level": LEVELS[0], "streak": 0, "ceiling": rung["ceiling"]} for kind, rung in seed.items()}

    model = choose_model(SCRIPT, force_fake=args.fake)
    fake = isinstance(model, FakeModel)
    clock = simulated_clock() if fake else (lambda: datetime.now(timezone.utc))
    limits = Limits(args.max_turns, args.budget)
    trust = TrustLadder.load(trust_path, seed)
    audit = AuditLog(audit_path, clock)
    approver = ConsoleApprover() if args.interactive else ScriptedApprover(ANSWERS)
    gate = Gate(trust, approver, audit)
    inbox = Inbox()

    print("Inbox agent - Meridian Labs (invented company, invented data)")
    print(f"Model: {model.label}")
    print(f"Limits: {limits.max_turns} turns, ${limits.budget_usd:.2f}")
    print(f"Approvals: {'you, at the keyboard' if args.interactive else 'a scripted stand-in for Dana'}")
    print("\nTrust ladder before this run")
    print("\n".join(trust.table()))

    print("\nRun")
    result = run(model, inbox, gate, limits)

    print("\nReview of held drafts")
    if not gate.drafts:
        print("    (none)")
    gate.review_drafts()

    print("\nTrust ladder after this run")
    print("\n".join(trust.table()))

    print(f"\nAudit log ({len(audit.entries)} entries this run, appended to state/audit.jsonl)")
    for entry in audit.entries:
        change = f"  [{entry['trust_change']}]" if entry["trust_change"] else ""
        print(f"  {entry['at']}  {entry['kind']:<12} {entry['target']:<16} {entry['level']:<14} "
              f"{entry['decision']:<14} {entry['outcome']}{change}")

    print(f"\nInbox now: {sum(m['archived'] for m in inbox.messages.values())} archived, "
          f"{len(inbox.sent)} replies sent, {len(inbox.calendar)} calendar entries")
    print(result.line(limits))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
