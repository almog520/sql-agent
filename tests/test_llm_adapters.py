"""Offline checks of the provider adapters' message translation (no API calls)."""

from types import SimpleNamespace

from google.genai import types

from sql_agent.llm import anthropic_llm, gemini_llm
from sql_agent.llm.base import AssistantTurn, ToolCall, ToolResult, ToolResults, UserMessage


def _history(raw=None):
    return [
        UserMessage("How many stores?"),
        AssistantTurn(tool_calls=[ToolCall("id1", "run_sql", {"sql": "SELECT 1"})], raw=raw),
        ToolResults(
            [
                ToolResult("id1", "run_sql", "x\n1", False),
                ToolResult("id2", "run_sql", "boom", True),
            ]
        ),
    ]


def test_claude_tool_results_go_back_in_one_user_message_and_raw_is_replayed():
    raw = [{"type": "tool_use", "id": "id1", "name": "run_sql", "input": {"sql": "SELECT 1"}}]
    msgs = anthropic_llm._to_messages(_history(raw))
    assert [m["role"] for m in msgs] == ["user", "assistant", "user"]
    assert msgs[1]["content"] is raw  # unchanged
    results = msgs[2]["content"]
    assert [r["tool_use_id"] for r in results] == ["id1", "id2"]
    assert results[1]["is_error"] is True


def test_gemini_translation_round_trip():
    raw = types.Content(
        role="model",
        parts=[
            types.Part(
                function_call=types.FunctionCall(id="id1", name="run_sql", args={"sql": "SELECT 1"})
            )
        ],
    )
    contents = gemini_llm._to_contents(_history(raw))
    assert [c.role for c in contents] == ["user", "model", "user"]
    assert contents[1] is raw
    responses = [p.function_response for p in contents[2].parts]
    assert responses[0].response == {"result": "x\n1"}
    assert responses[1].response == {"error": "boom"}

    fake_response = SimpleNamespace(
        usage_metadata=SimpleNamespace(prompt_token_count=10, candidates_token_count=3),
        candidates=[SimpleNamespace(content=raw, finish_reason="STOP")],
    )
    turn = gemini_llm._from_response(fake_response)
    assert turn.stop_reason == "tool_use"
    assert turn.tool_calls[0].args == {"sql": "SELECT 1"}
    assert turn.usage.input_tokens == 10


def test_list_models_keeps_only_generate_content_models(monkeypatch):
    models = [
        SimpleNamespace(name="models/gemini-3.8-flash", supported_actions=["generateContent"]),
        SimpleNamespace(name="models/text-embedding-005", supported_actions=["embedContent"]),
    ]

    class FakeClient:
        def __init__(self, api_key):
            self.models = SimpleNamespace(list=lambda: models)

    monkeypatch.setattr(gemini_llm.genai, "Client", FakeClient)
    assert gemini_llm.list_models("k") == ["gemini-3.8-flash"]


def _err(code, message, retry=None):
    from google.genai import errors

    details = [{"retryDelay": f"{retry}s"}] if retry else []
    body = {"error": {"code": code, "message": message, "status": "X", "details": details}}
    return errors.ClientError(code, body) if code < 500 else errors.ServerError(code, body)


def test_retry_rules():
    import pytest

    assert gemini_llm.retry_wait(_err(429, "per minute", retry=37), 0) == 38  # server's delay
    assert gemini_llm.retry_wait(_err(503, "overloaded"), 1) == 10
    assert gemini_llm.retry_wait(_err(404, "model not found"), 0) is None  # don't retry
    assert gemini_llm.retry_wait(_err(429, "per minute"), gemini_llm.MAX_RETRIES) is None
    with pytest.raises(gemini_llm.QuotaExhausted):  # no free quota: fail fast
        gemini_llm.retry_wait(_err(429, "Quota exceeded, limit: 0"), 0)
    with pytest.raises(gemini_llm.QuotaExhausted):
        gemini_llm.retry_wait(_err(429, "GenerateRequestsPerDayPerProjectPerModel"), 0)
