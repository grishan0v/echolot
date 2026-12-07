"""What a detector reads, and whether the trace holds it (#441).

A detector with no rows says one thing: it ran, and nothing cleared its bar.
Some are silent for another reason: the trace does not hold what they read.
`io_wait` reads the kernel's reason for a sleep, and a recording made without
the platform's state has none. `composables` reads names that are written
only when somebody switched that on, and `frame_jank` a frame timeline that
phones older than Android 12 do not write. Left alone, the two silences read
alike, to an agent and to a person, and a list that marks every silent check
fine would tick the ones that never looked.

So a detector says what it reads, in its header, straight after `@why`:

    -- @needs: platform_state

and `analyze` asks each trace once for each source a planned detector names.
A detector that reads only what every recording `collect` makes holds — the
slices of the app, the threads' states, who woke whom — declares nothing.
What a source is, and how its presence is told, is in `SOURCES` below.

The answer is two keys on the detector's entry in `report.json`:

    "checked": true | false      did it look
    "reason": "…"                only when false: one sentence a person can read

For a set of repeats a detector counts as checked only when every repeat held
what it reads (`merged`). A report written before the keys existed has
neither, which means unknown, and never checked.

One source is asked of the window and not of the recording: the start of
the app's process, which `app_init` reads (#519). A recording holds every
category it asked for wherever the window lies, but a scroll, a tap, a warm
start and a recording made outside any scenario hold no `bindApplication`
in their window, and "nothing took long before the first screen" was the
report's answer about a first screen that never was. Such a detector is not
checked either, and the report says it in a line of its own: nothing is
wrong with the recording, and no other recording of the same window would
let it look.

An app that composed nothing is said the same way (#1309). Its recording
holds no composable names however it was made, and "switch them on" sent a
person to record again for nothing. The Compose runtime writes sections of
its own whether or not the names were asked for, so a recording that asked
for the app's own sections and holds none of the runtime's is of an app that
composed nothing: one that draws with Views, and the check does not apply.

Presence is positive evidence only. Where the trace itself cannot say — a
recording with no composable names might be one nobody asked for, or an app
that has none — the recording's own account of itself is used: the config the
tracing service writes into the trace, or what `analyze` already read into the
report's `environment`. Where neither says, the source is not held, and that
is the safe side: a check that is marked "not checked" for nothing costs a
re-recording, and one marked fine that never looked costs the answer.
"""

from __future__ import annotations

import fnmatch
import re
import sys
from dataclasses import dataclass
from typing import Any, Callable

# What a detector that failed to run says: it did not look either.
FAILED = ("The check failed on this recording, so it says nothing about it; "
          "the error is in the report.")


class Probe:
    """What a source's test looks at: one trace and what its report already says.

    `environment` is the report's own block for this trace, so that a source
    the report has already measured is not measured twice.
    """

    def __init__(self, tp: Any, environment: dict[str, Any] | None = None):
        self.tp = tp
        self.environment = environment or {}
        self._config: str | None = None
        self._read = False

    def any(self, sql: str) -> bool:
        """Whether the query returns a row. A query the trace cannot answer is no."""
        try:
            return bool(self.tp.query(sql))
        except Exception as e:  # a table this trace_processor does not have
            print(f"[!] needs: {e}", file=sys.stderr)
            return False

    def config(self) -> str | None:
        """The recording's own config as trace_processor prints it back.

        None for a trace that carries none: one made by a tool that does not
        write it, or put together by hand.
        """
        if not self._read:
            self._read = True
            try:
                rows = self.tp.query("SELECT str_value AS text FROM metadata "
                                     "WHERE name = 'trace_config_pbtxt'")
                self._config = (rows[0]["text"] if rows else None) or None
            except Exception as e:  # a trace_processor without the key
                print(f"[!] needs: {e}", file=sys.stderr)
        return self._config

    def categories(self) -> set[str] | None:
        """The atrace categories the recording asked for, None when it does not say."""
        text = self.config()
        if text is None:
            return None
        return set(re.findall(r'atrace_categories:\s*"([^"]+)"', text))

    def apps(self) -> set[str] | None:
        """The apps whose own sections the recording asked for, None when it does not say."""
        text = self.config()
        if text is None:
            return None
        return set(re.findall(r'atrace_apps:\s*"([^"]+)"', text))

    def process(self) -> str | None:
        """The name of the app's process the report reads, None when it cannot be read."""
        try:
            rows = self.tp.query("SELECT name FROM _proc")
        except Exception as e:  # no process picked yet
            print(f"[!] needs: {e}", file=sys.stderr)
            return None
        return (rows[0].get("name") if rows else None) or None


@dataclass(frozen=True)
class Source:
    """Something a trace may or may not hold, and what to say when it does not."""
    id: str
    holds: Callable[[Probe], bool]
    missing: Callable[[Probe], str]
    # What it is and what puts it in a recording, for `echolot explain`
    # (#494): an agent asking about one detector, before any trace is open.
    about: str = ""
    # Asked of the scenario's window rather than of the whole recording.
    window: bool = False
    # Held only by a recording made for debugging, which no timing round is
    # (#1387). A detector that needs it is left out of a report whose trace
    # does not hold it, neither run nor said to be missing: that is the
    # ordinary case, and a warning on every timing round would say nothing.
    debugging: bool = False


def _platform_state(p: Probe) -> bool:
    # `sched/sched_blocked_reason` writes `io_wait` on the state a thread is
    # woken out of uninterruptible sleep, and nothing else does, so one row
    # with a value anywhere in the trace says the event was recorded. The
    # whole trace and not the window: a recording either carried the event or
    # did not, and a window of half a second can hold no sleep of the app's
    # while the phone as a whole held thousands.
    return p.any("SELECT 1 FROM thread_state WHERE io_wait IS NOT NULL LIMIT 1")


NO_PLATFORM_STATE = ("The recording does not carry the phone's own state, such as why a "
                     "thread went to sleep, so there was nothing for this check to read.")


def _no_platform_state(p: Probe) -> str:
    return NO_PLATFORM_STATE


def _frame_timeline(p: Probe) -> bool:
    # SurfaceFlinger's frames, the app's and its own display frames alike:
    # any row says the data source ran. The app's own frames are not asked
    # for. An app that drew nothing while the recording ran is a quiet
    # detector that looked, and that is a different answer, which the plain
    # reading and the report say (`plain.none_drawn`, #1212).
    return p.any("SELECT 1 FROM actual_frame_timeline_slice LIMIT 1")


NO_FRAME_TIMELINE = ("The recording carries no frame timeline, the screen's own record "
                     "of when each frame was due: phones older than Android 12 do not "
                     "write one, and a recording has to ask for it.")


def _no_frame_timeline(p: Probe) -> str:
    return NO_FRAME_TIMELINE


def _composable_names(p: Probe) -> bool:
    # What `analyze` read into `environment.compose_names`: the composable
    # calls on the main thread inside the window, in runtime-tracing's shape.
    # A trace with none cannot tell an app that does not write them from a
    # recording that did not ask, and the detector cannot see either.
    return bool((p.environment.get("compose_names") or {}).get("calls"))


# The sections the Compose runtime writes through `android.os.Trace`, whatever
# runtime-tracing does: `Compose:recompose` around every composition, the first
# one included, `Recomposer:*` around a frame's recompositions, `AndroidOwner:*`
# around a `ComposeView`'s measure and layout. They are the app's own sections,
# in a recording that asked for those (`atrace_apps`), and R8 keeps them.
COMPOSE_SECTIONS = ("Compose:*", "Recomposer:*", "AndroidOwner:*")

NO_COMPOSITION = ("Nothing in the app was composed while this recorded: its "
                  "process wrote none of the sections the Compose runtime "
                  "writes, so there are no composables for this check to name. "
                  "An app that draws with Views has none, and the check does "
                  "not apply to it.")


def _composed_nothing(p: Probe) -> bool:
    """The recording asked for the app's own sections and holds none of Compose's (#1309).

    What tells an app with no Compose from a recording that did not ask for
    the names: the runtime writes its own sections whether or not anybody
    asked for the names, so a Compose app that composed anything while it
    recorded wrote one. The whole recording and not the window, and the
    process's every thread: a window of a Compose app that recomposed
    nothing still has the first composition before it. Positive evidence
    only, like the rest: a recording that does not say it asked for the
    app's sections, or a query the trace cannot answer, is not "nothing".
    """
    apps, name = p.apps(), p.process()
    if not apps or not name:
        return False
    base = name.split(":", 1)[0]
    if not any(a == "*" or fnmatch.fnmatchcase(name, a) or fnmatch.fnmatchcase(base, a)
               for a in apps):
        return False
    globs = " OR ".join(f"name GLOB '{g}'" for g in COMPOSE_SECTIONS)
    return p.any(f"SELECT 1 WHERE NOT EXISTS (SELECT 1 FROM _slice WHERE {globs})")


NAMES_NOT_ARRIVED = ("The recording asked for the names of composables and none "
                     "arrived: the app is not set up to write them, or it has no "
                     "composables.")
NO_NAMES = ("The recording does not carry the names of composables, which have "
            "to be switched on when recording.")


def _no_composable_names(p: Probe) -> str:
    if _composed_nothing(p):
        return NO_COMPOSITION
    if (p.environment.get("compose_names") or {}).get("asked"):
        return NAMES_NOT_ARRIVED
    return NO_NAMES


def _recomposition_tracing(p: Probe) -> bool:
    # What `analyze` read into `environment.recomposition_tracing` (#1386):
    # what Compose 1.13's recomposition tracing wrote, anywhere in the trace.
    # The whole trace and not the window: a cold start's window ends at its
    # first frame, before anything recomposed, and a recording made with the
    # tracing that recomposed nothing in its window is a quiet detector that
    # looked, not one that could not.
    return bool(p.environment.get("recomposition_tracing"))


NO_RECOMPOSITION_TRACING = ("The recording does not carry recomposition tracing, Compose 1.13's "
                            "record of what made each part of the screen recompose, which is "
                            "switched on for a recording of its own.")


def _no_recomposition_tracing(p: Probe) -> str:
    if _composed_nothing(p):
        return NO_COMPOSITION
    return NO_RECOMPOSITION_TRACING


def _process_start(p: Probe) -> bool:
    # What `app_init` reads, by its own rule: the main thread's
    # `bindApplication` in the window, with a length. The platform writes it
    # as the app's process starts, under the `am` category; a warm or hot
    # start has a process already, and writes none.
    return p.any("SELECT 1 FROM _slice_win WHERE is_main_thread = 1 "
                 "AND name = 'bindApplication' AND dur > 0 LIMIT 1")


NO_PROCESS_START = ("The window holds no start of the app's process "
                    "(`bindApplication`): what this check measures runs only as "
                    "the process starts, on a cold start, so there was nothing "
                    "for it to read.")


# The categories a detector reads, in the words a person has for them.
CATEGORIES = {
    "am": "the system's activity records, where it notes freezes and app starts",
    "dalvik": "the Android runtime's records, where it notes garbage collection "
              "and lock waits",
    "binder_driver": "the records of calls between processes",
}


def _unsaid(name: str) -> str:
    return (f"The recording does not say which records it asked for, so it "
            f"cannot be told whether it holds {CATEGORIES[name]}, which this "
            f"check reads.")


def _not_asked(name: str) -> str:
    return f"The recording did not ask for {CATEGORIES[name]}, which this check reads."


def _category(name: str) -> Source:
    def holds(p: Probe) -> bool:
        return name in (p.categories() or ())

    def missing(p: Probe) -> str:
        return _unsaid(name) if p.categories() is None else _not_asked(name)

    return Source(f"atrace:{name}", holds, missing,
                  f"{CATEGORIES[name]} — the `{name}` atrace category, in "
                  f"`runner.atrace_categories` by default")


# Every sentence a reason a check did not run is made of, by the message a
# page says it with in its language (#1541). The report keeps the English,
# the sentences joined (`verdict`), and a page finds each in it by its words
# (`pages.i18n.reason`); `en.json` holds each one to the letter.
SENTENCES: dict[str, str] = {
    "needs.failed": FAILED,
    "needs.platform_state": NO_PLATFORM_STATE,
    "needs.frame_timeline": NO_FRAME_TIMELINE,
    "needs.no_composition": NO_COMPOSITION,
    "needs.names_not_arrived": NAMES_NOT_ARRIVED,
    "needs.no_names": NO_NAMES,
    "needs.recomposition_tracing": NO_RECOMPOSITION_TRACING,
    "needs.process_start": NO_PROCESS_START,
    "needs.unsaid.am": _unsaid("am"),
    "needs.unsaid.dalvik": _unsaid("dalvik"),
    "needs.unsaid.binder_driver": _unsaid("binder_driver"),
    "needs.not_asked.am": _not_asked("am"),
    "needs.not_asked.dalvik": _not_asked("dalvik"),
    "needs.not_asked.binder_driver": _not_asked("binder_driver"),
}


SOURCES: dict[str, Source] = {s.id: s for s in (
    Source("platform_state", _platform_state, _no_platform_state,
           "why a thread went to sleep in the kernel, the "
           "`sched/sched_blocked_reason` event: `collect` records it unless "
           "`runner.environment: false`"),
    Source("frame_timeline", _frame_timeline, _no_frame_timeline,
           "SurfaceFlinger's record of every frame, its deadline and what it "
           "took: Android 12 or newer, and `collect` asks for it"),
    Source("composable_names", _composable_names, _no_composable_names,
           "the names `runtime-tracing` writes for every composable call: "
           "`runner.compose_names: true`, for an app that carries it. An app "
           "that composed nothing while it recorded has none to name, and "
           "the check does not apply to it"),
    Source("recomposition_tracing", _recomposition_tracing, _no_recomposition_tracing,
           "Compose 1.13's record of what made each composable recompose, the "
           "state written or the scope invalidated and its stack: "
           "`runner.recomposition_tracing: true`, for a debuggable build on "
           "`runtime-tracing` 1.13 or later. Never for timing, so a report "
           "of a recording without it leaves out the detectors that read it",
           debugging=True),
    Source("process_start", _process_start, lambda p: NO_PROCESS_START,
           "the app's process starting inside the window, its "
           "`bindApplication`: a cold start the window covers, as a launch "
           "scenario's does, and no warm start, scroll or tap",
           window=True),
    *(_category(name) for name in CATEGORIES),
)}


def parse(value: str | None) -> tuple[str, ...]:
    """What a header's `-- @needs:` says: source names, comma-separated.

    A name that is not a source is refused when the detector is loaded. Left
    to run, a typo would ask the trace for something nobody defined, and the
    detector would read as checked.
    """
    names = [n.strip() for n in (value or "").split(",") if n.strip()]
    for name in names:
        if name not in SOURCES:
            raise ValueError(f"@needs: '{name}' is not a source. The sources "
                             f"are: {', '.join(SOURCES)}")
    return tuple(dict.fromkeys(names))


def survey(tp: Any, environment: dict[str, Any] | None,
           wanted: set[str]) -> dict[str, str | None]:
    """Each wanted source: None when the trace holds it, else why it does not.

    Only what a detector in this run needs is asked of the trace. A source of
    the window (`Source.window`) is asked of the window the trace has open.
    """
    probe = Probe(tp, environment)
    return {name: None if SOURCES[name].holds(probe) else SOURCES[name].missing(probe)
            for name in sorted(wanted)}


def debugging_only(detectors) -> set[str]:
    """The ids of `detectors` that read a source only a recording made for
    debugging holds (`Source.debugging`): left out of an ordinary round's
    report, which runs the rest."""
    return {d.id for d in detectors if any(SOURCES[n].debugging for n in d.needs)}


def left_out(needs: tuple[str, ...], held: dict[str, str | None]) -> bool:
    """Whether a detector is left out of this trace's report altogether: it
    needs a source only a recording made for debugging holds, and this trace
    does not hold it (`Source.debugging`)."""
    return any(SOURCES[n].debugging and held.get(n) for n in needs)


def verdict(needs: tuple[str, ...], held: dict[str, str | None],
            error: str | None = None) -> dict[str, Any]:
    """`checked`, and `reason` when it is false, for one detector on one trace.

    A detector that failed did not look either, so it is not checked, and the
    reason says to read its error. What the trace lacks comes first when both
    are true: that is the cause a person can do something about.

    Every source that is missing is said, in the order the header names
    them: a recording without `am` has no `bindApplication` in any window,
    and that comes second, after what explains it.
    """
    lacking = [held[n] for n in needs if held.get(n)]
    if lacking:
        return {"checked": False, "reason": " ".join(lacking)}
    if error:
        return {"checked": False, "reason": FAILED}
    return {"checked": True}


def merged(runs: list[dict[str, Any]]) -> dict[str, Any]:
    """`checked` and `reason` for a detector merged from its repeats.

    Checked only when every repeat was. One repeat that lacked what the
    detector reads is a repeat whose silence says nothing, and its rows are in
    the medians all the same, so the set says so, with how many. A repeat from
    a report that carries no `checked` is unknown, which is never enough to
    call the set checked: the result then has neither key.
    """
    known = [r for r in runs if "checked" in r]
    if not known:
        return {}
    lacking = [r for r in known if r["checked"] is False]
    if not lacking:
        return {"checked": True} if len(known) == len(runs) else {}
    reasons = list(dict.fromkeys(r.get("reason") or FAILED for r in lacking))
    reason = " ".join(reasons)
    if len(lacking) < len(runs):
        reason = f"{reason.rstrip('.')} ({len(lacking)} of the {len(runs)} recordings)."
    return {"checked": False, "reason": reason}


def could_not_run(detector: dict[str, Any] | None) -> bool:
    """A detector the trace did not give what it reads.

    Not one that failed: its `error` has its own path through the report and
    through `compare`, and a merged detector that failed in some repeats and
    ran in the rest is compared on those rows, as it always was.
    """
    return bool(detector and detector.get("checked") is False
                and not detector.get("error"))


def said(detectors: list[dict[str, Any]]) -> tuple[int, str] | None:
    """How many detectors could not run, and why, in one run of sentences.

    Grouped by the reason, which is a sentence of its own and names what is
    missing, so that detectors lacking the same thing are said together:
    "`io_wait`, `main_thread_kernel_waits` — The recording does not carry …".
    None when every one looked.
    """
    groups: dict[str, list[str]] = {}
    for d in detectors:
        if could_not_run(d):
            groups.setdefault(d.get("reason") or FAILED, []).append(d["id"])
    if not groups:
        return None
    return (sum(len(ids) for ids in groups.values()),
            " ".join(f"{', '.join(f'`{i}`' for i in ids)} — {reason}"
                     for reason, ids in groups.items()))


def of_window(reason: str | None) -> bool:
    """Whether a detector's reason is the window's alone: what it reads is in
    no recording of this window, and nothing is wrong with the recording.

    A window of an app that composed nothing is one too (#1309): no
    recording of it holds a composable to name, however it asks.

    Told by the sentence itself, which leads the reason when the recording
    held everything else (`verdict` keeps the header's order) and keeps its
    words through a merge, which only adds how many recordings.
    """
    said = [s.missing(Probe(None)) for s in SOURCES.values() if s.window]
    said.append(NO_COMPOSITION)
    return bool(reason) and any(reason.startswith(w.rstrip(".")) for w in said)


def line(detectors: list[dict[str, Any]]) -> str | None:
    """The lines report.md says it with, next to the one about detectors turned off.

    Two kinds, one line each. A recording that does not hold what a detector
    reads is worth a warning: another recording lets it look. A window that
    does not is the scenario's nature, and is said without one: a scroll
    lets no check of a launch look, however it is recorded.
    """
    blind = [d for d in detectors if could_not_run(d)]
    recording = said([d for d in blind if not of_window(d.get("reason"))])
    window = said([d for d in blind if of_window(d.get("reason"))])
    out = []
    if recording is not None:
        count, why = recording
        out.append(
            f"> ⚠️ {count} detector(s) could not run, because the trace does not "
            f"hold what they read. Their silence says nothing about the app. "
            f"{why} A recording that holds what they read lets them look; until "
            f"then those checks are open.")
    if window is not None:
        count, why = window
        out.append(
            f"> {count} detector(s) did not look, because what they read is not "
            f"in this window. Their silence says nothing about the app. {why}")
    return "\n".join(out) or None
