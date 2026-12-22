from decimal import Decimal

import pytest

from sql_agent import evals
from sql_agent.agent import SQLAgent
from sql_agent.llm.fake import ScriptedLLM, call


def test_match_ignores_order_types_and_rounding_when_unordered():
    gold = [("USA", Decimal("10.004")), ("UK", Decimal("5"))]
    pred = [("UK", 5.0), ("USA", 10.0)]
    assert evals.results_match(gold, pred, ordered=False)
    assert not evals.results_match(gold, pred, ordered=True)


def test_match_allows_extra_columns_in_any_position():
    gold = [("Tent 04", 1218)]
    pred = [(1, 1218, "Tent 04", "Sports")]
    assert evals.results_match(gold, pred, ordered=True)


def test_match_rejects_wrong_values_rows_or_missing_columns():
    assert not evals.results_match([(1,)], [(2,)], ordered=False)
    assert not evals.results_match([(1,), (2,)], [(1,)], ordered=False)
    assert not evals.results_match([("a", 1)], [(1,)], ordered=False)


def test_match_does_not_mix_values_across_rows():
    gold = [("a", 1), ("b", 2)]
    pred = [("a", 2), ("b", 1)]  # same column multisets, wrong pairing
    assert not evals.results_match(gold, pred, ordered=False)


def test_cases_file_is_well_formed():
    cases = evals.load_cases()
    assert len(cases) >= 20
    assert len({c.id for c in cases}) == len(cases)
    assert {c.difficulty for c in cases} <= {"easy", "medium", "hard"}


@pytest.mark.parametrize("case", evals.load_cases(), ids=lambda c: c.id)
def test_gold_sql_is_safe_runs_and_is_not_empty(con, case):
    """Every gold query must pass the same safety checks as the agent and return rows."""
    from sql_agent import schema
    from sql_agent.safety import validate_sql

    assert validate_sql(case.gold_sql, set(schema.table_names(con))).ok
    rows = con.execute(case.gold_sql).fetchall()
    assert rows and all(v is not None for v in rows[0])


@pytest.mark.parametrize("case", evals.load_cases(), ids=lambda c: c.id)
def test_gold_sql_scores_as_correct_through_the_agent(con, case):
    """End-to-end check of the scorer: an agent that submits the gold SQL scores 100%."""
    llm = ScriptedLLM([call("final_answer", sql=case.gold_sql, answer="gold")])
    res = SQLAgent(llm, con).ask(case.question)
    assert evals.score_case(case, res, con).correct


def test_summary_and_markdown(con):
    cases = evals.load_cases()[:2]
    llm = ScriptedLLM(
        [
            call("final_answer", sql=cases[0].gold_sql, answer="x"),
            call("final_answer", sql="SELECT 42", answer="y"),
        ]
    )
    summary = evals.run_eval(llm, con, cases, progress=lambda *_: None)
    assert summary["accuracy"] == 50.0
    md = evals.to_markdown(summary)
    assert "Execution accuracy" in md and "✅" in md and "❌" in md


def test_eval_stops_after_two_api_errors_in_a_row(con):
    class BrokenLLM:
        name = "broken"

        def chat(self, *a):
            raise RuntimeError("quota exhausted")

    summary = evals.run_eval(BrokenLLM(), con, evals.load_cases(), progress=lambda *_: None)
    assert summary["cases"] == 2
    assert all(r["status"] == "error" for r in summary["results"])
