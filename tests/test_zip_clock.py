"""A `.zip` of the system trace and the app's own says when it was recorded (#1383).

Android's `record_recomposition_trace.py` zips the system trace with the trace
the app writes itself (Tracing 2.0, Compose 1.13 and on). trace_processor
reads the two as one trace, both on BOOTTIME, and keeps none of the system
trace's wall clock: `TO_REALTIME(trace_start())` is NULL, the report had no
`recorded_at`, and a set of such recordings was read by file name, the order
#848 found wrong. The members' own heads still carry it.
"""

from __future__ import annotations

import io
import json
import os
import subprocess
import sys
import zipfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from tests.support import check  # noqa: E402
from tests.test_compare import FIXTURE_CONFIG  # noqa: E402

from echolot import fixture  # noqa: E402
from echolot.analyze import no_clock_said  # noqa: E402
from echolot.tp import zip_realtime  # noqa: E402

BOOTTIME, MONOTONIC, REALTIME = 6, 3, 1


def _snapshots(*taken: dict[int, int]) -> bytes:
    """A trace of nothing but clock snapshots, each {clock id: its reading}."""
    builder = fixture.TraceProtoBuilder()
    for clocks in taken:
        snapshot = builder.add_packet().clock_snapshot
        for clock, ns in clocks.items():
            snapshot.clocks.add(clock_id=clock, timestamp=ns)
    return builder.serialize()


def _zip(path: Path, **members: bytes) -> Path:
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as z:
        for name, data in members.items():
            z.writestr(name, data)
    path.write_bytes(out.getvalue())
    return path


def test_a_moment_is_read_off_the_snapshots_as_trace_processor_reads_it(tmp_path: Path) -> None:
    """The latest snapshot at or before the moment, plus the time since; the
    first snapshot's reading before every one (as `TO_REALTIME` gives it on
    a trace read alone, which a probe on v59.1 confirmed)."""
    system = _snapshots({BOOTTIME: 1_000_000_000, REALTIME: 100_000_000_000},
                        {BOOTTIME: 5_000_000_000, REALTIME: 104_000_000_777})
    traces = _zip(tmp_path / "r.zip", in_process=fixture.TraceProtoBuilder().serialize(),
                  system=system)
    for ts, wall in ((0, 100_000_000_000), (1_000_000_000, 100_000_000_000),
                     (2_000_000_000, 101_000_000_000), (5_000_000_000, 104_000_000_777),
                     (6_000_000_000, 105_000_000_777)):
        check(f"at {ts}", zip_realtime(traces, ts) == wall, zip_realtime(traces, ts))


def test_the_trace_clock_is_the_one_the_trace_keeps(tmp_path: Path) -> None:
    traces = _zip(tmp_path / "r.zip", system=_snapshots(
        {BOOTTIME: 9_000_000_000, MONOTONIC: 1_000_000_000, REALTIME: 50_000_000_000}))
    check("on MONOTONIC", zip_realtime(traces, 2_000_000_000, MONOTONIC) == 51_000_000_000)
    check("on BOOTTIME by default", zip_realtime(traces, 9_000_000_000) == 50_000_000_000)


def test_what_says_no_wall_clock_is_none(tmp_path: Path) -> None:
    check("no member with a wall clock", zip_realtime(_zip(
        tmp_path / "a.zip", app=_snapshots({BOOTTIME: 1, 64: 1})), 0) is None)
    check("an empty .zip", zip_realtime(_zip(tmp_path / "b.zip"), 0) is None)
    plain = tmp_path / "plain.perfetto-trace"
    plain.write_bytes(_snapshots({BOOTTIME: 0, REALTIME: 10}))
    check("not a .zip", zip_realtime(plain, 0) is None)
    torn = tmp_path / "torn.zip"
    torn.write_bytes(_zip(tmp_path / "whole.zip", system=plain.read_bytes()).read_bytes()[:40])
    check("a .zip cut short", zip_realtime(torn, 0) is None)
    check("not there", zip_realtime(tmp_path / "missing.zip", 0) is None)


def test_only_a_zip_without_a_clock_is_said(tmp_path: Path) -> None:
    bare = _zip(tmp_path / "bare.zip", system=fixture.build())
    said = no_clock_said(bare, None) or ""
    check("named, and what it costs", said.startswith("bare.zip: no trace inside")
          and "order of its file names" in said, said)
    check("not when it says", no_clock_said(bare, "2026-12-03T11:35:07.261Z") is None)
    plain = tmp_path / "plain.perfetto-trace"
    plain.write_bytes(fixture.build())
    check("nor a plain trace", no_clock_said(plain, None) is None)


def _analyze(tmp_path: Path, out: str, *traces: str) -> tuple[subprocess.CompletedProcess, dict]:
    (tmp_path / "echolot.yml").write_text(FIXTURE_CONFIG, encoding="utf-8")
    done = subprocess.run(
        [sys.executable, "-m", "echolot.main", "analyze", *traces, "-c", "echolot.yml",
         "-o", out], capture_output=True, text=True, cwd=tmp_path,
        env=dict(os.environ, ECHOLOT_NO_RECORD="1"))
    check("analyze runs", done.returncode == 0, done.stderr[-600:])
    return done, json.loads((tmp_path / out / "report.json").read_text())


def test_a_set_of_zips_is_read_in_the_order_it_was_recorded(tmp_path: Path) -> None:
    """Named against the order they were made in: the clock wins over the
    names, as it does for plain traces (#848)."""
    start = 1_796_297_697_261_895_073
    for n, name in enumerate(("recompose-b.zip", "recompose-a.zip")):
        (tmp_path / name).write_bytes(fixture.recomposition_zip(
            fixture.build(realtime_ns=start + n * 60_000_000_000)))
    done, rep = _analyze(tmp_path, "out", "recompose-a.zip", "recompose-b.zip")
    check("b first, as recorded", [Path(t).name for t in rep["traces"]]
          == ["recompose-b.zip", "recompose-a.zip"], rep["traces"])
    check("when each began, beside them", rep.get("recorded_at")
          == ["2026-12-03T11:35:07.261Z", "2026-12-03T11:36:07.261Z"], rep.get("recorded_at"))
    check("and nothing said of a clock", "no trace inside" not in done.stderr, done.stderr)


def test_a_zip_without_a_clock_says_so(tmp_path: Path) -> None:
    (tmp_path / "bare.zip").write_bytes(fixture.recomposition_zip(fixture.build()))
    done, rep = _analyze(tmp_path, "out", "bare.zip")
    check("no recorded_at", "recorded_at" not in rep, rep.get("recorded_at"))
    check("and the run says why", "[!] bare.zip: no trace inside says when it was recorded"
          in done.stderr, done.stderr[-600:])
