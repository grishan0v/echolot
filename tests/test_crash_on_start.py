#!/usr/bin/env python3
"""An app that crashed while it started (#1123).

A release build that threw in `Application.onCreate`, on an SM-A515F with
Android 13: its process lived 495 ms and drew no frame, the platform canceled
the launch, and the trace's one launch was the system's dialog that says the
app stopped. `analyze` said "no launch of the app; the launches it holds are
of" that dialog's package, `probe` listed the app's threads and said nothing
of their end, and the crash was named nowhere.

Here, on `fixture.crashed()`: the sentence a trace alone gets, the set's
`Left out` line, the report, its page and `compare`, `calibrate`, `collect`'s
first look and its look at a later repeat that measured no start (#1159), and
`probe`; and that every trace in which the app did not crash while it started
is said as it was.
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

from echolot import compare as compare_mod  # noqa: E402
from echolot import fixture, recorder, runner  # noqa: E402
from echolot import launch as launch_mod  # noqa: E402
from echolot.analyze import analyze_trace  # noqa: E402
from echolot.config import Config, NoWindow  # noqa: E402
from echolot.main import _scenario_ran, main  # noqa: E402
from echolot.pages import report_page  # noqa: E402
from echolot.selftest import BEFORE_FIRST_FRAME, main_thread_trace  # noqa: E402
from echolot.tp import TraceSession  # noqa: E402
from tests.support import check  # noqa: E402
from tests.test_collect_fake_adb import (  # noqa: E402
    ACTIVITY, AM_START, AM_START_UNMEASURED, FakeAdb, kind)

APP = fixture.APP_NAME
EXACT = {"package": APP, "process": APP}
WILD = {"package": APP, "process": f"{APP}*"}
LAUNCH = {"name": "startup", "window": "launch"}
CONFIG = {"project": EXACT, "scenario": LAUNCH}
CONTROLLER = "com.google.android.permissioncontroller"
# What the sentence says of the fixture's crash, after the trace's name.
FACTS = ("its process started 0.1 s into the recording and ended 500 ms later, before "
         "its first frame, with its main thread still in `bindApplication`, where the "
         "app's Application and its content providers are created")


@pytest.fixture(scope="module")
def traces(tmp_path_factory) -> dict[str, Path]:
    """Two launches that went right, each its own bytes (#565), the crash,
    and the crash's two scenes that are none: the process alive to the end,
    and a process started with no launch of the app under way."""
    where = tmp_path_factory.mktemp("crash")
    built = {"startup_iter000": fixture.build(), "startup_iter001": fixture.build(smooth=True),
             "startup_iter002": fixture.crashed(),
             "alive_iter000": fixture.crashed(died=False),
             "unlaunched_iter000": fixture.crashed(launched=False)}
    out = {}
    for name, body in built.items():
        out[name] = where / f"{name}.perfetto-trace"
        out[name].write_bytes(body)
    out["config"] = where / "echolot.yml"
    out["config"].write_text(yaml.safe_dump(CONFIG), encoding="utf-8")
    return out


def _said(trace: Path, config: dict = CONFIG) -> NoWindow:
    with pytest.raises(NoWindow) as caught:
        analyze_trace(trace, Config(config))
    return caught.value


def _run(*argv: str) -> tuple[int, str, str]:
    out, err = io.StringIO(), io.StringIO()
    with recorder.isolated(), contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        code = main(list(argv))
    return code, out.getvalue(), err.getvalue()


# --- what the trace holds -----------------------------------------------------------

def test_the_crash_is_read_from_the_process_s_end(traces: dict[str, Path]) -> None:
    with TraceSession(traces["startup_iter002"]) as tp:
        upid = tp.query(f"SELECT upid FROM process WHERE name = '{APP}'")[0]["upid"]
        died = launch_mod.crashed(tp, upid)
    check("when the process started and ended, where its main thread was, and the "
          "launch the platform canceled",
          died == {"pid": fixture.APP_PID, "started_s": 0.06, "lived_ms": 500.0,
                   "in": "bindApplication", "canceled": True}, died)


@pytest.mark.parametrize("name", ["alive_iter000", "unlaunched_iter000"])
def test_a_process_that_did_not_crash_while_it_started_is_none(
        traces: dict[str, Path], name: str) -> None:
    """Alive at the recording's end, it did not crash; ended with no launch
    of the app under way, it was not starting for one."""
    with TraceSession(traces[name]) as tp:
        upid = tp.query(f"SELECT upid FROM process WHERE name = '{APP}'")[0]["upid"]
        check("not a crash while it started", launch_mod.crashed(tp, upid) is None)


# --- the sentence -------------------------------------------------------------------

def test_the_trace_alone_says_the_app_crashed_while_it_started(traces: dict[str, Path]) -> None:
    e = _said(traces["startup_iter002"])
    said = str(e)
    check("a crash, which is no launch and no window: left out of a set, refused alone",
          isinstance(e, launch_mod.Crashed) and isinstance(e, launch_mod.NoLaunch)
          and e.lived_ms == 500.0, type(e))
    check("said as a crash, with when and where",
          said.startswith(f"{APP} crashed while it started in trace "
                          f"startup_iter002.perfetto-trace: {FACTS}. `window: launch` has "
                          f"no launch of it to take the window from: the platform canceled "
                          f"it."), said)
    check("and where the reason is, which the trace does not hold",
          "`adb logcat -b crash` on the phone prints the exception and its stack" in said
          and said.endswith("Fix the crash, then record again."), said)
    check("the dialog's launch is not named as the app's",
          fixture.CRASH_DIALOG not in said and f"no launch of {APP}" not in said, said)


# Each trace in which the app did not crash while it started, and how its
# sentence begins: as it did before #1123.
NOT_CRASHES = {
    "the process alive to the end": (
        "alive_iter000", EXACT,
        f"no launch of {APP} in trace alive_iter000.perfetto-trace; the launches it holds "
        f"are of {fixture.CRASH_DIALOG}, so `window: launch` has nothing to take the window "
        f"from. The platform records a launch when the app is started inside the recording"),
    "no launch of the app under way": (
        "unlaunched_iter000", EXACT,
        f"no launch of {APP} in trace unlaunched_iter000.perfetto-trace; the launches it "
        f"holds are of {fixture.CRASH_DIALOG}, so `window: launch` has nothing to take the "
        f"window from."),
    "a permission dialog took the launch": (
        "dialog", EXACT,
        f"no launch of {APP} in trace dialog_iter000.perfetto-trace: its launch is "
        f"{CONTROLLER}'s. A permission dialog came up over the app before its first frame"),
    "another package's launch": (
        "other", EXACT,
        f"no launch of {APP} in trace other_iter000.perfetto-trace; the launches it holds "
        f"are of {fixture.OTHER_NAME}, so `window: launch` has nothing to take the window "
        f"from."),
    "the mask took another app's process": (
        "cut", WILD,
        f"no launch of {APP} in trace cut_iter000.perfetto-trace: `project.process` took "
        f"{fixture.BENCHMARK_PROCESS} in it, which is not the app's own process"),
    "a launch cut by the recording": (
        "unfinished", EXACT,
        f"the launch of {APP} in trace unfinished_iter000.perfetto-trace had not ended when "
        f"the recording stopped"),
    "no process of the app at all": (
        "cut", EXACT,
        f"no process in trace cut_iter000.perfetto-trace matches project.process = '{APP}'"),
}


@pytest.mark.parametrize("case", NOT_CRASHES, ids=list(NOT_CRASHES))
def test_a_trace_in_which_the_app_did_not_crash_reads_as_before(
        traces: dict[str, Path], tmp_path: Path, case: str) -> None:
    name, project, begins = NOT_CRASHES[case]
    trace = traces.get(name) or tmp_path / f"{name}_iter000.perfetto-trace"
    if name == "dialog":
        main_thread_trace(trace, BEFORE_FIRST_FRAME, launched_as=CONTROLLER)
    elif name == "other":
        main_thread_trace(trace, BEFORE_FIRST_FRAME, launched_as=fixture.OTHER_NAME)
    elif name in ("cut", "unfinished"):
        trace.write_bytes(fixture.build(**{name: True}))
    e = _said(trace, {"project": project, "scenario": LAUNCH})
    check("not a crash", not isinstance(e, launch_mod.Crashed) and "crash" not in str(e), e)
    check("said as before", str(e).startswith(begins), str(e))


# --- a set ----------------------------------------------------------------------------

def test_a_set_leaves_out_the_repeat_the_app_crashed_in(
        traces: dict[str, Path], tmp_path: Path) -> None:
    out = tmp_path / "out"
    code, _, err = _run("analyze", "-c", str(traces["config"]), "-o", str(out), "--html",
                        *(str(traces[f"startup_iter00{i}"]) for i in range(3)))
    check("the set is read, over the other two", code == 0, err[-800:])
    rep = json.loads((out / "report.json").read_text(encoding="utf-8"))
    check("the one left out under its own key, with how long its process lived",
          rep["runs"] == 2 and [(Path(e["trace"]).name, e["lived_ms"]) for e in rep["crashed"]]
          == [("startup_iter002.perfetto-trace", 500.0)] and "no_window" not in rep, rep)
    check("with the sentence it gets alone",
          rep["crashed"][0]["said"].startswith(f"{APP} crashed while it started in trace "
                                               f"startup_iter002.perfetto-trace: {FACTS}"),
          rep["crashed"][0]["said"])
    line = ("Left out: `startup_iter002.perfetto-trace`. The app crashed while it started "
            "in it: its process ended before its first frame, 500 ms after it started, so "
            "it holds no launch to read. The trace does not hold why; `adb logcat -b crash` "
            "on the phone does. The numbers are over the other 2.")
    check("said on stderr", f"[!] {line}" in err, err[-800:])
    md = (out / "report.md").read_text(encoding="utf-8")
    check("under the report's Traces line", f"> ⚠️ {line}" in md, md[:2500])
    check("on the page, beside the window's length", f"⚠️ {line}" in report_page.window_notes(rep),
          report_page.window_notes(rep))
    check("and on the page itself", "The app crashed while it started in it" in (
        out / "report.html").read_text(encoding="utf-8"))
    check("`compare` says why the set is smaller", compare_mod._left_out(rep) == [
        (rep["crashed"][0]["trace"], "the app crashed while it started")],
        compare_mod._left_out(rep))


def test_the_crash_alone_is_refused_with_its_sentence(traces: dict[str, Path],
                                                      tmp_path: Path) -> None:
    code, _, err = _run("analyze", "-c", str(traces["config"]), "-o", str(tmp_path / "out"),
                        str(traces["startup_iter002"]))
    check("exit 2, the crash said", code == 2 and f"error: {APP} crashed while it started in "
          f"trace startup_iter002.perfetto-trace: {FACTS}." in err, err[-800:])
    code, _, err = _run("analyze", "-c", str(traces["config"]), "-o", str(tmp_path / "few"),
                        str(traces["startup_iter000"]), str(traces["startup_iter002"]))
    check("one of two: refused, the crash the first reason",
          code == 2 and "1 of the 2 traces gives no window to read" in err
          and f"The first: {APP} crashed while it started" in err, err[-800:])


def test_calibrate_says_the_crash_as_analyze_does(traces: dict[str, Path]) -> None:
    """`calibrate` reads a set by `analyze`'s rules (#1138), and says what it
    leaves out the same way."""
    code, _, err = _run("calibrate", "-c", str(traces["config"]),
                        *(str(traces[f"startup_iter00{i}"]) for i in range(3)))
    check("read without it, and the crash named", code == 0
          and "[!] Left out: `startup_iter002.perfetto-trace`. The app crashed while it "
              "started in it" in err, err[-800:])


def test_two_crashes_in_one_set_are_one_line() -> None:
    from echolot import render
    said = render.crashed_said([{"trace": "/t/a_iter001.perfetto-trace", "lived_ms": 495.5},
                                {"trace": "/t/a_iter003.perfetto-trace", "lived_ms": 512.0}], 13)
    check("each named, with how long each process lived",
          said == "Left out: `a_iter001.perfetto-trace`, `a_iter003.perfetto-trace`. The app "
                  "crashed while it started in each one: its process ended before its first "
                  "frame, 496 and 512 ms after it started, so they hold no launch to read. The "
                  "traces do not hold why; `adb logcat -b crash` on the phone does. The "
                  "numbers are over the other 13.", said)


# --- collect's first look -----------------------------------------------------------

def test_collect_s_first_look_stops_at_the_crash(traces: dict[str, Path]) -> None:
    halt, note = _scenario_ran(Config(CONFIG), traces["startup_iter002"])
    check("the round stops on the crash, said as analyze says it",
          note is None and halt is not None
          and halt.startswith(f"{APP} crashed while it started in trace "
                              f"startup_iter002.perfetto-trace: {FACTS}"), halt)


def test_a_launch_window_round_stops_at_the_first_repeat_the_app_crashed_in(
        traces: dict[str, Path], tmp_path, monkeypatch, capsys) -> None:
    body = traces["startup_iter002"].read_bytes()
    fake = FakeAdb()

    def run(args, stdin=None, timeout=120):
        answer = fake(args, stdin, timeout)
        if kind(list(args)) == "pull":
            Path(args[-1]).write_bytes(body)
        return answer
    monkeypatch.setattr(runner, "_run", run)
    monkeypatch.delenv("ANDROID_SERIAL", raising=False)
    (tmp_path / "echolot.yml").write_text(
        f"project:\n  package: {APP}\nscenario:\n  name: startup\n  window: launch\n"
        f"runner:\n  iterations: 3\n", encoding="utf-8")
    monkeypatch.chdir(tmp_path)
    with recorder.isolated():
        code = main(["collect"])
    _, err = capsys.readouterr()
    check("exit 2 after the first repeat, the crash said", code == 2
          and f"collection error: repeat 1 of 3: {APP} crashed while it started in trace "
              f"startup_iter000.perfetto-trace: {FACTS}" in err, err[-1200:])
    check("nothing more was recorded", fake.kinds().count("perfetto") == 1, fake.kinds())


def _round(fake: FakeAdb, pulled: list[bytes], monkeypatch) -> None:
    """`runner._run` answered by `fake`, each pull handing over the next of
    `pulled`, the last for every pull after."""
    pulled = list(pulled)

    def run(args, stdin=None, timeout=120):
        answer = fake(args, stdin, timeout)
        if kind(list(args)) == "pull":
            Path(args[-1]).write_bytes(pulled.pop(0) if len(pulled) > 1 else pulled[0])
        return answer
    monkeypatch.setattr(runner, "_run", run)
    monkeypatch.delenv("ANDROID_SERIAL", raising=False)


def test_a_later_repeat_that_measured_no_start_says_the_crash_its_trace_holds(
        traces: dict[str, Path], tmp_path, monkeypatch, capsys) -> None:
    """Repeat 2 of 3 measured no start, and the app crashed while it started
    in it: said under its line in place of "may hold none", and the round
    goes on with the trace kept (#1159)."""
    started = traces["startup_iter000"].read_bytes()
    cold = AM_START.format(activity=ACTIVITY, total=523, wait=543)
    fake = FakeAdb(script={"start": [cold, AM_START_UNMEASURED, cold]})
    _round(fake, [started, traces["startup_iter002"].read_bytes(), started], monkeypatch)
    (tmp_path / "echolot.yml").write_text(
        f"project:\n  package: {APP}\nscenario:\n  name: startup\n  window: launch\n"
        f"runner:\n  iterations: 3\n", encoding="utf-8")
    monkeypatch.chdir(tmp_path)
    with recorder.isolated():
        code = main(["collect"])
    _, err = capsys.readouterr()
    check("the round went on, every trace kept",
          code == 0 and fake.kinds().count("perfetto") == 3
          and len(list((tmp_path / ".echolot" / "traces").glob("startup_iter*.perfetto-trace")))
          == 3, err[-1200:])
    lines = err.splitlines()
    at = next(i for i, line in enumerate(lines) if line.startswith("  [2/3] "))
    check("under repeat 2, the crash with when the process ended and where its main "
          "thread was, in place of the line that said the trace may hold none",
          lines[at + 1] == f"      [!] am start -W measured no start, and {APP} crashed while "
                           f"it started: {FACTS}. {launch_mod.CRASH_LOG} analyze leaves "
                           f"this trace out of the set"
          and "may hold none" not in err, lines[at:at + 3])


def test_a_later_repeat_behind_a_dark_screen_is_read_for_no_crash(
        traces: dict[str, Path], tmp_path, monkeypatch) -> None:
    """The screen locked before repeat 2's launch: the round stops there as
    it did (#593), with no trace read for a crash."""
    from tests.test_screen import DOZING_LOCKED, SCREEN_ON
    cold = AM_START.format(activity=ACTIVITY, total=523, wait=543)
    fake = FakeAdb(script={"start": [cold, AM_START_UNMEASURED],
                           "screen": [SCREEN_ON, SCREEN_ON, SCREEN_ON, DOZING_LOCKED]})
    _round(fake, [traces["startup_iter002"].read_bytes()], monkeypatch)
    read: list[Path] = []
    with pytest.raises(runner.RunnerError) as e:
        runner.collect(APP, tmp_path / "traces", 3, section={}, name="startup",
                       log=lambda m: None,
                       check_unmeasured=lambda t: read.append(t) or "a crash")
    check("stopped at repeat 2 for the screen, nothing read",
          str(e.value).startswith("repeat 2 of 3: `am start -W` measured no start")
          and not read, (str(e.value)[:200], read))


# --- probe ----------------------------------------------------------------------------

def _probe(trace: Path) -> str:
    code, out, err = _run("probe", str(trace), "--process", APP)
    check("probe reads it", code == 0, err[-600:])
    return out.split(f"## Threads of process {APP}", 1)[1].split("\n## ", 1)[0]


def test_probe_says_the_app_crashed_while_it_started(traces: dict[str, Path]) -> None:
    threads = _probe(traces["startup_iter002"])
    check("under the app's threads, the crash and when",
          f"{APP} crashed while it started: {FACTS}. The trace does not hold why it crashed: "
          f"`adb logcat -b crash` on the phone prints the exception and its stack." in threads,
          threads)


def test_probe_says_when_a_process_that_did_not_crash_ended(traces: dict[str, Path]) -> None:
    # The recording's first moment is the process's start: no intent before it.
    unlaunched = _probe(traces["unlaunched_iter000"])
    check("ended, with no launch of it under way: when, and nothing of a crash",
          "The process started 0.0 s into the recording and ended 500 ms later, 0.5 s into "
          "it." in unlaunched and "crash" not in unlaunched, unlaunched)
    alive = _probe(traces["alive_iter000"])
    check("alive at the end: nothing said", "ended" not in alive and "crash" not in alive,
          alive)


def test_probe_says_when_a_process_from_before_the_recording_ended(tmp_path: Path) -> None:
    """The app's first life in `fixture.restarted()` (#1072): alive before the
    recording, it took a tap and drew ten frames, and died at 500 ms."""
    trace = tmp_path / "restarted.perfetto-trace"
    trace.write_bytes(fixture.restarted())
    threads = _probe(trace)
    check("when it ended, and nothing of a crash",
          "The process ended 0.5 s into the recording." in threads and "crash" not in threads,
          threads)
