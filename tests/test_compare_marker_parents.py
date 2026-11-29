"""A slice's self time going into a temporary marker placed under it (#584).

A marker directly under a slice is its child, and self time is a slice less
its direct children, so the round that adds the marker reads as the slice
getting cheaper by exactly the marker's time. `analyze` records for each
temporary marker the slices it sat in; `compare` judges those slices on their
total and says where the self time went; a set whose repeats carry the markers
in some runs only is said to be two rounds.
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from echolot import compare as compare_mod  # noqa: E402
from echolot import fixture, moves  # noqa: E402
from echolot import report as report_mod  # noqa: E402
from echolot import render as render_mod  # noqa: E402
from echolot.analyze import analyze_trace  # noqa: E402
from echolot.config import Config  # noqa: E402
from tests.support import check  # noqa: E402
from tests.test_compare import compare, det, report  # noqa: E402
from tests.test_one_sided_names import CONFIG, names  # noqa: E402

PREFIX = "AGENTTMP_"
SLICE = "Compose:recompose"
MARK = "AGENTTMP_recompose_items"


def _row(location: str, self_ms: list[float], total_ms: list[float]) -> dict:
    n = len(self_ms)
    return {"location": location, "runs": f"{n}/{n}", "count": 1,
            "self_ms": sorted(self_ms)[n // 2], "total_ms": sorted(total_ms)[n // 2],
            "spread": {m: {"min": min(v), "max": max(v), "values": v}
                       for m, v in (("self_ms", self_ms), ("total_ms", total_ms))}}


def _plain() -> dict:
    """A 100 ms main-thread slice, no markers."""
    rep = report([det("main_thread_block", [
        _row(SLICE, [100.0, 101.0, 99.0, 100.5, 99.5], [100.0, 101.0, 99.0, 100.5, 99.5])])],
        runs=5)
    rep["markers"] = {"prefix": PREFIX, "globs": [PREFIX + "*"], "rows": [], "absent": []}
    return rep


def _marked() -> dict:
    """The same slice with a temporary marker directly under it taking 90 ms."""
    marker = _row(MARK, [90.0, 90.5, 89.5, 90.2, 89.8], [90.0, 90.5, 89.5, 90.2, 89.8])
    rep = report([det("main_thread_block", [
        _row(SLICE, [10.0, 10.5, 9.5, 10.2, 9.8], [100.0, 101.0, 99.0, 100.5, 99.5]),
        dict(marker)])], runs=5)
    rep["markers"] = {"prefix": PREFIX, "globs": [PREFIX + "*"], "absent": [],
                      "rows": [{**marker, "parents": {SLICE: 90.0}}]}
    return rep


def _slice(cmp: dict) -> dict:
    return next(r for r in cmp["rows"] if r["location"] == SLICE)


def test_analyze_names_the_slice_a_temporary_marker_sits_in(marker_report) -> None:
    rows = {r["location"]: r for r in marker_report["markers"]["rows"]}
    parents = rows["AGENTTMP_insert_preset"].get("parents") or {}
    check("each slice it sat directly in, with its time there",
          parents.get("AGENTTMP_seed_first") == 28.0
          and parents.get("AGENTTMP_seed_again") == 24.0, parents)
    check("and a marker at the top of its thread names none",
          "parents" not in rows["AGENTTMP_seed_first"]
          or "AGENTTMP_seed_first" not in rows["AGENTTMP_seed_first"]["parents"], rows)


def test_a_marker_added_under_a_slice_does_not_make_it_cheaper() -> None:
    cmp = compare(_plain(), _marked(), temp_prefix=PREFIX)
    r = _slice(cmp)
    check("judged on its total, which did not move",
          r["metric"] == "total_ms" and r["change"] == "steady" and not r["holds"], r)
    check("and says where its self time went",
          r["into_markers"] == {"ms": 90.0, "markers": [MARK], "side": "after"}, r)
    text = next(w["text"] for w in cmp["warnings"] if w["id"] == "instrumentation")
    check("the instrumentation warning names it next to the marker",
          f"`{MARK}`" in text and f"`{SLICE}` (90 ms) went into them" in text, text)


def test_markers_taken_out_are_not_work_that_went_away() -> None:
    cmp = compare(_marked(), _plain(), temp_prefix=PREFIX)
    r = _slice(cmp)
    check("the slice is not a regression", r["metric"] == "total_ms"
          and r["change"] == "steady" and r["into_markers"]["side"] == "before", r)
    text = next((w["text"] for w in cmp["warnings"]
                 if w["id"] == "instrumentation-removed"), "")
    check("the gone marker gets a warning, and the slice is named",
          f"`{MARK}`" in text and f"`{SLICE}` (90 ms) came back" in text, cmp["warnings"])


def test_without_markers_the_slice_is_judged_as_before() -> None:
    plain = _plain()
    cheaper = _plain()
    cheaper["detectors"][0]["rows"] = [
        _row(SLICE, [10.0, 10.5, 9.5, 10.2, 9.8], [10.0, 10.5, 9.5, 10.2, 9.8])]
    r = _slice(compare(plain, cheaper, temp_prefix=PREFIX))
    check("by self time, shrank, and it holds",
          r["metric"] == "self_ms" and r["change"] == "shrank" and r["holds"]
          and "into_markers" not in r, r)


def test_the_table_says_which_rows_are_read_by_total() -> None:
    plain = _plain()
    cheaper = _marked()
    # A real change under the marker too: the total grew by 50 ms.
    cheaper["detectors"][0]["rows"][0] = _row(
        SLICE, [10.0, 10.5, 9.5, 10.2, 9.8], [150.0, 151.0, 149.0, 150.5, 149.5])
    text = compare_mod.to_markdown(compare(plain, cheaper, temp_prefix=PREFIX))
    check("the row is marked as read by its total",
          f"{SLICE} *(by total)*" in text and "+50.0" in text, text)


def test_a_set_with_the_marker_in_some_repeats_is_two_rounds() -> None:
    def one(with_marker: bool) -> dict:
        rows = [{"location": MARK, "count": 1, "self_ms": 90.0, "total_ms": 90.0,
                 "max_ms": 90.0, "detail": "main", "parents": {SLICE: 90.0}}] \
            if with_marker else []
        return {"markers": {"prefix": PREFIX, "globs": [PREFIX + "*"], "absent": [],
                            "rows": rows}}
    merged = report_mod._merge_markers([one(True), one(False)], 2)
    check("the merged table says so, with the slice it sits in",
          merged.get("mixed") == [{"location": MARK, "runs": "1/2", "parents": [SLICE]}]
          and merged["rows"][0]["parents"] == {SLICE: 90.0}, merged)
    lines = "\n".join(render_mod._markers_lines(merged))
    check("and report.md warns, naming the marker and the slice",
          "in some repeats and not others" in lines and f"`{MARK}` (1/2)" in lines
          and f"`{SLICE}`" in lines and "two rounds" in lines, lines)
    whole = report_mod._merge_markers([one(True), one(True)], 2)
    check("a marker in every repeat is no warning", "mixed" not in whole, whole)


# --- a slice the markers took all the self time of ---------------------------

LEFT = 0.4
SMALL = "AGENTTMP_set_content"


def _emptied() -> dict:
    """The slice with a marker around all of its own work but 0.4 ms: under
    the floor a report keeps a row at, so only `below` holds it, and a 3 ms
    marker under every floor in the markers table alone."""
    marker = _row(MARK, [100.0 - LEFT] * 5, [100.0 - LEFT] * 5)
    small = _row(SMALL, [3.0] * 5, [3.0] * 5)
    block = det("main_thread_block", [dict(marker)])
    block["below"] = {"floor_ms": report_mod.FLOOR_MS,
                      "rows": [_row(SLICE, [LEFT] * 5, [100.0, 101.0, 99.0, 100.5, 99.5])]}
    rep = report([block], runs=5)
    rep["markers"] = {"prefix": PREFIX, "globs": [PREFIX + "*"], "absent": [],
                      "rows": [{**marker, "parents": {SLICE: 100.0 - LEFT}},
                               {**small, "parents": {"Choreographer#doFrame #": 3.0}}]}
    rep[report_mod.SLICE_NAMES] = names([{SLICE: 100.0, MARK: 99.6, SMALL: 3.0}] * 5)
    return rep


def _bare() -> dict:
    rep = _plain()
    rep[report_mod.SLICE_NAMES] = names([{SLICE: 100.0}] * 5)
    return rep


def test_a_slice_the_markers_left_under_the_floor_is_judged_on_its_total() -> None:
    cmp = compare(_bare(), _emptied(), temp_prefix=PREFIX)
    r = _slice(cmp)
    check("found under the bar, judged on its total, steady: not gone",
          (r["metric"], r["change"], r.get("under_bar"), r["into_markers"]["side"])
          == ("total_ms", "steady", "after", "after"), r)
    check("each side keeps its self time beside the total",
          (r["before"]["self_ms"], r["after"]["self_ms"]) == (100.0, LEFT), r)
    text = next(w["text"] for w in cmp["warnings"] if w["id"] == "instrumentation")
    check("the warning names it with the time the markers took",
          f"`{SLICE}` ({100.0 - LEFT:g} ms) went into them" in text, text)
    back = _slice(compare(_emptied(), _bare(), temp_prefix=PREFIX))
    check("and taken out again, it is no new work",
          (back["change"], back.get("under_bar"), back["into_markers"]["side"])
          == ("steady", "before", "before"), back)


def test_the_plain_sum_counts_its_self_time_once() -> None:
    before, after = _bare(), _emptied()
    reading = moves.read(before, after, compare(before, after, temp_prefix=PREFIX))
    block = next(c for c in reading["checks"] if c["id"] == "main_thread_block")
    check("its 0.4 ms beside the marker's 99.6, not its total of 100 again",
          (block["before"]["ms"], block["after"]["ms"]) == (100.0, 100.0), block)
    check("and no finding of it went away", block["findings"]["gone"] == 0, block)


def test_a_marker_under_every_floor_is_a_marker() -> None:
    cmp = compare(_bare(), _emptied(), temp_prefix=PREFIX)
    text = next(w["text"] for w in cmp["warnings"] if w["id"] == "instrumentation")
    check("the warning lists the 3 ms marker beside the large one",
          f"`{MARK}`" in text and f"`{SMALL}`" in text, text)
    check("and no marker is a name only one side has",
          [r["name"] for r in cmp["names"]["after"]] == [], cmp["names"])
    removed = compare(_emptied(), _bare(), temp_prefix=PREFIX)
    gone = next(w["text"] for w in removed["warnings"] if w["id"] == "instrumentation-removed")
    check("both ways round", f"`{SMALL}`" in gone
          and [r["name"] for r in removed["names"]["before"]] == [], removed["names"])


def test_without_the_prefix_a_name_on_one_side_is_listed_as_before() -> None:
    cmp = compare(_bare(), _emptied())
    check("no prefix, no markers: the 3 ms name is listed, the large one is a new row",
          [r["name"] for r in cmp["names"]["after"]] == [SMALL], cmp["names"])


# --- from traces -------------------------------------------------------------

def _starts(tmp_path: Path, tag: str, **kwargs) -> dict:
    """Three starts of `fixture.blind_main`, merged the way `analyze` merges them."""
    reports = []
    for run in range(3):
        path = tmp_path / f"{tag}-{run}.perfetto-trace"
        path.write_bytes(fixture.blind_main(0, run=run, **kwargs))
        reports.append(analyze_trace(path, Config(CONFIG)))
    return report_mod.aggregate(reports)


def test_analyze_keeps_the_slice_a_marker_sits_in_under_the_floor(tmp_path: Path) -> None:
    window = fixture.WINDOW_HASHES[0]
    plain = _starts(tmp_path, "plain", window=window)
    marked = _starts(tmp_path, "marked", window=window, marked=True)
    block = next(d for d in marked["detectors"] if d["id"] == "main_thread_block")
    kept = [(r["self_ms"], r["total_ms"]) for r in block["below"]["rows"]
            if r["location"] == "activityStart"]
    check("activityStart, 0.4 ms of self time, is in `below`",
          kept == [(fixture.START_LEFT_MS, 200.0)], block["below"])
    parents = {r["location"]: r.get("parents") for r in marked["markers"]["rows"]}
    check("a marker in a frame sits in the frame's folded name",
          parents[fixture.MARK_SMALL] == {"Choreographer#doFrame #": 3.0}, parents)
    cmp = compare(plain, marked, temp_prefix=PREFIX)
    r = _slice_named(cmp, "activityStart")
    check("compare judges it on its total, steady",
          (r["metric"], r["change"], r.get("under_bar")) == ("total_ms", "steady", "after"), r)
    frame = _slice_named(cmp, "Choreographer#doFrame #")
    check("and the frame the small marker sits in too",
          frame["into_markers"] == {"ms": 3.0, "markers": [fixture.MARK_SMALL], "side": "after"},
          frame)
    check("no marker is a name on one side only", cmp["names"]["after"] == [], cmp["names"])


def _slice_named(cmp: dict, location: str) -> dict:
    return next(r for r in cmp["rows"] if r["location"] == location)
