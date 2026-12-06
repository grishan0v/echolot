"""A directory named to `analyze` or `calibrate`, read as the one set in it.

A report is of one scenario and one sitting, and a directory rarely holds
only that. `collect` writes a scenario's repeats into `.echolot/traces/` as
`<scenario>_iterNNN.perfetto-trace`, beside the sets of other scenarios, and
moves an earlier set into a directory under it, `<scenario>-<stamp>/`. A
Macrobenchmark writes every test's iterations into one directory as
`<Class>_<method>_iterNNN_<when>.perfetto-trace`, and keeps every trace it
has written there until gradle cleans the build. Read whole, either merges
two scenarios, two tests or two sittings of one test by median, into a
report that looks like any other, or into thresholds `calibrate` took from
two journeys at once (#1148).

So a directory is read by what its file names say. `collect`'s names (or
the account `collect` kept beside a trace) group it by scenario; the
scenario named, the investigation's, or the config's only one among them is
the set. Macrobenchmark's names group it by test; the test named by
`--test`, else by the scenario's instrumentation filter in
`runner.gradle_args`, else the only one there, is the set, and of it only
its latest sitting: the files `benchmarkData.json` lists for it, which the
benchmark rewrites on every run, or else the run of iteration numbers that
ends last. A directory whose names say neither is the set as it stands.

Nothing deeper is read: a directory under the one named is another set, and
naming it is how it is read. A directory with no trace of its own is refused
with the directories under it that hold some, and where none directly under
it does, with the ones further down that do, as a Macrobenchmark's device
directory is four below `build/outputs/`; none of them is read. What was left
out, and why, is said on stderr and in the report (`directories` in
report.json, a line under the header).
"""

from __future__ import annotations

import json
import re
import shlex
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from .config import ConfigError
from .domains import SKIP_DIRS

# What a trace file is called: what Perfetto writes, what its UI saves, and
# what Macrobenchmark releases before 1.1 wrote.
SUFFIXES = (".perfetto-trace", ".pftrace", ".trace")

# What Macrobenchmark names the trace of one iteration: the test's class's
# simple name, its method (a parameterized one with its parameters,
# `startup[mode=COLD]`), the iteration, and when, in the phone's own time.
# `echolot ui`'s Trace files from elsewhere reads names with it too (elsewhere.py).
MACRO_NAME = re.compile(r"^(?P<test>.+)_iter(?P<iter>\d+)_"
                        r"(?P<when>\d{4}-\d\d-\d\d-\d\d-\d\d-\d\d)(?:-\d+)*"
                        r"\.(?:perfetto-trace|pftrace|trace)$")

# The instrumentation filter gradle mode runs a scenario's tests by, as
# `echolot scan` writes it into `runner.gradle_args`.
CLASS_ARG = "-Pandroid.testInstrumentationRunnerArguments.class="

COLLECT, MACRO, TRACES = "collect", "macrobenchmark", "traces"

# How far down a directory with no trace of its own, and none in a directory
# directly under it, is looked into for the ones that hold some: four is where
# a connected test keeps its files below `build/outputs/`, six below the
# benchmark module's own directory. What is not looked into: the directories `domains`' source walk
# skips, but `build` itself, and what a build keeps of its own work.
DEEPER = 6
LOOKED_INTO = 2000
PRUNED = (SKIP_DIRS - {"build"}) | {"intermediates", "tmp", "kotlin", "classes"}

# The line between sittings of one test.
BY_DATA, BY_NAMES = "benchmarkData.json", "names"


@dataclass
class Folder:
    """A directory's trace files grouped by what their names say.

    `groups` maps a scenario (`collect`) or a test (`macrobenchmark`) to its
    traces; a directory of neither shape is one group, under "". `other`
    holds the trace files no group took, `below` the directories under it
    that hold traces, and `listed` the file names `benchmarkData.json` lists.
    `command` is the one it was named to, which its refusals name: the
    commands they offer are that command's (#1148).
    """

    path: str
    shape: str
    groups: dict[str, list[Path]]
    other: list[Path]
    below: list[str]
    listed: frozenset[str] = frozenset()
    command: str = "analyze"


# What a set is read for, which one scenario or one test has to be.
FOR = {"analyze": "a report is of one", "calibrate": "thresholds are taken from one"}


@dataclass
class Picked:
    """The traces read from a directory, and the account of what was read
    and what was left out, as report.json keeps it."""

    traces: list[str]
    account: dict[str, Any]


def _traces_in(here: Path) -> list[Path]:
    try:
        return sorted(p for p in here.iterdir() if p.name.endswith(SUFFIXES) and p.is_file())
    except OSError:
        return []


def read(path: str, command: str = "analyze") -> Folder | None:
    """The directory at `path` grouped by its traces' names; None for a path
    that is no directory. A directory with no trace in it is refused, with
    the directories under it that hold some. `command` reads it."""
    here = Path(path)
    if not here.is_dir():
        return None
    files = _traces_in(here)
    # Not the hidden ones: `collect` keeps a round's first trace in
    # `.<scenario>-first/` only while it decides whether to keep it.
    try:
        below = sorted(d.name for d in here.iterdir()
                       if d.is_dir() and not d.name.startswith(".") and _traces_in(d))
    except OSError:
        below = []
    if not files:
        if below:
            named = ", ".join(str(here / d) for d in below)
            under = f". The directories under it hold traces: {named}; name one to read it"
        else:
            deeper = _deeper(here)
            named = ", ".join(str(d) for d in deeper)
            under = (f". The directories further down that hold traces: {named}; "
                     f"name one to read it" if deeper else "")
        raise ConfigError(
            f"no trace in {path}: {command} takes trace files, or a directory of them "
            f"(`*.perfetto-trace`, `*.pftrace`, `*.trace`){under}")
    from .runner import recorded_as
    scenarios: dict[str, list[Path]] = {}
    for p in files:
        name = recorded_as(p)
        if name:
            scenarios.setdefault(name, []).append(p)
    if scenarios:
        return Folder(path, COLLECT, scenarios, _rest(files, scenarios), below,
                      command=command)
    tests: dict[str, list[Path]] = {}
    for p in files:
        m = MACRO_NAME.match(p.name)
        if m:
            tests.setdefault(m["test"], []).append(p)
    if tests:
        return Folder(path, MACRO, tests, _rest(files, tests), below, _listed(here),
                      command)
    return Folder(path, TRACES, {"": files}, [], below, command=command)


def _deeper(here: Path) -> list[Path]:
    """The directories further down than one under `here` that hold traces,
    a branch's first only: what a refusal names when `here` and every
    directory directly under it hold none. Nothing of them is read.

    The Android Gradle plugin keeps a connected test's files four down from
    the folder a build log points at, `build/outputs/`:
    `connected_android_test_additional_output/<variant>/connected/<device>/`.
    The walk is as `domains`' source walk prunes it, hidden directories and a
    build's own work left alone, and stops at `DEEPER` levels and at
    `LOOKED_INTO` directories, so that a checkout named by mistake costs
    little."""
    found: list[Path] = []
    seen = 0
    level = [here]
    for depth in range(1, DEEPER + 1):
        nxt: list[Path] = []
        for d in level:
            try:
                subs = sorted(s for s in d.iterdir() if s.is_dir()
                              and not s.name.startswith(".") and s.name not in PRUNED)
            except OSError:
                continue
            for s in subs:
                seen += 1
                if seen > LOOKED_INTO:
                    return found
                if depth > 1 and _traces_in(s):
                    found.append(s)
                else:
                    nxt.append(s)
        level = nxt
    return sorted(found)


def _rest(files: list[Path], groups: dict[str, list[Path]]) -> list[Path]:
    taken = {p for g in groups.values() for p in g}
    return [p for p in files if p not in taken]


def _listed(here: Path) -> frozenset[str]:
    """The trace files `benchmarkData.json` lists: each test's
    `profilerOutputs` of its last run. Releases that do not list them, and a
    file that does not read, list none."""
    names: set[str] = set()
    for data in sorted(here.glob("*benchmarkData.json")):
        try:
            doc = json.loads(data.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        benches = doc.get("benchmarks") if isinstance(doc, dict) else None
        for bench in benches if isinstance(benches, list) else []:
            outs = bench.get("profilerOutputs") if isinstance(bench, dict) else None
            for out in outs if isinstance(outs, list) else []:
                if isinstance(out, dict) and isinstance(out.get("filename"), str):
                    names.add(Path(out["filename"]).name)
    return frozenset(names)


# --- collect's directory: one scenario ---------------------------------------

def pick_scenario(folder: Folder, preferred: str | None, known: list[str]) -> Picked:
    """The set of one scenario: the only one there, else `preferred` (the
    scenario named, or the open investigation's), else the one of the
    config's scenarios the directory holds. Several, and none of those,
    is refused with a command for each."""
    groups = folder.groups
    if len(groups) == 1:
        name = next(iter(groups))
    elif preferred in groups:
        name = str(preferred)
    else:
        theirs = [s for s in known if s in groups]
        if len(theirs) != 1:
            raise ConfigError(_several(
                f"{folder.path} holds the traces of {len(groups)} scenarios, and "
                f"{FOR[folder.command]}.", folder, "--scenario",
                [(s, _count(len(g), "trace")) for s, g in sorted(groups.items())]))
        name = theirs[0]
    others = {s: len(g) for s, g in sorted(groups.items()) if s != name}
    return _picked(folder, groups[name], scenario=name, left={"scenarios": others})


def pick_whole(folder: Folder) -> Picked:
    """A directory whose names say no scenario and no test: its traces."""
    return _picked(folder, folder.groups[""])


# --- a Macrobenchmark's directory: one test, one sitting ---------------------

def class_filters(gradle_args: list[str]) -> list[str]:
    """The tests a scenario's gradle task runs, as its instrumentation filter
    names them: `com.example.StartupBenchmark#cold`, or a class, all of it."""
    out: list[str] = []
    for arg in gradle_args:
        if arg.startswith(CLASS_ARG):
            out += [f.strip() for f in arg[len(CLASS_ARG):].split(",") if f.strip()]
    return out


def _matches(test: str, wanted: str) -> bool:
    """Whether the test a file name carries is `wanted`: a name as `analyze`
    lists it, or an instrumentation filter, `Class#method` with or without
    its package, which takes every parameter set of the method."""
    if "#" in wanted:
        cls, _, method = wanted.partition("#")
        key = f"{cls.rsplit('.', 1)[-1]}_{method}"
        return test == key or test.startswith(f"{key}[")
    return test == wanted or test.startswith(f"{wanted}[")


def _of_class(test: str, cls: str) -> bool:
    return test.startswith(f"{cls.rsplit('.', 1)[-1]}_")


def pick_test(folder: Folder, asked: str | None, filters: list[str],
              scenario: str | None) -> Picked:
    """One test's latest sitting. The test is `asked` (`--test`), else the
    one the scenario's instrumentation filter names, else the only one in
    the directory; none of those, or several, is refused with a command for
    each test there.

    The filter is the config's way of naming it: gradle mode runs the
    scenario's test by that filter, so the scenario already says which test
    its traces are of, and a directory the benchmark wrote by itself (a CI
    job's artefacts) is read for the same test `collect` would have run.
    """
    tests = folder.groups
    if asked:
        found = [t for t in tests if _matches(t, asked)]
        if not found:
            raise ConfigError(_several(f"{folder.path} holds no trace of a test `{asked}`.",
                                       folder, "--test", _rows(folder)))
        whose = f" that `{asked}` names"
    elif filters:
        found = [t for t in tests if any(_matches(t, f) if "#" in f else _of_class(t, f)
                                         for f in filters)]
        runs = f"{', '.join(filters)}, as runner.gradle_args names it"
        if not found:
            raise ConfigError(_several(
                f"{folder.path} holds no trace of what scenario {scenario} runs: {runs}.",
                folder, "--test", _rows(folder)))
        whose = f" that scenario {scenario} runs ({runs})"
    else:
        found, whose = sorted(tests), ""
    if len(found) > 1:
        raise ConfigError(_several(
            f"{folder.path} holds the traces of {_tests(len(found))}{whose}, and "
            f"{FOR[folder.command]}.", folder, "--test", _rows(folder, found)))
    test = found[0]
    latest, earlier, by = sittings(tests[test], folder.listed)
    picked = _picked(folder, latest, test=test, sitting=_span(latest) | {"by": by}, left={
        "sittings": [_span(s) | {"traces": len(s)} for s in earlier],
        "tests": {t: len(g) for t, g in sorted(tests.items()) if t != test}})
    if filters and not asked:
        picked.account["named_by"] = "runner.gradle_args"
    return picked


def _tests(n: int) -> str:
    return _count(n, "Macrobenchmark test")


def _when(p: Path) -> tuple[str, int]:
    m = MACRO_NAME.match(p.name)
    return (m["when"], int(m["iter"])) if m else ("", 0)


def sittings(traces: list[Path], listed: frozenset[str]) -> tuple[
        list[Path], list[list[Path]], str]:
    """A test's latest sitting, its other sittings, oldest first, and what
    drew the line between them.

    The files `benchmarkData.json` lists are the sitting when it lists any
    of this test's: the benchmark rewrites it on every run. Otherwise a
    sitting is a run of iteration numbers that rise in the order the
    iterations were written, and a number that does not rise begins the
    next one; the one that begins last is the latest.
    """
    if listed:
        theirs = [p for p in traces if p.name in listed]
        if theirs:
            return (sorted(theirs, key=_when),
                    _runs([p for p in traces if p.name not in listed]), BY_DATA)
    runs = _runs(traces)
    return runs[-1], runs[:-1], BY_NAMES


def _runs(traces: list[Path]) -> list[list[Path]]:
    out: list[list[Path]] = []
    last = None
    for p in sorted(traces, key=_when):
        n = _when(p)[1]
        if last is None or n <= last:
            out.append([])
        out[-1].append(p)
        last = n
    return out


def _stamp(when: str) -> str:
    """`2026-11-26-17-51-03` as `2026-11-26 17:51:03`."""
    return f"{when[:10]} {when[11:19].replace('-', ':')}"


def _span(traces: list[Path]) -> dict[str, str]:
    whens = sorted(_when(p)[0] for p in traces)
    return {"from": _stamp(whens[0]), "to": _stamp(whens[-1])}


def _rows(folder: Folder, only: list[str] | None = None) -> list[tuple[str, str]]:
    """Each test, and what its latest sitting holds."""
    out = []
    for test in only or sorted(folder.groups):
        latest, earlier, _ = sittings(folder.groups[test], folder.listed)
        said = f"{_count(len(latest), 'trace')} from {_span(latest)['from'][:16]}"
        if earlier:
            older = all(_when(s[0]) < _when(latest[0]) for s in earlier)
            said += f", {sum(len(s) for s in earlier)} more of {_sittings(len(earlier), older)}"
        out.append((test, said))
    return out


def _sittings(n: int, older: bool) -> str:
    """`an earlier sitting`, `2 other sittings`: a sitting left out begins
    after the one read only where benchmarkData.json drew the line."""
    if n == 1:
        return "an earlier sitting" if older else "another sitting"
    return f"{n} {'earlier' if older else 'other'} sittings"


def _count(n: int, what: str) -> str:
    return f"{n} {what}{'s' if n != 1 else ''}"


def _several(head: str, folder: Folder, flag: str, rows: list[tuple[str, str]]) -> str:
    """The refusal of a directory that is not one set: why, then the command
    that reads each set it holds."""
    path = shlex.quote(folder.path)
    width = max(len(shlex.quote(name)) for name, _ in rows)
    lines = [f"  echolot {folder.command} {path} {flag} {shlex.quote(name):<{width}}  # {said}"
             for name, said in rows]
    return f"{head} Read one, with this command's other options:\n" + "\n".join(lines)


# --- what was read, and what was not -----------------------------------------

def _picked(folder: Folder, traces: list[Path], *, scenario: str | None = None,
            test: str | None = None, sitting: dict[str, str] | None = None,
            left: dict[str, Any] | None = None) -> Picked:
    account: dict[str, Any] = {"path": folder.path, "shape": folder.shape, "read": len(traces)}
    if scenario is not None:
        account["scenario"] = scenario
    if test is not None:
        account["test"] = test
    if sitting is not None:
        account["sitting"] = sitting
    out = {k: v for k, v in (left or {}).items() if v}
    if folder.other:
        out["files"] = [p.name for p in folder.other]
    if folder.below:
        out["directories"] = list(folder.below)
    account["left_out"] = out
    return Picked([str(p) for p in traces], account)


def _counted(items: dict[str, int]) -> str:
    return ", ".join(f"`{name}` ({n})" for name, n in items.items())


def said(account: dict[str, Any]) -> str:
    """What was read from a directory and what was left out, in one line."""
    path, traces = account["path"], _count(account["read"], "trace")
    if account.get("test"):
        s = account.get("sitting") or {}
        span = s.get("from", "")
        if s.get("to") and s.get("to") != span:
            span += f"–{s['to'][11:] if s['to'][:10] == span[:10] else s['to']}"
        which = ("the sitting benchmarkData.json lists" if s.get("by") == BY_DATA
                 else "its latest sitting")
        named = " (named by runner.gradle_args)" if account.get("named_by") else ""
        head = (f"Read from `{path}`: the {traces} of the Macrobenchmark test "
                f"`{account['test']}`{named}, {which}, {span}.")
    elif account.get("scenario"):
        head = f"Read from `{path}`: the {traces} of `{account['scenario']}`."
    else:
        head = f"Read from `{path}`: its {traces}."
    left = account.get("left_out") or {}
    parts = []
    if left.get("sittings"):
        runs = left["sittings"]
        older = all(r["from"] < (account.get("sitting") or {}).get("from", "") for r in runs)
        parts.append(f"{_count(sum(r['traces'] for r in runs), 'trace')} of "
                     f"{_sittings(len(runs), older)} of it, begun "
                     + " and ".join(r["from"][:16] for r in runs))
    if left.get("tests"):
        k = len(left["tests"])
        parts.append(f"{'the other test' if k == 1 else f'{k} other tests'}, "
                     f"{_counted(left['tests'])}")
    if left.get("scenarios"):
        parts.append(f"the traces of {_counted(left['scenarios'])}")
    if left.get("files"):
        parts.append(", ".join(f"`{f}`" for f in left["files"]))
    if left.get("directories"):
        dirs = ", ".join(f"`{d}/`" for d in left["directories"])
        parts.append(f"the directories under it, {dirs}: name one to read it")
    return head + (f" Left out: {'; '.join(parts)}." if parts else "")
