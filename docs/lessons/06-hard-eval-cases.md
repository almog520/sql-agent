# Lesson 6: Hard eval cases (traps and unanswerable questions)

## The concept

Our first eval scored **100%** for both the agent and a one-shot baseline. An eval that
everything passes is **saturated**: it can't tell a better prompt from a worse one, and it
can't show what the agent loop adds. To measure again, you need cases that a reasonable but
careless solution gets **wrong**.

Three kinds of hard case:

1. **Traps**: there is a *plausible wrong query* that runs fine and returns a believable
   number. The model only gets it right if it checks the data or reads the schema closely.
2. **Messy data**: the real world. Free text typed by people, NULLs, one-to-many joins.
3. **Unanswerable questions**: the data doesn't contain the answer. The correct behavior is
   to **abstain** ("there is no marketing data"), not to invent a number from the closest table.

## Example from this repo

`stg_customer_feedback.city_raw` is typed by customers:

```sql
SELECT city_raw, COUNT(*) FROM stg_customer_feedback
WHERE lower(city_raw) LIKE '%tel%' GROUP BY 1;
-- Tel Aviv 88 | tel aviv 18 | Tel-Aviv 16 | 'TEL AVIV ' 15
```

Question: *"How many feedback entries came from Tel Aviv?"*

| Query | Result |
|---|---|
| Naive: `WHERE city_raw = 'Tel Aviv'` | 88 ❌ |
| Gold: `WHERE lower(replace(trim(city_raw), '-', ' ')) = 'tel aviv'` | 137 ✅ |

A one-shot model can't see the values, so it will probably write the naive query. The agent
can run `SELECT DISTINCT city_raw` first (step 2 of its prompt) and notice the variants.
**This is exactly the kind of question where a loop should beat one-shot**, and v2 tests that.

**Fan-out** (the real one this time): a sale line can be split into several shipments. So

```sql
SELECT category, SUM(f.revenue), SUM(s.shipping_cost)
FROM fact_sales f JOIN dim_product p ... JOIN fact_shipments s ON s.sales_key = f.sales_key
GROUP BY category;
```

repeats a sale's revenue once per shipment and inflates revenue by up to 40%. The fix is to
aggregate each fact on its own (two CTEs), then join the totals.

## How we keep the eval honest

- Each trap case stores its `naive_sql`, and a test submits it and asserts it is scored
  **wrong**. If a data change ever makes the trap disappear, the test fails. In other words,
  the eval itself has tests.
- Unanswerable cases have no gold SQL. The scorer marks them correct only if the agent
  declines in text or submits `SELECT NULL`. Any real number is wrong.
- Numbers match within 0.01%, so two correct methods that round differently (a few cents
  apart over 10 million) both pass.

## Interview soundbite

"My first eval hit 100% for both the agent and a one-shot baseline, so it measured nothing.
I built a v2 set around concrete failure modes: dirty text, fan-out joins, NULLs, metric
definitions and unanswerable questions. Each trap stores the plausible wrong query, and a unit
test proves that query fails, so the cases can't silently become easy."

## Quiz

1. Why does a one-shot model likely fail the Tel Aviv question, while the agent has a chance?
2. In the fan-out example, which number is wrong (revenue or shipping cost) and why?
3. Why is it important to test that the *naive* query scores as wrong?

<details><summary>Answers</summary>

1. One-shot only sees the schema, not the values, so it guesses `= 'Tel Aviv'`. The agent can
   run `SELECT DISTINCT city_raw` first, see the spelling variants, and normalize them.
2. Revenue. It lives on `fact_sales`, and joining to the many-rows-per-sale `fact_shipments`
   repeats each sale's revenue once per shipment. Shipping cost is at the shipment grain, so
   its sum is right.
3. Otherwise a "hard" case might not be hard at all (e.g. the data has no variants), and you'd
   believe you were testing something you aren't.

</details>
