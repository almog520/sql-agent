# Lesson 5 — Evals: measuring an LLM system

## The idea

LLM outputs vary, and a change that fixes one question can break three others. **Evals** are the
unit tests of an LLM system: a fixed set of inputs with known-good outputs, scored automatically,
re-run after every change (prompt, model, schema text, tool).

For text-to-SQL the standard metric is **execution accuracy**: run the gold SQL and the agent's
SQL and compare the **results**, not the SQL text. `SUM(x)` vs `SUM(x) AS total`, CTE vs
subquery, `JOIN ... ON` vs `USING`: all are correct.

Comparison rules in `src/sql_agent/evals.py::results_match`:
- numbers match within 0.01% (two correct methods can differ by a few cents of rounding:
  `SUM(q*p*d)` vs `SUM(q*p) - SUM(revenue)`), dates compared as ISO text;
- row order only matters if the case says `ordered: true` ("highest first", "top 5");
- extra columns are fine (the agent also returned the name), missing columns are not;
- rows can't be mixed: the values must line up row by row.

## The test set (`evals/cases.json`)

25 questions: 6 easy (one table, a count), 9 medium (joins, group by, dates), 10 hard (ratios,
CTEs, window functions, set logic, a dropped-rows join trap). Each has a gold SQL. The tests check that
every gold SQL passes the safety validator, runs, returns rows, and scores 100% when submitted
through the agent, so **the eval itself is tested**.

Good eval cases are **unambiguous**. We replaced "weekend vs weekday revenue" (TRUE/FALSE vs
'Weekend'/'Weekday' labels can't be compared reliably) with "what percentage of 2024 revenue was
on weekends" (one number).

## What to report

Accuracy (overall and by difficulty), and also **cost and behavior**: steps, tool calls, tokens,
seconds, and how many SQL errors were recovered. Then compare **ablations**: agent vs one-shot,
schema in prompt vs via tools, model A vs model B.

## Interview soundbite

> "I don't judge the agent by a demo. I have 25 cases with gold SQL scored by execution accuracy,
> tested so the eval itself is correct. Every change is a re-run, and I report accuracy by
> difficulty alongside tokens and latency, plus ablations against a one-shot baseline."

## Quiz

1. Why compare query *results* instead of the SQL text?
2. Gold returns `[('USA', 6268132.83)]`. The agent returns
   `[('USA', 'Americas', 6268132.8312)]`. Correct under our rules? Why?
3. What's an *ablation*, and name one ablation you can run in this repo.

<details><summary>Answers</summary>

1. Many different SQL queries are equally correct; string match would mark correct answers as
   wrong. Results are what the user cares about.
2. Yes: extra columns are allowed, and both numbers round to 6268132.83.
3. Changing one component and measuring the effect. For example: `--mode oneshot` vs `agent`,
   `--schema-mode tools` vs `prompt`, or `--provider claude` vs `gemini`.
</details>
