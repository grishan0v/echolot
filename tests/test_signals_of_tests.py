#!/usr/bin/env python3
"""The suite gives the same verdict however it is started, and a test sends
a signal only to a process it started (#1231).

A non-interactive shell starts `pytest … &` with SIGINT ignored, and every
child inherits that: a child Python then never raises KeyboardInterrupt, and
a test that sent it Ctrl-C waited out its limit. The tests that do are run
here that way. The guard in conftest.py (`signals_only_what_it_started`)
keeps a test from signalling a process it did not start.
"""

from __future__ import annotations

import os
import signal
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from tests import support  # noqa: E402
from tests.support import check  # noqa: E402

# Every test that sends a child of its own Ctrl-C and waits for it to end.
CTRL_C = [
    "tests/test_parallel.py::test_a_signal_during_a_parallel_run_ends_every_child[SIGINT]",
    "tests/test_ui.py::test_ctrl_c_ends_the_real_process_with_exit_0",
    "tests/test_collect_failures.py::test_an_interrupted_collect_takes_its_command_with_it[SIGINT to the group]",
]

posix = pytest.mark.skipif(os.name != "posix", reason="SIGINT is ignored as a POSIX shell ignores it")


@posix
def test_the_ctrl_c_tests_pass_in_a_suite_started_in_the_background() -> None:
    """`trap '' INT` is what a non-interactive shell does to `pytest … &`."""
    done = subprocess.run(["sh", "-c", 'trap "" INT; exec "$0" -m pytest -q -p no:cacheprovider "$@"',
                           sys.executable, *CTRL_C],
                          cwd=ROOT, capture_output=True, text=True, timeout=900,
                          env={**os.environ, "PYTHONPATH": str(ROOT)})
    check("all of them pass with SIGINT ignored", done.returncode == 0 and f"{len(CTRL_C)} passed" in done.stdout,
          (done.returncode, done.stdout[-1500:], done.stderr[-500:]))


@posix
def test_a_signal_to_a_process_the_test_did_not_start_is_not_sent() -> None:
    """The process signalled is one of the test's own, struck off the list the
    guard keeps: had the guard let the signal through, it would end this one
    and no other."""
    seen = support.current_signals
    check("the guard is on", seen is not None)
    sleeper = subprocess.Popen(["sleep", "60"], start_new_session=True)
    try:
        seen.started.discard(sleeper.pid)
        os.kill(sleeper.pid, signal.SIGTERM)
        os.killpg(sleeper.pid, signal.SIGTERM)
        os.kill(-sleeper.pid, signal.SIGTERM)
        refused = list(seen.refused)
        seen.refused.clear()
        check("none of the three was sent", sleeper.poll() is None, sleeper.returncode)
        check("and each is named, with where it came from",
              len(refused) == 3 and all("test_signals_of_tests.py" in r for r in refused), refused)
        check("a probe is let through", os.kill(sleeper.pid, 0) is None)
        support.started_by_this_test(sleeper.pid)
        os.kill(sleeper.pid, signal.SIGTERM)
        check("a pid the test names is signalled", sleeper.wait(timeout=30) == -signal.SIGTERM, sleeper.returncode)
    finally:
        seen.refused.clear()
        if sleeper.poll() is None:
            sleeper.kill()
            sleeper.wait()


@posix
def test_a_process_the_test_started_and_what_runs_under_it_may_be_signalled() -> None:
    shell = subprocess.Popen(["sh", "-c", "sleep 60 & echo $!; sleep 60"], stdout=subprocess.PIPE, text=True,
                             start_new_session=True)
    try:
        child = int(shell.stdout.readline())
        os.kill(child, signal.SIGTERM)
        os.killpg(shell.pid, signal.SIGTERM)
        check("the shell ended", shell.wait(timeout=30) == -signal.SIGTERM, shell.returncode)
        check("nothing refused", not support.current_signals.refused, support.current_signals.refused)
    finally:
        if shell.poll() is None:
            shell.kill()
            shell.wait()
        shell.stdout.close()


def test_a_pid_past_every_process_is_no_process() -> None:
    seen = support.Signals()
    check("past NO_PROCESS, a double's pid, is let through", seen.ours(support.NO_PROCESS + 5001)
          and seen.ours(-(support.NO_PROCESS + 5001)))
    check("its own group, init and every process never are", not seen.ours(0) and not seen.ours(-1)
          and not seen.ours(1))
