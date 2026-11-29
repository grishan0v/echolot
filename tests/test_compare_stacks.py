#!/usr/bin/env python3
"""`compare` sets the sampled stacks of two sides against each other, function
by function (#1065).

A blind spot that grew says which thread; its samples say what the thread ran.
`analyze` keeps each function's share of a row's stacks, self and inclusive,
one value a run (`stacks.functions`), a set puts its runs side by side
(`stacks.merge_functions`), and `compare` lists under a row that moved the
functions whose share moved, judged as a row is. The selftest runs the whole
path over sampled fixture traces; these are the pieces one at a time.
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from echolot import compare as compare_mod  # noqa: E402
from echolot import stacks as stacks_mod  # noqa: E402
from echolot.stacks import Frame  # noqa: E402
from tests.support import check  # noqa: E402

APP = "/data/app/~~x==/com.example.app-y==/oat/arm64/base.odex"


def chain(*methods: str) -> list[Frame]:
    """A stack, leaf first, of the app's methods."""
    return [Frame(m, APP) for m in methods]


def block(kind_values: dict[str, dict[str, list[float | None]]],
          under: dict[str, list[float]] | None = None, stacks: list[int] | None = None) -> dict:
    """A side's `functions`, written out by hand."""
    runs = len(next(iter(next(iter(kind_values.values())).values())))
    out = {"runs": runs, "stacks": stacks or [40] * runs,
           "under_pct": under or {"self": [0.0] * runs, "inclusive": [0.0] * runs}}
    for kind in ("self", "inclusive"):
        out[kind] = [{"frame": f, "values": v} for f, v in (kind_values.get(kind) or {}).items()]
    return out


def test_shares_are_of_the_stacks_self_on_top_and_inclusive_once_a_stack():
    # A recursive parser is on its stack twice and counts once there; the
    # two samples without a stack name nothing and are no part of a share.
    parse, load, save = (f"com.example.app.Store.{m}" for m in ("parse", "load", "save"))
    stacks = {1: chain(parse, parse, load), 2: chain(save, load)}
    fx = stacks_mod.functions([1, 1, 2, None, None, 2, 1, 1], stacks)
    check("one run, six stacks", (fx["runs"], fx["stacks"]) == (1, [6]), fx)
    check("self: what ran on top",
          [(e["frame"], e["values"]) for e in fx["self"]]
          == [(parse, [66.7]), (save, [33.3])], fx["self"])
    check("inclusive: anywhere, once a stack",
          [(e["frame"], e["values"]) for e in fx["inclusive"]]
          == [(load, [100.0]), (parse, [66.7]), (save, [33.3])], fx["inclusive"])
    check("no stack at all is no block", stacks_mod.functions([None, None], stacks) is None)


def test_a_list_stops_at_top_and_a_tie_at_the_cut_goes_whole(monkeypatch):
    monkeypatch.setattr(stacks_mod, "TOP", 3)
    listed, left = stacks_mod._listed({"a": 40.0, "b": 20.0, "c": 10.0, "d": 10.0, "e": 0.5})
    check("the two above the tie", [f for f, _ in listed] == ["a", "b"], listed)
    check("the bound is the tie's share", left == 10.0, left)
    listed, left = stacks_mod._listed({"a": 40.0, "b": 20.0, "e": 0.5})
    check("under LISTED_PCT is left out, and is the bound",
          ([f for f, _ in listed], left) == (["a", "b"], 0.5), (listed, left))


def test_a_set_puts_runs_side_by_side_and_a_run_that_left_one_out_says_the_most_it_had():
    one = block({"self": {"Store.save": [30.0], "Store.load": [8.0]}, "inclusive": {}},
                under={"self": [0.4], "inclusive": [0.0]})
    two = block({"self": {"Store.save": [50.0]}, "inclusive": {}},
                under={"self": [0.9], "inclusive": [0.0]})
    merged = stacks_mod.merge_functions([one, None, two])
    check("two runs had stacks", (merged["runs"], merged["stacks"]) == (2, [40, 40]), merged)
    check("a value a run, None where it was not listed",
          [(e["frame"], e["values"]) for e in merged["self"]]
          == [("Store.save", [30.0, 50.0]), ("Store.load", [8.0, None])], merged["self"])
    check("the bounds side by side", merged["under_pct"]["self"] == [0.4, 0.9], merged)
    check("filled at the bound",
          stacks_mod.filled([8.0, None], merged["under_pct"]["self"]) == [8.0, 0.9])


def test_a_function_the_merge_leaves_out_raises_the_bound_where_it_was(monkeypatch):
    monkeypatch.setattr(stacks_mod, "TOP", 2)
    one = block({"self": {"a": [50.0], "b": [30.0], "c": [12.0]}, "inclusive": {}})
    two = block({"self": {"a": [60.0], "b": [20.0]}, "inclusive": {}},
                under={"self": [3.0], "inclusive": [0.0]})
    merged = stacks_mod.merge_functions([one, two])
    check("the two largest stay", [e["frame"] for e in merged["self"]] == ["a", "b"], merged)
    check("c's 12% in the first run is that run's bound now",
          merged["under_pct"]["self"] == [12.0, 3.0], merged["under_pct"])


def test_moved_functions_are_judged_as_rows_are():
    before = block({"self": {"Store.save": [10.0, 12.0, 11.0, 9.0, 10.0],
                             "Store.load": [50.0, 52.0, 48.0, 51.0, 49.0]},
                    "inclusive": {"Store.load": [60.0, 61.0, 59.0, 62.0, 58.0]}})
    after = block({"self": {"Store.save": [31.0, 30.0, 33.0, 29.0, 32.0],
                            "Store.load": [47.0, 50.0, 52.0, 46.0, 49.0],
                            "Store.compact": [6.0, 7.0, 8.0, 6.0, 7.0]},
                   "inclusive": {"Store.load": [61.0, 60.0, 62.0, 59.0, 60.0]}})
    fx = compare_mod._functions_moved(before, after)
    got = {(f["kind"], f["frame"]): f for f in fx["moved"]}
    check("a move under the floor is not listed",
          set(got) == {("self", "Store.save"), ("self", "Store.compact")}, sorted(got))
    save = got[("self", "Store.save")]
    check("grew past the floor, and holds",
          (save["change"], save["delta_pp"], save["holds"]) == ("grew", 21.0, True), save)
    compact = got[("self", "Store.compact")]
    check("absent from every run before, under 1%: new",
          (compact["change"], compact["before"]["listed"], compact["before"]["pct"])
          == ("appeared", "0/5", 0.0), compact)
    check("a range in points, against the floor",
          compact["shift"]["floor_pp"] == compare_mod.FUNCTION_FLOOR_PP, compact["shift"])


def test_a_function_left_out_above_the_listing_floor_is_not_new():
    # Before, a list cut at TOP left out everything under 9%: a function the
    # after side lists at 20% had at most 9% there, and grew from under it.
    before = block({"self": {"Store.save": [40.0] * 4}, "inclusive": {}},
                   under={"self": [9.0] * 4, "inclusive": [0.0] * 4})
    after = block({"self": {"Store.save": [40.0] * 4, "Store.compact": [20.0] * 4},
                   "inclusive": {}})
    f = compare_mod._functions_moved(before, after)["moved"][0]
    check("grew, from its bound", (f["frame"], f["change"], f["before"]["pct"], f["delta_pp"])
          == ("Store.compact", "grew", 9.0, 11.0), f)
    check("said as under the bound", compare_mod._share_text(f["before"]) == "<9%",
          compare_mod._share_text(f["before"]))


def test_a_lambda_numbered_anew_pairs_by_family():
    before = block({"self": {"com.example.Store$save$1.invokeSuspend": [10.0] * 4},
                    "inclusive": {}})
    after = block({"self": {"com.example.Store$save$2.invokeSuspend": [30.0] * 4},
                   "inclusive": {}})
    f = compare_mod._functions_moved(before, after)["moved"][0]
    check("one function that grew, by family",
          (f["change"], f["matched_by"], f["frame_after"])
          == ("grew", "family", "com.example.Store$save$2.invokeSuspend"), f)


def test_one_run_a_side_lists_the_move_with_no_verdict():
    fx = compare_mod._functions_moved(block({"self": {"a": [10.0]}, "inclusive": {}}),
                                      block({"self": {"a": [40.0]}, "inclusive": {}}))
    f = fx["moved"][0]
    check("listed, unjudged", (f["delta_pp"], f["shift"], f["holds"]) == (30.0, None, None), f)
    check("the line has no verdict",
          compare_mod._function_line(f) == "`a` (self) 10% → 40%, +30.0 points", f)


def sampling(started: bool = True, minified: int = 0) -> dict:
    return {"environment": {"sampling": {"started": started, "hz": 100,
                                         "names": {"methods": 8, "minified": minified}}}}


def test_stacks_are_compared_only_where_both_sides_sampled_and_named_their_methods():
    check("both", compare_mod._stacks_compared(sampling(), sampling())["compared"])
    one = compare_mod._stacks_compared(sampling(), sampling(started=False))
    check("one side", (one["compared"], one["reason"])
          == (False, "the sampler ran on the before side only"), one)
    check("neither", compare_mod._stacks_compared({}, {})["reason"] == "no sampler ran")
    named = compare_mod._stacks_compared(sampling(minified=3), sampling())
    check("R8's names on one side", not named["compared"]
          and named["warning"]["id"] == "stacks-minified"
          and "3 of 8 on the before side" in named["warning"]["text"], named)


def test_the_markdown_shows_five_lines_a_row_and_says_how_many_more():
    moved = [{"frame": f"com.example.F{i}.run", "kind": "self", "change": "grew",
              "before": {"pct": 1.0, "values": [1.0] * 4, "listed": "4/4"},
              "after": {"pct": 20.0 + i, "values": [20.0 + i] * 4, "listed": "4/4"},
              "delta_pp": 19.0 + i, "shift": None, "holds": None} for i in range(7)]
    cmp = {"window": {}, "stacks": {"floor_pp": 5.0},
           "rows": [{"location": "pool", "detector": "uninstrumented_cpu",
                     "functions": {"stacks": {"before": [30, 34], "after": [41]},
                                   "moved": moved}}]}
    lines = compare_mod._inside_lines(cmp)
    check("a header with the stacks a run",
          "**`pool` · uninstrumented_cpu** · stacks a run 30–34 before, 41 after" in lines, lines)
    check("five, then the rest counted",
          sum(1 for line in lines if line.startswith("- `F")) == 5
          and "- and 2 more in comparison.json" in lines, lines)
    quiet = {**cmp, "rows": [{**cmp["rows"][0], "functions": {
        "stacks": {"before": [30], "after": [30]}, "moved": []}}]}
    check("a row whose stacks moved evenly says so",
          "- no function's share moved by more than 5 points" in compare_mod._inside_lines(quiet))
