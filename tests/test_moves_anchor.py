#!/usr/bin/env python3
"""The plain verdict of two reports whose window's anchor changed (#1443).

`compare` keeps such a pair comparable row by row, and its config warning
names the anchors (#534). The plain verdict above the rows is what a person
reads first: a window that moved because its end moved is not "Slower by
0.2 s", so it is not compared and the headline names the anchor. Two
equivalent anchors, whose windows did not move, keep the verdict they had.
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from echolot import compare as compare_mod  # noqa: E402
from echolot import moves  # noqa: E402
from tests.support import check  # noqa: E402
from tests.test_moves import CLEAN, PLANTED, entry, report, steady  # noqa: E402

DO_FRAME = "Choreographer#doFrame*"
TRAVERSAL = "traversal"


def _side(launches, end, sha, start="bindApplication"):
    rep = report([entry("main_thread_block", [steady("inflate", 60, n=len(launches))])], launches=launches)
    rep["window"]["values"] = [float(v) for v in launches]
    rep["window"]["start_anchor"] = {"glob": start, "matches": 1}
    if end is not None:
        rep["window"]["end_anchor"] = {"glob": end, "matches": 1}
    rep["config"] = {"sha": sha, "path": "/p/echolot.yml", "defaults": False}
    return rep


def _read(before, after):
    cmp = compare_mod.build(before, after, before_path="before.json", after_path="after.json")
    return cmp, moves.read(before, after, cmp)


def _unlike(got):
    return next(n for n in got["notes"] if n["id"] == "unlike")


SHORT = (149.0, 150.0, 151.0, 152.0, 153.0)
LONG = (355.0, 356.0, 357.0, 358.0, 359.0)


def test_a_window_whose_end_anchor_changed_is_not_called_worse():
    """The same recordings analysed with the end on `Choreographer#doFrame*`
    and on `traversal`: 151 ms and 357 ms, which read "Slower by 0.2 s …
    137% more" with `movement: worse`."""
    cmp, got = _read(_side(SHORT, DO_FRAME, "aaaa"), _side(LONG, TRAVERSAL, "bbbb"))
    v = got["verdict"]
    check("not compared, and the headline names the end anchor",
          (v["movement"], v["headline"])
          == (moves.NOT_COMPARED, f"The window changed: end anchor {DO_FRAME} → {TRAVERSAL}"), v)
    check("the sentence gives both times and both globs, and what to do",
          v["text"].startswith("The launch took 0.2 s before and 0.4 s after, 136% more. The window is not "
                               f"the same on the two sides: end anchor `{DO_FRAME}` → `{TRAVERSAL}`")
          and "may be the anchor's and not the app's" in v["text"]
          and "with the new anchor on both sides" in v["text"], v["text"])
    check("both times stay in the verdict", (v["before_ms"], v["after_ms"]) == (151.0, 357.0), v)
    check("the note names the anchor, not only the config",
          f"the config changed the window's end anchor `{DO_FRAME}` → `{TRAVERSAL}`" in _unlike(got)["text"],
          _unlike(got))
    check("the comparison itself stays as #534 left it: comparable, its window holds",
          cmp["comparable"] is True and cmp["window"]["holds"] is True, cmp["window"])
    check("and a terminal says it too", moves.render(got).startswith("NOT COMPARED "), moves.render(got))


def test_a_move_short_of_a_change_across_a_changed_anchor_is_not_named_either():
    """Slower and faster name a move that holds and is not called a change:
    across a changed anchor that move is the anchor's as much as a larger
    one."""
    _, got = _read(_side(CLEAN, "a", "aaaa"), _side(PLANTED, "b", "bbbb"))
    _, one = _read(_side(CLEAN, "a", "aaaa"), _side(PLANTED, "a", "bbbb"))
    check("with one anchor it is slower", one["verdict"]["movement"] == moves.SLOWER, one["verdict"])
    check("with two it is not compared",
          (got["verdict"]["movement"], got["verdict"]["headline"])
          == (moves.NOT_COMPARED, "The window changed: end anchor a → b"), got["verdict"])


def test_two_equivalent_anchors_keep_their_verdict():
    """#534's pair: `list_shown_mark` and `list_shown`, windows 0.5 ms apart.
    The window did not move, so the verdict and its note are what they were."""
    launches = (2000.0, 2010.0, 2020.0, 2030.0, 2040.0)
    moved = (2000.5, 2010.5, 2020.5, 2030.5, 2040.5)
    _, got = _read(_side(launches, "list_shown_mark", "aaaa"), _side(moved, "list_shown", "bbbb"))
    _, same = _read(_side(launches, "list_shown", "aaaa"), _side(moved, "list_shown", "bbbb"))
    check("no clear change, as with one anchor on both sides",
          got["verdict"] == same["verdict"] and got["verdict"]["headline"] == "No clear change", got["verdict"])
    check("and the note says the config changed, in the words it had",
          _unlike(got) == _unlike(same) and "the config changed." in _unlike(got)["text"], _unlike(got))


def test_the_same_anchors_with_a_changed_config_keep_the_verdict():
    """A threshold changed and the anchors did not: the window is the same
    stretch, so its move is the app's, with the config's note beside it."""
    _, got = _read(_side(SHORT, DO_FRAME, "aaaa"), _side(LONG, DO_FRAME, "bbbb"))
    check("worse, as ever", got["verdict"]["movement"] == moves.WORSE, got["verdict"])
    check("with the config note", "the config changed." in _unlike(got)["text"], _unlike(got))


def test_a_start_anchor_and_an_end_anchor_dropped_are_both_named():
    _, got = _read(_side(SHORT, DO_FRAME, "aaaa", start="bindApplication"),
                   _side(LONG, DO_FRAME, "bbbb", start="activityStart"))
    check("the start anchor", got["verdict"]["headline"]
          == "The window changed: start anchor bindApplication → activityStart", got["verdict"])
    both = compare_mod.anchors_moved({"window": {"start_anchor": {"glob": "a"}, "end_anchor": {"glob": "b"}}},
                                     {"window": {"start_anchor": {"glob": "c"}}})
    check("one moved, one dropped", both == ["start anchor `a` → `c`", "end anchor `b` dropped"], both)
    added = compare_mod.anchors_moved({"window": {}}, {"window": {"end_anchor": {"glob": "b"}}}, quote="")
    check("one added, with no quotes for a heading", added == ["end anchor b added"], added)
