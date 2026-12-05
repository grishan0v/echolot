#!/usr/bin/env python3
"""A launch whose package the platform wrote with its time after it (#1409).

A Xiaomi Redmi 10C with MIUI 13 and Android 11 writes a launch as
`launching: com.nononsenseapps.feeder:2026-12-05 18:43:52:626`. Perfetto's
`android_startups` read the time into the package and tied the launch to no
process, so `window: launch` found no launch of the app, every round `collect`
started stopped after its first repeat, and the sentence named the app's own
launch as another's, time and all. It then sent the reader to `echolot probe`
on a trace the stopped round had already swept away.

Here, on `fixture.build(launching=...)`, the same launch as Android 11 writes
it: with the time, without it, and another app's with the time.
"""

from __future__ import annotations

import contextlib
import io
import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from echolot import analyze, fixture, recorder, runner  # noqa: E402
from echolot import launch as launch_mod  # noqa: E402
from echolot.analyze import analyze_trace  # noqa: E402
from echolot.config import Config  # noqa: E402
from echolot.main import main  # noqa: E402
from echolot.tp import TraceSession  # noqa: E402
from tests.support import check  # noqa: E402
from tests.test_collect_fake_adb import FakeAdb, kind  # noqa: E402

APP = fixture.APP_NAME
CONFIG = {"project": {"package": APP, "process": APP},
          "scenario": {"name": "startup", "window": "launch"}}
WHEN = "2026-12-05 18:43:52:626"


@pytest.fixture(scope="module")
def traces(tmp_path_factory) -> dict[str, Path]:
    """The launch as Android 11 writes it: named with its time, without it,
    and another app's, named with its time, in place of the app's."""
    where = tmp_path_factory.mktemp("timed")
    built = {"timed": fixture.build(launching=fixture.LAUNCHING_TIMED),
             "plain": fixture.build(launching=APP),
             "other": fixture.build(launching=f"{fixture.OTHER_NAME}:{WHEN}")}
    out = {}
    for name, body in built.items():
        out[name] = where / name / "startup_iter000.perfetto-trace"
        out[name].parent.mkdir()
        out[name].write_bytes(body)
    return out


@pytest.fixture(scope="module")
def reports(traces: dict[str, Path]) -> dict[str, dict]:
    return {name: analyze_trace(traces[name], Config(CONFIG)) for name in ("timed", "plain")}


def _upid(tp, name: str) -> int:
    return tp.query(f"SELECT upid FROM process WHERE name = '{name}'")[0]["upid"]


# --- the package ------------------------------------------------------------------

def test_a_launch_s_package_is_read_up_to_the_first_colon() -> None:
    check("the time after the colon is not the package's",
          launch_mod.launched({"package": f"{APP}:{WHEN}"}) == APP)
    check("a package with no colon is whole",
          launch_mod.launched({"package": APP}) == APP)
    check("and a launch with no package has none", launch_mod.launched({"package": None}) == "")


# --- the window and the startup ------------------------------------------------------

def test_the_launch_named_with_its_time_gives_the_window(reports: dict[str, dict]) -> None:
    window = reports["timed"]["window"]
    check("the launch's window, from the intent to the first frame",
          window["defined_by"] == launch_mod.LAUNCH
          and window["ts_start"] == fixture.ms(fixture.LAUNCH_AT_MS)
          and window["ts_end"] == fixture.ms(fixture.LAUNCH_DRAWN_MS), window)
    startup = window["startup"]
    check("the startup has its type and its breakdown, from the app's process",
          startup is not None and startup["type"] == "cold"
          and startup["dur_ms"] == fixture.LAUNCH_DRAWN_MS - fixture.LAUNCH_AT_MS
          and startup["reasons"].get("bind_application", 0) > 0, startup)


def test_the_launch_named_with_its_time_is_tied_to_the_app_s_process(
        traces: dict[str, Path]) -> None:
    with TraceSession(traces["timed"]) as tp:
        launch_mod.startups(tp)
        launch_mod.startups(tp)  # again, as the process pick and the window each do
        app = _upid(tp, APP)
        tied = tp.query("SELECT startup_id, upid, startup_type FROM android_startup_processes")
        startups = tp.query("SELECT package, startup_type FROM android_startups")
    check("one row, the app's process, cold: what the module gives the launch "
          "without the time",
          [(r["upid"], r["startup_type"]) for r in tied] == [(app, "cold")], tied)
    check("the launch keeps its package as the module read it, and takes the type",
          startups == [{"package": fixture.LAUNCHING_TIMED, "startup_type": "cold"}], startups)


def test_the_process_pick_takes_the_life_the_timed_launch_started(
        traces: dict[str, Path]) -> None:
    """Two lives: the app's, and one with more slices. The launch tells
    them apart, where the slices alone would take the other."""
    with TraceSession(traces["timed"]) as tp:
        app, other = _upid(tp, APP), _upid(tp, fixture.OTHER_NAME)
        lives = [{"upid": app, "slices": 1}, {"upid": other, "slices": 100}]
        life, by = analyze._life_of(tp, lives, Config(CONFIG))
    check("the life the launch started, told by the launch",
          life["upid"] == app and by == analyze.BY_LAUNCH, (life, by))


def test_a_launch_with_no_time_reads_as_the_module_reads_it(
        traces: dict[str, Path], reports: dict[str, dict]) -> None:
    """Nothing is added to a launch the module ties itself, and the launch
    with the time reads as the same launch without it."""
    with TraceSession(traces["plain"]) as tp:
        launch_mod.startups(tp)
        added = tp.query("SELECT * FROM _echolot_tied_startup_processes")
    check("no row added where the package holds no colon", added == [], added)

    def same(report: dict) -> str:
        return json.dumps({k: v for k, v in report.items()
                           if k not in ("trace", "generated_at")}, sort_keys=True)
    check("the report on the launch named with its time is the report without it",
          same(reports["timed"]) == same(reports["plain"]))


# --- another app's launch ------------------------------------------------------------

def test_another_app_s_timed_launch_is_no_launch_of_the_app(traces: dict[str, Path]) -> None:
    with pytest.raises(launch_mod.NoLaunch) as caught:
        analyze_trace(traces["other"], Config(CONFIG))
    said = str(caught.value)
    check("the other app named by its package, without the time",
          said.startswith(f"no launch of {APP} in trace startup_iter000.perfetto-trace; "
                          f"the launches it holds are of {fixture.OTHER_NAME}, so `window: "
                          f"launch` has nothing to take the window from.")
          and WHEN not in said, said)


# --- collect -------------------------------------------------------------------------

def _collect(body: bytes, iterations: int, tmp_path: Path, monkeypatch) -> tuple[int, str, FakeAdb]:
    """`collect` of a `window: launch` round of `iterations`, every pull
    handing over `body`."""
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
        f"runner:\n  iterations: {iterations}\n", encoding="utf-8")
    monkeypatch.chdir(tmp_path)
    err = io.StringIO()
    with recorder.isolated(), contextlib.redirect_stderr(err), \
            contextlib.redirect_stdout(io.StringIO()):
        code = main(["collect"])
    return code, err.getvalue(), fake


def test_a_round_stopped_on_no_launch_sends_nobody_to_its_swept_trace(
        traces: dict[str, Path], tmp_path: Path, monkeypatch) -> None:
    code, err, fake = _collect(traces["other"].read_bytes(), 3, tmp_path, monkeypatch)
    check("the round stops after its first repeat, with analyze's reason",
          code == 2 and fake.kinds().count("perfetto") == 1
          and f"collection error: repeat 1 of 3: no launch of {APP} in trace "
              f"startup_iter000.perfetto-trace; the launches it holds are of "
              f"{fixture.OTHER_NAME}, so" in err
          and "`collect` started the app inside this recording (`runner.mode: launch`), "
              "and the platform recorded no launch of it as the app's. For a scenario" in err,
          err[-1500:])
    check("the trace is gone with the round, and nothing sends anyone to read it",
          not list(tmp_path.rglob("*.perfetto-trace")) and "probe" not in err, err[-1500:])


def test_a_round_of_one_keeps_the_trace_its_sentence_sends_to_probe(
        traces: dict[str, Path], tmp_path: Path, monkeypatch) -> None:
    code, err, _ = _collect(traces["other"].read_bytes(), 1, tmp_path, monkeypatch)
    kept = tmp_path / ".echolot" / "traces" / "startup_iter000.perfetto-trace"
    check("the one trace is kept under the name the sentence gives, and `probe` is "
          "named for it",
          kept.is_file() and f"no launch of {APP} in trace startup_iter000.perfetto-trace"
          in err and "as the app's: `echolot probe` on the trace lists what it holds" in err,
          (code, err[-1500:]))
