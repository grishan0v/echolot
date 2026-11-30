#!/usr/bin/env python3
"""Frames never shown are not late frames (#1044).

The doctor check pins `frame_jank`'s rows on the scene `fixture.build(
dropped=True)` draws: a scroll whose RenderThread skips draws, so that some
frames are dropped for a later one and never reach the screen, beside the
frames the app showed late. The late frames rank first, and the dropped ones
keep a row of their own with nothing past a deadline. Here are the readers of
those rows: the plain reading, on a report written now and on the one the
issue was found in, where the dropped frames were the first row and the
plain reading's late ones; the merge; `compare`; and the page.
"""

from __future__ import annotations

import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from echolot import fixture, plain, selftest  # noqa: E402
from echolot import report as report_mod  # noqa: E402
from echolot.config import Config  # noqa: E402
from echolot.analyze import analyze_trace  # noqa: E402
from tests.support import check  # noqa: E402
from tests.test_compare import compare, det, report  # noqa: E402
from tests.test_frame_stuffing import _read, _row  # noqa: E402
from tests.test_report_page import page_of, panel_of, rows_of, said_of  # noqa: E402

NEVER_SHOWN = ("21 of 462 frames were never shown, in all 5 runs. Each was dropped for a "
               "later one: whatever moved on the screen skipped a step there. Whose that "
               "was, the platform does not say.")
QUEUED = ("7 of 462 frames waited in a queue behind the frame before, in all 5 runs. They "
          "reached the screen without a stutter, only later than they could: the screen "
          "follows a touch a little late.")


def _article(rows: list[dict], frames: dict | None = None) -> dict:
    """Five recordings of a WebView article scrolled by two flings, 18 s, the
    median of 462 frames drawn and 13 the app made late."""
    return report([det("frame_jank", rows)], runs=5, window={
        "process": "org.example.reader", "duration_ms": 18000.0,
        "frames": frames or {"count": 462, "values": [462, 447, 465, 455, 465], "runs": "5/5",
                             "late": 13, "late_values": [13, 15, 13, 14, 13]}})


def _late(verdict_frames: int | None = None) -> list[dict]:
    """The issue's three kinds of frame the app showed late, and its queue."""
    rows = [
        _row("App Deadline Missed, Buffer Stuffing", [31.41, 37.69, 47.73, 66.08, 75.73], 3,
             "Self Jank · 3 of 462 frames · longest 32.3 ms"
             " · the overrun includes the wait in the queue", 37.71),
        _row("SurfaceFlinger CPU Deadline Missed, App Deadline Missed",
             [18.02, 19.88, 35.4, 36.32, 39.75], 5,
             "Self Jank · 5 of 447 frames · longest 19.2 ms", 11.82),
        _row("App Deadline Missed", [25.08, 32.36, 35.01, 36.98, 37.95], 3,
             "Self Jank · 5 of 447 frames · longest 19.6 ms", 18.34),
    ]
    if verdict_frames is not None:
        for r in rows:
            r["verdict_frames"] = verdict_frames
    return rows


def _queued() -> dict:
    return _row("Buffer Stuffing", [0.0] * 5, 7,
                "latency, not jank · 15 of 462 frames queued behind the one before"
                " · up to 39.3 ms late", 0.0)


def test_the_report_the_issue_was_found_in_reads_the_dropped_frames_apart() -> None:
    """The rows `frame_jank` wrote before #1044: the dropped frames first,
    209 ms past a deadline, and the plain reading said "21 of 462 frames
    came late". Read again, the sentence counts the 13 the window keeps, and
    the dropped frames are a sentence of their own."""
    rep = _article([
        _row("Dropped Frame", [136.93, 195.45, 209.03, 235.58, 257.79], 21,
             "Dropped Frame · 25 of 465 frames · longest 35.7 ms", 69.75),
        *_late(),
        _queued(),
    ])
    got = _read(rep)
    check("worth a look", got["attention"] == plain.WORTH_A_LOOK, got["attention"])
    said = got["plain"]["found"]
    check("the app's late frames, as many as the window keeps, and the costliest kind",
          said.startswith("13 of 462 frames came late because of the app, in all 5 runs. "
                          "The 3 of the kind that cost the most were 48 ms past their "
                          "deadlines together, 38 ms at worst. Together that is less than 1% "
                          "of the run. That counts the time they waited in a queue behind "
                          "the frame before, too. "), said)
    check("the dropped frames are not late ones", "21 of 462 frames came late" not in said, said)
    check("they are a sentence of their own, before the queue",
          said.endswith(" " + NEVER_SHOWN + " " + QUEUED), said)


def test_a_report_now_says_the_same() -> None:
    """The same scroll as `frame_jank` writes it now."""
    got = _read(_article([
        *_late(verdict_frames=13),
        _row("Dropped Frame", [0.0] * 5, 21,
             "never shown · 21 of 462 frames dropped for a later one"
             " · replaced up to 46.8 ms after the deadline", 0.0),
        _queued(),
    ]))
    said = got["plain"]["found"]
    check("13 late, 21 never shown, 7 queued",
          said.startswith("13 of 462 frames came late because of the app, in all 5 runs. ")
          and said.endswith(" " + NEVER_SHOWN + " " + QUEUED), said)


def test_without_the_window_the_verdict_counts() -> None:
    """A report whose window keeps no late frames counts by the rows'
    `verdict_frames`, and says in how many runs by the kinds'."""
    got = _read(_article(_late(verdict_frames=12), frames={"count": 462}))
    check("12, from the rows",
          got["plain"]["found"].startswith("12 of 462 frames came late because of the app, "
                                           "in all 5 runs. The 3 of the kind"),
          got["plain"]["found"])


def test_the_dropped_frames_alone_are_worth_a_look() -> None:
    got = _read(_article([_row("Dropped Frame", [0.0] * 5, 21,
                               "never shown · 21 of 462 frames dropped for a later one"
                               " · replaced up to 46.8 ms after the deadline", 0.0)]))
    check("worth a look: the check found something, and it is not a late frame",
          got["attention"] == plain.WORTH_A_LOOK, got["attention"])
    check("the sentence says they were never shown, and nothing else",
          got["plain"]["found"] == NEVER_SHOWN, got["plain"]["found"])


def _fixture_set(n: int = 3) -> dict:
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp) / "dropped.perfetto-trace"
        path.write_bytes(fixture.build(dropped=True))
        one = analyze_trace(path, Config(selftest.FIXTURE_CONFIG))
    return report_mod.aggregate([one] * n)


def test_merged_the_late_frames_still_rank_first() -> None:
    """Three runs of the scene, merged: the merge ranks by the total, and
    the frames never shown have none."""
    rep = _fixture_set()
    rows = next(d for d in rep["detectors"] if d["id"] == "frame_jank")["rows"]
    check("late frames first, the dropped ones after with nothing past a deadline",
          [(r["location"], r["count"], r["total_ms"]) for r in rows] == [
              ("App Deadline Missed", 4, 80.0), ("Dropped Frame", 7, 0.0)], rows)
    check("the window keeps the 4 shown late", rep["window"]["frames"]["late"] == 4,
          rep["window"]["frames"])


def test_compare_does_not_read_more_dropped_frames_as_time_lost() -> None:
    """Twice as many dropped frames on one side: before #1044 the time their
    replacements came past the deadline grew by 0.2 s, a row of time lost.
    They count none now, and the late frames are what moved."""
    dropped = ("never shown · {} of 462 frames dropped for a later one"
               " · replaced up to 40.0 ms after the deadline")
    before = _article([*_late(13), _row("Dropped Frame", [0.0] * 5, 21, dropped.format(21), 0.0)])
    after = _article([*_late(13), _row("Dropped Frame", [0.0] * 5, 42, dropped.format(42), 0.0)])
    by = {r["location"]: r for r in compare(before, after)["rows"]}
    check("the dropped frames did not move as time", by["Dropped Frame"]["change"] == "steady"
          and by["Dropped Frame"]["delta_ms"] == 0.0, by["Dropped Frame"])


def test_the_page_says_the_same() -> None:
    """The scene through the page: the late frames are worth a look and come
    first; the dropped frames are a bar of nothing past a deadline under
    them, with their evidence."""
    page = page_of(_fixture_set())
    row = rows_of(page)["frame_jank"]
    check("yellow, not red", row.attrs["data-group"] == "yellow", row.attrs)
    said = said_of(page, "frame_jank")
    check("the app's late frames first, then the frames never shown",
          said.startswith("4 of 21 frames came late because of the app, in all 3 launches")
          and "7 of 21 frames were never shown, in all 3 launches." in said, said)
    panel = panel_of(page, "frame_jank").text
    check("the panel draws the dropped frames after the late ones, with their evidence",
          panel.index("App Deadline Missed") < panel.index("never shown · 7 of 21"), panel)
