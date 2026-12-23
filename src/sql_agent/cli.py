"""Command line: `sql-agent build-warehouse | schema | ask | eval`."""

from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path

from . import evals, schema, warehouse
from .agent import SQLAgent, one_shot
from .tools import format_result


def _load_dotenv(path: Path = Path(".env")) -> None:
    """Minimal .env loader (KEY=VALUE lines) so keys never need to be typed in commands."""
    if not path.exists():
        return
    for line in path.read_text().splitlines():
        line = line.strip()
        if line and not line.startswith("#") and "=" in line:
            key, _, value = line.partition("=")
            if value.strip():
                os.environ.setdefault(key.strip(), value.strip().strip('"').strip("'"))


def main(argv: list[str] | None = None) -> int:
    _load_dotenv()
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
    _llm_args(ev)

    args = p.parse_args(argv)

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
        summary = evals.run_eval(
            llm,
            con,
            cases,
            mode=args.mode,
            schema_mode=args.schema_mode,
            max_steps=args.max_steps,
            case_set=args.cases,
        )
        json_path, md_path = evals.write_report(summary)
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
