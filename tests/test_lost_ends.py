#!/usr/bin/env python3
"""What trace_processor left open though the thread went on (#1040, #1043).

`dur = -1` is either a thread still in something when the recording stopped,
or an end the trace lost. Read as the first, a pool thread's lost switch onto
a CPU was 39 s runnable, and a frame whose end was lost among the Perfetto
SDK's slices was a frame of 13 s with every later frame inside it. The rule:
an open interval runs to the end of the window only when nothing its thread
recorded after it shows it had ended. A thread's next state ends an open
state; a later slice of its own name family nested in it ends an open slice.
The doctor checks pin `fixture.lost_ends`; here each part of the rule, and
what it leaves alone, gets a trace of its own.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from tests.support import check  # noqa: E402

from echolot import fixture  # noqa: E402
from echolot import report as report_mod  # noqa: E402
from echolot.analyze import _resolve_process, _setup_context, analyze_trace  # noqa: E402
from echolot.config import Config  # noqa: E402
from echolot.tp import TraceSession  # noqa: E402

PID = 7500
APP = "com.example.app"
POOL, STUCK = 7501, 7502
THREADS = {PID: APP, POOL: "Prefetcher", STUCK: "StuckForever"}
# No anchors: the window is the process's slices, 100 to the end of the last.
CONFIG = {"project": {"package": APP, "process": APP}, "scenario": {"name": "lost"}}
NS = 1_000_000


def _frames(lost: int | None, count: int = 10) -> list[tuple[float, str]]:
    """Frames every 16 ms from 100, 4 ms each with a 3 ms `traversal`; the
    one numbered `lost` has no end."""
    out = []
    for i in range(count):
        at = 100 + 16 * i
        out += [(at, f"B|{PID}|Choreographer#doFrame {500 + i}\n"),
                (at + 0.5, f"B|{PID}|traversal\n"), (at + 3.5, f"E|{PID}\n")]
        if i != lost:
            out.append((at + 4, f"E|{PID}\n"))
    return out


def _trace(path: Path, main: list[tuple[float, str]], *, switch_lost: bool = True,
           stuck: list[tuple[float, str]] = ()) -> Path:
    """The main thread's atrace lines, a pool thread woken at 150 whose
    switch onto a CPU is lost when `switch_lost` (else it runs 150..152), and
    a thread of lines of its own."""
    builder = fixture.TraceProtoBuilder()
    fixture.process_tree(builder, [(PID, APP, THREADS)])
    seq = iter(range(10**6))
    by_cpu: dict[int, list] = {
        0: [(fixture.ms(t), next(seq), "print", PID, buf) for t, buf in main],
        1: [(fixture.ms(150), next(seq), "waking", 0, POOL, "Prefetcher", 1)],
        2: [(fixture.ms(t), next(seq), "print", STUCK, buf) for t, buf in stuck],
    }
    if not switch_lost:
        by_cpu[1].append((fixture.ms(150), next(seq), "sched", "swapper/1", 0, fixture.R,
                          "Prefetcher", POOL))
    by_cpu[1] += [
        (fixture.ms(152), next(seq), "sched", "Prefetcher", POOL, fixture.S, "swapper/1", 0),
        (fixture.ms(200), next(seq), "sched", "swapper/1", 0, fixture.R, "Prefetcher", POOL),
        (fixture.ms(201), next(seq), "sched", "Prefetcher", POOL, fixture.S, "swapper/1", 0),
    ]
    fixture.ftrace(builder, by_cpu)
    path.write_bytes(builder.serialize())
    return path


def _read(path: Path, sql: str) -> list[dict]:
    """`sql` over the trace once the window's tables are made."""
    with TraceSession(path) as tp:
        upid = _resolve_process(tp, APP, str(path))[0]["upid"]
        _setup_context(tp, Config(CONFIG), upid)
        return [dict(r) for r in tp.query(sql)]


def test_a_state_the_thread_left_ends_where_its_next_state_begins(tmp_path: Path) -> None:
    path = _trace(tmp_path / "t.perfetto-trace", _frames(None))
    states = _read(path, f"""
        SELECT t.state, t.ts, t.dur FROM _tstate_win t WHERE t.tid = {POOL} ORDER BY t.ts""")
    check("the wait for a CPU whose end trace_processor never saw is 2 ms, to the sleep at 152",
          [(s["state"], round(s["dur"] / NS, 2)) for s in states][:2] == [("R", 2.0), ("S", 48.0)],
          states)


def test_the_last_state_still_runs_to_the_end_of_the_window(tmp_path: Path) -> None:
    path = _trace(tmp_path / "t.perfetto-trace", _frames(None))
    states = _read(path, f"""
        SELECT t.state, t.dur, (SELECT ts_end FROM _window) - t.ts AS left
        FROM _tstate_win t WHERE t.tid = {POOL} ORDER BY t.ts DESC LIMIT 1""")
    check("the sleep at 201 has nothing after it, and runs on to the window's end",
          states[0]["state"] == "S" and states[0]["dur"] == states[0]["left"] > 0, states)
    ended = _read(path, "SELECT COUNT(*) AS n FROM _state_end")
    check("only the state a later one follows is in _state_end", ended[0]["n"] == 1, ended)


def test_a_state_trace_processor_closed_is_left_as_it_is(tmp_path: Path) -> None:
    path = _trace(tmp_path / "t.perfetto-trace", _frames(None), switch_lost=False)
    states = _read(path, f"""
        SELECT t.state, t.dur FROM _tstate_win t WHERE t.tid = {POOL} ORDER BY t.ts""")
    check("woken and put on a CPU at once: no wait at all, 2 ms running",
          [(s["state"], round(s["dur"] / NS, 2)) for s in states][:2] == [("Running", 2.0),
                                                                         ("S", 48.0)], states)


def test_a_frame_whose_end_was_lost_ends_where_the_next_frame_begins(tmp_path: Path) -> None:
    path = _trace(tmp_path / "t.perfetto-trace", _frames(3))
    rows = _read(path, """
        SELECT s.name, s.ts, s.dur, s.depth, s.unfinished, c.ns
        FROM _slice_win s LEFT JOIN _child_sum c ON c.parent_id = s.slice_id
        WHERE s.name GLOB 'Choreographer*' ORDER BY s.ts""")
    lost = rows[3]
    check("the fourth frame, at 148, ends at 164, where the fifth begins inside it",
          (lost["name"], round(lost["dur"] / NS, 2)) == ("Choreographer#doFrame 503", 16.0), lost)
    check("a bound, not a frame still running when the window closed: not `unfinished`",
          lost["unfinished"] == 0, lost)
    check("its children are what began before that: its own traversal, 3 ms",
          lost["ns"] == 3 * NS, lost)
    check("every frame after it is at depth 0 again, as a message of its own",
          [r["depth"] for r in rows[4:]] == [0] * 6, [(r["name"], r["depth"]) for r in rows])
    deeper = _read(path, "SELECT DISTINCT depth FROM _slice_win WHERE name = 'traversal'")
    check("and every traversal at depth 1", [r["depth"] for r in deeper] == [1], deeper)


def test_a_slice_still_open_at_the_end_runs_to_it(tmp_path: Path) -> None:
    stuck = [(300, f"B|{PID}|Lock contention on a monitor lock (owner tid: 4444)\n"),
             (301, f"B|{PID}|wait\n"), (302, f"E|{PID}\n")]
    path = _trace(tmp_path / "t.perfetto-trace", _frames(None), stuck=stuck)
    rows = _read(path, f"""
        SELECT s.dur, s.unfinished, (SELECT ts_end FROM _window) - s.ts AS left
        FROM _slice_win s WHERE s.tid = {STUCK} AND s.depth = 0""")
    check("nothing of its own name inside it: still waiting when the recording stopped, "
          "to the end of the window, and `unfinished`",
          rows and rows[0]["dur"] == rows[0]["left"] and rows[0]["unfinished"] == 1, rows)
    check("and nothing in _lost_end", _read(path, "SELECT * FROM _lost_end") == [], "")


def test_a_slice_that_called_itself_and_never_returned_ends_where_it_called_itself(
        tmp_path: Path) -> None:
    """The rule's cost, written down: an open slice with one of its own name
    closed inside it reads as a lost end. A recursion still in its outer call
    when the recording stopped is rarer by far than a lost end."""
    stuck = [(300, f"B|{PID}|inflate\n"), (305, f"B|{PID}|inflate\n"), (306, f"E|{PID}\n")]
    path = _trace(tmp_path / "t.perfetto-trace", _frames(None), stuck=stuck)
    rows = _read(path, f"SELECT dur, depth FROM _slice_win WHERE tid = {STUCK} ORDER BY ts")
    check("read as 5 ms, to the inner call, and the inner call as one of its own",
          [(round(r["dur"] / NS, 2), r["depth"]) for r in rows] == [(5.0, 0), (1.0, 0)], rows)


def test_a_report_says_what_was_lost_and_nothing_when_nothing_was(tmp_path: Path) -> None:
    lost = analyze_trace(_trace(tmp_path / "lost.perfetto-trace", _frames(3)), Config(CONFIG))
    check("one slice and one state lost inside the window",
          lost["window"].get("lost_ends") == {"slices": 1, "names": ["Choreographer#doFrame #"],
                                              "states": 1}, lost["window"].get("lost_ends"))
    said = [x for x in report_mod.to_markdown(lost).splitlines() if "lost the end" in x]
    check("one line, with no count of recordings for one", len(said) == 1
          and "recordings" not in said[0], said)
    clean = analyze_trace(_trace(tmp_path / "clean.perfetto-trace", _frames(None),
                                 switch_lost=False), Config(CONFIG))
    check("a trace with nothing lost has no `lost_ends`", "lost_ends" not in clean["window"],
          clean["window"].get("lost_ends"))
    check("and no line", not any("lost the end" in x
                                 for x in report_mod.to_markdown(clean).splitlines()), "")


def test_the_same_trace_gives_the_same_bytes(tmp_path: Path) -> None:
    path = _trace(tmp_path / "t.perfetto-trace", _frames(3))
    first = analyze_trace(path, Config(CONFIG))
    second = analyze_trace(path, Config(CONFIG))
    for r in (first, second):
        r.pop("generated_at", None)
    check("the window and the rows are the same",
          json.dumps([first["window"], first["detectors"]], sort_keys=True, default=str)
          == json.dumps([second["window"], second["detectors"]], sort_keys=True, default=str))
