"""Provider-neutral message types for the agent loop.

Every LLM provider has its own wire format (Claude "content blocks", Gemini "parts", ...).
The agent loop only speaks these small types; each adapter translates to and from its provider.
That keeps the loop readable and lets the evals compare providers on identical logic.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Protocol


@dataclass
class ToolSpec:
    """A tool the model may call: name, what it does, and a JSON schema for its arguments."""

    name: str
    description: str
    parameters: dict[str, Any]


@dataclass
class ToolCall:
    id: str
    name: str
    args: dict[str, Any]


@dataclass
class ToolResult:
    call_id: str
    name: str
    content: str
    is_error: bool = False


@dataclass
class Usage:
    input_tokens: int = 0
    output_tokens: int = 0

    def __iadd__(self, other: Usage) -> Usage:
        self.input_tokens += other.input_tokens
        self.output_tokens += other.output_tokens
        return self


@dataclass
class UserMessage:
    text: str


@dataclass
class AssistantTurn:
    """One model reply: some text and/or tool calls.

    `raw` keeps the provider's original reply so the adapter can send it back *unchanged*
    on the next request. Providers attach hidden state to replies (Claude thinking blocks,
    Gemini thought signatures) and reject or degrade if it is edited or dropped.
    """

    text: str = ""
    tool_calls: list[ToolCall] = field(default_factory=list)
    stop_reason: str = "end_turn"  # end_turn | tool_use | max_tokens | refusal | other
    usage: Usage = field(default_factory=Usage)
    raw: Any = None


@dataclass
class ToolResults:
    results: list[ToolResult]


Message = UserMessage | AssistantTurn | ToolResults


class LLM(Protocol):
    """What the agent loop needs from a model: one call, history in, one turn out."""

    name: str

    def chat(self, system: str, history: list[Message], tools: list[ToolSpec]) -> AssistantTurn: ...
