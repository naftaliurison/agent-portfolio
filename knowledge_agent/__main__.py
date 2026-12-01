"""Run the knowledge agent:  python -m knowledge_agent  [demo | tick | answer "<reply>" | status | reset]

  demo    (the default) start from an empty graph, tick, answer each question
          from data/answers.json, then tick again
  tick    one heartbeat; it stops at the first question and saves the paused run
  answer  answer the waiting question, as the person who was asked
  status  what the graph holds now, and the waiting question if there is one
  reset   forget the saved graph and the paused run
"""
from __future__ import annotations

import argparse
import json
from datetime import date
from pathlib import Path

from core.model import FakeModel, choose_model

from .graph_store import open_store
from .ingest import DATA
from .rules import STALE_AFTER_DAYS, evidence
from .script import SCRIPTS

DEMO_TODAY = "2026-12-01"
STATE = Path(__file__).parent / "state"
PAD = " " * 10
HINT = 'Answer it with:  python -m knowledge_agent answer "<reply>"'


def say(tag: str, first: str, *more: str) -> None:
    print(f"[{tag}]".ljust(10) + first)
    for line in more:
        print(PAD + line)


def show(node: str, update: dict) -> None:
    """Print one step of a run as it happens."""
    if node == "ingest":
        entries = update["ingested"]
        unchanged = sum(entry["status"] == "unchanged" for entry in entries)
        for entry in entries:
            if entry["status"] != "unchanged":
                detail = f"{entry['facts']} facts" if entry["facts"] else ""
                if entry["status"] == "changed":
                    detail += f" ({entry['new']} new, {entry['changed']} changed value)"
                detail = "; ".join(part for part in (detail, entry["note"]) if part)
                say("ingest", f"{entry['source']:<14} {entry['status']}: {detail}")
        if unchanged:
            say("ingest", f"{unchanged} of {len(entries)} sources unchanged since the last tick")
    elif node == "find_issues":
        issues = update["issues"]
        say("find", f"{len(issues)} issue(s)" if issues else "no contradictions, unclear values or stale facts")
        for issue in issues:
            print(f"{PAD}{issue['kind']:<15}{issue['subject']} / {issue['attribute']}")
            for claim in issue["claims"]:
                print(f"{PAD}{'':15}{evidence(claim)}")
            if issue["kind"] == "stale":
                print(f"{PAD}{'':15}newest word on it is {issue['age_days']} days old (limit {STALE_AFTER_DAYS})")
            owner = issue["owner"]
            print(f"{PAD}{'':15}-> " + (f"ask {owner}, who owns {issue['subject']}" if owner
                                        else f"nobody owns {issue['subject']}, so there is no one to ask"))
    elif node == "draft_questions":
        count = len(update["queue"])
        say("draft", f"{count} question(s) worded by the model" if count else "nothing to ask")
    elif node == "ask":
        if update.get("refused"):
            say("ask", f"{update['refused']} does not own {update['subject']}; still waiting for {update['to']}")
        else:
            say("ask", f"To {update['to']} (owns {update['subject']}):", f'"{update["question"]}"')
        print(f"{PAD}(paused: the checkpointer has saved the run until {update['to']} answers)")
    elif node == "ask_owner":
        say("reply", f'{update["reply"]["from"]}: "{update["reply"]["text"]}"')
    elif node == "apply_answer":
        change = update["changes"][-1]
        if change["value"] is None:
            say("apply", f"nothing changed ({change['how']}); it will be asked again on the next tick")
            return
        lines = [f"superseded {item}" for item in change["superseded"]]
        lines += [f"{c['source']} confidence {c['was']} -> {c['now']}" for c in change["confidence"]]
        if change["kind"] == "contradiction":
            lines.append("contradiction marked resolved")
        say("apply", f'{change["subject"]} / {change["attribute"]} = "{change["value"]}": confirmed by '
                     f'{change["owner"]} ({change["how"]})', *lines)
    elif node == "report":
        left = [f"{i['subject']} / {i['attribute']} ({i['kind']}, "
                + (f"owner {i['owner']})" if i["owner"] else "no owner)") for i in update["left"]]
        say("report", "still open: " + "; ".join(left) if left else "nothing left open")


def graph_line(counts: dict) -> str:
    order = ["Person", "Area", "Source", "Fact", "OWNS", "ABOUT", "FROM", "CONTRADICTS", "CONFIRMED_BY"]
    nodes = ", ".join(f"{counts.get(k, 0)} {k}" for k in order[:4])
    edges = ", ".join(f"{counts.get(k, 0)} {k}" for k in order[4:])
    return f"Graph now: {nodes}; {edges}"


def play(events) -> dict | None:
    """Print a run to the end. Returns the question it paused on, or None if the tick finished."""
    waiting = None
    for node, update in events:
        show(node, update)
        waiting = update if node == "ask" else None
    return waiting


def finished(agent, args) -> None:
    estimate = " (estimated from text length; no API call)" if args.fake else ""
    print(f"{PAD}{graph_line(agent.store.counts())}")
    print(f"{PAD}model spend this tick: ${agent.state().get('spend', 0.0):.4f}{estimate}")


def demo(agent, args) -> int:
    agent.reset()
    print("Starting from an empty graph.")
    answers = json.loads((DATA / "answers.json").read_text(encoding="utf-8"))
    for number in (1, 2):
        print(f"\n=== Tick {number} ===")
        waiting = play(agent.tick())
        while waiting:
            if args.answers == "ask":
                text = input(f"{PAD}Reply as {waiting['to']} (empty to stop): ").strip()
                reply = {"from": waiting["to"], "text": text} if text else None
            else:
                reply = answers.get(waiting["key"])
            if reply is None:
                print(f"{PAD}No reply for this one, so the run stays paused. {HINT}")
                return 0
            waiting = play(agent.answer(reply["text"], reply["from"]))
        finished(agent, args)
    return 0


def tick(agent, args) -> int:
    waiting = agent.waiting()
    if waiting:
        print(f'A question is still waiting for {waiting["to"]}: "{waiting["question"]}"\n{HINT}')
        return 1
    if play(agent.tick()):
        print(HINT)
    else:
        finished(agent, args)
    return 0


def answer(agent, args) -> int:
    if not args.text:
        print(f"Give the reply as text. {HINT}")
        return 2
    if not agent.waiting():
        print("No question is waiting. Start a heartbeat with:  python -m knowledge_agent tick")
        return 1
    if play(agent.answer(args.text, args.sender)):
        print(HINT)
    else:
        finished(agent, args)
    return 0


def status(agent, args) -> int:
    print("Facts")
    for fact in sorted(agent.store.facts(), key=lambda f: (f.subject, f.attribute, f.source)):
        print(f"  {fact.status:<11} {fact.subject} / {fact.attribute} = \"{fact.value}\"  "
              f"({fact.source}{', ' + fact.ref if fact.ref else ''}; as of {fact.fresh_as_of})")
    print("Sources")
    for source_id, source in agent.store.sources().items():
        print(f"  {source_id:<14} {source['kind'] or '':<14} confidence {source['confidence']}")
    print("Contradictions")
    for edge in agent.store.contradictions():
        state = f"resolved {edge['resolved_on']}" if edge["resolved_on"] else "open"
        print(f"  {edge['a']}  vs  {edge['b']}  (found {edge['found_on']}, {state})")
    print(graph_line(agent.store.counts()))
    waiting = agent.waiting()
    print(f'Waiting for {waiting["to"]}: "{waiting["question"]}"' if waiting else "No question is waiting.")
    return 0


def reset(agent, args) -> int:
    agent.reset()
    print("Forgot the graph and the paused run.")
    return 0


COMMANDS = {"demo": demo, "tick": tick, "answer": answer, "status": status, "reset": reset}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="knowledge_agent", description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("command", nargs="?", default="demo", choices=COMMANDS)
    parser.add_argument("text", nargs="?", help="the reply, for answer")
    parser.add_argument("--as", dest="sender", help="answer as this person (only the owner's answer counts)")
    parser.add_argument("--answers", choices=["auto", "ask"], default="auto",
                        help="demo only: replies from data/answers.json, or typed by you")
    parser.add_argument("--fake", action="store_true", help="use the recorded script even if an API key is set")
    parser.add_argument("--memory", action="store_true", help="use the in-memory graph even if NEO4J_URI is set")
    parser.add_argument("--state-dir", default=str(STATE), help="where the graph and checkpoints are saved")
    args = parser.parse_args(argv)

    try:
        from .tick import KnowledgeAgent, open_checkpointer
    except ModuleNotFoundError as error:
        if not (error.name or "").startswith("langgraph"):
            raise
        print("The knowledge agent needs LangGraph, which is not installed.\n"
              "Install it with:  pip install -r knowledge_agent/requirements.txt")
        return 1

    model = choose_model([], force_fake=args.fake)
    fake = args.fake = isinstance(model, FakeModel)  # from here on: the fake model is in use
    state_dir = Path(args.state_dir)
    store = open_store(state_dir, memory_only=args.memory)
    checkpointer, kept = open_checkpointer(state_dir)
    agent = KnowledgeAgent(
        store, checkpointer,
        make_model=lambda job: choose_model(SCRIPTS.get(job, []), force_fake=fake),
        clock=(lambda: DEMO_TODAY) if fake else (lambda: date.today().isoformat()))

    if args.command in ("demo", "tick", "answer"):
        print("Knowledge agent - Meridian Labs (invented company, invented data)")
        print(f"Model: {model.label}")
        print(f"Graph store: {store.name}")
        print(f"Checkpoints: {kept}")
        print(f"Today: {agent.deps.clock()}{' (fixed in fake mode)' if fake else ''}. "
              f"A fact is stale after {STALE_AFTER_DAYS} days.")
    try:
        return COMMANDS[args.command](agent, args)
    finally:
        agent.close()


if __name__ == "__main__":
    raise SystemExit(main())
