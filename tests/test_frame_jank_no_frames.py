#!/usr/bin/env python3
"""A window with none of the app's frames in the frame timeline (#1212).

`frame_jank` reads the timeline, and a recording that holds one is a check
that looked, whether the app drew in the window or not. With none of the
app's frames there and no surface the timeline does not hold, it is silent,
and its plain reading said "Hardly any frame came late." of frames that do
not exist: a background worker's window, or one that closed before the first
frame. Now the report and the plain reading say that the app drew no frames
in the window, so there was nothing to judge.

A recording with no frame timeline at all is another case, left as it was:
`frame_jank` could not look.
"""

from __future__ import annotations

import copy
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from echolot import fixture, plain, selftest  # noqa: E402
from echolot import render as render_mod  # noqa: E402
from echolot import report as report_mod  # noqa: E402
from echolot.analyze import analyze_trace  # noqa: E402
from echolot.config import Config  # noqa: E402
from echolot.pages import report_page  # noqa: E402
from tests.support import check  # noqa: E402

NONE_DRAWN = "The app drew no frames in the window, so there was nothing to judge."
CLEAN = "Hardly any frame came late."


def _report(tmp_path: Path, **variant) -> dict:
    trace = tmp_path / "f.perfetto-trace"
    trace.write_bytes(fixture.build(**variant))
    return analyze_trace(trace, Config(selftest.FIXTURE_CONFIG))


def _jank(report: dict) -> dict:
    return next(d for d in report["detectors"] if d["id"] == "frame_jank")


def _views(report: dict) -> dict[str, str]:
    return {"report.md": report_mod.to_markdown(report),
            "overview": render_mod.overview(report),
            "--window": render_mod.window_view(report),
            "--detector frame_jank": render_mod.detector_view(report, "frame_jank")}


def _page(report: dict) -> str:
    return next(c for c in report_page._checks(report) if c["id"] == "frame_jank")["said"]


def test_no_frames_of_the_app_is_said_in_place_of_hardly_any_came_late(tmp_path: Path) -> None:
    got = _report(tmp_path, own_frames=False)
    check("the timeline is there, none of the app's frames in it",
          got["window"]["frames"] == {"count": 0, "late": 0}, got["window"]["frames"])
    jank = _jank(got)
    check("frame_jank looked, and is silent", jank["checked"] is True and not jank["rows"], jank)
    det = _jank(plain.annotate(got))
    check("fine, as a check that looked and found nothing", det["attention"] == plain.FINE,
          det["attention"])
    check("the plain reading says no frame was drawn", det["plain"]["clean"] == NONE_DRAWN,
          det["plain"])
    check("and nothing beside it", "also" not in det["plain"], det["plain"])
    check("the page says it", _page(got) == NONE_DRAWN, _page(got))
    lines = plain.render(got, width=100)
    check("report --plain names the check rather than only counting it as fine",
          " ok Frames that came late" in lines and NONE_DRAWN in lines.replace("\n    ", " "),
          lines)
    check("and says nothing of late frames", CLEAN not in lines, lines)
    for name, text in _views(got).items():
        check(f"said in {name}", f"`frame_jank`: {NONE_DRAWN}" in text, text[:2000])
    check("not in another detector's view",
          NONE_DRAWN not in render_mod.detector_view(got, "anr"))


def test_a_window_with_frames_keeps_hardly_any_came_late(tmp_path: Path) -> None:
    got = _report(tmp_path, smooth=True)
    check("the app's frames are in the window", got["window"]["frames"]["count"] > 0,
          got["window"]["frames"])
    det = _jank(plain.annotate(got))
    check("the clean sentence as it was", det["plain"]["clean"] == CLEAN, det["plain"])
    for name, text in _views(got).items():
        check(f"nothing said in {name}", NONE_DRAWN not in text, text[:2000])


def test_no_frame_timeline_at_all_is_not_checked_as_before(tmp_path: Path) -> None:
    got = _report(tmp_path, frames=False)
    check("no timeline: no frame count", got["window"].get("frames") is None, got["window"])
    det = _jank(plain.annotate(got))
    check("frame_jank could not look", det["attention"] == plain.NOT_CHECKED, det["attention"])
    check("its clean sentence untouched", det["plain"]["clean"] == CLEAN, det["plain"])
    for name, text in _views(got).items():
        check(f"nothing said in {name}", NONE_DRAWN not in text, text[:2000])


def test_a_surface_the_timeline_does_not_hold_is_said_as_before(tmp_path: Path) -> None:
    """None of the app's window's frames, and a `SurfaceView` that its own
    thread presented 60 on: the app drew, the timeline did not hold it, and
    that is what is said (#1011)."""
    got = _report(tmp_path, own_frames=False, surface="unjudged")
    check("the surface is listed", got["window"]["frames"].get("unjudged"),
          got["window"]["frames"])
    det = _jank(plain.annotate(got))
    check("the clean sentence as it was", det["plain"]["clean"] == CLEAN, det["plain"])
    check("with what it did not see beside it",
          det["plain"].get("also", "").startswith("This checked the 0 frames of the app's "
                                                  "windows. The app drew 60 more"),
          det["plain"])
    for name, text in _views(got).items():
        check(f"nothing said in {name}", NONE_DRAWN not in text, text[:2000])


def test_over_repeats_it_is_the_median(tmp_path: Path) -> None:
    none = _report(tmp_path, own_frames=False)
    drew = _report(tmp_path, smooth=True)
    _jank(drew)["rows"] = []  # a repeat that drew, all of it on time
    most = report_mod.aggregate([copy.deepcopy(none), copy.deepcopy(none), copy.deepcopy(drew)])
    check("two of three drew none: the median is none",
          most["window"]["frames"]["count"] == 0, most["window"]["frames"])
    check("said", _jank(plain.annotate(most))["plain"]["clean"] == NONE_DRAWN)
    check("in the report", f"`frame_jank`: {NONE_DRAWN}" in report_mod.to_markdown(most))
    few = report_mod.aggregate([copy.deepcopy(none), copy.deepcopy(drew), copy.deepcopy(drew)])
    check("one of three drew none: the median drew",
          few["window"]["frames"]["count"] > 0, few["window"]["frames"])
    check("not said", _jank(plain.annotate(few))["plain"]["clean"] == CLEAN)
    check("nor in the report", NONE_DRAWN not in report_mod.to_markdown(few))
    late = report_mod.aggregate([copy.deepcopy(none), copy.deepcopy(none),
                                 _report(tmp_path, smooth=True)])
    check("none by the median, and late frames in the repeat that drew: what was found "
          "is said, and not that nothing was drawn",
          _jank(late)["rows"] and NONE_DRAWN not in report_mod.to_markdown(late)
          and _jank(plain.annotate(late))["plain"]["clean"] == CLEAN)


def test_a_report_without_the_frame_count_reads_as_before(tmp_path: Path) -> None:
    """A report written before `window.frames` existed keeps today's wording."""
    got = _report(tmp_path, own_frames=False)
    del got["window"]["frames"]
    for d in got["detectors"]:
        d.pop("plain", None)
    check("the clean sentence as it was",
          _jank(plain.annotate(got))["plain"]["clean"] == CLEAN)
    check("nothing said in the report", NONE_DRAWN not in report_mod.to_markdown(got))
