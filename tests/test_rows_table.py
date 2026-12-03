"""`_rows` holds every row a detector measured, however many (#1384).

The queries after a detector's first — `@intervals`, `@samples`, `@longest` —
read its rows from a table named `_rows`. It was built as one `SELECT` per row
joined by `UNION ALL`, and SQLite refuses a compound SELECT of more than 500
terms: on a busy trace `main_thread_block` measured more, and lost the place
of its longest slice and its share of the window both. The table is now made
empty and filled a chunk of rows per `INSERT`.
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from tests.support import check  # noqa: E402

from echolot import fixture, selftest  # noqa: E402
from echolot import analyze as analyze_mod  # noqa: E402
from echolot.analyze import (  # noqa: E402
    DETECTOR_DIR,
    _resolve_process,
    _rows_table,
    _setup_context,
    _spans_behind,
    analyze_trace,
)
from echolot.config import Config  # noqa: E402
from echolot.tp import Detector, TraceSession  # noqa: E402


def _rows(n: int) -> list[dict]:
    """`n` rows with what a slice name may hold: a quote, a semicolon, a
    name that is NULL in places, and a column of the detector's own."""
    return [{"location": f"it's; row {i}", "detail": None if i % 3 else f"thread {i}",
             "state": "R" if i % 7 == 0 else None, "thread": f"worker-{i % 5}",
             "count": i}
            for i in range(n)]


def _read(tp, columns: str) -> list[tuple]:
    return [tuple(r.values()) for r in tp.query(f"SELECT {columns} FROM _rows ORDER BY rowid")]


def test_every_row_is_written_in_its_order_past_any_chunk(tmp_path: Path) -> None:
    trace = tmp_path / "fixture.perfetto-trace"
    trace.write_bytes(fixture.build())
    with TraceSession(trace) as tp:
        for n in (1, 499, 500, 501, analyze_mod._ROWS_CHUNK, analyze_mod._ROWS_CHUNK + 1, 1201):
            rows = _rows(n)
            _rows_table(tp, rows, ("location", "thread", "not a name"))
            got = _read(tp, "location, detail, state, thread")
            want = [(r["location"], r["detail"], r["state"], r["thread"]) for r in rows]
            check(f"{n} rows read back as written, in order", got == want, (n, got[:3]))
        cols = [r["name"] for r in tp.query("SELECT name FROM pragma_table_info('_rows')")]
        check("the columns are the three and the identity's own, a name that is not one left out",
              cols == ["location", "detail", "state", "thread"], cols)
        kinds = {r["k"] for r in tp.query("SELECT DISTINCT typeof(location) AS k FROM _rows")}
        check("a name stays text", kinds == {"text"}, kinds)


def test_a_detector_of_more_than_500_rows_keeps_its_place_and_its_time(tmp_path: Path) -> None:
    n = 520
    trace = tmp_path / "many.perfetto-trace"
    trace.write_bytes(fixture.many_rows(n))
    cfg = Config(selftest.FIXTURE_CONFIG)
    report = analyze_trace(trace, cfg)
    det = next(d for d in report["detectors"] if d["id"] == "main_thread_block")
    pieces = [r for r in det["rows"] if r["location"].startswith("Work.")]
    check("every piece is a row", len(pieces) == n, len(pieces))
    check("every row has its place", all("at" in r for r in det["rows"]),
          [r["location"] for r in det["rows"] if "at" not in r][:5])
    check("no detector is left out of the share",
          report["window"]["main_thread"]["in_rows_uncounted"] == [],
          report["window"]["main_thread"])

    detector = Detector.from_file(DETECTOR_DIR / "main_thread_block.sql")
    with TraceSession(trace) as tp:
        _setup_context(tp, cfg, _resolve_process(tp, cfg.process)[0]["upid"])
        _, params = detector.render()
        spans = _spans_behind(tp, detector, params, pieces)
    check("its stretches are the pieces, each 17 ms",
          sorted(spans) == [(fixture.ms(101 + 17 * i), 17_000_000) for i in range(n)],
          spans[:3])


def test_the_rows_order_is_the_same_on_every_run(tmp_path: Path) -> None:
    trace = tmp_path / "many.perfetto-trace"
    trace.write_bytes(fixture.many_rows())
    cfg = Config(selftest.FIXTURE_CONFIG)

    def block(report: dict) -> list[tuple]:
        det = next(d for d in report["detectors"] if d["id"] == "main_thread_block")
        return [(r["location"], r["at"]["ts"]) for r in det["rows"]]

    check("two runs, one order", block(analyze_trace(trace, cfg)) == block(analyze_trace(trace, cfg)))
