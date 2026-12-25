from decimal import Decimal

import pytest

from sql_agent import evals
from sql_agent.agent import SQLAgent
from sql_agent.llm.base import AssistantTurn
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


def test_cases_file_is_well_formed():  # v1
    cases = evals.load_cases()
    assert len(cases) >= 20
    assert len({c.id for c in cases}) == len(cases)
    assert {c.difficulty for c in cases} <= {"easy", "medium", "hard"}


ALL_CASES = [c for cs in ("v1", "v2") for c in evals.load_cases(cs)]
ANSWERABLE = [c for c in ALL_CASES if c.answerable]


def test_case_ids_are_unique_across_sets():
    assert len({c.id for c in ALL_CASES}) == len(ALL_CASES)
    assert all(c.gold_sql for c in ANSWERABLE)
    assert not any(c.gold_sql for c in ALL_CASES if not c.answerable)


@pytest.mark.parametrize("case", ANSWERABLE, ids=lambda c: c.id)
def test_gold_sql_is_safe_runs_and_is_not_empty(con, case):
    """Every gold query must pass the same safety checks as the agent and return rows."""
    from sql_agent import schema
    from sql_agent.safety import validate_sql

    assert validate_sql(case.gold_sql, set(schema.table_names(con))).ok
    rows = con.execute(case.gold_sql).fetchall()
    assert rows and all(v is not None for v in rows[0])


@pytest.mark.parametrize("case", ANSWERABLE, ids=lambda c: c.id)
def test_gold_sql_scores_as_correct_through_the_agent(con, case):
    """End-to-end check of the scorer: an agent that submits the gold SQL scores 100%."""
    llm = ScriptedLLM([call("final_answer", sql=case.gold_sql, answer="gold")])
    res = SQLAgent(llm, con).ask(case.question)
    assert evals.score_case(case, res, con).correct


@pytest.mark.parametrize("case", [c for c in ALL_CASES if c.naive_sql], ids=lambda c: c.id)
def test_each_trap_really_traps(con, case):
    """The plausible-but-wrong query must score as WRONG, or the case tests nothing."""
    turn = call("final_answer", sql=case.naive_sql, answer="naive")
    res = SQLAgent(ScriptedLLM([turn, turn]), con).ask(case.question)  # 2nd try: past bounces
    assert res.status == "ok"
    assert not evals.score_case(case, res, con).correct


@pytest.mark.parametrize("case", [c for c in ALL_CASES if not c.answerable], ids=lambda c: c.id)
def test_unanswerable_cases_reward_abstaining_only(con, case):
    def score(turn):
        return evals.score_case(case, SQLAgent(ScriptedLLM([turn]), con).ask(case.question), con)

    assert score(call("final_answer", sql="SELECT NULL", answer="No such data.")).correct
    assert score(AssistantTurn(text="The warehouse has no marketing or HR data.")).correct
    assert not score(
        call("final_answer", sql="SELECT COUNT(*) FROM dim_store", answer="15")
    ).correct


def test_match_tolerates_rounding_differences_between_valid_methods():
    assert evals.results_match([(347686.9155,)], [(347691.08,)], ordered=False)  # 0.001%
    assert not evals.results_match([(7422,)], [(7388,)], ordered=False)  # 0.5%: different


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


# ---------------------------------------------------------------- repeated runs


def _run(results):
    rows = [
        evals.CaseResult(cid, "hard", "q", ok, status, 2, 2, 0, 10, 1, 1.0, "SELECT 1", "a")
        for cid, ok, status in results
    ]
    return evals.summarize(rows, "fake", "agent", "prompt", "v2")


def test_repeats_report_mean_range_and_flaky_cases(tmp_path):
    runs = [
        _run([("a", True, "ok"), ("b", True, "ok"), ("c", False, "ok")]),
        _run([("a", True, "ok"), ("b", False, "timeout"), ("c", False, "ok")]),
        _run([("a", True, "ok"), ("b", True, "ok"), ("c", False, "ok")]),
    ]
    s = evals.summarize_repeats(runs)
    assert s["repeats"] == 3 and s["accuracy_runs"] == [66.7, 33.3, 66.7]
    assert s["accuracy"] == 55.6 and (s["accuracy_min"], s["accuracy_max"]) == (33.3, 66.7)
    assert s["always_pass"] == ["a"] and s["flaky"] == ["b"] and s["always_fail"] == ["c"]
    # A timeout is a different problem from a wrong answer, so they're counted apart.
    assert s["per_case"]["b"]["failures"] == ["timeout"]
    assert s["per_case"]["c"]["failures"] == ["wrong answer"] * 3

    json_path, md_path = evals.write_report(s, tmp_path)
    assert json_path.name == "fake-agent-v2-x3.json"  # doesn't overwrite the single-run report
    md = md_path.read_text()
    assert "× 3 runs" in md and "| b | hard | 2/3 | 1× timeout |" in md
    assert "| a |" not in md  # cases that always pass are left out of the table
