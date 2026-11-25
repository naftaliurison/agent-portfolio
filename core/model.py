"""Two models with the same small interface.

FakeModel replays a recorded list of steps, so every agent runs with no API
key. ClaudeModel calls the real API. The loop cannot tell them apart: both
return a Reply holding text blocks, tool calls and a token count.
"""
from __future__ import annotations

import json
import os
from dataclasses import dataclass

DEFAULT_MODEL = "claude-opus-5-5"

# US dollars per million tokens: (input, output). Checked November 2026.
PRICES = {
    "claude-fable-5-2": (8.00, 40.00),
    "claude-opus-5-5": (4.00, 20.00),
    "claude-sonnet-5-5": (2.00, 10.00),
    "claude-haiku-5-5": (0.10, 0.50),
}


def cost_usd(model_name: str, input_tokens: int, output_tokens: int) -> float:
    """Price of one call. An unknown model is charged at the dearest known rate,
    so the dollar cap errs on the side of stopping early."""
    price_in, price_out = PRICES.get(model_name, max(PRICES.values()))
    return (input_tokens * price_in + output_tokens * price_out) / 1_000_000


@dataclass
class Reply:
    content: list[dict]  # {"type": "text", ...} and {"type": "tool_use", ...}
    stop_reason: str  # "tool_use", "end_turn", "max_tokens", "refusal", ...
    input_tokens: int
    output_tokens: int
    raw: object = None  # what goes back into the conversation history


def _rough_tokens(value) -> int:
    return len(json.dumps(value, default=str)) // 4


class FakeModel:
    """Replays a script. Each step is {"text": "...", "tools": [{"name", "input"}]}.

    The decisions are recorded; everything the tools do in response is real.
    Token counts are estimated from text length and priced like the default
    model, so the dollar cap is exercised too.
    """

    name = "fake-model"
    priced_as = DEFAULT_MODEL
    label = "fake-model (recorded script, no API call)"

    def __init__(self, script: list[dict]):
        self.script = list(script)
        self.step = 0

    def complete(self, system: str, messages: list, tools: list) -> Reply:
        if self.step < len(self.script):
            step = self.script[self.step]
        else:
            step = {"text": "(The recorded script has no more steps.)"}
        self.step += 1

        content: list[dict] = []
        if step.get("text"):
            content.append({"type": "text", "text": step["text"]})
        for n, call in enumerate(step.get("tools", [])):
            content.append({
                "type": "tool_use",
                "id": f"call_{self.step}_{n}",
                "name": call["name"],
                "input": call.get("input", {}),
            })
        has_calls = any(block["type"] == "tool_use" for block in content)
        return Reply(
            content=content,
            stop_reason="tool_use" if has_calls else "end_turn",
            input_tokens=_rough_tokens([system, messages]),
            output_tokens=_rough_tokens(content),
            raw=content,
        )


class ClaudeModel:
    """The real thing. Needs `pip install anthropic` and ANTHROPIC_API_KEY."""

    def __init__(self, name: str | None = None, client=None):
        self.name = name or os.environ.get("AGENT_MODEL", DEFAULT_MODEL)
        self.priced_as = self.name
        self.label = f"{self.name} (live API)"
        if client is None:
            import anthropic  # imported here so fake mode needs no install

            client = anthropic.Anthropic()
        self.client = client

    def complete(self, system: str, messages: list, tools: list) -> Reply:
        response = self.client.messages.create(
            model=self.name,
            max_tokens=16000,
            system=system,
            tools=tools,
            messages=messages,
        )
        content: list[dict] = []
        for block in response.content:
            if block.type == "text":
                content.append({"type": "text", "text": block.text})
            elif block.type == "tool_use":
                content.append({"type": "tool_use", "id": block.id,
                                "name": block.name, "input": block.input})
        return Reply(
            content=content,
            stop_reason=response.stop_reason,
            input_tokens=response.usage.input_tokens,
            output_tokens=response.usage.output_tokens,
            # The untouched blocks go back into history, thinking blocks included.
            raw=response.content,
        )


def choose_model(script: list[dict], force_fake: bool = False):
    """Fake by default. Real Claude when an API key is set and --fake is not."""
    if not force_fake and os.environ.get("ANTHROPIC_API_KEY"):
        return ClaudeModel()
    return FakeModel(script)
