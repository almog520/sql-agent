"""Command line: `sql-agent build-warehouse | schema | ask | eval | ui`."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from . import evals, schema, warehouse
from .agent import SQLAgent, one_shot
from .dotenv import load_dotenv
from .tools import format_result


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="sql-agent", description=__doc__)
    p.add_argument("--db", default=str(warehouse.DEFAULT_DB_PATH), help="DuckDB file")
    sub = p.add_subparsers(dest="cmd", required=True)

    sub.add_parser("build-warehouse", help="create the synthetic star-schema warehouse")
    sub.add_parser("schema", help="print the schema context the LLM sees")
    sub.add_parser("models", help="list the Gemini models your GEMINI_API_KEY can use")

    ask = sub.add_parser("ask", help="answer one question")
    ask.add_argument("question")
    ask.add_argument("-v", "--verbose", action="store_true", help="print the agent's trace")
    _llm_args(ask)

    ev = sub.add_parser("eval", help="run the eval test set and write a report")
    ev.add_argument("--limit", type=int, help="only the first N cases")
    ev.add_argument("--ids", help="comma-separated case ids")
    ev.add_argument("--cases", default="v1", help="case set: v1 (clean), v2 (messy) or a path")
    ev.add_argument("--out", type=Path, default=evals.RESULTS_DIR, help="report folder")
    ev.add_argument(
        "--repeat", type=int, default=1, help="run the set N times and report mean and range"
    )
    _llm_args(ev)

    ui = sub.add_parser("ui", help="open a local web page to run all of this with a form")
    ui.add_argument("--port", type=int, default=8501)
    ui.add_argument("--no-browser", action="store_true", help="don't open the browser")
    return p


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)

    if args.cmd == "ui":
        from .ui import serve

        # Before load_dotenv on purpose: each run reads .env itself, so a key you add or fix
        # while the page is open works on the next run.
        return serve(args.db, args.port, open_browser=not args.no_browser)

    load_dotenv()

    if args.cmd == "build-warehouse":
        path = warehouse.build(args.db)
        print(f"Built {path}")
        return 0

    if args.cmd == "models":
        from .llm.gemini_llm import list_models

        print("\n".join(list_models()))
        return 0

    try:
        con = warehouse.connect_read_only(args.db)
    except FileNotFoundError as e:
        print(f"error: {e}", file=sys.stderr)
        return 2
    if args.cmd == "schema":
        print(schema.schema_text(con))
        return 0

    from .llm import get_llm

    try:
        llm = get_llm(args.provider, args.model)
    except (RuntimeError, ValueError) as e:
        print(f"error: {e}", file=sys.stderr)
        return 2

    if args.cmd == "ask":
        if args.mode == "oneshot":
            res = one_shot(llm, con, args.question)
        else:
            agent = SQLAgent(llm, con, max_steps=args.max_steps, schema_mode=args.schema_mode)
            res = agent.ask(args.question)
        if args.verbose:
            for ev_ in res.trace:
                print(f"\n[{ev_.kind}] {ev_.detail}")
            print("\n" + "─" * 60)
        print(f"Answer: {res.answer or '(none)'}")
        print(f"SQL: {res.sql}")
        if res.result is not None:
            print(format_result(res.result, limit=20))
        print(
            f"status={res.status} steps={res.steps} tool_calls={res.tool_calls} "
            f"sql_errors={res.sql_errors} tokens={res.usage.input_tokens}+"
            f"{res.usage.output_tokens} time={res.seconds:.1f}s"
        )
        return 0 if res.status == "ok" else 1

    if args.cmd == "eval":
        cases = evals.load_cases(args.cases)
        if args.ids:
            wanted = set(args.ids.split(","))
            cases = [c for c in cases if c.id in wanted]
        if args.limit:
            cases = cases[: args.limit]
        runs = []
        for i in range(1, max(args.repeat, 1) + 1):
            if args.repeat > 1:
                print(f"\n=== Run {i}/{args.repeat}")
            run = evals.run_eval(
                llm,
                con,
                cases,
                mode=args.mode,
                schema_mode=args.schema_mode,
                max_steps=args.max_steps,
                case_set=args.cases,
            )
            print(f"Run accuracy: {run['accuracy']}%")
            runs.append(run)
            if all(r["status"] == "error" for r in run["results"]):
                break  # quota or auth problem: more runs would fail the same way
        summary = runs[0] if len(runs) == 1 else evals.summarize_repeats(runs)
        json_path, md_path = evals.write_report(summary, args.out)
        if len(runs) > 1:
            print(
                f"\nMean accuracy over {len(runs)} runs: {summary['accuracy']}% "
                f"(range {summary['accuracy_min']}–{summary['accuracy_max']}%, "
                f"flaky: {', '.join(summary['flaky']) or 'none'})"
            )
            summary = runs[-1]  # the API-error check below looks at the last run
        else:
            print(f"\nAccuracy: {summary['accuracy']}%  ({summary['accuracy_by_difficulty']})")
        print(f"Report: {md_path}  details: {json_path}")
        if all(r["status"] == "error" for r in summary["results"]):
            print("error: every case failed with an API error (see the report)", file=sys.stderr)
            return 1
        return 0
    return 1


def _llm_args(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--provider", help="gemini (default, free tier) or claude")
    parser.add_argument("--model", help="override the provider's default model")
    parser.add_argument(
        "--mode",
        choices=["agent", "oneshot"],
        default="agent",
        help="agent loop, or one-shot baseline (no tools, no retries)",
    )
    parser.add_argument(
        "--schema-mode",
        choices=["prompt", "tools"],
        default="prompt",
        help="schema in the system prompt, or discovered via tools",
    )
    parser.add_argument("--max-steps", type=int, default=10)


if __name__ == "__main__":
    sys.exit(main())
