# sql-agent

**An LLM agent that answers plain-language questions over a data warehouse by writing, running
and checking its own SQL.**

> "Which store had the highest revenue in Q4 2024?" → the agent reads the schema, writes SQL,
> runs it on a read-only connection, checks the result, fixes its own mistakes, and answers:
> *"Austin Store, with $403,245.42."*

Built from scratch (no agent framework) to show the core ideas behind GenAI agents: **tool use,
the agent loop, schema grounding, guardrails, self-correction and evals**.

[![ci](https://github.com/almog520/sql-agent/actions/workflows/ci.yml/badge.svg)](https://github.com/almog520/sql-agent/actions/workflows/ci.yml)

## What it does

- Answers business questions over a retail **star schema** (DuckDB: `fact_sales`,
  `fact_returns`, `dim_date`, `dim_customer`, `dim_product`, `dim_store`; 20k sale lines).
- Runs a **tool-calling agent loop**: `run_sql`, `describe_table`, `final_answer` (plus
  `list_tables` in discovery mode), with a step budget.
- **Only reads**: every query passes an AST validator *and* runs on a read-only connection with
  row and time limits.
- **Self-corrects**: database errors and suspicious results go back to the model, which retries.
- **Is measured**: 25-question eval set with gold SQL, scored by execution accuracy, with a
  one-shot baseline for comparison.
- **Provider-neutral**: Gemini (free tier) or Claude, behind one small interface.

## Architecture

```mermaid
flowchart LR
    U[User question] --> A
    subgraph loop["Agent loop: agent.py"]
        A[SQLAgent] -->|system prompt + schema + history + tool specs| L[LLM adapter<br/>Gemini / Claude]
        L -->|tool calls| X[ToolExecutor - tools.py]
        X -->|tool results / errors| A
    end
    S[schema.py<br/>live schema context] --> A
    X --> V[safety.py<br/>sqlglot AST checks]
    V -->|single read-only SELECT| D[(DuckDB warehouse<br/>read-only, no external access<br/>row cap + timeout)]
    D --> X
    A -->|final_answer accepted| R[Answer + SQL + rows]
    E[evals.py + cases.json] -.runs.-> A
    E -.compares results with gold SQL.-> D
```

One loop iteration: the LLM sees the question, the schema and everything so far → returns tool
calls → we validate and execute them → results (or errors) are appended to the history → repeat
until `final_answer` passes validation or the step budget runs out.

| Module | Responsibility |
|---|---|
| `warehouse.py` | Builds the deterministic star schema (seed 42), opens read-only connections |
| `schema.py` | Generates compact schema text: types, PK/FK joins, business descriptions, sample values |
| `safety.py` | Validates SQL by parsing it: one statement, query only, allow-listed tables, no file functions |
| `tools.py` | Tool definitions (JSON schema) and their execution with row cap + timeout |
| `agent.py` | The agent loop and the one-shot baseline |
| `llm/` | `base.py` neutral types; `gemini_llm.py`, `anthropic_llm.py` adapters; `fake.py` for tests |
| `evals.py` | Runs `evals/cases.json`, scores execution accuracy, writes reports |
| `ui.py`, `ui.html` | Local web page that starts the same CLI commands and shows logs and reports |

## How to run

```bash
git clone https://github.com/almog520/sql-agent && cd sql-agent
python -m venv .venv && source .venv/bin/activate
pip install -e ".[dev]"

sql-agent build-warehouse        # ~1 s, creates data/warehouse.duckdb
sql-agent schema                 # what the LLM sees
sql-agent models                 # Gemini models your key can use (they get retired often)

cp .env.example .env             # add GEMINI_API_KEY (free: https://aistudio.google.com/apikey)
sql-agent ask "Which store had the highest revenue in Q4 2024?" -v
sql-agent ask "..." --provider claude          # needs ANTHROPIC_API_KEY (paid)

sql-agent eval                                 # full eval → evals/results/
sql-agent eval --mode oneshot                  # baseline: one LLM call, no tools, no retries
sql-agent eval --schema-mode tools             # schema discovered via tools, not in prompt

sql-agent ui                                   # all of this from a web page (see below)

pytest -q                                      # 215 offline tests, no API key needed
```

### Web UI

`sql-agent ui` opens a local page (http://127.0.0.1:8501) with a form for every parameter of
the eval workflow, plus questions to the agent. It shows the live log and progress, can stop a
run, and lists all reports with each case's SQL and trace. "Pick the failed" selects the failed
cases for a quick re-run. UI runs are kept in `evals/results/runs/` (git-ignored); **Make
official** copies a complete run to `evals/results/`. It reads the API key from `.env`, and
asks for confirmation before each paid Claude run.

Or without a local setup: add the key as a repository secret (`GEMINI_API_KEY`) and run
**Actions → eval → Run workflow**. The report appears in the job summary and is committed to
`evals/results/`.

## Eval results

Test set: 25 questions (6 easy, 9 medium, 10 hard: joins, date logic, ratios, CTEs, window
functions, set logic, a dropped-rows join trap). Metric: **execution accuracy**, i.e. the agent's
result must match the gold SQL's result (order-insensitive unless the question asks for an
order; extra columns allowed).

| Run | Accuracy | Easy | Medium | Hard | Avg steps | Errors → recovered | Tokens (in/out) |
|---|---|---|---|---|---|---|---|
| Agent · `gemini-3.1-flash-lite` (free tier) · schema in prompt · 2026-12-22 | **100%** (25/25) | 100% | 100% | 100% | 2.16 | 0 → 0 | 92.9k / 6.2k |
| One-shot baseline · same model · 2026-12-23 | **100%** (25/25) | 100% | 100% | 100% | 1 | n/a | 26.5k / 2.1k |
| Agent · iteration 2 (checks in tools) · 2026-12-24 | **100%** (25/25) | 100% | 100% | 100% | 2.48 | 0 → 0 | 142.7k / 6.6k |

**How to read this honestly:** 100% means *this test set is too easy for this model*, not
that the agent is perfect. The schema is clean and fully documented, the questions are
unambiguous, and the model never hit a SQL error, so self-correction was never needed. A
saturated eval can't tell you which change is better, so the next step is a harder v2 set
(ambiguous wording, messier data, fan-out joins, questions that can't be answered).

The one-shot baseline confirms it: one LLM call with no tools also scores 100%, using
**3.5× fewer input tokens and running ~4.5× faster** (5.8 s vs 26.2 s per question). On
questions this clean, the agent loop adds cost and no accuracy. That's a real finding: an
agent is only worth it when the task needs exploration or recovery, and v2 has to test that.

Getting a working run took a few iterations on the free tier, and they make good stories:
`gemini-2.5-flash` had been retired (404); the newest Flash models were overloaded (503) or out
of free quota (429); retries were silent and output was buffered, so a run looked frozen.
Fixes: model listing in the job log, logged retries that honor `retryDelay`, fail-fast on
exhausted quotas, a 2-minute request timeout and a 5-minute budget per question.

### Eval v2: messy data, traps and unanswerable questions

v1 couldn't separate good from bad, so [`evals/cases_v2.json`](evals/cases_v2.json) adds 14
harder cases on two new, deliberately messy tables (v1 data is unchanged):

| Trap | Example | The plausible wrong query |
|---|---|---|
| Dirty text | "How many feedback entries came from Tel Aviv?" (`Tel Aviv`, `tel aviv`, `TEL AVIV `, `Tel-Aviv`) | `WHERE city_raw = 'Tel Aviv'` → 88 instead of 137 |
| Fan-out | Revenue and shipping cost per category (a sale can have several shipments) | one big join → revenue inflated by up to 40% |
| Metric definition | "Gross revenue, before discounts" | `SUM(revenue)` (that's net) |
| NULLs | Average rating, % with no rating, anonymous feedback | `COUNT(rating)` vs `COUNT(*)` |
| Unanswerable | "How much did we spend on marketing?" | any number; the right answer is "no such data" |

Every trap is **tested**: `test_each_trap_really_traps` submits the plausible wrong query and
asserts that it scores as wrong. Without this, a "hard" case can silently be easy.

| Run (v2) | Accuracy | Easy | Medium | Hard | Avg steps | Errors → recovered | Tokens (in/out) |
|---|---|---|---|---|---|---|---|
| One-shot · same model · 2026-12-23 | **71%** (10/14) | 100% | 83% | 57% | 1 | n/a | 19.6k / 0.7k |

One-shot error analysis (4 failures, two causes):
- **Dirty text, half-cleaned (2):** it used `lower(trim(city_raw))`, which catches case and
  spaces but not `Tel-Aviv`: 121 instead of 137, 14 cities instead of 12. It couldn't see
  that variant without querying the data.
- **Fan-out (2):** it joined sales to shipments directly, so revenue was counted once per
  shipment, even though the table comment warns about it.
- It passed both unanswerable questions, the NULL cases and the metric definitions.

| Agent · `gemini-3.1-flash-lite` · 2026-12-23 | **71%** (10/14) | 100% | 83% | 57% | 3.43 | 2 → 1 | 104.5k / 3.1k |
| Agent · iteration 1 (prompt rules + answer check) | **79%** (11/14) | 100% | 83% | 71% | 3.57 | 2 → 2 | 115.8k / 3.4k |
| Agent · iteration 2 (checks in tools) · 2026-12-24 | **93%** (13/14) | 100% | 100% | 86% | 4.14 | 3 → 2 | 144.4k / 4.6k |

**The agent loop did not beat one-shot** (same 71%, ~5× the input tokens). Case by case:
- **Won 1:** distinct cities. It explored the values first and normalized the hyphen.
- **Lost 1:** delivery rating. It used `lower(topic)` without `trim`, so `'DELIVERY '` was
  dropped (one-shot got this one).
- **Same misses:** Tel Aviv (didn't look at the values, so `Tel-Aviv` was missed) and both
  fan-out cases. Even after 6 steps and a fixed SQL error, it kept the inflated join.
- **New problem:** for Tel Aviv, its text said "128" while its SQL returned 121. The text
  answer isn't checked against the result.
- Abstention held up: on "marketing spend" it tried 3 failing queries, then said there is no
  such data.

Lesson: tools only help if the model *uses* them. The prompt says "explore if unsure", and the
model was sure (and wrong). Next: a prompt iteration with concrete rules (always check
`DISTINCT` values before filtering free text; aggregate each fact table to a shared key
before joining), saved traces in the report, then re-run v2 to measure it.

**Iteration 1 (prompt + answer check), 2026-12-23:** required exploration rules (inspect a text
column's values before filtering it; aggregate each fact table before joining two), a
revenue sanity check, and a grounding check in `final_answer` that sends an answer back once
if its text has a number that isn't in the result. Reports now save each case's trace.
Result: **79% (11/14)**, up from 71%. The traces show why the rest still fail:

| Case | What the trace shows |
|---|---|
| Delivery rating | ✅ now fixed: it checked the values and normalized them |
| Tel Aviv | It explored, but with `ILIKE '%Tel Aviv%'`, so it searched only for what it expected to find. `Tel-Aviv` never showed up, and it got 121 instead of 137. |
| Fan-out (2) | It skipped the grain check: it explored `dim_product`, never compared revenue to the plain total, and kept the inflated join |
| Grounding check | It fired once (numbers from an earlier query). The agent fixed the *text*, not the logic. |

Takeaway: **rules in a prompt are suggestions**. The model follows the ones that look relevant
to it. The next step is to move these checks into the tools, where they run on every query.

**Iteration 2 (checks inside the tools):** `checks.py` reviews every query the agent runs,
using the live data:
- **Join fan-out:** for each join `A.k = B.k`, it checks whether `k` is unique in each table.
  If it repeats, every row on the other side is repeated, so `SUM`/`AVG` over those columns
  is inflated. `run_sql` shows a ⚠ warning, and `final_answer` sends the answer back once.
- **Value linking:** for a filter on a text column, it lists the values that match after
  normalizing case, spaces and punctuation (`'Tel-Aviv' (16)`, `'TEL AVIV ' (15)`...).

Before running any model, I measured its precision. On 39 gold queries and about 70 real
queries from past runs, the fan-out check raised **0 false alarms** and flagged **all 4**
real wrong answers. A first version had 3 false alarms
(`SUM(CASE WHEN d.year = 2024 THEN revenue END)` reads `d.year` but doesn't sum it), and
tests now prevent that from coming back.

Result (one run per set): **v2 93% (13/14)**, up from 79%, with Tel Aviv and both fan-out cases
fixed. **v1 stayed at 100%**, but used about 54% more input tokens than the first agent version.
The one v2 miss is the unanswerable marketing question, which passed in earlier runs. Its
trace shows a **timeout**, not a wrong answer: Gemini returned 503/504 errors during it (the
retry waits count toward the 5-minute budget), and the agent spent 4 of its 8 steps trying to
list tables through `information_schema` and `sqlite_master`, which the safety layer blocks.
Fix: those error messages now point to the `list_tables` / `describe_table` tools.

**How much of this is noise?** With 14 cases, one case moves the score by 7 points, and the
miss above passed in earlier runs. So `sql-agent eval --repeat N` runs the set N times and
reports the mean, the range, and which cases are **flaky**, with timeouts counted apart from
wrong answers ([lesson 10](docs/lessons/10-run-variance.md)). _v2 × 3: next run._

Per-case reports: [`evals/results/`](evals/results/).

## Design trade-offs (talking points)

| Decision | Why | Cost / alternative |
|---|---|---|
| **Own ~100-line agent loop**, no LangChain/LangGraph | Every step is visible and testable; nothing hidden to explain | Hosted agents (e.g. Claude Managed Agents) or frameworks add memory, tracing and deployment for free; I'd use them in production |
| **Schema in the prompt** (default) vs **discovered via tools** | Small warehouse (~800 tokens): full context is reliable and cheap | Doesn't scale to 500 tables → tool lookup or retrieval (embeddings over table descriptions); both modes exist and can be compared in evals |
| **AST validation (sqlglot) + read-only connection + limits** | Defense in depth; an AST knows *what* the statement is, a regex only sees text | Some valid-but-exotic SQL is rejected (e.g. table functions); acceptable for analytics |
| **Errors returned to the model, not raised** | Enables self-correction; measurable as "errors → recovered" | More steps = more tokens and latency; bounded by `max_steps` |
| **`final_answer` tool re-runs the SQL** | The answer is always backed by a query that runs; evals score that SQL | One extra query per question |
| **Execution accuracy** metric | Objective, cheap, standard for text-to-SQL | Doesn't grade the wording of the text answer (an LLM-as-judge could) |
| **Synthetic, seeded data** | Stable gold answers; anyone can rebuild it in 1 s | Less messy than real data (no NULLs or duplicate keys); next step is a real warehouse copy |
| **Provider-neutral adapters**, raw turn replayed unchanged | Compare models on identical logic; keeps provider-specific hidden state (thinking blocks, thought signatures) intact | Small adapter per provider |
| **Gemini free tier by default** | Free to iterate; throttled + retried for free-tier rate limits | Claude is supported for comparison (paid) |
| **UI starts the CLI as a child process**, standard library only | One code path; runs can be stopped; no web framework to install | Polling and plain HTML; Streamlit is quicker to write but re-runs the script on every click, which suits long jobs badly |
| **Offline tests with a scripted fake LLM** | CI is free, fast, deterministic; tests the loop, safety and the eval itself | Real-model quality is only measured by the eval workflow |

## What I'd do next

1. Error analysis on failed eval cases → fix the biggest category → re-run (keep an iteration log here).
2. Schema retrieval for large warehouses; ablation vs full schema.
3. Point it at a SQL Server warehouse through a read-only login (`db_datareader`), using the same validator with the `tsql` dialect.

## Learning notes

Each concept has a short lesson with an example and a quiz in [`docs/lessons/`](docs/lessons/):
[tool use & the loop](docs/lessons/01-tool-use-and-agent-loop.md) ·
[schema context](docs/lessons/02-schema-context.md) ·
[safety](docs/lessons/03-sql-safety.md) ·
[self-correction](docs/lessons/04-self-correction.md) ·
[evals](docs/lessons/05-evals.md) ·
[hard eval cases](docs/lessons/06-hard-eval-cases.md) ·
[grounded answers](docs/lessons/07-grounded-answers.md) ·
[checks in tools](docs/lessons/08-checks-in-tools.md) ·
[local UI](docs/lessons/09-local-ui.md) ·
[run variance](docs/lessons/10-run-variance.md). Plan and decisions: [`docs/plan.md`](docs/plan.md).
