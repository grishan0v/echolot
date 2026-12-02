"""What the end of the window waited for: its critical path (#1031).

The report says where each thread spent its time, and until this nothing
said what the window's end waited for. The two differ. On a map app's cold
start a variant that started the native core 55–60 ms earlier on the main
thread brought the map's first frame no earlier: the time freed on the main
thread went to system_server, which the second launch now waited longer
for, and to a race with a text-to-speech callback the earlier start moved
in front of the map's first frame. Every row of the report sees one thread
or one kind of wait, and an A/B with thirty runs a side was what showed it.

The critical path is that chain of waits read off the trace. From the thread
that ends the window, back to the window's start: while the thread ran, or
waited for a CPU, it was the path; while it slept, the path is the thread
that woke it (`thread_state.waker_utid`, from `sched_waking`), from the
moment that one last woke in turn, and so on back. A monitor's waiter is
woken by the owner as it lets the lock go, so a lock is followed to its
owner with no slice to parse. What is left is one thread at each moment of
the window, and the sum per thread says who the end waited on.

The walk is trace_processor's own, `sched.thread_executing_span` of the
pinned v59.1 (`_thread_executing_span_critical_path`), and not a second one
here: it follows every hop, across processes and binder replies, and is
tested upstream. Its functions are underscore-prefixed, private to the
stdlib and free to change with the pin, so the fixture's scene pins what it
gives (`fixture.critical_chain`), and the canary that tries the next
perfetto against the self-check reads it with the rest (#531). On the
traces this was built on it covered the window from the root thread's first
state to the end with no gap and no overlap, in 0.1–0.3 s a trace.

Three calls the stdlib leaves to the caller are made here:

- the root. The thread whose slice closed the window: the end anchor's,
  when it is a slice on a thread of the app. A window closed by an async
  section, and a launch, closed by the platform's record of the first frame,
  are rooted at the main thread. The end of a map app's cold start was its
  renderer's first present, on a native thread, and the main thread was not
  what that waited on.
- the end. A window with nothing that ends it has no end to walk back from:
  the whole trace stops when the recording does, and a window whose end
  anchor matched nothing runs to the process's last slice. Neither has a
  critical path, and the fact is absent rather than about the recording's
  stop.
- the wakeups. With no `sched_waking` in the trace, as in a macrobenchmark's
  recording that did not ask for it, the stdlib's path is the root thread
  alone, and reads as if nothing else held it. No wakeup in the window, no
  fact.

What ends a chain is said rather than dropped. A sleep no thread ended — a
timer coming due, an interrupt, a wakeup the trace kept no waker for — has
nobody to walk to, and stays on the thread that slept: its `sleeping` on
the path, "asleep, woken by no thread". A wait for the disk that an
interrupt ended is its `in_kernel`.

An interrupt's wakeup does not always say so (#1280). The kernel records a
wakeup as the thread that was on the CPU when it came: the idle task when
the CPU was idle, and when it was not, whatever thread ran there, of any
process. A recording in ftrace's compact form keeps the kernel's flags
with each wakeup, which trace_processor reads as `irq_context`, and the
stdlib follows no wakeup an interrupt made; a Macrobenchmark's recording
on an Android 13 phone had them for every wakeup. `collect`'s recording on
the same phone has them for almost none: a 300 ms `Thread.sleep` in
`Application.onCreate` came out of one set as the main thread's own sleep
and out of another, of the same build, as 272 ms of the launcher
compressing bitmaps, whose thread the timer's interrupt found on the CPU.
So where the trace does not say, a wakeup is taken for an interrupt's when
three things hold: the waker is a thread of another process; it woke the
sleeper from the CPU the sleeper last ran on, which is where the kernel
arms the timer of a timed sleep and where its interrupt comes; and no
binder call was open between the two, the one tie between processes the
trace records. Such a wakeup is the stdlib's interrupt: its sleep stays on
the sleeper, and the walk goes on back from the sleeper. A real wakeup by
another process that matches all three — a socket's, as SurfaceFlinger's
vsync or the input dispatcher's are, that happened to come from that CPU —
reads as the sleeper's own as well. That keeps time off the path;
following an interrupt put an unrelated process's work on it. A thread of
the app's own process that was on the CPU is followed as recorded: inside
one process nothing tells an interrupt's wakeup from a real one.

Kept in `window.critical_path`: the root, the path's length and the stretch
before the root thread's first state (`before_ms`: on a launch, the
process being made, the system's by definition), the time on the app's
threads and on other processes, `by_thread` — the path summed per thread of
the app and per other process, with its states as the budget buckets them —
and `segments`: the longest stretches of the path off the root thread, each
with its states, the slice that thread was in, and the slice the root was
waiting in. The root's own time is in `by_thread`, and its slices are the
detectors'.
"""

from __future__ import annotations

import sys
from statistics import median
from typing import Any

from . import launch as launch_mod
from . import names as names_mod
from .config import NO_ANCHOR

MODULE = "sched.thread_executing_span"
# Where binder calls are read from: the one tie between two processes that
# makes a wakeup from the sleeper's CPU a real one.
BINDER_MODULE = "android.binder"

# Thread states as the main thread's budget buckets them (`analyze.STATE_BUCKETS`),
# in that order; what none of them names, or a stretch of the path no state
# covers, is `other`.
BUCKETS = (
    ("on_cpu", ("Running",)),
    ("waiting_for_cpu", ("R", "R+")),
    ("in_kernel", ("D", "DK")),
    ("sleeping", ("S",)),
)
_BUCKET_OF = {state: key for key, states in BUCKETS for state in states}
STATES = tuple(key for key, _ in BUCKETS) + ("other",)

# How many threads and processes `by_thread` lists, the most first; the rest
# are summed in `rest_ms`.
THREADS_KEPT = 8
# How many stretches off the root thread `segments` keeps, the longest; the
# page shows fewer (`SHOWN`), `echolot report --window` all of them.
KEPT = 8
SHOWN = 3
# A stretch shorter than this is no segment worth a line.
SEGMENT_MIN_MS = 1.0

_MAIN = ("(SELECT t.utid FROM thread t CROSS JOIN _proc p "
         "WHERE t.upid = p.upid AND t.tid = p.pid ORDER BY t.utid DESC LIMIT 1)")


def facts(tp, window: dict[str, Any], end_glob: str | None) -> dict[str, Any] | None:
    """`window.critical_path` for one trace, or None when the window has no
    end to walk back from, the trace no wakeups, or trace_processor no
    module for it. `end_glob` is the scenario's end anchor as configured."""
    start, end = window.get("ts_start"), window.get("ts_end")
    if start is None or end is None or int(end) <= int(start):
        return None
    start, end = int(start), int(end)
    if not _has_end(window, end_glob):
        return None
    try:
        woken = tp.query(f"""
            SELECT EXISTS (SELECT 1 FROM thread_state
                           WHERE waker_utid IS NOT NULL
                             AND ts >= {start} AND ts < {end}) AS any""")
        if not woken or not woken[0]["any"]:
            return None
        root = _root(tp, window, end_glob, start)
        if root is None:
            return None
        tp.exec_script(f"INCLUDE PERFETTO MODULE {MODULE};\n"
                       f"INCLUDE PERFETTO MODULE {BINDER_MODULE};")
        pieces = _pieces(tp, root["utid"], start, end)
        if not pieces:
            return None
        threads = _threads(tp, {p["utid"] for p in pieces})
        return _account(tp, root, pieces, threads, start, end)
    except Exception as e:  # the report stands without it, as without a detector
        print(f"[!] critical path: {e}", file=sys.stderr)
        return None


def _has_end(window: dict[str, Any], end_glob: str | None) -> bool:
    """A launch, a range someone ended where they meant to (`--range`), or a
    window its end anchor closed."""
    if launch_mod.is_whole(window):
        return False
    if launch_mod.is_launch(window) or launch_mod.is_range(window):
        return True
    anchor = window.get("end_anchor")
    return bool(end_glob and end_glob != NO_ANCHOR and isinstance(anchor, dict)
                and anchor.get("matches"))


def _root(tp, window: dict[str, Any], end_glob: str | None, start: int) -> dict | None:
    """The thread the path is walked back from: the one the end anchor that
    closed the window is a slice on, or the main thread."""
    if not launch_mod.is_launch(window) and end_glob and end_glob != NO_ANCHOR:
        match = names_mod.matches_sql("name", end_glob)
        # The anchor that closed the window is the first one at or after its
        # start, by the rule `_window` closes it with; an async one comes
        # second at the same moment, as it has no thread.
        rows = tp.query(f"""
            SELECT utid FROM (
                SELECT ts, utid, 0 AS async FROM _slice
                WHERE {match} AND ts >= {start}
                UNION ALL
                SELECT ts, NULL AS utid, 1 AS async FROM _aslice
                WHERE {match} AND ts >= {start})
            ORDER BY ts, async LIMIT 1""")
        if rows and rows[0]["utid"] is not None:
            return {"utid": int(rows[0]["utid"]), "by": "end_anchor"}
    rows = tp.query(f"SELECT {_MAIN} AS utid")
    if not rows or rows[0]["utid"] is None:
        return None
    return {"utid": int(rows[0]["utid"]), "by": "main_thread"}


def _pieces(tp, root: int, start: int, end: int) -> list[dict]:
    """The path in time order, cut where its thread's state changes: each
    piece's thread, start, length and state (None where the thread has no
    state over it).

    The stdlib's walk begins at the root's first wakeup a thread sent. What
    the root did before it in the window — ran, or slept until a timer or the
    disk woke it — had no thread to walk to, and is the root's own, as a
    sleep no thread ended is anywhere on the path: left out, a root that was
    there all along read as born where its first such wakeup came. Before
    the root's first state there is nothing: the thread was not there yet.

    The walk is the stdlib's, over its wakeup graph with the wakeups taken
    for an interrupt's that name a thread of another process left out
    (`_graph`)."""
    _graph(tp, start, end)
    tp.exec_script(f"""
        DROP TABLE IF EXISTS _critical_path;
        CREATE PERFETTO TABLE _critical_path AS
        SELECT utid, ts, dur
        FROM _critical_path_by_intervals!(
            (SELECT {root} AS utid, {start} AS ts, {end - start} AS dur),
            _critical_graph)
        WHERE dur > 0;

        -- The states of the path's threads, cut to the window. A state open
        -- when the recording stopped runs to the window's end, unless the
        -- thread's own record shows it ended (`_state_end`, #1040).
        DROP TABLE IF EXISTS _critical_state;
        CREATE PERFETTO TABLE _critical_state AS
        SELECT s.utid, s.state,
               MAX(s.ts, {start}) AS ts,
               MIN(CASE WHEN s.dur < 0 THEN COALESCE(e.end_ts, {end})
                        ELSE s.ts + s.dur END, {end}) - MAX(s.ts, {start}) AS dur
        FROM thread_state s
        LEFT JOIN _state_end e ON e.id = s.id
        WHERE s.utid IN (SELECT utid FROM _critical_path UNION SELECT {root})
          AND s.dur != 0 AND s.ts < {end}
          AND CASE WHEN s.dur < 0 THEN COALESCE(e.end_ts, {end})
                   ELSE s.ts + s.dur END > {start};

        DROP TABLE IF EXISTS _critical_piece;
        CREATE VIRTUAL TABLE _critical_piece
        USING SPAN_LEFT_JOIN(_critical_path PARTITIONED utid,
                             _critical_state PARTITIONED utid);
    """)
    rows = tp.query("""
        SELECT utid, ts, dur, state FROM _critical_piece
        WHERE dur > 0 ORDER BY ts""")
    pieces = [dict(r) for r in rows]
    walked = pieces[0]["ts"] if pieces else end
    own = tp.query(f"""
        SELECT utid, MAX(ts, born) AS ts, MIN(ts + dur, {walked}) - MAX(ts, born) AS dur, state
        FROM _critical_state
        CROSS JOIN (SELECT MIN(ts) AS born FROM _critical_state WHERE utid = {root})
        WHERE utid = {root} AND ts < {walked} AND ts + dur > born
        ORDER BY ts""")
    return [dict(r) for r in own if r["dur"] > 0] + pieces


def _graph(tp, start: int, end: int) -> None:
    """`_critical_graph`: the stdlib's wakeup graph (`_wakeup_graph`), with
    the wakeups in the window taken for an interrupt's though the trace
    names a thread as the waker (see the module's docstring) woken by no
    thread, as the stdlib makes a wakeup the kernel says came from one. The
    walk is then the stdlib's own over it, as
    `_thread_executing_span_critical_path` is over `_wakeup_graph`.

    A node of the graph is a wakeup: the woken thread's runnable state, and
    `idle_dur` before it the sleep it ended. The CPU the sleeper last ran on
    is that of its last run before the sleep, which ends where the sleep
    begins; the waker's, that of the state the wakeup names."""
    tp.exec_script(f"""
        DROP TABLE IF EXISTS _critical_woken;
        CREATE PERFETTO TABLE _critical_woken AS
        SELECT g.id, g.utid, r.ts, r.waker_utid, k.cpu AS waker_cpu,
               g.ts - g.idle_dur AS slept
        FROM _wakeup_graph g
        JOIN thread_state r ON r.id = g.id
        JOIN thread_state k ON k.id = r.waker_id
        JOIN thread t ON t.utid = g.utid
        JOIN thread w ON w.utid = r.waker_utid
        WHERE g.waker_id IS NOT NULL AND g.ts > {start} AND g.ts <= {end}
          AND r.irq_context IS NULL AND w.tid != 0 AND t.upid IS NOT w.upid;

        DROP TABLE IF EXISTS _critical_same_cpu;
        CREATE PERFETTO TABLE _critical_same_cpu AS
        WITH ev AS (
            SELECT utid, ts + dur AS ts, 0 AS woken, cpu, NULL AS id, NULL AS waker_cpu
            FROM sched
            WHERE dur > 0 AND ts < {end}
              AND utid IN (SELECT DISTINCT utid FROM _critical_woken)
            UNION ALL
            SELECT utid, slept AS ts, 1 AS woken, NULL AS cpu, id, waker_cpu
            FROM _critical_woken),
        last AS (
            SELECT id, waker_cpu, ts,
                   LAG(ts) OVER w AS ran_to, LAG(cpu) OVER w AS ran_on, woken
            FROM ev
            WINDOW w AS (PARTITION BY utid ORDER BY ts, woken))
        SELECT c.id, c.utid, c.ts, c.waker_utid
        FROM last
        JOIN _critical_woken c USING (id)
        WHERE last.woken AND last.ran_to = last.ts AND last.ran_on = last.waker_cpu;

        -- Less a binder call open between the two when the wakeup came: an
        -- answer to the sleeper's call, or a call to the sleeper.
        DROP TABLE IF EXISTS _critical_binder;
        CREATE PERFETTO TABLE _critical_binder AS
        SELECT client_utid, server_utid, client_ts, client_ts + client_dur AS client_end
        FROM android_binder_txns
        WHERE client_ts <= {end} AND client_ts + client_dur >= {start};

        DROP TABLE IF EXISTS _critical_interrupted;
        CREATE PERFETTO TABLE _critical_interrupted AS
        SELECT id FROM _critical_same_cpu
        EXCEPT
        SELECT c.id
        FROM _critical_same_cpu c
        JOIN _critical_binder b
          ON (b.client_utid = c.utid AND b.server_utid = c.waker_utid)
             OR (b.client_utid = c.waker_utid AND b.server_utid = c.utid)
        WHERE c.ts BETWEEN b.client_ts AND b.client_end;

        DROP TABLE IF EXISTS _critical_graph;
        CREATE PERFETTO TABLE _critical_graph AS
        SELECT g.utid, g.id, IIF(i.id IS NULL, g.waker_id, NULL) AS waker_id, g.ts,
               g.idle_state, g.idle_reason, g.idle_dur, g.prev_id, g.dur
        FROM _wakeup_graph g
        LEFT JOIN _critical_interrupted i USING (id);
    """)


def _threads(tp, utids: set[int]) -> dict[int, dict]:
    """Each thread on the path: its name as every detector folds it, its
    process, and whether it is the app's and the main thread."""
    listed = ", ".join(str(int(u)) for u in sorted(utids))
    rows = tp.query(f"""
        SELECT t.utid, t.name AS raw, f.family AS family, pr.name AS process,
               COALESCE(t.upid = (SELECT upid FROM _proc), 0) AS app,
               COALESCE(t.upid = (SELECT upid FROM _proc)
                        AND t.tid = (SELECT pid FROM _proc), 0) AS main
        FROM thread t
        LEFT JOIN process pr ON pr.upid = t.upid
        LEFT JOIN _name_family f ON f.name = t.name
        WHERE t.utid IN ({listed})""")
    out = {}
    for r in rows:
        raw = r["raw"] or ""
        if r["app"]:
            name = r["family"] or raw
        else:
            name = names_mod.runtime_name(raw) if raw else None
        out[int(r["utid"])] = {"thread": name, "process": r["process"],
                               "app": bool(r["app"]), "main": bool(r["main"])}
    return out


def _states(pieces: list[dict]) -> dict[str, float]:
    """Nanoseconds per bucket over `pieces`."""
    out = dict.fromkeys(STATES, 0.0)
    for p in pieces:
        out[_BUCKET_OF.get(p["state"] or "", "other")] += p["dur"]
    return out


def _ms(ns: float) -> float:
    return round(ns / 1e6, 2)


def _account(tp, root: dict, pieces: list[dict],
             threads: dict[int, dict], start: int, end: int) -> dict[str, Any]:
    """The path summed per thread and cut into stretches, as the report keeps it."""
    total = sum(p["dur"] for p in pieces)
    who = threads.get(root["utid"], {})
    out: dict[str, Any] = {
        "root": {"thread": who.get("thread"), "main": who.get("main", False),
                 "by": root["by"]},
        "window_ms": _ms(end - start),
        "ms": _ms(total),
    }
    before = pieces[0]["ts"] - start
    if before > 0:
        out["before_ms"] = _ms(before)
    app = sum(p["dur"] for p in pieces if threads.get(p["utid"], {}).get("app"))
    out["app_ms"] = _ms(app)
    out["outside_ms"] = _ms(total - app)

    # Per thread of the app, per other process: who the end waited on.
    groups: dict[tuple, list[dict]] = {}
    for p in pieces:
        t = threads.get(p["utid"], {})
        groups.setdefault(_key(t), []).append(p)
    rows = []
    for of in groups.values():
        t = next(threads.get(p["utid"], {}) for p in of)
        states = _states(of)
        row = _who(t)
        row["ms"] = _ms(sum(states.values()))
        row.update({k: _ms(v) for k, v in states.items()})
        rows.append(row)
    rows.sort(key=lambda r: (-r["ms"], str(r.get("thread") or r.get("process") or "")))
    out["by_thread"] = rows[:THREADS_KEPT]
    rest = sum(r["ms"] for r in rows[THREADS_KEPT:])
    if rest:
        out["rest_ms"] = round(rest, 2)

    # Stretches: consecutive pieces on one thread. Those off the root are
    # what the root waited on; the longest are kept, in time order.
    stretches: list[list[dict]] = []
    for p in pieces:
        if stretches and stretches[-1][-1]["utid"] == p["utid"]:
            stretches[-1].append(p)
        else:
            stretches.append([p])
    off = [s for s in stretches if s[0]["utid"] != root["utid"]
           and sum(p["dur"] for p in s) >= SEGMENT_MIN_MS * 1e6]
    off.sort(key=lambda s: (-sum(p["dur"] for p in s), s[0]["ts"]))
    kept = sorted(off[:KEPT], key=lambda s: s[0]["ts"])
    out["segments"] = [_segment(tp, s, threads, root["utid"], start, end) for s in kept]
    return out


def _key(t: dict) -> tuple:
    """What `by_thread` sums under: a thread of the app by its folded name,
    another process by its name, a thread of no process by its own."""
    if t.get("app"):
        return ("app", bool(t.get("main")), t.get("thread"))
    if t.get("process"):
        return ("process", t["process"])
    return ("thread", t.get("thread"))


def _who(t: dict) -> dict[str, Any]:
    """A `by_thread` row's or a segment's names, from `_threads`."""
    if t.get("app"):
        return {"thread": t.get("thread"), "app": True, "main": bool(t.get("main"))}
    if t.get("process"):
        return {"process": t["process"], "app": False}
    return {"thread": t.get("thread"), "app": False}


def _segment(tp, stretch: list[dict], threads: dict[int, dict], root: int,
             start: int, end: int) -> dict[str, Any]:
    """One stretch of the path off the root thread: when, how long, on what
    thread, in which states, inside which slice, and in which slice the root
    thread was waiting."""
    utid = stretch[0]["utid"]
    lo, hi = stretch[0]["ts"], stretch[-1]["ts"] + stretch[-1]["dur"]
    t = threads.get(utid, {})
    seg: dict[str, Any] = {"at_ms": _ms(lo - start), "ms": _ms(hi - lo)}
    seg.update(_who(t))
    if not t.get("app") and t.get("thread"):
        seg["thread"] = t["thread"]
    seg["states"] = {k: _ms(v) for k, v in _states(stretch).items() if _ms(v) > 0}
    seg["slice"] = _inside(tp, utid, lo, hi, start, end, bool(t.get("app")))
    seg["waiting_in"] = _inside(tp, root, lo, lo + 1, start, end, True)
    return seg


def _inside(tp, utid: int, lo: int, hi: int, start: int, end: int, app: bool) -> str | None:
    """The slice of the thread `utid` its time on the path in [lo, hi) was
    spent inside: the deepest that covers half of it or more, else the one
    that covers most. A binder thread's stretch begins with its wait for a
    CPU, before any slice, and its `binder reply` would always win on cover
    over the call inside it that names the work. A slice that spans the whole window is the scenario's
    anchor, and no place to be. Names folded as the detectors fold them."""
    spans = f"(s.ts <= {start} AND s.ts + s.dur >= {end})"
    overlap = f"(MIN(s.ts + s.dur, {hi}) - MAX(s.ts, {lo}))"
    most = (f"CASE WHEN {overlap} * 2 >= {hi - lo} THEN s.depth ELSE -1 END DESC, "
             f"{overlap} DESC, s.depth DESC, s.ts")
    if app:
        rows = tp.query(f"""
            SELECT COALESCE(f.family, s.name) AS name
            FROM _slice_win s LEFT JOIN _name_family f ON f.name = s.name
            WHERE s.utid = {utid} AND s.ts < {hi} AND s.ts + s.dur > {lo}
              AND NOT {spans}
            ORDER BY {most}
            LIMIT 1""")
        return rows[0]["name"] if rows else None
    rows = tp.query(f"""
        SELECT s.name AS name
        FROM (SELECT x.name, x.ts, x.depth,
                     CASE WHEN x.dur < 0 THEN {end} - x.ts ELSE x.dur END AS dur
              FROM slice x JOIN thread_track tt ON tt.id = x.track_id
              WHERE tt.utid = {utid}) s
        WHERE s.ts < {hi} AND s.ts + s.dur > {lo} AND NOT {spans}
        ORDER BY {most}
        LIMIT 1""")
    return names_mod.runtime_name(rows[0]["name"]) if rows and rows[0]["name"] else None


# --- across repeats ---------------------------------------------------------------


def _who_key(row: dict[str, Any]) -> tuple:
    return (bool(row.get("app")), bool(row.get("main")), row.get("thread") or "",
            row.get("process") or "")


def merge(reports: list[dict[str, Any]]) -> dict[str, Any] | None:
    """`window.critical_path` across repeats, as the budget is merged: each
    number the median over the repeats that have a path, a thread or
    process a repeat's path did not cross counted as zero in it, and `runs`
    saying how many crossed it. A segment is one across repeats when they
    agree on its thread, the slice it was in and the slice the root waited
    in; its numbers are medians over the repeats that had it, and the ones
    kept held the most summed over the repeats, in time order."""
    found = [r["window"]["critical_path"] for r in reports
             if isinstance((r.get("window") or {}).get("critical_path"), dict)]
    if not found:
        return None
    n = len(found)
    roots: dict[tuple, int] = {}
    for f in found:
        root = f.get("root") or {}
        key = (root.get("thread") or "", bool(root.get("main")), root.get("by") or "")
        roots[key] = roots.get(key, 0) + 1
    thread, main, by = min(roots, key=lambda k: (-roots[k], k))
    out: dict[str, Any] = {"root": {"thread": thread or None, "main": main, "by": by}}
    for key in ("window_ms", "ms", "app_ms", "outside_ms"):
        out[key] = round(median([f.get(key) or 0.0 for f in found]), 2)
    before = [f.get("before_ms") or 0.0 for f in found]
    if any(before):
        out["before_ms"] = round(median(before), 2)

    rows: dict[tuple, list[dict]] = {}
    for f in found:
        for row in f.get("by_thread") or []:
            rows.setdefault(_who_key(row), []).append(row)
    merged = []
    for had in rows.values():
        row = {k: v for k, v in had[0].items() if k not in STATES and k != "ms"}
        zeros = [0.0] * (n - len(had))
        row["ms"] = round(median([h.get("ms") or 0.0 for h in had] + zeros), 2)
        for state in STATES:
            row[state] = round(median([h.get(state) or 0.0 for h in had] + zeros), 2)
        row["runs"] = f"{len(had)}/{n}"
        merged.append(row)
    merged.sort(key=lambda r: (-r["ms"], _who_key(r)))
    out["by_thread"] = merged[:THREADS_KEPT]
    kept = {_who_key(r) for r in out["by_thread"]}
    rest = [(f.get("ms") or 0.0) - sum(r.get("ms") or 0.0 for r in f.get("by_thread") or []
                                       if _who_key(r) in kept)
            for f in found]
    if any(x > 0.005 for x in rest):
        out["rest_ms"] = round(median(rest), 2)

    # Another process's thread is its process here: system_server answers
    # from whichever binder thread is free, and named by it the same wait
    # read as a new one in every repeat.
    groups: dict[tuple, dict[int, list[dict]]] = {}
    for run, f in enumerate(found):
        for seg in f.get("segments") or []:
            who = _who_key(seg) if seg.get("app") or not seg.get("process") else (
                False, False, "", seg["process"])
            key = (*who, seg.get("slice") or "", seg.get("waiting_in") or "")
            groups.setdefault(key, {}).setdefault(run, []).append(seg)
    segments = []
    for key, by_run in groups.items():
        runs = [sorted(by_run[r], key=lambda s: s["at_ms"]) for r in sorted(by_run)]
        ms = [sum(s["ms"] for s in run) for run in runs]
        first = runs[0][0]
        seg = {k: v for k, v in first.items() if k not in ("at_ms", "ms", "states", "runs")}
        if not seg.get("app") and seg.get("process"):
            named: dict[str, int] = {}
            for run in runs:
                if run[0].get("thread"):
                    named[run[0]["thread"]] = named.get(run[0]["thread"], 0) + 1
            if named:
                seg["thread"] = min(named, key=lambda t: (-named[t], t))
        seg["at_ms"] = round(median([run[0]["at_ms"] for run in runs]), 2)
        seg["ms"] = round(median(ms), 2)
        states = {}
        for state in STATES:
            got = [sum((s.get("states") or {}).get(state, 0.0) for s in run) for run in runs]
            if any(got):
                states[state] = round(median(got), 2)
        seg["states"] = states
        seg["runs"] = f"{len(runs)}/{n}"
        segments.append((-sum(ms), key, seg))
    segments.sort(key=lambda s: (s[0], s[1]))
    out["segments"] = sorted((s[2] for s in segments[:KEPT]),
                             key=lambda s: (s["at_ms"], str(s.get("slice") or "")))
    out["runs"] = f"{n}/{len(reports)}"
    return out


# --- in the report ------------------------------------------------------------------

# The path's states in words. A sleep on the path is one no thread ended,
# so the walk had nowhere to go: a timer, an interrupt, or a wakeup the
# trace kept no waker for.
LABELS = (
    ("on_cpu", "on a CPU"),
    ("waiting_for_cpu", "waiting for a CPU"),
    ("in_kernel", "blocked in the kernel"),
    ("sleeping", "asleep, woken by no thread"),
    ("other", "no state recorded"),
)
# How many threads and processes the line names before the rest.
NAMED = 5


def _named(row: dict[str, Any], *, segment: bool = False) -> str:
    """A thread or process as the report says it."""
    if row.get("main"):
        return "the main thread"
    if row.get("app"):
        return f"`{row.get('thread')}`"
    if row.get("process"):
        if segment and row.get("thread") and row["thread"] != row["process"]:
            return f"`{row['thread']}` of {row['process']}"
        return str(row["process"])
    return f"`{row.get('thread')}`"


def _states_said(states: dict[str, Any]) -> str:
    """`on a CPU 12.0 · waiting for a CPU 3.1`, the non-zero ones in the
    budget's order."""
    return " · ".join(f"{label} {float(states[key]):.1f}" for key, label in LABELS
                      if float(states.get(key) or 0) >= 0.05)


def _most_runs(runs: Any) -> bool:
    """Whether `runs` (`k/n`, or none for one recording) is more than half."""
    if not runs:
        return True
    try:
        k, n = (int(x) for x in str(runs).split("/"))
    except ValueError:
        return True
    return k * 2 > n


def _root_said(cp: dict[str, Any]) -> str:
    root = cp.get("root") or {}
    return "the main thread" if root.get("main") else f"`{root.get('thread')}`"


def lines(cp: dict[str, Any] | None, shown: int | None = SHOWN, lead: str = "") -> list[str]:
    """The critical path under the main thread's budget: who the window's end
    waited on, summed, then the longest stretches of it off the root thread.

    `shown` is how many of those, the longest; None for all of them, with
    every thread and process the path crossed listed with its states, as
    `echolot report --window` does. `lead` begins each stretch's line.
    """
    if not isinstance(cp, dict) or not cp.get("window_ms"):
        return []
    window = float(cp["window_ms"])
    rows = cp.get("by_thread") or []
    every = shown is None
    named = rows if every else [r for r in rows if r.get("ms", 0) / window * 100 >= 1][:NAMED]
    parts = []
    for row in named:
        part = f"{_named(row)} {float(row['ms']):.0f} ms"
        states = {k: row.get(k) for k in STATES}
        if every or (row.get("main") and (cp.get("root") or {}).get("main")):
            said = _states_said(states)
            if said:
                part += f" ({said})"
        if every and row.get("runs"):
            part += f" ({row['runs']} runs)"
        parts.append(part)
    elsewhere = float(cp.get("ms") or 0) - sum(float(r.get("ms") or 0) for r in named)
    if elsewhere >= 1:
        parts.append(f"{elsewhere:.0f} ms elsewhere")
    root = cp.get("root") or {}
    whence = f"from {_root_said(cp)}"
    if root.get("by") == "end_anchor" and not root.get("main"):
        whence += ", the thread the end anchor closed on"
    head = (f"Critical path to the window's end, {whence}: **{float(cp.get('ms') or 0):.0f} "
            f"of {window:.0f} ms**")
    outside = float(cp.get("outside_ms") or 0)
    if outside >= 1:
        head += f", {outside:.0f} ms of it in other processes"
    out = [head + " — " + " · ".join(parts) if parts else head]
    before = float(cp.get("before_ms") or 0)
    if before >= 1:
        # On a launch, the process being made: the system's by definition.
        out[0] += f"; the first {before:.0f} ms are before {_root_said(cp)} began"
    segments = cp.get("segments") or []
    if not every:
        # A set's page shows what more than half its repeats had, as for
        # the idle stretches; the window view lists them all.
        segments = [s for s in segments if _most_runs(s.get("runs"))]
        top = sorted(segments, key=lambda s: -float(s.get("ms") or 0))[:shown or 0]
        segments = [s for s in segments if s in top]
    for seg in segments:
        line = (f"{lead or 'Waited on: '}**{float(seg['ms']):.1f} ms** on "
                f"{_named(seg, segment=True)}, from {float(seg['at_ms']):.1f} ms into the window")
        if seg.get("slice"):
            line += f", in `{seg['slice']}`"
        said = _states_said(seg.get("states") or {})
        if said:
            line += f" — {said}"
        if seg.get("waiting_in"):
            line += f" — while {_root_said(cp)} was in `{seg['waiting_in']}`"
        elif root.get("main"):
            line += f" — while {_root_said(cp)} waited at its message queue"
        if seg.get("runs"):
            line += f" ({seg['runs']} runs)"
        out.append(line)
    return out
