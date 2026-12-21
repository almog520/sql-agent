"""LLM providers behind one interface. Imports are lazy so tests need no provider SDK setup."""

from __future__ import annotations

import os

from .base import LLM


def get_llm(provider: str | None = None, model: str | None = None) -> LLM:
    provider = (provider or os.environ.get("SQL_AGENT_PROVIDER", "gemini")).lower()
    if provider == "gemini":
        from .gemini_llm import GeminiLLM

        return GeminiLLM(model)
    if provider in ("claude", "anthropic"):
        from .anthropic_llm import ClaudeLLM

        return ClaudeLLM(model)
    raise ValueError(f"Unknown provider {provider!r}: use 'gemini' or 'claude'.")
