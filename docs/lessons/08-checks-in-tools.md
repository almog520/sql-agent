# Lesson 8: Put checks in the tools, not only in the prompt

## The concept

A prompt rule is a **suggestion**: the model applies it when it thinks the rule is relevant.
A check inside a tool is **enforced**: it runs on every call, and its message appears next
to the result the model is looking at. In an agent, the tools are where you can put
deterministic code around a non-deterministic model.

This is the same idea as SQL Server constraints versus a wiki page that says "please don't
insert duplicates". The wiki helps, but the constraint is what actually holds.

## What happened in this repo

Iteration 1 added prompt rules: "check text values before filtering" and "aggregate each
fact table before joining". The traces from eval #13 show:

- The model checked the values, but with `WHERE city_raw ILIKE '%Tel Aviv%'`. That's a
  biased search, so it never saw `Tel-Aviv`.
- On the fan-out questions, it explored `dim_product` and never checked the join grain.

Iteration 2 moved both rules into `checks.py`, which runs inside `run_sql` and `final_answer`.

## Example: the fan-out check uses the data, not table names

```
query:  SELECT p.category, SUM(f.revenue), SUM(s.shipping_cost)
        FROM fact_sales f JOIN dim_product p ON ... JOIN fact_shipments s ON s.sales_key = f.sales_key

check:  is fact_shipments.sales_key unique?   SELECT COUNT(sales_key) = COUNT(DISTINCT sales_key)
        → no. So every row on fact_sales' side of that join repeats.
        f.revenue is on that side → SUM(fact_sales.revenue) is inflated.

result: ... ⚠ Join check: fact_shipments.sales_key is not unique (one fact_sales row can match
        several fact_shipments rows), so this join repeats fact_sales rows and
        SUM(fact_sales.revenue) is inflated. Aggregate each table on its own first ...
```

`fact_sales JOIN dim_product` is not flagged, because `product_key` is unique in
`dim_product`. `fact_sales LEFT JOIN fact_returns` is not flagged either, because each sale
has at most one return. The rule is general: it never names `fact_shipments`.

## Measure the guardrail before you trust it

A check with false alarms is harmful: it costs steps, and it teaches the model to ignore
warnings. So before running a model, we ran the check on all 39 gold queries and about 70
real past queries. The first version raised 3 false alarms: in
`SUM(CASE WHEN d.year = 2024 THEN f.revenue END)`, it treated `d.year` as summed, though it
only filters. After the fix it raised 0 false alarms and caught 4 of 4 real errors, and a
test keeps it that way.

## Interview soundbite

"Prompt rules improved my eval from 71% to 79%. The traces showed the model skipping the
rules it didn't think applied. So I moved the two key checks into the tools: a join-grain
check that reads uniqueness from the data, and value linking for messy text. I measured them
on gold and real queries first (0 false positives), because a noisy guardrail trains the
model to ignore it."

## Quiz

1. Why can a rule in a tool be more reliable than the same rule in the system prompt?
2. Why does `fact_sales JOIN dim_product` not trigger the fan-out warning, while
   `fact_sales JOIN fact_shipments` does?
3. Why did we measure false alarms on correct queries before running the model?

<details><summary>Answers</summary>

1. The tool runs it on every query, without depending on the model's judgment, and shows
   the message right next to the result the model reads.
2. `product_key` is unique in `dim_product`, so each sale matches one product row and
   nothing repeats. `sales_key` is not unique in `fact_shipments`, so a sale with 3
   shipments appears 3 times and its revenue is summed 3 times.
3. False alarms cost steps, can push the model to "fix" a correct query, and teach it to
   ignore warnings. A guardrail must be precise before it helps.

</details>
