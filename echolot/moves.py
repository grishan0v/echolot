"""A comparison in plain words, for someone who has just changed their code.

`comparison.md` is a table for an agent and a terminal: the rows that grew,
shrank, appeared and vanished, with a Holds column. A person who pressed
"Check again" wants three answers in words, and a model writes none of them:
the same two reports give the same words every time.

  - a verdict by the scenario's window: better, worse, or no clear change, in
    a sentence with the two times and how many launches a side; slower or
    faster when the window's move holds and is not called a change
    (`HELD_SHARE`). A launch that runs past its first frame, to the app's
    `reportFullyDrawn`, is read to that first frame as well, by the same
    rule, and the verdict is the line that moved (`_first_frame`). A window
    that runs to the end of the recording is as long as the recording, and
    is judged by the share of frames the app made late (`FRAMES_FLOOR`);
    under no clear change it names the findings that moved for sure inside
    checks that did not (`ROW_MS`);
  - notes under it, when they apply: whether the time limit is met
    (`scenario.budget_ms`), that the repeats are too few to say which single
    changes hold, and that the two sides were not recorded alike. The last
    two are `compare`'s own warnings, said for a person;
  - one item per check with which way it moved, and a sentence of what
    changed, in the words the report's plain reading has for that check.

A movement is not a level. On a report a colour says how much attention a
check needs (`attention`: needs_attention, worth_a_look, fine, not_checked).
Here it says which way a check moved (`movement`):

  better       what it found, added up, is clearly less
  worse        clearly more
  gone         it found something before and finds nothing now
  new          it found nothing before and finds something now
  no_change    it found something on a side, and no move can be called
  fine_both    it looked both times and found nothing
  not_checked  it could not look on one side or on both
  not_compared it looked both times, but not by one measure: its thresholds
               changed, the tool that read it did, or both sides are the
               same recordings, so whatever moved is not the app's (#713);
               or the app was compiled differently, so whatever moved may
               be the compile's (#808); the verdict also when the window's
               anchor changed and it moved by as much as one it names, so
               the move may be the anchor's (#1443)

and two that only the verdict has:

  slower       the window's move, or its first frame's, holds past a
  faster       twentieth of it and is not called a change: under a fifth,
               or single launches overlap

The two words are kept apart in the keys: a check's item carries `movement`,
and what each report said of it stays under `before` and `after` as
`attention`.

A check is judged by the sum of its rows, not by its largest one. A fix can
merge five rows under one section: the largest row grows while the check as a
whole shrinks, and judged by its largest row the fix reads as a regression.
The sum is of a typical launch: each row's median over every launch of that
side, a launch without the row counted as nothing, so a row seen in one
launch of three adds nothing. A check with rows on the main thread and on
others is judged by the main thread's alone when those moved and the sum did
not move their way (`_threads`).

When a move is called, and what that rule was measured on, is by `SHARE`,
`LAUNCH_SHARE` and `LEAST_RUNS` below; when a move that is not called one
is still named, by `HELD_SHARE`; when a finding inside a check that did not
move is, by `ROW_MS`.

`read` is the reading of two reports and the comparison built from them.
`annotate` puts it into the comparison under `plain`. `render` is the same
for a terminal: `echolot compare --plain`.
"""

from __future__ import annotations

import re
import shutil
import textwrap
from statistics import median
from typing import Any

from . import compare, plain, stats
from . import launch as launch_mod
from .merge import metric_of
from .files import runs as _runs
from .plain import with_reading as _read
from .words import Figure, Said, joined, said_data
from .words import counted as _counted
from .words import counted_in_words as _in_words

BETTER, WORSE, NO_CHANGE, GONE, NEW, FINE_BOTH, NOT_CHECKED = (
    "better", "worse", "no_change", "gone", "new", "fine_both", "not_checked")
# The verdict's own fourth answer: two reports that are not of one thing. A
# check's too: one not measured alike on the two sides.
NOT_COMPARED = "not_compared"
# The verdict's alone: a window whose move holds and is not called a change
# (`HELD_SHARE`). No check is ever said to have one.
SLOWER, FASTER = "slower", "faster"
MOVEMENTS = (WORSE, NEW, BETTER, GONE, NO_CHANGE, FINE_BOTH, NOT_CHECKED, NOT_COMPARED, SLOWER, FASTER)

# When a move is called. The same three conditions for the window and for a
# check's sum:
#
#   - at least three launches a side;
#   - the two differ by a fifth of the larger one or more (and a check's sum
#     also by a twentieth of the launch, so that 30 ms in a two-second launch
#     is not news);
#   - the launches agree. For the window: more than half of the faster side's
#     launches beat the fastest launch of the slower side. For a check: the
#     most its sum can have been in any launch of the lower side is under the
#     least it can have been in any launch of the higher side.
#
# Measured on 190 recordings of one app on one phone, each analysed on its
# own and merged the way `analyze` merges repeats, under two configs (anchors
# with calibrated thresholds; a launch window with the shipped ones). Pairs of
# sets with nothing changed between them, three to seven launches a side:
#
#                        pairs   the verdict moved   a check moved
#   one session          1,300   0                   0.1 to 0.2% of checks
#   one day, sessions      139   0                   0.2 to 0.4%
#   two days                40   0                   0.7 to 0.8%
#
# "Of checks" counts the checks that found something on either side; at least
# one of them read as moved in 1% of the pairs of one session, 1 to 3% of one
# day and 5% of two days. A real fix (2.1 s to 1.4 s) reads as better, and the
# three checks it emptied or halved read as gone or better.
#
# Why a fifth: the same build recorded on two days differed by up to 18% with
# every launch of one day slower than every launch of the other, so 10%
# (`compare`'s floor for a row) called it a change in half of those pairs and
# 15% in a third. Why not the floor alone: on a check's sum it called a move
# in a quarter of the checks of an unchanged app; three of them wait for
# things outside the app and swing by half between launches. Why three: with
# one launch a side one slow launch in fourteen was enough to read as a
# change in a tenth of the pairs, whatever the floor. All of it is one app on
# one phone, and the first thing to check on another.
SHARE = 0.20
LAUNCH_SHARE = 0.05
LEAST_RUNS = 3

# A move of the window that is not called a change is still named, slower
# or faster, when its range holds past a twentieth of the larger window:
# the bar a check's sum already has to clear to be news. 150 ms planted in
# a browser's `Application.onCreate` moved its 1.16 s cold start by 158 ms,
# 14%, every one of 10 launches after slower than every one of 15 before,
# the range +140 to +182 ms; the verdict said "No clear change … a change
# under 20% is not counted" over a table that said the move held (#1076).
#
# Holds alone is not the bar. The window is held against zero (`compare`
# says why), so about one pair in twenty of an unchanged app holds it, and
# the same build's next set of ten held too: -37 ms, -59 to -9 ms. The 25
# cold starts of that one build, split at random 1,500 times at each size,
# as they are and with every launch after made longer:
#
#                               15 v 10   7 v 8   5 v 5   4 v 4
#   as they are: held             4.5%     4.1%    3.5%    3.1%
#                named            0        0       0       0
#   8% longer:   named           53%      29%     18%     13%
#   10% longer:  named           98%      73%     45%     35%
#   14% longer:  named          100%     100%     83%     69%
#
# Asking instead for every launch past every launch of the other side named
# fewer moves the more launches a side had: 61% of the 14% at 15 against
# 10, 95% at 4 against 4. The fifth stays what a change is: such a move is
# named with the reason it is not one, the share the same build moved by
# between two days (`TWO_DAYS`, measured with `SHARE`).
HELD_SHARE = LAUNCH_SHARE
TWO_DAYS = 0.18

# A launch window that closes on the app's `reportFullyDrawn` runs past the
# first frame, and the work after that frame can hide a move before it. A
# browser app called it about 1.3 s after its first frame; a library's
# `onCreate` that joined, on the main thread, a worker sleeping 500 ms made
# the main thread wait 534 ms more, and the platform's startup, from the
# intent to the first frame, moved +498 ms, every launch of 19 after later
# than every launch of 19 before, the range +406 to +548 ms. The window
# moved +165 ms, 4%: the time from the first frame to `reportFullyDrawn`
# went from 1.58 s to 1.25 s, the work it waits for having run on beside the
# wait. Its range, +81 to +350 ms, stopped short of a twentieth, and the
# verdict read "No clear change"; so did the revert, the startup -396 ms,
# -481 to -324 ms (#1174).
#
# So such a launch is read twice by the window's rule: as a whole, and to
# its first frame as `compare` already tests it (#532). The line that moved
# is the verdict, a change before a move short of one, the whole launch
# where the two read alike; two lines that moved opposite ways are not
# called a change, as late frames against the window are not. The same
# build, 19 cold starts and 20 more recorded 25 minutes later (the revert),
# drawn at random 1,500 times at each size, and how often each line read as
# moved, better, worse, slower or faster:
#
#                                            15 v 10   7 v 8   5 v 5   4 v 4
#   one build, split at random   the window     0        0       0      0.1%
#                                the startup    0        0       0      0
#   one sitting against the other the window    0        0.1%    0.3%   0.3%
#                                the startup    0        0       0      0
#   the wait against the build   the window     0        0.3%    0.1%   0.1%
#                                the startup  100%     100%     99.6%   88%
#   the revert against the wait  the window     0        0       0      0
#                                the startup  100%      99%     72%     57%
#
# Five cold starts a side of the same three builds, recorded on another day,
# read alike: the wait slower to the first frame by 504 ms and the window
# no clear change; the revert, and two sets of one build, no clear change on
# both lines. A launch that closes on its first frame is one line twice, and
# a window cut by anchors is the scenario's own measure, where the startup
# may lie partly outside it: neither is read twice.

# A window that runs to the end of the recording is as long as the recording,
# and a scripted scroll or drag is recorded for a fixed time: five pairs of
# sets of one drag, a build that recomposed a list on every move of a panel
# against the build before it and the fix after it, all read "No clear
# change. The run took 14.9 s before and 14.9 s after", the window 8.6 ms
# apart at most (#586). What moved was the share of frames the app itself
# made late, 3% of them in the good build, 21% in the bad one and 10% after
# the fix. So such a window is judged by that share, run by run, with the
# window's own rule: a fifth of the larger share, and the better side's
# typical run under the worse side's best one. And by at least one frame in
# a hundred, so that 0.4% against 0.6% of the frames, a fifth apart and three
# frames in seven hundred, is not news.
FRAMES_FLOOR = 0.01

# A window that runs to the end of the recording cannot move, and a check's
# sum over it carries seconds of other work. A 400 ms block planted in the
# first composition of one screen of a journey grew that screen's row,
# `Compose:insertMovableContent`, from 137 to 509 ms, a move that held
# (+173 to +560 ms), while the check it is in went from 3.5 s to 3.9 s,
# under a fifth, and the share of late frames from 24% to 22%. The
# regression and its fix both read "No clear change" (#1122). A twentieth of
# such a window, the bar a move clears to be news in a launch
# (`LAUNCH_SHARE`, `HELD_SHARE`, `compare`'s order), is a twentieth of the
# recording: 713 ms of 14.3 s, more than any one screen takes.
#
# So there, under a verdict of no clear change, the reading names the
# findings that moved for sure in checks that did not (`_for_sure`): a row
# of the main thread's own time whose move holds and is `ROW_MS` or more by
# the medians, as `compare`'s order reads news, or one on one side only, in
# every run of it and `ROW_MS` or more in each. The bar is the time a row of
# the main thread needs to need attention on a report (`plain.FLOOR_MS`):
# time a person sees, whatever the recording's length.
#
# Not the rows of `_TALLIES`. Each sums exceptions, the frames that came
# late or the occurrences far longer than their name's median, and a run
# with one more of them moves the row by a whole one; the late frames are
# what the verdict itself judges such a window by. Fifteen runs of that
# journey on one build, in three sittings within an hour, and ten of the
# slow build in two, split at random 200 times at each size from four to
# eight a side: with those rows a finding was named in 31 of 1,000 splits,
# late frames and single moments of one sitting against another; without
# them in 3. The planted block was named in all 800 comparisons of four and
# five runs of the slow build against as many of the other, both ways, and
# in none at three a side, where no row holds.
ROW_MS = plain.FLOOR_MS
_TALLIES = frozenset({"frame_jank", "main_thread_outlier"})

# `compare`'s warnings that say the two sides were recorded or read under
# different conditions, each as a person would say it. A time can move for
# any of these alone, so the reading names them beside the verdict.
_UNLIKE = {
    "anchor-before": "the scenario's start or end was not found in the recordings before",
    "anchor-after": "the scenario's start or end was not found in the recordings after",
    "config": "the config changed",
    "defaults": "one side was read with the built-in thresholds and the other with the config's",
    "thresholds": "the checks' thresholds differ",
    "detectors": "not the same checks ran",
    "environment": "the phone's speed differed or could not be checked",
    "environment-thermal": "the phone ran hot during one of them",
    "environment-load": "other apps kept the phone busy during one of them",
    "environment-cores": "the app ran on other kinds of core",
    "sampling": "stack sampling was not on the same way",
    "compose_names": "composable names were recorded on one side only",
    "compile": "the app was compiled differently",
    "environment-thermal-one-side": "the phone slowed down from heat on one side, and the "
                                    "other side's heat was not recorded",
    "recording": "the two sides were not recorded the same way",
    "recording-mixed": "one side's recordings were not all made the same way",
    "recording-unknown": "how one side was recorded is not known",
    "version": "different versions of echolot read them",
    "detector-changed": "some checks read the recordings differently on the two sides",
    "trace-processor": "different builds of trace_processor read them",
}


# ---------------------------------------------------------------------------
# reading the two reports


def _number(value: Any) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    return float(value)


def _launches(row: dict[str, Any], runs: int) -> list[float]:
    """What one row measured in each launch of its side: its value where it
    was found, nothing where it was not."""
    metric = metric_of(row)
    value = _number(row.get(metric)) or 0.0
    try:
        k, n = (int(x) for x in str(row["runs"]).split("/"))
    except (KeyError, ValueError):
        k = n = runs
    k, n = max(0, min(k, n)), max(n, 1)
    kept = [v for v in ((row.get("spread") or {}).get(metric) or {}).get("values") or []
            if _number(v) is not None]
    found = [float(v) for v in kept][:k] if kept else [value] * k
    found += [value] * (k - len(found))
    return found + [0.0] * (n - k)


def _size(rows: list[dict[str, Any]], runs: int) -> tuple[float, float, float]:
    """A check's findings added up, for a typical launch, and the least and
    the most any one launch can have had."""
    size = low = high = 0.0
    for row in rows:
        values = _launches(row, runs)
        size += median(values)
        low += min(values)
        high += max(values)
    return round(size, 2), round(low, 2), round(high, 2)


def _side(det: dict[str, Any] | None, runs: int,
          under: list[dict[str, Any]] | None = None) -> dict[str, Any]:
    """One side of a check: what that report said of it. `blind` is a side
    that says nothing about the check: it did not run there, could not read
    what it needs, failed, or the report is too old to say. `under` is what
    `compare` found of it under the bar on this side (`_under`): it adds to
    the sum, and is no finding."""
    if det is None:
        return {"attention": plain.NOT_CHECKED, "ms": None, "findings": 0, "found": None,
                "reason": "It did not run on this side.", "blind": True}
    rows = det.get("rows") or []
    words = det.get("plain") or {}
    # With rows from some of its repeats `compare` still leaves a check out
    # when the others could not read what it needs.
    partly = det.get("checked") is False and not det.get("error")
    out: dict[str, Any] = {"attention": det.get("attention"), "ms": None, "findings": len(rows),
                           "found": words.get("found"),
                           "reason": words.get("reason") or (det.get("reason") if partly else None),
                           "blind": det.get("attention") == plain.NOT_CHECKED or partly}
    if isinstance(out["found"], Said):
        # Its messages, which `comparison.json` keeps beside its English: a
        # page drawn from the file says it in its language (`said_from`).
        out["found_said"] = said_data(out["found"])
    if rows or under:
        out["ms"], out["low_ms"], out["high_ms"] = _size([*rows, *(under or [])], runs)
    return out


def _under(rows: list[dict[str, Any]], side: str) -> list[dict[str, Any]]:
    """The rows `compare` found under the bar on one side (#715), as rows of
    that side's report: a time a launch, in the launches it was found in.
    86 calls of 83 ms together after a fix are 83 ms of the check's sum,
    where leaving them out counted the whole 111 ms before as saved.

    A row judged on its total because markers took its self time
    (`into_markers`) adds its self time, as the report's own rows do: the
    markers' rows hold the rest, and its total would count that twice."""
    out = []
    for r in rows:
        face = r.get(side)
        if r.get("under_bar") != side or not isinstance(face, dict):
            continue
        metric = r.get("metric") or "total_ms"
        values = face.get("values") or []
        if r.get("into_markers") and _number(face.get("self_ms")) is not None:
            metric, values = "self_ms", []
        value = _number(face.get(metric))
        if value is None:
            continue
        out.append({"location": r.get("location"), "_on_main": r.get("on_main"), metric: value,
                    "runs": face.get("runs"),
                    "spread": {metric: {"values": [v for v in values if _number(v) is not None]}}})
    return out


def _part(rows: list[dict[str, Any]], runs: int) -> dict[str, Any]:
    """Some of a check's rows on one side, added up as `_side` adds up all of them."""
    if not rows:
        return {"ms": None}
    ms, low, high = _size(rows, runs)
    return {"ms": ms, "low_ms": low, "high_ms": high}


def _threads(did: str, db: dict[str, Any] | None, da: dict[str, Any] | None,
             ctx: "_Ctx", under: tuple[list[dict[str, Any]], list[dict[str, Any]]] = ([], [])
             ) -> dict[str, dict[str, dict[str, Any]]] | None:
    """A check's rows of the main thread and of the other threads, added up
    apart on each side; None unless it has rows of both.

    `monitor_contention` adds up every thread's waits. A 300 ms wait of the
    main thread on a monitor came with 4.3 s less waiting among the coroutine
    workers, and the check's sum read as better: the cause went under the
    knock-on it had on a pool (#595).
    """
    def split(det: dict[str, Any] | None, extra: list[dict[str, Any]], main: bool) -> list[dict[str, Any]]:
        return [r for r in (det or {}).get("rows") or [] if plain.on_main(did, r, ctx.whose.main) == main] + [
            r for r in extra if bool(r.get("_on_main")) == main]
    parts = {"main": (split(db, under[0], True), split(da, under[1], True)),
             "rest": (split(db, under[0], False), split(da, under[1], False))}
    if not any(parts["main"]) or not any(parts["rest"]):
        return None
    return {name: {"before": _part(b, ctx.nb), "after": _part(a, ctx.na)}
            for name, (b, a) in parts.items()}


def _texts(det: dict[str, Any] | None) -> tuple[str, str, str]:
    """What was checked, how it touches the app, what a clean result says."""
    det = det or {}
    words = det.get("plain") or {}
    title, why, clean = plain.fixed_texts(det.get("id", ""), det.get("title", ""))
    return words.get("title") or title, words.get("why") or why, words.get("clean") or clean


class _Ctx:
    """What a sentence needs to know about the pair it is read from."""

    def __init__(self, before: dict[str, Any], after: dict[str, Any]):
        ctx = plain._Ctx(after if (after.get("window") or {}).get("duration_ms") else before)
        wb, wa = before.get("window") or {}, after.get("window") or {}
        # A report calls a window whose anchor missed in a repeat the
        # recording (#557). A comparison says "the recording took" only of a
        # window that runs to the end of one: one that missed its start in a
        # repeat and closed on its end is still the scenario's (#869).
        if ctx.noun == "recording" and not any(launch_mod.is_whole(w) or _open(w) for w in (wb, wa)):
            ctx.noun = ctx.kind
        self.noun, self.plural = ctx.noun, ctx.plural
        # A window as long as the recording on either side: its late frames
        # judge it (`FRAMES_FLOOR`), and its findings are named by `ROW_MS`.
        self.opened = _open(wb) or _open(wa)
        # Whose thread a row is of, as the plain reading of a report tells it.
        self.whose = ctx
        self.nb, self.na = _runs(before), _runs(after)
        self.window_ms = max(_number(wb.get("duration_ms")) or 0.0,
                             _number(wa.get("duration_ms")) or 0.0)
        # The window after and the limit its report holds it against: the
        # note under the verdict says that time in their form (`say`).
        self.after_ms = _number(wa.get("duration_ms")) or 0.0
        self.budget = _number((after.get("verdict") or {}).get("budget_ms"))

    def say(self, ms: float) -> str:
        """A time of the window, said as the note of the limit says the one
        after (`plain.hum_beside`): "went from 2.12 s to 1.42 s" above
        "takes 1.42 s. You allowed 0.52 s", not "to 1.4 s" (#1482)."""
        return plain.hum_beside(ms, self.after_ms, self.budget)

    def said(self, b: float, a: float) -> tuple[str, str]:
        """The window's two times as `say` says them, and with the digits
        that tell them apart where they would read alike (`plain.hum_apart`);
        in whole milliseconds where both are under a second (`plain.hum_pair`)."""
        if max(b, a) < 1000:
            return plain.hum_pair(b, a)
        pair = self.say(b), self.say(a)
        return pair if pair[0] != pair[1] or b == a else plain.hum_apart(b, a)

    @property
    def enough(self) -> bool:
        return min(self.nb, self.na) >= LEAST_RUNS

    def counted(self, n: int) -> str:
        return f"one {self.noun}" if n == 1 else f"{n} {self.plural}"

    @property
    def a_side(self) -> str:
        """"3 launches before and 3 after", "one launch before and one after"."""
        return _a_side(self.noun, self.nb, self.na)


def _a_side(noun: str, nb: int, na: int) -> str:
    """The launches a side, as `_Ctx.a_side` says them, from the noun alone."""
    counted = f"one {noun}" if nb == 1 else f"{nb} {noun + ('es' if noun == 'launch' else 's')}"
    return f"{counted} before and {'one' if na == 1 else na} after"


def _percent(was: float, now: float) -> str:
    """` 33% less`, ` 12% more`, or nothing for a move under one percent."""
    if was <= 0:
        return ""
    pct = round(abs(now - was) / was * 100)
    return f"{pct}% {'less' if now < was else 'more'}" if pct >= 1 else ""


# ---------------------------------------------------------------------------
# the verdict


def _ends(ms: float | None, values: list[float], low: float | None = None,
          high: float | None = None) -> tuple[float | None, float | None]:
    """A side's fastest and slowest launch: from its launches when the report
    keeps each of them, else from the two ends it keeps. Either way the range
    holds the side's own median, which is one of its launches or lies between
    two; a report whose median was moved and its ends were not still draws a
    range around its median, never another set's (#1588)."""
    if values:
        low, high = min(values), max(values)
    low, high = (ms if low is None else low), (ms if high is None else high)
    if ms is None or low is None or high is None:
        return low, high
    return min(low, ms), max(high, ms)


def _values(side: dict[str, Any]) -> list[float]:
    return [float(v) for v in side.get("values") or [] if _number(v) is not None]


def _window_side(report: dict[str, Any]) -> dict[str, Any]:
    w = report.get("window") or {}
    ms = _number(w.get("duration_ms"))
    low, high = _ends(ms, _values(w), _number(w.get("duration_ms_min")), _number(w.get("duration_ms_max")))
    return {"ms": ms, "low_ms": low, "high_ms": high, "runs": _runs(report)}


def _startup_side(report: dict[str, Any]) -> dict[str, Any]:
    """The platform's startup on one side, as `_window_side` has the window:
    its median, the fastest and the slowest launch, and the launches."""
    s = (report.get("window") or {}).get("startup") or {}
    ms = _number(s.get("dur_ms"))
    low, high = _ends(ms, _values(s))
    return {"ms": ms, "low_ms": low, "high_ms": high, "runs": _runs(report)}


def _first_frame(before: dict[str, Any], after: dict[str, Any],
                 cmp: dict[str, Any]) -> tuple[dict[str, Any], dict[str, Any], dict[str, Any]] | None:
    """The startup's two sides and `compare`'s test of its move, for two
    launches that both run on to the app's `reportFullyDrawn`, past their
    first frame in some repeats or all (#1279); None for any other pair. Both need a startup of one
    kind, cold against cold, kept launch by launch where a side has more
    than one: without them its move has no range (`compare`'s `untested`)
    and its fastest and slowest launch are not known."""
    tested = cmp.get("startup")
    if not isinstance(tested, dict) or tested.get("untested"):
        return None
    kinds = tested.get("type") or {}
    if kinds.get("before") != kinds.get("after"):
        return None
    if any(launch_mod.definition(rep) != launch_mod.FULLY_DRAWN for rep in (before, after)):
        return None
    b, a = _startup_side(before), _startup_side(after)
    if not b["ms"] or not a["ms"]:
        return None
    return b, a, tested


def _open(window: dict[str, Any]) -> bool:
    """Does the window run to the end of the recording, by what its report
    says: no end anchor, or one that missed, and no launch to close it? A
    window whose report names no anchors at all is not taken for one.

    Only the end anchor says where a window ends. A start anchor missed in
    one repeat of five moves that repeat's start back to the process's first
    slice, and the window still ends on the scenario's end in every repeat:
    read as open, it was judged by late frames and said to run to the end of
    the recording (#869)."""
    if not window or plain._closed(window):
        return False
    end = window.get("end_anchor")
    if isinstance(end, dict):
        return bool(end.get("missed") or not end.get("matches") or end.get("unfinished"))
    return "end_anchor" in window or plain._missed(window)


def _late_side(report: dict[str, Any]) -> dict[str, Any] | None:
    """The frames the app made late on one side, each run's share of its own
    frames. None without a frame timeline, or in a report written before
    they were counted.

    `middle` is the run the median share is, or the two it lies halfway
    between with an even number of runs: the counts a sentence says beside
    that share are theirs (#846). The median late frames and the median
    frames drawn, `late` and `count`, are medians of their own, each of
    another run: in five runs of 4 of 16, 3 of 15, 4 of 15, 3 of 16 and 3 of
    16 frames late they are 3 of 16, 19%, beside a share of 20%, the 3 of 15
    of the run in the middle. A report whose runs are not kept apart is its
    medians alone, and they are its middle."""
    frames = (report.get("window") or {}).get("frames") or {}
    count, late = _number(frames.get("count")), _number(frames.get("late"))
    if not count or late is None:
        return None
    runs = sorted(((n, of) for n, of in zip(frames.get("late_values") or [], frames.get("values") or [],
                                            strict=False) if _number(n) is not None and _number(of)),
                  key=lambda run: (run[0] / run[1], run[1])) or [(late, count)]
    shares = [n / of for n, of in runs]
    half = len(runs) // 2
    middle = runs[half - 1:half + 1] if len(runs) % 2 == 0 else runs[half:half + 1]
    return {"late": late, "count": count, "share": round(median(shares), 4),
            "low": round(min(shares), 4), "high": round(max(shares), 4), "runs": len(shares),
            "middle": [{"late": n, "count": of} for n, of in middle]}


def _none_drawn_sides(before: dict[str, Any], after: dict[str, Any]) -> list[str]:
    """The sides whose window holds a count of the app's frames, and it is
    none (#1271)."""
    def count(report: dict[str, Any]) -> Any:
        return ((report.get("window") or {}).get("frames") or {}).get("count")
    return [side for side, rep in (("before", before), ("after", after))
            if count(rep) is not None and _number(count(rep)) == 0]


def _no_frames(before: dict[str, Any], after: dict[str, Any]) -> str:
    """Why a window that runs to the end of the recording cannot be judged by
    its late frames either: no frame timeline, none of the app's frames in
    it (#1271), or a report too old to count them."""
    def has(report: dict[str, Any], key: str) -> bool:
        return key in ((report.get("window") or {}).get("frames") or {})
    sides = (("before", before), ("after", after))
    timeline = [side for side, rep in sides if "frames" in (rep.get("window") or {}) and not has(rep, "count")]
    if timeline:
        where = "either side" if len(timeline) == 2 else f"the {timeline[0]} side"
        return f"There is no frame timeline on {where}, so no late frames to judge it by: read the checks below."
    if _none_drawn_sides(before, after):
        return ""  # a note of its own says it, under the verdict (`_notes`)
    return ("The frames the app made late, which judge such a window, are counted only in reports written by "
            "a newer echolot: analyse the recordings again.")


def _share_of(share: float) -> str:
    """`21%`, `3.2%`, or `none` of the frames."""
    pct = share * 100
    if pct == 0:
        return "none"
    return f"{pct:.0f}%" if pct >= 10 else f"{pct:.1f}%".replace(".0%", "%")


def _share_said(share: str) -> Said:
    """A share of `_share_of` as a page says it: its number in the
    language's form, and `none` in its words."""
    if share.endswith("%"):
        return Said("unit.pct", share, n=Figure(share[:-1]))
    return Said("cmp.verdict.late_none", share)


def _whole(n: float) -> str:
    return f"{n:.0f}" if n == int(n) else f"{n:.1f}"


def _late_share(side: dict[str, Any]) -> str:
    """The share of late frames a sentence says of one side: the middle
    run's, of the very counts said beside it, or halfway between the two
    middle runs'. Not the rounded `share`, so that 3 of 16 is 19% however
    a share rounds on its way to four places."""
    middle = side["middle"]
    return _share_of(sum(m["late"] / m["count"] for m in middle) / len(middle))


def _late_runs(side: dict[str, Any], ctx: _Ctx) -> tuple[str, str]:
    """The late frames of the runs a side's share is of, `3 of 15`, and
    which runs they are: `in the middle launch`, `in the two middle
    launches` of an even number."""
    said = " and ".join(f"{_whole(m['late'])} of {_whole(m['count'])}" for m in side["middle"])
    if side["runs"] == 1:
        return said, f"a {ctx.noun}"
    if side["runs"] == 2:
        return said, f"in the two {ctx.plural}"
    return said, (f"in the middle {ctx.noun}" if len(side["middle"]) == 1
                  else f"in the two middle {ctx.plural}")


def _by_frames(b: dict[str, Any], a: dict[str, Any], ctx: _Ctx) -> tuple[str, str]:
    """Whether the share of late frames moved, by the window's rule (see
    `FRAMES_FLOOR`), and the sentence of why not when it did not."""
    if min(b["runs"], a["runs"]) < LEAST_RUNS:
        nb, na = b["runs"], a["runs"]
        if max(nb, na) == 1:
            return NO_CHANGE, f"One {ctx.noun} a side cannot tell a change from a hiccup: it takes {LEAST_RUNS} a side."
        return NO_CHANGE, (f"{ctx.counted(nb)[0].upper() + ctx.counted(nb)[1:]} before and {na} after are too few "
                           f"to tell a change from a hiccup: it takes {LEAST_RUNS} a side.")
    lower, higher = (a, b) if a["share"] < b["share"] else (b, a)
    gap = higher["share"] - lower["share"]
    if gap < max(FRAMES_FLOOR, SHARE * higher["share"]):
        alike = _late_share(b) == _late_share(a)
        return NO_CHANGE, "" if alike else (f"A change under {SHARE:.0%}, or under one frame in a hundred, "
                                            "is not counted.")
    if not lower["share"] < higher["low"]:
        return NO_CHANGE, (f"That is more than {SHARE:.0%}, but single {ctx.plural} of the two sides overlap, "
                           "so it is not counted as a change.")
    return (BETTER if a["share"] < b["share"] else WORSE), ""


def _holds_past(tested: dict[str, Any] | None, delta: float, slow_ms: float) -> dict[str, float] | None:
    """The window's range, when its move holds past `HELD_SHARE` of the
    larger window the way the medians moved; None otherwise. Read off the
    rounded ends, as `compare` reads Holds, so the sentence and the numbers
    printed beside the window cannot disagree."""
    shift = (tested or {}).get("shift")
    if not shift or (tested or {}).get("holds") is not True or not delta:
        return None
    near = shift["low_ms"] if delta > 0 else -shift["high_ms"]
    return shift if near > HELD_SHARE * slow_ms else None


def _ms(ms: float) -> str:
    """A move of the window in whole milliseconds, `+158 ms`, or in seconds
    with two places from one on: `hum`'s tenth of a second said the 158 ms
    above as 0.2 s, and the range beside it as 0.1 s to 0.2 s."""
    sign = "-" if ms < 0 else "+"
    return f"{sign}{abs(ms):.0f} ms" if abs(ms) < 1000 else f"{sign}{abs(ms) / 1000:.2f} s"


def _by_window(b: dict[str, Any], a: dict[str, Any], ctx: _Ctx,
               tested: dict[str, Any] | None = None, named: bool = True,
               what: str | None = None, to: str = "", whole: bool = True) -> dict[str, Any]:
    """Better, worse or no clear change, by the window's length: the
    movement, the headline, what the window did (`took`) and why that is not
    a change (`why`). `few` when the launches are too few for any. `what` is
    the line's name in a sentence, the window's noun when None, and `to`
    what the headline says it is faster or slower to: the startup's line is
    read by the same rule (`_first_frame`), with `whole` False: the limit
    is on the whole window, and its times alone are said in the limit's form
    (`_Ctx.say`).

    `tested` is `compare`'s window (#532): when its runs gave the move a
    range and the move does not hold, no change is called however far the
    medians are, so the verdict and the Holds beside the window in the
    table cannot disagree. A move that holds is not called a change by that
    alone: the same build on two days was up to 18% apart with every launch
    of one day slower than every launch of the other, a move that holds and
    is not the app's, which is what the fifth is for. Without a range — too
    few runs, a report that keeps no per-run windows — the rule is the one
    above alone.

    Nor is a move that holds called no change (#1076): one whose range
    stays past `HELD_SHARE` of the window is slower or faster, with its
    range and why it is not called a change. Not when `named` is False: a
    window that runs to the end of the recording is as long as the
    recording, and its late frames judge it."""
    say = ctx.say if whole else plain.hum
    # Under a second, both in whole milliseconds, as the verdict's sentence says them (`plain.hum_pair`, #1643).
    under = max(b["ms"], a["ms"]) < 1000
    was, now = (f"{b['ms']:.0f} ms", f"{a['ms']:.0f} ms") if under else (say(b["ms"]), say(a["ms"]))
    pct = _percent(b["ms"], a["ms"])
    what = what or ctx.noun
    fast, slow = (a, b) if a["ms"] < b["ms"] else (b, a)
    far = abs(a["ms"] - b["ms"]) >= SHARE * slow["ms"]
    # More than half of the faster side's launches beat the fastest of the slower.
    agree = fast["ms"] < slow["low_ms"]
    shift = (tested or {}).get("shift")
    unsure = shift is not None and (tested or {}).get("holds") is False
    if ctx.enough and far and agree and not unsure:
        faster = a["ms"] < b["ms"]
        gap = f"{abs(a['ms'] - b['ms']):.0f} ms" if under else plain.hum(abs(a["ms"] - b["ms"]))
        return {"movement": BETTER if faster else WORSE,
                "headline": f"{'Faster' if faster else 'Slower'}{to} by {gap}",
                "took": f"The {what} went from {was} to {now}, {pct}.", "why": "", "few": False}
    held = _holds_past(tested, a["ms"] - b["ms"], slow["ms"]) if named and ctx.enough else None
    if held:
        faster = a["ms"] < b["ms"]
        said_b, said_a = ctx.said(b["ms"], a["ms"]) if whole else plain.hum_pair(b["ms"], a["ms"])
        took = (f"The {what} went from {said_b} to {said_a}" + (f", {pct}" if pct else "")
                + f", and the move holds: {stats.CONFIDENCE_PCT}% sure, it lies between "
                f"{_ms(held['low_ms'])} and {_ms(held['high_ms'])}, more than {HELD_SHARE:.0%} of the "
                f"{what}.")
        if far:
            # Past the fifth, and a launch of the slower side as fast as half of the other's.
            but = f"but single {ctx.plural} overlap"
            why = (f"That is more than {SHARE:.0%}, but single {ctx.plural} of the two sides overlap, so it "
                   "is not called a change.")
        else:
            but = f"under {SHARE:.0%}"
            why = (f"A move under {SHARE:.0%} is not called a change: the same build recorded on two days "
                   f"was up to {TWO_DAYS:.0%} apart, every {ctx.noun} of one day slower than every "
                   f"{ctx.noun} of the other. Two sets of the build before, compared, show how far it "
                   "moves by itself.")
        return {"movement": FASTER if faster else SLOWER,
                "headline": f"{'Faster' if faster else 'Slower'}{to} by {_ms(abs(a['ms'] - b['ms']))[1:]}, {but}",
                "took": took, "why": why, "few": False}
    # Two times that read alike are said without the few percent between them:
    # "1.1 s before and 1.1 s after, 4% more" asks a reader which of the two to believe.
    alike = was == now
    took = f"The {what} took {was} before and {now} after" + (f", {pct}" if pct and not alike else "") + "."
    if not ctx.enough:
        few = (f"One {ctx.noun} a side cannot tell a change from a hiccup"
               if max(ctx.nb, ctx.na) == 1 else
               f"{ctx.a_side[0].upper() + ctx.a_side[1:]} are too few to tell a change from a hiccup")
        # The reason has the launches a side in it: they are not said twice.
        return {"movement": NO_CHANGE, "headline": "No clear change", "took": took,
                "why": f"{few}: it takes {LEAST_RUNS} a side.", "few": True}
    if alike:
        why = ""
    elif not far:
        why = (f"The same app differs by that much between two rounds of recordings, so a change under "
               f"{SHARE:.0%} is not counted.")
    elif not agree:
        why = (f"That is more than {SHARE:.0%}, but single {ctx.plural} of the two sides overlap, so it is "
               "not counted as a change.")
    else:
        why = (f"That is more than {SHARE:.0%}, but the {ctx.plural} of each side scatter too much to be "
               f"{stats.CONFIDENCE_PCT}% sure of it: the move lies anywhere from {_signed(shift['low_ms'])} "
               f"to {_signed(shift['high_ms'])}, so it is not counted as a change. More {ctx.plural} a side "
               "would settle it.")
    return {"movement": NO_CHANGE, "headline": "No clear change", "took": took, "why": why, "few": False}


def _signed(ms: float) -> str:
    """`+1.2 s`, `-80 ms`: a move with its sign, as a person says it."""
    return ("-" if ms < 0 else "+") + plain.hum(abs(ms))


def _said(*parts: str) -> str:
    return " ".join(part for part in parts if part)


def _same(before: dict[str, Any], after: dict[str, Any], cmp: dict[str, Any]) -> str | None:
    """Why the two sides are one set of recordings, when `compare` says so."""
    if not any(w.get("id") == "same-traces" for w in cmp.get("warnings") or []):
        return None
    return compare.same_recordings(before, after) or "the same recordings"


def _threshold(key: str, was: Any, now: Any) -> str:
    """`min_slice_ms from 83.3 to 16 ms`."""
    def said(v: Any) -> str:
        return "nothing" if v is None else f"{v:g}" if isinstance(v, (int, float)) and not isinstance(v, bool) else str(v)
    unit = " ms" if key.endswith("_ms") and all(
        isinstance(v, (int, float)) and not isinstance(v, bool) for v in (was, now)) else ""
    return f"{key} from {said(was)} to {said(now)}{unit}"


def _held(before: dict[str, Any], after: dict[str, Any], cmp: dict[str, Any]) -> dict[str, str] | str | None:
    """Why a check is not compared, as a sentence: one for every check (a
    string), one per check that is not (a dict), or None.

    The same rows `compare` takes the verdict from (`compare.unjudged`), and
    the checks whose own thresholds differ: a threshold of 83.3 ms against
    16 ms made 14 more findings of the same recordings, and read as worse.
    """
    if _same(before, after, cmp):
        return ("Both sides are the same recordings, so whatever moved here is the tool's or the "
                "config's, not the app's.")
    apart = compare.compiled_apart(before, after)
    if apart:
        return (f"The app was compiled {apart[0]} before and {apart[1]} after, so a move here may be "
                "the compile's and not the code's.")
    unjudged = compare.unjudged(before, after)
    if unjudged is compare.ALL:
        why = {"version": "one of the two reports does not say which version of echolot wrote it",
               "trace-processor": "the two were read by different builds of trace_processor"}
        said = (" and ".join(why[w] for w in compare.tool_apart(before, after))
                or "the tool may have read the two differently")
        return said[0].upper() + said[1:] + ", so a move here may be the tool's."
    out: dict[str, list[str]] = {}
    for did in unjudged:
        out.setdefault(did, []).append(
            "The two versions of echolot that wrote the reports read this check differently, so a move "
            "here may be the tool's.")
    for did, moved in compare.params_moved_by(before, after).items():
        said = "; ".join(_threshold(*m) for m in moved)
        out.setdefault(did, []).append(
            f"Its thresholds changed between the two ({said}), so it did not count by the same measure "
            "on both sides.")
    return {did: " ".join(words) for did, words in out.items()} or None


def _verdict(before: dict[str, Any], after: dict[str, Any], cmp: dict[str, Any],
             ctx: _Ctx, first: tuple[dict[str, Any], dict[str, Any], dict[str, Any]] | None = None
             ) -> dict[str, Any]:
    """Better, worse or no clear change, by the scenario's window; by the
    frames the app made late when the window runs to the end of the
    recording and so cannot move (`FRAMES_FLOOR`); by its first frame as
    well when it runs past that frame (`first`, `_first_frame`). Not
    compared at all when both sides are one set of recordings: nothing in
    the app moved (#713); nor when the app was compiled differently on the
    two: whatever moved, the compile alone can have moved it (#808)."""
    b, a = _window_side(before), _window_side(after)
    out: dict[str, Any] = {"movement": NOT_COMPARED, "before_ms": b["ms"], "after_ms": a["ms"]}
    if not cmp.get("comparable", True):
        why = [w["id"] for w in cmp.get("warnings") or [] if w.get("id") in ("process", "window")]
        if "process" in why:
            wb, wa = before.get("window") or {}, after.get("window") or {}
            said = (f"The first report is of `{wb.get('process')}` and the second of `{wa.get('process')}`: "
                    "two apps, so nothing here is a change in one.")
        else:
            said = ("The two reports do not measure the same stretch of the app, so every time differs "
                    "for that reason alone.")
        return {**out, "reason": "apart", "headline": "These two cannot be compared", "text": said}
    if not b["ms"] or not a["ms"]:
        return {**out, "reason": "no_time", "headline": "No time to compare",
                "text": f"One of the two reports has no measured {ctx.noun}, so there are no two times to "
                        "hold against each other."}
    same = _same(before, after, cmp)
    if same:
        return {**out, "reason": "same", "headline": "The same recordings on both sides",
                "text": f"Both sides are the same recordings: {same}. Nothing in the app can have moved "
                        "between them, so no check below is called better or worse: what moved is the "
                        "tool's or the config's."}
    measured = f"Measured on {ctx.a_side}."
    apart = compare.compiled_apart(before, after)
    if apart:
        # The same code compiled another way runs at another speed: on an
        # SM-A515F one build's launch went 0.94 s to 0.64 s from `verify` to
        # its profile, with no change to the code. Neither way can be called,
        # nor no change (#808).
        pct = _percent(b["ms"], a["ms"])
        was, now = ctx.say(b["ms"]), ctx.say(a["ms"])
        took = f"The {ctx.noun} took {was} before and {now} after" + (f", {pct}" if pct and was != now else "")
        return {**out, "by": "window", "reason": "compiled", "headline": "Can't tell: the app was compiled differently",
                "text": _said(f"{took}, but the app was compiled {apart[0]} before and {apart[1]} after.",
                              "The same code runs at another speed compiled another way, a cold launch by "
                              "30% or more on one phone, so no move here is called a change: record both on "
                              "builds compiled the same way.", measured)}
    w = _by_window(b, a, ctx, cmp.get("window"), named=not ctx.opened)
    out["by"] = "window"
    by_window = {**out, "movement": w["movement"], "headline": w["headline"],
                 "text": _said(w["took"], w["why"], "" if w["few"] else measured)}
    if not ctx.opened:
        return _and_first_frame(by_window, w, (b, a, cmp.get("window")), first, ctx, measured) if first \
            else by_window
    # The window runs to the end of the recording: its length is the
    # recording's, which a script may fix whatever the app does.
    fb, fa = _late_side(before), _late_side(after)
    moved = w["movement"] != NO_CHANGE
    if fb is None or fa is None:
        if moved or w["few"]:
            return by_window
        return {**by_window, "text": _said(
            w["took"][:-1] + ", but the measurement runs to the end of the recording, so its length may be the "
            "recording's and not the app's.", _no_frames(before, after), measured)}
    out["frames"] = {"before": fb, "after": fa}
    f, why = _by_frames(fb, fa, ctx)
    # The counts are those of the runs each share is of (#846): the median
    # late frames over the median frames drawn are two other runs, and set
    # beside the median share they read "20% … 3 of 16", which is 19%.
    (said_b, where_b), (said_a, where_a) = _late_runs(fb, ctx), _late_runs(fa, ctx)
    late = (f"The app made {_late_share(fb)} of its frames late before and {_late_share(fa)} after: "
            f"{said_b} frames {where_b}, then {said_a}" + ("" if where_a == where_b else f" {where_a}") + ".")
    if moved:
        if f in (NO_CHANGE, w["movement"]):
            return {**by_window, "frames": out["frames"], "text": _said(w["took"], late, measured)}
        return {**by_window, "frames": out["frames"], "movement": NO_CHANGE,
                "headline": f"{'Faster' if w['movement'] == BETTER else 'Slower'}, but "
                            f"{'more' if f == WORSE else 'fewer'} frames came late",
                "text": _said(w["took"], late, "One reads as better and the other as worse, so neither is "
                                                "called a change.", measured)}
    length = (w["took"][:-1] + ": the measurement runs to the end of the recording, so its length is the "
              "recording's and not the app's.")
    headline = {BETTER: "Fewer frames came late", WORSE: "More frames came late"}.get(f, "No clear change")
    few = min(fb["runs"], fa["runs"]) < LEAST_RUNS
    return {**out, "by": "frames", "movement": f, "headline": headline,
            "text": _said(late, why, length, "" if few else measured)}


# `verdict.by` of a launch read to its first frame too (`_first_frame`): the
# startup decided it, or the two lines moved opposite ways.
BY_STARTUP, BY_BOTH = "startup", "window and startup"
# How far a line's reading goes: a change, then a move short of one.
_REACH = {BETTER: 2, WORSE: 2, FASTER: 1, SLOWER: 1}
_DOWN = (BETTER, FASTER)


def _and_first_frame(by_window: dict[str, Any], w: dict[str, Any],
                     whole: tuple[dict[str, Any], dict[str, Any], dict[str, Any] | None],
                     first: tuple[dict[str, Any], dict[str, Any], dict[str, Any]],
                     ctx: _Ctx, measured: str) -> dict[str, Any]:
    """The verdict of a launch that runs past its first frame (`_first_frame`):
    the window's, unless the startup's line, read by the same rule, reached
    further the same way; then the startup's, with the whole launch said
    beside it. Two lines that moved opposite ways are no change, and the
    headline names both."""
    fb, fa, tested = first
    s = _by_window(fb, fa, ctx, tested, what="time to the first frame", to=" to the first frame", whole=False)
    if s["movement"] not in _REACH:
        return by_window
    if w["movement"] in _REACH and (w["movement"] in _DOWN) != (s["movement"] in _DOWN):
        b, a, window = whole
        rest = _by_window(b, a, ctx, window, what=f"whole {ctx.noun}")
        first_way, whole_way = ("Faster", "slower") if s["movement"] in _DOWN else ("Slower", "faster")
        return {**by_window, "movement": NO_CHANGE, "by": BY_BOTH,
                "headline": f"{first_way} to the first frame, {whole_way} as a whole",
                "text": _said(s["took"], rest["took"], "One reads as faster and the other as slower, so neither "
                                                       "is called a change.", measured)}
    if _REACH.get(w["movement"], 0) >= _REACH[s["movement"]]:
        return by_window
    return {**by_window, "movement": s["movement"], "by": BY_STARTUP, "headline": s["headline"],
            "text": _said(s["took"], s["why"], _whole_beside(whole[0], whole[1], fb, fa, ctx), measured)}


def _whole_beside(b: dict[str, Any], a: dict[str, Any], fb: dict[str, Any], fa: dict[str, Any],
                  ctx: _Ctx) -> str:
    """The whole launch, said after its first frame decided the verdict: its
    two times, and the time from the first frame to `reportFullyDrawn`, the
    window's less the startup's, which took up the difference when the
    whole moved less the same way."""
    said_b, said_a = ctx.said(b["ms"], a["ms"])
    pct = _percent(b["ms"], a["ms"])
    tail_b, tail_a = plain.hum_apart(b["ms"] - fb["ms"], a["ms"] - fa["ms"])
    moved, first_moved = a["ms"] - b["ms"], fa["ms"] - fb["ms"]
    lead = f"The whole {ctx.noun}, to the app's reportFullyDrawn,"
    took = f" from {said_b} to {said_a}" + (f", {pct}" if pct else "")
    if moved * first_moved >= 0 and abs(moved) < abs(first_moved):
        return f"{lead} moved less,{took}: the time after the first frame went from {tail_b} to {tail_a}."
    return f"{lead} went{took}, and the time after the first frame from {tail_b} to {tail_a}."


def _window_changed(verdict: dict[str, Any], before: dict[str, Any], after: dict[str, Any],
                    ctx: _Ctx) -> dict[str, Any]:
    """The verdict of a move across a changed anchor: not compared, with the
    anchors in the headline (#1443).

    `compare` keeps such a pair comparable row by row (#534): two equivalent
    anchors 0.5 ms apart are one window. A window that moved enough for the
    verdict to name the move is not that. Analysed once with the end on
    `Choreographer#doFrame*` and once on `traversal`, the same recordings
    went from 151 to 357 ms, "Slower by 0.2 s … 137% more", with nothing in
    the app changed. Such a move may be the anchor's, so it is called neither
    way, as a pair compiled differently is not (#808). A move the verdict
    does not name keeps its verdict, and the equivalent pair with it."""
    b, a = verdict["before_ms"], verdict["after_ms"]
    pct = _percent(b, a)
    was, now = ctx.say(b), ctx.say(a)
    took = f"The {ctx.noun} took {was} before and {now} after" + (f", {pct}" if pct and was != now else "")
    return {**verdict, "movement": NOT_COMPARED, "reason": "window",
            "headline": "The window changed: " + ", ".join(compare.anchors_moved(before, after, quote="")),
            "text": _said(f"{took}. The window is not the same on the two sides: "
                          f"{'; '.join(compare.anchors_moved(before, after))}, so the two reports measure "
                          "different stretches and the move may be the anchor's and not the app's.",
                          "No move here is called a change: compare against a report with the new anchor "
                          "on both sides.")}


# ---------------------------------------------------------------------------
# the verdict as a page says it


def said_verdict(reading: dict[str, Any]) -> tuple[Any, Any]:
    """The verdict's headline and its sentence as a page says them (#1574):
    each the reading's own English, as `comparison.json` keeps it, and a
    `words.Said` whose message a page in another language says instead,
    composed from the verdict's facts: which way it moved and by what, the
    two times in the form the English says them, the share, the launches a
    side, and why nothing was compared (`reason`). The facts say less than
    the English does: a page in another language says what was measured,
    not every reason the reading gives. None for a part the reading lacks."""
    said = _said_facts(reading)
    if said is None:
        return None, None
    head, text, headline, parts, _moved = said
    head = _window_head(reading, head, headline)
    if text and _by_anchors(reading):
        # The note under it names the anchors that changed: the sentence
        # does not name them again (#1642).
        text = _ANCHOR_PAIRS.sub(r"\1\2", str(text), count=1)
    return (Said("cmp.verdict.headline", head, said=headline) if head else None,
            Said("cmp.verdict.text", text, said=joined(parts)) if text else None)


def said_line(reading: dict[str, Any], seconds: bool = False) -> Any:
    """The verdict as one line, the Check card's: the reading's headline and
    sentence joined, "Faster by 0.4 s. The launch went …", and in another
    language a line that says the direction once (#1590): the headline,
    then what was measured after a colon, «Быстрее на 0,4 с: было 1,9 с,
    стало 1,5 с (−22 %)». None where the reading has neither.

    With `seconds`, the line of a page that says its times in seconds (the
    start page): a pair under a second in seconds to the hundredth, "from
    0.17 s to 0.40 s", not the comparison page's "from 170 ms to 400 ms"
    beside a head of "0.4 s" (#1643)."""
    said = _said_facts(reading, seconds)
    if said is None:
        return None
    head, text, headline, parts, moved = said
    if _by_anchors(reading):
        # The changed measurement said once, and what follows from it: the
        # sentence and the advice are the comparison's page's (#1642).
        line = [Said("cmp.verdict.anchors_line", "The measurement changed, so no move here is called a change."),
                *(p for p in parts if p.key in (*_MEASURED.values(), "cmp.verdict.few"))]
        return Said("cmp.verdict.line", " ".join(map(str, line)), said=joined(line))
    head = _window_head(reading, head, headline)
    if seconds:
        head, text = (_in_seconds(part, reading) for part in (head, text))
    english = ". ".join(str(part).rstrip(".") for part in (head, text) if part) + "."
    if moved and parts and parts[0].key in _THEN:
        took = parts[0]
        then = Said(_THEN[took.key], str(took)[:1].lower() + str(took)[1:], **took.args)
        first = Said("cmp.verdict.head_then", f"{headline}: {then}", head=headline, then=then)
        return Said("cmp.verdict.line", english, said=joined([first, *parts[1:]]))
    stop = Said("cmp.verdict.head_stop", f"{headline}.", head=headline)
    return Said("cmp.verdict.line", english, said=joined([stop, *parts]))


def said_took(reading: dict[str, Any]) -> Said | None:
    """The verdict's two times and the share, "It went from 423 ms to
    712 ms, 68% more.", as the comparison's sentence opens (`_took`); None
    where the verdict names no two times."""
    v = reading.get("verdict") or {}
    b, a = _number(v.get("before_ms")), _number(v.get("after_ms"))
    if not b or not a:
        return None
    return _took(b, a, _number((reading.get("window") or {}).get("budget_ms")))


def _seconds(b: float, a: float) -> tuple[str, str]:
    """Two times under a second in seconds to the hundredth, "0.17 s" and
    "0.40 s", or the thousandth where the hundredth says them alike."""
    for digits in (2, 3):
        said = f"{b / 1000:.{digits}f} s", f"{a / 1000:.{digits}f} s"
        if said[0] != said[1] or b == a:
            break
    return said


def _in_seconds(text: Any, reading: dict[str, Any]) -> Any:
    """The reading's English headline or sentence with a pair under a second,
    and the gap between them, said as `_seconds` says them: the reading says
    them in whole milliseconds (`_by_window`)."""
    v = reading.get("verdict") or {}
    b, a = _number(v.get("before_ms")), _number(v.get("after_ms"))
    if not isinstance(text, str) or not b or not a or max(b, a) >= 1000:
        return text
    (was, now), gap = _seconds(b, a), _seconds(abs(a - b), abs(a - b))[0]
    ms = f"{b:.0f} ms", f"{a:.0f} ms", f"{abs(a - b):.0f} ms"
    for old, new in ((f"from {ms[0]} to {ms[1]}", f"from {was} to {now}"),
                     (f"took {ms[0]} before and {ms[1]} after", f"took {was} before and {now} after"),
                     (f" by {ms[2]}", f" by {gap}")):
        text = text.replace(old, new, 1)
    return text


# The anchors the reading's sentence names after "not the same on the two
# sides", which the note under the verdict names too (#1642).
_ANCHOR_PAIRS = re.compile(r"(The window is not the same on the two sides): .+?(, so the two reports)")


def _by_anchors(reading: dict[str, Any]) -> bool:
    """Whether the anchors that changed decided the verdict (`_window_changed`)."""
    return (reading.get("verdict") or {}).get("reason") == "window"


def _window_head(reading: dict[str, Any], head: Any, headline: Said) -> Any:
    """The headline a page says of a verdict its changed anchors decided:
    "The window changed", whose anchors the sentence and the note name, and
    not the reading's "The window changed: end anchor … → …" (#1635)."""
    return str(headline) if head and _by_anchors(reading) else head


def _said_facts(reading: dict[str, Any], seconds: bool = False) -> tuple[Any, Any, Said, list[Any], bool] | None:
    """What `said_verdict` and `said_line` say: the reading's headline and
    sentence, the headline and the sentence's parts from the facts, and
    whether the verdict moved, so that its sentence opens on the two times
    (`then`, `_took`'s word after a colon). `seconds` as `said_line`'s."""
    v = reading.get("verdict") or {}
    head, text = v.get("headline"), v.get("text")
    if not head and not text:
        return None
    window = reading.get("window") or {}
    move, by, reason = v.get("movement"), v.get("by"), v.get("reason")
    b, a = _number(v.get("before_ms")), _number(v.get("after_ms"))
    budget = _number(window.get("budget_ms"))
    startup = window.get("startup") or {}
    fb, fa = (_number((startup.get(k) or {}).get("ms")) for k in ("before", "after"))
    took = _took(b, a, budget, seconds) if b and a else None
    first = _took(fb, fa, None, seconds) if fb and fa else None
    runs = [(window.get(k) or {}).get("runs") for k in ("before", "after")]
    # Said where at least `LEAST_RUNS` were measured a side: "few" else.
    plural = {"run": "runs", "recording": "recordings"}.get(window.get("noun"), "launches")
    measured = (Said(_MEASURED[plural], f"Measured on {runs[0]} {plural} before and {runs[1]} after.",
                     n=runs[0], k=runs[1]) if all(isinstance(r, int) for r in runs) else None)
    few = measured is not None and min(runs) < LEAST_RUNS
    parts: list[Any] = []
    moved = False
    if reason in _REASONS:
        key, english, text_key, text_english = _REASONS[reason]
        headline = Said(key, english)
        parts = [took if reason in ("compiled", "window") else None, Said(text_key, text_english)]
    elif by == BY_BOTH and first:
        faster = fa < fb
        headline = (Said("cmp.verdict.both_first_faster", "Faster to the first frame, slower as a whole") if faster
                    else Said("cmp.verdict.both_first_slower", "Slower to the first frame, faster as a whole"))
        parts = [Said("cmp.verdict.first_frame", "To the first frame:"), first, took,
                 Said("cmp.verdict.both_text", "One reads as faster and the other as slower, so neither is called "
                                               "a change.")]
    elif by == "frames" and v.get("frames"):
        late = [_late_share(v["frames"][k]) for k in ("before", "after")]
        inside = bool(v.get("checks_moved") or v.get("findings_moved"))
        headline = {BETTER: Said("cmp.verdict.fewer_late", "Fewer frames came late"),
                    WORSE: Said("cmp.verdict.more_late", "More frames came late")}.get(
            move, Said("cmp.verdict.no_change_moved", "No clear change, but something inside moved") if inside
            else Said("cmp.verdict.no_change", "No clear change"))
        was, now = (_share_said(share) for share in late)
        parts = [Said("cmp.verdict.late", f"Late frames went from {late[0]} to {late[1]}.", was=was, now=now)]
    elif move in _REACH and (first if by == BY_STARTUP else took):
        on_first = by == BY_STARTUP
        lo, hi = (fb, fa) if on_first else (b, a)
        # The gap in the unit the two times are said in (`_took`): "slower by 230 ms" over 170 and 400 ms.
        gap = ((plain.hum(abs(hi - lo)) if max(lo, hi) >= 1000 else
                _seconds(abs(hi - lo), abs(hi - lo))[0] if seconds else f"{abs(hi - lo):.0f} ms")
               if move in (BETTER, WORSE) else _ms(abs(hi - lo))[1:])
        key, english = _HEADS[(on_first, move)]
        headline = Said(key, english.format(gap=gap), gap=gap)
        # The headline says which way and of what: the sentence says the two times.
        parts, moved = [first if on_first else took], True
        if move not in (BETTER, WORSE):
            parts.append(Said("cmp.verdict.held", "The move holds, but it is not called a change."))
    else:
        moved = bool(v.get("checks_moved") or v.get("findings_moved"))
        headline = (Said("cmp.verdict.no_change_moved", "No clear change, but something inside moved") if moved
                    else Said("cmp.verdict.no_change", "No clear change") if move == NO_CHANGE
                    else Said("cmp.verdict.not_compared", "Not compared"))
        moved = False
        parts = [took]
        if move == NO_CHANGE and took is not None and took.key != "cmp.verdict.took" and not few:
            parts.append(Said("cmp.verdict.not_called", "A move that small or that unsure is not called a change."))
    # A measurement to the end of the recording: its length is the
    # recording's, which the English says in its sentence (#1635).
    if "runs to the end of the recording" in str(text or ""):
        parts.append(Said("cmp.verdict.to_end_may", "The measurement runs to the end of the recording, so its length "
                                                    "may be the recording's and not the app's.")
                     if "length may be" in str(text) else
                     Said("cmp.verdict.to_end", "The measurement runs to the end of the recording, so its length is "
                                                "the recording's and not the app's."))
    parts.append(_sure_said(reading))
    if few:
        parts.append(Said("cmp.verdict.few", f"Too few to tell a change from a hiccup: it takes {LEAST_RUNS} a side.",
                          n=LEAST_RUNS))
    elif reason not in ("apart", "no_time", "same"):
        parts.append(measured)
    return head, text, headline, [p for p in parts if p], moved


# How many were measured a side, by what they were (#1642).
_MEASURED = {"launches": "cmp.verdict.measured", "runs": "cmp.verdict.measured_runs",
             "recordings": "cmp.verdict.measured_recordings"}


def _sure_said(reading: dict[str, Any]) -> Said | None:
    """The findings that moved for sure in checks that did not, as the
    verdict's facts keep them (`findings_moved`), each with its check's
    title; None for none, or for facts a reading of this version does not
    write."""
    v = reading.get("verdict") or {}
    sure = [f for f in v.get("findings_moved") or [] if isinstance(f, dict)]
    if not sure:
        return None
    noun = (reading.get("window") or {}).get("noun")
    noun = noun if noun in ("launch", "run", "recording") else "launch"
    titles = {c.get("id"): c.get("title") for c in reading.get("checks") or [] if isinstance(c, dict)}
    try:
        listed = _findings_said([_finding_said(f, noun, Said("detector." + str(f["check"]) + ".title",
                                                             str(titles.get(f["check"]) or f["check"])))
                                 for f in sure])
    except (KeyError, TypeError, ValueError):
        return None
    n, checks = len(sure), len({f["check"] for f in sure})
    if n == 1:
        return Said("cmp.verdict.sure_one", f"But one finding moved for sure, in a check that did not: {listed}.",
                    list=listed)
    if checks == 1:
        return Said("cmp.verdict.sure_n", f"But {n} findings moved for sure, in a check that did not: {listed}.",
                    n=n, list=listed)
    return Said("cmp.verdict.sure_n_checks", f"But {n} findings moved for sure, in checks that did not: {listed}.",
                n=n, list=listed)


# The two times said after a colon, as the line goes on from its headline.
_THEN = {"cmp.verdict.took": "cmp.verdict.then", "cmp.verdict.took_more": "cmp.verdict.then_more",
         "cmp.verdict.took_less": "cmp.verdict.then_less"}
# Why a verdict compared nothing (`reason`): the headline's message and its
# English, then the sentence's.
_REASONS = {
    "same": ("cmp.verdict.same", "The same recordings on both sides", "cmp.verdict.same_text",
             "Nothing in the app can have moved between them, so no check below is called better or worse."),
    "apart": ("cmp.verdict.apart", "These two cannot be compared", "cmp.verdict.apart_text",
              "The two reports are of two apps or of two stretches of one, so nothing here is a change in one."),
    "no_time": ("cmp.verdict.no_time", "No time to compare", "cmp.verdict.no_time_text",
                "One of the two reports has no measured time, so there are no two times to hold against each "
                "other."),
    "compiled": ("cmp.verdict.compiled", "Can't tell: the app was compiled differently", "cmp.verdict.compiled_text",
                 "The app was compiled differently before and after, so no move here is called a change."),
    "window": ("cmp.verdict.window_changed", "The window changed", "cmp.verdict.window_changed_text",
               "The window is not the same on the two sides, so no move here is called a change."),
}
# A move's headline, by whether the first frame decided it and which way it
# went: the message and its English.
_HEADS = {
    (False, BETTER): ("cmp.verdict.faster", "Faster by {gap}"),
    (False, WORSE): ("cmp.verdict.slower", "Slower by {gap}"),
    (False, FASTER): ("cmp.verdict.faster_short", "Faster by {gap}, short of a change"),
    (False, SLOWER): ("cmp.verdict.slower_short", "Slower by {gap}, short of a change"),
    (True, BETTER): ("cmp.verdict.first_faster", "Faster to the first frame by {gap}"),
    (True, WORSE): ("cmp.verdict.first_slower", "Slower to the first frame by {gap}"),
    (True, FASTER): ("cmp.verdict.first_faster_short", "Faster to the first frame by {gap}, short of a change"),
    (True, SLOWER): ("cmp.verdict.first_slower_short", "Slower to the first frame by {gap}, short of a change"),
}


def _took(b: float, a: float, budget: float | None, seconds: bool = False) -> Said:
    """"It went from 1.42 s to 2.12 s, 49% more.": the two times in the
    form the reading says the window's (`_Ctx.said`), and the share; with
    `seconds`, a pair under a second in seconds (`_seconds`, `said_line`)."""
    was, now = _seconds(b, a) if seconds and max(b, a) < 1000 else plain.hum_pair(b, a, budget)
    pct = round(abs(a - b) / b * 100) if b > 0 else 0
    if pct < 1 or was == now:
        return Said("cmp.verdict.took", f"It went from {was} to {now}.", was=was, now=now)
    if a > b:
        return Said("cmp.verdict.took_more", f"It went from {was} to {now}, {pct}% more.", was=was, now=now, pct=pct)
    return Said("cmp.verdict.took_less", f"It went from {was} to {now}, {pct}% less.", was=was, now=now, pct=pct)


# ---------------------------------------------------------------------------
# the notes under it


def _notes(before: dict[str, Any], after: dict[str, Any], cmp: dict[str, Any],
           ctx: _Ctx, by: str | None = None, anchors: list[str] | None = None) -> list[dict[str, str]]:
    """What follows the verdict, in the order a reader needs it.

    Launches too few for any move to be called come first: that note is why
    the verdict and every check below it say no change, and a reader who
    pressed the button twice on the same code has to meet it before anything
    else. Launches that are enough for a verdict and too few for `compare`'s
    Holds column are a smaller thing, and come after the limit.

    The limit is the report's, held against the whole window. A verdict
    that speaks of the first frame (`by`, `_first_frame`) has the note say
    so: "Faster to the first frame" over "Still over the limit. The launch
    takes 4.54 s" read as a fix that did nothing.

    A verdict the changed anchors decided (`anchors`, `_window_changed`)
    has the note name them where it would say only that the config changed.
    """
    out = []
    if not ctx.enough:
        said = ctx.a_side[0].upper() + ctx.a_side[1:]
        out.append({"id": "few_runs", "attention": plain.WORTH_A_LOOK,
                    "title": _NOTE_TITLES.get(f"Too few {ctx.plural} to tell.", f"Too few {ctx.plural} to tell."),
                    "text": f"{said} cannot tell a change from a hiccup, so nothing here is called one. "
                            f"Record {LEAST_RUNS} {ctx.plural} or more a side for that, and four a side, or three "
                            "against five, to be sure which single changes hold."})
    # A window to the end of the recording, judged by its late frames: a
    # side that drew none has no share of them, which the verdict's figures
    # do not say (#1628).
    none = _none_drawn_sides(before, after) if ctx.opened else []
    if none:
        which = "both" if len(none) == 2 else none[0]
        out.append({"id": "drew_none", "attention": plain.WORTH_A_LOOK, "title": _NOTE_TITLES[_DREW_NONE[which]],
                    "text": _NOTE_TEXTS["There are no late frames to judge it by: read the checks below."]})
    now, was = after.get("verdict") or {}, before.get("verdict") or {}
    ratio = _number(now.get("ratio"))
    if ratio is not None:
        if ratio > 1:
            still = (_number(was.get("ratio")) or 0) > 1
            title = _NOTE_TITLES["Still over the limit." if still else "Over the limit."]
        else:
            title = _NOTE_TITLES["Within the limit."]
        # The level and the sentence are the report's own, of the launch as it is now.
        text = str(now.get("text") or "")
        if by in (BY_STARTUP, BY_BOTH):
            text = _said(text, f"The limit is on the whole {ctx.noun}, to the app's reportFullyDrawn, not on "
                               "its first frame.")
        out.append({"id": "budget", "attention": now.get("level") or plain.NOT_CHECKED,
                    "title": title, "text": text})
    if ctx.enough and stats.cut(ctx.nb, ctx.na) is None:
        out.append({"id": "few_runs", "attention": plain.WORTH_A_LOOK,
                    "title": _NOTE_TITLES["Not certain check by check yet."],
                    "text": _uncertain(ctx.noun, ctx.nb, ctx.na)})
    # The warnings' ids go with the note, for a reader that is not a person:
    # the GitHub Action's `unlike` output is this list (#535).
    unlike, ids = [], []
    for warning in cmp.get("warnings") or []:
        said = _UNLIKE.get(warning.get("id"))
        if said is None:
            continue
        if warning["id"] == "config" and anchors:
            said = f"the config changed the window's {' and '.join(anchors)}"
        if warning["id"] not in ids:
            ids.append(warning["id"])
        if said not in unlike:
            unlike.append(said)
    if unlike and cmp.get("comparable", True):
        things = "one thing" if len(unlike) == 1 else f"{len(unlike)} things"
        out.append({"id": "unlike", "attention": plain.WORTH_A_LOOK,
                    "title": _NOTE_TITLES["Not recorded alike."],
                    "text": f"Besides the app, {things} differed between the two: {'; '.join(unlike)}. "
                            "A time can move for that reason alone. The technical comparison says more.",
                    "warnings": ids})
    named = _one_side_note(cmp.get("names") or {}, ctx)
    if named is not None:
        out.append(named)
    return out


# A note's title, by its English: the message a page says it with.
_NOTE_TITLES = {english: Said(key, english) for key, english in (
    ("cmp.note.still_over", "Still over the limit."), ("cmp.note.over", "Over the limit."),
    ("cmp.note.within", "Within the limit."), ("cmp.note.uncertain", "Not certain check by check yet."),
    ("cmp.note.unlike", "Not recorded alike."), ("cmp.note.one_side", "Work only one side has."),
    ("cmp.note.too_few.launch", "Too few launches to tell."), ("cmp.note.too_few.run", "Too few runs to tell."),
    ("cmp.note.too_few.recording", "Too few recordings to tell."),
    ("cmp.note.drew_none.after", "No frames drawn after."), ("cmp.note.drew_none.before", "No frames drawn before."),
    ("cmp.note.drew_none.both", "No frames drawn on either side."))}
# A note's text that says one thing, by its English.
_NOTE_TEXTS = {english: Said(key, english) for key, english in (
    ("cmp.note.drew_none_text", "There are no late frames to judge it by: read the checks below."),)}
# The note of a side that drew no frames: its title, by the side; its title
# says the fact, and its text what follows from it.
_DREW_NONE = {"after": "No frames drawn after.", "before": "No frames drawn before.",
              "both": "No frames drawn on either side."}


def _uncertain(noun: str, nb: int, na: int) -> Said:
    """The note of launches enough for a verdict and too few for `compare`'s
    Holds column: "3 launches before and 3 after are too few to say …"."""
    side = _a_side(noun, nb, na)
    return Said("cmp.note.uncertain_text", f"{side[0].upper() + side[1:]} are too few to say which single changes "
                "hold. It takes four a side, or three against five.",
                side=Said(_A_SIDE.get(noun, "cmp.note.a_side"), side[0].upper() + side[1:], n=nb, k=na))


# The launches a side, in the note above: three or more on each, by the noun.
_A_SIDE = {"launch": "cmp.note.a_side", "run": "cmp.said.a_side.run", "recording": "cmp.said.a_side.recording"}


def said_notes(reading: dict[str, Any]) -> list[dict[str, Any]]:
    """The reading's notes as a page says them (#1589): each title, and the
    text of the note of the limit and of the one on launches too few to say
    which single changes hold, as a `words.Said` read anew from the
    reading's facts, where those say the English the reading keeps, to the
    letter. `comparison.json` keeps the English alone; a note whose facts say
    otherwise, or that the facts cannot say, keeps its English. Under a
    second on both sides, the note of the limit says the time in whole
    milliseconds, as the verdict above it does (#1647)."""
    w = reading.get("window") or {}
    noun = str(w.get("noun") or "launch")
    after, budget = _number((w.get("after") or {}).get("ms")), _number(w.get("budget_ms"))
    before = _number((w.get("before") or {}).get("ms"))
    runs = [(w.get(k) or {}).get("runs") for k in ("before", "after")]
    out = []
    for note in reading.get("notes") or []:
        note = dict(note)
        title, text = str(note.get("title") or ""), str(note.get("text") or "")
        note["title"] = _NOTE_TITLES.get(title, title)
        fresh: Any = None
        if note.get("id") == "budget" and after and budget:
            fresh = plain.limit_said(noun, after, budget)[2]
            if str(fresh) == text:
                # Under a head in whole milliseconds, the note says the time in them too; and under its
                # bold "Within the limit." the facts alone (#1647).
                ms = bool(before) and max(before, after) < 1000
                fresh = plain.limit_said(noun, after, budget, in_ms=ms, note=True)[2]
                text = str(fresh)
        elif title == "Not certain check by check yet." and all(isinstance(r, int) for r in runs):
            fresh = _uncertain(noun, runs[0], runs[1])
        elif text in _NOTE_TEXTS:
            fresh = _NOTE_TEXTS[text]
        note["text"] = fresh if fresh is not None and str(fresh) == text else text
        out.append(note)
    return out


# How many names of each side the note below says by name, and how it ends.
NAMES_SAID = 3
NAMES_TAIL = " No check reads these, so no check moves for them; `echolot compare --names` lists them all."


def _one_side_note(names: dict[str, Any], ctx: _Ctx) -> dict[str, str] | None:
    """The names in every launch of one side, or all but one of five or
    more, and in none of the other (#610).

    No check reads them, so no check below moves for them, and they are
    often the one sign of what the change did: a method compiled only once
    it became hot names the code it is in.

    How many launches a side's names were in is read from each row's
    `runs`, the `4/5` of the table, and said of all of them, the ones past
    `NAMES_SAID` too (#851): "in every launch after" of a name one launch
    after did not have was read as a wait every launch made.
    """
    parts = []
    for side, other in (("after", "before"), ("before", "after")):
        rows = names.get(side) or []
        if not rows:
            continue
        lead, missed = _one_side_runs(rows, side, ctx)
        said = ", ".join(f"`{r['name']}` ({plain.hum(r['total_ms'])} a {ctx.noun}"
                         + (f" in {missed[i][0]} of {missed[i][1]}" if i in missed else "")
                         + (f", {r['threads']}" if r.get("threads") else "") + ")"
                         for i, r in enumerate(rows[:NAMES_SAID]))
        more = f", and {len(rows) - NAMES_SAID} more" if len(rows) > NAMES_SAID else ""
        parts.append(f"{lead} and in none {other}: {said}{more}.")
    if not parts:
        return None
    return {"id": "names", "attention": plain.WORTH_A_LOOK,
            "title": _NOTE_TITLES["Work only one side has."], "text": " ".join(parts) + NAMES_TAIL}


def _one_side_runs(rows: list[dict[str, Any]], side: str,
                   ctx: _Ctx) -> tuple[str, dict[int, tuple[int, int]]]:
    """How many launches of `side` a note's names were in, as the sentence
    opens, and the names it says that were not in every one, by their place
    in `rows`, with their `(k, n)`.

    `compare` lists a name in all of a side's runs, or all but one from
    `compare.NAMES_ALL_BUT_ONE`: "In every launch after", "In 4 of 5
    launches after" when that is all of them, and when the two mix, "In
    every launch after, or all but one," with each name that missed one
    said `in 4 of 5`. A row with no `runs` is of a report from one run, in
    every one of them."""
    seen = [plain.found_in(r) for r in rows]
    short = [s for s in seen if s is not None and s[0] < s[1]]
    if not short:
        return f"In every {ctx.noun} {side}", {}
    if len(short) == len(rows) and len(set(short)) == 1:
        k, n = short[0]
        return f"In {k} of {n} {ctx.plural} {side}", {}
    missed = {i: s for i, s in enumerate(seen[:NAMES_SAID]) if s is not None and s[0] < s[1]}
    most = max(n - k for k, n in short)
    if most == 1 and len(short) < len(rows):
        return f"In every {ctx.noun} {side}, or all but one,", missed
    n = max(n for _, n in short)
    return f"In {n - most} or more of {n} {ctx.plural} {side}", missed


# ---------------------------------------------------------------------------
# one check


def _moved(b: dict[str, Any], a: dict[str, Any], ctx: _Ctx) -> tuple[bool, str]:
    """Whether a check's sum moved, and when not, why not: `few` launches, a
    `share` of itself or of the `launch` that is too small, or launches that
    `overlap`. A side with nothing found is nothing in every launch."""
    bm, am = b["ms"] or 0.0, a["ms"] or 0.0
    if not ctx.enough:
        return False, "few"
    gap = abs(am - bm)
    if gap < max(compare.FLOOR_MS, SHARE * max(am, bm)):
        return False, "share"
    if gap < LAUNCH_SHARE * ctx.window_ms:
        return False, "launch"
    lower, higher = (a, b) if am < bm else (b, a)
    if not lower.get("high_ms", 0.0) < higher.get("low_ms", 0.0):
        return False, "overlap"
    return True, ""


def _for_sure(row: dict[str, Any], ctx: _Ctx) -> dict[str, Any] | None:
    """A finding of the comparison that moved for sure in a window that runs
    to the end of the recording (`ROW_MS`), as the reading says it; None for
    any other. Of the main thread's own time (`on_main`, as the table's
    order reads it, and not of a check in `_TALLIES`), with three runs a
    side or more, and either on both sides, its move holding and `ROW_MS` or
    more by the medians, or on one side only, in every run of it, and
    `ROW_MS` or more in each."""
    if not (ctx.opened and ctx.enough and row.get("on_main")) or row.get("detector") in _TALLIES:
        return None
    metric = str(row.get("metric") or "total_ms")
    b, a = row.get("before") or {}, row.get("after") or {}
    out = {"location": row.get("location"), "change": row.get("change"),
           "before_ms": _number(b.get(metric)), "after_ms": _number(a.get(metric))}
    if row.get("change") in (compare.APPEARED, compare.VANISHED):
        # The side it is on: every run of it, and the least of them.
        face, ms = (a, out["after_ms"]) if row.get("change") == compare.APPEARED else (b, out["before_ms"])
        seen, least = plain.found_in(face), _number(face.get("min"))
        if seen is None or seen[0] != seen[1] or ((ms or 0.0) if least is None else least) < ROW_MS:
            return None
        return out
    shift = row.get("shift") or {}
    if row.get("holds") is not True or abs(_number(row.get("delta_ms")) or 0.0) < ROW_MS:
        return None
    return {**out, "low_ms": shift.get("low_ms"), "high_ms": shift.get("high_ms")}


def _finding_said(found: dict[str, Any], noun: str, title: Any = None) -> Said:
    """One finding that moved for sure, in a clause: what it was before and
    after, in whole milliseconds as `_ms` says a move (`hum` said 137 ms
    and 509 ms as 0.1 s and 0.5 s), and its range; `title`, its check's,
    in brackets after its name, as the verdict says it."""
    code = f"`{found['location']}`"
    name = code + (f" ({title})" if title else "")
    keys = _CLAUSES_TITLED if title else _CLAUSES
    if found["change"] in (compare.APPEARED, compare.VANISHED):
        new = found["change"] == compare.APPEARED
        amount = _ms(found["after_ms" if new else "before_ms"])[1:]
        english = (f"{name} is new, in every {noun} after: {amount} a {noun}" if new else
                   f"{name} is gone, from every {noun} before: {amount} a {noun}")
        return Said(keys[("new" if new else "gone", noun)], english, code=code, title=title, amount=amount)
    was, now = _ms(found["before_ms"])[1:], _ms(found["after_ms"])[1:]
    low, high = _ms(found["low_ms"]), _ms(found["high_ms"])
    return Said(keys["went"], f"{name} went from {was} to {now}, a move that holds: {stats.CONFIDENCE_PCT}% sure, "
                              f"between {low} and {high}",
                code=code, title=title, was=was, now=now, pct=stats.CONFIDENCE_PCT, low=low, high=high)


# The clauses of `_finding_said`, by how the finding moved and the noun of
# the window: a check's own, and the verdict's, which name the check.
_CLAUSES = {"went": "cmp.said.clause.went",
            ("new", "launch"): "cmp.said.clause.new.launch", ("gone", "launch"): "cmp.said.clause.gone.launch",
            ("new", "run"): "cmp.said.clause.new.run", ("gone", "run"): "cmp.said.clause.gone.run",
            ("new", "recording"): "cmp.said.clause.new.recording",
            ("gone", "recording"): "cmp.said.clause.gone.recording"}
_CLAUSES_TITLED = {"went": "cmp.verdict.clause.went",
                   ("new", "launch"): "cmp.verdict.clause.new.launch",
                   ("gone", "launch"): "cmp.verdict.clause.gone.launch",
                   ("new", "run"): "cmp.verdict.clause.new.run", ("gone", "run"): "cmp.verdict.clause.gone.run",
                   ("new", "recording"): "cmp.verdict.clause.new.recording",
                   ("gone", "recording"): "cmp.verdict.clause.gone.recording"}


def _findings_said(said: list[Any]) -> Said:
    """Clauses of `_finding_said`, at most `NAMES_SAID` of them, and how
    many more there are."""
    more = len(said) - NAMES_SAID
    tail = [Said("cmp.said.more", f"and {more} more", n=more)] if more > 0 else []
    return joined([*said[:NAMES_SAID], *tail], "; ")


def _findings(rows: list[dict[str, Any]]) -> dict[str, int]:
    gone = sum(1 for r in rows if r["change"] == compare.VANISHED)
    new = sum(1 for r in rows if r["change"] == compare.APPEARED)
    return {"gone": gone, "new": new, "kept": len(rows) - gone - new}


def _turnover(found: dict[str, int]) -> str:
    """` 5 of its findings are gone, 1 is new.`, or nothing when none came or went."""
    gone, new = found["gone"], found["new"]
    if gone and new:
        return f" {gone} of its findings {'is' if gone == 1 else 'are'} gone, {new} {'is' if new == 1 else 'are'} new."
    if gone:
        return f" {gone} of its findings {'is' if gone == 1 else 'are'} gone."
    if new:
        return f" {_counted(new, 'finding is', 'findings are')} new."
    return ""


def _amount(side: dict[str, Any]) -> str:
    """A side's sum as a sentence has it. Findings that add up to nothing are
    ones no typical launch has: each was in a minority of the launches."""
    if side["ms"] is None:
        return "nothing"
    return plain.hum(side["ms"]) if side["ms"] > 0 else "next to nothing"


def _at_times(b: dict[str, Any], a: dict[str, Any], ctx: _Ctx) -> str:
    """` What it finds now is not in every launch.`, for a sum of nothing."""
    before, now = b["ms"] == 0, a["ms"] == 0
    if before and now:
        return f" What it found, before and now, was not in every {ctx.noun}."
    if before:
        return f" What it found before was not in every {ctx.noun}."
    if now:
        return f" What it finds now is not in every {ctx.noun}."
    return ""


def _sentence(movement: str, why: str, b: dict[str, Any], a: dict[str, Any],
              found: dict[str, int], clean: str, ctx: _Ctx) -> str:
    """What changed, in a sentence or two."""
    if movement == FINE_BOTH:
        return clean
    if movement == NOT_COMPARED:
        return f"{why} Added up, what it found was {_amount(b)} before and {_amount(a)} after."
    if movement == NOT_CHECKED:
        when = "either time" if b["blind"] and a["blind"] else "after" if a["blind"] else "before"
        reason = (a["reason"] if a["blind"] else None) or b["reason"] or plain._COULD_NOT
        return f"Not checked {when}, so there is nothing to compare. {reason}"
    if movement == GONE:
        return f"This check finds nothing now. Before: {b['found']}"
    if movement == NEW:
        return f"This check found nothing before. Now: {a['found']}"
    if movement in (BETTER, WORSE):
        return (f"Added up, what this check found went from {_amount(b)} to {_amount(a)}."
                + _turnover(found) + _at_times(b, a, ctx))
    # No move that can be called, and the reason in words.
    short = f"{_few(ctx)} to call that a change." if why == "few" else None
    if b["ms"] is None or a["ms"] is None:
        had, lead = ((b, "This check finds nothing now. Before it found") if a["ms"] is None else
                     (a, "This check found nothing before. Now it finds"))
        if short:
            return f"{lead} {_amount(had)}. {short}"
        if had["ms"] == 0:
            return f"{lead} something, but not in every {ctx.noun}, so that is not counted as a change."
        return f"{lead} {_amount(had)}. That is too small, or in too few of the {ctx.plural}, to call a change."
    lead = f"Added up, what this check found was {_amount(b)} before and {_amount(a)} after."
    if short:
        return f"{lead} {short}"
    if why == "overlap":
        return (f"{lead} Single {ctx.plural} of the two sides overlap, so it is not counted as a change."
                + _at_times(b, a, ctx))
    said = ""
    if _amount(b) != _amount(a):
        said = (f" A change under {SHARE:.0%} is not counted." if why == "share" else
                f" That is under {LAUNCH_SHARE:.0%} of the {ctx.noun}, which is not counted.")
    return lead + said + _turnover(found) + _at_times(b, a, ctx)


def _drawn_on_one_side(before: dict[str, Any], after: dict[str, Any]) -> str | None:
    """The side whose app drew none of its frames in the window, when the
    other side drew (`plain.none_drawn`); None when both drew, or neither.

    `frame_jank` on that side had nothing to judge, so it cannot be held
    against the other: its silence there is no fix, and the other side's
    silence is not "fine both times" (#1271). Two sides that both drew none
    say the report's own sentence once, as fine both times. The `frames`
    warning of a frame-paced window (#566) needs frames on both sides, so
    it says nothing of such a pair, and this is said once, here."""
    b, a = plain.none_drawn(before), plain.none_drawn(after)
    if b == a:
        return None
    return "before" if b else "after"


def _drew_none(side: str, b: dict[str, Any], a: dict[str, Any], db: dict[str, Any] | None,
               da: dict[str, Any] | None) -> str:
    """`frame_jank` where `side` drew none of the app's frames: that side's
    sentence, and what the other side's report said of its frames."""
    other, face, det = ("before", b, db) if side == "after" else ("after", a, da)
    said = face["found"] if face["findings"] and face["found"] else _texts(det)[2]
    lead = plain.NONE_DRAWN[0].lower() + plain.NONE_DRAWN[1:]
    return f"{side.capitalize()}, {lead} {other.capitalize()}: {said}"


def _few(ctx: _Ctx) -> str:
    if max(ctx.nb, ctx.na) == 1:
        return f"One {ctx.noun} a side is too few"
    return f"{ctx.a_side[0].upper() + ctx.a_side[1:]} are too few"


def _check(did: str, db: dict[str, Any] | None, da: dict[str, Any] | None,
           rows: list[dict[str, Any]], ctx: _Ctx, held: str | None = None,
           drew_none: str | None = None) -> dict[str, Any]:
    """`held` is why the check is not compared, though it looked both times;
    `drew_none`, the side where the app drew no frames for `frame_jank` to
    judge (`_drawn_on_one_side`)."""
    under = (_under(rows, "before"), _under(rows, "after"))
    b, a = _side(db, ctx.nb, under[0]), _side(da, ctx.na, under[1])
    title, why_it_matters, clean = _texts(da if da is not None else db)
    found = _findings(rows)
    why = ""
    if b["blind"] or a["blind"]:
        movement = NOT_CHECKED
    elif drew_none:
        movement = NOT_COMPARED
    elif b["ms"] is None and a["ms"] is None:
        movement = FINE_BOTH
    elif held:
        movement, why = NOT_COMPARED, held
    else:
        moved, why = _moved(b, a, ctx)
        if not moved:
            movement = NO_CHANGE
        elif (a["ms"] or 0.0) < (b["ms"] or 0.0):
            movement = GONE if a["ms"] is None else BETTER
        else:
            movement = NEW if b["ms"] is None else WORSE
    text = (_drew_none(drew_none, b, a, db, da) if movement == NOT_COMPARED and drew_none
            else _sentence(movement, why, b, a, found, clean, ctx))
    main = None
    parts = _threads(did, db, da, ctx, under) if movement not in (NOT_CHECKED, FINE_BOTH, NOT_COMPARED) else None
    if parts:
        mb, ma = parts["main"]["before"], parts["main"]["after"]
        if _moved(mb, ma, ctx)[0]:
            way = BETTER if (ma["ms"] or 0.0) < (mb["ms"] or 0.0) else WORSE
            # The whole check's way, gone a kind of better and new of worse.
            if {BETTER: BETTER, GONE: BETTER, WORSE: WORSE, NEW: WORSE}.get(movement) != way:
                rb, ra = parts["rest"]["before"], parts["rest"]["after"]
                movement, main = way, {"before": mb["ms"], "after": ma["ms"]}
                text = (f"On the main thread, what this check found went from {_amount(mb)} to "
                        f"{_amount(ma)}. On the other threads, added up, it went from {_amount(rb)} to "
                        f"{_amount(ra)}.")
    # A check that did not move, in a window as long as the recording, says
    # the findings in it that did (`ROW_MS`): its sum carries seconds of
    # other work, and one screen's block is lost in them (#1122).
    sure = [f for f in (_for_sure(r, ctx) for r in rows) if f] if movement == NO_CHANGE else []
    if sure:
        text = (f"{text} But {_in_words(len(sure), 'finding', 'findings')} moved for sure: "
                f"{_findings_said([_finding_said(f, ctx.noun) for f in sure])}.")
    for side in (b, a):
        for key in ("low_ms", "high_ms", "blind"):
            side.pop(key, None)
    out = {"id": did, "title": title, "why": why_it_matters, "movement": movement, "text": text,
           "before": b, "after": a, "findings": found}
    if main:
        out["main"] = main
    if movement == NO_CHANGE:
        # Why a sum that moved is not called a change, as `_moved` says it:
        # a page that shows the two sums says it beside them.
        out["uncounted"] = why
    if sure:
        out["findings_moved"] = sure
    return out


# The order of a list: what got worse, what got better, what did not move,
# and the checks with nothing to say. Gone is a kind of better, new of worse.
_RANK = {WORSE: 0, NEW: 0, BETTER: 1, GONE: 1, NO_CHANGE: 2, NOT_COMPARED: 2, FINE_BOTH: 3, NOT_CHECKED: 4}


def _order(check: dict[str, Any], place: int) -> tuple:
    """Within a kind, the largest move first; then as the reports list them.
    A check judged by its main thread's rows moved by as much as they did.
    Of the checks that did not move, one with a finding that moved for sure
    comes first, whatever its sum did (#1122)."""
    sides = check.get("main") or {k: check[k]["ms"] for k in ("before", "after")}
    b, a = sides["before"] or 0.0, sides["after"] or 0.0
    return _RANK[check["movement"]], not check.get("findings_moved"), -abs(a - b), -max(a, b), place


# ---------------------------------------------------------------------------
# the reading


def _with_said(report: dict[str, Any]) -> dict[str, Any]:
    """The report with what each check found as the messages a page says it
    with (`plain.said_plain`), where a report read from its file holds it
    as a plain string: a side keeps them beside its English (`_side`). The
    report itself is not touched."""
    dets = report.get("detectors") or []
    if all(isinstance((d.get("plain") or {}).get("found"), Said) or not (d.get("plain") or {}).get("found")
           for d in dets if isinstance(d, dict)):
        return report
    ctx = plain._Ctx(report)
    out = []
    for det in dets:
        if isinstance(det, dict) and isinstance(det.get("plain"), dict):
            fresh = plain.said_plain(det, report, ctx).get("found")
            det = {**det, "plain": {**det["plain"], "found": fresh}} if isinstance(fresh, Said) else det
        out.append(det)
    return {**report, "detectors": out}


def read(before: dict[str, Any], after: dict[str, Any], cmp: dict[str, Any]) -> dict[str, Any]:
    """The plain reading of a comparison: `cmp` is `compare.build` of the two
    reports. Nothing here reads a clock, so the same two reports give the same
    reading."""
    before, after = _with_said(_read(before)), _with_said(_read(after))
    ctx = _Ctx(before, after)
    first = _first_frame(before, after, cmp)
    verdict = _verdict(before, after, cmp, ctx, first)
    anchors = compare.anchors_moved(before, after) if verdict.get("movement") in _REACH else []
    if anchors:
        verdict = _window_changed(verdict, before, after, ctx)
    budget = _number((after.get("verdict") or {}).get("budget_ms"))
    out: dict[str, Any] = {
        # What the two reports are of, as they name it: a page's heading.
        "scenario": after.get("scenario") or before.get("scenario"),
        "process": (after.get("window") or {}).get("process") or (before.get("window") or {}).get("process"),
        "verdict": verdict,
        "window": {"noun": ctx.noun, "before": _window_side(before), "after": _window_side(after),
                   "budget_ms": budget},
        "notes": _notes(before, after, cmp, ctx, verdict.get("by"), anchors),
        "checks": [],
    }
    if first:
        # The first frame of a launch that runs past it, beside the whole:
        # a page draws the two lines the verdict is read from.
        out["window"]["startup"] = {"before": first[0], "after": first[1]}
    if not cmp.get("comparable", True):
        # Two apps, or two stretches: no check of one is a change in the other.
        return out
    by_before = {d.get("id"): d for d in before.get("detectors") or []}
    by_after = {d.get("id"): d for d in after.get("detectors") or []}
    by_check: dict[Any, list[dict[str, Any]]] = {}
    for row in cmp.get("rows") or []:
        by_check.setdefault(row.get("detector"), []).append(row)
    held = _held(before, after, cmp)
    drew_none = _drawn_on_one_side(before, after)
    checks = []
    for place, did in enumerate([*by_before, *(k for k in by_after if k not in by_before)]):
        why = held if isinstance(held, str) or held is None else held.get(str(did))
        check = _check(str(did), by_before.get(did), by_after.get(did), by_check.get(did, []), ctx, why,
                       drew_none if did == "frame_jank" else None)
        checks.append((_order(check, place), check))
    out["checks"] = [check for _, check in sorted(checks, key=lambda pair: pair[0])]
    _with_checks(verdict, out["checks"], ctx)
    return out


# The ways a check can move that are called a change, each as the verdict says it.
_WAY = {WORSE: "worse", NEW: "new", BETTER: "better", GONE: "gone"}


def _with_checks(verdict: dict[str, Any], checks: list[dict[str, Any]], ctx: _Ctx) -> None:
    """A verdict of no clear change names the checks that did move (#920).

    The window is a sum of everything in it, and work after startup or work
    that overlaps a block can hide a move inside it: a 500 ms wait joined
    on the main thread in a library's `onCreate` grew a launch that ended
    on `reportFullyDrawn` by 7%, under the fifth, while two checks went
    0.9 s to 1.3 s and 0.3 s to 0.7 s, every launch of one side past every
    launch of the other. The headline said "No clear change" over a list
    with two checks worse. The verdict stays no change: a move under the
    fifth is not called one, for the reason `SHARE` gives. It says the
    checks that moved, so that the headline and the list agree.

    A window that moved slower or faster, short of a change, names them too,
    as where that time went: 150 ms planted in `Application.onCreate` is the
    158 ms the launch took longer and the 0.2 s to 0.4 s of what runs before
    the first screen (#1076).

    In a window as long as the recording it names the findings that moved
    for sure in checks that did not, as well (`ROW_MS`): a 400 ms block in
    one screen of a journey grew its row ×3.7 in every run while the check
    it is in moved under a fifth (#1122)."""
    held = verdict.get("movement") in (SLOWER, FASTER)
    if not held and (verdict.get("movement") != NO_CHANGE or verdict.get("headline") != "No clear change"):
        return
    moved = [c for c in checks if c["movement"] in _WAY]
    sure = [(c, f) for c in checks for f in c.get("findings_moved") or []]
    if not moved and not sure:
        return
    if moved:
        verdict["checks_moved"] = [c["id"] for c in moved]
    if sure:
        verdict["findings_moved"] = [{"check": c["id"], **f} for c, f in sure]
    if not held:
        what = [_in_words(len(moved), "check", "checks") if moved else "",
                _in_words(len(sure), "finding", "findings") if sure else ""]
        verdict["headline"] = f"No clear change in the {ctx.noun}, but {' and '.join(w for w in what if w)} moved"

    def said(c: dict[str, Any]) -> str:
        sides = c.get("main") or {k: c[k]["ms"] for k in ("before", "after")}
        b, a = ({"ms": sides[k]} for k in ("before", "after"))
        return f"{c['title']}, {_WAY[c['movement']]}: {_amount(b)} to {_amount(a)}"
    parts = []
    if moved:
        which = "this check" if len(moved) == 1 else "these checks"
        lead = f"{which[0].upper()}{which[1:]} moved with it" if held else f"But {which} moved"
        parts.append(f"{lead}, every {ctx.noun} of one side past every {ctx.noun} of the other: "
                     + "; ".join(said(c) for c in moved) + ".")
    if sure:
        where = "a check" if len({c["id"] for c, _ in sure}) == 1 else "checks"
        parts.append(f"{'And' if moved else 'But'} {_in_words(len(sure), 'finding', 'findings')} moved for sure, "
                     f"in {where} that did not: "
                     + _findings_said([_finding_said(f, ctx.noun, c["title"]) for c, f in sure]) + ".")
    but = " ".join(parts)
    measured = f"Measured on {ctx.a_side}."
    text = str(verdict.get("text") or "")
    if text.endswith(measured):
        verdict["text"] = _said(text[:-len(measured)].rstrip(), but, measured)
    else:
        verdict["text"] = _said(text, but)


def annotate(cmp: dict[str, Any], before: dict[str, Any], after: dict[str, Any]) -> dict[str, Any]:
    """Writes the reading into a comparison, in place, under `plain`."""
    cmp["plain"] = read(before, after, cmp)
    return cmp


# ---------------------------------------------------------------------------
# for a terminal

LABEL = {BETTER: "BETTER", WORSE: "WORSE", NO_CHANGE: "NO CHANGE", GONE: "GONE", NEW: "NEW",
         FINE_BOTH: "FINE BOTH TIMES", NOT_CHECKED: "NOT CHECKED", NOT_COMPARED: "NOT COMPARED",
         SLOWER: "SLOWER", FASTER: "FASTER"}
_NOTE_MARK = {plain.NEEDS_ATTENTION: "!", plain.WORTH_A_LOOK: "~", plain.FINE: "ok"}


def render(reading: dict[str, Any], width: int | None = None) -> str:
    """The reading as a list a person reads: the verdict, its notes, the
    checks that found something on either side, and the rest as a count."""
    width = width or max(60, min(100, shutil.get_terminal_size((100, 24)).columns))

    def wrap(text: str, first: str, rest: str) -> list[str]:
        return textwrap.wrap(text, width=width, initial_indent=first,
                             subsequent_indent=rest) or [first.rstrip()]

    v = reading["verdict"]
    label = LABEL.get(v["movement"]) or str(v["movement"]).upper().replace("_", " ")
    lines = wrap(f"{v['headline']}. {v['text']}", f"{label:<14}", " " * 14)
    if reading["notes"]:
        lines.append("")
    for note in reading["notes"]:
        mark = _NOTE_MARK.get(note["attention"], "-")
        lines += wrap(f"{note['title']} {note['text']}", f" {mark:<2} ", "    ")
    listed = [c for c in reading["checks"] if c["movement"] not in (FINE_BOTH, NOT_CHECKED)]
    if listed:
        lines.append("")
    for c in listed:
        lines.append(f" {LABEL[c['movement']]:<10} {c['title']}")
        lines += wrap(c["text"], " " * 12, " " * 12)
    fine = sum(1 for c in reading["checks"] if c["movement"] == FINE_BOTH)
    blind = sum(1 for c in reading["checks"] if c["movement"] == NOT_CHECKED)
    parts = []
    if fine:
        parts.append(f"ok {fine} {'check is' if fine == 1 else 'checks are'} fine both times")
    if blind:
        parts.append(f"-  {blind} could not be checked on one side or both")
    if parts:
        lines += ["", " " + "     ".join(parts)]
    return "\n".join(lines)
