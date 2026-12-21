"""A scripted, offline LLM for tests: no network, no key, fully deterministic.

Each script step is either an AssistantTurn or a function(history) -> AssistantTurn, so a
test can react to what the tools returned (e.g. "if the last result was an error, fix the SQL").
"""

from __future__ import annotations

from collections.abc import Callable

from .base import AssistantTurn, Message, ToolCall, ToolSpec, Usage

Step = AssistantTurn | Callable[[list[Message]], AssistantTurn]


class ScriptedLLM:
    name = "fake"

    def __init__(self, steps: list[Step]) -> None:
        self.steps = list(steps)
        self.calls: list[dict] = []  # what the agent sent, for assertions

    def chat(self, system: str, history: list[Message], tools: list[ToolSpec]) -> AssistantTurn:
        self.calls.append({"system": system, "history": list(history), "tools": tools})
        if not self.steps:
            return AssistantTurn(text="(script exhausted)")
        step = self.steps.pop(0)
        turn = step(history) if callable(step) else step
        turn.usage = turn.usage if turn.usage.input_tokens else Usage(100, 20)
        return turn


_counter = 0


def call(name: str, **args) -> AssistantTurn:
    """Shorthand: a turn that makes one tool call."""
    global _counter
    _counter += 1
    return AssistantTurn(
        tool_calls=[ToolCall(f"call_{_counter}", name, args)], stop_reason="tool_use"
    )
