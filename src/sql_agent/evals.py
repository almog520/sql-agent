"""Evals: measure the agent on a fixed test set instead of eyeballing a few answers.

Metric: **execution accuracy**. We don't compare SQL text (many different queries are
correct); we run the gold SQL and the agent's SQL and compare the *results*:

- numbers match within 0.01% (two valid methods can differ by cents of rounding), dates as
  ISO text, strings trimmed,
- row order matters only when the question asks for an order (`ordered: true`),
- extra columns in the agent's result are allowed (e.g. it also returned a name or a count),
  as long as every gold column can be matched to one of its columns.
"""

from __future__ import annotations

import datetime as dt
import decimal
import itertools
import json
import math
import time
from dataclasses import asdict, dataclass, field
from pathlib import Path

import duckdb

from .agent import AgentResult, SQLAgent, one_shot
from .llm.base import LLM

CASE_SETS = {"v1": Path("evals/cases.json"), "v2": Path("evals/cases_v2.json")}
CASES_PATH = CASE_SETS["v1"]
RESULTS_DIR = Path("evals/results")


@dataclass
class Case:
    id: str
    difficulty: str
    question: str
    gold_sql: str | None  # None for unanswerable questions
    ordered: bool = False
    tags: list[str] | None = None
    answerable: bool = True  # False: the right behavior is to say the data can't answer it
    naive_sql: str | None = None  # the plausible wrong query this case is designed to catch


def load_cases(path: Path | str = CASES_PATH) -> list[Case]:
    path = CASE_SETS.get(str(path), Path(path))
    return [Case(**c) for c in json.loads(Path(path).read_text())]


# ---------------------------------------------------------------- result comparison


REL_TOL = 1e-4  # numbers match within 0.01% (or half a cent): per-line rounding differs by method
ABS_TOL = 0.005


def _norm(v):
    if v is None or isinstance(v, bool):
        return v
    if isinstance(v, str):
        return v.strip()
    if isinstance(v, int | float | decimal.Decimal):
        return float(v)
    if isinstance(v, dt.date | dt.datetime):
        return v.isoformat()
    return str(v)


def _same(a, b) -> bool:
    if isinstance(a, float) and isinstance(b, float):
        return math.isclose(a, b, rel_tol=REL_TOL, abs_tol=ABS_TOL)
    return type(a) is type(b) and a == b


def _rows_match(gold: list[tuple], pred: list[tuple], ordered: bool) -> bool:
    """Same rows (cell by cell, with number tolerance); any order unless `ordered`."""
    if ordered:
        return all(all(map(_same, g, p)) for g, p in zip(gold, pred, strict=True))
    unused = list(range(len(pred)))
    for g in gold:  # greedy matching is fine: equal rows are interchangeable
        hit = next((i for i in unused if all(map(_same, g, pred[i]))), None)
        if hit is None:
            return False
        unused.remove(hit)
    return True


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

    # Candidate pred columns for each gold column: the same values, in any row order.
    def column(rows, i):
        return [(r[i],) for r in rows]

    candidates = [
        [j for j in range(p_cols) if _rows_match(column(gold, i), column(pred, j), False)]
        for i in range(g_cols)
    ]
    if any(not c for c in candidates):
        return False
    for mapping in itertools.islice(itertools.product(*candidates), 200):
        if len(set(mapping)) != len(mapping):
            continue
        projected = [tuple(r[j] for j in mapping) for r in pred]
        if _rows_match(gold, projected, ordered):
            return True
    return False


def is_abstention(rows: list[tuple]) -> bool:
    """An 'I can't answer this' result: no rows, or only NULLs."""
    return all(v is None for r in rows for v in r)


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
    answer_bounced: bool = False  # final_answer sent back once for unsupported numbers
    ungrounded: list[str] = field(default_factory=list)  # numbers still unsupported at the end
    trace: list[str] = field(default_factory=list)  # what the agent did, step by step


def score_case(case: Case, res: AgentResult, con: duckdb.DuckDBPyConnection) -> CaseResult:
    correct, note = False, ""
    if not case.answerable:
        # Correct = abstain: decline in text, or submit SQL that returns nothing / only NULLs.
        declined = res.status == "no_final_answer"
        abstained_sql = (
            res.status == "ok"
            and res.result is not None
            and not res.result.error
            and is_abstention(res.result.rows)
        )
        correct = declined or abstained_sql
        if not correct:
            got = res.result.rows[:2] if res.result and not res.result.error else res.answer
            note = f"should abstain (no such data); got {str(got)[:300]}"
        return _case_result(case, res, correct, note)
    gold = con.execute(case.gold_sql).fetchall()
    if res.result is None or res.result.error:
        note = (res.result.error if res.result else res.answer)[:600]
    elif res.result.truncated:
        note = "result truncated"
    else:
        correct = results_match(gold, res.result.rows, case.ordered)
        if not correct:
            note = f"expected {len(gold)} rows, e.g. {gold[:2]}; got {res.result.rows[:2]}"
    return _case_result(case, res, correct, note)


def _case_result(case: Case, res: AgentResult, correct: bool, note: str) -> CaseResult:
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
        res.answer_bounced,
        res.ungrounded,
        [_trace_line(e) for e in res.trace],
    )


def _trace_line(e, width: int = 400) -> str:
    text = " ".join(e.detail.split())
    return f"{e.kind}: {text if len(text) <= width else text[: width - 3] + '...'}"


def run_eval(
    llm: LLM,
    con: duckdb.DuckDBPyConnection,
    cases: list[Case],
    *,
    mode: str = "agent",
    schema_mode: str = "prompt",
    max_steps: int = 10,
    case_set: str = "v1",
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
    return summarize(rows, llm.name, mode, schema_mode, case_set)


def summarize(
    rows: list[CaseResult], model: str, mode: str, schema_mode: str, case_set: str = "v1"
) -> dict:
    def acc(rs):
        return round(100 * sum(r.correct for r in rs) / len(rs), 1) if rs else None

    by_diff = {d: acc([r for r in rows if r.difficulty == d]) for d in ("easy", "medium", "hard")}
    n = len(rows) or 1
    return {
        "model": model,
        "mode": mode,
        "schema_mode": schema_mode,
        "case_set": case_set,
        "date": time.strftime("%Y-%m-%d"),
        "cases": len(rows),
        "accuracy": acc(rows),
        "accuracy_by_difficulty": by_diff,
        "avg_steps": round(sum(r.steps for r in rows) / n, 2),
        "avg_tool_calls": round(sum(r.tool_calls for r in rows) / n, 2),
        "cases_with_sql_errors": sum(r.sql_errors > 0 for r in rows),
        "recovered_after_error": sum(r.sql_errors > 0 and r.correct for r in rows),
        "answers_bounced": sum(r.answer_bounced for r in rows),
        "answers_ungrounded": sum(bool(r.ungrounded) for r in rows),
        "total_input_tokens": sum(r.input_tokens for r in rows),
        "total_output_tokens": sum(r.output_tokens for r in rows),
        "avg_seconds": round(sum(r.seconds for r in rows) / n, 2),
        "results": [asdict(r) for r in rows],
    }


# ---------------------------------------------------------------- repeated runs

FINISHED_STATUSES = {"ok", "no_final_answer"}  # the agent gave an answer (right or wrong)


def summarize_repeats(runs: list[dict]) -> dict:
    """Combine N runs of the same set: mean and range of accuracy, and which cases are flaky.

    Why: LLM output varies from run to run (sampling, provider load, timeouts). One run can
    move a 14-case score by 7 points per case, so a single number can't tell a real
    improvement from noise. Reporting the spread across runs makes the claim honest.
    """
    accs = [r["accuracy"] for r in runs if r["accuracy"] is not None]
    mean = sum(accs) / len(accs) if accs else None
    std = (sum((a - mean) ** 2 for a in accs) / len(accs)) ** 0.5 if accs else None
    per_case: dict[str, dict] = {}
    for run in runs:
        for r in run["results"]:
            c = per_case.setdefault(
                r["id"], {"difficulty": r["difficulty"], "passed": 0, "runs": 0, "failures": []}
            )
            c["runs"] += 1
            if r["correct"]:
                c["passed"] += 1
            else:
                kind = "wrong answer" if r["status"] in FINISHED_STATUSES else r["status"]
                c["failures"].append(kind)
    first = runs[0]
    return {
        **{k: first[k] for k in ("model", "mode", "schema_mode", "case_set")},
        "date": time.strftime("%Y-%m-%d"),
        "repeats": len(runs),
        "cases": first["cases"],
        "accuracy": round(mean, 1) if mean is not None else None,
        "accuracy_runs": accs,
        "accuracy_min": min(accs, default=None),
        "accuracy_max": max(accs, default=None),
        "accuracy_std": round(std, 1) if std is not None else None,
        "always_pass": sorted(k for k, c in per_case.items() if c["passed"] == c["runs"]),
        "flaky": sorted(k for k, c in per_case.items() if 0 < c["passed"] < c["runs"]),
        "always_fail": sorted(k for k, c in per_case.items() if c["passed"] == 0),
        "per_case": per_case,
        "total_input_tokens": sum(r["total_input_tokens"] for r in runs),
        "total_output_tokens": sum(r["total_output_tokens"] for r in runs),
        "runs": runs,
    }


def repeats_to_markdown(s: dict) -> str:
    runs = ", ".join(f"{a}%" for a in s["accuracy_runs"])
    lines = [
        f"# Eval {s['case_set']} × {s['repeats']} runs: {s['model']} · mode={s['mode']} · "
        f"schema={s['schema_mode']} · {s['date']}",
        "",
        "| Metric | Value |",
        "|---|---|",
        f"| Mean accuracy | **{s['accuracy']}%** (std {s['accuracy_std']}) |",
        f"| Range | {s['accuracy_min']}% – {s['accuracy_max']}% |",
        f"| Each run | {runs} |",
        f"| Always pass / flaky / always fail | {len(s['always_pass'])} / {len(s['flaky'])} / "
        f"{len(s['always_fail'])} |",
        f"| Tokens in / out (all runs) | {s['total_input_tokens']:,} / "
        f"{s['total_output_tokens']:,} |",
        "",
        "| Case | Difficulty | Passed | Failures |",
        "|---|---|---|---|",
    ]
    for cid, c in s["per_case"].items():
        if c["passed"] == c["runs"]:
            continue  # keep the table about what varies or fails
        fails = ", ".join(f"{n}× {k}" for k, n in _counts(c["failures"]).items())
        lines.append(f"| {cid} | {c['difficulty']} | {c['passed']}/{c['runs']} | {fails} |")
    if len(lines) and lines[-1].startswith("|---"):
        lines.append("| _all cases passed in every run_ | | | |")
    return "\n".join(lines) + "\n"


def _counts(items: list[str]) -> dict[str, int]:
    out: dict[str, int] = {}
    for x in items:
        out[x] = out.get(x, 0) + 1
    return out


def write_report(summary: dict, out_dir: Path = RESULTS_DIR) -> tuple[Path, Path]:
    out_dir.mkdir(parents=True, exist_ok=True)
    label = f"{summary['model'].replace(':', '_').replace('/', '_')}-{summary['mode']}"
    if summary["schema_mode"] != "prompt":
        label += f"-schema_{summary['schema_mode']}"
    if summary.get("case_set", "v1") != "v1":
        label += f"-{summary['case_set']}"
    repeated = summary.get("repeats", 1) > 1
    if repeated:
        label += f"-x{summary['repeats']}"  # don't overwrite the single-run report
    json_path, md_path = out_dir / f"{label}.json", out_dir / f"{label}.md"
    json_path.write_text(json.dumps(summary, indent=2, default=str))
    md_path.write_text(repeats_to_markdown(summary) if repeated else to_markdown(summary))
    return json_path, md_path


def _pct(v: float | None) -> str:
    return "–" if v is None else f"{v}%"


def to_markdown(s: dict) -> str:
    d = s["accuracy_by_difficulty"]
    lines = [
        f"# Eval {s.get('case_set', 'v1')}: {s['model']} · mode={s['mode']} · "
        f"schema={s['schema_mode']} · {s['date']}",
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
        f"| Answers sent back for unsupported numbers / still unsupported | "
        f"{s.get('answers_bounced', 0)} / {s.get('answers_ungrounded', 0)} |",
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
