"""Evals: measure the agent on a fixed test set instead of eyeballing a few answers.

Metric: **execution accuracy**. We don't compare SQL text (many different queries are
correct); we run the gold SQL and the agent's SQL and compare the *results*:

- values are normalized (numbers rounded to 2 decimals, dates as ISO text),
- row order matters only when the question asks for an order (`ordered: true`),
- extra columns in the agent's result are allowed (e.g. it also returned a name or a count),
  as long as every gold column can be matched to one of its columns.
"""

from __future__ import annotations

import datetime as dt
import decimal
import itertools
import json
import time
from dataclasses import asdict, dataclass
from pathlib import Path

import duckdb

from .agent import AgentResult, SQLAgent, one_shot
from .llm.base import LLM

CASES_PATH = Path("evals/cases.json")
RESULTS_DIR = Path("evals/results")


@dataclass
class Case:
    id: str
    difficulty: str
    question: str
    gold_sql: str
    ordered: bool = False
    tags: list[str] | None = None


def load_cases(path: Path = CASES_PATH) -> list[Case]:
    return [Case(**c) for c in json.loads(Path(path).read_text())]


# ---------------------------------------------------------------- result comparison


def _norm(v):
    if isinstance(v, bool) or v is None or isinstance(v, str):
        return v.strip() if isinstance(v, str) else v
    if isinstance(v, int | float | decimal.Decimal):
        return round(float(v), 2) + 0.0  # + 0.0 turns -0.0 into 0.0
    if isinstance(v, dt.date | dt.datetime):
        return v.isoformat()
    return str(v)


def _key(row: tuple) -> str:
    return repr(row)


def results_match(gold: list[tuple], pred: list[tuple], ordered: bool) -> bool:
    """True if `pred` contains the gold answer (see module docstring for the rules)."""
    gold = [tuple(_norm(v) for v in r) for r in gold]
    pred = [tuple(_norm(v) for v in r) for r in pred]
    if len(gold) != len(pred):
        return False
    if not gold:
        return True
    g_cols, p_cols = len(gold[0]), len(pred[0])
    if p_cols < g_cols:
        return False

    # Candidate pred columns for each gold column: same multiset of values.
    def col(rows, i):
        return sorted(map(_key, (r[i] for r in rows)))

    candidates = [[j for j in range(p_cols) if col(pred, j) == col(gold, i)] for i in range(g_cols)]
    if any(not c for c in candidates):
        return False
    for mapping in itertools.islice(itertools.product(*candidates), 200):
        if len(set(mapping)) != len(mapping):
            continue
        projected = [tuple(r[j] for j in mapping) for r in pred]
        if ordered and projected == gold:
            return True
        if not ordered and sorted(map(_key, projected)) == sorted(map(_key, gold)):
            return True
    return False


# ---------------------------------------------------------------- running


@dataclass
class CaseResult:
    id: str
    difficulty: str
    question: str
    correct: bool
    status: str
    steps: int
    tool_calls: int
    sql_errors: int
    input_tokens: int
    output_tokens: int
    seconds: float
    sql: str | None
    answer: str
    note: str = ""


def score_case(case: Case, res: AgentResult, con: duckdb.DuckDBPyConnection) -> CaseResult:
    gold = con.execute(case.gold_sql).fetchall()
    correct, note = False, ""
    if res.result is None or res.result.error:
        note = (res.result.error if res.result else res.answer)[:600]
    elif res.result.truncated:
        note = "result truncated"
    else:
        correct = results_match(gold, res.result.rows, case.ordered)
        if not correct:
            note = f"expected {len(gold)} rows, e.g. {gold[:2]}; got {res.result.rows[:2]}"
    return CaseResult(
        case.id,
        case.difficulty,
        case.question,
        correct,
        res.status,
        res.steps,
        res.tool_calls,
        res.sql_errors,
        res.usage.input_tokens,
        res.usage.output_tokens,
        round(res.seconds, 2),
        res.sql,
        res.answer,
        note,
    )


def run_eval(
    llm: LLM,
    con: duckdb.DuckDBPyConnection,
    cases: list[Case],
    *,
    mode: str = "agent",
    schema_mode: str = "prompt",
    max_steps: int = 10,
    progress=print,
) -> dict:
    agent = SQLAgent(llm, con, max_steps=max_steps, schema_mode=schema_mode)
    rows: list[CaseResult] = []
    for i, case in enumerate(cases, 1):
        progress(f"[{i}/{len(cases)}] {case.id} ...")
        res = agent.ask(case.question) if mode == "agent" else one_shot(llm, con, case.question)
        cr = score_case(case, res, con)
        rows.append(cr)
        progress(
            f"[{i}/{len(cases)}] {'PASS' if cr.correct else 'FAIL'} {case.id} "
            f"(steps={cr.steps}, sql_errors={cr.sql_errors}, {cr.seconds}s) {cr.note[:400]}"
        )
        # Two API failures in a row (quota, auth, bad model): the rest would fail the same way.
        if len(rows) >= 2 and all(r.status == "error" for r in rows[-2:]):
            progress("Stopping early: the last 2 cases failed with API errors (see notes).")
            break
    return summarize(rows, llm.name, mode, schema_mode)


def summarize(rows: list[CaseResult], model: str, mode: str, schema_mode: str) -> dict:
    def acc(rs):
        return round(100 * sum(r.correct for r in rs) / len(rs), 1) if rs else None

    by_diff = {d: acc([r for r in rows if r.difficulty == d]) for d in ("easy", "medium", "hard")}
    n = len(rows) or 1
    return {
        "model": model,
        "mode": mode,
        "schema_mode": schema_mode,
        "date": time.strftime("%Y-%m-%d"),
        "cases": len(rows),
        "accuracy": acc(rows),
        "accuracy_by_difficulty": by_diff,
        "avg_steps": round(sum(r.steps for r in rows) / n, 2),
        "avg_tool_calls": round(sum(r.tool_calls for r in rows) / n, 2),
        "cases_with_sql_errors": sum(r.sql_errors > 0 for r in rows),
        "recovered_after_error": sum(r.sql_errors > 0 and r.correct for r in rows),
        "total_input_tokens": sum(r.input_tokens for r in rows),
        "total_output_tokens": sum(r.output_tokens for r in rows),
        "avg_seconds": round(sum(r.seconds for r in rows) / n, 2),
        "results": [asdict(r) for r in rows],
    }


def write_report(summary: dict, out_dir: Path = RESULTS_DIR) -> tuple[Path, Path]:
    out_dir.mkdir(parents=True, exist_ok=True)
    label = f"{summary['model'].replace(':', '_').replace('/', '_')}-{summary['mode']}"
    if summary["schema_mode"] != "prompt":
        label += f"-schema_{summary['schema_mode']}"
    json_path, md_path = out_dir / f"{label}.json", out_dir / f"{label}.md"
    json_path.write_text(json.dumps(summary, indent=2, default=str))
    md_path.write_text(to_markdown(summary))
    return json_path, md_path


def _pct(v: float | None) -> str:
    return "–" if v is None else f"{v}%"


def to_markdown(s: dict) -> str:
    d = s["accuracy_by_difficulty"]
    lines = [
        f"# Eval: {s['model']} · mode={s['mode']} · schema={s['schema_mode']} · {s['date']}",
        "",
        "| Metric | Value |",
        "|---|---|",
        f"| Execution accuracy | **{s['accuracy']}%** ({s['cases']} cases) |",
        "| Easy / medium / hard | "
        + " / ".join(_pct(d[k]) for k in ("easy", "medium", "hard"))
        + " |",
        f"| Avg LLM steps / tool calls | {s['avg_steps']} / {s['avg_tool_calls']} |",
        f"| Cases with a SQL error → recovered | {s['cases_with_sql_errors']} → "
        f"{s['recovered_after_error']} |",
        f"| Tokens in / out (total) | {s['total_input_tokens']:,} / {s['total_output_tokens']:,} |",
        f"| Avg seconds per question | {s['avg_seconds']} |",
        "",
        "| Case | Difficulty | Result | Steps | SQL errors | Note |",
        "|---|---|---|---|---|---|",
    ]
    for r in s["results"]:
        note = r["note"].replace("|", "\\|").replace("\n", " ")[:120]
        lines.append(
            f"| {r['id']} | {r['difficulty']} | {'✅' if r['correct'] else '❌'} | "
            f"{r['steps']} | {r['sql_errors']} | {note} |"
        )
    return "\n".join(lines) + "\n"
