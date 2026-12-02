"""`calibrate` reads the traces of a set side by side, as `analyze` does (#560).

Each trace in a trace_processor of its own, several at once, and the run has
to look the way it did one trace at a time: `-j 1` and `-j 3` print the same
section and the same lines on stderr, the check of the section on its own
runs included; a warning about one trace comes after the lines of the traces
before it; and the first trace that cannot be read ends the run with the
error it always gave.
"""

from __future__ import annotations

import contextlib
import io
import json
import sys
import threading
import time
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from echolot import analyze, demo, tp  # noqa: E402
from echolot import main as main_mod  # noqa: E402
from echolot.config import ConfigError  # noqa: E402
from echolot.main import main as cli  # noqa: E402
from echolot.tp import Calibration, load_detectors  # noqa: E402
from tests.support import check  # noqa: E402


@pytest.fixture(scope="module")
def app(tmp_path_factory) -> Path:
    root = tmp_path_factory.mktemp("demo")
    demo.write(root)
    return root


@pytest.fixture(autouse=True)
def block_calibrated(monkeypatch):
    """`main_thread_block` with a `@calibrate` line, as a detector of the
    project's own could declare it: the one threshold the demo's cold starts
    move, so that the section is tried on its runs (test_calibrate_section)."""
    def load(path):
        out = load_detectors(path)
        for d in out:
            if d.id == "main_thread_block":
                d.calibrations = [Calibration("min_slice_ms", "top", 10, "self_ms", 1.5)]
        return out
    monkeypatch.setattr("echolot.tp.load_detectors", load)


def _traces(app: Path) -> list[str]:
    return sorted(str(p) for p in app.glob("coldStart_iter*.perfetto-trace"))


def _calibrate(app: Path, *argv: str) -> tuple[int, str, str]:
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        code = cli(["calibrate", "-c", str(app / "echolot.yml"), "--below-defaults", *argv])
    return code, out.getvalue(), err.getvalue()


def _named(monkeypatch) -> None:
    """Each session knows the name of its trace, for a planted failure."""
    real_init = tp.TraceSession.__init__

    def init(self, trace_path, *a, **kw):
        self._which = Path(trace_path).name
        real_init(self, trace_path, *a, **kw)

    monkeypatch.setattr(tp.TraceSession, "__init__", init)


def test_j1_and_j3_print_the_same_section(app: Path, monkeypatch) -> None:
    traces = _traces(app)
    # What each threshold is taken from: the detector's rows, run by run.
    taken: list[tuple[str, str, str]] = []
    real = main_mod._calibrated

    def calibrated(c, d, given, runs, *a, **kw):
        taken.append((d.id, c.param, json.dumps(runs, sort_keys=True, default=repr)))
        return real(c, d, given, runs, *a, **kw)

    monkeypatch.setattr(main_mod, "_calibrated", calibrated)
    one = _calibrate(app, "-j", "1", *traces)
    taken_one = list(taken)
    taken.clear()
    three = _calibrate(app, "-j", "3", *traces)
    check("it ran", one[0] == 0, one[2][-600:])
    check("the section was tried on its runs", "analyze would report:" in one[1], one[1])
    check("each threshold taken from the same rows, in the order of the traces",
          taken == taken_one and len(taken) > 0, len(taken))
    check("-j 3 printed the same, on stdout and on stderr", three == one,
          (three[1][-400:], three[2][-400:]))


def test_a_warning_about_one_trace_comes_after_the_traces_before_it(
        app: Path, monkeypatch) -> None:
    """A detector fails on every trace, and the first trace is held back the
    longest. Its line still comes first, as one after another."""
    traces = _traces(app)
    first = Path(traces[0]).name
    real = tp.TraceSession.query

    def query(self, sql):
        if "@id: io_wait" in sql:
            if self._which == first:
                time.sleep(0.4)
            raise RuntimeError(f"planted in {self._which}")
        return real(self, sql)

    _named(monkeypatch)
    monkeypatch.setattr(tp.TraceSession, "query", query)
    one = _calibrate(app, "-j", "1", *traces)
    three = _calibrate(app, "-j", "3", *traces)
    planted = [ln for ln in three[2].splitlines() if "planted in" in ln]
    check("one line per trace, in the order given",
          planted == [f"[!] io_wait on {t}: planted in {Path(t).name}" for t in traces],
          planted)
    check("and the run is the one -j 1 gives", three == one, (three[2], one[2]))


def test_a_trace_that_cannot_be_read_ends_the_run_as_before(app: Path, tmp_path: Path) -> None:
    traces = _traces(app)
    bad = tmp_path / "bad.perfetto-trace"
    bad.write_text("not a trace\n" * 64, encoding="utf-8")
    given = [traces[0], str(bad), *traces[1:3]]
    one = _calibrate(app, "-j", "1", *given)
    three = _calibrate(app, "-j", "3", *given)
    check("exit 2", one[0] == 2, one)
    check("naming that file", f"error: {bad.resolve()}" in one[2], one[2][-400:])
    check("-j 3 the same", three == one, (three, one))


def test_a_file_that_names_no_process_ends_the_run_as_before(app: Path, monkeypatch) -> None:
    """The second file opens and names no process at all: no trace data
    (`_require_named_processes`). The third, read beside it, is not waited
    for: the run ends with the second's error, after what the first printed,
    and prints no section. A trace that holds no process of the app's is
    left out of the set instead (test_calibrate_set)."""
    traces = _traces(app)
    second = Path(traces[1]).name
    real = analyze._resolve_process

    def resolve(tp_, glob, *a, **kw):
        if tp_._which == second:
            raise ConfigError(f"{second} holds no process with a name: it is no trace data")
        return real(tp_, glob, *a, **kw)

    _named(monkeypatch)
    monkeypatch.setattr(analyze, "_resolve_process", resolve)
    one = _calibrate(app, "-j", "1", *traces)
    three = _calibrate(app, "-j", "3", *traces)
    check("exit 2, no section", one[0] == 2 and one[1] == "", one)
    check("the trace, named once, and its error",
          one[2].endswith(f"{traces[1]} holds no process with a name: it is no "
                          f"trace data\n"), one[2][-400:])
    check("its name once on that line (#1151)",
          one[2].splitlines()[-1].count(second) == 1, one[2][-400:])
    check("-j 3 the same", three == one, (three, one))


@pytest.mark.parametrize("where", ["session", "process"])
def test_a_trace_that_cannot_be_read_again_ends_the_check_without_a_word(
        app: Path, monkeypatch, where: str) -> None:
    """The check reads the set a second time. A trace that cannot be read
    there, its session or its process, ends the check: the section stands
    as it was printed, with nothing said, as one after another did."""
    traces = _traces(app)
    third = Path(traces[2]).name
    lock = threading.Lock()
    seen: dict[str, int] = {}

    def again(name: str) -> bool:
        with lock:
            seen[name] = seen.get(name, 0) + 1
            return seen[name] > 1 and name == third

    real_init, real_resolve = tp.TraceSession.__init__, analyze._resolve_process

    def init(self, trace_path, *a, **kw):
        self._which = Path(trace_path).name
        if where == "session" and again(self._which):
            raise ConfigError(f"no such trace: {trace_path}")
        real_init(self, trace_path, *a, **kw)

    def resolve(tp_, glob, *a, **kw):
        if where == "process" and again(tp_._which):
            raise ConfigError("no process in the trace")
        return real_resolve(tp_, glob, *a, **kw)

    monkeypatch.setattr(tp.TraceSession, "__init__", init)
    monkeypatch.setattr(analyze, "_resolve_process", resolve)
    one = _calibrate(app, "-j", "1", *traces)
    seen.clear()
    three = _calibrate(app, "-j", "3", *traces)
    check("it ran", one[0] == 0, one[2][-400:])
    check("the section is printed, without its check",
          "main_thread_block:" in one[1] and "analyze would report:" not in one[1], one[1])
    check("and nothing said about it", "no process" not in one[2] and "no such" not in one[2],
          one[2][-400:])
    check("-j 3 the same", three == one, (three[1][-400:], one[1][-400:]))


def test_a_binary_that_cannot_be_had_reads_one_trace_after_another(
        app: Path, monkeypatch) -> None:
    """The pinned binary is settled before the workers ask for it; one that
    cannot be had is every trace's error alike, said the way one after
    another always said it."""
    def refused(binary=None):
        raise ConfigError("no trace_processor")

    monkeypatch.setattr(tp, "resolve_binary_path", refused)
    check("one at a time", main_mod._jobs_settled(_traces(app), 3, None) == 1)


def test_a_detector_that_fails_in_the_check_is_left_out_of_it(app: Path, monkeypatch) -> None:
    """The check runs the detectors the section moves once more on every
    trace. One that fails there on one trace is left out of the check, and
    not asked of the traces after it, however many are read at once."""
    traces = _traces(app)
    third = Path(traces[2]).name
    lock = threading.Lock()
    seen: dict[str, int] = {}
    real = tp.TraceSession.query

    def query(self, sql):
        if "@id: main_thread_block" in sql:
            with lock:
                seen[self._which] = seen.get(self._which, 0) + 1
                again = seen[self._which] > 1
            if again and self._which == third:
                raise RuntimeError("planted in the check")
        return real(self, sql)

    _named(monkeypatch)
    monkeypatch.setattr(tp.TraceSession, "query", query)
    one = _calibrate(app, "-j", "1", *traces)
    seen.clear()
    three = _calibrate(app, "-j", "3", *traces)
    check("it ran", one[0] == 0, one[2][-400:])
    check("the section is printed", "main_thread_block:" in one[1], one[1])
    check("without the check: its only detector failed there",
          "analyze would report:" not in one[1], one[1])
    check("-j 3 the same", three == one, (three[1][-400:], one[1][-400:]))
