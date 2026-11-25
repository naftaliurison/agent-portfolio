"""The tool-calling loop, with its three brakes.

  1. A turn cap: the loop ends after `max_turns` model calls.
  2. A dollar cap: no new model call starts once spend has reached the budget.
  3. A tool list: a call to any tool not handed to this run is refused.

The model only ever proposes. This file is what runs the tools.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Callable

from .model import cost_usd


@dataclass
class Tool:
    name: str
    description: str
    properties: dict  # JSON-schema properties; every one is required
    handler: Callable[..., str]

    def spec(self) -> dict:
        return {
            "name": self.name,
            "description": self.description,
            "input_schema": {
                "type": "object",
                "properties": self.properties,
                "required": list(self.properties),
            },
        }


@dataclass
class Limits:
    max_turns: int = 12
    budget_usd: float = 0.50


@dataclass
class Result:
    stop: str  # "done", "max_turns", "budget", "model_error", or a stop reason
    turns: int
    cost_usd: float
    text: str  # the model's last words
    refused_calls: int = 0
    messages: list = field(default_factory=list)

    def line(self, limits: Limits) -> str:
        return (f"Stopped: {self.stop} after {self.turns} of {limits.max_turns} turns, "
                f"${self.cost_usd:.4f} of ${limits.budget_usd:.2f}")


def _short(value, width: int = 48) -> str:
    text = str(value).replace("\n", " ")
    return text if len(text) <= width else text[: width - 3] + "..."


def run_loop(model, system: str, task: str, tools: list[Tool], limits: Limits,
             say: Callable[[str], None] = print) -> Result:
    by_name = {tool.name: tool for tool in tools}
    specs = [tool.spec() for tool in tools]
    messages: list = [{"role": "user", "content": task}]
    cost, text, refused = 0.0, "", 0

    for turn in range(1, limits.max_turns + 1):
        if cost >= limits.budget_usd:
            return Result("budget", turn - 1, cost, text, refused, messages)
        try:
            reply = model.complete(system, messages, specs)
        except Exception as error:  # network, auth, rate limit: stop cleanly
            say(f"  model error: {error}")
            return Result("model_error", turn - 1, cost, text, refused, messages)

        cost += cost_usd(model.priced_as, reply.input_tokens, reply.output_tokens)
        messages.append({"role": "assistant", "content": reply.raw})
        for block in reply.content:
            if block["type"] == "text":
                text = block["text"]
                say(f"  agent: {text}")

        calls = [block for block in reply.content if block["type"] == "tool_use"]
        if reply.stop_reason != "tool_use" or not calls:
            stop = "done" if reply.stop_reason == "end_turn" else reply.stop_reason
            return Result(stop, turn, cost, text, refused, messages)

        results = []
        for call in calls:
            tool = by_name.get(call["name"])
            failed = False
            if tool is None:
                output, failed = f"REFUSED: the tool '{call['name']}' is not allowed in this run.", True
                refused += 1
            else:
                try:
                    output = tool.handler(**call["input"])
                except Exception as error:
                    output, failed = f"ERROR: {error}", True
            args = ", ".join(f"{key}={_short(value)!r}" for key, value in call["input"].items())
            say(f"  [turn {turn}] {call['name']}({args}) -> {_short(output.splitlines()[0], 90)}")
            result = {"type": "tool_result", "tool_use_id": call["id"], "content": output}
            if failed:
                result["is_error"] = True
            results.append(result)
        # All results for one turn go back in a single message.
        messages.append({"role": "user", "content": results})

    return Result("max_turns", limits.max_turns, cost, text, refused, messages)
