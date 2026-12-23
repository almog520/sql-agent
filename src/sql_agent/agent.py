"""The agent loop.

    question ─► LLM ─► tool calls? ──yes──► run tools (safely) ─► results back to LLM ─┐
                 ▲                                                                       │
                 └───────────────────────────────────────────────────────────────────────┘
                              no / final_answer accepted ─► done

The model decides *what* to do next; this code decides *whether it is allowed* and enforces a
step budget so a confused model cannot loop forever (and burn tokens).
"""

from __future__ import annotations

import re
import time
from dataclasses import dataclass, field

import duckdb

from . import prompts, schema
from .llm.base import LLM, AssistantTurn, Message, ToolResults, Usage, UserMessage
from .tools import (
    CHECK_PREFIXES,
    TOOL_SPECS,
    UNGROUNDED_PREFIX,
    QueryResult,
    ToolExecutor,
    run_query,
)

DEFAULT_MAX_STEPS = 10
DEFAULT_MAX_SECONDS = 300


@dataclass
class TraceEvent:
    kind: str  # "llm_text" | "tool_call" | "tool_result" | "tool_error" | "note"
    detail: str


@dataclass
class AgentResult:
    question: str
    status: str  # ok | no_final_answer | max_steps | timeout | refusal | error
    answer: str = ""
    sql: str | None = None
    result: QueryResult | None = None
    steps: int = 0  # LLM calls
    tool_calls: int = 0
    sql_errors: int = 0  # failed run_sql/final_answer calls (each one is a self-correction chance)
    answer_bounced: bool = False  # final_answer was sent back once: text numbers not in result
    ungrounded: list[str] = field(default_factory=list)  # numbers still unsupported at the end
    check_bounces: int = 0  # final_answer sent back by a query check (e.g. join fan-out)
    usage: Usage = field(default_factory=Usage)
    seconds: float = 0.0
    trace: list[TraceEvent] = field(default_factory=list)


class SQLAgent:
    def __init__(
        self,
        llm: LLM,
        con: duckdb.DuckDBPyConnection,
        *,
        max_steps: int = DEFAULT_MAX_STEPS,
        max_seconds: float = DEFAULT_MAX_SECONDS,
        schema_mode: str = "prompt",
    ) -> None:
        if schema_mode not in ("prompt", "tools"):
            raise ValueError("schema_mode must be 'prompt' or 'tools'")
        self.llm, self.con, self.max_steps = llm, con, max_steps
        self.max_seconds = max_seconds
        self.schema_mode = schema_mode
        if schema_mode == "prompt":
            section = prompts.SCHEMA_IN_PROMPT.format(schema=schema.schema_text(con))
            self.tools = [
                TOOL_SPECS["describe_table"],
                TOOL_SPECS["run_sql"],
                TOOL_SPECS["final_answer"],
            ]
        else:
            section = prompts.SCHEMA_VIA_TOOLS
            self.tools = list(TOOL_SPECS.values())
        self.system = prompts.AGENT_SYSTEM.format(schema_section=section)

    def ask(self, question: str) -> AgentResult:
        start = time.perf_counter()
        res = AgentResult(question, status="max_steps")
        executor = ToolExecutor(self.con)
        history: list[Message] = [UserMessage(question)]

        for _ in range(self.max_steps):
            if time.perf_counter() - start > self.max_seconds:
                res.status = "timeout"  # wall-clock budget, on top of the step budget
                break
            try:
                turn: AssistantTurn = self.llm.chat(self.system, history, self.tools)
            except Exception as e:  # network/auth/quota errors: report, don't crash an eval run
                res.status, res.answer = "error", f"{type(e).__name__}: {e}"
                break
            res.steps += 1
            res.usage += turn.usage
            history.append(turn)
            if turn.text.strip():
                res.trace.append(TraceEvent("llm_text", turn.text.strip()))

            if turn.stop_reason == "refusal":
                res.status = "refusal"
                break
            if not turn.tool_calls:
                # The model stopped without final_answer: keep its text, use its last good SQL.
                res.status, res.answer = "no_final_answer", turn.text.strip()
                break

            results = []
            for call in turn.tool_calls:
                res.tool_calls += 1
                res.trace.append(TraceEvent("tool_call", f"{call.name}({_short_args(call.args)})"))
                out = executor.execute(call)
                if out.is_error and out.content.startswith(UNGROUNDED_PREFIX):
                    res.answer_bounced = True
                elif out.is_error and out.content.startswith(CHECK_PREFIXES):
                    res.check_bounces += 1
                elif out.is_error and call.name in ("run_sql", "final_answer"):
                    res.sql_errors += 1
                res.trace.append(
                    TraceEvent("tool_error" if out.is_error else "tool_result", out.content)
                )
                results.append(out)
            history.append(ToolResults(results))  # all results of a turn in one message

            if executor.final:
                res.status = "ok"
                break

        if executor.final:
            res.answer = executor.final["answer"]
            res.sql, res.result = executor.final["sql"], executor.final["result"]
            res.ungrounded = executor.final["ungrounded"]
        elif executor.last_ok_sql:  # best effort for scoring
            res.sql, res.result = executor.last_ok_sql, executor.last_ok_result
        res.seconds = time.perf_counter() - start
        return res


def one_shot(llm: LLM, con: duckdb.DuckDBPyConnection, question: str) -> AgentResult:
    """Baseline without the loop: one LLM call writes SQL, we run it once, no retries.

    Comparing this to the agent in evals shows what the loop (tools + self-correction) buys.
    """
    start = time.perf_counter()
    res = AgentResult(question, status="ok")
    system = prompts.ONE_SHOT_SYSTEM.format(schema=schema.schema_text(con))
    try:
        turn = llm.chat(system, [UserMessage(question)], [])
    except Exception as e:
        res.status, res.answer = "error", f"{type(e).__name__}: {e}"
        return res
    res.steps, res.usage = 1, turn.usage
    sql = extract_sql(turn.text)
    res.sql = sql
    result = run_query(con, sql or "", set(schema.table_names(con)))
    if result.error:
        res.status, res.sql_errors = "sql_error", 1
        res.trace.append(TraceEvent("tool_error", result.error))
    res.result = result
    res.seconds = time.perf_counter() - start
    return res


def extract_sql(text: str) -> str | None:
    m = re.search(r"```(?:sql)?\s*(.*?)```", text, re.S | re.I)
    sql = (m.group(1) if m else text).strip()
    return sql or None


def _short_args(args: dict, width: int = 160) -> str:
    s = ", ".join(f"{k}={v!r}" for k, v in args.items())
    s = " ".join(s.split())
    return s if len(s) <= width else s[: width - 3] + "..."
