"""What the tests of a connected test task did, from the JUnit XML it writes.

The task writes one file per device,
`<module>/build/outputs/androidTest-results/connected/<variant>/TEST-<device>.xml`,
with a `testcase` for every test it ran and a `failure` (or `error`) inside
each one that failed, holding what the test threw. That file, rather than the
console, is where a gradle round learns which of its tests failed: the
console of a failed round can name the task and none of its tests.

Only files written since the round began are read, as only the traces
written since then are collected: a module keeps the results of every
earlier run until the next one replaces them.
"""

from __future__ import annotations

import re
import xml.etree.ElementTree as ET
from dataclasses import dataclass
from pathlib import Path

from . import when as when_mod

RESULTS_DIR = "androidTest-results"

# A trace Macrobenchmark wrote, `StartupBenchmark_startupCold_iter003_<when>`:
# the test's class and method, then the iteration.
_TRACE = re.compile(r"^(?P<test>.+?)_iter\d+")


@dataclass(frozen=True)
class Case:
    """One test: its class and method, and what it threw when it failed."""

    classname: str
    name: str
    # What the test threw, whole, as the file has it; None when it passed.
    failure: str | None = None
    skipped: bool = False

    @property
    def label(self) -> str:
        """`StartupBenchmark.startupWarm`: the class by its own name."""
        return f"{self.classname.rsplit('.', 1)[-1]}.{self.name}"

    @property
    def thrown(self) -> str:
        """The first line of what it threw: the exception and its message."""
        lines = [ln.strip() for ln in (self.failure or "").splitlines() if ln.strip()]
        return lines[0] if lines else ""

    @property
    def traces(self) -> str:
        """How Macrobenchmark begins the names of the traces this test wrote."""
        return f"{self.classname.rsplit('.', 1)[-1]}_{self.name}"


@dataclass(frozen=True)
class Results:
    """The tests of the files read, in the order the files list them."""

    files: list[Path]
    cases: list[Case]

    @property
    def failed(self) -> list[Case]:
        return [c for c in self.cases if c.failure is not None]

    @property
    def passed(self) -> list[Case]:
        return [c for c in self.cases if c.failure is None and not c.skipped]


def _case(element: ET.Element) -> Case:
    bad = element.find("failure")
    if bad is None:
        bad = element.find("error")
    failure = None
    if bad is not None:
        # AGP writes the stack trace as the text; other runners put the
        # message in an attribute and may leave the text empty.
        failure = ((bad.text or "").strip() or bad.get("message")
                   or bad.get("type") or "failed")
    return Case(classname=element.get("classname") or "", name=element.get("name") or "",
                failure=failure, skipped=element.find("skipped") is not None)


def read(root: Path, since: float) -> Results:
    """Every test in the result files under `root` written at `since` or
    after (`when.written_since`). A file that does not parse, or goes away while it is read, is
    left out: a run that failed may have left half of one."""
    files: list[tuple[float, Path]] = []
    for path in root.rglob("TEST-*.xml"):
        if RESULTS_DIR not in path.parts:
            continue
        try:
            when = path.stat().st_mtime
        except OSError:
            continue
        if when_mod.written_since(when, since):
            files.append((when, path))
    files.sort()
    read_: list[Path] = []
    cases: list[Case] = []
    for _when, path in files:
        try:
            tree = ET.parse(path)
        except (ET.ParseError, OSError):
            continue
        read_.append(path)
        cases += [_case(e) for e in tree.iter("testcase")]
    return Results(files=read_, cases=cases)


def written_by(trace: Path) -> str:
    """The test a Macrobenchmark trace was written by, as its name begins:
    `StartupBenchmark_startupCold`; the whole name less its suffix for a
    trace named otherwise."""
    m = _TRACE.match(trace.name)
    return m.group("test") if m else trace.name.split(".", 1)[0]
