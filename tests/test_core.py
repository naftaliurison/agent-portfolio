"""The shared loop and model wrapper. No API key needed."""
import os
import unittest
from types import SimpleNamespace
from unittest import mock

from core.loop import Limits, Tool, run_loop
from core.model import ClaudeModel, FakeModel, choose_model, cost_usd

QUIET = lambda line: None  # noqa: E731


def tools():
    def boom():
        raise RuntimeError("disk full")

    return [
        Tool("echo", "Say it back.", {"word": {"type": "string"}}, lambda word: f"echo {word}"),
        Tool("boom", "Always fails.", {}, boom),
    ]


def call(name, **inputs):
    return {"tools": [{"name": name, "input": inputs}]}


def tool_results(result):
    return [block for message in result.messages if message["role"] == "user"
            and isinstance(message["content"], list) for block in message["content"]]


class LoopTests(unittest.TestCase):
    def test_finishes_with_the_models_last_words(self):
        model = FakeModel([call("echo", word="hi"), {"text": "All done."}])
        result = run_loop(model, "sys", "task", tools(), Limits(), QUIET)
        self.assertEqual((result.stop, result.turns, result.text), ("done", 2, "All done."))
        self.assertEqual(tool_results(result)[0]["content"], "echo hi")

    def test_stops_at_the_turn_cap(self):
        model = FakeModel([call("echo", word="again")] * 10)
        result = run_loop(model, "sys", "task", tools(), Limits(max_turns=3), QUIET)
        self.assertEqual((result.stop, result.turns), ("max_turns", 3))
        self.assertEqual(model.step, 3)  # the model was not called a fourth time

    def test_stops_at_the_dollar_cap(self):
        model = FakeModel([call("echo", word="again")] * 10)
        result = run_loop(model, "sys", "task", tools(), Limits(budget_usd=0.000001), QUIET)
        self.assertEqual((result.stop, result.turns), ("budget", 1))
        self.assertEqual(model.step, 1)

    def test_refuses_a_tool_that_was_not_handed_over(self):
        model = FakeModel([call("delete_everything"), {"text": "ok"}])
        result = run_loop(model, "sys", "task", tools(), Limits(), QUIET)
        refused = tool_results(result)[0]
        self.assertTrue(refused["is_error"])
        self.assertIn("not allowed", refused["content"])
        self.assertEqual((result.refused_calls, result.stop), (1, "done"))

    def test_a_failing_tool_is_reported_to_the_model_not_raised(self):
        model = FakeModel([call("boom"), {"text": "noted"}])
        result = run_loop(model, "sys", "task", tools(), Limits(), QUIET)
        self.assertEqual(tool_results(result)[0], {
            "type": "tool_result", "tool_use_id": "call_1_0",
            "content": "ERROR: disk full", "is_error": True})

    def test_wrong_arguments_are_reported_too(self):
        model = FakeModel([call("echo", nonsense=1), {"text": "noted"}])
        result = run_loop(model, "sys", "task", tools(), Limits(), QUIET)
        self.assertTrue(tool_results(result)[0]["is_error"])

    def test_a_model_failure_ends_the_run_cleanly(self):
        class Broken:
            priced_as = "claude-opus-5-5"

            def complete(self, *args):
                raise ConnectionError("no network")

        result = run_loop(Broken(), "sys", "task", tools(), Limits(), QUIET)
        self.assertEqual((result.stop, result.turns), ("model_error", 0))


class ModelTests(unittest.TestCase):
    def test_cost(self):
        self.assertAlmostEqual(cost_usd("claude-opus-5-5", 1_000_000, 1_000_000), 24.00)
        self.assertAlmostEqual(cost_usd("claude-haiku-5-5", 1_000_000, 0), 0.10)

    def test_an_unknown_model_is_priced_at_the_dearest_rate(self):
        self.assertAlmostEqual(cost_usd("some-future-model", 1_000_000, 1_000_000), 48.00)

    def test_fake_by_default_and_when_forced(self):
        with mock.patch.dict(os.environ, {}, clear=True):
            self.assertIsInstance(choose_model([]), FakeModel)
        with mock.patch.dict(os.environ, {"ANTHROPIC_API_KEY": "not-a-real-key"}):
            self.assertIsInstance(choose_model([], force_fake=True), FakeModel)

    def test_claude_model_sends_the_expected_request_and_reads_the_reply(self):
        """A stub stands in for the SDK client, so this checks our side of the call only."""
        seen = {}
        blocks = [
            SimpleNamespace(type="thinking", thinking=""),
            SimpleNamespace(type="text", text="Looking."),
            SimpleNamespace(type="tool_use", id="toolu_1", name="echo", input={"word": "hi"}),
        ]

        def create(**request):
            seen.update(request)
            return SimpleNamespace(content=blocks, stop_reason="tool_use",
                                   usage=SimpleNamespace(input_tokens=120, output_tokens=30))

        client = SimpleNamespace(messages=SimpleNamespace(create=create))
        model = ClaudeModel(name="claude-opus-5-5", client=client)
        spec = tools()[0].spec()
        reply = model.complete("sys", [{"role": "user", "content": "task"}], [spec])

        self.assertEqual(seen["model"], "claude-opus-5-5")
        self.assertEqual(seen["system"], "sys")
        self.assertEqual(seen["tools"][0]["input_schema"]["required"], ["word"])
        self.assertEqual([block["type"] for block in reply.content], ["text", "tool_use"])
        self.assertIs(reply.raw, blocks)  # thinking blocks go back untouched
        self.assertEqual((reply.input_tokens, reply.output_tokens, reply.stop_reason), (120, 30, "tool_use"))


if __name__ == "__main__":
    unittest.main()
