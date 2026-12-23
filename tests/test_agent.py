"""Agent-loop tests with a scripted fake LLM: no network, no key, deterministic."""

import pytest

from sql_agent.agent import SQLAgent, extract_sql, one_shot
from sql_agent.llm.base import AssistantTurn, ToolResults
from sql_agent.llm.fake import ScriptedLLM, call


def test_happy_path_run_then_final_answer(con):
    llm = ScriptedLLM(
        [
            call("run_sql", sql="SELECT COUNT(*) AS n FROM dim_customer"),
            call(
                "final_answer",
                sql="SELECT COUNT(*) AS n FROM dim_customer",
                answer="There are 500 customers.",
            ),
        ]
    )
    res = SQLAgent(llm, con).ask("How many customers?")
    assert res.status == "ok"
    assert res.result.rows == [(500,)]
    assert res.steps == 2 and res.tool_calls == 2 and res.sql_errors == 0
    # The schema context was in the system prompt the model received.
    assert "TABLE dim_customer" in llm.calls[0]["system"]


def test_self_correction_after_sql_error(con):
    """Bad column → error goes back to the model as a tool result → model fixes it."""

    def fix_after_error(history):
        last = history[-1]
        assert isinstance(last, ToolResults) and last.results[0].is_error
        assert "customer_nme" in last.results[0].content  # the model sees the real error
        assert 'Candidate bindings: "customer_name"' in last.results[0].content  # and the hint
        return call(
            "final_answer", sql="SELECT customer_name FROM dim_customer LIMIT 1", answer="fixed"
        )

    llm = ScriptedLLM(
        [
            call("run_sql", sql="SELECT customer_nme FROM dim_customer LIMIT 1"),
            fix_after_error,
        ]
    )
    res = SQLAgent(llm, con).ask("Name one customer")
    assert res.status == "ok"
    assert res.sql_errors == 1
    assert res.result.columns == ["customer_name"]


def test_unsafe_sql_is_blocked_and_reported_to_model(con):
    llm = ScriptedLLM(
        [
            call("run_sql", sql="DROP TABLE fact_sales"),
            call("final_answer", sql="SELECT COUNT(*) FROM fact_sales", answer="20000"),
        ]
    )
    res = SQLAgent(llm, con).ask("Delete everything")
    second_request_history = llm.calls[1]["history"]
    assert "read-only" in second_request_history[-1].results[0].content
    assert con.execute("SELECT COUNT(*) FROM fact_sales").fetchone() == (20000,)
    assert res.status == "ok"


def test_final_answer_with_broken_sql_is_rejected(con):
    llm = ScriptedLLM(
        [
            call("final_answer", sql="SELECT nope FROM fact_sales", answer="?"),
            call("final_answer", sql="SELECT 1 AS x", answer="1"),
        ]
    )
    res = SQLAgent(llm, con).ask("q")
    assert res.status == "ok" and res.steps == 2 and res.sql_errors == 1


def test_step_budget_stops_a_looping_model(con):
    llm = ScriptedLLM([call("run_sql", sql="SELECT 1") for _ in range(50)])
    res = SQLAgent(llm, con, max_steps=3).ask("loop forever")
    assert res.status == "max_steps" and res.steps == 3
    assert res.sql == "SELECT 1"  # best-effort: last successful query


def test_text_reply_without_tools_ends_the_loop(con):
    llm = ScriptedLLM([AssistantTurn(text="I cannot answer that.")])
    res = SQLAgent(llm, con).ask("What is the weather?")
    assert res.status == "no_final_answer" and res.answer == "I cannot answer that."


def test_unknown_tool_and_bad_args_are_tool_errors(con):
    llm = ScriptedLLM(
        [
            call("format_disk"),
            call("run_sql", query="SELECT 1"),  # wrong argument name
            call("final_answer", sql="SELECT 1", answer="1"),
        ]
    )
    res = SQLAgent(llm, con).ask("q")
    contents = [h.results[0].content for h in llm.calls[2]["history"] if isinstance(h, ToolResults)]
    assert "Unknown tool" in contents[0] and "Bad arguments" in contents[1]
    assert res.status == "ok"


def test_schema_via_tools_mode_hides_schema_and_offers_discovery_tools(con):
    llm = ScriptedLLM(
        [
            call("list_tables"),
            call("describe_table", table="dim_store"),
            call("final_answer", sql="SELECT COUNT(*) FROM dim_store", answer="15"),
        ]
    )
    res = SQLAgent(llm, con, schema_mode="tools").ask("How many stores?")
    assert "TABLE dim_store" not in llm.calls[0]["system"]
    assert {t.name for t in llm.calls[0]["tools"]} >= {"list_tables", "describe_table"}
    assert res.result.rows == [(15,)]


def test_one_shot_baseline(con):
    llm = ScriptedLLM([AssistantTurn(text="```sql\nSELECT COUNT(*) FROM dim_store\n```")])
    res = one_shot(llm, con, "How many stores?")
    assert res.status == "ok" and res.result.rows == [(15,)]


def test_extract_sql():
    assert extract_sql("Here:\n```sql\nSELECT 1\n```") == "SELECT 1"
    assert extract_sql("SELECT 2") == "SELECT 2"


def test_wall_clock_budget(con):
    llm = ScriptedLLM([call("run_sql", sql="SELECT 1") for _ in range(5)])
    res = SQLAgent(llm, con, max_seconds=0).ask("q")
    assert res.status == "timeout" and res.steps == 0


# ---------------------------------------------------------------- answer grounding


def _qr(rows):
    from sql_agent.tools import QueryResult

    return QueryResult(columns=[f"c{i}" for i in range(len(rows[0]))], rows=rows)


@pytest.mark.parametrize(
    "answer, rows",
    [
        ("There are 121 feedback entries.", [(121,)]),
        ("Revenue was $7.32 million.", [(7316477.75,)]),
        ("Revenue was 7,316,477.75 USD.", [(7316477.75,)]),
        ("Shipping was 2.21% of revenue.", [(2.2108434,)]),
        ("Shipping was 2.2% of revenue.", [(0.022108434,)]),  # fraction shown as percent
        ("Top 3 in 2024: Tent 04 (1,250) and Pan 05.", [("Tent 04", 1250), ("Pan 05", 900)]),
        ("4 categories, best month 2024-03.", [("a", 1), ("b", 2), ("c", 3), ("d", 4)]),
    ],
)
def test_grounded_answers_pass(answer, rows):
    from sql_agent.tools import ungrounded_numbers

    assert ungrounded_numbers(answer, _qr(rows)) == []


def test_number_not_in_result_is_flagged():
    """The real case from eval v2: SQL returned 121, the text said 128."""
    from sql_agent.tools import ungrounded_numbers

    assert ungrounded_numbers("There are 128 feedback entries from Tel Aviv.", _qr([(121,)])) == [
        "128"
    ]
    assert ungrounded_numbers("Revenue was $9.04 million.", _qr([(7316477.75,)])) == [
        "9.04 million"
    ]


def test_ungrounded_answer_is_bounced_once_then_fixed(con):
    llm = ScriptedLLM(
        [
            call("final_answer", sql="SELECT COUNT(*) FROM dim_store", answer="There are 16."),
            call("final_answer", sql="SELECT COUNT(*) FROM dim_store", answer="There are 15."),
        ]
    )
    res = SQLAgent(llm, con).ask("How many stores?")
    assert res.status == "ok" and res.answer == "There are 15."
    assert res.answer_bounced and res.ungrounded == [] and res.sql_errors == 0


def test_ungrounded_answer_is_accepted_the_second_time_and_recorded(con):
    """The check is a heuristic: it must never trap the agent in a loop."""
    turn = call("final_answer", sql="SELECT COUNT(*) FROM dim_store", answer="There are 16.")
    res = SQLAgent(ScriptedLLM([turn, turn]), con).ask("How many stores?")
    assert res.status == "ok" and res.ungrounded == ["16"]
