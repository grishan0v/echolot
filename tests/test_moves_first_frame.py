#!/usr/bin/env python3
"""A launch that runs past its first frame, read to that frame as well (#1174).

A launch window that closes on the app's `reportFullyDrawn` holds the work
after the first frame, and that work can hide a move before it. The plain
reading reads such a launch twice by the window's rule: as a whole, and to
its first frame, the platform's startup line `compare` already tests (#532).
What is pinned here:

  - a 0.5 s wait before the first frame reads as slower to the first frame,
    and its revert as faster, where the whole launch alone read no clear
    change both times; the same build against itself stays no clear change;
  - the whole launch is said beside it, with the time after the first frame
    that took up the difference, and the limit's note says what the limit
    is held against;
  - the window keeps the verdict where it reached as far, and two lines that
    moved opposite ways are not called a change;
  - nothing else is read twice: a launch that closes on its first frame, a
    startup without its launches, two kinds of start;
  - the page draws both lines, the limit only across the whole.
"""

from __future__ import annotations

import copy
import sys
from pathlib import Path
from statistics import median

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from echolot import compare as compare_mod  # noqa: E402
from echolot import files, moves, plain  # noqa: E402
from echolot import launch as launch_mod  # noqa: E402
from echolot.pages import compare_page  # noqa: E402
from tests.support import check  # noqa: E402
from tests.test_moves import APP, entry, steady  # noqa: E402
from tests.test_report_page import read  # noqa: E402

# A browser app's cold starts, each to the app's `reportFullyDrawn` (the
# window) and to its first frame (the platform's startup), in the order they
# were recorded. The app called `reportFullyDrawn` about 1.3 s after its first
# frame. BUILD is the app as it was; WAIT the same app with a library's
# `onCreate` joining, on the main thread, a worker that sleeps 500 ms; REVERT
# the change taken out again, recorded 25 minutes after BUILD.
BUILD = ((4663.0, 4510.0, 5053.9, 4512.8, 4425.5, 4498.0, 4425.8, 4487.6, 4396.0, 4467.0, 4281.5, 4258.3, 4969.1,
          4256.9, 4169.6, 4286.0, 4220.0, 4203.3, 4176.9),
         (2973.6, 3056.6, 2841.1, 2912.9, 2806.2, 2837.6, 2889.7, 2806.8, 2848.2, 2789.2, 2949.8, 2795.4, 2925.1,
          2990.2, 2913.8, 2804.8, 2836.7, 2799.2, 2847.3))
WAIT = ((4590.8, 5515.8, 5100.4, 4742.0, 4469.1, 4638.2, 4470.2, 4526.8, 4347.0, 4439.8, 4628.0, 4596.1, 5070.1,
         5347.2, 4540.4, 4712.8, 4424.7, 4453.4, 4522.9),
        (3379.1, 3439.9, 3936.3, 3438.0, 3215.6, 3354.1, 3296.8, 3173.8, 3182.9, 3242.7, 3448.6, 3293.8, 3455.0,
         3883.7, 3342.3, 3464.3, 3257.2, 3288.4, 3345.5))
REVERT = ((4529.1, 4477.6, 5245.9, 4535.5, 4460.8, 4592.3, 4553.7, 4581.4, 4441.1, 4454.8, 4585.6, 4422.6, 4415.5,
           4736.1, 4725.4, 4522.5, 4677.8, 4670.9, 4582.1, 4504.6),
          (2865.7, 3164.1, 2947.9, 2908.9, 2959.1, 2873.4, 3004.8, 2942.4, 2946.6, 2822.1, 2980.4, 2815.6, 2814.9,
           3202.5, 2969.7, 2950.7, 2912.9, 3079.4, 3002.4, 2977.2))
LIMIT = 4500.0


def launches(sides, *, by=launch_mod.FULLY_DRAWN, kind="cold", kept=True, budget=LIMIT, detectors=()):
    """A merged report of these launches: each one's window and startup kept,
    as `analyze` keeps them, closed on `reportFullyDrawn` unless `by` says
    otherwise."""
    windows, startups = ([float(v) for v in vs] for vs in sides)
    first, whole = median(startups), median(windows)
    startup = {"type": kind, "dur_ms": first, "from_window_start_ms": 0.0,
               "from_window_end_ms": round(first - whole, 2), "in_window_ms": first}
    if kept:
        startup["values"] = startups
    window = {"process": APP, "pid": 4100, "duration_ms": whole, "duration_ms_min": min(windows),
              "duration_ms_max": max(windows), "values": windows, "defined_by": by, "startup": startup}
    rep = {"schema": 1, "scenario": "coldStart", "budget_ms": budget, "window": window, "runs": len(windows),
           "summary": {"absent_ids": [], "fired_ids": []}, "detectors": [copy.deepcopy(d) for d in detectors]}
    return plain.annotate(rep)


def reading(before, after):
    cmp = compare_mod.build(before, after, before_path="before.json", after_path="after.json")
    return moves.read(before, after, cmp)


def test_a_wait_before_the_first_frame_reads_as_slower_to_it():
    """The window, to `reportFullyDrawn`, moved +165 ms, held short of a
    twentieth; the startup moved +498 ms, every launch after later than every
    launch before. The verdict said "No clear change" (#1174)."""
    before, after = launches(BUILD), launches(WAIT)
    cmp = compare_mod.build(before, after, before_path="before.json", after_path="after.json")
    check("the table holds both lines, the window short of a twentieth", cmp["window"]["holds"] is True
          and cmp["window"]["shift"]["low_ms"] < moves.HELD_SHARE * cmp["window"]["after_ms"]
          and cmp["startup"]["holds"] is True, (cmp["window"], cmp["startup"]))
    v = moves.read(before, after, cmp)["verdict"]
    check("slower, by the first frame", v["movement"] == moves.SLOWER and v["by"] == moves.BY_STARTUP, v)
    check("the headline says to what", v["headline"] == "Slower to the first frame by 498 ms, under 20%", v["headline"])
    check("the first frame's move, its range, and why it is not a change", v["text"].startswith(
          "The time to the first frame went from 2.8 s to 3.3 s, 17% more, and the move holds: 95% sure, it lies "
          "between +406 ms and +548 ms, more than 5% of the time to the first frame. A move under 20% is not "
          "called a change: "), v["text"])
    check("then the whole launch, and the time after the first frame that took up the difference",
          "The whole launch, to the app's reportFullyDrawn, moved less, from 4.4 s to 4.6 s, 4% more: the time "
          "after the first frame went from 1.6 s to 1.2 s. Measured on 19 launches before and 19 after."
          in v["text"], v["text"])
    alone = reading(launches(BUILD, by=launch_mod.LAUNCH), launches(WAIT, by=launch_mod.LAUNCH))["verdict"]
    check("the window alone, as it read before", alone["movement"] == moves.NO_CHANGE and alone["by"] == "window",
          alone)


def test_its_revert_reads_as_faster_and_the_limit_says_what_it_is_on():
    got = reading(launches(WAIT), launches(REVERT))
    v = got["verdict"]
    check("faster, by the first frame", v["movement"] == moves.FASTER and v["by"] == moves.BY_STARTUP
          and v["headline"] == "Faster to the first frame by 396 ms, under 20%", v)
    check("with the whole launch beside it", "The whole launch, to the app's reportFullyDrawn, moved less, from "
          "4.59 s to 4.54 s, 1% less: the time after the first frame went from 1.2 s to 1.6 s." in v["text"], v["text"])
    note = {n["id"]: n for n in got["notes"]}["budget"]
    check("still over the limit, which is on the whole launch", note["title"] == "Still over the limit."
          and note["text"] == "The launch takes 4.54 s. You allowed 4.50 s, so it runs 1% over. The limit is on "
                              "the whole launch, to the app's reportFullyDrawn, not on its first frame.", note)
    check("the reading carries both lines' sides", got["window"]["startup"]["before"]["ms"] == 3345.5
          and got["window"]["startup"]["after"]["runs"] == 20 and got["window"]["after"]["ms"] == 4544.6,
          got["window"])


def test_the_same_build_against_itself_stays_no_clear_change():
    got = reading(launches(BUILD), launches(REVERT))
    v = got["verdict"]
    check("no clear change, by the window, as before", v["movement"] == moves.NO_CHANGE and v["by"] == "window"
          and v["headline"] == "No clear change", v)
    note = {n["id"]: n for n in got["notes"]}["budget"]
    check("and the limit's note is the report's own sentence", note["text"]
          == "The launch takes 4.54 s. You allowed 4.50 s, so it runs 1% over.", note)


def test_checks_that_moved_with_the_first_frame_are_named_with_it():
    def side(sides, ms):
        rows = [steady("bindApplication", ms, n=len(sides[0]), step=1.0)]
        return launches(sides, detectors=[entry("main_thread_block", rows), entry("gc_pressure")])
    got = reading(side(BUILD, 570), side(WAIT, 1100))
    v, title = got["verdict"], got["checks"][0]["title"]
    check("the verdict names where the time went", v["movement"] == moves.SLOWER and v["checks_moved"]
          == ["main_thread_block"] and v["text"].endswith(
              f"This check moved with it, every launch of one side past every launch of the other: {title}, "
              "worse: 0.6 s to 1.1 s. Measured on 19 launches before and 19 after."), v["text"])
    check("the terminal says SLOWER", moves.render(got, width=96).startswith(
          "SLOWER        Slower to the first frame by 498 ms, under 20%."), moves.render(got, width=96))


# Five launches a side: a startup that moved a fifth and more, every launch
# past every launch of the other side, and a window that holds a move of its
# own past a twentieth.
SHORT = (1000.0, 1010.0, 1020.0, 1030.0, 1040.0)


def five(first, whole_plus):
    """Five launches whose first frames are `first` and whose whole launches
    run `whole_plus` past each."""
    return tuple(f + whole_plus for f in first), tuple(first)


def test_two_lines_that_moved_opposite_ways_are_no_change_naming_both():
    """Work moved from before the first frame to after it: the first frame
    came sooner, and the whole launch ended later."""
    earlier = tuple(v - 260.0 for v in SHORT)
    got = reading(launches(five(SHORT, 1500.0)), launches(five(earlier, 2000.0)))
    v = got["verdict"]
    check("neither is called a change", v["movement"] == moves.NO_CHANGE and v["by"] == moves.BY_BOTH, v)
    check("the headline names both", v["headline"] == "Faster to the first frame, slower as a whole", v["headline"])
    check("each line's move, then why", v["text"].startswith("The time to the first frame went from 1.0 s to "
                                                             "0.8 s, 25% less. The whole launch went from")
          and "One reads as faster and the other as slower, so neither is called a change. Measured on 5 launches "
              "before and 5 after." in v["text"], v["text"])
    check("and no check is named as if the launch had not moved", "checks_moved" not in v)


def test_the_whole_launch_keeps_the_verdict_where_it_reached_as_far():
    later = tuple(v + 260.0 for v in SHORT)
    v = reading(launches(five(SHORT, 1500.0)), launches(five(later, 1500.0 + 260.0 + 500.0)))["verdict"]
    check("a change of the whole, by the window", v["movement"] == moves.WORSE and v["by"] == "window"
          and v["headline"] == "Slower by 1.0 s", v)
    v = reading(launches(five(SHORT, 1500.0)), launches(five(later, 1500.0)))["verdict"]
    check("a change of the first frame reaches past a move of the whole short of one", v["movement"] == moves.WORSE
          and v["by"] == moves.BY_STARTUP and v["headline"] == "Slower to the first frame by 0.3 s", v)


def test_nothing_else_is_read_twice():
    later = tuple(v + 260.0 for v in SHORT)
    before, after = five(SHORT, 1500.0), five(later, 1500.0)
    pairs = {
        "a launch that closes on its first frame": (launches(before, by=launch_mod.LAUNCH),
                                                    launches(after, by=launch_mod.LAUNCH)),
        "a startup that keeps no launches": (launches(before, kept=False), launches(after)),
        "a cold start against a warm one": (launches(before), launches(after, kind="warm")),
        "a window cut by anchors": (launches(before, by=None), launches(after, by=None)),
    }
    for what, (b, a) in pairs.items():
        got = reading(b, a)
        check(what, got["verdict"]["by"] == "window" and "startup" not in got["window"], (what, got["verdict"]))


def test_the_page_draws_both_lines_and_the_limit_across_the_whole_alone():
    before, after = (launches(sides, detectors=[entry("gc_pressure")]) for sides in (BUILD, WAIT))
    cmp = moves.annotate(compare_mod.build(before, after, before_path="before.json", after_path="after.json"),
                         before, after)
    check("the reading reads back as comparison.json", compare_page.misshapen(cmp) is None, compare_page.misshapen(cmp))
    page = read(compare_page.render(cmp))
    pill = page.one("span", "lg")
    check("the pill says slower, in the grey of a move short of a change", pill.text == "Slower"
          and "grey" in pill.attrs["class"], pill.attrs)
    fig = page.one("div", "cmp-fig")
    lanes = fig.all("div", "cr")[1:]
    check("the chart's title names both", fig.one("p", "chart-h").text
          == "The whole launch and its first frame, before and after")
    check("a row for each side of each line", [r.one("div", "cr-n").text for r in lanes]
          == ["Whole launch, before", "Whole launch, after", "First frame, before", "First frame, after"])
    medians = [r.one("div", "cr-v").one("b").text for r in lanes]
    check("with their medians, in the unit of the axis", medians == ["4.4 s", "4.6 s", "2.8 s", "3.3 s"]
          and fig.one("span", "ax-u").text.startswith("s"), medians)
    check("the limit is a line across the whole launch alone", [len(r.all("i", "thr")) for r in lanes] == [1, 1, 0, 0])
    check("and the key says so", fig.one("p", "key").all("span")[-1].text
          == "your limit, 4.5 s, on the whole launch", fig.one("p", "key").text)
    fold = page.one("aside", "ov").one("details", "foot")
    check("how a movement is decided, under the overview's Details, says it", "A launch that runs past its first frame, to the app's "
          "reportFullyDrawn, is judged to that first frame as well" in fold.text, fold.text)
    one = read(compare_page.render(moves.annotate(
        compare_mod.build(launches(BUILD, by=launch_mod.LAUNCH), launches(WAIT, by=launch_mod.LAUNCH),
                          before_path="before.json", after_path="after.json"),
        launches(BUILD, by=launch_mod.LAUNCH), launches(WAIT, by=launch_mod.LAUNCH))))
    check("a launch that closes on its first frame is one line, as it was",
          [r.one("div", "cr-n").text for r in one.one("div", "cmp-fig").all("div", "cr")[1:]] == ["Before", "After"])


def test_a_first_frame_of_the_wrong_shape_is_said_and_refused():
    before, after = launches(BUILD), launches(WAIT)
    cmp = moves.annotate(compare_mod.build(before, after, before_path="before.json", after_path="after.json"),
                         before, after)
    cmp["plain"]["window"]["startup"]["after"]["ms"] = "3.3 s"
    check("the reader names where", "startup" in (compare_page.misshapen(cmp) or ""), compare_page.misshapen(cmp))
    check("as comparison.json is read", isinstance(files.check_comparison(cmp), files.Refusal))
