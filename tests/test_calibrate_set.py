"""`calibrate` reads a set the way `analyze` reads one (#1138).

It read its traces as they were given. One failed launch, which a real
`collect` round often holds, ended it with exit 2 and no section; a recording
named twice, or a warm start among cold ones, went into the statistic its
thresholds are taken from. The rules are one function now that both commands
call (`main._read_set`). Each is held here for `calibrate`, end to end, on the
fixture traces `analyze`'s own tests hold it on: a repeat left out is said the
way `analyze` says it, and the section is the one the rest make alone, to the
byte.
"""

from __future__ import annotations

import contextlib
import io
import shutil
import sys
from pathlib import Path

import pytest
import yaml

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from echolot import fixture, recorder, recording  # noqa: E402
from echolot.main import main  # noqa: E402
from tests.support import check  # noqa: E402
from tests.test_launch_journey import MAIN, PAGE  # noqa: E402
from tests.test_no_window import EXACT, LAUNCH, WILD  # noqa: E402
from tests.test_not_cold_left_out import WARM  # noqa: E402

# Three launches that went right, each its own bytes (#565), and one of each
# kind a set leaves out.
GOOD = ("s_iter000", "s_iter001", "s_iter002")
BUILDS = {
    "s_iter000": {"activities": (MAIN,)},
    "s_iter001": {"activities": (MAIN,), "frames": False},
    "s_iter002": {"activities": (MAIN,), "smooth": True},
    # The app's process is not in it under its name: no launch of the app.
    "s_iter003": {"cut": True},
    # The recording stopped before the launch drew its first frame (#921).
    "s_iter004": {"unfinished": True},
    # The app went on to another activity by itself (#909).
    "s_iter005": {"activities": (MAIN, PAGE)},
    # `collect` found the app running again by the start (#523).
    "s_iter006-warm": {"activities": (MAIN,), "stuffed": True},
}


@pytest.fixture(scope="module")
def made(tmp_path_factory) -> dict[str, Path]:
    """The set's traces by name, and its two configs, `wild` and `exact`:
    the launch window, read from `com.example.app*` or `com.example.app`."""
    root = tmp_path_factory.mktemp("set")
    out = {}
    for name, build in BUILDS.items():
        out[name] = root / f"{name}.perfetto-trace"
        out[name].write_bytes(fixture.build(**build))
    recording.write(out["s_iter006-warm"], {"runner": "launch", "reset_policy": "force-stop",
                                             "launch": WARM})
    for config, project in (("wild", WILD), ("exact", EXACT)):
        out[config] = root / f"{config}.yml"
        out[config].write_text(yaml.safe_dump({"project": project, "scenario": LAUNCH}),
                               encoding="utf-8")
    return out


def _calibrate(config: Path, *traces: Path | str) -> tuple[int, str, str]:
    out, err = io.StringIO(), io.StringIO()
    with recorder.isolated(), contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        code = main(["calibrate", "-c", str(config), *map(str, traces)])
    return code, out.getvalue(), err.getvalue()


def _analyze(config: Path, out: Path, *traces: Path | str) -> tuple[int, str]:
    err = io.StringIO()
    with recorder.isolated(), contextlib.redirect_stdout(io.StringIO()), \
            contextlib.redirect_stderr(err):
        code = main(["analyze", "-c", str(config), "-o", str(out), *map(str, traces)])
    return code, err.getvalue()


def _said(err: str) -> list[str]:
    """The lines a set's rules print about the recordings they leave out."""
    return [ln for ln in err.splitlines()
            if ln.startswith(("[!] Left out", "[!] The same recording"))]


@pytest.fixture(scope="module")
def alone(made) -> str:
    """The section the three good launches make alone."""
    code, out, err = _calibrate(made["wild"], *(made[n] for n in GOOD))
    check("the good ones make a section", code == 0 and "derived from 3 known-healthy runs"
          in out and not _said(err), err[-600:])
    return out


@pytest.mark.parametrize("extra, said", [
    ("s_iter003", ". It gives no window to read: no launch of com.example.app: `project.process` "
                  "took com.example.app.benchmark in it"),
    ("s_iter004", "launch had not drawn its first frame when the recording stopped"),
    ("s_iter005", f" (repeat 6, ended on `{PAGE}`); the other 3 ended on `{MAIN}`."),
    ("s_iter006-warm", " (WARM). `collect` stopped the app before it and found its process "
                       "running again by the start"),
], ids=["no launch", "launch cut", "ended elsewhere", "warm"])
def test_a_repeat_that_is_no_repeat_of_the_set_is_left_out(made, alone, extra, said) -> None:
    """One such trace among the good ones: the first ended `calibrate` with
    exit 2 and nothing on stdout (the issue's case, a launch that failed),
    the others went into the statistic. Each is left out and named now, and
    the section is the one the good ones make alone."""
    code, out, err = _calibrate(made["wild"], *(made[n] for n in GOOD), made[extra])
    check("calibrate goes on", code == 0, err[-600:])
    check("naming the one it left out, and why", _said(err) and len(_said(err)) == 1
          and _said(err)[0].startswith(f"[!] Left out: `{extra}.perfetto-trace`")
          and said in _said(err)[0], err[-900:])
    check("and the section is the good ones' alone, to the byte", out == alone, out[:600])


def test_a_trace_with_no_process_the_mask_matches_is_left_out(made) -> None:
    """An exact mask finds no process in a trace whose app is not there under
    its name: the same no window, said by `_resolve_process`."""
    code, out, err = _calibrate(made["exact"], *(made[n] for n in GOOD), made["s_iter003"])
    check("left out, and the rest read", code == 0 and "derived from 3 known-healthy runs" in out,
          err[-600:])
    check("with what is said of it", "[!] Left out: `s_iter003.perfetto-trace`. It gives no "
          "window to read: no process matches project.process = 'com.example.app'." in err,
          err[-900:])


def test_a_recording_named_twice_is_read_once(made, alone, tmp_path: Path) -> None:
    """A path given twice, and a byte copy under another name: one recording
    each. Read twice, every value went into the statistic twice."""
    copy = tmp_path / "copy" / "other_name.perfetto-trace"
    copy.parent.mkdir()
    shutil.copyfile(made["s_iter001"], copy)
    good = [made[n] for n in GOOD]
    code, out, err = _calibrate(made["wild"], *good, good[0], copy)
    check("read", code == 0, err[-600:])
    check("the paths that were one recording are named", "[!] The same recording was given more "
          f"than once: `{good[0]}` = `{good[0]}`" in err and f"`{copy}`" in err, err[-900:])
    check("and the section is the three recordings' alone", out == alone, out[:600])


def test_each_left_out_is_said_the_way_analyze_says_it(made, alone, tmp_path: Path) -> None:
    """Every kind in one set, and a path named twice: `calibrate` prints the
    lines `analyze` prints about them, in the same order, and calibrates on
    what is left, the three good ones."""
    every = [made[n] for n in BUILDS] + [made["s_iter000"]]
    code, out, err = _calibrate(made["wild"], *every)
    analyzed, said = _analyze(made["wild"], tmp_path / "out", *every)
    check("both go on", code == 0 and analyzed == 0, (err[-600:], said[-600:]))
    check("five lines, one for each kind", len(_said(err)) == 5, _said(err))
    check("the lines analyze prints, in its order", _said(err) == _said(said),
          (_said(err), _said(said)))
    check("and the section is the three good ones'", out == alone, out[:600])


@pytest.mark.parametrize("names", [("s_iter000", "s_iter003"), ("s_iter003", "s_iter004")],
                         ids=["half", "none"])
def test_too_few_left_is_refused_as_analyze_refuses_it(made, tmp_path: Path, names) -> None:
    """One trace of two with a window is not a set, and none with a window
    is the first one's own sentence: the error `analyze` ends on."""
    traces = [made[n] for n in names]
    code, out, err = _calibrate(made["wild"], *traces)
    analyzed, said = _analyze(made["wild"], tmp_path / "out", *traces)
    last = err.strip().splitlines()[-1]
    check("exit 2, no section", code == analyzed == 2 and out == "", (code, out[:300]))
    check("with analyze's error", last.startswith("error: ")
          and last == said.strip().splitlines()[-1], (last, said[-600:]))
    if names[0] == "s_iter000":
        check("which says why", "1 of the 2 traces gives no window to read" in last, last)
    else:
        check("the first one's own", last.startswith(
            "error: no launch of com.example.app in trace s_iter003.perfetto-trace"), last)


def test_the_runs_are_read_in_the_order_they_were_recorded(made, tmp_path: Path) -> None:
    """By the trace's own clock (#848), whatever order they are named in:
    `b`'s round was recorded before `a`'s, and its first repeat called
    `reportFullyDrawn`, which closes its window later."""
    start = 1_786_945_409_000_000_000
    traces = []
    for n, (where, name, drawn) in enumerate([("b", "s_iter000", "app"), ("b", "s_iter001", None),
                                              ("a", "s_iter000", None)]):
        trace = tmp_path / where / f"{name}.perfetto-trace"
        trace.parent.mkdir(exist_ok=True)
        trace.write_bytes(fixture.build(realtime_ns=start + n * 60_000_000_000, fully_drawn=drawn))
        traces.append(trace)
    # Named the other way round: as named, 1120 would come last; by name,
    # with `a` first, second.
    code, out, err = _calibrate(made["exact"], *reversed(traces))
    check("read", code == 0, err[-600:])
    windows = next(ln for ln in out.splitlines() if ln.startswith("# Scenario window:"))
    check("in the order recorded", windows == "# Scenario window: 1120 ms, 1065 ms, 1065 ms",
          windows)
    again = _calibrate(made["exact"], *traces)
    check("and named in that order, the same section", again == (code, out, err),
          again[1][:400])


def test_launches_that_ended_on_two_activities_as_often_are_both_read_and_said(
        made, tmp_path: Path) -> None:
    """One on each, and neither the activity `collect` started: no repeat can
    be left out, and the section says it mixes two journeys, as `analyze`'s
    report does (`window.activities`)."""
    x = tmp_path / "s_iter000.perfetto-trace"
    y = tmp_path / "s_iter001.perfetto-trace"
    x.write_bytes(fixture.build(activities=(MAIN, PAGE)))
    y.write_bytes(fixture.build(activities=(MAIN,), frames=False))
    code, out, err = _calibrate(made["exact"], x, y)
    check("both read", code == 0 and "derived from 2 known-healthy runs" in out
          and not _said(err), err[-600:])
    check("and said to be two journeys",
          "# WARNING: the launches ended on different activities, so these\n# are two "
          f"journeys, and the numbers below mix them: {PAGE} in 1, {MAIN} in 1 of 2." in out,
          out[:900])


# --- a directory, read as `analyze` reads it (#1148) -------------------------
#
# `calibrate` took trace files only: the folder `collect` wrote, which
# `analyze` reads as the one set in it, ended it with "no such trace". It is
# read through the same function now (`main._traces_named`): the traces it
# takes from a folder are the ones `analyze` takes, said in the same line, and
# the section is the one those traces make named one by one.

COLD = [f"coldStart_iter{i:03d}.perfetto-trace" for i in range(3)]
SCROLL = [f"scroll_iter{i:03d}.perfetto-trace" for i in range(2)]
EARLIER = [f"StartupBenchmark_cold_iter{i:03d}_2026-11-20-10-0{i}-00.perfetto-trace"
           for i in range(2)]
LATEST = [f"StartupBenchmark_cold_iter{i:03d}_2026-11-26-17-5{i}-03.perfetto-trace"
          for i in range(3)]


def _read_from(err: str) -> list[str]:
    return [ln for ln in err.splitlines() if ln.startswith("[i] Read from")]


def _copies(made: dict[str, Path], where: Path, names: list[str]) -> list[Path]:
    """`names` in `where`, each a copy of one of the good launches, its own
    bytes (#565), so that no two are one recording."""
    where.mkdir(parents=True, exist_ok=True)
    out = []
    for name, good in zip(names, [*GOOD, *GOOD], strict=False):
        out.append(where / name)
        shutil.copyfile(made[good], out[-1])
    return out


def test_collects_folder_is_read_as_its_one_scenario(made, tmp_path: Path) -> None:
    """Two scenarios in `collect`'s folder: `--scenario coldStart` reads its
    three, says so in `analyze`'s line, and prints the section those three
    make named one by one, to the byte. Without `--scenario`, refused with a
    `calibrate` command for each."""
    traces = tmp_path / "traces"
    cold = _copies(made, traces, COLD)
    _copies(made, traces, SCROLL)
    config = tmp_path / "echolot.yml"
    config.write_text(yaml.safe_dump({"project": WILD, "scenarios": {
        "coldStart": {"window": "launch"}, "scroll": {"window": "launch"}}}), encoding="utf-8")

    code, out, err = _calibrate(config, "--scenario", "coldStart", traces)
    named = _calibrate(config, "--scenario", "coldStart", *cold)
    analyzed, said = _analyze(config, tmp_path / "out", "--scenario", "coldStart", traces)
    check("read", code == 0 == named[0] == analyzed, err[-600:])
    check("the line analyze prints", _read_from(err) == _read_from(said) == [
        "[i] Read from `" + str(traces) + "`: the 3 traces of `coldStart`. Left out: the "
        "traces of `scroll` (2)."], (_read_from(err), _read_from(said)))
    check("and the section of the three named one by one, to the byte", out == named[1],
          (out[:400], named[1][:400]))

    refused, nothing, why = _calibrate(config, traces)
    check("two scenarios and none named: refused", refused == 2 and nothing == "", why[-600:])
    check("with the commands that read each", (
        f"error: {traces} holds the traces of 2 scenarios, and thresholds are taken from "
        f"one. Read one, with this command's other options:\n"
        f"  echolot calibrate {traces} --scenario coldStart  # 3 traces\n"
        f"  echolot calibrate {traces} --scenario scroll     # 2 traces") in why, why[-600:])


def test_a_macrobenchmarks_folder_is_read_as_one_tests_latest_sitting(made,
                                                                     tmp_path: Path) -> None:
    """Two sittings of one test: the latest is read, the line says so and
    names the earlier one left out, and the section is the latest's named
    one by one. `--test` picks the test as it does for `analyze`."""
    connected = tmp_path / "connected"
    _copies(made, connected, EARLIER)
    latest = _copies(made, connected, LATEST)
    config = made["wild"]

    code, out, err = _calibrate(config, connected)
    named = _calibrate(config, *latest)
    by_test = _calibrate(config, "--test", "StartupBenchmark_cold", connected)
    analyzed, said = _analyze(config, tmp_path / "out", connected)
    check("read", code == 0 == named[0] == analyzed, err[-600:])
    check("the latest sitting, the earlier one said", _read_from(err) == _read_from(said) == [
        f"[i] Read from `{connected}`: the 3 traces of the Macrobenchmark test "
        f"`StartupBenchmark_cold`, its latest sitting, 2026-11-26 17:50:03–17:52:03. Left "
        f"out: 2 traces of an earlier sitting of it, begun 2026-11-20 10:00."],
          (_read_from(err), _read_from(said)))
    check("the section of the latest named one by one", out == named[1], out[:400])
    check("--test names it", by_test[0] == 0 and by_test[1] == out, by_test[2][-600:])

    missing, nothing, why = _calibrate(config, "--test", "nosuch", connected)
    check("a test that is not there: refused", missing == 2 and nothing == "" and
          f"error: {connected} holds no trace of a test `nosuch`." in why, why[-600:])
    files, _, why = _calibrate(config, "--test", "StartupBenchmark_cold", *latest)
    check("--test without a Macrobenchmark's directory: refused", files == 2 and
          "error: --test StartupBenchmark_cold: it picks a test in a Macrobenchmark's "
          "directory, and none was named" in why, why[-600:])


def test_a_folder_with_nothing_to_read_is_refused_as_analyze_refuses_it(made,
                                                                       tmp_path: Path) -> None:
    """No trace in it: the sentence `analyze` ends on, with the directories
    under it that hold some, the command named its own; exit 2 and no
    section. It used to be "no such trace", of a folder that is there."""
    rounds = tmp_path / "rounds"
    _copies(made, rounds / "coldStart-20261121-0900", COLD[:2])
    code, out, err = _calibrate(made["wild"], rounds)
    analyzed, said = _analyze(made["wild"], tmp_path / "out", rounds)
    last = err.strip().splitlines()[-1]
    check("exit 2, no section", code == analyzed == 2 and out == "", (code, out[:300]))
    check("analyze's sentence", last == said.strip().splitlines()[-1].replace(
        "analyze takes", "calibrate takes") and last == (
        f"error: no trace in {rounds}: calibrate takes trace files, or a directory of them "
        f"(`*.perfetto-trace`, `*.pftrace`, `*.trace`). The directories under it hold "
        f"traces: {rounds}/coldStart-20261121-0900; name one to read it"), (last, said[-400:]))
