#!/usr/bin/env python3
"""Findings that moved for sure, in a window as long as the recording (#1122).

A journey with a start anchor and no end ran to the end of a fixed-length
recording, 14.3 s before and after. A 400 ms block planted in the first
composition of one screen grew its row ×3.7 in every run, and the move held;
the check it is in moved 11%, under the fifth, and the late frames hardly
moved. The verdict said "No clear change" for the regression and for its
fix. What is pinned here:

  - such a row is named, in the verdict and in its check's sentence, and
    the fix is named the other way;
  - a row that does not hold, or holds by less than `moves.ROW_MS`, or is
    not the main thread's, or is on one side in only some runs, is not;
  - a window that ends where the scenario does, and a verdict that moved,
    keep the words they had.
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from echolot import compare as compare_mod  # noqa: E402
from echolot import moves  # noqa: E402
from echolot import report as report_mod  # noqa: E402
from echolot.pages import compare_page  # noqa: E402
from tests.support import check  # noqa: E402
from tests.test_moves import entry, reading, report, row, steady  # noqa: E402
from tests.test_report_page import read  # noqa: E402

# Five runs of a journey recorded for a fixed time: the window is the
# recording's length on both sides.
RECORDING = (14259.0, 14260.0, 14262.0, 14263.0, 14264.0)
# The other work on the main thread, seconds of it, the same on both sides.
OTHER = steady("postAndWait", 3000.0, n=5, step=10.0)
# The planted block's row, before and after: 137 ms to 509 ms in every run.
CLEAN = row("Compose:insertMovableContent", 120, 130, 137, 145, 150)
SLOW = row("Compose:insertMovableContent", 480, 495, 509, 520, 540)
GREW = ("But one finding moved for sure, in a check that did not: `Compose:insertMovableContent` (Heavy work "
        "on the main thread) went from 137 ms to 509 ms, a move that holds: 95% sure, between +343 ms and "
        "+403 ms. Measured on 5 runs before and 5 after.")


def journey(rows, *, late=(20, 21, 22, 21, 20), window=None, extra=(), launches=RECORDING):
    """A set of a journey that runs to the end of the recording, with these
    rows in `main_thread_block` and the frames it made late."""
    rep = report([entry("main_thread_block", rows), *extra], launches=launches, startup=False)
    rep["window"].update({"start_anchor": {"glob": "activityNewIntent", "matches": 1}, "end_anchor": None})
    rep["window"]["frames"] = report_mod._merge_frames(
        [{"window": {"frames": {"count": 600, "late": k}}} for k in late[:len(launches)]])
    rep["window"].update(window or {})
    return rep


def block(got):
    return next(c for c in got["checks"] if c["id"] == "main_thread_block")


def unnamed(got):
    """Nothing named: the verdict's headline as it was, and no check's
    sentence with a finding in it."""
    v = got["verdict"]
    return ("findings_moved" not in v and "moved for sure" not in v["text"]
            and not any("findings_moved" in c or "moved for sure" in c["text"] for c in got["checks"]))


def test_a_row_that_grew_for_sure_in_a_window_of_the_recording_is_named():
    got = reading(journey([OTHER, CLEAN]), journey([OTHER, SLOW]))
    v, item = got["verdict"], block(got)
    check("the check did not move: its sum moved 11%", item["movement"] == moves.NO_CHANGE
          and item["text"].startswith("Added up, what this check found was 3.2 s before and 3.5 s after. A change "
                                      "under 20% is not counted."), item)
    check("the verdict stays no change, by the frames", v["movement"] == moves.NO_CHANGE and v["by"] == "frames", v)
    check("and its headline says a finding moved", v["headline"] == "No clear change in the run, but one finding moved",
          v["headline"])
    check("the sentence names it, with its check, both times and the range, before how many runs",
          v["text"].endswith(GREW), v["text"])
    check("so does the check's own sentence", item["text"].endswith(
        "But one finding moved for sure: `Compose:insertMovableContent` went from 137 ms to 509 ms, a move that "
        "holds: 95% sure, between +343 ms and +403 ms."), item["text"])
    check("by name for a reader that is not a person", v["findings_moved"] == [
        {"check": "main_thread_block", "location": "Compose:insertMovableContent", "change": "grew",
         "before_ms": 137.0, "after_ms": 509.0, "low_ms": 343.0, "high_ms": 403.0}]
        and item["findings_moved"] == [{k: f for k, f in v["findings_moved"][0].items() if k != "check"}]
        and "checks_moved" not in v, v)
    view = moves.render(got, width=100)
    check("the terminal says it first", view.startswith(
        "NO CHANGE     No clear change in the run, but one finding moved. The app made 3.5% of its frames"), view)


def test_the_fix_is_named_the_other_way():
    got = reading(journey([OTHER, SLOW]), journey([OTHER, CLEAN]))
    v = got["verdict"]
    check("the same headline", v["headline"] == "No clear change in the run, but one finding moved", v)
    check("and the move back, below zero", v["text"].endswith(
        "`Compose:insertMovableContent` (Heavy work on the main thread) went from 509 ms to 137 ms, a move that "
        "holds: 95% sure, between -403 ms and -343 ms. Measured on 5 runs before and 5 after."), v["text"])
    check("shrank, for a reader that is not a person", v["findings_moved"][0]["change"] == "shrank", v)


def test_a_row_whose_runs_disagree_is_not_named():
    """Noise: the medians moved as far, and the runs of the two sides cross."""
    before = row("Compose:insertMovableContent", 90, 137, 400, 160, 120)
    after = row("Compose:insertMovableContent", 100, 509, 150, 130, 420)
    cmp = compare_mod.build(journey([OTHER, before]), journey([OTHER, after]), before_path="b", after_path="a")
    moved = next(r for r in cmp["rows"] if r["location"] == "Compose:insertMovableContent")
    check("the table says it does not hold", moved["holds"] is False, moved)
    got = reading(journey([OTHER, before]), journey([OTHER, after]))
    check("so nothing is named, and the headline is as it was", unnamed(got)
          and got["verdict"]["headline"] == "No clear change", got["verdict"])


def test_a_row_that_holds_by_less_than_the_bar_is_not_named():
    """+110 ms, ×3.2 and holding: under `ROW_MS`."""
    small_b = row("Compose:insertMovableContent", 40, 45, 50, 55, 60)
    small_a = row("Compose:insertMovableContent", 150, 155, 160, 165, 170)
    cmp = compare_mod.build(journey([OTHER, small_b]), journey([OTHER, small_a]), before_path="b", after_path="a")
    moved = next(r for r in cmp["rows"] if r["location"] == "Compose:insertMovableContent")
    check("it holds", moved["holds"] is True and moved["delta_ms"] < moves.ROW_MS, moved)
    got = reading(journey([OTHER, small_b]), journey([OTHER, small_a]))
    check("and is not named", unnamed(got) and got["verdict"]["headline"] == "No clear change", got["verdict"])


def test_a_row_of_another_thread_is_not_named():
    """A pool's row is no time the scenario spent (`on_main`), as the table's
    order has it."""
    def side(ms):
        return journey([OTHER], extra=(entry("uninstrumented_cpu", [
            row("DefaultDispatcher-worker-#", *(ms + 10 * i for i in range(5)), threads=4)]),))
    cmp = compare_mod.build(side(130), side(510), before_path="b", after_path="a")
    moved = next(r for r in cmp["rows"] if r["detector"] == "uninstrumented_cpu")
    check("it holds, off the main thread", moved["holds"] is True and moved["on_main"] is False, moved)
    got = reading(side(130), side(510))
    check("and is not named", unnamed(got), got["verdict"])


def test_a_row_new_in_every_run_is_named_and_one_in_some_runs_is_not():
    """A block with a section of its own is a row on one side only: no range
    to hold, and every run of one side past every run of the other."""
    new = row("buildQuestSearchIndex", 400, 405, 412, 420, 430)
    got = reading(journey([OTHER]), journey([OTHER, new]))
    v = got["verdict"]
    check("new, in every run after, at its median", v["headline"] == "No clear change in the run, but one finding moved"
          and v["text"].endswith("But one finding moved for sure, in a check that did not: `buildQuestSearchIndex` "
                                 "(Heavy work on the main thread) is new, in every run after: 412 ms a run. Measured "
                                 "on 5 runs before and 5 after.")
          and v["findings_moved"][0]["change"] == "appeared", v)
    v = reading(journey([OTHER, new]), journey([OTHER]))["verdict"]
    check("gone, the other way", v["text"].endswith(
        "`buildQuestSearchIndex` (Heavy work on the main thread) is gone, from every run before: 412 ms a run. "
        "Measured on 5 runs before and 5 after."), v["text"])
    some = row("buildQuestSearchIndex", 400, 405, 420, 430, of=5)
    check("in 4 runs of 5: not named", unnamed(reading(journey([OTHER]), journey([OTHER, some]))))
    short = row("buildQuestSearchIndex", 120, 125, 130, 135, 140)
    check("under the bar in its runs: not named", unnamed(reading(journey([OTHER]), journey([OTHER, short]))))
    once_short = row("buildQuestSearchIndex", 140, 405, 412, 420, 430)
    check("under the bar in one run of them: not named",
          unnamed(reading(journey([OTHER]), journey([OTHER, once_short]))))


def test_a_window_that_ends_where_the_scenario_does_keeps_its_words():
    """A window closed on its end anchor is judged by its length, and a
    twentieth of it is the bar a move clears to be news, as before."""
    closed = {"end_anchor": {"glob": "Screen.loaded", "matches": 1}}
    got = reading(journey([OTHER, CLEAN], window=closed), journey([OTHER, SLOW], window=closed))
    v = got["verdict"]
    check("by its length, no clear change, and nothing named", v["by"] == "window" and unnamed(got)
          and v["headline"] == "No clear change"
          and v["text"] == "The run took 14.3 s before and 14.3 s after. Measured on 5 runs before and 5 after.", v)


def test_a_verdict_that_moved_keeps_its_words_and_the_check_still_says_it():
    got = reading(journey([OTHER, CLEAN]), journey([OTHER, SLOW], late=(125, 128, 132, 126, 130)))
    v = got["verdict"]
    check("more frames came late, said as ever", v["movement"] == moves.WORSE
          and v["headline"] == "More frames came late" and "findings_moved" not in v
          and "moved for sure" not in v["text"], v)
    check("and the check that did not move names its finding", block(got)["text"].endswith(
        "a move that holds: 95% sure, between +343 ms and +403 ms."), block(got)["text"])


def test_too_few_runs_name_nothing():
    three, two = RECORDING[:3], RECORDING[:2]
    got = reading(journey([OTHER, CLEAN], launches=three),
                  journey([row("postAndWait", 3000, 3010), row("Compose:insertMovableContent", 495, 509)],
                          launches=two))
    check("three against two", unnamed(got) and got["verdict"]["headline"] == "No clear change", got["verdict"])


def test_a_check_that_moved_and_a_finding_that_did_are_named_together():
    """The checks that moved, as #920 names them, and then the findings."""
    def waits(ms):
        return entry("main_thread_waits", [steady("worker_pool_#", ms, n=5, step=5.0)])
    got = reading(journey([OTHER, CLEAN], extra=(waits(300),)), journey([OTHER, SLOW], extra=(waits(1100),)))
    v = got["verdict"]
    titles = {c["id"]: c["title"] for c in got["checks"]}
    check("both in the headline", v["headline"] == "No clear change in the run, but one check and one finding moved",
          v["headline"])
    check("the check first, then the finding in a check that did not", v["text"].endswith(
        f"But this check moved, every run of one side past every run of the other: {titles['main_thread_waits']}, "
        "worse: 0.3 s to 1.1 s. " + GREW.replace("But one finding", "And one finding")), v["text"])
    check("each by its key", v["checks_moved"] == ["main_thread_waits"] and len(v["findings_moved"]) == 1, v)


def test_of_the_checks_that_did_not_move_the_one_with_a_finding_comes_first():
    """Frames that came late moved more, added up, and did not hold."""
    def jank(ms):
        return entry("frame_jank", [row("App Deadline Missed", *(ms + 200 * i for i in range(5)))])
    got = reading(journey([OTHER, CLEAN], extra=(jank(2000),)), journey([OTHER, SLOW], extra=(jank(2500),)))
    kinds = [(c["id"], c["movement"]) for c in got["checks"]]
    check("both no change, the block first", kinds[:2] == [("main_thread_block", moves.NO_CHANGE),
                                                          ("frame_jank", moves.NO_CHANGE)], kinds)


def test_late_frames_and_single_moments_are_not_named_however_they_hold():
    """Each sums exceptions, and the late frames are what the verdict judges
    such a window by (`moves._TALLIES`): on one journey, one sitting against
    another, their rows were most of what held past the bar by itself."""
    def side(ms):
        return journey([OTHER], extra=(
            entry("frame_jank", [row("App Deadline Missed, Buffer Stuffing", *(ms + 10 * i for i in range(5)))]),
            entry("main_thread_outlier", [row("animation", *(ms + 10 * i for i in range(5)))])))
    cmp = compare_mod.build(side(600), side(1200), before_path="b", after_path="a")
    held = sorted(r["detector"] for r in cmp["rows"] if r["holds"] is True and r["on_main"])
    check("both hold, on the main thread, by 600 ms", held == ["frame_jank", "main_thread_outlier"], cmp["rows"])
    got = reading(side(600), side(1200))
    check("and neither is named", unnamed(got) and got["verdict"]["headline"] == "No clear change", got["verdict"])


def test_the_page_says_it_in_the_headline_and_on_the_checks_tile():
    before, after = journey([OTHER, CLEAN]), journey([OTHER, SLOW])
    cmp = compare_mod.build(before, after, before_path="before.json", after_path="after.json")
    page = read(compare_page.render(moves.annotate(cmp, before, after)))
    check("the headline", page.one("h1").text == "No clear change in the run, but one finding moved", page.one("h1").text)
    lead = page.one("p", "lead")
    check("the sentence, the name as code", lead.text.endswith(GREW.replace("`", ""))
          and [c.text for c in lead.all("code")] == ["Compose:insertMovableContent"], lead.text)
    check("and the check's tile", "But one finding moved for sure: Compose:insertMovableContent went from 137 ms "
          "to 509 ms" in page.text, page.text)


# --- the table's first part names what the reading names (#1150) --------------------------


def pool(ms):
    """A larger move that holds, summed over a pool of threads: no time the
    scenario spent, so never first (#595)."""
    return entry("uninstrumented_cpu", [
        row("DefaultDispatcher-worker-#", *(ms + 10 * i for i in range(5)), threads=4)])


def first(cmp, n=1):
    return [(r["detector"], r["location"]) for r in cmp["rows"] if r["change"] != "steady"][:n]


def test_in_a_window_of_the_recording_the_row_the_reading_names_leads_the_table():
    """+372 ms, held: under a twentieth of 14.3 s, and named by the reading.
    A pool row that moved further and held went first by size."""
    before, after = journey([OTHER, CLEAN], extra=(pool(1000),)), journey([OTHER, SLOW], extra=(pool(1700),))
    cmp = compare_mod.build(before, after, before_path="b", after_path="a")
    named = [f["location"] for f in reading(before, after)["verdict"]["findings_moved"]]
    check("the reading names the block", named == ["Compose:insertMovableContent"], named)
    check("and the table lists it first, above the pool's larger move",
          first(cmp, 2) == [("main_thread_block", "Compose:insertMovableContent"),
                            ("uninstrumented_cpu", "DefaultDispatcher-worker-#")], cmp["rows"])


def test_a_row_new_in_every_run_of_a_window_of_the_recording_leads_the_table():
    """No range to hold, and named: on one side only, in every run of it."""
    new = row("buildQuestSearchIndex", 400, 405, 412, 420, 430)
    cmp = compare_mod.build(journey([OTHER], extra=(pool(1000),)), journey([OTHER, new], extra=(pool(1700),)),
                            before_path="b", after_path="a")
    check("first, above the pool", first(cmp) == [("main_thread_block", "buildQuestSearchIndex")], cmp["rows"])


def test_late_frames_and_single_moments_do_not_lead_a_window_of_the_recording():
    """They hold, on the main thread, by 600 ms, and the reading leaves them
    out (`moves._TALLIES`): the table's first part does too."""
    def side(ms, block):
        return journey([OTHER, block], extra=(
            entry("frame_jank", [row("App Deadline Missed, Buffer Stuffing", *(ms + 10 * i for i in range(5)))]),
            entry("main_thread_outlier", [row("animation", *(ms + 10 * i for i in range(5)))])))
    cmp = compare_mod.build(side(600, CLEAN), side(1200, SLOW), before_path="b", after_path="a")
    check("the block the reading names first, then the rest by size",
          first(cmp) == [("main_thread_block", "Compose:insertMovableContent")], cmp["rows"])


def test_a_row_the_reading_does_not_name_does_not_lead_a_window_of_the_recording():
    """+110 ms, held, on the main thread: under the bar, so by size, under the pool."""
    small_b = row("Compose:insertMovableContent", 40, 45, 50, 55, 60)
    small_a = row("Compose:insertMovableContent", 150, 155, 160, 165, 170)
    cmp = compare_mod.build(journey([OTHER, small_b], extra=(pool(1000),)),
                            journey([OTHER, small_a], extra=(pool(1700),)), before_path="b", after_path="a")
    check("the pool first, by size", first(cmp) == [("uninstrumented_cpu", "DefaultDispatcher-worker-#")],
          cmp["rows"])


def test_a_window_that_ends_where_the_scenario_does_keeps_its_order():
    """A twentieth of 14.3 s is the bar there, as before: the block's +372 ms
    is under it, and the pool's larger move goes first."""
    closed = {"end_anchor": {"glob": "Screen.loaded", "matches": 1}}
    cmp = compare_mod.build(journey([OTHER, CLEAN], extra=(pool(1000),), window=closed),
                            journey([OTHER, SLOW], extra=(pool(1700),), window=closed),
                            before_path="b", after_path="a")
    check("by size", first(cmp) == [("uninstrumented_cpu", "DefaultDispatcher-worker-#")], cmp["rows"])
