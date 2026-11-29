#!/usr/bin/env python3
"""What the thread that answered a binder call did with the time (#1023).

`binder_txn` said who answered the thread's calls, and with what share, and
not what the answering thread did meanwhile. On list scrolls system_server
slept on its own lock for 15-65% of the main thread's binder time: the call
landed while it was busy, and the app's fix is another one, or none. Each
reply is now split by the answering thread's states and the innermost slice
it had open, with `android.binder_breakdown`'s reasons, for the app's own
transactions only. And with the `aidl` category in the recording, who
answered is the process, with its methods inside its share: counted by
process and method together, the process that answered most was spread over
its methods. The doctor checks say the same on the same scene; this is the
pytest side.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from echolot import fixture, selftest  # noqa: E402
from echolot import render as render_mod  # noqa: E402
from echolot.analyze import analyze_trace  # noqa: E402
from echolot.config import Config  # noqa: E402
from echolot.tp import TraceSession  # noqa: E402
from tests.support import check  # noqa: E402

ANSWERED = selftest.BINDER_ANSWERED


def _trace(tmp_path: Path, aidl: bool = True) -> Path:
    path = tmp_path / f"answer-{aidl}.perfetto-trace"
    path.write_bytes(fixture.binder_answer(aidl=aidl))
    return path


def _rows(report: dict) -> dict[str, dict]:
    det = next(d for d in report["detectors"] if d["id"] == "binder_txn")
    check("binder_txn ran", det["error"] is None, det["error"])
    return {r["location"]: r for r in det["rows"]}


def test_the_answering_thread_s_time_follows_who_answered(tmp_path: Path) -> None:
    """system_server's thread runs 22.5 ms of the row's 50, sleeps 15 inside
    ART's two lock slices, 8 inside a call of its own to keystore2, and
    waits 3.5 for a CPU."""
    main = _rows(analyze_trace(_trace(tmp_path), Config(selftest.BINDER_ANSWER)))["com.example.app"]
    check("the shares after the callees", main["detail"] == (
        "main thread · to system_server IActivityManager.getContentProvider 100% · " + ANSWERED),
        main["detail"])
    check("the numbers are the slices' as before",
          (main["count"], main["total_ms"], main["max_ms"], main["phase"])
          == (1, 50.0, 50.0, "activity 100%"), main)


def test_the_shares_are_the_module_s(tmp_path: Path) -> None:
    """The module splits every transaction of the trace; the detector only
    the app's, and says the same of them. Its three locks are one here."""
    trace = _trace(tmp_path)
    with TraceSession(trace) as tp:
        tp.exec_script("INCLUDE PERFETTO MODULE android.binder_breakdown;")
        module = tp.query(
            "SELECT b.reason, SUM(b.dur) AS ns FROM android_binder_server_breakdown b "
            "JOIN android_binder_txns t USING (binder_txn_id) "
            f"WHERE t.client_tid = {fixture.TID_MAIN} GROUP BY b.reason")
    words = {"Running": "running", "R": "waiting for a CPU",
             "monitor_contention": "waiting on its own lock", "binder": "in another call"}
    said = ", ".join(f"{words[r['reason']]} {round(r['ns'] / 5e5)}%"
                     for r in sorted(module, key=lambda r: list(words).index(r["reason"])))
    check("the module's reasons and shares", f"answered: {said}" == ANSWERED, module)


def test_a_thread_without_state_is_unknown_and_none_at_all_says_nothing(
        tmp_path: Path, marker_report) -> None:
    pool = _rows(analyze_trace(_trace(tmp_path), Config(selftest.BINDER_ANSWER)))["OkHttp Dispatch"]
    check("no state of the thread until halfway through its reply",
          pool["detail"] == "background · to system_server 100% · answered: running 49%, unknown 49%",
          pool["detail"])
    # On the fixture no thread of system_server or keystore2 has a state.
    row = selftest.only_row(marker_report, "binder_txn")
    check("a row with nothing known says nothing of it", "answered" not in row["detail"], row["detail"])


def test_a_trace_twice_is_the_same_evidence(tmp_path: Path) -> None:
    trace = _trace(tmp_path)
    cfg = Config(selftest.BINDER_ANSWER)
    one, two = (json.dumps(_rows(analyze_trace(trace, cfg)), sort_keys=True) for _ in range(2))
    check("the same bytes", one == two, (one, two))


def test_a_view_that_cuts_the_evidence_keeps_the_shares(tmp_path: Path) -> None:
    view = render_mod.detector_view(
        analyze_trace(_trace(tmp_path), Config(selftest.BINDER_ANSWER)), "binder_txn")
    line = next(ln for ln in view.splitlines() if ln.startswith("| com.example.app"))
    check("who answered gives way", f"… · {ANSWERED} |" in line, line)


# --- who answered: the process, and its methods inside its share ------------------------


def test_a_process_s_methods_go_inside_its_share(tmp_path: Path) -> None:
    """With the `aidl` category a call names its method, and counted by
    process and method together the process that answered most of the time
    was spread over its methods and fell behind one asked for a single one.
    SyncWorker asks system_server for three methods and once for none, and
    keystore2 once."""
    sync = _rows(analyze_trace(_trace(tmp_path), Config(selftest.BINDER_ANSWER)))["SyncWorker"]
    check("the process's share first, its two longest methods inside, and how many more",
          sync["detail"] == "background · to system_server 80% (IWindowSession.relayout 48%, "
                            "IActivityManager.attachApplication 16%, 1 more), keystore2 20%",
          sync["detail"])
    check("no state of the answering threads, nothing said of them",
          "answered" not in sync["detail"], sync["detail"])


def test_without_the_category_the_same_shares_name_the_processes_alone(tmp_path: Path) -> None:
    rows = _rows(analyze_trace(_trace(tmp_path, aidl=False), Config(selftest.BINDER_ANSWER)))
    check("the processes, by the same shares",
          rows["SyncWorker"]["detail"] == "background · to system_server 80%, keystore2 20%",
          rows["SyncWorker"]["detail"])
    check("and what the answering thread did is read the same without the method's slice",
          rows["com.example.app"]["detail"] == "main thread · to system_server 100% · " + ANSWERED,
          rows["com.example.app"]["detail"])


def test_one_method_alone_follows_its_process(marker_report) -> None:
    row = selftest.only_row(marker_report, "binder_txn")
    check("as before", row["detail"] == "main thread · to system_server "
                                       "IPackageManager.getPackageInfo 89%, keystore2 11%",
          row["detail"])
