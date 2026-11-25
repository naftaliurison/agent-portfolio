"""The in-thread agent: the held card and every way it can end. Also the recorded samples."""
import unittest
from datetime import datetime
from pathlib import Path

from core.model import FakeModel
from thread_agent.agent import ThreadAgent, World
from thread_agent.scenarios import ASK, SCRIPT

QUIET = lambda line: None  # noqa: E731
WREN, OSEI = "Wren Okafor", "Osei Lund"


def at(clock):
    return datetime.fromisoformat(f"2026-03-02T{clock}:00")


def setup(script=SCRIPT):
    world = World()
    return world, ThreadAgent(world, lambda: FakeModel(script), say=QUIET)


def asked():
    """A thread where Wren has asked and card c1 is held."""
    world, agent = setup()
    agent.post(WREN, ASK, at("10:00"))
    return world, agent


class CardTests(unittest.TestCase):
    def test_asking_creates_a_held_card_and_changes_nothing(self):
        world, agent = setup()
        replies = agent.post(WREN, ASK, at("10:00"))
        self.assertIn("Nothing has changed yet", replies[0])
        self.assertIn("CARD c1 (held", replies[1])
        self.assertEqual((agent.card.status, agent.card.asker, agent.card.new_date), ("held", WREN, "2026-03-11"))
        self.assertEqual(world.release("atlas-2.4")["date"], "2026-03-05")

    def test_the_askers_yes_applies_it(self):
        world, agent = asked()
        replies = agent.post(WREN, "Yes!", at("10:02"))
        self.assertEqual(replies, ["Applied card c1: Atlas 2.4 moved from 2026-03-05 to 2026-03-11."])
        self.assertEqual(world.release("atlas-2.4")["date"], "2026-03-11")
        self.assertEqual(agent.card.status, "applied")

    def test_someone_elses_yes_is_refused_and_the_card_stays_held(self):
        world, agent = asked()
        replies = agent.post(OSEI, "yes", at("10:01"))
        self.assertIn("only Wren Okafor can answer", replies[0])
        self.assertEqual(agent.card.status, "held")
        self.assertEqual(world.release("atlas-2.4")["date"], "2026-03-05")
        agent.post(WREN, "yes", at("10:02"))  # the asker can still approve afterwards
        self.assertEqual(agent.card.status, "applied")

    def test_someone_elses_no_cannot_discard_it_either(self):
        _, agent = asked()
        agent.post(OSEI, "no", at("10:01"))
        self.assertEqual(agent.card.status, "held")

    def test_the_askers_no_discards_it(self):
        world, agent = asked()
        self.assertEqual(agent.post(WREN, "no", at("10:03")), ["Discarded card c1. Nothing was changed."])
        self.assertEqual(world.release("atlas-2.4")["date"], "2026-03-05")
        self.assertEqual(agent.post(WREN, "yes", at("10:04")), [])  # a later yes finds no held card

    def test_a_yes_after_the_window_is_too_late(self):
        world, agent = asked()
        replies = agent.post(WREN, "yes", at("10:11"))
        self.assertIn("expired at 10:10", replies[0])
        self.assertEqual(len(replies), 1)
        self.assertEqual((agent.card.status, world.release("atlas-2.4")["date"]), ("expired", "2026-03-05"))

    def test_a_yes_on_the_last_minute_still_counts(self):
        _, agent = asked()
        agent.post(WREN, "yes", at("10:10"))
        self.assertEqual(agent.card.status, "applied")

    def test_recheck_stops_the_apply_when_the_release_was_changed(self):
        world, agent = asked()
        world.set_date("atlas-2.4", "2026-03-13")  # someone edits the calendar directly
        replies = agent.post(WREN, "yes", at("10:05"))
        self.assertIn("did not apply card c1", replies[0])
        self.assertEqual((agent.card.status, world.release("atlas-2.4")["date"]), ("stale", "2026-03-13"))

    def test_recheck_stops_the_apply_when_the_target_day_was_taken(self):
        world, agent = asked()
        world.set_date("mobile-7.1", "2026-03-11")
        replies = agent.post(WREN, "yes", at("10:05"))
        self.assertIn("Mobile 7.1 already ships that day", replies[0])
        self.assertEqual((agent.card.status, world.release("atlas-2.4")["date"]), ("stale", "2026-03-05"))

    def test_chatter_is_ignored(self):
        _, agent = setup()
        self.assertEqual(agent.post(OSEI, "morning all", at("09:55")), [])
        self.assertEqual(agent.post(OSEI, "yes", at("09:56")), [])  # a yes with no card means nothing
        self.assertIsNone(agent.card)


class ModelLimitsTests(unittest.TestCase):
    def test_the_model_is_given_no_tool_that_changes_the_calendar(self):
        seen = []

        class Spy(FakeModel):
            def complete(self, system, messages, tools):
                seen.append([tool["name"] for tool in tools])
                return super().complete(system, messages, tools)

        world = World()
        ThreadAgent(world, lambda: Spy(SCRIPT), say=QUIET).post(WREN, ASK, at("10:00"))
        self.assertEqual(seen[0], ["list_releases", "check_date", "propose_date_change"])

    def test_a_model_that_tries_to_apply_directly_is_refused(self):
        script = [{"tools": [{"name": "set_date", "input": {"release_id": "atlas-2.4", "day": "2026-03-11"}}]},
                  {"text": "Done, I moved it."}]
        world, agent = setup(script)
        agent.post(WREN, ASK, at("10:00"))
        self.assertEqual(world.release("atlas-2.4"), World().release("atlas-2.4"))
        self.assertIsNone(agent.card)

    def test_it_cannot_propose_a_blocked_day(self):
        script = [{"tools": [{"name": "propose_date_change", "input": {
            "release_id": "atlas-2.4", "new_date": "2026-03-09", "reason": "soonest"}}]}, {"text": "Hm."}]
        _, agent = setup(script)
        agent.post(WREN, ASK, at("10:00"))
        self.assertIsNone(agent.card)

    def test_only_one_card_is_held_at_a_time(self):
        _, agent = asked()
        agent.post(OSEI, "@agent move Atlas 2.4 for me too", at("10:01"))
        self.assertEqual(len(agent.cards), 1)
        self.assertEqual(agent.card.asker, WREN)


class WorldTests(unittest.TestCase):
    def test_day_checks(self):
        world = World()
        self.assertEqual(world.problems("2026-03-11"), [])
        self.assertEqual(world.problems("2026-03-07"), ["it is a weekend"])
        self.assertEqual(world.problems("2026-03-10"), ["release freeze (payments quarter close)"])
        self.assertEqual(world.problems("2026-03-06"), ["Billing export v2 already ships that day"])
        self.assertEqual(world.problems("2026-03-05", moving="atlas-2.4"), [])


class RecordedSampleTests(unittest.TestCase):
    """The committed sample runs must match what the code prints today."""

    def test_samples_match_a_fresh_run(self):
        from scripts.record_samples import ROOT, record

        for name, fresh in record().items():
            with self.subTest(sample=name):
                saved = Path(ROOT, "samples", name).read_text(encoding="utf-8")
                self.assertEqual(saved, fresh, f"samples/{name} is out of date: run scripts/record_samples.py")


if __name__ == "__main__":
    unittest.main()
