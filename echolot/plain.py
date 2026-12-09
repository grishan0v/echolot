"""A report in plain words, for someone who has never opened a trace.

A report row is written for an agent that knows the tool:

    uninstrumented_cpu | arch_disk_io_0 | 486.78 | 3/3 | 99.0% of CPU outside slices

Three things come out of it here, and a model writes none of them: the same
report gives the same words every time.

  - three fixed texts per detector, kept in its .sql header beside `@title`
    and `@why`: what was checked, how it touches the app, and what a clean
    result says (`@plain_title`, `@plain_why`, `@plain_clean`);
  - one sentence about what was found, from a template per detector over its
    rows (`FOUND`), with a generic one for a detector that has none;
  - how much attention a detector needs, and a verdict for the whole.

The attention levels, one sentence each:

  needs attention   one thing the main thread spent or lost holds at least 15%
                    of the launch and at least 0.15 s, in every launch (time
                    it sat idle is not time it lost: see `_held`);
  worth a look      the check found something else: smaller, on another
                    thread, or not in every launch;
  a marker to move  the check found only a marker put one level off;
  fine              the check ran and found nothing above its limit;
  not checked       the check could not run on these recordings, or the report
                    is too old to say whether it could.

A check with rows reads its rows, whatever `checked` says: some of a set's
recordings may have lacked what it reads, and the rest have rows. Only an empty
check can be "not checked", and an empty one is "fine" only when its entry says
`checked: true`. An entry with no `checked` at all is from a report written
before echolot recorded it (#441): `analyze` always writes the key now.

A freeze the system itself recorded (`anr`) is always "needs attention".

Why the numbers are what they are is in the comments by `SHARE` and
`FLOOR_MS`, and why only the main thread's own time can be red is by
`on_main`. The verdict is the launch against `scenario.budget_ms`.

`annotate` writes the result into report.json: per detector `plain` and
`attention`, at the top `verdict`. `render` is the same thing as a list for a
terminal, `echolot report --plain`.
"""

from __future__ import annotations

import copy
import math
import re
import shutil
import sys
import textwrap
from fnmatch import fnmatchcase
from pathlib import Path
from typing import Any, Callable

from . import launch as launch_mod
from .merge import metric_of, said_surfaces
from .tp import load_detectors
from .words import Figure, Said, Time, joined
from .words import counted as _count

NEEDS_ATTENTION = "needs_attention"
WORTH_A_LOOK = "worth_a_look"
FINE = "fine"
NOT_CHECKED = "not_checked"
# A check whose only rows are near misses of `repeated_work`: advice on where
# a marker sits, not a finding, and not a reason to send it to an agent (#556).
MOVE_MARKER = "move_marker"
LEVELS = (NEEDS_ATTENTION, WORTH_A_LOOK, MOVE_MARKER, FINE, NOT_CHECKED)
# The verdict of a report without a time limit: nothing to hold the window
# against. Its own word, since "not checked" is what a check that could not
# run says (#556).
NO_LIMIT = "no_limit"

# What a row has to hold to need attention: this share of the launch, and at
# least this many milliseconds.
#
# The share is the prototype's 15%. It separated the two causes of a slow first
# launch from the rest, and every red row on the problem launches measured at
# least 280 ms. On its own it is not enough: every launch has a biggest piece,
# and in a short one the biggest piece is a large share. On 15 recordings of a
# healthy cold start (0.44 to 0.65 s) 15% alone marked a launch red 46% of the
# time on three recordings and 60% of the time on one; with the floor, 0% and
# 7%. A healthy launch's largest rows were 55 to 79 ms. The floor sits in the
# gap between those and the 280 ms of the smallest red row, on a log scale.
# Both numbers come from one app; a second app is where to check them next.
SHARE = 0.15
FLOOR_MS = 150.0

# The verdict's own words. Its levels are the checks' levels, for their
# colours, but it judges one thing, the window against the time limit, and
# the checks judge their rows: a red "Needs attention" above a list with no
# check that needs attention read as a contradiction (#824). So the headline
# says which limit it is about. Each word names its message, so that a page
# says it in the reader's language (#1513).
VERDICT_WORD = {NEEDS_ATTENTION: Said("plain.verdict.word.needs_attention", "Over the limit"),
                WORTH_A_LOOK: Said("plain.verdict.word.worth_a_look", "A little over"),
                FINE: Said("plain.verdict.word.fine", "Within the limit"),
                NO_LIMIT: Said("plain.verdict.word.no_limit", "No time limit"),
                NOT_CHECKED: Said("plain.verdict.word.not_checked", "Not checked")}


def verdict_word(level: Any) -> str:
    """What the verdict's level says, in words of the time limit."""
    return VERDICT_WORD.get(level) or str(level or "unknown").replace("_", " ").capitalize()


# The verdict: a launch up to a quarter over its budget is "worth a look", more
# is "needs attention". The median of three recordings of one healthy build
# moved from -4% to +14% (5th to 95th percentile), so a quarter is about twice
# the noise a median of three has.
OVER_BUDGET = 1.25

DETECTOR_DIR = Path(__file__).parent / "sql" / "detectors"

# The generic clean text, for a detector this version does not know.
_CLEAN = "It found nothing above its limit."

# Why an empty check did not look, when the entry has no reason of its own.
_OLD_REPORT = Said("plain.reason.old_report", "This report was written before echolot recorded whether a check "
                   "could run. Analyse the recordings again to find out.")
_FAILED = Said("plain.reason.failed", "It failed to run on these recordings.")
_COULD_NOT = Said("plain.reason.could_not", "It could not run on these recordings.")


# ---------------------------------------------------------------------------
# the fixed texts


def shipped_texts() -> dict[str, tuple[str, str, str]]:
    """Each shipped detector's three texts, by id, as its file says them now.

    Read again at every call, not kept: `load_detectors` keeps each file's
    parse while its text stays the same and costs about a millisecond, so a
    detector edited under a running `echolot ui` is on the next page it
    draws (#1156). A caller that asks for many detectors' texts at once
    reads them once and hands them to `fixed_texts`.
    """
    return {d.id: (d.plain_title, d.plain_why, d.plain_clean)
            for d in load_detectors(DETECTOR_DIR)}


def fixed_texts(det_id: str, title: str = "",
                shipped: dict[str, tuple[str, str, str]] | None = None) -> tuple[str, str, str]:
    """What was checked, how it touches the app, what a clean result says.

    From the .sql header of a shipped detector. A detector this version does
    not ship (a report from a newer one) gets its own title, no second text
    and a generic third: nothing here guesses what it means. `shipped` is
    what `shipped_texts` gave, for a caller asking about every detector of
    a report; without it the files are read for this one.
    """
    texts = (shipped_texts() if shipped is None else shipped).get(det_id)
    if texts and all(texts):
        return texts
    return (title or det_id, "", _CLEAN)


# ---------------------------------------------------------------------------
# numbers as a person says them


def hum(ms: float) -> str:
    """Milliseconds the way a person says them: 0.3 ms, 280 ms, 0.7 s, 12.4 s."""
    if ms >= 100:
        return f"{ms / 1000:.1f} s"
    if ms >= 1:
        return f"{ms:.0f} ms"
    return f"{ms:.1f} ms"


def _hum(ms: float) -> Time:
    """A row's time in a sentence of what a check found: as `hum` says it,
    and with its milliseconds, so a page can write it as its bars do."""
    return Time(hum(ms), ms)


def hum_apart(a: float, b: float) -> tuple[str, str]:
    """Two times said as `hum` says them, unless that makes two different
    times read alike: "takes 0.5 s, you allowed 0.5 s, 4% over" asks a reader
    which number to believe. Then both get the digits that tell them apart:
    whole milliseconds under a second ("479 ms" and "460 ms"), hundredths or
    thousandths of a second above ("1.22 s" and "1.24 s")."""
    said = hum(a), hum(b)
    if said[0] != said[1] or a == b:
        return said
    forms = (["{:.0f} ms", "{:.1f} ms"] if max(a, b) < 1000 else
             ["{s:.2f} s", "{s:.3f} s"]) + ["{:.2f} ms"]
    for form in forms:
        said = form.format(a, s=a / 1000), form.format(b, s=b / 1000)
        if said[0] != said[1]:
            break
    return said


def hum_limit(ms: float) -> str:
    """A time limit the way a person set it: in seconds from 100 ms on, with
    the digits it was given up to whole milliseconds ("0.25 s", "2.25 s",
    "0.5 s", "2.0 s"), not rounded to the tenth `hum` keeps. A limit typed
    as 0.25 s was said as "0.2 s" (#868)."""
    if ms >= 100:
        said = f"{ms / 1000:.3f}".rstrip("0")
        return f"{said}0 s" if said.endswith(".") else f"{said} s"
    return f"{ms:g} ms"


def hum_beside(ms: float, took_ms: float, limit_ms: float | None) -> str:
    """A time of the window said in the form the verdict says `took_ms` in
    against its limit (`hum_against`): the same unit and as many digits,
    where that form has more than `hum` gives. A comparison said the launch
    "went from 2.1 s to 1.4 s" and, a line below, "takes 1.42 s. You allowed
    0.52 s", one median in two ways (#1482). As `hum` without a limit, or
    where the verdict says `took_ms` as `hum` does."""
    if not limit_ms or limit_ms <= 0 or took_ms <= 0 or ms <= 0:
        return hum(ms)
    took = hum_against(took_ms, limit_ms, round(took_ms / limit_ms, 3))[0]
    if took == hum(took_ms):
        return hum(ms)
    number, unit = took.split(" ")
    digits = len(number.split(".")[1]) if "." in number else 0
    return f"{ms / 1000 if unit == 's' else ms:.{digits}f} {unit}"


def hum_pair(before: float, after: float, limit_ms: float | None = None) -> tuple[str, str]:
    """Two times of one window, before and after, as a comparison's verdict
    says them: whole milliseconds where both are under a second, "170 ms"
    and "400 ms", not a "0.2 s" and "0.4 s" whose share reads as +100% where
    it is +136% (#1643); otherwise in the form the verdict says the one after
    in against its limit (`hum_beside`), with the digits that tell two
    different times apart (`hum_apart`)."""
    if max(before, after) < 1000:
        for form in ("{:.0f} ms", "{:.1f} ms", "{:.2f} ms"):
            said = form.format(before), form.format(after)
            if said[0] != said[1] or before == after:
                return said
        return said
    said = hum_beside(before, after, limit_ms), hum_beside(after, after, limit_ms)
    return said if said[0] != said[1] or before == after else hum_apart(before, after)


def _ms_of(said: str) -> float:
    number, unit = said.split(" ")
    return float(number) * (1000 if unit == "s" else 1)


def _alike_apart(a: float, b: float) -> tuple[str, str]:
    """`hum_apart`'s forms for a time that reads as its limit, each form taken
    only where it says the limit exactly: "501 ms" and "500 ms", "2.251 s"
    and "2.250 s" (#709)."""
    forms = (["{:.0f} ms", "{:.1f} ms"] if max(a, b) < 1000 else
             ["{s:.2f} s", "{s:.3f} s"]) + ["{:.2f} ms"]
    for form in forms:
        said = form.format(a, s=a / 1000), form.format(b, s=b / 1000)
        if said[0] != said[1] and _ms_of(said[1]) == b:
            return said
    return said


def hum_against(took_ms: float, limit_ms: float, ratio: float) -> tuple[str, str]:
    """A time and its limit as the verdict says them: the limit as it was set
    (`hum_limit`), and the time with at least as many digits, and more where
    the two said would read alike, or where "… times as long" would not be
    their quotient: "takes 0.7 s, you allowed 0.25 s, 2.7 times as long" is
    2.8 by its own numbers (#868). A time of a second or more stays in
    seconds, to the thousandth where fewer digits would not do. `ratio` is
    `verdict.ratio`. A share over
    the limit ("25% over") is the key's, as before: under twice the limit the
    times keep the digits that tell them apart and no more."""
    limit = hum_limit(limit_ms)
    shown = limit.split(" ")[0]
    digits = len(shown.split(".")[1]) if limit.endswith(" s") and "." in shown else 1
    # A second or more is said in seconds, as the limit beside it is:
    # "1005 ms" beside "0.3 s" reads as two units for one scale.
    tries = ([f"{took_ms / 1000:.{d}f} s" for d in range(digits, 4)] if took_ms >= 100 else []) \
        + ([f"{took_ms:.0f} ms", f"{took_ms:.1f} ms", f"{took_ms:.2f} ms"] if took_ms < 1000 else [])
    for took in tries:
        a, b = _ms_of(took), _ms_of(limit)
        if a == b and took_ms != limit_ms:
            return _alike_apart(took_ms, limit_ms)
        if took_ms <= limit_ms:
            if a <= b:
                return took, limit
            continue
        if a <= b or b <= 0:
            continue
        if ratio >= 2 and f"{a / b:.1f}" != f"{ratio:.1f}":
            continue
        return took, limit
    return tries[-1], limit


def kernel_name(report: dict[str, Any]) -> str:
    """The name the kernel gives the report's main thread: it keeps 15
    characters of a thread's name, and the main thread of an app carries the
    last 15 of its process's. Empty when the report names no process."""
    return str((report.get("window") or {}).get("process") or "")[-15:]


class _Ctx:
    """What a sentence needs to know about the report it is read from."""

    def __init__(self, report: dict[str, Any]):
        window = report.get("window") or {}
        self.window_ms = float(window.get("duration_ms") or 0)
        self.main = kernel_name(report)
        # A window that is the launch, or that opens on the app's startup,
        # is a launch; any other stretch is a run. The trace holds a startup
        # whenever collect started the app, and a page load or a scroll
        # recorded after it was called a launch (#927).
        self.kind = "launch" if is_launch_window(window) else "run"
        # What a share is a share of. A window whose anchor missed is the
        # recording, whatever the scenario is (#557): "56% of the launch" of
        # such a window is a share of something that is not the launch. The
        # whole trace is the recording by name (#519).
        self.noun = ("recording" if _missed(window) or launch_mod.is_whole(window)
                     else self.kind)
        # The frames drawn in the window, the median over the repeats; None
        # without a frame timeline, or in a report written before it was kept.
        frames = window.get("frames") or {}
        drawn = frames.get("count")
        self.frames = round(float(drawn)) if drawn else None
        # The frames the app made late, `frame_jank`'s Self Jank frames, the
        # median over the repeats as `compare` reads it, and in how many of
        # them there were any; None in a report written before it was kept.
        late = frames.get("late")
        self.late = late if isinstance(late, (int, float)) else None
        values = frames.get("late_values") or []
        seen = found_in(frames) if values else None
        self.late_runs = (sum(1 for v in values if v), seen[1]) if seen else None

    @property
    def plural(self) -> str:
        return self.noun + ("es" if self.noun == "launch" else "s")


def is_launch_window(window: dict[str, Any]) -> bool:
    """Is the window the app's launch: built from the launch (`window:
    launch`), or opened at or after the start of the app's startup and
    sharing time with it, as a window from `bindApplication` does? Not a
    window that opens after the startup ended, nor one that opens before the
    app was started, such as one with no start anchor (#927)."""
    if launch_mod.is_launch(window):
        return True
    startup = window.get("startup")
    if not isinstance(startup, dict):
        return False
    began, shared = startup.get("from_window_start_ms"), startup.get("in_window_ms")
    if not all(isinstance(x, (int, float)) and not isinstance(x, bool) for x in (began, shared)):
        # A startup that does not say where it sits against the window, as
        # in a report written before it did: a launch, as it was read then.
        return True
    return shared > 0 and began <= 0


def _anchors(window: dict[str, Any]) -> list[dict[str, Any]]:
    return [a for a in (window.get("start_anchor"), window.get("end_anchor")) if isinstance(a, dict)]


def _missed(window: dict[str, Any]) -> bool:
    """Did an anchor of the window find nothing, in any repeat, or leave the
    window open to the end of the recording? Then the window, in those
    repeats, is the recording and not the scenario."""
    return any(a.get("missed") or not a.get("matches") or a.get("unfinished")
               for a in _anchors(window))


def _closed(window: dict[str, Any]) -> bool:
    """Does the window end where the scenario does: on a launch the platform
    closed, or on an end anchor that matched in every repeat?

    Anything else ends where the recording does: a window without anchors,
    whose length the script fixes (a scroll), one whose anchor missed, and
    the whole trace.
    """
    if _missed(window):
        return False
    end = window.get("end_anchor")
    return launch_mod.is_launch(window) or isinstance(end, dict)


def _of(missed: Any) -> tuple[int, int] | None:
    try:
        k, n = (int(x) for x in str(missed).split("/"))
    except ValueError:
        return None
    return k, n


def window_warning(report: dict[str, Any], page: bool = False) -> Said | None:
    """What a person has to read before any number of the report, when the
    window is not the scenario's: an anchor that found nothing, in some
    repeats or in all, or an end that never closed. None for a window that is
    the scenario's. `report.md` says the same in its header, for an agent.

    The page says it in its own language: each sentence is a `Said`, the
    marker's name in backticks. `page`, in the page's words where they are
    not the CLI's: a page says "measurement", not "window" (#1546)."""
    window = report.get("window") or {}
    said = []
    for key, where in (("start_anchor", _STARTS), ("end_anchor", _ENDS)):
        anchor = window.get(key)
        if not isinstance(anchor, dict):
            continue
        glob = _name(anchor.get("glob") or "?")
        seen = _of(anchor.get("missed"))
        if not anchor.get("matches") and anchor.get("before_start") and page:
            said.append(Said("plain.window.page.before_start",
                             f"The end mark ({glob}) comes only before the start mark, so nothing ended the "
                             f"measurement: the numbers below run to the end of the recording, not to the end "
                             f"of the scenario. Are the two marks swapped?", glob=glob))
        elif not anchor.get("matches") and anchor.get("before_start"):
            said.append(Said("plain.window.before_start",
                             f"The marker where this scenario ends ({glob}) comes only before the one where "
                             f"it starts, so nothing closed the window: the numbers below run to the end of "
                             f"the recording, not to the end of the scenario. Are the two swapped?", glob=glob))
        elif seen and seen[0] < seen[1]:
            said.append(Said("plain.window.missed_some",
                             f"echolot did not find where this scenario {where} ({glob}) in {seen[0]} of "
                             f"{seen[1]} recordings. In those the numbers are about everything the app did "
                             f"in the recording, and they are part of the numbers below.",
                             where=where, glob=glob, k=seen[0], n=seen[1]))
        elif seen or not anchor.get("matches"):
            scope = (Said("plain.window.scope.all", f"in any of the {seen[1]} recordings", n=seen[1])
                     if seen and seen[1] > 1 else _IN_THE_RECORDING)
            said.append(Said("plain.window.missed",
                             f"echolot did not find where this scenario {where} ({glob}) {scope}, so the "
                             f"numbers below are about everything the app did in the recording, not "
                             f"about the scenario.", where=where, glob=glob, scope=scope))
        elif anchor.get("unfinished"):
            said.append(Said("plain.window.unfinished",
                             f"This scenario had not reached its end ({glob}) when the recording stopped, "
                             f"so the numbers below run to the end of the recording.", glob=glob))
    return joined(said) if said else None


_STARTS = Said("plain.window.where.starts", "starts")
_ENDS = Said("plain.window.where.ends", "ends")
_IN_THE_RECORDING = Said("plain.window.scope.recording", "in the recording")


def _value(row: dict[str, Any]) -> float:
    try:
        return float(row.get(metric_of(row)) or 0.0)
    except (TypeError, ValueError):
        return 0.0


def found_in(row: dict[str, Any]) -> tuple[int, int] | None:
    """`(k, n)` from a row's `runs` — found in k of n recordings. None for a row
    of a report from one recording, which has none."""
    try:
        k, n = (int(x) for x in str(row["runs"]).split("/"))
    except (KeyError, ValueError):
        return None
    return k, n


def _every_run(row: dict[str, Any]) -> bool:
    seen = found_in(row)
    return seen is None or seen[0] == seen[1]


def _runs(row: dict[str, Any], ctx: _Ctx) -> Said | str:
    seen = found_in(row)
    if seen is None or seen[1] <= 1:
        return ""
    return _in_runs(*seen, ctx)


def _in_runs(k: int, n: int, ctx: _Ctx) -> Said:
    """`in all 5 launches`, `in 3 of 5 launches`: in how many of the window's
    recordings a thing was found."""
    if k == n:
        if ctx.noun == "launch":
            return Said("plain.found.runs.all.launch", f"in all {n} launches", n=n)
        if ctx.noun == "run":
            return Said("plain.found.runs.all.run", f"in all {n} runs", n=n)
        return Said("plain.found.runs.all.recording", f"in all {n} recordings", n=n)
    if ctx.noun == "launch":
        return Said("plain.found.runs.some.launch", f"in {k} of {n} launches", k=k, n=n)
    if ctx.noun == "run":
        return Said("plain.found.runs.some.run", f"in {k} of {n} runs", k=k, n=n)
    return Said("plain.found.runs.some.recording", f"in {k} of {n} recordings", k=k, n=n)


def _tail(runs: Said | str) -> Said | str:
    """`, in all 5 launches` after a clause, or nothing: what a sentence's
    `{runs}` is filled with."""
    return joined((", ", runs), "") if runs else ""


def _apart(row: dict[str, Any], ctx: _Ctx) -> Said | str:
    """` in one launch` where a merged row's longest occurrence is one
    repeat's, and nothing otherwise.

    Merged over repeats, `max_ms` is the longest any repeat saw (#512) and
    the totals beside it are medians: the slowest launch's longest call next
    to the median launch's total, so "0.2 s on calls … the longest took
    0.3 s" (#712). Said where the repeats' longest differ; where they are
    all the same, the longest was no larger than any repeat's total.
    """
    values = ((row.get("spread") or {}).get("max_ms") or {}).get("values") or []
    nums = [float(v) for v in values if isinstance(v, (int, float))]
    if not (len(nums) > 1 and max(nums) != min(nums)):
        return ""
    if ctx.noun == "launch":
        return Said("plain.found.apart.launch", " in one launch")
    if ctx.noun == "run":
        return Said("plain.found.apart.run", " in one run")
    return Said("plain.found.apart.recording", " in one recording")


def _reason(det: dict[str, Any]) -> str:
    """Why an empty check did not look: its own reason, or that it failed, or that
    the report is too old to say."""
    if det.get("checked") is False:
        return det.get("reason") or (_FAILED if det.get("error") else _COULD_NOT)
    return _FAILED if det.get("error") else _OLD_REPORT


def _window_of(ctx: _Ctx) -> Said:
    """The window a share is of, as the sentence names it."""
    if ctx.noun == "launch":
        return Said("plain.found.of.launch", "launch")
    if ctx.noun == "run":
        return Said("plain.found.of.run", "run")
    return Said("plain.found.of.recording", "recording")


def _share(ms: float, ctx: _Ctx, together: bool = False) -> Said | str:
    """`That is 36% of the launch.`, `Together that is …` where `together`,
    or nothing without a window to say it of. It is the share of `ms`, so a
    card says it right after the sentence that gives `ms`: after a sentence
    about one call or one wait, it reads as that one's share."""
    if ctx.window_ms <= 0:
        return ""
    lead = (Said("plain.found.lead.together", "Together that is") if together
            else Said("plain.found.lead.that", "That is"))
    if ms >= ctx.window_ms:
        return Said("plain.found.share.whole", f"{lead} as long as the whole {ctx.noun}.",
                    lead=lead, noun=_window_of(ctx))
    # Rounded down, so that a sentence saying 15% is one that holds 15%: a
    # piece at 14.6% is "worth a look", and reading "15%" there would not fit.
    pct = int(ms * 100 // ctx.window_ms)
    if pct < 1:
        return Said("plain.found.share.less", f"{lead} less than 1% of the {ctx.noun}.",
                    lead=lead, noun=_window_of(ctx))
    return Said("plain.found.share.pct", f"{lead} {pct}% of the {ctx.noun}.",
                lead=lead, pct=pct, noun=_window_of(ctx))


def _said(*parts: Any) -> Said:
    """A check's sentences as one, each part said in the page's language;
    an empty part is left out."""
    return joined([p for p in parts if p])


def _name(text: Any) -> str:
    return "`" + str(text).replace("`", "'") + "`"


# The kernel keeps fifteen characters of a thread's name. A name that long is
# taken for one it cut, but for the threads of the runtime and of WebView whose
# names are that long whole; a name folded with `#` is not the trace's, and
# its length says nothing.
KEPT = 15
WHOLE_AT_KEPT = frozenset({"Jit thread pool", "FinalizerDaemon", "Chrome_IOThread"})


def thread_said(name: Any) -> str:
    """A thread's name as a reader is shown it: one the kernel cut ends in
    `…`, so that `SharedPreferenc` is not read, or searched for in the code,
    as a name whole."""
    text = str(name if name is not None else "")
    cut = len(text) == KEPT and "#" not in text and text not in WHOLE_AT_KEPT
    return text + "…" if cut else text


# ---------------------------------------------------------------------------
# whose time a row is


# The location of the main thread's row on the detectors that group by thread
# name and tell it apart by its tid (#511): the kernel's name for it is the
# last fifteen characters of the process's, which nobody reads as the main
# thread, and a worker that never named itself carries it too.
MAIN = "main"
NAMED_MAIN = frozenset({"uninstrumented_cpu", "runnable_starvation", "monitor_contention"})
# The detectors whose row is a thread, by its name; and those whose row is the
# thread that let the main thread go.
THREAD_ROWS = NAMED_MAIN | {"binder_txn", "io_wait"}
MAIN_SAID = Said("plain.main_thread", "the main thread")
WAKER_ROWS = frozenset({"main_thread_waits", "main_thread_kernel_waits"})


def where_said(det_id: str, row: dict[str, Any], ctx: _Ctx | None = None, *, main: bool | None = None) -> str:
    """Where a row is, as a page shows it: "the main thread" for the main
    thread's own row of a detector whose rows are threads, which the report
    names `main` or as the kernel does, after the package's last fifteen
    characters; a thread's name the kernel cut, marked (`thread_said`); any
    other row as the report names it. Whether a row is the main thread's is
    `main` where the caller has it (a comparison's row keeps it as
    `on_main`), else read off the row and its report (`ctx`). The main
    thread, a row with no name and a stretch no section names are words of
    the page's, each a `Said`; a name from the trace is a `str`."""
    location = row.get("location")
    if location in (None, ""):
        return Said("plain.no_name", "(no name)")
    if location == _NO_SECTION:
        return Said("plain.no_section", "(no section)")
    if main is None:
        main = ctx is not None and on_main(det_id, row, ctx.main)
    if det_id in THREAD_ROWS and main:
        return MAIN_SAID
    return thread_said(location) if det_id in THREAD_ROWS | WAKER_ROWS else str(location)


def is_word(where: Any) -> bool:
    """Is a row's place, as `where_said` gives it, a word of the page's, said
    in its language and set as text, rather than a name from the trace?"""
    return isinstance(where, Said)


# Detectors whose rows are, by what they measure, time of the main thread or
# time the user can see: its own work, its waits, a late frame, a freeze.
_MAIN_TIME = frozenset({
    "main_thread_waits", "main_thread_kernel_waits", "main_thread_block",
    "main_thread_outlier", "app_init", "composables", "anr_risk", "frame_jank",
    "anr",
})


def on_main(det_id: str, row: dict[str, Any], main: str) -> bool:
    """Is this row time the main thread spent or lost, rather than the time of
    some other thread?

    The share of the launch is only a share for the first kind. What another
    thread did is a yardstick against the launch's length, not a part of it:
    the five `uninstrumented_cpu` rows of one first launch add up to 64% of its
    window, more than one thread has, and what those threads were doing ended
    up in `main_thread_waits` where the main thread waited for them. So a row on
    another thread can be worth a look, and cannot by its size alone need
    attention.

    Most detectors say which thread a row is of, in different places: the
    detector itself, a `main` or `background` field, the thread name. An id
    this version does not know is taken for another thread, which asks less.
    """
    if det_id in _MAIN_TIME:
        return True
    detail = str(row.get("detail") or "")
    # `binder_txn` and `gc_pressure` keep the thread in `thread` since #514,
    # and a report written before in `detail`, as `io_wait` once did.
    if det_id in ("binder_txn", "io_wait"):
        return str(row.get("thread") or detail).startswith("main")
    if det_id in NAMED_MAIN:
        # `main` since #511. A report written before then names the main
        # thread as the kernel does, and it is the row without `threads`.
        return row.get("location") == MAIN or (
            "threads" not in row and bool(main) and row.get("location") == main)
    if not main:
        return False
    if det_id == "gc_pressure":
        return str(row.get("thread") or detail) == main
    if det_id == "repeated_work":
        return detail.rstrip().endswith(f"— on {main}")
    return False


def _counts(det_id: str, row: dict[str, Any]) -> bool:
    """A near miss of `repeated_work` is the report saying a marker was put one
    level off. It is not a finding, whatever it measures."""
    return not (det_id == "repeated_work"
                and str(row.get("detail") or "").startswith("near miss"))


def _idle_part(row: dict[str, Any]) -> float:
    """The part of a `main_thread_waits` row the main thread spent idle, with
    no slice open, read off its evidence: `idle` is all of it, `67% idle ·
    33% blocked in X` two thirds, `blocked in X` none. The blocked share is
    the one read, so evidence that names a slice is never all idle. Since
    #926 a row holds no idle sleeps and says `blocked in X`; the shares are
    those of a report written before."""
    detail = str(row.get("detail") or "")
    blocked = _BLOCKED_IN.search(detail)
    if blocked:
        return 1 - int(blocked.group(1) or 100) / 100
    return 1.0 if detail.startswith("idle") else 0.0


def _blocked(row: dict[str, Any]) -> float:
    """The waits of a `main_thread_waits` row: all of it since #926, the part
    blocked inside a slice of a row written before, which added the idle
    looper's sleeps to them."""
    return _value(row) * (1 - _idle_part(row))


def _held(det_id: str, row: dict[str, Any], ctx: _Ctx) -> float:
    """How much of a row counts as time the main thread lost.

    Only the waits of a `main_thread_waits` row count, in any window. An
    idle main thread had nothing to do, and the thread that woke it posted
    its next message; it could draw a frame or answer a tap the moment one
    came (#926). Before #926 the row held its idle sleeps too, and time idle
    counted in a window that ends where the scenario does: a WebView's
    thread waking the idle looper read as seconds of waiting in a journey
    the script ended.

    Frames that only waited in a queue (`_stuffed`) count for nothing: they
    were shown without a stutter, and lost no time anyone could see. Nor do
    frames never shown (`_dropped`): no one waited for them, and the time
    their row of a report written before #1044 holds is how late the frames
    that replaced them came.
    """
    if _stuffed(det_id, row) or _dropped(det_id, row):
        return 0.0
    if det_id == "main_thread_waits":
        return _blocked(row)
    return _value(row)


# The platform's name for frames that waited in a queue behind the frame
# before, and the location of `frame_jank`'s row of them. They reach the
# screen smoothly, a frame or more late: latency, which no level is about
# (#537). `frame_jank` counts nothing past a deadline for them; a report
# written before it did has their delays in the row's total, 16 s of a 40 s
# scroll on one app, and the location is what both have in common.
_STUFFED = "Buffer Stuffing"

# The location of `frame_jank`'s row of frames never shown: each dropped for
# a later frame before it reached the screen (#1044). Not late frames, and
# whose they were the platform does not say. `frame_jank` counts nothing
# past a deadline for them; a report written before it did has, as the
# row's total, how late the frames that replaced them came, 209 ms a run of
# a WebView article and its first row, and the location is the same in both.
_DROPPED = "Dropped Frame"


def _stuffed(det_id: str, row: dict[str, Any]) -> bool:
    return det_id == "frame_jank" and row.get("location") == _STUFFED


def _dropped(det_id: str, row: dict[str, Any]) -> bool:
    return det_id == "frame_jank" and row.get("location") == _DROPPED


# ---------------------------------------------------------------------------
# the level


def attention(det: dict[str, Any], report: dict[str, Any],
              ctx: _Ctx | None = None) -> str:
    """How much attention a detector's entry in a report needs. See the top."""
    rows = det.get("rows") or []
    if not rows:
        # Nothing found says "fine" only when the check says it looked: not when
        # it says it did not, nor when it failed, nor when the report is older
        # than the key and cannot say.
        looked = det.get("checked") is True and not det.get("error")
        return FINE if looked else NOT_CHECKED
    did = det.get("id", "")
    if did == "anr":
        return NEEDS_ATTENTION
    if not any(_counts(did, row) for row in rows):
        return MOVE_MARKER
    ctx = ctx or _Ctx(report)
    if ctx.window_ms > 0:
        for row in rows:
            ms = _held(did, row, ctx)
            if (_every_run(row) and _counts(did, row) and on_main(did, row, ctx.main)
                    and ms >= FLOOR_MS and ms >= SHARE * ctx.window_ms):
                return NEEDS_ATTENTION
    return WORTH_A_LOOK


# ---------------------------------------------------------------------------
# what was found: a template per detector over its rows
#
# Each takes the rows biggest first and says what they say, no more. A number
# of a row that is not one of the sentence's own is left out, and so is a
# cause the row does not name.

_BLOCKED_IN = re.compile(r"(?:(\d+)% )?blocked in (\S+)")
_OUTLIER = re.compile(r"median ([\d.]+) ms of (\d+)")
# Where most of the worst occurrence went, the deepest slice last (#912).
_MOSTLY = re.compile(r"mostly in (?:.* › )?(.+) \(([\d.]+) ms\)$")
_ENTERED = re.compile(r"entered from (\d+)")
_FRAMES = re.compile(r"(\d+) of (\d+) frames")
_NO_SECTION = "(no section)"


def _who(det_id: str, row: dict[str, Any], ctx: _Ctx) -> Said:
    """Whose time a row is, as a sentence opens on it."""
    if on_main(det_id, row, ctx.main):
        return Said("plain.found.who.main", "The main thread")
    name, n = _name(thread_said(row.get("location"))), _threads(row)
    if n > 1:
        return Said("plain.found.who.pool", f"{name} ({n} threads together)", name=name, n=n)
    return Said("plain.found.who.thread", name, name=name)


def _pool(row: dict[str, Any]) -> Said:
    """A row's thread by name, and how many threads it adds up when that is
    more than one: `DefaultDispatch` alone read as one thread that waited
    3.8 s in a 5.7 s launch (#511). As a sentence says where something is."""
    name, n = _name(thread_said(row.get("location"))), _threads(row)
    if n > 1:
        return Said("plain.found.on.pool", f"{name} ({n} threads together)", name=name, n=n)
    return Said("plain.found.on.thread", name, name=name)


def _threads(row: dict[str, Any]) -> int:
    n = row.get("threads")
    return n if isinstance(n, int) else 1


def _more(rows: list[dict[str, Any]]) -> int:
    """How many rows there are past the first, which a sentence's last says."""
    return len(rows) - 1


def _longest_wait(row: dict[str, Any], ctx: _Ctx) -> Said | str:
    """`The longest wait was 12 ms.`, or nothing for a row without one. A
    card says it after the share of its total, which is not this wait's."""
    if not row.get("max_ms"):
        return ""
    ms = _hum(float(row["max_ms"]))
    apart = _apart(row, ctx)
    return Said("plain.found.longest_wait", f"The longest wait was {ms}{apart}.", ms=ms, apart=apart)


def _f_waits(rows, ctx):
    # A row is the main thread's waits since #926. A report written before
    # adds the idle looper's sleeps to them and says in `detail` how much, so
    # its rows are read by their waits, and what is left of one is idle.
    top = max(rows, key=_blocked)
    v = _blocked(top)
    idle = _value(top) - v
    name = _name(thread_said(top["location"]))
    runs = _tail(_runs(top, ctx))
    if v <= 0:
        # Every row idle: no slice was open, the main thread had nothing to
        # do, and the row's thread posted its next message.
        n = _more(rows)
        ms = _hum(idle)
        return _said(
            Said("plain.found.waits.idle", f"The main thread had nothing to do for {ms}{runs}, each time "
                 f"until {name} posted its next message.", ms=ms, runs=runs, name=name),
            Said("plain.found.waits.idle_not_waiting",
                 "That is not waiting: while idle, it could still draw and answer taps."),
            n > 0 and Said("plain.found.waits.idle_others",
                           f"{_count(n, 'other thread', 'other threads')} woke it, too.", n=n))
    n = sum(1 for r in rows if r is not top and _blocked(r) > 0)
    ms = _hum(v)
    inside = _BLOCKED_IN.search(str(top.get("detail") or ""))
    where = _name(inside.group(2)) if inside else ""
    sat = _hum(idle)
    return _said(
        Said("plain.found.waits.main", f"The main thread waited {ms} for {name}{runs}.",
             ms=ms, name=name, runs=runs),
        _share(v, ctx),
        inside and Said("plain.found.waits.inside", f"It was inside {where} at the time.", where=where),
        idle > 0 and Said("plain.found.waits.idle_not_counted", f"The {sat} it sat idle until that thread "
                          f"posted its next message is not counted.", ms=sat),
        n > 0 and Said("plain.found.waits.others",
                       f"It also waited for {_count(n, 'other thread', 'other threads')}.", n=n))


def _f_cpu(rows, ctx):
    # A row's time is the thread's CPU outside every slice, not all of its
    # CPU: a main thread that names four fifths of what it does is a row for
    # the fifth, and was not "busy for" that alone.
    top = rows[0]
    unnamed = "on work that nothing in the recording names"
    ms, runs = _hum(_value(top)), _tail(_runs(top, ctx))
    if len(rows) == 1:
        who = _who("uninstrumented_cpu", top, ctx)
        return Said("plain.found.cpu.one", f"{who} spent {ms} of processor time {unnamed}{runs}.",
                    who=who, ms=ms, runs=runs)
    total, n = _hum(sum(_value(r) for r in rows)), len(rows)
    where = (Said("plain.found.on.main", "the main thread")
             if on_main("uninstrumented_cpu", top, ctx.main) else _pool(top))
    return _said(
        Said("plain.found.cpu.many", f"{n} threads or pools of threads spent {total} of processor time "
             f"between them {unnamed}.", n=n, ms=total),
        Said("plain.found.cpu.largest", f"The largest part is on {where}: {ms}{runs}.",
             where=where, ms=ms, runs=runs))


def _f_outlier(rows, ctx):
    top = rows[0]
    count = int(top.get("count") or 1)
    longest = float(top.get("max_ms") or _value(top))
    apart = _apart(top, ctx)
    usual = _OUTLIER.search(str(top.get("detail") or ""))
    name, runs = _name(top["location"]), _tail(_runs(top, ctx))
    if count <= 1:
        # One occurrence a repeat: its median, and the longest apart.
        once = _value(top) if apart else longest
        ms, most = _hum(once), _hum(longest)
        first = [Said("plain.found.outlier.once", f"One {name} took {ms}{runs}.", name=name, ms=ms, runs=runs)]
        if apart and longest > once:
            if ctx.noun == "launch":
                first.append(Said("plain.found.outlier.once_apart.launch", f"In one launch it took {most}.", ms=most))
            elif ctx.noun == "run":
                first.append(Said("plain.found.outlier.once_apart.run", f"In one run it took {most}.", ms=most))
            else:
                first.append(Said("plain.found.outlier.once_apart.recording",
                                  f"In one recording it took {most}.", ms=most))
    else:
        ms, most = _hum(_value(top)), _hum(longest)
        first = [Said("plain.found.outlier.many", f"{name} took far longer than usual {count} times{runs}: "
                      f"{ms} together, {most} at worst{apart}.",
                      name=name, n=count, runs=runs, ms=ms, worst=most, apart=apart)]
    takes = _hum(float(usual.group(1))) if usual else ""
    mostly = _MOSTLY.search(str(top.get("detail") or ""))
    deep, deep_ms = (_name(mostly.group(1)), _hum(float(mostly.group(2)))) if mostly else ("", "")
    n = _more(rows)
    # `first[0]` gives the time the share is of; a sentence after it in
    # `first` is one occurrence's, so the share comes before it.
    return _said(
        first[0],
        _share(_value(top), ctx, together=count > 1),
        *first[1:],
        usual and Said("plain.found.outlier.usual", f"It usually takes {takes}.", ms=takes),
        mostly and Said("plain.found.outlier.mostly", f"Most of the longest was {deep}, {deep_ms}.",
                        name=deep, ms=deep_ms),
        n > 0 and Said("plain.found.outlier.also",
                       f"{_count(n, 'more step did', 'more steps did')} the same.", n=n))


def _f_block(rows, ctx):
    top = rows[0]
    name, ms, runs = _name(top["location"]), _hum(_value(top)), _tail(_runs(top, ctx))
    n = _more(rows)
    return _said(
        Said("plain.found.block.own", f"The heaviest piece is {name}: {ms} of its own work{runs}.",
             name=name, ms=ms, runs=runs) if top.get("self_ms") is not None else
        Said("plain.found.block", f"The heaviest piece is {name}: {ms}{runs}.", name=name, ms=ms, runs=runs),
        _share(_value(top), ctx),
        n > 0 and Said("plain.found.block.also",
                       f"{_count(n, 'more piece took', 'more pieces took')} long, too.", n=n))


def _f_binder(rows, ctx):
    top = rows[0]
    v = _value(top)
    calls = "calls to the system or to other apps"
    ms, runs = _hum(v), _tail(_runs(top, ctx))
    longest = ""
    if top.get("max_ms"):
        most, apart = _hum(float(top["max_ms"])), _apart(top, ctx)
        longest = Said("plain.found.binder.longest", f"The longest took {most}{apart}.", ms=most, apart=apart)
    if on_main("binder_txn", top, ctx.main):
        first = [Said("plain.found.binder.main", f"The main thread waited {ms} for {calls}{runs}.",
                      ms=ms, runs=runs), _share(v, ctx), longest]
    else:
        n, name = _threads(top), _name(thread_said(top["location"]))
        first = [Said("plain.found.binder.pool", f"{name}, {n} background threads together, spent {ms} "
                      f"on {calls}{runs}.", name=name, n=n, ms=ms, runs=runs) if n > 1 else
                 Said("plain.found.binder.thread", f"{name}, a background thread, spent {ms} on {calls}{runs}.",
                      name=name, ms=ms, runs=runs), longest]
    n = _more(rows)
    return _said(*first, n > 0 and Said("plain.found.binder.also",
                                        f"{_count(n, 'more thread made', 'more threads made')} long calls, too.",
                                        n=n))


def _f_monitor(rows, ctx):
    top = rows[0]
    v = _value(top)
    who, ms, runs = _who("monitor_contention", top, ctx), _hum(v), _tail(_runs(top, ctx))
    n = _more(rows)
    return _said(
        Said("plain.found.monitor", f"{who} waited {ms} for a lock that another thread held{runs}.",
             who=who, ms=ms, runs=runs),
        on_main("monitor_contention", top, ctx.main) and _share(v, ctx),
        _longest_wait(top, ctx),
        n > 0 and Said("plain.found.monitor.also",
                       f"{_count(n, 'more thread waited', 'more threads waited')} for locks, too.", n=n))


def _piece(row: dict[str, Any]) -> Said | str:
    if row.get("location") == _NO_SECTION:
        return Said("plain.found.init.unnamed", "setup code that nothing in the recording names")
    return _name(row.get("location"))


def _f_repeated(rows, ctx):
    top = rows[0]
    placed = _ENTERED.search(str(top.get("detail") or ""))
    name = _name(top["location"])
    places = (Said("plain.found.repeated.places", f"{placed.group(1)} places", n=int(placed.group(1)))
              if placed else Said("plain.found.repeated.more_places", "more than one place"))
    if str(top.get("detail") or "").startswith("near miss"):
        return Said("plain.found.repeated.near_miss", f"A marker, {name}, is reached from {places}, but its "
                    f"time differs too much between them to be the same work done twice.",
                    name=name, places=places)
    v = _value(top)
    ms, runs = _hum(v), _tail(_runs(top, ctx))
    n = _more(rows)
    return _said(
        Said("plain.found.repeated", f"{name} is reached from {places} and costs {ms} together{runs}.",
             name=name, places=places, ms=ms, runs=runs),
        Said("plain.found.repeated.same",
             "Each place costs about the same, so the same work may be done more than once."),
        on_main("repeated_work", top, ctx.main) and _share(v, ctx),
        n > 0 and Said("plain.found.repeated.also",
                       f"{_count(n, 'more piece of work is', 'more pieces of work are')} like it.", n=n))


def _f_init(rows, ctx):
    top = rows[0]
    v = _value(top)
    # Every row is a piece of one stretch, and the stretch took long in the
    # launches where any piece was reported: as many as the most-seen piece.
    seen = max(rows, key=lambda r: (found_in(r) or (1, 1))[0])
    runs = _tail(_runs(seen, ctx))
    piece, ms, n = _piece(top), _hum(v), len(rows)
    return _said(
        Said("plain.found.init", f"The setup before the first screen was created took long{runs}.", runs=runs),
        Said("plain.found.init.only", f"Its only piece is {piece}: {ms}.", piece=piece, ms=ms) if n == 1 else
        Said("plain.found.init.largest", f"The largest of its {n} pieces is {piece}: {ms}.",
             n=n, piece=piece, ms=ms),
        _share(v, ctx))


def _f_gc(rows, ctx):
    top = rows[0]
    v = _value(top)
    thread = str(top.get("thread") or top.get("detail") or "")
    main = on_main("gc_pressure", top, ctx.main)
    name = _name(thread_said(thread))
    where = (Said("plain.found.gc.on_main", " on the main thread") if main else
             Said("plain.found.gc.on_thread", f" on {name}", name=name) if thread else "")
    count, ms, runs = int(top.get("count") or 1), _hum(v), _tail(_runs(top, ctx))
    longest = ""
    if top.get("max_ms"):
        most, apart = _hum(float(top["max_ms"])), _apart(top, ctx)
        longest = Said("plain.found.gc.longest", f", the longest {most}{apart}", ms=most, apart=apart)
    n = _more(rows)
    return _said(
        Said("plain.found.gc", f"Memory clean-up ran {_count(count, 'time', 'times')}{where}{runs}: "
             f"{ms} together{longest}.", n=count, where=where, runs=runs, ms=ms, longest=longest),
        main and _share(v, ctx),
        n > 0 and Said("plain.found.gc.also",
                       f"{_count(n, 'more kind', 'more kinds')} of clean-up ran a lot, too.", n=n))


def _f_runnable(rows, ctx):
    top = rows[0]
    v = _value(top)
    who, ms, runs = _who("runnable_starvation", top, ctx), _hum(v), _tail(_runs(top, ctx))
    n = _more(rows)
    return _said(
        Said("plain.found.runnable", f"{who} was ready to work but had no free processor core for {ms}{runs}.",
             who=who, ms=ms, runs=runs),
        on_main("runnable_starvation", top, ctx.main) and _share(v, ctx),
        _longest_wait(top, ctx),
        n > 0 and Said("plain.found.runnable.also",
                       f"{_count(n, 'more thread waited', 'more threads waited')} too.", n=n))


def _f_io(rows, ctx):
    top = rows[0]
    v = _value(top)
    who, ms, runs = _who("io_wait", top, ctx), _hum(v), _tail(_runs(top, ctx))
    n = _more(rows)
    return _said(
        Said("plain.found.io", f"{who} slept {ms} waiting for the disk{runs}.", who=who, ms=ms, runs=runs),
        on_main("io_wait", top, ctx.main) and _share(v, ctx),
        _longest_wait(top, ctx),
        n > 0 and Said("plain.found.io.also",
                       f"{_count(n, 'more thread waited', 'more threads waited')} for the disk, too.", n=n))


def _f_kernel(rows, ctx):
    top = rows[0]
    v = _value(top)
    name, ms, runs = _name(thread_said(top["location"])), _hum(v), _tail(_runs(top, ctx))
    n = _more(rows)
    return _said(
        Said("plain.found.kernel", f"The main thread was held up inside the system for {ms}, until {name} "
             f"let it go{runs}.", ms=ms, name=name, runs=runs),
        _share(v, ctx),
        n > 0 and Said("plain.found.kernel.others",
                       f"{_count(n, 'other thread', 'other threads')} let it go after a hold-up, too.", n=n))


def _whose(verdict: str) -> Said | str:
    """Whose deadline the platform says a late frame missed, by the tag its
    evidence leads with."""
    if verdict == "Self Jank":
        return Said("plain.found.jank.app", " because of the app")
    if verdict == "Other Jank":
        return Said("plain.found.jank.system", " because of the system")
    return ""


def _frames_of(row: dict[str, Any], ctx: _Ctx, count: float | None = None) -> Said:
    """`28 of 1446 frames`: the row's count out of the frames drawn in the
    window, both medians in a merged report. The evidence's two numbers are
    its worst repeat's, and gave "1263 of 1446" beside a row that counted
    1254 (#537); they stand in only for what the report does not keep.
    `count` in place of the row's own, for the frames of its verdict."""
    count = round(float(count if count is not None else row.get("count") or 1))
    said = _FRAMES.search(str(row.get("detail") or ""))
    drawn = ctx.frames or (int(said.group(2)) if said else None)
    if drawn:
        return Said("plain.found.frames_of", f"{count} of {drawn} frames", k=count, n=drawn)
    return Said("plain.found.frames", _count(count, "frame", "frames"), n=count)


def unjudged_said(report: dict[str, Any]) -> Said | None:
    """What frames the check did not see, beside whatever it says of the rest:
    the ones the app drew on a surface of its own, a map or a game in a
    `SurfaceView`, that the frame timeline does not hold (#1011). Without
    it, "hardly any frame came late" was said of a map that `frame_jank`
    never looked at. None when there are none."""
    frames = (report.get("window") or {}).get("frames")
    surfaces = said_surfaces(frames)
    if not surfaces:
        return None
    names = ", ".join(_name(s.get("surface")) for s in surfaces)
    drawn = round(sum(float(s.get("presents") or 0) for s in surfaces))
    judged = round(sum(float(s.get("judged") or 0) for s in surfaces))
    count = round(float(frames.get("count") or 0))
    checked = Said("plain.found.unjudged.checked", f"This checked the {count} frames of the app's windows.",
                   n=count)
    if len(surfaces) == 1:
        rest = (Said("plain.found.unjudged.one_none", f"The app drew {drawn} more on a surface of its own "
                     f"({names}), and none of those were checked, so this says nothing about whether it moved "
                     f"smoothly.", drawn=drawn, names=names) if not judged else
                Said("plain.found.unjudged.one_some", f"The app drew {drawn} more on a surface of its own "
                     f"({names}), and only {judged} of those were checked, so this says nothing about whether "
                     f"it moved smoothly.", drawn=drawn, names=names, judged=judged))
    else:
        rest = (Said("plain.found.unjudged.many_none", f"The app drew {drawn} more on surfaces of its own "
                     f"({names}), and none of those were checked, so this says nothing about whether they moved "
                     f"smoothly.", drawn=drawn, names=names) if not judged else
                Said("plain.found.unjudged.many_some", f"The app drew {drawn} more on surfaces of its own "
                     f"({names}), and only {judged} of those were checked, so this says nothing about whether "
                     f"they moved smoothly.", drawn=drawn, names=names, judged=judged))
    return _said(checked, rest)


# What `frame_jank` says of a window with none of the app's frames, in place
# of its clean sentence, and what the report says beside it (#1212).
NONE_DRAWN = "The app drew no frames in the window, so there was nothing to judge."


def none_drawn(report: dict[str, Any]) -> bool:
    """Did the app draw nothing in the window that `frame_jank` could judge
    or miss: none of the frames the timeline holds (`window.frames.count`,
    the median over the repeats) and none on a surface it does not hold?

    A recording that holds a frame timeline is a check that looked, whether
    the app drew or not, and a silent `frame_jank` read "Hardly any frame came
    late." of frames that do not exist: a background worker's window, or one
    that closed before the first frame (#1212). A surface the timeline does
    not hold is said by `unjudged_said`. False without a frame count, which
    is a recording with no timeline, where `frame_jank` could not look, or a
    report written before the count was kept; and False when `frame_jank`
    has rows, which a median of none over repeats that drew can leave."""
    frames = (report.get("window") or {}).get("frames")
    if not isinstance(frames, dict) or not isinstance(frames.get("count"), (int, float)):
        return False
    jank = next((d for d in report.get("detectors") or [] if d.get("id") == "frame_jank"), None)
    return (frames["count"] == 0 and not said_surfaces(frames)
            and jank is not None and not jank.get("rows"))


def _verdict(row: dict[str, Any]) -> str:
    """The platform's word on whose a `frame_jank` row's frames were, its
    evidence's first part: `Self Jank`, `Other Jank`."""
    return str(row.get("detail") or "").split(" · ")[0]


def _late_said(late: list[dict[str, Any]], ctx: _Ctx) -> Said:
    """The frames that came late: as many as the top row's verdict had, and
    what the kind of them that cost the most cost.

    The count is every late frame of that verdict, all kinds together, the
    one the window keeps for the app's (`window.frames.late`) and the bar is
    held against (`verdict_frames`). The top row alone said "3 of 462 frames
    came late because of the app" of a scroll the app made 13 frames late a
    run, and the 21 dropped ones above them in its report, before #1044,
    "21 of 462 frames came late". Where the report keeps neither, or the
    verdict is the one kind, the sentence is the top row's.
    """
    top = late[0]
    v = _value(top)
    verdict = _verdict(top)
    whose = _whose(verdict)
    kin = [r for r in late if _verdict(r) == verdict] if whose else [top]
    count = round(float(top.get("count") or 1))
    many = (ctx.late if verdict == "Self Jank" and ctx.late is not None
            else top.get("verdict_frames"))
    many = round(float(many)) if isinstance(many, (int, float)) else None
    ms = _hum(v)
    if top.get("max_ms"):
        most, apart = _hum(float(top["max_ms"])), _apart(top, ctx)
        cost = Said("plain.found.jank.cost_worst", f"{ms} past their deadlines together, {most} at worst{apart}",
                    ms=ms, worst=most, apart=apart)
    else:
        cost = Said("plain.found.jank.cost", f"{ms} past their deadlines together", ms=ms)
    after = [_share(v, ctx, together=True),
             _STUFFED in str(top.get("location") or "") and Said(
                 "plain.found.jank.queued_too",
                 "That counts the time they waited in a queue behind the frame before, too.")]
    if many is None or many <= count:
        frames, runs = _frames_of(top, ctx), _tail(_runs(top, ctx))
        n = _more(late)
        return _said(
            Said("plain.found.jank.late", f"{frames} came late{whose}{runs}: {cost}.",
                 frames=frames, whose=whose, runs=runs, cost=cost),
            *after,
            n > 0 and Said("plain.found.jank.also",
                           f"{_count(n, 'more kind', 'more kinds')} of late frame, too.", n=n))
    if verdict == "Self Jank" and ctx.late_runs:
        k, n = ctx.late_runs
        runs = "" if n <= 1 else _in_runs(k, n, ctx)
    else:
        runs = _runs(max(kin, key=lambda r: (found_in(r) or (0, 0))[0]), ctx)
    others = [r for r in late if r not in kin]
    frames, runs, n = _frames_of(top, ctx, many), _tail(runs), len(others)
    return _said(
        Said("plain.found.jank.late_many", f"{frames} came late{whose}{runs}.",
             frames=frames, whose=whose, runs=runs),
        Said("plain.found.jank.costliest", f"The {count} of the kind that cost the most were {cost}.",
             n=count, cost=cost),
        *after,
        n > 0 and Said("plain.found.jank.also",
                       f"{_count(n, 'more kind', 'more kinds')} of late frame, too.", n=n))


def _f_jank(rows, ctx):
    # The frames that missed a deadline first; then those never shown, and
    # those that only waited in a queue, whatever either measures: a report
    # written before #537 summed the wait as time past the deadline, one
    # written before #1044 how late a dropped frame's replacement came, and
    # each was the largest row there.
    late = [r for r in rows
            if not _stuffed("frame_jank", r) and not _dropped("frame_jank", r)]
    dropped = [r for r in rows if _dropped("frame_jank", r)]
    queued = [r for r in rows if _stuffed("frame_jank", r)]
    said: list[Any] = []
    if late:
        said.append(_late_said(late, ctx))
    if dropped:
        frames, runs = _frames_of(dropped[0], ctx), _tail(_runs(dropped[0], ctx))
        said += [Said("plain.found.jank.dropped", f"{frames} were never shown{runs}.", frames=frames, runs=runs),
                 Said("plain.found.jank.dropped_why", "Each was dropped for a later one: whatever moved on the "
                      "screen skipped a step there. Whose that was, the platform does not say.")]
    if queued:
        frames, runs = _frames_of(queued[0], ctx), _tail(_runs(queued[0], ctx))
        said += [Said("plain.found.jank.waited", f"{frames} waited in a queue behind the frame before{runs}.",
                      frames=frames, runs=runs),
                 Said("plain.found.jank.waited_why", "They reached the screen without a stutter, only later "
                      "than they could: the screen follows a touch a little late.")]
    return _said(*said)


def _when(detail: str, ctx: _Ctx) -> Said:
    """When the system recorded a freeze, against the window."""
    if detail.startswith("inside"):
        if ctx.noun == "launch":
            return Said("plain.found.anr.during.launch", "during the launch")
        if ctx.noun == "run":
            return Said("plain.found.anr.during.run", "during the run")
        return Said("plain.found.anr.during.recording", "during the recording")
    if detail.startswith("before"):
        if ctx.noun == "launch":
            return Said("plain.found.anr.before.launch", "before the launch began")
        if ctx.noun == "run":
            return Said("plain.found.anr.before.run", "before the run began")
        return Said("plain.found.anr.before.recording", "before the recording began")
    if detail.startswith("after"):
        if ctx.noun == "launch":
            return Said("plain.found.anr.after.launch", "after the launch ended")
        if ctx.noun == "run":
            return Said("plain.found.anr.after.run", "after the run ended")
        return Said("plain.found.anr.after.recording", "after the recording ended")
    return Said("plain.found.anr.in_recording", "in the recording")


def _f_anr(rows, ctx):
    top = rows[0]
    when = _when(str(top.get("detail") or ""), ctx)
    name, runs = _name(top["location"]), _tail(_runs(top, ctx))
    if len(rows) == 1 and int(top.get("count") or 1) <= 1:
        return Said("plain.found.anr.one", f"The system recorded a freeze {when}: {name}{runs}.",
                    when=when, name=name, runs=runs)
    n = len(rows)
    return Said("plain.found.anr.many", f"The system recorded {_count(n, 'freeze', 'freezes')}. One of them "
                f"{when}: {name}{runs}.", n=n, when=when, name=name, runs=runs)


def _f_risk(rows, ctx):
    top = rows[0]
    count = int(top.get("count") or 1)
    longest = float(top.get("max_ms") or _value(top))
    apart = _apart(top, ctx)
    name, runs = _name(top["location"]), _tail(_runs(top, ctx))
    what = (Said("plain.found.risk.unnamed", "and nothing in the recording names what it was doing")
            if top.get("location") == "uninstrumented work on the main thread"
            else Said("plain.found.risk.open", f"while {name} was open", name=name))
    most = _hum(longest)
    if count <= 1:
        ms = _hum(_value(top) if apart else longest)
        first = Said("plain.found.risk.once", f"The main thread went {ms} without answering, {what}{runs}.",
                     ms=ms, what=what, runs=runs)
    elif apart:
        first = Said("plain.found.risk.times", f"The main thread stopped answering {count} times, {what}{runs}.",
                     n=count, what=what, runs=runs)
    else:
        first = Said("plain.found.risk.times_up_to", f"The main thread stopped answering {count} times, for up "
                     f"to {most} at a time, {what}{runs}.", n=count, ms=most, what=what, runs=runs)
    return _said(
        first,
        _share(_value(top), ctx, together=count > 1),
        apart and (count > 1 or longest > _value(top)) and Said(
            "plain.found.risk.longest", f"The longest{apart}, {most}.", apart=apart, ms=most))


def _f_composables(rows, ctx):
    top = rows[0]
    own = top.get("self_ms") if top.get("self_ms") is not None else _value(top)
    name, ms, runs = _name(top["location"]), _hum(float(own)), _tail(_runs(top, ctx))
    n = _more(rows)
    return _said(
        Said("plain.found.composables", f"{name} spent {ms} of its own time building the screen{runs}.",
             name=name, ms=ms, runs=runs),
        _share(float(own), ctx),
        n > 0 and Said("plain.found.composables.also",
                       f"{_count(n, 'more part', 'more parts')} of the screen took long, too.", n=n))


def _f_recompose(rows, ctx):
    # By the parts it made rebuild and never by time: the recording that has
    # these rows was slowed several times over to write them (#1387).
    top = max(rows, key=lambda r: (float(r.get("groups") or 0), str(r.get("location"))))
    groups = int(float(top.get("groups") or 0))
    name, runs = _name(top["location"]), _tail(_runs(top, ctx))
    n = _more(rows)
    return _said(
        Said("plain.found.recompose", f"{name} made {_count(groups, 'part', 'parts')} of the screen "
             f"rebuild{runs}.", name=name, n=groups, runs=runs),
        n > 0 and Said("plain.found.recompose.also",
                       f"{_count(n, 'more cause', 'more causes')} made parts of the screen rebuild, too.", n=n))


def _f_generic(rows, ctx):
    top = rows[0]
    n, name, ms, runs = len(rows), _name(top.get("location")), _hum(_value(top)), _tail(_runs(top, ctx))
    return _said(Said("plain.found.generic.count", f"{_count(n, 'result', 'results')}.", n=n),
                 Said("plain.found.generic.largest", f"The largest is {name}: {ms}{runs}.",
                      name=name, ms=ms, runs=runs))


# One for every shipped detector, which a test holds to.
FOUND: dict[str, Callable[[list[dict[str, Any]], _Ctx], str]] = {
    "main_thread_waits": _f_waits,
    "uninstrumented_cpu": _f_cpu,
    "main_thread_outlier": _f_outlier,
    "main_thread_block": _f_block,
    "binder_txn": _f_binder,
    "monitor_contention": _f_monitor,
    "repeated_work": _f_repeated,
    "app_init": _f_init,
    "gc_pressure": _f_gc,
    "runnable_starvation": _f_runnable,
    "io_wait": _f_io,
    "main_thread_kernel_waits": _f_kernel,
    "frame_jank": _f_jank,
    "anr": _f_anr,
    "anr_risk": _f_risk,
    "composables": _f_composables,
    "recomposition_causes": _f_recompose,
}


def _binder_calls(report: dict[str, Any], ctx: _Ctx) -> Callable[[str], bool] | None:
    """Which slice names are `binder_txn`'s calls, where it found some on the
    main thread: the ones its `name_glob` takes and its `skip_glob` leaves,
    as its entry ran them, or as its header ships them in an entry that does
    not say. None where it found none there."""
    det = next((d for d in report.get("detectors") or [] if d.get("id") == "binder_txn"), None)
    if not det or not any(on_main("binder_txn", r, ctx.main) for r in det.get("rows") or []):
        return None
    shipped = next((d.params for d in load_detectors(DETECTOR_DIR) if d.id == "binder_txn"), {})
    params = {**shipped, **(det.get("params") or {})}
    take, skip = str(params.get("name_glob") or ""), str(params.get("skip_glob") or "")
    return lambda name: fnmatchcase(name, take) and not (skip and fnmatchcase(name, skip))


def own_rows(det: dict[str, Any], report: dict[str, Any], ctx: _Ctx | None = None) -> list[dict[str, Any]]:
    """A check's rows less those another check of the report tells, which its
    sentence, its tile's figure and its bars leave to that check.

    A binder call on the main thread is a wait for another process: where
    `binder_txn` found calls there, it tells how long the main thread
    waited on them, and `main_thread_block` leaves out its rows of those
    calls. A check whose every row is told elsewhere keeps them all, as
    does every other check."""
    rows = list(det.get("rows") or [])
    if det.get("id") != "main_thread_block":
        return rows
    calls = _binder_calls(report, ctx or _Ctx(report))
    rest = [r for r in rows if not (calls and calls(str(r.get("location") or "")))]
    return rest or rows


def found(det: dict[str, Any], report: dict[str, Any],
          ctx: _Ctx | None = None) -> str | None:
    """One sentence on what a detector found, from its own rows
    (`own_rows`). None when it found nothing."""
    rows = sorted(own_rows(det, report, ctx), key=lambda r: -_value(r))
    if not rows:
        return None
    return FOUND.get(det.get("id"), _f_generic)(rows, ctx or _Ctx(report))


# ---------------------------------------------------------------------------
# the verdict


def _budget(report: dict[str, Any]) -> float | None:
    value = report.get("budget_ms")
    if (isinstance(value, bool) or not isinstance(value, (int, float))
            or not math.isfinite(value) or value <= 0):
        return None
    return float(value)


def _handover(report: dict[str, Any]) -> Said | None:
    """The sentence after "The launch takes …" for a start the app handed
    over after its first frame (#1008): the time a person waited runs through
    it, and the first screen's frame is said with its time, so that neither
    number is mistaken for the other. None for any other window."""
    h = (report.get("window") or {}).get("handover")
    if not isinstance(h, dict) or not isinstance(h.get("first_frame_ms"), (int, float)):
        return None
    def short(cls: Any) -> str:
        return str(cls).rsplit(".", 1)[-1] if cls else ""
    first = short(h.get("from")) or Said("plain.verdict.first_screen", "the first screen")
    then = short(h.get("to")) or Said("plain.verdict.next_screen", "the next")
    at = _time(hum(float(h["first_frame_ms"])))
    return Said("plain.verdict.handover", f"It runs past {first}'s first frame at {at}: the app went on to "
                f"{then} by itself, and the start was not over.", first=first, at=at, then=then)


def _after(report: dict[str, Any], ctx: _Ctx) -> Said | None:
    """The sentence after "The launch takes …" when the app went on drawing
    after the frame the window closed on: the window may be shorter than
    the wait, and the time limit is held against the window all the same.
    None when what came after is too little to matter.

    The stretch is measured in the repeats whose window closed on a first
    frame. Where that is some of them only, as in a set whose other repeats
    closed on `reportFullyDrawn` (#1283), the sentence says in how many,
    and does not say the window closes on a first frame as if every repeat's
    had: the warning beside it (`launch.mixed_lines`) says the rest."""
    went_on = (report.get("window") or {}).get("after")
    if not isinstance(went_on, dict) or not went_on.get("material"):
        return None
    frames = int(went_on.get("frames") or 0)
    ms = _time(hum(float(went_on.get("ms") or 0)))
    drew = (Said("plain.verdict.drew", f"drew {frames} more frame{'s' if frames != 1 else ''} over {ms}",
                 n=frames, ms=ms) if frames else Said("plain.verdict.went_on", "went on working"))
    seen = _of(went_on.get("runs") or "")
    if seen and seen[0] < seen[1]:
        some, of = seen
        rest = (f"the app {drew} after the first frame the window closes on: if the screen was not ready at "
                f"that frame, the wait was longer.")
        if ctx.noun == "launch":
            return Said("plain.verdict.after_some.launch", f"In {some} of the {of} launches {rest}",
                        some=some, n=of, drew=drew)
        if ctx.noun == "run":
            return Said("plain.verdict.after_some.run", f"In {some} of the {of} runs {rest}",
                        some=some, n=of, drew=drew)
        return Said("plain.verdict.after_some.recording", f"In {some} of the {of} recordings {rest}",
                    some=some, n=of, drew=drew)
    return Said("plain.verdict.after", f"It closes on a first frame, and the app {drew} after it: if the screen "
                f"was not ready at that frame, the wait was longer.", drew=drew)


def _time(said: str) -> Said:
    """A time as `hum` says it ("1.9 s", "480 ms"), with the message a page
    says its unit with (#1513)."""
    number, _, unit = said.partition(" ")
    if unit == "s":
        return Said("plain.unit.s", said, n=Figure(number))
    return Said("plain.unit.ms", said, n=Figure(number))


def _takes(noun: str, took: Said) -> Said:
    """The verdict's first sentence, "The launch takes 1.9 s.", one message
    for each thing a window can be (`_Ctx.noun`)."""
    if noun == "launch":
        return Said("plain.verdict.takes.launch", f"The launch takes {took}.", took=took)
    if noun == "run":
        return Said("plain.verdict.takes.run", f"The run takes {took}.", took=took)
    return Said("plain.verdict.takes.recording", f"The recording takes {took}.", took=took)


def _unmeasured(ctx: _Ctx) -> Said:
    """What a verdict with no window to judge says first."""
    if ctx.noun == "launch":
        return Said("plain.verdict.unmeasured.launch", "This recording has no measured launch to judge.")
    if ctx.noun == "run":
        return Said("plain.verdict.unmeasured.run", "This recording has no measured run to judge.")
    return Said("plain.verdict.unmeasured.recording", "This recording has no measured recording to judge.")


def _unfound(report: dict[str, Any]) -> str:
    """Which end of the scenario echolot could not find in a window that is
    not the scenario's: where it starts, when the start anchor found
    nothing; else where it ends (an end anchor that found nothing, one that
    comes only before the start, or an end the recording stopped short of)."""
    anchor = (report.get("window") or {}).get("start_anchor")
    if isinstance(anchor, dict) and (_of(anchor.get("missed")) or not anchor.get("matches")):
        return "starts"
    return "ends"


def _past(report: dict[str, Any], ctx: _Ctx, budget: float | None) -> Said:
    """The verdict on a window that is not the scenario's (`window_warning`).

    The window is the recording's, and its length says nothing about the
    scenario: neither "the launch takes 18.8 s" nor a red "9.4 times as
    long" against a limit. It says which end of the scenario echolot could
    not find and that the time was not judged (#1540). The platform's own
    start, when the trace holds one, is the platform's number, and is said
    as that."""
    starts = _unfound(report) == "starts"
    if budget:
        limit = _time(hum_limit(budget))
        parts: list[Any] = [
            Said("plain.verdict.unjudged.starts_limit", f"echolot could not find where the scenario starts, so it "
                 f"did not judge the time against the limit of {limit}.", limit=limit) if starts else
            Said("plain.verdict.unjudged.ends_limit", f"echolot could not find where the scenario ends, so it did "
                 f"not judge the time against the limit of {limit}.", limit=limit)]
    else:
        parts = [Said("plain.verdict.unjudged.starts", "echolot could not find where the scenario starts, so it "
                      "did not judge the time.") if starts else
                 Said("plain.verdict.unjudged.ends", "echolot could not find where the scenario ends, so it did not "
                      "judge the time.")]
    startup = (report.get("window") or {}).get("startup") or {}
    start_ms = startup.get("dur_ms") if isinstance(startup, dict) else None
    if isinstance(start_ms, (int, float)) and not isinstance(start_ms, bool) and start_ms > 0:
        took = _time(hum(float(start_ms)))
        parts.append(Said("plain.verdict.platform_start", f"The platform measured the start at {took}.", took=took))
    return joined(parts)


def verdict(report: dict[str, Any], ctx: _Ctx | None = None) -> dict[str, Any]:
    """The launch against the budget: how long it takes and what that means.

    With no budget there is nothing to compare with, and the verdict says so
    instead of calling the launch fine: green always means "looked at, and
    fine". A window that is not the scenario's (`window_warning`) is not
    judged at all, and `warning` carries what to read first.

    `text` is a `words.Said` made of the sentences' messages (#1513): the
    English sentence everywhere a string is read, and the reader's language
    on a page.
    """
    ctx = ctx or _Ctx(report)
    budget = _budget(report)
    warning = window_warning(report)
    if warning:
        return {"level": NOT_CHECKED, "budget_ms": budget, "ratio": None, "warning": warning,
                "text": _past(report, ctx, budget)}
    if ctx.window_ms <= 0:
        return {"level": NOT_CHECKED, "budget_ms": budget, "ratio": None, "warning": None,
                "text": _unmeasured(ctx)}
    handed = [s for s in (_handover(report), _after(report, ctx)) if s]
    if budget is None:
        return {"level": NO_LIMIT, "budget_ms": None, "ratio": None, "warning": None,
                "text": joined([_takes(ctx.noun, _time(hum(ctx.window_ms))), *handed,
                                Said("plain.verdict.no_limit",
                                     "No time limit is set, so there is nothing to compare it with.")])}
    level, ratio, text = limit_said(ctx.noun, ctx.window_ms, budget, handed)
    return {"level": level, "budget_ms": budget, "ratio": ratio, "warning": None, "text": text}


def limit_said(noun: str, window_ms: float, budget: float, handed: list[Any] | None = None,
               in_ms: bool = False, note: bool = False) -> tuple[str, float, Said]:
    """A window held against its limit: the level, the ratio, and the
    sentence, "The launch takes 1.9 s. You allowed 0.5 s, so it takes 3.8
    times as long.", with what `handed` says between the two. The
    comparison's note of the limit is this sentence of the report after, and
    a page says it anew from the times (`moves.said_notes`). With `in_ms`,
    the comparison's page's form of a window under a second, whose head says
    it in whole milliseconds (#1647): "The launch takes 400 ms. You allowed
    5 s", the limit as it was set, without a tenth that says nothing. With
    `note`, a page's sentence of a note whose bold start already says it is
    within the limit (`moves.said_notes`): the facts alone, in one sentence,
    "The launch takes 400 ms; you allowed 5 s." (#1647). The CLI and the
    files keep the sentence above."""
    # The key, and what is said from it: the sentence's ratio is `verdict.ratio`
    # rounded to one decimal, never the rounded window over the rounded budget
    # ("1.9 s" over "0.5 s" is 3.8 where 1919 ms over 520 ms is 3.7).
    ratio = round(window_ms / budget, 3)
    said = ((f"{window_ms:.0f} ms", hum_limit(budget).replace(".0 s", " s")) if in_ms and window_ms < 1000
            else hum_against(window_ms, budget, ratio))
    took, limit = (_time(x) for x in said)
    # Judged by the exact times: a window a tenth of a millisecond over the
    # limit has a ratio that rounds to 1.0 and is still not within it.
    if window_ms <= budget:
        level = FINE
        rest = Said("plain.verdict.within", f"You allowed {limit}, so it is within the limit.", limit=limit)
    else:
        level = WORTH_A_LOOK if ratio <= OVER_BUDGET else NEEDS_ATTENTION
        over = round((ratio - 1) * 100)
        times = Figure(f"{ratio:.1f}")
        rest = (Said("plain.verdict.times", f"You allowed {limit}, so it takes {times} times as long.",
                     limit=limit, times=times) if ratio >= 2 else
                Said("plain.verdict.over", f"You allowed {limit}, so it runs {over}% over.", limit=limit, over=over)
                if over >= 1 else
                Said("plain.verdict.just_over", f"You allowed {limit}, so it is just over the limit.", limit=limit))
    said = joined([_takes(noun, took), *(handed or []), rest])
    if note and level == FINE and not handed:
        said = Said(_TAKES_WITHIN.get(noun, _TAKES_WITHIN["recording"]),
                    f"The {noun if noun in _TAKES_WITHIN else 'recording'} takes {took}; you allowed {limit}.",
                    took=took, limit=limit)
    return level, ratio, said


def for_page(part: Any) -> Any:
    """A part of the verdict's sentence as a page says it under the bold
    "Within the limit" beside it: "You allowed 5.0 s.", not "…, so it is
    within the limit." a second time (#1647). The CLI says the whole
    sentence, with no word beside it."""
    if isinstance(part, Said) and part.key == "plain.verdict.within":
        limit = part.args.get("limit")
        return Said("plain.verdict.within_page", f"You allowed {limit}.", limit=limit)
    return part


# The note of a window within its limit, by what the window is (`limit_said`).
_TAKES_WITHIN = {"launch": "plain.verdict.takes_within.launch", "run": "plain.verdict.takes_within.run",
                 "recording": "plain.verdict.takes_within.recording"}


def said_verdict(report: dict[str, Any], ctx: _Ctx | None = None) -> dict[str, Any]:
    """The report's verdict with its sentence as the messages a page says it
    with (#1513), for a report read from its file, where `text` is a plain
    string: read anew from the report's figures where that says what the
    file says. A report another version wrote keeps its own words. So does
    its warning of a window that is not the scenario's, which a page says
    in its own words where it says what the file says (#1554)."""
    stored = dict(report.get("verdict") or {})
    if stored.get("warning") and str(window_warning(report)) == str(stored["warning"]):
        stored["warning"] = window_warning(report, page=True)
    if isinstance(stored.get("text"), Said) or not stored.get("text"):
        return stored
    fresh = verdict(report, ctx)["text"]
    if str(fresh) == stored.get("text"):
        stored["text"] = fresh
    return stored


def said_plain(det: dict[str, Any], report: dict[str, Any], ctx: _Ctx | None = None) -> dict[str, Any]:
    """A detector's plain reading with what it found, and what its check did
    not see (`also`), as the messages a page says them with (#1533), for a
    report read from its file, where both are plain strings: read anew from
    the rows where that says what the file says. A report another version
    wrote keeps its own words."""
    words = dict(det.get("plain") or {})
    ctx = ctx or _Ctx(report)
    for key, read in (("found", lambda: found(det, report, ctx)),
                      ("also", lambda: unjudged_said(report) if det.get("id") == "frame_jank" else None)):
        stored = words.get(key)
        if not stored or isinstance(stored, Said):
            continue
        try:
            fresh = read()
        except Exception:  # a row this version cannot read keeps the file's words
            continue
        if str(fresh) == stored:
            words[key] = fresh
    return words


# ---------------------------------------------------------------------------
# into the report


def is_read(report: dict[str, Any]) -> bool:
    """Does a report carry the plain reading of this version? One whose
    verdict has no `warning` was read before a missed anchor was (#557), and
    its verdict may judge a window that is not the scenario's."""
    dets = report.get("detectors") or []
    v = report.get("verdict")
    return (isinstance(v, dict) and "warning" in v
            and all("plain" in d and "attention" in d for d in dets))


def annotate(report: dict[str, Any]) -> dict[str, Any]:
    """Writes the plain reading into a report, in place: per detector `plain`
    (title, why, clean, found, reason) and `attention`, and at the top
    `verdict`. Reads only what a report already holds, so it can run again,
    and again after something else has changed an entry (`checked`)."""
    ctx = _Ctx(report)
    shipped = shipped_texts()
    for det in report.get("detectors") or []:
        level = attention(det, report, ctx)
        title, why, clean = fixed_texts(det.get("id", ""), det.get("title", ""), shipped)
        reason = _reason(det) if level == NOT_CHECKED else None
        try:
            text = found(det, report, ctx)
        except Exception as e:  # a sentence is never worth an analysis that failed
            print(f"[!] plain reading of {det.get('id')}: {e}", file=sys.stderr)
            rows = sorted(det.get("rows") or [], key=lambda r: -_value(r))
            text = _f_generic(rows, ctx) if rows else None
        if det.get("id") == "frame_jank" and none_drawn(report):
            clean = NONE_DRAWN
        det["attention"] = level
        det["plain"] = {"title": title, "why": why, "clean": clean,
                        "found": text, "reason": reason}
        also = unjudged_said(report) if det.get("id") == "frame_jank" else None
        if also:
            det["plain"]["also"] = also
    report["verdict"] = verdict(report, ctx)
    return report


def with_reading(report: dict[str, Any]) -> dict[str, Any]:
    """The report with its plain reading. One written before those keys gets
    them worked out on a copy: the file is not touched. `render`, the report
    page and `moves` read a report through this, so a report written by an
    older version reads the same in each (#994)."""
    if is_read(report):
        return report
    return annotate(copy.deepcopy(report))


# ---------------------------------------------------------------------------
# for a terminal

_MARK = {NEEDS_ATTENTION: "!", WORTH_A_LOOK: "~"}


def _weight(det: dict[str, Any]) -> float:
    return max((_value(r) for r in det.get("rows") or []), default=0.0)


def render(report: dict[str, Any], width: int | None = None) -> str:
    """The report as a list a person reads: the verdict, what needs a look
    first, and the rest as a count. A report that already carries the reading
    is read as it says; an older one gets it worked out here."""
    report = with_reading(report)
    dets = report.get("detectors") or []
    width = width or max(60, min(100, shutil.get_terminal_size((100, 24)).columns))

    def wrap(text: str, first: str, rest: str) -> list[str]:
        return textwrap.wrap(text, width=width, initial_indent=first,
                             subsequent_indent=rest) or [first.rstrip()]

    v = report["verdict"]
    label = verdict_word(v["level"]).upper()
    # A window that is not the scenario's is said before anything else.
    lines = (wrap(v["warning"], f"{'WINDOW':<18}", " " * 18) + [""]) if v.get("warning") else []
    lines += wrap(v["text"], f"{label:<18}", " " * 18)
    listed = sorted((d for d in dets if d["attention"] in _MARK),
                    key=lambda d: (LEVELS.index(d["attention"]), -_weight(d)))
    if listed:
        lines.append("")
    for d in listed:
        lines.append(f" {_MARK[d['attention']]}  {d['plain']['title']}")
        lines += wrap(" ".join(t for t in (d["plain"]["found"], d["plain"].get("also")) if t),
                      "    ", "    ")
    # A fine check that did not see everything says what it did not see,
    # rather than being only counted among the fine (#1011); and so does one
    # that had nothing to look at (#1212).
    for d in dets:
        words = d["plain"]
        if d["attention"] == FINE and (words.get("also") or words.get("clean") == NONE_DRAWN):
            lines += ["", f" ok {words['title']}"]
            lines += wrap(" ".join(t for t in (words.get("clean"), words.get("also")) if t),
                          "    ", "    ")
    fine = sum(1 for d in dets if d["attention"] == FINE)
    blind = [d for d in dets if d["attention"] == NOT_CHECKED]
    parts = []
    if fine:
        parts.append(f"ok {fine} {'check is' if fine == 1 else 'checks are'} fine")
    if blind:
        parts.append(f"-  {len(blind)} could not be checked")
    if parts:
        lines += ["", " " + "     ".join(parts)]
    # A reason shared by several is said once, with their titles: a report from
    # before the `checked` key has one for every silent check.
    reasons: dict[str, list[str]] = {}
    for d in blind:
        reasons.setdefault(d["plain"]["reason"] or _COULD_NOT, []).append(d["plain"]["title"])
    for reason, titles in reasons.items():
        lines += wrap(f"{', '.join(titles)}: {reason}", "    ", "      ")
    off = (report.get("summary") or {}).get("absent_ids") or []
    if off:
        lines += ["", f" {_count(len(off), 'more check is', 'more checks are')} "
                      f"switched off in the config."]
    return "\n".join(lines)
