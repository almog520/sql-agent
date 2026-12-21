"""The tools the agent can call, and the code that runs them.

A "tool" is just a function we expose to the model with a name, a description and a JSON
schema for its arguments. The model never runs anything itself: it *asks* us to call a tool,
we run it (safely) and send back the result as text.
"""

from __future__ import annotations

import threading
from dataclasses import dataclass, field
from typing import Any

import duckdb

from . import schema
from .llm.base import ToolCall, ToolResult, ToolSpec
from .safety import validate_sql

MAX_ROWS = 200  # hard cap on rows fetched from the database
ROWS_SHOWN_TO_LLM = 30  # rows we put into the model's context (tokens cost money)
QUERY_TIMEOUT_S = 15


def _obj(properties: dict, required: list[str]) -> dict:
    # additionalProperties=false + required: lets providers enforce the schema strictly.
    return {
        "type": "object",
        "properties": properties,
        "required": required,
        "additionalProperties": False,
    }


TOOL_SPECS = {
    "list_tables": ToolSpec(
        "list_tables",
        "List all warehouse tables with a one-line description of each.",
        _obj({}, []),
    ),
    "describe_table": ToolSpec(
        "describe_table",
        "Show the columns of one table: types, keys (joins), descriptions and example values.",
        _obj(
            {"table": {"type": "string", "description": "Table name, e.g. fact_sales"}}, ["table"]
        ),
    ),
    "run_sql": ToolSpec(
        "run_sql",
        "Run ONE read-only DuckDB SELECT query and see the result (first rows). Use it to "
        "explore data and to test your query before answering. Errors are returned as text.",
        _obj(
            {"sql": {"type": "string", "description": "A single DuckDB SELECT statement."}}, ["sql"]
        ),
    ),
    "final_answer": ToolSpec(
        "final_answer",
        "Submit the final answer. `sql` must be the query whose result answers the question "
        "(it is re-run and checked); `answer` is a short plain-language answer for the user.",
        _obj(
            {
                "sql": {"type": "string", "description": "The final SELECT query."},
                "answer": {"type": "string", "description": "Short answer in plain language."},
            },
            ["sql", "answer"],
        ),
    ),
}


@dataclass
class QueryResult:
    columns: list[str] = field(default_factory=list)
    rows: list[tuple] = field(default_factory=list)
    truncated: bool = False
    error: str | None = None


def run_query(
    con: duckdb.DuckDBPyConnection,
    sql: str,
    allowed_tables: set[str],
    max_rows: int = MAX_ROWS,
    timeout_s: float = QUERY_TIMEOUT_S,
) -> QueryResult:
    """Validate, then execute with a row cap and a timeout. Never raises on bad SQL."""
    check = validate_sql(sql, allowed_tables)
    if not check:
        return QueryResult(error=check.error)
    timer = threading.Timer(timeout_s, con.interrupt)  # kill runaway queries (e.g. cross joins)
    timer.start()
    try:
        cur = con.execute(sql)
        columns = [d[0] for d in cur.description]
        rows = cur.fetchmany(max_rows + 1)
    except duckdb.InterruptException:
        return QueryResult(
            error=f"Query cancelled after {timeout_s}s. Simplify it (filters, "
            "fewer joins, aggregate earlier)."
        )
    except duckdb.Error as e:
        # Keep the whole message: DuckDB adds hints like 'Candidate bindings: "customer_name"'
        # on later lines, and they are exactly what the model needs to fix the query.
        return QueryResult(error=f"{type(e).__name__}: {str(e).strip()[:600]}")
    finally:
        timer.cancel()
    return QueryResult(columns, rows[:max_rows], truncated=len(rows) > max_rows)


def format_result(r: QueryResult, limit: int = ROWS_SHOWN_TO_LLM) -> str:
    """Render a result as a small text table for the model."""
    if r.error:
        return r.error
    lines = [" | ".join(r.columns)]
    lines += [" | ".join(_fmt(v) for v in row) for row in r.rows[:limit]]
    n = len(r.rows)
    if n == 0:
        lines.append("(0 rows — if you expected data, check filters, value spelling and joins)")
    elif n > limit or r.truncated:
        lines.append(f"(showing {min(n, limit)} of {'more than ' if r.truncated else ''}{n} rows)")
    else:
        lines.append(f"({n} row{'s' if n != 1 else ''})")
    return "\n".join(lines)


def _fmt(v: Any) -> str:
    if v is None:
        return "NULL"
    return str(v)


class ToolExecutor:
    """Runs tool calls against one read-only connection and remembers the final answer."""

    def __init__(self, con: duckdb.DuckDBPyConnection) -> None:
        self.con = con
        self.allowed_tables = set(schema.table_names(con))
        self.final: dict | None = None  # {"sql", "answer", "result"} once accepted
        self.last_ok_sql: str | None = None
        self.last_ok_result: QueryResult | None = None

    def execute(self, call: ToolCall) -> ToolResult:
        handler = getattr(self, f"_tool_{call.name}", None)
        if handler is None:
            return ToolResult(call.id, call.name, f"Unknown tool {call.name!r}.", is_error=True)
        try:
            content, is_error = handler(**call.args)
        except TypeError as e:  # wrong/missing arguments from the model
            content, is_error = f"Bad arguments for {call.name}: {e}", True
        return ToolResult(call.id, call.name, content, is_error)

    def _tool_list_tables(self) -> tuple[str, bool]:
        return schema.list_tables_text(self.con), False

    def _tool_describe_table(self, table: str) -> tuple[str, bool]:
        text = schema.describe_table(self.con, table)
        if text is None:
            return (
                f"Unknown table {table!r}. Available: {', '.join(sorted(self.allowed_tables))}"
            ), True
        return text, False

    def _tool_run_sql(self, sql: str) -> tuple[str, bool]:
        result = run_query(self.con, sql, self.allowed_tables)
        if not result.error:
            self.last_ok_sql, self.last_ok_result = sql, result
        return format_result(result), bool(result.error)

    def _tool_final_answer(self, sql: str, answer: str) -> tuple[str, bool]:
        result = run_query(self.con, sql, self.allowed_tables)
        if result.error:
            # Not accepted: the model gets the error and must fix the query.
            return f"Final SQL failed, fix it and call final_answer again. {result.error}", True
        self.final = {"sql": sql, "answer": answer, "result": result}
        return "Accepted.", False
