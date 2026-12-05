"""The analysis engine: a trace and a config in, a Marker Report out.

Everything `analyze` does between opening the trace and handing the rows to
`report.build`: which process is the app, the window the scenario ran in, the
start-up breakdown, the device and how the build was compiled, what the
sampler recorded, the main thread's budget, frames, crowding, the project's
own markers and every slice name, and each detector's rows with what ran
behind them.

It prints nothing to stdout and parses no arguments. `main.py` keeps the
command line: it reads the config, calls `analyze_trace`, and writes and
prints what comes back. Kept apart so that the line between the two stays
visible, and so that `selftest`, `ui` and the rest can ask for a report
without loading the CLI (#530).
"""

from __future__ import annotations

import fnmatch
import re
import sys
from pathlib import Path
from typing import TYPE_CHECKING, Any

from . import compare as compare_mod
from . import critical as critical_mod
from . import launch as launch_mod
from . import mapping as mapping_mod
from . import needs as needs_mod
from . import place as place_mod
from . import recording as recording_mod
from . import names as names_mod
from . import report as report_mod
from . import merge as merge_mod
from . import stacks as stacks_mod
from .config import LAUNCH, NO_ANCHOR, PACKAGE, WHOLE, Config, ConfigError, NoWindow
from .tp import (TraceSession, load_detectors, render_sql, samples_asked, sql_value,
                 toolchain_info, zip_realtime)

if TYPE_CHECKING:
    from . import trace_cache


SQL_DIR = Path(__file__).parent / "sql"
DETECTOR_DIR = SQL_DIR / "detectors"
_OTHERS_SHOWN = 5   # processes named besides the chosen one when a mask is wide


# How trace_processor labels the tracks that `Trace.beginAsyncSection` writes
# to, and what this tool prints in the thread column for a section that has
# no thread. The label rather than a blank: an empty cell reads as a thread
# whose name was lost, and this is a section that never had one. See
# `_aslice` in context.sql for why those sections are read at all.
ASYNC_TRACK = "atrace_async_slice"
ASYNC_THREAD = "(async)"

# A detector parameter that holds the temporary markers' prefix: it decides
# which names a detector treats as the agent's markers.
MARKER_PREFIX_PARAMS = ("marker_prefix",)


def marker_prefix_params(d, cfg: Config) -> dict[str, str]:
    """The project's `Config.temp_prefix` for each of `d`'s parameters that
    holds the markers' prefix, where it is not that parameter's default.

    `repeated_work.marker_prefix` was read by no Python code, so a project
    with its own prefix never got a near miss, and its report said
    `AGENTTMP_` beside a `markers` section saying `PERFHUNT_` (#874). The
    config's `detectors:` section and `--set` still win: they are laid over
    this.
    """
    prefix = cfg.temp_prefix
    return {k: prefix for k in MARKER_PREFIX_PARAMS
            if k in d.params and d.params[k] != prefix}


def plan_detectors(cfg: Config, *, cli_overrides: dict[str, dict] | None = None,
                   use_defaults: bool = False, detectors: list | None = None) -> list[tuple]:
    """Which detectors run, with which overrides, from where.

    Pure — no trace, no trace_processor — so the self-check can pin the
    rules without spinning up a session per case. Returns
    [(detector, overrides, source)] with source `default`, or what gave the
    numbers joined by `+`, in this order: `config` (the top-level
    `detectors:`), `scenario` (the scenario's own `detectors:` under
    `scenarios:`), `cli` (`--set`).

    Also where a threshold of the wrong kind is refused. That has to happen
    here rather than at render time: `analyze_trace` renders inside a
    `try/except` that turns any failure into one detector's error line, and a
    value the config cannot mean is a config error — the same answer
    `parse_set` already gives a `--set` typo, before a trace is opened.
    """
    # `detectors`: the shipped ones, read once by a caller that plans every
    # scenario of a config (`state.refused_by_analyze`).
    detectors = list(detectors) if detectors is not None else load_detectors(DETECTOR_DIR)
    if not use_defaults:
        cfg.unknown_detectors({d.id for d in detectors})
    cli_overrides = cli_overrides or {}
    cfg_overrides = {} if use_defaults else cfg.detector_overrides
    own = {} if use_defaults else cfg.scenario_overrides
    # Only what the config turned off, and only what it turned off on purpose.
    # `--set` on a detector asks for it by name, which outranks a `false`.
    off = (set() if use_defaults else cfg.disabled_detectors) - set(cli_overrides)
    detectors = [d for d in detectors if d.id not in off]
    if not detectors:
        raise ConfigError("every detector is turned off in this config")
    plan = []
    for d in detectors:
        from_cfg = dict(cfg_overrides.get(d.id) or {})
        from_cli = dict(cli_overrides.get(d.id) or {})
        # The project's prefix, under what the config and `--set` say: not a
        # threshold, so `--defaults` keeps it and the source does not name it.
        overrides = {**marker_prefix_params(d, cfg), **from_cfg, **from_cli}
        # A threshold the scenario sets is the scenario's, whatever the top
        # says about it; the rest of the config's numbers are the config's.
        mine = own.get(d.id) or {}
        from_scenario = {k: v for k, v in from_cfg.items() if k in mine}
        from_top = {k: v for k, v in from_cfg.items() if k not in mine}
        source = "+".join(
            s for s, on in (("config", bool(from_top)), ("scenario", bool(from_scenario)),
                            ("cli", bool(from_cli))) if on
        ) or "default"
        # Named per side, so the message points at the file or at the flag
        # rather than at "somewhere in the thresholds".
        for values, whose in ((from_top, "from the config"),
                              (from_scenario, f"from scenarios.{cfg.scenario_name}.detectors"),
                              (from_cli, "from --set")):
            try:
                d.check(values, whose)
            except ValueError as e:
                raise ConfigError(str(e)) from e
        plan.append((d, overrides, source))
    return plan


def analyze_trace(trace, cfg: Config, tp_binary: str | None = None, *,
                  cli_overrides: dict[str, dict] | None = None,
                  use_defaults: bool = False,
                  tp_source: str | None = None,
                  cache: trace_cache.Kept | None = None) -> dict:
    """The core of a run: trace + config → Marker Report.

    Separate from cmd_analyze because it has two callers: the command, which
    reads the config from a file and writes the report to disk, and the
    self-check, which keeps the config in memory and compares the result with
    expectations. Raises ConfigError.

    Thresholds come from four places, in this order: the detector's own
    defaults, the config's `detectors:` section, the scenario's own
    `detectors:` when the config names several, then `--set` from the command
    line. `--defaults` drops the config's two — every detector, built-in
    numbers, the config untouched. Each detector in the report says which it
    got (`params_source`), so a reader can tell calibrated numbers from the
    shipped ones, and a scenario's from the config's, without opening it.

    A detector with `@fires` returns every row it measured (#832): the rows
    its predicate passed are its rows, and the rest, from `report.FLOOR_MS`,
    go to the merge beside them, which keeps what no repeat showed as the
    detector's `below`.

    `cache` is the project's kept reports (#571): a trace read before, with
    everything this reads the same, comes back from there without a
    trace_processor, and one read now is kept, with what the checkout
    answered while it was read, which the cache asks again before it hands
    the report back (see trace_cache.py).
    """
    plan = plan_detectors(cfg, cli_overrides=cli_overrides, use_defaults=use_defaults)
    if cache is not None:
        rep = cache.report(trace, cfg, plan, tp_binary, tp_source,
                           read=lambda asked: _read_trace(trace, cfg, plan, tp_binary,
                                                          tp_source, asked),
                           holds=lambda asked: checkout_holds(asked, cfg))
    else:
        rep = _read_trace(trace, cfg, plan, tp_binary, tp_source, None)
    # Said on every reading, a kept one too: the report alone cannot tell
    # a `.zip` that lost its clock from a trace that never had one (#1383).
    said = no_clock_said(trace, rep.get("recorded_at"))
    if said:
        print(f"[!] {said}", file=sys.stderr)
    return rep


def _read_trace(trace, cfg: Config, plan: list[tuple], tp_binary: str | None,
                tp_source: str | None, checkout: dict | None) -> dict:
    """`analyze_trace` with the trace opened and read: what the cache keeps.
    `checkout`, when given, is filled with what the checkout answered."""
    # Refused here, like a threshold of the wrong kind: before a trace is opened.
    budget_ms = cfg.scenario_budget_ms
    results = []
    package = str(cfg.value(PACKAGE) or "")
    # The build's R8 mapping, read before the trace is opened: a path that is
    # not there is the config's mistake, and is said before any work is done.
    # The packet is kept in the config's project, `.echolot/cache/` (#558).
    # It names sampled frames and nothing else, so a recording whose config
    # asked for no sampler, which holds no sample, does not read it: a large
    # app's mapping costs seconds to read, and names nothing there.
    mapping = cfg.mapping
    if mapping is not None and samples_asked(Path(trace)) is False:
        mapping = None
    extra = mapping_mod.packet_for(
        mapping, Path(cfg.path).resolve().parent if cfg.path else None) if mapping else None

    with TraceSession(trace, tp_binary, extra=extra) as tp:
        procs = _resolve_process(tp, cfg.process, str(trace), scenario=cfg)
        # The masks as this run has them: `--set` moves a boundary the same
        # way the config does, and `_claimed_name` is drawn from where they
        # stand rather than from where the file left them.
        bounds = _setup_context(tp, cfg, procs[0]["upid"],
                                {d.id: ov for d, ov, _ in plan if ov}, trace=str(trace),
                                checkout=checkout)
        window = _window_info(tp, cfg, procs, bounds if "defined_by" in bounds else None)
        main_name = _main_thread_name(tp, window.get("pid"))
        if main_name:
            window["main_thread_name"] = main_name
        environment = _environment_info(
            tp, package or str(procs[0].get("name") or "").split(":")[0],
            mapped=extra is not None)
        # Whether the device was cooled before this repeat is in the record
        # `collect` kept beside the set, not in the trace (#522).
        from . import runner
        cooled = runner.cooldown_record(Path(trace))
        if cooled is not None:
            environment["cooldown"] = cooled
        # Whether it was an emulator's, as `collect` kept it (#1390): the
        # report says so, and `compare` refuses it against a phone's.
        emulator = recording_mod.kept(Path(trace), "emulator")
        if isinstance(emulator, bool):
            environment["emulator"] = emulator
        # The app's process taken by the name the kernel cut, not by the mask.
        if procs[0].get("by_tail"):
            environment["process_matched"] = f"{CUT_NAME_SAID}{procs[0]['by_tail']}"
        environment["debuggable"] = _debuggable(
            tp, package or str(procs[0].get("name") or "").split(":")[0], trace)
        markers = _markers_info(tp, cfg)
        # The slices the temporary markers sit in: a detector keeps their
        # rows however little self time the markers left them.
        marked = frozenset(p for r in markers["rows"] for p in r.get("parents") or {})
        # Every slice name of the window, for `compare` to set against the
        # other set's (#610). The merge keeps what it needs of it.
        try:
            names = _slice_names_info(tp, markers)
        except Exception as e:  # the report stands without it, as without a detector
            names = None
            print(f"[!] slice names: {e}", file=sys.stderr)
        # How the trace was recorded: what it asked the device for, and what
        # `collect` kept beside it (#533).
        recording = recording_mod.of_trace(tp, trace)
        recorded_at = _recorded_at(tp, trace)
        # What each detector's silence can be taken to mean: whether the trace
        # holds what it reads (#441). Asked once, of the sources the planned
        # detectors name.
        held = needs_mod.survey(tp, environment,
                                {n for d, _, _ in plan for n in d.needs})
        # A detector of a debugging recording only, on a trace that is not
        # one, is left out: not run, not said to be missing, not turned off
        # (#1387).
        debugging = {d.id for d, _, _ in plan if needs_mod.left_out(d.needs, held)}
        plan = [p for p in plan if p[0].id not in debugging]
        # What ran behind a row is read only where a sampler ran: a trace
        # without samples gets the report it always got. The checkout, for
        # whose code is whose, is the config's directory, and there is none
        # for a config that lives in memory.
        sampled = bool((environment.get("sampling") or {}).get("started"))
        root = _stacks_root(cfg)
        # What the main thread ran in the whole window, function by function,
        # for `compare` to set against the other side's (#1065).
        if sampled and window.get("main_thread"):
            try:
                fx = _main_thread_functions(tp)
            except Exception as e:  # the window stands without it
                fx = None
                print(f"[!] main thread stacks: {e}", file=sys.stderr)
            if fx is not None:
                window["main_thread"]["functions"] = fx

        _include_modules(tp, [d for d, _, _ in plan])
        # The names each folded name stands for, for the rows' `variants`.
        families = _families_of(tp)

        # The main thread's time behind every row, for `_in_rows`, and the
        # detectors whose rows could not be placed on it.
        spans: list[tuple[int, int]] = []
        uncounted: list[str] = []
        for d, overrides, source in plan:
            try:
                sql, params = d.render(overrides)
                rows = tp.query(sql)
                err = None
            except Exception as e:  # SQL is version-fragile — never fail the run
                # The values it was asked to run with, as `render` resolves
                # them. The shipped ones in their place made a calibrated
                # detector that failed read as one whose thresholds moved,
                # to `compare` and to anyone reading the report.
                rows, params, err = [], {**d.params, **(overrides or {})}, str(e)
                print(f"[!] {d.id}: {e}", file=sys.stderr)
            _with_variants(rows, d.identity, families)
            # A detector with `@fires` returns every row it measured, each
            # with `over_bar`: the rows to show, and the rest (#832).
            under = None
            if d.fires and not err:
                rows, under = _over_bar(rows, marked)
            if rows:
                try:
                    # The rows shown: the main thread's share the report's
                    # rows name is what a reader sees named (`_in_rows`).
                    behind = _spans_behind(tp, d, params, rows)
                except Exception as e:  # the same leniency as the query above
                    behind = None
                    print(f"[!] {d.id} @intervals: {e}", file=sys.stderr)
                if behind is None:
                    uncounted.append(d.id)
                else:
                    spans.extend(behind)
            # What ran behind a row: the evidence for the rows shown, and each
            # function's share for those under the bar too, which `compare`
            # sets a row of the other side against (#1065).
            if sampled and d.samples_sql and (rows or under):
                try:
                    _stacks_behind(tp, d, params, rows, package, root, under or [],
                                   checkout)
                except Exception as e:  # the rows stand without it
                    print(f"[!] {d.id} @samples: {e}", file=sys.stderr)
            # Where each row's longest occurrence is, for the link that opens
            # the trace on it (#132): every row measured, under the bar too,
            # since the merge takes the place from the repeat whose longest
            # it is, shown there or not. Last: it reads `_rows` as the rows
            # now are, and a failure leaves them as they were.
            if d.longest_sql and (rows or under):
                try:
                    _longest_behind(tp, d, params, rows + (under or []))
                except Exception as e:  # the rows stand without it
                    print(f"[!] {d.id} @longest: {e}", file=sys.stderr)
            entry = {
                "id": d.id,
                "title": d.title,
                "why": d.why,
                # What it read the trace with (#507): `compare` gives no
                # verdict on a row whose detector differs between the sides.
                "sha": d.sha,
                "params": params,
                "params_source": source,
                # What tells one row from another. Written down per report so
                # that merging repeats does not have to guess, and so that a
                # report read back later still knows.
                "identity": list(d.identity),
                "rows": rows,
                "error": err,
                # Did it look: `checked`, and `reason` when it did not.
                **needs_mod.verdict(d.needs, held, err),
            }
            if d.calls:
                # Its `count` is calls (`@calls`): the merge keeps each run's,
                # and `compare` judges them, for a detector a project wrote
                # as for a shipped one.
                entry["calls"] = True
            if under is not None:
                entry[report_mod.UNDER_ROWS] = under
            if source != "default":
                # What the shipped numbers would have been — the reader can
                # see how far calibration moved them without `explain`.
                entry["defaults"] = {k: d.params[k] for k in overrides if k in d.params}
            results.append(entry)

    # Shipped, and deliberately not run. This used to be everything the
    # config's `detectors:` section happened not to mention, which was the
    # wrong sentence about the wrong thing — see `Config.disabled_detectors`.
    # Now it is what somebody wrote `false` against, and the report says so
    # as a decision rather than as an oversight.
    planned = {d.id for d, _, _ in plan}
    absent = [d.id for d in load_detectors(DETECTOR_DIR)
              if d.id not in planned and d.id not in debugging]

    if window.get("main_thread"):
        window["main_thread"].update(_in_rows(window, spans, uncounted))
    if window.get("frames"):
        window["frames"]["late"] = _late_frames(results)

    rep = report_mod.build(str(trace), window, results,
                           toolchain=toolchain_info(tp_binary, tp_source),
                           absent=absent, environment=environment,
                           markers=markers, scenario=cfg.scenario_name,
                           budget_ms=budget_ms, recording=recording)
    rep[report_mod.NAMES_ALL] = names
    if recorded_at is not None:
        rep["recorded_at"] = recorded_at
    return rep


def _recorded_at(tp, trace=None) -> str | None:
    """When the recording began, on the phone's wall clock, in UTC to the
    millisecond: `2026-08-17T05:43:29.601Z`. None for a trace without the
    clock snapshot the tracing service writes at its head.

    It is the order of a set (#848). A set merged from several `collect`
    rounds names its files `_iter000` to `_iter004` in every round, and read
    by name the rounds were interleaved: the drift test then took the
    repeat's number for time and said 15 runs drifted (p = 0.001) that, in
    the order they were recorded, did not (p = 0.11).

    A `.zip` of the system trace and the app's own (`trace`, #1383) loses
    the wall clock in trace_processor's merge, and the members' own heads
    say it instead (`tp.zip_realtime`): the moment its system trace gives
    read alone.
    """
    try:
        rows = tp.query("SELECT trace_start() AS start, TO_REALTIME(trace_start()) AS ns, "
                        "(SELECT int_value FROM metadata "
                        " WHERE name = 'trace_time_clock_id') AS clock")
    except Exception:  # a trace_processor without the function
        return None
    row = rows[0] if rows else {}
    ns = row.get("ns")
    start, clock = row.get("start"), row.get("clock")
    if not isinstance(ns, int) and trace is not None and isinstance(start, int) \
            and _is_zip(trace):
        ns = zip_realtime(Path(trace), start, clock if isinstance(clock, int) else None)
    if not isinstance(ns, int) or ns <= 0:
        return None
    from datetime import datetime, timezone
    at = datetime.fromtimestamp(ns // 1_000_000 / 1000, tz=timezone.utc)
    return at.strftime("%Y-%m-%dT%H:%M:%S.") + f"{at.microsecond // 1000:03d}Z"


def _is_zip(trace) -> bool:
    import zipfile
    try:
        return zipfile.is_zipfile(trace)
    except OSError:
        return False


def no_clock_said(trace, recorded_at) -> str | None:
    """What a `.zip` none of whose traces says when it was recorded says of
    it (#1383): it has no `recorded_at`, and a set it is in goes by name.
    None for any other trace, and for a `.zip` that says."""
    if recorded_at is not None or not _is_zip(trace):
        return None
    return (f"{Path(trace).name}: no trace inside says when it was recorded (no wall-clock "
            f"snapshot in its head), so the report has no `recorded_at`, and a set it "
            f"is in is read in the order of its file names, not the order it was recorded")


def _over_bar(rows: list[dict], kept: frozenset[str] | set[str] = frozenset()
              ) -> tuple[list[dict], list[dict]]:
    """A `@fires` detector's rows: those its predicate passed, and the rest
    that measured at least `report.FLOOR_MS` (#832), or are named in `kept`.

    The floor keeps a report small: a detector that measures every thread
    or every slice name returns hundreds of rows of a fraction of a
    millisecond, and none of them could move a comparison. Under it a row
    is absent, the same on both sides of one. A row its predicate passed is
    shown whatever it measured.

    `kept` is the slices a temporary marker sits directly in, kept under
    the floor too. A marker around the whole of a slice's own work leaves the
    slice next to no self time, and absent it would read as gone on the side
    with the marker; kept, `compare` judges it on its total.
    """
    shown: list[dict] = []
    under: list[dict] = []
    for raw in rows:
        row = dict(raw)
        if row.pop("over_bar", None):
            shown.append(row)
        elif (float(row.get(merge_mod.metric_of(row)) or 0.0) >= report_mod.FLOOR_MS
              or row.get("location") in kept):
            under.append(row)
    return shown, under


def _marker_globs(cfg: Config) -> tuple[str, list[str]]:
    """The project's own names: the temporary prefix, and the globs first.

    The prefix's glob first, then each slice `domains` in the config lists.
    Their digits were written by someone to tell two things apart, so no
    fold touches them: see `names.runtime_name`.
    """
    prefix = cfg.temp_prefix
    # Escaped: a prefix is text, and a `[` in it is not a class (#1012).
    globs = [names_mod.escaped(prefix) + "*"]
    for entry in cfg.get("domains") or []:
        name = entry.get("slice") if isinstance(entry, dict) else None
        if name and name not in globs:
            globs.append(str(name))
    return prefix, globs


def _markers_info(tp, cfg: Config) -> dict:
    """Every marker of the project's own, measured — whatever else fired.

    Two kinds of name are the project's: what `domains` in the config lists,
    and what carries the temporary prefix. The detectors read them like any
    other slice and show them only where a threshold says so, which is not
    the question an agent asks about a marker it planted: it wants the
    number, every time. On a real hunt the subagent ran `names` fifteen
    times in a shell loop and wrote a python script to get this table.

    Thread sections and async ones both, because the project's own names
    are usually async — see `_aslice` in context.sql. Self time comes from
    the same child sum the detectors use, so a marker wrapping another
    reads as the difference: the hunt above needed `store_update` minus
    `store_update_locked` to say how long the lock was waited for. The
    total counts an occurrence inside one of the same name once, as part of
    the outer one: a marker in a recursive function doubled it otherwise.

    Grouped by name in the end, with the threads listed: a marker that ran
    on two threads is one marker, and the reader wants one row and the
    fact.
    """
    prefix, globs = _marker_globs(cfg)
    wanted = " OR ".join(names_mod.matches_sql("name", g) for g in globs)
    rows = tp.query(f"""
        WITH seen AS (
            SELECT s.slice_id, s.name, COALESCE(s.thread_name, 'tid ' || s.tid) AS thread,
                   s.dur, s.unfinished
            FROM _slice_win s WHERE {wanted}
            UNION ALL
            SELECT a.slice_id, a.name, '{ASYNC_THREAD}', a.dur, a.unfinished
            FROM _aslice_win a WHERE {wanted}
        )
        SELECT seen.name AS location, seen.thread AS thread,
               COUNT(*) AS count,
               MAX(seen.unfinished) AS unfinished,
               SUM(CASE WHEN EXISTS (SELECT 1 FROM ancestor_slice(seen.slice_id) a
                                     WHERE a.name = seen.name)
                        THEN 0 ELSE MAX(seen.dur, 0) END) AS total_ns,
               SUM(MAX(seen.dur, 0) - COALESCE(CASE WHEN seen.unfinished = 1
                                                    THEN c.ns_win ELSE c.ns END, 0)) AS self_ns,
               MAX(MAX(seen.dur, 0)) AS max_ns
        FROM seen LEFT JOIN _child_sum c ON c.parent_id = seen.slice_id
        GROUP BY seen.name, seen.thread
    """)
    by_name: dict[str, dict] = {}
    for r in rows:
        row = by_name.setdefault(r["location"], {
            "location": r["location"], "count": 0, "self_ns": 0,
            "total_ns": 0, "max_ns": 0, "threads": set(), "unfinished": False})
        row["count"] += r["count"]
        row["unfinished"] = row["unfinished"] or bool(r["unfinished"])
        row["self_ns"] += r["self_ns"] or 0
        row["total_ns"] += r["total_ns"] or 0
        row["max_ns"] = max(row["max_ns"], r["max_ns"] or 0)
        row["threads"].add(r["thread"])
    out = []
    for row in by_name.values():
        threads = sorted(row["threads"])
        out.append({
            "location": row["location"],
            "count": row["count"],
            "self_ms": round(row["self_ns"] / 1e6, 2),
            "total_ms": round(row["total_ns"] / 1e6, 2),
            "max_ms": round(row["max_ns"] / 1e6, 2),
            "detail": ", ".join(threads[:3]) + (f" +{len(threads) - 3}" if len(threads) > 3 else ""),
        })
        # One that never closed runs to the end of the window: its end did
        # not run — an exception, a suspended coroutine, an end on another
        # thread — or the recording stopped first. Its number is a floor,
        # and without the flag it read as a measurement.
        if row["unfinished"]:
            out[-1]["unfinished"] = True
    out.sort(key=lambda r: (-r["total_ms"], r["location"]))
    # A name the config lists that the window never held is worth a line:
    # the map points at something this scenario does not run, or the name
    # changed under it.
    absent = [g for g in globs[1:]
              if not any(names_mod.matches(r["location"], g) for r in out)]
    # The slice each temporary marker sits directly in, and how long it spent
    # there. A marker under a slice is its child, so that slice's self time
    # drops by the marker's time, and `compare` reads that drop as the slice
    # getting cheaper unless it knows where the time went (#584). By the name
    # a detector's row has, the runtime's numbers folded: a marker drawn in
    # every frame sits in one `Choreographer#doFrame #`.
    parents: dict[str, dict[str, float]] = {}
    for r in tp.query(f"""
        SELECT s.name AS marker, COALESCE(f.family, p.name) AS parent,
               SUM(MAX(s.dur, 0)) AS ns
        FROM _slice_win s
        JOIN slice c ON c.id = s.slice_id
        JOIN slice p ON p.id = c.parent_id
        LEFT JOIN _name_family f ON f.name = p.name
        WHERE s.name GLOB '{sql_value(globs[0])}' AND p.name != s.name
        GROUP BY s.name, COALESCE(f.family, p.name)
    """):
        parents.setdefault(r["marker"], {})[r["parent"]] = round((r["ns"] or 0) / 1e6, 2)
    for row in out:
        if parents.get(row["location"]):
            row["parents"] = parents[row["location"]]
    # Every prefixed name in the trace, the window or not: what the markers
    # in the code are held against (`_markers_against_code`). One that ran
    # outside the window is in the build all the same.
    in_trace = sorted({r["name"] for r in tp.query(
        f"SELECT DISTINCT name FROM slice WHERE name GLOB '{sql_value(globs[0])}'")})
    return {"prefix": prefix, "globs": globs, "rows": out, "absent": absent,
            "in_trace": in_trace}


# What the inventory below calls the main thread: its name is the package's
# last fifteen characters, which says nothing about whose thread it is.
MAIN_THREAD = "(main)"

# The names recomposition tracing gives a state it reads or writes (#1386):
# `State write of MutableState(value=…)@…`, the value its `toString()`, which
# can be what the app shows. No name of this shape leaves the trace: they are
# counted (`_recomposition_info`) and read for their kind and the type of the
# value (`recomposition_causes`), never kept or printed whole (#1387).
STATE_NAMES = ("State read of *", "State write of *")
_NOT_STATE = " AND ".join(f"NOT s.name GLOB '{g}'" for g in STATE_NAMES)


def _slice_names_info(tp, markers: dict) -> dict[str, dict]:
    """Every slice name of the window, thread and async, with its numbers (#610).

    By name as `names.slice_across_builds` folds it, so that the names of two
    builds' traces can be set against each other in `compare`: a name and
    the same with another tid, vsync, fence or line number, or another
    install directory, are one. The project's own markers, from `markers`,
    are kept as written. The threads are folded the same way, the main
    thread named as such and an async section under `(async)`.

    All of them, whatever they took: what `compare` needs of one side is
    whether a name of the other was there at all. `report._merge_names`
    keeps what it needs of it. All but a state's name under recomposition
    tracing (`STATE_NAMES`), which carries the app's data.
    """
    keep = markers.get("prefix")
    own = frozenset(r["location"] for r in markers.get("rows") or [])
    rows = tp.query(f"""
        SELECT s.name AS name,
               CASE WHEN s.is_main_thread = 1 THEN '{MAIN_THREAD}'
                    ELSE COALESCE(s.thread_name, 'tid ' || s.tid) END AS thread,
               SUM(MAX(s.dur, 0)) AS total_ns, MAX(MAX(s.dur, 0)) AS max_ns
        FROM _slice_win s WHERE s.name IS NOT NULL AND {_NOT_STATE}
        GROUP BY 1, 2
        UNION ALL
        SELECT s.name, '{ASYNC_THREAD}', SUM(MAX(s.dur, 0)), MAX(MAX(s.dur, 0))
        FROM _aslice_win s WHERE s.name IS NOT NULL AND {_NOT_STATE}
        GROUP BY s.name
    """)
    out: dict[str, dict] = {}
    for r in rows:
        name = names_mod.slice_across_builds(r["name"], keep=keep, names=own)
        row = out.setdefault(name, {"total_ns": 0, "max_ns": 0, "threads": set()})
        row["total_ns"] += r["total_ns"] or 0
        row["max_ns"] = max(row["max_ns"], r["max_ns"] or 0)
        row["threads"].add(names_mod.slice_across_builds(str(r["thread"])))
    return {name: {"total_ms": round(row["total_ns"] / 1e6, 2),
                   "max_ms": round(row["max_ns"] / 1e6, 2),
                   "threads": sorted(row["threads"])}
            for name, row in out.items()}


# What the report's environment says of a process taken by the last fifteen
# characters of the mask's name, the name the kernel cut, rather than by the mask.
CUT_NAME_SAID = "process matched by its 15-character name, "


class CutName(NoWindow):
    """No process the mask matches, and `processes` of them, two or more,
    under the mask's last fifteen characters, `tail`: the name the kernel
    cuts a longer one to. The app's process may be one of them, and the name
    cannot tell which, so the trace is left out for the mask alone."""

    def __init__(self, message: str, tail: str, processes: int):
        super().__init__(message)
        self.tail, self.processes = tail, processes


def _matching(tp, glob: str) -> list[dict]:
    """The processes `glob` matches, by slice count, each with whether it is
    a fork that has not run a program of its own yet (`forked`)."""
    return tp.query(f"""
        SELECT p.upid AS upid, p.pid AS pid, p.name AS name, p.uid AS uid,
               p.start_ts AS start_ts, p.end_ts AS end_ts,
               COALESCE(q.name = p.name OR p.name = (
                   SELECT m.name FROM thread m
                   WHERE m.upid = q.upid AND m.tid = q.pid), 0) AS forked,
               COUNT(s.id) AS slices
        FROM process p
        LEFT JOIN process q       ON q.upid = p.parent_upid
        LEFT JOIN thread t        ON t.upid = p.upid
        LEFT JOIN thread_track tt ON tt.utid = t.utid
        LEFT JOIN slice s         ON s.track_id = tt.id
        WHERE p.name GLOB '{sql_value(glob)}'
        GROUP BY p.upid
        ORDER BY slices DESC, p.upid
    """)


def _resolve_process(tp, glob: str, trace: str | None = None, *,
                     source: str = "project.process",
                     flag: bool = False,
                     scenario: Config | None = None) -> list[dict]:
    """Target process candidates, the one read first, then the rest by slice count.

    An Android app usually has more than one process: `com.example.app*` also
    catches `:pushservice` and `:webview`. This used to take whichever came
    first by upid — silently, and often the wrong one. The choice is now
    deliberate and said out loud: to humans on stderr, to the agent in
    report.json. Each process is said with its pid and slices, and when it
    began or ended inside the recording, since two of them can carry one name.

    A process named as its parent, or as its parent's main thread, is a fork
    that has not run a program of its own yet, and is no candidate: a native
    helper the app starts by fork and exec carries the app's name until the
    exec. Crashpad forks twice, and the middle fork lives some 60 ms under
    the app's exact name. The process the system starts for an app is
    zygote's child, and is named after the app, never after zygote.

    Processes of one name and uid are one process's lives when the process
    died and was started again inside the recording (`_lives`): one of them
    is read, the one `scenario` points at (`_life_of`), and the chosen row
    carries `restart` with every life and the app's other processes that
    lived across the restart. `_window_info` puts it in the report.

    `trace` is named in the failure because a run is usually a set. A
    macrobenchmark round of fifteen where one trace carries a truncated
    process name fails on that one, and "no process matches" without a
    filename sent the reader to check a config that is right about fourteen
    of them. It is a `NoWindow`: `analyze` leaves that trace out of the set
    and names it, rather than stop the other fourteen. A file that is
    no trace data at all is still refused (`_require_named_processes`).

    A name longer than the kernel's fifteen characters can arrive cut to its
    last fifteen. When the mask matches no process and exactly one that is no
    fork carries the mask's last fifteen characters, that one is read, says
    so on stderr, and carries `by_tail`, the name it was taken by, for the
    report's environment. Two or more are a `CutName`: left out, with the
    advice a trace with none gets. A file cut short takes none by its tail.

    `source` is what gave the mask — `project.process`, `--process`, or
    `default` for `names`' own `*` — and every sentence names that one.
    `flag` is whether the command has `--process`: `analyze` and `calibrate`
    do not, and advice to use it ended in `unrecognized arguments`.
    `scenario` is the config whose scenario is read, None for a command that
    reads none (`probe`, `names`).
    """
    rows = _matching(tp, glob)
    tail = glob.rstrip("*")[-15:]
    # A name longer than the kernel keeps can arrive as its last fifteen
    # characters alone (see below). One process under them, and none under
    # the mask, is the app's: it is read, and the report says so. Two are
    # not told apart by the name that was cut, and a cut file is pulled again.
    by_tail = ([] if rows or len(glob.rstrip("*")) <= 15 or getattr(tp, "cut", None)
               else [r for r in _matching(tp, f"*{tail}") if not r.get("forked")])
    if len(by_tail) == 1:
        rows = [{**by_tail[0], "by_tail": tail}]
        where = f"{Path(trace).name}: " if trace else ""
        print(f"[i] {where}{CUT_NAME_SAID}{tail} (pid {by_tail[0]['pid']}).",
              file=sys.stderr)
    if not rows:
        where = f" {Path(trace).name}" if trace else ""
        _require_named_processes(tp, trace)
        said = {"--process": f"--process '{glob}'",
                "default": f"the default mask '{glob}'"}.get(
                    source, f"project.process = '{glob}'")
        message = (f"no process in trace{where} matches {said}. Look at the "
                   f"real names: echolot probe <trace>.")
        # The name a trace carries is not always the one the package has.
        # Android names an app's main thread after the last 15 characters of
        # a dotted process name, so `com.example.myapp` can arrive as
        # `m.example.myapp` — which a trailing-wildcard glob does not match
        # either. Seen on one trace out of fifteen from a single
        # macrobenchmark round, where the other fourteen carried the full name.
        # The platform's start failed before any process of the app existed
        # (#1157): the config is right, and no mask finds a process that
        # never ran. Not when a process carries the name's last fifteen
        # characters, which is the app's under a cut name.
        start = None if getattr(tp, "cut", None) else launch_mod.failed(tp)
        if start and tail and tp.query(
                f"SELECT 1 FROM process WHERE name GLOB '*{sql_value(tail)}' LIMIT 1"):
            start = None
        if getattr(tp, "cut", None):
            # The process list sits at the end of a launch recording, and a
            # cut takes it first: what is left are comm's fifteen characters,
            # and a new mask would only make a report on half a file (#568).
            message += (f" The file is cut short, and the process list it "
                        f"held at its end went with the tail: pull or copy it "
                        f"again rather than change {source}.")
        elif start:
            message = (f"no process in trace{where} matches {said}. "
                       f"{launch_mod.failed_said(start)}")
        elif tail and source != "default":
            again = (f"--process '*{tail}'" if source == "--process"
                     else f"project.process = '*{tail}'")
            message += (f" If the name is there but cut to fifteen characters, "
                        f"the trace has it from comm rather than from the "
                        f"process list, and the head is what was cut — try "
                        f"{again}.")
        if len(by_tail) > 1:
            raise CutName(message, tail, len(by_tail))
        raise NoWindow(message)
    rows = [r for r in rows if not r.get("forked")] or rows
    lives = _lives(rows)
    if lives:
        chosen, by = _life_of(tp, lives, scenario)
        rows = [{**chosen, "restart": {"lives": lives, "by": by,
                                       "beside": _beside(tp, chosen["name"], lives)}},
                *(r for r in rows if r is not chosen)]
    if len(rows) > 1:
        _say_matched(tp, glob, rows, flag, scenario)
    return rows


# How the life of a process that restarted inside the recording was chosen,
# as `window.restart.by` says it.
BY_LAUNCH = "launch"    # the life the scenario's launch started
BY_START = "start"      # the life the scenario's start anchor is first in
BY_SLICES = "slices"    # the life with the most slices: nothing else to go by


def _lives(rows: list[dict]) -> list[dict]:
    """The lives of the process `rows[0]` is, the earliest first, when it died
    and was started again inside the recording; [] when it lived once.

    The system keeps one process of a name for a uid, so two of one name and
    uid are the same process at two times. The one that died may be freed
    after the next has started; that overlap is the kernel's teardown, and
    still one restart. Where the trace has no uid, only lives that do not
    overlap are taken for one process."""
    first = rows[0]
    same = [r for r in rows
            if r["name"] == first["name"] and r.get("uid") == first.get("uid")]
    if len(same) < 2:
        return []
    same.sort(key=lambda r: (r.get("start_ts") is not None, r.get("start_ts") or 0, r["upid"]))
    for a, b in zip(same, same[1:], strict=False):
        if a.get("end_ts") is None or b.get("start_ts") is None:
            return []
        if first.get("uid") is None and a["end_ts"] > b["start_ts"]:
            return []
    return same


def _life_of(tp, lives: list[dict], scenario: Config | None) -> tuple[dict, str]:
    """The life the scenario's window belongs to, and how it was told.

    Under `window: launch` the life the launch started, as the standard
    library ties a launch to a process (`launch.startups`); with a start
    anchor, the life the anchor is first in, as the window opens on the
    first occurrence. Without either, or when neither is in any life, the
    life with the most slices: the most of what the process did."""
    most = min(lives, key=lambda r: (-r["slices"], r["upid"]))
    if scenario is None:
        return most, BY_SLICES
    upids = ", ".join(str(int(r["upid"])) for r in lives)
    by_upid = {r["upid"]: r for r in lives}
    hit: list[dict] = []
    by = BY_SLICES
    if scenario.scenario_window == LAUNCH:
        try:
            launch_mod.startups(tp)
            hit = tp.query(f"""
                SELECT p.upid AS upid FROM android_startups s
                JOIN android_startup_processes p USING (startup_id)
                WHERE s.dur > 0 AND p.upid IN ({upids})
                ORDER BY s.ts, p.upid LIMIT 1
            """)
        except Exception:  # a trace_processor without the module: launch.find says so
            hit = []
        by = BY_LAUNCH
    elif scenario.scenario_window is None and scenario.scenario_start != NO_ANCHOR:
        start = sql_value(scenario.scenario_start)
        named = f"(s.name = '{start}' OR s.name GLOB '{start}')"
        # `_anchor`'s two kinds: a thread's slice, and the process's async section.
        hit = tp.query(f"""
            SELECT upid FROM (
                SELECT t.upid AS upid, s.ts AS ts FROM slice s
                JOIN thread_track tt ON s.track_id = tt.id
                JOIN thread t        ON tt.utid = t.utid
                WHERE t.upid IN ({upids}) AND {named}
                UNION ALL
                SELECT pt.upid AS upid, s.ts AS ts FROM slice s
                JOIN process_track pt ON s.track_id = pt.id
                WHERE pt.upid IN ({upids}) AND pt.type = '{ASYNC_TRACK}' AND {named})
            ORDER BY ts, upid LIMIT 1
        """)
        by = BY_START
    if hit and hit[0]["upid"] in by_upid:
        return by_upid[hit[0]["upid"]], by
    return most, BY_SLICES


def _beside(tp, name: str, lives: list[dict]) -> list[dict]:
    """The app's other processes alive across a restart of `name`: those of
    its package, `pkg` or `pkg:*`, that lived from one life's end to the next
    one's start. The one that cleared the app and started it again is often
    among them."""
    package = name.split(":", 1)[0]
    gaps = " OR ".join(
        f"((p.start_ts IS NULL OR p.start_ts <= {int(b['start_ts'])}) "
        f"AND (p.end_ts IS NULL OR p.end_ts >= {int(a['end_ts'])}))"
        for a, b in zip(lives, lives[1:], strict=False))
    return tp.query(f"""
        SELECT p.pid AS pid, p.name AS name, p.start_ts AS start_ts, p.end_ts AS end_ts
        FROM process p
        LEFT JOIN process q ON q.upid = p.parent_upid
        WHERE (p.name = '{sql_value(package)}' OR p.name GLOB '{sql_value(package)}:*')
          AND p.name != '{sql_value(name)}'
          AND NOT COALESCE(q.name = p.name, 0)
          AND ({gaps})
        ORDER BY p.start_ts, p.upid
        LIMIT {_OTHERS_SHOWN}
    """)


def _lived(row: dict, began: int) -> str:
    """`pid 26172 com.example.app (from before the recording to 16323 ms,
    99243 slices)`: a process as stderr names it, in milliseconds from the
    recording's start, so that two of one name can be told apart. One that
    lived through the whole recording, as most do, has its slices alone."""
    def at(ts: int) -> str:
        return f"{(ts - began) / 1e6:.0f} ms"
    start, end = row.get("start_ts"), row.get("end_ts")
    if start is None and end is None:
        return f"pid {row['pid']} {row['name']} ({row['slices']} slices)"
    if start is None:
        span = f"from before the recording to {at(end)}"
    elif end is None:
        span = f"from {at(start)} to the end"
    else:
        span = f"{(start - began) / 1e6:.0f} to {at(end)}"
    return f"pid {row['pid']} {row['name']} ({span}, {row['slices']} slices)"


def _say_matched(tp, glob: str, rows: list[dict], flag: bool,
                 scenario: Config | None) -> None:
    """The line on stderr for a mask that matched more than one process: the
    one taken, the next few, and what to do about the rest."""
    bounds = tp.query("SELECT start_ts FROM trace_bounds")
    began = (bounds[0].get("start_ts") if bounds else None) or 0
    # A `*` on a real device matches six hundred processes; naming them
    # all is a fifteen-kilobyte line into the agent's window. The next
    # few by slice count are the ones that could have been meant.
    shown = rows[1:1 + _OTHERS_SHOWN]
    others = ", ".join(_lived(r, began) for r in shown)
    rest = len(rows) - 1 - len(shown)
    if rest > 0:
        others += f", … and {rest} more"
    said = (f"[!] '{glob}' matched {len(rows)} processes. Took {_lived(rows[0], began)}. "
            f"Others: {others}.")
    restart = rows[0].get("restart")
    if restart:
        pids = ", then ".join(f"pid {r['pid']}" for r in restart["lives"])
        said += (f" {rows[0]['name']} died and was started again inside the recording, "
                 f"as {pids}, and one life is read: {_why_life(restart['by'], scenario)}.")
    lives = {r["upid"] for r in (restart or {}).get("lives") or []}
    if any(r["upid"] not in lives for r in rows[1:]):
        said += (f" Narrow it with "
                 f"{'--process or project.process' if flag else 'project.process in the config'}.")
    print(said, file=sys.stderr)


def _why_life(by: str, scenario: Config | None) -> str:
    """Which life of a restarted process was read, and why, in words."""
    if by == BY_LAUNCH:
        return "the one the launch started"
    if scenario is None:
        return "the one with the most slices"
    if by == BY_START:
        return f"the one the start anchor `{scenario.scenario_start}` is first in"
    return ("the one with the most slices; a start anchor in the scenario takes "
            "the one it is first in")


def _require_named_processes(tp, trace: str | None) -> None:
    """Refuses a file trace_processor opens without complaint and that holds
    no trace data: a report.json, the benchmarkData.json a macrobenchmark
    writes beside its traces, an empty file. No config is wrong about it.

    `probe` asks it first, `analyze` and `names` once no process matched:
    probe on such a file printed an empty process table and exited 0, and
    `probe x && analyze x` went on with a file that holds nothing (#567).
    """
    named = tp.query("SELECT COUNT(*) AS n FROM process "
                     "WHERE name IS NOT NULL AND name != ''")
    if not (named and named[0]["n"]):
        raise ConfigError(
            f"{Path(trace).name if trace else 'the trace'} holds no process "
            f"with a name: it is no trace data, or a recording without the "
            f"process list. A report.json or a macrobenchmark's "
            f"benchmarkData.json opens like a trace and holds none.")


def _setup_context(tp, cfg: Config, upid: int,
                   mask_overrides: dict | None = None, *,
                   trace: str | None = None, checkout: dict | None = None) -> dict:
    """Prepares the views in two passes and returns the window bounds.

    Between the passes the CLI grabs ts_start/ts_end and substitutes them into
    window.sql as plain numbers. While the window was a view it was recomputed
    on every reference to _slice_win: on a trace with 475k slices the run did
    not finish within ten minutes.

    `mask_overrides` is where the name masks stand for this run — the config's
    plus whatever `--set` moved. It reaches `_claimed_name`, and the default
    is the config alone, which is what a caller with no plan of its own has.

    A scenario with `window: launch` has no anchors to read the two numbers
    from: they come from the launch the platform records (launch.py), with
    what closed the window beside them. `trace` names the file when that
    launch is not there, and the config's package what the process should
    have been when it is not the app's (#466). One with `window: whole`, and
    any under `--whole-trace`, takes the trace's own first and last moments
    (#519). Under `--range` the two numbers are the range's, in place of
    whatever the scenario names, and a range not all inside the trace is
    refused here, before any detector runs (#1256).
    """
    _lost_ends(tp, upid)
    tp.exec_script(render_sql(
        (SQL_DIR / "context.sql").read_text(encoding="utf-8"),
        cfg.context_params(upid),
    ))
    bounds = tp.query("SELECT ts_start, ts_end FROM _window")[0]
    if bounds["ts_start"] is None or bounds["ts_end"] is None:
        # Rendered as `None` into the SQL below, this came out of
        # trace_processor as a schema error and out of the command as a
        # traceback.
        raise NoWindow(
            "the process has no thread slices, so there is nothing to build a "
            "window from. Check project.process and that the app's atrace was "
            "recorded: echolot probe <trace>")
    if cfg.range is not None:
        bounds = launch_mod.ranged(tp, cfg.range)
    elif cfg.scenario_window == LAUNCH:
        bounds = launch_mod.find(tp, upid, trace, app=str(cfg.value(PACKAGE) or "") or None)
    elif cfg.scenario_window == WHOLE:
        bounds = launch_mod.whole(tp)
    for phase in ("window.sql", "environment.sql"):
        tp.exec_script(render_sql(
            (SQL_DIR / phase).read_text(encoding="utf-8"),
            {"ts_start": bounds["ts_start"], "ts_end": bounds["ts_end"]},
        ))
    _claim_names(tp, cfg.detector_overrides if mask_overrides is None
                 else mask_overrides)
    _own_composables(tp, cfg, checkout)
    _name_families(tp, cfg)
    return bounds


# How many slices of an open one's own name inside it are read to find one of
# its family: the name's numbers written as `*` match a few more, and the
# first of the family is among the first few in every trace seen.
_LOST_END_LOOKED_AT = 64


def _lost_ends(tp, upid: int) -> None:
    """`_lost_end` and `_state_end`: what trace_processor left open although
    the thread's own record shows where it ended (#1040, #1043).

    trace_processor gives `dur = -1` to an interval whose end it never saw.
    That is one of two things: the thread was still in it when the recording
    stopped, or the event that ended it was lost. Read as the first, an open
    interval runs to the end of the window, which is right for the first and
    for the second makes the longest thing in the report out of nothing. So
    one rule tells them apart, by the thread's own record: an open interval
    runs on to the end only when nothing the same thread recorded after it
    shows it had ended. When something does, it ends there.

    A thread's states follow one another and never nest, so any later state
    of the thread ends an open one where it begins: `_state_end` holds each
    open state of the process that a later one follows, and that one's
    start. On a scroll of Kiwix on an SM-F711B a pool thread woke, its switch
    onto a CPU went with 314 discarded chunks, and it went to sleep 1.4 ms
    later; read as open, it was 39 s runnable and the top row of
    `runnable_starvation`.

    Slices nest, so a later slice on the thread is no proof by itself: what
    the thread does inside a slice is recorded inside it. What it cannot do
    is start the same work again before the first is over. With begin and
    end events, a lost end leaves its slice on the thread's stack, and
    everything the thread records after it nests one level deeper, to the
    end of the trace. A `Choreographer#doFrame` is a message of the looper,
    and the next frame cannot begin inside it; on the same scroll with
    composable names on, every recording had one frame whose end was lost
    among the Perfetto SDK's slices, the next frames nested in it, and the
    report read a frame of 13 s. So a slice of the process left open ends
    where the first slice of its own name family (`names.runtime_name`)
    begins inside it: `_lost_end` holds it, with that end, its parent, and
    its depth, from which `_slice` takes one level off everything the thread
    recorded after it. That end is a bound rather than a measurement — the
    frame ended at the latest where the next one began — so the slice stays
    out of `main_thread_outlier`, which claims one occurrence was slow.

    A slice that calls itself and was still in its outer call when the
    recording stopped reads the same way, and is read as ending where it
    called itself: rarer by far than a lost end, and the cost is one slice
    read short rather than every later one read long.

    A thread that died inside a slice never ends it either, and records
    nothing after it to end it by. A process killed in the middle of a
    frame — `Process.killProcess` behind a restart button, a
    ProcessPhoenix-style restart, the low-memory killer — leaves its
    `Choreographer#doFrame` open. On the Fire button of DuckDuckGo, which
    clears the data and restarts the app that way, read as running to the
    end of the window it was a frame of 14 s, an `anr_risk` row of 14 s, and
    a window of 29.7 s for a process that lived 16.3 s of it (#1071). The
    thread's record shows where it ended: the state it died into (`X`, `Z`
    or `x`, from the switch that took it off its CPU for the last time), or,
    on a trace without the scheduler, the end trace_processor gives the
    thread or its process. So a slice of the process left open with no
    later one of its family inside it ends where its thread died, when it
    died: `_lost_end` holds it with that end and with `died`, `process` when
    the whole process ended in the trace and `thread` when the thread alone
    did. Nothing comes after it on the thread, so no depth moves. Its length
    is the frame cut off rather than a frame that took that long, so it
    stays out of `main_thread_outlier` as well.

    Built before `context.sql`, whose `_slice` reads `_lost_end`, and
    without the window: what was open is a fact of the trace. A trace with
    nothing open makes both empty.
    """
    # The next state looked up for the open ones alone: a few dozen in a
    # trace, where ordering every state of the process cost four times as
    # long.
    tp.exec_script(f"""
        DROP TABLE IF EXISTS _state_end;
        CREATE PERFETTO TABLE _state_end AS
        SELECT id, end_ts FROM (
            SELECT o.id,
                   (SELECT MIN(n.ts) FROM thread_state n
                    WHERE n.utid = o.utid AND n.ts > o.ts)              AS end_ts
            FROM thread_state o
            JOIN thread th ON th.utid = o.utid
            WHERE th.upid = {upid} AND o.dur < 0
        )
        WHERE end_ts IS NOT NULL;

        DROP TABLE IF EXISTS _lost_end;
        CREATE TABLE _lost_end (slice_id INTEGER PRIMARY KEY, track_id INTEGER,
                                ts INTEGER, depth INTEGER, parent_id INTEGER,
                                end_ts INTEGER, died TEXT);
    """)
    # Where each open slice's thread died, looked up with it: the first
    # state it died into, and the ends trace_processor gives the thread and
    # its process. A thread still alive has none of the three.
    opened = tp.query(f"""
        SELECT s.id, s.ts, s.depth, s.name, s.track_id, s.parent_id,
               (SELECT MIN(st.ts) FROM thread_state st
                WHERE st.utid = t.utid AND st.ts >= s.ts
                  AND st.state IN ('X', 'Z', 'x'))                     AS dead_ts,
               t.end_ts                                                AS thread_end,
               p.end_ts                                                AS process_end
        FROM slice s
        JOIN thread_track tt ON s.track_id = tt.id
        JOIN thread t        ON tt.utid = t.utid
        JOIN process p       ON p.upid = t.upid
        WHERE t.upid = {upid} AND s.dur < 0 AND s.name IS NOT NULL
        ORDER BY s.ts, s.id
    """)
    found = []
    for x in opened:
        family = names_mod.runtime_name(x["name"])
        inside = tp.query(f"""
            SELECT s.ts, s.name FROM slice s
            WHERE s.track_id = {x['track_id']} AND s.ts > {x['ts']}
              AND s.depth > {x['depth']}
              AND {names_mod.matches_sql('s.name', names_mod.as_written(x['name']))}
            ORDER BY s.ts, s.id LIMIT {_LOST_END_LOOKED_AT}
        """)
        again = next((s for s in inside if names_mod.runtime_name(s["name"]) == family), None)
        parent = "NULL" if x["parent_id"] is None else x["parent_id"]
        head = f"({x['id']}, {x['track_id']}, {x['ts']}, {x['depth']}, {parent}"
        if again:
            found.append(f"{head}, {again['ts']}, NULL)")
            continue
        died = [v for v in (x["dead_ts"], x["thread_end"], x["process_end"])
                if v is not None and v >= x["ts"]]
        if died:
            why = "process" if x["process_end"] is not None else "thread"
            found.append(f"{head}, {min(died)}, '{why}')")
    if found:
        tp.exec_script("INSERT INTO _lost_end (slice_id, track_id, ts, depth, parent_id, "
                       f"end_ts, died) VALUES {', '.join(found)};")


def _lost_in_window(tp, window: dict) -> dict | None:
    """What `_lost_ends` found inside the window: how many slices and thread
    states of the process the trace lost the end of, and the slices' names
    under the fold. None when there were none.

    Said in the report because each of them is read where the thread's next
    record shows it ended, and that is a reading rather than a measurement:
    a frame that ended where the next one began ended at the latest there.

    The slices whose thread died inside them are counted apart, as `died`
    with their names in `died_names` and `died_with` saying whether the
    process died or the thread alone (#1071): a frame cut off by a kill is
    not a frame the next one closed, and the reader is told which it was.
    """
    start, end = window.get("ts_start"), window.get("ts_end")
    if start is None or end is None:
        return None
    slices = tp.query(f"""
        SELECT s.name, l.died FROM _lost_end l JOIN slice s ON s.id = l.slice_id
        WHERE l.ts < {end} AND l.end_ts > {start}
        ORDER BY l.ts, l.slice_id
    """)
    states = tp.query(f"""
        SELECT COUNT(*) AS n FROM _state_end e JOIN thread_state ts ON ts.id = e.id
        WHERE ts.ts < {end} AND e.end_ts > {start}
    """)
    n_states = states[0]["n"] if states else 0
    if not slices and not n_states:
        return None
    nexted = [s for s in slices if not s["died"]]
    died = [s for s in slices if s["died"]]
    out = {"slices": len(nexted),
           "names": sorted({names_mod.runtime_name(s["name"]) for s in nexted}),
           "states": n_states}
    if died:
        out["died"] = len(died)
        out["died_names"] = sorted({names_mod.runtime_name(s["name"]) for s in died})
        out["died_with"] = ("process" if all(s["died"] == "process" for s in died)
                            else "thread")
    return out


def _own_composables(tp, cfg: Config, checkout: dict | None = None) -> None:
    """`_compose_own` — the composables in the window that are the project's.

    `composables` ranks the app's own and counts the library's under them,
    and which is which is a question about the checkout: the trace names
    `androidx.compose.material3.Text (Text.kt:…)` and `com.example.app.ui.Feed
    (Feed.kt:42)` alike. So it is answered here, where the config's directory
    is known, and handed to the SQL as a table (see `place.own_composables`).
    The checkout is walked only for a trace that names composables at all.
    What it answered goes into `checkout`, for the cache to ask again (#571).
    """
    names = [r["name"] for r in tp.query(
        "SELECT DISTINCT name FROM _slice_win "
        "WHERE is_main_thread = 1 AND name GLOB '* ([A-Za-z]*.kt:[0-9]*)'")]
    own = place_mod.own_composables(names, _composables_root(cfg), cfg.value(PACKAGE))
    if checkout is not None and names:
        checkout["composables"] = {"names": names, "own": own}
    tp.exec_script("DROP TABLE IF EXISTS _compose_own;")
    tp.exec_script("CREATE TABLE _compose_own (name TEXT PRIMARY KEY);")
    if own:
        rows = ", ".join(f"('{sql_value(n)}')" for n in own)
        tp.exec_script(f"INSERT INTO _compose_own (name) VALUES {rows};")


def _composables_root(cfg: Config) -> Path | None:
    """The checkout whose files tell the project's composables from the
    libraries': the config's `sources`, and none for a config in memory."""
    return cfg.sources if cfg.path or cfg.root_override else None


def _stacks_root(cfg: Config) -> Path | None:
    """The checkout whose packages tell the project's frames from the rest:
    the config's directory, and none for a config in memory."""
    return Path(cfg.path).resolve().parent if cfg.path else None


def _declared(ours) -> str | None:
    """The packages a checkout declares, as one hash: what a sampled row's
    `stacks` took from the checkout. None when it declared none."""
    if not ours.declared:
        return None
    import hashlib
    return hashlib.sha256("\n".join(sorted(ours.declared)).encode("utf-8")).hexdigest()


def checkout_holds(checkout: dict, cfg: Config) -> bool:
    """Whether the checkout answers today what it answered when a kept report
    was made (#571).

    Two things a report takes from the checkout rather than from the trace or
    the config: which composables are the project's, and which packages its
    sources declare, for whose frames a sampled row's stacks are. Each is
    asked again here, of the checkout this config names now, and only where
    the trace asked it: a trace with no composable names and no samples asks
    the checkout nothing and holds whatever it holds. A class moved to
    another package, or a checkout named by another `--root`, is a report
    made anew.
    """
    own = checkout.get("composables")
    if own is not None:
        names = own.get("names") if isinstance(own, dict) else None
        if not isinstance(names, list) or place_mod.own_composables(
                names, _composables_root(cfg), cfg.value(PACKAGE)) != own.get("own"):
            return False
    if "declared" in checkout:
        ours = stacks_mod.ownership(str(cfg.value(PACKAGE) or ""), _stacks_root(cfg))
        if _declared(ours) != checkout["declared"]:
            return False
    return True


def _name_families(tp, cfg: Config) -> None:
    """`_name_family`: every name in the window whose numbers the runtime
    chose, each with them folded to `#` (#831).

    `Choreographer#doFrame 55112` is the next frame's vsync id, `owner tid:
    15427` the thread that held a lock this time, `pool-3-thread-2` one worker
    of a pool: the same work under a new name on every call, in every run.
    A detector that groups by a name groups by `COALESCE(f.family, name)`
    over this table, so each of them folds the same names the same way,
    before it adds anything up: a pool's workers are one row with all their
    threads counted, in a report of one recording as in a set (#845), and a
    median is taken over every frame rather than over each frame alone
    (#728).

    The names are the window's slices, thread and async, and the threads of
    the process. The fold is `names.runtime_name`, with the project's own
    names kept as written: what carries the temporary prefix, and what the
    config's `domains` lists. Only the names it changes are listed, and a
    name not listed is its own family.
    """
    prefix, globs = _marker_globs(cfg)
    own = globs[1:]
    tp.exec_script("DROP TABLE IF EXISTS _name_family;")
    tp.exec_script("CREATE TABLE _name_family (name TEXT PRIMARY KEY, family TEXT);")
    # A name with a digit, or with an `@`: an identity hash may be all
    # letters, `VRI[MainActivity]@fadebac`.
    numbered = "(name GLOB '*[0-9]*' OR name GLOB '*@*')"
    found = tp.query(f"""
        SELECT name FROM _slice_win WHERE {numbered}
        UNION SELECT name FROM _aslice_win WHERE {numbered}
        UNION SELECT t.name FROM thread t JOIN _proc p ON t.upid = p.upid
              WHERE {numbered.replace('name', 't.name')}
    """)
    pairs = []
    for r in found:
        name = r["name"]
        if any(names_mod.matches(name, g) for g in own):
            continue
        family = names_mod.runtime_name(name, keep=prefix)
        if family != name:
            pairs.append((name, family))
    for at in range(0, len(pairs), 500):
        rows = ", ".join(f"('{sql_value(n)}', '{sql_value(f)}')"
                         for n, f in pairs[at:at + 500])
        tp.exec_script(f"INSERT INTO _name_family (name, family) VALUES {rows};")


# How many of the names a folded one stands for a row keeps. A frame's
# family stands for every frame of the window, hundreds of vsync ids.
VARIANTS_KEPT = 20


def _families_of(tp) -> dict[str, list[str]]:
    """Each family in `_name_family`, with the names of the window it stands for."""
    out: dict[str, list[str]] = {}
    for r in tp.query("SELECT name, family FROM _name_family ORDER BY name"):
        out.setdefault(r["family"], []).append(r["name"])
    return out


def _with_variants(rows: list[dict], identity: tuple[str, ...],
                   families: dict[str, list[str]]) -> None:
    """A row whose name is a family keeps the names it stands for, in
    `variants`: what the trace called it, before the fold (#831). The names
    of the window under that family, the first `VARIANTS_KEPT` of them.
    """
    if not families:
        return
    for row in rows:
        named = {col: families[v][:VARIANTS_KEPT] for col in identity
                 if isinstance(v := row.get(col), str) and v in families}
        if named:
            row["variants"] = named


def _claim_names(tp, overrides: dict) -> None:
    """`_claimed_name` — every slice name a detector's mask already speaks for.

    The detectors that know the names of what they are looking for say so in
    a `*name_glob*` param: `*GC`, `Lock contention on a monitor
    lock*`, `binder transaction`, and a composable's `* ([A-Za-z]*.kt:[0-9]*)`.
    `repeated_work` knows no name in advance —
    it asks a question about shape and so has to look at every name there
    is, which means it also looks at names that belong to somebody else.

    Twice that produced a row that was already in the report under its own
    heading, and both times the shape was the same: a slice the platform
    named, under parents the platform named.

        Lock contention on a monitor lock (owner tid: …)
          under  monitor contention with owner … waiters=0 …
          under  monitor contention with owner … waiters=1 …

        ReclaimPhase
          under  NativeAlloc concurrent copying GC
          under  Background concurrent copying GC

    The first was fixed by naming the family, and then the second one turned
    up on the first app nobody had tuned for — because naming families is a
    list somebody has to keep adding to. This is the rule the list was
    approximating: the set has already divided the platform's vocabulary
    between its detectors, and `repeated_work` works the leftovers.

    Built here rather than in the detector because the globs belong to their
    owners and must stay in one place — including the overrides, so that
    widening a mask in `echolot.yml` moves this boundary with it.

    From every shipped detector, not from the ones this run happens to plan.
    Switching `monitor_contention` off is a decision not to ask that question
    today, and it does not turn a lock wait into work somebody did twice.
    """
    globs = [g for _, kind, g in _detector_masks(overrides) if kind == "name"]
    tp.exec_script("DROP TABLE IF EXISTS _claimed_name;")
    if not globs:
        tp.exec_script("CREATE TABLE _claimed_name (name TEXT);")
        return
    where = " OR ".join(names_mod.matches_sql("name", g) for g in globs)
    # Materialised, not a view: the consumer tests every slice name against
    # it, and a view would re-run the GLOBs each time.
    tp.exec_script(
        f"CREATE TABLE _claimed_name AS "
        f"SELECT DISTINCT name FROM _slice WHERE {where};"
    )


def _near_anchor(tp, glob: str) -> list[str]:
    """The slices of the process an anchor that matched nothing may have meant.

    From the set an anchor is matched against, threads' and async sections
    alike, each written the way `probe` shows a name to write as an anchor:
    a number that differs between recordings as `*`, and then a `[` of the
    name's own escaped, so that the name offered is one that matches (#1012).
    """
    from . import anchors
    rows = tp.query("SELECT DISTINCT name FROM _anchor WHERE name IS NOT NULL")
    folded = {names_mod.as_written(str(r["name"])) for r in rows}
    return anchors.nearest(glob, folded)


def _window_info(tp, cfg: Config, procs: list[dict], launch: dict | None = None) -> dict:
    """Window bounds plus proof that the anchors matched anything at all.

    An anchor that never matched is the most common source of a garbage
    report: the window silently collapses onto the whole trace, every detector
    screams at once, and the agent goes off investigating the wrong thing. Let
    that be visible rather than guessed at.

    `launch` is what `launch.find` returned for a scenario whose window is
    the launch, or `launch.whole` for one that is the whole trace. Such a
    window has no anchors to prove; it says what defined it (`defined_by`),
    and a launch's startup block is that launch.
    """
    rows = tp.query(
        "SELECT ts_start, ts_end, "
        "ROUND((ts_end - ts_start)/1e6, 2) AS duration_ms FROM _window"
    )
    window = dict(rows[0]) if rows else {}
    window["process"] = procs[0]["name"]
    window["pid"] = procs[0]["pid"]
    restart = procs[0].get("restart")
    # The other lives of a restarted process are `restart`'s, not other
    # processes the mask could have meant.
    lives = {r["upid"] for r in (restart or {}).get("lives") or []}
    others = [p for p in procs[1:] if p["upid"] not in lives]
    if others:
        # Same cap as on stderr: a wide mask must not put hundreds of
        # processes into report.json.
        window["process_alternatives"] = [
            {"name": p["name"], "pid": p["pid"], "slices": p["slices"]}
            for p in others[:_OTHERS_SHOWN]
        ]
        window["process_alternatives_total"] = len(others)
    if restart:
        window["restart"] = _restart_info(restart, procs[0]["pid"], window.get("ts_start"))

    # Before the anchors rather than after: the budget reads thread states and
    # the window bounds, and the anchor lookup touches neither. Placed here
    # and defined below `_environment_info` so that a second fact added to
    # this function lands somewhere else in the file — two of them arriving on
    # separate branches should not have to be merged by hand.
    window["main_thread"] = _main_thread_budget(
        tp, window, launched=launch_mod.is_launch(launch or {}))
    # Read only where the budget found the main thread: with no states of it
    # there is no idle to speak of, and zero would say there was none.
    window["idle"] = _main_thread_idle(tp, window) if window["main_thread"] else None
    window["crowding"] = _crowding_info(tp)
    window["frames"] = _frames_info(tp, window)
    window["drawn"] = _drawn_info(tp, window)
    window["boot_receivers"] = _boot_receivers(tp, window)

    for key, glob in (("start", cfg.scenario_start), ("end", cfg.scenario_end)):
        if glob == NO_ANCHOR:
            window[f"{key}_anchor"] = None
            continue
        # `_anchor` rather than `_slice`: the same set the window was built
        # from, async sections included. Counting the one and building from
        # the other is how `matches` would say 0 for a window that closed.
        #
        # The end anchor by the rule the window is closed by: an occurrence at
        # or after the start. One only before it — the anchors swapped — left
        # the window running to the end of the trace while `matches: 1` said
        # it had closed. Those are counted apart, so the report can say the
        # name exists, just not where it would end anything.
        hits = tp.query(
            f"SELECT COUNT(*) AS n, COALESCE(SUM(ts >= {window.get('ts_start') or 0}), 0) AS after "
            f"FROM _anchor WHERE {names_mod.matches_sql('name', glob)}"
        )
        n, after = (hits[0]["n"], hits[0]["after"]) if hits else (0, 0)
        matches = after if key == "end" else n
        window[f"{key}_anchor"] = {"glob": glob, "matches": matches}
        if n - matches:
            window[f"{key}_anchor"]["before_start"] = n - matches
        elif not n:
            # The names the trace does hold that read like it, so that the
            # warning names `list_shown` for a `list_shown_mark` the code no
            # longer writes, rather than sending the reader to `probe` (#500).
            near = _near_anchor(tp, glob)
            if near:
                window[f"{key}_anchor"]["near"] = near
        # The end anchor the window closed on, still open when the recording
        # stopped: the window ran on to the end of the trace, and the
        # scenario never reached its end inside it.
        if key == "end" and matches:
            first = tp.query(
                f"SELECT a.dur < 0 AS open FROM _anchor a "
                f"WHERE {names_mod.matches_sql('a.name', glob)} "
                f"AND a.ts >= (SELECT ts_start FROM _window) ORDER BY a.ts LIMIT 1")
            if first and first[0]["open"]:
                window[f"{key}_anchor"]["unfinished"] = True
            # Closed on the frame of a splash that went on by itself to
            # another activity (#1441).
            early = launch_mod.trampoline(tp, glob, window.get("ts_start") or 0)
            if early:
                window[f"{key}_anchor"]["trampoline"] = early
    if launch:
        window.update(launch_mod.facts(tp, window, launch))
    window["opened_inside"] = _opened_inside(tp, window)
    lost = _lost_in_window(tp, window)
    if lost:
        window["lost_ends"] = lost
    window["startup"] = _startup_info(tp, window, procs[0]["name"], launch,
                                      elsewhere=sorted(lives - {procs[0]["upid"]}))
    # What the window's end waited for, walked back from the thread that
    # ended it (#1031). Last: it reads which end anchor closed the window.
    window["critical_path"] = critical_mod.facts(tp, window, cfg.scenario_end)
    return window


def _restart_info(restart: dict, pid: int, start: int | None) -> dict:
    """`window.restart`: the lives of the process, in milliseconds from the
    window's start (None: before the recording began, or after it ended),
    the pid read and how it was chosen, and the app's other processes that
    lived across the restart."""
    def ms(ts: int | None) -> float | None:
        return None if ts is None or start is None else round((ts - start) / 1e6, 2)
    return {
        "measured": pid,
        "by": restart["by"],
        "lives": [{"pid": r["pid"], "start_ms": ms(r["start_ts"]), "end_ms": ms(r["end_ts"]),
                   "slices": r["slices"]} for r in restart["lives"]],
        "beside": [{"pid": r["pid"], "name": r["name"], "start_ms": ms(r["start_ts"]),
                    "end_ms": ms(r["end_ts"])} for r in restart["beside"]],
    }


def _opened_inside(tp, window: dict) -> dict | None:
    """Whether the scenario window opened with the main thread already blocked.

    Slices are safe here — they keep their real duration across the boundary,
    which is what `_slice_win` exists to do. Thread states are not: they are
    clipped, so a main thread that went to sleep 400 ms before the anchor and
    woke 100 ms after it reaches the report as 100 ms of waiting, and the
    reason it was waiting never appears at all.

    That is a partial account rather than a wrong one, and it looks exactly
    like a complete one. Hence a fact in the window rather than a correction
    to the numbers: nothing here moves a measurement, it says which end of the
    stall the window cut off.

    Which states count as a block is `anr_risk`'s question already answered,
    and the answer is reused rather than invented again. `Running` is working.
    `R`, `R+`, `D` and `DK` are unambiguous: ready and denied a CPU, or parked
    in the kernel. `S` is the one that needs deciding, because an idle looper
    waiting on the message queue and a blocking call inside a message look
    identical in the state alone — and the discriminator is whether a slice
    deeper than the anchor is open at that moment.

    Getting this wrong is not theoretical. On a real command-driven scenario
    the main thread sat in `S` for 1615 ms waiting for the user to touch the
    screen; a rule reading the state alone would have called that "already
    blocked" and sent someone looking for a stall that was the app behaving
    correctly.
    """
    start, end = window.get("ts_start"), window.get("ts_end")
    if start is None or end is None:
        return None
    # A state the thread was still in when the recording stopped runs to the
    # end of the window, as in window.sql; dropped, the freeze that never let
    # go was the one block this could not see. The part inside the window
    # stops at its end: a block running past a short window counted its tail
    # as inside, and outweighed what came before the anchor. One the thread
    # left, with its next state after it, ends where that begins
    # (`_lost_ends`).
    until = f"CASE WHEN ts.dur < 0 THEN COALESCE(e.end_ts, {end}) ELSE ts.ts + ts.dur END"
    rows = tp.query(f"""
        SELECT ts.state                                          AS state,
               th.name                                           AS thread_name,
               ROUND(({start} - ts.ts) / 1e6, 2)                 AS before_ms,
               ROUND(({until} - ts.ts) / 1e6, 2)                 AS total_ms,
               ROUND((MIN({until}, {end}) - {start}) / 1e6, 2)   AS inside_ms
        FROM thread_state ts
        JOIN thread th ON ts.utid = th.utid
        JOIN _proc p   ON th.upid = p.upid
        LEFT JOIN _state_end e ON e.id = ts.id
        WHERE th.tid = p.pid
          AND ts.dur != 0
          AND ts.ts < {start}
          AND {until} > {start}
    """)
    if not rows or rows[0]["state"] == "Running":
        return None
    if rows[0]["state"] not in ("R", "R+", "D", "DK"):
        # Sleeping. Only a block if a message was open at the time — otherwise
        # the looper had reached the queue, which is the app working properly.
        # From `_slice_win`, where a message that never closed runs to the
        # end of the window rather than being no message at all.
        inside_message = tp.query(f"""
            SELECT COUNT(*) AS n
            FROM _slice_win s
            WHERE s.is_main_thread = 1 AND s.depth >= 1
              AND s.ts < {start} AND s.ts + s.dur > {start}
        """)
        if not inside_message or not inside_message[0]["n"]:
            return None
    found = dict(rows[0])
    inside = found["inside_ms"]
    found["material"] = bool(found["before_ms"] >= inside
                             and found["before_ms"] >= compare_mod.FLOOR_MS)
    return found


def _startup_info(tp, window: dict, process: str, launch: dict | None = None, *,
                  elsewhere: list[int] = ()) -> dict | None:
    """The app's startup as Perfetto's standard library measures it.

    The budget says where the main thread's time went by thread state. A
    startup has a finer account, and the standard library keeps it:
    `android_startups` finds the launch — cold, warm or hot, from the intent
    to the first frame — and `android_startup_opinionated_breakdown` divides
    every moment of it among reasons: `bind_application`, `binder`, `io`, lock
    waits, the thread states. On a cold start of a large Kotlin app on a phone
    it accounted for all 1,357 ms, across 17 reasons.

    It is the platform's measure and not the scenario's window, so the two
    are set side by side: where the startup began and ended against the
    window, in milliseconds, negative for before. A trace with several
    startups of the app — a benchmark that launches it more than once — has
    them counted, and the one that shares the most time with the window is the
    one described.

    A window that is the launch (`launch`, from `launch.find`) is described
    by the launch it was built from. Picked by overlap, a later launch of the
    same app could be described beside a window it did not build.

    `elsewhere` is the process's other lives when it was started again
    inside the recording (`_lives`): a launch the standard library ties to
    one of them started that life, not the one the report reads.

    A startup is the app's by its package read up to the first colon
    (`launch.launched`), as the launch window is.

    None when the trace holds no startup of this app's package, and when the
    trace_processor has no such module; the second is said on stderr, the way
    a failed detector is.

    The breakdown is included only for a trace that has a startup to break
    down. Its tables are computed as it is included, and on a phone's cold
    start that took 0.77 s against 0.04 s for the startups alone; a scroll or a
    warm scenario has nothing for it to do.
    """
    start, end = window.get("ts_start"), window.get("ts_end")
    if start is None or end is None:
        return None
    package = process.split(":", 1)[0]
    if launch is not None and launch.get("startup_id") is None:
        launch = None  # the whole trace: built from no launch
    own = f" OR startup_id = {int(launch['startup_id'])}" if launch else ""
    other = (f" AND NOT EXISTS (SELECT 1 FROM android_startup_processes p "
             f"WHERE p.startup_id = s.startup_id "
             f"AND p.upid IN ({', '.join(str(int(u)) for u in elsewhere)}))"
             if elsewhere else "")
    try:
        launch_mod.startups(tp)
        startups = tp.query(f"""
            SELECT startup_id, ts, ts_end, dur, startup_type AS type
            FROM android_startups s
            WHERE (package = '{sql_value(package)}' OR package GLOB '{sql_value(package)}:*'{own})
              AND dur > 0{other}
            ORDER BY ts
        """)
        if not startups:
            return None

        def shared(s: dict) -> int:
            return max(0, min(s["ts_end"], end) - max(s["ts"], start))

        built = [s for s in startups if launch and s["startup_id"] == launch["startup_id"]]
        chosen = built[0] if built else max(startups, key=lambda s: (shared(s), -s["ts"]))
        tp.exec_script("INCLUDE PERFETTO MODULE android.startup.startup_breakdowns;")
        reasons = tp.query(f"""
            SELECT reason, SUM(dur) AS ns
            FROM android_startup_opinionated_breakdown
            WHERE startup_id = {int(chosen["startup_id"])} AND reason IS NOT NULL
            GROUP BY reason
            ORDER BY ns DESC, reason
        """)
    except Exception as e:  # a trace_processor without the module
        print(f"[!] startup: {e}", file=sys.stderr)
        return None
    out = {
        "type": chosen["type"],
        "dur_ms": round(chosen["dur"] / 1e6, 2),
        "reasons": {r["reason"]: round((r["ns"] or 0) / 1e6, 2) for r in reasons},
        "from_window_start_ms": round((chosen["ts"] - start) / 1e6, 2),
        "from_window_end_ms": round((chosen["ts_end"] - end) / 1e6, 2),
        "in_window_ms": round(shared(chosen) / 1e6, 2),
    }
    if len(startups) > 1:
        out["startups"] = len(startups)
    return out


def _environment_info(tp, package: str = "", mapped: bool = False) -> dict:
    """What the platform was doing to the app, from the views environment.sql left.

    Three blocks, each one either measured or absent. Absent means the trace
    was recorded without that data source — by an older echolot, by a config
    with `runner.environment: false`, or on a kernel that does not carry the
    event — and it is a different answer from "the device was fine". A block
    that could not be measured is `None` and its name goes into `missing`, so
    that a reader who wants to know whether the clock held steady can tell
    "it did" from "nobody looked".

    None of this is a finding. It is the denominator under every duration in
    the report: the same code on a lower clock takes longer, and `compare`
    reads these numbers to avoid calling that a regression.

    `sampling` is the fourth block and works the other way round: `None` is a
    definite answer, "nothing sampled this recording", so it never goes into
    `missing`. See `_sampling_info`. `package` and `mapped` are for what it
    says about the names of the app's frames: the package whose frames they
    are, and whether the build's mapping was handed to trace_processor.
    """
    def one(sql: str) -> dict:
        try:
            rows = tp.query(sql)
        except Exception as e:  # a view over a table this trace has no rows for
            print(f"[!] environment: {e}", file=sys.stderr)
            return {}
        return dict(rows[0]) if rows else {}

    env: dict = {}

    # The clock, weighted by the time our own threads held a core. Weighting
    # matters: the little cores idle at 300 MHz through the whole scenario,
    # and a plain average over CPUs would report that as the machine we ran on.
    cpu = one(
        "SELECT SUM(dur) AS measured_ns, SUM(dur * khz) AS weighted, "
        "       MIN(khz) AS min_khz, MAX(khz) AS max_khz "
        "FROM _freq_on_cpu"
    )
    on_cpu = one("SELECT SUM(dur) AS ns FROM _on_cpu")
    if cpu.get("measured_ns"):
        env["cpu"] = {
            "mean_mhz": round(cpu["weighted"] / cpu["measured_ns"] / 1000.0, 1),
            "min_mhz": round(cpu["min_khz"] / 1000.0, 1),
            "max_mhz": round(cpu["max_khz"] / 1000.0, 1),
            "on_cpu_ms": round((on_cpu.get("ns") or 0) / 1e6, 2),
            # How much of that on-CPU time had a frequency to go with it. Below
            # the whole, the mean is an average over the part we could see.
            "measured_ms": round(cpu["measured_ns"] / 1e6, 2),
        }
    else:
        env["cpu"] = None
    env["cores"] = _cores_info(tp)

    hot = one("SELECT zone, MAX(celsius) AS celsius FROM _thermal_win")
    throttle = one("SELECT device, MAX(level) AS level FROM _throttle_win")
    if hot.get("celsius") is not None or throttle.get("level") is not None:
        env["thermal"] = {
            "max_celsius": round(hot["celsius"], 1)
            if hot.get("celsius") is not None else None,
            "hottest_zone": hot.get("zone"),
            **_sampled_before(one, "_thermal_win"),
            # A hot device is not evidence of anything on its own. A cooling
            # device above zero is the kernel saying it took capacity away.
            "throttled": bool(throttle.get("level")),
            "throttle_device": throttle.get("device") if throttle.get("level") else None,
        }
    else:
        env["thermal"] = None

    avail = one(
        "SELECT MIN(value) AS bytes FROM _meminfo_win WHERE key = 'MemAvailable'")
    faults = one(
        "SELECT MAX(value) - MIN(value) AS n, COUNT(*) AS samples "
        "FROM _vmstat_win WHERE key = 'pgmajfault'")
    if avail.get("bytes") is not None or faults.get("samples"):
        env["memory"] = {
            "available_mb_min": round(avail["bytes"] / 1e6, 1)
            if avail.get("bytes") is not None else None,
            **_sampled_before(one, "_meminfo_win", "key = 'MemAvailable'"),
            # A running total, so the window's cost is the difference across
            # it — and a single sample has no difference to give.
            "major_faults": int(faults["n"])
            if (faults.get("samples") or 0) >= 2 else None,
        }
    else:
        env["memory"] = None

    env["sampling"] = _sampling_info(tp, one)
    if env["sampling"] and env["sampling"]["with_stack"]:
        names = _names_info(tp, package, mapped)
        if names:
            env["sampling"]["names"] = names
    env["compose_names"] = _compose_names_info(tp, one)
    env["recomposition_tracing"] = _recomposition_info(one)
    env["compile"] = _compile_info(tp, package, one)
    env["missing"] = sorted(k for k in ("cpu", "thermal", "memory")
                            if env[k] is None)
    return env


def _cores_info(tp) -> dict | None:
    """Which kinds of core the app's threads ran on in the window, and how busy
    each kind was over it (#1022).

    The clock above is weighted by where the app's threads ran, and a fast
    core at a low clock reads the same as a slower core at its own. On one
    phone a list scroll ran 89–92% of the app's CPU time on its single
    2.84 GHz core and a tab switch 92–94% of it on the 2.42 GHz cluster, at
    the same 1630–1778 MHz mean: a comparison in which the scheduler moved
    the main thread from one to the other would say the clock held.

    The kinds are trace_processor's (`android_cpu_cluster_mapping`): the
    cores grouped by the frequencies they can run at, from the
    `linux.system_info` packet at the head of the recording, and named
    `little`, `medium` and `big` from the slowest. Per kind: its `cpus`; the
    app's own time running on it, `app_ms`, and that as a share of all the
    app ran, `app_pct`; and `busy_pct`, the part of its cores' time anything
    at all ran on them over the window, other apps included.

    None for a recording without the packet, where every core is of one
    unknown kind, and for a phone whose cores are all of one kind: there is
    no split to say on either.

    Both shares are read off `_sched_win`, the window's schedule, and not
    off the standard library's `android_cpu_cluster_utilization_in_interval`,
    which comes to the same sums on a phone's trace (#599) but measures the
    window on the monotonic clock: in a trace without the clock snapshot a
    phone writes, it read every cluster as idle.
    """
    kinds_sql = ", ".join(f"'{k}'" for k in merge_mod.CORE_KINDS)
    try:
        tp.exec_script("INCLUDE PERFETTO MODULE android.cpu.cluster_type;")
        rows = tp.query(f"""
            WITH kind AS (
                SELECT cpu, cluster_type AS kind FROM android_cpu_cluster_mapping
                WHERE cluster_type IN ({kinds_sql})
            ),
            ran AS (
                SELECT k.kind,
                       SUM(CASE WHEN s.holder = 'app' THEN s.dur ELSE 0 END) AS app_ns,
                       SUM(CASE WHEN s.holder != 'idle' THEN s.dur ELSE 0 END) AS busy_ns
                FROM _sched_win s JOIN kind k ON k.cpu = s.cpu
                GROUP BY k.kind
            )
            SELECT k.kind AS kind, COUNT(*) AS cpus,
                   COALESCE(r.app_ns, 0) AS app_ns, COALESCE(r.busy_ns, 0) AS busy_ns,
                   (SELECT ts_end - ts_start FROM _window) AS span
            FROM kind k LEFT JOIN ran r USING (kind)
            GROUP BY k.kind""")
    except Exception as e:  # a trace_processor without the module
        print(f"[!] environment: {e}", file=sys.stderr)
        return None
    kinds = {r["kind"]: r for r in rows}
    if len(kinds) < 2:
        return None
    total = sum(r["app_ns"] for r in kinds.values())
    out = {}
    for kind in merge_mod.CORE_KINDS:
        if kind not in kinds:
            continue
        r = kinds[kind]
        capacity = r["cpus"] * (r["span"] or 0)
        out[kind] = {
            "cpus": r["cpus"],
            "app_ms": round(r["app_ns"] / 1e6, 2),
            "app_pct": round(100.0 * r["app_ns"] / total, 1) if total else None,
            "busy_pct": round(100.0 * r["busy_ns"] / capacity, 1) if capacity > 0 else None,
        }
    return {"kinds": out}


def _sampled_before(one, view: str, where: str = "1") -> dict:
    """`{"sampled_before_ms": N}` when no sample of the view fell inside the
    window and the value read is the last one before it opened, N ms before;
    else nothing. A short window between two samples a second apart reads
    the state that held over it, and says how old the reading was (#617)."""
    got = one(f"SELECT (SELECT ts_start FROM _window) - MAX(ts) AS ns "
              f"FROM {view} WHERE {where}")
    ns = got.get("ns")
    return {"sampled_before_ms": round(ns / 1e6, 1)} if ns is not None and ns > 0 else {}


def _debuggable(tp, package: str, trace) -> bool | None:
    """Whether the app's build was debuggable (#925): the trace's own package
    list when it recorded one (`android.packages_list`, which a
    Macrobenchmark's config holds), else what `collect` read of the installed
    package and kept beside the trace; None when neither says."""
    if package:
        try:
            rows = tp.query(f"SELECT debuggable FROM package_list "
                            f"WHERE package_name = {sql_value(package)} LIMIT 1")
        except Exception:  # a trace_processor without the table
            rows = []
        if rows and rows[0].get("debuggable") is not None:
            return bool(rows[0]["debuggable"])
    kept = recording_mod.kept(trace, "debuggable")
    return kept if isinstance(kept, bool) else None


# What ART writes when it opens a dex file, as a child of the
# `OpenDexFilesFromOat(<path>)` it opened it for:
#
#   location=/data/app/~~…/com.example.app-…/oat/arm64/base.odex status=up-to-date filter=speed-profile reason=install-dm
#   location=error status=io-error-no-oat filter=run-from-apk reason=unknown
#
# The second is a build with nothing compiled to open, and its `location`
# names no file at all. That is why the app's own file is told by the
# parent's path rather than by `location`.
_DEX_STATE = re.compile(r"\bstatus=(\S+) filter=(\S+) reason=(\S+)")


def _compile_info(tp, package: str, one) -> dict | None:
    """How ART had compiled the app this trace ran, and what it compiled meanwhile.

    The same code runs at very different speeds depending on it. Compiled
    ahead of time from a profile (`speed-profile`), a launch runs the app's
    hot code as machine code. Verified only (`verify`) or run from the APK
    (`run-from-apk`), the interpreter and the JIT carry it. On an SM-A515F a
    large app's launch took ~1.4 s on its benchmark build and ~8.8 s on a
    debuggable build of the same app that nothing had compiled, and a
    comparison of the two rounds would call every row a regression.

    Three readings, from the `dalvik` atrace category that `collect` records
    by default and a macrobenchmark's trace carries too:

    - `filter`, `reason`, `status`: ART's slice for the app's own dex, read
      over the whole trace, since the process opens it at its start, before
      most windows open. `None` when the trace does not hold it: a process
      that was already running when the recording began.
    - `jit`: the methods the JIT compiled inside the window, and its time.
    - `verified`: the classes ART verified at run time inside the window, a
      class that compiled code would have carried verified already. Its time,
      and the part of it on the main thread, which the user waited for.

    `None` when the trace holds none of the three: a recording without the
    `dalvik` category, or a window where nothing of the kind ran.
    """
    state: dict[str, Any] | None = None
    if package:
        try:
            rows = tp.query(f"""
                SELECT d.name AS name
                FROM _slice d
                JOIN slice x ON x.id = d.slice_id
                JOIN slice o ON o.id = x.parent_id
                WHERE d.name GLOB 'location=* filter=*'
                  AND o.name GLOB 'OpenDexFilesFromOat(*/{sql_value(package)}-*'
                ORDER BY d.ts
                LIMIT 1""")
        except Exception as e:  # a trace_processor without one of the tables
            print(f"[!] environment: {e}", file=sys.stderr)
            rows = []
        found = _DEX_STATE.search(rows[0]["name"] or "") if rows else None
        if found:
            state = {"filter": found.group(2), "reason": found.group(3),
                     "status": found.group(1)}
    jit = one("SELECT COUNT(*) AS n, SUM(dur_win) AS ns FROM _slice_win "
              "WHERE name GLOB 'JIT compiling *'")
    # `VerifyClass ` with the space: `VerifyClassLoaderContextMatch` is ART
    # checking a class loader, not a class. A verification inside another is
    # counted once, by the outer one.
    verified = one("""
        SELECT COUNT(*) AS n, SUM(s.dur_win) AS ns,
               SUM(CASE WHEN s.is_main_thread = 1 THEN s.dur_win ELSE 0 END) AS main_ns
        FROM _slice_win s
        WHERE s.name GLOB 'VerifyClass *'
          AND NOT EXISTS (SELECT 1 FROM ancestor_slice(s.slice_id) a
                          WHERE a.name GLOB 'VerifyClass *')""")
    if state is None and not jit.get("n") and not verified.get("n"):
        return None
    out: dict[str, Any] = dict(state or {"filter": None, "reason": None, "status": None})
    out["jit"] = {"methods": jit.get("n") or 0,
                  "ms": round((jit.get("ns") or 0) / 1e6, 2)}
    out["verified"] = {"classes": verified.get("n") or 0,
                       "ms": round((verified.get("ns") or 0) / 1e6, 2),
                       "main_ms": round((verified.get("main_ns") or 0) / 1e6, 2)}
    return out


# The recording's config asked for the Perfetto SDK's events when it holds a
# `track_event` source: `runner.compose_names` writes one, and so does a
# macrobenchmark run with `perfettoSdkTracing.enable=true`.
_TRACK_EVENT_BLOCK = re.compile(r'name:\s*"track_event"')
# The category Tracing 2.0's composable names are written in (#1385).
WIRE_CATEGORY = "androidx.compose"


def _compose_names_info(tp, one) -> dict | None:
    """Whether composables were named while this trace recorded, read from the trace.

    `asked`: the recording's config held a `track_event` source. `calls`: the
    composable calls on the main thread in the window, in runtime-tracing's
    shape. What `compare` goes by is whether any arrived: the names come with
    the app's Perfetto SDK loaded at its start, which on an SM-A515F cost a
    cold start 67 ms on the median, and a round without them did not pay it.
    A config that asked and a trace with none is an app without
    `runtime-tracing`, or an SDK nobody switched on; the report says so.

    `library`: what the names came through, for a trace that has any.
    `runtime-tracing` 1.13 and later writes them through Tracing 2.0, into a
    trace the app keeps itself, in the category `androidx.compose`: that
    trace was asked for by a broadcast, whatever the config held (#1385).
    Before 1.13 it is the Perfetto SDK of `tracing-perfetto`, which loads a
    native library at the start that Tracing 2.0 does not, and `compare`
    says so when the two rounds differ.
    """
    try:
        rows = tp.query("SELECT str_value AS text FROM metadata "
                        "WHERE name = 'trace_config_pbtxt'")
        asked = bool(_TRACK_EVENT_BLOCK.search((rows[0]["text"] if rows else None) or ""))
    except Exception as e:  # a trace_processor without the key
        print(f"[!] environment: {e}", file=sys.stderr)
        asked = False
    calls = one("SELECT COUNT(*) AS n FROM _slice_win WHERE is_main_thread = 1 "
                "AND name GLOB '* ([A-Za-z]*.kt:[0-9]*)'").get("n") or 0
    if not asked and not calls:
        return None
    if not calls:
        return {"asked": asked, "calls": calls}
    wire = one(f"SELECT EXISTS (SELECT 1 FROM slice WHERE category = '{WIRE_CATEGORY}' "
               f"AND name GLOB '* ([A-Za-z]*.kt:[0-9]*)') AS n").get("n")
    return {"asked": asked or bool(wire), "calls": calls,
            "library": "tracing-wire" if wire else "tracing-perfetto"}


def _recomposition_info(one) -> dict | None:
    """Whether recomposition tracing ran while this trace recorded (#1386):
    what it wrote, counted, in Tracing 2.0's category. Read off the trace and
    not off `runner.recomposition_tracing`, and only where it wrote something.

    The whole trace and not the window. A cold start's window ends at its
    first frame, and that frame is the first composition: nothing has
    recomposed yet. On a Redmi 10C the first `Recompose group` of each of
    three starts came 55 ms or more after the window, so a window count read
    null for a round the tracing slowed from 5.7 to 7.1-8.0 s, and `compare`
    would have taken it against a round of names alone.

    It is for finding causes and never for timing: on an SM-A515F it took
    main-thread time over a 50 s scenario from 20.5 s to 32 s and drew 308
    frames of 749. `compare` refuses a round with it against one without.
    Counted and never named: `State write of …` carries the state's
    `toString()`, which can hold what the app shows.
    """
    row = one(f"""
        SELECT SUM(s.name = 'Recompose group') AS groups,
               SUM(s.name GLOB 'State write of *') AS writes,
               SUM(s.name = 'Direct invalidation') AS invalidations
        FROM slice s
        WHERE s.category = '{WIRE_CATEGORY}'""")
    counts = {k: int(row.get(k) or 0) for k in ("groups", "writes", "invalidations")}
    return counts if any(counts.values()) else None


def _names_info(tp, package: str, mapped: bool) -> dict | None:
    """How the app's own sampled methods are named: by name, or as R8 left them.

    A minified build's frames come back as `a.b.c`, and a row that names them
    names nothing a reader can find. The report says how many there are, so
    that a minified build is told to hand over its mapping, and one that did
    is told whether the mapping was this build's: a mapping from another build
    renames some frames wrongly and leaves the rest as they were, and the ones
    left are what gives it away.

    The app's code is what the device installed under the package, and what
    the JIT compiled: every method of the app runs from one or the other.
    Under the package with a suffix too, `com.example.app.benchmark`, as a
    benchmark build is often installed while `project.package` stays the
    release's: its methods were left out of the count, and a minified build
    went without its warning (#576). None when the samples hold no method of
    the app's at all.

    Only the frames on this process's own stacks, in the window: every ART
    process has a JIT cache of its own, and another profileable one's
    methods diluted the share behind the minified-names warning.
    """
    where = ["m.name GLOB '*jit-cache*'", "m.name GLOB '*jit-code-cache*'"]
    if package:
        where += [f"m.name GLOB '*/{sql_value(package)}-*'",
                  f"m.name GLOB '*/{sql_value(package)}.*-*'"]
    rows = tp.query(f"""
        WITH RECURSIVE chain(id) AS (
            SELECT DISTINCT callsite_id FROM _samples_win WHERE callsite_id IS NOT NULL
            UNION
            SELECT c.parent_id FROM chain
            JOIN stack_profile_callsite c ON c.id = chain.id
            WHERE c.parent_id IS NOT NULL
        )
        SELECT DISTINCT f.name AS name, NULLIF(f.deobfuscated_name, '') AS real,
               m.name AS file
        FROM chain
        JOIN stack_profile_callsite c ON c.id = chain.id
        JOIN stack_profile_frame f ON f.id = c.frame_id
        JOIN stack_profile_mapping m ON m.id = f.mapping
        WHERE {' OR '.join(where)}
    """)
    methods: dict[str, tuple[bool, bool]] = {}
    for r in rows:
        method = stacks_mod.Frame(r.get("real") or r.get("name"), r.get("file")).method
        if method:
            methods[method] = (
                r.get("real") is not None,
                any(mapping_mod.minified(m) for m in method.split(" | ")))
    if not methods:
        return None
    names = {"methods": len(methods),
             "minified": sum(left for _, left in methods.values())}
    if mapped:
        names["renamed"] = sum(renamed for renamed, _ in methods.values())
    return names


def _sampling_info(tp, one) -> dict | None:
    """Whether callstacks were sampled while this trace recorded, read from the trace.

    From the trace rather than from `runner.sampling`, so that a trace
    recorded some other way — by a macrobenchmark's own config, by hand —
    says the same, and so that a config edited since says nothing false.

    Two sources, because either can be there without the other:

    - `perf_session`: the sampler ran. It is what slows the app, so it is what
      `started` says, and `compare` goes by it.
    - the recording's own config, which the tracing service writes into the
      trace: what was asked for, and at what rate. Asked for and not started
      is a device without a sampler to run, and a reader has to be told
      rather than left to find no samples.

    `samples` and `with_stack` count this process's samples inside the window,
    and the difference between them is the diagnosis: none with a stack is an
    app the sampler was not allowed to unwind, and no samples at all while it
    ran is a process the sampler missed. The report's header says which.
    """
    asked, hz = _sampling_asked(tp)
    started = bool(one("SELECT COUNT(*) AS n FROM perf_session").get("n"))
    if not asked and not started:
        return None
    counts = one("SELECT COUNT(*) AS samples, COUNT(callsite_id) AS with_stack "
                 "FROM _samples_win")
    return {
        "hz": hz,
        "started": started,
        "samples": counts.get("samples") or 0,
        "with_stack": counts.get("with_stack") or 0,
    }


# The recording's config as trace_processor prints it back: protobuf text,
# one field per line. Only the linux.perf block is of interest, and within it
# only the rate — `frequency`, the one field of that name the block has.
_PERF_BLOCK = re.compile(r'name:\s*"linux\.perf"(.*?)(?=^data_sources\s*\{|\Z)',
                         re.MULTILINE | re.DOTALL)
_PERF_RATE = re.compile(r"^\s*frequency:\s*(\d+)\s*$", re.MULTILINE)


def _sampling_asked(tp) -> tuple[bool, int | None]:
    """Whether the recording's config asked for callstack samples, and at what rate.

    A trace without its config — an old perfetto, a trace put together by
    another tool — asked for nothing as far as this can tell. A sampler set
    to a period rather than a rate has no rate to report.
    """
    try:
        rows = tp.query("SELECT str_value AS text FROM metadata "
                        "WHERE name = 'trace_config_pbtxt'")
    except Exception as e:  # a trace_processor without the key
        print(f"[!] environment: {e}", file=sys.stderr)
        return False, None
    text = (rows[0]["text"] if rows else None) or ""
    block = _PERF_BLOCK.search(text)
    if block is None:
        return False, None
    rate = _PERF_RATE.search(block.group(1))
    return True, int(rate.group(1)) if rate else None


# The four things a thread can be doing, in trace_processor's vocabulary.
# Anything it does not recognise lands in `other` rather than being dropped:
# a bucket nobody can see is how a budget starts adding up to less than it
# should without saying why.
STATE_BUCKETS = {
    "on_cpu": ("Running",),
    "waiting_for_cpu": ("R", "R+"),
    "in_kernel": ("D", "DK"),
    "sleeping": ("S",),
}


def _main_thread_budget(tp, window: dict, launched: bool = False) -> dict | None:
    """Where the window went, for the main thread, as time rather than findings.

    The report has always been able to say "5 detectors of 12 fired" and never
    "and that accounts for 300 ms of your 540". Those are different sentences,
    and only the second one lets a reader call a run clean: a scenario whose
    main thread spent 40% waiting for a CPU and 35% blocked in the kernel is a
    compound problem that arrives today as unrelated rows in different
    sections, if it arrives at all.

    Arithmetic, and deliberately nothing else. No threshold, no judgement, no
    row — every number here is a sum over `_tstate_win`, which is already
    clipped to the window, so the parts cannot exceed the whole by
    construction.

    Strictly the main thread. Adding up `self_ms` across `main_thread_block`
    and comparing that against the window is the tempting version and it is
    wrong twice over: other threads are not in it, and slices nest.

    `sleeping` is left as one bucket on purpose. Idle at the message queue and
    blocked inside a message are both `S`, telling them apart needs the slices
    (see `_opened_inside`), and a budget that starts making that call stops
    being arithmetic. The call is made beside it, by `_main_thread_idle`,
    into a fact of its own (`window.idle`): the report's line splits the
    bucket by it, and the sums here stay sums.
    """
    duration = window.get("duration_ms")
    if not duration:
        return None
    rows = tp.query("""
        SELECT t.state AS state, SUM(t.dur) AS ns
        FROM _tstate_win t
        CROSS JOIN _proc p
        WHERE t.tid = p.pid AND t.dur > 0
        GROUP BY t.state
    """)
    if not rows:
        return None

    by_state = {r["state"]: (r["ns"] or 0) / 1e6 for r in rows}
    named = {s for states in STATE_BUCKETS.values() for s in states}
    out = {bucket: round(sum(by_state.get(s, 0.0) for s in states), 2)
           for bucket, states in STATE_BUCKETS.items()}
    out["other"] = round(
        sum(ms for state, ms in by_state.items() if state not in named), 2)

    accounted = round(sum(out.values()), 2)
    out["accounted_ms"] = accounted
    out["window_ms"] = duration
    # Short of the window means the thread had no state for part of it — the
    # process started inside the window, or the trace has a hole. A state the
    # thread was still in when the recording stopped is not that: it runs to
    # the end of the window (`_tstate_win`). Nor is one it was already in
    # when the recording began, measured apart below. Worth a number rather
    # than a silent shortfall: it is the difference between "the scenario is
    # explained" and "most of it was not looked at".
    out["accounted_pct"] = round(accounted / duration * 100, 1) if duration else None
    asleep = _asleep_before(tp, window, launched)
    if asleep:
        out["asleep_before_ms"] = asleep
    return out


def _asleep_before(tp, window: dict, launched: bool = False) -> float | None:
    """How long the main thread slept, from the window's start, in a sleep it
    was already in when the recording began: the stretch to its first state,
    named only when that state is the first the whole trace holds for the
    thread and falls inside the window (no earlier state a hole or the
    window could have cut); when it is a wait for a CPU or, outside a launch
    window, `Running`, its switch in, states a thread reaches only from
    runnable; and when neither the thread nor its process has a `start_ts`
    inside the window (none was created there, a stretch a launch window
    measures as `before_process_ms`). The kernel
    writes a thread's state when it is switched or woken, and nothing
    before, so a thread idle at its message queue has none until then; part
    of the stretch may precede the scheduler's records altogether, which
    perfetto turns on a moment after the recording starts.
    """
    start, end = window.get("ts_start"), window.get("ts_end")
    if start is None or end is None:
        return None
    rows = tp.query("""
        SELECT s.ts AS ts, s.state AS state,
               t.start_ts AS thread_start, pr.start_ts AS process_start
        FROM thread_state s
        JOIN thread t   ON s.utid = t.utid
        JOIN _proc p    ON t.upid = p.upid AND t.tid = p.pid
        JOIN process pr ON pr.upid = p.upid
        ORDER BY s.ts
        LIMIT 1
    """)
    if not rows:
        return None
    first = rows[0]
    if first["ts"] is None or first["ts"] <= start:
        return None
    # `Running` too: some phones write no wakeup of the main thread at all,
    # whatever the recording asks for, and its first state is the switch in.
    # Not in a launch window: a process forked there is switched in first as
    # well, and a trace without `task_newtask` gives it no `start_ts`.
    runnable = STATE_BUCKETS["waiting_for_cpu"] + (() if launched else STATE_BUCKETS["on_cpu"])
    if first["state"] not in runnable:
        return None
    if any(t is not None and t > start for t in (first["thread_start"], first["process_start"])):
        return None
    return round((min(first["ts"], end) - start) / 1e6, 2)


# --- the main thread idle at its message queue (#1030) -------------------------
#
# A sleep of the main thread with no message open, shorter than this, is the
# space between two messages rather than an idle moment: `anr_risk`'s
# `max_gap_ms`, for the same reason.
IDLE_MOMENT_MS = 2.0
# Work between two idle moments shorter than this does not end a stretch. The
# looper serves short messages while it waits — an inset or a focus change, a
# frame with nothing to draw — and each is under a frame at 120 Hz.
IDLE_JOIN_MS = 8.0
# A stretch with less idle in it than a frame at 60 Hz is not kept; how many
# are kept is `report.IDLE_KEPT`.
IDLE_KEPT_MS = 16.0


def _main_thread_idle(tp, window: dict) -> dict | None:
    """How long the main thread sat idle at its message queue, and what woke it.

    The budget's `sleeping` is every `S` of the main thread, and two things
    look exactly alike in it: the looper with nothing to do, asleep until a
    message comes, and a call inside a message that blocked. The first is
    not the app being slow, the second may be. Which one a sleep was is the
    slices' call, made the way `_opened_inside`, `anr_risk` and
    `main_thread_waits` make it: a sleep with no slice open on the main
    thread is the looper's, the anchor that spans the window aside, since it
    holds the idle moments too. `ms` is all of it, so the report can split
    the bucket.

    And for the longest stretches of it, what woke the main thread at the
    end. Every sleep ends with a wakeup, and the trace keeps who sent it
    (`waker_utid`) and whether it came from an interrupt (`irq_context`) on
    the state after the sleep. A wakeup no thread sent is the looper's own
    timeout coming due: a delayed message, `postDelayed` or a timer. One a
    thread sent is a message that thread posted, a frame's vsync, an input
    event, a binder call answered on a binder thread of the app. A stretch
    still asleep when the window closed was woken by nothing inside it.

    Made because an agent read `runLater(init, 100)` in a splash screen's
    code and wrote down a hundred milliseconds of idle on the way to the
    app's main screen. On fifteen cold starts the timer was real and the
    main thread idle for 54 ms of it: the rest it drew the splash's frame
    and served the messages that came in between. The report had said "28%
    sleeping", and the 54 ms and the timer that ended them were in no line.

    A stretch is idle moments of at least `IDLE_MOMENT_MS`, joined across the
    work between them while that work is shorter than `IDLE_JOIN_MS`: that
    same splash's 54 ms came in five to seven sleeps, the looper woken in
    between to apply insets, change focus and draw frames with nothing in
    them, and cut at each of those it read as several short waits woken by
    the system. Each sleep inside a stretch counts in it, the short ones
    too. Kept when it holds `IDLE_KEPT_MS` or more.

    What it cannot see is what no slice names: a sleep inside a `Runnable`
    nobody instrumented reads as idle, as it does for `_opened_inside` and
    `anr_risk`. `uninstrumented_cpu` and `mark` are the way out of that.
    """
    start, end = window.get("ts_start"), window.get("ts_end")
    if start is None or end is None:
        return None
    start, end = int(start), int(end)
    try:
        sleeps = _idle_sleeps(tp, start, end, "s.irq_context")
    except Exception:  # a trace_processor older than `irq_context`
        try:
            sleeps = _idle_sleeps(tp, start, end, "NULL")
        except Exception as e:  # the report stands without it, as without a detector
            print(f"[!] main thread idle: {e}", file=sys.stderr)
            return None
    every = idle_stretches(sleeps, IDLE_MOMENT_MS * 1e6, IDLE_JOIN_MS * 1e6)
    kept = sorted((i for i, s in enumerate(every) if s["ns"] >= IDLE_KEPT_MS * 1e6),
                  key=lambda i: (-every[i]["ns"], every[i]["lo"]))[:report_mod.IDLE_KEPT]
    try:
        stretches = [_idle_stretch(tp, every, i, start, end) for i in sorted(kept)]
    except Exception as e:  # the total stands without the stretches' names
        print(f"[!] main thread idle stretches: {e}", file=sys.stderr)
        stretches = []
    return {"ms": round(sum(s["ns"] for s in sleeps) / 1e6, 2), "stretches": stretches}


def _idle_sleeps(tp, start: int, end: int, irq: str) -> list[dict]:
    """The main thread's sleeps in the window with no message open, in time
    order: each one's idle part (`lo`, `hi`, `ns`), the thread that woke it
    (`waker_utid`), whether an interrupt did (`irq`), and whether it was still
    asleep when the window closed (`past_end`). `irq` is the column to read,
    `NULL` on a trace_processor without it.

    A message is the outermost slice on the main thread that does not span
    the window: one whose parent is none, or the anchor. Laid against the
    sleeps by SPAN_LEFT_JOIN, the part of each sleep that no message covers
    is its idle part, so a slice whose end the trace stamped a little after
    the thread went to sleep takes only its own microseconds off it.

    A sleep the thread left, with its next state after it, ends where that
    begins, and a slice whose end the trace lost is no parent of what the
    thread did after it (`_lost_ends`): the frames after a frame that never
    closed are messages of their own.
    """
    main = ("(SELECT t.utid FROM thread t CROSS JOIN _proc p "
            "WHERE t.upid = p.upid AND t.tid = p.pid ORDER BY t.utid DESC LIMIT 1)")
    tp.exec_script(f"""
        DROP VIEW IF EXISTS _main_sleep;
        CREATE VIEW _main_sleep AS
        SELECT utid, ts, dur, sleep_ts, waker_utid, irq, past_end FROM (
            SELECT s.utid, s.state, s.ts AS sleep_ts,
                   MAX(s.ts, {start}) AS ts,
                   MIN(CASE WHEN s.dur < 0 THEN COALESCE(e.end_ts, {end})
                            ELSE s.ts + s.dur END, {end})
                       - MAX(s.ts, {start}) AS dur,
                   CASE WHEN (s.dur < 0 AND e.end_ts IS NULL)
                          OR COALESCE(e.end_ts, s.ts + s.dur) >= {end}
                        THEN 1 ELSE 0 END AS past_end,
                   LEAD(s.waker_utid) OVER (ORDER BY s.ts) AS waker_utid,
                   LEAD({irq}) OVER (ORDER BY s.ts) AS irq
            FROM thread_state s
            LEFT JOIN _state_end e ON e.id = s.id
            WHERE s.utid = {main}
        )
        WHERE state = 'S' AND dur > 0;

        DROP VIEW IF EXISTS _main_message;
        CREATE VIEW _main_message AS
        SELECT w.utid, w.ts_win AS ts, w.dur_win AS dur, 1 AS inside
        FROM _slice_win w
        JOIN slice x ON x.id = w.slice_id
        LEFT JOIN _lost_end le ON le.slice_id = x.parent_id AND x.ts >= le.end_ts
        LEFT JOIN slice up ON up.id = CASE WHEN le.slice_id IS NULL THEN x.parent_id
                                           ELSE le.parent_id END
        WHERE w.is_main_thread = 1 AND w.dur_win > 0
          AND NOT (w.ts <= {start} AND w.ts + w.dur >= {end})
          AND (up.id IS NULL
               OR (up.ts <= {start} AND (up.dur < 0 OR up.ts + up.dur >= {end})));

        DROP TABLE IF EXISTS _main_idle;
        CREATE VIRTUAL TABLE _main_idle
        USING SPAN_LEFT_JOIN(_main_sleep PARTITIONED utid, _main_message PARTITIONED utid);
    """)
    rows = tp.query("""
        SELECT sleep_ts, MIN(ts) AS lo, MAX(ts + dur) AS hi, SUM(dur) AS ns,
               MAX(waker_utid) AS waker_utid, MAX(irq) AS irq, MAX(past_end) AS past_end
        FROM _main_idle
        WHERE inside IS NULL AND dur > 0
        GROUP BY sleep_ts
        ORDER BY sleep_ts
    """)
    return [dict(r) for r in rows]


def idle_stretches(sleeps: list[dict], moment_ns: float, join_ns: float) -> list[dict]:
    """The idle sleeps in stretches, in time order: `lo` and `hi`, the idle
    time inside (`ns`), and the sleep that ended it (`last`).

    `sleeps` are in time order, each with `lo`, `hi` and its idle `ns`. A
    sleep of `moment_ns` or more is an idle moment, and a moment that begins
    less than `join_ns` after the stretch before it ended belongs to it.
    Shorter sleeps neither begin a stretch nor carry one on, and count in
    the one they fall inside.
    """
    out: list[dict] = []
    for s in sleeps:
        if s["ns"] < moment_ns:
            continue
        if out and s["lo"] - out[-1]["hi"] < join_ns:
            out[-1]["hi"], out[-1]["last"] = s["hi"], s
        else:
            out.append({"lo": s["lo"], "hi": s["hi"], "last": s})
    # The sleeps do not overlap, so one pass places each in its stretch.
    at = 0
    for stretch in out:
        stretch["ns"] = 0
        while at < len(sleeps) and sleeps[at]["hi"] <= stretch["hi"]:
            if sleeps[at]["lo"] >= stretch["lo"]:
                stretch["ns"] += sleeps[at]["ns"]
            at += 1
    return out


def _idle_stretch(tp, every: list[dict], i: int, start: int, end: int) -> dict:
    """One stretch as the report keeps it: where it began in the window, its
    idle time and its length, the work before it, the first slice after it,
    and what woke the main thread at its end.

    The work before is what ran since the stretch before this one, or since
    the window opened, and of it the slice that ended last among those as
    long as the work that ends a stretch (`IDLE_JOIN_MS`): the splash's
    frame, not the `bindApplication` that ended before the frame began.
    With none that long, the longest. The work after runs up to the next
    stretch or the window's end. Names folded as every detector folds them
    (`_name_family`).
    """
    stretch = every[i]
    lo, hi = int(stretch["lo"]), int(stretch["hi"])
    before = int(every[i - 1]["hi"]) if i else start
    after = int(every[i + 1]["lo"]) if i + 1 < len(every) else end
    spans = f"(s.ts <= {start} AND s.ts + s.dur >= {end})"
    out: dict[str, Any] = {
        "at_ms": round((lo - start) / 1e6, 2),
        "ms": round(stretch["ns"] / 1e6, 2),
        "span_ms": round((hi - lo) / 1e6, 2),
    }
    found = tp.query(f"""
        SELECT COALESCE(f.family, s.name) AS name
        FROM _slice_win s LEFT JOIN _name_family f ON f.name = s.name
        WHERE s.is_main_thread = 1 AND NOT {spans}
          AND s.ts + s.dur <= {lo} AND s.ts + s.dur >= {before}
        ORDER BY s.dur >= {int(IDLE_JOIN_MS * 1e6)} DESC,
                 CASE WHEN s.dur >= {int(IDLE_JOIN_MS * 1e6)} THEN s.ts + s.dur ELSE s.dur END DESC,
                 s.depth, s.ts LIMIT 1
    """)
    out["after"] = found[0]["name"] if found else None
    last = stretch["last"]
    found = [] if last["past_end"] else tp.query(f"""
        SELECT COALESCE(f.family, s.name) AS name
        FROM _slice_win s LEFT JOIN _name_family f ON f.name = s.name
        WHERE s.is_main_thread = 1 AND NOT {spans}
          AND s.ts >= {hi} AND s.ts < {after}
        ORDER BY s.ts, s.depth LIMIT 1
    """)
    out["until"] = found[0]["name"] if found else None
    out.update(_woken_by(tp, last))
    return out


def _woken_by(tp, last: dict) -> dict:
    """What ended the main thread's sleep: `woken_by` is `timer` (no thread:
    an interrupt, or the CPU's idle task), `app` or `other` (a thread of the
    app or of another process, named in `waker`), `end` (still asleep when the
    window closed) or `unknown` (the trace kept no wakeup for it)."""
    if last.get("past_end"):
        return {"woken_by": "end"}
    waker = last.get("waker_utid")
    if last.get("irq") == 1 or waker == 0:
        return {"woken_by": "timer"}
    if waker is None:
        return {"woken_by": "unknown"}
    rows = tp.query(f"""
        SELECT COALESCE(f.family, t.name) AS thread, pr.name AS process,
               COALESCE(t.upid = (SELECT upid FROM _proc), 0) AS app
        FROM thread t
        LEFT JOIN process pr ON pr.upid = t.upid
        LEFT JOIN _name_family f ON f.name = t.name
        WHERE t.utid = {int(waker)}
    """)
    if not rows:
        return {"woken_by": "unknown"}
    row = rows[0]
    if row["app"]:
        return {"woken_by": "app", "waker": {"thread": row["thread"]}}
    thread = names_mod.runtime_name(row["thread"]) if row["thread"] else None
    return {"woken_by": "other", "waker": {"thread": thread, "process": row["process"]}}


def _frames_info(tp, window: dict) -> dict | None:
    """How many frames the app drew in the window, by the frame timeline.

    The frames `frame_jank` counts as its denominator, kept for the window
    itself. In a frame-paced scenario — a scripted scroll or drag recorded
    for a fixed time — a build that janks draws fewer frames in the same
    window, and every row of work done once a frame shrinks with them: five
    times fewer frames read as fourteen improvements that held (#566).
    `compare` reads this to say so. None without a frame timeline.

    `unjudged` is the surfaces the app drew on that the timeline does not
    hold, when there are any (`_unjudged`).
    """
    lo, hi = window.get("ts_start"), window.get("ts_end")
    if lo is None or hi is None:
        return None
    try:
        rows = tp.query(f"""
            SELECT (SELECT COUNT(*) FROM actual_frame_timeline_slice) AS seen,
                   (SELECT COUNT(*) FROM actual_frame_timeline_slice a
                    JOIN _proc p ON p.upid = a.upid
                    WHERE a.surface_frame_token IS NOT NULL AND a.dur > 0
                      AND a.ts < {int(hi)} AND a.ts + a.dur > {int(lo)}) AS n
        """)
    except Exception:  # a trace_processor without the table: no timeline
        return None
    if not rows or not rows[0]["seen"]:
        return None
    out = {"count": rows[0]["n"]}
    unjudged = _unjudged(tp, int(lo), int(hi))
    if unjudged:
        out["unjudged"] = unjudged
    return out


# The slice a `BLASTBufferQueue` leaves on the thread that queued a buffer to
# it, one per buffer: `onFrameAvailable - <queue>(f:<frames>,a:<acquired>)`,
# the queue's name being its surface's and `#<id>`. A surface drawn through
# a BLAST queue has them: an app's windows since Android 12, and the
# `SurfaceView` of a Vulkan map on Android 15. One whose buffers go to
# SurfaceFlinger some older way has none, and is not listed.
_QUEUED = "onFrameAvailable - "
# The queues of the app's windows, which ViewRootImpl names after itself:
# `VRI[MainActivity]@5c1f3e2`, `ViewRootImpl[MainActivity]` before Android 13,
# and `ViewRootImpl@5c1f3e2[MainActivity]` on a Samsung phone of Android 13,
# its identity hash before the title. Held against a queue's name with the
# hash folded, as a row's name is (`names.runtime_name`). Their frames carry
# the vsync id the frame timeline is kept by. The third form was missing: on
# that phone every report listed the app's own window as a surface the
# timeline does not hold, with none of its frames judged, since the timeline
# names the window's layer after the activity (`TX - com.example.app/…`) and
# not after its queue (#1107).
_WINDOWS = ("VRI[", "ViewRootImpl[", "ViewRootImpl@#[")


def _unjudged(tp, lo: int, hi: int) -> list[dict] | None:
    """The surfaces the app's own threads presented frames on in the window
    that the frame timeline does not hold, the most frames first (#1011).

    The timeline judges the frames that carry a Choreographer vsync id: those
    of the app's windows, drawn by its RenderThread. A map, a game or a video
    drawn by Vulkan or GL into a `SurfaceView` from a thread of the app's own
    has none. In a pan-and-zoom of a map 1000 frames reached the screen that
    way while the timeline held 321 of the window's, and `frame_jank` said
    "hardly any frame came late" of the map it never saw.

    A surface is its queue's name without the `#<id>`; one of the app's
    windows (`_WINDOWS`) is left out, since the timeline is about them.
    `judged` is how many of its frames the timeline holds, by the layer
    SurfaceFlinger names after it (`TX - SurfaceView[…]@0(BLAST)#…`);
    listed when that is under half of what it presented. `call` is what
    the thread presented them with, the slice around the queueing
    (`QueuePresentKHR`, `eglSwapBuffers…`), or `queueBuffer` itself when
    nothing was around it. None when there is no such surface.
    """
    try:
        rows = tp.query(f"""
            SELECT substr(s.name, {len(_QUEUED) + 1},
                          instr(s.name, '(f:') - {len(_QUEUED) + 1}) AS queue,
                   t.name AS thread, t.tid AS tid, COUNT(*) AS n, MAX(s.id) AS last
            FROM slice s
            JOIN thread_track tt ON tt.id = s.track_id
            JOIN thread t USING (utid)
            JOIN _proc p ON p.upid = t.upid
            WHERE s.name GLOB '{_QUEUED}*(f:*'
              AND s.ts >= {lo} AND s.ts < {hi}
            GROUP BY queue, t.utid
        """)
    except Exception:  # a trace without thread tracks
        return None
    surfaces: dict[str, dict] = {}
    for r in rows:
        surface = re.sub(r"#\d+$", "", str(r["queue"] or ""))
        if not surface or names_mod.runtime_name(surface).startswith(_WINDOWS):
            continue
        s = surfaces.setdefault(surface, {"surface": surface, "presents": 0, "by": 0})
        s["presents"] += r["n"]
        # The thread that presented the most of them names the surface's
        # producer; a main thread that queued its first frame does not.
        if r["n"] > s["by"]:
            s.update(by=r["n"], thread=r["thread"] or f"tid {r['tid']}", last=r["last"])
    out = []
    for s in surfaces.values():
        judged = tp.query(f"""
            SELECT COUNT(*) AS n FROM actual_frame_timeline_slice a
            JOIN _proc p ON p.upid = a.upid
            WHERE a.surface_frame_token IS NOT NULL AND a.dur > 0
              AND a.ts < {hi} AND a.ts + a.dur > {lo}
              AND substr(a.layer_name, 1, {len(s['surface']) + 5})
                  = 'TX - {sql_value(s['surface'])}'
        """)[0]["n"]
        if judged * 2 >= s["presents"]:
            continue
        out.append({"surface": s["surface"], "thread": s["thread"],
                    "call": _present_call(tp, s["last"]),
                    "presents": s["presents"], "judged": judged})
    out.sort(key=lambda s: (-s["presents"], s["surface"]))
    return out or None


def _present_call(tp, queued_id: int) -> str:
    """What a buffer was presented with: the slice around the outermost
    `queueBuffer` above the queue's own, `QueuePresentKHR` for Vulkan and
    `eglSwapBuffersWithDamageKHR` for GL, whatever the app wraps it in."""
    try:
        names = [r["name"] for r in tp.query(
            f"SELECT name FROM ancestor_slice({int(queued_id)}) ORDER BY depth")]
    except Exception:  # a trace_processor without the function
        names = []
    at = names.index("queueBuffer") if "queueBuffer" in names else len(names)
    return names[at - 1] if at > 0 else "queueBuffer"


def _late_frames(results: list[dict]) -> int | None:
    """How many of the window's frames the app itself made late, by `frame_jank`.

    The frames its rows tag `Self Jank`: the platform's word for a deadline
    the app missed, with the detector's own floors, so the number is the one
    its rows add up to. In a frame-paced scenario this is what moves when the
    window cannot: a drag recorded for 15 s took 14.9 s on every build, while
    the app made 3% of its frames late, then 21%, then 10% after the fix
    (#586). Kept per recording, beside the frames it is a share of, so the
    comparison can read the share of each run. None when `frame_jank` did not
    run or could not look.
    """
    jank = next((d for d in results if d["id"] == "frame_jank"), None)
    if jank is None or jank.get("error") or jank.get("checked") is False:
        return None
    every = (jank.get("rows") or []) + (jank.get(report_mod.UNDER_ROWS) or [])
    return sum(int(r.get("count") or 0) for r in every
               if str(r.get("detail") or "").startswith("Self Jank"))


# The slices a drawn frame leaves on the app's threads, from the `gfx` and
# `view` atrace categories `collect` records by default.
_DRAWN = "(s.name GLOB 'DrawFrame*' OR s.name GLOB 'Choreographer#doFrame*')"


def _drawn_info(tp, window: dict) -> dict | None:
    """How many frames the app's threads drew in the window, by their slices.

    A scenario that never reached its screen draws nothing: a list behind a
    full-screen error state, swiped for 40 s, left 0 `DrawFrames` on the
    RenderThread of every repeat, and the report blamed an old build for the
    markers that were missing (#536). Read from atrace rather than from the
    frame timeline, which `collect` does not record. None when no process in
    the trace drew anything, which says the categories were not recorded.

    None too for a window that closed before the app's first frame, in a
    trace the process was born in (its `bindApplication` is there): nothing
    was drawn yet, so none drawn says nothing of where the scenario got.
    `bindApplication` to `activityStart`, the app's start up to its first
    Activity, is such a window, and every repeat of it was said to have
    drawn nothing, with `collect` stopping its round at the first (#849). A
    process that was there before the trace began may have drawn before it,
    and its window is counted as before.
    """
    lo, hi = window.get("ts_start"), window.get("ts_end")
    if lo is None or hi is None:
        return None
    own = f"""FROM slice s
                    JOIN thread_track tt ON tt.id = s.track_id
                    JOIN thread t USING (utid)
                    JOIN _proc p ON p.upid = t.upid
                    WHERE {_DRAWN}"""
    try:
        rows = tp.query(f"""
            SELECT (SELECT COUNT(*) FROM slice s WHERE {_DRAWN}) AS seen,
                   (SELECT COUNT(*) {own}
                      AND s.ts < {int(hi)} AND s.ts + s.dur > {int(lo)}) AS n,
                   (SELECT MIN(s.ts) {own}) AS first,
                   (SELECT MIN(ts) FROM _slice
                    WHERE is_main_thread = 1 AND name = 'bindApplication') AS born
        """)
    except Exception:  # a trace without thread tracks
        return None
    if not rows or not rows[0]["seen"]:
        return None
    row = rows[0]
    first, born = row.get("first"), row.get("born")
    if not row["n"] and born is not None and first is not None and first >= hi:
        return None
    return {"count": row["n"]}


# The receivers the system runs in an app when it takes the app out of the
# stopped state a force-stop left it in (#910): `BOOT_COMPLETED` and
# `LOCKED_BOOT_COMPLETED`, as ActivityThread names the slice of each.
BOOT_RECEIVERS = "broadcastReceiveComp: *BOOT_COMPLETED*"


def _boot_receivers(tp, window: dict) -> list[dict] | None:
    """The app's `BOOT_COMPLETED` receivers the main thread ran in the window,
    with their time: work of the reset, not of the start (#910).

    On Android 15 `am force-stop` leaves the package stopped, and its next
    start takes it out of that state: system_server sends `PACKAGE_UNSTOPPED`,
    and the app is sent `BOOT_COMPLETED` (and `LOCKED_BOOT_COMPLETED` when it
    is direct-boot aware). The receiver runs on the main thread between
    `bindApplication` and the first activity's start. In 25 of 25 Wikipedia
    cold starts on an SM-F711B it was there, 2.1–6.1 ms; a user whose process
    the system reclaimed gets none of it on the next start. An app that
    schedules work, opens a database or syncs in its boot receiver has that
    measured into every cold start `collect` records, and a hunt would look
    for it in the code as if it were the start.

    By name, from the slices of the window's process. None when there are
    none.
    """
    lo, hi = window.get("ts_start"), window.get("ts_end")
    if lo is None or hi is None:
        return None
    rows = tp.query(f"""
        SELECT name, COUNT(*) AS n, SUM(MAX(dur, 0)) AS ns FROM _slice
        WHERE is_main_thread = 1 AND name GLOB '{BOOT_RECEIVERS}'
          AND ts >= {int(lo)} AND ts < {int(hi)}
        GROUP BY name ORDER BY name
    """)
    return [{"name": r["name"], "count": r["n"], "ms": round(r["ns"] / 1e6, 2)}
            for r in rows] or None


def _crowding_info(tp) -> dict | None:
    """How many of the app's threads wanted a core at once, against how many cores there were.

    The main thread's budget says how long it waited for a CPU, and
    `runnable_starvation` who held the core meanwhile. This is the crowd
    behind both: every thread of the app running or ready to run, counted
    moment by moment across the window. On a large Kotlin app's launch on an
    SM-A515F that was a peak of 27–28 threads on 8 cores, and more threads
    ready than cores for ~250 ms of a ~1.4 s launch — the app crowding the
    device out, not the device being busy.

    `peak` is the most at one moment, `above_cores_ms` how long there were
    more than `cores`, and `threads` how many of the app's threads had a
    state in the window. Arithmetic over `_tstate_win`, like the budget, and
    `None` for a trace with no scheduler data.
    """
    cores = (tp.query("SELECT COUNT(DISTINCT cpu) AS n FROM sched") or [{}])[0].get("n")
    if not cores:
        return None
    # A start and an end at one moment are taken in that order, so that a
    # thread switching from ready to running, or one leaving a core as
    # another takes it, is never two threads at once.
    rows = tp.query(f"""
        WITH busy AS (
            SELECT utid, ts, dur FROM _tstate_win
            WHERE state IN ('Running', 'R', 'R+') AND dur > 0
        ),
        ev AS (
            SELECT ts AS t, 1 AS d FROM busy
            UNION ALL
            SELECT ts + dur AS t, -1 AS d FROM busy
        ),
        level AS (
            SELECT t, SUM(d) OVER (ORDER BY t, d ROWS UNBOUNDED PRECEDING) AS n,
                   LEAD(t) OVER (ORDER BY t, d)                         AS next_t
            FROM ev
        )
        SELECT (SELECT COUNT(DISTINCT utid) FROM _tstate_win)           AS threads,
               MAX(n)                                                   AS peak,
               SUM(CASE WHEN n > {int(cores)} AND next_t > t
                        THEN next_t - t ELSE 0 END)                     AS above_ns
        FROM level""")
    if not rows or rows[0].get("peak") is None:
        return None
    out = {"threads": rows[0]["threads"], "cores": int(cores),
           "peak": rows[0]["peak"],
           "above_cores_ms": round((rows[0]["above_ns"] or 0) / 1e6, 2)}
    outside = _outside_info(tp, int(cores))
    if outside is not None:
        out["outside"] = outside
    return out


# The processes that put the app on the screen and take its input, and the
# recording's own. They run whenever the app draws, on a quiet phone as on a
# busy one, and nobody can close them before recording again, so the share
# other processes took leaves them out (#914). On Wikipedia's cold start on an
# SM-F711B, a 287 ms window on 8 cores, they took 45–55% of the CPUs' time, 47%
# the median: SurfaceFlinger 17.6%, system_server 12.2%, SystemUI 9.7%, the
# composer HAL 3.0%. Counted as other load, they put each of 21 quiet starts in
# two sets over the bar, and each was told to record again with nothing else
# running.
#
# Globs over the process's name, matched without regard to case: a vendor
# names its HALs and its home screen as it likes. A process that matches none
# counts as other load, which is what it was before the list.
PLATFORM_PROCESSES = (
    # Composes every app's frames into the screen's, and the HALs it hands
    # them to: the hardware composer (vendor.qti.hardware.display.composer-
    # service on a Snapdragon, android.hardware.composer.hwc3-service.pixel on
    # a Pixel) and the allocator of the buffers the app draws into.
    "*/surfaceflinger",
    "*/hw/*composer*",
    "*/hw/*allocator*",
    # The kernel's side of the same: the display driver's commit threads
    # (crtc_commit:140 on a Snapdragon) and the Adreno GPU's.
    "crtc_commit:*",
    "crtc_event:*",
    "kgsl*",
    # Starts the activity, lays out its window, plays the window animation,
    # and dispatches every touch.
    "system_server",
    # The status and navigation bars, and since Android 12 the shell
    # transitions that animate a launch in.
    "com.android.systemui",
    # The home screen the app is launched from and animates over: Samsung's
    # com.sec.android.app.launcher, a Pixel's nexuslauncher, AOSP's launcher3,
    # Xiaomi's com.miui.home.
    "*launcher*",
    "com.miui.home",
    # Forks the app on a cold start.
    "zygote",
    "zygote64",
    "usap32",
    "usap64",
    # The recording itself: Perfetto's daemons (traced, traced_probes,
    # traced_perf for the sampler), its command, and adbd, which carries it.
    "*/traced*",
    "*/perfetto",
    "*/adbd",
)


def platform_process(name: str | None) -> bool:
    """Whether a process is one of `PLATFORM_PROCESSES`, by its name."""
    low = (name or "").lower()
    return any(fnmatch.fnmatchcase(low, glob) for glob in PLATFORM_PROCESSES)


def _outside_info(tp, cores: int) -> dict | None:
    """How much of the CPUs' time in the window went to other processes, and to whom.

    The crowd above counts the app's own threads, and `runnable_starvation`
    says who held the main thread's core, which other processes do on a
    quiet device too: 35–52% at rest, 42% with eight busy loops of the shell
    user taking 68% of all eight cores (#596). Neither saw the load, and
    the header put the app's waits down to its own work. So the window's
    capacity, cores times its length, is split here by who ran on it: `pct`
    is the share other processes took, with idle and the app left out, and
    `top` the largest of them, processes of one name and uid together, as
    eight `sh` of the shell user are one load.

    The processes that draw the app and record it are left out of both and
    counted apart, as `platform_pct` (#914): 47% of a Wikipedia cold start on
    an SM-F711B, which left 9–17% to the rest.
    """
    rows = tp.query("""
        WITH w AS (SELECT ts_start, ts_end FROM _window),
        ran AS (
            SELECT s.utid,
                   MIN(CASE WHEN s.dur < 0 THEN w.ts_end ELSE s.ts + s.dur END, w.ts_end)
                       - MAX(s.ts, w.ts_start) AS dur
            FROM sched s CROSS JOIN w
            WHERE s.utid != 0 AND s.dur != 0
              AND s.ts < w.ts_end
              AND CASE WHEN s.dur < 0 THEN w.ts_end ELSE s.ts + s.dur END > w.ts_start
        )
        SELECT COALESCE(p.name, t.name)        AS name,
               p.uid                           AS uid,
               COUNT(DISTINCT COALESCE(t.upid, -t.utid)) AS processes,
               SUM(r.dur)                      AS ns
        FROM ran r
        JOIN thread t ON t.utid = r.utid
        LEFT JOIN process p ON p.upid = t.upid
        WHERE t.upid IS NULL OR t.upid != (SELECT upid FROM _proc)
        GROUP BY 1, 2
        ORDER BY ns DESC""")
    span = (tp.query("SELECT ts_end - ts_start AS ns FROM _window") or [{}])[0].get("ns")
    if not span or span <= 0 or not cores:
        return None
    capacity = cores * span
    platform = [r for r in rows if platform_process(r["name"])]
    others = [r for r in rows if not platform_process(r["name"])]

    def share(of: list[dict]) -> float:
        return round(sum(r["ns"] or 0 for r in of) / capacity * 100, 1)

    return {"pct": share(others),
            "top": [{"name": r["name"], "uid": r["uid"], "processes": r["processes"],
                     "pct": share([r])}
                    for r in others[:3]],
            "platform_pct": share(platform)}


def _include_modules(tp, detectors) -> None:
    """The stdlib modules the detectors declared, loaded once for the session.

    A module that is not in this trace_processor is not fatal here: the
    detector that wanted it fails on its own line, with its own name against
    the reason, and the rest of the run is unaffected. `analyze` and
    `calibrate` both load them: calibrate ran without, and once
    `binder_txn` and `gc_pressure` read theirs (#514), every trace failed
    them there and kept their thresholds where they were.
    """
    for module in sorted({m for d in detectors for m in d.modules}):
        try:
            tp.exec_script(f"INCLUDE PERFETTO MODULE {module};")
        except Exception as e:
            print(f"[!] module {module}: {e}", file=sys.stderr)


def _spans_behind(tp, d, params: dict,
                  rows: list[dict]) -> list[tuple[int, int]] | None:
    """The main thread's time behind one detector's rows, from its `@intervals`.

    None when the detector has no such query: its rows are then named as not
    counted rather than counted as nothing, which would be a claim about them.
    """
    sql = d.render_intervals(params)
    if sql is None:
        return None
    _rows_table(tp, rows, d.identity)
    return [(int(r["ts"]), int(r["dur"])) for r in tp.query(sql)
            if r.get("ts") is not None and (r.get("dur") or 0) > 0]


def _stacks_behind(tp, d, params: dict, rows: list[dict], package: str,
                   root: Path | None, under: list[dict] | None = None,
                   checkout: dict | None = None) -> None:
    """What ran behind one detector's rows, from its `@samples`.

    Every row gets `stacks` — what ran on its samples' stacks and the nearest
    frames of the project's own, with their shares — and the gist at the end
    of its evidence, where a reader of one row looks. A detector whose
    identity holds `detail` keeps it as it was: there `detail` is part of the
    row's name, and a name that changed with the samples would not merge
    across repeats. Its rows carry `stacks` alone.

    Every row gets `functions` too, each function's share of its stacks, and
    so does a row `under` the bar (#1065): `compare` sets a row of one side
    against the other side's below the bar, and a blind spot that grew past
    the bar has its functions on both sides only so. Evidence is for the
    rows shown.

    Nothing is written until every row has been read, so a failure leaves the
    rows as the first query returned them. See stacks.py. Which packages the
    checkout declared goes into `checkout`, for the cache to ask again (#571).
    """
    sql = d.render_samples(params)
    if sql is None:
        return
    under = under or []
    _rows_table(tp, rows + under, d.identity)
    behind: dict[Any, list[int | None]] = {}
    for r in tp.query(sql):
        c = r.get("callsite_id")
        behind.setdefault(r.get("location"), []).append(None if c is None else int(c))
    wanted = {c for found in behind.values() for c in found if c is not None}
    chains = stacks_mod.chains(tp, wanted)
    ours = stacks_mod.ownership(package, root) if chains else None
    if checkout is not None and ours is not None:
        checkout["declared"] = _declared(ours)
    read = [stacks_mod.read(behind.get(row.get("location"), []), chains, ours)
            for row in rows]
    shares = [stacks_mod.functions(behind.get(row.get("location"), []), chains)
              for row in rows + under]
    for row, fx in zip(rows + under, shares, strict=True):
        # Each function's share of the row's stacks, for `compare` (#1065).
        if fx is not None:
            row["functions"] = fx
    for row, (block, words) in zip(rows, read, strict=True):
        row["stacks"] = block
        if "detail" not in d.identity:
            row["detail"] = f"{row['detail']} · {words}" if row.get("detail") else words


def _main_thread_functions(tp) -> dict | None:
    """Each function's share of the main thread's stacks in the window (#1065).

    Every sample of the thread whose tid is the pid, inside the window, in
    slices and out of them: a row names a blind spot, and the main thread's
    window is where the rest of its time went. See `stacks.functions`.
    """
    found = [r.get("callsite_id") for r in tp.query(
        "SELECT s.callsite_id FROM _samples_win s JOIN thread t ON t.utid = s.utid "
        "CROSS JOIN _proc p WHERE t.tid = p.pid")]
    samples = [None if c is None else int(c) for c in found]
    chains = stacks_mod.chains(tp, {c for c in samples if c is not None})
    return stacks_mod.functions(samples, chains)


def _longest_behind(tp, d, params: dict, rows: list[dict]) -> None:
    """Where each row's longest occurrence is, from its `@longest` (#132).

    Every row the query names gets `at`: `ts` and `dur` of the occurrence,
    in the trace's own nanoseconds, and `tid` and `thread` of the thread it
    happened on where it has one, `thread` as the trace names it, which is
    how Perfetto UI titles its track. `timeline.py` builds the link from
    them; the merge of repeats adds which repeat it is (`run`). A row the
    query does not name, or names with no time, carries none.

    Nothing is written until every row has been read, so a failure leaves the
    rows as they were.
    """
    sql = d.render_longest(params)
    if sql is None:
        return
    _rows_table(tp, rows, d.identity)
    found: dict[tuple, dict[str, Any]] = {}
    for r in tp.query(sql):
        ts, dur = r.get("ts"), r.get("dur")
        if not isinstance(ts, int) or not isinstance(dur, int) or dur <= 0:
            continue
        at: dict[str, Any] = {"ts": ts, "dur": dur}
        if isinstance(r.get("tid"), int):
            at["tid"] = r["tid"]
        found.setdefault(tuple(r.get(c) for c in d.identity), at)
    tids = sorted({at["tid"] for at in found.values() if "tid" in at})
    if tids:
        names = {t["tid"]: t["name"] for t in tp.query(
            "SELECT t.tid, MIN(t.name) AS name FROM thread t JOIN _proc p ON t.upid = p.upid "
            f"WHERE t.tid IN ({', '.join(str(t) for t in tids)}) GROUP BY t.tid")
            if t.get("name")}
        for at in found.values():
            if at.get("tid") in names:
                at["thread"] = names[at["tid"]]
    for row in rows:
        at = found.get(tuple(row.get(c) for c in d.identity))
        if at is not None:
            row["at"] = dict(at)


def _main_thread_name(tp, pid: Any) -> str | None:
    """The main thread's name as the trace has it, which is how Perfetto UI
    titles its track: the link to the window shows that track first (#132)."""
    if not isinstance(pid, int):
        return None
    found = tp.query("SELECT MIN(t.name) AS name FROM thread t JOIN _proc p ON t.upid = p.upid "
                     f"WHERE t.tid = {pid}")
    return (found[0].get("name") or None) if found else None


def _rows_table(tp, rows: list[dict], identity: tuple[str, ...] = ()) -> None:
    """One detector's rows as `_rows`, for the queries after its first.

    `location`, `detail` and `state`, the column `runnable_starvation` names
    a row by besides its thread, NULL on a row without one; and every other
    column the detector names its rows by: `binder_txn`'s and `gc_pressure`'s
    `thread` (#514). Where the thread became a column of its own, `detail`
    became evidence, and a row found its way back to its slices by the thread
    or not at all.

    One statement at a time — `exec_script` splits on `;`, and a slice name is
    free to contain one. The table is made empty and filled `_ROWS_CHUNK` rows
    per `INSERT`, in the rows' order (#1384). It was one `SELECT … UNION ALL
    SELECT …` per row, and SQLite refuses a compound SELECT of more than 500
    terms: a detector that measured more rows lost every query after its
    first, `@longest` and `@intervals` with them. The columns are declared
    without a type, as `CREATE TABLE … AS` over literals declared them, so a
    comparison against `_rows` reads its values as it did.
    """
    # A name that is not one, from a project's own detector, is left out
    # rather than written into the statement.
    extra = [c for c in identity
             if c not in ("location", "detail", "state") and c.isidentifier()]
    columns = ["location", "detail", "state", *extra]
    tp.query("DROP TABLE IF EXISTS _rows")
    tp.query(f"CREATE TABLE _rows ({', '.join(columns)})")
    for start in range(0, len(rows), _ROWS_CHUNK):
        tp.query(f"INSERT INTO _rows ({', '.join(columns)}) VALUES " + ", ".join(
            "(" + ", ".join(_sql_text(r.get(c)) for c in columns) + ")"
            for r in rows[start:start + _ROWS_CHUNK]))


# How many rows one `INSERT` into `_rows` carries: under 500, the limit SQLite
# puts on a compound SELECT, though a `VALUES` list has been exempt from it
# since 3.8.8; and so no one statement grows with the trace.
_ROWS_CHUNK = 200


def _sql_text(value) -> str:
    return "NULL" if value is None else f"'{sql_value(str(value))}'"


def _in_rows(window: dict, spans: list[tuple[int, int]],
             uncounted: list[str]) -> dict:
    """How much of the window the findings stand for, each moment counted once.

    The budget above says where the main thread's time went by state; this
    is the other half of the account, and the one a reader was working out by
    hand. Adding up `self_ms` down the report and dividing by the window is
    the tempting way, and it errs in one direction only: a wait for the disk
    usually falls inside some slice's self time as well as in `io_wait`, a
    binder transaction on the main thread is also the self time of the slice
    it sits in, and on the fixture the sum comes to nearly three windows with
    nothing wrong in any row. So each detector names the stretches its rows
    stand for, and here they are laid on one timeline, clipped to the window,
    and every moment is counted once however many rows describe it.

    The main thread only, like the budget: the window's length is made of
    that thread's time, and a background thread working in parallel explains
    none of it until the main thread waits for it — and then the waiting is
    main-thread time again, counted where a row stands for it.
    """
    start, end = window["ts_start"], window["ts_end"]
    covered, reached = 0, start
    for ts, dur in sorted(spans):
        lo, hi = max(ts, reached), min(ts + dur, end)
        if hi > lo:
            covered += hi - lo
            reached = hi
    return {
        "in_rows_ms": round(covered / 1e6, 2),
        "in_rows_pct": round(covered / (end - start) * 100, 1)
        if end > start else None,
        "in_rows_uncounted": sorted(uncounted),
    }


def _detector_masks(overrides: dict | None = None,
                    off: set[str] | frozenset[str] = frozenset()) -> list[tuple[str, str, str]]:
    """The name masks detectors declare through @param.

    Naming convention: `*name_glob*` is a slice-name mask, `*thread_glob*` a
    thread-name mask, `*skip_glob*` an exclusion. That keeps the mask a single
    source of truth: the SQL substitutes it and `names` knows exactly what the
    detector will see. A detector in `off` is one the config turned off: it
    sees nothing, and what only it would have seen is missed.
    """
    out = []
    for d in load_detectors(DETECTOR_DIR):
        if d.id in off:
            continue
        params = dict(d.params)
        params.update((overrides or {}).get(d.id) or {})
        for key, value in params.items():
            if "skip_glob" in key:
                out.append((d.id, "skip", str(value)))
            elif "thread_glob" in key:
                out.append((d.id, "thread", str(value)))
            elif "name_glob" in key:
                out.append((d.id, "name", str(value)))
    return out
