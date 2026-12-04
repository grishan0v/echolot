#!/usr/bin/env python3
"""Calls per run on a detector's rows, as the markers table has them.

A row whose time doubled says nothing, by its time alone, of whether each
call got twice as slow or there were twice as many. `compare` judged the
calls of a marker on their own; a detector's row printed its count's medians
in N and no verdict. Pinned here:

  - a detector whose header says its `count` is calls (`-- @calls: count`)
    gets a `calls` verdict on each row, from each run's count where the
    merge kept them, from the medians where an older report has only those;
  - a detector whose `count` is something else, frames or slices on a pool
    of threads, gets none;
  - the Calls column is in the table only when a row's calls moved;
  - where the frame count moved (#566), calls that followed it are said as
    that, and get no verdict.

And since #1287, the Calls column and the page's note say a row's calls
only where their move holds, or followed the frames: N already gives each
side's calls, and a verdict that the runs do not back, or none at all, only
repeated it. On a real pair of cold starts five rows whose calls moved by
one, none of it holding, brought the column in. A row whose time is steady
and whose calls moved and hold is listed in the table, as a marker is; a
marker is held to the same rule.
"""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from echolot import compare as compare_mod  # noqa: E402
from echolot import moves, tp  # noqa: E402
from echolot.analyze import DETECTOR_DIR  # noqa: E402
from echolot import report as report_mod  # noqa: E402
from echolot.pages import compare_page  # noqa: E402
from tests.support import check  # noqa: E402
from tests.test_report_page import read  # noqa: E402

# The shipped detectors whose `count` counts the row's own occurrences.
CALLS = {"app_init", "binder_txn", "composables", "gc_pressure", "io_wait", "main_thread_block",
         "main_thread_kernel_waits", "main_thread_waits", "monitor_contention",
         "recomposition_causes", "repeated_work"}


def row(location, times, counts=None, *, metric="self_ms"):
    """A merged row of four runs: these times, and these counts per run, or
    one call a run kept as a median alone, as a report before the counts."""
    times = [float(t) for t in times]
    mid = sorted(times)[len(times) // 2]
    spread = {metric: {"min": min(times), "max": max(times), "values": times}}
    count = 1
    if counts is not None:
        count = sorted(counts)[len(counts) // 2]
        spread["count"] = {"min": min(counts), "max": max(counts), "values": list(counts)}
    return {"location": location, "runs": f"{len(times)}/{len(times)}", "count": count,
            metric: mid, "spread": spread}


def side(entries, *, frames=None, **window):
    """A merged report of four runs: `entries` maps a detector to its rows,
    or to (rows, extra keys of its entry)."""
    dets = []
    for det_id, rows in entries.items():
        rows, extra = rows if isinstance(rows, tuple) else (rows, {})
        dets.append({"id": det_id, "title": det_id, "why": "", "params": {}, "params_source": "default",
                     "error": None, "sha": "a" * 12, "identity": ["location"], "rows": rows, **extra})
    win = {"process": "com.example.app", "duration_ms": 1000.0, **window}
    if frames is not None:
        win["frames"] = {"count": frames}
    return {"schema": 1, "runs": 4, "traces": [f"run{i}.perfetto-trace" for i in range(4)],
            "toolchain": {"echolot": "1.0.0"}, "window": win, "config": {"sha": "aaaa"},
            "environment": {}, "summary": {"fired_ids": list(entries)}, "detectors": dets}


def build(before, after):
    return compare_mod.build(before, after, before_path="a.json", after_path="b.json")


def the(cmp, location):
    return next(r for r in cmp["rows"] if r["location"] == location)


SLOW = [100.0, 102.0, 98.0, 101.0], [200.0, 204.0, 196.0, 202.0]


def test_a_shipped_detector_says_in_its_header_whether_its_count_is_calls():
    """A decision per detector, pinned: `frame_jank` counts frames,
    `uninstrumented_cpu` slices on a pool of threads, `main_thread_outlier`
    the occurrences out of line, `runnable_starvation` the stretches the
    scheduler left a thread waiting, `anr` and `anr_risk` records and
    stretches named by something else. `recomposition_causes` counts each
    cause's own events, the state writes or invalidations."""
    said = {d.id for d in tp.load_detectors(DETECTOR_DIR) if d.calls}
    check("these eleven", said == CALLS, sorted(said ^ CALLS))


def test_the_header_names_count_or_is_refused():
    header = "-- @id: mine\n-- @title: t\n-- @why: w\n-- @calls: {}\nSELECT 1 AS location"
    check("count", tp.Detector.from_text(Path("mine.sql"), header.format("count")).calls is True)
    with pytest.raises(ValueError, match="@calls"):
        tp.Detector.from_text(Path("mine.sql"), header.format("frames"))


def test_a_row_whose_calls_doubled_says_so_and_holds():
    cmp = build(side({"main_thread_block": [row("inflate", SLOW[0], [1, 1, 1, 1])]}),
                side({"main_thread_block": [row("inflate", SLOW[1], [2, 2, 2, 2])]}))
    calls = the(cmp, "inflate")["calls"]
    check("one call a run became two, and the runs back it",
          calls == {"before": 1, "after": 2, "delta": 1, "moved": True,
                    "shift": {"low": 1.0, "high": 1.0}, "holds": True}, calls)
    md = compare_mod.to_markdown(cmp)
    check("the table has the column, and says it", "| Calls |" in md and "| 1 → 2, yes, +1 … +1 |" in md, md)


def test_a_row_whose_calls_held_still_says_none_moved():
    """Each call twice as slow: the calls are judged, and did not move."""
    cmp = build(side({"main_thread_block": [row("inflate", SLOW[0], [3, 3, 3, 3])]}),
                side({"main_thread_block": [row("inflate", SLOW[1], [3, 3, 3, 3])]}))
    calls = the(cmp, "inflate")["calls"]
    check("not moved", calls["moved"] is False and calls["delta"] == 0, calls)
    check("and no column in the table", "Calls" not in compare_mod.to_markdown(cmp))


def test_an_older_report_is_read_by_its_medians():
    """Before the merge kept each run's count, a row has its median alone:
    the calls are compared without a range, as an older marker's are."""
    cmp = build(side({"main_thread_block": [row("inflate", SLOW[0])]}),
                side({"main_thread_block": [{**row("inflate", SLOW[1]), "count": 3}]}))
    calls = the(cmp, "inflate")["calls"]
    check("1 → 3 by the medians, no verdict", calls["moved"] is True and calls["shift"] is None
          and calls["holds"] is None, calls)
    md = compare_mod.to_markdown(cmp)
    check("N says it, and no Calls column repeats it without a verdict (#1287)",
          "| 1 → 3 |" in md and "Calls" not in md, md)


@pytest.mark.parametrize("det_id", ["frame_jank", "uninstrumented_cpu", "main_thread_outlier"])
def test_a_count_that_is_not_calls_gets_no_verdict(det_id):
    cmp = build(side({det_id: [row("App Deadline Missed", SLOW[0], [10, 10, 10, 10])]}),
                side({det_id: [row("App Deadline Missed", SLOW[1], [40, 40, 40, 40])]}))
    check("no calls on the row", "calls" not in the(cmp, "App Deadline Missed"), cmp["rows"])


def test_a_detector_a_project_wrote_opts_in_by_its_entry():
    """Its header says `@calls`, and `analyze` writes that into its entry:
    `compare` reads the report, not the project's files."""
    def rows(counts, times):
        return [row("parse", times, counts)]
    said = build(side({"my_parse": (rows([1] * 4, SLOW[0]), {"calls": True})}),
                 side({"my_parse": (rows([2] * 4, SLOW[1]), {"calls": True})}))
    check("judged", the(said, "parse")["calls"]["holds"] is True, said["rows"])
    unsaid = build(side({"my_parse": rows([1] * 4, SLOW[0])}), side({"my_parse": rows([2] * 4, SLOW[1])}))
    check("and not without it", "calls" not in the(unsaid, "parse"), unsaid["rows"])


def test_calls_that_followed_the_frames_are_said_as_that():
    """Work done once a frame: five times the frames, five times the calls.
    The time per call is what says which way the work went, and the calls
    get no verdict of their own (#566)."""
    cmp = build(side({"main_thread_block": [row("postAndWait", [400.0, 404.0, 396.0, 402.0], [118] * 4)]},
                     frames=118),
                side({"main_thread_block": [row("postAndWait", [894.0, 900.0, 890.0, 896.0], [657] * 4)]},
                     frames=657))
    r = the(cmp, "postAndWait")
    check("per occurrence, as before", "per_occurrence" in r, r)
    check("the calls moved with the frames, no verdict", r["calls"]["moved"] is True
          and r["calls"]["with_frames"] is True and r["calls"]["shift"] is None
          and r["calls"]["holds"] is None, r["calls"])
    check("and the table says so", "| 118 → 657, with the frames |" in compare_mod.to_markdown(cmp))


def test_calls_against_the_frames_keep_their_verdict():
    cmp = build(side({"main_thread_block": [row("load", SLOW[0], [1] * 4)]}, frames=600),
                side({"main_thread_block": [row("load", SLOW[1], [2] * 4)]}, frames=300))
    calls = the(cmp, "load")["calls"]
    check("held, and not put down to the frames", calls["holds"] is True and "with_frames" not in calls, calls)


def test_a_merge_keeps_each_runs_count_where_the_entry_says_calls():
    def run(n, calls):
        entry = {"id": "main_thread_block", "title": "t", "why": "", "params": {}, "params_source": "default",
                 "identity": ["location"], "error": None, "checked": True,
                 "rows": [{"location": "inflate", "count": n, "self_ms": 10.0 * n}]}
        if calls:
            entry["calls"] = True
        return {"schema": 1, "trace": f"t{n}", "window": {"process": "com.example.app", "duration_ms": 1000.0},
                "summary": {"fired_ids": ["main_thread_block"], "absent_ids": []}, "detectors": [entry]}
    merged = report_mod.aggregate([run(1, True), run(2, True), run(3, True)])
    got = merged["detectors"][0]
    check("kept, in report order", got["calls"] is True
          and got["rows"][0]["spread"]["count"] == {"min": 1, "max": 3, "values": [1, 2, 3]}, got)
    plain_merge = report_mod.aggregate([run(1, False), run(2, False), run(3, False)])
    check("and not for a detector without it", "count" not in plain_merge["detectors"][0]["rows"][0]["spread"],
          plain_merge["detectors"][0])


def test_the_page_says_the_calls_beside_a_rows_bars():
    before = side({"main_thread_block": [row("inflate", SLOW[0], [1] * 4)]})
    after = side({"main_thread_block": [row("inflate", SLOW[1], [2] * 4)]})
    cmp = build(before, after)
    page = read(compare_page.render(moves.annotate(cmp, before, after)))
    check("under the row's figure", "1 → 2 calls a run" in page.text)


# --- only calls that hold (#1287) -------------------------------------------------

STEADY = [100.0, 102.0, 98.0, 101.0], [101.0, 99.0, 100.0, 103.0]
# One call more by the medians, 1 → 2, and runs of both sides with one and two.
LOOSE = [1, 1, 1, 2], [1, 2, 2, 2]


def _page(before, after):
    return read(compare_page.render(moves.annotate(build(before, after), before, after))).text


def test_calls_that_moved_and_do_not_hold_say_nothing_beside_the_row():
    before = side({"main_thread_block": [row("inflate", SLOW[0], LOOSE[0])]})
    after = side({"main_thread_block": [row("inflate", SLOW[1], LOOSE[1])]})
    cmp = build(before, after)
    calls = the(cmp, "inflate")["calls"]
    check("moved by the medians, and the runs do not back it", calls["moved"] is True
          and calls["holds"] is False, calls)
    md = compare_mod.to_markdown(cmp)
    check("the row is in the table by its time, with its calls in N", "| inflate |" in md
          and "| 1 → 2 |" in md, md)
    check("and no Calls column", "Calls" not in md, md)
    check("nor a word on calls in the legend", "calls per run moved" not in md, md)
    check("nor a note on the page", "calls a run" not in _page(before, after))


def test_the_column_says_the_calls_that_hold_and_a_dash_beside_the_rest():
    before = side({"main_thread_block": [row("inflate", SLOW[0], [1] * 4), row("measure", SLOW[0], LOOSE[0])]})
    after = side({"main_thread_block": [row("inflate", SLOW[1], [2] * 4), row("measure", SLOW[1], LOOSE[1])]})
    md = compare_mod.to_markdown(build(before, after))
    lines = {line.split(" | ")[0].strip("| "): line for line in md.splitlines() if line.startswith("| ")}
    check("the column is there", "| Calls |" in md, md)
    check("the calls that hold, with their range", lines["inflate"].endswith("| 1 → 2, yes, +1 … +1 |"),
          lines["inflate"])
    check("a dash beside the ones that do not", lines["measure"].endswith("| — |"), lines["measure"])
    page = _page(before, after)
    check("the page notes the one that holds", "1 → 2 calls a run" in page, page)
    check("and nothing of the other", "do not back" not in page, page)


def test_a_row_whose_time_is_steady_and_whose_calls_hold_is_listed():
    """As a marker's is: twice the calls in the same time is news of its own."""
    before = side({"main_thread_block": [row("inflate", STEADY[0], [1] * 4)]})
    after = side({"main_thread_block": [row("inflate", STEADY[1], [2] * 4)]})
    cmp = build(before, after)
    r = the(cmp, "inflate")
    check("steady by its time, and its calls hold", r["change"] == compare_mod.STEADY
          and r["calls"]["holds"] is True, r)
    check("counted apart from the rows that moved", cmp["summary"]["moved"] == 0
          and cmp["summary"]["calls_moved"] == 1, cmp["summary"])
    md = compare_mod.to_markdown(cmp)
    check("listed under What moved, with its calls", "## What moved" in md and "## Nothing moved" not in md
          and "| 1 → 2, yes, +1 … +1 |" in md and "| inflate |" in md, md)
    check("the summary line says it", "calls moved **1**" in md, md)
    check("and the legend why it is listed", "or when its calls per run moved and that holds" in md, md)
    check("the page notes it", "1 → 2 calls a run" in _page(before, after))


def test_a_row_whose_time_is_steady_and_whose_calls_do_not_hold_is_not_listed():
    before = side({"main_thread_block": [row("inflate", STEADY[0], LOOSE[0])]})
    after = side({"main_thread_block": [row("inflate", STEADY[1], LOOSE[1])]})
    cmp = build(before, after)
    check("moved, does not hold", the(cmp, "inflate")["calls"]["holds"] is False, the(cmp, "inflate"))
    check("nothing to count", cmp["summary"]["calls_moved"] == 0, cmp["summary"])
    md = compare_mod.to_markdown(cmp)
    check("nothing moved", "## Nothing moved" in md and "| inflate |" not in md and "calls moved" not in md, md)


def test_a_marker_is_listed_by_its_calls_only_where_they_hold():
    from tests.test_compare_markers import _marker, _side
    from tests.test_compare import compare as compare_reports
    steady = [40.0, 41.0, 39.0, 40.0, 40.5]
    held = compare_reports(_side(_marker("loadCollection", steady, [1] * 5)),
                           _side(_marker("loadCollection", steady, [2] * 5)))
    check("held: listed", held["summary"]["markers_moved"] == 1
          and "## Markers" in compare_mod.to_markdown(held), held["markers"])
    loose = compare_reports(_side(_marker("loadCollection", steady, [1, 1, 1, 2, 2])),
                            _side(_marker("loadCollection", steady, [1, 1, 2, 2, 2])))
    calls = loose["markers"][0]["calls"]
    check("moved, does not hold", calls["moved"] is True and calls["holds"] is False, calls)
    check("not listed", loose["summary"]["markers_moved"] == 0
          and "## Markers" not in compare_mod.to_markdown(loose), loose["summary"])


# --- calls counted with a run that lacked the row as 0 ----------------------------
#
# N is each side's median over the runs that found the row; the calls, where
# the two sides found it in different shares of runs, count a run without it
# as 0, as Δ counts its time. Such a Calls cell says how it was counted, as
# that Δ does, so that it is not read against N as a sum that does not add up.

def found(location, times, counts, of=5):
    """A merged row found in len(times) of `of` runs, with these times and
    these calls in the runs that found it."""
    times = [float(t) for t in times]
    mid = sorted(times)[len(times) // 2]
    return {"location": location, "runs": f"{len(times)}/{of}", "count": sorted(counts)[len(counts) // 2],
            "self_ms": mid, "spread": {"self_ms": {"min": min(times), "max": max(times), "values": times},
                                       "count": {"min": min(counts), "max": max(counts),
                                                 "values": list(counts)}}}


def five(entries):
    rep = side(entries)
    rep["runs"], rep["traces"] = 5, [f"run{i}.perfetto-trace" for i in range(5)]
    return rep


# Found in 3 of 5 runs with 1, 2 and 2 calls: N 2, and 1 by the five runs with
# two zeros. Then in all 5 runs with 3 calls: N 3, and 3.
SOME = [100.0, 102.0, 98.0], [1, 2, 2]
EVERY = [200.0, 204.0, 196.0, 202.0, 198.0], [3] * 5


def test_calls_counted_with_missing_runs_as_0_say_so_beside_n():
    before = five({"main_thread_block": [found("inflate", *SOME)]})
    after = five({"main_thread_block": [found("inflate", *EVERY)]})
    cmp = build(before, after)
    r = the(cmp, "inflate")
    check("N is the median of the runs that found it", (r["before"]["count"], r["after"]["count"]) == (2, 3), r)
    calls = r["calls"]
    check("the calls count a run without it as 0, and hold", calls["before"] == 1 and calls["after"] == 3
          and calls["holds"] is True, calls)
    check("and say how they were counted", calls.get("shares") == {"before": "3/5", "after": "5/5"}, calls)
    md = compare_mod.to_markdown(cmp)
    line = next(ln for ln in md.splitlines() if ln.startswith("| inflate"))
    check("N beside a Calls cell that says it counted missing runs as 0",
          "| 2 → 3 |" in line and line.endswith("| 1 → 3, yes, +1 … +3 *(missing runs as 0)* |"), line)
    check("and the legend says what that means",
          "A Calls cell marked (missing runs as 0) counts a run without the row as 0 calls" in md, md)
    check("the page's note says it too", "1 → 3 calls a run, a run without it counted as 0" in _page(before, after))


def test_a_markers_calls_counted_with_missing_runs_as_0_say_so():
    def markers(row):
        rep = five({"main_thread_block": [found("inflate", *EVERY)]})
        rep["markers"] = {"prefix": "AGENTTMP_", "globs": ["loadCollection"], "rows": [row], "absent": []}
        return rep
    cmp = build(markers({**found("loadCollection", *SOME), "total_ms": 100.0}),
                markers({**found("loadCollection", *EVERY), "total_ms": 200.0}))
    r = cmp["markers"][0]
    check("1 → 3, and that holds", (r["calls"]["before"], r["calls"]["after"], r["calls"]["holds"]) == (1, 3, True)
          and r["calls"].get("shares"), r["calls"])
    md = compare_mod.to_markdown(cmp)
    line = next(ln for ln in md.splitlines() if ln.startswith("| loadCollection"))
    check("the markers table marks the cell", "| 2 → 3 |" in line
          and line.endswith("| 1 → 3, yes, +1 … +3 *(missing runs as 0)* |"), line)
    check("and its legend says why", "A Calls cell marked (missing runs as 0)" in md.split("## Markers")[1], md)


def test_calls_of_rows_found_in_the_same_share_of_runs_are_not_marked():
    before = five({"main_thread_block": [found("inflate", SLOW[0], [1] * 4)]})
    after = five({"main_thread_block": [found("inflate", SLOW[1], [2] * 4)]})
    cmp = build(before, after)
    check("nothing counted as 0", "shares" not in the(cmp, "inflate")["calls"], the(cmp, "inflate"))
    md = compare_mod.to_markdown(cmp)
    check("and nothing marked", "| 1 → 2, yes, +1 … +1 |" in md and "missing runs as 0" not in md, md)
    check("nor on the page", "counted as 0" not in _page(before, after))
