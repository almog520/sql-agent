# Lesson 4 — Validation and self-correction

## The idea

Models make mistakes: a misspelled column, a wrong join, a filter that returns nothing. An
agent can fix many of them itself **if it sees feedback**. Two kinds:

1. **Hard errors**: the database or the validator rejects the query. We return the error text
   to the model as a tool result with `is_error=True` (we don't raise an exception), so it can
   read the message and retry.
2. **Soft signals**: the query runs but the result looks wrong (0 rows, NULLs, duplicated totals
   after a join). The system prompt tells the model to check the result before answering, and
   `format_result` adds a hint on empty results.

`final_answer` is also checked: its SQL is re-run, and if it fails the answer is **not
accepted** and the model has to fix it.

Error messages are written *for the model*: they say what's wrong **and** what to do, e.g.
`Unknown table 'sales'. Available tables: dim_customer, ..., fact_sales.`

## Example (from `tests/test_agent.py::test_self_correction_after_sql_error`)

```
LLM  → run_sql("SELECT customer_nme FROM dim_customer LIMIT 1")
tool → BinderException: Binder Error: Referenced column "customer_nme" not found in FROM clause!
       Candidate bindings: "customer_name", "customer_key", ...   (is_error=True)
LLM  → final_answer(sql="SELECT customer_name FROM dim_customer LIMIT 1", ...)
tool → Accepted.
```

The eval report counts this: **"Cases with a SQL error → recovered"**. It's a direct measure of
what self-correction is worth, and the one-shot baseline (no loop) can't recover at all.

## Classic soft errors: dropped rows and fan-out

`refund_pct_by_category` checks one of them. If you `INNER JOIN fact_returns` to `fact_sales`
and then `SUM(revenue)`, sales without a return drop out and the revenue is too small. Two
correct ways: `LEFT JOIN` the returns (what Gemini did in our first eval run, correct here
because each sale has at most one return), or aggregate revenue and refunds separately and
join the two results.

The related trap is **fan-out**: when one row on the left matches *many* rows on the right
(e.g. a sale with several return rows), every left-side value is repeated and sums are
inflated. Our data has no such one-to-many path from the facts, so the current eval set
doesn't test fan-out. That's a good case to add.

## Interview soundbite

> "Errors are data. A failed tool returns its message to the model, which usually fixes the query
> on the next step. I also check the final answer by re-running it, and I measure recovery in
> the evals. The loop's value shows up in the comparison with the one-shot baseline."

## Quiz

1. Why return a tool error to the model instead of raising an exception and stopping?
2. Give one example of a "soft" error that the database will not report.
3. Which eval number tells you whether self-correction is working?

<details><summary>Answers</summary>

1. The model can read the message and fix the query; stopping would turn a recoverable typo into
   a failed answer. (Real bugs in our own code still raise.)
2. An empty result from a wrongly spelled filter value; inflated sums from a one-to-many join
   (fan-out); NULLs from a LEFT JOIN on the wrong key; a top-N without ORDER BY.
3. "Cases with a SQL error → recovered" (and, more broadly, agent accuracy vs the one-shot
   baseline).
</details>
