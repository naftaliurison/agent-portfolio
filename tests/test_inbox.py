"""The inbox agent: trust ladder, gate, audit log, and one full scripted run."""
import json
import tempfile
import unittest
from pathlib import Path

from core.loop import Limits
from core.model import FakeModel
from inbox_agent.agent import DATA, AuditLog, Gate, Inbox, ScriptedApprover, build_tools, run, simulated_clock
from inbox_agent.script import ANSWERS, SCRIPT
from inbox_agent.trust import TrustLadder

QUIET = lambda line: None  # noqa: E731
SEED = json.loads((DATA / "trust_seed.json").read_text(encoding="utf-8"))


def rung(level, streak=0, ceiling="act_alone"):
    return {"level": level, "streak": streak, "ceiling": ceiling}


def setup(rungs, answers=None):
    """Returns (inbox, gate, tools by name) wired to a scripted person."""
    trust = TrustLadder(json.loads(json.dumps(rungs)))
    gate = Gate(trust, ScriptedApprover(answers), AuditLog(None, simulated_clock()), QUIET)
    inbox = Inbox()
    return inbox, gate, {tool.name: tool.handler for tool in build_tools(inbox, gate)}


class LadderTests(unittest.TestCase):
    def test_three_clean_approvals_climb_one_rung(self):
        trust = TrustLadder({"archive": rung("ask_first")})
        self.assertIsNone(trust.record("archive", True))
        self.assertIsNone(trust.record("archive", True))
        self.assertEqual(trust.record("archive", True), "archive promoted to draft_and_tell")
        self.assertEqual(trust.rungs["archive"], rung("draft_and_tell"))

    def test_one_rejection_drops_a_rung_and_resets_the_streak(self):
        trust = TrustLadder({"label": rung("draft_and_tell", streak=2)})
        self.assertEqual(trust.record("label", False), "label demoted to ask_first")
        self.assertEqual(trust.rungs["label"], rung("ask_first"))

    def test_a_rejection_on_the_bottom_rung_only_resets_the_streak(self):
        trust = TrustLadder({"send_reply": rung("ask_first", streak=2)})
        self.assertIsNone(trust.record("send_reply", False))
        self.assertEqual(trust.rungs["send_reply"]["streak"], 0)

    def test_never_climbs_past_the_ceiling(self):
        trust = TrustLadder({"send_reply": rung("draft_and_tell", ceiling="draft_and_tell")})
        for _ in range(10):
            trust.record("send_reply", True)
        self.assertEqual(trust.level("send_reply"), "draft_and_tell")

    def test_trust_survives_between_runs(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "trust.json"
            TrustLadder.load(path, {"archive": rung("ask_first")}).record("archive", True)
            self.assertEqual(TrustLadder.load(path, {}).rungs["archive"]["streak"], 1)


class GateTests(unittest.TestCase):
    def test_ask_first_does_it_only_after_a_yes(self):
        inbox, gate, tools = setup({"archive": rung("ask_first")})
        self.assertEqual(tools["archive_message"](message_id="m1"), "Dana approved. Done.")
        self.assertTrue(inbox.messages["m1"]["archived"])
        self.assertEqual(gate.audit.entries[0]["decision"], "approved")

    def test_ask_first_does_nothing_after_a_no(self):
        inbox, gate, tools = setup({"send_reply": rung("ask_first")}, {"send_reply:m6": False})
        reply = tools["send_reply"](message_id="m6", body="No thanks.")
        self.assertIn("declined", reply)
        self.assertEqual(inbox.sent, [])
        self.assertEqual(gate.audit.entries[0]["outcome"], "not done")

    def test_draft_and_tell_holds_the_action_until_the_review(self):
        inbox, gate, tools = setup({"label": rung("draft_and_tell")})
        tools["label_message"](message_id="m5", label="needs-sign-off")
        self.assertEqual(inbox.messages["m5"]["labels"], [])  # held, not applied
        gate.review_drafts()
        self.assertEqual(inbox.messages["m5"]["labels"], ["needs-sign-off"])
        self.assertEqual([e["outcome"] for e in gate.audit.entries], ["drafted", "done"])

    def test_a_discarded_draft_is_never_applied_and_costs_a_rung(self):
        inbox, gate, tools = setup({"label": rung("draft_and_tell", streak=2)}, {"label:m5": False})
        tools["label_message"](message_id="m5", label="urgent")
        gate.review_drafts()
        self.assertEqual(inbox.messages["m5"]["labels"], [])
        self.assertEqual(gate.trust.level("label"), "ask_first")
        self.assertEqual(gate.audit.entries[-1]["trust_change"], "label demoted to ask_first")

    def test_act_alone_does_it_at_once_and_still_logs_it(self):
        inbox, gate, tools = setup({"archive": rung("act_alone")})
        self.assertEqual(tools["archive_message"](message_id="m2"), "Done.")
        self.assertTrue(inbox.messages["m2"]["archived"])
        entry = gate.audit.entries[0]
        self.assertEqual((entry["level"], entry["decision"], entry["outcome"]), ("act_alone", "not needed", "done"))

    def test_a_calendar_clash_is_refused_before_anyone_is_asked(self):
        inbox, gate, tools = setup({"create_event": rung("ask_first")})
        with self.assertRaisesRegex(ValueError, "clashes with 'Platform planning'"):
            tools["create_event"](title="Sync", day="2026-03-04", start="10:30", end="11:15")
        self.assertEqual(gate.audit.entries, [])
        self.assertEqual(len(inbox.calendar), 3)

    def test_reading_needs_no_approval_and_leaves_no_audit_line(self):
        _, gate, tools = setup(SEED)
        self.assertTrue(tools["list_messages"]().startswith("6 messages"))
        self.assertIn("Incident review", tools["read_message"](message_id="m3"))
        self.assertEqual(gate.audit.entries, [])


class FullRunTests(unittest.TestCase):
    def test_the_scripted_run_end_to_end(self):
        with tempfile.TemporaryDirectory() as tmp:
            audit_path = Path(tmp) / "audit.jsonl"
            trust = TrustLadder.load(Path(tmp) / "trust.json", SEED)
            gate = Gate(trust, ScriptedApprover(ANSWERS), AuditLog(audit_path, simulated_clock()), QUIET)
            inbox = Inbox()
            result = run(FakeModel(SCRIPT), inbox, gate, Limits(), QUIET)
            gate.review_drafts()

            self.assertEqual((result.stop, result.turns), ("done", 8))
            self.assertLess(result.cost_usd, 0.50)
            self.assertEqual([m for m, v in inbox.messages.items() if v["archived"]], ["m1", "m2"])
            self.assertEqual([s["re"] for s in inbox.sent],
                             ["Incident review Thursday - still 14:00?", "Data platform sync this week"])
            self.assertEqual(inbox.calendar[-1]["start"], "11:00")
            self.assertEqual({k: v["level"] for k, v in trust.rungs.items()}, {
                "archive": "act_alone", "label": "act_alone",
                "send_reply": "ask_first", "create_event": "draft_and_tell"})

            # Every action left a line in the audit file: 7 requests plus 1 draft review.
            lines = [json.loads(line) for line in audit_path.read_text(encoding="utf-8").splitlines()]
            self.assertEqual(len(lines), 8)
            self.assertEqual(lines[0]["at"], "2026-03-02T09:00:01Z")
            self.assertEqual({line["kind"] for line in lines}, set(SEED))

    def test_the_turn_cap_cuts_the_same_run_short(self):
        _, gate, _ = setup(SEED, ANSWERS)
        result = run(FakeModel(SCRIPT), Inbox(), gate, Limits(max_turns=2), QUIET)
        self.assertEqual((result.stop, result.turns), ("max_turns", 2))


if __name__ == "__main__":
    unittest.main()
