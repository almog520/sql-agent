# Plan and milestones

Goal: a text-to-SQL agent Almog can run, explain and defend in an interview, built so that each
milestone teaches one GenAI/agent concept (see `docs/lessons/`).

| # | Milestone | Concept taught | Done when | Status |
|---|---|---|---|---|
| M0 | Repo setup: CLAUDE.md, plan, packaging, CI | Project hygiene | `pytest` runs in CI | ✅ |
| M1 | Synthetic star-schema warehouse in DuckDB | (data modelling you already know) | `sql-agent build-warehouse` creates 6 tables | ✅ |
| M2 | Schema context | Schema context / grounding | `sql-agent schema` prints compact schema with descriptions, joins, sample values | ✅ |
| M3 | SQL safety layer | Guardrails, defense in depth | Writes, DDL, multi-statements, file access and unknown tables are rejected (tests) | ✅ |
| M4 | Tools + agent loop, provider-neutral LLM layer | Tool use, the agent loop | Loop test with a scripted fake LLM passes; `sql-agent ask` works with a real key | ✅ (real run: Gemini flash-lite) |
| M5 | Self-correction | Feedback from errors and checks | Fake-LLM test: bad SQL → error → fixed SQL → answer | ✅ |
| M6 | Evals: test set + scorer + one-shot baseline | Evals, execution accuracy, ablations | 25 cases, gold SQL verified by tests; report written to `evals/results/` | ✅ 25/25 on gemini-3.1-flash-lite (eval saturated) |
| M7 | README for interviews | Communicating trade-offs | Diagram, how to run, eval table, trade-offs | ✅ |
| M8 | Local web UI | Thin UI over a CLI, localhost security | `sql-agent ui` runs evals and questions, shows logs and reports | ✅ |

## Next steps (after the first real eval run)

1. ~~Run evals for real~~ Done 2026-12-22: 25/25 on `gemini-3.1-flash-lite`. The set is
   **saturated**, so it can no longer tell good changes from bad ones.
1b. ~~Run the one-shot baseline~~ Done 2026-12-23: also 25/25, with 3.5× fewer tokens. The loop
   adds nothing on v1, which is more proof that v1 is too easy.
1c. **Eval v2** built 2026-12-23: 14 cases on two messy tables (dirty text, fan-out, NULLs,
   metric definitions, unanswerable). One-shot: 71%. Agent: also 71% (explores too rarely, misses fan-out).
   Iteration 1 (prompt rules, answer check, traces): v2 71% → 79%. Fan-out and the
   biased Tel Aviv search still fail. Iteration 2 built (checks.py: fan-out + value
   linking in the tools): v2 79% → 93%, v1 still 100% with ~54% more input tokens. Left: `unans_marketing`.
2. **Error analysis**: read the failed cases, group them (wrong join, wrong filter, ambiguity…),
   fix the biggest group (prompt, schema descriptions, or a new tool), re-run. Record each change
   and its score in the README — this "iteration log" is the strongest interview story.
3. **Ablations**: agent vs one-shot; schema in prompt vs discovered with tools; Gemini vs Claude.
4. Stretch ideas (pick one): schema retrieval for big warehouses (embed table descriptions, give
   the LLM only the top-k tables); point the agent at a SQL Server
   copy of a real warehouse via a read-only login; LLM-as-judge for the text answer.

## Decisions log

| Decision | Alternatives | Why |
|---|---|---|
| Own agent loop (manual loop) | LangChain/LangGraph, Anthropic Tool Runner, hosted agents (e.g. Claude Managed Agents) | The point is to *learn and explain* the loop; ~100 lines, no framework magic. Hosted agents are the better choice for production when you don't want to run the loop yourself. |
| DuckDB | SQLite, Postgres, SQL Server | Free, zero-ops, analytical SQL close to T-SQL; file-based so CI can build it |
| sqlglot AST checks + read-only connection | Regex blocklist; DB permissions only | Regex is easy to bypass; two independent layers (defense in depth) |
| Gemini free tier as default, Claude supported | Only Claude (paid) / local model (Ollama) | Free to iterate; provider-neutral loop lets you compare models in evals |
| Execution accuracy metric | Exact SQL string match; LLM-as-judge | Many SQLs are correct; comparing *results* is objective and cheap |
