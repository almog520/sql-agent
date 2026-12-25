"""The web UI: form -> command, one run at a time, reports, and who may call the server."""

import http.client
import json
import sys
import threading
import time

import pytest

from sql_agent import evals, ui
from sql_agent.cli import build_parser
from sql_agent.dotenv import read_dotenv


@pytest.fixture
def results(tmp_path, monkeypatch):
    monkeypatch.setattr(evals, "RESULTS_DIR", tmp_path)
    monkeypatch.setattr(ui, "RUNS_DIR", tmp_path / "runs")
    return tmp_path


def fake_runner(script: str) -> ui.Runner:
    """A runner whose child process is a tiny script instead of a real (paid, slow) run."""
    return ui.Runner("x.duckdb", command=[sys.executable, "-c", script])


def wait(runner: ui.Runner) -> dict:
    deadline = time.time() + 20
    while runner.state()["status"] == "running" and time.time() < deadline:
        time.sleep(0.02)
    return runner.state()


# ---------------------------------------------------------------- form -> command


def test_eval_form_maps_to_real_cli_arguments(tmp_path):
    args = ui.build_args(
        {
            "kind": "eval",
            "cases": "v2",
            "mode": "oneshot",
            "schema_mode": "tools",
            "model": "gemini-x",
            "limit": "3",
            "ids": ["fb_tel_aviv_count"],
        },
        tmp_path,
    )
    ns = build_parser().parse_args(args)  # the real parser accepts what the UI builds
    assert (ns.cmd, ns.cases, ns.mode, ns.schema_mode) == ("eval", "v2", "oneshot", "tools")
    assert (ns.model, ns.limit, ns.ids, ns.out) == ("gemini-x", 3, "fb_tel_aviv_count", tmp_path)


def test_text_values_cannot_become_options(tmp_path):
    args = ui.build_args({"kind": "ask", "question": "--db=evil", "model": "--db=evil"}, tmp_path)
    ns = build_parser().parse_args(args)
    assert (ns.question, ns.model) == ("--db=evil", "--db=evil")
    assert ns.db != "evil"


@pytest.mark.parametrize(
    "params",
    [
        {},
        {"kind": "schema"},
        {"kind": "ask", "question": "  "},
        {"kind": "ask", "question": ["x"]},
        {"kind": "eval", "provider": "other"},
        {"kind": "eval", "mode": "x"},
        {"kind": "eval", "cases": "/etc/passwd"},
        {"kind": "eval", "limit": "0"},
        {"kind": "eval", "limit": "abc"},
        {"kind": "eval", "ids": ["nope"]},
    ],
)
def test_bad_form_values_are_rejected(params, tmp_path):
    with pytest.raises(ui.BadRequest):
        ui.build_args(params, tmp_path)


def test_paid_provider_needs_confirmation(tmp_path):
    form = {"kind": "eval", "provider": "claude"}
    with pytest.raises(ui.BadRequest, match="paid"):
        ui.build_args(form, tmp_path)
    assert "--provider=claude" in ui.build_args(form | {"confirm_paid": True}, tmp_path)


# ---------------------------------------------------------------- running


def test_run_streams_output_and_reports_success():
    runner = fake_runner("print('one'); print('✅ two')")
    runner.start({"kind": "build-warehouse"})
    state = wait(runner)
    assert (state["status"], state["lines"]) == ("done", ["one", "✅ two"])
    assert runner.state(since=1)["lines"] == ["✅ two"]


def test_failing_command_is_reported_with_its_error():
    runner = fake_runner("import sys; sys.exit('error: no key')")
    runner.start({"kind": "build-warehouse"})
    state = wait(runner)
    assert (state["status"], state["lines"]) == ("failed", ["error: no key"])


def test_one_run_at_a_time_and_stop():
    runner = fake_runner("import time; time.sleep(60)")
    run = runner.start({"kind": "build-warehouse"})
    with pytest.raises(ui.BadRequest, match="already"):
        runner.start({"kind": "build-warehouse"})
    runner.stop()
    assert run.proc.wait(timeout=10) != 0
    assert runner.state()["status"] == "stopped"


# ---------------------------------------------------------------- reports


def save_report(folder, n_cases=None, status="ok"):
    rows = [
        evals.CaseResult(c.id, c.difficulty, "q", True, status, 1, 1, 0, 1, 1, 1.0, "SELECT 1", "a")
        for c in evals.load_cases("v2")[:n_cases]
    ]
    evals.write_report(evals.summarize(rows, "fake", "agent", "prompt", "v2"), folder)


def test_publish_copies_a_complete_run(results):
    save_report(results / "runs" / "20260101-000000")
    (report,) = ui.list_reports()
    assert report["can_publish"] and not report["official"]
    ui.publish(report["id"])
    assert sorted(p.name for p in results.glob("fake*")) == [
        "fake-agent-v2.json",
        "fake-agent-v2.md",
    ]
    assert [r["official"] for r in ui.list_reports()].count(True) == 1


@pytest.mark.parametrize("kwargs", [{"n_cases": 3}, {"status": "error"}])
def test_partial_or_broken_run_cannot_be_published(results, kwargs):
    save_report(results / "runs" / "20260101-000000", **kwargs)
    (report,) = ui.list_reports()
    assert not report["can_publish"]
    with pytest.raises(ui.BadRequest):
        ui.publish(report["id"])


def test_report_ids_cannot_leave_the_results_folder(results):
    (results.parent / "secret.json").write_text("{}")
    with pytest.raises(ui.BadRequest):
        ui.load_report("../secret.json")


# ---------------------------------------------------------------- HTTP


@pytest.fixture
def request_ui():
    server = ui.make_server(fake_runner("print('hi')"), port=0)
    threading.Thread(target=server.serve_forever, daemon=True).start()

    def send(method, path, body=None, **headers):
        con = http.client.HTTPConnection("127.0.0.1", server.server_address[1], timeout=10)
        con.request(method, path, body, headers)
        res = con.getresponse()
        return res.status, res.read()

    yield send
    server.shutdown()
    server.server_close()


def test_page_and_status(request_ui):
    code, page = request_ui("GET", "/")
    assert code == 200 and b"sql-agent" in page
    code, body = request_ui("GET", "/api/status")
    assert code == 200 and len(json.loads(body)["cases"]["v2"]) == 14


def test_other_websites_cannot_use_the_server(request_ui):
    # DNS rebinding: evil.com resolves to 127.0.0.1, but the Host header gives it away.
    assert request_ui("GET", "/api/status", Host="evil.com")[0] == 403
    # A cross-site form can post, but not as application/json.
    assert request_ui("POST", "/api/run", "{}", **{"Content-Type": "text/plain"})[0] == 400


def test_run_over_http(request_ui):
    json_type = {"Content-Type": "application/json"}
    code, body = request_ui("POST", "/api/run", '{"kind": "build-warehouse"}', **json_type)
    assert code == 200 and json.loads(body)["command"] == "sql-agent build-warehouse"
    code, body = request_ui("POST", "/api/run", '{"kind": "nope"}', **json_type)
    assert code == 400 and "error" in json.loads(body)


def test_read_dotenv(tmp_path):
    env = tmp_path / ".env"
    env.write_text('# comment\nA=1\nB="two"\nEMPTY=\n')
    assert read_dotenv(env) == {"A": "1", "B": "two"}
    assert read_dotenv(tmp_path / "missing") == {}


def test_repeat_reports_are_listed_and_shown_as_one_list(tmp_path, monkeypatch):
    rows = [
        evals.CaseResult("a", "hard", "q", ok, "ok", 2, 2, 0, 10, 1, 1.0, "SELECT 1", "x")
        for ok in (True,)
    ]
    runs = [evals.summarize(rows, "fake", "agent", "prompt", "v2") for _ in range(2)]
    evals.write_report(evals.summarize_repeats(runs), tmp_path)
    monkeypatch.setattr(ui, "_report_files", lambda: {"r": tmp_path / "fake-agent-v2-x2.json"})
    (listed,) = ui.list_reports()
    assert listed["repeats"] == 2 and listed["accuracy"] == 100.0 and not listed["can_publish"]
    assert [r["id"] for r in ui.load_report("r")["results"]] == ["a (run 1)", "a (run 2)"]
