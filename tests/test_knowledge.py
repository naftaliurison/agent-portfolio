"""The knowledge agent: graph store, rules, ingest, the LangGraph tick, a pause across a restart, the sample.

The store, rule and ingest tests need only the standard library. The tick tests
need LangGraph and are skipped without it. The Neo4j tests run only when
NEO4J_URI, NEO4J_USER and NEO4J_PASSWORD are set.
"""
import contextlib
import importlib.util
import io
import json
import os
import shutil
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

from core.model import FakeModel
from knowledge_agent.graph_store import Fact, InMemoryGraphStore, Neo4jGraphStore
from knowledge_agent.ingest import DATA, ingest_sources
from knowledge_agent.rules import find_issues, read_reply, settle
from knowledge_agent.script import SCRIPTS


def installed(module: str) -> bool:
    try:
        return importlib.util.find_spec(module) is not None
    except ModuleNotFoundError:
        return False


HAVE_LANGGRAPH = installed("langgraph")
NO_LANGGRAPH = "LangGraph is not installed. To run these: pip install -r knowledge_agent/requirements.txt"
HAVE_SQLITE_SAVER = installed("langgraph.checkpoint.sqlite")
NO_SQLITE_SAVER = ("needs LangGraph and its SQLite checkpointer. To run these: "
                   "pip install -r knowledge_agent/requirements.txt")
HAVE_NEO4J = installed("neo4j") and all(os.environ.get(k) for k in ("NEO4J_URI", "NEO4J_USER", "NEO4J_PASSWORD"))
NO_NEO4J = ("needs a Neo4j server: set NEO4J_URI, NEO4J_USER and NEO4J_PASSWORD and pip install neo4j "
            "(the tests delete every Person, Area, Source and Fact node in that database)")

TODAY = "2026-12-01"
WREN, DANA, OSEI = "Wren Okafor", "Dana Whitlock", "Osei Lund"
RATE_LIMIT, ROTATION = "atlas-api/rate-limit", "platform-on-call/rotation"


def fake_models(job):
    return FakeModel(SCRIPTS.get(job, []))


def by_id(store):
    return {fact.id: fact for fact in store.facts()}


# ---- the graph store: one contract, two stores ----------------------------------------------

class StoreContract:
    """The same checks for both stores. Each subclass sets self.store in setUp."""

    def test_add_fact_says_new_same_or_changed(self):
        fact = Fact("Atlas API", "rate limit", "500", "handbook", "2026-02-10")
        self.assertEqual(self.store.add_fact(fact), "new")
        self.assertEqual(self.store.add_fact(fact), "same")
        self.store.confirm(fact.id, WREN, TODAY, "yes, 500")
        self.assertEqual(self.store.add_fact(fact), "same")
        self.assertEqual(self.store.facts()[0].status, "confirmed")  # the same value keeps its confirmation
        self.assertEqual(self.store.add_fact(Fact("Atlas API", "rate limit", "600", "handbook", "2026-03-01")),
                         "changed")
        [now] = self.store.facts()
        self.assertEqual((now.value, now.status, now.confirmed_on, now.observed_at),
                         ("600", "open", "", "2026-03-01"))  # a changed value is open again

    def test_facts_hang_off_their_area_and_source(self):
        self.store.add_fact(Fact("Atlas API", "rate limit", "1000", "tickets", "2026-10-14", ref="MER-311"))
        self.store.add_source("tickets", "ticket export", "Closed tickets", "abc")
        self.assertEqual(self.store.facts(), [Fact("Atlas API", "rate limit", "1000", "tickets", "2026-10-14",
                                                   ref="MER-311")])
        self.assertEqual(self.store.areas(), ["Atlas API"])
        self.assertEqual(self.store.sources(), {"tickets": {"kind": "ticket export", "title": "Closed tickets",
                                                            "confidence": 0.8, "digest": "abc"}})
        counts = self.store.counts()
        self.assertEqual((counts["Fact"], counts["Area"], counts["Source"], counts["ABOUT"], counts["FROM"]),
                         (1, 1, 1, 1, 1))

    def test_ownership(self):
        self.store.add_person(WREN, "Atlas tech lead")
        self.store.set_owner("Atlas API", WREN)
        self.assertEqual(self.store.owner_of("Atlas API"), WREN)
        self.assertIsNone(self.store.owner_of("Office Wi-Fi"))
        self.store.set_owner("Atlas API", DANA)  # a new owner replaces the old one
        self.assertEqual(self.store.owner_of("Atlas API"), DANA)
        self.assertEqual(self.store.counts()["OWNS"], 1)

    def test_contradictions_are_linked_once_and_resolved(self):
        a = Fact("Atlas API", "rate limit", "500", "handbook", "2026-02-10")
        b = Fact("Atlas API", "rate limit", "1000", "tickets", "2026-10-14")
        self.store.add_fact(a)
        self.store.add_fact(b)
        self.store.link_contradiction(b.id, a.id, TODAY)
        self.store.link_contradiction(a.id, b.id, TODAY)  # either order is the same edge
        self.assertEqual(self.store.contradictions(),
                         [{"a": a.id, "b": b.id, "found_on": TODAY, "resolved_on": ""}])
        self.store.resolve_contradictions("Atlas API", "rate limit", "2026-12-02")
        self.assertEqual(self.store.contradictions()[0]["resolved_on"], "2026-12-02")

    def test_confirm_supersede_and_confidence(self):
        a = Fact("Atlas API", "rate limit", "500", "handbook", "2026-02-10")
        self.store.add_fact(a)
        self.store.confirm(a.id, WREN, TODAY, "500 is right")
        self.assertEqual((by_id(self.store)[a.id].status, by_id(self.store)[a.id].confirmed_on), ("confirmed", TODAY))
        self.assertEqual(self.store.counts()["CONFIRMED_BY"], 1)
        self.store.supersede(a.id)
        self.store.set_confidence("handbook", 0.6)
        self.assertEqual(by_id(self.store)[a.id].status, "superseded")
        self.assertEqual(self.store.sources()["handbook"]["confidence"], 0.6)

    def test_clear(self):
        self.store.add_fact(Fact("Atlas API", "rate limit", "500", "handbook", "2026-02-10"))
        self.store.clear()
        self.assertEqual((self.store.facts(), self.store.counts()), ([], {}))


class InMemoryStoreTests(StoreContract, unittest.TestCase):
    def setUp(self):
        self.store = InMemoryGraphStore()

    def test_json_save_and_load_round_trip(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "graph.json"
            store = InMemoryGraphStore(path)
            ingest_sources(store, DATA, fake_models)
            settle(store, find_issues(store.facts(), TODAY)[0], WREN, "1000 requests per minute", TODAY)
            loaded = InMemoryGraphStore(path)
            self.assertEqual((loaded.nodes, loaded.edges), (store.nodes, store.edges))
            self.assertEqual(loaded.facts(), store.facts())
            self.assertEqual(loaded.counts(), store.counts())
            self.assertEqual(loaded.owner_of("Atlas API"), WREN)
            self.assertEqual(json.loads(path.read_text(encoding="utf-8"))["nodes"][0]["label"], "Area")


@unittest.skipUnless(HAVE_NEO4J, NO_NEO4J)
class Neo4jStoreTests(StoreContract, unittest.TestCase):
    def setUp(self):
        self.store = Neo4jGraphStore(os.environ["NEO4J_URI"], os.environ["NEO4J_USER"], os.environ["NEO4J_PASSWORD"],
                                     database=os.environ.get("NEO4J_DATABASE") or None)
        self.store.clear()

    def tearDown(self):
        self.store.clear()
        self.store.close()


class Neo4jQueryTests(unittest.TestCase):
    """A stub stands in for the driver, so this checks our side only: values travel as parameters."""

    def test_no_value_is_ever_written_into_the_cypher_text(self):
        calls = []

        def execute_query(query, parameters=None, routing_="w", database_=None):
            calls.append((query, parameters or {}))
            return SimpleNamespace(records=[{"outcome": "new"}] if "AS outcome" in query else [])

        store = Neo4jGraphStore(driver=SimpleNamespace(execute_query=execute_query, close=lambda: None))
        evil = "x'}) DETACH DELETE n //"
        store.add_person(evil, evil)
        store.set_owner(evil, evil)
        store.add_source(evil, evil, evil, evil)
        self.assertEqual(store.add_fact(Fact(evil, evil, evil, evil, "2026-02-10", ref=evil)), "new")
        store.link_contradiction(evil, evil + "2", evil)
        store.resolve_contradictions(evil, evil, evil)
        store.confirm(evil, evil, evil, evil)
        store.supersede(evil)
        store.set_confidence(evil, 0.5)
        store.owner_of(evil)

        self.assertEqual(len(calls), 4 + 10)  # four constraints, then one query per call above
        for query, parameters in calls:
            self.assertNotIn(evil, query)
        for query, parameters in calls[4:]:
            self.assertIn(evil, parameters.values(), query)
        self.assertTrue(all("MERGE" in query for query, _ in calls[4:9]))


# ---- the rules ---------------------------------------------------------------------------

def fact(value, source, observed_at="2026-11-01", subject="Atlas API", attribute="rate limit", **more):
    return Fact(subject, attribute, value, source, observed_at, **more)


class RuleTests(unittest.TestCase):
    def kinds(self, facts):
        return {(issue["subject"], issue["attribute"]): issue["kind"] for issue in find_issues(facts, TODAY)}

    def test_different_values_from_different_sources_are_a_contradiction(self):
        self.assertEqual(self.kinds([fact("500", "handbook"), fact("1000", "tickets")]),
                         {("Atlas API", "rate limit"): "contradiction"})

    def test_agreeing_sources_are_not_a_problem_even_with_different_case_or_spacing(self):
        self.assertEqual(self.kinds([fact("Daily at 02:00", "handbook"), fact("daily  at 02:00", "tickets")]), {})

    def test_superseded_facts_are_history(self):
        self.assertEqual(self.kinds([fact("500", "handbook", status="superseded"), fact("1000", "tickets")]), {})

    def test_old_facts_are_stale_unless_a_newer_source_or_a_confirmation_backs_them(self):
        stale = {("Atlas API", "rate limit"): "stale"}
        self.assertEqual(self.kinds([fact("weekly", "handbook", "2026-06-04")]), {})  # 180 days old: still fine
        self.assertEqual(self.kinds([fact("weekly", "handbook", "2026-06-03")]), stale)
        self.assertEqual(self.kinds([fact("weekly", "handbook", "2026-02-10"),
                                     fact("weekly", "chat", "2026-11-18")]), {})
        self.assertEqual(self.kinds([fact("weekly", "handbook", "2026-02-10", confirmed_on="2026-11-30")]), {})

    def test_a_placeholder_is_unclear(self):
        self.assertEqual(self.kinds([fact("TBD", "handbook")]), {("Atlas API", "rate limit"): "unclear"})

    def test_reading_a_reply(self):
        claims = [{"value": "500 requests per minute"}, {"value": "1000 requests per minute"}]
        self.assertEqual(read_reply("1000 requests per minute. The handbook is old.", claims)[0],
                         "1000 requests per minute")
        self.assertEqual(read_reply("750 requests per minute; we raised it again.", claims),
                         ("750 requests per minute", "a new value from the owner"))
        self.assertIsNone(read_reply("Either 500 requests per minute or 1000 requests per minute", claims)[0])
        self.assertIsNone(read_reply("Not sure, ask someone else", claims)[0])
        self.assertIsNone(read_reply("   ", claims)[0])

    def test_a_value_is_matched_as_a_whole_not_inside_another(self):
        claims = [{"value": "10 seconds"}, {"value": "110 seconds"}]
        self.assertEqual(read_reply("It is 110 seconds", claims)[0], "110 seconds")

    def settled(self, reply):
        store = InMemoryGraphStore()
        for f in (fact("500", "handbook"), fact("1000", "tickets")):
            store.add_fact(f)
        [issue] = find_issues(store.facts(), TODAY)
        store.link_contradiction(*[claim["fact"] for claim in issue["claims"]], TODAY)
        return store, settle(store, issue, WREN, reply, TODAY)

    def test_settling_confirms_the_winner_and_marks_the_loser(self):
        store, change = self.settled("1000, the ticket is right")
        facts = by_id(store)
        self.assertEqual(facts["tickets/atlas-api/rate-limit"].status, "confirmed")
        self.assertEqual(facts["handbook/atlas-api/rate-limit"].status, "superseded")
        self.assertEqual(store.sources()["handbook"]["confidence"], 0.6)
        self.assertEqual(store.sources()["tickets"]["confidence"], 0.8)
        self.assertEqual(store.contradictions()[0]["resolved_on"], TODAY)
        self.assertEqual(change["confidence"], [{"source": "handbook", "was": 0.8, "now": 0.6}])
        self.assertEqual(find_issues(store.facts(), TODAY), [])

    def test_a_new_value_from_the_owner_beats_every_source(self):
        store, change = self.settled("750. We raised it last week.")
        facts = by_id(store)
        self.assertEqual((facts["answers/atlas-api/rate-limit"].value, facts["answers/atlas-api/rate-limit"].status),
                         ("750", "confirmed"))
        self.assertEqual({f.status for i, f in facts.items() if not i.startswith("answers/")}, {"superseded"})
        self.assertEqual(find_issues(store.facts(), TODAY), [])

    def test_an_unsure_reply_changes_nothing(self):
        store, change = self.settled("no idea")
        self.assertIsNone(change["value"])
        self.assertEqual({f.status for f in store.facts()}, {"open"})
        self.assertEqual(store.contradictions()[0]["resolved_on"], "")


# ---- ingest --------------------------------------------------------------------------------

class IngestTests(unittest.TestCase):
    def test_reads_every_source_into_the_graph(self):
        store = InMemoryGraphStore()
        report, spend = ingest_sources(store, DATA, fake_models)
        self.assertEqual([(r["source"], r["status"], r["facts"]) for r in report],
                         [("org-chart", "new", 0), ("handbook", "new", 4), ("tickets", "new", 2),
                          ("chat-platform", "new", 2)])
        self.assertIn("1 refused (unknown area 'Billing pipeline')", report[3]["note"])
        self.assertGreater(spend, 0)
        self.assertEqual(store.owner_of("Atlas API"), WREN)
        self.assertEqual(store.counts()["Fact"], 8)
        self.assertEqual(by_id(store)["chat-platform/mobile-app/minimum-ios-version"].ref, "Tamsin Reyes")

    def test_unchanged_sources_are_skipped_and_the_model_is_not_called_again(self):
        store = InMemoryGraphStore()
        ingest_sources(store, DATA, fake_models)

        def no_model(job):
            raise AssertionError(f"the model was called for {job}")

        report, spend = ingest_sources(store, DATA, no_model)
        self.assertEqual({r["status"] for r in report}, {"unchanged"})
        self.assertEqual(spend, 0)

    def test_an_edited_source_reopens_the_fact_it_changed(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp, "data")
            shutil.copytree(DATA, folder)
            store = InMemoryGraphStore()
            ingest_sources(store, folder, fake_models)
            store.confirm("handbook/platform-on-call/rotation", DANA, TODAY, "still weekly")
            page = folder / "handbook.md"
            page.write_text(page.read_text(encoding="utf-8").replace("| weekly", "| fortnightly"), encoding="utf-8")
            report, _ = ingest_sources(store, folder, fake_models)
            self.assertEqual((report[1]["status"], report[1]["changed"]), ("changed", 1))
            rotation = by_id(store)["handbook/platform-on-call/rotation"]
            self.assertEqual((rotation.value, rotation.status), ("fortnightly", "open"))

    def test_a_chat_read_that_stops_early_is_read_again_next_tick(self):
        class Broken:
            priced_as = "claude-opus-5-5"

            def complete(self, *args):
                raise ConnectionError("no network")

        store = InMemoryGraphStore()
        report, _ = ingest_sources(store, DATA, lambda job: Broken())
        self.assertIn("stopped early (model_error)", report[3]["note"])
        report, _ = ingest_sources(store, DATA, fake_models)
        self.assertEqual([r["status"] for r in report], ["unchanged", "unchanged", "unchanged", "changed"])
        self.assertEqual(report[3]["facts"], 2)

    def test_the_chat_check_refuses_what_the_log_does_not_say(self):
        script = [{"tools": [{"name": "record_fact", "input": {
            "area": "Atlas API", "attribute": "rate limit", "value": "2000", "said_by": "Someone Else",
            "said_on": "2026-11-18"}}, {"name": "record_fact", "input": {
            "area": "Atlas API", "attribute": "rate limit", "value": "2000", "said_by": WREN,
            "said_on": "2026-11-19"}}]}, {"text": "Done."}]
        store = InMemoryGraphStore()
        report, _ = ingest_sources(store, DATA, lambda job: FakeModel(script if job.startswith("extract") else []))
        self.assertIn("2 proposed, 2 refused", report[3]["note"])
        self.assertNotIn("2000", [f.value for f in store.facts()])


# ---- the LangGraph tick --------------------------------------------------------------------

def agent_with(store, make_model=fake_models, checkpointer=None):
    from langgraph.checkpoint.memory import InMemorySaver

    from knowledge_agent.tick import KnowledgeAgent

    return KnowledgeAgent(store, checkpointer or InMemorySaver(), make_model, lambda: TODAY)


def asks(events):
    return [(update["key"], update["to"]) for node, update in events if node == "ask"]


@unittest.skipUnless(HAVE_LANGGRAPH, NO_LANGGRAPH)
class TickTests(unittest.TestCase):
    def setUp(self):
        self.store = InMemoryGraphStore()
        self.agent = agent_with(self.store)

    def answer_both(self):
        list(self.agent.tick())
        list(self.agent.answer("1000 requests per minute. The handbook is out of date."))
        list(self.agent.answer("Still weekly."))

    def test_the_first_tick_asks_exactly_the_owners_it_should(self):
        events = list(self.agent.tick())
        self.assertEqual(asks(events), [(RATE_LIMIT, WREN)])
        issues = dict(events)["find_issues"]["issues"]
        self.assertEqual([(i["key"], i["kind"], i["owner"]) for i in issues],
                         [(RATE_LIMIT, "contradiction", WREN),
                          ("office-wi-fi/guest-password-rotation", "unclear", None),
                          (ROTATION, "stale", DANA)])
        self.assertEqual(asks(self.agent.answer("1000 requests per minute")), [(ROTATION, DANA)])
        self.assertEqual(asks(self.agent.answer("Still weekly.")), [])
        self.assertIsNone(self.agent.waiting())

    def test_the_question_is_the_models_wording_and_names_the_sources(self):
        list(self.agent.tick())
        question = self.agent.waiting()["question"]
        self.assertIn("500 requests per minute", question)
        self.assertIn("MER-311", question)

    def test_the_answer_resolves_the_contradiction(self):
        list(self.agent.tick())
        events = list(self.agent.answer("1000 requests per minute. The handbook is out of date."))
        change = dict(events)["apply_answer"]["changes"][-1]
        self.assertEqual((change["value"], change["superseded"]), ("1000 requests per minute",
                                                                   ['handbook "500 requests per minute"']))
        facts = by_id(self.store)
        self.assertEqual(facts["tickets/atlas-api/rate-limit"].status, "confirmed")
        self.assertEqual(facts["handbook/atlas-api/rate-limit"].status, "superseded")
        self.assertEqual(self.store.sources()["handbook"]["confidence"], 0.6)
        self.assertEqual(self.store.contradictions()[0]["resolved_on"], TODAY)
        self.assertEqual(self.store.counts()["CONFIRMED_BY"], 1)

    def test_a_second_tick_asks_nothing(self):
        self.answer_both()
        events = list(self.agent.tick())
        self.assertEqual(asks(events), [])
        self.assertEqual(dict(events)["draft_questions"]["queue"], [])
        self.assertEqual([i["key"] for i in dict(events)["report"]["left"]], ["office-wi-fi/guest-password-rotation"])

    def test_only_the_owner_can_answer(self):
        list(self.agent.tick())
        before = by_id(self.store)
        events = list(self.agent.answer("500, the handbook is right", sender=OSEI))
        self.assertEqual([(node, update.get("refused")) for node, update in events], [("ask", OSEI)])
        self.assertEqual(self.agent.waiting()["to"], WREN)
        self.assertEqual(by_id(self.store), before)  # nothing was written
        self.assertEqual(asks(self.agent.answer("1000 requests per minute", sender=WREN)), [(ROTATION, DANA)])

    def test_an_unsure_reply_is_asked_again_on_the_next_tick(self):
        list(self.agent.tick())
        list(self.agent.answer("Not sure, sorry"))
        list(self.agent.answer("Still weekly."))
        self.assertEqual(asks(self.agent.tick()), [(RATE_LIMIT, WREN)])

    def test_no_new_tick_starts_while_a_question_waits(self):
        list(self.agent.tick())
        with self.assertRaises(RuntimeError):
            self.agent.tick()

    def test_a_template_question_is_used_when_the_model_sends_none(self):
        silent_drafts = lambda job: FakeModel(SCRIPTS.get(job, []) if job.startswith("extract") else [])  # noqa: E731
        agent = agent_with(InMemoryGraphStore(), silent_drafts)
        list(agent.tick())
        self.assertEqual(agent.waiting()["question"],
                         'Our sources disagree on the rate limit of Atlas API: "500 requests per minute" or '
                         '"1000 requests per minute". Which is right today?')


@unittest.skipUnless(HAVE_SQLITE_SAVER, NO_SQLITE_SAVER)
class RestartTests(unittest.TestCase):
    """New objects on the same files stand in for a new process."""

    def test_a_waiting_question_survives_a_restart(self):
        from knowledge_agent.tick import open_checkpointer

        with tempfile.TemporaryDirectory() as tmp:
            def start():
                checkpointer, kind = open_checkpointer(Path(tmp))
                self.assertTrue(kind.startswith("SQLite"))
                return agent_with(InMemoryGraphStore(Path(tmp) / "graph.json"), checkpointer=checkpointer)

            first = start()
            list(first.tick())
            first.close()

            second = start()
            self.assertEqual(second.waiting()["to"], WREN)
            self.assertEqual(asks(second.answer("1000 requests per minute")), [(ROTATION, DANA)])
            second.close()

            third = start()
            self.assertEqual(third.waiting()["to"], DANA)
            self.assertEqual(by_id(third.store)["tickets/atlas-api/rate-limit"].status, "confirmed")
            list(third.answer("Still weekly."))
            self.assertIsNone(third.waiting())
            self.assertEqual(asks(third.tick()), [])
            third.close()

    def test_the_command_line_pauses_and_resumes_across_runs(self):
        from knowledge_agent.__main__ import main

        with tempfile.TemporaryDirectory() as tmp:
            def run(*argv):
                out = io.StringIO()
                with contextlib.redirect_stdout(out):
                    code = main(["--fake", "--memory", "--state-dir", tmp, *argv])
                return code, out.getvalue()

            self.assertIn("To Wren Okafor", run("tick")[1])
            self.assertEqual(run("tick")[0], 1)  # refuses to start another tick while a question waits
            self.assertIn("To Dana Whitlock", run("answer", "1000 requests per minute")[1])
            code, out = run("answer", "Still weekly.")
            self.assertIn("still open: Office Wi-Fi / guest password rotation (unclear, no owner)", out)
            self.assertIn("No question is waiting.", run("status")[1])


@unittest.skipUnless(HAVE_NEO4J and HAVE_LANGGRAPH, NO_NEO4J + "; also needs LangGraph")
class Neo4jTickTests(unittest.TestCase):
    def test_a_full_tick_on_neo4j(self):
        store = Neo4jGraphStore(os.environ["NEO4J_URI"], os.environ["NEO4J_USER"], os.environ["NEO4J_PASSWORD"],
                                database=os.environ.get("NEO4J_DATABASE") or None)
        store.clear()
        try:
            agent = agent_with(store)
            self.assertEqual(asks(agent.tick()), [(RATE_LIMIT, WREN)])
            self.assertEqual(asks(agent.answer("1000 requests per minute")), [(ROTATION, DANA)])
            list(agent.answer("Still weekly."))
            self.assertEqual(asks(agent.tick()), [])
            self.assertEqual(by_id(store)["handbook/atlas-api/rate-limit"].status, "superseded")
            self.assertEqual(store.owner_of("Atlas API"), WREN)
        finally:
            store.clear()
            store.close()


@unittest.skipUnless(HAVE_SQLITE_SAVER, NO_SQLITE_SAVER)
class RecordedSampleTests(unittest.TestCase):
    """The committed sample run must match what the code prints today."""

    def test_sample_matches_a_fresh_run(self):
        from scripts.record_samples import ROOT, record_knowledge

        for name, fresh in record_knowledge().items():
            saved = Path(ROOT, "samples", name).read_text(encoding="utf-8")
            self.assertEqual(saved, fresh, f"samples/{name} is out of date: run scripts/record_samples.py")


if __name__ == "__main__":
    unittest.main()
