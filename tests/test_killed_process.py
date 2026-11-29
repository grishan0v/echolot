#!/usr/bin/env python3
"""What a thread that died left open (#1071).

A process killed in the middle of a frame — `Process.killProcess` behind a
restart button, or DuckDuckGo's Fire button — leaves the frame open, and
records nothing after it on the thread to end it by. Read as running to the
end of the trace, it was a frame of 14 s, `anr_risk`'s row, and a window
twice as long as the process lived. The rule of #1040 and #1043, an open
interval ends where its thread's own record shows it ended, reads the
thread's death there too: the state it died into, or failing that the end
trace_processor gives the thread or its process. The doctor checks pin
`fixture.killed`; here each way the death is known, the thread that exits
alone, and what it leaves alone.
"""

from __future__ import annotations

import copy
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from tests.support import check  # noqa: E402

from echolot import fixture  # noqa: E402
from echolot import report as report_mod  # noqa: E402
from echolot.analyze import _resolve_process, _setup_context, analyze_trace  # noqa: E402
from echolot.config import Config  # noqa: E402
from echolot.render import window_view  # noqa: E402
from echolot.tp import TraceSession  # noqa: E402

APP = fixture.APP_NAME
# No anchors: the window is the process's slices, from the first frame at
# 15800 to where the last of them ends.
CONFIG = {"project": {"package": APP, "process": APP}, "scenario": {"name": "killed"}}
NS = 1_000_000


def _write(path: Path, **kwargs) -> Path:
    path.write_bytes(fixture.killed(**kwargs))
    return path


def _read(path: Path, sql: str) -> list[dict]:
    """`sql` over the trace once the window's tables are made."""
    with TraceSession(path) as tp:
        upid = _resolve_process(tp, APP, str(path))[0]["upid"]
        _setup_context(tp, Config(CONFIG), upid)
        return [dict(r) for r in tp.query(sql)]


def _open_ones(path: Path) -> dict[str, tuple[float, int]]:
    """The slices the process left open, as `_slice_win` reads them: name →
    (ms, unfinished)."""
    rows = _read(path, """
        SELECT s.name, s.dur, s.unfinished FROM _slice_win s
        JOIN slice x ON x.id = s.slice_id WHERE x.dur < 0""")
    return {r["name"]: (round(r["dur"] / NS, 2), r["unfinished"]) for r in rows}


def test_a_frame_the_process_was_killed_inside_ends_where_its_thread_died(
        tmp_path: Path) -> None:
    path = _write(tmp_path / "t.perfetto-trace")
    check("the frame ends at 16000, where the main thread went zombie, and RenderThread's "
          "`DrawFrames` at 16001, where it died; none of them `unfinished`",
          _open_ones(path) == {"Choreographer#doFrame 1012": (10.0, 0), "animation": (9.5, 0),
                               "DrawFrames 2000": (5.5, 0)}, _open_ones(path))
    died = _read(path, "SELECT died FROM _lost_end ORDER BY ts")
    check("each held in _lost_end as died with the process",
          [r["died"] for r in died] == ["process"] * 3, died)
    window = _read(path, "SELECT ts_end - ts_start AS dur FROM _window")
    check("the window ends with the last of them: 201 ms, not 14.2 s",
          window[0]["dur"] == 201 * NS, window)


def test_without_the_scheduler_the_kernel_freeing_the_thread_ends_it(tmp_path: Path) -> None:
    """A trace without the app's switches has no state the thread died into;
    the kernel freeing it is the end trace_processor gives the thread, and
    the main thread's is the process's."""
    path = _write(tmp_path / "t.perfetto-trace", scheduler=False)
    check("the frame ends at 16020, where the main thread was freed, `DrawFrames` at 16010",
          _open_ones(path) == {"Choreographer#doFrame 1012": (30.0, 0), "animation": (29.5, 0),
                               "DrawFrames 2000": (14.5, 0)}, _open_ones(path))


def test_a_thread_that_exits_alone_ends_its_slice_and_the_process_goes_on(
        tmp_path: Path) -> None:
    path = _write(tmp_path / "t.perfetto-trace", whole=False)
    check("RenderThread's `DrawFrames` ends where it died; every frame closed itself",
          _open_ones(path) == {"DrawFrames 2000": (5.5, 0)}, _open_ones(path))
    got = analyze_trace(path, Config(CONFIG))
    check("the window runs on with the main thread's frames, to 16106",
          got["window"]["duration_ms"] == 306.0, got["window"]["duration_ms"])
    check("the window says a thread died, not the process",
          got["window"]["lost_ends"] == {"slices": 0, "names": [], "states": 0, "died": 1,
                                         "died_names": ["DrawFrames 2000"],
                                         "died_with": "thread"}, got["window"]["lost_ends"])
    said = [x for x in report_mod.to_markdown(got).splitlines() if "still open" in x]
    check("and the line says so, of one slice",
          said == ["> A thread of the app exited with 1 slice (`DrawFrames 2000`) still open "
                   "inside the window: it is read as ending where its thread died, rather than "
                   "as running to the end of the window, and is no occurrence for "
                   "`main_thread_outlier`."], said)


def test_a_set_says_the_process_died_only_where_every_repeat_does(tmp_path: Path) -> None:
    killed = analyze_trace(_write(tmp_path / "k.perfetto-trace"), Config(CONFIG))
    exited = analyze_trace(_write(tmp_path / "e.perfetto-trace", whole=False), Config(CONFIG))
    merged = report_mod.aggregate([killed, exited, copy.deepcopy(killed)])["window"]["lost_ends"]
    check("the most any repeat had, every name, and a thread rather than the process",
          (merged["died"], merged["died_names"], merged["died_with"], merged["runs"])
          == (3, ["Choreographer#doFrame #", "DrawFrames 2000", "animation"], "thread", "3/3"),
          merged)
    alive = copy.deepcopy(killed)
    del alive["window"]["lost_ends"]
    once = report_mod.aggregate([alive, killed, copy.deepcopy(alive)])
    lines = [x for x in report_mod.to_markdown(once).splitlines() if "died with" in x]
    check("killed in one recording of three: said once, with the count",
          len(lines) == 1 and ", in 1 of 3 recordings:" in lines[0], lines)
    check("and in the window view", "The process died with 3 slices" in window_view(once),
          window_view(once))


def test_the_rule_of_the_next_frame_comes_first(tmp_path: Path) -> None:
    """A frame whose end was lost, with the next frame inside it, ends where
    that one begins even when its thread dies later: the thread's own record
    ends it before its death does."""
    builder = fixture.TraceProtoBuilder()
    fixture.process_tree(builder, [(fixture.APP_PID, APP, fixture.KILLED_THREADS),
                                   (fixture.OTHER_PID, fixture.OTHER_NAME,
                                    fixture.OTHER_THREADS)])
    seq = iter(range(10**6))
    pid, main = fixture.APP_PID, fixture.KILLED_THREADS[fixture.TID_MAIN]
    lines = [(100, f"B|{pid}|Choreographer#doFrame 1\n"),
             (116, f"B|{pid}|Choreographer#doFrame 2\n"), (120, f"E|{pid}\n")]
    by_cpu = {
        0: [(fixture.ms(t), next(seq), "print", pid, buf) for t, buf in lines]
        + [(fixture.ms(100), next(seq), "sched", "swapper/0", 0, fixture.R, main, pid),
           (fixture.ms(130), next(seq), "sched", main, pid, fixture.ZOMBIE, "swapper/0", 0),
           (fixture.ms(140), next(seq), "free", pid, main)],
        2: [(fixture.ms(150), next(seq), "sched", "swapper/2", 0, fixture.R, "m.other.app",
             fixture.OTHER_PID),
            (fixture.ms(1000), next(seq), "sched", "m.other.app", fixture.OTHER_PID, fixture.S,
             "swapper/2", 0)],
    }
    fixture.ftrace(builder, by_cpu)
    path = tmp_path / "t.perfetto-trace"
    path.write_bytes(builder.serialize())
    rows = _read(path, "SELECT end_ts - ts AS dur, died FROM _lost_end")
    check("the first frame ends at 116, where the second began, and is no death",
          rows == [{"dur": 16 * NS, "died": None}], rows)


def test_the_same_trace_gives_the_same_bytes(tmp_path: Path) -> None:
    path = _write(tmp_path / "t.perfetto-trace")
    first = analyze_trace(path, Config(CONFIG))
    second = analyze_trace(path, Config(CONFIG))
    for r in (first, second):
        r.pop("generated_at", None)
    check("the window and the rows are the same",
          json.dumps([first["window"], first["detectors"]], sort_keys=True, default=str)
          == json.dumps([second["window"], second["detectors"]], sort_keys=True, default=str))
