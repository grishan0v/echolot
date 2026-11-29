#!/usr/bin/env python3
"""A thread's name the kernel cut folds as the name whole (#1077).

Linux keeps fifteen bytes of a thread's name, and a number in it is as wide
as the runtime made it. A process with a four-digit pid has a binder thread
`HwBinder:1234_1`, folded `HwBinder:#_#`; the same thread under a five-digit
pid is `HwBinder:12345_`, and was folded `HwBinder:#_`. The twelfth pool's
worker is `pool-12-thread-` where the ninth's is `pool-9-thread-1`. One
build against itself, started on two days, read as rows gone and rows new.

What is pinned here: which cut names the folds write whole and which they
leave as they are (`names`), and that the same threads under a four- and a
five-digit pid are one row each, steady in `compare`, the same bytes twice.
The doctor check of the same claim runs the scene `fixture.cut_names` draws.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from tests.support import check  # noqa: E402

from echolot import fixture  # noqa: E402
from echolot import names as names_mod  # noqa: E402
from echolot import report as report_mod  # noqa: E402
from echolot.analyze import analyze_trace  # noqa: E402
from echolot.config import Config  # noqa: E402
from echolot.selftest import FIXTURE_CONFIG  # noqa: E402
from tests.test_compare import compare  # noqa: E402

FOLDS = (names_mod.runtime_name, names_mod.across_builds, names_mod.slice_across_builds)

# A cut name, and what the name whole folds to.
CUT = {
    "HwBinder:12345_": "HwBinder:#_#",     # a five-digit pid
    "HwBinder:123456": "HwBinder:#_#",     # a six-digit one, cut before the `_`
    "binder:1234567_": "binder:#_#",
    "Binder:12345678": "Binder:#_#",
    "pool-12-thread-": "pool-#-thread-#",  # a two-digit pool
    "pool-123-thread": "pool-#-thread-#",
    "pool-1234-threa": "pool-#-thread-#",
    "pool-12345-thre": "pool-#-thread-#",
    "lottie-1-thread": "lottie-#-thread-#",
    "FlowExecutor-2-": "FlowExecutor-#-#",
}


def test_a_cut_name_folds_as_the_name_whole() -> None:
    for fold in FOLDS:
        got = {raw: fold(raw) for raw in CUT}
        check(f"{fold.__name__}: each cut name as its name whole", got == CUT, got)
    whole = {"HwBinder:1234_1": "HwBinder:#_#", "pool-3-thread-1": "pool-#-thread-#",
             "pool-12-thread-1": "pool-#-thread-#"}
    got = {raw: names_mod.runtime_name(raw) for raw in whole}
    check("and the name whole folds there as it did", got == whole, got)


def test_only_a_name_the_kernel_could_have_cut() -> None:
    fold = names_mod.runtime_name
    check("fourteen bytes is a whole name, folded as before",
          (fold("pool-1-thread-"), fold("HwBinder:123_"))
          == ("pool-#-thread-", "HwBinder:#_"))
    check("so is a slice's name of sixteen",
          fold("pool-12-thread-x") == "pool-#-thread-x", fold("pool-12-thread-x"))
    check("a multibyte character counts as its bytes: fifteen characters, more bytes",
          fold("pöol-12-thread-") == "pöol-#-thread-", fold("pöol-12-thread-"))
    left = ["DefaultDispatch", "OkHttp Dispatch", "perfetto_hprof_", "qseecom-unload-",
            "f2fs_discard-25", "androidx.work-1", "bgExecutor #0 ("]
    got = {raw: fold(raw) for raw in left}
    check("a name of fifteen bytes in no shape of a cut number keeps its fold",
          got == {"DefaultDispatch": "DefaultDispatch", "OkHttp Dispatch": "OkHttp Dispatch",
                  "perfetto_hprof_": "perfetto_hprof_", "qseecom-unload-": "qseecom-unload-",
                  "f2fs_discard-25": "f2fs_discard-#", "androidx.work-1": "androidx.work-#",
                  "bgExecutor #0 (": "bgExecutor # ("}, got)
    check("the project's own markers keep theirs",
          fold("AGENTTMP_ab-12-", keep="AGENTTMP_") == "AGENTTMP_ab-12-"
          and fold("pool-12-thread-", names={"pool-12-thread-"}) == "pool-12-thread-")


def test_a_folded_name_folds_to_the_same() -> None:
    for fold in (names_mod.across_builds, names_mod.slice_across_builds):
        for raw in CUT:
            check(f"{fold.__name__}: {raw!r} folded first folds to the same",
                  fold(names_mod.runtime_name(raw)) == fold(raw),
                  (fold(names_mod.runtime_name(raw)), fold(raw)))
    for raw in CUT:
        once = names_mod.runtime_name(raw)
        check(f"runtime_name: {raw!r} folded twice is folded once",
              names_mod.runtime_name(once) == once, once)


def _side(tmp_path: Path, tag: str, pid: int, pool: int) -> dict:
    """Three starts of `fixture.cut_names` under `pid`, merged the way `analyze` merges them."""
    reports = []
    for run in range(3):
        path = tmp_path / f"{tag}-{run}.perfetto-trace"
        path.write_bytes(fixture.cut_names(pid, pool))
        reports.append(analyze_trace(path, Config(FIXTURE_CONFIG)))
    return report_mod.aggregate(reports)


def _threads(merged: dict, detector: str) -> list[tuple]:
    block = next(d for d in merged["detectors"] if d["id"] == detector)
    return sorted((r["location"], r["runs"], r["total_ms"], r["variants"]["location"])
                  for r in block["rows"] if r["location"] != "main")


def test_a_five_digit_pid_is_the_same_row(tmp_path: Path) -> None:
    (four, five), (ninth, twelfth) = fixture.CUT_PIDS, fixture.CUT_POOLS
    check("the scene cuts the five-digit side's names",
          sorted(fixture.cut_threads(five, twelfth).values())
          == ["HwBinder:10234_", "com.example.app", "pool-12-thread-"])
    before = _side(tmp_path, "before", four, ninth)
    after = _side(tmp_path, "after", five, twelfth)
    check("each thread one row a side, under the name whole, the trace's name kept",
          (_threads(before, "uninstrumented_cpu"), _threads(after, "uninstrumented_cpu"))
          == ([("HwBinder:#_#", "3/3", 150.0, ["HwBinder:9871_1"]),
               ("pool-#-thread-#", "3/3", 150.0, ["pool-9-thread-1"])],
              [("HwBinder:#_#", "3/3", 150.0, ["HwBinder:10234_"]),
               ("pool-#-thread-#", "3/3", 150.0, ["pool-12-thread-"])]),
          (_threads(before, "uninstrumented_cpu"), _threads(after, "uninstrumented_cpu")))
    check("runnable_starvation the same",
          [r[:3] for r in _threads(after, "runnable_starvation")]
          == [("HwBinder:#_#", "3/3", 30.0), ("pool-#-thread-#", "3/3", 30.0)],
          _threads(after, "runnable_starvation"))
    cmp = compare(before, after)
    moved = [(r["detector"], r["location"], r["change"], r.get("holds"))
             for r in cmp["rows"] if r["change"] != "steady" or r.get("holds")]
    check("compare: nothing gone, nothing new, nothing that holds", moved == [], moved)
    check("and every thread's row matched by its name",
          {r["matched_by"] for r in cmp["rows"]} == {"exact"}, cmp["rows"])
    check("no name on one side only",
          cmp["names"]["before"] == cmp["names"]["after"] == [], cmp["names"])


def test_the_same_trace_is_the_same_bytes(tmp_path: Path) -> None:
    trace = tmp_path / "cut.perfetto-trace"
    trace.write_bytes(fixture.cut_names(fixture.CUT_PIDS[1], fixture.CUT_POOLS[1]))
    cfg = Config(FIXTURE_CONFIG)
    one, two = (json.dumps(analyze_trace(trace, cfg)["detectors"], sort_keys=True)
                for _ in range(2))
    check("the same bytes", one == two)
