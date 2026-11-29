"""What the app drew after the first frame a launch window closed on.

A launch closes on its first frame. An app that draws a placeholder there and
its content later, a reader whose article shows in a WebView after the
engine starts, has that content outside the window: on Kiwix with a book
open, 41 frames over 582 ms and 241 ms of the main thread came after a window
of 236 ms, and the report said nothing of them.

The window stays the launch. The stretch after it is measured to where the
main thread goes quiet, and said, with the two ways to end the window on the
content, when the main thread's time in it reaches a tenth of a second.
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from echolot import fixture, plain  # noqa: E402
from echolot import launch as launch_mod  # noqa: E402
from echolot.analyze import analyze_trace  # noqa: E402
from echolot.config import Config  # noqa: E402
from echolot.main import _scenario_ran  # noqa: E402
from echolot.render import to_markdown, window_view  # noqa: E402
from tests.support import check  # noqa: E402

CONFIG = {"project": {"package": fixture.APP_NAME, "process": fixture.APP_NAME},
          "scenario": {"name": "startup", "window": "launch"}}
LAUNCHED = fixture.CONTENT_LAUNCH_MS
FRAMES = fixture.CONTENT_FRAMES_MS
ENGINE_MS = fixture.CONTENT_ENGINE_MS[1] - fixture.CONTENT_ENGINE_MS[0]


def _trace(tmp_path: Path, **build) -> Path:
    trace = tmp_path / "startup_iter000.perfetto-trace"
    trace.write_bytes(fixture.content_after(**build))
    return trace


def _analyzed(tmp_path: Path, **build) -> dict:
    return analyze_trace(str(_trace(tmp_path, **build)), Config(CONFIG))


@pytest.fixture(scope="module")
def went_on(tmp_path_factory) -> tuple[dict, Path]:
    trace = _trace(tmp_path_factory.mktemp("content"))
    return analyze_trace(str(trace), Config(CONFIG)), trace


def test_the_window_stays_the_launch(went_on):
    rep, _ = went_on
    w = rep["window"]
    check("from the intent to the first frame",
          ((w["ts_start"] - fixture.BASE_NS) / 1e6, (w["ts_end"] - fixture.BASE_NS) / 1e6)
          == LAUNCHED, w)
    check("closed by the launch", w["defined_by"] == launch_mod.LAUNCH, w["defined_by"])


def test_the_stretch_after_it_is_measured_to_where_the_app_went_quiet(went_on):
    rep, _ = went_on
    a = rep["window"]["after"]
    check("the main thread's 20 frames, not the one long after",
          a["frames"] == len(FRAMES), a)
    check("to the end of the last frame's draw",
          a["ms"] == FRAMES[-1] + fixture.CONTENT_FRAME_MS + 4 - LAUNCHED[1], a)
    check("the engine's start between two frames carries it on, and counts",
          a["main_cpu_ms"] == ENGINE_MS + len(FRAMES) * fixture.CONTENT_FRAME_MS, a)
    check("it ended in quiet, and matters", (a["until"], a["material"]) == ("quiet", True), a)


def test_the_webview_that_first_drew_in_it_is_named_with_its_end(went_on):
    rep, _ = went_on
    first = FRAMES[fixture.CONTENT_WEBVIEW_FROM] + fixture.CONTENT_FRAME_MS + 1 - LAUNCHED[0]
    check("its draw, from the intent, and the anchor its draw matches",
          rep["window"]["after"]["content"] == [
              {"view": "WebView", "first_ms": first, "end": "WebViewFunctor::drawGl"}],
          rep["window"]["after"])


def test_the_report_and_the_window_view_say_it_with_the_ways_out(went_on):
    rep, _ = went_on
    said = ("After the window: the app drew **20 more frames over 444.0 ms**, its main "
            "thread on a CPU for 230.0 ms of them, before it went quiet. A `WebView` first "
            "drew 429 ms after the intent. If the screen was not ready at the first frame, "
            "the window is shorter than the wait: the app's `reportFullyDrawn()`, called "
            "once its content is there, closes the window on that call; or `start: "
            "bindApplication` and `end: WebViewFunctor::drawGl` in place of `window: "
            "launch`, a window from the app's start, not the intent, to that draw.")
    text = to_markdown(rep)
    check("under the window's line", said in text, text[:1500])
    check("and in `report --window`", said in window_view(rep))


def test_the_page_does_not_call_the_window_the_whole_wait(went_on):
    rep, _ = went_on
    text = plain.verdict(rep)["text"]
    check("the launch, and what came after its frame",
          text.startswith("The launch takes 0.3 s. It closes on a first frame, and the app "
                          "drew 20 more frames over 0.4 s after it: if the screen was not "
                          "ready at that frame, the wait was longer."), text)


def test_collect_s_first_look_says_it(went_on):
    _, trace = went_on
    stop, note = _scenario_ran(Config(CONFIG), trace, argparse.Namespace(tp_binary=None))
    check("the round goes on", stop is None, stop)
    check("and repeat 1 says the app went on drawing",
          note == "repeat 1's window closed on a first frame at 260 ms, and the app drew 20 "
                  "more frames over 444 ms after it, its main thread 230 ms on a CPU: if the "
                  "screen was not ready at that frame, analyze says how to end the window on "
                  "the content", note)


def test_an_app_whose_first_frame_is_its_content_has_it_measured_not_said(tmp_path):
    rep = _analyzed(tmp_path, settled=True)
    a = rep["window"]["after"]
    check("two frames, too little to matter", (a["frames"], a["material"]) == (2, False), a)
    check("no view first drew", "content" not in a, a)
    check("the report is quiet", "After the window" not in to_markdown(rep))
    check("and so is the page", "closes on a first frame" not in plain.verdict(rep)["text"])
    view = window_view(rep)
    check("`report --window` gives the numbers, with no advice",
          "After the window: the app drew **2 more frames over 36.0 ms**" in view
          and "reportFullyDrawn()`, called" not in view, view)


@pytest.mark.parametrize("build, until, words", [
    ({"touched": True}, "input", "up to the first input it was given."),
    ({"cut": True}, "trace", "and was still at it when the recording stopped."),
])
def test_input_or_the_recording_s_end_stops_the_stretch(tmp_path, build, until, words):
    rep = _analyzed(tmp_path, **build)
    a = rep["window"]["after"]
    check("the frames up to it, and what stopped it",
          (a["frames"], a["ms"], a["until"]) == (11, fixture.CONTENT_TAP_MS - LAUNCHED[1], until),
          a)
    check("said", words in to_markdown(rep))


def test_a_surface_that_first_drew_after_the_window_is_named(tmp_path):
    rep = _analyzed(tmp_path, surface=True)
    content = rep["window"]["after"]["content"]
    check("after the WebView, by its surface, with the call that presented to it",
          content[1] == {"view": fixture.SURFACE,
                         "first_ms": round(fixture.CONTENT_SURFACE_MS[0] + 0.7 - LAUNCHED[0], 2),
                         "end": "QueuePresentKHR"}, content)


@pytest.mark.parametrize("fully_drawn, measured", [(None, True), ("app", False)])
def test_a_window_closed_on_report_fully_drawn_is_not_measured_after(tmp_path, fully_drawn,
                                                                    measured):
    """The app said when it was done: what it drew after that is its own."""
    trace = tmp_path / "launch.perfetto-trace"
    trace.write_bytes(fixture.build(fully_drawn=fully_drawn))
    w = analyze_trace(str(trace), Config(CONFIG))["window"]
    check(f"closed by {w['defined_by']}: measured after it is {measured}",
          ("after" in w) == measured, sorted(w))


# --- over a set ---------------------------------------------------------------------

def _after(ms: float, cpu: float, first: float | None = None, until: str = "quiet") -> dict:
    content = ([{"view": "WebView", "first_ms": first, "end": "WebViewFunctor::drawGl"}]
               if first is not None else [])
    return {"defined_by": launch_mod.LAUNCH, "report_fully_drawn": None,
            "after": {"frames": round(ms / 15), "ms": ms, "main_cpu_ms": cpu, "until": until,
                      "material": cpu >= launch_mod.AFTER_SAID_MS,
                      **({"content": content} if content else {})}}


def test_a_set_says_the_medians_the_spread_and_the_views_most_repeats_saw():
    got = launch_mod.merged([_after(560, 230, 380), _after(580, 240, 397),
                             _after(730, 256), _after(575, 90, 390, "trace")], 4)["after"]
    check("medians, the shortest and the longest, and what ended most",
          {k: got[k] for k in ("frames", "ms", "ms_min", "ms_max", "main_cpu_ms", "until",
                               "material", "runs")}
          == {"frames": 38, "ms": 577.5, "ms_min": 560, "ms_max": 730, "main_cpu_ms": 235.0,
              "until": "quiet", "material": True, "runs": "4/4"}, got)
    check("the WebView three repeats of four saw, at its median",
          got["content"] == [{"view": "WebView", "first_ms": 390, "end": "WebViewFunctor::drawGl",
                              "runs": "3/4"}], got.get("content"))
    check("the repeats' spread is in the line",
          "(from 560 to 730 across repeats)" in launch_mod.after_said({"after": got}))


def test_a_view_fewer_than_half_the_repeats_saw_is_left_out():
    got = launch_mod.merged([_after(560, 230, 380), _after(580, 240), _after(590, 250)],
                            3)["after"]
    check("one of three is not the set's", "content" not in got, got)
