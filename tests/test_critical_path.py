#!/usr/bin/env python3
"""What the window's end waited for: its critical path (#1031).

The doctor checks pin `fixture.critical_chain` end to end: the walk, the
root, the sleeps no thread ended, the absent cases, the report's lines. Here
the parts around the walk get a case each: which windows have an end to walk
back from, how a set's repeats merge, and what the lines say when a number
is small, missing or a set's.
"""

from __future__ import annotations

import copy
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from tests.support import check  # noqa: E402

from echolot import critical, fixture  # noqa: E402
from echolot.analyze import analyze_trace  # noqa: E402
from echolot.config import NO_ANCHOR, Config  # noqa: E402
from echolot.tp import TraceSession  # noqa: E402

CONFIG = {"project": {"package": fixture.APP_NAME, "process": fixture.APP_NAME},
          "scenario": {"name": "chain", "start": {"name": "bindApplication"},
                       "end": {"name": "Screen.firstFrame"}}}


def _analyzed(tmp_path: Path) -> dict:
    path = tmp_path / "chain.perfetto-trace"
    path.write_bytes(fixture.critical_chain())
    return analyze_trace(path, Config(CONFIG))


def test_the_same_trace_gives_the_same_path(tmp_path: Path) -> None:
    first = _analyzed(tmp_path)["window"]["critical_path"]
    second = _analyzed(tmp_path)["window"]["critical_path"]
    check("the path is deterministic",
          json.dumps(first, sort_keys=True) == json.dumps(second, sort_keys=True), (first, second))
    check("the threads' totals add up to the path",
          round(sum(r["ms"] for r in first["by_thread"]), 2) == first["ms"], first["by_thread"])
    for row in first["by_thread"]:
        check(f"{row.get('thread') or row.get('process')}: its states add up to its time",
              round(sum(row[k] for k in critical.STATES), 2) == row["ms"], row)


def test_a_root_with_no_wakeup_to_walk_from_is_the_path_itself(marker_report) -> None:
    """The main fixture's main thread runs from the window's start, and every
    sleep of it is ended by the disk, a timer or a thread the trace never saw
    on a CPU: the stdlib's walk has no wakeup to begin at until late in the
    window. The time before is the main thread's own, as a sleep no thread
    ended is, and not time before it existed."""
    cp = marker_report["window"]["critical_path"]
    budget = marker_report["window"]["main_thread"]
    check("the path is the whole window", cp["ms"] == cp["window_ms"] == budget["window_ms"], cp)
    check("nothing is said to be before the main thread", "before_ms" not in cp, cp)
    main = cp["by_thread"][0]
    check("the main thread's states on the path are its budget",
          [main[k] for k in ("on_cpu", "in_kernel", "sleeping")]
          == [budget[k] for k in ("on_cpu", "in_kernel", "sleeping")], (main, budget))


def test_the_fixtures_timer_is_read_as_an_interrupts_wakeup(tmp_path: Path) -> None:
    """`fixture.critical_chain`'s main thread sleeps until its own timer,
    which comes due in an interrupt: trace_processor keeps that as
    `irq_context` on the wakeup, and the stdlib's walk has no thread to
    follow from it. The threads' wakeups have none."""
    path = tmp_path / "chain.perfetto-trace"
    path.write_bytes(fixture.critical_chain())
    with TraceSession(path) as tp:
        woken = tp.query(f"""
            SELECT s.irq_context AS irq, w.tid AS waker FROM thread_state s
            JOIN thread t USING (utid) LEFT JOIN thread w ON w.utid = s.waker_utid
            WHERE t.tid = {fixture.TID_MAIN} AND s.waker_utid IS NOT NULL ORDER BY s.ts""")
    check("the timer's wakeup is an interrupt's, each thread's is its own",
          [(r["irq"], r["waker"]) for r in woken]
          == [(None, waker) if waker else (1, 0)
              for _, waker, wakee in fixture.CRIT_WAKINGS if wakee == fixture.TID_MAIN], woken)


def test_only_a_launch_or_a_window_its_end_anchor_closed_has_an_end() -> None:
    check("a launch", critical._has_end({"defined_by": "launch"}, NO_ANCHOR))
    check("the whole trace has none", not critical._has_end({"defined_by": "whole"}, NO_ANCHOR))
    check("an end anchor that matched",
          critical._has_end({"end_anchor": {"glob": "X", "matches": 1}}, "X"))
    check("an end anchor that matched nothing",
          not critical._has_end({"end_anchor": {"glob": "X", "matches": 0}}, "X"))
    check("no end anchor", not critical._has_end({"end_anchor": None}, NO_ANCHOR))


def _path(**over) -> dict:
    cp = {"root": {"thread": "app", "main": True, "by": "main_thread"},
          "window_ms": 200.0, "ms": 160.0, "before_ms": 40.0, "app_ms": 150.0, "outside_ms": 10.0,
          "by_thread": [
              {"thread": "app", "app": True, "main": True, "ms": 120.0, "on_cpu": 100.0,
               "waiting_for_cpu": 20.0, "in_kernel": 0.0, "sleeping": 0.0, "other": 0.0},
              {"thread": "Loader", "app": True, "main": False, "ms": 30.0, "on_cpu": 30.0,
               "waiting_for_cpu": 0.0, "in_kernel": 0.0, "sleeping": 0.0, "other": 0.0},
              {"process": "system_server", "app": False, "ms": 10.0, "on_cpu": 10.0,
               "waiting_for_cpu": 0.0, "in_kernel": 0.0, "sleeping": 0.0, "other": 0.0},
          ],
          "segments": [
              {"at_ms": 50.0, "ms": 10.0, "process": "system_server", "app": False,
               "thread": "binder:#_3", "states": {"on_cpu": 10.0}, "slice": "getInfo",
               "waiting_in": "binder transaction"},
              {"at_ms": 90.0, "ms": 30.0, "thread": "Loader", "app": True, "main": False,
               "states": {"on_cpu": 30.0}, "slice": "load", "waiting_in": None},
          ]}
    cp.update(over)
    return cp


def _report(cp: dict | None) -> dict:
    return {"window": {"duration_ms": 200.0, "critical_path": cp}}


def test_a_set_counts_a_thread_a_repeat_did_not_cross_as_zero() -> None:
    second = _path()
    second["by_thread"] = second["by_thread"][:1] + second["by_thread"][2:]
    second["segments"] = second["segments"][:1]
    merged = critical.merge([_report(_path()), _report(second), _report(_path())])
    loader = next(r for r in merged["by_thread"] if r.get("thread") == "Loader")
    check("Loader's median is of three repeats, one of them zero",
          (loader["ms"], loader["runs"]) == (30.0, "2/3"), loader)
    check("the set's numbers are medians", (merged["ms"], merged["before_ms"]) == (160.0, 40.0), merged)
    check("a segment two repeats had keeps 2/3",
          [(s["thread"], s["runs"]) for s in merged["segments"]]
          == [("binder:#_3", "3/3"), ("Loader", "2/3")], merged["segments"])
    check("a repeat without a path is not counted", critical.merge([_report(None)]) is None)


def test_another_process_is_one_segment_whichever_binder_thread_answered() -> None:
    other = _path()
    other["segments"][0] = {**other["segments"][0], "thread": "binder:#_1B"}
    merged = critical.merge([_report(_path()), _report(other), _report(_path())])
    binder = [s for s in merged["segments"] if s.get("process") == "system_server"]
    check("one segment for system_server's answer, three of three",
          len(binder) == 1 and binder[0]["runs"] == "3/3", binder)
    check("named by the thread most repeats answered on", binder[0]["thread"] == "binder:#_3", binder)


def test_the_line_says_the_root_its_states_the_rest_and_the_start_before_it() -> None:
    lines = critical.lines(_path())
    check("one line for the path, one per segment", len(lines) == 3, lines)
    check("the path's line", lines[0] == (
        "Critical path to the window's end, from the main thread: **160 of 200 ms**, 10 ms of "
        "it in other processes — the main thread 120 ms (on a CPU 100.0 · waiting for a CPU "
        "20.0) · `Loader` 30 ms · system_server 10 ms; the first 40 ms are before the main "
        "thread began"), lines[0])
    check("a segment in another process names its thread there",
          lines[1].startswith("Waited on: **10.0 ms** on `binder:#_3` of system_server"), lines[1])
    check("a segment with no slice of the main thread open is a wait at its queue",
          lines[2].endswith("while the main thread waited at its message queue"), lines[2])


def test_the_page_leaves_out_what_most_repeats_did_not_have_and_the_view_lists_it() -> None:
    cp = _path()
    cp["segments"][1]["runs"] = "1/3"
    cp["segments"][0]["runs"] = "3/3"
    page = critical.lines(cp)
    check("the page: only the segment most repeats had",
          len(page) == 2 and "(3/3 runs)" in page[1], page)
    view = critical.lines(cp, shown=None, lead="- ")
    check("the view: every segment, as a list", [x[:2] for x in view[1:]] == ["- ", "- "], view)
    check("the view: every thread with its states",
          "`Loader` 30 ms (on a CPU 30.0)" in view[0], view[0])


def test_small_numbers_and_an_empty_path_say_nothing() -> None:
    check("no path, no line", critical.lines(None) == [] and critical.lines({}) == [])
    small = _path(outside_ms=0.4, before_ms=0.0)
    line = critical.lines(small)[0]
    check("under a millisecond in other processes is not said", "other processes" not in line, line)
    check("nothing before the root is not said", "before" not in line, line)
    states = copy.deepcopy(small)
    states["by_thread"][0]["sleeping"] = 0.01
    check("a state that rounds to nothing is not listed",
          "asleep" not in critical.lines(states)[0], critical.lines(states)[0])


def _timer(tmp_path: Path, flags: int | None = None, *, binder: bool = True) -> dict:
    """`fixture.critical_timer`'s path, walked back from `Screen.firstFrame`."""
    path = tmp_path / "timer.perfetto-trace"
    path.write_bytes(fixture.critical_timer(flags, binder=binder))
    return analyze_trace(path, Config(CONFIG))["window"]["critical_path"]


def _who(cp: dict) -> list[tuple]:
    return [(r.get("thread") or r.get("process"), r["ms"], r["sleeping"]) for r in cp["by_thread"]]


def test_a_timer_that_came_due_while_another_process_ran_is_the_sleepers_own_sleep(
        tmp_path: Path) -> None:
    """#1280: a 300 ms `Thread.sleep` on the main thread, its wakeup recorded
    as the launcher's thread's, which the timer's interrupt found on the CPU.
    Nothing ties the launcher to the sleeper: the sleep is the main thread's,
    asleep, woken by no thread, and the launcher gets none of the path."""
    cp = _timer(tmp_path)
    check("the window is the path", (cp["window_ms"], cp["ms"]) == (340.0, 340.0), cp)
    check("the main thread's sleep is its own, and system_server's answer is followed",
          _who(cp) == [(fixture.APP_NAME, 332.2, 299.0), ("system_server", 7.8, 0.0)], cp)
    check("no stretch in the launcher",
          [(s.get("process"), s["ms"]) for s in cp["segments"]] == [("system_server", 7.8)],
          cp["segments"])


def test_a_wakeup_the_kernel_says_came_from_an_interrupt_is_not_followed(tmp_path: Path) -> None:
    """Where the recording keeps the wakeup's `irq_context`, as Android 14 and
    later do, an interrupt's wakeup is the sleeper's by the stdlib's own rule."""
    cp = _timer(tmp_path, fixture.HARDIRQ)
    check("the same path", _who(cp) == [(fixture.APP_NAME, 332.2, 299.0), ("system_server", 7.8, 0.0)],
          cp)


def test_a_wakeup_the_kernel_says_came_from_a_thread_is_followed_on_any_cpu(tmp_path: Path) -> None:
    """The same wakeup, recorded with `irq_context` 0: the kernel says the
    launcher's thread woke the main thread itself, and the path follows it,
    though it came on the CPU the sleeper left."""
    cp = _timer(tmp_path, 0)
    processes = {r.get("process") for r in cp["by_thread"]}
    check("the launcher is on the path", "com.example.launcher" in processes, cp["by_thread"])
    launcher = next(r for r in cp["by_thread"] if r.get("process") == "com.example.launcher")
    check("for the time its thread ran", launcher["ms"] >= 290, launcher)


def test_a_binder_answer_on_the_cpu_the_caller_left_is_followed(tmp_path: Path) -> None:
    """system_server's binder thread answers on the CPU the main thread left,
    where an interrupt's wakeup would come from as well: the binder driver's
    record of the call ties the two, and the answer is followed. Without it,
    the wait for the answer reads as the main thread's own."""
    cp = _timer(tmp_path)
    check("the answer is followed", ("system_server", 7.8, 0.0) in _who(cp), cp["by_thread"])
    blind = _timer(tmp_path, binder=False)
    check("with nothing to tie them, the wait is the main thread's",
          _who(blind) == [(fixture.APP_NAME, 340.0, 306.8)], blind["by_thread"])
