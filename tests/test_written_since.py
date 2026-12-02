#!/usr/bin/env python3
"""What counts as written since a moment (#1115): one margin, `when.SLACK_S`,
for every comparison of a file's time, or a time another process read,
against `since`.

On Linux a file's modification time comes from the kernel's coarse clock and
can trail `time.time()` by a tick, so a trace written right after `since` was
read could carry a time just before it, and was dropped at random. These pin
the times with `os.utime` instead of racing the clock.
"""

from __future__ import annotations

import os
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from echolot import fixture, runner, testresults, when  # noqa: E402
from tests.support import check  # noqa: E402

TRACE = "StartupBenchmark_startup_iter000_2026-11-26.perfetto-trace"
RESULT = ('<testsuite><testcase name="startup" classname="com.example.benchmark.StartupBenchmark">'
          '<failure>java.lang.IllegalStateException: boom</failure></testcase></testsuite>')


def _at(path: Path, t: float) -> Path:
    os.utime(path, (t, t))
    return path


def _trace(root: Path, device: str, t: float, data: bytes = b"t") -> Path:
    d = root / fixture.CONNECTED_TRACES / device
    d.mkdir(parents=True, exist_ok=True)
    path = d / TRACE
    path.write_bytes(data)
    return _at(path, t)


def _result(root: Path, name: str, t: float) -> Path:
    d = root / fixture.CONNECTED_RESULTS
    d.mkdir(parents=True, exist_ok=True)
    path = d / name
    path.write_text(RESULT, encoding="utf-8")
    return _at(path, t)


def test_the_margin_is_one_second_either_way() -> None:
    since = 1_000_000.0
    check("a time a tick before `since` is at or after it", when.since(since - 0.005, since))
    check("and one a whole second before it", when.since(since - when.SLACK_S, since))
    check("one more than a second before is not", not when.since(since - when.SLACK_S - 0.01, since))
    check("a time after `since` is", when.since(since + 3600, since))
    check("`after` needs more than the margin", not when.after(since + when.SLACK_S, since)
          and when.after(since + when.SLACK_S + 0.01, since))
    check("the margin is a second", when.SLACK_S == 1.0, when.SLACK_S)


def test_a_trace_whose_time_trails_since_by_a_tick_is_kept(tmp_path) -> None:
    root = tmp_path / "project"
    since = time.time()
    _trace(root, "Pixel 6 - 14", since - 0.005, b"Pixel")
    _trace(root, "SM-A515F - 13", since + 0.005, b"Samsung")
    folder, kept = runner.keep_failed(root, since, tmp_path / "traces", "startup", {})
    check("both kept", {p.read_bytes() for p in kept} == {b"Pixel", b"Samsung"}, kept)
    got = runner.harvest(root, since, tmp_path / "set", "startup")
    check("and both harvested", {g["path"].read_bytes() for g in got} == {b"Pixel", b"Samsung"}, got)


def test_a_trace_older_than_the_margin_is_left(tmp_path) -> None:
    root = tmp_path / "project"
    since = time.time()
    _trace(root, "Pixel 6 - 14", since - when.SLACK_S - 0.5, b"old")
    _trace(root, "SM-A515F - 13", since + 1, b"new")
    got = runner.harvest(root, since, tmp_path / "set", "startup")
    check("only the new one", [g["path"].read_bytes() for g in got] == [b"new"], got)
    check("and a failed round keeps only it",
          [p.read_bytes() for p in runner.keep_failed(root, since, tmp_path / "traces", "startup", {})[1]]
          == [b"new"])


def test_a_copy_collect_kept_a_moment_ago_is_no_trace_of_this_round(tmp_path) -> None:
    """The project's folder holds `.echolot/traces`: the copies of the round
    before, made within the margin of `since`, are not read as this round's."""
    root = tmp_path / "project"
    out = root / ".echolot" / "traces"
    since = time.time()
    aside = out / "startup-failed-20261202-120000"
    aside.mkdir(parents=True)
    (out / "startup_iter000.perfetto-trace").write_bytes(b"the round before")
    (aside / TRACE).write_bytes(b"kept before")
    _at(out / "startup_iter000.perfetto-trace", since - 0.5)
    _at(aside / TRACE, since - 0.5)
    _trace(root, "Pixel 6 - 14", since + 1, b"this round")
    got = runner.harvest(root, since, out, "startup")
    check("this round's trace alone", [g["source"].read_bytes() for g in got] == [b"this round"],
          [str(g["source"]) for g in got])
    folder, kept = runner.keep_failed(root, since, out, "startup", {})
    check("a failed round keeps only its own", [p.read_bytes() for p in kept] == [b"this round"], kept)


def test_a_set_kept_outside_the_project_does_not_hide_the_project(tmp_path) -> None:
    """Where the set is kept above the folder searched, the folder is still
    searched."""
    root = tmp_path / "project"
    since = time.time()
    _trace(root, "Pixel 6 - 14", since + 1, b"this round")
    got = runner.harvest(root, since, tmp_path, "startup")
    check("found", [g["source"].read_bytes() for g in got] == [b"this round"], got)


def test_a_result_file_whose_time_trails_since_by_a_tick_is_read(tmp_path) -> None:
    root = tmp_path / "project"
    since = time.time()
    _result(root, "TEST-Pixel 6 - 14.xml", since - 0.005)
    _result(root, "TEST-old.xml", since - when.SLACK_S - 0.5)
    ran = testresults.read(root, since)
    check("the one a tick before, not the older one", [f.name for f in ran.files] == ["TEST-Pixel 6 - 14.xml"],
          ran.files)
