"""Local web UI: `sql-agent ui` opens a page to run evals and questions with a form.

It is a thin layer over the command line, not a second implementation: every run is a
`sql-agent ...` child process, so the UI and the terminal always behave the same, a run can be
stopped, and a crash in a run cannot take the page down.

A local web server is still reachable by any website open in your browser, and this one can
spend API quota. So it listens on 127.0.0.1 only, checks the Host header (DNS rebinding),
accepts only JSON posts (other sites can't send those without a CORS preflight, which we never
approve), and builds the command from allow-listed values, never through a shell.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import threading
import time
import webbrowser
from dataclasses import dataclass, field
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

from . import evals, warehouse
from .dotenv import read_dotenv

PAGE = Path(__file__).with_name("ui.html")
RUNS_DIR = evals.RESULTS_DIR / "runs"  # git-ignored: every UI run is kept here
KEY_NAMES = {
    "gemini": ("GEMINI_API_KEY", "GOOGLE_API_KEY"),
    "claude": ("ANTHROPIC_API_KEY",),
}
CHOICES = {
    "provider": ("gemini", "claude"),
    "mode": ("agent", "oneshot"),
    "schema_mode": ("prompt", "tools"),
}
MAX_BODY = 100_000


class BadRequest(ValueError):
    """The request is invalid; the message is shown to the user."""


# ---------------------------------------------------------------- form -> command


def build_args(params: dict, out_dir: Path) -> list[str]:
    """Turn the form's values into `sql-agent` arguments, or raise BadRequest."""
    kind = params.get("kind")
    if kind == "build-warehouse":
        return ["build-warehouse"]
    if kind not in ("eval", "ask"):
        raise BadRequest("kind must be eval, ask or build-warehouse")

    args = [kind]
    for name, allowed in CHOICES.items():
        value = params.get(name) or allowed[0]
        if value not in allowed:
            raise BadRequest(f"{name} must be one of: {', '.join(allowed)}")
        args.append(f"--{name.replace('_', '-')}={value}")
        if value == "claude" and params.get("confirm_paid") is not True:
            raise BadRequest("Claude is a paid API: confirm the cost first.")
    if model := _text(params, "model"):
        args.append(f"--model={model}")
    args.append(f"--max-steps={_positive_int(params, 'max_steps') or 10}")

    if kind == "ask":
        question = _text(params, "question")
        if not question:
            raise BadRequest("Write a question first.")
        return [*args, "--verbose", "--", question]  # `--`: a question may start with a dash

    case_set = params.get("cases") or "v1"
    if case_set not in evals.CASE_SETS:
        raise BadRequest(f"cases must be one of: {', '.join(evals.CASE_SETS)}")
    args.append(f"--cases={case_set}")
    if ids := params.get("ids"):
        known = {c.id for c in evals.load_cases(case_set)}
        if not isinstance(ids, list) or not all(isinstance(i, str) and i in known for i in ids):
            raise BadRequest(f"Unknown case id for {case_set}.")
        args.append(f"--ids={','.join(ids)}")
    if limit := _positive_int(params, "limit"):
        args.append(f"--limit={limit}")
    return [*args, f"--out={out_dir}"]


def _text(params: dict, name: str) -> str:
    value = params.get(name) or ""
    if not isinstance(value, str) or "\0" in value or len(value) > 4000:
        raise BadRequest(f"{name} must be text (up to 4000 characters)")
    return value.strip()


def _positive_int(params: dict, name: str) -> int | None:
    value = params.get(name)
    if value in (None, ""):
        return None
    try:
        number = int(value)
    except (TypeError, ValueError):
        number = 0
    if number < 1:
        raise BadRequest(f"{name} must be a whole number, 1 or more")
    return number


# ---------------------------------------------------------------- running


@dataclass
class Run:
    id: str
    args: list[str]
    proc: subprocess.Popen
    started: float = field(default_factory=time.time)
    finished: float | None = None
    status: str = "running"  # running | done | failed | stopped
    lines: list[str] = field(default_factory=list)


class Runner:
    """Runs one command at a time: parallel runs would fight over the same rate limit."""

    def __init__(self, db: str, command: list[str] | None = None) -> None:
        self.db = db
        self.command = command or [sys.executable, "-m", "sql_agent.cli"]
        self.run: Run | None = None
        self._lock = threading.Lock()

    def start(self, params: dict) -> Run:
        with self._lock:
            if self.run and self.run.status == "running":
                raise BadRequest("A run is already in progress. Stop it or wait for it to finish.")
            run_id = time.strftime("%Y%m%d-%H%M%S")
            if self.run and self.run.id == run_id:
                raise BadRequest("Please wait a second before starting another run.")
            args = build_args(params, RUNS_DIR / run_id)
            env = os.environ | {"PYTHONUNBUFFERED": "1", "PYTHONUTF8": "1"}
            proc = subprocess.Popen(
                [*self.command, f"--db={self.db}", *args],
                stdin=subprocess.DEVNULL,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                text=True,
                encoding="utf-8",
                errors="replace",
                env=env,
            )
            run = self.run = Run(run_id, args, proc)
        threading.Thread(target=self._follow, args=(run,), daemon=True).start()
        return run

    @staticmethod
    def _follow(run: Run) -> None:
        for line in run.proc.stdout:
            run.lines.append(line.rstrip("\n"))
        code = run.proc.wait()
        run.finished = time.time()
        if run.status == "running":
            run.status = "done" if code == 0 else "failed"

    def stop(self) -> None:
        with self._lock:
            if self.run and self.run.status == "running":
                self.run.status = "stopped"
                self.run.proc.terminate()

    def state(self, since: int = 0) -> dict:
        """The current run, with only the log lines the page doesn't have yet."""
        run = self.run
        if run is None:
            return {"status": "idle"}
        status = run.status  # read before the lines: a finished status implies a complete log
        lines = run.lines[max(0, since) :]
        return {
            "id": run.id,
            "kind": run.args[0],
            "status": status,
            "command": "sql-agent " + subprocess.list2cmdline(run.args),
            "seconds": round((run.finished or time.time()) - run.started),
            "since": max(0, since),
            "lines": lines,
        }


# ---------------------------------------------------------------- reports


def _report_files() -> dict[str, Path]:
    """Report id -> file. Ids are looked up here, so a request can never name another path."""
    files = [*evals.RESULTS_DIR.glob("*.json"), *RUNS_DIR.glob("*/*.json")]
    return {p.relative_to(evals.RESULTS_DIR).as_posix(): p for p in files}


def load_report(report_id: str) -> dict:
    path = _report_files().get(report_id)
    if path is None:
        raise BadRequest("Report not found.")
    return _flatten_repeats(json.loads(path.read_text(encoding="utf-8")))


def _flatten_repeats(report: dict) -> dict:
    """A `--repeat` report keeps its cases per run; the page shows them as one list."""
    if "runs" not in report:
        return report
    results = [
        r | {"id": f"{r['id']} (run {i})"}
        for i, run in enumerate(report["runs"], 1)
        for r in run["results"]
    ]
    return {k: v for k, v in report.items() if k != "runs"} | {"results": results}


def _is_complete(report: dict) -> bool:
    """Covers its whole case set with no API errors, so it is fair to publish as the result."""
    case_set = report.get("case_set", "v1")
    if case_set not in evals.CASE_SETS or report.get("repeats", 1) > 1:
        return False
    ids = {c.id for c in evals.load_cases(case_set)}
    results = report["results"]
    return {r["id"] for r in results} == ids and all(r["status"] != "error" for r in results)


def list_reports() -> list[dict]:
    keys = ("model", "mode", "schema_mode", "date", "cases", "accuracy", "avg_seconds")
    out = []
    for report_id in _report_files():
        report = load_report(report_id)
        official = "/" not in report_id
        out.append(
            {k: report.get(k) for k in keys}
            | {
                "id": report_id,
                "case_set": report.get("case_set", "v1"),
                "passed": sum(r["correct"] for r in report["results"]),
                "repeats": report.get("repeats", 1),
                "official": official,
                "can_publish": not official and _is_complete(report),
                # Run folders are named by start time; official reports only have a date.
                "sort": report_id if not official else report.get("date", "").replace("-", ""),
            }
        )
    return sorted(out, key=lambda r: r["sort"].removeprefix("runs/"), reverse=True)


def publish(report_id: str) -> None:
    """Copy a run's report over the committed one in evals/results/ (what README links to)."""
    report = load_report(report_id)
    if "/" not in report_id:
        raise BadRequest("This is already an official report.")
    if not _is_complete(report):
        raise BadRequest("Only a complete run without API errors can become the official report.")
    source = _report_files()[report_id]
    for path in (source, source.with_suffix(".md")):
        shutil.copyfile(path, evals.RESULTS_DIR / path.name)


# ---------------------------------------------------------------- HTTP


def status() -> dict:
    env = read_dotenv() | os.environ
    return {
        "keys": {p: any(env.get(n) for n in names) for p, names in KEY_NAMES.items()},
        "cases": {
            name: [
                {"id": c.id, "difficulty": c.difficulty, "question": c.question}
                for c in evals.load_cases(name)
            ]
            for name in evals.CASE_SETS
        },
    }


class Handler(BaseHTTPRequestHandler):
    runner: Runner  # set by make_server

    def do_GET(self) -> None:
        self._handle(self._get)

    def do_POST(self) -> None:
        self._handle(self._post)

    def _handle(self, route) -> None:
        port = self.server.server_address[1]
        if self.headers.get("Host") not in (f"127.0.0.1:{port}", f"localhost:{port}"):
            return self._send({"error": "Forbidden host"}, 403)
        try:
            route(urlparse(self.path))
        except BadRequest as e:
            self._send({"error": str(e)}, 400)

    def _get(self, url) -> None:
        query = {k: v[0] for k, v in parse_qs(url.query).items()}
        if url.path == "/":
            self._send_bytes(PAGE.read_bytes(), "text/html; charset=utf-8")
        elif url.path == "/api/status":
            self._send(status())
        elif url.path == "/api/run":
            since = query.get("since", "0")
            self._send(self.runner.state(int(since) if since.isdecimal() else 0))
        elif url.path == "/api/reports":
            self._send(list_reports())
        elif url.path == "/api/report":
            self._send(load_report(query.get("id", "")))
        else:
            self._send({"error": "Not found"}, 404)

    def _post(self, url) -> None:
        body = self._json_body()
        if url.path == "/api/run":
            self.runner.start(body)
            self._send(self.runner.state())
        elif url.path == "/api/stop":
            self.runner.stop()
            self._send(self.runner.state())
        elif url.path == "/api/publish":
            publish(str(body.get("id", "")))
            self._send({"ok": True})
        else:
            self._send({"error": "Not found"}, 404)

    def _json_body(self) -> dict:
        if self.headers.get_content_type() != "application/json":
            raise BadRequest("Expected application/json")
        length = self.headers.get("Content-Length", "")
        if not length.isdecimal() or int(length) > MAX_BODY:
            raise BadRequest("Bad request size")
        try:
            body = json.loads(self.rfile.read(int(length)))
        except ValueError as e:
            raise BadRequest("Invalid JSON") from e
        if not isinstance(body, dict):
            raise BadRequest("Expected a JSON object")
        return body

    def _send(self, data, code: int = 200) -> None:
        self._send_bytes(json.dumps(data).encode(), "application/json", code)

    def _send_bytes(self, body: bytes, content_type: str, code: int = 200) -> None:
        self.send_response(code)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Frame-Options", "DENY")  # no clickjacking from another site
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *args) -> None:
        """Quiet: the page polls every second, which would flood the terminal."""


def make_server(runner: Runner, port: int) -> ThreadingHTTPServer:
    handler = type("BoundHandler", (Handler,), {"runner": runner})
    return ThreadingHTTPServer(("127.0.0.1", port), handler)


def serve(db: str, port: int = 8501, open_browser: bool = True) -> int:
    if not all(p.exists() for p in evals.CASE_SETS.values()):
        print("error: run `sql-agent ui` from the repository folder", file=sys.stderr)
        return 2
    if not Path(db).exists():
        print("First run: building the warehouse...", flush=True)
        warehouse.build(db)
    runner = Runner(db)
    try:
        server = make_server(runner, port)
    except OSError as e:
        print(f"error: can't use port {port} ({e}). Try --port 8502", file=sys.stderr)
        return 2
    url = f"http://127.0.0.1:{server.server_address[1]}"
    print(f"sql-agent UI: {url}  (Ctrl+C to quit)", flush=True)
    if open_browser:
        webbrowser.open(url)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nStopped.")
    finally:
        runner.stop()  # don't leave a run spending quota in the background
        server.server_close()
    return 0
