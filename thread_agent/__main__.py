"""Run the in-thread agent:  python -m thread_agent  [--scenario yes|no|expired|stale|all] [--interactive]"""
from __future__ import annotations

import argparse
from datetime import datetime

from core.model import choose_model

from .agent import ThreadAgent, World
from .scenarios import SCENARIOS, SCRIPT

DAY = "2026-03-02"


def show(at: datetime, author: str, text: str) -> None:
    first, *rest = text.splitlines()
    print(f"[{at:%H:%M}] {author}: {first}")
    for line in rest:
        print(f"        {line}")


def play(name: str, fake: bool) -> None:
    scenario = SCENARIOS[name]
    world = World()
    agent = ThreadAgent(world, lambda: choose_model(SCRIPT, force_fake=fake))
    print(f"\n=== Scenario '{name}': {scenario['title']} ===")
    for clock, author, text in scenario["events"]:
        at = datetime.fromisoformat(f"{DAY}T{clock}:00")
        if author == "WORLD":
            release_id, new_date, description = text
            world.set_date(release_id, new_date)
            print(f"[{at:%H:%M}] (outside the thread) {description}")
            continue
        show(at, author, text)
        for reply in agent.post(author, text, at):
            show(at, "agent", reply)
    finish(world, agent)


def finish(world: World, agent: ThreadAgent) -> None:
    atlas = world.release("atlas-2.4")
    cards = ", ".join(f"{card.id} {card.status}" for card in agent.cards) or "none"
    print(f"Result: Atlas 2.4 is on {atlas['date']} (changed {atlas['version'] - 1} time(s)). Cards: {cards}.")


def interactive(fake: bool) -> None:
    world = World()
    agent = ThreadAgent(world, lambda: choose_model(SCRIPT, force_fake=fake))
    print("Type lines as  Name: message  (mention @agent to ask it something). Empty line to quit.")
    while True:
        line = input("> ").strip()
        if not line:
            break
        author, _, text = line.partition(":")
        now = datetime.now()
        for reply in agent.post(author.strip(), text.strip(), now):
            show(now, "agent", reply)
    finish(world, agent)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="thread_agent", description=__doc__)
    parser.add_argument("--scenario", choices=[*SCENARIOS, "all"], default="yes")
    parser.add_argument("--interactive", action="store_true", help="type the thread yourself")
    parser.add_argument("--fake", action="store_true", help="use the recorded script even if an API key is set")
    args = parser.parse_args(argv)

    model = choose_model(SCRIPT, force_fake=args.fake)
    print("In-thread agent - Meridian Labs (invented company, invented data)")
    print(f"Model: {model.label}")
    print("Limits per request: 8 turns, $0.25. A card waits 10 minutes for the asker's yes.")
    if args.interactive:
        interactive(args.fake)
    else:
        for name in (SCENARIOS if args.scenario == "all" else [args.scenario]):
            play(name, args.fake)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
