"""Each trace's own report, kept on disk (#571).

The self-check pins the claims a user leans on: a hit is the miss byte for
byte, the key moves with every input, a bad entry is made again, every read
of the config is keyed. These are the cache's own mechanics around them:
which entries go when the folder is full, a hit handed a path of its own and
a copy of its own, what a reading printed said again in the set's order, and
the cases where nothing is kept.
"""

from __future__ import annotations

import contextlib
import copy
import functools
import io
import json
import os
import sys
import threading
import time
import zlib
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from echolot import fixture, parallel, recorder, tp, trace_cache  # noqa: E402
from echolot.analyze import plan_detectors  # noqa: E402
from echolot.config import Config  # noqa: E402
from echolot.main import main  # noqa: E402
from echolot.selftest import FIXTURE_CONFIG  # noqa: E402
from tests.support import check  # noqa: E402

REPORT = {"schema": 1, "generated_at": "2026-01-01T00:00:00+00:00", "trace": "",
          "window": {"duration_ms": 1005.0}, "detectors": [{"id": "io_wait", "rows": []}]}


def _kept(root: Path) -> tuple[trace_cache.Kept, Config, list]:
    cfg = Config(copy.deepcopy(FIXTURE_CONFIG), root / "echolot.yml")
    return trace_cache.Kept(root / ".echolot" / trace_cache.FOLDER), cfg, plan_detectors(cfg)


def _ask(kept, trace, cfg, plan, reads: list, report=REPORT) -> dict:
    def read(asked):
        reads.append(str(trace))
        return {**copy.deepcopy(report), "trace": str(trace)}
    return kept.report(trace, cfg, plan, None, None, read=read, holds=lambda asked: True)


def test_a_hit_names_the_path_it_was_given_and_is_a_copy_of_its_own(tmp_path: Path) -> None:
    kept, cfg, plan = _kept(tmp_path)
    reads: list = []
    first = tmp_path / "a.perfetto-trace"
    first.write_bytes(b"a recording")
    _ask(kept, first, cfg, plan, reads)
    moved = tmp_path / "set" / "renamed.perfetto-trace"
    moved.parent.mkdir()
    moved.write_bytes(first.read_bytes())
    got = _ask(kept, moved, cfg, plan, reads)
    check("the same bytes under another name are a hit", reads == [str(first)], reads)
    check("and the report names the path given now", got["trace"] == str(moved), got["trace"])
    check("stamped when it was handed back", got["generated_at"] != REPORT["generated_at"], got)
    got["window"]["duration_ms"] = 0.0
    again = _ask(kept, moved, cfg, plan, reads)
    check("what a caller writes into a hit is not kept", again["window"]["duration_ms"] == 1005.0,
          again["window"])
    check("two hits, one entry", kept.hits == 2 and kept.written == 1, (kept.hits, kept.written))


def test_a_miss_hands_on_the_report_it_read_and_keeps_it_as_it_was(tmp_path: Path) -> None:
    """cmd_analyze writes into the report it is handed (#571, check 3): the
    entry is written before it is handed on."""
    kept, cfg, plan = _kept(tmp_path)
    trace = tmp_path / "a.perfetto-trace"
    trace.write_bytes(b"a recording")
    reads: list = []
    got = _ask(kept, trace, cfg, plan, reads)
    got["config"] = {"path": "written after the merge"}
    again = _ask(kept, trace, cfg, plan, reads)
    check("the hit has nothing written into the miss", "config" not in again, again)


def test_nothing_is_kept_of_a_trace_that_cannot_be_read_or_a_report_that_is_no_json(
        tmp_path: Path) -> None:
    kept, cfg, plan = _kept(tmp_path)
    reads: list = []
    missing = tmp_path / "nosuch.perfetto-trace"
    _ask(kept, missing, cfg, plan, reads)
    check("a trace that cannot be read is read, so that its reading says why",
          reads == [str(missing)], reads)
    trace = tmp_path / "a.perfetto-trace"
    trace.write_bytes(b"a recording")
    odd = {**REPORT, "window": {"names": {"a set is no JSON"}}}
    got = _ask(kept, trace, cfg, plan, reads, report=odd)
    check("a report that is no JSON is handed on", got["window"] == odd["window"], got)
    check("and nothing is kept", not kept.folder.exists() or not any(kept.folder.iterdir()),
          list(kept.folder.iterdir()) if kept.folder.exists() else None)


def test_a_full_folder_drops_the_entries_used_longest_ago(tmp_path: Path) -> None:
    kept = trace_cache.Kept(tmp_path)
    now = time.time()
    for n in range(5):
        f = tmp_path / f"{n}{trace_cache.SUFFIX}"
        f.write_bytes(b"x" * 100)
        os.utime(f, (now - 100 + n, now - 100 + n))
    stale = tmp_path / ".abc.part"
    stale.write_bytes(b"cut")
    os.utime(stale, (now - 2 * 3600, now - 2 * 3600))
    fresh = tmp_path / ".def.part"
    fresh.write_bytes(b"being written")
    gone = kept.prune(keep_bytes=300)
    left = sorted(f.name for f in tmp_path.iterdir())
    check("the two used longest ago went", gone == 2, gone)
    check("the newest three stay, and a write still going on",
          left == [".def.part", f"2{trace_cache.SUFFIX}", f"3{trace_cache.SUFFIX}",
                   f"4{trace_cache.SUFFIX}"], left)
    check("a write killed long ago is cleared", not stale.exists())


def test_a_hit_marks_its_entry_used(tmp_path: Path) -> None:
    kept, cfg, plan = _kept(tmp_path)
    trace = tmp_path / "a.perfetto-trace"
    trace.write_bytes(b"a recording")
    _ask(kept, trace, cfg, plan, [])
    (entry,) = kept.folder.iterdir()
    os.utime(entry, (1, 1))
    _ask(kept, trace, cfg, plan, [])
    check("used now, so kept longest", entry.stat().st_mtime > 1, entry.stat().st_mtime)


def test_heard_keeps_this_threads_lines_one_after_another_and_side_by_side() -> None:
    err = io.StringIO()
    with contextlib.redirect_stderr(err), parallel.heard() as said:
        print("[!] one", file=sys.stderr)
    check("kept", said == ["[!] one", "\n"], said)
    check("and written", err.getvalue() == "[!] one\n", err.getvalue())

    def work(n: int) -> list[str]:
        time.sleep(0.05 * (3 - n))
        with parallel.heard() as heard:
            print(f"[!] trace {n}", file=sys.stderr)
        return heard

    err = io.StringIO()
    with contextlib.redirect_stderr(err):
        got = parallel.in_order([0, 1, 2], work, 3)
    check("each worker keeps its own", got == [[f"[!] trace {n}", "\n"] for n in range(3)], got)
    check("and the run prints them in order",
          err.getvalue().splitlines() == ["[!] trace 0", "[!] trace 1", "[!] trace 2"],
          err.getvalue())


def test_what_every_key_shares_is_worked_out_once_side_by_side(
        tmp_path: Path, monkeypatch) -> None:
    """echolot's code, the trace_processor and the build's mapping are the
    run's, and worked out once however many workers ask at the same moment
    (#560): an `lru_cache` holds no one back while its first call runs, and
    twelve workers hashed a mapping of 77 MB twelve times over."""
    kept, cfg, plan = _kept(tmp_path)
    calls: list[str] = []

    @functools.lru_cache(maxsize=1)
    def slow() -> str:
        calls.append(threading.current_thread().name)
        time.sleep(0.2)
        return "this echolot"

    monkeypatch.setattr(trace_cache, "code_digest", slow)
    traces = []
    for n in range(3):
        p = tmp_path / f"{n}.perfetto-trace"
        p.write_bytes(f"recording {n}".encode())
        traces.append(p)
    keys = parallel.in_order(traces, lambda t: trace_cache.key(t, cfg, plan), 3)
    check("worked out by one worker", len(calls) == 1, calls)
    check("and each trace keyed with it, as one after another",
          keys == [trace_cache.key(t, cfg, plan) for t in traces], keys)


CONFIG = """\
project:
  package: com.example.app
  process: com.example.app
scenario:
  name: fixture
  start: {name: AppStart}
  end: {name: Screen.firstFrame}
"""


def _analyze(root: Path, out: str, *argv: str) -> tuple[int, str, str]:
    (root / "echolot.yml").write_text(CONFIG, encoding="utf-8")
    so, se = io.StringIO(), io.StringIO()
    with recorder.isolated(), contextlib.redirect_stdout(so), contextlib.redirect_stderr(se):
        code = main(["analyze", "-c", str(root / "echolot.yml"), "-o", out, "--full", *argv])
    return code, so.getvalue(), se.getvalue()


def test_a_hit_says_what_the_reading_said_in_the_sets_order(tmp_path: Path, monkeypatch) -> None:
    """A detector fails on every trace: the miss prints its line for each,
    in the set's order, and so does the hit, which starts no trace_processor."""
    traces = []
    for name, build in (("a", {}), ("b", {"crowded": True}), ("c", {"frames": False})):
        p = tmp_path / f"{name}.perfetto-trace"
        p.write_bytes(fixture.build(**build))
        traces.append(str(p))
    real = tp.TraceSession.query

    def query(self, sql):
        if "@id: frame_jank" in sql:
            raise RuntimeError("planted")
        return real(self, sql)

    monkeypatch.setattr(tp.TraceSession, "query", query)
    code, md, miss = _analyze(tmp_path, "miss", "-j", "3", *traces)
    check("the miss ran", code == 0, miss[-400:])
    started = []

    def refused(self, *a, **kw):
        started.append(a)
        raise AssertionError("a trace_processor for a kept trace")

    monkeypatch.setattr(tp.TraceSession, "__init__", refused)
    code, md_hit, hit = _analyze(tmp_path, "hit", "-j", "3", *traces)
    check("the hit ran without a trace_processor", code == 0 and not started, hit[-400:])

    def warned(said: str) -> list[str]:
        return [ln for ln in said.splitlines() if ln.startswith("[!] frame_jank")]

    check("the miss said it once a trace", len(warned(miss)) == 3, miss)
    check("the hit says what the miss said, in the same order", warned(hit) == warned(miss), hit)
    check("and that they came from the cache", "Every trace from the cache" in hit, hit[-400:])
    check("the report printed is the same",
          md_hit.replace(str(tmp_path / "hit"), "") == md.replace(str(tmp_path / "miss"), ""))
    entries = sorted((tmp_path / ".echolot" / trace_cache.FOLDER).glob(f"*{trace_cache.SUFFIX}"))
    kept = [json.loads(zlib.decompress(f.read_bytes())) for f in entries]
    check("each entry keeps its own trace's line",
          sorted(len(warned("".join(e["said"]))) for e in kept) == [1, 1, 1],
          [e["said"] for e in kept])
