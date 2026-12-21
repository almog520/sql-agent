"""Schema context: describe the warehouse to the LLM in a compact, information-dense text.

The LLM has never seen *your* database. Everything it knows about table names, columns,
join keys and what values look like comes from this text. Three things matter most:

1. **Structure** – tables, columns, types, primary and foreign keys (how to join).
2. **Meaning** – business descriptions (stored as SQL COMMENTs), e.g. "revenue is net of discount".
3. **Values** – sample values for text columns, so the model writes `country = 'USA'`
   and not `country = 'United States'`.

It is read live from the database (not hard-coded), so it never drifts from the real schema.
"""

from __future__ import annotations

from dataclasses import dataclass, field

import duckdb

MAX_LISTED_VALUES = 12  # list all values of a text column if it has at most this many
EXAMPLE_VALUES = 3  # otherwise show a few examples


@dataclass
class Column:
    name: str
    type: str
    comment: str | None = None
    is_pk: bool = False
    fk: str | None = None  # "table.column"
    values: list[str] = field(default_factory=list)
    values_complete: bool = False


@dataclass
class Table:
    name: str
    comment: str | None
    row_count: int
    columns: list[Column]


def introspect(con: duckdb.DuckDBPyConnection) -> list[Table]:
    """Read tables, columns, keys, comments and sample values from the live database."""
    tables = []
    for name, comment, rows in con.execute(
        "SELECT table_name, comment, estimated_size FROM duckdb_tables() "
        "WHERE schema_name = 'main' ORDER BY table_name"
    ).fetchall():
        pks, fks = set(), {}
        for ctype, cols, ref_table, ref_cols in con.execute(
            "SELECT constraint_type, constraint_column_names, referenced_table, "
            "referenced_column_names FROM duckdb_constraints() WHERE table_name = ?",
            [name],
        ).fetchall():
            if ctype == "PRIMARY KEY":
                pks.update(cols)
            elif ctype == "FOREIGN KEY":
                fks[cols[0]] = f"{ref_table}.{ref_cols[0]}"

        columns = []
        for col, dtype, col_comment in con.execute(
            "SELECT column_name, data_type, comment FROM duckdb_columns() "
            "WHERE table_name = ? ORDER BY column_index",
            [name],
        ).fetchall():
            c = Column(col, dtype, col_comment, col in pks, fks.get(col))
            if dtype == "VARCHAR" and not col.endswith("_name"):
                distinct = [
                    r[0]
                    for r in con.execute(
                        f'SELECT DISTINCT "{col}" FROM "{name}" ORDER BY 1 LIMIT ?',
                        [MAX_LISTED_VALUES + 1],
                    ).fetchall()
                ]
                c.values_complete = len(distinct) <= MAX_LISTED_VALUES
                c.values = distinct if c.values_complete else distinct[:EXAMPLE_VALUES]
            columns.append(c)
        tables.append(Table(name, comment, rows, columns))
    return tables


def render(tables: list[Table]) -> str:
    """Render tables as compact annotated DDL-like text (what goes into the prompt)."""
    out = []
    for t in tables:
        out.append(f"TABLE {t.name}  -- {t.comment or ''} (~{t.row_count:,} rows)")
        for c in t.columns:
            line = f"  {c.name} {c.type}"
            if c.is_pk:
                line += " PRIMARY KEY"
            if c.fk:
                line += f" -> {c.fk}"
            notes = []
            if c.comment:
                notes.append(c.comment)
            if c.values:
                vals = ", ".join(repr(v) for v in c.values)
                notes.append(f"values: {vals}" if c.values_complete else f"e.g. {vals}")
            if notes:
                line += "  -- " + " | ".join(notes)
            out.append(line)
        out.append("")
    return "\n".join(out).rstrip() + "\n"


def schema_text(con: duckdb.DuckDBPyConnection) -> str:
    return render(introspect(con))


def table_names(con: duckdb.DuckDBPyConnection) -> list[str]:
    return [t.name for t in introspect(con)]


def describe_table(con: duckdb.DuckDBPyConnection, table: str) -> str | None:
    """Schema text for one table (used by the describe_table tool), or None if unknown."""
    matches = [t for t in introspect(con) if t.name == table.lower()]
    return render(matches) if matches else None


def list_tables_text(con: duckdb.DuckDBPyConnection) -> str:
    return "\n".join(f"{t.name}: {t.comment or ''}" for t in introspect(con))
