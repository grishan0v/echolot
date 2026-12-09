#!/usr/bin/env python3
"""echolot — a deterministic layer between the trace and the agent.

Start with `echolot` alone: where this project stands, and the next step.
In Claude Code, `/echolot` does the same and takes that step.

The verbs, and the parser that registers them. The command list in `--help` is
generated from that registration, so the grouping by audience cannot drift from
it — it used to be kept by hand here, and by hand in the README, with argparse
printing a third flat copy underneath.

What a command stands on lives beside it, one file per job:

    config.py    echolot.yml, and local.yml layered on top
    tp.py        the pinned trace_processor, and loading detectors from .sql
    analyze.py   the engine: a trace and a config in, a Marker Report out
    report.py    the Marker Report — what it holds, and a set merged into one
    merge.py     one detector's rows merged across repeats
    render.py    report.md, the views `echolot report` prints, and report.json
    compare.py   the delta between two of those
    runner.py    the device: adb, the perfetto config, capturing a scenario
    hunt.py      the open investigation — which question the traces answer
    verdict.py   the structured verdict a hunt closes with, and its check
    layer.py     the .claude/ layer: what init installs, and whether it drifted
    state.py     where a project stands, and the one word for what is next
    table.py     the one markdown table every one of these prints through
    mark.py      the first markers for a project with no instrumentation
    domains.py   slice name → a place in the code
    reflect/     the same idea as a report, pointed at an agent session
    selftest.py  what doctor runs; fixture.py builds the trace it runs on
    flags.py     the values the parser prints, so that building it imports no command

A command imports its own modules when it runs; this file imports only what
parsing needs (`_OnFirstUse`, #561).
"""

from __future__ import annotations

import argparse
import contextlib
import importlib
import json
import math
import os
import re
import shlex
import sys
import time
from collections import Counter, defaultdict
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import TYPE_CHECKING, Any

# What every invocation needs before it knows its command: the parser, which
# reads the layer's clients and the guide's topics, and `main`, which finds
# the project and opens its run log. codex, plugin and sandbox come in with
# the layer anyway, and the config with sandbox.
from . import codex, files, flags, layer, plugin, recorder, sandbox, table, when
from . import project as project_mod
from .config import (
    DEFAULT_PREFIX,
    NO_ANCHOR,
    PACKAGE,
    PROCESS,
    WHOLE_TRACE,
    Config,
    ConfigError,
    NoWindow,
    parse_range,
)
from .sandbox import SandboxError

if TYPE_CHECKING:
    from collections.abc import Callable

    from .tp import ToolchainError


class _OnFirstUse:
    """A module a command stands on, imported when a command first reads it (#561).

    Every invocation builds the parser and runs one command, and most of the
    modules this file names serve a few commands each: `compare` the delta,
    `report` and `render` the Marker Report, `launch` the cold start's
    phases, `state` where a project stands. Imported at the top, all of them
    were paid for before argparse had read the command: `echolot --version`
    took as long to start as `echolot analyze`, and so did each of an
    agent's `echolot`, `echolot guide` and `echolot hunt` calls, some 70 ms
    of imports that command never used (the PR of #561 has the numbers).

    This stands in a module's place here. The first attribute read off it
    imports the module and puts the module itself in that place, so after
    the first use the name is the module and costs nothing more. A name read
    from a module rather than the module (`analyze_trace`, `TraceSession`)
    is imported inside the functions that use it, which is also where a test
    patches it: on the module that defines it.
    """

    __slots__ = ("_as", "_module")

    def __init__(self, as_name: str, module: str) -> None:
        object.__setattr__(self, "_as", as_name)
        object.__setattr__(self, "_module", module)

    def _load(self):
        module = importlib.import_module(self._module, __package__)
        # A test that put its own object in this place keeps it.
        if globals().get(self._as) is self:
            globals()[self._as] = module
        return module

    def __getattr__(self, name: str):
        return getattr(self._load(), name)

    def __setattr__(self, name: str, value) -> None:
        setattr(self._load(), name, value)

    def __delattr__(self, name: str) -> None:
        delattr(self._load(), name)


atomic = _OnFirstUse("atomic", ".atomic")
compare_mod = _OnFirstUse("compare_mod", ".compare")
hunt_mod = _OnFirstUse("hunt_mod", ".hunt")
journal = _OnFirstUse("journal", ".journal")
launch_mod = _OnFirstUse("launch_mod", ".launch")
leftovers = _OnFirstUse("leftovers", ".leftovers")
moves_mod = _OnFirstUse("moves_mod", ".moves")
names_mod = _OnFirstUse("names_mod", ".names")
noise_mod = _OnFirstUse("noise_mod", ".noise")
parallel = _OnFirstUse("parallel", ".parallel")
place_mod = _OnFirstUse("place_mod", ".place")
plain_mod = _OnFirstUse("plain_mod", ".plain")
render_mod = _OnFirstUse("render_mod", ".render")
report_mod = _OnFirstUse("report_mod", ".report")
sets_mod = _OnFirstUse("sets_mod", ".sets")
state = _OnFirstUse("state", ".state")
tpshell = _OnFirstUse("tpshell", ".tpshell")
trace_cache = _OnFirstUse("trace_cache", ".trace_cache")
verdict_mod = _OnFirstUse("verdict_mod", ".verdict")


def cmd_probe(args) -> int:
    """Raw reconnaissance: processes, threads, the longest slices.

    This is what the agent feeds on during setup, so it can offer the user
    real options instead of inventing them.

    The trace_processor is the one `analyze` would run from here: the flag,
    then `toolchain.tp_binary` from the echolot.yml in this directory, the
    local.yml beside it included, then the pin. probe used to take the flag
    or the pin and nothing else, so with a binary named in local.yml the
    first look at a trace and every report after it came from two different
    trace_processors — and the version is what defines the vocabulary the
    detectors match on (see `cmd_doctor`).
    """
    try:
        cfg, _ = _binary_config(args, "probe uses", strict=True)
        return _probe(args, _tp_binary(args, cfg), cfg)
    except ConfigError as e:
        print(f"error: {e}", file=sys.stderr)
        return 2


def _binary_config(args, then: str, strict: bool = False,
                   said_last: bool = False) -> tuple[Config | None, str | None]:
    """The config `analyze` would read — the project's — for the
    trace_processor it names, and why it does not load when it is there and
    does not: `doctor` ends on that too.

    doctor used to read none. With `toolchain.tp_binary` in a local.yml,
    `analyze` ran on that binary while doctor self-checked the pinned one:
    a pass about a trace_processor the project's reports never touched.

    Only a config that is there is read: outside a project, or before setup
    has written one, there is nothing to follow; `strict` refuses a `-c`
    that names no file. One that is there and does not load is said, and
    the command goes on without it, on the flag or on the pin — `then` says
    what it does instead. `analyze` stops on the same error; a look at a
    trace, or the self-check, has no reason to. With `said_last` the caller
    ends its run on the reason, and the line here only points at it: the
    reason is said once.
    """
    found = _where(args)
    if not found.set_up:
        if strict and found.named:
            raise ConfigError(f"-c {args.config}: no such file")
        return None, None
    # As typed when it is here, so its local.yml is named as a person sees it.
    path = (args.config if found.named else
            "echolot.yml" if found.found == "here" else found.config)
    try:
        return Config.load(path, getattr(args, "local", None)), None
    except ConfigError as e:
        instead = ("the one --tp-binary names" if getattr(args, "tp_binary", None)
                   else "the pinned one")
        why = "; the last line says why" if said_last else f": {e}"
        print(f"[!] the config does not load, so a trace_processor it names "
              f"cannot be followed — {then} {instead}{why}", file=sys.stderr)
        return None, str(e)


def _probe(args, tp_binary: str | None, cfg: Config | None = None) -> int:
    from .analyze import ASYNC_TRACK, _require_named_processes, _resolve_process
    from .tp import TraceSession, sql_value
    process = args.process
    source = "--process"
    if not process and cfg is not None:
        named = cfg.value(PROCESS) or cfg.value(PACKAGE)
        if isinstance(named, str) and named:
            process = named
            source = "project.process"
            print(f"[i] the process from {cfg.path}: {named} (--process names another)",
                  file=sys.stderr)
    with TraceSession(args.trace, tp_binary, cut_ok=True) as tp:
        _say_cut(tp, args.trace)
        _require_named_processes(tp, args.trace)
        print("## Processes\n")
        # Two counts, because they are two kinds of section. `slices` are
        # the threads' — what the detectors read. `async` are the process's
        # own `beginAsyncSection` spans, on a track of their own: what an
        # app's hand-written markers usually are, and what an agent reading
        # only the first column would report as "the app has no
        # instrumentation".
        _dump(tp, f"""
            SELECT p.name AS process, p.pid, COUNT(s.id) AS slices,
                   (SELECT COUNT(*) FROM slice a
                      JOIN process_track pt ON a.track_id = pt.id
                     WHERE pt.upid = p.upid
                       AND pt.type = '{ASYNC_TRACK}') AS async
            FROM process p
            LEFT JOIN thread t ON t.upid = p.upid
            LEFT JOIN thread_track tt ON tt.utid = t.utid
            LEFT JOIN slice s ON s.track_id = tt.id
            WHERE p.name IS NOT NULL
            GROUP BY p.upid ORDER BY slices DESC LIMIT 15
        """)

        if process:
            # A mask that matches nothing used to print an empty table and
            # exit 0. Everything else here shouts when the ground it checked
            # was empty — an anchor that never matched, a detector left out of
            # the config — and an agent that mistypes a process name deserves
            # the same. The table above already lists what is there.
            matched = tp.query(
                f"SELECT COUNT(*) AS n FROM process "
                f"WHERE name GLOB '{sql_value(process)}'")
            if not (matched and matched[0]["n"]):
                print(f"\nerror: no process matches '{process}' in this "
                      f"trace — pick one from the table above, or widen the "
                      f"mask.", file=sys.stderr)
                return 2
            # One process, as `analyze` and `names` take it (#727). The mask
            # `scan` writes, `<package>*`, also matches a macrobenchmark's own
            # runner, `<package>.benchmark`: its threads were listed as the
            # app's, and its `measureBlock` led the anchors — an end anchor
            # `analyze`, which reads the app alone, never matched.
            chosen = _resolve_process(tp, process, args.trace, source=source,
                                      flag=True)[0]
            upid = int(chosen["upid"])
            print(f"\n## Threads of process {chosen['name']} (pid {chosen['pid']})\n")
            ended = _ended_said(tp, chosen)
            if ended:
                print(f"{ended}\n")
            # Sorted by CPU rather than slice count: a thread with zero slices
            # and hundreds of milliseconds of Running is precisely the blind
            # spot setup is looking for. By slice count it would sit at the
            # bottom.
            #
            # `sliced_ms` is the time the thread spent inside a slice, each
            # moment once: its top-level slices only. Summed over every depth,
            # a child's time was counted again in each parent, and a main
            # thread with 2029 ms of slices showed 8087 ms of a 8926 ms trace
            # (#729). An open slice ends where `_probe_slices` ends it: where
            # its thread died, or with the trace when the thread lived on.
            _probe_slices(tp, upid)
            _dump(tp, f"""
                SELECT t.name AS thread, t.tid,
                  (SELECT COUNT(*) FROM _probe_slice s
                    WHERE s.utid = t.utid) AS slices,
                  (SELECT ROUND(COALESCE(SUM(s.dur),0)/1e6, 1)
                     FROM _probe_slice s
                    WHERE s.utid = t.utid AND s.depth = 0) AS sliced_ms,
                  (SELECT ROUND(COALESCE(SUM(ts.dur),0)/1e6, 1)
                     FROM thread_state ts
                    WHERE ts.utid = t.utid AND ts.state = 'Running'
                      AND ts.dur > 0) AS running_ms
                FROM thread t
                WHERE t.upid = {upid}
                ORDER BY running_ms DESC, slices DESC LIMIT 25
            """)

            print("\n## Longest slices (scenario anchor candidates)\n")
            # Thread sections and async ones in one list, because an anchor
            # may be either — and the end of a scenario is usually the
            # second kind: a `beginAsyncSection` from wherever the screen
            # was first drawn. An async section has no thread, and the
            # column says so rather than leaving the cell blank.
            _anchor_candidates(tp, upid)

            print("\n## Start candidates (Android's own events a journey begins with)\n")
            _show_start_candidates(tp, upid)
        else:
            # The table alone, and nothing said, read as all probe does
            # (#515): the threads and the candidates need the app's name.
            print("\nTo see the app's threads and its longest slices, the candidates "
                  "for the scenario's anchors: --process <a name from the table>, or "
                  "-c <echolot.yml> whose project names it.")
    return 0


def _probe_slices(tp, upid: int) -> None:
    """`_probe_slice`: the process's thread slices, each with the end
    `analyze` reads for it, for the threads table and the longest slices.

    trace_processor gives `dur = -1` to a slice whose end it never saw, and
    probe ran every such slice to the end of the trace. A slice still open
    when the recording stopped does run on to it; one whose thread died
    inside it does not. A main thread that lived 434 ms showed `sliced_ms`
    11,139, `fixture.killed`'s 14,058 for a process that lived 201 ms, and
    the longest slices listed each of them at `-0.0` ms, the `-1` itself
    (#1158). The rule is `analyze`'s, not a second one: `_lost_ends` finds
    where the thread's record shows each open slice ended — where its
    thread died, or where the next of its family began — and this takes
    that end and that depth, as `_slice` in context.sql does. A slice with
    no such end counts to the end of the trace, as before."""
    from .analyze import _lost_ends
    _lost_ends(tp, upid)
    tp.exec_script(f"""
        DROP TABLE IF EXISTS _probe_slice;
        CREATE PERFETTO TABLE _probe_slice AS
        SELECT s.name AS name, tt.utid AS utid,
               COALESCE(le.end_ts - s.ts,
                        CASE WHEN s.dur >= 0 THEN s.dur
                             ELSE (SELECT end_ts FROM trace_bounds) - s.ts END) AS dur,
               CASE WHEN s.ts >= (SELECT MIN(end_ts) FROM _lost_end)
                    THEN s.depth - (SELECT COUNT(*) FROM _lost_end l
                                    WHERE l.track_id = s.track_id AND l.end_ts <= s.ts
                                      AND l.depth < s.depth)
                    ELSE s.depth END AS depth
        FROM slice s
        JOIN thread_track tt ON s.track_id = tt.id
        JOIN thread t        ON tt.utid = t.utid
        LEFT JOIN _lost_end le ON le.slice_id = s.id
        WHERE t.upid = {upid};
    """)


def _ended_said(tp, chosen: dict[str, Any]) -> str | None:
    """What `probe` says of the process it lists the threads of when that
    process ended inside the recording, None when it lived to the end, as
    most do.

    An app that crashed while it started left a trace `probe` listed the
    threads of with nothing said of the process's end, and `analyze` named
    the launch of another package (#1123). The crash is said as `analyze`
    reads it (`launch.crashed`); any other end, with when it was."""
    if chosen.get("end_ts") is None:
        return None
    died = launch_mod.crashed(tp, int(chosen["upid"]))
    if died is not None and died["pid"] == chosen["pid"]:
        return (f"{chosen['name']} crashed while it started: "
                f"{launch_mod.crash_facts(died)}. {launch_mod.CRASH_LOG}")
    began = tp.query("SELECT start_ts FROM trace_bounds")[0]["start_ts"]
    ended = (chosen["end_ts"] - began) / 1e9
    start = chosen.get("start_ts")
    if start is None or start < began:
        return f"The process ended {ended:.1f} s into the recording."
    return (f"The process started {(start - began) / 1e9:.1f} s into the recording and "
            f"ended {(chosen['end_ts'] - start) / 1e6:,.0f} ms later, {ended:.1f} s into it.")


# Lock waits: never an anchor, and their names run to 350 characters
# (#515). The masks `monitor_contention` ships with.
_NOT_ANCHORS = ("Lock contention on *", "monitor contention with owner*")


def _anchor_candidates(tp, upid: int) -> None:
    """The process's longest slices, as anchors could name them.

    A name with a number that differs in every recording — a frame's vsync
    id in `Choreographer#doFrame 8538821`, a tid — matched nothing in the
    next trace when it was taken as an anchor. Such names are folded the way
    `names` folds them and shown as the glob to write (#515). Lock waits are
    left out.

    Every name is read and folded before any is cut: cut to the longest
    2000 names first, a family of short ones — the frames of a process
    with 4728 names — lost members before it was counted, and `n` came out
    short (#729). Only the rows shown are limited.

    A thread's slice is as long as `_probe_slices`, run before this, reads
    it: one left open ends where its thread died, rather than at the `-1`
    trace_processor gives it, which printed as `-0.0` (#1158). An async
    section left open runs to the end of the trace, as `analyze` reads it.
    """
    from .analyze import ASYNC_THREAD, ASYNC_TRACK
    from .tp import sql_value
    skip = " ".join(f"AND name NOT GLOB '{sql_value(g)}'" for g in _NOT_ANCHORS)
    rows = tp.query(" ".join(f"""
        SELECT name, MIN(thread) AS thread, COUNT(*) AS n, MAX(dur) AS dur
        FROM (
            SELECT s.name AS name, t.name AS thread, s.dur AS dur
            FROM _probe_slice s
            JOIN thread t ON s.utid = t.utid
            UNION ALL
            SELECT s.name, '{ASYNC_THREAD}',
                   CASE WHEN s.dur >= 0 THEN s.dur
                        ELSE (SELECT end_ts FROM trace_bounds) - s.ts END
            FROM slice s
            JOIN process_track pt ON s.track_id = pt.id
            WHERE pt.upid = {upid}
              AND pt.type = '{ASYNC_TRACK}'
        )
        WHERE name IS NOT NULL {skip}
        GROUP BY name ORDER BY dur DESC, name
    """.split()))
    folded: dict[str, dict] = {}
    for r in rows:
        # The numbers `family` folds, written as `*`: a `#` the name had of
        # its own, as in `Choreographer#doFrame`, stays. A name with a number
        # is a GLOB, and a `[` of its own is escaped in it (#1012).
        glob = names_mod.as_written(str(r["name"]))
        seen = folded.get(glob)
        if seen is None:
            folded[glob] = {"slice": glob, "thread": r["thread"], "n": r["n"], "dur": r["dur"] or 0}
        else:
            seen["n"] += r["n"]
            seen["dur"] = max(seen["dur"], r["dur"] or 0)
    top = sorted(folded.values(), key=lambda x: -x["dur"])[:25]
    table.show([{"slice": x["slice"], "thread": x["thread"], "n": x["n"],
                 "max_ms": round(x["dur"] / 1e6, 2)} for x in top])
    if any("*" in x["slice"] for x in top):
        print("\nA `*` stands for a number that differs in every recording: write the "
              "name as shown, a glob. One that matches a slice of every frame closes "
              "the window at the first such slice after it opens.")
    if any(e in x["slice"] for x in top for e in ("[[]", "[*]", "[?]")):
        print("\nIn such a glob a `[`, `*` or `?` of the name's own is written `[[]`, "
              "`[*]`, `[?]`, so that it matches itself. A name without a `*` matches "
              "as written, brackets and all.")


# The sections Android writes itself, on the app's main thread, when a
# journey begins (#615). A tap reaches the window as `deliverInputEvent`, an
# intent reaches a running activity as `activityNewIntent`, a new screen is
# `activityStart`, a cold start is `bindApplication`. Each is a few
# milliseconds long, `bindApplication` a few hundred, and a recording holds
# seconds of other work: none of them reached the longest slices. Setup had
# nothing to offer for a journey's start, the human answered "none", and the
# window opened at the process's first slice, up to 614 ms before the tap.
#
# The first column is what `scenario.start` takes. An input event's name
# carries the event's own numbers (`deliverInputEvent src=0x1002
# eventTimeNano=… id=0x…`), and is offered as its prefix and a `*`; the
# others are named alike in every recording. A fragment or a navigation
# library writes nothing of the kind: its start is the tap or the intent
# that led to it.
START_EVENTS = (
    ("deliverInputEvent*", "input reached a window: a tap, a key"),
    ("activityNewIntent", "an intent reached an activity already running"),
    ("activityPause", "the activity in front paused, for another one or the background"),
    ("activityStart", "an activity was created"),
    ("activityRestart", "an activity was recreated: a rotation, a new configuration"),
    ("activityResume", "an activity came to the front"),
    ("bindApplication", "the process started: a cold start"),
)


def _start_candidates(tp, upid: int) -> tuple[list[dict], float | None]:
    """The START_EVENTS this process wrote, earliest first, and where the
    window opens without a start: the process's first thread slice.

    Each row is what `analyze` would do with that `start`: the first slice
    of this one process, a thread's or an async section, whose name the glob
    matches, as `_win_start` in context.sql reads it — so `first_at_ms`, from
    the start of the trace, is where the window would open. One process, as
    probe takes it: a macrobenchmark's runner binds an application and starts
    an activity of its own, and `analyze` never sees either (#727).

    Ordered by that time rather than by length. The window opens at the
    first match, and the earliest of these is where the journey began: the
    tap before the activity it opens, the intent before the resume.
    """
    from .analyze import ASYNC_THREAD, ASYNC_TRACK
    from .tp import sql_value
    globs = ", ".join(f"('{sql_value(g)}')" for g, _ in START_EVENTS)
    rows = tp.query(" ".join(f"""
        WITH g(start) AS (VALUES {globs}),
        a AS (
            SELECT s.ts AS ts, s.name AS name,
                   CASE WHEN t.tid = p.pid THEN 'main' ELSE t.name END AS thread
            FROM slice s
            JOIN thread_track tt ON s.track_id = tt.id
            JOIN thread t ON tt.utid = t.utid
            JOIN process p ON t.upid = p.upid
            WHERE t.upid = {upid}
            UNION ALL
            SELECT s.ts, s.name, '{ASYNC_THREAD}'
            FROM slice s
            JOIN process_track pt ON s.track_id = pt.id
            WHERE pt.upid = {upid}
              AND pt.type = '{ASYNC_TRACK}'
        )
        SELECT start, thread, n,
               ts - (SELECT start_ts FROM trace_bounds) AS at
        FROM (
            SELECT g.start AS start, a.ts AS ts, a.thread AS thread,
                   ROW_NUMBER() OVER (PARTITION BY g.start ORDER BY a.ts) AS k,
                   COUNT(*) OVER (PARTITION BY g.start) AS n
            FROM g JOIN a ON a.name GLOB g.start
        )
        WHERE k = 1
        ORDER BY ts, start
    """.split()))
    first = tp.query(" ".join(f"""
        SELECT MIN(s.ts) - (SELECT start_ts FROM trace_bounds) AS at
        FROM slice s
        JOIN thread_track tt ON s.track_id = tt.id
        JOIN thread t ON tt.utid = t.utid
        WHERE t.upid = {upid}
    """.split()))
    what = dict(START_EVENTS)
    found = [{"start": r["start"], "event": what[r["start"]], "thread": r["thread"],
              "first_at_ms": round(r["at"] / 1e6, 1), "n": r["n"]} for r in rows]
    at = first[0]["at"] if first else None
    return found, (None if at is None else round(at / 1e6, 1))


def _show_start_candidates(tp, upid: int) -> None:
    """The section `probe` prints from `_start_candidates`."""
    found, first = _start_candidates(tp, upid)
    if not found:
        print("None of the events a journey begins with is in this process. They "
              "need the `am` and `view` atrace categories, which `collect` records; "
              "`echolot names <trace> --grep <word>` finds a section of the app's "
              "own to start at.")
    else:
        table.show(found)
        print("\nAndroid writes these in every app. Write the first column as "
              "`start:` — `analyze` opens the window at its first occurrence, "
              "`first_at_ms` from the start of the trace; `n` counts them all. "
              "The earliest is usually where the journey began.")
    if first is not None:
        print(f"Without a `start:`, the window opens at the process's first slice, "
              f"at {first} ms.")


def _tp_binary(args, cfg: Config | None = None) -> str | None:
    """Precedence: the flag, then `toolchain.tp_binary` from the config
    (usually its local.yml), then the pin — `perfetto==` in pyproject.toml."""
    return _tp_binary_source(args, cfg)[0]


def _tp_binary_source(args, cfg: Config | None = None) -> tuple[str | None, str | None]:
    """The binary and who asked for it, since the report names both.

    Two callers want different halves of this and the second one used to be
    guessed at: every custom binary was reported as `--tp-binary` whether or
    not a flag was involved. See `toolchain_info`.

    `(None, None)` is the pin. It is not a path anyone wrote down: the
    `perfetto` version pyproject.toml fixes carries a manifest, and the
    manifest names the trace_processor it downloads. requirements.txt holds
    nothing but `-e .`, though doctor used to name it as the pin.

    `doctor` asks the same question as `analyze`, in the same order, so that
    the binary it vouches for is the one the reports come from.
    """
    from_flag = getattr(args, "tp_binary", None)
    if from_flag:
        return from_flag, "--tp-binary"
    if cfg and cfg.tp_binary:
        return cfg.tp_binary, "toolchain.tp_binary"
    return None, None


def _note_local(cfg: Config) -> None:
    """local.yml changes the result, so its use is announced.

    It is not committed, so two people on the same commit can get diverging
    runs — and the first thing to know is that something was layered on top of
    the project config.
    """
    if cfg.local_path:
        print(f"[i] {cfg.local_path} applied on top of the config",
              file=sys.stderr)


def _note_detectors(cfg: Config) -> None:
    """How many detectors the config actually has an opinion about.

    The section used to double as an allowlist, so a config naming six of ten
    ran six. It no longer does, and that is a change in what an existing
    config means — said out loud rather than discovered in a report that grew
    sections nobody configured. It also answers the question the change
    raises: how do I turn one off now.
    """
    from .analyze import DETECTOR_DIR
    from .tp import load_detectors
    shipped = {d.id for d in load_detectors(DETECTOR_DIR)}
    # Shipped ids only: a misspelled one is refused by `plan_detectors`, and
    # counted here it made a sum that did not add up.
    tuned = set(cfg.detector_overrides) & shipped
    off = cfg.disabled_detectors & shipped
    rest = shipped - tuned - off
    if tuned and rest:
        print(f"[i] the config tunes {len(tuned)} of {len(shipped)} detectors; "
              f"the other {len(rest)} run on their shipped thresholds. "
              f"To turn one off: `<detector>: false` under `detectors:`.",
              file=sys.stderr)


def _out_dir(out: str, cfg: Config) -> Path:
    """A relative -o is taken from the config's project, not from cwd.

    The agent runs analyze from wherever the traces are — a build directory
    with a space in its name — and the report used to land there, in a
    `.echolot/out` nobody would look for. The config is what names the
    project; the report goes into it. A side effect worth having: an ad-hoc
    config in /tmp no longer overwrites the project's report.

    The project is the config's folder, or the one above it that holds the
    project's `echolot.yml` (`project.owner`): a second config kept under
    `.echolot/` wrote its report into `.echolot/.echolot/out` (#1132).
    """
    p = Path(out)
    if p.is_absolute() or cfg.path is None:
        return p
    return project_mod.owner(Path(cfg.path).resolve()) / p


def _journal(file: Path, line: dict[str, Any]) -> None:
    """Append `line` to the journal, or say why it could not be: the run it
    records stands either way."""
    why = journal.append(file, line)
    if why is not None:
        print(f"[!] {why}", file=sys.stderr)


# Where `analyze` puts a look by default, under the scenario's report
# directory: a report made on thresholds other than the config's.
LOOK_DIR = "look"


def _not_the_latest(*, defaults: bool = False, overrides: bool = False,
                    both_named: bool = False, ranged: bool = False) -> str | None:
    """Why a run may not write its scenario's latest files; None when it may.

    The scenario's report directory holds what the project stands on:
    `report.*` is the latest report, which `status` and the start page show
    and the next check sets as its "before", and `comparison.*` is the page's
    "Comparison". Only a run that measures the scenario as the config does
    writes there by default. An `analyze` with `--defaults` or `--set` is a
    look, on thresholds the config does not have: as the latest, the agent's
    look became the next check's "before" (#922). A `compare` of two reports
    named by hand is about those two: written there, it stood as the page's
    comparison of a pair the page never made (#923). An `analyze --range` is
    a look at a stretch of one recording, not the scenario's window (#1256).
    `-o` puts any of them anywhere, and the default directory too.
    """
    if defaults:
        return "made with --defaults"
    if overrides:
        return "made with --set"
    if ranged:
        return "made with --range"
    if both_named:
        return "both reports named"
    return None


def _shown_path(path: Path, root: Path) -> str:
    """A file as a person in the project would name it: from the project's
    root when it is inside, in full when it is not."""
    try:
        return path.resolve().relative_to(root.resolve()).as_posix()
    except ValueError:
        return str(path.resolve())


def _report_text(rep: dict | None, cfg: dict | None, project: Path,
                 none: str = "none yet") -> str:
    """What `status` says of one latest report: where, when, what it found."""
    if not rep:
        return none
    where = _rel_to(rep["path"], project)
    if rep.get("error"):
        # There, and cut short or garbled: "none yet" said no analysis ever
        # ran here.
        return f"{where} does not read — run analyze again"
    made = when.ago(when.iso_epoch(rep.get("generated_at")))
    what = (f"{rep['fired']} of {rep['run']} detectors fired"
            if rep.get("run") is not None else "")
    note = ""
    if rep.get("defaults"):
        note = " · made with --defaults"
    elif cfg and cfg.get("sha") and rep.get("config_sha") and rep["config_sha"] != cfg["sha"]:
        note = " · made with an older config"
    other = render_mod.written_by(rep.get("echolot"), short=True)
    if other:
        note += f" · {other}"
    # The window warning report.md opens with: a report over the whole
    # trace read here as healthy as any (#501).
    if rep.get("window"):
        note += f" · ! {rep['window']}"
    return f"{where}, {made} · {rep['runs']} run(s) · {what}{note}"


def _rel_to(path: Path, root: Path) -> str:
    """A path as the project names it, `.echolot/out/report.json`."""
    try:
        return Path(path).relative_to(root).as_posix()
    except ValueError:
        return str(path)


def _pick_scenario(cfg: Config, asked: str | None, inside: bool | None = None, *,
                   project: Path, traces: list[str] | None = None) -> None:
    """The scenario this run measures: `--scenario`, else the one `traces`
    were recorded as, else the open investigation's, else the first.

    `traces` is `analyze`'s. A set `collect --scenario launchAndScroll`
    recorded was measured with the config's first scenario's anchors: a
    window between other slices, numbers that looked plausible, and one line
    on stderr saying it was the first (#815). What the traces were recorded
    as is a fact about them, read from their accounts or their names
    (`runner.recorded_as`), and it comes before the investigation's: that is
    the question's scenario, and these traces answer another one. A set
    recorded as two of the config's scenarios is refused: one window cannot
    be right for both.

    Inside an investigation, its scenario is the question's: a `collect` or
    an `analyze` without the flag measured the first one, and the
    investigation's evidence then mixed two journeys. Said on stderr, as the
    first is, when the config names several.

    `inside` is for the two commands that run inside an investigation or
    outside it, `collect` and `analyze`: False for a run without `--hunt`,
    which takes the first like any run outside one. A baseline recorded with
    a scroll investigation open was otherwise recorded and measured as the
    scroll (#498). None for the commands that read, `report` and
    `calibrate`: the open investigation's is the latest one they read.

    `project` is the folder `main` resolved, whose investigation it is (#830).
    """
    names = cfg.scenarios
    if asked is None and len(names) > 1 and traces:
        recorded = _recorded_as(traces, names)
        if len(recorded) > 1:
            split = ", ".join(f"{name} ({n})" for name, n in recorded.most_common())
            raise ConfigError(
                f"these traces were recorded as {len(recorded)} of the config's "
                f"scenarios, {split}: one window cannot be both. Analyze each "
                f"set with its own --scenario")
        if recorded:
            theirs = next(iter(recorded))
            cfg.select(theirs)
            print(f"[i] scenario {theirs}, the one these traces were recorded as: "
                  f"--scenario picks another", file=sys.stderr)
            recorder.note(scenario=theirs)
            return
    if asked is None and len(names) > 1:
        damaged = hunt_mod.unreadable_line(project, then=False)
        if damaged and inside is None:
            print(f"[!] {damaged}. Without it this is the "
                  f"config's first scenario, {names[0]}: --scenario picks another.",
                  file=sys.stderr)
        hunt = hunt_mod.load(project) or {}
        theirs = hunt.get("scenario") if hunt.get("status", "open") == "open" else None
        if theirs in names and inside is not False:
            cfg.select(theirs)
            print(f"[i] scenario {theirs}, the open investigation's: --scenario "
                  f"picks another", file=sys.stderr)
            recorder.note(scenario=theirs)
            return
    _note_scenario(cfg, asked)


def _recorded_as(traces: list[str], names: list[str]) -> Counter:
    """How many of `traces` were recorded as each of the config's scenarios.

    A trace that says nothing, or names a scenario this config does not
    have, is not counted: a renamed scenario, a trace from another project.
    """
    from . import runner
    return Counter(name for name in map(runner.recorded_as, traces) if name in names)


def _whole_trace(cfg: Config, asked: str | None) -> None:
    """`analyze --whole-trace`: the window is the whole trace, and the
    report's scenario is `whole-trace`, none of the config's (#519).

    For a recording made outside the scenarios — a scroll recorded by hand,
    a teammate's trace — which used to be measured by letting the config's
    anchors miss: the report then opened with a warning that its numbers
    were not about the scenario, under the scenario's name. Here nothing is
    missed and nothing is warned about, and the header says what the window
    is.

    `--scenario` picks the window of one of the config's scenarios, and is
    refused beside it: the two are two answers to where the window is.
    """
    if asked is not None:
        raise ConfigError(
            f"--whole-trace and --scenario {asked} are two answers to where the "
            f"window is: keep one. --whole-trace measures the whole trace, as a "
            f"scenario of its own called `{WHOLE_TRACE}`, on the config's "
            f"top-level thresholds")
    _ = cfg.scenarios  # a scenario the config cannot mean is refused as on any run
    cfg.whole_trace = True
    recorder.note(scenario=WHOLE_TRACE)


def _ranged(args, cfg: Config) -> None:
    """`analyze --range`: the window is a stretch of one trace (#1256).

    Read, and refused when it cannot be meant, before any trace is opened:
    its syntax, and its order. Whether it lies inside the trace is asked as
    soon as the trace's bounds are read, before a detector runs
    (`launch.ranged`).

    `--whole-trace` is refused beside it, as `--scenario` is beside that:
    two answers to where the window is. `--scenario` is not: it picks whose
    process and thresholds the stretch is read with.
    """
    asked = getattr(args, "range", None)
    if asked is None:
        return
    if getattr(args, "whole_trace", False):
        raise ConfigError(
            f"--range {asked} and --whole-trace are two answers to where the "
            f"window is: keep one")
    cfg.range = parse_range(asked)


def _working_in(project: Path, asked: int | None) -> dict[str, Any] | None:
    """The investigation this `collect` or `analyze` runs inside, by `--hunt N`;
    None for a run outside any, which says so when one is open.

    Raises `hunt_mod.NotOpen` when N is not the open one. Without the flag,
    an open investigation gets one line on stderr: the run is not filed
    under it, and how it would be. Said, because until #498 every run was.
    """
    root = project
    hunt = hunt_mod.inside(root, asked)
    if hunt is None:
        open_one = hunt_mod.load(root)
        if open_one and open_one.get("status") == "open" and open_one.get("n"):
            n = open_one["n"]
            print(f'[i] outside investigation #{n}, "{open_one.get("question") or "—"}": '
                  f"nothing of this run is filed under it, and it is not counted as "
                  f"worked on — `--hunt {n}` runs inside it", file=sys.stderr)
    else:
        recorder.note(inside=hunt["n"])
    return hunt


def _note_scenario(cfg: Config, asked: str | None) -> None:
    """Which scenario this run measures, said when the config names several.

    Without `--scenario` it is the first, and a second scenario is the
    likeliest one to be measured by mistake: so the choice is said on
    stderr, with the names to pick from. The run log keeps the name either
    way, for `reflect`.
    """
    names = cfg.scenarios
    if asked is None and len(names) > 1:
        print(f"[i] scenario {names[0]}, the first of {len(names)} in the "
              f"config: --scenario picks another ({', '.join(names[1:])})",
              file=sys.stderr)
    if len(names) > 1:
        recorder.note(scenario=cfg.scenario_name)


def _where(args) -> project_mod.Project:
    """The project `main` resolved for this run, or resolved now for a
    command called without `main` (a test, the self-check)."""
    found = getattr(args, "where", None)
    if found is None:
        found = project_mod.resolve(args)
        with contextlib.suppress(AttributeError):
            args.where = found
    return found


def parse_set(values: list[str], detectors) -> dict[str, dict]:
    """--set detector.param=value, repeatable, into per-detector overrides.

    Values are read as YAML scalars so `16`, `4.5` and `binder*` arrive typed
    the same way they would from the config. Unknown detectors and parameters
    are refused with the list of valid ones: a silently ignored typo is worse
    than no flag at all.

    A mask is a glob, and a glob is not always YAML: `*GC*` is an alias
    nobody defined, the same shape as the shipped defaults `*GC` and
    `*async*`, and it came out of `yaml.safe_load` as a traceback. So a
    string parameter takes the value as it was typed whenever YAML does not
    read it as a string — `[Gg]` stays a glob rather than becoming a list,
    `on` a word rather than true. A number that does not parse is kept as
    typed too, and `check` refuses it in a sentence.
    """
    import yaml
    known = {d.id: d for d in detectors}
    out: dict[str, dict] = {}
    for item in values:
        key, sep, raw = item.partition("=")
        det, dot, param = key.strip().partition(".")
        if not sep or not dot or not det or not param:
            raise ConfigError(f"--set expects detector.param=value, got '{item}'")
        if det not in known:
            raise ConfigError(
                f"--set: no detector '{det}'. Known: {', '.join(sorted(known))}")
        if param not in known[det].params:
            raise ConfigError(
                f"--set: {det} has no parameter '{param}'. "
                f"It has: {', '.join(sorted(known[det].params))}")
        text = raw.strip()
        try:
            value = yaml.safe_load(text)
        except yaml.YAMLError:
            value = text
        if isinstance(known[det].params[param], str) and text and not isinstance(value, str):
            value = text
        out.setdefault(det, {})[param] = value
    return out


def cmd_analyze(args) -> int:
    from .analyze import DETECTOR_DIR, analyze_trace
    from .pages import report_page
    from .tp import load_detectors
    _resolved_config(args)
    try:
        _noise_asked(args)
        cfg = Config.load(args.config, args.local, scenario=args.scenario)
        _ranged(args, cfg)
        inside = _working_in(_where(args).folder, args.hunt)
        # A directory is one set, of one scenario or one test, one sitting:
        # a glob over it merged two of them by median without a word.
        args.traces, read_from = _traces_named(args, cfg, inside)
        if cfg.range is not None and len(args.traces) != 1:
            raise ConfigError(
                f"--range {cfg.range.text} reads one trace, and this names "
                f"{len(args.traces)}: a raw timestamp of one recording is no moment "
                f"of another. Name the one trace the stretch is in")
        if read_from:
            _noise_asked(args)
        if args.root:
            if not Path(args.root).is_dir():
                raise ConfigError(f"--root {args.root}: no such directory")
            cfg.root_override = Path(args.root)
        _ = cfg.sources  # a project.root that is no path is refused before the traces are read
        tp_binary, tp_source = _tp_binary_source(args, cfg)
        _note_local(cfg)
        if not args.defaults:
            _note_detectors(cfg)
        cli_overrides = parse_set(args.set or [], load_detectors(DETECTOR_DIR))
        # Before the traces are read: an -o that names a file used to fail
        # at the end, after the whole analysis, with a traceback. Without -o,
        # the scenario's own directory when the config names several, and a
        # look beside its latest report rather than over it.
        look = _not_the_latest(defaults=args.defaults, overrides=bool(cli_overrides),
                               ranged=cfg.range is not None)
        if args.out is None and look is not None:
            args.out = f"{cfg.report_dir}/{LOOK_DIR}"
            print(f"[i] {look}: the report goes to {args.out}/, and the latest report "
                  f"stays the one made on the config's thresholds", file=sys.stderr)
        args.out = args.out or cfg.report_dir
        planned = _out_dir(args.out, cfg)
        if planned.exists() and not planned.is_dir():
            raise ConfigError(f"-o {args.out}: {planned} is a file, not a directory")
        if args.defaults:
            print("[i] --defaults: the config's detectors section is ignored, "
                  "every detector runs with its built-in thresholds",
                  file=sys.stderr)
        # Said once for all the traces, and the report is made without it:
        # setup names a minified build's mapping before anything is built.
        missing = cfg.missing_mapping
        if missing is not None:
            print(f"[!] {_missing_mapping(missing)}", file=sys.stderr)
            recorder.note(mapping="missing")
        # Repeats are merged by median: one outlier must not drag the
        # conclusion along, and the "Runs" column separates the reproducible
        # from the one-off.
        # A trace read before, with all this run reads the same, comes from
        # the project's cache without a trace_processor (#571).
        kept = None if getattr(args, "no_cache", False) else trace_cache.Kept.of(cfg)

        def one(trace: str) -> dict[str, Any]:
            return analyze_trace(trace, cfg, tp_binary, cli_overrides=cli_overrides,
                                 use_defaults=args.defaults, tp_source=tp_source, cache=kept)

        def read(traces: list[str]) -> list[dict[str, Any]]:
            # Side by side, each in its own trace_processor, and merged in
            # that order (#488). See parallel.py.
            jobs = _jobs_settled(traces, getattr(args, "jobs", None), tp_binary)
            reports = parallel.in_order(traces, _or_no_window(one), jobs)
            if kept is not None:
                if kept.written:
                    kept.prune()
                if kept.hits:
                    print(f"[i] {render_mod.cached_said(kept.hits, len(traces))}",
                          file=sys.stderr)
                    recorder.note(cached=kept.hits)
            return reports

        # Each recording once, in one order, and the repeats that are no
        # repeat of the set left out and named: the rules `calibrate` reads
        # its set by too (`_read_set`).
        got = _read_set(args.traces, read)
        reports = got.reports
        traces = [r["trace"] for r in reports]
        rep = report_mod.aggregate(reports)
        if read_from:
            rep["directories"] = read_from
        if got.same_recording:
            rep["same_recording"] = got.same_recording
        if got.not_cold:
            rep["not_cold"] = got.not_cold
        if got.ended_elsewhere:
            rep["ended_elsewhere"] = got.ended_elsewhere
        if got.unfinished:
            rep["unfinished"] = got.unfinished
        if got.crashed:
            rep[_CRASHED] = got.crashed
        if got.no_window:
            rep[_NO_WINDOW] = got.no_window
        if got.activities:
            rep.setdefault("window", {})["activities"] = got.activities
        first = first_since_install(reports)
        if first:
            rep["first_since_install"] = first
        apart = started_apart(reports)
        if apart:
            rep["app_at_start"] = apart
    except (ConfigError, hunt_mod.NotOpen) as e:
        print(f"error: {e}", file=sys.stderr)
        recorder.failed(str(e))
        return 2

    # After the merge rather than per trace: the evidence a merged row
    # carries is the worst repeat's, and that is the string worth placing.
    # The checkout is the config's directory — where `analyze` was run from
    # is a macrobenchmark's output directory as often as not. The build's
    # mapping names back the lock slices' frames R8 wrote, which
    # trace_processor never sees.
    placed = place_mod.annotate(rep, cfg.sources, cfg.mapping)
    if placed:
        recorder.note(placed=placed)
    _say_no_sources(rep, cfg)
    _markers_against_code(rep, cfg)

    # Which config made this report. Without it the next reader of
    # report.json cannot tell the project's run from one against an ad-hoc
    # config in /tmp — they look the same.
    named = cfg.mapping or cfg.missing_mapping
    rep["config"] = {
        "path": str(Path(cfg.path).resolve()) if cfg.path else None,
        "sha": cfg.sha,
        # The same with the time limit left out: a report read again with
        # another limit measured what this one did (`compare.side_of`).
        "measure_sha": cfg.measure_sha,
        "local": str(Path(cfg.local_path).resolve()) if cfg.local_path else None,
        "defaults": bool(args.defaults),
        "set": cli_overrides or None,
        # The build's mapping, and whether it was there to read: one the
        # build has not written yet leaves R8's names in the report.
        "mapping": None if named is None else {"path": str(named.resolve()),
                                               "found": named.is_file()},
    }

    w = rep.get("window") or {}
    if got.not_cold:
        recorder.note(not_cold=len(got.not_cold))
    if rep.get(_NO_WINDOW):
        recorder.note(no_window=len(rep[_NO_WINDOW]))
    recorder.note(
        traces=len(traces),
        fired=rep["summary"]["fired_ids"],
        window_ms=w.get("duration_ms"),
        start_anchor_matches=(w.get("start_anchor") or {}).get("matches"),
        end_anchor_matches=(w.get("end_anchor") or {}).get("matches"),
        process_alternatives=len(w.get("process_alternatives") or []),
        # The frames the app drew in the window. The report holding them is
        # overwritten by the next `analyze`; `reflect` compares a round with
        # the one before it off the log, and 0 is a round where the scenario
        # never ran (#536, #545). None: the trace recorded no drawing at all.
        drawn=(w.get("drawn") or {}).get("count"),
    )
    # A launch window has no anchors, so both counts above are empty: this is
    # what tells its line from one whose anchors were never looked up, and
    # which of the two ends closed it. The report is overwritten by the next
    # `analyze`; the log is the record that keeps every run. An anchored
    # window has no `defined_by`, and its line stays as it always was.
    if w.get("defined_by"):
        recorder.note(window_defined_by=w["defined_by"])
    if args.defaults or cli_overrides:
        recorder.note(
            thresholds="defaults" if args.defaults else "config+cli",
            overrides=sorted(f"{d}.{p}" for d, ps in cli_overrides.items() for p in ps),
        )

    out_dir = _out_dir(args.out, cfg)
    out_dir.mkdir(parents=True, exist_ok=True)
    # Both in full before either is in place, report.json last: a full disk
    # or a kill leaves the directory as it was, never an empty report (#579).
    atomic.write_all([(out_dir / "report.md", report_mod.to_markdown(rep)),
                      (out_dir / "report.json", report_mod.to_json(rep))])
    # Where it went, for `report` to name when its default is not there (#515).
    recorder.note(report=str((out_dir / "report.json").resolve()))
    # The scenario's latest report is the run the journal keeps; a look, or a
    # report sent elsewhere with -o, is not what the scenario measured.
    last = out_dir.resolve() == _out_dir(cfg.report_dir, cfg).resolve()
    if last:
        _journal(_out_dir(str(journal.FILE), cfg), journal.analyze_line(rep))

    root = _where(args).folder
    # The page is of the report beside it. Asked for, it is written. One that
    # already stands there is written again from this report, flag or no flag:
    # left as it was, the page of the run before would read as this run's.
    # Nothing is taken away, and where there is no page, none is written. "The
    # last report" is what `echolot report` reads with no path, and an -o
    # elsewhere is not that.
    page = out_dir / "report.html"
    again = not args.html and page.is_file()
    if args.html or again:
        atomic.write_text(
            page, report_page.render(rep, where=_shown_path(out_dir / "report.json", root),
                                     last=last))
    # A value a person confirmed, changed since the investigation opened:
    # the report is about a window they did not agree to. Said before the
    # report, where a reader who stops at its first lines still sees it, and
    # logged, so `reflect` can say it without a transcript (#196).
    if inside is not None:
        _warn_confirmed_changed(root, cfg)
    # The whole report is for a person at a terminal. An agent reads what a
    # command prints into its context, and on a large app's cold start that
    # was 35 KB, 466 lines, in every round of a hunt and again with
    # `--defaults` — of a report it then read again, the way the layer tells
    # it to, with `echolot report` (#492). Outside a terminal it gets what
    # `echolot report` prints, whose last line names the views of the rest.
    # The terminal test is the one `names` makes (#111): the screen gets
    # what fits a screen, a pipe gets what its reader can act on, and
    # nothing either of them leaves out is out of reach.
    if getattr(args, "full", False) or sys.stdout.isatty():
        print(report_mod.to_markdown(rep))
    else:
        json_path = out_dir / "report.json"
        latest = _latest_here(out_dir, cfg, _where(args).here)
        print(render_mod.overview(rep, cmd=_report_cmd(
            None if latest else _rel_to(json_path.resolve(), _where(args).here))))
        print("\nThe overview, because the output is not a terminal: the whole "
              "report is report.md beside report.json, and `analyze --full` prints it.")
    print(f"\n→ {out_dir/'report.md'}\n→ {out_dir/'report.json'}",
          file=sys.stderr)
    if args.html:
        print(f"→ {page}  (the same report as a page: open it in a browser)", file=sys.stderr)
    elif again:
        print(f"→ {page}  (it stood there from an earlier report: written again from this one)",
              file=sys.stderr)
    if getattr(args, "noise", False):
        _noise(args, reports, cfg, out_dir)
    if getattr(args, "runs_for", None) is not None:
        print("\n" + _runs_for(rep, args.runs_for))
    # Outside the investigation nothing below happens: its report is not
    # filed, and the investigation is not renewed as worked on (#498).
    if inside is None:
        return 0
    # `touched_at` has to mean work, not "when someone last typed echolot":
    # the freshness rule that decides whether to ask stands on it.
    hunt_mod.touch(root, analyze=True, n=inside["n"])
    # .echolot/out/report.json is always the latest and every analyze
    # overwrites it, including one belonging to a different question. The
    # investigation keeps its own copy of each, and says whether it is a
    # round or a look, by what it read and how (#908).
    kept = hunt_mod.record_report(root, out_dir, n=inside["n"],
                                  recordings=hunt_mod.recording_ids(traces))
    if kept is not None:
        print(f"→ {kept}  (this investigation's copy)", file=sys.stderr)
        print(f"[i] {_filed_as(root, kept)}", file=sys.stderr)
        moved = _compiled_since(root, kept, cfg.value(PACKAGE))
        if moved is not None:
            print(f"[!] {moved}", file=sys.stderr)
        again = _answer_again(root, str(cfg.path or args.config), hunt_mod.load(root))
        if again is not None:
            print(f"→ {again}  (this investigation's page stood there: written again "
                  f"with this round)", file=sys.stderr)
    return 0


# What reading a set keeps of a trace whose launch had not ended (#921), of
# one in which the app crashed while it started (#1123), and of one that gave
# no window at all (#466), in place of its report. Each is also the report's
# key for the traces left out so.
_UNFINISHED = "unfinished"
_CRASHED = "crashed"
_NO_WINDOW = "no_window"
_LEFT = (_UNFINISHED, _CRASHED, _NO_WINDOW)


@dataclass
class _Repeats:
    """A set as `_read_set` reads it: the repeats to go on with, each a report
    of the command's own, in the order they were recorded, and the recordings
    left out, each kind under the key a report keeps it by."""
    reports: list[dict[str, Any]]
    same_recording: list[list[str]]
    not_cold: list[dict[str, Any]]
    unfinished: list[dict[str, Any]]
    crashed: list[dict[str, Any]]
    no_window: list[dict[str, Any]]
    ended_elsewhere: list[dict[str, Any]]
    # How many launches ended on each activity, when as many ended on two and
    # none could be left out (#909): a report's `window.activities`.
    activities: dict[str, int] | None


def _read_set(paths: list[str],
              read: Callable[[list[str]], list[dict[str, Any]]]) -> _Repeats:
    """The set `paths` names, read by the rules `analyze` and `calibrate`
    share (#1138), each recording left out said on stderr as it is found.

    Before a trace is read: each recording once, however many times it is
    named (#565), in one order whatever order they were named in (#581), and
    without the starts `collect` found warm among cold ones (#523). `read`
    then reads the rest, in that order, a report each, and a trace that gives
    no window as what was said of it (`_or_no_window`). After: those traces
    left out while the rest are more than half of the set (#466, #921), the
    rest in the order they were recorded (#848), and without the launches
    that ended on another activity than most (#909). Raises NoWindow when too
    few are left (`_with_window`).

    `calibrate` read its traces as they were given. One failed launch, which
    a real `collect` round often holds, ended it with exit 2 and no section,
    and a recording named twice or a warm start went into the statistic its
    thresholds are taken from.
    """
    # One recording is one repeat, however many times it is named (#565).
    # In one order whatever order they were named in (#581).
    traces, same = _distinct_recordings(sorted(paths, key=run_order))
    if same:
        print(f"[!] {render_mod.same_recording_said(same)}", file=sys.stderr)
    # A start `collect` stopped the app for and found warm, among cold
    # ones: left out, and named (#523).
    traces, warm = _cold_only(traces)
    if warm:
        print(f"[!] {render_mod.not_cold_said(warm, len(traces))}", file=sys.stderr)
    # A launch the recording stopped in the middle of is no repeat of the
    # set (#921), nor is one the app crashed in while it started (#1123),
    # nor a trace that gives no window at all (#466): left out, and named,
    # while the rest are more than half.
    got = read(traces)
    reports, unfinished, crashed, no_window = _with_window(got)
    if unfinished:
        print(f"[!] {render_mod.unfinished_said(unfinished, len(reports))}",
              file=sys.stderr)
    if crashed:
        print(f"[!] {render_mod.crashed_said(crashed, len(reports))}", file=sys.stderr)
    if no_window:
        print(f"[!] {render_mod.no_window_said(no_window, len(reports))}"
              f"{_mask_said(no_window, got)}", file=sys.stderr)
    # In the order they were recorded, when every trace says when (#848).
    reports = _in_recording_order(reports)
    # A launch that ended on another activity than most of the set's is
    # another journey: left out, and named (#909).
    reports, elsewhere, mixed = _one_journey(reports)
    if elsewhere:
        print(f"[!] {render_mod.elsewhere_said(elsewhere, len(reports))}",
              file=sys.stderr)
    return _Repeats(reports, same, warm, unfinished, crashed, no_window, elsewhere, mixed)


def _or_no_window(read: Callable[[str], dict[str, Any]]) -> Callable[[str], dict[str, Any]]:
    """`read` of one trace of a set, with a trace that gives no window handed
    back as what was said of it rather than raised: `_read_set` leaves it out
    of the set, where the error ended the whole set (#466, #921, #1123)."""
    def one(trace: str) -> dict[str, Any]:
        try:
            return read(trace)
        except launch_mod.Unfinished as e:
            return {"trace": trace, _UNFINISHED: str(e)}
        except launch_mod.Crashed as e:
            return {"trace": trace, _CRASHED: str(e), "lived_ms": e.lived_ms}
        except NoWindow as e:
            from .analyze import CutName
            if isinstance(e, CutName):
                return {"trace": trace, _NO_WINDOW: str(e), _CUT_NAME: [e.tail, e.processes]}
            return {"trace": trace, _NO_WINDOW: str(e)}
    return one


# The key `_or_no_window` keeps, beside the sentence, the name the kernel cut
# and how many processes carry it, for a trace left out for the mask alone.
_CUT_NAME = "cut_name"


def _mask_said(no_window: list[dict[str, Any]], got: list[dict[str, Any]]) -> str:
    """What the left-out line adds for the traces left out for the mask
    alone: the app's process may be in each, under the name the kernel cut,
    which more than one process there carries. Empty when there is none.
    The set goes on without them while the rest are more than half of it,
    the one rule that stops it, and the line says so: the set is smaller
    for the mask, not for the recordings."""
    cut = {r["trace"]: r[_CUT_NAME] for r in got if _CUT_NAME in r}
    left = [e for e in no_window if e["trace"] in cut]
    if not left:
        return ""
    names = ", ".join(f"`{n}`" for n in render_mod.left_names(left))
    one = len(left) == 1
    carried = "; ".join(sorted({f"{n} processes carry `{tail}`"
                                for tail, n in (cut[e["trace"]] for e in left)}))
    return (f" {names} {'is' if one else 'are'} left out by the mask, not by what was "
            f"recorded: {carried}, the mask's last 15 characters, and the name cannot "
            f"tell which is the app's. A set stops only when half of it or more is left "
            f"out, so this one goes on without {'it' if one else 'them'}.")


def _left_said(left: dict[str, Any]) -> str:
    """What was said of one trace `_or_no_window` handed back."""
    return next(left[k] for k in _LEFT if k in left)


def _with_window(reports: list[dict[str, Any]]) -> tuple[
        list[dict[str, Any]], list[dict[str, Any]], list[dict[str, Any]],
        list[dict[str, Any]]]:
    """The reports of traces that gave a window, then the traces left out:
    those whose launch had not ended when the recording stopped (#921), those
    in which the app crashed while it started (#1123), with how long its
    process lived, and those that gave no window at all (#466), each with
    what was said of it.

    One such trace failed the whole set: one in fifteen of a macrobenchmark
    round carried the app's process under a name cut to fifteen characters,
    and the set ended in exit 2 with no report. Left out, the rest are a set.

    Only while they are more than half of it. One recording that went wrong
    is an accident of that recording; most of a set going wrong is a cause
    they share, a mask, a scenario that starts nothing, a recording too short
    for the build, and a report over the few that went through would speak
    for the set from its odd ones: the launches that ended inside a short
    recording are its fastest. With none left, the first one's sentence is
    the error, as it is for a trace given alone.
    """
    kept = [r for r in reports if not any(k in r for k in _LEFT)]
    left = [r for r in reports if any(k in r for k in _LEFT)]
    if left and not kept:
        raise NoWindow(_left_said(left[0]))
    if left and len(kept) * 2 <= len(reports):
        raise NoWindow(_too_few_said(left, kept))
    return (kept,
            [{"trace": r["trace"], "said": r[_UNFINISHED]} for r in left if _UNFINISHED in r],
            [{"trace": r["trace"], "said": r[_CRASHED], "lived_ms": r.get("lived_ms")}
             for r in left if _CRASHED in r],
            [{"trace": r["trace"], "said": r[_NO_WINDOW]} for r in left if _NO_WINDOW in r])


def _too_few_said(left: list[dict[str, Any]], kept: list[dict[str, Any]]) -> str:
    """Why a set is refused whose traces with a window are half of it or fewer."""
    n, k = len(left) + len(kept), len(kept)
    first = _left_said(left[0])
    first = first if first.endswith(".") else f"{first}."
    rest = "the one that does is" if k == 1 else f"the {k} that do are"
    give = "gives" if len(left) == 1 else "give"
    return (f"{len(left)} of the {n} traces {give} no window to read, and {rest} not "
            f"more than half of the set. A set goes on without the traces that went "
            f"wrong while the ones left are most of it: a report over fewer would speak "
            f"for recordings it did not read, and when most of a set went wrong, they "
            f"likely share a cause. The first: {first} To read the "
            f"{'one' if k == 1 else k} with a window, name {'it' if k == 1 else 'them'} alone.")


def _noise_asked(args) -> None:
    """`--splits` and `--seed` are `--noise`'s, and a set too small to split
    is refused before a trace is read rather than after all of them. A
    directory's set is counted once it is read out of the directory."""
    if not getattr(args, "noise", False):
        given = [flag for flag, value in (("--splits", getattr(args, "splits", None)),
                                          ("--seed", getattr(args, "seed", None)))
                 if value is not None]
        if given:
            raise ConfigError(f"{' and '.join(given)} only "
                              f"{'go' if len(given) > 1 else 'goes'} with --noise: they say "
                              f"how the set is split against itself")
        return
    if any(Path(t).is_dir() for t in args.traces):
        return
    if len(args.traces) < noise_mod.MIN_RUNS:
        raise ConfigError(noise_mod.too_few(len(args.traces)))


def _runs_for(report: dict[str, Any], target: float) -> str:
    """`analyze --runs-for`: about how many runs a side a comparison would
    take to settle a move of `target` ms, from the spread this set already has.

    The scenario window, then each row of main-thread or user-visible time,
    by `stats.runs_needed` with no floor, the way `compare` counts a row that
    does not hold. A count past `stats.SETTLES_UP_TO` is no round of `collect`,
    and is said as that, as `compare` says it.
    """
    from . import merge, plain, stats

    window = (report.get("window") or {}).get("values") or []
    window_reach = stats.resolves(window)
    if window_reach is None:
        return "--runs-for: too few runs to estimate a spread; at least four runs are needed."

    def estimate(runs: list[float], resolves: float | None) -> str:
        if resolves is None:
            return "too few runs with this row to estimate a spread"
        if resolves == target:
            return "target equals the measured resolution; no run count estimated"
        try:
            needed = stats.runs_needed(len(runs), len(runs), resolves, target)
        except OverflowError:  # a target so small that its ratio squared overflows
            needed = stats.SETTLES_UP_TO + 1
        if needed is None:
            return f"no more runs estimated beyond {len(runs)} a side"
        if needed > stats.SETTLES_UP_TO:
            return f"more runs will not settle it (past {stats.SETTLES_UP_TO} a side)"
        return f"about {needed} runs a side"

    lines = [f"--runs-for {target:.15g} ms (assuming the same spread; no comparison floor):",
             f"Scenario window: {estimate(window, window_reach)}."]
    main = plain.kernel_name(report)
    for detector in report.get("detectors") or []:
        for row in detector.get("rows") or []:
            if not plain.on_main(detector["id"], row, main):
                continue
            metric = merge.metric_of(row)
            spread = (row.get("spread") or {}).get(metric) or {}
            name = ", ".join(str(row.get(k, "")) for k in report_mod.identity_of(detector))
            lines.append(f"{detector['id']} / {name} ({metric}): "
                         f"{estimate(spread.get('values') or [], spread.get('resolves_ms'))}"
                         " (counting runs where this row was found).")
    return "\n".join(lines)


def _noise(args, reports: list[dict[str, Any]], cfg: Config, out_dir: Path) -> None:
    """`analyze --noise`: the set split against itself (#569), printed after
    the report and written beside it, noise.md and noise.json.

    From the repeats' own reports, which the report was merged from: no
    trace is read again. A set the report left repeats out of may be too
    small by then, and that is said; the report stands either way.
    """
    splits = args.splits or noise_mod.SPLITS
    seed = noise_mod.SEED if args.seed is None else args.seed
    if len(reports) < noise_mod.MIN_RUNS:
        print(f"[!] no noise reading: {noise_mod.too_few(len(reports))} once the "
              f"repeats named above are left out", file=sys.stderr)
        return
    print(f"[i] --noise: {len(reports)} runs split in two "
          f"{min(splits, noise_mod.possible(len(reports)))} ways, each half merged "
          f"and the two compared…", file=sys.stderr)
    block = noise_mod.read(reports, splits=splits, seed=seed,
                           temp_prefix=str(cfg.temp_prefix))
    text = noise_mod.to_markdown(block)
    print("\n" + text)
    atomic.write_all([(out_dir / "noise.md", text),
                      (out_dir / "noise.json", report_mod.to_json(block))])
    rnd = block["random"]
    recorder.note(noise={"runs": block["runs"], "splits": rnd["splits"],
                         "holds_median": (rnd["holds"] or {}).get("median"),
                         "with_any": rnd["with_any"], "in_order": block["in_order"]["holds"]})
    print(f"→ {out_dir / 'noise.md'}\n→ {out_dir / 'noise.json'}", file=sys.stderr)


def _latest_here(out_dir: Path, cfg: Config, here: Path) -> bool:
    """Whether `echolot report` with no path, run from here, reads the
    report `analyze` just wrote to `out_dir`.

    Only when it is sure: the config's own default directory, a config with
    one scenario, run from the config's directory. Anywhere else the
    overview's pointers name the report's path — `-o` elsewhere, a scenario
    `report` might not pick, a build directory the agent ran from.
    """
    if cfg.path is None or cfg.get("scenarios") is not None or cfg.whole_trace:
        return False
    home = Path(cfg.path).resolve().parent
    return (here == home
            and out_dir.resolve() == _out_dir(cfg.report_dir, cfg).resolve())


def _traces_named(args, cfg: Config, inside: dict[str, Any] | None,
                  command: str = "analyze") -> tuple[list[str], list[dict[str, Any]]]:
    """The traces `analyze` or `calibrate` reads, with each directory named
    read as the one set in it (`sets`), and what was read from each
    directory; the scenario selected on the way.

    In this order, because each step needs the one before it. A directory
    `collect` wrote says its scenarios by its names, and the one picked
    there is what the traces were recorded as, which `_pick_scenario` then
    reads like any trace's. A Macrobenchmark's directory says no scenario;
    its test is `--test`, or the one the selected scenario's gradle task
    runs. Files named are read as they are, in the order given.

    `calibrate` reads a set by the same rules as `analyze` (#1138), and took
    trace files only: its folder, the one `analyze` had just read, ended it
    with "no such trace" (#1148). It runs inside no investigation, so the
    open one's scenario is the latest it reads (`_pick_scenario`'s None).
    """
    named = [(path, sets_mod.read(path, command)) for path in args.traces]
    preferred = args.scenario or (inside or {}).get("scenario")
    picked: dict[int, sets_mod.Picked] = {}
    for i, (_, folder) in enumerate(named):
        if folder is not None and folder.shape == sets_mod.COLLECT:
            picked[i] = sets_mod.pick_scenario(folder, preferred, cfg.scenarios)
        elif folder is not None and folder.shape == sets_mod.TRACES:
            picked[i] = sets_mod.pick_whole(folder)

    def so_far() -> list[str]:
        return [t for i, (path, folder) in enumerate(named)
                for t in ([path] if folder is None else picked[i].traces if i in picked else [])]

    whole = getattr(args, "whole_trace", False)
    if whole:
        _whole_trace(cfg, args.scenario)
    else:
        _pick_scenario(cfg, args.scenario,
                       inside=None if command == "calibrate" else inside is not None,
                       project=_where(args).folder, traces=so_far())
    test = getattr(args, "test", None)
    macro = [i for i, (_, folder) in enumerate(named)
             if folder is not None and folder.shape == sets_mod.MACRO]
    if test and not macro:
        raise ConfigError(f"--test {test}: it picks a test in a Macrobenchmark's directory, "
                          f"and none was named")
    if macro:
        from . import runner
        filters = [] if whole else sets_mod.class_filters(
            runner._listed(cfg.runner, runner.GRADLE_ARGS))
        for i in macro:
            picked[i] = sets_mod.pick_test(named[i][1], test, filters, cfg.scenario_name)
    accounts = [picked[i].account for i in sorted(picked)]
    for account in accounts:
        print(f"[i] {sets_mod.said(account)}", file=sys.stderr)
    if accounts:
        recorder.note(directories=[{k: a.get(k) for k in ("shape", "read", "scenario", "test")
                                    if a.get(k) is not None} for a in accounts])
    return so_far(), accounts


def run_order(path: str) -> tuple:
    """Where a recording goes in a set before it is read: by its directory,
    then by its file name, numbers as numbers.

    The same recordings named in another order made another report: the
    header's trace, pid and window came from whichever was named first, and
    every `spread.values` list was in the order given (#581). A shell glob
    sorts by the locale, a script lists a directory in the file system's
    order, an artifact unpacks in its own. The order has to be one, and it
    has to keep its meaning: the values of `spread` are read as the run
    index. Read, a set is put in the order it was recorded in
    (`_in_recording_order`); this is the order for a set whose traces do not
    all say when, and the one ties keep.

    By directory first: every `collect` round names its repeats `_iter000`,
    `_iter001`, …, and a set merged from three rounds sorted by name first
    was read round1's first repeat, round2's, round3's, round1's second, …
    (#848). A round stays together, and the rounds go in their directories'
    order, which for the directories `collect` sets a round aside in
    (`<scenario>-<stamp>`) is the order they were recorded in; `run10`
    after `run9`.
    """
    def natural(text: str) -> list:
        return [int(t) if t.isdigit() else t for t in re.split(r"(\d+)", text)]
    return natural(str(Path(path).parent)), natural(Path(path).name)


def _in_recording_order(reports: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """The set's reports in the order their recordings began, when every one
    of them says when (`recorded_at`, from the trace's own clock snapshot);
    as they are otherwise, in `run_order`, which also orders a tie.

    The drift test reads the runs in this order as time (#848), and a set
    of which some say when and some do not has no time to give the others.
    """
    if not reports or not all(isinstance(r.get("recorded_at"), str) for r in reports):
        return reports
    return sorted(reports, key=lambda r: r["recorded_at"])


def _distinct_recordings(paths: list[str]) -> tuple[list[str], list[list[str]]]:
    """The traces with each recording once, and the paths that were one recording.

    A path given twice, a glob that overlaps another or a path given by hand,
    a symlink beside its file, a set copied under another directory: each
    read as one more repeat. Every value then occurred twice on its side, the
    `few` warning went away and the interval saw twice the agreement there
    was — 48 rows held on four recordings that, named once, held none (#565).
    The same file by its resolved path, or the same bytes by size and hash,
    is the same recording: the first path is kept, in the order given.
    A path that cannot be read is kept as it is; `analyze_trace` says why.
    """
    import hashlib

    sums: dict[str, str] = {}

    def digest(path: str) -> str:
        if path not in sums:
            h = hashlib.sha256()
            with open(path, "rb") as f:
                for block in iter(lambda: f.read(1 << 20), b""):
                    h.update(block)
            sums[path] = h.hexdigest()
        return sums[path]

    kept: list[str] = []
    groups: dict[str, list[str]] = {}
    by_size: dict[int, list[tuple[str, str]]] = {}
    for path in paths:
        try:
            real, size = str(Path(path).resolve()), os.path.getsize(path)
        except OSError:
            kept.append(path)
            continue
        same = None
        for other, other_real in by_size.get(size, []):
            try:
                if real == other_real or digest(real) == digest(other_real):
                    same = other
                    break
            except OSError:
                continue
        if same is None:
            by_size.setdefault(size, []).append((path, real))
            kept.append(path)
            groups[path] = [path]
        else:
            groups[same].append(path)
    return kept, [g for g in groups.values() if len(g) > 1]


def _cold_only(paths: list[str]) -> tuple[list[str], list[dict[str, Any]]]:
    """The traces to read, and those left out as not cold (#523).

    `collect` keeps beside each trace how its start went (#619). A trace it
    stopped the app for and found started warm all the same holds neither
    the process start nor `bindApplication`, and in a set of cold starts it
    is another measurement: one such repeat in five made `Repeat windows
    diverged 3.7x`, an anchor missing in 1 of 5, and the header's pid the
    warm run's. So it is left out, by what `collect` kept rather than by a
    guess from the trace, and named.

    Only from among others. A set that is all such traces, the ones
    `collect` set aside, given on purpose, is read as given: there is no
    cold start to read instead. A trace `collect` did not record, or one
    recorded before it kept this, is read as it always was.
    """
    from . import runner

    kept: list[str] = []
    warm: list[dict[str, Any]] = []
    for path in paths:
        rec = runner.launch_record(Path(path))
        if rec is not None and rec.get("cold") is False:
            warm.append({"trace": path, "state": rec.get("state")})
        else:
            kept.append(path)
    return (kept, warm) if kept else (paths, [])


def _one_journey(reports: list[dict[str, Any]]) -> tuple[
        list[dict[str, Any]], list[dict[str, Any]], dict[str, int] | None]:
    """The repeats to merge, those left out as having ended on another
    activity, and how many ended on each activity when none can be left out
    (#909).

    A launch ends on the activity the app drew when it was done, which is not
    always the one started: Wikipedia opens the page read last on its own when
    that was less than a day ago, and 2 of its 13 cold starts ended on
    `PageActivity` in 497 and 572 ms against 273–317 for the feed, with
    WebView's start inside. A set holding both said `Repeat windows diverged
    2.1x` and nothing of which repeats or why; a set with one of them said
    nothing at all. Those are two journeys, so the one fewer repeats took is
    left out, and named.

    Which one that is, is the set's to say: a splash that hands over to the
    main activity ends every launch on another activity than the one started,
    and that is the app's start. Where as many repeats ended on two, the one
    `collect` started is read; with no such one to go by, every repeat is,
    and the count says the medians mix two journeys.

    Where each launch ended is `am start -W`'s word, kept beside the trace by
    `collect`, and the trace's last `performCreate:` inside the window where
    it is not: a set recorded before `collect` kept it, or by a macrobenchmark.
    A repeat with neither is read: there is nothing to tell it by.
    """
    from collections import Counter

    from . import runner

    def ended(report: dict[str, Any]) -> tuple[str | None, str | None]:
        rec = runner.launch_record(Path(report["trace"])) or {}
        drawn = (runner.activity_class(rec.get("activity"))
                 or (report.get("window") or {}).get("activity"))
        return drawn, runner.activity_class(rec.get("asked"))

    seen = [ended(r) for r in reports]
    counts = Counter(a for a, _ in seen if a)
    if len(counts) < 2:
        return reports, [], None
    top = max(counts.values())
    leaders = [a for a, n in counts.items() if n == top]
    asked = {s for _, s in seen if s}
    if len(leaders) > 1:
        leaders = [a for a in leaders if a in asked]
    if len(leaders) != 1:
        return reports, [], dict(counts.most_common())
    kept: list[dict[str, Any]] = []
    left: list[dict[str, Any]] = []
    for report, (drawn, _) in zip(reports, seen, strict=True):
        if drawn is None or drawn == leaders[0]:
            kept.append(report)
            continue
        rec = runner.launch_record(Path(report["trace"])) or {}
        left.append({"trace": report["trace"], "activity": drawn,
                     "repeat": rec.get("repeat") or _repeat_of(report["trace"]),
                     "others": leaders[0]})
    return kept, left, None


def _repeat_of(trace: str) -> int | None:
    """The repeat a trace `collect` named is, from its name: `_iter000` is 1."""
    m = re.search(r"_iter(\d+)", Path(trace).name)
    return int(m.group(1)) + 1 if m else None


def _markers_against_code(rep: dict[str, Any], cfg: Config) -> None:
    """Put in the report the temporary markers the traces and the code disagree on.

    Both ways say the build is older than the code. Markers the code has
    and no trace holds (#390): `mark --apply` changes the code, and in
    launch and command modes `collect` records the build that is on the
    phone. A hunt recorded a round with no build in between, found none of
    the markers with `report --markers` and with `names`, put that down to
    the trace, and closed at medium confidence. Only when none is there:
    one on a path the scenario does not take is missing on its own, from a
    build that has the rest.

    And prefixed names the traces hold that no string in the code makes any
    more (#393): `mark --remove` took them out, and the build on the phone
    still has them, with none of the changes made since. Any one of them:
    a name in a trace was in the code of the build that recorded it. Not
    said of a checkout with no Kotlin or Java in it, a config kept outside
    the app, where every name would read as taken out.

    By name, against every prefixed name anywhere in the traces: a marker
    that ran outside the window is in the build all the same. A name the
    code puts together at run time is matched by its fixed start. A config
    that lives in memory has no checkout to read.
    """
    from .runner import MODE
    from . import mark as mark_mod

    markers = rep.get("markers") or {}
    if not cfg.path or markers.get("in_trace") is None:
        return
    root = cfg.sources
    in_trace = markers["in_trace"]
    code = mark_mod.named(root, markers.get("prefix") or cfg.temp_prefix)

    def seen(name: str) -> bool:
        fixed = code.head_of(name)
        return name in in_trace or (fixed is not None
                                    and any(t.startswith(fixed) for t in in_trace))

    unbuilt = code.planted if code.planted and not any(map(seen, code.planted)) else {}
    removed = [n for n in in_trace if not code.makes(n)] if code.files else []
    if not unbuilt and not removed:
        return
    try:
        mode = str(cfg.value(MODE))
    except ConfigError:
        mode = "launch"
    found = [] if mode == "gradle" else _installs(root, cfg)
    install = [i.line for i in found]
    # The words that say the build named is a guess, as the page says them (#1215).
    guess = {"install_guess": found[0].guess} if found and found[0].guess else {}
    # The device named to record on, which the install line names as
    # ANDROID_SERIAL: Gradle installs on every connected one otherwise (#1442).
    from .runner import named_device
    device = named_device(cfg) if install else None
    if device:
        guess["install_device"] = device
    if unbuilt:
        markers["unbuilt"] = {
            "names": sorted(unbuilt),
            "files": sorted({f for files in unbuilt.values() for f in files}),
            "mode": mode,
            "install": install,
            **guess,
        }
        # `collect` read the build on the phone before it recorded, and kept
        # what it found beside the set: a build found to carry every one of
        # them is not why the traces hold none (#536).
        from . import runner
        traces = [Path(t) for t in (rep.get("traces") or [rep.get("trace")]) if t]
        found = [runner.markers_in_build(t) for t in traces]
        if traces and all(f is not None and set(unbuilt) <= set(f) for f in found):
            markers["unbuilt"]["in_build"] = True
        recorder.note(unbuilt_markers=len(unbuilt))
    if removed:
        markers["removed"] = {"names": removed, "mode": mode, "install": install, **guess}
        recorder.note(removed_markers=len(removed))


def _warn_confirmed_changed(root: Path, cfg: Config) -> list[dict[str, Any]]:
    """Say each value a person confirmed that differs from what they confirmed.

    Only inside an open investigation, which recorded the values when it
    opened; outside one there is nothing to hold the config to. `analyze`
    calls it for a run inside one, `--hunt N`.
    """
    hunt = hunt_mod.load(root)
    if not hunt or hunt.get("status") != "open":
        return []
    changed = hunt_mod.confirmed_changed(hunt, cfg.confirmed())
    for c in changed:
        print(f"[!] {c['field']} changed since this investigation opened: a "
              f"person confirmed {c['was']!r}, and the config now says "
              f"{c['now']!r}.\n    This report measures what they did not "
              f"confirm. The value is theirs to change: ask them.",
              file=sys.stderr)
    if changed:
        recorder.note(confirmed_changed=changed)
    return changed


def _reports_of_hunt(project: Path, ident: str) -> list[Path]:
    """Every report an investigation kept, in the order it wrote them."""
    found = hunt_mod.find(project, ident)
    if found is None:
        raise ConfigError(
            f"no investigation matching '{ident}'. `echolot hunt --list` shows "
            f"every one this project has had.")
    home = hunt_mod.home(project, found)
    reports = sorted((home / "reports").glob("*.json")) if home else []
    if len(reports) < 2:
        raise ConfigError(
            f"investigation {found.get('n')} has {len(reports)} report(s) — "
            f"a comparison needs two. Each `echolot analyze` inside an open "
            f"investigation files one.")
    return reports


def _last_two_rounds(project: Path, hunt: dict | None,
                     reports: list[Path]) -> tuple[Path, Path, str]:
    """The previous round and the latest one, among the reports a hunt
    filed, and the line that says which two they are and why.

    Every `analyze` inside an open investigation files a report, and a look
    at part of a round files one too: the last two reports were round 2 and
    a single-run look at one of its traces, a side with no spread and an
    empty Holds column under a header that read as two rounds (#613). The
    rule that kept looks out went by the traces' paths and their number, and
    `collect --hunt` records every round under the same loose names: round
    3 read round 2's paths and was left out as a look, and a round of ten
    after one of eleven was a look too, so the `--set` look after it became
    a side (#908). What a report is, `analyze` now says as it files it
    (`hunt.rounds`), by the recordings' bytes and the thresholds; a report
    filed before it did is told from the report, and the line says so. With
    fewer than two rounds the last two reports are taken, and the line says
    what each is.
    """
    filed = hunt_mod.rounds(project, hunt, reports)
    rounds = [f for f in filed if f.round]

    def shown(f: hunt_mod.Filed) -> str:
        return _shown_path(f.path, project)

    if len(rounds) >= 2:
        before, after = rounds[-2], rounds[-1]
        looks = [f for f in filed if not f.round and f.path.name > before.path.name]
        said = (f"[i] compare: {shown(before)} against {shown(after)}, rounds "
                f"{before.round} and {after.round}: this investigation's last two")
        if looks:
            said += (". Left out as looks rather than rounds: "
                     + "; ".join(f"{f.path.name} ({f.why})" for f in looks))
    else:
        before, after = filed[-2], filed[-1]

        def what(f: hunt_mod.Filed) -> str:
            return f"round {f.round}" if f.round else f"a look ({f.why})"
        said = (f"[!] compare: {shown(before)} against {shown(after)}, this "
                f"investigation's last two reports: it has "
                f"{'one round' if rounds else 'no round'} so far, and these are "
                f"{what(before)} and {what(after)}. Name two reports to compare another pair")
    # From the older side on: what decided the pair.
    span = [f for f in filed if f.path.name >= before.path.name]
    unmarked = [f.path.name for f in span if not f.marked]
    if unmarked:
        one = len(unmarked) == 1
        who = ("These reports carry" if len(unmarked) == len(span)
               else f"{', '.join(unmarked)} {'carries' if one else 'carry'}")
        said += (f". {who} no mark of round or look (filed before `analyze` wrote "
                 f"one), so {'it was' if one else 'each was'} told from the report "
                 f"itself: a look when it ran with --set or --defaults, or when its "
                 f"first recording's window opened at the same moment, in the same "
                 f"process, as an earlier round's. A look at part of a round that "
                 f"leaves that round's first recording out passes for a round: name "
                 f"two reports if one of these is that")
    return before.path, after.path, said + "."


def _filed_as(project: Path, kept: Path) -> str:
    """What `analyze` just filed is to the investigation: its next round,
    or a look that a bare `compare` leaves out, and why."""
    filed = hunt_mod.rounds(project, hunt_mod.load(project))
    this = next((f for f in filed if f.path.name == kept.name), None)
    if this is None:
        return "filed"
    if this.why:
        return (f"filed as a look, not a round: {this.why}. `echolot compare` "
                f"with no arguments leaves it out; name it to compare it")
    previous = next((f for f in filed if f.round == (this.round or 0) - 1), None)
    if previous is None:
        return (f"filed as round {this.round}: the next round is compared "
                f"with it")
    return (f"filed as round {this.round}: `echolot compare` with no arguments "
            f"holds it against round {previous.round} ({previous.path.name})")


def _compiled_since(project: Path, kept: Path, package: object) -> str | None:
    """Where the round just filed ran the app compiled otherwise than the
    round before it, as `compare` tells two states apart
    (`compare.compiled_apart`): an install between them compiled it anew.
    The words say both, and the command that puts the earlier one back
    where there is one (`compare.compile_back`). None where they agree,
    where either does not say, or where this is no round after another."""
    from . import compare as compare_mod

    filed = hunt_mod.rounds(project, hunt_mod.load(project))
    this = next((f for f in filed if f.path.name == kept.name and f.round), None)
    previous = next((f for f in filed if this and f.round == this.round - 1), None)
    if previous is None:
        return None
    try:
        before, after = (json.loads(f.path.read_text(encoding="utf-8")) for f in (previous, this))
    except (OSError, ValueError):
        return None
    if not isinstance(before, dict) or not isinstance(after, dict):
        return None
    apart = compare_mod.compiled_apart(before, after)
    if apart is None:
        return None
    was, now = apart
    back = compare_mod.compile_back((before.get("environment") or {}).get("compile"),
                                    str(package) if package else None)
    how = (f"Put it back with `{back}` and record round {this.round} again" if back else
           f"Install the build the way round {previous.round}'s was installed and record round {this.round} again")
    return (f"round {this.round} ran the app compiled {now}, and round {previous.round} {was}: an install "
            f"compiles the app anew, and a row can move for that alone. {how}, or say it in the answer")


def _same_scenario(before: dict, after: dict, before_path: Path, after_path: Path) -> None:
    """Refuse two reports of different scenarios.

    A cold start against a feed scroll moves every row, and none of it means
    anything. A report written before reports named their scenario says
    nothing either way, and is taken as it is.
    """
    a, b = before.get("scenario"), after.get("scenario")
    if a and b and a != b:
        raise ConfigError(
            f"these reports measured two scenarios: {before_path} is `{a}`, "
            f"{after_path} is `{b}`. A comparison holds one scenario's runs "
            f"against its own; `--scenario` picks which latest report to use")


def _same_device_kind(before: dict, after: dict, before_path: Path, after_path: Path) -> None:
    """Refuse an emulator's report against a phone's (#1390).

    The way two scenarios are refused: every row moves, by how much faster
    or slower the host is than the phone, and none of it is the change being
    looked for. A report that does not say where it was recorded, as one
    from before `collect` kept it, says nothing either way.
    """
    a, b = compare_mod.emulator(before), compare_mod.emulator(after)
    if a is None or b is None or a == b:
        return
    on = {True: "an emulator", False: "a phone"}
    raise ConfigError(
        f"these two reports were not recorded alike: {before_path} was recorded on {on[a]}, "
        f"{after_path} on {on[b]}. An emulator's timings are the host's, not a phone's, so every "
        f"row would move by the difference between the two machines. Record both on the same "
        f"device")


def _same_recomposition(before: dict, after: dict, before_path: Path, after_path: Path) -> None:
    """Refuse a round recorded with recomposition tracing against one without (#1386).

    The way an emulator's report is refused against a phone's: on an
    SM-A515F it took main-thread time over a 50 s scenario from 20.5 s to
    32 s and drew 308 frames of 749, and every row would move for that alone.
    A notice beside the table, as for composable names, is too little for a
    change that size. Two rounds with it compare, for what recomposed; a
    report from before the key says nothing either way.
    """
    a, b = compare_mod.recomposing(before), compare_mod.recomposing(after)
    if a is None or b is None or a == b:
        return
    # The first side named carries the name of the thing, whichever it is.
    on = {True: "with it", False: "without it"}
    first = "with recomposition tracing" if a else "without recomposition tracing"
    raise ConfigError(
        f"these two reports were not recorded alike: {before_path} was recorded {first}, "
        f"{after_path} {on[b]}. Recomposition tracing slows composition several times over, "
        f"so every row would move for that alone. Record both rounds the same way: "
        f"`runner.recomposition_tracing` is for finding what recomposed, and a timing round "
        f"goes without it")


def _same_window(before: dict, after: dict, before_path: Path, after_path: Path) -> None:
    """Refuse two reports whose windows were not defined the same way.

    The way two scenarios are refused, and for the same reason: every row
    moves, and none of it is the change being looked for. Nothing else would
    say so. A launch that closed at its end and one that ran on to
    `reportFullyDrawn` carry the same scenario name, and so do a window cut
    by anchors and the launch window the config was changed to; the config's
    hash only warns. A report written before windows said how they were
    defined was cut by anchors.
    """
    apart = launch_mod.differ(before, after)
    if apart and launch_mod.WHOLE in (launch_mod.definition(before),
                                      launch_mod.definition(after)):
        # The whole trace against a scenario's window (#519): one side is
        # about everything the app did while its recording ran.
        raise ConfigError(
            f"these two reports cannot be compared: {apart} ({before_path} "
            f"against {after_path}). To compare them, analyze both sets the "
            f"same way: both with `--whole-trace`, or both with the "
            f"scenario's window")
    if apart and (launch_mod.mixed(before) or launch_mod.mixed(after)):
        # Repeats of one set that did not agree (#1279): one config cut them
        # all, and it is the app that did not call the same way every time.
        raise ConfigError(
            f"these two reports cannot be compared: {apart} ({before_path} "
            f"against {after_path}). A launch window runs on to "
            f"`reportFullyDrawn` where the app calls it, so a set where it "
            f"called it in some repeats and not in others measured two "
            f"windows. To compare them, find the repeat with no call (its "
            f"report's window line says so) and record the set again, or "
            f"name `start` and `end` in the scenario to cut both sides the "
            f"same way")
    if apart:
        raise ConfigError(
            f"these two reports cannot be compared: {apart} ({before_path} "
            f"against {after_path}). To compare them, analyze both sets of "
            f"traces with one config. A launch window runs on to "
            f"`reportFullyDrawn` where the app calls it: if a change added "
            f"or removed that call, name `start` and `end` in the scenario "
            f"to cut both sides the same way")


def _scenario_of(path: Path) -> str | None:
    """The scenario a report says it measured, or None when it says none or
    does not read: `_load_report` says why when it is read for real."""
    try:
        found = json.loads(path.read_text(encoding="utf-8")).get("scenario")
    except (OSError, ValueError, AttributeError):
        return None
    return found if isinstance(found, str) else None


def _compare_pair(args, project: Path) -> tuple[Path, Path]:
    """Which two reports, from what the caller gave.

    The bare form is the one an agent uses inside the loop: it changed
    something, re-recorded, and wants to know what that did. Naming two paths
    is the form CI uses, where nothing is "open".
    """
    paths = [Path(p) for p in (args.paths or [])]
    if len(paths) > 2:
        raise ConfigError("compare takes at most two reports")
    if len(paths) == 2:
        return paths[0], paths[1]

    # Where `analyze` writes by default, whatever `-o` says: `-o` is where the
    # comparison goes, and reading the newer side from it compared against
    # whatever report.json sat there, or against nothing. With scenarios, the
    # named report's own scenario says whose latest report that is, unless
    # `--scenario` said it first.
    if len(paths) == 1 and args.cfg is not None and not args.scenario:
        named = _scenario_of(paths[0])
        if named in args.cfg.scenarios:
            args.cfg.select(named)
    latest = _out_dir(args.cfg.report_dir, args.cfg) / "report.json" if args.cfg else \
        Path(".echolot/out/report.json")
    if len(paths) == 1:
        # One path is "against what I just measured": the named report is the
        # older side, because that is the direction of every question asked
        # here — what did the change do.
        return paths[0], latest

    if args.hunt:
        reports = _reports_of_hunt(project, str(args.hunt))
        return reports[0], reports[-1]

    open_hunt = hunt_mod.load(project)
    if open_hunt and open_hunt.get("status") == "open":
        reports = _reports_of_hunt(project, str(open_hunt.get("n")))
        before, after, said = _last_two_rounds(project, open_hunt, reports)
        print(said, file=sys.stderr)
        return before, after

    raise ConfigError(
        "nothing to compare. Name two reports, or `--hunt <n>` for an "
        "investigation's first against its last. With an investigation open, "
        "`echolot compare` on its own takes its previous round against the "
        "latest.")


def _load_report(path: Path) -> dict:
    """A Marker Report, or a sentence saying what the file is instead.

    `compare` and `report` both read through here, so every sentence is
    worded for both: neither command is always comparing.
    """
    if not path.exists():
        raise ConfigError(f"report not found: {path}")
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as e:
        raise ConfigError(f"{path}: not valid JSON ({e})") from e
    except UnicodeDecodeError as e:
        # A trace handed over where its report belongs.
        raise ConfigError(
            f"{path}: not a Marker Report — it is not text. Give a report.json "
            f"written by `echolot analyze`.") from e
    except OSError as e:
        raise ConfigError(f"{path}: cannot be read: {e.strerror or e}") from e
    if not isinstance(data, dict):
        raise ConfigError(
            f"{path}: not a Marker Report — JSON {type(data).__name__}, not an "
            f"object. Give a report.json written by `echolot analyze`.")
    if data.get("kind") == "comparison":
        raise ConfigError(
            f"{path} is a comparison, not a Marker Report: give a report.json "
            f"written by `echolot analyze`.")
    if "detectors" not in data:
        raise ConfigError(f"{path}: not a Marker Report — no `detectors` section")
    got = files.check_report(data)
    if isinstance(got, files.Refusal) and got.stale:
        raise ConfigError(
            f"{path}: does not read as a Marker Report — {got.why}: run `echolot analyze` "
            f"again to write it anew.")
    if isinstance(got, files.Refusal):
        raise ConfigError(
            f"{path}: does not read as a Marker Report — {got.why}. It was edited by "
            f"hand or written by another tool: run `echolot analyze` again to write it anew.")
    return dict(got)


def _resolved_config(args) -> None:
    """`-c` set to the config `main` resolved: the one named, else the
    nearest `echolot.yml` from here up to the top of the checkout, else, in
    a linked worktree, the main checkout's, with `--root` the worktree unless
    it is given.

    The agent runs `analyze` inside a macrobenchmark's output directory, and
    `compare` and `report` from the same place; from there, or from `app/`,
    they read the project's config and the project's reports. With none
    found, `-c` stays as typed, for the error to name it the way it was given.
    """
    found = _where(args)
    if found.found == "above":
        print(f"[i] config: {found.config}, the nearest up the tree", file=sys.stderr)
        args.config = str(found.config)
    elif found.lent:
        print(f"[i] config: {_lent_config(found)}", file=sys.stderr)
        args.config = str(found.config)
        if hasattr(args, "root") and args.root is None:
            args.root = str(found.root)


def _lent_config(found: project_mod.Project) -> str:
    """The main checkout's config, read in a linked worktree, and why."""
    return f"{found.config} (the main checkout's; this is a linked worktree)"


def cmd_compare(args) -> int:
    """The delta between two Marker Reports."""
    from .pages import compare_page
    _resolved_config(args)
    unloaded = None
    try:
        args.cfg = None
        try:
            args.cfg = Config.load(args.config, args.local)
        except ConfigError as e:
            # Not a reason to stop: the comparison prints all the same. It is
            # a reason to say why nothing is written, which "no config found"
            # did not, for a config that was there.
            unloaded = e
        project = _where(args).folder
        # A scenario named here is the config's to have, and one it lacks
        # stops the comparison: it would compare whatever was there.
        if args.cfg is not None and args.scenario:
            args.cfg.select(args.scenario)

        before_path, after_path = _compare_pair(args, project)
        before, after = _load_report(before_path), _load_report(after_path)
        # The whole trace is a scenario of its own name, `whole-trace`, and
        # what sets it apart from a scenario's report is its window: that is
        # said first, with how to make the two alike (#519).
        if launch_mod.WHOLE in (launch_mod.definition(before), launch_mod.definition(after)):
            _same_window(before, after, before_path, after_path)
        _same_scenario(before, after, before_path, after_path)
        _same_window(before, after, before_path, after_path)
        _same_device_kind(before, after, before_path, after_path)
        _same_recomposition(before, after, before_path, after_path)
        # The comparison goes beside the scenario's own report.
        scenario = before.get("scenario") or after.get("scenario")
        if args.cfg is not None and not args.scenario and scenario in args.cfg.scenarios:
            args.cfg.select(scenario)
        # The same fallback `analyze`, `names`, `mark` and `reflect` use: a
        # config without the key, or none, still has markers planted under
        # the default prefix.
        prefix = args.cfg.temp_prefix if args.cfg else DEFAULT_PREFIX
        cmp = compare_mod.build(
            before, after,
            before_path=str(before_path), after_path=str(after_path),
            floor_ms=args.floor_ms, floor_ratio=args.floor_pct / 100.0,
            temp_prefix=str(prefix))
    except ConfigError as e:
        print(f"error: {e}", file=sys.stderr)
        recorder.failed(str(e))
        return 2

    s = cmp["summary"]
    recorder.note(comparable=cmp["comparable"], moved=s["moved"],
                  appeared=s["appeared"], vanished=s["vanished"],
                  only_after=s["only_after"], only_before=s["only_before"],
                  warnings=[w["id"] for w in cmp["warnings"]])

    text = compare_mod.to_markdown(cmp)

    # Next to the report it is about, by the same rule: a relative path is
    # taken from the config's directory, so running this from wherever the
    # traces are does not scatter output across build directories. With no
    # config, an -o given is taken from the working directory: it used to be
    # accepted and ignored, and a CI script comparing two downloaded reports
    # got nothing on disk.
    out_dir = None
    # Two reports named by hand are about those two, and the scenario's
    # comparison is the page's: only `-o` writes theirs to disk.
    mine = _not_the_latest(both_named=len(args.paths or []) == 2)
    if args.out is not None:
        out_dir = _out_dir(args.out, args.cfg) if args.cfg is not None else Path(args.out)
    elif args.cfg is not None and mine is None:
        out_dir = _out_dir(args.cfg.report_dir, args.cfg)
    # The same comparison for a person: `--plain` prints it in place of the
    # table, `--html` writes it as a page beside the comparison, and either
    # keeps the reading in comparison.json under `plain`. A page that already
    # stands there is written again from this comparison, flag or no flag:
    # left as it was, the page of the comparison before would read as this
    # one's. Without the flags, and with no page there, nothing of this is
    # computed or written.
    page = out_dir / "comparison.html" if out_dir is not None else None
    again = page is not None and not args.html and page.is_file()
    reading = None
    if args.plain or args.html or again:
        try:
            reading = moves_mod.annotate(cmp, before, after)["plain"]
        except Exception as e:  # a sentence is never worth a comparison that failed
            cmp.pop("plain", None)
            print(f"[!] the plain reading could not be worked out, so the table is all there is: "
                  f"{type(e).__name__}: {e}", file=sys.stderr)
    # `--names`: the names on one side only, every one, in place of the rest.
    if getattr(args, "names", False):
        print(compare_mod.names_view(cmp))
    else:
        print(moves_mod.render(reading) if args.plain and reading is not None else text)

    if out_dir is not None:
        out_dir.mkdir(parents=True, exist_ok=True)
        atomic.write_all([(out_dir / "comparison.md", text),
                          (out_dir / "comparison.json", report_mod.to_json(cmp))])
        print(f"\n\u2192 {out_dir/'comparison.md'}\n\u2192 {out_dir/'comparison.json'}",
              file=sys.stderr)
        if reading is not None and (args.html or again):
            atomic.write_text(page, compare_page.render(cmp))
            print(f"\u2192 {page}  (" + ("the same comparison as a page: open it in a browser" if args.html else
                                         "it stood there from an earlier comparison: written again from this one")
                  + ")", file=sys.stderr)
    elif args.cfg is not None and mine is not None:
        print(f"\n[i] {mine}, so nothing was written over the scenario's comparison.* — "
              f"the comparison above is the whole output; -o <folder> writes it to disk",
              file=sys.stderr)
    elif unloaded is not None and Path(args.config).exists():
        print(f"\n[!] {args.config} does not load, so nothing was written to "
              f"disk — the comparison above is the whole output: {unloaded}",
              file=sys.stderr)
    else:
        print("\n[i] no config found, so nothing was written to disk — "
              "the comparison above is the whole output", file=sys.stderr)
    if args.html and out_dir is None:
        print("[i] the page --html asks for was not written either: it goes beside comparison.json, "
              "in a folder -o names", file=sys.stderr)
    return 0


def _say_cut(tp, trace: str) -> None:
    """The warning `probe` and `names` print over a recording that lost its
    tail. Both still read it — they are where a reader looks to see what a
    file holds — while `analyze` and `calibrate` refuse it (see TraceSession)."""
    if tp.cut:
        print(f"[!] {Path(trace).name}: {tp.cut}. What it held at its end is "
              f"missing below — in a launch recording, the process list (names "
              f"cut to fifteen characters are what is left) and the last "
              f"frames.", file=sys.stderr)


def _say_no_sources(rep: dict, cfg: Config) -> None:
    """A line on stderr and in the report when the checkout holds no
    sources while the report has code to place or composables to tell apart.

    Without it a config kept outside the checkout left every row unplaced
    and `composables` silent, as if nothing had been found there (#499).
    """
    wanted = sum(1 for d in rep.get("detectors") or [] for r in d.get("rows") or []
                 if place_mod.wants_place(r))
    calls = ((rep.get("environment") or {}).get("compose_names") or {}).get("calls") or 0
    if not wanted and not calls:
        return
    root = cfg.sources
    from .domains import source_files
    if root.is_dir() and next(iter(source_files(root)), None) is not None:
        return
    rep["no_sources"] = {"root": str(root), "rows": wanted, "composable_calls": calls}
    what = []
    if wanted:
        what.append(f"{wanted} row{'s' if wanted != 1 else ''} name code and none was placed")
    if calls:
        what.append(f"{calls} composable calls were recorded and none was told apart as the project's own")
    print(f"[!] No Kotlin or Java sources under {root}: {'; '.join(what)}. Name the "
          f"checkout with `analyze --root` or `project.root` in echolot.yml.", file=sys.stderr)


# When the part of a block that fell outside the window is worth saying.
#
# The rule is a comparison rather than a threshold: warn once more of the
# block happened before the window than inside it, which is the point where
# the number in the report is at most half the truth. Nothing to calibrate and
# nothing that changes with the length of the scenario — a share of the window
# would let 300 ms of hidden stall pass unmentioned on a twelve-second
# recording and shout about 2 ms on a twenty-millisecond one.
#
# The floor underneath it is `compare.FLOOR_MS`, the smallest movement this
# tool already refuses to call a finding.


# Inventory sections. Each holds the shapes the runtime and the platform
# actually write for its kind of slice, matched against the slice NAME only.
# The job is to show what the detector masks MISS, and a section is only as
# useful as it is narrow: "Missed by the masks" asks to widen a mask for each
# family it lists, and a family that is no GC, lock or binder slice sends that
# advice the wrong way.
#
# Substrings were tried first and caught the wrong things every time: `alloc`
# took graphics buffer work, `collect` took ProfileSaver, `lock` took `LZ4
# decompress block`. The substrings that replaced them were no better on a
# real app (#518): `collection` took `JIT compiling … kotlinx.collections…`
# and `AccessibilityNodeInfo$CollectionItemInfo`, `monitor` an app marker
# `startup_health_monitor`, `locked` `Choreographer#scheduleVsyncLocked`, and
# `ipc` `Lretrofit2/SkipCallbackExecutorImpl;`. On a scroll trace all nine
# rows of "Missed by the masks" were JIT compilations of Compose methods. So
# a section names whole words and known shapes, and the first that matches
# claims the family: `waitWhileAllocatingLocked` is waiting on the collector,
# and goes under garbage collection before locks can see its `Locked`.
BUCKETS = (
    ("Garbage collection", (
        r"\bGC\b",                       # young concurrent copying GC, … GC
        r"(?i:\bgarbage collect)",
        r"^waitWhileAllocating",         # an allocation stalled on the collector
        r"^WaitForGcToComplete",
        r"(?i:\bconcurrent copying\b)",
    )),
    ("Locks and waiting", (
        r"^Lock contention on ",
        r"^monitor contention with owner ",
        r"(?i:\bcontention\b)",
        r"(?i:\bfutex)",                 # futex_wait, futex wait
        r"(?i:\bmutex\b)",
    )),
    ("Binder / IPC", (
        r"^binder (transaction|reply|async)",
        r"^[AH]IDL::",                   # the generated stubs' own sections
    )),
)

# Families no section takes, whatever their name holds: they are never the
# runtime's GC, lock or binder slices. ART names the method it compiles and
# the class it initialises, so `JIT compiling …Collection…` and
# `Lkotlin/collections/CollectionsKt;` carry any word their code does, and a
# marker the agent placed is named after the code it measures.
# The agent's own markers are left out by their prefix, in `_bucket`.
NEVER_BUCKETED = re.compile(r"^(JIT compiling |L[\w/$#]+;$)")
# A lock of the runtime's own: `Lock contention on ClassLinker classes lock`,
# `… thread list lock`, `… InternTable lock`. They are locks, and listed with
# them, but `monitor_contention` leaves them out on purpose: no application
# code is behind them (see its header). Widening its mask is not the move,
# so they are not missed by it.
RUNTIME_LOCK = re.compile(r"^Lock contention on (?!a monitor lock)")
_BUCKET_RE = tuple((title, re.compile("|".join(f"(?:{k})" for k in shapes)))
                   for title, shapes in BUCKETS)


def _name_coverage(tp, upid: int, masks):
    """Slice name → (who will see it, who excluded it on purpose).

    The distinction matters: a name dropped by `skip_glob` is a decision, not a
    miss. Lumping them together means calling people to fix what is not broken.
    SQLite evaluates the GLOB itself, so the answer is exact rather than
    something that merely resembles GLOB; and a mask written as a slice's
    name matches that name, as the detectors read it (#1012).
    """
    positive: dict[str, set[str]] = defaultdict(set)
    negative: dict[str, set[str]] = defaultdict(set)
    for det, kind, glob in masks:
        column = "t.name" if kind == "thread" else "s.name"
        rows = tp.query(f"""
            SELECT DISTINCT s.name AS name
            FROM slice s
            JOIN thread_track tt ON s.track_id = tt.id
            JOIN thread t        ON tt.utid = t.utid
            WHERE t.upid = {upid} AND {names_mod.matches_sql(column, glob)}
        """)
        bucket = negative if kind == "skip" else positive
        bucket[det].update(r["name"] for r in rows)

    covered: dict[str, set[str]] = defaultdict(set)
    skipped: dict[str, set[str]] = defaultdict(set)
    for det, names in positive.items():
        dropped = negative.get(det, set())
        for name in names - dropped:
            covered[name].add(det)
        for name in names & dropped:
            skipped[name].add(det)
    return covered, skipped


def cmd_names(args) -> int:
    """The inventory of slice names in a trace and what the detectors see.

    Answers the one question that cannot be settled by reading SQL: how ART on
    THIS device names GC, locks and binder — and whether the detector masks
    land on those names.
    """
    from .analyze import ASYNC_THREAD, ASYNC_TRACK, _detector_masks, _resolve_process
    from .tp import TraceSession
    _resolved_config(args)
    overrides, tp_bin, prefix, process, source, off = _names_setup(args)
    try:
        session = TraceSession(args.trace, tp_bin, cut_ok=True)
    except ConfigError as e:
        print(f"error: {e}", file=sys.stderr)
        return 2

    with session as tp:
        _say_cut(tp, args.trace)
        try:
            procs = _resolve_process(tp, process, args.trace, source=source, flag=True)
        except ConfigError as e:
            print(f"error: {e}", file=sys.stderr)
            return 2
        upid = procs[0]["upid"]
        if not args.json:
            print(f"Process: `{procs[0]['name']}` (pid {procs[0]['pid']})\n")

        rows = tp.query(f"""
            SELECT s.name AS name, t.name AS thread, COUNT(*) AS n,
                   SUM(MAX(s.dur, 0)) AS total_ns
            FROM slice s
            JOIN thread_track tt ON s.track_id = tt.id
            JOIN thread t        ON tt.utid = t.utid
            WHERE t.upid = {upid}
            GROUP BY s.name, t.name
        """)
        # The process's own async sections, under a thread name that says
        # there is none. They are listed with the rest because the question
        # this command answers — "what is this slice called here" — is the
        # one an anchor is chosen by, and the app's markers are usually
        # async. The masks below do not apply to them: no detector reads a
        # section that belongs to no thread, and the dash in the mask column
        # is exact for once.
        async_rows = tp.query(f"""
            SELECT s.name AS name, '{ASYNC_THREAD}' AS thread, COUNT(*) AS n,
                   SUM(MAX(s.dur, 0)) AS total_ns
            FROM slice s
            JOIN process_track pt ON s.track_id = pt.id
            WHERE pt.upid = {upid} AND pt.type = '{ASYNC_TRACK}'
            GROUP BY s.name
        """)
        rows += async_rows
        if not rows:
            if args.json:
                _names_json(args, procs[0], [], [], [])
            else:
                print("_this process has no slices in the trace_")
            return 0

        covered, skipped = _name_coverage(tp, upid, _detector_masks(overrides, off))
        families = group_families(rows, covered, skipped, keep=prefix)

    # A filter over the family name, because that is what the reader was
    # doing with grep — over a table whose cells had been cut to fit a
    # terminal, so the grep missed what the cut had taken. On a real hunt the
    # subagent set COLUMNS=300 by hand, which never was the reason.
    pattern = None
    if args.grep:
        try:
            pattern = re.compile(args.grep, re.IGNORECASE)
        except re.error as e:
            print(f"error: --grep {args.grep!r} is not a regular expression: {e}",
                  file=sys.stderr)
            return 2
    # Cells are cut to fit a terminal, and only a terminal: a pipe or an
    # agent gets the whole name, and so does `--wide` on a screen.
    wide = args.wide or args.json or not sys.stdout.isatty()
    # The floor is for an inventory. With --grep the question is whether a
    # name is there at all, and a 0-ms anchor slice hid below it (#515).
    floor_ms = args.min_ms if args.min_ms is not None else (0.0 if pattern is not None else 1.0)
    sections, missed = _name_sections(families, floor_ms * 1e6, pattern, prefix)
    if args.json:
        _names_json(args, procs[0], async_rows, sections, missed)
    else:
        _names_text(args, async_rows, pattern, len(families), sections, missed, wide)
    return 0


def _names_setup(args) -> tuple[dict, Any, str, str, str, set[str]]:
    """The masks' overrides, the binary, the markers' prefix, the process
    `names` reads and what named it, and the detectors turned off: from the
    config when one is named and there."""

    overrides, tp_bin, off = {}, args.tp_binary, set()
    process = args.process
    source = "--process" if process is not None else "default"
    # The markers this project plants. Their numbers were chosen to tell two
    # things apart, so they are the one kind of name `family` must not fold —
    # see there.
    prefix = DEFAULT_PREFIX
    if args.config and Path(args.config).exists():
        try:
            cfg_names = Config.load(args.config, getattr(args, "local", None))
            overrides = cfg_names.detector_overrides
            off = cfg_names.disabled_detectors
            tp_bin = _tp_binary(args, cfg_names)
            prefix = cfg_names.temp_prefix
            if process is None:
                process = _names_process(args.config, cfg_names)
                if process is not None:
                    source = "project.process"
        except ConfigError as e:
            print(f"config ignored: {e}", file=sys.stderr)
    return overrides, tp_bin, prefix, "*" if process is None else process, source, off


def _names_process(path: str, cfg: Config) -> str | None:
    """The config's process, said aloud, or None when it names none.

    Without --process the fattest process wins, and on a real device that is
    surfaceflinger, not the app. When the config is right there, its process
    is the obvious default.
    """
    try:
        process = cfg.process
    except ConfigError:
        return None
    print(f"[i] --process taken from {path}: {process}", file=sys.stderr)
    return process


def _name_sections(families: dict, floor_ns: float, pattern,
                   prefix: str | None = None) -> tuple[list, list]:
    """The families in BUCKETS' sections, then "Everything else"; and the
    ones a bucket holds that no mask sees, the biggest first. `prefix` is the
    agent's markers', which no section takes."""
    assigned: set[str] = set()
    sections: list[tuple[str, list[tuple[str, dict]]]] = []
    missed: list[tuple[str, str, dict]] = []
    for title, shapes in _BUCKET_RE:
        picked = _bucket(families, shapes, assigned, floor_ns, pattern, prefix)
        if not picked:
            continue
        picked.sort(key=lambda x: -x[1]["ns"])
        sections.append((title, picked))
        # Something excluded on purpose (skip_glob) is not a miss.
        missed += [(title, f, d) for f, d in picked
                   if not d["dets"] and not d["skips"] and not RUNTIME_LOCK.match(f)]

    rest = [(f, d) for f, d in families.items()
            if f not in assigned and d["ns"] >= floor_ns
            and (pattern is None or pattern.search(f))]
    if rest:
        rest.sort(key=lambda x: -x[1]["ns"])
        sections.append(("Everything else", rest))
    missed.sort(key=lambda x: -x[2]["ns"])
    return sections, missed


def _bucket(families: dict, shapes, assigned: set[str], floor_ns: float,
            pattern, prefix: str | None = None) -> list[tuple[str, dict]]:
    """The families one section takes, marked as taken, and of them the ones it shows."""
    from .analyze import ASYNC_THREAD
    picked = []
    for fam, data in families.items():
        # The section is decided by the slice NAME and nothing else.
        # Thread names used to go through the same sieve — and then
        # `merge`, `wait` and `releaseBuffer` drifted into "Binder /
        # IPC" merely because they ran on `binder:*` threads, while
        # `Thread::Init` landed under garbage collection because one of
        # its threads happened to be HeapTaskDaemon. A thread says
        # WHERE code ran, not what it did.
        if (fam in assigned or not shapes.search(fam) or NEVER_BUCKETED.match(fam)
                or (prefix and fam.startswith(prefix))):
            continue
        # A section on no thread is read by no detector, so no mask can reach
        # it, and listed among GC, locks and binder it landed in "Missed by
        # the masks" under advice to widen one. It goes to "Everything else".
        if data["threads"] == {ASYNC_THREAD}:
            continue
        assigned.add(fam)
        if data["ns"] >= floor_ns and (pattern is None or pattern.search(fam)):
            picked.append((fam, data))
    return picked


def _names_json(args, proc: dict, async_rows: list, sections: list, missed: list) -> None:
    def family_json(fam: str, d: dict) -> dict:
        return {"family": fam, "n": d["n"], "total_ms": round(d["ns"] / 1e6, 1),
                "threads": sorted(d["threads"]), "detectors": sorted(d["dets"]),
                "excluded": sorted(d["skips"])}
    # Every family unless --top says otherwise: the json is the inventory a
    # script reads, and cut at the table's 15 it needed `--top 1310` (#515).
    top = args.top
    print(json.dumps({
        "process": proc["name"], "pid": proc["pid"],
        "async_sections": sum(r["n"] for r in async_rows),
        "grep": args.grep,
        "sections": [{"title": title, "shown": len(items[:top]), "total": len(items),
                      "families": [family_json(f, d) for f, d in items[:top]]}
                     for title, items in sections],
        "missed": [{"section": title, **family_json(f, d)}
                   for title, f, d in missed[:top]],
    }, ensure_ascii=False, indent=2))


def _names_text(args, async_rows: list, pattern, families: int, sections: list,
                missed: list, wide: bool) -> None:
    from .analyze import ASYNC_THREAD, _detector_masks
    top = args.top or 15
    if async_rows:
        print(f"{sum(r['n'] for r in async_rows)} async section(s) on "
              f"{len(async_rows)} name(s), shown as thread `{ASYNC_THREAD}`: "
              f"an anchor may name them and this inventory lists them; "
              f"the detectors read thread slices and never see them.\n")
    by_name = sorted({det for det, kind, _ in _detector_masks() if kind == "name"})
    print(
        "The 'mask' column covers only the detectors that search by slice "
        f"NAME: {', '.join(f'`{d}`' for d in by_name)}. Every other detector "
        "is structural, names mean nothing to it, and a dash here does not "
        "mean nobody will find the slice."
    )
    if pattern is not None:
        shown = sum(len(items) for _, items in sections)
        print(f"\n_Only families matching `{args.grep}`: {shown} of {families}._")
    for title, items in sections:
        print(f"\n## {title}\n")
        _families_table(items[:top], wide=wide)
        _note_dropped(len(items), top)

    print("\n## Missed by the masks\n")
    if not missed:
        print("_Everything resembling GC, locks or binder is covered._"
              if pattern is None else "_Nothing matching is missed by a mask._")
        return
    print("These families sit in sections the detectors are "
          "responsible for, yet no mask sees them. If there is a real "
          "problem among them, widen the mask in `echolot.yml`.\n")
    table.show([
        {"section": title, "family": fam if wide else _clip(fam), "N": d["n"],
         "total, ms": f"{d['ns']/1e6:.1f}"}
        for title, fam, d in missed[:top]
    ])
    _note_dropped(len(missed), top)


def group_families(rows, covered, skipped, keep: str | None = None) -> dict:
    """Slice-name rows into families, with the planted markers left alone.

    Pure, so the one rule that matters here can be pinned without a trace:
    a name the agent wrote keeps its digits, and everything else folds.
    """
    families: dict[str, dict] = {}
    for r in rows:
        fam = families.setdefault(names_mod.across_builds(r["name"], keep=keep), {
            "n": 0, "ns": 0, "threads": set(), "dets": set(), "skips": set(),
        })
        fam["n"] += r["n"]
        fam["ns"] += r["total_ns"] or 0
        fam["threads"].add(r["thread"])
        fam["dets"].update(covered.get(r["name"], set()))
        fam["skips"].update(skipped.get(r["name"], set()))
    return families


def _note_dropped(total: int, shown: int) -> None:
    """A truncated list is announced out loud.

    A silently cut table reads as "this is all there is", and the agent
    considers the section closed.
    """
    if total > shown:
        print(f"\n_Showing {shown} of {total}; the rest are shorter. "
              f"Full list: `--top {total}`._")


def _families_table(items, wide: bool = False) -> None:
    """`wide` keeps every cell whole — for a pipe, an agent, or on request."""
    rows = []
    for fam, data in items:
        threads = sorted(data["threads"])
        # Five names at most even whole: 58 in one cell was no column (#515).
        keep = 5 if wide else 2
        shown = ", ".join(threads[:keep]) \
            + (f" +{len(threads) - keep} more" if len(threads) > keep else "")
        marks = sorted(data["dets"])
        marks += [f"{d} (excluded)" for d in sorted(data["skips"])]
        rows.append({
            "family": fam if wide else _clip(fam),
            "N": data["n"],
            "total, ms": f"{data['ns']/1e6:.1f}",
            "threads": shown if wide else _clip(shown, 34),
            "mask": ", ".join(marks) or "—",
        })
    table.show(rows)


def _clip(text: str, width: int = 58) -> str:
    return text if len(text) <= width else text[:width - 1] + "…"


def _hunt_config(project: Path, config: str) -> Config | None:
    """The config an investigation is opened against: its scenario, its hash
    and the values a person confirmed, and the project's marker prefix.

    An investigation records what it was opened against so that `drift` can
    later say "the scenario changed" instead of the human having to remember,
    and `analyze` can say which value a person confirmed has changed since.

    No config at all is None: nothing names a scenario yet. A config that is
    there and does not load raises, for `cmd_hunt` to refuse on. It used to
    come back as nothing too, in silence — and since `Config.load` checks
    `detectors:`, one malformed entry under it is enough to get there.
    """
    path = project / config     # an absolute config stays itself
    if not path.exists():
        return None
    return Config.load(path)


def _named_config_missing(args) -> bool:
    """`-c` names a file that is not there: said as `analyze` says it, and the
    command stops. Shown the working directory instead, `ui -c ../nope.yml`
    served another project's start page, and `status` said "no echolot.yml
    here" about a folder nobody asked about (#556). The default name, not
    there, is a project not set up yet, and is not this."""
    found = _where(args)
    if not found.named or found.set_up:
        return False
    said = f"config not found: {found.config}"
    print(f"error: {said}", file=sys.stderr)
    recorder.failed(said)
    return True


def _open_hunt(project: Path) -> dict[str, Any] | None:
    """The open investigation; None, after saying on stderr why there is none.

    A concluded one is named and left as it is: written over, the first
    conclusion was lost without a word.
    """
    last = hunt_mod.load(project)
    if last and last.get("status", "open") != "open":
        print(f"#{last.get('n')} is already concluded — `echolot hunt --show "
              f"{last.get('n')}` prints its conclusion; a new question opens "
              f"the next one", file=sys.stderr)
        return None
    if not last:
        print(hunt_mod.unreadable_line(project) or "no investigation is open", file=sys.stderr)
        return None
    return last


def _held_verdict(project: Path, config: str, last: dict[str, Any], source: str,
                  closing: bool) -> tuple[dict[str, Any], verdict_mod.Reports,
                                          dict[str, Any]] | None:
    """The verdict at `source` (`-` is stdin), held against `last`'s reports.

    It comes back with those reports and the markers echolot counts in the
    sources, or as None after saying on stderr why it was refused or could not
    be read. Recording is the caller's and happens only after this: `closing`
    picks the words, so that a check says what would happen.
    """
    from .mark import Markers
    try:
        raw = sys.stdin.read() if source == "-" else \
            Path(source).read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as e:
        print(f"error: cannot read the verdict from {source}: {e}", file=sys.stderr)
        print("Nothing was recorded; the investigation is still open.", file=sys.stderr)
        recorder.failed(f"cannot read the verdict from {source}: {e}")
        return None
    verdict, why = verdict_mod.parse(raw)
    reports = hunt_mod.archived_reports(project, last)
    problems = [why] if why else verdict_mod.validate(verdict, reports)
    if problems:
        refused = "was refused" if closing else "would be refused"
        print(f"error: the verdict {refused} — {len(problems)} problem(s):",
              file=sys.stderr)
        for problem in problems[:verdict_mod.SHOWN]:
            print(f"  {problem}", file=sys.stderr)
        if len(problems) > verdict_mod.SHOWN:
            print(f"  … and {len(problems) - verdict_mod.SHOWN} more", file=sys.stderr)
        print(f"Nothing was recorded; the investigation is still open. Put the "
              f"verdict right and run it again — `echolot hunt --show "
              f"{last.get('n')}` lists the reports and their numbers.",
              file=sys.stderr)
        recorder.failed(f"the verdict {refused}: {problems[0]}")
        return None
    # By the config's prefix, as `hunt "<question>"` counts them; a config
    # that does not load counts by the default one, and the check goes on.
    try:
        cfg = _hunt_config(project, config)
    except (ConfigError, OSError):
        cfg = None
    left = Markers.of(project, cfg).leftovers()
    return verdict, reports, left


def _say_against(verdict: dict[str, Any]) -> None:
    """How the verdict reads, by what it was set against (#538).

    With a reference, its causes are what changed, and the check held each to
    a row outside the reference. With none, they are where the build measured
    spends its time: said here, where whoever wrote it reads, and kept so in
    the record, `--show` and the page, whatever the summary's words.
    """
    reference = verdict_mod.against(verdict)
    if reference is not None:
        print(f"  against report {reference}: a regression — each cause cites a row of the "
              f"build measured, outside the reference")
    else:
        print('  against nothing: no reference, so its causes read as where this build '
              'spends its time, not as what changed. A report of an earlier build filed '
              'under this investigation, named in "against", makes it a regression')


def _say_cleanup(verdict: dict[str, Any], left: dict[str, Any], closing: bool) -> None:
    """What echolot counted in the sources, beside what the verdict says of it.

    The count is echolot's whatever the agent said, and never a reason to
    refuse: a disagreement is said where the human reads, and both halves are
    kept in the record.
    """
    notes = hunt_mod.leftover_lines(left)
    if not notes:
        print("  cleanup: no temporary markers in the sources")
    else:
        print("\n" + "\n".join(f"[!] {note}" for note in notes), file=sys.stderr)
    said = verdict.get("cleanup")
    if verdict_mod.cleanup_agrees(said, left) is False:
        print(f"    the verdict says {said}; "
              + ("the record holds both" if closing
                 else "closing records both, so put one right first"),
              file=sys.stderr)


def _check_verdict(project: Path, config: str, source: str) -> int:
    """`hunt --verdict <file>` with no `--done`: the check, and nothing else.

    It makes the check `--done --verdict` makes before it closes — the shape,
    and every row the verdict cites in a report this investigation filed —
    and stops there: nothing is recorded and the investigation stays open.
    It is for whoever wrote the file, who has the evidence in front of them,
    to find a refusal while it can still be put right.
    """
    last = _open_hunt(project)
    if last is None:
        return 1
    held = _held_verdict(project, config, last, source, closing=False)
    if held is None:
        return 2
    verdict, _reports, left = held
    print(f"the verdict would be accepted: {len(verdict['causes'])} cause(s); the "
          f"{verdict_mod.cited(verdict)} row(s) it cites are all in this "
          f"investigation's reports")
    _say_against(verdict)
    _say_cleanup(verdict, left, closing=False)
    # Closing is not said here: the one who reads this may be the agent that
    # wrote the file, and closing the investigation is not its to do.
    print("Nothing was recorded; the investigation is still open.")
    recorder.note(hunt="verdict_checked", verdict=len(verdict["causes"]))
    return 0


def _close_hunt(project: Path, config: str, text: Any, source: str | None) -> int:
    """`hunt --done`: record what the investigation came to, and close it.

    `text` is the conclusion as words, or True when `--done` came with none;
    `source` is `--verdict`'s file, `-` for stdin. A verdict is read, held
    against the reports this investigation filed, and refused whole when a
    row it cites is not in any of them — nothing is recorded then, and the
    investigation stays open for the answer to be put right.
    """
    words = text if isinstance(text, str) else ""
    if source is None and not words.strip():
        print("error: --done needs what the investigation came to: the conclusion "
              "as text, or --verdict <file>", file=sys.stderr)
        return 2
    last = _open_hunt(project)
    if last is None:
        return 1
    # Nor while a collect records a round for it: closed under it, the round
    # was no part of the conclusion, and its `analyze --hunt` was refused
    # once it finished, so its report was filed nowhere (#840). The same
    # wait `hunt "<q>"` has (#717); a collect outside it, or for another
    # investigation, does not hold this one.
    run = state.collect_state(project) or {}
    if run.get("status") == "running" and str(run.get("hunt")) == str(last.get("n")):
        said = (f"a collect is {state.collect_line({'collect': run})} for #{last['n']} — "
                f"wait for it to finish (`echolot` says how far it got) and analyze its "
                f"round into #{last['n']}, then close it")
        print(f"error: {said}", file=sys.stderr)
        print(f"#{last['n']} stays open.", file=sys.stderr)
        recorder.failed(said)
        return 2

    verdict = reports = left = None
    if source is not None:
        held = _held_verdict(project, config, last, source, closing=True)
        if held is None:
            return 2
        verdict, reports, left = held

    conclusion = words if words.strip() else (verdict or {}).get("summary") or ""
    h = hunt_mod.conclude(project, conclusion, verdict=verdict, reports=reports, left=left)
    if not h:
        print(hunt_mod.unreadable_line(project) or "no investigation is open", file=sys.stderr)
        return 1
    _journal(journal.path(project), journal.hunt_line(h))
    print(f'concluded: "{h["question"]}"')
    if verdict is None:
        recorder.note(hunt="concluded")
        return 0
    check = h["verdict_check"]
    print(f"  verdict recorded: {len(verdict['causes'])} cause(s); the "
          f"{check['cited']} row(s) it cites are all in this investigation's reports")
    _say_against(verdict)
    _say_cleanup(verdict, left, closing=True)
    recorder.note(hunt="concluded", verdict=len(verdict["causes"]))
    return 0


def _check_again_line(project: Path, config: str, hunt: dict[str, Any],
                      reports: verdict_mod.Reports) -> str:
    """What a person runs once the code is changed, for the page to offer.

    Record, analyse, and set the new report against the investigation's
    first one, which is the app as it was before anyone touched it. One line
    to copy. The traces are named by a pattern here, where the guides name
    each file: this line is pasted into a person's shell, which expands it.
    """
    scenario = hunt.get("scenario")
    plain_name = isinstance(scenario, str) and re.fullmatch(r"[A-Za-z0-9_.-]+", scenario)
    try:
        cfg = _hunt_config(project, config)
    except (ConfigError, OSError):
        cfg = None
    named = f" --scenario {scenario}" if plain_name and cfg is not None and len(cfg.scenarios) > 1 else ""
    # A config under another name has to be named; the default one need not be.
    if Path(config).name != "echolot.yml":
        named = f" -c {shlex.quote(Path(config).name)}{named}"
    traces = f"{scenario}_iter*" if plain_name else "*"
    steps = [f"echolot collect{named}",
             f"echolot analyze .echolot/traces/{traces}.perfetto-trace{named}"]
    first = min((n for n, rep in reports.items() if rep is not None), default=None)
    own = hunt_mod.home(project, hunt)
    if first is not None and own is not None:
        steps.append(f"echolot compare {_shown_path(own / 'reports' / f'{first:03d}.json', project)}")
    return " && ".join(steps)


def _write_answer(project: Path, config: str, hunt: dict[str, Any]) -> Path:
    """Write an investigation's page into its own directory; where it went.

    Drawn from the record and from the reports it filed, as they are on disk
    now. Raises OSError when it cannot be written, and ValueError for a
    record with no number, which has no directory of its own.
    """
    from .pages import answer_page
    page = hunt_mod.page_path(project, hunt)
    if page is None:
        raise ValueError("it has no number, and so no directory of its own to put a page in")
    reports = hunt_mod.archived_reports(project, hunt)
    text = answer_page.render(hunt, reports, again=_check_again_line(project, config, hunt, reports))
    page.parent.mkdir(parents=True, exist_ok=True)
    atomic.write_text(page, text)
    return page


def _answer_again(project: Path, config: str, hunt: dict[str, Any] | None) -> Path | None:
    """Write an investigation's page again where one already stands.

    A page that stays as it was while its investigation moves on (a round
    more, a verdict, another question opened) would read as the state now.
    Where there is no page, none is written. The page gates nothing: this is
    a courtesy of a command whose work is something else, so whatever keeps
    the page from being written again is said in a line, the page is left as
    it was, and the command that called goes on.
    """
    page = hunt_mod.page_path(project, hunt) if hunt else None
    if page is None or not page.is_file():
        return None
    try:
        return _write_answer(project, config, hunt)
    except Exception as e:  # a record or a report edited by hand, a full disk
        print(f"[!] {page} was not written again and may show an earlier state: "
              f"{getattr(e, 'strerror', None) or e or type(e).__name__}", file=sys.stderr)
        return None


def _show_as_page(project: Path, config: str, hunt: dict[str, Any]) -> int:
    """`hunt --show [n] --html`: the investigation as a page, and where it is."""
    try:
        page = _write_answer(project, config, hunt)
    except (OSError, ValueError) as e:
        why = getattr(e, "strerror", None) or e
        print(f"error: the page of #{hunt.get('n') or '?'} cannot be written: {why}",
              file=sys.stderr)
        recorder.failed(f"hunt --html: {why}")
        return 2
    print(f"→ {page}")
    recorder.note(hunt="page")
    return 0


def _page_after_closing(project: Path, config: str, asked: bool) -> None:
    """`hunt --done … --html`: the page of the investigation just closed.

    Asked for, it is written and named. One that stood there from while the
    investigation was open is written again either way. The investigation is
    closed by now whatever happens here, so a page that cannot be written is
    said and changes nothing.
    """
    hunt = hunt_mod.load(project)
    if not hunt:
        return
    if not asked:
        again = _answer_again(project, config, hunt)
        if again is not None:
            print(f"→ {again}  (the page stood there: written again with the conclusion)",
                  file=sys.stderr)
        return
    try:
        page = _write_answer(project, config, hunt)
    except (OSError, ValueError) as e:
        print(f"[!] the investigation is closed, and its page could not be written: "
              f"{getattr(e, 'strerror', None) or e}", file=sys.stderr)
        return
    print(f"→ {page}  (the answer as a page: open it in a browser)")
    recorder.note(page="answer")


def cmd_hunt(args) -> int:
    """The investigation: which question the traces on disk are about.

    One noun, one home. This used to be four hidden flags on `status`, which
    made a reporting command mutate state and gave the concept no name a
    person could find. `status` reports; `hunt` is the investigation.

    The word means the same here and in Claude Code. `echolot hunt "<q>"` does
    the half a shell can do — opens the investigation, moves the previous set
    of traces aside, says what the last one left behind — and names the half
    it cannot: the loop needs an agent. `/echolot hunt <q>` does both.
    """
    from .mark import Markers
    from .runner import MODE
    project, config = _where(args).folder, str(_where(args).config)
    question = " ".join(args.question) if args.question else None
    conclusion = args.done

    if args.html and not args.show and conclusion is None:
        print("error: --html writes an investigation as a page: it goes with --show "
              "(the last one, or the one named) or with --done", file=sys.stderr)
        recorder.failed("hunt --html with nothing to show")
        return 2

    if args.list:
        damaged = hunt_mod.unreadable_line(project)
        if damaged:
            print(damaged)
        for line in hunt_mod.list_rows(project) if not damaged or hunt_mod.history(project) else ():
            print(line)
        return 0

    if args.show:
        # With no number and no words, the last one.
        h = hunt_mod.last(project) if args.show is True else hunt_mod.find(project, args.show)
        damaged = hunt_mod.unreadable_line(project)
        if not h and args.show is True and damaged:
            print(damaged, file=sys.stderr)
            return 1
        if not h and args.show is True:
            print('no investigations yet — `echolot hunt "<what regressed>"` opens one',
                  file=sys.stderr)
            return 1
        if not h:
            print(f"no investigation matches {args.show!r} — `echolot hunt --list` "
                  f"shows them all", file=sys.stderr)
            return 1
        if args.html:
            return _show_as_page(project, config, h)
        for line in hunt_mod.detail(h, project):
            print(line)
        return 0

    if question:
        # A config that does not load is refused rather than opened around.
        # The scenario it names is what picks the previous set out of
        # .echolot/traces. Without it the investigation opened with no
        # scenario for `drift` to compare, the old traces stayed where this
        # question's would land, and the one open before it was closed as
        # abandoned — all for a question whose first step, `collect` or
        # `analyze`, stops on the same config. The Claude path opens here too
        # (echolot-hunt.md), and an agent goes on after a command that
        # succeeded: exit 2 stops it where the fix is, the way `fix-config`
        # stops `/echolot` at the door. Refused before anything is touched,
        # so asking again once the config loads loses nothing.
        # With no config here or in any folder above, nothing is opened
        # either: an investigation needs a project to belong to, and opened
        # in whatever folder the shell was left in, it was a second one
        # beside the project's (#721). `-c` naming a file that is not there
        # is said as `analyze` says it.
        if _named_config_missing(args):
            print("Nothing was opened and no traces were moved aside.", file=sys.stderr)
            return 2
        if not (project / config).is_file():
            said = (f"no echolot.yml in {_where(args).here} or in a folder above it — run "
                    f"`echolot hunt` from the project's folder, or name its config "
                    f"with -c; a project not set up yet: `echolot init`, then "
                    f"`echolot` says the next step")
            print(f"error: {said}", file=sys.stderr)
            print("Nothing was opened and no traces were moved aside.", file=sys.stderr)
            recorder.failed(said)
            return 2
        try:
            cfg = _hunt_config(project, config)
        except (ConfigError, OSError) as e:
            print(f"error: {config} does not load: {e}", file=sys.stderr)
            print("Nothing was opened and no traces were moved aside. Fix the "
                  "config, then ask again.", file=sys.stderr)
            recorder.failed(f"{config} does not load: {e}")
            return 2
        # The investigation is about one scenario: the one named, else the
        # first, said when there are several. A name the config cannot give
        # is refused before anything is touched, as a config that does not
        # load is.
        try:
            if cfg is not None:
                cfg.select(args.scenario)
                _note_scenario(cfg, args.scenario)
        except ConfigError as e:
            print(f"error: {e}", file=sys.stderr)
            print("Nothing was opened and no traces were moved aside.", file=sys.stderr)
            recorder.failed(str(e))
            return 2
        # Nor while a collect runs. Its repeats so far were set aside into a
        # folder of their own and the rest landed loose, the investigation it
        # records for was closed as abandoned under it, and the line by hand
        # was a second collect on the same phone (#717). `status` and the
        # page's Dig deeper already say to wait.
        run = state.collect_state(project)
        if (run or {}).get("status") == "running":
            inside = f" for #{run['hunt']}" if run.get("hunt") else ""
            said = (f"a collect is {state.collect_line({'collect': run})}{inside} — "
                    f"wait for it to finish (`echolot` says how far it got), then ask again")
            print(f"error: {said}", file=sys.stderr)
            print("Nothing was opened and no traces were moved aside.", file=sys.stderr)
            recorder.failed(said)
            return 2
        scenario = cfg.scenario_name if cfg else None
        sha = cfg.sha if cfg else None
        confirmed = cfg.confirmed() if cfg else {}
        # The whole point of the feature: a new investigation must not start
        # on the previous one's traces. Nothing is deleted — the set moves
        # aside exactly the way `collect` moves it between rounds.
        # Moving the set aside and opening as one step, under the lock every
        # change to the investigations takes: two questions asked at once
        # split one set between them, and lost one of the two (#724).
        with hunt_mod.lock(project, create=True):
            aside = None
            if scenario:
                from . import runner
                aside = runner.set_aside(project / ".echolot" / "traces", scenario,
                                         log=lambda m: print(m, file=sys.stderr))
                if aside is not None:
                    # Relative to the project, so the record survives the tree
                    # being moved or cloned somewhere else.
                    with contextlib.suppress(ValueError):
                        aside = aside.resolve().relative_to(project.resolve())
            damaged = hunt_mod.unreadable(project)
            kept = hunt_mod.set_aside_unreadable(project)
            if damaged:
                print(f"[!] `{hunt_mod.HUNT_FILE.as_posix()}` did not load: {damaged}. "
                      + (f"Set aside as {_shown_path(kept, project)}; this opens a new investigation beside it."
                         if kept else "It could not be set aside and is written over."),
                      file=sys.stderr)
            before = hunt_mod.load(project)
            h = hunt_mod.open_new(project, question,
                                  since=getattr(args, "hunt_since", None),
                                  scenario=scenario, config_sha=sha,
                                  traces_aside=aside, confirmed=confirmed,
                                  # Whose the set moved aside is (#718).
                                  last_collect=run)
        print(f'opened #{h["n"]}: "{h["question"]}"')
        # The one before it is closed by this, as abandoned when it was still
        # open: a page of it that stands there is written again to say so.
        if before and before.get("n"):
            _answer_again(project, config, hunt_mod.find(project, str(before["n"])))
        if hunt_mod.change_named(h.get("since")):
            print(f'  after: {h["since"]}')
        else:
            # Said when it opens, because what the hunt can answer is decided
            # here: with one build measured, the costliest places of that
            # build, whether or not they changed. Five blind hunts with no
            # build before the change named the same long-standing hotspot,
            # a control with no change among them (#538).
            print(f'  after: {(h.get("since") or "").strip() or "not said"} — with nothing '
                  f'recorded before the change, the answer is where this build spends its '
                  f'time, not what changed. A set of an earlier build recorded under this '
                  f'investigation makes it a regression: `echolot guide hunt`, "A reference"')
        # Instrumentation the previous investigation never took out would
        # otherwise become this one's starting conditions. By the config's
        # prefix, the one `mark` wrote them with: under the default, a
        # project's `PERF_` markers were never found.
        left = Markers.of(project, cfg).leftovers()
        if left["markers"]:
            print(f'\n[!] {left["markers"]} {left["prefix"]} marker(s) left in '
                  f'{len(left["files"])} file(s) by the previous investigation.',
                  file=sys.stderr)
            by_hand = left["markers"] - left["removable"]
            how = f'`echolot mark --remove` takes out {left["removable"]}'
            if by_hand:
                how += f', the other {by_hand} were added by hand and go by hand'
                if left.get("hand"):
                    how += f': {verdict_mod.places(left["hand"])}'
            print(f'    {how}.', file=sys.stderr)
        elif left["lines"]:
            # Half a pair: its `beginSection` went by hand and took the
            # prefix with it, and the `endSection()` left ends whatever
            # section the app has open on that thread.
            print(f'\n[!] {left["lines"]} line(s) tagged `// echolot:mark` left in '
                  f'{len(left["files"])} file(s) by the previous investigation, '
                  f'with no {left["prefix"]} marker beside them.', file=sys.stderr)
            print('    `echolot mark --remove` takes them out.', file=sys.stderr)
        if left["kept"]:
            # Lines `--remove` leaves: the tag on a line that carries more,
            # such as a one-line `try { … } finally { …endSection() }` an
            # agent wrote by hand. With the markers gone they are all that is
            # left, each by its place, as `--remove` names them (#703).
            print(f'\n[!] {len(left["kept"])} line(s) tagged `// echolot:mark` left by the '
                  f'previous investigation carry something besides the marker, so '
                  f'`echolot mark --remove` leaves them. Take the marker out of each by '
                  f'hand, keeping the code it wraps:', file=sys.stderr)
            for place in left["kept"][:hunt_mod.KEPT_SHOWN]:
                print(f'    {place}', file=sys.stderr)
            if len(left["kept"]) > hunt_mod.KEPT_SHOWN:
                print(f'    … and {len(left["kept"]) - hunt_mod.KEPT_SHOWN} more', file=sys.stderr)
        recorder.note(hunt="opened", scenario=scenario,
                      leftover_markers=left["markers"], leftover_kept=len(left["kept"]))
        # The half a shell cannot do. Said every time rather than only when
        # something looks wrong: this is the command a person reaches for
        # first, and it is where the two surfaces have to line up out loud.
        # Through the door this project chose: a project that declined Claude
        # Code was being sent to a command it does not have.
        door = state.hunt_door(state.project_state(project, config))
        print(f"\nNext, the loop, which needs an agent: {door}.", file=sys.stderr)
        named = scenario if cfg is not None and len(cfg.scenarios) > 1 else None
        try:
            runner = str(cfg.value(MODE)) if cfg is not None else None
        except ConfigError:
            runner = None  # a runner section that is no mapping: collect says so itself
        # A macrobenchmark names its own traces and their number, so the
        # files to analyze are not five echolot would name.
        files = state.repeats(scenario, 5) if scenario and runner != "gradle" else None
        # Inside the investigation just opened: a line without `--hunt` runs
        # outside it, and files nothing for `compare` to read (#498). With
        # the config given and from where this ran (#719).
        shown = state.shown_from(project, config, _where(args).here)
        print(f"By hand: {state.collect_line_for(named, runner, h['n'], shown=shown)}, then "
              + state.analyze_line(files, named, h["n"], shown=shown), file=sys.stderr)
        return 0

    if conclusion is not None:
        code = _close_hunt(project, config, conclusion, args.verdict)
        if code == 0:
            _page_after_closing(project, config, args.html)
        return code
    if args.verdict is not None:
        return _check_verdict(project, config, args.verdict)

    if args.resume:
        last = hunt_mod.load(project)
        if not last:
            print(hunt_mod.unreadable_line(project) or "no investigation is open", file=sys.stderr)
            return 1
        # A concluded one is reported below as it is, and nothing resumed.
        if last.get("status", "open") == "open":
            hunt_mod.touch(project)
            recorder.note(hunt="resumed")

    # Bare `echolot hunt`, and the tail of --resume: what is open, in full.
    st = state.project_state(project, config)
    if not st.get("hunt"):
        print(st.get("hunt_unreadable") or 'no investigation is open — '
              '`echolot hunt "<what regressed>"` opens one')
        return 0
    for line in hunt_mod.recap(st["hunt"], st, root=project):
        print(line)
    return 0


def cmd_status(args) -> int:
    """`echolot` with nothing after it: where things stand, and the next step.

    The tool can tell a first visit from a return: is the layer here and
    current, is there a config, are there traces, when did doctor last pass.
    That fork used to live in the README as prose; now the tool prints the
    branch that applies. Two commands are all a person needs to know —
    `echolot init` and `echolot` — and the agent knows the rest.

    A config that is there and does not load ends it with exit 2, as it ends
    `analyze`, `mark` and the rest of the commands that read it: the table is
    printed in full, and a script that goes on after `echolot` stops here
    rather than on the first command that reads the file (#1248). `--next`
    exits 0 whatever the word: `fix-config` is its answer, and an agent or a
    `$(echolot status --next)` under `set -e` that took the exit for a failure
    would never read it.
    """
    from .tp import toolchain_info
    if _named_config_missing(args):
        return 2
    project, config = _where(args).folder, str(_where(args).config)
    # The lines to run by hand are run from here, where this was run (#719).
    st = state.project_state(project, config, here=_where(args).here)
    if getattr(args, "next", False):
        # One word for the skill to switch on; the prose is for people.
        print(state.next_kind(st))
        return 0
    refused = bool((st["config"] or {}).get("error"))
    # The binary `analyze` would run here, chosen the way `doctor` chooses
    # it: the pin alone named a version the reports were not built with when
    # local.yml set `toolchain.tp_binary`.
    # The config line below says when it does not load.
    loaded = None
    if (project / config).is_file():
        with contextlib.suppress(ConfigError):
            loaded = Config.load(project / config)
    info = toolchain_info(*_tp_binary_source(args, loaded))
    print(f"echolot {recorder.version()} · trace_processor "
          f"{info.get('trace_processor') or 'unknown'} · {project}")

    lines: list[tuple[str, str]] = []
    lines.append(("layer", st["layer_line"].split(": ", 1)[1]))
    if st.get("codex_line"):
        lines.append(("codex", st["codex_line"]))
    if st.get("cursor_line"):
        lines.append(("cursor", st["cursor_line"]))
    cfg = st["config"]
    if cfg is None:
        hint = ("; in a linked worktree, name the main checkout's config with "
                "`-c <path> --root .`" if _where(args).main_checkout is not None else "")
        lines.append(("config", "none — no echolot.yml here or in a folder above it, "
                                f"up to the top of the checkout{hint}"))
    elif cfg.get("error"):
        lines.append(("config", f"{Path(cfg['path']).name} does not load: {cfg['error']}"))
    else:
        many = st.get("scenarios")
        bits = [f"{len(many)} scenarios" if many else f"scenario {cfg['scenario']}",
                f"thresholds {cfg['thresholds']}"]
        if cfg.get("runner"):
            bits.append(f"runner {cfg['runner']}")
        if cfg.get("local"):
            bits.append("local.yml applied")
        # The file given: `-c perf.yml` read as a project's echolot.yml (#719).
        # And where it was found: from `app/`, the project's one above (#830);
        # in a linked worktree, the main checkout's.
        found = _where(args)
        shown = _lent_config(found) if found.lent else found.shown(Path(cfg["path"]))
        lines.append(("config", f"{shown} · " + " · ".join(bits)))
        lines += [("anchor", f"! {said}") for said in _anchor_lines(loaded, st)]
    recap = state.next_kind(st) == "resume-or-new"
    lines.append(("hunt", hunt_mod.summary_line(st.get("hunt"), st)))
    collecting = state.collect_line(st)
    if collecting:
        lines.append(("collect", collecting))
    tr = st["traces"]
    if tr["count"]:
        said = f"{tr['count']} in .echolot/traces, newest {when.ago(tr['newest'])}"
    else:
        said = "none in .echolot/traces"
    if tr.get("sets"):
        # The rounds moved aside are traces too, and were not counted (#501).
        said += (f" · {tr['sets']} earlier set(s) in subdirectories, "
                 f"last {tr['last_set']}")
    lines.append(("traces", said))
    # How each repeat of the set started, from what collect kept beside it:
    # its output is gone by now, and was the only place it was said (#619).
    started = state.starts_line(st)
    if started:
        lines.append(("starts", started))
    if st.get("scenarios"):
        # One line a scenario, its traces and its latest report, so that the
        # one the next step names is seen beside the others.
        hunt = st.get("hunt") or {}
        open_on = hunt.get("scenario") if hunt.get("status", "open") == "open" else None
        for sc in st["scenarios"]:
            count = len(sc["files"])
            mark = "  ← the open investigation's" if sc["name"] == open_on else ""
            own = " · own thresholds" if sc.get("own_thresholds") else ""
            old = st.get("old_report")
            none = "no report yet"
            if old and old.get("scenario") == sc["name"]:
                none += (f" · {_rel_to(old['path'], st['project'])} is this scenario's, "
                         f"from before the config named several: it belongs in "
                         f".echolot/out/{sc['name']}/")
            lines.append(("scenario", f"{sc['name']}{own} · {count} trace(s) · "
                          + _report_text(sc["report"], {**(cfg or {}), "sha": sc.get("sha")}, st["project"], none)
                          + mark))
    else:
        lines.append(("report", _report_text(st["report"], cfg, st["project"])))
    d = st["last_doctor"]
    if d:
        facts = d.get("facts") or {}
        failed = facts.get("failed") or []
        ago = when.ago(when.iso_epoch(d.get("ts")))
        if facts.get("checks") == 0 and facts.get("sandbox"):
            # The why is known, and it is not the machine. Said here, the
            # door can pass it on without running into the same refusal
            # again to learn it.
            lines.append(("doctor", f"{ago}, the self-check did not run: "
                                    f"{state.whose_sandbox(facts['sandbox'])} "
                                    f"refused trace_processor a port on "
                                    f"localhost — echolot has to run outside "
                                    f"it, and `echolot doctor` says how"))
        elif facts.get("checks") == 0:
            # No check ran, so there is no count to give. A self-check that
            # could not start is logged with `checks: 0` and one entry in
            # `failed` (see `NOT_RUN`), and that entry was printed as "1
            # check(s) FAILED" — a tally of a run that never happened.
            lines.append(("doctor", f"{ago}, the self-check did not run — "
                                    f"run `echolot doctor` to see why"))
        else:
            lines.append(("doctor", f"{ago}, "
                          + (f"{len(failed)} check(s) FAILED" if failed else "passed")))
    else:
        lines.append(("doctor", "never run here"))
    width = max(len(k) for k, _ in lines)
    for k, v in lines:
        print(f"{k.ljust(width)}  {v}")
    print(f"{'next'.ljust(width)}  {state.next_step(st)}")

    # Everything needed to answer "carry on, or start new?" in one call, so
    # the agent asks the human without a second round trip.
    if recap:
        print()
        # The question is on the hunt line above: once is enough (#501).
        for line in hunt_mod.recap(st.get("hunt"), st, root=project, quoted=False):
            print(line)
    if refused:
        recorder.failed(f"{Path(cfg['path']).name} does not load: {cfg['error']}")
        return 2
    return 0


def _anchor_lines(cfg: Config | None, st: dict) -> list[str]:
    """What `status` says of the scenarios' anchors the code may not write (#500).

    Read here and not in `project_state`: it reads the sources, and
    `status --next`, `init` and the start page decide nothing on it. A
    scenario's last report vouches for an anchor its recordings held.
    """
    from .runner import MODE
    from . import anchors
    if cfg is None:
        return []
    if st.get("scenarios"):
        found = {sc["name"]: set((sc.get("report") or {}).get("anchors") or ())
                 for sc in st["scenarios"]}
    else:
        found = {cfg.scenario_name: set((st.get("report") or {}).get("anchors") or ())}
    notes = anchors.check(cfg, found) or []
    many = len(cfg.scenarios) > 1
    out = []
    for note in notes:
        said = note.text(named=many)
        if note.sure and note.kind != "unpicked":
            # `?` is `next`'s to settle: the step there is to pick it.
            file = Path(cfg.path).name if cfg.path else "echolot.yml"
            said += (f" — if that is the one, put it in {file}" if note.near else
                     f" — put a name the code writes in {file}")
        elif not note.sure:
            try:
                one = Config(cfg.raw, cfg.path, cfg.local_path).select(note.scenario)
                mode = str(one.value(MODE)) if one.runner else None
            except ConfigError:
                mode = None
            line = state.collect_line_for(note.scenario if many else None, mode,
                                          shown=st.get("shown"), n=1)
            said += f" `{line}`, then `echolot probe` on its trace, says which"
        out.append(said)
    return out


def cmd_guide(args) -> int:
    """How to work with this tool, printed by the package that implements it.

    The `.claude/` layer is copied into a project and therefore drifts: the
    package moves on, the copy does not, and `init` has to be re-run. It is
    also invisible to every client that is not Claude Code, which is how a
    Cursor user ends up with a tool that "sometimes follows the instructions"
    — the model finds SKILL.md by chance while reading the repository, or it
    does not.

    Printed guidance has neither problem. It cannot be stale, and any client
    that can run a command can read it.
    """
    topic = (args.topic or "overview").lower()
    topics = layer.guide_topics()
    if topic not in topics:
        print(f"no guide for {topic!r}. There is: {', '.join(sorted(topics))}",
              file=sys.stderr)
        return 2
    print(layer.guide_text(topics[topic]))
    return 0


def cmd_anr(args) -> int:
    """A thread dump from the field, read the way the report reads a trace.

    Reconnaissance rather than an investigation, and that is the whole reason
    it is its own verb. It reads a file and prints; no hunt is opened, and
    the one thing written is its line in .echolot/log/runs.jsonl — the line
    `main` appends for every command unless ECHOLOT_NO_RECORD is set. That is
    what makes it composable — a folder of exports from the console goes
    through it in one loop, and out of ten reports the two worth chasing are
    the ones that name a lock chain. Opening ten investigations to learn that
    would be the wrong shape.
    """
    from . import anr as anr_mod

    path = Path(args.report)
    if not path.is_file():
        print(f"no such file: {path}", file=sys.stderr)
        return 2
    # A mapping named here and not there is a typo, said before anything is
    # read; one the config names is only looked for once the root is known.
    named = Path(args.mapping).expanduser() if args.mapping else None
    if named is not None and not named.is_file():
        print(f"no such file: {named} — --mapping takes the build's mapping.txt",
              file=sys.stderr)
        return 2

    text = path.read_text(encoding="utf-8", errors="replace")
    source = anr_mod.detect(text)
    if source is None:
        # An export that opens the way Crashlytics' does and holds no thread
        # is said as that, not as a file of unknown shape.
        what = ("is a Crashlytics export with no thread in it"
                if text.lstrip().startswith("# Crashlytics") else
                "announces no thread the way a source this reader knows does")
        print(f"{path} {what}. It reads a Crashlytics export, a Crashlytics "
              f"event as an agent's tool returns it, a Play Console ANR "
              f"cluster, and the ART dump that `dumpsys dropbox --print "
              f"data_app_anr` and the files under /data/anr/ carry.",
              file=sys.stderr)
        return 2
    report = anr_mod.parse(text, source)
    if not report.threads and source is anr_mod.EVENT:
        print(f"{path} is a Crashlytics event with no thread in it: the tool "
              f"returned none. The console's export of the same event, from "
              f"the issue page, has every thread.", file=sys.stderr)
        return 2
    if not report.threads:
        print(f"{path} reads as {source.name} and yields no threads.",
              file=sys.stderr)
        return 2

    # The repository is optional on purpose. A report read anywhere still
    # answers what froze; pointed at a checkout it also says where to open.
    code = None
    found = _where(args)
    root = found.root
    if not root.is_dir():
        # A mistyped --root used to drop the placement without a word; the
        # default, the project's checkout, is there or is said by `analyze`
        # the same way, so this is a path typed by hand.
        print(f"no such directory: {root}", file=sys.stderr)
        return 2
    # Before anything reads the threads: which frames are the app's, which
    # thread is idle and where a frame is in the checkout all go by names,
    # and a minified build's are R8's.
    mapping = named or _config_mapping(
        found.config if found.set_up and args.root is None else root / "echolot.yml",
        hint="; --mapping names the build's mapping.txt")
    if mapping is not None:
        anr_mod.retrace(report, mapping)
    # A directory with no sources in it is no checkout, and costs the
    # report nothing: every frame "missing from it" sent the reader off
    # to look for another build.
    index = anr_mod.source_index(root)
    if index:
        code = anr_mod.locate(report, root, index)

    found = anr_mod.chains(report)
    recorder.note(anr=source.name, threads=len(report.threads),
                  chains=len(found),
                  # Zero chains from a file with no lock notes is the file's
                  # limit, not the freeze's; the log says which it was.
                  lock_notes=report.lock_notes,
                  blocks_main=any(c.blocks_main for c in found),
                  placed=len(code[0]) if code else 0)
    if report.retraced is not None:
        recorder.note(retraced=report.retraced["frames"],
                      outside_mapping=report.retraced["outside"])

    print(anr_mod.to_json(report, code) if args.json
          else anr_mod.render(report, code))
    return 0


def _config_mapping(config: Path, cfg: Config | None = None,
                    hint: str = "") -> Path | None:
    """`project.mapping` of a config, for a command that needs little else of it.

    `anr` reads no config otherwise, and `mark` passes the one it loaded.
    A config that does not load, or names a mapping that is not there, is
    said and passed over: the frames then stay as R8 wrote them, and the
    report says that too.
    """
    if cfg is None and not config.is_file():
        return None
    try:
        cfg = cfg or Config.load(config)
        mapping, missing = cfg.mapping, cfg.missing_mapping
    except ConfigError as e:
        print(f"[!] {e}\n    the frames R8 wrote stay as they are{hint}",
              file=sys.stderr)
        return None
    if missing is not None:
        print(f"[!] {_missing_mapping(missing)}{hint}", file=sys.stderr)
    return mapping


def _missing_mapping(path: Path) -> str:
    """The one sentence for a mapping the config names and the build has not written."""
    return (f"project.mapping: no file at {path} yet. AGP writes it when the "
            f"variant is built; until then the frames R8 renamed keep its names")


def cmd_domains(args) -> int:
    """The slice-to-code map plus instrumentation coverage.

    A slice name is a string literal that survives minification, so the map can
    be assembled mechanically. What is left for a human is fixing the wording
    rather than searching the repository — and blind repository scanning is the
    main context eater.
    """
    from . import domains as domains_mod

    root = _where(args).root
    if not root.is_dir():
        print(f"no such directory: {root}", file=sys.stderr)
        return 2

    cfg = None
    found = _where(args)
    config = args.config if found.named else (str(found.config) if found.set_up else None)
    if config:
        try:
            cfg = Config.load(config)
        except ConfigError as e:
            print(f"config error: {e}", file=sys.stderr)
            return 2
    sites, stats = domains_mod.scan(root)
    for line in domains_mod.render(sites, stats, root, limit=args.top):
        print(line)
    if cfg is not None:
        for line in _domains_unwritten(cfg, root):
            print(line)
    return 0


def _domains_unwritten(cfg: Config, root: Path) -> list[str]:
    """The config's own `domains:` entries no string of the code holds (#500).

    A marker taken out of the code stays in the map, and `analyze` lists it
    as absent from every window after it: said here, where the map is made.
    """
    from . import anchors
    entries = [str(e["slice"]) for e in cfg.get("domains") or []
               if isinstance(e, dict) and e.get("slice")]
    prefix = cfg.temp_prefix
    missing = anchors.unwritten(root, entries, prefix)
    if not missing:
        return []
    out = ["#", f"# In {Path(cfg.path).name if cfg.path else 'the config'}'s domains: and in no "
                f"Kotlin or Java string here — a library's, or a marker the code no longer writes:"]
    for glob, note in missing.items():
        line = f"#   {glob}"
        if note.near:
            line += " — the code has " + ", ".join(
                f"{name}" + (f" ({where})" if where else "") for name, where in note.near)
        elif note.kind == "temporary":
            line += " — a temporary marker"
        out.append(line)
    return out


def cmd_mark(args) -> int:
    """Where the first temporary markers go — and putting them there.

    Bound to the platform's vocabulary only (manifest, lifecycle, API calls,
    one call hop from setContent), so the answer is the same on any project
    and says "not found" where it cannot see. See mark.py.
    """
    from .mark import Markers
    from . import mark as mark_mod

    # The project `main` resolved and its checkout: `--root`, else
    # `project.root`, else the config's folder, as for `analyze` (#830).
    # From `app/`, mark read no config and put markers outside
    # `instrumentation.allowed`, and `--remove` from a sibling folder missed
    # the markers `hunt` there counted (#837).
    found = _where(args)
    root = found.root
    if not root.is_dir():
        print(f"no such directory: {root}", file=sys.stderr)
        return 2
    package, allowed, prefix = None, [], DEFAULT_PREFIX
    # `instrumentation.allowed` is a guard, and an empty one allows every
    # place. So a config named and not there is refused, outside any project
    # the one under --root is read (mark is pointed at the app from
    # elsewhere), and one that does not load stops the run: a mistake in
    # `detectors:` used to lift a guard set under `instrumentation:`.
    if found.named and not found.set_up:
        print(f"config not found: {args.config}", file=sys.stderr)
        recorder.failed(f"config not found: {args.config}")
        return 2
    config = str(found.config) if found.set_up else None
    if config is None and (root / "echolot.yml").is_file():
        config = str(root / "echolot.yml")
    cfg: Config | None = None
    if config is not None:
        try:
            cfg = Config.load(config, getattr(args, "local", None))
            package = cfg.value(PACKAGE) or cfg.value(PROCESS)
            allowed = cfg.allowed
            prefix = cfg.temp_prefix
        except ConfigError as e:
            if not args.remove:
                print(f"error: {config} does not load, and instrumentation.allowed "
                      f"is read from it: {e}", file=sys.stderr)
                recorder.failed(f"{config} does not load: {e}")
                return 2
    elif not args.remove:
        print("[i] no echolot.yml here, in a folder above it or under --root, so "
              "instrumentation.allowed is not applied: every place counts as allowed",
              file=sys.stderr)
    # The project's markers, as every other command reads them (#829): the
    # list in the form the rule compares, `./app/src/main` as `app/src/main`.
    markers = Markers(root, prefix, allowed)
    allowed = markers.roots

    if args.remove:
        refused: list[str] = []
        hand: list[tuple[str, int, str]] = []
        touched, kept = markers.remove(refused, hand)
        for rel, n in touched:
            print(f"  - {rel}: {n} line(s)")
        for rel in refused:
            print(f"  ! {rel}: could not be written — its lines are still there",
                  file=sys.stderr)
        # A tagged line in any other shape than --apply's is left where it
        # is, and named: it carries more than a marker, which deleting it
        # would take along, and "nothing found" over a tree that still has
        # it reads as clean. So is a marker added by hand without the tag —
        # in Kotlin, Java, C or C++ — which went uncounted here and, in a
        # `.cpp` file, unseen by every other check as well (#1009).
        for rel, line, text in [*kept, *hand]:
            print(f"  ! {rel}:{line}: {text[:120]}")
        if touched:
            print(f"removed markers from {len(touched)} file(s)")
        elif not kept and not hand:
            print("no temporary markers and no `echolot:mark` lines found under this root")
        if kept:
            print(f"left {len(kept)} line(s) with `{mark_mod.TAG}` on them that are not "
                  f"in the shape --apply writes — each carries something besides the "
                  f"marker, so take the marker out by hand")
        if hand:
            print(f"left {len(hand)} {markers.prefix} marker(s) added by hand — --remove "
                  f"deletes only the lines --apply writes, so take each out by hand, with "
                  f"what came with it: its end, the block opened for its scope, an include")
        recorder.note(removed_files=len(touched), kept_tagged=len(kept), kept_hand=len(hand))
        return 0

    if getattr(args, "mapping", None) and not args.from_anr:
        print("error: --mapping names the build that froze, and goes with "
              "--from-anr", file=sys.stderr)
        return 2
    named = Path(args.mapping).expanduser() if getattr(args, "mapping", None) else None
    if named is not None and not named.is_file():
        print(f"no such file: {named} — --mapping takes the build's mapping.txt",
              file=sys.stderr)
        return 2

    if getattr(args, "pools", False):
        # The third way in, and the only one that starts from the report
        # rather than from the code: a thread the JDK named, which nothing in
        # the repository is called. See `mark.plan_pools`.
        pl = mark_mod.plan_pools(root, allowed=allowed)
    elif args.from_anr:
        # The targets come from a freeze that happened rather than from where
        # instrumentation usually belongs. Everything after this — rendering,
        # --apply, --remove — is the same code and the same tag.
        from . import anr as anr_mod

        source = Path(args.from_anr)
        if not source.is_file():
            print(f"no such file: {source}", file=sys.stderr)
            return 2
        text = source.read_text(encoding="utf-8", errors="replace")
        if anr_mod.detect(text) is None:
            print(f"{source} is not a report this reader knows", file=sys.stderr)
            return 2
        report = anr_mod.parse(text)
        # The frames of a minified build are placed by their real names, as
        # `echolot anr` places them: with --mapping, else the mapping the
        # config names.
        mapping = named or (_config_mapping(Path(config), cfg, hint="; --mapping "
                                            "names the build's mapping.txt")
                            if cfg is not None else None)
        if mapping is not None:
            anr_mod.retrace(report, mapping)
        placed, missing = anr_mod.locate(report, root)
        # A frame placed in one of several files of its name is a guess, and
        # a marker in the wrong one measures a file the build never ran —
        # `src/debug` beside `src/release`. Those are named, not marked.
        pl = mark_mod.plan_from_anr(
            root, [(f.symbol, f.file, f.line) for f in placed if f.exact],
            prefix=prefix, allowed=allowed, unplaced=len(missing),
            version=report.head.get("Version") or report.head.get("Package"),
            retraced=bool(report.retraced and report.retraced.get("frames")))
        for f in placed:
            if not f.exact:
                pl.notes.append(
                    f"{f.symbol} — {len(f.others) + 1} files of that name could "
                    f"be it: {', '.join([f.file, *f.others])}. Nothing in the "
                    f"frame says which one was built, so it is left to mark by hand")
        # Why a plan is empty, or short, said of the report rather than of
        # the manifest: the frames R8 named are no file of this checkout
        # until a mapping names them back (#730).
        still = anr_mod.minified_note(report)
        if not pl.proposals:
            if still:
                pl.empty = f"nothing to mark from this report. What {still}"
            elif not placed and not missing:
                pl.empty = ("nothing to mark from this report: none of the "
                            "frames on the threads it shows is this checkout's code")
            else:
                pl.empty = "nothing to mark from this report: the notes below say why"
        elif still:
            pl.notes.append(f"What {still}")
    else:
        pl = mark_mod.plan(root, package=package, allowed=allowed, prefix=prefix,
                           module=args.module)
    # Applied before anything is printed, so that `--json` is one document
    # with what was applied in it: the summary used to follow the JSON on
    # the same stdout, and whatever parsed it stopped there.
    applied = None
    after = None
    if args.apply and not pl.ambiguity:
        applied = mark_mod.apply(root, pl)
        if applied[0]:
            after = _after_apply(cfg, root)
    if args.json:
        data = pl.to_dict()
        if applied is not None:
            data["applied"] = [{"file": rel, "markers": list(markers)}
                               for rel, markers in applied[0]]
            data["unreadable"] = list(applied[1])
            data["unwritable"] = list(applied.unwritable)
            data["already"] = [{"file": rel, "marker": marker}
                               for rel, marker in applied.already]
            data["next"] = after
        print(json.dumps(data, ensure_ascii=False, indent=2))
    else:
        for line in mark_mod.render(pl):
            print(line)
    recorder.note(proposals=len(pl.proposals),
                  applicable=sum(1 for p in pl.proposals if p.applicable),
                  ambiguity=len(pl.ambiguity))
    if pl.ambiguity:
        return 2

    if applied is not None:
        done, unreadable = applied
        for rel in unreadable:
            print(f"  ! {rel}: not valid UTF-8 — skipped. Marking it "
                  f"mechanically would put the lines at the wrong offsets.",
                  file=sys.stderr)
        for rel in applied.unwritable:
            print(f"  ! {rel}: could not be written — skipped", file=sys.stderr)
        if not args.json:
            print()
            for rel, markers in done:
                print(f"  + {rel}: {', '.join(markers)}")
            # Named, so the count in the plan above adds up.
            for rel, marker in applied.already:
                print(f"  = {rel}: {marker} (already marked)")
            print(f"applied {sum(len(m) for _, m in done)} marker(s) in {len(done)} file(s); "
                  f"every inserted line ends with `{mark_mod.TAG}` — `echolot mark --remove` "
                  f"takes them out" if done else "nothing applicable to apply")
            if after:
                print(after)
        recorder.note(applied=sum(len(m) for _, m in done),
                      unreadable=len(unreadable), unwritable=len(applied.unwritable))
    return 0


def _record_modes(cfg: Config) -> set[str]:
    """`runner.mode` of every scenario the config names; empty when it cannot be read."""
    from .runner import MODE
    chosen = cfg.scenario_key
    try:
        return {str(cfg.select(name).value(MODE)) for name in cfg.scenarios}
    except ConfigError:
        return set()
    finally:
        cfg.scenario_key = chosen


def _installs(root: Path, cfg: Config | None) -> list:
    """The builds to install for the variant the config measures
    (`scan.installs`): its own first, the build the setup page names, then
    each other one where several variants install as `project.package`,
    since which of them is on the phone is not written anywhere `scan`
    reads. Where they are more than anyone picks from, the first alone,
    with its `guess` (#1215). None where the build scripts do not say, or
    cannot be read."""
    from . import scan as scan_mod

    package = str(cfg.value(PACKAGE) or "") if cfg is not None else ""
    try:
        return scan_mod.installs(root, package)
    except OSError:
        return []


def _install_lines(root: Path, cfg: Config | None) -> list[str]:
    """What follows `./gradlew` for each build `_installs` names. A build
    `scan` reads as unsigned on this computer comes with the four arguments
    that sign it, in the page's words (`scan.Install`)."""
    return [found.line for found in _installs(root, cfg)]


def _install_step(cfg: Config | None, root: Path, device: str | None = None) -> str:
    """How to build and install the variant the config measures: with the
    command `project.install` names, the one the agent is told, else by
    task where known. Either goes to the device named to record on, as
    `ANDROID_SERIAL` in front (`runner.pinned`): `device`, `--device`
    where the command has it, else `runner.device` or the environment's."""
    from .runner import PINNED_SAID, named_device, pinned

    device = named_device(cfg, device)
    if cfg is not None and cfg.install:
        said = f" ({PINNED_SAID})" if device else ""
        return f"build and install the app with `{pinned(cfg.install, device)}`{said}"
    found = _installs(root, cfg)
    if found:
        return (f"build and install the app with "
                f"{render_mod.install_command([i.line for i in found], found[0].guess, device)}")
    package = str(cfg.value(PACKAGE) or "") if cfg is not None else ""
    return "build and install " + (f"the variant that installs as {package}" if package
                                   else "the variant the config measures")


def _after_apply(cfg: Config | None, root: Path) -> str:
    """The line `mark --apply` ends with: how its markers reach a recording.

    In launch and command modes `collect` records the build that is on the
    phone, and `--apply` changes the code and nothing else. A hunt ran
    `collect` straight after it, found none of the markers in the traces,
    put that down to the trace, and closed at medium confidence without the
    breakdown the markers were placed for (#390). So the line names the
    build and install in between. In gradle mode the macrobenchmark builds
    the app, and the line says so instead. A config whose scenarios record
    both ways gets the build: it is what the others need.
    """
    if cfg is None:
        return ("next: build and install the app, then record with `echolot collect`. In "
                "launch and command modes `collect` records the build that is on the "
                "phone, and that build has none of these markers; in gradle mode the "
                "macrobenchmark builds it.")
    modes = _record_modes(cfg)
    if modes == {"gradle"}:
        return ("next: record with `echolot collect`: in gradle mode the macrobenchmark "
                "builds the app with these markers and installs it first.")
    named = sorted(modes & {"launch", "command"}) or ["launch", "command"]
    where = " and ".join(named) + (" modes" if len(named) > 1 else " mode")
    return (f"next: {_install_step(cfg, root)}, then record with `echolot collect`. "
            f"In {where} `collect` records the build that is on the phone, and that "
            f"build has none of these markers.")


def cmd_collect(args) -> int:
    """N repeats of one scenario.

    Repeating is not belt-and-braces. A single run cannot tell a regression
    from a random spike, and both threshold calibration and report aggregation
    stand on the distribution across repeats. Below three there is hardly any
    point.
    """
    from .runner import DEVICE, ITERATIONS, MODE, PROJECT_ROOT
    _resolved_config(args)
    from . import runner

    # The runner section and the process are read here, inside the same
    # handler as the load: `runner: gradle` and a config naming no package
    # both used to pass the load and end in a traceback on the next line.
    try:
        cfg = Config.load(args.config, args.local, scenario=args.scenario)
        inside = _working_in(_where(args).folder, args.hunt)
        # Before the runner is read: the scenario picked is whose runner
        # keys apply, the investigation's included.
        _pick_scenario(cfg, args.scenario, inside=inside is not None,
                       project=_where(args).folder)
        section = cfg.runner
        package = cfg.value(PACKAGE) or cfg.process
    except ConfigError as e:
        print(f"config error: {e}", file=sys.stderr)
        recorder.failed(f"config error: {e}")
        return 2
    except hunt_mod.NotOpen as e:
        print(f"error: {e}", file=sys.stderr)
        recorder.failed(str(e))
        return 2
    n = inside["n"] if inside is not None else None

    mode = str(MODE.read(section))
    iterations = (args.iterations if args.iterations is not None
                  else ITERATIONS.read(section))
    out_dir = _out_dir(args.out, cfg)
    project = _where(args).folder
    # project_root follows the config, as -o and the investigation already
    # do: a relative path is taken from the directory echolot.yml is in. It
    # used to be taken from wherever `echolot` was started, so the same
    # config ran gradle in two different places depending on the shell.
    # The config's own directory, which is the project's but for a second
    # config kept in a folder of it (`project.owner`): the config is read
    # as written there.
    home = Path(cfg.path).resolve().parent if cfg.path else project
    root = Path(str(PROJECT_ROOT.read(section) or ".")).expanduser()
    section = {**section, "project_root": str(root if root.is_absolute()
                                              else home / root)}
    device = args.device or DEVICE.read(section)
    # Whose the set this run is about to push aside is: read before the
    # progress file below is written over.
    whose = _whose_set(state.collect_state(project), cfg.scenario_name, n)
    # A collect before this one that was cut short could not file what it
    # left, and its progress file, the record of that, is about to go.
    leftovers.adopt(project)
    # Where the run stands, for whoever asks while it runs — `status` reads
    # it. Written before the first iteration and after the last, with why
    # when it ended badly.
    progress = runner.Progress(project / runner.PROGRESS_FILE)
    # Which investigation the run is inside, None for none: `status` reads it
    # to tell the investigation's collect from one outside it (#498).
    progress.state["hunt"] = n
    # The temporary markers in the code, which the build on the phone must
    # have for the set to hold them (#393). Gradle mode builds it from the code.
    planted = _planted(cfg, project, device) if mode in ("launch", "command") else None

    _note_local(cfg)
    notes = _anchor_notes(cfg, project)
    for said in _anchors_before(notes):
        print(f"[!] {said}", file=sys.stderr)
    # What a gradle round's kept traces of a test that failed are read for.
    looked = _end_looked_for(cfg, notes) if mode == "gradle" else None
    if mode == "gradle" and (args.iterations is not None or "iterations" in section):
        # The count lives in the benchmark's own measureRepeated, and every
        # trace it writes is gathered. Said, because `-n 1` is the advice for
        # a first run in the other two modes, and here it would buy a whole
        # round while looking like one iteration.
        print(f"[!] {'-n' if args.iterations is not None else 'runner.iterations'} "
              f"does not reach the macrobenchmark: it runs as many iterations "
              f"as its own measureRepeated asks for, and every trace it writes "
              f"is collected.", file=sys.stderr)
    aside: list[Path] = []

    def set_aside(d: Path) -> None:
        aside.append(d)
        if whose is not None:
            hunt_mod.record_traces(project, d, n=whose)

    try:
        results = runner.collect(
            package=str(package),
            out_dir=out_dir,
            iterations=iterations,
            section=section,
            device=str(device) if device else None,
            name=cfg.scenario_name,
            log=lambda m: print(m, file=sys.stderr),
            # The set pushed aside is filed under the investigation that
            # recorded it: inside one, the previous round — its baseline, and
            # what the next report is compared against. One recorded outside
            # it stays out of its record, whoever pushes it aside.
            on_set_aside=set_aside,
            progress=progress.update,
            planted=planted,
            # A round of one keeps the trace it stops on (`runner.judge`).
            check_first=lambda trace: _scenario_ran(cfg, trace, args, kept=iterations == 1),
            check_unmeasured=lambda trace: _crashed_in(cfg, trace, args),
            check_failed=(None if looked is None else
                          lambda traces: _end_reached(cfg, traces, looked, args)),
            gradle_log=project / runner.GRADLE_LOG,
            # When echolot last launched the app, and each launch of this
            # round for the next to know: an install after the last one
            # makes repeat 1 the first launch since (#1130). Where the log
            # knows no launch, an install after its first line may be (#1307).
            last_launch=runner.last_launch(recorder.read(), str(package)),
            on_launch=lambda at: recorder.note(
                launched={"package": str(package), "at": round(at, 3)}),
            log_began=runner.log_began(recorder.read()),
        )
    except KeyboardInterrupt:
        # Ctrl-C, or Stop in `echolot ui`, which asks the same way. The
        # runner has unwound by now: the phone is put back and the traces
        # pulled are on disk. What is left to say is how far it got, in one
        # line; a traceback through subprocess was the last thing a person
        # saw (#484). The progress file is left unfinished on purpose:
        # `status` reads that, with the process gone, as interrupted.
        print(f"\n{_interrupted_line(progress.state, out_dir, project, aside)}",
              file=sys.stderr)
        recorder.failed("interrupted")
        _note_cooled(progress.state)
        _say_left(project, progress.state, "stopped")
        return 130
    except runner.RunnerError as e:
        print(f"collection error: {e}", file=sys.stderr)
        # The log is what `reflect` reads after the session, the file is
        # what `status` reads during it, and both lead with the gist: the
        # line that names the cause, and the hint when there is one. The
        # first line alone was "the scenario command returned 1:" after
        # every gradle failure, and the log's 800 characters ran out in the
        # middle of gradle's output, before the hint.
        said = str(e).strip()
        recorder.failed(f"collection error: {e.gist}"
                        + ("" if said == e.gist else f"\n{said}"))
        # Where a macrobenchmark round that failed kept the traces it wrote,
        # for the start page of `echolot ui` to offer them to Analyse trace
        # files.
        kept = {"kept": str(e.kept)} if e.kept is not None else {}
        # And what its traces of each test that failed say of the scenario's
        # end, for the page to say beside them.
        if e.reached:
            kept["reached"] = e.reached
        progress.update(finished=time.time(), exit=2, error=e.gist, **kept)
        _say_left(project, progress.state, "failed")
        return 2
    # The recordings that were stopped for a cold start and did not start
    # cold (#523): set aside under names of their own, and out of the set,
    # of every count below and of the paths printed.
    aside = [r for r in results if r.get("aside")]
    results = [r for r in results if not r.get("aside")]
    progress.update(finished=time.time(), exit=0, traces=len(results))
    _note_cooled(progress.state)
    # The traces the scenario's failed rounds kept to explain their
    # failure are of no further use from now on (#1392).
    leftovers.passed(project, cfg.scenario_name)

    # `TotalTime: 0` is the system saying it timed no start — the activity
    # was already in front, and nothing was launched. It used to go into the
    # spread below as a divisor, and the ZeroDivisionError came after the
    # traces were pulled and before their paths were printed.
    timed = [r.get("total_time_ms") for r in results
             if isinstance(r.get("total_time_ms"), int)]
    times = [t for t in timed if t > 0]
    # Without a stop between repeats, the app was still in front and nothing
    # started: the traces look recorded and hold no launch (#593). The
    # account beside each says so, and `next` leaves them out (#856).
    idle = [r for r in results if r.get("no_launch")]
    if idle:
        names = ", ".join(r["path"].name for r in idle)
        one = len(idle) == 1
        print(f"\n[!] {len(idle)} of {len(results)} repeats started nothing: with "
              f"runner.reset_policy: none the app was still in front, and "
              f"{'this trace holds' if one else 'these traces hold'} no "
              f"launch ({names}). Leave {'it' if one else 'them'} out of "
              f"analyze{', as the `next` line of `echolot status` does' if len(idle) < len(results) else ''}, "
              f"or record cold starts with reset_policy: force-stop.",
              file=sys.stderr)
    elif len(times) < len(timed):
        print(f"\nam start -W: {len(timed) - len(times)} of {len(timed)} "
              f"launches report TotalTime: 0 — the system timed no start "
              f"there, usually because the activity was already in front.",
              file=sys.stderr)
    # Over the set alone. A spread over warm starts and cold ones was two
    # kinds of start, and was put down to the device (#404); those are set
    # aside now, and what spread is left is the device's.
    if len(times) > 1:
        spread = (max(times) - min(times)) / min(times) * 100
        print(f"\nam start -W: from {min(times)} to {max(times)} ms "
              f"(spread {spread:.0f}%)", file=sys.stderr)
        for line in _spread_note(results, spread, runner.WARMUP.read(section)
                                 if mode in ("launch", "command") else 0):
            print(line, file=sys.stderr)
    if aside:
        print(f"\n[!] {_aside_said(aside, len(results), iterations)}", file=sys.stderr)
    # Where the launches ended, when not all of them on the activity started
    # (#909).
    elsewhere = runner.activities_said(results, anchors=_anchors_of(cfg))
    if elsewhere:
        print(f"\n[!] {elsewhere[0].upper()}{elsewhere[1:]}.", file=sys.stderr)

    for r in results:
        print(r["path"])
    if n is not None:
        hunt_mod.touch(project, collect=True, n=n)
    return 0


def _anchors_of(cfg: Config) -> tuple[str | None, str] | None:
    """The start and end anchors of a scenario cut by them, for what
    `collect` says of a launch that went on to another activity (#1441): the
    start None where the scenario names none. None for a window the scenario
    names, the launch's or the whole trace, and for one with no end anchor."""
    if cfg.scenario_window or cfg.scenario_end == NO_ANCHOR:
        return None
    start = cfg.scenario_start
    return (None if start == NO_ANCHOR else start), cfg.scenario_end


def _say_left(project: Path, stood: dict[str, Any], how: str) -> None:
    """A round that ended badly filed with what it wrote (`leftovers.ended`),
    and the last word of `collect`: what the rounds that ended so left, of
    no further use, and the command that deletes it (#1392). Nothing is
    deleted here."""
    leftovers.ended(project, stood, how)
    try:
        found = leftovers.find(project)
    except OSError:
        return
    said = leftovers.lines(found, project, command=_clean_command(project))
    if said:
        print("\n" + "\n".join(said), file=sys.stderr)
    recorder.note(left_files=found.files, left_bytes=found.size, held_files=sum(i.files for i in found.held))


def _clean_command(project: Path) -> str:
    """`echolot clean`, with the project named where it is not the
    working directory's."""
    try:
        here = Path.cwd().resolve()
    except OSError:
        here = None
    return ("echolot clean" if here is not None and project.resolve() in (here, *here.parents)
            else f"echolot clean --into {shlex.quote(str(project))}")


def _note_cooled(stood: dict[str, Any]) -> None:
    """What each kept launch of a set that ended well or was stopped waited
    for the phone to cool, in seconds, 0 where it did not need to, noted in
    the run log as `cooled_s` where the set's launches wait: what the start
    page says the next set may wait (`check.cool_s`)."""
    from . import runner
    if runner.COOL in (stood.get("stages") or ()):
        recorder.note(cooled_s=[round(float((t.get("cooled") or {}).get("s") or 0.0), 1)
                                for t in stood.get("took") or () if isinstance(t, dict)])


def first_since_install(reports: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """The repeats of a set `collect` recorded as the first launch since the
    app was installed (#1130), each with its trace, its repeat, when the app
    was installed as the phone printed it, and its window: `report.json`'s
    `first_since_install`, which the report names. Read from the account
    beside each trace, and so for a trace taken from the cache too."""
    from . import runner
    out = []
    for r in reports:
        rec = runner.launch_record(Path(r["trace"])) or {}
        if isinstance(rec.get("first_since_install"), str):
            out.append({"trace": r["trace"], "repeat": rec.get("repeat"),
                        "installed_at": rec["first_since_install"],
                        "window_ms": (r.get("window") or {}).get("duration_ms")})
    return out


def started_apart(reports: list[dict[str, Any]]) -> dict[str, Any] | None:
    """The repeats of a set that found the app in another state than most
    of the set before their recording (#1133): `report.json`'s
    `app_at_start`, which the report names. `most` is the state most
    repeats found, with the activity in front where one was and how many
    repeats; `apart` each other repeat, with its trace, its repeat, what it
    found and its window. None where fewer than two repeats say, or all
    found the same.

    Only a command round with `reset_policy: none` keeps it: such a round
    records the app as the run before left it, and its first repeat, after
    an install or after another scenario, can find it stopped where the
    rest find it in front. Read from the account beside each trace, and so
    for a trace taken from the cache too."""
    from collections import Counter

    from . import recording, runner
    seen = []
    for r in reports:
        state = recording.read(Path(r["trace"])).get("app_at_start")
        if state is None:
            continue
        rec = runner.launch_record(Path(r["trace"])) or {}
        activity = rec.get("resumed_at_start")
        seen.append((r, rec, (state, activity if isinstance(activity, str) else None)))
    counts = Counter(key for _, _, key in seen)
    if len(seen) < 2 or len(counts) < 2:
        return None
    # Ties go to the state met first: the earliest repeat's.
    top = max(dict.fromkeys(key for _, _, key in seen), key=lambda k: counts[k])
    return {
        "most": {"state": top[0], "activity": top[1], "repeats": counts[top]},
        "apart": [{"trace": r["trace"], "repeat": rec.get("repeat"),
                   "state": key[0], "activity": key[1],
                   "window_ms": (r.get("window") or {}).get("duration_ms")}
                  for r, rec, key in seen if key != top],
    }


def _spread_note(results: list[dict], spread: float, warmup: Any) -> list[str]:
    """What `collect` says under the spread of the set's `am start -W` times.

    A set whose first repeat was the first launch since the app was
    installed says so (#1130): in a field run it was 300–400 ms slower than
    the rest in every round, and the wide spread it made was put down to the
    device. Where the rest hold together without it, the device is not
    blamed. Where only echolot is known not to have launched the app since
    the install, repeat 1 may be that launch, and is said so (#1307). A
    round that launched the app before it without recording names
    `runner.warmup`.
    """
    from . import runner
    out: list[str] = []
    first = next((r for r in results if r.get("first_since_install")), None)
    took = first.get("total_time_ms") if first else None
    rest = [r["total_time_ms"] for r in results if r is not first
            and isinstance(r.get("total_time_ms"), int) and r["total_time_ms"] > 0]
    without = None
    if first is not None:
        line = runner.first_since_said(first["first_since_install"],
                                       first.get("first_since_maybe") is True)
        line = line[0].upper() + line[1:]
        if isinstance(took, int) and took > 0 and rest:
            line += (f": {took} ms, against {min(rest)}–{max(rest)} ms for the rest"
                     if len(rest) > 1 else f": {took} ms, against {rest[0]} ms for the other")
            without = (max(rest) - min(rest)) / min(rest) * 100
        out.append(f"{line}. `runner.warmup: 1` launches the app once before the "
                   f"round without recording it.")
    elif isinstance(warmup, int) and not isinstance(warmup, bool) and warmup > 0:
        out.append(f"`runner.warmup`: {'one launch' if warmup == 1 else f'{warmup} launches'} "
                   f"before the round {'was' if warmup == 1 else 'were'} not recorded.")
    if spread > 30:
        out.append(f"Without repeat 1 the spread is {without:.0f}%: the first launch "
                   f"since the install widens it, not the device."
                   if without is not None and without <= 30 else
                   "That spread is wide — the device is under load or has not "
                   "settled. Thresholds from such runs will be noisy.")
    return out


def _aside_said(aside: list[dict], kept: int, asked: int) -> str:
    """`collect`'s last word on the recordings it set aside as not cold (#523):
    how many, which, and whether the set is whole without them."""
    from . import runner
    k = len(aside)
    device = next((r["device"] for r in aside if r.get("device")), None)
    names = ", ".join(r["path"].name for r in aside)
    whole = (f"{'It was' if k == 1 else 'Each was'} recorded again, and the set holds "
             f"{kept} cold starts." if kept >= asked else
             f"The set holds {kept} cold start{'s' if kept != 1 else ''} of the {asked} "
             f"asked for: the {asked} re-recordings it is given were spent.")
    return (f"{k} recording{'s' if k != 1 else ''} did not start cold: the app was "
            f"stopped before {'it' if k == 1 else 'each'}, and its process was running "
            f"again by its start. Set aside, out of the set, with what collect said of "
            f"{'it' if k == 1 else 'each'} kept beside it: {names}. {whole} "
            f"`{runner.proc_starts(device)}` "
            f"says what the system started it for.")


def _whose_set(before: dict[str, Any] | None, scenario: str, inside: int | None) -> int | None:
    """The investigation the scenario's set in `.echolot/traces/` was recorded
    inside: its number, or None for a set recorded outside any.

    Read off the last collect's progress file, which says when it was this
    scenario's. A set it cannot speak for — the last collect was another
    scenario's, or an echolot that did not write `hunt` recorded it — is
    taken as this run's own, which is how every set was taken before.
    """
    if before and before.get("scenario") == scenario and "hunt" in before:
        return before["hunt"]
    return inside


def _repeat_window(cfg: Config, trace: Path, args=None) -> dict:
    """The window `analyze` would cut of a repeat `collect` just pulled, read
    in one trace_processor session. Raises what reading it raises: `NoLaunch`
    and its kinds under `window: launch`, and whatever a trace that cannot be
    read does."""
    from .analyze import _resolve_process, _setup_context, _window_info
    from .tp import TraceSession
    import io

    # What analyze would say on the way is analyze's to say: collect's output
    # keeps to the repeats.
    with contextlib.redirect_stderr(io.StringIO()), \
            TraceSession(trace, _tp_binary(args, cfg) if args is not None else None) as tp:
        procs = _resolve_process(tp, cfg.process, str(trace), scenario=cfg)
        bounds = _setup_context(tp, cfg, procs[0]["upid"], trace=str(trace))
        return _window_info(tp, cfg, procs, bounds if "defined_by" in bounds else None)


def _crashed_in(cfg: Config, trace: Path, args=None) -> str | None:
    """What `collect` says of a repeat after its first whose `am start -W`
    measured no start, with the screen on and unlocked, when the app crashed
    while it started in its trace (#1159): who, when its process ended and
    where its main thread was, and where the reason is. None when it did not,
    or when the trace cannot say.

    The first repeat's look (`_scenario_ran`) names such a crash and stops
    the round; a later repeat was judged by what `am start -W` said alone,
    "this trace may hold none", and only `analyze` named the crash. The read
    is `analyze`'s, so the crash is the one it leaves out of the set.
    """
    try:
        _repeat_window(cfg, trace, args)
    except launch_mod.Crashed as e:
        if e.process is None or e.died is None:
            return None
        return (f"{e.process} crashed while it started: {launch_mod.crash_facts(e.died)}. "
                f"{launch_mod.CRASH_LOG}")
    except (Exception, tpshell.Failed):
        return None
    return None


def _end_looked_for(cfg: Config, notes: list) -> tuple[str, str | None] | None:
    """The name a failed macrobenchmark round's kept traces are read for, and
    the end anchor it stands in for, if any.

    The scenario's end anchor, `(end, None)`; where no string of the code
    holds it and the anchor check found a name the code has that reads like
    it, the likeliest of those, `(name, end)`: an anchor the code stopped
    writing would read as an app that never got there. None for a scenario
    with no end to look for: no end, `?`, or a `window:` of its own.
    """
    from .anchors import UNPICKED
    from .config import NO_ANCHOR
    try:
        if cfg.scenario_window is not None:
            return None
        end = cfg.scenario_end
    except ConfigError:
        return None
    if end == NO_ANCHOR or end.strip() == UNPICKED:
        return None
    near = next((n.near for n in notes if n.key == "end" and n.near), None)
    return (near[0][0], end) if near else (end, None)


def _end_in(cfg: Config, trace: Path, glob: str, args=None) -> tuple[float | None, float] | None:
    """Where the app's first slice that `glob` matches began in `trace`:
    `(ms after bindApplication, ms into the recording)`, the first None
    where no `bindApplication` of the app's came before it. None where no
    slice of the app's is named so.

    One query over the slices of `project.process`, threads' and async
    alike, as `analyze` matches an anchor; no window is cut. Raises
    LookupError for a trace with no slice of that process: it cannot tell
    an app that never got there from a recording of something else.
    """
    import io

    from .names import matches_sql
    from .tp import TraceSession, sql_value

    with contextlib.redirect_stderr(io.StringIO()), \
            TraceSession(trace, _tp_binary(args, cfg) if args is not None else None) as tp:
        rows = tp.query(f"""
            WITH own AS (
                SELECT s.ts AS ts, s.name AS name FROM slice s
                LEFT JOIN thread_track tt ON tt.id = s.track_id
                LEFT JOIN thread t ON t.utid = tt.utid
                LEFT JOIN process_track pt ON pt.id = s.track_id
                JOIN process p ON p.upid = COALESCE(t.upid, pt.upid)
                WHERE p.name GLOB '{sql_value(cfg.process)}'),
            reached AS (SELECT MIN(ts) AS at FROM own WHERE {matches_sql("name", glob)})
            SELECT (SELECT COUNT(*) FROM own) AS n, (SELECT at FROM reached) AS at,
                   (SELECT MAX(ts) FROM own WHERE name = 'bindApplication'
                    AND ts <= (SELECT at FROM reached)) AS born,
                   (SELECT start_ts FROM trace_bounds) AS began""")
    row = rows[0]
    if not row["n"]:
        raise LookupError(f"no slice of {cfg.process} in {trace.name}")
    if row["at"] is None:
        return None
    at = row["at"]
    return ((at - row["born"]) / 1e6 if row["born"] is not None else None,
            (at - (row["began"] or at)) / 1e6)


def _reached_said(end: str, configured: str | None,
                  found: list[tuple[float | None, float] | None]) -> str | None:
    """The line under a failed test's kept traces (`_end_in` of each that
    could be read): every one reached `end`, and the test failed after the
    app got there; or some did not, and the app is the one to suspect. The
    times are from `bindApplication` where every trace has one, else from
    the start of each recording. `configured` is the end anchor `end`
    stands in for. None when no trace could be read.
    """
    if not found:
        return None
    n = len(found)
    reached = [f for f in found if f is not None]
    if len(reached) < n:
        said = (f"the app did not reach `{end}` in {n - len(reached)} of {n} kept traces: "
                f"the app, not the test, is the suspect")
    else:
        bound = all(f[0] is not None for f in reached)
        times = sorted(f[0] if bound and f[0] is not None else f[1] for f in reached)
        lo, hi = plain_mod.hum(times[0]), plain_mod.hum(times[-1])
        at = lo if lo == hi else f"from {lo} to {hi}"
        since = "after `bindApplication`" if bound else "into the recording"
        said = (f"the app reached `{end}` {at} {since} in {n} of {n} kept traces, and the "
                f"test failed after that: its own wait or selector is the likely cause")
    if configured is not None:
        said += f"; `{end}` is the name the code has in place of the end anchor `{configured}`"
    return said


def _end_reached(cfg: Config, traces: list[Path], looked: tuple[str, str | None],
                 args=None) -> str | None:
    """What a failed macrobenchmark test's kept traces say of the scenario's
    end (`_reached_said`), read for the name `_end_looked_for` gave. A trace
    that cannot be read is left out of the count."""
    glob, configured = looked
    found = []
    for trace in traces:
        try:
            found.append(_end_in(cfg, trace, glob, args))
        except (Exception, tpshell.Failed):
            continue
    return _reached_said(glob, configured, found)


def _scenario_ran(cfg: Config, trace: Path, args=None,
                  kept: bool = False) -> tuple[str | None, str | None]:
    """Whether the first repeat's scenario got where it was going: `(stop, note)`.

    One quick read of the trace `collect` just pulled, with the window
    `analyze` would cut (#536). The round stops when the app drew no frame in
    it, or when the end anchor opened and never closed: the scenario never
    reached its screen, and the repeats after it would record the same. An
    end anchor that did not occur at all is said and the round goes on, since
    a name that is wrong in the config reads the same. Under `window: launch`
    the round stops when the trace holds no launch of the app, with the
    reason `analyze` would give: a permission dialog that took the first
    launch takes every one after it (#810). Any other trace this cannot read
    says nothing: `analyze` will.

    `kept` is whether the trace stays when the round stops on it, as in a
    round of one repeat (`runner.judge`). One that goes with the round is
    named, and nobody is sent to read it.
    """
    try:
        window = _repeat_window(cfg, trace, args)
    except launch_mod.NoLaunch as e:
        # `window: launch` and no launch of the app in the first repeat: a
        # permission dialog that took it takes every launch until it is
        # granted, and no repeat after it would hold a window (#810).
        return (str(e) if kept else e.swept).rstrip("."), None
    except (Exception, tpshell.Failed):
        return None, None
    end = window.get("end_anchor") or {}
    if end.get("unfinished"):
        return (f"the end anchor `{end['glob']}` opened and never closed in its "
                f"recording", None)
    drawn = window.get("drawn")
    if drawn is not None and drawn.get("count") == 0:
        return (f"{window.get('process') or 'the app'} drew no frame in the scenario's "
                f"window", None)
    notes = []
    if end and end.get("matches") == 0 and not end.get("before_start"):
        near = end.get("near") or []
        held = (f"; the trace holds {', '.join(f'`{n}`' for n in near)}, which "
                f"{'reads' if len(near) == 1 else 'read'} like it" if near else "")
        notes.append(f"the end anchor `{end['glob']}` did not occur in repeat 1: the "
                     f"scenario may not have reached its end, or the name in the "
                     f"config is not the one the app writes (`echolot probe` on this "
                     f"trace says which){held}")
    boot = _boot_said(window.get("boot_receivers"))
    if boot:
        notes.append(boot)
    handed = _handover_said(window) or _trampoline_said(end)
    if handed:
        notes.append(handed)
    went_on = _after_said(window)
    if went_on:
        notes.append(went_on)
    return None, ("; ".join(notes) or None)


def _after_said(window: dict) -> str | None:
    """What `collect` says when the first repeat's app went on drawing after
    the first frame its launch window closed on, or None: the window may be
    shorter than the wait, and the report says how to end it on the content.
    """
    a = window.get("after")
    if not isinstance(a, dict) or not a.get("material"):
        return None
    frames = int(a.get("frames") or 0)
    drew = (f"drew {frames} more frame{'s' if frames != 1 else ''} over "
            f"{round(a.get('ms') or 0):,} ms" if frames else "went on working")
    return (f"repeat 1's window closed on a first frame at "
            f"{round(window.get('duration_ms') or 0):,} ms, and the app {drew} after it, "
            f"its main thread {round(a.get('main_cpu_ms') or 0):,} ms on a CPU: if the "
            f"screen was not ready at that frame, analyze says how to end the window on "
            f"the content")


def _handover_said(window: dict) -> str | None:
    """What `collect` says when the first repeat's app handed its start over
    after its first frame (#1008), or None: the window runs through it, and
    a set that ends on the first screen in some repeats measures two starts.
    """
    h = window.get("handover")
    if not h:
        return None
    first = f"`{h['from'].rsplit('.', 1)[-1]}`" if h.get("from") else "its first activity"
    then = f"`{h['to'].rsplit('.', 1)[-1]}`" if h.get("to") else "another activity"
    return (f"repeat 1 handed its start over: {first} drew the launch's first frame at "
            f"{round(h['first_frame_ms']):,} ms, and {round(h['after_ms']):,} ms later the "
            f"app went on by itself to {then}. `window: launch` runs through that launch, "
            f"{round(window.get('duration_ms') or 0):,} ms in all, and analyze says so")


def _trampoline_said(end: dict) -> str | None:
    """What `collect` says when the first repeat's window closed on the frame
    of a splash that went on by itself to another activity (#1441), or None:
    the window measured the splash, and analyze says so."""
    seen = end.get("trampoline")
    if not seen:
        return None
    said = launch_mod.trampoline_said(end["glob"], seen).rstrip(".")
    return f"repeat 1: {said[0].lower()}{said[1:]}; analyze says so too"


def _boot_said(rows: list[dict] | None) -> str | None:
    """What `collect` says when the first repeat's main thread ran the app's
    `BOOT_COMPLETED` receiver inside the window (#910), or None.

    Said once, at the first repeat: every repeat after a force-stop runs it on
    Android 15, and the report says it again with its time over the set.
    """
    if not rows:
        return None
    named = ", ".join(f"`{r['name'].split(': ', 1)[-1]}` {r['ms']} ms" for r in rows)
    return (f"repeat 1 ran the app's boot receiver on its main thread inside the "
            f"window ({named}): on Android 15 a force-stop leaves the app stopped, "
            f"and its next start is sent BOOT_COMPLETED, so every repeat stopped "
            f"before it will run it, and a user's cold start, after the system "
            f"reclaimed the process, does not. analyze names it with its time")


def _interrupted_line(state: dict, out_dir: Path, project: Path, aside: list[Path]) -> str:
    """What `collect` says when it is interrupted: how far it got, where
    the traces are, and a recording on the phone that may run on where the
    runner could not end it (`recording_left`).

    The recordings set aside as not cold are named (`not_cold`, as the runner
    told the progress): interrupted while repeat 1 was recorded again, the
    line said no trace was kept, with the warm one in .echolot/traces (#860).
    """
    left = state.get("recording_left")
    said = _how_far_line(state, out_dir, project, aside)
    return f"{said}; {left}" if left else said


def _how_far_line(state: dict, out_dir: Path, project: Path, aside: list[Path]) -> str:
    where = _shown_path(out_dir, project)
    done, total = state.get("done") or 0, state.get("iterations")
    if not total:
        # Gradle mode: the macrobenchmark drives the repeats, and its traces
        # are gathered only once it has finished.
        return ("collect interrupted while the macrobenchmark ran: no trace was "
                "collected")
    warm = [str(n) for n in state.get("not_cold") or []]
    one = len(warm) == 1
    named = (f"{'the recording' if one else f'the {len(warm)} recordings'} set aside as "
             f"not cold {'is' if one else 'are'} kept")
    if done:
        return (f"collect interrupted after {done} of {total} repeats: "
                f"{'its trace is' if done == 1 else f'their {done} traces are'} "
                f"kept in {where}" + (f"; {named} there too: {', '.join(warm)}" if warm else ""))
    before = (f"; the set that was there before is in {_shown_path(aside[0], project)}"
              if aside else "")
    if warm:
        return (f"collect interrupted before the first of {total} repeats was kept: "
                f"{named} in {where}: {', '.join(warm)}{before}")
    return f"collect interrupted before the first of {total} repeats was recorded: no trace was kept{before}"


def _anchor_notes(cfg: Config, project: Path) -> list:
    """The anchors of the scenario `collect` records that the code may not
    write (`anchors.check`); a name its last report found in the recordings
    is not among them."""
    from . import anchors
    return anchors.check(cfg, {cfg.scenario_name: state.anchors_held(project, cfg)},
                         scenarios=[cfg.scenario_name]) or []


def _anchors_before(notes: list) -> list[str]:
    """What `collect` says of the scenario's anchors before the first repeat (#500).

    The same findings `status` makes, for the scenario being recorded. Said
    and not stopped on: the round is the scenario's whatever its anchors are
    called, `analyze` cuts the window when it reads the traces, and with `?`
    a recording is how the end gets picked.
    """
    out = []
    for note in notes:
        said = note.text()
        if note.kind == "unpicked":
            said += (" — `echolot probe` on the first trace lists the slices to pick "
                     "it from, and `analyze` cuts the window once it is in echolot.yml")
        elif note.sure:
            said += (" — the traces are the scenario's whatever it is called: put "
                     "the name right in echolot.yml before `analyze`")
        else:
            said += " `echolot probe` on the first trace says which"
        out.append(said)
    return out


def _planted(cfg: Config, root: Path, device: str | None = None):
    """The code's temporary markers, with how to build them in, on `device`
    where one is named; None when it has none."""
    from . import mark as mark_mod
    from . import runner

    prefix = cfg.temp_prefix
    names = mark_mod.planted(root, prefix)
    return runner.Planted(prefix, names, _install_step(cfg, root, device)) if names else None


def _private_repo(args, target: Path):
    """(private, repository) for this run of `init`.

    `--private` or `--shared` when given, else what this clone chose last
    time. Outside a git repository there is nothing to keep from git: said,
    and the install is the usual one. `--shared` takes echolot's block out of
    the exclude file and leaves the files where they are; from then on they
    are the team's to commit.
    """
    from . import exclude as exclude_mod
    from . import hosts as hosts_mod

    asked = getattr(args, "private", None)
    if asked is False:
        repo = exclude_mod.find(target)
        if repo is None or exclude_mod.read(repo) is None:
            return False, None
        # Git reads one exclude file in every checkout of a repository. With
        # a private install in another one, the block is what keeps that
        # install from git, and taking it out from here undid a person's
        # private setup in a directory nobody ran `init` in (#608).
        others = exclude_mod.private_elsewhere(repo)
        if others:
            import textwrap
            print("\n" + textwrap.fill(
                f"≠ {repo.show()}: echolot's block stays. Git reads this file "
                f"in every checkout of the repository, and the block keeps the "
                f"private install in {', '.join(str(o) for o in others)} from "
                f"git. Here git still does not see what init wrote: `git add -f` "
                f"adds it, or `echolot init --shared` in "
                f"{'that checkout' if len(others) == 1 else 'those checkouts'} "
                f"first takes the block out for all of them.",
                width=80, initial_indent="  ", subsequent_indent="    ",
                break_on_hyphens=False, break_long_words=False))
        elif exclude_mod.remove(repo):
            print(f"\n  ↓ {repo.show()}: echolot's block taken out — what a private "
                  f"install wrote is still here, and git sees it now")
        return False, None
    if not (asked or hosts_mod.load_private(target)):
        return False, None
    repo = exclude_mod.find(target)
    if repo is None:
        print("\n  · --private: this directory is not inside a git repository, so "
              "there is nothing to keep from\n    git — installing as usual")
        return False, None
    return True, repo


def _private_targets(target: Path, chosen: list) -> list[Path]:
    """Every file a private `init` may write, to ask git which of them it tracks."""
    root = target / ".claude"
    files = [root / layer.merged_into(src.relative_to(layer.CLAUDE_DIR).as_posix(), True)
             for src in layer.template_files()]
    files.append(root / layer.LAYER_MANIFEST)
    files += [target / h.path for h in chosen if h.path and h.key != "claude"]
    return files


def _keep_from_git(repo, patterns: list[str], left: list[str] = ()) -> None:
    """Write the block, and say whether git sees anything of the install.

    `left` names the tracked files a shared install changed here, with more
    than echolot's edit in them: git still shows them, and the closing line
    says so rather than that git sees none of it (#929).
    """
    from . import exclude as exclude_mod
    # The block is written anew on every private `init`, so that a path no
    # release installs any more drops out. With a private install in another
    # checkout, the same file keeps that one from git as well, and its paths
    # stay (#608).
    others = exclude_mod.private_elsewhere(repo)
    if others:
        patterns = (exclude_mod.read(repo) or []) + patterns
    said = exclude_mod.write(repo, patterns)
    print(f"\n  {said}")
    shared = exclude_mod.checkouts(repo) if not said.startswith("!") else []
    if shared:
        import textwrap
        print(textwrap.fill(
            f"Git reads this file in every checkout of the repository, so the "
            f"same paths are hidden in the "
            f"{'other checkout' if len(shared) == 1 else f'{len(shared)} other checkouts'} "
            f"too: "
            f"{', '.join(str(c) for c in shared)}.",
            width=80, initial_indent="  ", subsequent_indent="  ",
            break_on_hyphens=False, break_long_words=False))
    if said.startswith("!"):
        return
    # Asked of git: a block written is not a block that matches (#738).
    seen = exclude_mod.unseen(repo, layer.kept_from_git(repo.project))
    if seen:
        print(f"  ! git still sees what init wrote here "
              f"({seen[0].relative_to(repo.project).as_posix()}): {repo.show()} does not\n"
              f"    keep it from git. `git check-ignore -v` on that path says which "
              f"line decides.")
        return
    if left:
        import textwrap
        print(textwrap.fill(
            f"! git still shows {' and '.join(left)} changed here: a shared install "
            f"added echolot's part, and other changes stand beside it, so "
            f"{'it was' if len(left) == 1 else 'they were'} left as "
            f"{'it is' if len(left) == 1 else 'they are'}. Take echolot's part out by "
            f"hand (`git diff` shows it); git sees nothing else of the install.",
            width=80, initial_indent="  ", subsequent_indent="    ",
            break_on_hyphens=False, break_long_words=False))
        return
    print("  A private install: git sees none of it in this clone. "
          "`echolot init --shared`\n  hands it to the team.")


PLUGIN_WAYS = """\
The plugin, for the agent you use:
  Claude Code  claude plugin marketplace add grishan0v/echolot
               claude plugin install echolot@echolot
  Codex        codex plugin marketplace add grishan0v/echolot
               codex plugin add echolot@echolot
  Cursor       echolot plugin cursor, then restart Cursor. With the plugin in
               Claude Code there is nothing to do: Cursor loads it from there."""


def cmd_plugin(args) -> int:
    """The plugin for each agent; `cursor` copies this echolot's into Cursor.

    Claude Code and Codex install it from the marketplace in this repository,
    and `echolot plugin` says how. Cursor takes a copy in its folder for local
    plugins, which four shell commands used to make (#399).
    """
    if args.host is None:
        print(PLUGIN_WAYS)
        line = plugin.stale_line()
        if line:
            print(f"\ncursor: {line}")
        return 0
    try:
        done = plugin.install()
    except plugin.Refused as e:
        print(f"error: {e}.", file=sys.stderr)
        recorder.failed(str(e))
        return 2
    except OSError as e:
        if sandbox.host() != sandbox.CURSOR:
            raise
        # Cursor's sandbox lets a command write in the project only, and
        # refuses any .cursor/ it did not make (#204).
        said = (f"Cursor's sandbox did not let echolot write "
                f"{plugin.shown(plugin.cursor_copy())} ({e}). Run `echolot plugin "
                f"cursor` in a terminal, or approve running it outside the sandbox "
                f"when Cursor asks")
        print(f"error: {said}.", file=sys.stderr)
        recorder.failed(said)
        return 2
    where = plugin.shown(done["copy"])
    if done["before"]:
        instead = f", in place of {done['before']}'s"
    elif done["replaced"]:
        instead = ", in place of an earlier copy"
    else:
        instead = ""
    print(f"copied the plugin of echolot {recorder.version()} into {where}{instead}")
    print('restart Cursor, or run "Developer: Reload Window" in it: it loads the '
          "plugin's skills at the start, and /echolot is the door")
    if done["claude_code"]:
        print(f"Claude Code has the echolot plugin installed and enabled, and Cursor "
              f"loads that one too: one of the two is enough. To keep Claude "
              f"Code's, delete {where}")
    recorder.note(cursor_plugin=recorder.version(), replaced=done["before"])
    return 0


def cmd_init(args) -> int:
    """Installs the .claude/ layer into a project.

    The template ships with the package rather than living in the application
    repository: knowledge of how to use the tool belongs to the tool. What ends
    up in the project is a copy you can edit and commit — for your modules,
    your paths, your style.

    Idempotent, and the one command a person has to know. First time: the
    layer goes in. Any later time: files untouched since install are brought
    up to date, files the project edited are left alone unless `--all`,
    and the environment is checked (`doctor -q`). It ends with the next step,
    the same line `echolot` with no arguments prints.

    It also puts `.echolot/` and `local.yml` into the project's .gitignore at
    a git root, and says which two lines to add anywhere else — see
    `ignore.py` for why that is init's job and not the reader's.

    Which agents it points at: `--for` when given, else the choice this
    project saved in `.echolot/hosts.json`, else what the tree shows evidence
    of — and on a terminal, a picker that starts from that.

    One file is not a copy of ours: `.claude/settings.json` is the project's,
    and echolot only adds its permission to it. See `layer.MERGED`.

    One layer it does not touch at all: one a newer echolot wrote. It says
    so, names the upgrade, and exits 1 having written none of the above —
    see `layer.ahead` for what it used to do instead.

    `--private` installs the same files for this clone alone: every path it
    writes goes into the repository's own ignore file, and no file git
    tracks is written. See `exclude.py`.
    """
    # The project `main` resolved: `--into`, else the one whose echolot.yml
    # is here or above. From `app/` of a project already set up, init put a
    # second layer into `app/` and said to write a second echolot.yml there
    # (#836).
    found = _where(args)
    target = found.folder
    if not target.is_dir():
        print(f"no such directory: {args.into or target}", file=sys.stderr)
        return 2
    if found.found == "above":
        print(f"[i] the project is {target}, where its echolot.yml is: the layer goes "
              f"there — --into names another folder", file=sys.stderr)

    from . import hosts as hosts_mod

    spec = getattr(args, "for_hosts", None)
    chosen = hosts_mod.parse(spec, hosts_mod.load_choice(target)) if spec else None
    if spec and chosen is None:
        print(f"unknown client in --for {spec!r}. There is: "
              f"{', '.join(h.key for h in hosts_mod.HOSTS)}, or `all`",
              file=sys.stderr)
        return 2
    if chosen is not None and hosts_mod.both_layers(chosen):
        print("--for names both `claude` and `plugin`: the .claude/ layer and "
              "the plugin bring the same skills, and Claude Code would load "
              "them twice. Choose one.", file=sys.stderr)
        return 2

    # Before the first write, and whatever the flags say: `--all` is about
    # files edited here, not about undoing a teammate's upgrade. None of
    # what `init` writes is written — not the layer, not the .gitignore
    # lines, not the pointers for other agents, not the saved choice of
    # agents — because the release that wrote the layer may write every one
    # of them differently, and this one cannot know how. The line that says
    # why is the same one `status` and `doctor` print.
    if layer.ahead(target):
        verdict, line = layer.one_line(target)
        said = ("init: refused — .claude/, .gitignore and the pointers for "
                "other agents are left as they are.\n" + line)
        print(said, file=sys.stderr)
        recorder.note(layer=verdict)
        recorder.failed(said)
        return 1

    if chosen is None:
        # What the project chose last time, when it chose: declining Claude
        # Code is a state, and detecting afresh on every run put it back.
        chosen = hosts_mod.starting_set(target)
        # Two gates, both required. The parser is the only thing that turns
        # `interactive` on, so the self-check's bare Namespace can never
        # prompt; and even then there has to be a terminal on both ends.
        if getattr(args, "interactive", False) and hosts_mod.interactive(sys.stdout):
            chosen = hosts_mod.pick(
                chosen, found={h.key for h in hosts_mod.detect(target)})
    from . import exclude as exclude_mod
    private, repo = _private_repo(args, target)
    hosts_mod.save_choice(target, chosen, private=private)

    # Before the layer, and whatever client was chosen: the traces and the
    # machine-local config are echolot's own leavings, and a repository is
    # where they must not end up. A private install keeps them in its block,
    # with echolot.yml, which setup writes later: a pattern works before its
    # file exists.
    hidden: list[str] = []
    tracked: set[Path] = set()
    still: list[str] = []
    if private:
        hidden = [repo.pattern(target / ".echolot", directory=True),
                  repo.pattern(target / "local.yml"), repo.pattern(target / "echolot.yml")]
        tracked = exclude_mod.tracked(repo, _private_targets(target, chosen))
        # What a shared install before it added to the team's files: put
        # back as committed where that is all that changed, named where not,
        # and a file it created with nothing else in it kept from git (#929).
        taken, still, made = exclude_mod.shared_edits(repo)
        for name in taken:
            print(f"\n  ↓ {name}: what a shared install added is taken out — it is "
                  f"as the last commit has it again")
        hidden += [repo.pattern(f) for f in made]
    else:
        from . import ignore as ignore_mod
        ignored = ignore_mod.ensure(target)
        if ignored:
            print(f"\n  {ignored}")

    if not any(h.key == "claude" for h in chosen):
        if layer.audit(target) is not None:
            # An earlier init put it in. It is left exactly as it is: the
            # files may be what teammates without the plugin work from, and
            # `echolot` says what to do about them.
            print("\n" + layer.one_line(target)[1])
        elif any(h.key == "plugin" for h in chosen):
            print("\nThe skills come with the echolot plugin — .claude/ stays "
                  "out of this project.")
        else:
            print("\nClaude Code not selected — .claude/ stays out of this project.")
        whole, rule = layer.install_pointers(target, chosen,
                                             force=getattr(args, "force", False),
                                             tracked=tracked)
        if private:
            _keep_from_git(repo, hidden + [repo.pattern(f) for f in whole], still)
        # `--for all` beside the plugin used to mean `.claude/` too; the rest
        # is named instead, so following the line keeps the plugin alone.
        rest = ",".join(h.key for h in hosts_mod.every([h.key for h in chosen]))
        print("\nAny agent: `echolot guide`. The choice is kept — a plain "
              "`echolot init` points at\nthe same agents again; `--for` "
              f"changes it, and `echolot init --for {rest}` adds the rest.")
        recorder.note(hosts=[h.key for h in chosen], layer="skipped")
        return _init_finish(args, target, chosen, rule)

    root = target / ".claude"
    before = layer.audit(target)
    states = {r["file"]: r["state"] for r in (before or {}).get("rows", [])}

    written, updated, same, kept, overwritten = [], [], [], [], []
    folded, unmergeable, left = [], [], []
    installed: dict[str, str] = {}
    for src in layer.template_files():
        rel = src.relative_to(layer.CLAUDE_DIR).as_posix()
        # The file it lands in: settings.json is merged into
        # settings.local.json when private. Named that way in what is printed.
        dst = root / layer.merged_into(rel, private)
        shown = dst.relative_to(root).as_posix()
        was = states.get(rel)
        if dst in tracked:
            left.append((shown, layer.contribution(src) if rel in layer.MERGED else None))
            continue
        if dst.exists():
            if rel in layer.MERGED:
                # settings.json belongs to the project — its hooks, its
                # plugins, its own permissions. echolot adds a line to it and
                # copies nothing over it, `--all` included: the flag says
                # "overwrite the copies of my files", not "throw away yours".
                verdict, text = layer.merge(src, dst)
                if verdict == "current":
                    same.append(shown)
                elif verdict == "unreadable":
                    unmergeable.append((shown, layer.contribution(src)))
                else:
                    dst.write_text(text, encoding="utf-8")
                    folded.append(shown)
                continue
            if was == "current":
                same.append(rel)
                installed[rel] = layer.sha(src)
                continue
            if was is None and layer.sha(dst) == layer.sha(src):
                # Nothing to judge by — `audit` knows no file's state when
                # neither SKILL.md nor a manifest is there — and the file is
                # the template's byte for byte. Called `differs`, it was kept and
                # offered to `--all` for nothing.
                same.append(rel)
                installed[rel] = layer.sha(src)
                continue
            # Untouched since install and the template moved on: ours to
            # update, no flag needed. Anything the project may have edited
            # (customised, conflict, or differs with no manifest to tell)
            # waits for --all.
            if was == "stale":
                updated.append(rel)
            elif not args.force:
                kept.append(rel)
                continue
            else:
                overwritten.append(rel)
        dst.parent.mkdir(parents=True, exist_ok=True)
        dst.write_bytes(src.read_bytes())
        if rel not in updated:
            written.append(shown)
        installed[rel] = layer.sha(src)

    for rel in written:
        flag = "!" if rel in overwritten else "+"
        print(f"  {flag} .claude/{rel}" + (
            "  (was edited in the project — overwritten, carry the edits over)"
            if rel in overwritten else ""))
    for rel in updated:
        print(f"  ↑ .claude/{rel} (updated)")
    for rel in folded:
        print(f"  ↑ .claude/{rel} (echolot's permission added; the rest of "
              f"the file is the project's and was kept)")
    for rel, wanted in unmergeable:
        print(f"  ! .claude/{rel} is not valid JSON — left alone rather than "
              f"replaced.\n      Merge this into it by hand: {wanted}")
    if same and (written or updated or kept):
        for rel in same:
            print(f"  = .claude/{rel} (current)")
    elif same:
        print(f"  = {len(same)} files current")
    for rel in kept:
        print(f"  ≠ .claude/{rel} (already there and {states.get(rel, 'differs')}, "
              f"untouched)")
    for shown, wanted in left:
        print(f"  ≠ .claude/{shown} (tracked by git — a private install leaves it "
              f"alone)" + (f"\n      Merge this into it by hand: {wanted}" if wanted else ""))

    manifest = root / layer.LAYER_MANIFEST
    if (written or updated or same or folded) and manifest not in tracked:
        # Only what was verified against the template goes into the manifest;
        # a file left untouched keeps whatever the old manifest said about it.
        layer.write_manifest(root, installed)

    # Only the kept files that may be behind the package are worth `--all`:
    # edited here and changed there since (conflict), or with nothing to say
    # which (differs). A customised one is behind nothing — the edit is the
    # whole difference — and pointing `--all` at it offered to throw the edit
    # away for no gain.
    behind = [rel for rel in kept if states.get(rel, "differs") in layer.BY_ALL]
    if behind:
        # `--all` does not choose, so the customised ones are named as well:
        # they go with the rest, which is part of what the person is asked.
        import textwrap
        also = len(kept) - len(behind)
        print("\n" + textwrap.fill(
            f"{len(behind)} file(s) above differ from the package's, and the "
            f"difference may be an edit made here; they were kept. `echolot "
            f"init --all` overwrites them"
            + (f", and the {also} customised one(s) with them" if also else "")
            + " — ask whoever edited them first, and carry the edits over from "
              "git after.", width=80, break_on_hyphens=False,
            break_long_words=False))

    whole, rule = layer.install_pointers(target, chosen, force=getattr(args, "force", False),
                                         tracked=tracked)
    if private:
        # Every file of the layer that is here and not the team's, the
        # manifest, and what the pointers wrote whole.
        ours = [root / layer.merged_into(src.relative_to(layer.CLAUDE_DIR).as_posix(), True)
                for src in layer.template_files()] + [manifest]
        _keep_from_git(repo, [repo.pattern(f) for f in ours
                              if f.exists() and f not in tracked]
                       + [repo.pattern(f) for f in whole] + hidden, still)
    recorder.note(hosts=[h.key for h in chosen], private=private)
    if before is None:
        print("\nLayer installed.")
    elif written or updated or folded:
        print("\nLayer updated.")
    elif kept or unmergeable:
        apart = [f"the {len(kept)} kept above"] if kept else []
        apart += [f".claude/{rel}, which needs a hand" for rel, _ in unmergeable]
        print(f"\nLayer current, apart from {' and '.join(apart)}.")
    else:
        print("\nLayer is current.")
    if not private:
        _say_ignored(target, [root / src.relative_to(layer.CLAUDE_DIR).as_posix()
                              for src in layer.template_files()] + [manifest])
    recorder.note(written=len(written), updated=len(updated), kept=len(kept),
                  overwritten=len(overwritten), merged=len(folded),
                  unmergeable=[rel for rel, _ in unmergeable])
    return _init_finish(args, target, chosen, rule)


def _say_ignored(target: Path, files: list[Path]) -> None:
    """After a shared install: which of its files git ignores, and by which line.

    A shared layer is the team's only through git. A `.gitignore` with
    `.claude` in it took every file, while `init` listed each as written and
    said the layer was installed, so nothing reached the team and nothing
    said so (#1110). Asked of git, as `init --private` asks it the other way
    round. Nothing is said where git ignores none of them, outside a
    repository, or where git cannot be asked; a line of echolot's own block,
    left for another checkout's private install, is said where `--shared`
    leaves it, and not again here.
    """
    import os
    import textwrap

    from . import exclude as exclude_mod
    repo = exclude_mod.find(target)
    files = [f for f in files if f.is_file()]
    if repo is None or not files:
        return
    rules = exclude_mod.ignored_by(repo, files) or {}
    ours = set(exclude_mod.read(repo) or [])
    rules = {f: r for f, r in rules.items()
             if not (r.source == repo.exclude and r.pattern in ours)}
    if not rules:
        return
    by: dict = {}
    for f, r in rules.items():
        by.setdefault(r, []).append(f)

    def where(r) -> str:
        try:
            shown = os.path.relpath(r.source, target)
        except ValueError:
            shown = str(r.source)
        if shown.startswith(".." + os.sep + ".." + os.sep):
            shown = str(r.source)
        return f"`{Path(shown).as_posix()}` (line {r.line}: `{r.pattern}`)"

    def names(group: list[Path]) -> str:
        rel = sorted(f.relative_to(target).as_posix() for f in group)
        if len(rel) <= 3:
            return ", ".join(rel)
        common = os.path.commonpath(rel)
        return f"the {len(rel)} files under {common}/" if common else f"{len(rel)} files"

    whole = len(rules) == len(files)
    if whole and len(by) == 1:
        said = f".claude/ is ignored by {where(next(iter(by)))}."
        what = "it"
    else:
        said = (".claude/ is ignored: " if whole else "git ignores part of .claude/: ") + \
            "; ".join(f"{names(group)} by {where(r)}" for r, group in by.items()) + "."
        what = "it" if whole else ("that file" if len(rules) == 1 else "those files")
    lines = "that line is" if len(by) == 1 else "those lines are"
    added = "the files are" if whole else ("it is" if len(rules) == 1 else "they are")
    said += (f" The layer is installed in this checkout, but the team gets {what} "
             f"only if {added} added with `git add -f`, or {lines} narrowed. "
             f"`init --private` keeps it out of git on purpose.")
    print("\n" + textwrap.fill("! " + said, width=80, subsequent_indent="  ",
                               break_on_hyphens=False, break_long_words=False))
    recorder.note(ignored_by_git=len(rules))


def cmd_clean(args) -> int:
    """What recordings that failed or were stopped left that is of no
    further use, listed and deleted on a yes: see leftovers.py.

    Its own verb, shaped as `uninit` is: the list first, then a question on
    a terminal that counts its entries, `--yes` anywhere else, `--dry-run`
    for the list alone. The traces a failed round kept to explain its
    failure, and the part of a set a stopped round recorded, wait for a
    round of its scenario to pass; `--all` takes them now.
    """
    project = _where(args).folder
    last = state.collect_state(project)
    if last and last.get("status") == "running":
        said = ("clean: a collect is recording here now, and what it writes is not a leftover "
                "yet. Nothing deleted; run it again once that round has ended.")
        print(said, file=sys.stderr)
        recorder.failed(said)
        return 1
    found = leftovers.find(project, everything=bool(getattr(args, "force", False)))
    if not found.offered:
        print("Nothing left over by a recording that failed or was stopped: nothing to delete.")
        for line in leftovers.lines(found, project, command=None):
            print(line)
        leftovers.tidy(project, found.absent)
        recorder.note(clean="nothing", held_files=sum(i.files for i in found.held))
        return 0
    for line in leftovers.lines(found, project, command=None):
        print(line)
    n, size = len(found.offered), leftovers.size_text(found.size)
    if getattr(args, "dry_run", False):
        again = "echolot clean --all --yes" if getattr(args, "force", False) else "echolot clean --yes"
        print(f"\nNothing deleted: --dry-run. `{again}` deletes the {n} above.")
        recorder.note(clean="dry-run", left_files=found.files, left_bytes=found.size)
        return 0
    if not getattr(args, "yes", False):
        from . import hosts
        if getattr(args, "interactive", False) and hosts.interactive(sys.stdout):
            try:
                answer = input(f"\nDelete these {n} item{'s' if n != 1 else ''} ({size})? [y/N] ").strip().lower()
            except (EOFError, KeyboardInterrupt):
                answer = ""
            if answer not in ("y", "yes"):
                print("Nothing deleted.")
                recorder.note(clean="declined")
                return 0
        else:
            said = ("clean: nothing deleted — there is no terminal to ask on. "
                    "`echolot clean --yes` deletes what is listed above")
            sys.stdout.flush()
            print(f"\n{said}", file=sys.stderr)
            recorder.failed(said)
            return 1
    failed = leftovers.remove(project, found.offered, absent=found.absent)
    sys.stdout.flush()
    for item, why in failed:
        print(f"  ! {leftovers.shown(item, project)}: not deleted — {why}", file=sys.stderr)
    gone = [i for i in found.offered if i not in {f for f, _ in failed}]
    print(f"\nDeleted {sum(i.files for i in gone)} file{'s' if sum(i.files for i in gone) != 1 else ''} "
          f"({leftovers.size_text(sum(i.size for i in gone))})"
          + (f"; {len(failed)} not, above." if failed else "."))
    recorder.note(clean="deleted", deleted_files=sum(i.files for i in gone), failed=len(failed))
    return 1 if failed else 0


def cmd_uninit(args) -> int:
    """`init` backwards, and the markers with it: see uninit.py."""
    from . import uninit
    return uninit.run(_where(args), args)


def _init_finish(args, target: Path, chosen: list, rule: str | None) -> int:
    """How every `init` ends, whichever clients it chose.

    The self-check and the `next` line used to close only the run that
    installed `.claude/`: `--for plugin`, `codex` or `cursor` checked
    nothing, printed no next step, and `--no-doctor` had nothing to skip,
    while the help promised all three for every run.
    """
    from .tp import toolchain_info
    # The environment, briefly, and where to go from here. The doctor lines
    # are the ones `doctor -q` prints, three or four where Codex is used; a
    # failure is said and the exit code carries it, but the layer is installed
    # regardless — a broken trace_processor is not a reason to leave the
    # project without the skill.
    #
    # The trace_processor checked is the one `analyze` would run in the
    # project just installed into, chosen the way `doctor` chooses it: the
    # flag, then `toolchain.tp_binary` from the echolot.yml there and the
    # local.yml beside it, then the pin. This check used to take the flag or
    # the pin and nothing else, so a project whose local.yml named its own
    # binary was vouched for on one its reports never touched. The files are
    # the project's, not the working directory's: `--into` can name a
    # project somewhere else.
    if not getattr(args, "no_doctor", False):
        print()
        cfg, _ = _binary_config(argparse.Namespace(
            config=str(target / "echolot.yml"), local=None,
            tp_binary=getattr(args, "tp_binary", None)), "doctor checks", said_last=True)
        tp_binary, source = _tp_binary_source(args, cfg)
        code, ran = _doctor_quiet(args, toolchain_info(tp_binary, source),
                                  project=target, origin=_binary_origin(source, cfg))
    else:
        code, ran = 0, False
    # A config that does not load ends the run, whatever comes first: the
    # layer is in, and nothing that reads the file can work here yet. It
    # used to be said only where it was the next step, after "Layer
    # installed." and an exit 0 that read as a project ready to work on
    # (#1248). Exit 2, as `echolot` and the commands that read it end on
    # it; a self-check that failed, or a rule not written, keeps its 1.
    st = state.project_state(target)
    refused = (st["config"] or {}).get("error")
    if rule == "not-written":
        # Inside Codex's sandbox `.codex/` is read-only. The run said success,
        # `status --next` moved on to setup, and the `codex` line said NO RULE.
        again = codex.init_command([h.key for h in chosen])
        print(f"\nnext  `{again}` outside Codex's sandbox — the rule that lets "
              f"echolot out of it was not written (see above)")
        _then_fix_config(st)
        recorder.failed(f"{codex.RULE_SHOWN} not written")
        return 1
    if code:
        # In the words `echolot` uses for a doctor that did the same. A
        # self-check that never started — trace_processor not downloaded,
        # asserts switched off, a binary that is not there — checked
        # nothing: it did not run, and "failed" sent the reader looking above
        # for a check that never happened.
        what = "failed" if ran else "did not run"
        print(f"\nnext  echolot doctor — the self-check {what} (see above); until "
              f"it passes, no report from this environment can be trusted")
        _then_fix_config(st)
        return code
    if ran:
        # The check just run is the last one, though its line reaches the
        # log only after `init` returns: read off the log alone, a doctor
        # that did not run before it kept `next` pointing at `doctor`.
        st["last_doctor"] = {"cmd": "init", "facts": recorder.facts(),
                             "ts": datetime.now(timezone.utc).isoformat(
                                 timespec="seconds")}
    print(f"\nnext  {state.next_step(st)}")
    if state.next_kind(st) != "fix-config":
        _then_fix_config(st)
    if refused:
        recorder.failed(f"the config does not load: {refused}")
        return 2
    return 0


def _then_fix_config(st: dict) -> None:
    """The line under `next` where the step it names is another one and the
    config does not load either: in the words of the step that fixes it."""
    if (st["config"] or {}).get("error"):
        print(f"then  {state.fix_config_step(st)}")


def _jobs_settled(traces, asked: int | None, tp_binary: str | None) -> int:
    """How many of the traces to read at once (parallel.jobs_for), for
    `analyze` and `calibrate`.

    The pinned binary settled once, here, before the workers ask for it: its
    download's lock is a file lock, held per process, and every worker would
    have downloaded it at once. A binary that cannot be had is every trace's
    error alike, and one after another says it the way it always did.
    """
    from .tp import resolve_binary_path
    jobs = parallel.jobs_for(traces, asked)
    if jobs > 1:
        try:
            resolve_binary_path(tp_binary)
        except ConfigError:
            jobs = 1
    return jobs


def _trace_said(trace: str, said: str) -> str:
    """A refusal of one trace of a set, the trace named once (#1151). Most
    sentences do not name it, and its path goes in front of them; one that
    starts with the file's name, as a file with no trace data is refused,
    gets the path in that name's place, not both: `<path>: <name> holds no
    process` named it twice."""
    name = Path(trace).name
    if said.startswith(f"{name} "):
        return f"{trace}{said[len(name):]}"
    return f"{trace}: {said}"


class _Refused(Exception):
    """A trace `calibrate` cannot read, with the line the run ends on. The
    check of the section on its own runs ends on one without a word, as it
    always did."""


def cmd_calibrate(args) -> int:
    """Thresholds from a healthy run instead of numbers pulled from thin air.

    An absolute threshold is brittle: 16 ms on a flagship and on a budget phone
    are different things, and the config does not travel between devices. Here
    thresholds are derived from the distribution on known-healthy traces: the
    detectors run with their thresholds opened up, a statistic is taken per
    column, and a safety factor is applied.

    The run deliberately does NOT edit the config itself: it prints a ready
    section and a human looks at the numbers and decides. Thresholds define
    what counts as normal, and that decision is not handed to a script.

    The set is read the way `analyze` reads one, by the same rules
    (`_read_set`): each recording once, in the order recorded, and a trace
    that gives no window, a warm start among cold ones or a launch that ended
    elsewhere left out and named. The thresholds are taken from the rest.
    A directory is the one set in it, as `analyze` reads it (`_traces_named`,
    #1148): one scenario of `collect`'s, or one Macrobenchmark test's latest
    sitting, what was left out said.
    """
    from .analyze import (DETECTOR_DIR, _include_modules, _recorded_at, _resolve_process,
                          _setup_context, no_clock_said)
    from .tp import TraceSession, load_detectors
    _resolved_config(args)
    try:
        cfg = Config.load(args.config, args.local, scenario=args.scenario)
    except ConfigError as e:
        print(f"config error: {e}", file=sys.stderr)
        return 2
    try:
        args.traces, _ = _traces_named(args, cfg, None, "calibrate")
    except ConfigError as e:
        print(f"error: {e}", file=sys.stderr)
        return 2

    tp_binary = _tp_binary(args, cfg)
    _note_local(cfg)
    shipped = load_detectors(DETECTOR_DIR)
    # A detector the config turned off is not measured, and its `false` goes
    # back into the section as it stands. Measured and printed with a number,
    # or with only a comment under it, the pasted section turned it on again.
    disabled = cfg.disabled_detectors
    detectors = [d for d in shipped if d.calibrations and d.id not in disabled]
    if not any(d.calibrations for d in shipped):
        print("no detector declared @calibrate", file=sys.stderr)
        return 2

    # Before the first trace is opened. `calibrate` is where people iterate on
    # the thresholds section, so it is where a value of the wrong kind is most
    # likely to be typed — and it does not go through `plan_detectors`. The
    # section's own shape is refused here too: `detectors:` written as a
    # list was read outside this handler and came out as a traceback.
    try:
        cfg.unknown_detectors({d.id for d in load_detectors(DETECTOR_DIR)})
        overrides = cfg.detector_overrides
        for d in detectors:
            d.check(cfg.shared_overrides.get(d.id), "from the config")
            d.check(cfg.scenario_overrides.get(d.id),
                    f"from scenarios.{cfg.scenario_name}.detectors")
    except (ConfigError, ValueError) as e:
        print(f"config error: {e}", file=sys.stderr)
        return 2

    # Each trace's rows apart. The statistic is taken per run and the median
    # across runs: `topN` reads as N rows on a healthy run, and a report is
    # the size of one run, since `analyze` folds the repeats. Over the rows
    # of every trace pooled, each value came k times, `top10` landed near the
    # (10/k)-th of one run, and the threshold grew with the number of
    # repeats: on five of the demo's cold starts it was 170.3 against 4.7
    # from one.
    per_run: dict[str, list[list[dict]]] = {d.id: [] for d in detectors}
    # And with the thresholds in effect, as `analyze` would run them: what
    # the proposal is weighed against once it is known (#509).
    current: dict[str, list[list[dict]] | None] = {d.id: [] for d in detectors}
    failed: dict[str, int] = {d.id: 0 for d in detectors}
    windows: list[float] = []

    # The traces side by side, each in its own trace_processor, as `analyze`
    # reads a set (#488, #560): what each one measured, and what its reading
    # printed, come back in the order of the set.
    jobs = _jobs_settled(args.traces, getattr(args, "jobs", None), tp_binary)

    def measure(trace: str) -> dict[str, Any]:
        """The trace's window and each detector's rows: every row it measured
        and the rows the thresholds in effect show; None for a detector whose
        query failed. Beside them, what the set's rules read of a repeat,
        where `analyze`'s report has it: when it was recorded, and the
        activity its launch ended on. A trace that gives no window raises
        NoWindow, and the set leaves it out."""
        try:
            session = TraceSession(trace, tp_binary)
        except ConfigError as e:
            raise _Refused(f"error: {e}") from e
        with session as tp:
            try:
                procs = _resolve_process(tp, cfg.process, trace, scenario=cfg)
                # The anchors are read here, and so are the window's bounds:
                # an anchor the config cannot mean, or a process with no
                # thread slices, came out of calibrate as a traceback.
                bounds = _setup_context(tp, cfg, procs[0]["upid"], trace=trace)
            except NoWindow:
                raise  # the set's to leave out (`_read_set`)
            except ConfigError as e:
                raise _Refused(_trace_said(trace, str(e))) from e
            # The activity a launch ended on, as `launch.facts` reads it for
            # `analyze`'s window; a window that is no launch names none.
            launch = bounds.get("defined_by") not in (None, launch_mod.WHOLE)
            run: dict[str, Any] = {
                "trace": trace, "recorded_at": _recorded_at(tp, trace),
                "window": {"activity": launch_mod.ended_on(tp, bounds) if launch else None},
                "window_ms": (bounds["ts_end"] - bounds["ts_start"]) / 1e6, "rows": {}}
            said = no_clock_said(trace, run["recorded_at"])
            if said:
                print(f"[!] {said}", file=sys.stderr)
            _include_modules(tp, detectors)
            for d in detectors:
                try:
                    measured = tp.query(d.render(overrides.get(d.id))[0])
                except Exception as e:
                    print(f"[!] {d.id} on {trace}: {e}", file=sys.stderr)
                    run["rows"][d.id] = None
                    continue
                # One query: every row it measured, each marked with whether
                # the thresholds in effect show it (#832). A detector without
                # `@fires` shows every row it returns.
                every = [{k: v for k, v in r.items() if k != "over_bar"} for r in measured]
                run["rows"][d.id] = (every, [r for r, m in zip(every, measured, strict=True)
                                             if not d.fires or m.get("over_bar")])
            return run

    try:
        repeats = _read_set(args.traces, lambda traces: parallel.in_order(
            traces, _or_no_window(measure), jobs))
    except _Refused as e:
        print(e, file=sys.stderr)
        return 2
    except NoWindow as e:
        # Too few left with a window: refused, as `analyze` refuses the set.
        print(f"error: {e}", file=sys.stderr)
        return 2
    traces = [run["trace"] for run in repeats.reports]
    for run in repeats.reports:
        windows.append(run["window_ms"])
        for d in detectors:
            got = run["rows"][d.id]
            if got is None:
                failed[d.id] += 1
                current[d.id] = None
                continue
            every, shown = got
            per_run[d.id].append(every)
            if current[d.id] is not None:
                current[d.id].append(shown)

    total = len(traces)
    spread = ""
    if len(windows) > 1 and max(windows) > 2 * min(windows):
        spread = ("\n# WARNING: the windows diverged more than twofold. You "
                  "calibrate on\n# repeats of ONE scenario; mixing a cold start "
                  "with a minute of\n# scrolling yields thresholds for nothing.")
    # As many launches ended on two activities, none of them the one started:
    # no repeat could be left out, and `analyze`'s report says the same (#909).
    if repeats.activities:
        spread += ("\n# WARNING: the launches ended on different activities, so these"
                   "\n# are two journeys, and the numbers below mix them: "
                   + ", ".join(f"{a} in {n}" for a, n in repeats.activities.items())
                   + f" of {total}.\n# Calibrate on each journey's runs alone.")
    # Thresholds calibrated on one scenario's runs are that scenario's. With
    # several, the section goes under the scenario and is laid over the
    # config's `detectors:` for it alone (#351); with one, it is the config's.
    many = cfg.get("scenarios") is not None
    name = cfg.scenario_name
    print(f"# The detectors section{f' of scenario {name}' if many else ''}, derived "
          f"from {total} known-healthy runs.")
    which = f"Scenario {name}, window: " if many else "Scenario window: "
    print(f"# {which}" + ", ".join(f"{w:.0f} ms" for w in windows) + spread)
    print("#")
    print("# The numbers are a statistic over a healthy run plus a margin.")
    print("# This is not a finished config but a proposal: thresholds define")
    print("# what counts as normal, and that is not a script's decision.")
    if many:
        print("# It goes under the scenario, beside its start and end, and is")
        print("# laid over the config's detectors: for this scenario alone.")
        print("# Everything else the scenario's own section holds is carried")
        print("# over, so this can replace it whole.")
        print(f"scenarios:\n  {name}:\n    detectors:")
    else:
        print("# Everything else the config's section holds is carried over, so")
        print("# this section can replace it whole.")
        print("detectors:")
    # Under `scenarios.<name>.detectors`, four columns further in.
    pad = "    " if many else ""
    whose = "scenario" if many else "config"
    # What the section stands on: the scenario's own entries when it goes
    # under the scenario, else the config's. The top-level ones stay where
    # they are, under the scenario's, and are not copied into it.
    own = cfg.scenario_overrides if many else overrides
    shared = cfg.shared_overrides if many else {}
    off_here = cfg.scenario_disabled if many else disabled

    skipped = 0
    below = 0
    measured = {d.id: d for d in detectors}
    # What the section would set, threshold by threshold, for the check below.
    proposed: dict[str, dict[str, Any]] = {}
    for d in shipped:
        if d.id in off_here:
            print(f"{pad}  {d.id}: false")
            continue
        if d.id in disabled:
            print(f"{pad}  # {d.id}: turned off in detectors:, so not measured")
            continue
        given = own.get(d.id) or {}
        lines: list[str] = []
        if d.id in measured:
            for c in d.calibrations:
                got = _calibrated(c, d, given, per_run[d.id], failed[d.id],
                                  total, args.min_sample,
                                  shared=shared.get(d.id) or {}, whose=whose,
                                  below_defaults=args.below_defaults)
                lines.append(got.line)
                skipped += got.rare
                below += got.floored
                if got.value is not None:
                    proposed.setdefault(d.id, {})[c.param] = got.value
        # What the config sets and nothing here measured: masks, ratios, a
        # detector with no `@calibrate`. The numbers above were measured with
        # them, and dropped from the section, pasting it reset them all.
        calibrated = {c.param for c in d.calibrations} if d.id in measured else set()
        lines += [f"    {k}: {_yaml_scalar(v)}    # from the {whose}"
                  for k, v in given.items() if k not in calibrated]
        if lines:
            print(f"{pad}  {d.id}:")
            for line in lines:
                print(pad + line)

    broken = [d.id for d in detectors if failed[d.id] == total]
    if below:
        print(f"\n# Thresholds kept at the default although the healthy runs' tail"
              f"\n# is lower: {below}. Below the default, a healthy run of this"
              f"\n# scenario fills the report with its own normal rows."
              f"\n# --below-defaults proposes the lower numbers.")
    _calibrate_check(traces, tp_binary, cfg, measured, overrides,
                     proposed, current, total, jobs)
    if skipped:
        print(f"\n# Thresholds left uncalibrated: {skipped}. Not a failure — on"
              f"\n# a healthy run these phenomena are simply rare. Either keep"
              f"\n# the defaults or add more traces and repeat.")
    if any(failed.values()):
        print("\n# Failed on some of the traces, so measured on the rest or not at"
              "\n# all — the error is on stderr: "
              + ", ".join(f"{i} ({failed[i]} of {total})" for i in failed if failed[i]))
    return 1 if broken else 0


def _calibrate_check(traces: list[str], tp_binary, cfg, measured: dict,
                     overrides: dict, proposed: dict[str, dict[str, Any]],
                     current: dict[str, list[list[dict]] | None],
                     total: int, jobs: int = 1) -> None:
    """The proposal tried on the runs it came from (#509).

    A threshold calibrated on healthy runs should leave those runs quiet, or
    nearly. `topN` per run leaves up to N-1 rows above it in every run, and
    across many runs those are different rows: their union, which is what
    `analyze` folds the repeats into, grows with the number of runs. On 15
    healthy cold starts a section once took `repeated_work` from 0 rows to
    28, each found in one run of 15. So the detectors whose thresholds the
    section moves run again with it, and the rows are counted as `analyze`
    would count them, beside the count with the thresholds in effect now.
    """
    from .analyze import _include_modules, _resolve_process, _setup_context
    from .tp import TraceSession
    moved = {}
    for det_id, values in proposed.items():
        now = dict(overrides.get(det_id) or {})
        after = {**now, **values}
        if current.get(det_id) is None:
            continue
        if any(after.get(k, measured[det_id].params.get(k))
               != now.get(k, measured[det_id].params.get(k)) for k in after):
            moved[det_id] = after
    if not moved:
        return
    # A detector that fails on one trace is dropped from the check, and not
    # asked of the traces read after it.
    dropped: set[str] = set()

    def again(trace: str) -> dict[str, list[dict]]:
        try:
            session = TraceSession(trace, tp_binary)
        except ConfigError as e:
            raise _Refused(str(e)) from e
        with session as tp:
            try:
                procs = _resolve_process(tp, cfg.process, scenario=cfg)
                _setup_context(tp, cfg, procs[0]["upid"])
            except ConfigError as e:
                raise _Refused(str(e)) from e
            _include_modules(tp, [measured[i] for i in moved if i not in dropped])
            rows = {}
            for det_id, after in moved.items():
                if det_id in dropped:
                    continue
                try:
                    rows[det_id] = tp.query(measured[det_id].render(after)[0])
                except Exception:
                    dropped.add(det_id)
            return rows

    try:
        got = parallel.in_order(traces, again, jobs)
    except _Refused:
        return
    for det_id in dropped:
        moved.pop(det_id)
    if not moved:
        return
    runs = {det_id: [rows[det_id] for rows in got] for det_id in moved}

    def count(det_id: str, per_run: list[list[dict]]) -> int:
        return len(report_mod.merge_rows(per_run, measured[det_id].identity, total))

    print(f"\n# On these {total} healthy run(s), with this section in place of"
          f"\n# the thresholds in effect now, analyze would report:")
    width = max(len(i) for i in moved)
    for det_id in moved:
        after_n = count(det_id, runs[det_id])
        now_n = count(det_id, current[det_id] or [])
        print(f"#   {det_id:<{width}}  {after_n} row(s), now {now_n}")
    print("# A healthy run should come out quiet, or nearly: each row here is"
          "\n# this scenario's normal work, and every later report of it will"
          "\n# carry such rows. Many more than now means the section is too low.")


class _Calibrated:
    """One threshold's verdict: its line in the section, whether it was left
    for rarity, whether the default was kept over a lower tail, and the number
    the section sets for it, if any."""

    def __init__(self, line: str, rare: int = 0, value: Any = None,
                 floored: int = 0) -> None:
        self.line, self.rare, self.value, self.floored = line, rare, value, floored


def _calibrated(c, d, given: dict, runs: list[list[dict]], failed: int,
                total: int, min_sample: int, *, shared: dict | None = None,
                whose: str = "config", below_defaults: bool = False) -> _Calibrated:
    """One threshold's line in the section, and whether it was left for rarity.

    The statistic is taken over each run that has enough values and the
    median of those stands for the set; `--min-sample` applies per run, as the
    statistic does. A threshold no run could feed keeps the value in effect:
    the section's own (`whose` says whether that is the config's or the
    scenario's), as a setting line, or the shipped one, as a comment.

    `shared` is the top-level `detectors:` entry when the section goes under
    a scenario. A number there would reach the scenario through the overlay,
    where its own runs gave none to set against it: on two journeys of one
    app, a cold start whose `min_abs_ms` had no tail to read from would have
    run on the first launch's 2.8 instead of the default 40 (#351). So the
    default is written down as a setting, and the line says what it covers.

    The default is also a floor (#509). The shipped number says what is worth
    a row on any device; a healthy run's tail below it says this scenario has
    little of the kind, and a threshold set there reports that little as
    findings: on 15 healthy cold starts, `repeated_work` at 2.4 against the
    default 40 went from no rows to 28. `below_defaults` takes the lower
    number all the same, and its line says how far below the default it is.
    """
    from statistics import median
    def keep(why: str, rare: int = 0, floored: int = 0) -> _Calibrated:
        if c.param in given:
            return _Calibrated(f"    {c.param}: {_yaml_scalar(given[c.param])}    "
                               f"# kept the {whose}'s value — {why}",
                               rare, given[c.param], floored)
        if shared and c.param in shared:
            return _Calibrated(f"    {c.param}: {_yaml_scalar(d.params[c.param])}    "
                               f"# kept the default over the "
                               f"{_yaml_scalar(shared[c.param])} in detectors: — {why}",
                               rare, d.params[c.param], floored)
        return _Calibrated(f"    # {c.param}: kept the default "
                           f"({d.params[c.param]}) — {why}", rare, None, floored)

    if failed == total:
        return keep("the detector failed on every trace, see stderr")
    need = max(min_sample, c.needs())
    values = [[r[c.column] for r in rows if r.get(c.column) is not None]
              for rows in runs]
    enough = [v for v in values if len(v) >= need]
    failed_note = f"; failed on {failed} of {total} traces" if failed else ""
    if not enough:
        # A statistic over a handful of values is not a statistic but a
        # random number wearing the look of a justified one. Staying quiet
        # is more honest.
        most = max((len(v) for v in values), default=0)
        return keep(f"sample {most} per run at most, needs at least "
                    f"{need}{failed_note}", rare=1)
    raw = median([c.value(v) for v in enough])
    value = raw * c.factor
    value = int(round(value)) if c.column == "count" else round(value, 1)
    sizes = sorted(len(v) for v in enough)
    sample = (f"sample {sizes[0]}" if sizes[0] == sizes[-1]
              else f"sample {sizes[0]}–{sizes[-1]}") + " per run"
    of = (f"median of {len(enough)} run(s)" if len(enough) == len(values)
          else f"median of the {len(enough)} of {len(values)} runs with enough")
    # A degenerate tail: the sample is large enough, but the Nth value is
    # already near zero. Such a "threshold" means "report everything" — that
    # is, not a threshold. There is nowhere for a number to come from when a
    # healthy run barely feeds this detector.
    if value < 1:
        return keep(f"{c.expr}={raw:.2f}, the tail of the distribution is "
                    f"degenerate{failed_note}", rare=1)
    default = d.params.get(c.param)
    lower = isinstance(default, (int, float)) and value < default
    if lower and not below_defaults:
        return keep(f"the healthy runs' tail gives {value} "
                    f"({c.expr}={raw:.1f} × {c.factor}), {_times(default, value)} "
                    f"lower{failed_note}", floored=1)
    note = (f", {_times(default, value)} below the default {default}"
            if lower else "")
    return _Calibrated(f"    {c.param}: {value}    # {c.expr}={raw:.1f} × {c.factor}, "
                       f"{of}, {sample}{failed_note}{note}", 0, value)


def _times(big: float, small: float) -> str:
    """How many times lower, rounded the way a reader compares: `16×`, `1.4×`."""
    ratio = big / small
    return f"{ratio:.0f}×" if ratio >= 3 else f"{ratio:.1f}×"


def _yaml_scalar(value: Any) -> str:
    """A config value as YAML writes it back: a string quoted, since a mask
    starts with `*` more often than not, and YAML reads that as an alias."""
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, (int, float)):
        return str(value)
    return json.dumps(value, ensure_ascii=False)


# What `failed` holds for a self-check that never ran. Every reader of the
# fact counts it or tests it for truth — `echolot` says how many checks
# failed, `state.next_kind` sends the next step back to doctor, reflect
# notes it — and a self-check that could not start proves as little as one
# that failed, so it goes in the same shape. One entry, since it is the whole
# self-check that did not run rather than any check in it: `checks: 0`
# beside it says so, and `error` carries the sentence doctor printed.
NOT_RUN = "the self-check did not run"

# Every self-check is an `assert`, and `python -O` — or PYTHONOPTIMIZE in the
# environment, which is easy to have without knowing — compiles them out. A
# check made only of asserts then passes without looking at anything, and one
# with working code inside an assert fails for want of what that code would
# have done. A healthy machine read "2 of 143 FAIL". The fixture report with
# every detector's rows emptied failed 33 checks, and 23 under the flag: ten
# passed a report with nothing in it. Neither number is about the pipeline,
# so under that flag doctor gives no verdict at all.
ASSERTS_SKIPPED = ("self-check: refused — every check is an assert, and this "
                   "Python was told to skip asserts (-O or PYTHONOPTIMIZE), so "
                   "nothing would be checked.")


def _refused_without_asserts() -> bool:
    """True, having said why, when this Python skips `assert` statements.

    First thing in both doctors, before a line of the environment: the
    refusal is the whole answer, and one sentence cannot be pushed off the
    screen by a `| head`. `init` ends in `_doctor_quiet` and gets it from
    there. Recorded like any self-check that did not run — see `NOT_RUN`.
    """
    if not sys.flags.optimize:
        return False
    print(ASSERTS_SKIPPED)
    _record_not_run(ASSERTS_SKIPPED)
    return True


def _record_not_run(reason: str, info: dict | None = None,
                    error: BaseException | None = None) -> None:
    """A self-check that never ran goes into the run log as one that failed.

    It used to go in as nothing. doctor printed "could not run", exited 1 and
    noted no checks at all, and `echolot` then read that line as "doctor 0s
    ago, passed" — with `next` pointing past the one command that had just
    said no report could be trusted.

    When a sandbox is what stopped it, that goes in as a fact of its own,
    `sandbox`, with whose it was: `status` and `next` say it from the log,
    and a sentence is not something to match on.
    """
    recorder.note(checks=0, failed=[NOT_RUN])
    if info is not None:
        recorder.note(trace_processor=info.get("trace_processor"))
    if isinstance(error, SandboxError):
        recorder.note(sandbox=error.host or "unknown")
    recorder.failed(reason)


def _no_trace_processor(e: ToolchainError, info: dict) -> int:
    """Both doctors, when the trace_processor they check never arrived.

    Not a check that failed, and not "could not run" with a curl command
    line after it: the binary every check runs on could not be downloaded,
    and the error says why and what to do about it. The same sentence and
    the same exit 2 as any other command that opens a trace — `init` ends in
    this too. Recorded like any self-check that did not run, so `echolot`
    sends the next step back here.
    """
    sys.stdout.flush()
    print(f"error: {e}", file=sys.stderr)
    _record_not_run(str(e), info)
    return 2


def _binary_origin(source: str | None, cfg: Config | None) -> str | None:
    """Who asked for a custom binary, down to the file when it was a file.

    `toolchain.tp_binary` names a key, and two files can hold it: local.yml
    is merged over echolot.yml. The reader wants the one to open.
    """
    if source != "toolchain.tp_binary" or cfg is None:
        return source
    holder = cfg.path
    if cfg.local_path:
        import yaml
        with contextlib.suppress(OSError, yaml.YAMLError):
            local = yaml.safe_load(Path(cfg.local_path).read_text(encoding="utf-8"))
            if isinstance(local, dict) and Config(local).tp_binary:
                holder = cfg.local_path
    return f"toolchain.tp_binary in {holder}"


def _adb_fact() -> str:
    """Doctor's `adb` row: the adb on PATH, the one `scan` asks for devices
    and `collect` records through, by its version and where it is, or that
    none is there. A fact and not a check: doctor passes with no phone, and
    so with no adb, as `scan` does."""
    import shutil
    import subprocess
    path = shutil.which("adb")
    if path is None:
        return "not on PATH: no device can be asked (it ships in the Android SDK platform-tools)"
    try:
        said = subprocess.run([path, "version"], capture_output=True, text=True, timeout=10).stdout
    except (OSError, subprocess.SubprocessError):
        said = ""
    # `Version 35.0.2-12147458`, under `Android Debug Bridge version 1.0.41`.
    version = next((line.split(None, 1)[1].strip() for line in said.splitlines()
                    if line.startswith("Version ") and len(line.split()) > 1), None)
    return f"{version or 'version unknown'}  ({path})"


def cmd_doctor(args) -> int:
    """Facts about the environment plus proof that it computes correctly.

    It does not check "are the dependencies installed" — pip fails loudly
    without us, and TraceSession already carries a clear message about a
    missing perfetto. The value is elsewhere. First: the trace_processor
    version becomes visible, and that version defines the vocabulary the
    detectors match on. Second: the self-check on a synthetic trace shows not
    the presence of tools but the correctness of answers.

    The trace_processor it checks is the one `analyze` would run from here:
    the flag, then `toolchain.tp_binary` from the config, then the pin.
    """
    from .tp import ToolchainError, resolve_binary_path, toolchain_info
    _resolved_config(args)
    import platform as py_platform

    if _refused_without_asserts():
        return 1

    cfg, refused = _binary_config(args, "doctor checks")
    tp_binary, source = _tp_binary_source(args, cfg)
    info = toolchain_info(tp_binary, source)
    origin = _binary_origin(source, cfg)

    if getattr(args, "quiet", False):
        code, _ = _doctor_quiet(args, info, origin=origin, refused=refused)
        return code

    print("## Environment\n")
    facts = [
        ("python", py_platform.python_version()),
        ("platform", f"{py_platform.system()} / {py_platform.machine()}"),
        ("perfetto", info.get("perfetto_package") or "unknown"),
        ("PyYAML", _pkg_version("PyYAML")),
        ("rich-argparse", _pkg_version("rich-argparse")),
        ("adb", _adb_fact()),
    ]
    tp_version = info.get("trace_processor") or "unknown"
    if tp_binary:
        tp_version += "  ← custom binary, the pin in pyproject.toml is bypassed"
    facts.append(("trace_processor", tp_version))
    width = max(len(k) for k, _ in facts)
    for key, value in facts:
        print(f"  {key.ljust(width)}  {value}")
    try:
        # On a first run this is the download, said on stderr as it starts.
        # The self-check below opens the same path and does not ask again.
        binary = resolve_binary_path(tp_binary)
    except ToolchainError as e:
        return _no_trace_processor(e, info)
    if binary:
        print(f"\n  binary: {binary}")
        if tp_binary:
            # Who asked for it, beside the path: a flag typed for this run,
            # or a line in a file that is normally gitignored.
            print(f"  (from {origin})")
        else:
            print("  (the name is a SHA-256 prefix: contents verified on download)")

    # Before the self-check, not after: agents run `doctor | head -30`, and
    # forty lines of "ok" pushed this off the screen — a layer that said
    # "there is no runner yet" while the binary had one went unnoticed for a
    # whole session. Not a check that can fail: a project may have edited its
    # copy on purpose.
    verdict = layer.print_status(_where(args).folder)
    recorder.note(layer=verdict)
    # Right before the self-check, which is what the sandbox refuses first:
    # whether a rule lets echolot out, and whether Codex reads it here.
    said = codex.print_status(_where(args).folder, layer.hosts.keys(_where(args).folder))
    if said:
        recorder.note(codex=said)
    # Where Cursor has a copy of the plugin from another release (#399). Not
    # in `doctor -q`: its lines are counted, and `echolot`, which the plugin's
    # door runs first, says it there.
    stale = plugin.stale_line()
    if stale:
        import textwrap
        print("\n## The plugin in Cursor\n")
        print(textwrap.fill(stale[0].upper() + stale[1:] + ".", width=80,
                            initial_indent="  ", subsequent_indent="  ",
                            break_on_hyphens=False, break_long_words=False))

    print("\n## Self-check on a synthetic trace\n")
    try:
        from . import selftest
        results = self_check(tp_binary, info, args.full)
    except (Exception, tpshell.Failed) as e:
        print(f"  could not run: {e}")
        if isinstance(e, SandboxError):
            # Nothing is known to be wrong with the install: the self-check
            # never reached its first query. "The environment is broken" sent
            # a reader to reinstall what a sandbox had stopped.
            print("\nNothing was checked. Run echolot outside the sandbox, "
                  "then check again.")
        else:
            print("\nThe environment is broken. Until this is fixed, no report "
                  "from it can be trusted.")
        _record_not_run(f"self-check could not run: {e}", info, e)
        return 1

    failed = [(name, why) for name, why in results
              if why and not selftest.skipped(why)]
    skips = _skips(results)
    for name, why in results:
        if not why:
            print(f"  ok    {name}")
        elif selftest.skipped(why):
            print(f"  skip  {name}\n          {why[len(selftest.SKIPPED):]}")
        else:
            print(f"  FAILS {name}\n          {why}")

    print()
    if failed:
        print(f"Mismatches: {len(failed)} of {len(results)}. "
              f"Reports from this environment cannot be trusted.")
        _say_refused(refused)
        return 1
    # With the project's config refused the checks still passed, and the
    # exit code still says so — it is the self-check's verdict, and the
    # GitHub Action reads 1 and 2 as a runner that cannot be trusted and a
    # trace_processor that never came. The run is not called all-passed:
    # the last line said "All 214 checks passed" under one `[!]` line at the
    # top, and a person who read the last line missed it (#1248).
    if skips:
        print(f"{'All ' if refused is None else ''}{len(results) - len(skips)} checks "
              f"that ran passed — the pipeline computes correctly. {len(skips)} could "
              f"not run here: {'; '.join(sorted({why for _, why in skips}))}.")
    elif refused is None:
        print(f"All {len(results)} checks passed — the pipeline computes correctly.")
    else:
        print(f"{len(results)} of {len(results)} checks passed — the pipeline computes "
              f"correctly.")
    _say_refused(refused)
    return 0


def _say_refused(refused: str | None) -> None:
    """The last word of a `doctor` run in a project whose config does not
    load: the self-check is about this computer, and this is about the
    project, which nothing that reads the file can work on yet."""
    if refused is not None:
        print(f"This project's config does not load, so nothing here can be "
              f"analysed until it is fixed: {refused}")


def _skips(results) -> list[tuple[str, str]]:
    """The checks this environment did not let run, each with the reason.

    A skip is not a failure: Cursor's sandbox refuses a `.cursor/` in a
    temporary project, and `init` there said the reports could not be
    trusted (#204). The reason is said, so nobody reads a skip as a pass.
    """
    from . import selftest
    return [(name, why[len(selftest.SKIPPED):]) for name, why in results
            if selftest.skipped(why)]


def _doctor_quiet(args, info: dict, project: Path | None = None,
                  origin: str | None = None, refused: str | None = None) -> tuple[int, bool]:
    """`doctor -q`: three lines (four where Codex is used), and every failure.
    Same exit code. `refused` is why the project's config does not load, the
    line it ends on (#1248); `init` ends on it itself, on its `next` line.

    For a subagent, a CI step, a `| head`: the full report is ten kilobytes
    of "ok" that a second reader in the same session pays for again. Here
    the verdicts stay and the evidence goes. `init` calls it too, for the
    project it just installed into.

    The binary checked is the one `info` names and no other, so the first
    line and the verdict under it cannot be about two different
    trace_processors. `origin` is who asked for a custom one, when the caller
    knows it more exactly than `info["source"]` does — the file, not only
    the key.

    Returned beside the exit code: whether the self-check ran at all. Exit 1
    is a check that failed and also a self-check that never started, and
    `init`, which ends in this, says which of the two it was.
    """
    from .tp import ToolchainError
    import platform as py_platform

    if _refused_without_asserts():
        return 1, False
    tp = info.get("trace_processor") or "unknown"
    src = (f" (custom binary from {origin or info.get('source')})"
           if info.get("binary") else "")
    print(f"echolot {recorder.version()} · trace_processor {tp}{src} · "
          f"perfetto {info.get('perfetto_package') or 'unknown'} · "
          f"python {py_platform.python_version()}")
    here = project or _where(args).folder
    verdict, line = layer.one_line(here)
    recorder.note(layer=verdict)
    print(line)
    # A fourth line where Codex is used: the self-check below is what its
    # sandbox refuses, and this says whether anything lets echolot out.
    said = codex.one_line(here, layer.hosts.keys(here))
    if said:
        recorder.note(codex=said[0])
        print(f"codex: {said[1]}")
    try:
        from . import selftest
        # `init` ends here too, with no `--full` of its own.
        results = self_check(info.get("binary"), info, getattr(args, "full", False))
    except ToolchainError as e:
        return _no_trace_processor(e, info), False
    except (Exception, tpshell.Failed) as e:
        print(f"self-check: could not run — {e}")
        _record_not_run(f"self-check: could not run — {e}", info, e)
        return 1, False
    failed = [(name, why) for name, why in results
              if why and not selftest.skipped(why)]
    skips = _skips(results)
    if failed:
        print(f"self-check: {len(failed)} of {len(results)} FAIL — reports from "
              f"this environment cannot be trusted")
        for name, why in failed:
            print(f"  FAILS {name}\n          {why}")
    elif skips:
        print(f"self-check: {len(results) - len(skips)} of {len(results)} passed, "
              f"{len(skips)} skipped — {'; '.join(sorted({why for _, why in skips}))}")
    else:
        print(f"self-check: {len(results)} of {len(results)} passed")
    if refused is not None:
        print(f"config: does not load, so nothing here can be analysed until it is "
              f"fixed — {refused}")
    return (1 if failed else 0), True


def self_check(tp_binary: str | None, info: dict, full: bool = False) -> list[tuple[str, str | None]]:
    """`doctor`'s checks over the trace_processor `tp_binary` names (the pin
    for None), `doctor --full`'s with `full`, and what the run log keeps of
    them: how many ran, the names of those that failed and of those this
    machine did not let run, and the trace_processor `info` names. Every
    doctor runs its checks through here: the two of the CLI, `init`'s, and
    the one a page of `echolot ui` runs (`doctor_from_page`)."""
    from . import selftest
    results = (selftest.run_full if full else selftest.run)(tp_binary)
    skips = _skips(results)
    recorder.note(checks=len(results),
                  failed=[name for name, why in results if why and not selftest.skipped(why)],
                  trace_processor=info.get("trace_processor"),
                  **({"skipped": [name for name, _ in skips]} if skips else {}))
    return results


def doctor_from_page(project: Path, config: str, tp_binary: str | None = None) -> list[tuple[str, str | None]]:
    """`doctor -q`'s self-check for `echolot ui`, which has no command line
    to run it from: the checks over the trace_processor `doctor` would check
    in `project` (`--tp-binary`, here `tp_binary`, then `toolchain.tp_binary`
    of `config`, then the pin), and the line `doctor` leaves in the
    project's run log, so `status`, `next` and the start page read this
    verdict as they read any other.

    Returns each check's name and None, or why it failed. A self-check that
    could not run is one row, `NOT_RUN` and the reason, and goes into the log
    the way `doctor` puts one there."""
    args = argparse.Namespace(cmd="doctor", config=config, tp_binary=tp_binary, project=str(project),
                              full=False, quiet=True)
    started, info = time.time(), None
    with recorder.isolated():
        recorder.at(project)
        recorder.note(via="ui")
        try:
            if sys.flags.optimize:
                raise RuntimeError(ASSERTS_SKIPPED)
            from .tp import toolchain_info
            cfg, _ = _binary_config(args, "doctor checks")
            binary, source = _tp_binary_source(args, cfg)
            info = toolchain_info(binary, source)
            results = self_check(binary, info)
        except (Exception, tpshell.Failed) as e:
            _record_not_run(f"self-check: could not run — {e}", info, e)
            results = [(NOT_RUN, str(e))]
        from . import selftest
        failed = any(why and not selftest.skipped(why) for _, why in results)
        recorder.record(args, ["doctor", "-q"], started, 1 if failed else 0)
    return results


def _pkg_version(name: str) -> str:
    try:
        from importlib.metadata import version
        return version(name)
    except Exception:
        return "unknown"


def cmd_scan(args) -> int:
    """What the repository says about itself — the facts setup starts from.

    The app module and its applicationId, the variants and which one to
    measure on, the macrobenchmark and what it measures, the gradle task
    that runs it, the devices attached, and a config to start from with
    every value saying where it came from. An agent used to read the build
    scripts for this, and one glob caught a `.class` file on the way. Reads
    and prints; the one thing written is its line in .echolot/log/runs.jsonl
    — the line `main` appends for every command unless ECHOLOT_NO_RECORD is
    set.
    """
    from . import scan as scan_mod

    root = _where(args).root
    if not root.is_dir():
        print(f"no such directory: {root}", file=sys.stderr)
        return 2
    facts = scan_mod.describe(root, devices=not args.no_devices)
    recorder.note(app=bool(facts.app), variants=len(facts.variants),
                  benchmarks=len(facts.benchmarks),
                  devices=None if facts.devices is None else len(facts.devices))
    if args.json:
        print(json.dumps(scan_mod.to_json(facts), ensure_ascii=False, indent=2))
    else:
        print(scan_mod.render(facts))
    return 0


def _report_dir(args) -> str:
    """Where the latest report of the scenario the arguments name is.

    The config's directory for it (`Config.report_dir`). Without a config,
    or with one that does not load, `.echolot/out` as always; a `--scenario`
    the config cannot give is a mistake, and says so.
    """
    if not Path(args.config).is_file():
        return ".echolot/out"
    try:
        cfg = Config.load(args.config, scenario=args.scenario)
    except ConfigError:
        if args.scenario:
            raise
        return ".echolot/out"
    _pick_scenario(cfg, args.scenario, project=_where(args).folder)
    return cfg.report_dir


def _last_written(project: Path, default: Path) -> Path | None:
    """The report the last `analyze` that wrote one put elsewhere than
    `default`, when it is still there; None otherwise. `report` reads the
    scenario's own directory and nothing else, and after `analyze -o out/r1`
    said only "report not found" (#515)."""
    for run in reversed(recorder.read(project / recorder.LOG_FILE)):
        if run.get("cmd") != "analyze" or run.get("exit") != 0:
            continue
        named = (run.get("facts") or {}).get("report")
        if not isinstance(named, str):
            continue
        p = Path(named)
        if p.resolve() == default.resolve() or not p.is_file():
            return None
        return p
    return None


def cmd_report(args) -> int:
    """Views of a report that is already on disk.

    On a real hunt the agent cut report.json up sixteen times with jq and
    python one-liners — the keys, the window, which detectors fired with
    which thresholds, the top rows of one detector with the evidence cut
    short. Each is a view, and each one-liner put a window's worth of json
    into the context to get at a line. Reads and prints; the one thing
    written is its line in .echolot/log/runs.jsonl — the line `main` appends
    for every command unless ECHOLOT_NO_RECORD is set. `--html` is the
    exception: it writes the report as a page, beside the report it read.
    """
    from .pages import report_page
    _resolved_config(args)
    project = _where(args).folder
    try:
        path = Path(args.report) if args.report else project / _report_dir(args) / "report.json"
        if not args.report and not path.exists():
            elsewhere = _last_written(project, path)
            if elsewhere is not None:
                raise ConfigError(
                    f"report not found: {path}. The last `analyze` wrote "
                    f"{_shown_path(elsewhere, project)}, with -o: "
                    f"`echolot report {_shown_path(elsewhere, project)}`")
        rep = _load_report(path)
    except ConfigError as e:
        print(f"error: {e}", file=sys.stderr)
        recorder.failed(str(e))
        return 2
    if args.plain or args.html:
        # Views of their own, for a person: the other views are for an agent.
        mine = "--plain" if args.plain else "--html"
        others = [flag for flag, on in (
            ("--detector", args.detector), ("--top", args.top), ("--window", args.window),
            ("--markers", args.markers), ("--wide", args.wide), ("--json", args.json),
            ("--html", args.plain and args.html)) if on]
        if others:
            print(f"error: {mine} is a view of its own, it does not take {', '.join(others)}",
                  file=sys.stderr)
            recorder.failed(f"{mine} with another view")
            return 2
    if args.plain:
        print(plain_mod.render(rep))
        return 0
    if args.html:
        # Beside the report it is of, under its name: report.json gives
        # report.html, and an investigation's 003.json gives 003.html.
        page = path.with_suffix(".html")
        try:
            atomic.write_text(
                page, report_page.render(rep, where=_shown_path(path, project),
                                         last=not args.report))
        except OSError as e:
            print(f"error: {page}: cannot be written: {e.strerror or e}", file=sys.stderr)
            recorder.failed(f"report --html: {e.strerror or e}")
            return 2
        print(f"→ {page}")
        return 0
    detectors = list(args.detector or [])
    known = {d["id"] for d in rep.get("detectors") or []}
    unknown = [d for d in detectors if d not in known]
    if unknown:
        print(f"error: no detector {', '.join(unknown)} in {path} — it has: "
              f"{', '.join(sorted(known))}", file=sys.stderr)
        return 2
    if args.json:
        print(json.dumps(report_mod.select(rep, detectors, args.top, args.window, args.markers),
                         ensure_ascii=False, indent=2))
        return 0
    parts = []
    if args.window:
        parts.append(render_mod.window_view(rep))
    if args.markers:
        parts.append(render_mod.markers_view(rep, top=args.top or 15))
    for det in detectors:
        parts.append(render_mod.detector_view(rep, det, top=args.top or 5, wide=args.wide))
    if not parts:
        # A report named by its path is named in the pointers too: `report`
        # with no path reads the latest, which this one may not be.
        parts.append(render_mod.overview(rep, cmd=_report_cmd(args.report)))
    print("\n\n".join(parts))
    return 0


def _report_cmd(path: str | None) -> str:
    """`echolot report`, with the report's path when it is not the latest."""
    return f"echolot report {shlex.quote(path)}" if path else "echolot report"


def cmd_explain(args) -> int:
    """One detector in words, with the values this project runs it on; or the
    list of them, a line each (#494). See explain.py."""
    from .analyze import DETECTOR_DIR, plan_detectors
    from .tp import load_detectors
    _resolved_config(args)
    from . import explain as explain_mod

    detectors = load_detectors(DETECTOR_DIR)
    chosen = detectors
    if args.detector is not None:
        found = explain_mod.find(detectors, args.detector)
        if found is None:
            said = explain_mod.unknown(args.detector, detectors)
            print(said, file=sys.stderr)
            recorder.failed(said.splitlines()[0].removeprefix("error: "))
            return 2
        chosen = [found]
    if _named_config_missing(args):
        return 2
    # The config's values, planned the way `analyze` plans them, so what is
    # printed is what the next run uses; and refused where `analyze` would
    # refuse it, rather than shown as the shipped numbers it would not run.
    plan, own, config, scenario = None, {}, None, None
    if Path(args.config).is_file():
        try:
            cfg = Config.load(args.config, args.local, scenario=args.scenario)
            _pick_scenario(cfg, args.scenario, project=_where(args).folder)
            plan = plan_detectors(cfg, detectors=detectors)
        except ConfigError as e:
            print(f"error: {e}", file=sys.stderr)
            recorder.failed(str(e))
            return 2
        own, config = cfg.scenario_overrides, args.config
        scenario = cfg.scenario_name if len(cfg.scenarios) > 1 else None
    elif args.scenario is not None:
        said = (f"--scenario {args.scenario}: there is no {args.config} here to "
                f"name scenarios")
        print(f"error: {said}", file=sys.stderr)
        recorder.failed(said)
        return 2
    entries = explain_mod.entries(chosen, plan, own)
    if args.json:
        print(json.dumps(explain_mod.document(entries, config, scenario),
                         ensure_ascii=False, indent=2))
    elif args.detector is None:
        print(explain_mod.listing(entries, config, scenario))
    else:
        print(explain_mod.one(entries[0], config, scenario,
                              width=explain_mod.terminal_width()))
    return 0


def _dump(tp, sql: str) -> None:
    """A raw query, straight to stdout as a table. Reconnaissance only."""
    table.show(tp.query(" ".join(sql.split())))


# Who each verb is for. Three audiences share one CLI, and until this was
def _port(text: str) -> int:
    """`--port`: a port a program may listen on."""
    try:
        value = int(text)
    except ValueError:
        raise argparse.ArgumentTypeError(f"{text!r} is not a port number") from None
    if not 1 <= value <= 65535:
        raise argparse.ArgumentTypeError(f"{value} is not a port: give one from 1 to 65535")
    return value


def cmd_ui(args) -> int:
    """A local page for a person: is the setup ready, check the app, the reports.

    A face over the same commands and files, for someone who does not read
    terminals: it draws what `status`, `doctor`, `scan` and `hunt --list`
    say, and opens the reports as pages. Reading a page changes nothing. Its
    one button runs `collect`, `analyze --html` and `compare --html` as the commands
    they are, in a process of their own (`check.py`, `job.py`), and what those
    write is all that is written, beside this command's own line in
    .echolot/log/runs.jsonl. In a project with no config, **Set it up** comes
    first (`project_setup.py`): it creates `echolot.yml` from the draft
    `scan` proposes, never over a file that is there, and runs `init` where
    echolot was never set up. From a report it can start the person's own
    Claude Code or Codex on the checks they tick, under their account and at
    its cost, once a screen has said what it will do (`dig.py`,
    `dig_codex.py`). The server and what it refuses are in `ui.py`.
    """
    from . import ui

    if _named_config_missing(args):
        return 2
    project, config = _where(args).folder, str(_where(args).config)
    return ui.serve(project, config, port=args.port, open_browser=not args.no_open,
                    tp_binary=getattr(args, "tp_binary", None))


def cmd_reflect(args) -> int:
    """`echolot reflect`, which lives in reflect/cli.py with the rest of reflect."""
    from .reflect.cli import cmd_reflect as reflect

    return reflect(args)


# structural the split lived only in prose: `echolot --help` showed twelve
# equal verbs, and a person reasonably tried `probe` and got a wall of
# reconnaissance meant for an agent.
# The order verbs are read in, which is neither registration order nor
# alphabetical. A verb missing from here is caught by the self-check.
# The agent's half is ordered by the working flow. `anr` comes before `probe`
# because a report from the field arrives before there is a trace to probe.
ORDER = ("status", "ui", "init", "uninit", "clean", "plugin", "hunt", "doctor", "collect", "analyze",
         "compare",
         "guide", "report", "scan", "anr", "probe", "names", "domains", "mark",
         "calibrate", "explain", "reflect", "hook")

GROUP_TITLES = {
    "yours": ("Yours", None),
    "pipeline": ("The pipeline", "for CI, and for traces by hand"),
    "agent": ("The agent's",
              "an agent runs these — `guide` is how one that is not Claude Code "
              "learns the rest"),
    "tool": ("Improving the tool", None),
}


def _describe(entries: list[tuple[str, str, str, str]]) -> str:
    """The header of `echolot --help`, grouped by who types the command."""
    out = ["echolot — a deterministic layer between the trace and the agent.",
           "Start with `echolot` alone: where this project stands, and the next step. "
           "In Claude Code, `/echolot` does the same and takes that step.", ""]
    width = max(len(f"{name} {usage}".rstrip()) for _, name, usage, _ in entries)
    for group, (title, note) in GROUP_TITLES.items():
        rows = sorted((e for e in entries if e[0] == group),
                      key=lambda e: ORDER.index(e[1]) if e[1] in ORDER else 99)
        if not rows:
            continue
        out.append(f"{title}:" + (f"  ({note})" if note else ""))
        for _, name, usage, help_text in rows:
            call = f"{name} {usage}".rstrip()
            out.append(f"  {call.ljust(width)}  {help_text}")
        out.append("")
    return "\n".join(out).rstrip()


class _Versions(argparse.Action):
    """`echolot --version`: the line `doctor -q` opens with, and nothing else.

    What an issue asks for first. The trace_processor is the pin, read off
    the manifest the way `toolchain_info` reads it and never downloaded, so
    the answer comes offline and on a first run as well. A `--tp-binary` or a
    `local.yml` does not change it: which binary a project runs is `doctor`'s
    question.

    Printed from inside the parser, which exits before `main` points the run
    log anywhere. Asking for the version is not a run: it would otherwise
    leave a line in .echolot/log/runs.jsonl, and create .echolot/, in
    whatever directory it happened to be typed.
    """

    def __init__(self, option_strings, dest=argparse.SUPPRESS,
                 default=argparse.SUPPRESS, help=None):
        super().__init__(option_strings=option_strings, dest=dest,
                         default=default, nargs=0, help=help)

    def __call__(self, parser, namespace, values, option_string=None):
        from .tp import toolchain_info
        import platform as py_platform
        info = toolchain_info()
        print(f"echolot {recorder.version()} · trace_processor "
              f"{info.get('trace_processor') or 'unknown'} · perfetto "
              f"{info.get('perfetto_package') or 'unknown'} · python "
              f"{py_platform.python_version()}")
        parser.exit()


def _jobs(text: str) -> int:
    """`analyze -j` and `calibrate -j`: how many traces at once, one or more."""
    try:
        value = int(text)
    except ValueError:
        raise argparse.ArgumentTypeError(f"{text!r} is not a number") from None
    if value < 1:
        raise argparse.ArgumentTypeError(
            f"{value}: give 1 or more — 1 reads the traces one after another")
    return value


def _splits(text: str) -> int:
    """`analyze --splits`: how many splits of the set, one or more."""
    try:
        value = int(text)
    except ValueError:
        raise argparse.ArgumentTypeError(f"{text!r} is not a number") from None
    if value < 1:
        raise argparse.ArgumentTypeError(f"{value} splits: give one or more")
    return value


def _runs_for_duration(text: str) -> float:
    """`--runs-for`: a positive number of milliseconds followed by `ms`, such
    as `50ms`, read once into the number."""
    match = re.fullmatch(r"(\d+(?:\.\d+)?)ms", text.strip())
    value = float(match.group(1)) if match else 0.0
    if not math.isfinite(value) or value <= 0:
        raise argparse.ArgumentTypeError(
            f"{text!r}: give a positive duration in milliseconds, for example 50ms")
    return value


def _at_least_one(text: str) -> int:
    """`--top`: a count of rows, one or more.

    `--top 0` gave the default in Markdown and no rows in `--json`, and a
    negative one cut rows off the end.
    """
    try:
        value = int(text)
    except ValueError:
        raise argparse.ArgumentTypeError(f"{text!r} is not a number") from None
    if value < 1:
        raise argparse.ArgumentTypeError(f"{value} rows: give one or more")
    return value


# `--hunt N` on `collect` and `analyze`: the run is the open investigation's.
# Without it, a run is outside any, whatever is open (#498).
HUNT_HELP = ("run inside investigation N, the open one: {what}, it counts as worked on, "
             "and its scenario is the default. Without it the run is outside any "
             "investigation")


def _hunt_number(text: str) -> int:
    """An investigation's number, as `opened #N` printed it."""
    if not (text.isascii() and text.isdigit() and int(text) > 0):
        raise argparse.ArgumentTypeError(
            f"{text!r} is not an investigation's number: `echolot hunt --list` lists them")
    return int(text)


def build_parser() -> argparse.ArgumentParser:
    # Built with argparse's own formatters, and handed Rich's at the end
    # (`_in_colour`). argparse makes a formatter for every argument it adds,
    # to check the metavar, and one for the subcommands' usage prefix, and a
    # Rich formatter imports rich the first time one is made: some 45 modules,
    # paid by every command for a help nobody asked for (#561). argparse's
    # is all those checks need; Rich's is made when something is printed.
    p = argparse.ArgumentParser(
        prog="echolot", description=__doc__,
        # Without Raw, argparse collapses the newlines and the command list in
        # the header congeals into a single paragraph.
        formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--tp-binary", help="path to your own trace_processor_shell")
    p.add_argument("-V", "--version", action=_Versions,
                   help="print the versions — echolot, the trace_processor it "
                        "pins, perfetto, python — and exit")

    # The same flag is also allowed AFTER the subcommand: `doctor --tp-binary X`
    # is how nine people out of ten will write it. SUPPRESS is mandatory, or the
    # subparser overwrites the global value with its own None when the flag is
    # absent.
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--tp-binary", default=argparse.SUPPRESS,
                        help=argparse.SUPPRESS)

    # `echolot` alone is `echolot status`: where things stand, and the next
    # step. The subcommand is not required so that the bare form works.
    # Deliberately NOT the Raw variant here. The header above is a table built
    # by hand and its line breaks are the layout; a subcommand's description is
    # an English paragraph written as a wrapped Python string, and Raw would
    # print it as one line several hundred characters long, for `anr` to
    # hard-wrap mid-word.
    sub = p.add_subparsers(dest="cmd", required=False, metavar="<command>",
                           help="one of the above", parser_class=(
        lambda **kw: argparse.ArgumentParser(
            parents=[common], formatter_class=argparse.HelpFormatter, **kw)))
    p.set_defaults(func=cmd_status, cmd="status")

    # Each verb declares its audience here and nowhere else, and the header
    # above is generated from it. No `help=` reaches add_parser: a subparser
    # with one gets listed a second time, ungrouped, under "positional
    # arguments" — and `help=argparse.SUPPRESS` does not prevent that, it
    # prints the literal ==SUPPRESS== instead.
    entries: list[tuple[str, str, str, str]] = []

    def add(name: str, group: str, usage: str, help_text: str, **kw):
        entries.append((group, name, usage, help_text))
        return sub.add_parser(name, **kw)

    stt = add("status", "yours", "", "where this project stands, and the next step")
    stt.add_argument("-c", "--config", default="echolot.yml", help=argparse.SUPPRESS)
    stt.add_argument("--next", action="store_true",
                     help="print only the next step, one word: "
                          + " | ".join(flags.NEXT_KINDS) + " — what /echolot switches on")
    stt.set_defaults(func=cmd_status)

    # The investigation, with a name a person can find. `hunt` means the same
    # word in the shell and after /echolot: here it does the half a shell can
    # do and names the half it cannot.
    hn = add("hunt", "yours", "[<question>]",
             "the investigation: open one, or say what is open")
    hn.add_argument("question", nargs="*",
                    help="what regressed, in your words — opens a new investigation")
    hn.add_argument("-c", "--config", default="echolot.yml", help=argparse.SUPPRESS)
    hn.add_argument("--scenario", metavar="NAME",
                    help="which of the config's scenarios the question is about "
                         "(default: the first)")
    hn.add_argument("--since", dest="hunt_since", metavar="CHANGE",
                    help="after which change: a commit, a bump, a date, or 'unknown'")
    hn.add_argument("--resume", action="store_true",
                    help="carry on with the open one")
    hn.add_argument("--done", metavar="CONCLUSION", nargs="?", const=True,
                    help="record what it came to, and close it: the conclusion as "
                         "text, or with --verdict as a structured verdict")
    hn.add_argument("--verdict", metavar="FILE",
                    help="the conclusion as a JSON verdict (a file, or - for "
                         "stdin), checked against this investigation's reports: "
                         "with --done it closes the investigation with it, "
                         "without --done it only checks and records nothing")
    hn.add_argument("--list", action="store_true",
                    help="every investigation this project has had")
    hn.add_argument("--show", metavar="N|WORDS", nargs="?", const=True,
                    help="one of them in full, by number or by part of its question "
                         "(with neither: the last one)")
    hn.add_argument("--html", action="store_true",
                    help="write the investigation as a page for a person, into its "
                         "own directory (.echolot/hunts/<n>/answer.html): one file "
                         "that opens from disk. With --show: the last one, or the "
                         "one named. With --done: the one just closed")
    hn.set_defaults(func=cmd_hunt)

    # Ordered by the working flow rather than by when things were written:
    # first make sure the environment computes correctly, then reconnaissance,
    # then analysis.
    dr = add("doctor", "yours", "",
             "environment + self-check on a synthetic trace; exit 0 passed, "
             "1 failed or could not run, 2 trace_processor not downloaded")
    dr.add_argument("-q", "--quiet", action="store_true",
                    help="three lines (four where Codex is used) and the "
                         "failures, same exit code — for subagents and CI")
    dr.add_argument("--full", action="store_true",
                    help="also the checks of echolot's own logic (build scripts "
                         "read, the layer installed, the lines mark writes), "
                         "which answer the same on every machine and which the "
                         "test suite runs")
    # Hidden, like status's: read only for `toolchain.tp_binary`, so that the
    # binary doctor vouches for is the one `analyze` runs from here.
    dr.add_argument("-c", "--config", default="echolot.yml", help=argparse.SUPPRESS)
    dr.add_argument("--local", help=argparse.SUPPRESS)
    dr.set_defaults(func=cmd_doctor)

    pr = add("probe", "agent", "<trace>", "what is inside the trace at all")
    pr.add_argument("trace")
    pr.add_argument("--process", help="process name to break down in detail "
                                      "(default: project.process of the config)")
    pr.add_argument("-c", "--config", default=None,
                    help="the project config, for its process and trace_processor "
                         "(default: echolot.yml in cwd, when there is one)")
    pr.set_defaults(func=cmd_probe)

    nm = add("names", "agent", "<trace>", "how slices are named and what the masks see")
    nm.add_argument("trace")
    nm.add_argument("--process", default=None,
                    help="GLOB over the process name (default: project.process "
                         "from the config, else the process with most slices)")
    nm.add_argument("-c", "--config", default="echolot.yml",
                    help="take the process and overridden masks from the config, "
                         "if present")
    nm.add_argument("--local", help="path to local.yml (defaults to alongside)")
    nm.add_argument("--top", type=int, default=None,
                    help="how many families to show per section (default: 15 in "
                         "the table, every one with --json)")
    nm.add_argument("--min-ms", type=float, default=None,
                    help="relevance floor: shorter families are not shown (default: "
                         "1 ms, none with --grep)")
    nm.add_argument("--grep", metavar="REGEX",
                    help="only families whose name matches, case-insensitive — "
                         "instead of a grep over a table whose cells were cut")
    nm.add_argument("--wide", action="store_true",
                    help="do not cut cells to fit a terminal (a pipe never cuts them)")
    nm.add_argument("--json", action="store_true",
                    help="the same inventory as json: sections, families, threads, masks")
    nm.set_defaults(func=cmd_names)

    an_r = add("anr", "agent", "<report>", "a thread dump from the field: the lock chain, and who was working",
               description="Reads an ANR report — an export from Crashlytics, "
                    "a Crashlytics event as an agent's tool returns it (YAML "
                    "or JSON, one thread), "
                    "an ANR cluster from Play Console, or the device's own "
                    "record from `adb shell dumpsys dropbox --print "
                    "data_app_anr` — and prints what it found: the monitor "
                    "everything was queued behind, what the main thread was "
                    "doing, and the few threads that were not idle. Reads and "
                    "prints; opens no investigation, and writes only its own "
                    "line in .echolot/log/runs.jsonl under the working "
                    "directory.")
    an_r.add_argument("report", help="the report file")
    an_r.add_argument("--root", default=None,
                      help="repository root, to place the frames in files and "
                           "tell the app's own code from its libraries by the "
                           "packages its sources declare (default: the project's "
                           "checkout: project.root, else the folder of its "
                           "echolot.yml, else here)")
    an_r.add_argument("--mapping", metavar="MAPPING",
                      help="the R8 mapping.txt of the build that froze, to name "
                           "back the frames R8 renamed (default: project.mapping "
                           "of the echolot.yml under --root)")
    an_r.add_argument("--json", action="store_true",
                      help="the same findings in the shape an agent walks")
    an_r.set_defaults(func=cmd_anr)

    dom = add("domains", "agent", "[--root <repo>] [-c <config>]",
              "slice-to-code map and instrumentation coverage",
              description="Reads the repository's Kotlin and Java sources for the names "
                          "its trace sections are given, and prints which code each "
                          "name comes from and which modules have no sections at all. "
                          "With -c, it also lists the config's own `domains:` entries "
                          "that no string of the code holds. Reads no trace; writes "
                          "only its own line in .echolot/log/runs.jsonl.")
    dom.add_argument("--root", default=None, help="repository root (default: the project's "
                     "checkout: project.root, else the folder of its echolot.yml, else here)")
    dom.add_argument("-c", "--config", default=None,
                     help="an echolot.yml whose `domains:` to hold against the code")
    dom.add_argument("--top", type=int, default=12,
                     help="how many modules to list when there is none")
    dom.set_defaults(func=cmd_domains)

    mk = add("mark", "agent", "[--apply|--remove]", "the first temporary markers for a project with none",
             description="Proposes the first AGENTTMP_ markers for a project with no "
                    "instrumentation, from the platform's vocabulary only: the "
                    "manifest's launcher Activity and Application class, their "
                    "onCreate, setContent, one call hop from it, Room and DI entry "
                    "points. Each row says where it comes from. --apply inserts "
                    "begin/end pairs tagged `// echolot:mark`; --remove deletes "
                    "exactly those lines.")
    mk.add_argument("--root", default=None,
                    help="repository root (default: the folder of the config -c names, "
                         "else the current directory)")
    mk.add_argument("-c", "--config", default=None,
                    help="for project.package (which app module) and instrumentation.allowed")
    mk.add_argument("--local", help="path to local.yml (defaults to alongside)")
    mk.add_argument("--module", help="the app module when several declare a launcher, e.g. :app")
    mk.add_argument("--pools", action="store_true",
                    help="instead of markers: where a thread or pool is created "
                         "with the JDK's default naming, so the report says "
                         "`pool-7-thread-1` where a name would do")
    mk.add_argument("--from-anr", metavar="REPORT",
                    help="take the targets from an ANR report's frames instead "
                         "of the manifest — what was on the stack when it froze")
    mk.add_argument("--mapping", metavar="MAPPING",
                    help="with --from-anr: the R8 mapping.txt of the build that "
                         "froze, to name back the frames R8 renamed (default: "
                         "project.mapping of the config)")
    mk.add_argument("--apply", action="store_true", help="insert the applicable markers")
    mk.add_argument("--remove", action="store_true",
                    help="delete the lines --apply wrote under --root; a line "
                         "that carries the `// echolot:mark` tag in any other "
                         "shape is listed with its file and line, and left "
                         "for you to clean by hand")
    mk.add_argument("--json", action="store_true", help="the plan as JSON")
    mk.set_defaults(func=cmd_mark)

    col = add("collect", "pipeline", "-n 5", "capture N traces of one scenario from a device")
    col.add_argument("-c", "--config", default="echolot.yml")
    col.add_argument("--local", help="path to local.yml (defaults to alongside)")
    col.add_argument("-n", "--iterations", type=int,
                     help="how many repeats (default from runner.iterations)")
    col.add_argument("-o", "--out", default=".echolot/traces")
    col.add_argument("--device", help="device serial, when there are several")
    col.add_argument("--scenario", metavar="NAME",
                     help="which of the config's scenarios to record (default: the "
                          "investigation's under --hunt, else the first)")
    col.add_argument("--hunt", metavar="N", type=_hunt_number,
                     help=HUNT_HELP.format(what="the round it records is the investigation's"))
    col.set_defaults(func=cmd_collect)

    ini = add("init", "yours", "", "install or update the .claude/ layer; checks the environment",
             description="The one command to know. First time: installs the .claude/ "
                    "layer. Later: brings untouched files up to date, keeps the "
                    "ones you edited, runs the environment check, and says what "
                    "to do next.")
    ini.add_argument("--into", default=None,
                     help="Android project root (default: the one whose echolot.yml is "
                          "here or in a folder above, else here)")
    # `--all`, and `--force` as the older spelling. The flag brings every
    # file of the layer up to date, the ones this project edited included —
    # they are echolot's copies, under the project's git. Named for what it
    # does rather than for insistence: an agent's harness that screens shell
    # commands for harm refused `init --force` twice on a real project, and
    # the person had to type it. Outside `.claude/` it touches one file, and
    # only where Codex was chosen: `.codex/rules/echolot.rules`, which is
    # echolot's alone as well. settings.json is merged under both.
    ini.add_argument("--all", dest="force", action="store_true",
                     help="update every file of the layer, the ones you edited too "
                          "(they are echolot's copies, under your git), and "
                          "Codex's rule with them")
    ini.add_argument("--force", dest="force", action="store_true", help=argparse.SUPPRESS)
    # The clients are read off the list `init` knows, so a new one cannot be
    # left out of the help the way gemini was.
    ini.add_argument("--for", dest="for_hosts", metavar="CLIENTS",
                     help="which agents to point at the tool: "
                          + ", ".join(h.key for h in layer.hosts.HOSTS)
                          + " — comma-separated, or `all`: every one but the "
                            "plugin, or but claude where the plugin is chosen, "
                            "since the two bring the same skills. Default: the choice "
                            "this project saved last time, else whichever it "
                            "shows evidence of")
    # Only the parser turns prompting on: cmd_init is also called directly,
    # by the self-check, with a Namespace that has none of these.
    ini.set_defaults(interactive=True)
    ini.add_argument("--no-input", dest="interactive", action="store_false",
                     help="never ask: keep the saved choice, or take the "
                          "detected set the first time (already implied "
                          "without a terminal)")
    ini.add_argument("--no-doctor", action="store_true",
                     help="skip the environment check at the end")
    # Named for whom the install is for. `--silent` read as "prints less",
    # beside `doctor -q`; `--local` is already a path to local.yml in every
    # command that takes one. Neither given: what this clone chose last time.
    who = ini.add_mutually_exclusive_group()
    who.add_argument("--private", dest="private", action="store_true", default=None,
                     help="for this clone only: everything init writes goes into "
                          "the repository's own ignore file, and no file git "
                          "tracks is written; kept for later runs")
    who.add_argument("--shared", dest="private", action="store_false",
                     help="for the team, the default: the layer and the "
                          ".gitignore lines are meant to be committed; undoes "
                          "--private")
    ini.set_defaults(func=cmd_init)

    # `init` backwards (#562). It shows the plan first and removes nothing
    # without a yes: typed on a terminal, `--yes` anywhere else.
    uni = add("uninit", "yours", "", "take echolot out of the project: what init wrote, "
              "and the markers", description="Shows what echolot put into the project "
              "and takes it out: the .claude/ layer, echolot's permission, its section in "
              "each agent's file, Codex's rule, the .gitignore lines or the private block, "
              "and the temporary markers. Files edited here, the config and the record "
              "of the work stay unless asked.")
    uni.add_argument("--into", default=None,
                     help="the project (default: the one whose echolot.yml is here or "
                          "in a folder above, else here)")
    uni.add_argument("--yes", action="store_true",
                     help="go ahead without asking — needed where there is no terminal")
    uni.add_argument("--dry-run", action="store_true",
                     help="show what would be taken out, and take out nothing")
    uni.add_argument("--all", dest="force", action="store_true",
                     help="the files of the layer edited here too, and an edited Codex "
                          "rule, as `init --all` overwrites them")
    uni.add_argument("--data", action="store_true",
                     help="echolot.yml, local.yml and all of .echolot/ too: traces, "
                          "reports, investigations, the run log")
    uni.set_defaults(func=cmd_uninit, interactive=True)

    # What recordings that failed or were stopped left (#1392), shaped as
    # `uninit` is: the list, then a question, `--yes` where there is no
    # terminal.
    cln = add("clean", "yours", "", "delete what recordings that failed or were stopped left behind",
              description="Lists what rounds of `collect` that failed or were stopped left "
              "in the project and on the phone, of no further use: half a set, the "
              "macrobenchmark's copies of traces echolot kept, recordings left on the phone. "
              "Only paths echolot wrote and the round recorded. The traces a failed round "
              "kept to explain its failure, and the half set a stopped round recorded, which "
              "is there to be read, wait until a round of the scenario passes. "
              "Reports, complete sets and anything a report or an investigation names "
              "are never listed.")
    cln.add_argument("--into", default=None,
                     help="the project (default: the one whose echolot.yml is here or "
                          "in a folder above, else here)")
    cln.add_argument("--yes", action="store_true",
                     help="go ahead without asking — needed where there is no terminal")
    cln.add_argument("--dry-run", action="store_true",
                     help="show what would be deleted, and delete nothing")
    cln.add_argument("--all", dest="force", action="store_true",
                     help="the traces failed rounds kept to explain their failure and the "
                          "half sets stopped rounds recorded too, before a round of their "
                          "scenario has passed")
    cln.set_defaults(func=cmd_clean, interactive=True)

    # The plugin, for each agent, beside the layer `init` installs: both put
    # echolot where an agent reads it. `cursor` is the one a command does,
    # since Cursor installs nothing from a repository for one person (#399).
    # The usage is not written `[cursor]`: rich reads a word in brackets as a
    # style, prints nothing for it, and the column comes out short.
    plg = add("plugin", "yours", "cursor",
              "copy the plugin into Cursor; alone, how each agent installs it",
              description="Claude Code and Codex install the plugin from the "
                          "marketplace in echolot's repository, and `echolot plugin` "
                          "says how. Cursor loads it from its folder for local "
                          "plugins: `echolot plugin cursor` copies this echolot's "
                          "plugin there, in place of an older copy. Run it again "
                          "after upgrading echolot.")
    plg.add_argument("host", nargs="?", choices=["cursor"],
                     help="copy this echolot's plugin into Cursor's folder for "
                          "local plugins, ~/.cursor/plugins/local")
    plg.set_defaults(func=cmd_plugin)

    cal = add("calibrate", "agent", "<trace...|dir>", "thresholds from known-healthy runs",
              description="Runs the detectors over repeats of one scenario on a build "
                          "known to be healthy, with their thresholds opened up, and "
                          "prints a detectors: section of thresholds derived from what "
                          "those runs measured. It does not edit the config: read the "
                          "numbers and copy what you keep into echolot.yml.")
    cal.add_argument("traces", nargs="+",
                     help="repeats of ONE scenario on a healthy build; a directory is the "
                          "one set in it, as analyze reads it: one scenario of collect's, "
                          "or one Macrobenchmark test's latest sitting, what was left out "
                          "said")
    cal.add_argument("-c", "--config", default="echolot.yml",
                     help="the project config, for the process and the scenario's window "
                          "(default: echolot.yml in cwd)")
    cal.add_argument("--local", help="path to local.yml (defaults to alongside)")
    cal.add_argument("--scenario", metavar="NAME",
                     help="which of the config's scenarios the traces are (default: the one "
                          "they were recorded as, else the open investigation's, else the "
                          "first)")
    cal.add_argument("--test", metavar="NAME",
                     help="which test of a Macrobenchmark's directory to read, as analyze "
                          "lists them or Class#method (default: the one the scenario's "
                          "runner.gradle_args runs, else the only one there)")
    cal.add_argument("--min-sample", type=int, default=10,
                     help="below this many values no threshold is derived")
    cal.add_argument("--below-defaults", action="store_true",
                     help="propose a threshold below the shipped default too; "
                          "without it, the default is kept")
    cal.add_argument("-j", "--jobs", type=_jobs, default=None, metavar="N",
                     help="how many traces to read at once, each in its own "
                          "trace_processor (default: as many as the cores and half "
                          "the memory allow; 1 reads them one after another). The "
                          "section is the same either way")
    cal.set_defaults(func=cmd_calibrate)

    an = add("analyze", "pipeline", "<trace...|dir>", "run the detectors, build a Marker Report",
             description="Run the detectors over one trace or repeats of one "
                    "scenario and write the Marker Report. Thresholds: the "
                    "detector's defaults, then the config's detectors section, "
                    "then --set; --defaults skips the config's section.")
    an.add_argument("traces", nargs="+",
                    help="one trace, or repeats of one scenario; a directory is the one "
                         "set in it: one scenario of collect's, or one Macrobenchmark "
                         "test's latest sitting, what was left out said")
    an.add_argument("-c", "--config", default="echolot.yml",
                    help="the project config (default: echolot.yml in cwd)")
    an.add_argument("--local", help="path to local.yml (defaults to alongside)")
    an.add_argument("--scenario", metavar="NAME",
                    help="which of the config's scenarios the traces are: its window "
                         "(default: the investigation's under --hunt, else the first)")
    an.add_argument("--test", metavar="NAME",
                    help="which test of a Macrobenchmark's directory to read, as analyze "
                         "lists them or Class#method (default: the one the scenario's "
                         "runner.gradle_args runs, else the only one there)")
    an.add_argument("--hunt", metavar="N", type=_hunt_number,
                    help=HUNT_HELP.format(what="a copy of the report is filed under it"))
    an.add_argument("-o", "--out", default=None,
                    help="where report.md and report.json go; a relative path "
                         "is taken from the config's directory (default: "
                         ".echolot/out next to the config, and "
                         ".echolot/out/<scenario> for a config with scenarios:; "
                         "with --defaults, --set or --range, look/ under it, beside the "
                         "latest report)")
    an.add_argument("--set", action="append", default=[],
                    metavar="DETECTOR.PARAM=VALUE",
                    help="override one threshold for this run only, e.g. "
                         "--set main_thread_block.min_slice_ms=16; repeatable")
    an.add_argument("--whole-trace", action="store_true",
                    help="take the whole trace as the window, for a recording made "
                         "outside the config's scenarios: no anchor is looked for, "
                         "the report's scenario is `whole-trace`, and it goes to "
                         ".echolot/out/whole-trace")
    an.add_argument("--range", metavar="START..END",
                    help="take this stretch of one trace as the window: two raw "
                         "trace timestamps in nanoseconds, as Perfetto shows them "
                         "(184239100000000..184239900000000), or two offsets from "
                         "the trace's start in milliseconds (500ms..900ms). The "
                         "scenario's process and thresholds apply; the report is a "
                         "look, and goes to look/ beside the latest report")
    an.add_argument("--defaults", action="store_true",
                    help="ignore the config's detectors section: every detector, "
                         "built-in thresholds. To see what the shipped numbers "
                         "say without touching the config")
    an.add_argument("--root", metavar="DIR",
                    help="the checkout the traces were recorded from, to place "
                         "rows in its files and tell its composables from the "
                         "libraries' (default: project.root, then the config's "
                         "directory)")
    an.add_argument("--html", action="store_true",
                    help="also write report.html beside report.json: the same report "
                         "as a page for a person, one file that opens from disk. A "
                         "report.html that is already there is written again without "
                         "this flag too")
    an.add_argument("--full", action="store_true",
                    help="print the whole report into a pipe too. Outside a terminal "
                         "analyze prints the overview `echolot report` prints; a "
                         "terminal gets the whole report anyway")
    an.add_argument("-j", "--jobs", type=_jobs, default=None, metavar="N",
                    help="how many traces to read at once, each in its own "
                         "trace_processor (default: as many as the cores and half "
                         "the memory allow; 1 reads them one after another). The "
                         "report is the same either way")
    an.add_argument("--no-cache", action="store_true",
                    help="read every trace again, and keep nothing: without it a trace "
                         "read before, with the same echolot, trace_processor and "
                         "config, comes from the project's .echolot/cache/traces/ "
                         "and runs no SQL. The report is the same either way")
    an.add_argument("--noise", action="store_true",
                    help="also split the set in two many times, compare each pair of "
                         "halves the way compare does, and say how many rows hold with "
                         "nothing changed: this scenario's own noise, and the floor that "
                         "quiets it. Printed after the report and written beside it, "
                         f"noise.md and noise.json. Needs {flags.MIN_RUNS} traces "
                         "or more")
    an.add_argument("--splits", type=_splits, default=None, metavar="N",
                    help=f"with --noise: how many random splits (default: {flags.SPLITS}, "
                         "or every split there is when there are fewer)")
    an.add_argument("--seed", type=int, default=None, metavar="N",
                    help=f"with --noise: the seed the splits are drawn from (default: "
                         f"{flags.SEED}); the same seed gives the same numbers")
    an.add_argument("--runs-for", type=_runs_for_duration, metavar="DURATION",
                    help="estimate runs a side needed to resolve a move of this size "
                         "from the set's spread, e.g. 50ms")
    an.set_defaults(func=cmd_analyze)

    cp = add("compare", "pipeline", "[<before.json> [<after.json>]]",
             "what changed between two Marker Reports",
             description="The delta between two reports, sorted by how much "
                    "each row moved, the main thread's moves that hold "
                    "first. With an investigation open and no "
                    "arguments: its previous round against the latest. One "
                    "path: that report against .echolot/out/report.json. "
                    "Two: exactly those.")
    cp.add_argument("paths", nargs="*",
                    help="the older report first, then the newer one")
    cp.add_argument("-c", "--config", default="echolot.yml", help=argparse.SUPPRESS)
    cp.add_argument("--local", help=argparse.SUPPRESS)
    cp.add_argument("--scenario", metavar="NAME",
                    help="whose latest report to compare against, for a config with "
                         "scenarios: (default: the named report's own scenario)")
    cp.add_argument("--hunt", metavar="N|WORDS",
                    help="an investigation's first report against its last")
    cp.add_argument("-o", "--out", default=None,
                    help="where comparison.md and comparison.json go (default "
                         ".echolot/out next to the config; with two reports named, "
                         "nowhere: the comparison is printed)")
    cp.add_argument("--floor-ms", type=float, default=flags.FLOOR_MS,
                    metavar="MS",
                    help="a move at or below this many ms is steady "
                         f"(default: {flags.FLOOR_MS:g})")
    cp.add_argument("--floor-pct", type=float,
                    default=flags.FLOOR_RATIO * 100, metavar="PCT",
                    help="or at or below this share of the earlier value; "
                         "the larger floor applies "
                         f"(default: {flags.FLOOR_RATIO * 100:g})")
    cp.add_argument("--plain", action="store_true",
                    help="the comparison in plain words, for a person: better, worse or no "
                         "clear change, and which way each check moved. It is kept in "
                         "comparison.json too, under `plain`")
    cp.add_argument("--html", action="store_true",
                    help="write the comparison as a page for a person, beside "
                         "comparison.json (comparison.html): one file that opens from disk")
    cp.add_argument("--names", action="store_true",
                    help="print every slice name that is in every run of one side and in "
                         "no run of the other, in place of the comparison, which lists "
                         f"{flags.NAMES_SHOWN} a side")
    cp.set_defaults(func=cmd_compare)

    gd = add("guide", "agent", "[<topic>]",
             "how to work with this tool — for any agent, not only Claude Code")
    # Read off the topics `guide` itself reads: the list written out by hand
    # went on without `anr` once it shipped. The report's parts go by the word
    # after their prefix: a row of `report-…` words breaks at a hyphen in
    # argparse and not in Rich, and the help reads the same in both (#854).
    prefix = layer.REPORT_TOPIC_PREFIX
    topics = sorted(t for t in layer.guide_topics() if t != "overview")
    gd.add_argument("topic", nargs="?",
                    help="overview (default), " + ", ".join(
                        t for t in topics if not t.startswith(prefix))
                    + f"; and {prefix}<part> for each part of the report: " + ", ".join(
                        t.removeprefix(prefix) for t in topics if t.startswith(prefix)))
    gd.set_defaults(func=cmd_guide)

    ex = add("explain", "agent", "[<detector>]",
             "one detector: what it reads, its thresholds and the values in force, its columns",
             description="With a detector: what the trace has to hold for it, each "
                         "threshold with its unit, what it means and the value the "
                         "next `analyze` runs it with here — the default, the config's "
                         "or the scenario's — and what each column of its rows means. "
                         "Without one: the detectors, a line each. Read off the "
                         "detectors' own files and the config; opens no trace.")
    ex.add_argument("detector", nargs="?",
                    help="a detector's id, as `explain` lists them (default: the list)")
    ex.add_argument("-c", "--config", default="echolot.yml",
                    help="the project config, for the values in force (default: "
                         "echolot.yml in cwd, when there is one)")
    ex.add_argument("--local", help="path to local.yml (defaults to alongside)")
    ex.add_argument("--scenario", metavar="NAME",
                    help="the scenario whose thresholds to show, for a config with "
                         "several (default: the open investigation's, else the first)")
    ex.add_argument("--json", action="store_true",
                    help="the same as json: each detector's thresholds with value, "
                         "unit, source and meaning, and its columns")
    ex.set_defaults(func=cmd_explain)

    sc = add("scan", "agent", "[--root <repo>]",
             "what the repository says about itself: app, variants, benchmark, devices, a config to start from",
             description="The facts setup starts from, read off the tree rather than "
                         "by an agent reading build scripts: the app module and its "
                         "applicationId, flavours × build types and which variant to "
                         "measure on, the module with a MacrobenchmarkRule with its tests "
                         "and the sections it measures, the gradle tasks that run it, "
                         "the devices attached — and an echolot.yml to start from, every "
                         "value saying where it came from. Writes only its own line in "
                         ".echolot/log/runs.jsonl under the working directory.")
    sc.add_argument("--root", default=None, help="repository root (default: the project's "
                    "checkout: project.root, else the folder of its echolot.yml, else here)")
    sc.add_argument("--no-devices", action="store_true", help="do not ask adb")
    sc.add_argument("--json", action="store_true", help="the facts as json")
    sc.set_defaults(func=cmd_scan)

    rp = add("report", "agent", "[--detector <id>] [--top N]",
             "views of the last report: one detector's rows, the window, the markers",
             description="Reads a Marker Report that is already on disk and prints "
                         "one view of it: an overview of what fired, one "
                         "detector's rows with the evidence kept short, the "
                         "window and the device, or the markers. Writes only its "
                         "own line in .echolot/log/runs.jsonl, and with --html the "
                         "page beside the report. Default: "
                         ".echolot/out/report.json next to the config.")
    rp.add_argument("report", nargs="?",
                    help="a report.json (default: the scenario's latest, in .echolot/out "
                         "next to the config; one written with analyze -o is named here)")
    rp.add_argument("-c", "--config", default="echolot.yml", help=argparse.SUPPRESS)
    rp.add_argument("--scenario", metavar="NAME",
                    help="whose latest report, for a config with scenarios: (default: the first)")
    rp.add_argument("--detector", "-d", action="append", metavar="ID",
                    help="this detector's rows, longest first; repeatable")
    rp.add_argument("--top", type=_at_least_one, metavar="N",
                    help="how many rows (default: 5 for a detector, 15 for markers)")
    rp.add_argument("--window", action="store_true",
                    help="the window, the anchors, the main thread and the device")
    rp.add_argument("--markers", action="store_true",
                    help="the project's own names, measured")
    rp.add_argument("--wide", action="store_true",
                    help="do not cut the location and evidence columns")
    rp.add_argument("--json", action="store_true",
                    help="the same selection as json, rows cut to --top")
    rp.add_argument("--plain", action="store_true",
                    help="the report in plain words, for a person: one line per check, "
                         "marked by how much attention it needs")
    rp.add_argument("--html", action="store_true",
                    help="write the report as a page for a person, beside the report "
                         "read (report.html): one file that opens from disk")
    rp.set_defaults(func=cmd_report)

    rf = add("reflect", "tool", "[--last|--all]", "the same kind of report over an agent session")
    pick = rf.add_mutually_exclusive_group()
    pick.add_argument("--last", action="store_true",
                      help="the newest session that used echolot (default)")
    pick.add_argument("--session", metavar="ID",
                      help="a session id, or its first characters")
    pick.add_argument("--hunt", metavar="N", type=_hunt_number,
                      help="the session that worked inside investigation N, as the run log names it")
    pick.add_argument("--since", metavar="2h",
                      help="every session that used echolot in the last 2h / 30m / 3d")
    pick.add_argument("--all", action="store_true",
                      help="every session that used echolot, plus a summary")
    rf.add_argument("--list", action="store_true",
                    help="only list the candidate sessions, write nothing")
    rf.add_argument("--full", action="store_true",
                    help="print one session's whole report into a pipe too. Outside a "
                         "terminal it is the session's row of the summary --all "
                         "prints; a terminal gets the whole report anyway")
    rf.add_argument("--project", metavar="ROOT",
                    help="the application project the agent worked in (default: the "
                         "one this folder is in, where its echolot.yml is)")
    rf.add_argument("--from-log", action="store_true",
                    help="read .echolot/log/runs.jsonl only, ignoring any "
                         "agent transcript — what every client but Claude Code "
                         "and Codex gets by default")
    rf.add_argument("--transcripts", metavar="DIR",
                    help="a Claude Code transcript directory, if not "
                         "~/.claude/projects/<slug>; Codex sessions are then "
                         "left out")
    rf.add_argument("-c", "--config", default="echolot.yml",
                    help="the project config, for the protocol checks: a path "
                         "from here, as everywhere else; without it, "
                         "echolot.yml in --project")
    rf.add_argument("--local", help="path to local.yml (defaults to alongside)")
    rf.add_argument("-o", "--out", metavar="DIR",
                    help="where the reports go: a path from here, as everywhere "
                         "else; without it, .echolot/reflect in --project")
    rf.set_defaults(func=cmd_reflect)

    # Claude Code runs it, wired by `init` and by the plugin; nobody types it.
    # `main` hands it the call before this parser is built (`_hook_call`):
    # what is registered here is its line in the list and its `--help`.
    hk = add("hook", "agent", "<event>",
             "a Claude Code hook: perf-hunter's steps against the protocol, refused",
             description="Reads a Claude Code hook event on stdin and answers in Claude "
                         "Code's hook format. It acts only inside perf-hunter, or a "
                         "subagent that started on `echolot guide loop`: PreToolUse "
                         "denies an Edit or Write outside instrumentation.allowed or "
                         "under build/ or generated/, and a Bash line that reads "
                         "report.json by hand or opens a trace; SubagentStop sends the "
                         "hunter back once when `echolot hunt --verdict` would refuse its "
                         "verdict or markers are left in the sources. Each refusal is a "
                         "line of .echolot/log/hooks.jsonl, which `reflect` reads. "
                         "Anything it cannot read lets the step through, and it exits 0 "
                         "every time.")
    hk.add_argument("event", choices=("PreToolUse", "SubagentStop"),
                    help="the hook event, as Claude Code names it")
    hk.set_defaults(func=cmd_hook)

    web = add("ui", "yours", "", "a page in the browser: is the setup ready, check the app, the reports",
              description="Starts a small server on 127.0.0.1, opens the browser on it and "
                          "runs until Ctrl-C. The page shows whether this computer, the "
                          "phone and the app are ready, the reports and investigations "
                          "there are, and every setting with what `echolot` and `echolot "
                          "scan` say behind it. Its button checks the app: it runs "
                          "`collect`, `analyze --html` and, once a report was there "
                          "before, `compare`, as the commands they are, and shows how far "
                          "the run is. In a project with no config its first button sets "
                          "one up: it writes the `echolot.yml` that `echolot scan` drafts "
                          "for how the app opens, never over a file that is there, and "
                          "runs `echolot init` where echolot was never set up. From a "
                          "report it can start your own Claude Code or Codex on the checks you "
                          "tick, under your account and at its cost, once a screen has "
                          "said what it will do. The project "
                          "is read anew for every page; the "
                          "address carries a token made at every start, and a request "
                          "without it is refused. Reading a page writes nothing.")
    web.add_argument("-c", "--config", default="echolot.yml",
                     help="the project config (default: echolot.yml here)")
    web.add_argument("--port", type=_port, metavar="N",
                     help="listen on this port of 127.0.0.1 (default: a free one)")
    web.add_argument("--no-open", action="store_true",
                     help="do not open the browser: print the address and wait")
    web.set_defaults(func=cmd_ui)

    p.description = _describe(entries)
    _in_colour(p, sub.choices.values())
    return p


def _in_colour(main_parser: argparse.ArgumentParser, commands) -> None:
    """Rich's formatters for what the parsers print, from here on.

    Importing rich-argparse imports no rich; making the first formatter
    does, and that happens only for a help, a usage line or an error.
    """
    from rich_argparse import RawDescriptionRichHelpFormatter, RichHelpFormatter

    # rich-argparse title-cases the section headings — "Usage:", "Options:",
    # "Positional Arguments:". Every other Python program on the same machine
    # writes them the way argparse does, and colour is the whole reason the
    # formatter is here; the wording is not part of the deal. `str` leaves the
    # headings alone. Set on the base class, which the Raw variant inherits.
    RichHelpFormatter.group_name_formatter = str
    main_parser.formatter_class = RawDescriptionRichHelpFormatter
    for parser in commands:
        parser.formatter_class = RichHelpFormatter


# What this tool prints that a legacy code page has no room for: the arrows
# of `status` and `init`, the ≠ of a file init kept, the ⚠ of a report, the
# ✓ of init's picker. The last two are in no Windows code page at all.
OWN_SYMBOLS = "→↑≠⚠✓"


def _streams_that_carry_the_output() -> None:
    """Standard streams that cannot carry what this tool prints, made to.

    On Windows, Python 3.10–3.14 encode redirected output in the ANSI code
    page — cp1252 and its neighbours — and UTF-8 becomes the default only in
    3.15 (PEP 686). Behind a pipe, `init` wrote .gitignore and hosts.json,
    reached its first `↑` and died with a UnicodeEncodeError, the layer not
    installed; `echolot` and `doctor -q` died on the `→` of a stale layer.
    Agents and CI always read this tool through a pipe.

    UTF-8, rather than the same code page with `errors="replace"`, which
    would also have stopped the crash, because of who reads a pipe. An agent
    does, and the agents `init` points at this tool read a command's output
    as UTF-8; so does a CI log, and so does whatever parses `--json`, which
    RFC 8259 puts in UTF-8 between systems. To every one of them a replaced
    character is data lost without a word: a slice name, a path or a glob
    comes back with a `?` in it, the agent pastes it into the next command,
    and the tool is asked about a name that is in no trace. UTF-8 carries
    every character as itself, and it is what 3.15 does anyway, so a reader
    that works with 3.15 works with this.

    `backslashreplace` on the way out is for what even UTF-8 cannot carry —
    a lone surrogate out of an undecodable file name — so that nothing
    printed can raise. stdin is read once, by init's picker, from a terminal
    only; it is decoded as UTF-8 the same way, with `replace`, since the
    picker understands nothing but ASCII and a stray byte is then one more
    word it ignores instead of a traceback.

    A stream that can carry the symbols is left as it is: UTF-8 everywhere
    else, and the Windows console, which Python has written in UTF-16 since
    3.6. So is one that is not a real stream — a StringIO a test or the
    self-check put there, a stdin that is closed. Nothing here may stop the
    command it runs in front of, so nothing here raises.
    """
    for stream, errors in ((sys.stdout, "backslashreplace"),
                           (sys.stderr, "backslashreplace"),
                           (sys.stdin, "replace")):
        try:
            OWN_SYMBOLS.encode(stream.encoding)
        except Exception:
            with contextlib.suppress(Exception):
                stream.reconfigure(encoding="utf-8", errors=errors)
            continue
        # It carries the symbols; a strict one still raised on a lone
        # surrogate, which is what a file name that is not UTF-8 decodes to.
        if getattr(stream, "errors", None) == "strict":
            with contextlib.suppress(Exception):
                stream.reconfigure(errors=errors)


class _LastWords:
    """stderr, remembering the lines it carried.

    `recorder.failed` keeps a refusal's sentence in the run log, and most
    refusals never called it: their lines held `exit: 2` and nothing else.
    What the command last said on stderr is that sentence, whichever
    command it was.
    """

    def __init__(self, stream) -> None:
        self.stream = stream
        self.lines: list[str] = []

    def write(self, text: str) -> int:
        written = self.stream.write(text)
        self.lines = (self.lines + [ln.strip() for ln in text.splitlines()
                                    if ln.strip()])[-20:]
        return len(text) if written is None else written

    def reason(self) -> str | None:
        said = next((ln for ln in reversed(self.lines)
                     if ln.startswith(("error:", "config error:"))), None)
        return said or (self.lines[-1] if self.lines else None)

    def __getattr__(self, name: str):
        return getattr(self.stream, name)


def _record_bad_call(argv: list[str] | None, started: float, said: str | None) -> None:
    """A call argparse refused, in the run log like any other run.

    It refuses by raising SystemExit(2) from `parse_args`, before the
    recorder knew the run, so an agent's wrong flag and the retry after it
    were missing from every log `reflect` reads.
    """
    words = list(sys.argv[1:] if argv is None else argv)
    sub = next((a for a in build_parser()._actions
                if isinstance(a, argparse._SubParsersAction)), None)
    known = set(sub.choices) if sub else set()
    cmd = next((w for w in words if w in known), words[0] if words else None)
    with contextlib.suppress(Exception):
        # The arguments were refused, so no flag names the project: the one
        # the working directory is in.
        recorder.at(_folder_there(project_mod.resolve()))
        recorder.failed(said or "the arguments were refused")
        recorder.record(argparse.Namespace(cmd=cmd), words, started, exit_code=2)


def _folder_there(project: project_mod.Project) -> Path | None:
    """The project's folder for the run log, when it is there. Only a
    directory that is there: `init --into <typo>` refused, and then the log
    created the directory it had refused."""
    return project.folder if project.folder.is_dir() else None


def _hook_call(argv) -> list[str] | None:
    """The arguments of `echolot hook`, when that is the call and no help is asked.

    It goes round everything else `main` does. A hook runs on every tool call
    of every session in the project, so it is no run of the tool to log; and
    argparse refuses a word it does not know with exit 2, which Claude Code
    reads as a refusal of the call the hook was asked about (`hook.py`).
    """
    words = list(sys.argv[1:] if argv is None else argv)
    if words[:1] != ["hook"] or {"-h", "--help"} & set(words):
        return None
    return words[1:]


def cmd_hook(args) -> int:
    """`echolot hook <event>`, should it come through the parser after all."""
    from . import hook
    recorder.skip()
    return hook.main([args.event])


def main(argv=None) -> int:
    hooked = _hook_call(argv)
    if hooked is not None:
        from . import hook
        return hook.main(hooked)
    # First: argparse prints too — a usage line, `--help` — and the first
    # character a stream cannot carry is a traceback wherever it comes.
    _streams_that_carry_the_output()
    started = time.time()
    heard = _LastWords(sys.stderr)
    try:
        with contextlib.redirect_stderr(heard):
            args = build_parser().parse_args(argv)
    except SystemExit as e:
        # `--help` and `--version` leave with 0 and stay out of the log.
        if e.code not in (0, None):
            _record_bad_call(argv, started, heard.reason())
        raise
    # Every invocation leaves one line in .echolot/log/runs.jsonl — the tool's
    # own record of what was asked and how it went, independent of whichever
    # agent (or human) was typing. `echolot reflect` reads it later.
    #
    # Which project's log, decided before the command runs: it has to hold
    # even when the command fails, and a failure is exactly the line worth
    # keeping. The same project the command works on, resolved once here
    # (#830): from `app/`, `hunt` kept its investigation in the project and
    # wrote its line to `app/.echolot/log`, where `reflect` never looked
    # (#835).
    args.where = project_mod.resolve(args)
    recorder.at(_folder_there(args.where))
    heard = _LastWords(sys.stderr)
    try:
        with contextlib.redirect_stderr(heard):
            code = args.func(args)
            sys.stdout.flush()
    except BrokenPipeError:
        # The reader closed the pipe early — `| head`. Not a fault: the rest
        # of the output goes nowhere, and the run is logged without a
        # traceback, with the exit code a shell gives SIGPIPE.
        with contextlib.suppress(Exception):
            os.dup2(os.open(os.devnull, os.O_WRONLY), sys.stdout.fileno())
        recorder.record(args, argv, started, exit_code=141)
        return 141
    except (OSError, UnicodeError) as e:
        # A file the person named that cannot be read or written: a
        # directory given as a report, a trace without read permission, an
        # -o that is a file, a config that is not UTF-8. A sentence and exit
        # 2, the way every refusal reads; a traceback is for faults in echolot.
        print(f"error: {e}", file=sys.stderr)
        recorder.failed(str(e))
        recorder.record(args, argv, started, exit_code=2)
        return 2
    except tpshell.Failed as e:
        # A trace_processor that did not start, or stopped, or could not be
        # reached: whatever was reading cannot go on, and nothing it wrote
        # would be whole. The trace and the binary are in the sentence
        # (#872). Not an Exception, so that no detector reads it as its own
        # failure (tpshell.py).
        print(f"error: {e}", file=sys.stderr)
        recorder.failed(str(e))
        recorder.record(args, argv, started, exit_code=2)
        return 2
    except BaseException as e:
        recorder.record(args, argv, started, exit_code=1, error=e)
        raise
    if code not in (0, None) and recorder.reason() is None and heard.reason():
        recorder.failed(heard.reason())
    recorder.record(args, argv, started, exit_code=code)
    return code


if __name__ == "__main__":
    raise SystemExit(main())
