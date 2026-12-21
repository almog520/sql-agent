"""Anthropic Claude adapter (paid API: https://console.anthropic.com)."""

from __future__ import annotations

import os

import anthropic

from .base import AssistantTurn, Message, ToolCall, ToolResults, ToolSpec, Usage, UserMessage

DEFAULT_MODEL = "claude-opus-5-5"


class ClaudeLLM:
    def __init__(self, model: str | None = None) -> None:
        self.model = model or os.environ.get("CLAUDE_MODEL", DEFAULT_MODEL)
        # low | medium | high: how much the model thinks before answering (cost vs quality).
        self.effort = os.environ.get("CLAUDE_EFFORT", "medium")
        self.name = f"claude:{self.model}"
        self.client = anthropic.Anthropic()  # reads ANTHROPIC_API_KEY

    def chat(self, system: str, history: list[Message], tools: list[ToolSpec]) -> AssistantTurn:
        response = self.client.beta.messages.create(
            model=self.model,
            max_tokens=16000,
            system=system,
            messages=_to_messages(history),
            tools=[
                {
                    "name": t.name,
                    "description": t.description,
                    "input_schema": t.parameters,
                    "strict": True,
                }
                for t in tools
            ],
            output_config={"effort": self.effort},
            # If a safety classifier declines, retry the same request on a fallback model.
            betas=["server-side-fallback-2026-07-01"],
            fallbacks="default",
        )
        calls = [
            ToolCall(b.id, b.name, dict(b.input)) for b in response.content if b.type == "tool_use"
        ]
        text = "".join(b.text for b in response.content if b.type == "text")
        stop = {
            "tool_use": "tool_use",
            "end_turn": "end_turn",
            "max_tokens": "max_tokens",
            "refusal": "refusal",
        }.get(response.stop_reason, "other")
        usage = Usage(response.usage.input_tokens, response.usage.output_tokens)
        # raw = the full content list (incl. thinking blocks), replayed unchanged next turn.
        return AssistantTurn(text, calls, stop, usage, raw=response.content)


def _to_messages(history: list[Message]) -> list[dict]:
    messages = []
    for m in history:
        if isinstance(m, UserMessage):
            messages.append({"role": "user", "content": m.text})
        elif isinstance(m, AssistantTurn):
            messages.append({"role": "assistant", "content": m.raw or m.text})
        elif isinstance(m, ToolResults):
            # All results of one turn go back in ONE user message.
            messages.append(
                {
                    "role": "user",
                    "content": [
                        {
                            "type": "tool_result",
                            "tool_use_id": r.call_id,
                            "content": r.content,
                            "is_error": r.is_error,
                        }
                        for r in m.results
                    ],
                }
            )
    return messages
