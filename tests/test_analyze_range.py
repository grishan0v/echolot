#!/usr/bin/env python3
"""`analyze --range`: an explicit stretch of one trace as the window (#1256).

A stretch spotted in Perfetto — a spike, a run of late frames, an idle gap —
had to be measured by writing temporary anchors into `echolot.yml`. Now it
is a flag: two raw trace timestamps or two offsets from the trace's start,
told apart by their syntax. The window is `defined_by: range`, the report is
a look, and the range is in the cache key. The rule on the fixture is the
self-check's; here: the flag, the config, the command, `compare`, the
investigation and the cache.
"""

from __future__ import annotations

import contextlib
import io
import json
import sys
from pathlib import Path

import pytest
import yaml

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from tests.support import check  # noqa: E402

from echolot import fixture, recorder, selftest, trace_cache  # noqa: E402
from echolot import hunt as hunt_mod  # noqa: E402
from echolot import launch as launch_mod  # noqa: E402
from echolot.config import NO_ANCHOR, Config, ConfigError, Range, parse_range  # noqa: E402
from echolot.main import main  # noqa: E402

MS = 1_000_000


def _cli(*argv: str) -> tuple[int, str, str]:
    out, err = io.StringIO(), io.StringIO()
    with recorder.isolated(), contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        code = main(list(argv))
    return code, out.getvalue(), err.getvalue()


# --- the flag -----------------------------------------------------------------------

def test_the_two_forms_are_told_apart_by_their_syntax() -> None:
    raw = parse_range("184239100000000..184239900000000")
    check("bare numbers are raw trace nanoseconds",
          (raw.start, raw.end, raw.unit) == (184239100000000, 184239900000000, "ns"), raw)
    check("kept as whole numbers", isinstance(raw.start, int) and isinstance(raw.end, int), raw)
    off = parse_range(" 500ms..900.5ms ")
    check("`ms` is an offset from the trace's start",
          (off.start, off.end, off.unit, off.text) == (500.0, 900.5, "ms", "500ms..900.5ms"), off)


@pytest.mark.parametrize("text, said", [
    ("900ms..500ms", "the end is not after the start"),
    ("500ms..500ms", "the end is not after the start"),
    ("20..10", "the end is not after the start"),
    ("500ms..184239900000000", "Write both one way"),
    ("100.5..200", "whole number of nanoseconds"),
    ("500ms-900ms", "takes <start>..<end>"),
    ("500ms..", "takes <start>..<end>"),
    ("1s..2s", "takes <start>..<end>"),
    ("-5ms..10ms", "takes <start>..<end>"),
])
def test_a_range_that_cannot_be_meant_is_refused_in_a_sentence(text: str, said: str) -> None:
    with pytest.raises(ConfigError) as e:
        parse_range(text)
    check(f"{text}: {said}", f"--range {text.strip()}" in str(e.value) and said in str(e.value),
          e.value)


# --- the config ---------------------------------------------------------------------

def test_a_range_replaces_the_scenarios_window_and_keeps_the_rest() -> None:
    cfg = Config({**selftest.FIXTURE_CONFIG,
                  "scenario": {**selftest.FIXTURE_CONFIG["scenario"], "budget_ms": 900}})
    before = (cfg.scenario_name, cfg.process, cfg.report_dir)
    cfg.range = parse_range("100ms..600ms")
    check("no anchor", (cfg.scenario_start, cfg.scenario_end) == (NO_ANCHOR, NO_ANCHOR))
    check("the window is the range", cfg.scenario_window == "range")
    check("the scenario's budget is no verdict on a stretch someone chose",
          cfg.scenario_budget_ms is None)
    check("its name, process and report directory stay",
          (cfg.scenario_name, cfg.process, cfg.report_dir) == before)
    launch = Config({"project": selftest.FIXTURE_CONFIG["project"],
                     "scenario": {"name": "cold", "window": "launch"}})
    launch.range = parse_range("1..2")
    check("over a launch scenario too", launch.scenario_window == "range")


def test_the_range_is_in_the_cache_key(tmp_path: Path) -> None:
    trace = tmp_path / "t.perfetto-trace"
    trace.write_bytes(b"not read")
    cfg = Config(selftest.FIXTURE_CONFIG)

    def key(rng: Range | None) -> str:
        cfg.range = rng
        return trace_cache.key(trace, cfg, [])
    whole = key(None)
    one, again = key(parse_range("100ms..600ms")), key(parse_range("100ms..600ms"))
    check("a ranged look is never the scenario's report", one != whole)
    check("one range keys alike", one == again)
    check("another range keys apart", key(parse_range("100ms..700ms")) != one)
    check("and so does the same range typed another way",
          key(parse_range("100.0ms..600ms")) != one)


# --- the command --------------------------------------------------------------------

def _project(tmp_path: Path, monkeypatch, config: dict = selftest.FIXTURE_CONFIG) -> Path:
    monkeypatch.chdir(tmp_path)
    monkeypatch.delenv("ECHOLOT_NO_RECORD", raising=False)
    (tmp_path / "echolot.yml").write_text(yaml.safe_dump(config), encoding="utf-8")
    trace = tmp_path / "fixture.perfetto-trace"
    trace.write_bytes(fixture.build())
    return trace


def test_analyze_range_measures_the_stretch_as_a_look(tmp_path: Path, monkeypatch) -> None:
    trace = _project(tmp_path, monkeypatch)
    code, out, err = _cli("analyze", str(trace), "--range", "100ms..600ms", "--full")
    check("exit 0", code == 0, err[-800:])
    check("said where it goes and why", "made with --range" in err and "look" in err, err[-800:])
    check("the scenario's latest report is not touched",
          not (tmp_path / ".echolot/out/report.json").exists())
    report = json.loads((tmp_path / ".echolot/out/look/report.json").read_text())
    w = report["window"]
    start = fixture.BASE_NS + 100 * MS
    check("exactly the stretch", (w["ts_start"], w["ts_end"]) == (start, start + 500 * MS), w)
    check("defined by the range, both ways",
          w["defined_by"] == "range" and w["range"] == {
              "asked": "100ms..600ms", "start_ns": start, "end_ns": start + 500 * MS,
              "start_ms": 100.0, "end_ms": 600.0}, w)
    check("no anchor looked for", (w["start_anchor"], w["end_anchor"]) == (None, None), w)
    check("the critical path is walked back from the range's end",
          (w.get("critical_path") or {}).get("root", {}).get("by") == "main_thread", w)
    check("under the scenario's name", report["scenario"] == "fixture", report["scenario"])
    check("the header prints both forms",
          f"{start} to {start + 500 * MS} ns" in out and "100.0 to 600.0 ms" in out
          and "Scenario window" not in out, out[:1500])
    check("nothing is said about an anchor", "anchor" not in err.lower(), err[-1500:])
    facts = recorder.read(tmp_path / recorder.LOG_FILE)[-1]["facts"]
    check("the run log keeps how the window was defined",
          facts.get("window_defined_by") == "range", facts)
    # The same stretch by Perfetto's own timestamps.
    code, _, err = _cli("analyze", str(trace), "--range", f"{start}..{start + 500 * MS}",
                        "-o", "raw")
    check("raw: exit 0", code == 0, err[-800:])
    raw = json.loads((tmp_path / "raw/report.json").read_text())["window"]
    check("the same window", (raw["ts_start"], raw["ts_end"]) == (w["ts_start"], w["ts_end"]),
          raw)


def test_a_range_outside_the_trace_is_refused(tmp_path: Path, monkeypatch) -> None:
    trace = _project(tmp_path, monkeypatch)
    code, _, err = _cli("analyze", str(trace), "--range", "100ms..99999ms")
    check("exit 2, with where the trace runs",
          code == 2 and "the range is not all inside it" in err
          and f"from {fixture.BASE_NS} to" in err and "Traceback" not in err, err[-800:])
    code, _, err = _cli("analyze", str(trace), "--range", "1..2")
    check("a raw timestamp before the trace too",
          code == 2 and "not all inside it" in err, err[-800:])
    check("and nothing written", not (tmp_path / ".echolot/out/look/report.json").exists())


@pytest.mark.parametrize("argv, said", [
    (("--range", "600ms..100ms"), "the end is not after the start"),
    (("--range", "100ms..600ms", "--whole-trace"), "two answers to where the window is"),
])
def test_refused_before_the_trace_is_read(tmp_path: Path, monkeypatch, argv, said) -> None:
    trace = _project(tmp_path, monkeypatch)
    monkeypatch.setattr("echolot.analyze.analyze_trace",
                        lambda *a, **k: pytest.fail("the trace was read"))
    code, _, err = _cli("analyze", str(trace), *argv)
    check(said, code == 2 and said in err and "Traceback" not in err, err[-600:])


def test_a_range_reads_one_trace(tmp_path: Path, monkeypatch) -> None:
    trace = _project(tmp_path, monkeypatch)
    other = tmp_path / "other.perfetto-trace"
    other.write_bytes(fixture.build())
    monkeypatch.setattr("echolot.analyze.analyze_trace",
                        lambda *a, **k: pytest.fail("the trace was read"))
    code, _, err = _cli("analyze", str(trace), str(other), "--range", "100ms..600ms")
    check("a set is refused", code == 2 and "reads one trace, and this names 2" in err,
          err[-600:])


def test_with_a_scenario_its_thresholds_apply(tmp_path: Path, monkeypatch) -> None:
    config = {"project": selftest.FIXTURE_CONFIG["project"],
              "scenarios": {"cold": {"start": "AppStart", "end": "Screen.firstFrame"},
                            "scroll": {"start": "AppStart", "end": "Screen.firstFrame",
                                       "detectors": {"main_thread_block":
                                                     {"min_slice_ms": 77}}}}}
    trace = _project(tmp_path, monkeypatch, config)
    code, _, err = _cli("analyze", str(trace), "--scenario", "scroll",
                        "--range", "100ms..600ms")
    check("exit 0", code == 0, err[-800:])
    report = json.loads((tmp_path / ".echolot/out/scroll/look/report.json").read_text())
    block = next(d for d in report["detectors"] if d["id"] == "main_thread_block")
    check("the scenario's own threshold", block["params"]["min_slice_ms"] == 77, block["params"])
    check("the scenario's latest report is not touched",
          not (tmp_path / ".echolot/out/scroll/report.json").exists())


def test_compare_refuses_a_range_against_an_anchored_window(tmp_path: Path,
                                                           monkeypatch) -> None:
    trace = _project(tmp_path, monkeypatch)
    for argv in (("-o", "anchored"), ("--range", "100ms..600ms", "-o", "ranged")):
        code, _, err = _cli("analyze", str(trace), *argv)
        check(f"analyze {' '.join(argv)}: exit 0", code == 0, err[-600:])
    code, out, err = _cli("compare", "anchored/report.json", "ranged/report.json")
    check("exit 2: the windows were defined differently",
          code == 2 and "the windows were defined differently" in err
          and "as a range given with `analyze --range`" in err, err[-700:])
    check("the definition", launch_mod.definition(
        json.loads((tmp_path / "ranged/report.json").read_text())) == "range")


# --- the investigation --------------------------------------------------------------

def test_inside_an_investigation_a_range_is_filed_as_a_look(tmp_path: Path,
                                                           monkeypatch) -> None:
    trace = _project(tmp_path, monkeypatch)
    hunt_mod.open_new(tmp_path, "the start got slower", scenario="fixture")
    code, _, err = _cli("analyze", str(trace), "--hunt", "1")
    check("a round: exit 0", code == 0, err[-600:])
    # Another recording, so that only the range can make it a look.
    other = tmp_path / "other.perfetto-trace"
    other.write_bytes(fixture.build(heap=False))
    code, _, err = _cli("analyze", str(other), "--hunt", "1", "--range", "100ms..600ms")
    check("a look: exit 0", code == 0, err[-600:])
    filed = hunt_mod.load(tmp_path)["filed"]
    check("filed as a look", [e["kind"] for e in filed] == ["round", "look"], filed)
    check("and why", "--range 100ms..600ms" in err, err[-800:])


def test_look_names_the_range() -> None:
    rep = {"window": {"defined_by": "range", "range": {"asked": "5ms..9ms"}}}
    check("a range is a look", hunt_mod._look(rep, frozenset({"x"}), [])
          == "it ran with --range 5ms..9ms")
    check("an anchored window is not", hunt_mod._look({"window": {}}, frozenset({"x"}), [])
          is None)
