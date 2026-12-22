"""Google Gemini adapter (free tier available: https://aistudio.google.com/apikey)."""

from __future__ import annotations

import os
import re
import sys
import time

from google import genai
from google.genai import errors as genai_errors
from google.genai import types

from .base import AssistantTurn, Message, ToolCall, ToolResults, ToolSpec, Usage, UserMessage

# Google retires model versions regularly (gemini-2.5-flash was retired in late 2026).
# flash-lite: the newer Flash models had no free quota left on our key (Dec 2026).
# Override with GEMINI_MODEL; `sql-agent models` lists the models your key can use.
DEFAULT_MODEL = "gemini-3.1-flash-lite"
MAX_RETRIES = 4
MAX_WAIT_S = 65
REQUEST_TIMEOUT_S = 120


class QuotaExhausted(RuntimeError):
    """The free quota is used up or zero for this model: retrying cannot help."""


def retry_wait(e: genai_errors.APIError, attempt: int) -> float | None:
    """Seconds to wait before retrying `e`, or None to give up now.

    Retry: 429 per-minute rate limits (honoring the server's retryDelay) and 5xx overloads.
    Give up: any other 4xx, the last attempt, and quotas that won't refill within a minute
    (a per-day quota, or `limit: 0` = this model has no free quota on your key).
    """
    if attempt >= MAX_RETRIES:
        return None
    if e.code == 429:
        msg = e.message or ""
        if "limit: 0" in msg or "PerDay" in msg or "per day" in msg.lower():
            raise QuotaExhausted(
                f"Gemini quota exhausted for this model: {msg[:300]} "
                "Try another model (`sql-agent models`) or wait for the daily reset."
            ) from e
        m = re.search(r"'retryDelay': '(\d+(?:\.\d+)?)s'", str(e.details))
        return min(MAX_WAIT_S, float(m.group(1)) + 1 if m else 10 * 2**attempt)
    if (e.code or 0) >= 500:
        return min(MAX_WAIT_S, 5 * 2**attempt)
    return None


class GeminiLLM:
    def __init__(self, model: str | None = None, api_key: str | None = None) -> None:
        key = api_key or os.environ.get("GEMINI_API_KEY") or os.environ.get("GOOGLE_API_KEY")
        if not key:
            raise RuntimeError(
                "GEMINI_API_KEY is not set. Get a free key at https://aistudio.google.com/apikey"
            )
        self.model = model or os.environ.get("GEMINI_MODEL", DEFAULT_MODEL)
        self.name = f"gemini:{self.model}"
        # Without a timeout a stuck HTTP request can hang the whole run (timeout is in ms).
        self.client = genai.Client(
            api_key=key, http_options=types.HttpOptions(timeout=REQUEST_TIMEOUT_S * 1000)
        )
        self.min_interval = float(os.environ.get("GEMINI_MIN_INTERVAL_S", "6"))  # ~10 req/min
        self._last_call = 0.0

    def chat(self, system: str, history: list[Message], tools: list[ToolSpec]) -> AssistantTurn:
        config = types.GenerateContentConfig(
            system_instruction=system,
            # Gemini 3+ is tuned for its default temperature (1.0); lower values can make it
            # loop or degrade, so we only set it when asked (GEMINI_TEMPERATURE).
            temperature=_env_float("GEMINI_TEMPERATURE"),
            # We run the tools ourselves: this *is* the agent loop we want to own.
            automatic_function_calling=types.AutomaticFunctionCallingConfig(disable=True),
            tools=[
                types.Tool(
                    function_declarations=[
                        types.FunctionDeclaration(
                            name=t.name,
                            description=t.description,
                            parameters_json_schema=t.parameters,
                        )
                        for t in tools
                    ]
                )
            ]
            if tools
            else None,
        )
        contents = _to_contents(history)
        for attempt in range(MAX_RETRIES + 1):
            self._throttle()
            try:
                response = self.client.models.generate_content(
                    model=self.model, contents=contents, config=config
                )
                return _from_response(response)
            except genai_errors.APIError as e:
                wait = retry_wait(e, attempt)
                if wait is None:
                    raise
                print(
                    f"  gemini {e.code} {e.status}: retry {attempt + 1}/{MAX_RETRIES} in "
                    f"{wait:.0f}s ({(e.message or '')[:120]})",
                    file=sys.stderr,
                    flush=True,
                )
                time.sleep(wait)
        raise RuntimeError("unreachable")

    def _throttle(self) -> None:
        """Free tiers allow only a few requests per minute: space calls out."""
        wait = self.min_interval - (time.monotonic() - self._last_call)
        if wait > 0:
            time.sleep(wait)
        self._last_call = time.monotonic()


def list_models(api_key: str | None = None) -> list[str]:
    """Names of the models this key can call with generateContent."""
    key = api_key or os.environ.get("GEMINI_API_KEY") or os.environ.get("GOOGLE_API_KEY")
    client = genai.Client(api_key=key)
    return sorted(
        m.name.removeprefix("models/")
        for m in client.models.list()
        if not m.supported_actions or "generateContent" in m.supported_actions
    )


def _env_float(name: str) -> float | None:
    value = os.environ.get(name)
    return float(value) if value else None


def _to_contents(history: list[Message]) -> list[types.Content]:
    contents = []
    for m in history:
        if isinstance(m, UserMessage):
            contents.append(types.Content(role="user", parts=[types.Part(text=m.text)]))
        elif isinstance(m, AssistantTurn):
            # Replay the model's own Content unchanged (keeps thought signatures).
            contents.append(m.raw or types.Content(role="model", parts=[types.Part(text=m.text)]))
        elif isinstance(m, ToolResults):
            contents.append(
                types.Content(
                    role="user",
                    parts=[
                        types.Part.from_function_response(
                            name=r.name,
                            id=r.call_id or None,
                            response={"error": r.content} if r.is_error else {"result": r.content},
                        )
                        for r in m.results
                    ],
                )
            )
    return contents


def _from_response(response) -> AssistantTurn:
    usage = Usage()
    if response.usage_metadata:
        usage = Usage(
            response.usage_metadata.prompt_token_count or 0,
            response.usage_metadata.candidates_token_count or 0,
        )
    if not response.candidates or response.candidates[0].content is None:
        return AssistantTurn(stop_reason="refusal", usage=usage)
    candidate = response.candidates[0]
    content = candidate.content
    texts, calls = [], []
    for i, part in enumerate(content.parts or []):
        if part.function_call:
            fc = part.function_call
            calls.append(ToolCall(fc.id or f"{fc.name}_{i}", fc.name, dict(fc.args or {})))
        elif part.text and not part.thought:
            texts.append(part.text)
    finish = str(candidate.finish_reason or "")
    stop = (
        "tool_use"
        if calls
        else "max_tokens"
        if "MAX_TOKENS" in finish
        else "refusal"
        if "SAFETY" in finish
        else "end_turn"
    )
    return AssistantTurn("".join(texts), calls, stop, usage, raw=content)
