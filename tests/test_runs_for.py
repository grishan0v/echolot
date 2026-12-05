"""Run-count estimates from an analyzed set's existing spread."""

from __future__ import annotations

import contextlib
import io
import json

import pytest

from echolot import demo, main, recorder, stats


def _analyze(*args):
    out, err = io.StringIO(), io.StringIO()
    with recorder.isolated(), contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        code = main.main(["analyze", *map(str, args)])
    return code, out.getvalue(), err.getvalue()


def test_fixture_set_uses_the_report_spread(tmp_path, monkeypatch):
    traces = demo.write(tmp_path)
    monkeypatch.chdir(tmp_path)
    code, out, err = _analyze(".", "--runs-for", "50ms", "-j", "1")
    assert code == 0, err
    assert "--runs-for 50 ms (assuming" in out
    report = json.loads((tmp_path / ".echolot/out/report.json").read_text())
    values = report["window"]["values"]
    needed = stats.runs_needed(len(values), len(values), stats.resolves(values), 50)
    assert f"Scenario window: about {needed} runs a side." in out
    detector = next(d for d in report["detectors"] if d["id"] == "main_thread_block")
    row = detector["rows"][0]
    spread = row["spread"]["self_ms"]
    count = len(spread["values"])
    row_needed = stats.runs_needed(count, count, spread["resolves_ms"], 50)
    assert f"(self_ms): about {row_needed} runs a side (counting runs where this row was found)." in out
    assert "main_thread_outlier / inflate (total_ms): too few runs" in out
    assert "uninstrumented_cpu / DefaultDispatch" not in out
    assert "runs_for" not in report

    code, out, err = _analyze(".", "--runs-for", "12.5ms", "-j", "1")
    assert code == 0, err
    assert "--runs-for 12.5 ms (assuming" in out

    code, out, err = _analyze(*traces[:3], "--runs-for", "50ms", "-j", "1")
    assert code == 0, err
    section = out.split("--runs-for: ", 1)[1]
    assert section == "too few runs to estimate a spread; at least four runs are needed.\n"


@pytest.mark.parametrize("text", ["0ms", "-1ms", "1s", "50", "nanms", "1e2ms", "9" * 400 + "ms"])
def test_invalid_duration_is_refused(text):
    with pytest.raises(SystemExit):
        main.build_parser().parse_args(["analyze", "trace", "--runs-for", text])


def test_already_resolvable_and_large_estimates():
    report = {"window": {"values": [0.0, 10.0, 20.0, 30.0]}, "detectors": []}
    assert "no more runs estimated beyond 4 a side" in main._runs_for(report, 100.0)
    assert "target equals the measured resolution; no run count estimated" in main._runs_for(report, 30.0)
    assert "more runs will not settle it (past 100 a side)" in main._runs_for(report, 1e-300)


def test_a_count_past_a_round_of_collect_is_said_as_that():
    report = {"window": {"values": [0.0, 10.0, 20.0, 30.0]}, "detectors": []}
    reach = stats.resolves(report["window"]["values"])
    assert stats.runs_needed(4, 4, reach, 1.0) > stats.SETTLES_UP_TO
    assert ("Scenario window: more runs will not settle it (past 100 a side)."
            in main._runs_for(report, 1.0))


def test_the_duration_is_read_once_into_milliseconds():
    assert main._runs_for_duration(" 12.5ms ") == 12.5
    assert main.build_parser().parse_args(["analyze", "t", "--runs-for", "50ms"]).runs_for == 50.0
