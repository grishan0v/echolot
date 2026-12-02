"""`check` — a named claim that fails the test it is in.

The four files this replaced each defined their own. They agreed on the shape
— a name, a condition, and the detail to print when it does not hold — and
disagreed on everything after: one collected into a module-level list, one
returned a list of strings, and each printed its own summary.

The name is kept rather than replaced by a bare `assert`. `assert row["count"]
== 5, row` tells you a number was wrong; `check("5 frames cleared the overrun
floor", ...)` tells you which claim about the tool stopped being true, which is
the thing worth reading in a failure two months from now.

One difference from what came before: a failing check ends its test, where the
old collectors ran every check and printed all the failures at once. That is
the trade pytest makes, and it pays for itself in granularity — a case is a
test, and `-k` runs one.
"""

from __future__ import annotations

import os
import subprocess
import traceback
from typing import Any


def check(name: str, ok: Any, why: Any = "") -> None:
    """Assert `ok`, and say which claim failed when it does not hold."""
    if ok:
        return
    detail = str(why).strip()
    raise AssertionError(f"{name}\n          {detail}" if detail else name)


# The first line of a Python child that a test sends Ctrl-C (SIGINT) to: a
# suite started in the background of a shell (`pytest … &`) hands SIGINT on
# ignored, Python then never raises KeyboardInterrupt, and the child sat out
# the test's wait (#1231). A terminal's Ctrl-C reaches a foreground program,
# and this puts the child back in front.
CTRL_C = "import signal; signal.signal(signal.SIGINT, signal.default_int_handler)"


# Past every pid a process can have: 2**22 is Linux's highest `pid_max`, and
# macOS stays under 100000. A double's pid starts here, so that nothing on
# the machine holds it: under 5001, as it was, a real process that happened
# to hold it made a stopped run's recording read as still running (#1116),
# and a signal sent to it would reach that process (#1231).
NO_PROCESS = 2 ** 22


# How long a test looks for a child it expects to end before it says the
# child was left running. A limit on the wait, not a bar for the child: what
# ends it (echolot's own cleanup, or the watcher once echolot's end of its
# pipe closes) is another process, scheduled seconds late on a busy machine,
# and a child that is never ended fails the test all the same.
LEFT_RUNNING = 60.0


class Signals:
    """The processes the running test may signal, and the signals the guard
    in conftest.py kept from others (`signals_only_what_it_started`)."""

    def __init__(self) -> None:
        self.started: set[int] = set()
        self.named: set[int] = set()
        self.refused: list[str] = []

    def ours(self, pid: int) -> bool:
        """Whether `pid` (a group where it is negative) is the test's own
        process, one it started, or one no process holds. 0, 1 and -1 are the
        test's own group, init and every process: never."""
        target = abs(pid)
        if target in (0, 1):
            return False
        if target >= NO_PROCESS or target == os.getpid() or target in self.started or target in self.named:
            return True
        return any(p in self.started for p in _ancestors(target))

    def refuse(self, how: str, pid: int, signum: int) -> None:
        where = next((f"{f.filename}:{f.lineno} in {f.name}" for f in reversed(traceback.extract_stack()[:-2])
                      if "/echolot/" in f.filename or "/tests/" in f.filename), "?")
        self.refused.append(f"  {how}({pid}, {signum}) from {where}")


# The guard of the test running now, for `started_by_this_test`.
current_signals: Signals | None = None


def started_by_this_test(*pids: int) -> None:
    """Pids the running test caused to be started, by a process of its own
    it could not ask: a trace processor a child of the test opened. The
    guard lets them be signalled once their parent has gone."""
    if current_signals is not None:
        current_signals.named.update(pids)


def _ancestors(pid: int) -> list[int]:
    """`pid`'s parent, its parent's, and so on up, as `ps` says now."""
    found: list[int] = []
    while pid > 1 and len(found) < 64:
        try:
            out = subprocess.run(["ps", "-o", "ppid=", "-p", str(pid)], capture_output=True, text=True,
                                 timeout=10).stdout.strip()
            pid = int(out)
        except (OSError, ValueError, subprocess.SubprocessError):
            break
        found.append(pid)
    return found
