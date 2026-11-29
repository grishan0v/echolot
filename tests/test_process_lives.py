#!/usr/bin/env python3
"""Which process is the app's when the mask matches more than one (#1072, #1073).

A fork of the app that has not run a program of its own yet carries the
app's name, and is the app's child rather than a process the mask could
mean. Processes of one name and uid whose lives follow one another are one
process that died and was started again inside the recording: one life is
read, the scenario's, and the report says which. The doctor checks pin
`fixture.native_child` and `fixture.restarted`; here each part of the rule,
and what it leaves alone, gets a case of its own.
"""

from __future__ import annotations

import contextlib
import copy
import io
import json
import sys
from pathlib import Path

import pytest
import yaml

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from tests.support import check  # noqa: E402

from echolot import fixture, recorder  # noqa: E402
from echolot import report as report_mod  # noqa: E402
from echolot.analyze import _lives, _resolve_process, analyze_trace  # noqa: E402
from echolot.config import Config  # noqa: E402
from echolot.main import main  # noqa: E402
from echolot.render import _restart_lines, window_view  # noqa: E402
from echolot.tp import TraceSession  # noqa: E402

APP = fixture.APP_NAME
OLD, NEW, CLEAR = fixture.APP_PID, fixture.RESTART_NEW_PID, fixture.RESTART_CLEAR_PID


def _run(*argv: str) -> tuple[int, str, str]:
    out, err = io.StringIO(), io.StringIO()
    with recorder.isolated(), contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        code = main(list(argv))
    return code, out.getvalue(), err.getvalue()


@pytest.fixture(scope="module")
def restarted(tmp_path_factory) -> Path:
    path = tmp_path_factory.mktemp("lives") / "restart_iter000.perfetto-trace"
    path.write_bytes(fixture.restarted())
    return path


def _analyzed(trace: Path, **scenario) -> tuple[dict, str]:
    err = io.StringIO()
    cfg = Config({"project": {"package": APP, "process": APP},
                  "scenario": {"name": "restart", **scenario}})
    with contextlib.redirect_stderr(err):
        return analyze_trace(trace, cfg), err.getvalue()


def _row(upid, start, end, uid=10123, slices=1, name=APP) -> dict:
    return {"upid": upid, "pid": upid, "name": name, "uid": uid, "start_ts": start,
            "end_ts": end, "slices": slices}


# --- the lives of one process -----------------------------------------------------

def test_one_name_and_uid_one_after_the_other_are_lives_the_earliest_first() -> None:
    old, new = _row(1, None, 500, slices=9), _row(2, 560, None)
    check("the earliest first, whatever the order by slices", _lives([old, new]) == [old, new],
          _lives([old, new]))
    check("and the same with the second life first by slices",
          _lives([new, old]) == [old, new], _lives([new, old]))


def test_the_kernel_may_free_the_dead_life_after_the_next_has_started() -> None:
    old, new = _row(1, None, 600), _row(2, 560, None)
    check("an overlap of one uid is the teardown, and still a restart",
          _lives([old, new]) == [old, new])
    check("without a uid, only lives that do not overlap are taken for one process",
          _lives([_row(1, None, 600, uid=None), _row(2, 560, None, uid=None)]) == [])
    check("and lives that do not overlap are, uid or not",
          len(_lives([_row(1, None, 500, uid=None), _row(2, 560, None, uid=None)])) == 2)


def test_two_alive_at_once_or_two_users_are_not_lives_of_one_process() -> None:
    check("both alive before the recording: not one process twice",
          _lives([_row(1, None, 500), _row(2, None, None)]) == [])
    check("the app of another user, the same name under another uid",
          _lives([_row(1, None, 500), _row(2, 560, None, uid=1010123)]) == [])
    check("another process of the app is no life of it",
          _lives([_row(1, None, 500), _row(2, 560, None, name=f"{APP}:clear")]) == [])


# --- a fork under the app's name ------------------------------------------------

def _fork_by_comm(path: Path) -> Path:
    """An app whose name is longer than a thread's fifteen characters, and a
    fork of it the process list never read: trace_processor names the fork
    after the thread that forked it, the app's main thread."""
    app, pid, child = "org.example.browser.app", 6100, 6150
    builder = fixture.TraceProtoBuilder()
    fixture.process_tree(builder, [(pid, app, {pid: app[-15:]})])
    seq = iter(range(10**6))
    frames = fixture._frames_at(pid, [20, 70])
    by_cpu = {0: [(fixture.ms(t), next(seq), "print", pid, buf) for t, buf in frames],
              1: [(fixture.ms(40), next(seq), "newtask", pid, child, app[-15:]),
                  (fixture.ms(60), next(seq), "free", child, app[-15:])]}
    fixture.ftrace(builder, by_cpu)
    path.write_bytes(builder.serialize())
    return path


def test_a_fork_named_after_the_main_thread_is_the_app_too(tmp_path: Path) -> None:
    path = _fork_by_comm(tmp_path / "comm.perfetto-trace")
    err = io.StringIO()
    with TraceSession(path) as tp, contextlib.redirect_stderr(err):
        named = tp.query("SELECT pid, name FROM process WHERE pid = 6150")
        found = _resolve_process(tp, "*browser*", str(path))
    check("the trace names the fork after the app's main thread",
          named == [{"pid": 6150, "name": "ple.browser.app"}], named)
    check("and the mask that matches both takes the app alone, and says nothing",
          [r["pid"] for r in found] == [6100] and not err.getvalue(), (found, err.getvalue()))


def test_the_exact_name_reports_on_the_app_with_no_warning(tmp_path: Path) -> None:
    path = tmp_path / "child.perfetto-trace"
    path.write_bytes(fixture.native_child())
    cfg = Config({"project": {"package": APP, "process": APP}, "scenario": {"name": "child"}})
    err = io.StringIO()
    with contextlib.redirect_stderr(err):
        got = analyze_trace(path, cfg)
    check("the app, and no other process the mask matched",
          got["window"]["pid"] == fixture.APP_PID and "process_alternatives" not in got["window"]
          and "restart" not in got["window"], got["window"])
    check("nothing said of a second process", "matched" not in err.getvalue(), err.getvalue())


# --- the life read, and what is said of it --------------------------------------

def test_the_scenario_chooses_the_life(restarted: Path) -> None:
    for scenario, pid, by in (({}, OLD, "slices"),
                              ({"start": {"name": "deliverInputEvent*"}}, OLD, "start"),
                              ({"start": {"name": "bindApplication"}}, NEW, "start"),
                              ({"start": {"name": "nothing.like.it"}}, OLD, "slices"),
                              ({"window": "launch"}, NEW, "launch"),
                              ({"window": "whole"}, OLD, "slices")):
        got, _ = _analyzed(restarted, **scenario)
        w = got["window"]
        check(f"{scenario or 'no anchors'}: pid {pid}, by {by}",
              (w["pid"], w["restart"]["by"], w["restart"]["measured"]) == (pid, by, pid),
              w["restart"])


def test_the_startup_is_the_life_reads_own(restarted: Path) -> None:
    first, _ = _analyzed(restarted)
    second, _ = _analyzed(restarted, start={"name": "bindApplication"})
    check("the first life has no launch in the recording: no startup",
          first["window"]["startup"] is None, first["window"]["startup"])
    check("the second life's launch is its own",
          (second["window"]["startup"] or {}).get("type") == "cold", second["window"]["startup"])
    md = report_mod.to_markdown(second)
    check("and the line names the anchor that chose it",
          f"The report reads pid {NEW}, the life the start anchor `bindApplication` is first "
          f"in, and what pid {OLD} did is not in its numbers." in md
          and "A start anchor in the scenario reads" not in md, md)


def test_probe_reads_the_life_with_the_most_slices_and_says_so(restarted: Path) -> None:
    code, out, err = _run("probe", str(restarted), "--process", APP)
    check("probe exits 0 on the first life", code == 0 and f"(pid {OLD})" in out, out + err)
    check("and says the process restarted, with no scenario to point at",
          err.count("[!]") == 1 and f"as pid {OLD}, then pid {NEW}, and one life is read: the "
          f"one with the most slices." in err and "scenario" not in err and "Narrow" not in err,
          err)


def test_another_process_beside_the_lives_is_still_narrowed(restarted: Path) -> None:
    err = io.StringIO()
    with TraceSession(restarted) as tp, contextlib.redirect_stderr(err):
        found = _resolve_process(tp, f"{APP}*", str(restarted))
    said = err.getvalue()
    check("the first life, then the rest by slices",
          [r["pid"] for r in found] == [OLD, NEW, CLEAR], found)
    check("the restart said, and `:clear` named by pid with the advice to narrow",
          f"pid {CLEAR} {fixture.RESTART_CLEAR_NAME} (430 to 680 ms, 0 slices)" in said
          and "died and was started again" in said and said.endswith(
              "Narrow it with project.process in the config.\n"), said)


def test_the_cli_writes_the_line_and_the_window_view(restarted: Path, tmp_path: Path) -> None:
    config = tmp_path / "echolot.yml"
    config.write_text(yaml.safe_dump({"project": {"package": APP, "process": APP},
                                      "scenario": {"name": "restart"}}), encoding="utf-8")
    out = tmp_path / "out"
    code, _, err = _run("analyze", str(restarted), "-c", str(config), "-o", str(out))
    md = (out / "report.md").read_text(encoding="utf-8")
    check("analyze exits 0, with the line under the header", code == 0 and (
        f"died and was started again inside the recording: pid {OLD} ended 480 ms into the "
        f"window and pid {NEW} began 60 ms later" in md), err + md)
    rep = json.loads((out / "report.json").read_text(encoding="utf-8"))
    check("--window says it short", f"read pid {OLD}, the most slices" in window_view(rep),
          window_view(rep))


def test_a_set_says_how_many_recordings_restarted(restarted: Path) -> None:
    one, _ = _analyzed(restarted)
    two = report_mod.aggregate([{**one, "trace": "/x/restart_iter000.perfetto-trace"},
                                {**copy.deepcopy(one), "trace": "/x/restart_iter001.perfetto-trace"}])
    check("both restarted: 2/2, from the first", two["window"]["restart"]["runs"] == "2/2"
          and two["window"]["restart"]["trace"] == "restart_iter000.perfetto-trace",
          two["window"]["restart"])
    check("and the line says each of them",
          "died and was started again inside each of the 2 recordings; in `restart_iter000`,"
          in report_mod.to_markdown(two), report_mod.to_markdown(two))


def test_a_restart_whose_lives_overlap_is_said_as_such() -> None:
    w = {"process": APP, "pid": OLD,
         "restart": {"measured": OLD, "by": "slices", "beside": [],
                     "lives": [{"pid": OLD, "start_ms": None, "end_ms": 520.0, "slices": 9},
                               {"pid": NEW, "start_ms": 500.0, "end_ms": None, "slices": 3}]}}
    said = "\n".join(_restart_lines(w))
    check("the next life began before the last was gone",
          f"pid {OLD} ended 520 ms into the window and pid {NEW} began 20 ms before that"
          in said, said)


def test_a_report_without_pids_still_names_the_others() -> None:
    w = {"process": APP, "pid": OLD, "process_alternatives": [{"name": f"{APP}:remote",
                                                               "slices": 3}]}
    view = window_view({"window": w, "detectors": [], "summary": {}})
    check("a report read back from before pids were kept",
          f"Other processes the mask matched: `{APP}:remote`" in view
          and "pid None" not in view, view)
