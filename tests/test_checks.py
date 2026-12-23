"""Query checks inside the tools: join fan-out and text-value variants."""

import json
from pathlib import Path

import pytest

from sql_agent.agent import SQLAgent
from sql_agent.checks import QueryChecker
from sql_agent.llm.fake import ScriptedLLM, call

ALL = [
    c for f in ("evals/cases.json", "evals/cases_v2.json") for c in json.loads(Path(f).read_text())
]
FAN_OUT_TRAPS = {"ship_fanout_category", "ship_cost_pct_online"}


@pytest.fixture
def checker(con):
    return QueryChecker(con)


@pytest.mark.parametrize("case", [c for c in ALL if c["gold_sql"]], ids=lambda c: c["id"])
def test_no_fan_out_warning_on_correct_queries(checker, case):
    """False alarms cost steps and teach the model to ignore warnings."""
    assert checker.fan_out_warnings(case["gold_sql"]) == []


@pytest.mark.parametrize("cid", sorted(FAN_OUT_TRAPS))
def test_fan_out_warning_on_inflating_joins(checker, cid):
    naive = next(c["naive_sql"] for c in ALL if c["id"] == cid)
    (warning,) = checker.fan_out_warnings(naive)
    assert "fact_shipments.sales_key is not unique" in warning
    assert "fact_sales.revenue" in warning


def test_one_to_one_and_dimension_joins_are_fine(checker):
    # fact_returns has at most one row per sale; dimensions are unique on their key.
    sql = (
        "SELECT p.category, SUM(f.revenue), SUM(r.refund_amount) FROM fact_sales f "
        "JOIN dim_product p ON f.product_key = p.product_key "
        "LEFT JOIN fact_returns r ON r.sales_key = f.sales_key GROUP BY 1"
    )
    assert checker.fan_out_warnings(sql) == []


def test_summing_a_dimension_column_across_a_fact_join_is_flagged(checker):
    sql = (
        "SELECT SUM(p.list_price) FROM fact_sales f "
        "JOIN dim_product p ON f.product_key = p.product_key"
    )
    assert "SUM(dim_product.list_price) is inflated" in checker.fan_out_warnings(sql)[0]


def test_value_hint_lists_spelling_variants(checker):
    sql = "SELECT COUNT(*) FROM stg_customer_feedback WHERE city_raw ILIKE '%Tel Aviv%'"
    (hint,) = checker.value_hints(sql)
    assert "'Tel-Aviv' (16)" in hint and "4 spellings" in hint


def test_no_value_hint_for_clean_columns(checker):
    assert checker.value_hints("SELECT * FROM dim_product WHERE category = 'Books'") == []


def test_run_sql_result_carries_the_warnings(con):
    llm = ScriptedLLM(
        [
            call(
                "run_sql", sql="SELECT COUNT(*) FROM stg_customer_feedback WHERE topic = 'Delivery'"
            ),
            call("final_answer", sql="SELECT 1", answer="done"),
        ]
    )
    res = SQLAgent(llm, con).ask("q")
    result = next(e.detail for e in res.trace if e.kind == "tool_result")
    assert "⚠ Value check" in result and "'DELIVERY '" in result


def test_final_answer_with_fan_out_is_sent_back_once(con):
    naive = next(c["naive_sql"] for c in ALL if c["id"] == "ship_fanout_category")
    gold = next(c["gold_sql"] for c in ALL if c["id"] == "ship_fanout_category")
    llm = ScriptedLLM(
        [call("final_answer", sql=naive, answer="x"), call("final_answer", sql=gold, answer="y")]
    )
    res = SQLAgent(llm, con).ask("Revenue and shipping per category?")
    assert res.status == "ok" and res.sql == gold
    assert res.check_bounces == 1 and res.sql_errors == 0
