#!/usr/bin/env python3
"""A start the platform recorded as failed, before any process of the app (#1157).

Of 48 launches of a test app, 11 held no process of it: `am start -W` ran
inside the recording, and the platform logged `launchingActivity#N:failed`
0.6–5.2 ms after the intent. `analyze` said of each that no process matched,
and to try a mask of the name's last fifteen characters, which cannot find a
process that never ran.

Here, on `fixture.failed_start()`: the set's `Left out` line and the trace
alone, and that a recording cut short (#568) keeps its sentence.
"""

from __future__ import annotations

import contextlib
import io
import json
import sys
from pathlib import Path

import yaml

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from echolot import fixture, recorder  # noqa: E402
from echolot.analyze import _resolve_process  # noqa: E402
from echolot.config import NoWindow  # noqa: E402
from echolot.main import main  # noqa: E402
from tests.support import check  # noqa: E402

APP = fixture.APP_NAME
FAILED = ("The platform's start of an activity failed 3 ms after the intent "
          "(`launchingActivity#1:failed`), before any process of the app existed")


def _run(*argv: str) -> tuple[int, str]:
    out, err = io.StringIO(), io.StringIO()
    with recorder.isolated(), contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        code = main(list(argv))
    return code, err.getvalue()


def _set(tmp_path: Path) -> list[Path]:
    """Two launches that went right and one whose start failed."""
    traces = []
    for i, body in enumerate((fixture.build(), fixture.build(smooth=True),
                              fixture.failed_start())):
        traces.append(tmp_path / f"startup_iter00{i}.perfetto-trace")
        traces[-1].write_bytes(body)
    return traces


def test_a_set_leaves_out_the_failed_start_and_says_why(tmp_path: Path) -> None:
    traces = _set(tmp_path)
    config = tmp_path / "echolot.yml"
    config.write_text(yaml.safe_dump({"project": {"package": APP, "process": APP},
                                      "scenario": {"name": "startup", "window": "launch"}}),
                      encoding="utf-8")
    out = tmp_path / "out"
    code, err = _run("analyze", "-c", str(config), "-o", str(out), *map(str, traces))
    check("the set is read, over the other two", code == 0, err[-800:])
    line = (f"[!] Left out: `startup_iter002.perfetto-trace`. It gives no window to read: "
            f"no process matches project.process = '{APP}'. {FAILED}")
    check("the left-out line names the failed start", line in err, err[-800:])
    check("and offers no mask", f"'*{APP}" not in err, err[-800:])
    rep = json.loads((out / "report.json").read_text(encoding="utf-8"))
    check("under no_window, with the sentence it gets alone",
          [Path(e["trace"]).name for e in rep["no_window"]] == ["startup_iter002.perfetto-trace"]
          and FAILED in rep["no_window"][0]["said"], rep.get("no_window"))


def test_the_failed_start_alone_is_refused_with_its_sentence(tmp_path: Path) -> None:
    trace = _set(tmp_path)[2]
    config = tmp_path / "echolot.yml"
    config.write_text(yaml.safe_dump({"project": {"package": APP, "process": APP},
                                      "scenario": {"name": "startup", "start": "a",
                                                   "end": "b"}}), encoding="utf-8")
    code, err = _run("analyze", "-c", str(config), "-o", str(tmp_path / "out"), str(trace))
    check("exit 2, the failed start said", code == 2 and FAILED in err, err[-800:])


class _Cut:
    """A recording cut short (#568) that still holds the failed start: its
    process list went with the tail."""

    cut = True

    def query(self, sql: str) -> list[dict]:
        if "COUNT(*)" in sql:
            return [{"n": 3}]
        if ":failed" in sql:
            return [{"name": "launchingActivity#1:failed", "ts": 3_000_000, "began": 0}]
        return []


def test_a_recording_cut_short_keeps_its_sentence() -> None:
    try:
        _resolve_process(_Cut(), APP, "a.perfetto-trace")
    except NoWindow as e:
        said = str(e)
    else:
        raise AssertionError("no process matched, and no NoWindow")
    check("the cut is said, not the failed start",
          "The file is cut short" in said and "failed" not in said, said)
