"""Query checks that run inside the tools, on every query the agent writes.

Why here and not in the prompt: eval v2 showed that prompt rules are suggestions. The model
skipped the "check the grain" rule and explored text values with a filter that only found
what it expected. A check in the tool runs every time, at the moment the query is written,
and its message lands right next to the result the model is looking at.

Two checks, both general (they read the live data, not a list of known traps):

- **fan_out_warnings**: for each join `A.k = B.k`, is `k` unique in each table? If `k` repeats
  in B, every table on A's side of the join is repeated once per match, so SUM/AVG over their
  columns is inflated. This is the classic one-to-many join bug.
- **value_hints**: for a filter like `city = 'Tel Aviv'` or `ILIKE '%tel aviv%'`, list the
  column's values that look the same after normalizing (case, spaces, punctuation). This is
  called "value linking" in text-to-SQL research.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

import duckdb
import sqlglot
from sqlglot import exp

FAN_OUT_PREFIX = "Join check"
MAX_VALUES_SCANNED = 500  # value hints only for low-cardinality text columns


@dataclass
class _Edge:
    a: str  # table name
    a_col: str
    b: str
    b_col: str


@dataclass
class QueryChecker:
    """Caches uniqueness and value lookups per connection (the warehouse doesn't change)."""

    con: duckdb.DuckDBPyConnection
    _unique: dict[tuple[str, str], bool] = field(default_factory=dict)
    _columns: dict[str, dict[str, str]] | None = None  # table -> column -> type

    # ------------------------------------------------------------ helpers

    @property
    def columns(self) -> dict[str, dict[str, str]]:
        if self._columns is None:
            self._columns = {}
            rows = self.con.execute(
                "SELECT table_name, column_name, data_type FROM information_schema.columns "
                "WHERE table_schema = 'main'"
            ).fetchall()
            for t, c, typ in rows:
                self._columns.setdefault(t, {})[c] = typ
        return self._columns

    def is_unique(self, table: str, column: str) -> bool:
        key = (table, column)
        if key not in self._unique:
            # Identifiers come from our own catalog (checked below), never from model text.
            (ok,) = self.con.execute(
                f'SELECT COUNT("{column}") = COUNT(DISTINCT "{column}") FROM "{table}"'
            ).fetchone()
            self._unique[key] = bool(ok)
        return self._unique[key]

    def _known(self, table: str, column: str) -> bool:
        return column in self.columns.get(table, {})

    @staticmethod
    def _scope_tables(select: exp.Select) -> dict[str, str]:
        """alias (or name) -> real table name, for tables directly in this SELECT."""
        out = {}
        sources = [select.args.get("from_") or select.args.get("from")] + list(
            select.args.get("joins") or []
        )
        for src in sources:
            if src is None:
                continue
            t = src.this
            if isinstance(t, exp.Table) and t.name:
                out[t.alias_or_name] = t.name
        return out

    def _resolve(self, col: exp.Column, scope: dict[str, str]) -> str | None:
        """Which real table a column belongs to (None if unknown or ambiguous)."""
        if col.table:
            return scope.get(col.table)
        owners = {t for t in scope.values() if self._known(t, col.name)}
        return owners.pop() if len(owners) == 1 else None

    @staticmethod
    def _parse(sql: str) -> exp.Expression | None:
        try:
            return sqlglot.parse_one(sql, read="duckdb")
        except sqlglot.errors.ParseError:
            return None

    # ------------------------------------------------------------ fan-out

    def fan_out_warnings(self, sql: str) -> list[str]:
        tree = self._parse(sql)
        if tree is None:
            return []
        warnings: list[str] = []
        for select in tree.find_all(exp.Select):
            warnings += self._fan_out_in_select(select)
        return list(dict.fromkeys(warnings))

    def _fan_out_in_select(self, select: exp.Select) -> list[str]:
        scope = self._scope_tables(select)
        if len(scope) < 2:
            return []
        edges = []
        for join in select.args.get("joins") or []:
            on = join.args.get("on")
            for eq in on.find_all(exp.EQ) if on else []:
                left, right = eq.this, eq.expression
                if not (isinstance(left, exp.Column) and isinstance(right, exp.Column)):
                    continue
                ta, tb = self._resolve(left, scope), self._resolve(right, scope)
                if (
                    ta
                    and tb
                    and ta != tb
                    and self._known(ta, left.name)
                    and self._known(tb, right.name)
                ):
                    edges.append(_Edge(ta, left.name, tb, right.name))
        if not edges:
            return []

        summed = []  # (table, column, function) aggregated directly in this SELECT
        for agg in select.find_all(exp.Sum, exp.Avg):
            if agg.find_ancestor(exp.Select) is not select:
                continue
            for col in agg.find_all(exp.Column):
                if _in_condition(col, agg):
                    continue  # CASE WHEN d.year = 2024 THEN f.revenue: d.year only filters
                table = self._resolve(col, scope)
                if table:
                    summed.append((table, col.name, type(agg).__name__.upper()))

        out = []
        for e in edges:
            for many_t, many_c, one_t in ((e.b, e.b_col, e.a), (e.a, e.a_col, e.b)):
                if self.is_unique(many_t, many_c):
                    continue
                # many_c repeats in many_t: every row on one_t's side is repeated per match.
                repeated = _component(one_t, [x for x in edges if x is not e])
                for table, column, fn in summed:
                    if table in repeated:
                        out.append(
                            f"{FAN_OUT_PREFIX}: {many_t}.{many_c} is not unique (one {one_t} "
                            f"row can match several {many_t} rows), so this join repeats "
                            f"{one_t} rows and {fn}({table}.{column}) is inflated. Aggregate "
                            f"each table on its own first (one CTE or subquery each), then "
                            f"join the totals."
                        )
        return out

    # ------------------------------------------------------------ value hints

    def value_hints(self, sql: str) -> list[str]:
        tree = self._parse(sql)
        if tree is None:
            return []
        hints: list[str] = []
        for select in tree.find_all(exp.Select):
            scope = self._scope_tables(select)
            where = select.args.get("where")
            if not where:
                continue
            for cond in where.find_all(exp.EQ, exp.Like, exp.ILike, exp.In):
                if cond.find_ancestor(exp.Select) is not select:
                    continue
                cols = list(cond.this.find_all(exp.Column)) if cond.this else []
                literals = [
                    lit.this for lit in cond.find_all(exp.Literal) if lit.is_string and lit.this
                ]
                if len(cols) != 1 or not literals:
                    continue
                table = self._resolve(cols[0], scope)
                column = cols[0].name
                if not table or not self._known(table, column):
                    continue
                if self.columns[table][column] != "VARCHAR":
                    continue
                for lit in literals:
                    hint = self._variants_hint(table, column, lit, is_like="%" in lit)
                    if hint:
                        hints.append(hint)
        return list(dict.fromkeys(hints))

    def _variants_hint(self, table: str, column: str, literal: str, is_like: bool) -> str | None:
        rows = self.con.execute(
            f'SELECT "{column}", COUNT(*) FROM "{table}" GROUP BY 1 ORDER BY 2 DESC '
            f"LIMIT {MAX_VALUES_SCANNED + 1}"
        ).fetchall()
        if len(rows) > MAX_VALUES_SCANNED:
            return None
        target = _norm(literal)
        if not target:
            return None
        hits = [
            (v, n)
            for v, n in rows
            if isinstance(v, str) and (_norm(v) == target or (is_like and target in _norm(v)))
        ]
        if len(hits) < 2:
            return None  # one spelling: nothing to warn about
        shown = ", ".join(f"{v!r} ({n})" for v, n in hits[:8])
        return (
            f"Value check: {table}.{column} has {len(hits)} spellings that look like "
            f"{literal!r}: {shown}. Make sure your filter matches all of them (e.g. normalize "
            f"case, spaces and punctuation)."
        )


def _norm(s: str) -> str:
    return re.sub(r"[^0-9a-z]", "", s.lower())


def _in_condition(col: exp.Column, stop: exp.Expression) -> bool:
    """True if `col` sits in a WHEN/IF/FILTER condition below `stop`, not in the summed value."""
    node = col
    while node is not None and node is not stop:
        parent = node.parent
        if isinstance(parent, exp.If) and node is parent.args.get("this"):
            return True
        if isinstance(parent, exp.Where):
            return True
        node = parent
    return False


def _component(start: str, edges: list[_Edge]) -> set[str]:
    """Tables connected to `start` through the given join edges."""
    seen, todo = {start}, [start]
    while todo:
        t = todo.pop()
        for e in edges:
            for x, y in ((e.a, e.b), (e.b, e.a)):
                if x == t and y not in seen:
                    seen.add(y)
                    todo.append(y)
    return seen
