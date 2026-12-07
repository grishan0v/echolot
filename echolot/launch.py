"""The window of a launch scenario, taken from the trace and not from anchors.

`scenario.window: launch` is the one scenario whose window nobody has to
name. The hardest field before a first report is where the window ends: a
person on their own cannot say which slice means "ready" before they have
seen a trace, and for how the app opens they do not have to. The platform
records every launch, from the intent to the first frame, and an app that
knows when its content is there says so with `reportFullyDrawn()`.

The rule, decided on 158 real traces of launches (#446):

- the window starts where the launch starts, as the platform records it: the
  intent, before the app's process exists;
- it ends at the later of two moments: the launch's end, and the end of the
  app's first main-thread `reportFullyDrawn` slice at or after the launch's
  start. Where the app's slice is missing, system_server's record of the
  same call stands in for it. Where neither exists, the launch's end closes
  the window.

Nobody chooses between the two ends, and the report says which rule the
trace was cut by: `window.defined_by` is `launch+reportFullyDrawn` for an app
that called it, and `launch` for one that did not. Which of the two moments
came later is not the rule but part of what is measured (#1279): an app that
calls `reportFullyDrawn` once its content has loaded races its own first
frame, and a change that delays that frame turns calls made after it into
calls made before it. So a call before the first frame is the same window,
and the report counts such repeats (`window.before_first_frame`, or
`before_first_frame_runs` over a set). An app that calls it and one that
does not are two windows, and `compare` refuses one against the other.

A start the app hands over is one launch for the user and two for the
platform (#1008). A splash that draws a frame, then starts the app's main
activity by itself and finishes, has the platform record a second launch,
`completed-same-process`, from the app's own call to that activity's first
frame. Closed on the first, the window was the splash: on a real app 181 ms
of the 690 a person waited before the map, with 181 ms of the app's own
start on the main thread after it, outside, and called fine. So the launch
runs on through each launch the app went on to by itself: of the same app,
begun after the one before had ended, with no input to the app between the
two, and with the activity the one before ended on finished once the next
was under way, as a splash, a trampoline or a gate is. An activity the app
starts over its main screen, which stays beneath it, is not followed. The
window then closes at the last such launch's end, or on `reportFullyDrawn`
after it, and `defined_by` is `launch+handover`. The platform merges an
activity started before the first frame into the launch by itself (#909),
so with this the window is the same whichever side of the splash's first
frame the app hands over on.

The call is read from its slice and not from Perfetto's time to full
display. That table needs frame-timeline data, which most recordings here
lacked, and it adds one frame to the same moment.

The bounds are computed here, in Python, between the two SQL passes:
`context.sql` is kept to the old, stable tables on purpose, and the launch
comes from a standard-library module. Everything after is unchanged. No
detector reads an anchor; they read the window's two numbers.

The other window with no anchor is the whole trace (#519): `window: whole`,
or `analyze --whole-trace` for a recording made outside any scenario. Its
`defined_by` is `whole`, and it is the one window a report may call the
whole trace. One cut by anchors that matched nothing runs over the process's
own first and last slices instead, and says so (#614).

The third is a range (#1256): `analyze --range <start>..<end>`, a stretch of
one trace someone spotted in Perfetto. Its `defined_by` is `range`, and
`window.range` keeps the bounds both ways, as raw trace nanoseconds and as
milliseconds from the trace's start.
"""

from __future__ import annotations

import re
import sys
from pathlib import Path
from typing import Any

from .config import RANGE, ConfigError, NoWindow, Range
from .tp import sql_value

# `window.defined_by`: what closed a launch window. A window cut by the
# config's anchors has no such key.
LAUNCH = "launch"
FULLY_DRAWN = "launch+reportFullyDrawn"
# A launch run on through the launches the app went on to by itself (#1008).
HANDOVER = "launch+handover"
# The whole trace, from its first moment to its last.
WHOLE = "whole"

# `window.report_fully_drawn`: where the call was read. None when the trace
# holds no call after the launch began.
APP = "app"
SYSTEM_SERVER = "system_server"

# A slice still open when the recording stopped ends with the trace, as an
# anchor's does (context.sql).
_END = "CASE WHEN dur < 0 THEN (SELECT end_ts FROM trace_bounds) ELSE ts + dur END"

# The packages the system's permission dialog belongs to: the permission
# controller from Android 10 on, under Google's name or the platform's, and
# the package installer before it. An app that asks for a permission before
# its first frame has the dialog started over it, and the platform's launch
# ends on the dialog: the launch the trace records, and the activity
# `am start -W` names, are the permission controller's (#810).
PERMISSION_DIALOGS = ("com.google.android.permissioncontroller",
                      "com.android.permissioncontroller",
                      "com.android.packageinstaller")

# The permission an app asks for at its start on Android 13 and later most
# often: the one that took the launches of #810.
NOTIFICATIONS = "android.permission.POST_NOTIFICATIONS"


def permission_dialog(name: str | None) -> bool:
    """Whether a package, or a component `pkg/Class`, is the system's
    permission dialog's."""
    return bool(name) and name.strip().split("/", 1)[0] in PERMISSION_DIALOGS


def grant_said(package: str, ungranted: list[str] | None = None) -> str:
    """What to do about a permission dialog that takes the app's launch: grant
    the permission once, before recording, and the dialog does not come again.

    `ungranted` is the runtime permissions the app held without a grant when
    `collect` saw the dialog, as `dumpsys package` listed them; the dialog
    asks for one of them, and the dump does not say which. Without them the
    command names the usual one and how to list the rest.
    """
    if ungranted:
        first = NOTIFICATIONS if NOTIFICATIONS in ungranted else ungranted[0]
        others = [p for p in ungranted if p != first]
        shown = ", ".join(f"`{p}`" for p in others[:4])
        more = f" and {len(others) - 4} more" if len(others) > 4 else ""
        rest = (f" (it held {shown}{more} ungranted too; the dialog asks for one of "
                f"them)" if others else "")
        return (f"grant it once before recording, `adb shell pm grant {package} "
                f"{first}`{rest}, or tap Allow on the phone")
    return (f"grant it once before recording, `adb shell pm grant {package} "
            f"<permission>`, or tap Allow on the phone. On Android 13 and later the "
            f"one an app asks for at its start is most often `{NOTIFICATIONS}`; "
            f"`adb shell dumpsys package {package}` lists the ones it lacks as "
            f"`granted=false` under `runtime permissions`")


def _no_launch(process: str, trace: str | None, launches: list[dict],
               stranger: dict[str, Any] | None = None, kept: bool = True) -> str:
    """Why the trace holds no launch of `process`, from what it holds instead
    and from what `collect` kept beside it, and what to do.

    `kept` is whether the trace stays where it was read. One that does not,
    `collect`'s first repeat in a round it stops, gets no advice to read it.

    A permission dialog started over the app before its first frame takes the
    launch: the trace's launch is the permission controller's, and the
    sentence used to send a person recorded with `runner.mode: launch` to
    set `runner.mode: launch` (#810). That advice is kept for a trace whose
    recording is not known to have started the app.

    `stranger` is `_stranger`'s: the process the mask took is not the app's
    own. Then the sentence is about the app, and says which process was
    found in its place (#466).
    """
    from . import recording

    if stranger:
        return _not_the_app(process, trace, launches, stranger, kept)
    package = process.split(":", 1)[0]
    where = f" {Path(trace).name}" if trace else ""
    head = f"no launch of {process} in trace{where}"
    record = _kept(trace)
    others = _others(package, launches)
    dialog = _dialog(package, launches, record)
    if dialog:
        ungranted = record.get("ungranted")
        return (f"{head}: its launch is {dialog}'s. A permission dialog came up over "
                f"the app before its first frame, and the platform's launch ended on "
                f"the dialog, so `window: launch` has nothing of the app's to take the "
                f"window from, and every recording will hold the same until the "
                f"permission is granted: "
                f"{grant_said(package, ungranted if isinstance(ungranted, list) else None)}. "
                f"Then record again.")
    held = (f"; the launches it holds are of {', '.join(others)}" if others else "")
    started = recording.kept(trace, "runner") == "launch" if trace else False
    probe = ": `echolot probe` on the trace lists what it holds" if kept else ""
    how = ("`collect` started the app inside this recording (`runner.mode: launch`), "
           f"and the platform recorded no launch of it as the app's{probe}" if started else
           "The platform records a launch when the app is started inside the "
           "recording: `runner.mode: launch` does that, and so does a startup "
           "macrobenchmark")
    return (f"{head}{held}, so `window: launch` has nothing to take the window "
            f"from. {how}. For a scenario that is not a launch, name `start` and "
            f"`end` instead.")


def _kept(trace: str | None) -> dict[str, Any]:
    """What `collect` kept beside the trace of the launch it started, {} for
    a trace it did not record."""
    from . import recording

    record = recording.kept(trace, "launch") if trace else None
    return record if isinstance(record, dict) else {}


def launched(launch: dict) -> str:
    """The package a launch of `android_startups` is of: its `package` up to
    the first `:`, the whole of it when it holds none. An Android package's
    name cannot hold a colon, and the platform has written one after it:
    Android 11 on a Xiaomi phone names its launch `launching:
    <package>:<time it began>`, and the module reads the time into the
    package."""
    return str(launch.get("package") or "").split(":", 1)[0]


# `launched`, in SQL, of a column named `package`.
LAUNCHED = "substr(package, 1, instr(package || ':', ':') - 1)"


def _others(package: str, launches: list[dict]) -> list[str]:
    """The packages of the trace's launches that are not the app's, each once."""
    return list(dict.fromkeys(launched(s) for s in launches
                              if launched(s) and launched(s) != package))


def _dialog(package: str, launches: list[dict], record: dict[str, Any]) -> str | None:
    """The permission dialog's package when one took the launch (#810): read
    from the trace's launches, or from the activity `collect` kept beside a
    trace that holds none."""
    dialog = next((p for p in _others(package, launches) if permission_dialog(p)), None)
    if dialog is None and permission_dialog(record.get("activity")):
        dialog = str(record["activity"]).split("/", 1)[0]
    return dialog


# Where a cold start was when its main thread's outermost open slice is one
# of the two the platform writes around the app's own code: what the slice's
# name does not tell a person who has not read ActivityThread.
_STAGES = {"bindApplication": "where the app's Application and its content providers "
                              "are created",
           "activityStart": "where its first activity is created"}


def crashed(tp, upid: int) -> dict[str, Any] | None:
    """How the app crashed while it started (#1123), or None when it did not.

    A process of the name the process `upid` has, other than a fork named
    after its parent (see `analyze._resolve_process`), that started inside the
    recording and ended inside it with no frame drawn on its main thread,
    while the platform's launch of its package was under way: the launch's
    `launching: <package>` section spans its start, or the platform canceled
    a launch of the package after it started. A process the system starts
    for a broadcast or a job and stops again has no launch under way, and
    one that drew a frame got past its start.

    The platform then records no launch of the app: its launch is canceled,
    and the trace's next launch is often the system's own dialog saying the
    app stopped, whose package the reason used to name. Every life of the
    name is looked at, since the one a mask takes is the one with the most
    slices when no launch ties one to it.

    The first such process: `pid`, `started_s` from the recording's start,
    `lived_ms`, `in` — the outermost slice its main thread still had open
    when it ended, None when it had none — and `canceled`. The trace holds
    no exit code or signal to add: the kernel's record of a thread's end
    carries neither, and `collect` records no signal events.
    """
    named = tp.query(f"SELECT name FROM process WHERE upid = {int(upid)}")
    name = named[0]["name"] if named else None
    if not name:
        return None
    package = sql_value(str(name).split(":", 1)[0])
    lives = tp.query(f"""
        SELECT * FROM (
            SELECT p.upid AS upid, p.pid AS pid, p.start_ts AS start_ts, p.end_ts AS end_ts,
                   (SELECT start_ts FROM trace_bounds) AS began,
                   EXISTS (SELECT 1 FROM slice c
                            WHERE c.name GLOB 'launchingActivity#*:canceled:{package}'
                              AND c.ts >= p.start_ts) AS canceled,
                   EXISTS (SELECT 1 FROM slice l
                            WHERE l.name = 'launching: {package}' AND l.ts <= p.end_ts
                              AND (l.dur < 0 OR l.ts + l.dur >= p.start_ts)) AS launching
            FROM process p
            LEFT JOIN process q ON q.upid = p.parent_upid
            WHERE p.name = '{sql_value(str(name))}'
              AND NOT COALESCE(q.name = p.name, 0)
              AND p.start_ts >= (SELECT start_ts FROM trace_bounds)
              AND p.end_ts IS NOT NULL
              AND NOT EXISTS (SELECT 1 FROM thread t
                                JOIN thread_track tt ON tt.utid = t.utid
                                JOIN slice s ON s.track_id = tt.id
                               WHERE t.upid = p.upid AND t.tid = p.pid
                                 AND s.name GLOB 'Choreographer#doFrame*'))
        WHERE canceled OR launching
        ORDER BY start_ts, upid LIMIT 1
    """)
    if not lives:
        return None
    life = lives[0]
    open_ = tp.query(f"""
        SELECT s.name AS name FROM slice s
        JOIN thread_track tt ON s.track_id = tt.id
        JOIN thread t ON tt.utid = t.utid
        WHERE t.upid = {int(life['upid'])} AND t.tid = {int(life['pid'])} AND s.dur < 0
        ORDER BY s.depth, s.ts LIMIT 1
    """)
    return {"pid": int(life["pid"]),
            "started_s": round((life["start_ts"] - life["began"]) / 1e9, 3),
            "lived_ms": round((life["end_ts"] - life["start_ts"]) / 1e6, 1),
            "in": open_[0]["name"] if open_ else None,
            "canceled": bool(life["canceled"])}


def failed(tp) -> dict[str, Any] | None:
    """The launch the platform recorded as failed inside the recording (#1157),
    or None when it holds none.

    `am start -W` of an activity the system could not start, before any
    process of the app existed: the platform opens `launchingActivity#<id>`
    at the intent and ends it with the instant `launchingActivity#<id>:failed`,
    which names no package. On a test app, 11 of 48 launches ended so, each
    0.6–5.2 ms after the intent, with no process of the app in the trace.
    The trace does not say why it failed.

    The first such launch: `name`, the instant's, and `after_ms`, how long
    after the intent it failed, None when the section's start is not in the
    trace.
    """
    rows = tp.query("""
        SELECT f.name AS name, f.ts AS ts,
               (SELECT l.ts FROM slice l
                 WHERE l.name = substr(f.name, 1, length(f.name) - length(':failed'))
                   AND l.ts <= f.ts
                 ORDER BY l.ts DESC LIMIT 1) AS began
        FROM slice f
        WHERE f.name GLOB 'launchingActivity#*:failed'
        ORDER BY f.ts LIMIT 1
    """)
    if not rows:
        return None
    row = rows[0]
    began = row.get("began")
    return {"name": row["name"],
            "after_ms": None if began is None else round((row["ts"] - began) / 1e6, 1)}


def failed_said(start: dict[str, Any]) -> str:
    """`failed`'s reading in words, said in place of advice about the mask:
    the config was right, and the app never ran."""
    after = ("" if start.get("after_ms") is None
             else f" {start['after_ms']:g} ms after the intent")
    return (f"The platform's start of an activity failed{after} (`{start['name']}`), "
            f"before any process of the app existed, so the trace holds nothing of the "
            f"app to read. The trace does not say why: the output of `am start -W` and "
            f"`adb logcat` on the phone do. Record again once the app starts.")


def crash_facts(died: dict[str, Any]) -> str:
    """`crashed`'s reading in words: when the process started and ended, and
    where its main thread was."""
    stage = ""
    if died.get("in"):
        gloss = _STAGES.get(died["in"])
        stage = (f", with its main thread still in `{died['in']}`"
                 + (f", {gloss}" if gloss else ""))
    return (f"its process started {died['started_s']:.1f} s into the recording and ended "
            f"{died['lived_ms']:,.0f} ms later, before its first frame{stage}")


# Where the reason for a crash is, which the trace does not hold.
CRASH_LOG = ("The trace does not hold why it crashed: `adb logcat -b crash` on the phone "
             "prints the exception and its stack.")


def _crashed_said(process: str, trace: str | None, died: dict[str, Any]) -> str:
    """What is said of a trace in which the app crashed while it started."""
    where = f" in trace {Path(trace).name}" if trace else ""
    canceled = ": the platform canceled it" if died.get("canceled") else ""
    return (f"{process} crashed while it started{where}: {crash_facts(died)}. "
            f"`window: launch` has no launch of it to take the window from{canceled}. "
            f"{CRASH_LOG} Fix the crash, then record again.")


def _stranger(tp, process: str, app: str | None) -> dict[str, Any] | None:
    """`{"app", "own"}` when the process the mask took is not the app's own:
    `app` is the config's `project.package`, and `own` the app's process
    that is in the trace all the same, or None when none is under its name.
    None when the process is the app's, or the config names no package."""
    if not app or process.split(":", 1)[0] == app:
        return None
    own = tp.query(f"SELECT name FROM process WHERE name = '{sql_value(app)}' "
                   f"OR name GLOB '{sql_value(app)}:*' ORDER BY name LIMIT 1")
    return {"app": app, "own": own[0]["name"] if own else None}


def _not_the_app(process: str, trace: str | None, launches: list[dict],
                 stranger: dict[str, Any], kept: bool = True) -> str:
    """What is said of a trace whose process, by the mask, is another app's.

    A startup macrobenchmark's trace has carried the app's process under a
    name cut to its last fifteen characters, as the kernel names a thread,
    one trace in fifteen of a round. `com.example.app*` then matched only the
    benchmark's own process, which launches nothing, and the sentence named
    that one: `no launch of com.example.app.benchmark` sent the reader to a
    process nobody asked about (#466).
    """
    app, own = stranger["app"], stranger["own"]
    where = f" {Path(trace).name}" if trace else ""
    head = f"no launch of {app} in trace{where}: `project.process` took {process} in it"
    if own:
        return (f"{head}, which is not the app's own process; the app's, {own}, is in the "
                f"trace too. Narrow `project.process` to `{own}`.")
    said = (f"{head}, which is not the app's own process, and {app}'s process is not in "
            f"this trace under its name.")
    if any(launched(s) == app for s in launches):
        return (f"{said} The platform recorded {app}'s launch, so the app was started "
                f"and its process is in the trace under another name: a name cut to "
                f"its last fifteen characters, as the kernel names a thread, is how a "
                f"macrobenchmark's trace has carried it. `project.process = "
                f"'*{app[-15:]}'` matches that name too.")
    if not kept:
        return said
    return (f"{said} Look at the names it holds: `echolot probe` on the trace lists "
            f"them.")


class NoLaunch(NoWindow):
    """A trace with no launch of the process, under `window: launch`: the
    window cannot be taken, and the message says why and what to do.
    `swept` is the same said of a trace that will not be kept, which sends
    nobody to read it."""

    def __init__(self, message: str, swept: str | None = None):
        super().__init__(message)
        self.swept = message if swept is None else swept


class Unfinished(NoLaunch):
    """A trace whose launch of the process had not drawn its first frame when
    the recording stopped (#921). The launch is there, and has no end: the
    standard library's `android_startups` leaves it out, and the trace read as
    holding no launch at all. `analyze` leaves such a repeat out of its set."""


class Crashed(NoLaunch):
    """A trace in which the app crashed while it started (#1123): its process
    started inside the recording and ended before its first frame (`crashed`).
    The platform recorded no launch of the app, and the trace read as holding
    the launches of other packages, the dialog that said the app had stopped
    among them, which the sentence named. `analyze` leaves such a repeat out
    of its set, and `lived_ms` is how long the process lived. `process` is
    the app's name and `died` what `crashed` read, for a line that says the
    crash in other words than the sentence's: `collect`'s, under a repeat
    after its first (#1159)."""

    def __init__(self, message: str, lived_ms: float | None = None, *,
                 process: str | None = None, died: dict[str, Any] | None = None):
        super().__init__(message)
        self.lived_ms = lived_ms
        self.process = process
        self.died = died


def _unfinished(tp, process: str, trace: str | None, began: int) -> str:
    """What is said of a launch the recording stopped in the middle of."""
    from . import recording

    where = f" {Path(trace).name}" if trace else ""
    bounds = tp.query("SELECT start_ts, end_ts FROM trace_bounds")[0]
    into = (began - bounds["start_ts"]) / 1e9
    length = (bounds["end_ts"] - bounds["start_ts"]) / 1e9
    record = recording.kept(trace, "launch") if trace else None
    took = record.get("total_time_ms") if isinstance(record, dict) else None
    said = (f" (`am start -W` said it took {took:,} ms)"
            if isinstance(took, int) and took > 0 else "")
    return (f"the launch of {process} in trace{where} had not ended when the recording "
            f"stopped: it began {into:.1f} s into a recording of {length:.1f} s and drew "
            f"no first frame in it{said}, so `window: launch` has no end to close the "
            f"window at. Record again with a longer `runner.duration_ms`, so that the "
            f"recording outlasts the launch.")


# The processes of the launches whose `package` holds more than the package
# (`launched`), tied to them the way the module ties the rest: a process of
# the package, `pkg` or `pkg:*`, whose main thread resumed an activity inside
# the launch, its type read from what that thread ran there. Added to the
# module's own rows, under its own name, so that what reads them — the
# startup's type, its threads, its breakdown — has the app's process too.
# Run again, it adds nothing: every such launch has its row by then.
_TIED = f"""
CREATE OR REPLACE PERFETTO TABLE _echolot_library_startup_processes AS
SELECT startup_id, upid, pid, startup_type FROM android_startup_processes;

CREATE OR REPLACE PERFETTO TABLE _echolot_tied_startup_processes AS
WITH launches AS (
  SELECT startup_id, ts, ts_end, {LAUNCHED} AS app FROM android_startups
  WHERE instr(package, ':') > 0
    AND startup_id NOT IN (SELECT startup_id FROM _echolot_library_startup_processes)
), counted AS (
  SELECT l.startup_id AS startup_id, p.upid AS upid, p.pid AS pid,
         (SELECT count(1) FROM thread_track tt JOIN slice s ON s.track_id = tt.id
           WHERE tt.utid = t.utid AND s.ts >= l.ts AND s.ts < l.ts_end
             AND s.name = 'bindApplication') AS bind_app,
         (SELECT count(1) FROM thread_track tt JOIN slice s ON s.track_id = tt.id
           WHERE tt.utid = t.utid AND s.ts >= l.ts AND s.ts < l.ts_end
             AND s.name = 'activityStart') AS a_start,
         (SELECT count(1) FROM thread_track tt JOIN slice s ON s.track_id = tt.id
           WHERE tt.utid = t.utid AND s.ts >= l.ts AND s.ts < l.ts_end
             AND s.name = 'activityResume') AS a_resume
  FROM launches l
  JOIN process p ON p.name = l.app OR p.name GLOB l.app || ':*'
  JOIN thread t ON t.upid = p.upid AND t.is_main_thread
)
SELECT startup_id, upid, pid,
       CASE WHEN bind_app > 0 AND a_start > 0 THEN 'cold'
            WHEN a_start > 0 THEN 'warm'
            ELSE 'hot' END AS startup_type
FROM counted
WHERE a_resume > 0;

CREATE OR REPLACE PERFETTO TABLE android_startup_processes AS
SELECT startup_id, upid, pid, startup_type FROM _echolot_library_startup_processes
UNION ALL
SELECT startup_id, upid, pid, startup_type FROM _echolot_tied_startup_processes;
"""


def startups(tp) -> None:
    """`android.startup.startups` included, with every launch whose package
    is read up to its first colon (`launched`) tied to its process.

    The module ties a launch to a process by the package its section names,
    whole: a launch named `<package>:<time>` gets no process, and with none
    the startup has no type and no breakdown, and the life a launch started
    is not known. `_TIED` gives it the process the module would have given
    it under the package's name. A launch whose package holds no colon is
    the module's alone. Raises what including the module raises; a
    trace_processor that cannot add the rows leaves the module's as they
    are, and the launch is then taken by its package's name alone."""
    tp.exec_script("INCLUDE PERFETTO MODULE android.startup.startups;")
    try:
        tp.exec_script(_TIED)
    except Exception as e:  # pragma: no cover - the pinned trace_processor adds them
        print(f"[!] startup: {e}", file=sys.stderr)


def find(tp, upid: int, trace: str | None = None,
         app: str | None = None) -> dict[str, Any]:
    """The launch window of the process `upid`: its bounds and what closed it.

    Runs after `context.sql`, whose `_proc` and `_slice` it reads. Raises
    ConfigError for a trace that holds no launch of the process: there is no
    window to fall back to, and the whole trace under a scenario called a
    launch would be a report about something else: `Crashed` when the app
    crashed while it started, `Unfinished` when the recording stopped in the
    middle of the launch, `NoLaunch` otherwise. `app` is the config's
    `project.package`: when the process is not the app's, that is what the
    sentence says.

    The launch is the process's own: the one the standard library ties to
    its main thread (`startups`), and the first of them when the process was
    brought to the front more than once. A launch the library could tie to
    no process is taken by its package's name (`launched`) instead.
    """
    process = tp.query("SELECT name FROM _proc")[0]["name"] or ""
    package = process.split(":", 1)[0]
    try:
        startups(tp)
        launches = tp.query(f"""
            SELECT s.startup_id AS startup_id, s.ts AS ts, s.ts_end AS ts_end,
                   s.package AS package,
                   EXISTS (SELECT 1 FROM android_startup_processes p
                            WHERE p.startup_id = s.startup_id
                              AND p.upid = {int(upid)}) AS own
            FROM android_startups s
            WHERE s.dur > 0
            ORDER BY s.ts
        """)
    except Exception as e:  # a trace_processor without the module
        raise ConfigError(
            f"`window: launch` reads the launch from trace_processor's "
            f"`android.startup.startups` module, and this one could not give "
            f"it: {e}") from e
    of_package = [s for s in launches if launched(s) == package]
    mine = [s for s in launches if s["own"]] or of_package
    if not mine:
        # The app crashed while it started: its process ended before its
        # first frame, and the platform canceled the launch (#1123). Not
        # when the mask took another app's process, which says nothing of
        # the app's start, or when a permission dialog took the launch,
        # which is said as it was (#466, #810).
        stranger = _stranger(tp, process, app)
        died = (None if stranger or _dialog(package, launches, _kept(trace))
                else crashed(tp, upid))
        if died is not None:
            raise Crashed(_crashed_said(process, trace, died), died["lived_ms"],
                          process=process, died=died)
        # A launch still open at the end of the recording, the app's main
        # thread at work inside it: the platform's launch with no first frame
        # yet, which the module does not list (#921).
        still = tp.query("""
            SELECT l.ts AS ts FROM slice l
            WHERE l.name GLOB 'launchingActivity#*' AND l.name NOT GLOB '*:*'
              AND l.dur < 0
              AND EXISTS (SELECT 1 FROM _slice m
                          WHERE m.is_main_thread = 1 AND m.ts >= l.ts)
            ORDER BY l.ts LIMIT 1
        """)
        if still:
            raise Unfinished(_unfinished(tp, process, trace, still[0]["ts"]))
        raise NoLaunch(_no_launch(process, trace, launches, stranger),
                       _no_launch(process, trace, launches, stranger, kept=False))
    chosen = mine[0]
    start, launch_end = chosen["ts"], chosen["ts_end"]
    # The launches the app went on to by itself are the same start (#1008).
    chain = handed_over(tp, package, start, launch_end)
    end = chain[-1]["ts_end"] if chain else launch_end
    # The call belongs to this launch only up to the next one of the same
    # app: an app brought to the front twice calls it once, if at all.
    later = [s["ts"] for s in of_package + mine if s["ts"] > (end if chain else start)]
    before = f" AND ts < {min(later)}" if later else ""

    source = None
    call = tp.query(f"""
        SELECT {_END} AS ts_end FROM _slice
        WHERE is_main_thread = 1 AND name GLOB 'reportFullyDrawn*'
          AND ts >= {start}{before}
        ORDER BY ts, depth LIMIT 1
    """)
    if call:
        source = APP
    else:
        # What ActivityManager writes as it takes the same call, on one of
        # its binder threads. An Activity that is not androidx's leaves no
        # slice of its own on some versions, and this one is always there.
        named = launched(chosen) or package
        call = tp.query(f"""
            SELECT {_END} AS ts_end FROM slice
            WHERE name = 'ActivityManager:ReportingFullyDrawn {sql_value(named)}'
              AND ts >= {start}{before}
            ORDER BY ts LIMIT 1
        """)
        if call:
            source = SYSTEM_SERVER
    # The later of the two. A call made before the first frame is the app's
    # claim, and the launch is not over: its end still closes the window.
    # The window is still the one an app that calls it has (#1279): which
    # moment came later is a race the app runs every time, and the report
    # counts it rather than calling it another window.
    drawn = call[0]["ts_end"] if call else None
    closed_on_call = drawn is not None and drawn > end
    found: dict[str, Any] = {
        "ts_start": start,
        "ts_end": drawn if closed_on_call else end,
        "defined_by": FULLY_DRAWN if call else HANDOVER if chain else LAUNCH,
        "report_fully_drawn": source,
        "startup_id": chosen["startup_id"],
    }
    if call and not closed_on_call:
        found["before_first_frame"] = True
    if chain:
        found["handover"] = {
            "from": chain[0]["from"], "to": chain[-1]["activity"],
            "first_frame_ms": round((launch_end - start) / 1e6, 2),
            "after_ms": round((chain[0]["ts"] - launch_end) / 1e6, 2),
            "launches": len(chain)}
    alias = _alias(tp, trace)
    if alias:
        found["alias"] = alias
    return found


def handed_over(tp, package: str, start: int, end: int) -> list[dict[str, Any]]:
    """The launches the app went on to by itself after its launch from
    `start` to `end`, in order; empty for a launch it did not hand over (#1008).

    Each is the app's: its completion names the package, the platform's
    `launchingActivity#<id>:completed-same-process:<package>` for an
    activity the app started itself. Each begins after the one before it
    ended, with no input to the app between the two: a tap that opens a
    screen is a person's doing, not the start's. And the activity the one
    before ended on is finished once the next is under way: a splash, a
    trampoline or a gate leaves, where a screen the app opens over its main
    one keeps the main one beneath it, and the start was over. The activity
    is the one the main thread's last `performCreate:` inside a launch names;
    with no class in the trace (before Android 12), any activity's
    destruction after the next launch began stands for it.
    """
    rows = tp.query(f"""
        SELECT l.ts AS ts, l.ts + l.dur AS ts_end,
               (SELECT c.name FROM slice c WHERE c.name GLOB l.name || ':completed*'
                ORDER BY c.ts LIMIT 1) AS completed
        FROM slice l
        WHERE l.name GLOB 'launchingActivity#*' AND l.name NOT GLOB '*:*'
          AND l.dur > 0 AND l.ts >= {int(end)}
        ORDER BY l.ts
    """)
    chain: list[dict[str, Any]] = []
    before, left = end, _created(tp, start, end)
    for row in rows:
        if row["ts"] < before:
            continue
        if not str(row["completed"] or "").endswith(f":{package}"):
            break
        if _touched(tp, before, row["ts"]) or not _finished(tp, left, row["ts"]):
            break
        drew = _created(tp, row["ts"], row["ts_end"])
        chain.append({"ts": row["ts"], "ts_end": row["ts_end"], "from": left,
                      "activity": drew})
        before, left = row["ts_end"], drew
    return chain


def _created(tp, start: int, end: int) -> str | None:
    """The class of the main thread's last `performCreate:` from `start` to
    `end`: the activity a launch ended on, where the trace names it."""
    rows = tp.query(f"""
        SELECT name FROM _slice
        WHERE is_main_thread = 1 AND name GLOB 'performCreate:*'
          AND ts >= {int(start)} AND ts < {int(end)}
        ORDER BY ts DESC LIMIT 1
    """)
    name = rows[0]["name"].split(":", 1)[1].strip() if rows else ""
    return name or None


def _touched(tp, start: int, end: int) -> bool:
    """Whether the app was given an input event from `start` to `end`."""
    return bool(tp.query(f"""
        SELECT 1 AS n FROM _slice
        WHERE name GLOB 'deliverInputEvent*' AND ts >= {int(start)} AND ts < {int(end)}
        LIMIT 1
    """))


def _finished(tp, activity: str | None, after: int) -> bool:
    """Whether the main thread destroyed `activity` at `after` or later: by
    its class, or any activity where the trace names none."""
    named = (f"name = 'performDestroy:{sql_value(activity)}'" if activity else
             "(name GLOB 'activityDestroy*' OR name GLOB 'performDestroy*')")
    return bool(tp.query(f"""
        SELECT 1 AS n FROM _slice
        WHERE is_main_thread = 1 AND {named} AND ts >= {int(after)}
        LIMIT 1
    """))


# The end anchors that are a frame: a window closed on one ends where some
# screen drew, and which screen that was is `trampoline`'s question (#1441).
_FRAME_ENDS = ("Choreographer#doFrame*", "DrawFrame*", "traversal")


def trampoline(tp, glob: str, start: int) -> dict[str, Any] | None:
    """Where a window cut by anchors closed on the frame of an activity the
    app then left by itself, or None (#1441).

    `bindApplication` to `Choreographer#doFrame*` is the cold start the docs
    show, and the end takes the first frame after the start. A splash that
    only forwards draws one, empty, before it starts the main activity and
    finishes: on a real app the window closed at 151 ms on it, and the main
    activity's first frame came at 346. Said by the rule `handed_over` reads
    a launch's chain by, from the main thread alone, since a phone that
    leaves no launch for `window: launch` is why an anchor window is used:
    the frame that closed the window, of a name in `_FRAME_ENDS`, came after
    an `activityStart` inside the window; the main thread's next
    `activityStart` began after it, with no input to the app between; and
    the activity the window ended on was finished once that one was under
    way. `frame_ms` is where the window closed and `next_ms` where the
    next activity began, both from the window's start.
    """
    from fnmatch import fnmatchcase

    from . import names as names_mod
    closed = tp.query(f"""
        SELECT ts, ts + dur AS ts_end, dur, name FROM _anchor
        WHERE {names_mod.matches_sql('name', glob)} AND ts >= {int(start)}
        ORDER BY ts LIMIT 1
    """)
    # One still open when the recording stopped is said as that.
    if (not closed or closed[0]["dur"] < 0
            or not any(fnmatchcase(str(closed[0]["name"]), g) for g in _FRAME_ENDS)):
        return None
    frame, end = closed[0]["ts"], closed[0]["ts_end"]
    began = tp.query(f"""
        SELECT 1 AS n FROM _slice
        WHERE is_main_thread = 1 AND name = 'activityStart'
          AND ts >= {int(start)} AND ts < {int(frame)}
        LIMIT 1
    """)
    following = tp.query(f"""
        SELECT ts, ts + dur AS ts_end FROM _slice
        WHERE is_main_thread = 1 AND name = 'activityStart' AND ts >= {int(end)}
        ORDER BY ts LIMIT 1
    """)
    if not began or not following:
        return None
    nxt, nxt_end = following[0]["ts"], following[0]["ts_end"]
    left = _created(tp, start, end)
    if _touched(tp, end, nxt) or not _finished(tp, left, nxt):
        return None
    return {"from": left, "to": _created(tp, nxt, nxt_end),
            "frame_ms": round((end - start) / 1e6, 2),
            "next_ms": round((nxt - start) / 1e6, 2)}


def merged_trampoline(seen: list[dict[str, Any]], total: int) -> dict[str, Any]:
    """`trampoline` over the repeats it was found in: the activities most of
    them named, the medians of when, and in how many of the set."""
    out = _merged_handover([{**t, "first_frame_ms": t["frame_ms"], "after_ms": t["next_ms"]}
                            for t in seen], total)
    return {"from": out["from"], "to": out["to"], "frame_ms": out["first_frame_ms"],
            "next_ms": out["after_ms"], "runs": out["runs"]}


def trampoline_said(glob: str, seen: dict[str, Any]) -> str:
    """What an end anchor that closed on a trampoline's frame did, in a
    sentence (#1441)."""
    first = f"{_named(seen.get('from'), None)}'s frame" if seen.get("from") else "a frame"
    then = _named(seen.get("to"), None) or "another activity"
    return (f"End anchor `{glob}` closed the window on {first} at "
            f"{round(seen['frame_ms']):,} ms, and the app went on by itself to {then} at "
            f"{round(seen['next_ms']):,} ms and finished the one before: the window is "
            f"the screen that handed over, not the one after it. Anchor the end on a "
            f"slice of the screen you mean, or use `window: launch`, which runs on "
            f"through a hand-over.")


def _alias(tp, trace: str | None) -> dict[str, str] | None:
    """The activity `collect` started and the one it stands for, by class,
    when the one started is an `<activity-alias>` (#1007): the trace names
    the alias, as the app's `performCreate:` does, and `am start -W` the
    activity behind it.

    `collect` keeps the one behind it as `target`. A record kept before it
    did says the same another way: `am start -W` named an activity the
    trace never created, and the trace created the one started.
    """
    from . import recording
    from .runner import activity_class

    record = recording.kept(trace, "launch") if trace else None
    if not isinstance(record, dict):
        return None
    name = activity_class(record.get("asked"))
    of = activity_class(record.get("target"))
    if of is None and name:
        ended = activity_class(record.get("activity"))
        created = {r["name"].split(":", 1)[1].strip() for r in tp.query(
            "SELECT DISTINCT name FROM _slice "
            "WHERE is_main_thread = 1 AND name GLOB 'performCreate:*'")}
        of = ended if name in created and ended and ended not in created else None
    return {"name": name, "of": of} if name and of and name != of else None


def whole(tp) -> dict[str, Any]:
    """The bounds of the whole trace, as a window with nothing to cut it.

    `trace_bounds`, the recording's own first and last moments, and not the
    process's first and last slices: those are what a window whose anchors
    matched nothing runs over, and that window is not the whole trace.
    """
    rows = tp.query("SELECT start_ts AS ts_start, end_ts AS ts_end FROM trace_bounds")
    return {**rows[0], "defined_by": WHOLE}


def ranged(tp, asked: Range) -> dict[str, Any]:
    """The bounds of `analyze --range`, as a window with nothing to cut it.

    Offsets in milliseconds are taken from `trace_bounds`' start, the
    recording's first moment, which is where Perfetto's timeline starts at
    zero. A stretch that is not all inside the trace is refused: as the
    window it would run over moments nothing was recorded in, and its
    numbers would read as a quiet stretch of the app.
    """
    rows = tp.query("SELECT start_ts, end_ts FROM trace_bounds")
    first, last = int(rows[0]["start_ts"]), int(rows[0]["end_ts"])
    if asked.unit == "ms":
        start = first + round(asked.start * 1e6)
        end = first + round(asked.end * 1e6)
    else:
        start, end = int(asked.start), int(asked.end)
    if start < first or end > last:
        raise ConfigError(
            f"--range {asked.text}: the trace runs from {first} to {last} ns, "
            f"0 to {_ms(last - first)} ms from its start, and the range is not "
            f"all inside it ({start} to {end} ns, {_ms(start - first)} to "
            f"{_ms(end - first)} ms). Take both bounds from the trace's own "
            f"timeline")
    return {"ts_start": start, "ts_end": end, "defined_by": RANGE,
            "range": {"asked": asked.text, "start_ns": start, "end_ns": end,
                      "start_ms": _ms(start - first), "end_ms": _ms(end - first)}}


def _ms(ns: int) -> float:
    return round(ns / 1e6, 3)


def is_launch(window: dict[str, Any]) -> bool:
    """Whether the window is a launch: closed by the trace's launch, in one
    way or, over repeats that disagreed, in two."""
    by = window.get("defined_by")
    return bool(by) and by not in (WHOLE, RANGE)


def is_whole(window: dict[str, Any]) -> bool:
    """Whether the window is the whole trace (`window: whole`, `--whole-trace`)."""
    return window.get("defined_by") == WHOLE


def is_range(window: dict[str, Any]) -> bool:
    """Whether the window is a range given with `analyze --range`."""
    return window.get("defined_by") == RANGE


def facts(tp, window: dict[str, Any], found: dict[str, Any]) -> dict[str, Any]:
    """What a launch window says about itself in `report.json`.

    `defined_by` and `report_fully_drawn`, and one number put into the main
    thread's budget: `before_process_ms`. A window that opens at the intent
    starts before the app's process exists, a median 62 ms before on the
    launches this was decided on. The main thread has no state for that
    stretch, so the budget accounts for 85 to 94% of such a window, and the
    warning about a window only partly accounted for fired on 26 launch
    reports of 38. That share is the launch itself and no hole in the
    recording, so it is measured and named: from the window's start to the
    main thread's first state in it. Nothing for a process that was already
    there, as on a warm or hot start: a main thread asleep there since
    before the recording has that stretch measured by the budget itself, as
    `asleep_before_ms` (analyze.py, #1310), and it is not counted twice.

    The whole trace says only what it is. Its start is no intent; a main
    thread with no state there was asleep since before the recording began
    (`asleep_before_ms`), or its process started inside it.
    """
    if found.get("defined_by") == WHOLE:
        return {"defined_by": WHOLE}
    if found.get("defined_by") == RANGE:
        return {"defined_by": RANGE, "range": dict(found["range"])}
    budget = window.get("main_thread")
    if budget and not budget.get("asleep_before_ms"):
        first = tp.query(
            "SELECT MIN(t.ts) AS ts FROM _tstate_win t CROSS JOIN _proc p "
            "WHERE t.tid = p.pid AND t.dur > 0")
        if first and first[0]["ts"] is not None:
            budget["before_process_ms"] = round(
                max(0, first[0]["ts"] - window["ts_start"]) / 1e6, 2)
    out = {"defined_by": found["defined_by"],
           "report_fully_drawn": found["report_fully_drawn"]}
    if found.get("before_first_frame"):
        out["before_first_frame"] = True
    drawn = ended_on(tp, window)
    if drawn:
        out["activity"] = drawn
    for key in ("handover", "alias"):
        if found.get(key):
            out[key] = dict(found[key])
    # What the app drew after a window the launch's end closed.
    if found["defined_by"] != FULLY_DRAWN or found.get("before_first_frame"):
        went_on = after(tp, window)
        if went_on:
            out["after"] = went_on
    return out


def ended_on(tp, window: dict[str, Any]) -> str | None:
    """The activity the launch ended on, as the trace has it: the class of the
    main thread's last `performCreate:` inside the window (#909).

    A launch the app took on to another activity by itself creates both, the
    one started first: on Wikipedia's, `performCreate:…MainActivity` and then
    `…PageActivity`, the page it opened on its own. Android 12 and on name the
    class in that slice; an older trace has none, and says nothing here.
    """
    start, end = window.get("ts_start"), window.get("ts_end")
    if start is None or end is None:
        return None
    return _created(tp, start, end)


# --- what the app drew after a launch closed on its first frame ---------------------

# The app's main thread idle this long, drawing nothing, is the app gone quiet.
QUIET_MS = 200.0
# The main thread's time on a CPU after the window from which the report says
# that the app went on drawing (`after.material`).
AFTER_SAID_MS = 100.0

# A frame: the main thread's `Choreographer#doFrame`, and the RenderThread's
# `DrawFrame`/`DrawFrames` that puts it on the screen.
_FRAME = ("((is_main_thread = 1 AND name GLOB 'Choreographer#doFrame*') "
          "OR (thread_name = 'RenderThread' AND name GLOB 'DrawFrame*'))")
# What the RenderThread draws a `WebView`'s content with: `drawGl`, `drawVk`.
# Its `WebViewFunctor::sync` comes first in the same frame, and draws nothing.
_WEBVIEW = "WebViewFunctor::draw*"

# `after.until`: what ended the stretch. The main thread went quiet, the app
# was given input, another launch began, or the recording stopped first.
QUIET, INPUT, NEXT_LAUNCH, TRACE_END = "quiet", "input", "launch", "trace"


def after(tp, window: dict[str, Any]) -> dict[str, Any] | None:
    """What the app drew after its launch window closed, until it went quiet.

    The stretch runs from the window's end to the end of the last frame the
    app drew before its main thread sat idle for `QUIET_MS` with no frame
    begun: idle as `window.idle` reads it, asleep with no slice open, so a
    main thread busy starting a library between two frames carries the
    stretch on. Input to the app, the next launch, or the recording's end
    stops it first. `frames` counts the main thread's frames in it,
    `main_cpu_ms` its time on a CPU, and `content` the views that drew for
    the first time in it: a `WebView`'s content, or a surface of the app's
    other than its windows' (a `SurfaceView` a map, a video or a game draws
    on), each with its first moment from the window's start and the end
    anchor that would close a window there. `material` is whether the main
    thread's time reaches `AFTER_SAID_MS`. None for a window with no bounds.
    """
    start, end = window.get("ts_start"), window.get("ts_end")
    if start is None or end is None:
        return None
    start, end = int(start), int(end)
    limit, until = _after_limit(tp, end)
    main = ("(SELECT t.utid FROM thread t CROSS JOIN _proc p "
            "WHERE t.upid = p.upid AND t.tid = p.pid ORDER BY t.utid DESC LIMIT 1)")
    busy = tp.query(f"""
        SELECT MAX(ts, {end}) AS lo,
               CASE WHEN dur < 0 THEN {limit} ELSE MIN(ts + dur, {limit}) END AS hi
        FROM thread_state
        WHERE utid = {main} AND state IN ('Running', 'R', 'R+', 'D', 'DK')
          AND ts < {limit} AND (dur < 0 OR ts + dur > {end})
        UNION ALL
        SELECT MAX(ts, {end}) AS lo, MIN(ts + dur, {limit}) AS hi FROM _slice
        WHERE dur > 0 AND depth = 0 AND (is_main_thread = 1 OR {_FRAME})
          AND ts < {limit} AND ts + dur > {end}
        ORDER BY lo, hi
    """)
    quiet, reached = None, end
    for row in busy:
        if row["lo"] - reached >= QUIET_MS * 1e6:
            quiet = reached
            break
        reached = max(reached, row["hi"])
    if quiet is None and limit - reached >= QUIET_MS * 1e6:
        quiet = reached
    cut = limit if quiet is None else quiet
    frames = tp.query(f"""
        SELECT SUM(is_main_thread) AS n, MAX(ts + dur) AS last
        FROM _slice
        WHERE depth = 0 AND dur > 0 AND {_FRAME} AND ts >= {end} AND ts < {cut}
    """)[0]
    last = int(frames["last"] or end)
    cpu = tp.query(f"""
        SELECT COALESCE(SUM(MIN(ts + dur, {last}) - MAX(ts, {end})), 0) AS ns
        FROM thread_state
        WHERE utid = {main} AND state = 'Running' AND dur > 0
          AND ts < {last} AND ts + dur > {end}
    """)[0]["ns"]
    main_cpu_ms = round(cpu / 1e6, 2)
    out: dict[str, Any] = {
        "frames": int(frames["n"] or 0),
        "ms": round((last - end) / 1e6, 2),
        "main_cpu_ms": main_cpu_ms,
        "until": QUIET if quiet is not None else until,
        "material": main_cpu_ms >= AFTER_SAID_MS,
    }
    content = _content(tp, start, end, last)
    if content:
        out["content"] = content
    return out


def _after_limit(tp, end: int) -> tuple[int, str]:
    """Where the stretch after the window must stop at the latest, and why:
    the first input to the app, the next launch of any app, or the
    recording's end, whichever comes first."""
    trace_end = tp.query("SELECT end_ts FROM trace_bounds")[0]["end_ts"]
    touched = tp.query(f"""
        SELECT MIN(ts) AS ts FROM _slice
        WHERE name GLOB 'deliverInputEvent*' AND ts >= {end}
    """)[0]["ts"]
    launched = tp.query(f"""
        SELECT MIN(ts) AS ts FROM slice
        WHERE name GLOB 'launchingActivity#*' AND name NOT GLOB '*:*' AND ts > {end}
    """)[0]["ts"]
    found = [(int(ts), why) for ts, why in ((touched, INPUT), (launched, NEXT_LAUNCH))
             if ts is not None and ts < trace_end]
    return min(found, default=(int(trace_end), TRACE_END))


def _content(tp, start: int, end: int, last: int) -> list[dict[str, Any]]:
    """The views that drew for the first time from `end` to `last`, in the
    order they did: `view` is `WebView` or the surface's name, `first_ms`
    its first draw from `start`, `end` the anchor its first draw matches."""
    from . import names as names_mod
    from .analyze import _QUEUED, _WINDOWS, _present_call

    out = []
    web = tp.query(f"""
        SELECT name, ts FROM _slice WHERE name GLOB '{_WEBVIEW}' AND ts >= {start}
        ORDER BY ts LIMIT 1
    """)
    if web and end <= web[0]["ts"] < last:
        out.append({"view": "WebView", "first_ms": round((web[0]["ts"] - start) / 1e6, 2),
                    "end": names_mod.as_written(web[0]["name"])})
    seen: set[str] = set()
    for row in tp.query(f"""
        SELECT slice_id, name, ts FROM _slice
        WHERE name GLOB '{_QUEUED}*(f:*' AND ts >= {start} AND ts < {last}
        ORDER BY ts
    """):
        surface = re.sub(r"#\d+$", "", row["name"][len(_QUEUED):].split("(f:", 1)[0])
        if not surface or surface.startswith(_WINDOWS) or surface in seen:
            continue
        seen.add(surface)
        if row["ts"] < end:
            continue
        call = _present_call(tp, row["slice_id"])
        out.append({"view": surface, "first_ms": round((row["ts"] - start) / 1e6, 2),
                    "end": names_mod.as_written(call if call != "queueBuffer"
                                                else row["name"])})
    return sorted(out, key=lambda c: (c["first_ms"], c["view"]))


# --- what the report says about it ------------------------------------------------

def merged(windows: list[dict[str, Any]], total: int) -> dict[str, Any]:
    """What closed the window, for every repeat at once.

    A check like the anchors', so the worst case speaks. Repeats that did
    not close the same way are two measurements in one set: `defined_by`
    names both, joined, and `defined_by_runs` counts each, which is what the
    report warns about and `compare` refuses. Where the call was read from
    is the least any repeat had: none, then system_server's record, then the
    app's own slice. Repeats whose call came before the first frame are one
    window with the rest (#1279), and counted: `before_first_frame_runs`.
    """
    defined = [w["defined_by"] for w in windows if w.get("defined_by")]
    if not defined:
        return {}
    kinds = sorted(set(defined))
    out: dict[str, Any] = {"defined_by": " and ".join(kinds)}
    if len(kinds) > 1:
        out["defined_by_runs"] = {k: f"{defined.count(k)}/{total}" for k in kinds}
    if kinds in ([WHOLE], [RANGE]):
        return out
    early = sum(1 for w in windows if w.get("before_first_frame"))
    if early:
        out["before_first_frame_runs"] = f"{early}/{total}"
    sources = [w.get("report_fully_drawn") for w in windows if w.get("defined_by")]
    out["report_fully_drawn"] = min(sources, key=(None, SYSTEM_SERVER, APP).index)
    handed = [w["handover"] for w in windows if w.get("handover")]
    if handed:
        out["handover"] = _merged_handover(handed, total)
    went_on = [w["after"] for w in windows if w.get("after")]
    if went_on:
        out["after"] = _merged_after(went_on, total)
    return out


def _merged_after(went_on: list[dict[str, Any]], total: int) -> dict[str, Any]:
    """What the app drew after the window over the repeats that measured it:
    the medians, the shortest and longest stretch, what ended most of them,
    and each view that first drew in at least half of them."""
    from statistics import median

    ms = [a["ms"] for a in went_on]
    cpu = round(median(a["main_cpu_ms"] for a in went_on), 2)
    ends = [a["until"] for a in went_on]
    out: dict[str, Any] = {
        "frames": round(median(a["frames"] for a in went_on)),
        "ms": round(median(ms), 2), "ms_min": min(ms), "ms_max": max(ms),
        "main_cpu_ms": cpu,
        "until": max(sorted(set(ends)), key=ends.count),
        "material": cpu >= AFTER_SAID_MS,
        "runs": f"{len(went_on)}/{total}",
    }
    views: dict[str, list[dict[str, Any]]] = {}
    for a in went_on:
        for c in a.get("content") or []:
            views.setdefault(c["view"], []).append(c)
    content = [{"view": view, "first_ms": round(median(c["first_ms"] for c in seen), 2),
                "end": max(sorted({c["end"] for c in seen}),
                           key=[c["end"] for c in seen].count),
                "runs": f"{len(seen)}/{total}"}
               for view, seen in views.items() if len(seen) * 2 >= len(went_on)]
    if content:
        out["content"] = sorted(content, key=lambda c: (c["first_ms"], c["view"]))
    return out


def _merged_handover(handed: list[dict[str, Any]], total: int) -> dict[str, Any]:
    """The hand-over over the repeats that made it (#1008): the activities
    most of them named, the medians of when, and in how many of the set."""
    from collections import Counter
    from statistics import median

    def most(key: str) -> str | None:
        named = Counter(h.get(key) for h in handed if h.get(key))
        return named.most_common(1)[0][0] if named else None

    return {"from": most("from"), "to": most("to"),
            "first_frame_ms": round(median(h["first_frame_ms"] for h in handed), 2),
            "after_ms": round(median(h["after_ms"] for h in handed), 2),
            "launches": max(h.get("launches") or 1 for h in handed),
            "runs": f"{len(handed)}/{total}"}


def _named(cls: str | None, alias: dict[str, str] | None) -> str | None:
    """An activity's class in backticks, and the activity it stands for when
    it is the alias `collect` started (#1007)."""
    if not cls:
        return None
    if alias and cls == alias.get("name") and alias.get("of"):
        return f"`{cls}` (an alias of `{alias['of']}`)"
    return f"`{cls}`"


def handover_said(handover: dict[str, Any], alias: dict[str, str] | None = None) -> str:
    """What a launch the app handed over did, in a sentence (#1008)."""
    first = _named(handover.get("from"), alias) or "The first activity"
    then = _named(handover.get("to"), alias) or "another activity"
    through = (f", through {handover['launches']} launches,"
               if (handover.get("launches") or 1) > 1 else "")
    return (f"{first} drew the launch's first frame at "
            f"{round(handover['first_frame_ms']):,} ms. "
            f"{round(handover['after_ms']):,} ms later, with nothing touched, the app "
            f"went on by itself{through} to {then} and finished the one before: the "
            f"start was not over at that frame, so the window runs on.")


# How each `after.until` ends the sentence about the stretch.
_UNTIL = {QUIET: "before it went quiet",
          INPUT: "up to the first input it was given",
          NEXT_LAUNCH: "up to the next launch",
          TRACE_END: "and was still at it when the recording stopped"}


def _view_said(content: dict[str, Any]) -> str:
    """A view that first drew after the window, in words."""
    what = ("a `WebView`" if content["view"] == "WebView"
            else f"the surface `{content['view']}`")
    return f"{what} first drew {round(content['first_ms']):,} ms after the intent"


def after_said(window: dict[str, Any], every: bool = False) -> str | None:
    """The line about what the app drew after a launch window closed on its
    first frame: with how to end the window on the content when the stretch
    is `material`, and only then unless `every`."""
    went_on = window.get("after")
    if not isinstance(went_on, dict) or not (went_on.get("material") or every):
        return None
    frames = int(went_on.get("frames") or 0)
    spread = (f" (from {went_on['ms_min']} to {went_on['ms_max']} across repeats)"
              if went_on.get("ms_min") is not None else "")
    total = str(went_on.get("runs") or "")
    some = (f", in {total.replace('/', ' of ')} repeats"
            if total and total.split("/")[0] != total.split("/")[-1] else "")
    until = _UNTIL.get(str(went_on.get("until")), _UNTIL[QUIET])
    if frames:
        did = (f"the app drew **{frames} more frame{'s' if frames != 1 else ''} over "
               f"{went_on['ms']} ms**{spread}, its main thread on a CPU for "
               f"{went_on['main_cpu_ms']} ms of them{some}, {until}.")
    else:
        did = f"the app drew no more frames{some}, {until}."
    content = went_on.get("content") or []
    line = "After the window: " + did
    if content:
        seen = "; ".join(_view_said(c) for c in content)
        line += f" {seen[0].upper()}{seen[1:]}."
    if not went_on.get("material"):
        return line
    end = (f"`start: bindApplication` and `end: {content[0]['end']}` in place of "
           f"`window: launch`, a window from the app's start, not the intent, to that "
           f"draw" if content else
           "`start: bindApplication` and an `end` that `echolot probe` lists in place of "
           "`window: launch`, a window from the app's start, not the intent, to it")
    return (line + " If the screen was not ready at the first frame, the window is "
            "shorter than the wait: the app's `reportFullyDrawn()`, called once its "
            "content is there, closes the window on that call; or " + end + ".")


def _before_first_frame(window: dict[str, Any]) -> tuple[int, int]:
    """In how many repeats of how many the app's `reportFullyDrawn` came
    before the first frame: `before_first_frame_runs` over a set, the one
    trace's `before_first_frame` otherwise. A set written before #1279 whose
    app called it in every repeat named the repeats whose call came before
    the first frame by the launch's end (`_old_race`): those are counted."""
    runs = window.get("before_first_frame_runs")
    if runs:
        early, total = (int(n) for n in str(runs).split("/"))
        return early, total
    old = _old_race(window)
    if old:
        early = sum(int(n.split("/")[0]) for kind, n in old.items() if kind != FULLY_DRAWN)
        return early, int(next(iter(old.values())).split("/")[1])
    return (1 if window.get("before_first_frame") else 0), 1


def _old_race(window: dict[str, Any]) -> dict[str, str] | None:
    """The repeats of each name, for a set written before #1279 whose app
    called `reportFullyDrawn` in every repeat, some before the first frame
    and some after: one window by the rule (`definition`), its repeats named
    two ways. None for any other window."""
    runs = window.get("defined_by_runs")
    return runs if runs and FULLY_DRAWN in runs and _called_in_every(window) else None


def range_lines(rng: dict[str, Any]) -> list[str]:
    """What bounds a window given with `--range`: both ways of naming it,
    the trace's clock that Perfetto shows and the offset from its start."""
    if not rng:
        return ["The window is a range given with `--range`, not the scenario's."]
    return [f"The window is the range given with `--range {rng.get('asked')}`: "
            f"{rng.get('start_ns')} to {rng.get('end_ns')} ns in the trace's clock, "
            f"{rng.get('start_ms')} to {rng.get('end_ms')} ms from the trace's start, "
            f"read with the scenario's process and thresholds."]


def mixed_lines(window: dict[str, Any], say: Any = None) -> list[str]:
    """The warning about a set whose repeats are two windows: the app called
    `reportFullyDrawn` in some and not in others, or went on to another
    activity by itself in some. The medians mix the two, and `compare`
    refuses the report: the warning is said exactly where `mixed` finds the
    set mixed. `report.md` writes it under the window's line, and the start
    page and the report page show it from here (#1283). Empty for a set
    whose repeats are one window. `say`, a page's words (#1546):
    `say.mixed_drawn(called, total, rest)`, or `say.mixed_closed(counted,
    total)` with each way a repeat closed and in how many."""
    runs = mixed({"window": window})
    if not runs:
        return []
    if say and FULLY_DRAWN in runs:
        called, total = (int(n) for n in runs[FULLY_DRAWN].split("/"))
        rest = sum(int(n.split("/")[0]) for kind, n in runs.items() if kind != FULLY_DRAWN)
        return [say.mixed_drawn(called, total, rest)]
    if say:
        counted = [(kind, int(n.split("/")[0])) for kind, n in sorted(runs.items(), reverse=True)]
        return [say.mixed_closed(counted, int(next(iter(runs.values())).split("/")[1]))]
    if FULLY_DRAWN in runs:
        # The app called it in some repeats and not in others (#1279): a
        # window run on to the call and one closed without it.
        called, total = (int(n) for n in runs[FULLY_DRAWN].split("/"))
        rest = sum(int(n.split("/")[0]) for kind, n in runs.items()
                   if kind != FULLY_DRAWN)
        return [
            f"> ⚠️ The app called `reportFullyDrawn` in {called} of {total} "
            f"repeats and not in {rest}. Those are two windows, one run on to "
            f"the call and one closed without it, the medians below mix them, "
            f"and `compare` refuses this report. Look for the repeat where the "
            f"app did not call it: a path through its start that skips the "
            f"call, or a recording that stopped before it."
        ]
    closed = {LAUNCH: "at the launch's end",
              HANDOVER: "at the end of the launch the app handed over to"}
    counted = " and ".join(
        f"{closed.get(kind, f'`{kind}`')} in {n.split('/')[0]}"
        for kind, n in sorted(runs.items(), reverse=True))
    total = next(iter(runs.values())).split("/")[1]
    return [
        f"> ⚠️ The launch window did not close the same way in every repeat: "
        f"{counted} of {total}. Those are two windows, the medians below "
        f"mix them, and `compare` refuses this report. "
        "The app went on to another activity by itself after its first "
        "frame in some repeats and not in others: a screen it shows only "
        "now and then, or a recording that stopped before it."
    ]


def lines(window: dict[str, Any], every: bool = False) -> list[str]:
    """What bounds a window that is the launch, the whole trace or a range,
    where an anchored one names its anchors. `every` says what the app drew after
    the window even where that is too little to matter."""
    by = window.get("defined_by")
    if not by:
        return []
    if by == WHOLE:
        return ["The window is the whole trace, from its first moment to its "
                "last: no scenario cut it, so every number below is about "
                "everything the app did while the recording ran."]
    if by == RANGE:
        return range_lines(window.get("range") or {})
    mixed = mixed_lines(window)
    if mixed:
        return mixed
    if _old_race(window):
        # Read as `compare` reads it: one window, its race counted (#1283).
        by = FULLY_DRAWN
    head = "Window: the launch as the platform records it, from the intent to "
    source = window.get("report_fully_drawn")
    alias = window.get("alias")
    # The call's end, or the launch's where that came later (#1279).
    early, repeats = _before_first_frame(window)
    first_frame = ("the end of the launch the app handed its start over to, "
                   "that launch's first frame" if by == HANDOVER or window.get("handover")
                   else "the launch's end, its first frame")
    seen = (" The call is read from system_server's record of it: the app's "
            "own slice is not in the trace." if source == SYSTEM_SERVER else "")
    if by == FULLY_DRAWN and early and early < repeats:
        line = head + (f"the end of the app's `reportFullyDrawn` call, or "
                       f"{first_frame} where that came later: the call came "
                       f"before the first frame in {early} of {repeats} "
                       f"repeats. Which came first is the app's own race, "
                       f"and one window either way.") + seen
    elif by == FULLY_DRAWN and early:
        line = head + (f"{first_frame}. `reportFullyDrawn` was called before "
                       f"that frame" + (" in every repeat" if repeats > 1 else "")
                       + ", and the later of the two closes the window.") + seen
    elif by == FULLY_DRAWN and source == SYSTEM_SERVER:
        line = head + ("`reportFullyDrawn` as system_server records it. The "
                       "app's own slice of that call is not in the trace.")
    elif by == FULLY_DRAWN:
        line = head + ("the end of the app's `reportFullyDrawn` call, which "
                       "came after the first frame.")
    elif by == HANDOVER:
        line = head + ("the end of the launch the app handed its start over to, "
                       "that launch's first frame. ") + (
            "`reportFullyDrawn` was called before that frame, so it closes nothing."
            if source else
            "The trace holds no `reportFullyDrawn` call after the launch began.")
    elif source:
        # A report written before #1279, where a call before the first
        # frame was the launch's own window.
        line = head + ("the launch's end, its first frame. `reportFullyDrawn` "
                       "was called before that frame, so it closes nothing.")
    else:
        line = head + ("the launch's end, its first frame. The trace holds no "
                       "`reportFullyDrawn` call after the launch began.")
    # A start the app handed over after its first frame (#1008).
    if window.get("handover"):
        line += " " + handover_said(window["handover"], alias)
    # Where the launch ended, when the trace says (#909): a launch the app
    # took on to another screen by itself ran on through that screen.
    if window.get("activity") and not window.get("activities"):
        line += f" The launch ended on {_named(window['activity'], alias)}."
    went_on = after_said(window, every)
    return [line, went_on] if went_on else [line]


# --- whether two reports measured one window ---------------------------------------

# A window cut by the config's anchors carries no `defined_by`: a report from
# such a scenario is what it always was, and one written before the key
# existed reads the same way.
ANCHORS = "anchors"

# How each definition is said in a sentence.
_IN_WORDS = {
    ANCHORS: "by the config's start and end anchors",
    LAUNCH: "as the launch of an app with no `reportFullyDrawn` call, closed at its end",
    FULLY_DRAWN: "as the launch, run on to the app's `reportFullyDrawn` call",
    HANDOVER: "as the launch, run on through the launches the app handed over to",
    WHOLE: "as the whole trace (`--whole-trace` or `window: whole`)",
    RANGE: "as a range given with `analyze --range`",
}


def _called_in_every(window: dict[str, Any]) -> bool:
    """Whether a launch window says the app called `reportFullyDrawn` in every
    repeat: its `report_fully_drawn` is where the call was read, and the
    least any repeat had, so none where one repeat had no call."""
    by = window.get("defined_by")
    return bool(by) and by != WHOLE and bool(window.get("report_fully_drawn"))


def definition(report: dict[str, Any]) -> str:
    """How a report's window was defined: `anchors`, or its `window.defined_by`.

    A report written before #1279 named a repeat whose call came before the
    first frame `launch`, and a set with both kinds of repeat two windows.
    Its bounds were the rule's all the same, so where the app called
    `reportFullyDrawn` in every repeat it reads as the one window it was."""
    window = report.get("window") or {}
    if _called_in_every(window):
        return FULLY_DRAWN
    return window.get("defined_by") or ANCHORS


def mixed(report: dict[str, Any]) -> dict[str, str] | None:
    """The repeats of each definition, for a set whose repeats did not agree
    on one: `window.defined_by_runs`, unless the app called
    `reportFullyDrawn` in every one of them (`definition`)."""
    window = report.get("window") or {}
    if _called_in_every(window):
        return None
    return window.get("defined_by_runs") or None


def differ(before: dict[str, Any], after: dict[str, Any]) -> str | None:
    """Why two reports' windows cannot be held against each other, or None.

    Two definitions cover two stretches of the launch. Against today's
    anchors, a launch window starts a median 137 ms earlier, at the intent
    and not at `bindApplication`; a launch that ran on to `reportFullyDrawn`
    is a median 56 ms longer than one closed at its end, with a row of its
    own in 15 traces of 35. Every row moves for that reason alone, and
    nothing else in two such reports says so: the scenario's name is the
    same, and a changed config only warns.

    The whole trace against any other window is the same answer for a
    larger reason: one side's rows are about the scenario, the other's about
    everything the app did while its recording ran, as long as somebody let
    it run (#519).

    A set whose repeats did not agree among themselves is no single
    definition, and is refused against anything: one where the app called
    `reportFullyDrawn` in some repeats and not in others. Where it called it
    in every repeat, before its first frame in some and after it in others,
    the set is one window (#1279), and so is a pair where one side's calls
    came before the first frame and the other's after: a change that delays
    the first frame moves the race, and that is what is measured.
    """
    sides = [(side, definition(r), mixed(r))
             for side, r in (("before", before), ("after", after))]
    apart = [side for side, _, runs in sides if runs]
    if apart:
        called = any(FULLY_DRAWN in runs for _, _, runs in sides if runs)
        how = ("did not all call `reportFullyDrawn`" if called else
               "did not close their launch windows the same way")
        return (f"the {' and the '.join(apart)} report's repeats {how} ("
                + "; ".join(", ".join(f"`{k}` in {v}" for k, v in runs.items())
                            for _, _, runs in sides if runs)
                + "), so its medians mix two windows")
    (_, b, _), (_, a, _) = sides
    if b == a:
        return None
    return (f"the windows were defined differently: "
            f"{_IN_WORDS.get(b, f'`{b}`')} before, "
            f"{_IN_WORDS.get(a, f'`{a}`')} after")
