#!/usr/bin/env python3
"""The checks of `echolot/selftest.py`, one pytest test each.

The checks themselves stay in `echolot/selftest.py` and the trace they run on
in `echolot/fixture.py`. Those are not test scaffolding: `doctor` is a shipped
command that answers "does this machine compute traces correctly", and it has
to work on a user's laptop where pytest is not installed. This file only points
pytest at the same lists, so that a developer gets one report over everything
and can run a single check by name.

    pytest -k uninstrumented          # one check, by part of its name

Both kinds run here: `@check`, which `doctor` runs too, and `@logic`, the
CLI's own logic, which `doctor` leaves to this file and to `doctor --full`
(#491). A `@check` that reads no trace through trace_processor fails here,
unless it says what else of the machine it holds.

The Marker Report is built once for the session (see conftest.py) and every
check reads it, which is what `doctor` does too.
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from echolot import recorder, selftest, tp  # noqa: E402

EVERY = selftest.CHECKS + selftest.LOGIC
DOCTORS = {name for name, _ in selftest.CHECKS}


class _Watched(dict):
    """The fixture's report, noting in `read` each time a check looks into it."""

    def __init__(self, report: dict, read: list[str]) -> None:
        super().__init__(report)
        self._read = read

    def _noted(self) -> None:
        self._read.append("the fixture's report")

    def __getitem__(self, key):
        self._noted()
        return super().__getitem__(key)

    def get(self, *args):
        self._noted()
        return super().get(*args)

    def __contains__(self, key):
        self._noted()
        return super().__contains__(key)

    def __iter__(self):
        self._noted()
        return super().__iter__()

    def __len__(self):
        self._noted()
        return super().__len__()

    def __eq__(self, other):
        self._noted()
        return super().__eq__(other)

    __hash__ = None

    def keys(self):
        self._noted()
        return super().keys()

    def items(self):
        self._noted()
        return super().items()

    def values(self):
        self._noted()
        return super().values()

    def copy(self):
        self._noted()
        return dict(super().items())


def _watch(monkeypatch) -> list[str]:
    """What a check reads of trace_processor's, noted as it reads it.

    A session of its own starts a shell (`TraceSession._open`). A report one
    of selftest.py's caches hands over was made by one, in this test or in an
    earlier one in the same worker, so the cache is watched rather than the
    shell behind it: every cache there holds a report trace_processor made.
    The fixture's report is watched by `_Watched`.
    """
    read: list[str] = []
    start = tp.TraceSession._open

    def started(binary, connect):
        read.append("a session of its own")
        return start(binary, connect)

    monkeypatch.setattr(tp.TraceSession, "_open", staticmethod(started))
    for name, value in list(vars(selftest).items()):
        if hasattr(value, "cache_info"):
            monkeypatch.setattr(selftest, name, _noting(value, name, read))
    return read


def _noting(cached, name: str, read: list[str]):
    def noted(*args, **kwargs):
        read.append(name)
        return cached(*args, **kwargs)
    # A check that wants the reading done again calls past the cache, and one
    # may empty it: both still reach the cache's own.
    noted.__wrapped__ = cached.__wrapped__
    noted.cache_clear = cached.cache_clear
    noted.cache_info = cached.cache_info
    return noted


@pytest.mark.parametrize(
    "claim", [name for name, _ in EVERY],
    # The check's own sentence is the test id, so a failure names the claim
    # that stopped holding rather than a number.
    ids=[name for name, _ in EVERY],
)
def test_selfcheck(claim, marker_report, monkeypatch):
    fn = dict(EVERY)[claim]
    doctors = claim in DOCTORS
    read = _watch(monkeypatch) if doctors else []
    # Several checks run commands of their own — `init` into a temp directory.
    # Their notes must not land in the run log of whatever hosts them, which is
    # the same reason `doctor` wraps the whole loop.
    # And without what the person's environment names that a stand-in must
    # not hear, as `doctor` runs them (#1120).
    with recorder.isolated(), selftest.own_environment():
        fn(_Watched(marker_report, read) if doctors else marker_report)
    if doctors and claim not in selftest.ENVIRONMENT:
        assert read, (
            "a check `doctor` runs reads no trace through trace_processor: not the "
            "fixture's report, not one a cache of selftest.py holds, not a session of "
            "its own. A check of the CLI's own logic is `@logic`, which pytest and "
            "`doctor --full` run, and nobody pays for on every doctor, init and hunt "
            "(#491); one that holds something else of this machine says what, in "
            "`@check(..., environment=...)`.")


def test_a_device_the_environment_names_changes_no_check(marker_report, monkeypatch):
    """`ANDROID_SERIAL` is adb's own variable, exported by anyone with two
    devices attached. A check that fakes `adb devices` and drives a round
    that picks its device as gradle would got the real phone instead, and
    failed whenever the variable was set (#1120). The run clears it for its
    checks and puts it back after."""
    monkeypatch.setenv("ANDROID_SERIAL", "0123456789ABCDEF")
    name = ("collect: a gradle round that uninstalled the app it measured says so, "
            "passed or failed")
    assert selftest.run_checks(marker_report, [(name, dict(EVERY)[name])]) == [(name, None)]
    assert os.environ["ANDROID_SERIAL"] == "0123456789ABCDEF"


def test_every_check_has_a_name_of_its_own_and_one_kind():
    """A name is a test id and a line of `doctor`: two checks under one name
    would be one test and two lines nobody can tell apart."""
    names = [name for name, _ in EVERY]
    assert len(names) == len(set(names)), sorted(n for n in set(names) if names.count(n) > 1)
    assert set(selftest.ENVIRONMENT) <= DOCTORS, set(selftest.ENVIRONMENT) - DOCTORS


@pytest.mark.self_check
def test_doctor_exits_zero(capsys, tmp_path, monkeypatch):
    """The command itself, not just the checks it runs, and its `-q` contract.

    `doctor` is the one thing in echolot whose exit code is a contract: CI
    gates on it and the agent layer routes on it. It builds its own report, so
    this costs a second pass over the fixture — worth it for the one command
    that must never be wrong about whether it passed.

    The one run of the whole self-check in the suite, every other test gets a
    stand-in (conftest.py). `--full`, so every check of both kinds runs here
    hosted by the command, one after another in one process: `doctor`'s
    first, as `doctor`, `init` and a hunt run them, then the CLI's own logic
    (#491).

    `-q` exists to be short, and it had stopped being short.
    "Three lines and every failure — for a subagent, a CI step, a `| head`."
    It was printing thirty-one: several checks run real commands, `init` into
    a temp directory and `status` against a config in another, and those
    commands printed into the output of the run hosting them. The layer
    installed somewhere in /tmp, a `next` step for a project that no longer
    exists, a Cursor stub — all true about a directory nobody will ever see
    again, and all between a reader and the verdict.

    Bounded rather than pinned to a number: the three lines are a promise
    about the shape, and a failure adds two lines per failing check.

    stderr counts. It was not redirected, and the checks that hand the CLI a
    trace which is not there — proving it exits 2 — printed `error: no such
    trace: nosuch.perfetto-trace` at everyone who ran `echolot init`, which
    ends in this same `doctor -q`.
    """
    from echolot.main import main

    monkeypatch.chdir(tmp_path)
    assert main(["doctor", "-q", "--full"]) == 0
    captured = capsys.readouterr()
    printed = captured.out.strip().splitlines()
    assert len(printed) <= 4, (
        f"`doctor -q` printed {len(printed)} lines:\n  "
        + "\n  ".join(printed))
    assert printed[0].startswith("echolot "), printed
    # Both lists, whatever this environment let run: Cursor's sandbox skips
    # two checks of `init` and says so on the same line.
    every = len(selftest.CHECKS) + len(selftest.LOGIC)
    assert printed[-1].startswith("self-check: ") and f" of {every} passed" in printed[-1], printed
    assert captured.err == "", (
        "the self-check's own errors reached stderr:\n  "
        + "\n  ".join(captured.err.strip().splitlines()))


@pytest.mark.self_check
@pytest.mark.parametrize("quiet", [True, False], ids=["quiet", "full output"])
def test_doctor_runs_its_own_checks_and_full_adds_the_cli_s_logic(
        capsys, tmp_path, monkeypatch, quiet):
    """`doctor`, and `init` and a hunt through it, run `@check` alone; `--full`
    runs `@logic` after it, in one tally (#491)."""
    from echolot.main import main

    ran: list[str] = []

    def claim(name: str):
        return (name, lambda report: ran.append(name))

    monkeypatch.setattr(selftest, "build_report", lambda tp_binary=None: {})
    monkeypatch.setattr(selftest, "CHECKS", [claim("the pipeline")])
    monkeypatch.setattr(selftest, "LOGIC", [claim("the CLI's own logic")])
    # The full output names the binary before the self-check: the pin's path,
    # which an empty cache would download.
    monkeypatch.setattr("echolot.tp.resolve_binary_path",
                        lambda tp_binary=None: tp_binary or "trace_processor_shell")
    monkeypatch.chdir(tmp_path)
    flags = ["-q"] if quiet else []

    assert main(["doctor", *flags]) == 0
    tally = capsys.readouterr().out.strip().splitlines()[-1]
    assert ran == ["the pipeline"], ran
    assert tally == ("self-check: 1 of 1 passed" if quiet
                     else "All 1 checks passed — the pipeline computes correctly."), tally

    ran.clear()
    assert main(["doctor", *flags, "--full"]) == 0
    tally = capsys.readouterr().out.strip().splitlines()[-1]
    assert ran == ["the pipeline", "the CLI's own logic"], ran
    assert tally == ("self-check: 2 of 2 passed" if quiet
                     else "All 2 checks passed — the pipeline computes correctly."), tally


@pytest.mark.self_check
def test_a_failing_bare_assert_is_not_reported_as_a_pass(monkeypatch):
    """The hole this file found on its first run.

    `selftest.run` returns (name, None) for a pass and (name, message) for a
    failure, and the caller decides with `if why`. A bare `assert x in y`
    raises with no message, `str(e)` is then the empty string, and the empty
    string is falsy — so a failing check was counted as passing. `doctor`
    printed 65 of 65 while one of them had never held, from the first commit.

    Stubbed rather than run for real: the point is the reporting contract, and
    there is no reason to spend a trace_processor pass on it.
    """
    def bare(report):
        assert False            # noqa: B011 — no message, which is the point

    monkeypatch.setattr(selftest, "build_report", lambda tp_binary=None: {})
    monkeypatch.setattr(selftest, "CHECKS", [("a bare assert", bare)])
    results = selftest.run()
    assert [(name, bool(why)) for name, why in results] == [("a bare assert", True)], \
        f"a failure with no message must still read as a failure: {results}"
