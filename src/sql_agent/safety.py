"""SQL safety: only let the agent run a single, read-only SELECT on known tables.

The model writes SQL we did not review, so we treat it like untrusted user input.
Defense in depth — three independent layers, each enough to stop a write on its own:

1. **This validator** (AST-based, via sqlglot): one statement, a query (SELECT/UNION/CTE)
   at the root, no write/DDL/admin node anywhere in the tree, only allow-listed tables,
   no dangerous functions.
2. **Read-only connection** with external access disabled (see warehouse.connect_read_only).
3. **Resource limits** at execution time: row cap and timeout (see tools.run_query).

Why an AST and not a regex? `"DELETE" in sql` blocks `SELECT 'deleted' AS status` (false
positive) and misses `dElEtE` or tricks in comments (false negative). Parsing tells us what
the statement *is*, not what text it contains.
"""

from __future__ import annotations

from dataclasses import dataclass

import sqlglot
from sqlglot import exp
from sqlglot.errors import ParseError

DIALECT = "duckdb"

# Node types that must never appear anywhere in the statement.
_FORBIDDEN_NAMES = [
    "Insert",
    "Update",
    "Delete",
    "Merge",
    "Create",
    "Drop",
    "Alter",
    "AlterTable",
    "TruncateTable",
    "Command",
    "Copy",
    "Pragma",
    "Attach",
    "Detach",
    "Set",
    "Use",
    "Install",
    "Load",
    "Transaction",
    "Commit",
    "Rollback",
    "Grant",
    "Revoke",
    "Export",
]
FORBIDDEN_NODES = tuple(getattr(exp, n) for n in _FORBIDDEN_NAMES if hasattr(exp, n))

# Functions that read files, the environment or run dynamic SQL.
FORBIDDEN_FUNCTIONS = {
    "getenv",
    "glob",
    "query",
    "query_table",
    "sniff_csv",
    "read_csv",
    "read_csv_auto",
    "read_parquet",
    "read_json",
    "read_json_auto",
    "read_text",
    "read_blob",
    "read_ndjson",
    "parquet_scan",
    "csv_scan",
    "current_setting",
}


@dataclass(frozen=True)
class Validation:
    ok: bool
    error: str | None = None
    sql: str | None = None  # normalized SQL when ok

    def __bool__(self) -> bool:
        return self.ok


def validate_sql(sql: str, allowed_tables: set[str]) -> Validation:
    """Check that `sql` is one read-only query over `allowed_tables`.

    Error messages are written for the LLM: they say what is wrong *and* what to do instead,
    because they are sent back to the model so it can correct itself.
    """
    if not sql or not sql.strip():
        return Validation(False, "Empty SQL. Write a single SELECT statement.")
    try:
        statements = [s for s in sqlglot.parse(sql, read=DIALECT) if s is not None]
    except ParseError as e:
        return Validation(False, f"SQL syntax error: {_first_line(e)}")

    if len(statements) != 1:
        return Validation(
            False,
            f"Expected exactly 1 statement, got {len(statements)}. "
            "Send one SELECT (no semicolon-separated batches).",
        )
    root = statements[0]

    if isinstance(root, FORBIDDEN_NODES) or not isinstance(root, exp.Query):
        return Validation(
            False,
            f"Only read-only SELECT queries are allowed, got "
            f"{root.key.upper()}. The warehouse is read-only.",
        )
    for node in root.walk():
        if isinstance(node, FORBIDDEN_NODES):
            return Validation(False, f"Forbidden operation inside the query: {node.key.upper()}.")
        if isinstance(node, exp.Func):
            name = _func_name(node)
            if name in FORBIDDEN_FUNCTIONS or name.startswith("read_"):
                return Validation(
                    False, f"Function {name}() is not allowed: query only the warehouse tables."
                )

    cte_names = {cte.alias_or_name.lower() for cte in root.find_all(exp.CTE)}
    allowed = {t.lower() for t in allowed_tables}
    for table in root.find_all(exp.Table):
        if not isinstance(table.this, exp.Identifier):
            return Validation(
                False,
                "Table functions and file paths are not allowed in FROM. "
                f"Use one of: {', '.join(sorted(allowed))}.",
            )
        name = table.name.lower()
        schema = (table.db or "").lower()
        if table.catalog or schema not in ("", "main"):
            return Validation(
                False,
                f"Only the main schema is available, got {table.sql(dialect=DIALECT)}. "
                f"Catalog queries are blocked: use the list_tables and describe_table tools.",
            )
        if name not in allowed and name not in cte_names:
            return Validation(
                False,
                f"Unknown table '{table.name}'. Available tables: {', '.join(sorted(allowed))}. "
                f"Use describe_table to see a table's columns.",
            )

    return Validation(True, sql=root.sql(dialect=DIALECT))


def _func_name(node: exp.Func) -> str:
    if isinstance(node, exp.Anonymous):
        return str(node.this).lower()
    return node.sql_name().lower()


def _first_line(e: Exception) -> str:
    return str(e).splitlines()[0][:300]
