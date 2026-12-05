#!/usr/bin/env python3
"""The app's process under the name the kernel cut, its last 15 characters.

A cold-start round of thirty went on with 27: three recordings carried the
app's process as `xample.app.beta`, `com.example.app.beta` cut by the kernel,
and `project.process = 'com.example.app.beta*'` matched none of them. Such a
process, alone under the mask's last fifteen characters, is now the app's,
and the report's environment says how it was found. Two of them are still
refused, with the same advice; a trace with neither is left out as before.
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

from echolot import fixture, recorder, render  # noqa: E402
from echolot.main import main  # noqa: E402

APP = fixture.TAIL_APP
TAIL = fixture.TAIL_NAME
NOTE = f"process matched by its 15-character name, {TAIL}"
ADVICE = f"try project.process = '*{TAIL}'"
SCENARIO = {"name": "start", "start": {"name": "AppStart"}, "end": {"name": "Screen.firstFrame"}}


@pytest.fixture(scope="module")
def traces(tmp_path_factory) -> dict[str, Path]:
    """Recordings of one start, each its own bytes: three with the app's
    whole name, one with its cut name alone, one where another process
    shares the cut name, and one with no process of the app at all."""
    where = tmp_path_factory.mktemp("set")
    builds = {"start_iter000": (APP, ("com.other.one",)),
              "start_iter001": (APP, ("com.other.two",)),
              "start_iter002": (APP, ("com.other.three",)),
              "start_iter003": (TAIL, ()),
              "start_iter004": (TAIL, ("org.example.app.beta",)),
              "start_iter005": ("com.other.thing", ())}
    out = {}
    for name, (process, others) in builds.items():
        out[name] = where / f"{name}.perfetto-trace"
        out[name].write_bytes(fixture.tail_named(process, others))
    return out


def _analyze(tmp_path: Path, *given: Path, process: str = f"{APP}*",
             tag: str = "out") -> tuple[int, str, dict | None, str]:
    config = tmp_path / f"{tag}.yml"
    config.write_text(yaml.safe_dump({"project": {"package": APP, "process": process},
                                      "scenario": SCENARIO}), encoding="utf-8")
    out = tmp_path / tag
    err = io.StringIO()
    with recorder.isolated(), contextlib.redirect_stdout(io.StringIO()), \
            contextlib.redirect_stderr(err):
        code = main(["analyze", *map(str, given), "-c", str(config), "-o", str(out)])
    if code:
        return code, err.getvalue(), None, ""
    rep = json.loads((out / "report.json").read_text(encoding="utf-8"))
    rep.pop("generated_at", None)
    return code, err.getvalue(), rep, (out / "report.md").read_text(encoding="utf-8")


def test_the_apps_process_under_its_cut_name_alone_is_read(
        tmp_path: Path, traces: dict[str, Path]) -> None:
    for process in (f"{APP}*", APP):
        code, err, rep, _ = _analyze(tmp_path, traces["start_iter003"], process=process,
                                     tag=f"one-{process.endswith('*')}")
        check(f"read under {process}", code == 0, err[-800:])
        check("the process it took is the cut name's", rep["window"]["process"] == TAIL,
              rep["window"])
        check("the environment says how it was found",
              rep["environment"].get("process_matched") == NOTE, rep["environment"])
        check("and stderr", f"[i] start_iter003.perfetto-trace: {NOTE} "
              f"(pid {fixture.TAIL_PID})." in err, err[-800:])


def test_it_reads_as_the_whole_name_reads_but_for_the_name(
        tmp_path: Path, traces: dict[str, Path]) -> None:
    alone = tmp_path / "start_iter003.perfetto-trace"
    alone.write_bytes(fixture.tail_named(APP))
    _, _, cut, _ = _analyze(tmp_path, traces["start_iter003"], tag="cut")
    _, err, whole, _ = _analyze(tmp_path, alone, tag="whole")
    check("a process the mask matches says nothing new",
          "process_matched" not in whole["environment"] and "[i] " not in err
          and "15-character" not in err, (whole["environment"], err[-600:]))
    check("every detector's rows the same",
          [(d["id"], d["rows"]) for d in cut["detectors"]]
          == [(d["id"], d["rows"]) for d in whole["detectors"]], cut["detectors"])
    check("the environment by the note alone",
          {k: v for k, v in cut["environment"].items() if k != "process_matched"}
          == whole["environment"], cut["environment"])
    check("the window by the process's name alone",
          {**cut["window"], "process": APP} == whole["window"], (cut["window"], whole["window"]))


def test_a_set_keeps_the_recording_and_says_it_of_one(
        tmp_path: Path, traces: dict[str, Path]) -> None:
    code, err, rep, _ = _analyze(tmp_path, *(traces[f"start_iter00{i}"] for i in range(4)),
                                 tag="set")
    check("all four read", code == 0 and len(rep["traces"]) == 4 and "no_window" not in rep,
          err[-800:])
    check("the merged environment says in how many",
          rep["environment"].get("process_matched") == f"{NOTE}, in 1 of 4 recordings",
          rep["environment"])


def test_two_processes_under_the_cut_name_are_refused_with_the_advice(
        tmp_path: Path, traces: dict[str, Path]) -> None:
    code, err, _, _ = _analyze(tmp_path, traces["start_iter004"], tag="two")
    check("refused, with the mask to try", code == 2 and err.strip().splitlines()[-1].startswith(
        "error: no process in trace start_iter004.perfetto-trace matches project.process = "
        f"'{APP}*'.") and ADVICE in err, err[-800:])
    code, err, rep, _ = _analyze(tmp_path, *(traces[f"start_iter00{i}"] for i in (0, 1, 2, 4)),
                                 tag="set-two")
    check("in a set: left out", code == 0 and len(rep["traces"]) == 3
          and [Path(e["trace"]).name for e in rep["no_window"]]
          == ["start_iter004.perfetto-trace"], err[-800:])
    check("with the same sentence", ADVICE in rep["no_window"][0]["said"]
          and "process_matched" not in rep["environment"], rep["no_window"])
    line = next(ln for ln in err.splitlines() if ln.startswith("[!] Left out:"))
    check("the line says it is the mask, and when a set stops",
          line == f"[!] {render.no_window_said(rep['no_window'], 3)} "
          "`start_iter004.perfetto-trace` is left out by the mask, not by what was recorded: "
          f"2 processes carry `{TAIL}`, the mask's last 15 characters, and the name cannot "
          "tell which is the app's. A set stops only when half of it or more is left out, "
          "so this one goes on without it.", line)


def test_a_recording_with_no_process_of_the_app_is_left_out_as_before(
        tmp_path: Path, traces: dict[str, Path]) -> None:
    code, err, rep, _ = _analyze(tmp_path, *(traces[f"start_iter00{i}"] for i in (0, 1, 2, 5)),
                                 tag="absent")
    check("left out", code == 0 and len(rep["traces"]) == 3
          and [Path(e["trace"]).name for e in rep["no_window"]]
          == ["start_iter005.perfetto-trace"], err[-800:])
    line = next(ln for ln in err.splitlines() if ln.startswith("[!] Left out:"))
    check("with the line it had", line == f"[!] {render.no_window_said(rep['no_window'], 3)}"
          and ADVICE in line and "by the mask" not in line, line)


def test_a_mask_no_longer_than_the_kernel_keeps_takes_nothing_by_its_tail(
        tmp_path: Path, traces: dict[str, Path]) -> None:
    """A name of fifteen characters or fewer arrives whole: a process that
    ends in it is another process, not the mask's under a cut name."""
    code, err, _, _ = _analyze(tmp_path, traces["start_iter003"], process=TAIL[1:],
                               tag="short")
    check("refused", code == 2 and "no process in trace start_iter003.perfetto-trace matches"
          in err and "15-character" not in err, err[-800:])
