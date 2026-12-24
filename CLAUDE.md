# CLAUDE.md — sql-agent

## Goal

A hands-on **text-to-SQL agent**: an LLM agent that answers plain-language questions over a
data warehouse by **writing, running and checking its own SQL**. It is a learning and portfolio
project: every design choice should be easy to explain in an interview, and every concept is
documented in `docs/lessons/` with an example and a short quiz.

## Architecture (one paragraph)

`cli.py` takes a question → `agent.py` runs the **agent loop**: it sends the question, the
**schema context** (`schema.py`) and the **tool definitions** (`tools.py`) to an LLM
(`llm/`). The LLM replies either with tool calls or a final answer. Tool calls are executed
locally: `run_sql` and `final_answer` pass every query through **`safety.py`** (sqlglot parse →
single read-only `SELECT` → table allow-list → row cap) and run it on a **read-only DuckDB
connection** (`warehouse.py`). Errors go back to the LLM as tool results so it can
**self-correct**. `evals.py` runs a fixed test set (`evals/cases.json`) and scores
**execution accuracy** against gold SQL. Details and diagram: `README.md`.

## Stack

| Piece | Choice | Why |
|---|---|---|
| Language | Python 3.11+ | Owner's strongest language |
| Warehouse | DuckDB file (`data/warehouse.duckdb`), star schema | Free, in-process, real analytical SQL, no server |
| SQL parsing / safety | `sqlglot` | Parses SQL into an AST, so checks are structural, not regex |
| LLM | Pluggable: `gemini` (free tier, default) or `claude` (paid); `fake` for tests | Free to run; provider-neutral loop |
| Tests | `pytest` (no network, no API key) | CI stays free and deterministic |
| Lint | `ruff` | Fast, one tool |
| CI | GitHub Actions: `ci.yml` (tests on every push), `eval.yml` (manual, uses API key secret) | |

## Layout

```
src/sql_agent/
  warehouse.py    build the synthetic star-schema warehouse (deterministic, seed=42)
  schema.py       turn the live database into compact schema text for the prompt
  safety.py       validate SQL (read-only, single statement, allowed tables) + row cap
  checks.py       query checks shown to the model: join fan-out, text-value spelling variants
  tools.py        tool specs (JSON schema) + the executor that runs them
  agent.py        the agent loop (max steps, trace, final answer)
  prompts.py      system prompts (agent mode and one-shot baseline)
  evals.py        run the test set, compare results, write reports
  cli.py          `sql-agent` command line
  ui.py, ui.html  local web page (`sql-agent ui`): starts CLI commands, shows logs and reports
  dotenv.py       read keys from `.env`
  llm/            base.py (neutral message types), gemini_llm.py, anthropic_llm.py, fake.py
evals/cases.json  eval set v1: clean questions (question, gold SQL, difficulty, tags)
evals/cases_v2.json eval set v2: messy data, traps (naive_sql), unanswerable questions
evals/results/    eval reports (committed: they feed the README)
docs/plan.md      milestones and status
docs/lessons/     one lesson per concept: explanation, example, quiz
tests/            unit + loop tests using the fake LLM
```

## How to run

```bash
python -m venv .venv && source .venv/bin/activate
pip install -e ".[dev]"
sql-agent build-warehouse            # creates data/warehouse.duckdb
sql-agent schema                     # print the schema context the LLM sees
export GEMINI_API_KEY=...            # or ANTHROPIC_API_KEY with --provider claude
sql-agent ask "Top 3 product categories by revenue in 2024?" -v
sql-agent eval --provider gemini     # writes evals/results/
sql-agent ui                         # the same, from a local web page
```

## How to test

```bash
ruff check . && ruff format --check .
pytest -q
```

Tests must never call a real LLM or need a key: use `llm/fake.py` (`ScriptedLLM`).
Real-model evals run only via `sql-agent eval` / `sql-agent ui` locally or the manual `eval.yml` workflow.

## Conventions

- **Safety is not optional.** Every query the agent runs goes through `safety.validate_sql`
  and a read-only connection. Never add a code path that executes model-written SQL without it.
- **The loop is provider-neutral.** `agent.py` only sees `llm/base.py` types. Provider quirks
  (Claude content blocks, Gemini parts, thought signatures) stay inside the adapter. Adapters
  replay the provider's raw assistant turn unchanged (`AssistantTurn.raw`).
- **Tool errors are data, not exceptions.** A failing tool returns `is_error=True` with a
  helpful message so the model can self-correct; only programming bugs raise.
- **The warehouse is deterministic** (seed 42). If you change the generator, re-check every
  gold query in both eval sets (`pytest tests/test_evals.py`).
- **The UI has no logic of its own for runs**: `ui.py` only builds `sql-agent` arguments from
  allow-listed values and starts them without a shell. Keep its Host and JSON checks.
- Eval cases: unambiguous questions, gold SQL that runs, a non-empty result. A trap case
  carries `naive_sql` (the plausible wrong query) and a test proves it scores as wrong.
- Type hints everywhere; small functions; docstrings explain *why*.
- Secrets only from environment variables (`.env` is git-ignored; CI uses GitHub secrets).
  Never commit keys. Ask the owner before anything that costs money.
- Each new concept gets a lesson in `docs/lessons/` (explanation, example, 2–3 question quiz).
- Commits: small, imperative subject (`Add SQL safety validator`), one milestone at a time.
- Keep `README.md` interview-ready: update eval results and trade-offs when they change.
