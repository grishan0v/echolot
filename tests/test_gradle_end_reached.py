#!/usr/bin/env python3
"""A gradle round whose test failed: the traces it kept are read for the
scenario's end anchor, and a line under the test's says whether the app got
there (main._end_reached, runner.gradle_failed).

Reached, the test's own wait or selector is the likely cause; not reached,
the app is. A round that passed reads nothing more.

The traces are fixture.stale_wait: the app's end section `menu_loaded` 8.6 s
after `bindApplication`, or no end section at all.
"""

from __future__ import annotations

import json
import shlex
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from echolot import fixture, recorder, runner, tp  # noqa: E402
from echolot.main import main  # noqa: E402
from tests.support import check  # noqa: E402
from tests.test_collect_fake_adb import (  # noqa: E402,F401
    GRADLE_CONFIG,
    no_adb,
    wrapper,
)

THROWN = "java.lang.AssertionError: Menu (menu_button) not loaded within 20000 ms"
TEST = "StartupBenchmark_startup"
REACHED = ("the app reached `menu_loaded` 8.6 s after `bindApplication` in 1 of 1 kept traces, "
           "and the test failed after that: its own wait or selector is the likely cause")
NOT_REACHED = ("the app did not reach `menu_loaded` in 1 of 1 kept traces: the app, not the "
               "test, is the suspect")


def _config(end: str) -> str:
    return GRADLE_CONFIG.replace(
        "  name: startup\n",
        f"  name: startup\n  start: {{name: bindApplication}}\n  end: {{name: {end}}}\n")


def _results(failed: bool) -> str:
    inside = (f"><failure>{THROWN}\n\tat com.example.benchmark.StartupBenchmark.startup"
              f"(StartupBenchmark.kt:30)\n</failure></testcase>" if failed else " />")
    return ('<testsuites><testsuite name="com.example.benchmark.StartupBenchmark">'
            '<testcase name="startup" classname="com.example.benchmark.StartupBenchmark"'
            f'{inside}</testsuite></testsuites>')


def _project(tmp_path: Path, *, reached: bool = True, failed: bool = True,
             end: str = fixture.STALE_END) -> Path:
    """A project whose wrapper leaves one test's result and its one trace,
    and exits 1 when the test failed."""
    staged = tmp_path / "staged"
    results = staged / fixture.CONNECTED_RESULTS
    results.mkdir(parents=True)
    (results / "TEST-Pixel 6 - 14.xml").write_text(_results(failed), encoding="utf-8")
    traces = staged / fixture.CONNECTED_TRACES / "Pixel 6 - 14"
    traces.mkdir(parents=True)
    (traces / f"{TEST}_iter000_2026-12-02-10-00-00.perfetto-trace").write_bytes(
        fixture.stale_wait(reached))
    project = tmp_path / "project"
    wrapper(project / "app", f"cp -R {shlex.quote(str(staged / 'benchmark'))} .\n"
                             + ("echo '> Task :benchmark:connectedBenchmarkAndroidTest FAILED'\n"
                                "exit 1\n" if failed else "exit 0\n"))
    (project / "echolot.yml").write_text(_config(end), encoding="utf-8")
    return project


def _collect(project: Path, monkeypatch, capsys) -> tuple[int, str]:
    monkeypatch.chdir(project.parent)
    with recorder.isolated():
        code = main(["collect", "-c", str(project / "echolot.yml")])
    return code, capsys.readouterr().err


def _under_the_test(err: str) -> str | None:
    """The line under the failed test's line in `not collected:`, or None."""
    lines = err.splitlines()
    at = next((i for i, ln in enumerate(lines) if ln == f"  {TEST}: 1, its test failed"), None)
    if at is None or at + 1 >= len(lines) or not lines[at + 1].startswith("    "):
        return None
    return lines[at + 1].strip()


@pytest.mark.usefixtures("no_adb")
def test_a_test_that_failed_after_the_end_points_at_the_test(tmp_path, monkeypatch, capsys) -> None:
    project = _project(tmp_path, reached=True)
    code, err = _collect(project, monkeypatch, capsys)
    check("the round failed", code == 2, err[-600:])
    check("under the test that failed: the end reached, when, and the test the likely cause",
          _under_the_test(err) == REACHED, err)
    said = json.loads((project / runner.PROGRESS_FILE).read_text(encoding="utf-8"))
    check("collect.json keeps it, for the page", said.get("reached") == [{"test": TEST, "said": REACHED}],
          said)


@pytest.mark.usefixtures("no_adb")
def test_a_trace_with_no_end_section_points_at_the_app(tmp_path, monkeypatch, capsys) -> None:
    project = _project(tmp_path, reached=False)
    code, err = _collect(project, monkeypatch, capsys)
    check("the round failed", code == 2, err[-600:])
    check("under the test that failed: the end not reached, the app the suspect",
          _under_the_test(err) == NOT_REACHED, err)


@pytest.mark.usefixtures("no_adb")
def test_a_round_that_passed_reads_no_trace_and_says_nothing_more(tmp_path, monkeypatch, capsys) -> None:
    project = _project(tmp_path, failed=False)
    opened: list[str] = []
    real = tp.TraceSession.__init__

    def counted(self, trace_path, *a, **kw):
        opened.append(str(trace_path))
        real(self, trace_path, *a, **kw)

    monkeypatch.setattr(tp.TraceSession, "__init__", counted)
    code, err = _collect(project, monkeypatch, capsys)
    check("the round passed", code == 0, err[-600:])
    check("no trace read", opened == [], opened)
    check("and no line of the end", "the app reached" not in err and "did not reach" not in err, err)


@pytest.mark.usefixtures("no_adb")
def test_the_name_the_anchor_check_offered_is_read_and_said(tmp_path, monkeypatch, capsys) -> None:
    """The end anchor in echolot.yml is in no string of the code, which has a
    name that reads like it: that name is the one looked for."""
    project = _project(tmp_path, end="menu_loaded_mark")
    code_dir = project / "app" / "src" / "main" / "kotlin" / "com" / "example"
    code_dir.mkdir(parents=True)
    (code_dir / "Menu.kt").write_text(
        'package com.example\n\nimport android.os.Trace\n\n'
        'fun shown() {\n    Trace.beginSection("menu_loaded")\n    Trace.endSection()\n}\n',
        encoding="utf-8")
    code, err = _collect(project, monkeypatch, capsys)
    check("the round failed", code == 2, err[-600:])
    check("read for the code's name, and said so",
          _under_the_test(err) == REACHED + "; `menu_loaded` is the name the code has in place of "
                                            "the end anchor `menu_loaded_mark`", err)


def test_the_line_counts_the_traces_and_says_what_the_times_are_from() -> None:
    from echolot.main import _reached_said

    check("several traces, every one reached: the times between the first and the last",
          _reached_said("done", None, [(8_400.0, 8_500.0), (8_900.0, 9_000.0)])
          == "the app reached `done` from 8.4 s to 8.9 s after `bindApplication` in 2 of 2 kept "
             "traces, and the test failed after that: its own wait or selector is the likely cause")
    check("a process born before one recording: every time from the recording's start",
          _reached_said("done", None, [(None, 1_200.0), (8_000.0, 8_100.0)]).startswith(
              "the app reached `done` from 1.2 s to 8.1 s into the recording in 2 of 2"))
    check("one trace of three that did not get there is the app's",
          _reached_said("done", None, [(8_400.0, 8_500.0), None, (8_500.0, 8_600.0)])
          == "the app did not reach `done` in 1 of 3 kept traces: the app, not the test, is the suspect")
    check("nothing read, nothing said", _reached_said("done", None, []) is None)


def test_a_scenario_with_no_end_or_a_trace_of_no_app_says_nothing(tmp_path) -> None:
    from echolot.config import Config
    from echolot.main import _end_looked_for, _end_reached

    def of(scenario: dict) -> Config:
        return Config({"project": {"package": fixture.APP_NAME}, "scenario": {"name": "s", **scenario}})

    check("no end, `?` or a window of its own: nothing to look for",
          [_end_looked_for(of(s), []) for s in ({}, {"end": {"name": "?"}}, {"window": "launch"})]
          == [None] * 3)
    cfg = of({"end": {"name": fixture.STALE_END}})
    other = tmp_path / "other.perfetto-trace"
    other.write_bytes(fixture.failed_start())
    broken = tmp_path / "broken.perfetto-trace"
    broken.write_bytes(b"no trace")
    check("a trace with no slice of the app's, or none at all, is no answer",
          _end_reached(cfg, [other, broken], (fixture.STALE_END, None)) is None)
