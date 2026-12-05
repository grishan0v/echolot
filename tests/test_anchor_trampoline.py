"""A window cut by anchors that closes on a trampoline's frame (#1441).

`bindApplication` to `Choreographer#doFrame*` is the cold start the docs
show, and its end is the first frame after the start. A splash that only
forwards draws one empty frame, then starts the main activity and finishes:
on a real app the window closed at 151 ms on that frame, with the main
activity's first frame at 346, and nothing said so. collect even said "the
window runs until it drew", which only `window: launch` does.

The end anchor now says whose frame it closed on and when the app went on
to the next activity, in the report, the overview and collect's first look;
and collect's line about a set that ended elsewhere says what an anchor
window does.
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from echolot import fixture, runner  # noqa: E402
from echolot import launch as launch_mod  # noqa: E402
from echolot.analyze import analyze_trace  # noqa: E402
from echolot.config import Config  # noqa: E402
from echolot.main import _anchors_of, _scenario_ran  # noqa: E402
from echolot.render import _window_warning_lines, overview, to_markdown  # noqa: E402
from echolot.report import _merge_window_checks  # noqa: E402
from tests.support import check  # noqa: E402

PROJECT = {"package": fixture.APP_NAME, "process": fixture.APP_NAME}
FRAME = "Choreographer#doFrame*"


def _config(end: str = FRAME, start: str | None = "bindApplication") -> Config:
    scenario: dict = {"name": "startup", "end": {"name": end}}
    if start:
        scenario["start"] = {"name": start}
    return Config({"project": PROJECT, "scenario": scenario})


def _trace(tmp_path: Path, **build) -> Path:
    trace = tmp_path / "startup_iter000.perfetto-trace"
    trace.write_bytes(fixture.handover(empty=True, **build))
    return trace


@pytest.fixture(scope="module")
def early(tmp_path_factory) -> tuple[dict, Path]:
    trace = _trace(tmp_path_factory.mktemp("trampoline"))
    return analyze_trace(str(trace), _config()), trace


SAID = (f"End anchor `{FRAME}` closed the window on `{fixture.HANDOVER_SPLASH}`'s frame "
        f"at 155 ms, and the app went on by itself to `{fixture.HANDOVER_MAIN}` at 460 ms "
        f"and finished the one before")


def test_the_window_closes_on_the_splash_s_frame_and_says_whose(early):
    rep, _ = early
    w = rep["window"]
    check("the window is the splash's, as the anchors cut it",
          w["duration_ms"] == 155.3, w["duration_ms"])
    check("and the end anchor says it closed on the splash, and when the next began",
          w["end_anchor"]["trampoline"] == {
              "from": fixture.HANDOVER_SPLASH, "to": fixture.HANDOVER_MAIN,
              "frame_ms": 155.3, "next_ms": 460.0}, w["end_anchor"])


def test_the_report_and_the_overview_warn(early):
    rep, _ = early
    text = to_markdown(rep)
    check("a warning in the report", f"> ⚠️ {SAID}" in text, text[:2000])
    check("with what to do", "Anchor the end on a slice of the screen you mean" in text)
    check("and in the overview", SAID in overview(rep))


def test_collect_s_first_look_says_it(early):
    _, trace = early
    stop, note = _scenario_ran(_config(), trace, argparse.Namespace(tp_binary=None))
    check("the round goes on", stop is None, stop)
    check("and repeat 1 says the window closed on the splash",
          (note or "").startswith(f"repeat 1: end anchor `{FRAME}` closed the window on "
                                  f"`{fixture.HANDOVER_SPLASH}`'s frame at 155 ms")
          and note.endswith("analyze says so too"), note)


def test_an_end_on_the_main_activity_s_frame_says_nothing(tmp_path):
    """`traversal`: the splash's empty frame has none, so the window closes on
    the main activity's, after it began."""
    rep = analyze_trace(str(_trace(tmp_path)), _config("traversal"))
    w = rep["window"]
    check("the window runs to the main activity's frame",
          w["duration_ms"] == 789.0, w["duration_ms"])
    check("and nothing is said", "trampoline" not in w["end_anchor"], w["end_anchor"])
    check("in the report either", "closed the window on" not in to_markdown(rep))


@pytest.mark.parametrize("build, why", [
    ({"touched": True}, "a tap before the next activity: the second is a person's doing"),
    ({"kept": True}, "the first screen stays beneath the second: it was no trampoline"),
])
def test_a_screen_left_by_a_person_or_kept_is_no_trampoline(tmp_path, build, why):
    rep = analyze_trace(str(_trace(tmp_path, **build)), _config())
    check(why, "trampoline" not in rep["window"]["end_anchor"], rep["window"]["end_anchor"])


def test_an_end_that_is_no_frame_says_nothing(tmp_path):
    """A marker of the app's own is the app's word for where it ends."""
    rep = analyze_trace(str(_trace(tmp_path)), _config("activityResume"))
    check("nothing said", "trampoline" not in rep["window"]["end_anchor"],
          rep["window"]["end_anchor"])


def test_a_trace_that_names_no_activity_still_says_it(tmp_path):
    """Before Android 12 the trace names no class: the phone of #1441 was 11."""
    rep = analyze_trace(str(_trace(tmp_path, classes=False)), _config())
    seen = rep["window"]["end_anchor"]["trampoline"]
    check("found, with no names", seen == {"from": None, "to": None, "frame_ms": 155.3,
                                           "next_ms": 460.0}, seen)
    check("and said with none", f"End anchor `{FRAME}` closed the window on a frame at "
          f"155 ms, and the app went on by itself to another activity at 460 ms"
          in to_markdown(rep))


def test_a_set_says_the_medians_and_in_how_many_repeats():
    seen = {"from": fixture.HANDOVER_SPLASH, "to": fixture.HANDOVER_MAIN}
    windows = [{"window": {"end_anchor": {"glob": FRAME, "matches": 1, **extra}}}
               for extra in ({"trampoline": {**seen, "frame_ms": 150.0, "next_ms": 160.0}},
                             {},
                             {"trampoline": {**seen, "frame_ms": 160.0, "next_ms": 170.0}})]
    got = _merge_window_checks(windows)["end_anchor"]
    check("medians, the names, and two of three",
          got["trampoline"] == {**seen, "frame_ms": 155.0, "next_ms": 165.0, "runs": "2/3"},
          got)
    lines = _window_warning_lines({"end_anchor": got})
    check("said with the count", lines == [
        f"> ⚠️ {launch_mod.trampoline_said(FRAME, got['trampoline'])} In 2/3 repeats."], lines)


def test_a_set_where_no_repeat_closed_on_it_carries_nothing():
    windows = [{"window": {"end_anchor": {"glob": FRAME, "matches": 1}}}] * 2
    check("no key", "trampoline" not in _merge_window_checks(windows)["end_anchor"])


# --- collect's line at the end of a set ---------------------------------------------

ASKED = f"{fixture.APP_NAME}/.SplashActivity"
MAIN = f"{fixture.APP_NAME}/.MainActivity"
MADE = [{"repeat": n, "activity": MAIN, "asked": ASKED} for n in (1, 2, 3)]


def test_a_launch_window_still_runs_until_it_drew():
    said = runner.activities_said(MADE) or ""
    check("as before", "the window runs until it drew" in said, said)


def test_an_anchor_window_says_where_it_ends():
    said = runner.activities_said(MADE, anchors=("bindApplication", FRAME)) or ""
    check("not that it runs until it drew", "runs until it drew" not in said, said)
    check("but where the anchors end it",
          said.endswith(f"The window ends at the first `{FRAME}` after `bindApplication`, "
                        f"which may be {fixture.APP_NAME}.SplashActivity's, not "
                        f"{fixture.APP_NAME}.MainActivity's: analyze says when it is"), said)
    alone = runner.activities_said(MADE, anchors=(None, FRAME)) or ""
    check("and with no start anchor, no `after`",
          f"the first `{FRAME}`, which may be" in alone, alone)


@pytest.mark.parametrize("scenario, anchors", [
    ({"window": "launch"}, None),
    ({"window": "whole"}, None),
    ({"start": {"name": "bindApplication"}, "end": {"name": FRAME}}, ("bindApplication", FRAME)),
    ({"end": {"name": FRAME}}, (None, FRAME)),
    ({"start": {"name": "bindApplication"}}, None),
])
def test_collect_reads_the_anchors_of_a_window_cut_by_them(scenario, anchors):
    cfg = Config({"project": PROJECT, "scenario": {"name": "startup", **scenario}})
    check("the anchors, or None", _anchors_of(cfg) == anchors, _anchors_of(cfg))
