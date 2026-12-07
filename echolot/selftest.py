"""The self-check: proof that the pipeline computes correctly on THIS machine.

The list of checks below is the fixture's specification in executable form:
what the detectors must find and, just as importantly, what they must NOT. A
false positive costs the agent more than a miss — it will go off investigating
a problem that does not exist and burn its context window.

Checking that dependencies are installed is deliberately absent — pip fails
loudly without us. The value is elsewhere: showing that the environment gives
CORRECT answers on a trace whose contents are known.

Two kinds of check live here (#491). `@check` is what `doctor` runs, and
`init` and the start of every hunt with it: a claim that reads a trace through
this machine's trace_processor, or one that holds something else of the
machine and says what. `@logic` is the CLI's own logic — a build script read,
settings.json merged, the lines `mark` writes — which answers the same on
every machine, so nobody pays for it on every `doctor`: pytest runs it, as it
runs every check here by name, and `doctor --full` adds it to the run.

Run through `echolot doctor`.
"""

from __future__ import annotations

import contextlib
import dataclasses
import functools
import os
import re
import shlex
import tempfile
import time
from pathlib import Path

from . import fixture
from . import recorder
from .config import Config, ConfigError

# The config is kept in memory rather than in a file: the self-check must not
# depend on what happens to lie on disk nearby. The detectors section is
# deliberately absent, so every detector is enabled with the defaults from the
# .sql files themselves. That is exactly how the defaults a user gets without
# configuring anything are exercised.
FIXTURE_CONFIG = {
    "project": {"package": "com.example.app", "process": "com.example.app"},
    "scenario": {
        "name": "fixture",
        "start": {"name": "AppStart"},
        "end": {"name": "Screen.firstFrame"},
    },
}

# A detector the fixture cannot make fire, with the reason it cannot.
#
# Written down rather than counted, and named rather than numbered: whoever
# adds a detector still has to plant a problem for it or say here why the
# fixture is the wrong shape to hold one. `anr_risk` is the wrong shape by
# construction — its bar is the platform's five seconds, and this fixture is a
# cold start a second long. A window that could hold a six-second freeze would
# be a different fixture, and every other check reads this one.
#
# It is not left untested for that: its own checks below drive it against this
# fixture with the bar lowered, where the arithmetic and the splitting are the
# same code, and one of them holds it to silence at the shipped bar.
SILENT_ON_FIXTURE = {
    "anr_risk": "its bar is five seconds and this fixture is a one-second "
                "cold start",
}

# `doctor`'s checks. Each reads a trace through trace_processor — the
# fixture's report, a report one of the caches below holds, or a session of
# its own — or says in ENVIRONMENT what else of this machine it holds.
# tests/test_selftest.py fails one that does neither.
CHECKS: list[tuple[str, object]] = []

# The CLI's own logic, which answers the same on every machine: pytest runs
# these, and `doctor --full`; `doctor`, `init` and a hunt do not (#491).
LOGIC: list[tuple[str, object]] = []

# A check of `doctor`'s that reads no trace, and what of this machine it holds.
ENVIRONMENT: dict[str, str] = {}


def _shipped() -> int:
    """How many detectors this package ships."""
    from .analyze import DETECTOR_DIR
    from .tp import load_detectors
    return len(load_detectors(DETECTOR_DIR))


def _debugging_only() -> set[str]:
    """The shipped detectors that read only a recording made for debugging
    (`needs.Source.debugging`), and are left out of any other's report
    (#1387). The fixture is an ordinary recording; `recompose=True` makes it
    one of those."""
    from . import needs
    from .analyze import DETECTOR_DIR
    from .tp import load_detectors
    return needs.debugging_only(load_detectors(DETECTOR_DIR))


def check(name, *, environment: str | None = None):
    """A claim `doctor` holds on this machine. One that reads no trace through
    trace_processor says in `environment` what of the machine it holds."""
    def deco(fn):
        CHECKS.append((name, fn))
        if environment:
            ENVIRONMENT[name] = environment
        return fn
    return deco


def logic(name):
    """A claim about the CLI's own logic, the same on every machine."""
    def deco(fn):
        LOGIC.append((name, fn))
        return fn
    return deco


# A check this environment does not let run, said rather than failed. Cursor's
# sandbox refuses any `.cursor/` it did not make, a temporary project's
# included, and two checks of `init` write one there: `init` in that sandbox
# ended in "2 of 162 FAIL — reports from this environment cannot be trusted",
# of an environment where every report could be (#204). Both are `@logic` now,
# so there only `doctor --full` meets them (#491).
SKIPPED = "skipped: "


class Skipped(Exception):
    """Raised by a check that cannot run here, with the reason."""


def skipped(why: str | None) -> bool:
    """Whether a check's result is a skip rather than a failure."""
    return bool(why) and why.startswith(SKIPPED)


@contextlib.contextmanager
def _cursor_may_refuse(env: dict[str, str] | None = None):
    """Cursor's sandbox refusing a `.cursor/` is a skip; anything else is not.

    `env` stands in for the environment, for the check of this rule: the
    environment doctor runs in may carry another agent's marks (#700)."""
    from . import sandbox
    try:
        yield
    except PermissionError as e:
        if sandbox.host(env) == sandbox.CURSOR and ".cursor" in str(e.filename or e):
            raise Skipped("Cursor's sandbox refuses to create .cursor/ in a "
                          "temporary project") from None
        raise


def _writes_cursor(fn):
    """For a check that writes `.cursor/` into a temporary project."""
    @functools.wraps(fn)
    def wrapped(report):
        with _cursor_may_refuse():
            return fn(report)
    return wrapped


# --- helpers ---------------------------------------------------------------

def rows(report, detector_id):
    for d in report["detectors"]:
        if d["id"] == detector_id:
            if d["error"]:
                raise AssertionError(f"the detector failed: {d['error']}")
            return d["rows"]
    raise AssertionError(f"detector {detector_id} is not in the report")


def locations(report, detector_id):
    return [r["location"] for r in rows(report, detector_id)]


def only_row(report, detector_id):
    got = rows(report, detector_id)
    assert len(got) == 1, f"expected one row, got {len(got)}: {got}"
    return got[0]


def one_row(report, detector_id, location):
    """The single row for one location, where the detector has several.

    `only_row` says "this detector found exactly this"; a detector the fixture
    plants more than one row for needs the row named, and still needs to be
    told off for producing two of it.
    """
    got = [r for r in rows(report, detector_id) if r["location"] == location]
    assert len(got) == 1, (
        f"expected one {location!r} row from {detector_id}, got {len(got)}: "
        f"{rows(report, detector_id)}")
    return got[0]


def no_slice_named(report, needle):
    """No detector may show this slice."""
    for d in report["detectors"]:
        for r in d["rows"]:
            blob = f"{r.get('location')} {r.get('detail')}"
            assert needle not in blob, \
                f"{needle} surfaced in detector {d['id']}: {r}"


# --- the window and the process --------------------------------------------

@check("scenario window built from the anchors: 1005 ms")
def _(report):
    assert report["window"]["duration_ms"] == 1005.0, report["window"]


@check("the right process is picked, the foreign one is dropped")
def _(report):
    assert report["window"]["process"] == "com.example.app"
    no_slice_named(report, "other_app_huge_OUTSIDE")


@check("both anchors actually matched in the trace")
def _(report):
    w = report["window"]
    assert w["start_anchor"]["matches"] == 1, w["start_anchor"]
    assert w["end_anchor"]["matches"] == 1, w["end_anchor"]


@check("an async section closes the window like a thread's would")
def _(report):
    """The app's own markers are usually `beginAsyncSection`, and none matched.

    On a real project every named marker was async, the end anchor found
    nothing, and the window silently became the whole trace —
    ten detectors fired on a scenario that had not been cut out, and the agent
    went and changed the app's tracing code so the tool could see it. The
    anchor lookup reads the process's async tracks now, alongside the
    threads', and `matches` counts the same set the window was built from.
    """
    from .config import Config
    cfg = {**FIXTURE_CONFIG,
           "scenario": {**FIXTURE_CONFIG["scenario"], "end": {"name": "Screen.loaded"}}}
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp) / "async.perfetto-trace"
        path.write_bytes(fixture.build())
        w = _analyze(path, Config(cfg))["window"]
    assert w["end_anchor"]["matches"] == 1, w["end_anchor"]
    assert w["duration_ms"] == 900.0, (
        f"AppStart opens at 100 and Screen.loaded closes at 1000: {w}")


@check("an end anchor the trace lacks is said with the names it holds that read like it")
def _(report):
    """The warning sent the reader to `probe`, while the trace held the same
    moment under the name the code writes today (#500): `list_shown` for a
    `list_shown_mark` that no build wrote any more."""
    from .config import Config
    from .render import _window_warning_lines
    cfg = {**FIXTURE_CONFIG,
           "scenario": {**FIXTURE_CONFIG["scenario"], "end": {"name": "Screen.firstFrameMark"}}}
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp) / "renamed.perfetto-trace"
        path.write_bytes(fixture.build())
        w = _analyze(path, Config(cfg))["window"]
    assert w["end_anchor"] == {"glob": "Screen.firstFrameMark", "matches": 0,
                               "near": ["Screen.firstFrame"]}, w["end_anchor"]
    said = " ".join(_window_warning_lines(w))
    assert "The trace holds `Screen.firstFrame`, which reads like it." in said, said


@logic("an anchor no code writes is said before recording, and the platform's is not")
def _(report):
    """Read from the sources, before a phone is asked anything (#500). A
    renamed marker names the one the code has; `bindApplication` is in no file
    of a project and is the platform's; a name a string of the code puts
    together at run time is the code's."""
    from . import anchors
    from .config import Config
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        src = root / "app/src/main/java/Marks.kt"
        src.parent.mkdir(parents=True)
        src.write_text('object Marks { const val SHOWN = "list_shown"\n'
                       '  val ready = "screen_${kind}_ready" }\n', encoding="utf-8")
        raw = {"project": {"package": "com.example.app", "root": tmp},
               "scenarios": {
                   "renamed": {"start": "bindApplication", "end": "list_shown_mark"},
                   "built": {"start": "activityStart", "end": "screen_home_ready"},
               }}
        notes = anchors.check(Config(raw, root / "echolot.yml"))
    assert [(n.scenario, n.key, n.kind, n.near) for n in notes] == [
        ("renamed", "end", "near", (("list_shown", "app/src/main/java/Marks.kt:1"),))], notes


@check("probe offers what a journey begins with, where analyze opens the window with it")
def _(report):
    """A journey a command drives begins with a tap or an intent, a few
    milliseconds of the platform's own work that no list of the longest
    slices reaches. Setup had nothing to offer for its start, and the window
    opened at the process's first slice, up to 614 ms before the tap (#615).

    `fixture.journey` is such a recording: the tap at 650 ms, the activities
    after it, and a benchmark runner that the mask matches too and that binds
    an application of its own. The candidates are the app's alone, the
    earliest first, and each opens `analyze`'s window at the time probe
    prints for it — the input event's async span, which begins before the
    main thread's section of the same name, included.
    """
    from .config import Config
    from .analyze import _resolve_process, _setup_context
    from .main import _start_candidates
    from .tp import TraceSession
    with tempfile.TemporaryDirectory() as tmp:
        trace = Path(tmp) / "journey.perfetto-trace"
        trace.write_bytes(fixture.journey())
        with TraceSession(trace, _binary) as tp:
            upid = _resolve_process(tp, "com.example.app*", str(trace))[0]["upid"]
            found, first = _start_candidates(tp, upid)
            began = tp.query("SELECT start_ts FROM trace_bounds")[0]["start_ts"]
            opened = {}
            for row in found:
                scenario = {"name": "journey", "start": {"name": row["start"]},
                            "end": {"name": fixture.JOURNEY_END}}
                bounds = _setup_context(tp, Config({**FIXTURE_CONFIG, "scenario": scenario}), upid)
                opened[row["start"]] = round((bounds["ts_start"] - began) / 1e6, 1)
    starts = [r["start"] for r in found]
    assert starts == ["deliverInputEvent*", "activityPause", "activityStart",
                      "activityResume"], f"the app's, earliest first, no runner's: {found}"
    tap = found[0]
    assert (tap["first_at_ms"], tap["thread"], tap["n"]) == (fixture.JOURNEY_TAP_MS, "(async)", 4), (
        f"the tap's async span, queued at 650 ms; two events, each twice: {tap}")
    assert opened == {r["start"]: r["first_at_ms"] for r in found}, (
        f"where analyze opens the window with each: {opened}, probe said {found}")
    assert first == fixture.JOURNEY_FIRST_MS, f"with no start, the app's first slice: {first}"
    # What probe offers, the check before recording must not call an anchor
    # no code writes: the project's sources hold none of these names.
    from . import anchors
    from .main import START_EVENTS
    unknown = [g for g, _ in START_EVENTS if not anchors.platform(g)]
    assert not unknown, f"offered, and not among the platform's sections: {unknown}"


# --- a name with brackets (#1012) ------------------------------------------------

def _bracketed_config(end: str | None = None, domains: tuple[str, ...] = ()) -> dict:
    """`fixture.bracketed`'s config: from `AppStart` to `end`, the render
    thread's names in `domains`."""
    scenario = {"name": "render", "start": {"name": "AppStart"}}
    if end is not None:
        scenario["end"] = {"name": end}
    return {**FIXTURE_CONFIG, "scenario": scenario,
            "domains": [{"slice": s, "module": "render"} for s in domains]}


@check("an anchor and a `domains` entry written as a bracketed name match that name")
def _(report):
    """A renderer names its sections `[render] DrawFrame`, and `probe` said to
    write a name as shown. Read as a GLOB alone, `[render]` was one letter:
    the end anchor matched nothing and the window ran to the end of the trace,
    and the `domains` entry was "never seen in this scenario" beside the
    thousand times the trace held it (#1012)."""
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp) / "bracketed.perfetto-trace"
        path.write_bytes(fixture.bracketed())
        got = _analyze(path, Config(_bracketed_config(fixture.BRACKET_END, (fixture.BRACKET_DRAW,))))
    w = got["window"]
    assert w["end_anchor"] == {"glob": fixture.BRACKET_END, "matches": 1}, w["end_anchor"]
    assert w["duration_ms"] == fixture.BRACKET_END_MS, w
    rows = {r["location"]: r["count"] for r in got["markers"]["rows"]}
    assert rows == {fixture.BRACKET_DRAW: 3} and got["markers"]["absent"] == [], got["markers"]


@logic("one scenario hashes alike written under `scenario:` and under `scenarios:`")
def _(report):
    """The page writes `scenario:`, and a second journey makes it
    `scenarios:`. Hashed as written, the move alone read as "the config
    changed" in `compare` and as "not recorded alike" on the page (#1312). A
    change to the scenario, or another name, is still another hash."""
    import yaml
    block = {"window": {"name": "launch", "_source": "derived"}, "budget_ms": 500}
    top = {"project": {"package": "com.example.app"}, "runner": {"mode": "launch", "iterations": 5}}
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp) / "echolot.yml"

        def sha(raw: dict, name: str | None = None) -> str | None:
            path.write_text(yaml.safe_dump({**top, **raw}), encoding="utf-8")
            return Config.load(path, scenario=name).sha
        one = sha({"scenario": {"name": "coldStart", **block}})
        two = sha({"scenarios": {"coldStart": block, "listScroll": {"window": "whole"}}}, "coldStart")
        assert one == two, f"the two spellings: {one} and {two}"
        assert sha({"scenarios": {"coldStart": {**block, "budget_ms": 400}}}) != one, "a change to the scenario"
        assert sha({"scenarios": {"warmStart": block}}) != one, "another name"


@logic("over repeats a bracketed `domains` entry is absent only when no repeat held it")
def _(report):
    """`report --markers` folds the repeats' tables, and holds the names a
    repeat said were absent against the names the others held. That was a
    GLOB too, and a report whose every repeat had `[render] DrawFrame` said
    it was never seen (#1012)."""
    from .report import _merge_markers
    name = fixture.BRACKET_DRAW
    row = {"location": name, "count": 3, "self_ms": 1.0, "total_ms": 1.0, "max_ms": 1.0,
           "detail": "RenderLoop"}
    held = {"markers": {"prefix": "AGENTTMP_", "globs": ["AGENTTMP_*", name],
                        "rows": [row], "absent": []}}
    missed = {"markers": {"prefix": "AGENTTMP_", "globs": ["AGENTTMP_*", name],
                          "rows": [], "absent": [name]}}
    assert _merge_markers([missed, held], 2)["absent"] == [], "one repeat held it"
    assert _merge_markers([missed, missed], 2)["absent"] == [name], "none did"


@check("probe writes a bracketed name as the trace has it, a numbered one escaped, and each closes the window")
def _(report):
    """What `probe` prints is what to paste: a name with no number as it is,
    since a name matches itself, and one with a number as a GLOB with its own
    `[` escaped, `[[]render] Frame-*`. Each, pasted as the end anchor, closes
    the window where that slice first ends (#1012)."""
    import io
    from .analyze import _resolve_process, _setup_context
    from .main import _anchor_candidates, _probe_slices
    from .tp import TraceSession
    with tempfile.TemporaryDirectory() as tmp:
        trace = Path(tmp) / "bracketed.perfetto-trace"
        trace.write_bytes(fixture.bracketed())
        with TraceSession(trace, _binary) as tp:
            upid = _resolve_process(tp, "com.example.app", str(trace))[0]["upid"]
            _probe_slices(tp, upid)
            out = io.StringIO()
            with contextlib.redirect_stdout(out):
                _anchor_candidates(tp, upid)
            shown = [line.split("|")[1].strip() for line in out.getvalue().splitlines()
                     if line.startswith("| ") and "---" not in line][1:]
            began = tp.query("SELECT start_ts FROM trace_bounds")[0]["start_ts"]
            closed = {}
            for name in shown:
                bounds = _setup_context(tp, Config(_bracketed_config(name)), upid)
                closed[name] = round((bounds["ts_end"] - began) / 1e6, 1)
    assert {fixture.BRACKET_DRAW, "[[]render] Frame-*", fixture.BRACKET_END} <= set(shown), shown
    assert "[`, `*` or `?` of the name's own is written `[[]`" in out.getvalue(), out.getvalue()
    # Where the first of each ends: the window opens with `AppStart` at 0.
    want = {fixture.BRACKET_DRAW: 80.0, "[[]render] Frame-*": 65.0,
            fixture.BRACKET_END: float(fixture.BRACKET_END_MS)}
    assert {n: closed[n] for n in want} == want, closed


@check("an anchor that matched nothing is offered the trace's names in a form that matches")
def _(report):
    """The warning names what the trace holds that reads like the anchor, to
    be pasted in its place; a name with a number and a bracket is offered
    escaped, as `probe` would print it (#1012)."""
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp) / "bracketed.perfetto-trace"
        path.write_bytes(fixture.bracketed())
        w = _analyze(path, Config(_bracketed_config("[render] Frame")))["window"]
    assert w["end_anchor"]["matches"] == 0, w["end_anchor"]
    assert w["end_anchor"].get("near", [])[:1] == ["[[]render] Frame-*"], w["end_anchor"]


@check("a project's own bracketed name keeps its number, and a mask written as a name matches it")
def _(report):
    """Two more places held a written name against the trace's as a GLOB
    alone (#1012). The fold that writes a pool's `worker-3` as `worker-#`
    leaves the names `domains` lists as they are, and a bracketed one was
    folded. And a detector's mask the config sets to a slice's name, which
    `names` reads as the detectors do, matched nothing."""
    from .analyze import _resolve_process, _setup_context
    from .main import _name_coverage
    from .tp import TraceSession
    with tempfile.TemporaryDirectory() as tmp:
        trace = Path(tmp) / "bracketed.perfetto-trace"
        trace.write_bytes(fixture.bracketed())
        with TraceSession(trace, _binary) as tp:
            upid = _resolve_process(tp, "com.example.app", str(trace))[0]["upid"]
            _setup_context(tp, Config(_bracketed_config(domains=("[render] Frame-10",))), upid)
            folded = {r["name"]: r["family"] for r in tp.query("SELECT name, family FROM _name_family")}
            covered, _ = _name_coverage(tp, upid, [("mask", "name", fixture.BRACKET_DRAW)])
    assert "[render] Frame-10" not in folded, f"the config's own name, folded: {folded}"
    assert folded.get("[render] Frame-11") == "[render] Frame-#", folded
    assert covered.get(fixture.BRACKET_DRAW) == {"mask"}, dict(covered)


@logic("every mask a detector's query holds a name against matches that name as well as its GLOB")
def _(report):
    """The detectors' masks are the config's to change, and a mask set to a
    slice's name, brackets and all, has to match it as the anchors do: a
    `GLOB '{{param}}'` in a query goes with `= '{{param}}'` (#1012)."""
    from .analyze import DETECTOR_DIR
    alone = []
    for path in sorted([*DETECTOR_DIR.glob("*.sql"), DETECTOR_DIR.parent / "context.sql"]):
        text = " ".join(path.read_text(encoding="utf-8").split())
        for m in re.finditer(r"([\w.]+) GLOB '\{\{(\w+)\}\}'", text):
            col, param = m.groups()
            if f"{col} = '{{{{{param}}}}}' OR {col} GLOB" not in text:
                alone.append(f"{path.name}: {m.group(0)}")
    assert not alone, f"held against a GLOB alone: {alone}"


@logic("a code string that is the anchor, brackets and all, is a name the code writes")
def _(report):
    """The check before recording holds an anchor against the strings of the
    code. As a GLOB, `Feed[main] shown` was not the string `"Feed[main]
    shown"`, and the anchor the code writes was said to be written nowhere,
    with that very string offered in its place (#1012)."""
    from . import anchors
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        src = root / "app/src/main/java/Feed.kt"
        src.parent.mkdir(parents=True)
        src.write_text('object Feed { const val SHOWN = "Feed[main] shown" }\n', encoding="utf-8")
        missing = anchors.unwritten(root, ["Feed[main] shown"], "AGENTTMP_")
    assert missing == {}, missing


@check("async sections stay out of every detector")
def _(report):
    # They have no thread to be counted under. A detector that shows one has
    # started reading the process's tracks as a thread's, and its sums are
    # wrong by that section's length — see ASYNC_SLICES in fixture.py.
    for name, *_ in fixture.ASYNC_SLICES:
        no_slice_named(report, name)


@check("a contention row names both sides of the lock in the checkout")
def _(report):
    """The frames were in the evidence all along; the file was not.

    On a real hunt the subagent spent forty-six percent of its window
    reading the application to find `StoreRepository.update`,
    whose file name sat in the contention slice it had just been shown.
    `analyze` places both frames now: the owner, and the method that waited
    — with the line the runtime had, or the declaration's when a release
    build stripped it. A class named by `main_thread_block` is placed the
    same way.
    """
    import copy
    from . import place
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        (root / "build.gradle.kts").write_text("", encoding="utf-8")
        src = root / "app/src/main/java/com/example"
        src.mkdir(parents=True)
        (root / "app/build.gradle.kts").write_text("", encoding="utf-8")
        (src / "Store.java").write_text(
            "package com.example;\n"
            "public class Store {\n"
            "    public void put(String key) { get(); }\n"
            "    public Object get() { return null; }\n"
            "}\n", encoding="utf-8")
        rep = copy.deepcopy(report)
        placed = place.annotate(rep, root)
    assert placed >= 1, "the fixture's contention row was not placed"
    row = one_row(rep, "monitor_contention", "LockWaiter")
    roles = {p["role"]: p for p in row["places"]}
    assert roles["owner"]["file"] == "app/src/main/java/com/example/Store.java", roles
    assert roles["owner"]["line"] == 41, "the runtime's own line is kept as is"
    # `(:-1)`: no file and no line from the runtime. The class names the
    # file, and the declaration is the line — not the call inside `put`.
    assert roles["blocked"]["file"] == roles["owner"]["file"], roles
    assert roles["blocked"]["line"] == 4, roles
    assert row["code"] == "owner at Store.java:41 · blocked at Store.java:4", row["code"]
    # And the same report against a checkout with nothing of the sort says
    # nothing rather than guessing.
    with tempfile.TemporaryDirectory() as tmp:
        bare = copy.deepcopy(report)
        assert place.annotate(bare, Path(tmp)) == 0
    assert "code" not in one_row(bare, "monitor_contention", "LockWaiter")


@check("R8 mapping: a minified build's lock is placed by its real names")
def _(report):
    """The same lock from a build R8 minified, placed as the named build's is.

    ART writes the lock's two frames as R8 named them, and trace_processor
    never sees them: `analyze` retraces them with `project.mapping`. The
    owner's line is R8's, 3, and comes back as 41; the waiter has none, as on
    a build R8 left without a line table, and lands on `get`'s declaration.
    """
    import copy
    from . import place
    minified = ("monitor contention with owner Thread-3 (4455) at void "
                "a.a.b(java.lang.String)(SourceFile:3) waiters=0 blocking from "
                "java.lang.Object a.a.a()(SourceFile:-1)")
    rep = copy.deepcopy(report)
    row = one_row(rep, "monitor_contention", "LockWaiter")
    row["detail"] = minified
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        src = root / "app/src/main/java/com/example"
        src.mkdir(parents=True)
        (src / "Store.java").write_text(
            "package com.example;\n"
            "public class Store {\n"
            "    public void put(String key) { get(); }\n"
            "    public Object get() { return null; }\n"
            "}\n", encoding="utf-8")
        mapping = root / "mapping.txt"
        mapping.write_text(
            "com.example.Store -> a.a:\n"
            '# {"id":"sourceFile","fileName":"Store.java"}\n'
            "    1:5:void put(java.lang.String):39:43 -> b\n"
            "    1:2:java.lang.Object get():4:5 -> a\n", encoding="utf-8")
        place.annotate(rep, root, mapping)
    row = one_row(rep, "monitor_contention", "LockWaiter")
    assert row["code"] == "owner at Store.java:41 · blocked at Store.java:4", row.get("code")
    assert [p["symbol"] for p in row["places"]] == [
        "com.example.Store.put", "com.example.Store.get"], row["places"]
    assert row["detail"] == minified, "the evidence stays as the runtime wrote it"
    assert rep["retrace"] == {"frames": 2, "outside": 0}, rep.get("retrace")


@check("every shipped detector ran, and every one fired")
def _(report):
    # Counted rather than written down. The fixture's promise is that it plants
    # a problem for each detector, and a detector added to sql/detectors/ needs
    # no registration in code — a number here would quietly turn both of those
    # into "for the six that existed when this line was written".
    # The detectors of a debugging recording are left out of the fixture's
    # report, an ordinary recording's, and not as turned off; on a recording
    # made with them they run and fire too.
    s = report["summary"]
    debugging = _debugging_only()
    assert s["detectors_run"] == _shipped() - len(debugging), s
    assert not debugging & set(s["absent_ids"]), (debugging, s["absent_ids"])
    expected = _shipped() - len(debugging) - len(SILENT_ON_FIXTURE)
    assert s["detectors_fired"] == expected, (s["fired_ids"], SILENT_ON_FIXTURE)
    recomposed = _recorded(in_process=True, recompose=True)["summary"]
    assert debugging <= set(recomposed["fired_ids"]), (debugging, recomposed["fired_ids"])
    for detector, why in SILENT_ON_FIXTURE.items():
        assert detector not in s["fired_ids"], (
            f"{detector} fired after all — it is excused because {why}, and "
            f"that reason no longer holds")


@check("every detector's rows hold the columns its header explains, and no other")
def _(report):
    # `echolot explain` says what each column of a detector's rows means, from
    # the `@column` lines in its header (#494). Those are words beside a query,
    # and nothing else ties the two: a column the query gained would reach the
    # report with nobody saying what it is, and one it lost would go on being
    # explained. Held against the rows themselves, on the one trace where
    # every detector has some; anr_risk's need its bar lowered to the
    # fixture's size. What the report adds to a row after the query — the
    # place in the code, the samples, a merge's bookkeeping — is not the
    # query's, and not counted.
    from .analyze import DETECTOR_DIR
    from .render import GATES, HIDDEN
    from .tp import load_detectors

    # A gate column is the query's own, hidden from the tables only.
    added = (HIDDEN - GATES) | {"code", "runs"}
    lowered = _lowered_bar()
    debugging = _debugging_only()
    for d in load_detectors(DETECTOR_DIR):
        got = rows(_recorded(in_process=True, recompose=True) if d.id in debugging
                   else lowered if d.id in SILENT_ON_FIXTURE else report, d.id)
        assert got, f"{d.id}: no rows on the fixture to hold its columns against"
        returned = list(dict.fromkeys(k for r in got for k in r if k not in added))
        assert set(returned) == set(d.columns), (
            f"{d.id}: the query returns {returned}, the header explains "
            f"{list(d.columns)}")


# --- where the window went --------------------------------------------------

@check("the window budget adds up to the window, exactly")
def _(report):
    # The property that makes it a budget rather than four numbers. Every part
    # is a sum over `_tstate_win`, which is already clipped to the window, so
    # the parts cannot exceed the whole — and if they ever fall short, the
    # thread was not there for all of it and the report says so instead of
    # quietly showing shares of a smaller total.
    b = report["window"]["main_thread"]
    assert b["window_ms"] == report["window"]["duration_ms"], b
    assert b["accounted_ms"] == b["window_ms"], (
        f"the parts do not make the whole: {b}")
    assert b["accounted_pct"] == 100.0, b


@check("the window budget is the main thread and nothing else")
def _(report):
    # The time on a CPU is read out of the fixture's own scheduler table
    # rather than copied from it as a constant. The tempting wrong version of
    # this budget — adding up `main_thread_block` self times — would count
    # other threads' work and nested slices twice, and only the planted
    # schedule can tell the two apart.
    #
    # Derived rather than hardcoded because the main thread's schedule is
    # shared ground: a change made for another detector moves these numbers
    # legitimately, and a constant here would turn that into a failure about
    # nothing. What must not move is that the budget equals what the scheduler
    # was told to do.
    window_start, window_end = 100.0, 1105.0
    on_cpu = sum(
        min(end, window_end) - max(start, window_start)
        for _cpu, tid, start, end, _after in fixture.SCHED
        if tid == fixture.TID_MAIN
        and start < window_end and end > window_start)

    b = report["window"]["main_thread"]
    assert b["on_cpu"] == round(on_cpu, 2), (
        f"the budget says {b['on_cpu']} ms on a CPU, the fixture's schedule "
        f"says {on_cpu}: {b}")
    assert b["waiting_for_cpu"] == 0.0, (
        f"the main thread is never preempted in this fixture: {b}")
    assert b["other"] == 0, (
        f"a state nothing recognised reached the budget: {b}")


@check("the findings' share of the window counts every detector, once")
def _(report):
    # Each detector's `@intervals` query runs on whatever trace_processor this
    # machine has. One that stopped running there leaves the share short by
    # its rows, and the report only names it — here it is a failure, where
    # an upgrade that broke it is found out.
    b = report["window"]["main_thread"]
    assert b.get("in_rows_uncounted") == [], (
        f"{b.get('in_rows_uncounted')} could not place their rows on the main "
        f"thread's timeline; stderr of the analysis says why: {b}")
    # The fixture's findings on the main thread, each moment once. `AppStart`
    # spans the window and is not a finding about it, so the share stays
    # clear of the whole.
    assert 0 < b["in_rows_ms"] < b["window_ms"], b
    assert b["in_rows_pct"] == round(
        b["in_rows_ms"] / b["window_ms"] * 100, 1), b


# Detectors whose `max_ms` is the length of the longest occurrence their
# `@longest` names, so that the place a link opens is the number the row
# prints (#132). `frame_jank`'s is the frame that overran its deadline the
# most, and its `max_ms` the overrun; `anr_risk` holds no stall here.
_LONGEST_IS_MAX = ("binder_txn", "gc_pressure", "io_wait", "main_thread_block",
                   "main_thread_outlier", "monitor_contention", "runnable_starvation")


@check("timeline: every row of a detector with `@longest` says where its longest occurrence is")
def _(report):
    # The place a report's link opens (#132): `at`, in the trace's own
    # nanoseconds, inside the trace, and as long as the row's `max_ms` says
    # its longest is. A query that stopped finding its way back from a row to
    # its occurrence leaves the row with no link, and is a failure here.
    from .analyze import DETECTOR_DIR
    from .tp import load_detectors
    placed = {d.id for d in load_detectors(DETECTOR_DIR) if d.longest_sql}
    assert set(_LONGEST_IS_MAX) | {"frame_jank", "anr_risk"} <= placed, sorted(placed)
    w = report["window"]
    seen = set()
    for det in report["detectors"]:
        if det["id"] not in placed:
            assert all("at" not in r for r in det["rows"]), det["id"]
            continue
        for row in det["rows"]:
            at = row.get("at")
            assert isinstance(at, dict), (det["id"], row.get("location"), "has no place")
            assert isinstance(at["ts"], int) and isinstance(at["dur"], int) and at["dur"] > 0, at
            assert at["ts"] < w["ts_end"] and at["ts"] + at["dur"] > w["ts_start"], (det["id"], at, w)
            if det["id"] in _LONGEST_IS_MAX:
                assert abs(at["dur"] / 1e6 - row["max_ms"]) <= 0.01, (det["id"], row["location"], at, row["max_ms"])
            if "tid" in at:
                assert at.get("thread"), (det["id"], at)
            seen.add(det["id"])
    assert set(_LONGEST_IS_MAX) | {"frame_jank"} <= seen, sorted(seen)
    # The main thread of the window, whose track its link shows first.
    assert w.get("main_thread_name") == fixture.THREADS[fixture.TID_MAIN], w.get("main_thread_name")


@check("a detector of more than 500 rows keeps each row's place and counts in the findings' share")
def _(report):
    # `_rows`, what every query after a detector's first reads, was one
    # SELECT per row joined by UNION ALL, and SQLite refuses more than 500
    # terms there (#1384): a busy trace's `main_thread_block` lost `@longest`
    # and `@intervals` both, its rows had no link and its time left the
    # findings' share. Here 520 pieces of 17 ms, each a row over the bar.
    from .config import Config
    n = 520
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp) / "many.perfetto-trace"
        path.write_bytes(fixture.many_rows(n))
        rep = _analyze(path, Config(FIXTURE_CONFIG))
    det = next(d for d in rep["detectors"] if d["id"] == "main_thread_block")
    assert det["error"] is None, det["error"]
    rows = {r["location"]: r for r in det["rows"]}
    pieces = [f"Work.{a}{b}" for a in "abcdefghijklmnopqrstuvwxyz"
              for b in "abcdefghijklmnopqrstuvwxyz"][:n]
    assert set(pieces) <= set(rows), sorted(set(pieces) - set(rows))[:5]
    for i, name in enumerate(pieces):
        at = rows[name].get("at")
        assert at and at["ts"] == fixture.ms(101 + 17 * i) and at["dur"] == 17_000_000, \
            (name, at)
    b = rep["window"]["main_thread"]
    assert b.get("in_rows_uncounted") == [], b.get("in_rows_uncounted")


@logic("timeline: `@longest` decides no row, and is no part of what `compare` holds a detector to")
def _(report):
    # Its rows and numbers are the first query's: written into a detector,
    # the fourth query leaves its `sha` as it was, so a report from before it
    # keeps its verdicts in `compare` (#507, #132).
    from dataclasses import replace
    from .analyze import DETECTOR_DIR
    from .tp import load_detectors
    for d in load_detectors(DETECTOR_DIR):
        if d.longest_sql:
            assert replace(d, longest_sql="").sha == d.sha, d.id


@check("timeline: a set opens each row on the repeat whose longest occurrence it is, and the row under the bar nowhere")
def _(report):
    # Three repeats of the fixture, the second's longest binder transaction
    # made the longest of the three: the merged row's `max_ms` is that
    # repeat's, and so is its place, with the repeat's index in `traces`.
    import copy
    from . import report as report_mod
    runs = [copy.deepcopy(report) for _ in range(3)]
    for i, run in enumerate(runs):
        run["trace"] = f"run{i}.perfetto-trace"
        det = next(d for d in run["detectors"] if d["id"] == "binder_txn")
        det["rows"][0]["max_ms"] += 10.0 if i == 1 else 0.0
        det["rows"][0]["at"]["ts"] += i
    merged = report_mod.aggregate(runs)
    row = next(d for d in merged["detectors"] if d["id"] == "binder_txn")["rows"][0]
    original = next(d for d in report["detectors"] if d["id"] == "binder_txn")["rows"][0]
    assert row["at"]["run"] == 1 and row["at"]["ts"] == original["at"]["ts"] + 1, row["at"]
    assert merged["traces"][row["at"]["run"]] == "run1.perfetto-trace", merged["traces"]
    # The repeats handed to the merge are not written into.
    assert all("run" not in r.get("at", {}) for run in runs for d in run["detectors"] for r in d["rows"])
    for det in merged["detectors"]:
        assert all("at" not in r for r in (det.get("below") or {}).get("rows") or []), det["id"]


@check("timeline: report.md links the window and each row to Perfetto UI, the same text for the same set")
def _(report):
    # The trace has no address a browser can fetch, so the link opens the UI
    # on the moment and the trace is opened there; the UI zooms to `visStart`
    # and `visEnd` and pins the thread. Nothing in it is of this machine or
    # this run (#132).
    import copy
    from urllib.parse import unquote
    from . import render, timeline
    text = render.to_markdown(copy.deepcopy(report))
    assert text == render.to_markdown(copy.deepcopy(report))
    w = report["window"]
    window = f"{timeline.UI}/#!/?visStart={w['ts_start']}&visEnd={w['ts_end']}&startupCommands="
    assert window in text, text[:600]
    pin = f'"^{fixture.THREADS[fixture.TID_MAIN].replace(".", chr(92) + ".")} {fixture.TID_MAIN}$"'
    assert pin.replace(chr(92), chr(92) * 2) in unquote(text), "the main thread is pinned by its track's title"
    assert timeline.HOW in text
    found = timeline.moments(report)
    for det in report["detectors"]:
        mine = timeline.of_detector(found, det["id"])
        assert len(mine) == min(timeline.PER_DETECTOR, sum(1 for r in det["rows"] if "at" in r)), det["id"]
        for _, m in mine:
            assert f"({timeline.url(m)})" in text, (det["id"], m)
    assert "127.0.0.1" not in text and "localhost" not in text


@logic("a detector's own tables are named after it, written over each run, "
       "and read by none other")
def _(report):
    # A first query that finds its pieces in steps writes them down once, and
    # its `@intervals` reads them rather than taking the steps again (#490).
    # Every shipped detector that does so reads its tables there; and the
    # three ways a table could go wrong are refused as the file is read.
    from .analyze import DETECTOR_DIR
    from .tp import Detector, load_detectors
    writers = [d for d in load_detectors(DETECTOR_DIR) if d.tables]
    assert writers, "no shipped detector writes its pieces down"
    for d in writers:
        assert any(t in d.intervals_sql for t in d.tables), (d.id, d.tables)
    head = "-- @id: own\n-- @title: Own\n\n"
    rows = "SELECT name AS location FROM {t} LIMIT 20;\n"
    cases = {
        "_slice_win": ("CREATE OR REPLACE PERFETTO TABLE _slice_win AS SELECT 1 AS x;\n"
                       + rows.format(t="_slice_win")),
        "CREATE OR REPLACE": ("CREATE PERFETTO TABLE _det_own AS SELECT 'a' AS name;\n"
                              + rows.format(t="_det_own")),
        "does not write": ("CREATE OR REPLACE PERFETTO TABLE _det_own AS SELECT 'a' AS name;\n"
                           + rows.format(t="_det_own")
                           + "\n-- @intervals\nSELECT ts, dur FROM _det_other;\n"),
    }
    with tempfile.TemporaryDirectory() as tmp:
        for said, body in cases.items():
            path = Path(tmp) / "own.sql"
            path.write_text(head + body, encoding="utf-8")
            try:
                Detector.from_file(path)
            except ValueError as e:
                assert said in str(e), (said, str(e))
            else:
                raise AssertionError(f"read without a word: {body!r}")
        # A sentence about a table is not one, and a name of its own is.
        path = Path(tmp) / "own.sql"
        path.write_text(head + "-- not CREATE PERFETTO TABLE _det_other, nor _det_x\n"
                        "CREATE OR REPLACE PERFETTO TABLE _det_own_part AS "
                        "SELECT 'a' AS name;\n" + rows.format(t="_det_own_part"),
                        encoding="utf-8")
        assert Detector.from_file(path).tables == ("_det_own_part",)


@logic("a detector's own SPAN_JOIN is dropped before it is written, and named after it")
def _(report):
    # `monitor_contention` and `main_thread_waits` split their waits by the
    # other thread's states with a SPAN_JOIN of their own (#417, #418). A
    # virtual table has no OR REPLACE, and the first query runs again in the
    # session: without the drop in front, the second run fails.
    from .analyze import DETECTOR_DIR
    from .tp import Detector, load_detectors
    shipped = {d.id: d.tables for d in load_detectors(DETECTOR_DIR)}
    assert "_det_monitor_contention_held" in shipped["monitor_contention"], shipped
    assert "_det_main_thread_waits_by" in shipped["main_thread_waits"], shipped
    head = "-- @id: own\n-- @title: Own\n\n"
    table = "CREATE OR REPLACE PERFETTO TABLE _det_own AS SELECT 1 AS p, 0 AS ts, 1 AS dur;\n"
    join = "CREATE VIRTUAL TABLE {t} USING SPAN_JOIN(_det_own PARTITIONED p, _tstate_win PARTITIONED p);\n"
    rows = "SELECT 'a' AS location FROM {t} LIMIT 20;\n"
    cases = {
        "is not dropped before it is written": table + join.format(t="_det_own_by")
        + rows.format(t="_det_own_by"),
        "named after it": table + "DROP TABLE IF EXISTS _det_other;\n"
        + join.format(t="_det_other") + rows.format(t="_det_other"),
    }
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp) / "own.sql"
        for said, body in cases.items():
            path.write_text(head + body, encoding="utf-8")
            try:
                Detector.from_file(path)
            except ValueError as e:
                assert said in str(e), (said, str(e))
            else:
                raise AssertionError(f"read without a word: {body!r}")
        path.write_text(head + table + "DROP TABLE IF EXISTS _det_own_by;\n"
                        + join.format(t="_det_own_by") + rows.format(t="_det_own_by"),
                        encoding="utf-8")
        assert Detector.from_file(path).tables == ("_det_own", "_det_own_by")


@logic("every SPAN_JOIN the package ships is dropped first, partitioned alike, "
       "and says why its inputs do not overlap")
def _(report):
    # The window's and the environment's scripts as well as the detectors':
    # `Detector.from_file` reads only a detector's. Advisories are the test's
    # to report, not this claim's.
    from . import sqllint
    errors = [str(f) for f in sqllint.lint_tree() if f.error]
    assert not errors, "\n".join(errors)


@check("slices outside the window stayed out of the report")
def _(report):
    no_slice_named(report, "Bootstrap_OUTSIDE")   # 50 ms before the window
    no_slice_named(report, "After_OUTSIDE")       # 200 ms after the window


@check("startup: Perfetto's own account of the launch, set against the window")
def _(report):
    # system_server's launch runs from 40 to the first frame at 1105, and
    # the main thread ran bindApplication, activityStart and activityResume
    # inside it: cold, 1065 ms. It began 60 ms before the window and ended
    # with it. Every moment of it has a reason: bindApplication's 98 ms, the
    # 60 ms the main thread waited for the disk, the 10 ms before the main
    # thread ran at all, and so on down to the activity's 3 ms each.
    s = report["window"]["startup"]
    assert (s["type"], s["dur_ms"]) == ("cold", 1065.0), s
    assert (s["from_window_start_ms"], s["from_window_end_ms"], s["in_window_ms"]) \
        == (-60.0, 0.0, 1005.0), s
    r = s["reasons"]
    assert (r["bind_application"], r["io"], r["launch_delay"],
            r["activity_start"], r["activity_resume"]) == (98.0, 60.0, 10.0, 3.0, 3.0), r
    assert round(sum(r.values()), 2) == s["dur_ms"], f"not every moment has a reason: {r}"


# --- the platform state ----------------------------------------------------
#
# Not findings: the denominator under every duration above. Each check is
# arithmetic over numbers fixture.py planted, so a wrong answer here is a
# wrong answer, not a judgement call about a threshold.

@check("clock: weighted by the cores this app actually held")
def _(report):
    cpu = report["environment"]["cpu"]
    # 1915 ms on a CPU inside the window, of which 417 ms on CPU 0 after it
    # doubled at ms 600: (1498 × 1000 + 417 × 2000) / 1915.
    assert cpu["on_cpu_ms"] == 1915.0, cpu
    assert cpu["mean_mhz"] == 1217.8, cpu
    assert cpu["max_mhz"] == 2000.0, cpu


@check("clock: a core nothing of ours ran on is not part of the answer")
def _(report):
    # CPU 9 sits at 300 MHz for the whole trace and never runs a thread of
    # ours. Averaging the CPU tracks instead of weighting by our own on-CPU
    # time would report 930 MHz and a minimum of 300 — a true statement about
    # the device and a false one about this app.
    cpu = report["environment"]["cpu"]
    assert cpu["min_mhz"] == 1000.0, (
        f"300 MHz reached the answer from a core we never ran on: {cpu}")
    assert cpu["measured_ms"] == cpu["on_cpu_ms"], (
        f"every core here carries a frequency, so all on-CPU time is "
        f"measured: {cpu}")


@check("clock: the sample that opens the window was emitted before it")
def _(report):
    # Every CPU's first sample is at ms 0 and the window opens at 100. Read
    # with the window applied first, there would be no frequency for the
    # beginning of the scenario and the coverage below would fall short.
    cpu = report["environment"]["cpu"]
    assert cpu["measured_ms"] == 1915.0, (
        f"the pre-window sample did not carry into the window: {cpu}")


@check("thermal: hot is reported, throttled is not claimed")
def _(report):
    t = report["environment"]["thermal"]
    assert t["max_celsius"] == 61.5, (
        f"80 °C is in the trace 95 ms after the window closes and is none of "
        f"the scenario's business: {t}")
    assert t["hottest_zone"] == "cpu-therm", t
    # The cooling device is present and idle through the window, and rises
    # only afterwards. Present must not read as active.
    assert t["throttled"] is False, (
        f"a cooling device sitting at zero is not throttling: {t}")


@check("memory: the low-water mark inside the window, and what the faults cost")
def _(report):
    m = report["environment"]["memory"]
    assert m["available_mb_min"] == 1536.0, (
        f"the 100 MB sample lands after the window closes: {m}")
    # A running total: 1250 at ms 900 against 1000 at ms 200.
    assert m["major_faults"] == 250, m


@check("cores: the app's CPU time by the kind of core it ran on, from the topology "
       "at the head of the recording")
def _(report):
    """The fixture's `linux.system_info` packet makes CPUs 0–3 little, 4–7
    medium and 8–9 big (#1022). The app's 1915 ms on a CPU in the window,
    the clock's own, split 1285 / 570 / 60; and how busy each kind was,
    anything at all on it: little 1285 ms of 4 × 1005, the other app's 500
    ms on CPU 5 beside the app's on the medium ones."""
    from . import report as report_mod
    cores = report["environment"]["cores"]["kinds"]
    assert list(cores) == ["little", "medium", "big"], cores
    assert [(k["cpus"], k["app_ms"], k["app_pct"], k["busy_pct"]) for k in cores.values()] == [
        (4, 1285.0, 67.1, 32.0), (4, 570.0, 29.8, 26.6), (2, 60.0, 3.1, 3.0)], cores
    assert sum(k["app_ms"] for k in cores.values()) == report["environment"]["cpu"]["on_cpu_ms"]
    head = report_mod.to_markdown(report)
    assert ("Cores: of the app's CPU time, 3% on big (2 cores, busy 3% of the window), "
            "30% on medium (4 cores, busy 27% of the window), 67% on little "
            "(4 cores, busy 32% of the window).") in head, head[:1500]


@check("cores: a recording without the topology says nothing of them, and is "
       "recorded alike as far as compare goes")
def _(report):
    """Every trace `collect` recorded before it asked for `linux.system_info`:
    trace_processor knows no kind of core there, so there is no split, and
    nothing in the header. The source is one packet at the head of the
    trace, before the scenario starts, so a comparison against a recording
    with it says nothing of it; another source missing beside it is still
    said."""
    from . import compare as compare_mod
    from . import report as report_mod
    old = _recorded(topology=False)
    assert old["environment"]["cores"] is None, old["environment"]["cores"]
    assert "cores" not in old["environment"]["missing"], old["environment"]["missing"]
    assert "Cores:" not in report_mod.to_markdown(old)
    assert "linux.system_info" in report["recording"]["data_sources"], report["recording"]
    cmp = compare_mod.build(old, report, before_path="a.json", after_path="b.json")
    said = {w["id"]: w["text"] for w in cmp["warnings"]}
    assert not {"recording", "recording-mixed", "environment-cores"} & set(said), said
    older = _recorded(topology=False, frames=False)
    cmp = compare_mod.build(older, report, before_path="a.json", after_path="b.json")
    text = {w["id"]: w["text"] for w in cmp["warnings"]}.get("recording", "")
    assert "only after `android.surfaceflinger.frametimeline`" in text, cmp["warnings"]
    assert "system_info" not in text, text


@logic("compare: the app's CPU time gone to another kind of core is said beside the clock")
def _(report):
    """A tab switch that ran on the medium cluster against the same switch
    on the big core: the clock can hold while the work moved (#1022). 20
    points of the app's CPU time to another kind is a warning; the few
    points repeats differ by are not, and a side without the split is
    nothing to set against."""
    from . import compare as compare_mod

    def ran(big: float, medium: float, little: float) -> dict:
        return {"cores": {"kinds": {
            "little": {"cpus": 4, "app_pct": little}, "medium": {"cpus": 3, "app_pct": medium},
            "big": {"cpus": 1, "app_pct": big}}, "runs": "4/4"}}

    def said(eb: dict, ea: dict) -> list[str]:
        before = _side_with({"main_thread_block": SLOWER[0]}, environment=eb)
        after = _side_with({"main_thread_block": SLOWER[1]}, environment=ea)
        cmp = compare_mod.build(before, after, before_path="a.json", after_path="b.json")
        return [w["text"] for w in cmp["warnings"] if w["id"] == "environment-cores"]
    moved = said(ran(90.0, 7.0, 3.0), ran(4.0, 93.0, 3.0))
    assert len(moved) == 1 and ("big 90% before and 4% after, medium 7% before and 93% "
                                "after — 86 points went to another kind") in moved[0], moved
    assert not said(ran(90.0, 7.0, 3.0), ran(82.0, 14.0, 4.0))
    assert not said({}, ran(4.0, 93.0, 3.0))


@check("platform state: not recorded reads as unknown, never as steady")
def _(report):
    # The whole point of the block. A trace taken without those data sources
    # — anything recorded before echolot asked for them — must come back with
    # the three facts named as missing rather than as zeroes, because
    # `compare` decides whether it may trust its own table on this.
    bare = _recorded(environment=False)
    env = bare["environment"]
    assert env["missing"] == ["cpu", "memory", "thermal"], env
    assert env["cpu"] is None and env["thermal"] is None, env
    # The rest of the report is unaffected: platform state is context, and its
    # absence costs two findings only. `io_wait` and `main_thread_kernel_waits`
    # read the disk flag from `sched/sched_blocked_reason`, one of the events
    # such a recording leaves out, so both go silent rather than guess; every
    # other detector fires as before.
    flagged = ("io_wait", "main_thread_kernel_waits")
    for d in bare["detectors"]:
        if d["id"] in flagged:
            assert not d["rows"] and not d.get("error"), d
    assert bare["summary"]["fired_ids"] == [
        d for d in report["summary"]["fired_ids"] if d not in flagged], (
        bare["summary"]["fired_ids"], report["summary"]["fired_ids"])


@check("callstack samples: this process's, inside the window, with a stack or without")
def _(report):
    # The default recording has no sampler, and the report says nothing about
    # one: `None`, which is an answer, never a missing device state.
    env = report["environment"]
    assert env["sampling"] is None, env["sampling"]
    assert "sampling" not in env["missing"], env["missing"]
    # The same trace with the sampler behind it. 46 samples of ours inside
    # the window, 30 of the worker's and 16 of BlockingIO-1's, the worker's
    # first two without a stack; the main thread's four fall before and after
    # it, and the other app's three are not ours. The rate is the recording's
    # own, read back from the config in the trace.
    # The app's eight methods on those stacks came back by name, so nothing is
    # said about names.
    sampled = sampled_report()
    s = sampled["environment"]["sampling"]
    assert s == {"hz": 100, "started": True, "samples": 46, "with_stack": 44,
                 "names": {"methods": 8, "minified": 0}}, s
    # Samples are context, like the clock. They name what ran in a blind spot
    # and move nothing else: no row comes or goes, and no number changes.
    assert [_unsampled(d["rows"]) for d in sampled["detectors"]] == \
        [d["rows"] for d in report["detectors"]], "the samples changed a row"


def _unsampled(found: list[dict]) -> list[dict]:
    """Rows as a trace without samples gives them: `stacks`, its words and
    `functions` gone."""
    out = []
    for row in found:
        row = dict(row)
        row.pop("functions", None)
        if row.pop("stacks", None) is not None:
            row["detail"] = str(row["detail"]).split(" · ", 1)[0]
        out.append(row)
    return out


# --- detectors -------------------------------------------------------------

@check("main_thread_block: found the 120 ms, skipped the 5 ms")
def _(report):
    loc = locations(report, "main_thread_block")
    assert "collection_mapping" in loc, loc
    assert "quick_thing" not in loc, "a 5 ms slice must not clear a 16 ms bar"
    row = next(r for r in rows(report, "main_thread_block")
               if r["location"] == "collection_mapping")
    assert row["total_ms"] == 120.0, row
    assert row["self_ms"] == 120.0, f"no children — self equals total: {row}"


@check("main_thread_block: a wrapper's self time is below its total")
def _(report):
    # AppStart runs for 1006 ms but holds every other slice of the window
    # inside it. It used to arrive in the report with its full 1006 ms
    # alongside its children, and the same time was counted twice. On a live
    # trace that duplicated a 355 ms frame three ways: doFrame →
    # doFrame-resynced → traversal, three rows about one event.
    row = next(r for r in rows(report, "main_thread_block")
               if r["location"] == "AppStart")
    assert row["total_ms"] == 1006.0, row
    assert row["self_ms"] < row["total_ms"], f"children not subtracted: {row}"
    assert row["self_ms"] == 101.0, f"1006 minus 905 ms of children: {row}"


@check("main_thread_block: self time never exceeds the window")
def _(report):
    # The defining property of self time: the terms do not overlap. If the sum
    # exceeds the window, double counting has crept back in somewhere.
    total_self = sum(r["self_ms"] for r in rows(report, "main_thread_block"))
    window = report["window"]["duration_ms"]
    assert total_self <= window, (
        f"self time sums to {total_self} ms against a {window} ms window"
    )


@check("app_init: the stretch after makeApplication, named where it can be")
def _(report):
    # The fixture's `bindApplication`: `makeApplication` ends at 108, and the
    # 91 ms to 199 are what the platform does not trace. Each Initializer is
    # a row of its own, a library's section is one, the three classes ART
    # initialized fold into one — the obfuscated `Lq3;` and the one inside
    # `Startup` included — and what no section holds is the 48 ms the
    # detector exists to say out loud.
    got = {r["location"]: r for r in rows(report, "app_init")}
    assert set(got) == {"(no section)", "Firebase", "WorkManagerInitializer",
                        "ProfileInstallerInitializer",
                        "class initialization (ART)"}, sorted(got)
    assert got["(no section)"]["total_ms"] == 48.0, got["(no section)"]
    assert got["WorkManagerInitializer"]["total_ms"] == 9.0, got
    assert got["class initialization (ART)"]["count"] == 3, got
    assert got["class initialization (ART)"]["total_ms"] == 2.6, got
    assert "Application.onCreate" in got["(no section)"]["detail"], got


@check("app_init: the wrapper, the part before, and another detector's name stay out")
def _(report):
    # `Startup` is androidx.startup's own wrapper, not work anybody can defer;
    # `makeApplication` is before the stretch; `binder transaction async` is a
    # name `binder_txn` speaks for, and one signal arrives under one heading.
    # Their time still counts as named: the 48 ms is what is left without it.
    loc = locations(report, "app_init")
    for name in ("Startup", "makeApplication", "binder transaction async"):
        assert name not in loc, f"{name} is not app_init's row: {loc}"


@check("binder_txn: fired on the long transaction, async does not count")
def _(report):
    row = only_row(report, "binder_txn")
    # The group fires because of the 25 ms one, but both synchronous
    # transactions go into the sum: 25 + 3. Showing "25 ms total" would
    # misstate the cost.
    assert row["max_ms"] == 25.0, row
    assert row["count"] == 2, f"both sync transactions belong to the group: {row}"
    assert row["total_ms"] == 28.0, row
    assert row["thread"] == "main thread", row


@check("binder_txn: the evidence says who answered the calls, and the method where it is named")
def _(report):
    # The two calls are the binder driver's events, and trace_processor ties
    # each to the thread that answered it; `android.binder` reads the process
    # off that, and the method off the AIDL slice system_server opened inside
    # its reply. The row used to say only which thread of the app waited.
    # Shares of the row's time, 25 and 3 of 28 ms; keystore2 names no
    # method, and its directory is left out (#514).
    row = only_row(report, "binder_txn")
    assert row["detail"] == ("main thread · to system_server "
                             "IPackageManager.getPackageInfo 89%, keystore2 11%"), row


# A cold start from its process's first section to its first frame, with
# the main thread waiting on binder in every part of it (#911).
LAUNCH_BINDER = {"project": {"package": "com.example.app", "process": "com.example.app"},
                 "scenario": {"name": "launch", "start": {"name": "ActivityThreadMain"},
                              "end": {"name": "Screen.firstFrame"}}}


def _launch_binder(made: bool = True) -> dict:
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp) / "launch.perfetto-trace"
        path.write_bytes(fixture.launch_binder(made=made))
        return _analyze(path, Config(LAUNCH_BINDER))


@check("binder_txn: the main thread's row says where in the launch its calls were made, "
       "the platform's own start apart")
def _(report):
    """Who answered did not say whose the call was. On eleven cold starts of
    Wikipedia's app the main thread's 70 ms of binder were 94% system_server's
    to answer, and an agent sent to place them could not find them in the
    app's code: a third were `attachApplication`, inside `ActivityThreadMain`,
    before any of it had loaded (#911). The row now says where each call was
    made, by the outermost of the platform's sections around it, and
    `bindApplication` is the platform's up to its `makeApplication`. A call
    the fixture makes inside `AppStart` alone is in none of them: an app's
    own section is looked through. A background thread's calls are not asked
    where, and the numbers are the slices' as before."""
    launch = _launch_binder()
    main = [r for r in rows(launch, "binder_txn") if r["thread"] == "main thread"]
    assert [(r["count"], r["total_ms"], r["phase"]) for r in main] == [
        (6, 80.0, "before the app's code 30%, Application 30%, activity 20%, "
                  "frames 15%, other 5%")], main
    pool = [r for r in rows(launch, "binder_txn") if r["thread"] == "background"]
    assert [r["phase"] for r in pool] == [None], pool
    assert only_row(report, "binder_txn")["phase"] == "other 100%", only_row(report, "binder_txn")


@check("binder_txn: without makeApplication in the trace, none of bindApplication is said to be the platform's")
def _(report):
    """`makeApplication` is where the app's own code starts inside
    `bindApplication`: the Application's constructor, then its providers and
    `Application.onCreate`. Without it in the trace nothing says where that
    is, and the platform's share is `ActivityThreadMain`'s alone: what the
    row calls the platform's has to be, or the app's cost is put down to
    the platform (#911)."""
    main = [r for r in rows(_launch_binder(made=False), "binder_txn")
            if r["thread"] == "main thread"]
    assert [r["phase"] for r in main] == [
        "before the app's code 25%, Application 35%, activity 20%, frames 15%, other 5%"], main


@check("binder_txn, gc_pressure: a trace with nothing behind the slices gives the same rows, without the evidence")
def _(report):
    # An older device, or a recording made by something else: the binder
    # slices came with no driver's events behind them, so no flow says who
    # answered, and the runtime wrote no heap counter, so the standard
    # library holds no collection. The modules load and are empty; the rows
    # are the slices' as they always were, and say only what the slices say.
    from .config import Config
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp) / "bare.perfetto-trace"
        path.write_bytes(fixture.build(answered=False, heap=False))
        bare = _analyze(path, Config(FIXTURE_CONFIG))

    def numbers(rep, det):
        return [{k: v for k, v in r.items() if k != "detail"} for r in rows(rep, det)]
    for det in ("binder_txn", "gc_pressure"):
        assert numbers(bare, det) == numbers(report, det), (det, rows(bare, det))
    assert [r["detail"] for r in rows(bare, "binder_txn")] == ["main thread"], rows(bare, "binder_txn")
    assert [r["detail"] for r in rows(bare, "gc_pressure")] == [None, None], rows(bare, "gc_pressure")
    # And the main thread's time behind the rows is the same: `@intervals`
    # finds the slices by the row's `thread`, whatever `detail` says.
    covered = ("in_rows_ms", "in_rows_pct", "in_rows_uncounted")
    assert ({k: bare["window"]["main_thread"].get(k) for k in covered}
            == {k: report["window"]["main_thread"].get(k) for k in covered}), bare["window"]["main_thread"]


# A call whose answering thread runs, waits on its own lock, calls another
# process and waits for a CPU (#1023).
BINDER_ANSWER = {"project": {"package": "com.example.app", "process": "com.example.app"},
                 "scenario": {"name": "answer", "start": {"name": "activityStart"},
                              "end": {"name": "Screen.firstFrame"}}}
BINDER_ANSWERED = ("answered: running 45%, waiting for a CPU 7%, waiting on its own lock 30%, "
                   "in another call 16%")


@check("binder_txn: the evidence says what the thread that answered the calls did with the time")
def _(report):
    """"to system_server 89%" reads as an expensive call; system_server
    asleep on a lock of its own for most of it says the call landed while it
    was busy, and the app's fix is another one, or none (#1023). Each reply
    is split by the answering thread's states and the innermost slice it had
    open, with `android.binder_breakdown`'s reasons, and the shares of the
    row's time follow who answered: on the scene, system_server's thread
    runs, sleeps in ART's two lock slices, sleeps in a call of its own to
    keystore2 and waits for a CPU. Only the app's transactions are split,
    not every one of the trace, and the module, read on the same trace,
    says the same of them. A thread the trace has no state for over part of
    a reply is `unknown` there; on the fixture, where no thread of
    system_server or keystore2 has a state, the row says nothing of them.
    A view that cuts the evidence keeps the shares."""
    from . import render as render_mod
    from .tp import TraceSession
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp) / "answer.perfetto-trace"
        path.write_bytes(fixture.binder_answer())
        got = _analyze(path, Config(BINDER_ANSWER))
        with TraceSession(path, _binary) as tp:
            tp.exec_script("INCLUDE PERFETTO MODULE android.binder_breakdown;")
            module = tp.query(
                "SELECT b.reason, SUM(b.dur) AS ns FROM android_binder_server_breakdown b "
                "JOIN android_binder_txns t USING (binder_txn_id) "
                f"WHERE t.client_tid = {fixture.TID_MAIN} GROUP BY b.reason ORDER BY b.reason")
    by_thread = {r["location"]: r for r in rows(got, "binder_txn")}
    main = by_thread["com.example.app"]
    assert (main["count"], main["total_ms"]) == (1, 50.0), main
    assert main["detail"] == ("main thread · to system_server "
                              f"IActivityManager.getContentProvider 100% · {BINDER_ANSWERED}"), main
    assert {r["reason"]: r["ns"] / 5e5 for r in module} == {
        "Running": 45, "R": 7, "monitor_contention": 30, "binder": 16}, module
    pool = by_thread["OkHttp Dispatch"]
    assert pool["detail"] == ("background · to system_server 100% · "
                              "answered: running 49%, unknown 49%"), pool
    assert "answered" not in only_row(report, "binder_txn")["detail"], only_row(report, "binder_txn")
    view = render_mod.detector_view(got, "binder_txn")
    line = next(ln for ln in view.splitlines() if ln.startswith("| com.example.app"))
    assert f"… · {BINDER_ANSWERED} |" in line, line


@check("binder_txn: who answered is a process, with the methods it was asked for inside its share")
def _(report):
    """With the `aidl` category in the recording, a call names its method,
    and counted by process and method together a Kiwix cold start's main
    thread read "to servicemanager 18%, system_server IWindowSession.relayout
    9%, …": the 88% system_server answered was spread over its methods, and
    the process asked for one came first. The shares are the processes', as
    without the category, and a process's two longest methods follow it in
    parentheses with their own shares of the row's time and how many more
    there were; a call that names no method is in its process's share alone.
    A process asked for one method says the two as one, as the fixture's
    row does. Without the category, the processes alone, and the same
    shares."""
    def detail(aidl: bool) -> str:
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "answer.perfetto-trace"
            path.write_bytes(fixture.binder_answer(aidl=aidl))
            return one_row(_analyze(path, Config(BINDER_ANSWER)), "binder_txn", "SyncWorker")["detail"]
    assert detail(True) == (
        "background · to system_server 80% (IWindowSession.relayout 48%, "
        "IActivityManager.attachApplication 16%, 1 more), keystore2 20%"), detail(True)
    assert detail(False) == "background · to system_server 80%, keystore2 20%", detail(False)
    assert only_row(report, "binder_txn")["detail"] == (
        "main thread · to system_server IPackageManager.getPackageInfo 89%, keystore2 11%")


@check("the async transaction is still visible as a long slice on main")
def _(report):
    # Dropping it from binder_txn does not mean hiding it: the user still sees
    # 40 ms on the main thread, and main_thread_block must say so.
    assert "binder transaction async" in locations(report, "main_thread_block")


@check("monitor_contention: a thread's blocks collapse into one row")
def _(report):
    # main has two blocks with DIFFERENT owners (tid 4201 and 4202). The tid
    # sits inside the slice name, so grouping by name would give two rows of 30
    # and 12 ms instead of one finding of 42. On a live trace 190 blocks
    # scattered exactly that way and the detector stayed silent.
    got = [r for r in rows(report, "monitor_contention")
           if r["location"] == "main"]
    assert len(got) == 1, f"the finding shattered across owners: {got}"
    assert got[0]["count"] == 2, got[0]
    assert got[0]["total_ms"] == 42.0, got[0]
    assert got[0]["max_ms"] == 30.0, got[0]
    # The evidence carries the name of the LONGEST block, with its owner's tid.
    assert "owner tid: 4201" in got[0]["detail"], got[0]


@check("monitor_contention: runtime-internal locks are filtered out")
def _(report):
    # 'Lock contention on GC lock' is an ART-internal lock with no application
    # code behind it. The old '*ock contention*' mask dragged it in; after the
    # narrowing against a live trace (see the detector header) it must not.
    #
    # The evidence alone does not show it: under the wide mask the 20 ms GC
    # wait joins the main thread's row, and `detail` still names the longest
    # block, the 30 ms one. The row's own count and total do.
    main = [r for r in rows(report, "monitor_contention")
            if r["location"] == "main"]
    assert len(main) == 1 and (main[0]["count"], main[0]["total_ms"]) == (2, 42.0), (
        f"the main thread's row took in the GC lock's wait: {main}")
    details = [r["detail"] for r in rows(report, "monitor_contention")]
    assert not any("GC lock" in d for d in details), (
        f"over-matching on runtime locks is back: {details}"
    )


@check("gc_pressure: 20 collection cycles totalling 80 ms")
def _(report):
    got = [r for r in rows(report, "gc_pressure")
           if r["location"] == "Background young concurrent copying GC"]
    assert len(got) == 1, rows(report, "gc_pressure")
    assert got[0]["count"] == 20, got[0]
    assert got[0]["total_ms"] == 80.0, got[0]


@check("gc_pressure: phases inside a cycle are not a separate finding")
def _(report):
    # CopyingPhase lives INSIDE the GC slice. The old thread mask
    # (HeapTaskDaemon*) pulled the phases in alongside the cycle — the same
    # time twice. On a live trace that gave CopyingPhase 295 ms against 282 ms
    # for the whole cycle.
    assert "CopyingPhase" not in locations(report, "gc_pressure"), (
        f"double counting of phases is back: {locations(report, 'gc_pressure')}"
    )


@check("gc_pressure: sees the other side too — waiting on an allocation")
def _(report):
    # waitWhileAllocatingLocked appears on application threads when an
    # allocation stalls waiting for the collector. A real name from Android 14.
    assert "waitWhileAllocatingLocked" in locations(report, "gc_pressure")


@check("gc_pressure: a cycle's evidence is what it freed and how large the heap grew before one")
def _(report):
    # Read by `android.garbage_collection` off the runtime's heap counter:
    # 46 MB freed by the first cycle, which came after a burst to 64 MB, and
    # 12 MB by each of the nineteen after it. Freed is a cycle's average, the
    # heap the largest it was before any — the number that is there when a
    # cold start's first two seconds hold no cycle at all (#514, #609). The
    # thread is a column of its own and names the row.
    got = [r for r in rows(report, "gc_pressure")
           if r["location"] == "Background young concurrent copying GC"]
    assert len(got) == 1, rows(report, "gc_pressure")
    assert got[0]["thread"] == "HeapTaskDaemon", got[0]
    assert got[0]["detail"] == "13.7 MB freed a cycle, the heap up to 64.0 MB", got[0]


@check("gc_pressure: an allocation wait's evidence names the collection it waited for")
def _(report):
    # The first of the three waits, 700..760, falls on the cycles that start
    # at 700; the other two fall on none. So one wait of 60 ms in 180, a
    # third of the row, was for a young collection.
    got = [r for r in rows(report, "gc_pressure")
           if r["location"] == "waitWhileAllocatingLocked"]
    assert len(got) == 1, rows(report, "gc_pressure")
    assert got[0]["thread"] == fixture.THREADS[fixture.TID_MAIN], got[0]
    assert got[0]["detail"] == "during Background young concurrent copying GC 33%", got[0]


@check("main_thread_outlier: one occurrence far outside its own history")
def _(report):
    # Five inflates of 4 ms and one of 44. The sum, 64 ms, is unremarkable and
    # main_thread_block reports it without comment; the single occurrence is
    # the finding, and it is the one a benchmark's P99 was made of.
    row = only_row(report, "main_thread_outlier")
    assert row["location"] == "inflate", row
    assert row["count"] == 1, f"one occurrence was out of line, not the group: {row}"
    assert row["max_ms"] == 44.0, row
    assert "median 4.0 ms of 6" in row["detail"], row["detail"]
    assert "11.0×" in row["detail"], row["detail"]


@check("main_thread_outlier: an even group is not an outlier from itself")
def _(report):
    # Six occurrences of 6 ms. Repetition is not a finding, however much of it
    # there is — that question belongs to main_thread_block and its sums.
    assert "measure" not in locations(report, "main_thread_outlier"), \
        "an even group fired"


@check("main_thread_outlier: three occurrences are not a history")
def _(report):
    # 1, 1, 45 ms. Forty-five times the median of a name seen three times is
    # arithmetic, not evidence, and min_occurrences is what says so.
    assert "Rare_work" not in locations(report, "main_thread_outlier"), \
        "a group below min_occurrences fired"


@check("main_thread_outlier: a large ratio on a small slice is not a finding")
def _(report):
    # Twenty times the median, and twenty milliseconds. Without the absolute
    # floor every short repeated slice in a trace becomes a row.
    assert "Tiny_tick" not in locations(report, "main_thread_outlier"), \
        "a 20x ratio under the absolute floor fired"


@check("main_thread_outlier: slow but even work is not an outlier")
def _(report):
    # Five at 12 ms and one at 44: past the absolute floor, and 3.7x the
    # median. The absolute floor alone would let this through, which is why
    # there is a ratio gate as well — and why this control exists, because
    # without it removing that gate changed nothing in the fixture.
    assert "Steady_heavy" not in locations(report, "main_thread_outlier"), \
        "work that is consistently slow fired as an outlier"


@check("main_thread_outlier: the pair with main_thread_block, not a copy")
def _(report):
    # The same name in both, saying different things: 64 ms of main-thread time
    # in total there, one occurrence of 44 against a median of 4 here. If this
    # detector ever reduces to "the sums again", that is what it will lose.
    block = next(r for r in rows(report, "main_thread_block")
                 if r["location"] == "inflate")
    assert block["count"] == 6 and block["self_ms"] == 64.0, block
    outlier = only_row(report, "main_thread_outlier")
    assert outlier["count"] == 1 and outlier["max_ms"] == 44.0, outlier


# --- composables ------------------------------------------------------------

@check("composables: the app's own, with the library's time under them")
def _(report):
    """With runtime-tracing every composable call is a slice, and each holds
    almost nothing of its own: on a real cold start none came near a
    `main_thread_block` row. A row counts the library's calls under it, down
    to the next composable of the app's own, which is its own row's — so
    `FeedScreen`'s three `FeedItem`s leave its 28 ms, and the rows add up
    without counting a moment twice."""
    got = {r["location"]: r for r in rows(report, "composables")}
    screen_name = "com.example.app.ui.FeedScreen (FeedScreen.kt:24)"
    item_name = "com.example.app.ui.FeedItem (FeedItem.kt:31)"
    assert list(got) == [screen_name, item_name], list(got)
    screen, item = got[screen_name], got[item_name]
    assert (screen["count"], screen["total_ms"], screen["self_ms"], screen["max_ms"]) \
        == (2, 28.0, 23.0, 18.0), screen
    assert (item["count"], item["total_ms"], item["self_ms"], item["max_ms"]) \
        == (5, 15.0, 15.0, 5.0), item
    # What composed them, read off the pass around each call: the first
    # composition is the pass under `traversal`.
    assert screen["detail"] == "1 in a first composition · 1 in a frame", screen
    assert item["detail"] == "1 in a first composition · 2 in a frame · 2 during measure", item


@check("composables: Compose 1.13's names, on a track of their own, are told what composed them")
def _(report):
    """`runtime-tracing` 1.13 writes the names through Tracing 2.0, into the
    app's own trace, on a track trace_processor keeps apart from the one the
    `Compose:recompose` around them is on: no call has a pass among its
    ancestors. Read by ancestry alone, every call on a real app's recording
    was `elsewhere` (#1382). The pass is the innermost one on the thread
    that holds the call in time, so the same calls get the same rows as when
    they nested."""
    split = _recorded(in_process=True)
    tracks = {r["location"]: r for r in rows(split, "composables")}
    nested = {r["location"]: r for r in rows(report, "composables")}
    assert list(tracks) == list(nested), (list(tracks), list(nested))
    for name, row in nested.items():
        got = tracks[name]
        assert (got["count"], got["total_ms"], got["self_ms"], got["max_ms"], got["detail"]) \
            == (row["count"], row["total_ms"], row["self_ms"], row["max_ms"], row["detail"]), \
            (name, got, row)


@check("recorded_at: a `.zip` of the system trace and the app's own says when it was recorded, "
       "the moment its system trace says alone")
def _(report):
    """Android's `record_recomposition_trace.py` zips the system trace with
    the app's own (Compose 1.13 and on), and trace_processor reads the two
    as one but keeps none of the system trace's wall clock: every `.zip` of
    a real app came without `recorded_at`, and a set of them was read by
    file name, the order #848 found wrong (#1383). The members' heads say
    it, and a `.zip` none of whose traces says it is said to be one."""
    from .analyze import _recorded_at, analyze_trace, no_clock_said
    from .tp import TraceSession
    wall = 1_796_297_697_261_895_073
    with tempfile.TemporaryDirectory() as tmp:
        plain = Path(tmp) / "system_trace.pftrace"
        plain.write_bytes(fixture.build(realtime_ns=wall))
        zipped = Path(tmp) / "recompose.zip"
        zipped.write_bytes(fixture.recomposition_zip(plain.read_bytes()))
        bare = Path(tmp) / "bare.zip"
        bare.write_bytes(fixture.recomposition_zip(fixture.build()))
        with TraceSession(str(plain), _binary) as tp:
            alone = _recorded_at(tp)
        assert alone == "2026-12-03T11:35:07.261Z", alone
        with TraceSession(str(zipped), _binary) as tp:
            assert _recorded_at(tp) is None, (
                "trace_processor keeps a .zip's wall clock now: say which pin in "
                "docs/determinism.md, and the members' heads need not be read")
        got = analyze_trace(zipped, Config(FIXTURE_CONFIG), _binary)
        assert got.get("recorded_at") == alone, (got.get("recorded_at"), alone)
        assert no_clock_said(zipped, alone) is None
        assert no_clock_said(plain, None) is None, "a plain trace without one is as it was"
        with TraceSession(str(bare), _binary) as tp:
            assert _recorded_at(tp, bare) is None
        said = no_clock_said(bare, None)
        assert said and said.startswith("bare.zip: no trace inside says when it was recorded") \
            and "order of its file names" in said, said


@check("composables: nothing but the app's own is a row, whatever it holds")
def _(report):
    loc = locations(report, "composables")
    assert not any(name.startswith("androidx.") for name in loc), loc
    # 9 ms clears the bar, and a third party's composable is still not the
    # app's: ownership is the project's package, or its checkout.
    assert "com.vendor.chart.Chart (Chart.kt:12)" not in loc, loc
    # Nor did any of them reach a detector that ranks by name: their own
    # time is under every bar there, which is why this one exists.
    for detector in ("main_thread_block", "repeated_work", "main_thread_outlier"):
        stray = [name for name in locations(report, detector) if ".kt:" in name]
        assert not stray, (detector, stray)


# --- main_thread_waits --------------------------------------------------------

@check("main_thread_waits: the app's thread that let the main thread go, in the slice it waited in")
def _(report):
    """Room's two disk threads let the main thread go twice, once in
    `loadConfig` and once in `readSession`. One row for both, their digits
    folded, that names the slice it waited longest in. The third wakeup ended
    a sleep that began in the GC lock's contention, and a lock's wait is left
    to the detectors of locks. Each sleep is read by its own thread's states
    (#418): the second slept 860..1094 and ran 4 ms before it let the main
    thread go, the first ran 3 ms and the trace has nothing of it before."""
    row = only_row(report, "main_thread_waits")
    assert (row["location"], row["count"], row["total_ms"], row["max_ms"]) \
        == ("arch_disk_io_#", 2, 18.0, 12.0), row
    assert row["detail"] == ("blocked in readSession · its threads: running 39%, "
                             "asleep 44%, unknown 17%"), row


@check("main_thread_waits: the looper's idle between messages is no wait")
def _(report):
    """A start of an app with a WebView (`fixture.looper_waits`): Chromium's IO
    thread posts to the idle looper, 210 ms of sleeps with no slice open, and
    lets the main thread go three times inside a frame's `animation`, 26 ms.
    The row is the 26 ms, and ranks above SharedPreferences' 20 ms in
    `activityStart` because they are waits, not because it posts the most.
    The compositor's thread only ever woke the idle looper, and is no row
    (#926). Read as one, the IO thread's row was 236 ms, 89% of it idle."""
    cfg = Config({**FIXTURE_CONFIG, "scenario": {
        "name": "webview", "start": {"name": "bindApplication"},
        "end": {"name": "Screen.firstFrame"}}})
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp) / "looper.perfetto-trace"
        path.write_bytes(fixture.looper_waits())
        got = _analyze(path, cfg)
    # Where it waited; what the waking thread did meanwhile is the next check's.
    waits = [(r["location"], r["count"], r["total_ms"], r["max_ms"], r["detail"].split(" · ")[0])
             for r in rows(got, "main_thread_waits")]
    assert waits == [("Chrome_IOThread", 3, 26.0, 10.0, "blocked in animation"),
                     ("SharedPreferenc", 1, 20.0, 20.0, "blocked in activityStart")], waits


IDLE_CONFIG = {**FIXTURE_CONFIG, "scenario": {
    "name": "splash", "start": {"name": "bindApplication"}, "end": {"name": "Screen.firstFrame"}}}


@functools.cache
def _idle_report(binary: str | None) -> dict:
    """`fixture.idle_looper` analysed, once a process for each binary, for the
    checks below."""
    from .analyze import analyze_trace
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp) / "idle.perfetto-trace"
        path.write_bytes(fixture.idle_looper())
        return analyze_trace(path, Config(IDLE_CONFIG), binary)


@check("main thread: its idle at the message queue is told from a sleep inside a message, "
       "and a timer that ended it is named (#1030)")
def _(report):
    """A splash that posts its init with a delay (`fixture.idle_looper`): of
    the main thread's 128 ms asleep, 108 is idle with no slice open and 20 a
    wait inside `loadSettings`. The idle after the splash's frame is one
    stretch of 68 ms over 70, the 2 ms `clientTransactionExecuted` a binder
    thread woke it for inside it, ended by its own timeout: no thread woke
    it. Read as "51% sleeping", it was where an agent put the 100 ms of a
    `runLater(init, 100)` it read in the code, and the trace said 54. The
    idle after `loadSettings` is `Loader`'s, a thread of the app."""
    got = _idle_report(_binary)
    assert got["window"]["main_thread"]["sleeping"] == 128.0, got["window"]["main_thread"]
    idle = got["window"]["idle"]
    assert idle["ms"] == 108.0, idle
    assert idle["stretches"] == [
        {"at_ms": 60.0, "ms": 68.0, "span_ms": 70.0, "after": "Choreographer#doFrame #",
         "until": "loadSettings", "woken_by": "timer"},
        {"at_ms": 200.0, "ms": 40.0, "span_ms": 40.0, "after": "loadSettings",
         "until": "Screen.firstFrame", "woken_by": "app", "waker": {"thread": "Loader"}},
    ], idle["stretches"]


@check("report: the budget line splits sleeping into asleep inside a message and idle at the "
       "queue, and names what woke the longest idle (#1030)")
def _(report):
    """The same splash in report.md: `sleeping` said in two, and a line per
    stretch of idle with what woke it. A report without `window.idle`, one
    written before it, keeps its `sleeping`."""
    from . import report as report_mod
    from .render import _budget_lines
    got = _idle_report(_binary)
    lines = report_mod.to_markdown(got).splitlines()
    assert ("Main thread: 49% on a CPU · 8% asleep inside a message · "
            "43% idle at the message queue") in lines, [x for x in lines if "Main thread" in x]
    idle = [x for x in lines if x.startswith("Idle at the message queue")]
    assert idle == [
        "Idle at the message queue: **68.0 ms** over 70.0 ms, from 60.0 ms into the window, "
        "after `Choreographer#doFrame #`, until `loadSettings` — woken by a timer: no thread "
        "woke it, its own delayed message or timeout came due",
        "Idle at the message queue: **40.0 ms**, from 200.0 ms into the window, after "
        "`loadSettings`, until `Screen.firstFrame` — woken by `Loader`, a thread of the app",
    ], idle
    old = _budget_lines(got["window"]["main_thread"])
    assert old[0] == "Main thread: 49% on a CPU · 51% sleeping", old
    assert not any(x.startswith("Idle at") for x in old), old


@check("report: a set keeps the idle stretches its repeats agree on, with how many had each (#1030)")
def _(report):
    """Three repeats of the splash, the third without the timer's stretch: it
    is kept with `2/3` runs and the median of the two, `Loader`'s with `3/3`,
    and the idle in all is the median of the three."""
    import copy
    from . import report as report_mod
    first = _idle_report(_binary)
    second = copy.deepcopy(first)
    second["window"]["idle"]["ms"] = 100.0
    second["window"]["idle"]["stretches"][0]["ms"] = 60.0
    third = copy.deepcopy(first)
    third["window"]["idle"]["ms"] = 40.0
    third["window"]["idle"]["stretches"] = third["window"]["idle"]["stretches"][1:]
    merged = report_mod.aggregate([first, second, third])["window"]["idle"]
    assert merged["ms"] == 100.0 and merged["runs"] == "3/3", merged
    got = [(s["until"], s["woken_by"], s["ms"], s["runs"]) for s in merged["stretches"]]
    assert got == [("loadSettings", "timer", 64.0, "2/3"),
                   ("Screen.firstFrame", "app", 40.0, "3/3")], got
    # Had by one repeat of three, a stretch stays in the JSON and the window
    # view, and is not one more line under the budget.
    once = report_mod.aggregate([first, third, copy.deepcopy(third)])
    said = [x for x in report_mod.to_markdown(once).splitlines() if x.startswith("Idle at")]
    assert len(said) == 1 and "`Loader`" in said[0] and "(3/3 runs)" in said[0], said
    from .render import window_view
    assert "until `loadSettings`" in window_view(once), window_view(once)


CRITICAL_CONFIG = {**FIXTURE_CONFIG, "scenario": {
    "name": "chain", "start": {"name": "bindApplication"}, "end": {"name": "Screen.firstFrame"}}}


@functools.cache
def _critical_report(binary: str | None, end: str | None = "Screen.firstFrame",
                     wakings: bool = True) -> dict:
    """`fixture.critical_chain` analysed, once a process for each binary, end
    anchor (None: the scenario has none) and with or without its wakeups."""
    from .analyze import analyze_trace
    scenario = {k: v for k, v in CRITICAL_CONFIG["scenario"].items() if k != "end"}
    if end:
        scenario["end"] = {"name": end}
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp) / "chain.perfetto-trace"
        path.write_bytes(fixture.critical_chain(wakings=wakings))
        return analyze_trace(path, Config({**CRITICAL_CONFIG, "scenario": scenario}), binary)


def _critical_said(rows: list[dict]) -> list[tuple]:
    """`by_thread` or `segments` as (who, ms, states) for a check to compare."""
    return [(r.get("thread") or r.get("process"), r["ms"],
             r.get("states") or {k: r[k] for k in ("on_cpu", "waiting_for_cpu", "in_kernel",
                                                     "sleeping", "other") if r.get(k)})
            for r in rows]


@check("window: the critical path walks back from the window's end through each thread "
       "that woke the one before, into another process and to a lock's owner (#1031)")
def _(report):
    """A start whose end waits in a chain (`fixture.critical_chain`): of its
    150 ms the main thread ran 61 and slept 76, and its budget could not say
    for whom. Walked back from the end of `Screen.firstFrame`, the path is
    the main thread's for 89 ms, a pool thread's for 30, 15 of them waiting
    for a CPU, `IoWorker`'s for 13, `DbWriter`'s for 10 and system_server's
    for 8: the path adds up to the window. `DbWriter` is the lock's owner,
    as the main thread's contention slice names it, and it was waiting on
    `IoWorker` itself; the binder thread is named by the call inside its
    `binder reply`."""
    cp = _critical_report(_binary)["window"]["critical_path"]
    assert cp["root"] == {"thread": fixture.APP_NAME, "main": True, "by": "end_anchor"}, cp["root"]
    assert (cp["window_ms"], cp["ms"], cp["app_ms"], cp["outside_ms"]) == (
        150.0, 150.0, 142.0, 8.0), cp
    assert "before_ms" not in cp, cp
    assert _critical_said(cp["by_thread"]) == [
        (fixture.APP_NAME, 89.0, {"on_cpu": 61.0, "sleeping": 28.0}),
        ("pool-#-thread-#", 30.0, {"on_cpu": 15.0, "waiting_for_cpu": 15.0}),
        ("IoWorker", 13.0, {"on_cpu": 12.0, "waiting_for_cpu": 1.0}),
        ("DbWriter", 10.0, {"on_cpu": 10.0}),
        ("system_server", 8.0, {"on_cpu": 7.0, "waiting_for_cpu": 1.0}),
    ], cp["by_thread"]
    got = [(s["at_ms"], s["thread"], s.get("process"), s["ms"], s["slice"], s["waiting_in"])
           for s in cp["segments"]]
    lock = fixture.CRIT_LOCK.replace(str(fixture.CRIT_WRITER), "#").replace("waiters=0", "waiters=#")
    assert got == [
        (10.0, "binder:#_#", "system_server", 8.0,
         "AIDL::java::IPackageManager::getPackageInfo::server", "binder transaction"),
        (35.0, "pool-#-thread-#", None, 30.0, "readConfig", "loadConfig"),
        (72.0, "IoWorker", None, 13.0, "fetchRows", lock),
        (85.0, "DbWriter", None, 10.0, "writeCache", lock),
    ], got
    assert "owner DbWriter" in lock, lock


@check("window: a sleep no thread ended stays on the critical path as the sleeper's, "
       "and the path is walked from the thread the end anchor closed on (#1031)")
def _(report):
    """The main thread's idle until its own timer, 28 ms, is on its path as
    asleep: no thread woke it, so there was nobody to walk on to, and the
    end waited for the timer. With the window closed by `writeCache`, a
    slice of `DbWriter`, the path is walked from `DbWriter`: its own 24 ms
    and `IoWorker`'s 13, back to `DbWriter`'s first state 58 ms into the
    window; the main thread, which waited on both, is not on it."""
    main = _critical_report(_binary)["window"]["critical_path"]["by_thread"][0]
    assert (main["main"], main["sleeping"]) == (True, 28.0), main
    cp = _critical_report(_binary, "writeCache")["window"]["critical_path"]
    assert cp["root"] == {"thread": "DbWriter", "main": False, "by": "end_anchor"}, cp["root"]
    assert (cp["window_ms"], cp["ms"], cp["before_ms"]) == (95.0, 37.0, 58.0), cp
    assert _critical_said(cp["by_thread"]) == [
        ("DbWriter", 24.0, {"on_cpu": 22.0, "waiting_for_cpu": 2.0}),
        ("IoWorker", 13.0, {"on_cpu": 12.0, "waiting_for_cpu": 1.0}),
    ], cp["by_thread"]
    assert [(s["thread"], s["waiting_in"]) for s in cp["segments"]] == [
        ("IoWorker", "writeCache")], cp["segments"]


@check("window: a timed sleep whose wakeup names the thread its timer's interrupt found on "
       "the CPU stays the sleeper's, and a binder answer from that CPU is followed (#1280)")
def _(report):
    """`fixture.critical_timer`: a 300 ms `Thread.sleep` on the main thread,
    its wakeup recorded, as Android 13 records it, as the launcher's thread's,
    which ran on the CPU the main thread left. The sleep is the main
    thread's, 299 ms asleep, and the launcher is not on the path; the binder
    thread that answered the main thread's call from the same CPU is."""
    from .analyze import analyze_trace
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp) / "timer.perfetto-trace"
        path.write_bytes(fixture.critical_timer())
        cp = analyze_trace(path, Config(CRITICAL_CONFIG), _binary)["window"]["critical_path"]
    assert (cp["window_ms"], cp["ms"]) == (340.0, 340.0), cp
    assert _critical_said(cp["by_thread"]) == [
        (fixture.APP_NAME, 332.2, {"on_cpu": 32.2, "waiting_for_cpu": 1.0, "sleeping": 299.0}),
        ("system_server", 7.8, {"on_cpu": 7.5, "waiting_for_cpu": 0.3}),
    ], cp["by_thread"]


@check("window: where the trace keeps the kernel's flags with its wakeups, the critical path "
       "follows them and does not guess; compact wakeups without flags are guessed for (#1336)")
def _(report):
    """`fixture.critical_timer` again, its timer's wakeup in ftrace's compact
    form. With the kernel's flags, and an interrupt's wakeup elsewhere in the
    trace as every such recording has, a flag of 0 says the launcher's thread
    woke the main thread, and the path follows it from the sleeper's CPU,
    which the guess would not. Without flags, as a tracing service older
    than them writes the form, trace_processor reads `irq_context` 0 off
    every wakeup and none 1: that says nothing, and the path is #1280's."""
    from .analyze import analyze_trace

    def walked(**kw):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "timer.perfetto-trace"
            path.write_bytes(fixture.critical_timer(**kw))
            cp = analyze_trace(path, Config(CRITICAL_CONFIG), _binary)["window"]["critical_path"]
        return {r.get("process"): r["ms"] for r in cp["by_thread"]}

    kept = walked(flags=0)
    assert kept.get("com.example.launcher", 0) >= 290, kept
    bare = walked(compact=True)
    assert "com.example.launcher" not in bare, bare
    assert bare.get("system_server") == 7.8, bare


@check("window: no critical path without wakeups in the trace or an end to walk back "
       "from (#1031)")
def _(report):
    """The same scene recorded without `sched_waking`, as a macrobenchmark
    may be: the stdlib's walk would be the main thread alone, every sleep
    its own, and that reads as nothing else having held it. And a scenario
    with no end anchor, whose window runs to the process's last slice:
    there is no end that waited. Both have no path rather than a wrong one."""
    assert _critical_report(_binary, wakings=False)["window"]["critical_path"] is None
    assert _critical_report(_binary, end=None)["window"]["critical_path"] is None


@check("report: a line under the budget says what the window's end waited on, and a "
       "set keeps the stretches its repeats agree on (#1031)")
def _(report):
    """The chain in report.md: one line for who the end waited on, the root
    thread's states with it, then the longest stretches off it with the
    slice each thread was in and where the main thread waited. Three
    repeats, one without `IoWorker`'s stretch: it is kept with 2/3, and one
    had by one repeat only stays in the window view, off the page."""
    import copy
    from . import report as report_mod
    from .render import window_view
    got = _critical_report(_binary)
    lines = report_mod.to_markdown(got).splitlines()
    said = [x for x in lines if x.startswith(("Critical path", "Waited on"))]
    assert said[0] == (
        "Critical path to the window's end, from the main thread: **150 of 150 ms**, 8 ms "
        "of it in other processes — the main thread 89 ms (on a CPU 61.0 · asleep, woken "
        "by no thread 28.0) · `pool-#-thread-#` 30 ms · `IoWorker` 13 ms · `DbWriter` "
        "10 ms · system_server 8 ms"), said
    assert said[1:] == [
        "Waited on: **30.0 ms** on `pool-#-thread-#`, from 35.0 ms into the window, in "
        "`readConfig` — on a CPU 15.0 · waiting for a CPU 15.0 — while the main thread "
        "was in `loadConfig`",
        "Waited on: **13.0 ms** on `IoWorker`, from 72.0 ms into the window, in "
        "`fetchRows` — on a CPU 12.0 · waiting for a CPU 1.0 — while the main thread "
        "was in `" + got["window"]["critical_path"]["segments"][2]["waiting_in"] + "`",
        "Waited on: **10.0 ms** on `DbWriter`, from 85.0 ms into the window, in "
        "`writeCache` — on a CPU 10.0 — while the main thread was in `"
        + got["window"]["critical_path"]["segments"][3]["waiting_in"] + "`",
    ], said[1:]
    second = copy.deepcopy(got)
    third = copy.deepcopy(got)
    third["window"]["critical_path"]["segments"] = [
        s for s in third["window"]["critical_path"]["segments"] if s["thread"] != "IoWorker"]
    merged = report_mod.aggregate([got, second, third])["window"]["critical_path"]
    assert merged["runs"] == "3/3" and merged["ms"] == 150.0, merged
    assert [(s["thread"], s["runs"]) for s in merged["segments"]] == [
        ("binder:#_#", "3/3"), ("pool-#-thread-#", "3/3"), ("IoWorker", "2/3"),
        ("DbWriter", "3/3")], merged["segments"]
    once = report_mod.aggregate([got, third, copy.deepcopy(third)])
    page = [x for x in report_mod.to_markdown(once).splitlines() if x.startswith("Waited on")]
    assert not any("`IoWorker`" in x for x in page), page
    assert "on `IoWorker`" in window_view(once), window_view(once)


LOST_CONFIG = {**FIXTURE_CONFIG, "scenario": {"name": "lost"}}


@functools.cache
def _lost_report(binary: str | None) -> dict:
    """`fixture.lost_ends` analysed, once a process for each binary, for the
    checks below."""
    from .analyze import analyze_trace
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp) / "lost.perfetto-trace"
        path.write_bytes(fixture.lost_ends())
        return analyze_trace(path, Config(LOST_CONFIG), binary)


@check("thread states: one left open though the thread's next state follows it ends where "
       "that one begins, and is no wait to the end of the window (#1040)")
def _(report):
    """A pool thread woken at 150 whose switch onto a CPU the trace lost, and
    which went to sleep at 152 (`fixture.lost_ends`). Read as open to the
    window's end, it waited 258 ms for a CPU and was `runnable_starvation`'s
    row; a pool thread of Kiwix read so was 39 s of it, the top row. It
    waited 2 ms, under the bar, and the window says one state's end was
    lost."""
    got = _lost_report(_binary)
    starved = [r["location"] for r in rows(got, "runnable_starvation")]
    assert "Prefetcher" not in starved, rows(got, "runnable_starvation")
    assert got["window"]["lost_ends"]["states"] == 1, got["window"].get("lost_ends")


@check("slices: a frame whose end the trace lost ends where the next frame begins inside it, "
       "and the frames after it are messages of their own (#1043)")
def _(report):
    """The sixth of twenty 4 ms frames lost its end, and the fourteen after
    it nested in it to the end of the window (`fixture.lost_ends`). Read so,
    it was a frame of 228 ms, 57 times the median and `main_thread_outlier`'s
    row, and `main_thread_block`'s first; on Kiwix with composable names on,
    13 s. It ends where the next frame begins, at 16 ms: a bound, so no
    outlier is claimed of it, and the frames after it are on the main thread
    as messages again, its sleeps between them idle at the queue."""
    got = _lost_report(_binary)
    assert not rows(got, "main_thread_outlier"), rows(got, "main_thread_outlier")
    block = {r["location"]: r for r in rows(got, "main_thread_block")}
    frame = block["Choreographer#doFrame #"]
    assert (frame["count"], frame["max_ms"], frame["self_ms"]) == (20, 16.0, 32.0), frame
    assert got["window"]["lost_ends"] == {
        "slices": 1, "names": ["Choreographer#doFrame #"], "states": 1}, got["window"]["lost_ends"]
    # Twelve of the 228 ms asleep between frames are inside the one cut at
    # the next frame; the rest is idle.
    assert got["window"]["idle"]["ms"] == 216.0, got["window"]["idle"]


@check("report: a line says what the trace lost the end of and how it is read (#1040, #1043)")
def _(report):
    """The scene's report.md, and a set of three where one recording lost
    the frame's end: the line says how many, in how many recordings, and
    the window view says it short."""
    import copy
    from . import report as report_mod
    from .render import window_view
    got = _lost_report(_binary)
    lines = [x for x in report_mod.to_markdown(got).splitlines() if "lost the end" in x]
    assert lines == [
        "> The trace lost the end of 1 slice (`Choreographer#doFrame #`) and 1 thread state "
        "of the app inside the window: each is read as ending where its thread's own record "
        "shows it ended — a slice where the next one of its name began inside it; a state "
        "where its thread's next state began — rather than as running to the end of the "
        "window."], lines
    clean = copy.deepcopy(got)
    del clean["window"]["lost_ends"]
    merged = report_mod.aggregate([clean, got, copy.deepcopy(clean)])
    assert merged["window"]["lost_ends"]["runs"] == "1/3", merged["window"]["lost_ends"]
    said = [x for x in report_mod.to_markdown(merged).splitlines() if "lost the end" in x]
    assert len(said) == 1 and ", in 1 of 3 recordings:" in said[0], said
    assert ("Ends the trace lost: 1 slice (`Choreographer#doFrame #`) and 1 thread state"
            in window_view(merged)), window_view(merged)


KILLED_CONFIG = {**FIXTURE_CONFIG, "scenario": {"name": "killed"}}


@functools.cache
def _killed_report(binary: str | None) -> dict:
    """`fixture.killed` analysed, once a process for each binary, for the
    checks below."""
    from .analyze import analyze_trace
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp) / "killed.perfetto-trace"
        path.write_bytes(fixture.killed())
        return analyze_trace(path, Config(KILLED_CONFIG), binary)


@check("slices: what a process killed inside a frame left open ends where its thread died, "
       "and the window ends with the process, not the trace (#1071)")
def _(report):
    """Twelve 4 ms frames, and a thirteenth the process is killed inside, 10
    ms in, with `animation` open in it; the recording runs on to 30 s
    (`fixture.killed`). Read as running to the end of the trace, the frame
    was 14 s, `anr_risk`'s and `main_thread_outlier`'s row, and the window
    14.2 s; on DuckDuckGo's Fire button, which restarts the app with
    `Process.killProcess`, 14 s of `anr_risk` and a window of 29.7 s. The
    frame ends where the main thread died, at 10 ms, RenderThread's
    `DrawFrames` where it died, and the window with the last of them: 201
    ms. Cut off rather than slow, the frame is no outlier."""
    got = _killed_report(_binary)
    assert got["window"]["duration_ms"] == 201.0, got["window"]["duration_ms"]
    assert not rows(got, "anr_risk"), rows(got, "anr_risk")
    assert not rows(got, "main_thread_outlier"), rows(got, "main_thread_outlier")
    block = {r["location"]: r["max_ms"] for r in rows(got, "main_thread_block")}
    assert block.get("animation") == 9.5, block
    assert got["window"]["lost_ends"] == {
        "slices": 0, "names": [], "states": 0, "died": 3,
        "died_names": ["Choreographer#doFrame #", "DrawFrames 2000", "animation"],
        "died_with": "process"}, got["window"]["lost_ends"]


@check("report: a line says the process died with slices open, and how they are read (#1071)")
def _(report):
    """The scene's report.md, the window view, and a set of five where
    every recording was killed the same way: the line names the slices and
    says the process died, once for the set."""
    import copy
    from . import report as report_mod
    from .render import window_view
    got = _killed_report(_binary)
    lines = [x for x in report_mod.to_markdown(got).splitlines() if "died with" in x]
    assert lines == [
        "> The process died with 3 slices (`Choreographer#doFrame #`, `DrawFrames 2000`, "
        "`animation`) still open inside the window: each is read as ending where its thread "
        "died, rather than as running to the end of the window, and is no occurrence for "
        "`main_thread_outlier`."], lines
    assert not [x for x in report_mod.to_markdown(got).splitlines() if "lost the end" in x]
    merged = report_mod.aggregate([copy.deepcopy(got) for _ in range(5)])
    assert merged["window"]["lost_ends"]["died_with"] == "process", merged["window"]["lost_ends"]
    said = [x for x in report_mod.to_markdown(merged).splitlines() if "died with" in x]
    assert len(said) == 1 and ", in each of the 5 recordings:" in said[0], said
    assert ("The process died with 3 slices (`Choreographer#doFrame #`, `DrawFrames 2000`, "
            "`animation`) open, each read where its thread died" in window_view(merged)), \
        window_view(merged)


@check("probe: a slice its thread died in ends where the thread died, "
       "one still open when the recording stopped runs to the end (#1158)")
def _(report):
    """`probe` ran every open slice to the end of the trace: `sliced_ms` was
    14,058 ms for the main thread of `fixture.killed`, a process that lived
    201 ms, 14,004.5 for its RenderThread, and 891 for `fixture.crashed`'s
    main thread, dead 490 ms after its `bindApplication` began; on a phone,
    11,139 for a main thread that lived 434 ms. The longest slices listed
    each at `-0.0` ms, the `-1` trace_processor gives it. Read as `analyze`
    reads it (#1071), the slice ends where its thread died; in
    `fixture.crashed(died=False)`, whose process lived on, the same
    `bindApplication` still runs to the end of the trace."""
    import argparse
    import io

    from .main import _probe

    def probed(scene: bytes) -> tuple[dict, dict]:
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "scene.perfetto-trace"
            path.write_bytes(scene)
            out = io.StringIO()
            with recorder.isolated(), contextlib.redirect_stdout(out), \
                    contextlib.redirect_stderr(io.StringIO()):
                code = _probe(argparse.Namespace(trace=str(path), process="com.example.app"),
                              _binary)
        assert code == 0, out.getvalue()
        text = out.getvalue()
        threads, longest = text.split("## Threads of", 1)[1].split("## Longest slices", 1)
        longest = longest.split("## Start candidates", 1)[0]
        assert "-0.0" not in longest, longest

        def cells(section: str, key: int, value: int) -> dict:
            return {r[key]: float(r[value]) for r in
                    ([c.strip() for c in line.split("|")[1:-1]]
                     for line in section.splitlines() if line.startswith("| "))
                    if r[value].lstrip("-").replace(".", "", 1).isdigit()}
        return cells(threads, 0, 3), cells(longest, 0, 3)

    sliced, longest = probed(fixture.killed())
    assert sliced["com.example.app"] <= 201 and sliced["RenderThread"] <= 201, sliced
    assert longest["Choreographer#doFrame *"] == 10.0, longest
    sliced, longest = probed(fixture.crashed())
    assert 110 <= sliced["com.example.app"] <= 600, sliced
    assert longest["bindApplication"] == sliced["com.example.app"], (longest, sliced)
    # `bindApplication` begins at 110 ms, and the recording stops at 1001.
    sliced, longest = probed(fixture.crashed(died=False))
    assert sliced["com.example.app"] == 891.0, sliced
    assert longest["bindApplication"] == sliced["com.example.app"], (longest, sliced)


# A start where the other side of each wait is in every state a thread can
# be in (#417, #418), as `(name, from ms, to ms, children)` per thread and
# `(cpu, ms, tid in, tid out, the state it left in)` for the scheduler.
OTHER_PID = 7400
OTHER_THREADS = {OTHER_PID: "com.example.app", 7401: "DefaultDispatch", 7402: "DefaultDispatch",
                 7403: "StoreWriter", 7404: "Lonely", 7405: "ConfigLoader"}
OTHER_LONG = ("monitor contention with owner StoreWriter (7403) at void "
              "com.example.Store.update(java.lang.String)(Store.java:3) waiters=0 "
              "blocking from java.lang.Object com.example.Store.find()(Store.java:4)")
OTHER_SLICES = {
    OTHER_PID: [("AppStart", 0, 400, [
        # A wait for StoreWriter before the trace has any state of it.
        ("Lock contention on a monitor lock (owner tid: 7403)", 50, 20, []),
        # Asleep inside until ConfigLoader lets it go.
        ("loadConfig", 100, 100, []),
    ])],
    # Two workers of one pool wait for StoreWriter at the same moment, one
    # in each shape: 100..200 and 130..170.
    7401: [("fetch", 90, 170, [
        (OTHER_LONG, 100, 100, [("Lock contention on a monitor lock (owner tid: 7403)",
                                 101, 98, [])])])],
    7402: [("fetch", 120, 140, [
        ("Lock contention on a monitor lock (owner tid: 7403)", 130, 40, [])])],
    7403: [("writeAll", 40, 190, [])],
    # An owner that is no thread of the process.
    7404: [("refresh", 300, 50, [
        ("Lock contention on a monitor lock (owner tid: 9999)", 310, 30, [])])],
}
OTHER_SCHED = [
    (0, 0, OTHER_PID, 0, None), (0, 100, 0, OTHER_PID, fixture.S),
    (0, 200, OTHER_PID, 0, None), (0, 400, 0, OTHER_PID, fixture.S),
    # StoreWriter: running from 60, waiting for a CPU 120..140, in the kernel
    # 145..155, asleep 160..175.
    (3, 60, 7403, 0, None), (3, 120, 0, 7403, fixture.R), (3, 140, 7403, 0, None),
    (3, 145, 0, 7403, fixture.D), (3, 155, 7403, 0, None), (3, 160, 0, 7403, fixture.S),
    (3, 175, 7403, 0, None), (3, 220, 0, 7403, fixture.S),
    # ConfigLoader: running 90..130, waiting for a CPU 130..150, in the kernel
    # 151..170, asleep 171..190, running again until it wakes the main thread.
    (5, 90, 7405, 0, None), (5, 130, 0, 7405, fixture.R), (5, 150, 7405, 0, None),
    (5, 151, 0, 7405, fixture.D), (5, 170, 7405, 0, None), (5, 171, 0, 7405, fixture.S),
    (5, 190, 7405, 0, None), (5, 200, 0, 7405, fixture.S),
]


def other_thread_trace(path: Path) -> Path:
    """The start above as a trace, `com.example.app` at pid 7400."""
    names = {**OTHER_THREADS, 0: "swapper"}
    builder = fixture.TraceProtoBuilder()
    fixture.process_tree(builder, [(OTHER_PID, OTHER_THREADS[OTHER_PID], OTHER_THREADS)])
    seq = iter(range(10**6))
    by_cpu: dict[int, list] = {}
    for cpu, at, tid_in, tid_out, left in OTHER_SCHED:
        by_cpu.setdefault(cpu, []).append(
            (fixture.ms(at), next(seq), "sched", names[tid_out], tid_out,
             fixture.R if left is None else left, names[tid_in], tid_in))
    by_cpu[5].append((fixture.ms(200) - 1, next(seq), "waking", 7405, OTHER_PID,
                      names[OTHER_PID], 0))
    for cpu, (tid, slices) in enumerate(OTHER_SLICES.items(), start=6):
        for ts, order, kind, name in fixture._flatten(slices, [], seq):
            by_cpu.setdefault(cpu, []).append(
                (ts, order, "print", tid,
                 f"B|{OTHER_PID}|{name}\n" if kind == "B" else f"E|{OTHER_PID}\n"))
    fixture.ftrace(builder, by_cpu)
    path.write_bytes(builder.serialize())
    return path


OTHER_CONFIG = {"project": {"package": "com.example.app", "process": "com.example.app"},
                "scenario": {"name": "start"}}


@check("main_thread_waits: what the thread that let the main thread go was doing meanwhile")
def _(report):
    """The main thread sleeps 100 ms inside `loadConfig` until ConfigLoader
    lets it go, and ConfigLoader spent those 100 ms in each state a thread
    has. Running, the way forward went through its code; anything else, it
    was held up too, and its code is not the cost (#418). The fixture's
    Room row reads two threads, each sleep by the one that ended it."""
    with tempfile.TemporaryDirectory() as tmp:
        got = _analyze(other_thread_trace(Path(tmp) / "other.perfetto-trace"),
                       Config(OTHER_CONFIG))
    row = only_row(got, "main_thread_waits")
    assert (row["location"], row["count"], row["total_ms"]) == ("ConfigLoader", 1, 100.0), row
    assert row["detail"] == ("blocked in loadConfig · its thread: running 42%, "
                             "waiting for a CPU 20%, in the kernel 19%, asleep 19%"), row
    assert only_row(report, "main_thread_waits")["detail"].endswith(
        " · its threads: running 39%, asleep 44%, unknown 17%"), rows(report, "main_thread_waits")


@logic("main_thread_waits: a row written before #926 is read by its waits, not its idle time")
def _(report):
    """A report from before #926 adds the idle looper's sleeps to a row's
    waits and gives the shares in `detail`. Its page says the part blocked
    inside a slice, and weighs only that, also in a window an end anchor
    closed: 4.1 s, 92% of it idle, reads as 0.3 s of waiting."""
    from . import plain
    old = {"location": "Chrome_IOThread", "runs": "5/5", "count": 1290, "total_ms": 4116.0,
           "max_ms": 1001.0, "detail": "92% idle · 8% blocked in animation"}
    det = {"id": "main_thread_waits", "title": "", "rows": [old], "error": None, "checked": True}
    rep = {"window": {"duration_ms": 13324.0, "startup": {"type": "cold", "dur_ms": 398.0},
                      "start_anchor": {"glob": "bindApplication", "matches": 1},
                      "end_anchor": {"glob": "activityPause", "matches": 1}},
           "runs": 5, "detectors": [det]}
    said = plain.found(det, rep)
    assert said.startswith("The main thread waited 0.3 s for `Chrome_IOThread`"), said
    assert "3.8 s it sat idle" in said and "is not counted" in said, said
    assert plain.attention(det, rep) == plain.WORTH_A_LOOK, plain.attention(det, rep)


@check("main_thread_kernel_waits: the main thread held in the kernel, by the thread that let it out")
def _(report):
    """20 ms in `D` with `io_wait = 0` inside `inflate`, ended by NativeLoader
    while it ran `dlopen`: one row, named by the thread. Beside it, two of the
    main thread's kernel sleeps that must stay out: the disk (`io_wait = 1`,
    which is `io_wait`'s row) though the same thread ended it, and 2 ms of
    non-disk sleep that another process ended. Plain sleeps (`S`) are
    `main_thread_waits`', and a trace without the disk flag is silent here
    (the platform-state check)."""
    row = only_row(report, "main_thread_kernel_waits")
    assert (row["location"], row["count"], row["total_ms"], row["max_ms"]) \
        == ("NativeLoader", 1, 20.0, 20.0), row
    assert row["detail"] == (
        "waking inside dlopen: libimage.so 100% · main thread inside inflate 100%"), row


@check("composable names: counted in the trace, with what the recording asked for")
def _(report):
    """`compare` warns when one round had composable names and the other not,
    since they come with the app's Perfetto SDK loaded at its start. Read off
    the trace rather than off `runner.compose_names`: the calls in the
    window, and whether the recording's config held a `track_event` source.
    A contention slice ends in `(File.kt:61)` too, and is not a call."""
    from .config import Config
    assert report["environment"]["compose_names"] == {
        "asked": False, "calls": 10, "library": "tracing-perfetto"}, \
        report["environment"]["compose_names"]
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp) / "names.perfetto-trace"
        path.write_bytes(fixture.build(names=True))
        named = _analyze(path, Config(FIXTURE_CONFIG))
    assert named["environment"]["compose_names"] == {
        "asked": True, "calls": 10, "library": "tracing-perfetto"}, \
        named["environment"]["compose_names"]


@check("composable names: Tracing 2.0's are said to be, and were asked for whatever the config held")
def _(report):
    """`runtime-tracing` 1.13 and later writes the names through Tracing 2.0,
    into a trace the app keeps itself, which `runner.compose_names` asks for
    by a broadcast and appends to each repeat's trace: the recording's config
    holds no `track_event` source for it. The names are in the category
    `androidx.compose`, and the report says which library they came through,
    since the two cost the app's start differently and `compare` says so
    (#1385)."""
    named = _recorded(in_process=True)["environment"]["compose_names"]
    assert named == {"asked": True, "calls": 10, "library": "tracing-wire"}, named
    assert report["environment"]["compose_names"]["library"] == "tracing-perfetto", \
        report["environment"]["compose_names"]


@check("recomposition tracing: counted off the trace, never named, and refused against a round without it")
def _(report):
    """`runner.recomposition_tracing` asks Compose 1.13's recomposition
    tracing for why each scope recomposed. It slows composition several times
    over, so a round with it is for causes, not timing: the report says so at
    the top, and `compare` refuses it against a round without, as it refuses
    an emulator's report against a phone's (#1386). What it ran is read off
    the trace, its events in the category `androidx.compose` counted over the
    whole trace: a cold start's window ends at its first frame, before the
    first recomposition, and one counted in the window alone would read none
    for a round the tracing slowed. A state write's name carries the state's
    `toString()`, so the header counts them and names none."""
    from . import composenames, render, runner
    from . import main as cli
    recomposed = _recorded(in_process=True, recompose=True)
    counts = recomposed["environment"]["recomposition_tracing"]
    assert counts == {"groups": 4, "writes": 3, "invalidations": 1}, \
        f"the groups after the window are counted too: {counts}"
    assert report["environment"]["recomposition_tracing"] is None, \
        report["environment"]["recomposition_tracing"]
    said = "\n".join(render._recomposition_lines(counts))
    assert "4 recompose groups, 3 state writes, 1 direct invalidations" in said, said
    assert "Jane" not in said and "not measurements" in said, said
    assert composenames.recompose_wanted({"recomposition_tracing": True})
    assert composenames.wanted({"recomposition_tracing": True}), "it asks for the names too"
    assert composenames.RECOMPOSITION.name in runner.RECORDING_KNOBS
    refused = []
    for a, b in ((recomposed, report), (report, recomposed)):
        try:
            cli._same_recomposition(a, b, Path("a.json"), Path("b.json"))
        except ConfigError as e:
            refused.append(str(e))
    assert len(refused) == 2, f"a round with it was compared against one without: {refused}"
    assert "a.json was recorded with recomposition tracing, b.json without it" in refused[0], refused
    assert "a.json was recorded without recomposition tracing, b.json with it" in refused[1], refused
    cli._same_recomposition(recomposed, recomposed, Path("a.json"), Path("b.json"))
    cli._same_recomposition({"environment": {}}, recomposed, Path("a.json"), Path("b.json"))


def _causes() -> dict[str, dict]:
    """`recomposition_causes`' rows on the recomposition fixture, over the bar
    and under it, by location."""
    from . import report as report_mod
    det = next(d for d in _recorded(in_process=True, recompose=True)["detectors"]
               if d["id"] == "recomposition_causes")
    assert det["error"] is None and det["checked"] is True, det
    return {r["location"]: r for r in det["rows"] + det.get(report_mod.UNDER_ROWS, [])}


_VIA = ("via androidx.lifecycle.compose.FlowExtKt$collectAsStateWithLifecycle$1$1$1$1.emit "
        "(FlowExt.kt:179)")


@check("recomposition_causes: a cause is named by the app's innermost frame on its stack, or via the library past the runtime")
def _(report):
    """Compose 1.13's recomposition tracing writes each state write and
    invalidation with the stack that did it, innermost frame first, and
    trace_processor keeps it root first in `__intrinsic_track_event_callstacks`
    (#1387). The row is the cause's kind and the first frame from depth 0
    outside the libraries: the view model's `rename`, not the screen's lambda
    further out. A stack with none of the app's is named `via` the first
    frame past the Compose runtime, and a state write's value type, where it
    has one, keeps two such writes apart. The groups are what the flows
    reached, past the window too."""
    got = _causes()
    assert set(got) == {
        "State write of MutableState · com.example.app.ui.ProfileViewModel.rename (ProfileViewModel.kt:41)",
        f"State write of MutableState · {_VIA}",
        f"State write of MutableState<ScreenState> · {_VIA}",
        "Direct invalidation · com.example.app.ui.FeedScreenKt.FeedItem$lambda$0 (FeedScreen.kt:57)",
    }, sorted(got)


@check("recomposition_causes: the groups a cause set off, each once, and a nested one inside its own")
def _(report):
    """`groups` counts the recompose groups a cause's flows reached;
    `total_ms` adds up only those not nested in another of the same row, since
    groups nest and a nested one is the outer one's time already. A group two
    causes set off is in both rows. `detail` is what recomposed, the first of
    the app's composables inside each group, and the value types written. The
    bar is on `groups`: one cause of three groups is a row, the others are
    under it."""
    got = _causes()
    own = got["State write of MutableState · com.example.app.ui.ProfileViewModel.rename (ProfileViewModel.kt:41)"]
    assert (own["count"], own["groups"], own["total_ms"], own["max_ms"]) == (1, 3, 9.0, 6.0), own
    assert own["detail"] == ("com.example.app.ui.ProfileCard (Profile.kt:20) ×2 · "
                             "com.example.app.ui.ProfileName (Profile.kt:31) ×1 · value Profile"), own
    shared = [got[f"State write of MutableState · {_VIA}"],
              got[f"State write of MutableState<ScreenState> · {_VIA}"]]
    assert [(r["groups"], r["total_ms"]) for r in shared] == [(1, 3.0), (1, 3.0)], shared
    assert shared[1]["detail"].endswith(" · value ScreenState"), shared[1]
    later = got["Direct invalidation · com.example.app.ui.FeedScreenKt.FeedItem$lambda$0 (FeedScreen.kt:57)"]
    assert (later["groups"], later["total_ms"]) == (1, 4.0), later
    assert later["detail"] == "com.example.app.ui.FeedItem (FeedScreen.kt:50) ×1", later
    shown = rows(_recorded(in_process=True, recompose=True), "recomposition_causes")
    assert [r["location"] for r in shown] == [
        "State write of MutableState · com.example.app.ui.ProfileViewModel.rename (ProfileViewModel.kt:41)"], shown


@check("recomposition_causes: no state's value leaves the trace, only an object's type")
def _(report):
    """A state's name carries its `toString()`, which can be what the app
    shows: the fixture's hold a person's name and a PIN, and a shopping list
    shaped like a class without being one (#1387). None of it reaches the
    report, the detector's rows, the window's slice names or report.md. A
    value's type is kept only where the value is an object's own toString,
    `Profile(name=` here, and the list leaves none."""
    import json
    from . import report as report_mod
    rep = _recorded(in_process=True, recompose=True)
    for text in (json.dumps(rep), report_mod.to_markdown(rep)):
        leaked = [w for w in ("Jane", "4242", "milk", "Groceries", "(value=") if w in text]
        assert not leaked, leaked
    types = {r["detail"].rpartition(" · value ")[2] for r in _causes().values()
             if " · value " in r["detail"]}
    assert types == {"Profile", "ScreenState"}, types


@check("recomposition_causes: left out of an ordinary recording's report, neither missing nor turned off")
def _(report):
    """Recomposition tracing is for a recording of its own, never a timing
    round (#1386). A report of a recording without it leaves the detector out
    altogether: a warning that it could not run, on every timing round, would
    say nothing, and `turned off` is the config's word."""
    from . import report as report_mod
    assert "recomposition_causes" not in {d["id"] for d in report["detectors"]}
    assert "recomposition_causes" not in report["summary"]["absent_ids"]
    assert "recomposition_causes" not in report_mod.to_markdown(report)


@check("compile state: the app's own dex, and what the JIT and the verifier did in the window")
def _(report):
    """`compare` warns when two rounds ran the app compiled differently, since
    the same code runs at another speed compiled ahead of time than under
    the JIT. The state is ART's slice for the app's own dex, told by the path
    of the file it opened: the other package's dex before it, verified only,
    is not the app's. Only the window's JIT and verification count, a nested
    verification is its parent's time, and a class loader's check is not a
    class. All of it on background threads here, so none on the main one."""
    c = report["environment"]["compile"]
    assert c == {"filter": "speed-profile", "reason": "install-dm", "status": "up-to-date",
                 "jit": {"methods": 2, "ms": 10.0},
                 "verified": {"classes": 2, "ms": 5.0, "main_ms": 0.0}}, c


@check("composables: placed where the name says, and owned by the checkout")
def _(report):
    """The name carries the declaration's file and line, so the row goes
    straight there. And a build whose package is not the code's —
    `com.example.app.beta`, a benchmark build's suffix — still knows its own
    composables by the files the checkout holds where their package says."""
    import copy
    from . import place
    from .config import Config
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        src = root / "feature/feed/src/main/kotlin/com/example/app/ui"
        src.mkdir(parents=True)
        for name in ("FeedScreen", "FeedItem"):
            (src / f"{name}.kt").write_text("package com.example.app.ui\n", encoding="utf-8")
        rep = copy.deepcopy(report)
        place.annotate(rep, root)
        trace = root / "fixture.perfetto-trace"
        trace.write_bytes(fixture.build())
        project = {**FIXTURE_CONFIG["project"], "package": "com.example.app.beta"}
        cfg = Config({**FIXTURE_CONFIG, "project": project}, root / "echolot.yml")
        owned = locations(_analyze(trace, cfg), "composables")
    row = one_row(rep, "composables", "com.example.app.ui.FeedScreen (FeedScreen.kt:24)")
    assert row["code"] == "FeedScreen.kt:24", row
    assert row["places"][0]["file"] == \
        "feature/feed/src/main/kotlin/com/example/app/ui/FeedScreen.kt", row["places"]
    assert owned == locations(report, "composables"), owned


@check("repeated_work: one name entered from two places, at the same price")
def _(report):
    """The planted duplicate, and what the row has to say to be worth a row.

    `fill_presets` runs once under `stage_first` and once under
    `stage_again`, 90 ms and 95 ms. Every other detector reads that as two
    ordinary slices, and on the axis they all measure — how much — they are
    right. What makes it a finding is that the work had already been done.
    """
    row = one_row(report, "repeated_work", "fill_presets")
    assert row["count"] == 2, row
    assert row["total_ms"] == 185.0, row
    # Which two places is the reader's next question, so the row answers it
    # rather than sending them back to the trace.
    assert "stage_first" in row["detail"] and "stage_again" in row["detail"], row
    assert "SeedWorker" in row["detail"], row
    assert not row["detail"].startswith("near miss"), (
        "a row that cleared every gate is being reported as a near miss")


@check("repeated_work: a marker one level too deep comes back as a near miss")
def _(report):
    """The silence that means "you are one edit away", said out loud.

    `AGENTTMP_insert_preset` is a loop body entered from two callers: two
    callers, 52 ms, and occurrences from 2 ms to 24 ms. Every gate but the
    spread, which is exactly what a duplicate looks like when the marker is
    around the insert rather than around the unit that runs twice. Three
    hunts on one app produced that shape and read the silence as a clean
    trace.

    It is a hint and not a finding, so the row says which it is — and it
    exists only because the name carries the temporary prefix. `shared_helper`
    is the same shape without one and stays out, because re-wrapping a slice
    nobody planted is not advice anyone can take.
    """
    row = one_row(report, "repeated_work", "AGENTTMP_insert_preset")
    assert row["count"] == 6, row
    assert row["total_ms"] == 52.0, row
    assert row["detail"].startswith("near miss"), row
    assert "AGENTTMP_seed_first" in row["detail"], row
    assert "AGENTTMP_seed_again" in row["detail"], row
    # The advice is the point of the row: without it this is a row saying a
    # name occurred twice, which the count column has always said.
    assert "wrap the unit instead" in row["detail"], row
    # No trace number in `detail`, which is half of @identity: a ratio that
    # lands differently in each repeat would split one row into five.
    import re
    assert not re.search(r"\d+\.\d", row["detail"]), (
        "a run-varying number in `detail` will not survive merging repeats: "
        + row["detail"])


@check("repeated_work: a marker reached from three places is a helper, not a near miss")
def _(report):
    """Two callers exactly, where a finding is allowed three.

    `max_callers` is soft for a finding because the equal cost carries the
    claim on its own. A near miss has no equal cost to lean on — it is the
    caller count and nothing else — and three callers is a shared helper.
    The first live trace to produce one said so: `AGENTTMP_json_parse` under
    all three seeding stages, and "wrap the unit instead" is advice about a
    unit that does not exist.

    `AGENTTMP_parse_json` is that shape here: marked, over the floor, spread
    far past the gate, and reached from three places instead of two.
    """
    found = {r["location"] for r in rows(report, "repeated_work")}
    assert "AGENTTMP_parse_json" not in found, (
        "a marker entered from three callers was reported as a near miss; it "
        "is planted as a control and clears every other gate on purpose")


@check("repeated_work: a name another detector speaks for is not its business")
def _(report):
    """The rows this detector produced the first two times it ever fired.

    ART writes a contention as two nested slices, the outer one carrying how
    many threads are queued behind the lock. So one wait arrives under a
    different parent each time the queue is a different length: one name, two
    callers, the same price both times — every gate held, and nothing was
    entered from anywhere twice. The same shape came back from garbage
    collection on the first app nobody had tuned for, which is why the fix is
    a rule and not a list: this detector works the names no `*name_glob*`
    claims.

    The fixture plants the wait whole — `Lock contention on a monitor lock
    (owner tid: 4455)` twice, 24 and 25 ms, under two `monitor contention
    with owner …` parents differing only in `waiters=`. Both halves are
    `monitor_contention`'s by its mask, so both are out of reach here.

    The second half of the check is where the signal went. It must arrive
    under the heading that reads it correctly rather than disappear, and of
    the two headings this was never the right one.
    """
    for r in rows(report, "repeated_work"):
        assert "contention" not in str(r["location"]), (
            f"a lock wait came back as work done twice: {r}")
        assert "contention" not in str(r["detail"]), (
            f"a lock wait came back as a place work is called from: {r}")
    waiter = one_row(report, "monitor_contention", "LockWaiter")
    assert waiter["count"] == 2 and waiter["total_ms"] == 53.0, (
        "the planted wait must still be reported by the detector that owns "
        f"it, or the fixture proves nothing: {waiter}")


@check("repeated_work: the JIT compiling two methods is the runtime's work, not the app's done twice")
def _(report):
    """ART's JIT thread runs none of the app's code, so nothing on it is a row.

    On a journey of a release build the JIT compiled two methods on-stack and
    wrote each as `JIT compiling … (kind=Osr)` with `Compiling OSR` inside:
    one name, two callers, 45 ms together at the same price — every gate held,
    and no mask claims the runtime's compiler, so the leftovers rule let it
    through (#1126). The rule is the thread: `_runtime_thread` names ART's
    threads that never run the app's code, and their slices are left out.

    `fixture.runtime_compiles` plants exactly that beside the app's own
    duplicates, one on the main thread and one on a worker: leaving the JIT
    out must take nothing of the app's with it.
    """
    with tempfile.TemporaryDirectory() as tmp:
        trace = Path(tmp) / "runtime.perfetto-trace"
        trace.write_bytes(fixture.runtime_compiles())
        got = _analyze(trace, Config(FIXTURE_CONFIG))
    for r in rows(got, "repeated_work"):
        assert r["location"] != "Compiling OSR", (
            f"the JIT compiling two methods came back as work done twice: {r}")
        assert "Jit thread pool" not in str(r["detail"]), (
            f"a row on the runtime's compiler thread: {r}")
    main = one_row(got, "repeated_work", "load_feed")
    assert (main["count"], main["total_ms"]) == (2, 82.0), main
    assert "open_home" in main["detail"] and "open_search" in main["detail"], main
    worker = one_row(got, "repeated_work", "decode_page")
    assert (worker["count"], worker["total_ms"]) == (2, 71.0), worker
    assert worker["detail"].endswith("— on FeedLoader"), worker


@check("monitor_contention: a wait ART writes as two nested slices counts once")
def _(report):
    # LockWaiter waits twice, 26 and 27 ms, and ART writes each wait as
    # `monitor contention with owner …` with `Lock contention on a monitor
    # lock …` inside it. Summing both masks reported 4 waits and 102 ms. The
    # outer slice is the one kept: it names both frames, and its evidence is
    # what `code` places. The main thread's two waits are the inner shape
    # alone, and still count.
    waiter = one_row(report, "monitor_contention", "LockWaiter")
    assert (waiter["count"], waiter["total_ms"], waiter["max_ms"]) == (2, 53.0, 27.0), waiter
    assert waiter["detail"].startswith("monitor contention with owner Thread-3"), waiter
    main = one_row(report, "monitor_contention", "main")
    assert (main["count"], main["total_ms"]) == (2, 42.0), main


@check("monitor_contention: what the lock's owner was doing while the thread waited")
def _(report):
    """Running, the critical section is long; waiting for a CPU, the owner
    held the lock in the queue for a core; in the kernel or asleep, it waited
    for something else while it held this (#417). Two workers of one pool
    wait for StoreWriter at once, 100..200 and 130..170, and each wait is
    split by StoreWriter's states over its own time: a join of both waits
    against the owner's states in one go drops a part of the second without
    a word. The main thread waited for StoreWriter before the trace had any
    state of it, which is `unknown`; Lonely's owner is no thread of the
    process, and its row says nothing of it. The shares come after the
    slice's name, and both of its frames are still placed, and still shown
    when a view cuts the evidence short."""
    from . import place
    from . import render as render_mod
    with tempfile.TemporaryDirectory() as tmp:
        got = _analyze(other_thread_trace(Path(tmp) / "other.perfetto-trace"),
                       Config(OTHER_CONFIG))
        src = Path(tmp) / "checkout" / "com" / "example"
        src.mkdir(parents=True)
        (src / "Store.java").write_text(
            "package com.example;\npublic class Store {\n"
            "    public void update(String key) { }\n"
            "    public Object find() { return null; }\n}\n", encoding="utf-8")
        place.annotate(got, Path(tmp) / "checkout", None)
    pool = one_row(got, "monitor_contention", "DefaultDispatch")
    assert (pool["count"], pool["total_ms"], pool["max_ms"]) == (2, 140.0, 100.0), pool
    said = " · owner: running 46%, waiting for a CPU 21%, in the kernel 14%, asleep 18%"
    assert pool["detail"] == OTHER_LONG + said, pool["detail"]
    assert [p["symbol"] for p in pool.get("places") or []] == [
        "com.example.Store.update", "com.example.Store.find"], pool.get("places")
    main = one_row(got, "monitor_contention", "main")
    assert main["detail"] == ("Lock contention on a monitor lock (owner tid: 7403) · owner "
                              "StoreWriter in writeAll · waiting in AppStart · owner: "
                              "running 50%, unknown 50%"), main["detail"]
    lonely = one_row(got, "monitor_contention", "Lonely")
    assert lonely["detail"] == ("Lock contention on a monitor lock (owner tid: 9999) · "
                                "waiting in refresh"), lonely["detail"]
    view = render_mod.detector_view(got, "monitor_contention")
    line = next(ln for ln in view.splitlines() if ln.startswith("| DefaultDispatch"))
    assert line.endswith(f"| monitor contention with …{said} |"), line
    # On the fixture: two owners of the main thread's locks, one running,
    # one asleep; LockWaiter's owner is no thread of the process.
    assert one_row(report, "monitor_contention", "main")["detail"].endswith(
        " · owner: running 71%, asleep 29%"), rows(report, "monitor_contention")
    assert "owner:" not in one_row(report, "monitor_contention", "LockWaiter")["detail"]


@check("repeated_work: the boundary moves when a mask does")
def _(report):
    """The rule is only a rule if it follows the masks rather than copies them.

    `_claimed_name` is built from what the detectors declare, the project's
    overrides included. Widen `monitor_contention`'s mask to a name this
    detector reports, and that name becomes the other detector's business:
    the row leaves.

    That is the control the whole rule rests on. Silence proves nothing on its
    own: a detector that had simply stopped working would be just as quiet,
    and so would one carrying a hand-written copy of somebody else's glob.
    Costs a second session over the fixture, which is what it takes to run the
    pipeline with one mask moved. The other way round it once brought back
    the lock wait under its two `waiters=` parents, which the fold of the
    runtime's numbers now makes one caller (#831).
    """
    before = {r["location"] for r in rows(report, "repeated_work")}
    assert "fill_presets" in before, f"the fixture no longer plants the row: {sorted(before)}"
    with tempfile.TemporaryDirectory() as tmp:
        trace = Path(tmp) / "fixture.perfetto-trace"
        trace.write_bytes(fixture.build())
        claimed = _analyze(trace, Config(FIXTURE_CONFIG), cli_overrides={
            "monitor_contention": {"name_glob": "fill_presets"}})
    names = {r["location"] for r in rows(claimed, "repeated_work")}
    assert "fill_presets" not in names, (
        "with a mask claiming it, `repeated_work` should leave the row to that "
        f"detector — the exclusion is not following the masks: {sorted(names)}")


@check("repeated_work: a loop, a shared helper and unequal work are not repeats")
def _(report):
    """The three shapes that share one feature with a duplicate.

    Each is planted for one gate, and between them they are why this is a
    detector rather than "the count column, read carefully":

      `insert_row`      ten times under one caller. Repetition is the normal
                        state of a trace; a loop is repetition by design.
      `util_fn`         four callers, 12 ms each. A helper reached from
                        everywhere is a shared utility, and this is the gate
                        the detector's own header calls its softest.
      `shared_helper`   two callers, 5 ms against 80 ms. The same name over
                        different work — and identical work costs an
                        identical amount, which is the whole signal.

    All three clear the size floor. If any of them ever appears here, the
    detector has become a count of names.

    `shared_helper` carries a second job since the near miss went in. It is
    that row's shape exactly — two callers, a spread far past the gate, over
    the floor — minus the temporary prefix. So it is what keeps the near miss
    from being a general licence to report wide-spread names: silent here,
    reported there, and the prefix is the only difference between them.
    """
    found = {r["location"] for r in rows(report, "repeated_work")}
    for quiet in ("insert_row", "util_fn", "shared_helper"):
        assert quiet not in found, (
            f"{quiet} was reported as repeated work; it is planted as a "
            f"control and clears the floor on purpose")
    # And the thread carrying all of this stays out of the blind-spot answer:
    # its Running time sits inside a depth-0 slice, so it is fully covered.
    assert not [r for r in rows(report, "uninstrumented_cpu")
                if "SeedWorker" in str(r.get("location", ""))], \
        "the thread planted for one detector turned up in another's answer"


@check("runnable_starvation: 50 ms in state R")
def _(report):
    row = only_row(report, "runnable_starvation")
    assert row["location"] == "OkHttp Dispatcher", row
    assert row["total_ms"] == 50.0, row
    # The state names the row and has its own column; a background
    # thread's row has no evidence beyond it, and none repeats it (#515).
    assert (row["state"], row.get("detail")) == ("R", None), row
    # The fixture never crowds the cores: no line about it in the header.
    crowd = dict(report["window"]["crowding"])
    # And other processes took little of the CPUs: `com.other.app`'s one
    # stretch on CPU 5, 500 ms of 9 cores × 1005 ms.
    outside = crowd.pop("outside")
    assert crowd == {"threads": 13, "cores": 9, "peak": 5, "above_cores_ms": 0.0}, crowd
    assert outside["pct"] == 5.5 and outside["top"][0]["name"] == "com.other.app", outside


@check("runnable_starvation: who held the core the main thread waited for")
def _(report):
    """The crowded variant: the main thread queues 30 ms for CPU 0, which runs
    a thread of the app for 18 of them, another process's for 8, and nothing
    for 4. Of the other cores, CPUs 2, 4 and 6 stand idle the whole time and
    CPU 8 for 20 ms: 3.7 idle on average. The 1 ns stretches of `R` that every
    wakeup in this fixture leaves are counted, and change no share. Twelve
    threads of the app then queue on CPU 9 beside the running main thread,
    more than the ten cores the trace has from 889 ms to 953."""
    from .config import Config
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp) / "crowded.perfetto-trace"
        path.write_bytes(fixture.build(crowded=True))
        crowded = _analyze(path, Config(FIXTURE_CONFIG))
    main = [r for r in rows(crowded, "runnable_starvation") if r["location"] == "main"]
    assert len(main) == 1, rows(crowded, "runnable_starvation")
    row = main[0]
    assert (row["state"], row["total_ms"]) == ("R", 30.0), row
    assert row["detail"] == (
        "its core held by the app 60% (CrowdWorker most), other "
        "processes 27%, idle 13% · 3.7 other cores idle on average"), row
    crowd = {k: v for k, v in crowded["window"]["crowding"].items() if k != "outside"}
    assert crowd == {"threads": 26, "cores": 10, "peak": 13, "above_cores_ms": 64.0}, crowd


# The names the processes that draw an app go by on phones of other makers, and
# load that is no part of drawing it.
DRAWING_NAMES = ("/system/bin/surfaceflinger", "system_server", "com.android.systemui",
                 "/vendor/bin/hw/vendor.qti.hardware.display.composer-service",
                 "/vendor/bin/hw/android.hardware.composer.hwc3-service.pixel",
                 "/vendor/bin/hw/android.hardware.graphics.allocator@4.0-service",
                 "crtc_commit:140", "kgsl_worker_thr", "zygote64",
                 "com.sec.android.app.launcher", "com.google.android.apps.nexuslauncher",
                 "com.miui.home", "/system/bin/traced_probes", "/apex/com.android.adbd/bin/adbd")
OTHER_LOAD = ("com.other.app", "sh", "/system/bin/dex2oat64", "/system/bin/installd",
              "com.google.android.gms", "org.telegram.messenger", "kworker/u16:1")


@check("crowding: the processes that draw the app are counted apart from other load")
def _(report):
    """#914: SurfaceFlinger, system_server, SystemUI and the composer HAL took
    45–55% of the CPUs' time in quiet cold starts of Wikipedia on an SM-F711B,
    a 287 ms window on 8 cores, and each of 21 was told to record again with
    nothing else running. Here they fill every stretch of the window a
    core stands idle in: their share is `platform_pct`, `pct` and `top` stay
    what other processes took, as in the plain fixture, and the header says
    nothing. Another app, dex2oat or a shell loop stays other load."""
    from . import report as report_mod
    from .analyze import platform_process
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp) / "drawing.perfetto-trace"
        path.write_bytes(fixture.build(drawing=True))
        drawn = _analyze(path, Config(FIXTURE_CONFIG))
    outside = drawn["window"]["crowding"]["outside"]
    plain = report["window"]["crowding"]["outside"]
    assert (outside["pct"], outside["top"]) == (plain["pct"], plain["top"]), (outside, plain)
    assert outside["platform_pct"] > 70 and plain["platform_pct"] == 0.0, (outside, plain)
    assert "Other processes took" not in report_mod.to_markdown(drawn)
    assert [n for n in DRAWING_NAMES if not platform_process(n)] == []
    assert [n for n in OTHER_LOAD if platform_process(n)] == []


@logic("crowding: repeats keep the drawing processes' median share, and compare does not "
       "set a report that counted them as other load against one that does not")
def _(report):
    """A report from before #914 has no `platform_pct`, and its `pct` holds
    the drawing processes: 57% on a Wikipedia cold start against 10% read
    now. Set side by side, that is 47 points of load nobody added, and
    `environment-load` would send the reader to record the old side again."""
    from . import compare as compare_mod
    from . import report as report_mod

    def repeat(pct: float, platform: float | None) -> dict:
        outside = {"pct": pct, "top": [{"name": "logd", "uid": 1036, "processes": 1,
                                        "pct": 2.0}]}
        if platform is not None:
            outside["platform_pct"] = platform
        return {"window": {"crowding": {"threads": 40, "cores": 8, "peak": 9,
                                        "above_cores_ms": 5.0, "outside": outside}}}

    merged = report_mod._merge_crowding([repeat(10.0, 46.0), repeat(9.0, 44.0),
                                         repeat(12.0, 55.0)])
    assert (merged["outside"]["pct"], merged["outside"]["platform_pct"]) == (10.0, 46.0), merged

    def load(before: dict, after: dict) -> list[str]:
        return [w["id"] for w in compare_mod._outside_moved(before, after)]

    old, new, busy = repeat(57.0, None), repeat(10.0, 46.0), repeat(70.0, 46.0)
    assert load(old, new) == [], "an old report against a new one"
    assert load(new, busy) == ["environment-load"], "a busy round read the way the quiet one is"


@check("uninstrumented_cpu: found the thread without a single slice")
def _(report):
    got = [r for r in rows(report, "uninstrumented_cpu")
           if r["location"] == "DefaultDispatcher-worker-#"]
    assert len(got) == 1, rows(report, "uninstrumented_cpu")
    assert got[0]["total_ms"] == 300.0, f"Running inside the window: {got[0]}"
    assert got[0]["count"] == 0, got[0]
    assert got[0]["covered_ms"] == 0.0, got[0]
    # WellInstrumented: 180 ms of slices over 200 ms Running → not blind
    # HeapTaskDaemon:    80 ms of slices over 100 ms Running → not blind


@check("uninstrumented_cpu: coverage is measured on CPU time, not wall clock")
def _(report):
    # BlockingIO-1 sleeps inside its slice: the slice runs 300 ms while the
    # thread is on CPU for only 60 of them, plus 100 ms of Running with no
    # slices at all. Comparing slice duration against on-CPU time would give
    # 300 of 160 = 188% and hide the blind spot. A live cold start showed
    # exactly that: 217% on the main thread. The row's time is the 100 ms
    # outside the slice, and with the 60 inside it adds up to the 160.
    got = [r for r in rows(report, "uninstrumented_cpu")
           if r["location"] == "BlockingIO-#"]
    assert len(got) == 1, (
        "a thread sleeping inside a slice must still count as blind: "
        f"{rows(report, 'uninstrumented_cpu')}"
    )
    assert got[0]["total_ms"] == 100.0, got[0]
    assert got[0]["covered_ms"] == 60.0, (
        f"expected the Running/slice intersection, not the slice length: {got[0]}"
    )


@check("uninstrumented_cpu: the main thread's CPU outside slices is a row, "
       "however much of the rest is marked")
def _(report):
    """A cold start whose main thread is marked up at the top level, and a
    busy loop of 300 ms planted on it with no section around it (see
    `fixture.blind_main`). The main thread is 79% covered, and the share that
    keeps a well-marked thread out of the rows kept this one out: on a real
    project such a loop grew the window by 277 ms and gave no row in either
    report, nor in `compare`.

    The row is the 325 ms outside every slice, the loop and the gaps, and
    ranks below the pool's 350 though the main thread spent four times its
    CPU. Its stretch counts as one the rows explain. Room's thread, 75%
    covered with 100 ms outside, stays out: the share still holds for every
    other thread. And the same start without the loop has no main-thread
    row: 25 ms between slices is under the bar.
    """
    cfg = Config({**FIXTURE_CONFIG, "scenario": {
        "name": "blind", "start": {"name": "bindApplication"},
        "end": {"name": "Screen.firstFrame"}}})
    with tempfile.TemporaryDirectory() as tmp:
        got = {}
        for loop in (fixture.BLIND_LOOP_MS, 0):
            path = Path(tmp) / f"blind-{loop}.perfetto-trace"
            path.write_bytes(fixture.blind_main(loop))
            got[loop] = _analyze(path, cfg)
    planted = [(r["location"], r["total_ms"], r["covered_ms"], r["detail"])
               for r in rows(got[fixture.BLIND_LOOP_MS], "uninstrumented_cpu")]
    assert planted == [
        ("DefaultDispatch", 350.0, 0.0, "100.0% of CPU outside slices"),
        ("main", 325.0, 1195.0, "21.0% of CPU outside slices"),
    ], planted
    main = got[fixture.BLIND_LOOP_MS]["window"]["main_thread"]
    assert (main["window_ms"], main["in_rows_ms"]) == (1520.0, 1515.0), main
    healthy = [r["location"] for r in rows(got[0], "uninstrumented_cpu")]
    assert healthy == ["DefaultDispatch"], healthy


@check("compare lists a slice name in every run of one side and in no run of the "
       "other, whatever numbers each run gave the rest")
def _(report):
    """The busy loop above, as two builds of three cold starts each: on a
    real project such a loop gave no row on either side, and the one name
    in all ten traces after and in none before was the JIT compilation of
    the method the loop is in, which is where the code is. Agents found it
    by setting two sets of `names` against each other in a script (#610).

    Here the build with the loop compiles that method beside one both
    builds compile, from another install directory. Every repeat gives its
    frames, the render thread's fences and a pool's thread numbers of its
    own. Of all of it, the compilation is the one name after only, and none
    is before only."""
    from . import compare as compare_mod
    from . import report as report_mod
    cfg = Config({**FIXTURE_CONFIG, "scenario": {
        "name": "blind", "start": {"name": "bindApplication"},
        "end": {"name": "Screen.firstFrame"}}})
    with tempfile.TemporaryDirectory() as tmp:
        sides = {}
        for side, loop, runs, install, jit in (
                ("before", 0, range(0, 3), fixture.INSTALL[0], (fixture.JIT_BOTH,)),
                ("after", fixture.BLIND_LOOP_MS, range(10, 13), fixture.INSTALL[1],
                 (fixture.JIT_BOTH, fixture.JIT_NEW))):
            reports = []
            for run in runs:
                path = Path(tmp) / f"{side}-{run}.perfetto-trace"
                path.write_bytes(fixture.blind_main(loop, run=run, install=install, jit=jit))
                reports.append(_analyze(path, cfg))
            sides[side] = report_mod.aggregate(reports)
    cmp = compare_mod.build(sides["before"], sides["after"],
                            before_path="a.json", after_path="b.json")
    got = {side: [(r["name"], r["runs"], r["other"], r["threads"]) for r in cmp["names"][side]]
           for side in ("before", "after")}
    from . import names as names_mod
    new = names_mod.slice_across_builds(fixture.jit_name(fixture.JIT_NEW, fixture.INSTALL[1]))
    assert got == {"before": [], "after": [(new, "3/3", "0/3", "Jit thread pool")]}, got
    assert "/data/app/~~#/com.example.app-#/base.apk" in new, new


def _blind_sides(sides: dict[str, list[dict]]) -> dict[str, dict]:
    """Each side's three starts of `fixture.blind_main`, each drawn with its
    own arguments, merged the way `analyze` merges a set."""
    from . import report as report_mod
    cfg = Config({**FIXTURE_CONFIG, "scenario": {
        "name": "blind", "start": {"name": "bindApplication"},
        "end": {"name": "Screen.firstFrame"}}})
    out = {}
    with tempfile.TemporaryDirectory() as tmp:
        for side, runs in sides.items():
            reports = []
            for run, kwargs in enumerate(runs):
                path = Path(tmp) / f"{side}-{run}.perfetto-trace"
                path.write_bytes(fixture.blind_main(0, run=run, **kwargs))
                reports.append(_analyze(path, cfg))
            out[side] = report_mod.aggregate(reports)
    return out


@check("a window's identity hash is folded: the same window in another process "
       "is the same row and the same name")
def _(report):
    """ViewRootImpl names the slices of the app's window after its identity
    hash, `draw-VRI[MainActivity]@5c1f3e2`, which every process picks anew.
    Two processes of one scroll, before and after a new build went in, read
    as one row gone and one new, and nine names of the window's buffer queue
    on each side in the names only one side has (#1041). Here the starts
    before are three processes with three hashes, one of them all letters,
    and the starts after one more: one row of three runs a side, matched by
    its name, and no name on one side only."""
    from . import compare as compare_mod
    hashes = fixture.WINDOW_HASHES
    sides = _blind_sides({"before": [{"window": h} for h in hashes[:3]],
                          "after": [{"window": hashes[3]}] * 3})
    draw = fixture.window_name("draw-VRI", "#")
    for side, merged in sides.items():
        found = [(r["location"], r["runs"]) for r in rows(merged, "main_thread_block")
                 if "VRI" in r["location"]]
        assert found == [(draw, "3/3")], (side, found)
    cmp = compare_mod.build(sides["before"], sides["after"],
                            before_path="a.json", after_path="b.json")
    paired = [(r["change"], r["matched_by"]) for r in cmp["rows"] if r["location"] == draw]
    assert paired == [("steady", "exact")], [(r["location"], r["change"]) for r in cmp["rows"]]
    assert cmp["names"]["before"] == cmp["names"]["after"] == [], cmp["names"]


def _cut_sides() -> dict[str, dict]:
    """`fixture.cut_names` three times under a four-digit pid and the ninth
    pool, and three times under a five-digit pid and the twelfth, each side
    merged the way `analyze` merges a set."""
    from . import report as report_mod
    out = {}
    with tempfile.TemporaryDirectory() as tmp:
        for side, pid, pool in zip(("before", "after"), fixture.CUT_PIDS, fixture.CUT_POOLS, strict=True):
            reports = []
            for run in range(3):
                path = Path(tmp) / f"{side}-{run}.perfetto-trace"
                path.write_bytes(fixture.cut_names(pid, pool))
                reports.append(_analyze(path, Config(FIXTURE_CONFIG)))
            out[side] = report_mod.aggregate(reports)
    return out


@check("a thread's name the kernel cut is the same row as the name whole: "
       "a five-digit pid moves nothing in compare")
def _(report):
    """The kernel keeps fifteen bytes of a thread's name. Under a four-digit
    pid the process's binder thread is `HwBinder:9871_1`, under a five-digit
    one `HwBinder:10234_`, and the twelfth pool's worker `pool-12-thread-`
    where the ninth's was `pool-9-thread-1`. Folded as they were cut, one
    build against itself on one phone, started on two days, read as rows
    gone and rows new, and as moves that hold (#1077). Here both sides have
    each thread's row under the name whole folds to, with the name the trace
    had kept in `variants`; `compare` pairs them by name, steady, and no
    name is on one side only."""
    from . import compare as compare_mod
    sides = _cut_sides()
    whole = ["HwBinder:#_#", "pool-#-thread-#"]
    for (side, merged), pid, pool in zip(sides.items(), fixture.CUT_PIDS, fixture.CUT_POOLS, strict=True):
        kept = [fixture.cut_threads(pid, pool)[pid + k] for k in (1, 2)]
        for det in ("runnable_starvation", "uninstrumented_cpu"):
            found = sorted((r["location"], r["runs"], (r.get("variants") or {}).get("location", [None])[0])
                           for r in rows(merged, det) if r["location"] != "main")
            assert found == [(w, "3/3", k) for w, k in zip(whole, kept, strict=True)], (side, det, found)
    cmp = compare_mod.build(sides["before"], sides["after"],
                            before_path="a.json", after_path="b.json")
    moved = [(r["detector"], r["location"], r["change"], r.get("holds"))
             for r in cmp["rows"] if r["change"] != "steady" or r.get("holds")]
    assert not moved, moved
    assert cmp["names"]["before"] == cmp["names"]["after"] == [], cmp["names"]


@check("compare judges a slice a temporary marker took all the self time of "
       "on its total, and a marker under every floor is a marker")
def _(report):
    """A marker around the whole of `onCreate` leaves the slice it sits in,
    the one that held the regression, next to no self time. Under the floor
    the report keeps a row at, it was no row at all, and `compare` read it
    as gone; two markers under the floor read as new work in the names one
    side has (#1039). Here `activityStart` keeps 0.4 ms of its 200 once
    `AGENTTMP_activity_start` is in it, and a 3 ms marker sits in a frame.
    The report keeps `activityStart` under the bar; `compare` judges it on
    its total, steady, and names it in the warning beside both markers,
    and both ways round; no marker is in the names table."""
    from . import compare as compare_mod
    from .mark import DEFAULT_PREFIX
    window = {"window": fixture.WINDOW_HASHES[0]}
    sides = _blind_sides({"before": [window] * 3, "after": [{**window, "marked": True}] * 3})
    block = next(d for d in sides["after"]["detectors"] if d["id"] == "main_thread_block")
    below = (block.get("below") or {}).get("rows") or []
    start = [(r["self_ms"], r["total_ms"]) for r in below if r["location"] == "activityStart"]
    assert start == [(fixture.START_LEFT_MS, 200.0)], below
    markers = [fixture.MARK_START, fixture.MARK_SMALL]
    for before, after, side, warning, said in (
            ("before", "after", "after", "instrumentation", "went into them"),
            ("after", "before", "before", "instrumentation-removed", "came back from them")):
        cmp = compare_mod.build(sides[before], sides[after], before_path="a.json",
                                after_path="b.json", temp_prefix=DEFAULT_PREFIX)
        row = next(r for r in cmp["rows"] if r["location"] == "activityStart")
        assert (row["metric"], row["change"], row.get("under_bar"),
                row["into_markers"]["side"]) == ("total_ms", "steady", side, side), row
        assert not [r["location"] for r in cmp["rows"] if r["change"] in ("appeared", "vanished")
                    and not r["location"].startswith(DEFAULT_PREFIX)], cmp["rows"]
        text = next(w["text"] for w in cmp["warnings"] if w["id"] == warning)
        assert all(f"`{m}`" in text for m in markers), text
        assert f"`activityStart` ({200 - fixture.START_LEFT_MS:g} ms)" in text and said in text, text
        assert cmp["names"]["before"] == cmp["names"]["after"] == [], cmp["names"]


@check("analyze --noise splits the set against itself the way compare compares, "
       "and says the same numbers twice")
def _(report):
    """The busy loop above, eight cold starts of one build recorded in two
    sittings of four, the second 40 ms slower in the loop. Split in two
    every way there is, each pair of halves merged and compared as
    `analyze` and `compare` do it: nothing changed between the halves, so
    what holds is the set's own noise (#569). The same reports give the
    same reading twice; the first sitting is set against the second, where
    the directories change; and the window, which the 40 ms moved, holds
    there and in few of the random splits."""
    from . import noise
    cfg = Config({**FIXTURE_CONFIG, "scenario": {
        "name": "blind", "start": {"name": "bindApplication"},
        "end": {"name": "Screen.firstFrame"}}})
    reports = []
    with tempfile.TemporaryDirectory() as tmp:
        for run in range(8):
            where = Path(tmp) / ("first" if run < 4 else "second")
            where.mkdir(exist_ok=True)
            path = where / f"blind_iter{run:03d}.perfetto-trace"
            later = 40 if run >= 4 else 0
            path.write_bytes(fixture.blind_main(fixture.BLIND_LOOP_MS + 7 * (run % 4) + later,
                                                run=run))
            reports.append(_analyze(path, cfg))
    once, again = noise.read(reports), noise.read(reports)
    assert once == again and noise.to_markdown(once) == noise.to_markdown(again)
    rnd, order = once["random"], once["in_order"]
    assert (rnd["splits"], rnd["of"], rnd["sizes"]) == (35, 35, [4, 4]), rnd
    assert rnd["tested"]["median"] > 0, rnd
    assert (order["at"], order["sizes"]) == ("sittings", [4, 4]), order
    assert order["window"] is True and rnd["window_held"] * 20 <= rnd["splits"], once
    assert "the first sitting against the second" in noise.to_markdown(once)


@logic("compare --plain says in how many launches a name of one side was, as the table does")
def _(report):
    """From five runs a name may be missing from one of them and still be
    listed, and the table says `4/5 against 0/5`. The plain reading said
    "In every launch after and in none before" of such a name, a wait a
    reader then took for one every launch made (#851). Here a name in all
    five runs after and one in four: the sentence opens with both, and says
    which name missed a run."""
    from . import compare as compare_mod
    from . import moves
    from . import report as report_mod

    def with_names(tag: str, runs: list[dict[str, float]]) -> dict:
        side = _set_of(tag, len(runs))
        side[report_mod.SLICE_NAMES] = report_mod._merge_names([{report_mod.NAMES_ALL: {
            name: {"total_ms": ms, "max_ms": ms, "threads": ["main"]} for name, ms in run.items()}}
            for run in runs])
        return side
    before = with_names("a", [{"common": 30.0}] * 5)
    for runs, said in (([{"common": 30.0, "wait": 2.0}] * 4 + [{"common": 30.0}],
                        "In 4 of 5 runs after and in none before: `wait` (2 ms a run, main)."),
                       ([{"common": 30.0, "load": 6.0, "wait": 2.0}] * 4 + [{"common": 30.0, "load": 6.0}],
                        "In every run after, or all but one, and in none before: `load` (6 ms a run, "
                        "main), `wait` (2 ms a run in 4 of 5, main).")):
        after = with_names("b", runs)
        cmp = compare_mod.build(before, after, before_path="a.json", after_path="b.json")
        note = next((n for n in moves.read(before, after, cmp)["notes"] if n["id"] == "names"), None)
        assert note is not None and note["text"].startswith(said), note


@check("a row over a pool says how many threads it adds up, and the main "
       "thread's row is `main`")
def _(report):
    """Three coroutine workers under one cut name, the main thread, and a
    worker that carries the process's name (`fixture.pool`). The pool's rows
    add up three threads, and say so: 450 ms on a CPU with no slice in a
    395 ms window read as one thread's until a reader counted them (#511).
    The main thread's rows are `main`, told apart by its tid: by name the
    worker's 25 ms wait was added to the main thread's 30, and the worker's
    60 ms of blind CPU became a main-thread row 15% outside slices. The main
    thread's 25 ms ready for a core counts in the window's account beside its
    30 ms wait: matched on a `detail` that no longer carried the state (#515),
    it had stopped counting."""
    got = pool_report()

    def of(det_id: str) -> list[tuple]:
        return [(r["location"], r["threads"], r["total_ms"]) for r in rows(got, det_id)]
    assert of("monitor_contention") == [
        ("DefaultDispatch", 3, 60.0), ("main", 1, 30.0), ("com.example.app", 1, 25.0)], (
        rows(got, "monitor_contention"))
    assert of("runnable_starvation") == [("DefaultDispatch", 3, 90.0), ("main", 1, 25.0)], (
        rows(got, "runnable_starvation"))
    assert of("uninstrumented_cpu") == [
        ("DefaultDispatch", 3, 450.0), ("com.example.app", 1, 60.0)], (
        rows(got, "uninstrumented_cpu"))
    main = got["window"]["main_thread"]
    assert (main["window_ms"], main["in_rows_ms"]) == (395.0, 55.0), main
    from . import plain as plain_mod
    said = plain_mod.render(got, width=400)
    assert ("`DefaultDispatch…` (3 threads together) waited 60 ms for a lock" in said), said


@check("compare reads an older report's main-thread row as `main`")
def _(report):
    """A report from before #511 names the main thread's row as the kernel
    names the thread, and its rows carry no `threads`. Read under that name,
    the main thread's row would be gone from one side of `compare` and new on
    the other; it is the same row, and is paired."""
    from . import compare as compare_mod
    new = pool_report()
    kernel = new["window"]["process"][-15:]

    def older(d: dict) -> dict:
        if d["id"] not in ("monitor_contention", "runnable_starvation"):
            return d
        kept = [{k: v for k, v in r.items() if k != "threads"} for r in d["rows"]
                if r["location"] != kernel]
        return {**d, "rows": [{**r, "location": kernel} if r["location"] == "main" else r
                              for r in kept]}
    old = {**new, "detectors": [older(d) for d in new["detectors"]]}
    cmp = compare_mod.build(old, new, before_path="a.json", after_path="b.json")
    main = [(r["detector"], r["location"], r["change"], r["delta_ms"]) for r in cmp["rows"]
            if r["detector"] in ("monitor_contention", "runnable_starvation")
            and r["location"] in ("main", kernel)]
    assert sorted(main) == [("monitor_contention", "com.example.app", "appeared", 25.0),
                            ("monitor_contention", "main", "steady", 0.0),
                            ("runnable_starvation", "main", "steady", 0.0)], main


@check("uninstrumented_cpu: the samples in a blind spot name what ran there")
def _(report):
    # The worker's 28 stacks. What ran is the first named method from the
    # top: GzipSink.write under zlib's deflate on 15, Store.parse under ART's
    # interpreter on 5. A stack with no method named is named by its first
    # name, the read barrier's, read out of its mangled form, on 6; one with no
    # name at all by its file, on 2. The nearest frame of ours: Store.save on
    # 10, Store.parse on 5; of the stacks with nothing of ours, 5 reached the
    # thread's start and 8 were cut short in the framework. The two samples
    # that came without a stack are counted and name nothing.
    row = next(r for r in rows(sampled_report(), "uninstrumented_cpu")
               if r["location"] == "DefaultDispatcher-worker-#")
    s = row["stacks"]
    assert (s["samples"], s["with_stack"]) == (30, 28), s
    assert [(e["frame"], e["samples"]) for e in s["leaf"]] == [
        ("okio.GzipSink.write", 15), ("art::ReadBarrier::Mark", 6),
        ("com.example.app.Store.parse", 5), ("[boot-framework.oat]", 2)], s["leaf"]
    assert [(e["frame"], e["samples"], e.get("stack")) for e in s["ours"]] == [
        ("com.example.app.Store.save", 10, None), (None, 8, "cut"),
        ("com.example.app.Store.parse", 5, None), (None, 5, "whole")], s["ours"]
    assert row["detail"].endswith(
        " · 28 stacks: GzipSink.write 54%, ReadBarrier::Mark 21%"
        " · ours: Store.save 36%, cut 29%"), row["detail"]
    # Without samples, the row says what it always said.
    plain = next(r for r in rows(report, "uninstrumented_cpu")
                 if r["location"] == "DefaultDispatcher-worker-#")
    assert "stacks" not in plain and " · " not in plain["detail"], plain


@check("uninstrumented_cpu: a sample inside a slice is not the blind spot's")
def _(report):
    # BlockingIO-1 is on a CPU twice: in [200, 260], inside
    # `blocking_io_wait`, and sampled six times on Disk.readSync there; and in
    # [600, 700], after the slice closed, sampled ten times on Disk.checksum.
    # Only the second stretch is a blind spot.
    row = next(r for r in rows(sampled_report(), "uninstrumented_cpu")
               if r["location"] == "BlockingIO-#")
    s = row["stacks"]
    assert (s["samples"], s["with_stack"]) == (10, 10), s
    assert [e["frame"] for e in s["leaf"]] == ["com.example.app.Disk.checksum"], s


@check("uninstrumented_cpu: a row keeps each function's share of its stacks, self and inclusive, for compare")
def _(report):
    """What `compare` sets against the other side's (#1065): each function's
    share of the worker's 28 stacks. Self is what ran, the evidence's rule:
    GzipSink.write 15, the read barrier 6, Store.parse 5, the unnamed
    framework 2. Inclusive is every method anywhere on a stack, once a stack:
    the pool's two frames under the 20 stacks that reach the thread's start,
    GzipSink.write 15, Store.save 10, Store.load and Store.parse 5. In the
    shape of a set of one run, and nothing left out of either list."""
    row = next(r for r in rows(sampled_report(), "uninstrumented_cpu")
               if r["location"] == "DefaultDispatcher-worker-#")
    fx = row["functions"]
    assert (fx["runs"], fx["stacks"]) == (1, [28]), fx
    assert [(e["frame"], e["values"]) for e in fx["self"]] == [
        ("okio.GzipSink.write", [53.6]), ("art::ReadBarrier::Mark", [21.4]),
        ("com.example.app.Store.parse", [17.9]), ("[boot-framework.oat]", [7.1])], fx["self"]
    assert [(e["frame"], e["values"]) for e in fx["inclusive"]] == [
        ("kotlinx.coroutines.DispatchedTask.run", [71.4]),
        ("kotlinx.coroutines.scheduling.CoroutineScheduler$Worker.run", [71.4]),
        ("okio.GzipSink.write", [53.6]), ("com.example.app.Store.save", [35.7]),
        ("com.example.app.Store.load", [17.9]), ("com.example.app.Store.parse", [17.9])], \
        fx["inclusive"]
    assert fx["under_pct"] == {"self": [0.0], "inclusive": [0.0]}, fx["under_pct"]


# Two sets of four sampled repeats of the fixture (#1065), each repeat's worker
# stacks a little apart from the next: (saved, cut, pooled, interpreted,
# unnamed, compacted) of the 28. After, Store.save is under twice the stacks,
# the parser under fewer, and a task the pool never ran before, Store.compact,
# is under two. The main thread is sampled inside the window, (load, save):
# its share moves from loading the store to saving it.
_WORKER_ORDER = ("saved", "cut", "pooled", "interpreted", "unnamed", "compacted")
_WORKER_BEFORE = ((9, 6, 6, 5, 2, 0), (10, 6, 5, 5, 2, 0), (11, 6, 4, 5, 2, 0),
                  (10, 5, 6, 5, 2, 0))
_WORKER_AFTER = ((19, 5, 0, 2, 0, 2), (20, 4, 0, 2, 0, 2), (21, 4, 0, 1, 0, 2),
                 (20, 5, 0, 1, 0, 2))
_MAIN_BEFORE = ((10, 5), (11, 5), (10, 4), (9, 5))
_MAIN_AFTER = ((5, 10), (6, 10), (5, 9), (4, 10))


def sampled_set(tag: str, after: bool, sampling: str | None = "arrived",
                bar_ms: float | None = None) -> dict:
    """Four sampled repeats merged, the stacks of `_WORKER_AFTER` when `after`.

    The fixture's CPU time is the same whatever its samples say, so an after
    set's worker row is made 150 ms longer and its window 200 ms longer by
    hand: the row and the window moved, and the stacks say how. `bar_ms`
    sets `uninstrumented_cpu`'s bar, which puts the worker under it at 400.
    A copy, since checks write to what they are given.
    """
    import copy
    return copy.deepcopy(_sampled_set(_binary, tag, after, sampling, bar_ms))


@functools.lru_cache(maxsize=8)
def _sampled_set(binary: str | None, tag: str, after: bool, sampling: str | None,
                 bar_ms: float | None) -> dict:
    from .analyze import analyze_trace
    from . import report as report_mod
    overrides = {"uninstrumented_cpu": {"min_running_ms": bar_ms}} if bar_ms else None
    workers, mains = (_WORKER_AFTER, _MAIN_AFTER) if after else (_WORKER_BEFORE, _MAIN_BEFORE)
    found = []
    with tempfile.TemporaryDirectory() as tmp:
        for i, (mix, (load, save)) in enumerate(zip(workers, mains, strict=True)):
            # Named by the set: under one set of names two sets are the same
            # recordings to `compare` (#713).
            trace = Path(tmp) / f"{tag}{i}.perfetto-trace"
            trace.write_bytes(fixture.build(
                sampling=sampling,
                worker=tuple(k for k, n in zip(_WORKER_ORDER, mix, strict=True) for _ in range(n)),
                main=("main_load",) * load + ("main_save",) * save))
            one = analyze_trace(trace, Config(FIXTURE_CONFIG), binary, cli_overrides=overrides)
            if after:
                for d in one["detectors"]:
                    for r in d["rows"] if d["id"] == "uninstrumented_cpu" else []:
                        if r["location"] == "DefaultDispatcher-worker-#":
                            r["total_ms"] += 150.0
                one["window"]["duration_ms"] += 200.0
            # A millisecond apart, so that each set's windows spread.
            one["window"]["duration_ms"] += i
            found.append(one)
    return report_mod.aggregate(found)


@check("compare: with sampled stacks on both sides, a row that moved names the functions "
       "inside it whose share moved, with a range and a verdict")
def _(report):
    """The worker's blind spot grew by 150 ms, and its stacks say where (#1065).

    Every function's share is read in every run and the two sides' runs are
    set against each other as a row's are: listed past 5 points, holding
    where the range clears them. Store.save went from under 36% of the
    stacks to 71%, holding at +28.6 points at least; Store.compact, under no
    stack before, is new; the framework's unnamed code, on no stack after,
    is gone; the read barrier moved 5.3 points and its range runs to zero,
    so it does not hold. GzipSink.write ran itself, with nothing of the
    stack's above it, so its self share and its inclusive one moved alike,
    and print as one line.
    """
    from . import compare as compare_mod
    cmp = compare_mod.build(sampled_set("a", False), sampled_set("b", True),
                            before_path="a.json", after_path="b.json")
    assert cmp["stacks"]["compared"] is True and cmp["stacks"]["floor_pp"] == 5.0, cmp["stacks"]
    row = next(r for r in cmp["rows"] if r["location"] == "DefaultDispatcher-worker-#")
    assert row["change"] == "grew" and row["holds"], row
    fx = row["functions"]
    assert fx["runs"] == {"before": 4, "after": 4}, fx["runs"]
    got = {(f["kind"], f["frame"]): f for f in fx["moved"]}
    save = got[("inclusive", "com.example.app.Store.save")]
    assert (save["change"], save["before"]["pct"], save["after"]["pct"], save["delta_pp"],
            save["holds"]) == ("grew", 35.7, 71.4, 35.7, True), save
    assert (save["shift"]["low_pp"], save["shift"]["high_pp"]) == (28.6, 42.9), save["shift"]
    assert save["before"]["values"] == [32.1, 35.7, 39.3, 35.7], save["before"]
    compact = got[("self", "com.example.app.Store.compact")]
    assert (compact["change"], compact["before"]["listed"], compact["after"]["pct"],
            compact["holds"]) == ("appeared", "0/4", 7.1, True), compact
    unnamed = got[("self", "[boot-framework.oat]")]
    assert (unnamed["change"], unnamed["after"]["listed"]) == ("vanished", "0/4"), unnamed
    barrier = got[("self", "art::ReadBarrier::Mark")]
    assert (barrier["delta_pp"], barrier["holds"]) == (-5.3, False), barrier
    # Those that hold first, the largest move first among them.
    assert fx["moved"][0] is save and fx["moved"][-1] is barrier, \
        [(f["kind"], f["frame"]) for f in fx["moved"]]
    assert cmp["summary"]["functions_held"] == 15, cmp["summary"]
    text = compare_mod.to_markdown(cmp)
    for line in ("**`DefaultDispatcher-worker-#` · uninstrumented_cpu** · stacks a run 28 before, "
                 "28 after",
                 "- `Store.save` (inclusive) 36% → 71%, +35.7 points · holds: yes, +28.6 … +42.9",
                 "- `GzipSink.write` (self and inclusive) 54% → 71%, +17.8 points · holds: yes, "
                 "+10.8 … +21.4",
                 "- and 4 more in comparison.json"):
        assert line in text, (line, text)


@check("compare: under a window that moved, the main thread's functions whose share moved")
def _(report):
    """The main thread's samples in the whole window, in slices and out of
    them, are its functions (#1065): the window grew by 200 ms, and its main
    thread went from loading the store on two stacks of three to saving it.
    Both functions are on top of their stacks, so self and inclusive say the
    same, and the activity's onCreate under both moved not at all."""
    from . import compare as compare_mod
    cmp = compare_mod.build(sampled_set("a", False), sampled_set("b", True),
                            before_path="a.json", after_path="b.json")
    w = cmp["window"]
    assert w["change"] == "grew" and w["functions"]["stacks"] == {
        "before": [15, 16, 14, 14], "after": [15, 16, 14, 14]}, w
    moved = [(f["kind"], f["frame"], f["delta_pp"], f["holds"]) for f in w["functions"]["moved"]]
    assert moved == [("inclusive", "com.example.app.Store.load", -33.2, True),
                     ("inclusive", "com.example.app.Store.save", 33.2, True),
                     ("self", "com.example.app.Store.load", -33.2, True),
                     ("self", "com.example.app.Store.save", 33.2, True)], moved
    text = compare_mod.to_markdown(cmp)
    assert ("**Scenario window, the main thread** · stacks a run 14–16 before, 14–16 after\n\n"
            "- `Store.load` (self and inclusive) 68% → 35%, -33.2 points · holds: yes, "
            "-42.8 … -26.8") in text, text


@check("compare: a blind spot under the bar on one side keeps its functions, "
       "and they are set against the other side's")
def _(report):
    """A row `compare` finds under the other side's bar is held against that
    row (#715), and its functions with it (#1065): `analyze` reads each
    function's share for every blind spot it measured, shown or not. With
    the bar at 400 ms the worker's 300 is under it before; after it grew to
    450, and Store.save inside it with it."""
    from . import compare as compare_mod
    before = sampled_set("c", False, bar_ms=400)
    below = next(r for d in before["detectors"] if d["id"] == "uninstrumented_cpu"
                 for r in d["below"]["rows"] if r["location"] == "DefaultDispatcher-worker-#")
    assert "stacks" not in below and below["functions"]["runs"] == 4, below
    cmp = compare_mod.build(before, sampled_set("b", True), before_path="c.json",
                            after_path="b.json")
    row = next(r for r in cmp["rows"] if r["location"] == "DefaultDispatcher-worker-#")
    assert (row["change"], row.get("under_bar")) == ("grew", "before"), row
    assert ("inclusive", "com.example.app.Store.save", True) in [
        (f["kind"], f["frame"], f["holds"]) for f in row["functions"]["moved"]], row["functions"]


@check("compare: a sampler on one side only gives its warning and no function's share")
def _(report):
    """Without samples on a side there is nothing to hold the other side's
    stacks against (#1065). The sampler's warning says why the two differ,
    `stacks` says why nothing was compared, and no row or window lists a
    function."""
    from . import compare as compare_mod
    cmp = compare_mod.build(sampled_set("a", False), sampled_set("e", True, sampling=None),
                            before_path="a.json", after_path="e.json")
    assert "sampling" in [w["id"] for w in cmp["warnings"]], cmp["warnings"]
    assert cmp["stacks"]["compared"] is False and cmp["stacks"]["reason"] == \
        "the sampler ran on the before side only", cmp["stacks"]
    assert not any(r.get("functions") for r in [cmp["window"], *cmp["rows"]]), cmp["rows"]
    assert "Inside what moved" not in compare_mod.to_markdown(cmp)


@check("compare: stacks named as R8 left them are not set against each other, and it says so")
def _(report):
    """A minified build's methods carry the letters R8 gave them, and another
    build gives the same letters to other methods: paired by name, two
    unrelated functions would read as one that moved (#1065). With no mapping
    on the after side, nothing is compared and a warning says what to do."""
    from . import compare as compare_mod
    cmp = compare_mod.build(sampled_set("a", False), sampled_set("f", True, sampling="minified"),
                            before_path="a.json", after_path="f.json")
    warning = next(w for w in cmp["warnings"] if w["id"] == "stacks-minified")
    assert "on the after side" in warning["text"] and "project.mapping" in warning["text"], warning
    assert cmp["stacks"]["compared"] is False, cmp["stacks"]
    assert not any(r.get("functions") for r in [cmp["window"], *cmp["rows"]]), cmp["rows"]


@check("R8 mapping: a minified build's frames come back by their names")
def _(report):
    # The same samples from a build R8 minified, and the build's mapping.txt
    # handed to trace_processor. The worker's row reads exactly as the named
    # build's. Disk's two methods R8 gave one name come back as both, and all
    # eight of the app's methods are named back.
    named = minified_report(fixture.MAPPING)
    worker = next(r for r in rows(named, "uninstrumented_cpu")
                  if r["location"] == "DefaultDispatcher-worker-#")
    plain = next(r for r in rows(sampled_report(), "uninstrumented_cpu")
                 if r["location"] == "DefaultDispatcher-worker-#")
    assert worker["stacks"] == plain["stacks"], (worker["stacks"], plain["stacks"])
    disk = next(r for r in rows(named, "uninstrumented_cpu") if r["location"] == "BlockingIO-#")
    assert [e["frame"] for e in disk["stacks"]["leaf"]] == [
        "com.example.app.Disk.checksum | com.example.app.Disk.checksumLegacy"], disk["stacks"]
    names = named["environment"]["sampling"]["names"]
    assert names == {"methods": 8, "minified": 0, "renamed": 8}, names


@check("R8 mapping: a build installed under a suffix has its frames named back")
def _(report):
    """A benchmark build installed as `com.example.app.benchmark`, while
    `project.package` is the release's `com.example.app` (#576).

    The packet named the package, and trace_processor matched it to a frame
    by the package in the frame's file: none of the suffixed build's frames
    came back, and the header counted none of its methods as the app's, so
    the build was not even told it was minified. The packet names none now,
    and the report reads exactly as it does for the build installed under the
    package itself.
    """
    named = minified_report(fixture.MAPPING, sampling="benchmark")
    plain = minified_report(fixture.MAPPING)
    for location in ("DefaultDispatcher-worker-#", "BlockingIO-#"):
        got, want = (next(r for r in rows(rep, "uninstrumented_cpu")
                          if r["location"] == location)["stacks"] for rep in (named, plain))
        assert got == want, (location, got, want)
    names = named["environment"]["sampling"]["names"]
    assert names == {"methods": 8, "minified": 0, "renamed": 8}, names


@logic("R8 mapping: the packet is kept between runs, and is the one the mapping makes")
def _(report):
    """The packet a mapping makes is kept in the project's `.echolot/cache/`,
    so that the next `analyze` does not read the whole mapping again (#558).

    What comes back is what reading the mapping makes, byte for byte; a
    mapping that changes is a packet of its own; a kept packet cut short is
    built again; and a project without `.echolot/` has none made for it.
    """
    import zlib
    from . import mapping as mapping_mod

    def next_run(path: Path, project: Path) -> bytes:
        # A new process: nothing of the mapping in memory.
        mapping_mod._packet_for.cache_clear()
        return mapping_mod.packet_for(path, project)

    with tempfile.TemporaryDirectory() as tmp:
        project = Path(tmp)
        path = project / "mapping.txt"
        path.write_text(fixture.MAPPING, encoding="utf-8")
        fresh = mapping_mod.packet(mapping_mod.read(path))
        assert next_run(path, project) == fresh
        assert not (project / ".echolot").exists(), "made an .echolot/ for the project"
        (project / ".echolot").mkdir()
        assert next_run(path, project) == fresh
        kept = list((project / ".echolot" / mapping_mod.CACHE).glob("*.z"))
        assert len(kept) == 1 and zlib.decompress(kept[0].read_bytes()) == fresh, kept
        # The next run takes what is kept and does not read the mapping: what
        # it is handed here is not what the mapping makes.
        kept[0].write_bytes(zlib.compress(b"kept"))
        assert next_run(path, project) == b"kept"
        kept[0].write_bytes(zlib.compress(fresh)[:20])
        assert next_run(path, project) == fresh, "a packet cut short was taken"
        path.write_text(fixture.OTHER_MAPPING, encoding="utf-8")
        other = next_run(path, project)
        assert other == mapping_mod.packet(mapping_mod.read(path)) != fresh
        assert len(list((project / ".echolot" / mapping_mod.CACHE).glob("*.z"))) == 2
    mapping_mod._packet_for.cache_clear()


@check("R8 mapping: one from another build is called out")
def _(report):
    # Another build's mapping knows one of these minified names and renames
    # it wrongly; the other seven stay as R8 left them, and say so.
    names = minified_report(fixture.OTHER_MAPPING)["environment"]["sampling"]["names"]
    assert names == {"methods": 8, "minified": 7, "renamed": 1}, names


@check("R8 mapping: a build that kept its names says so, and keeps its lines")
def _(report):
    """A minified build's mapping, given to the build that kept its names.

    Nothing reads as minified there, so the signs of another build's mapping
    stay quiet: the samples come back as recorded and the mapping names none
    of them, which the header now calls out. And the lock's owner is in a
    class R8 kept, at a line that happens to lie in one of R8's ranges:
    nothing else in the report is R8's, so the line is the source's, and the
    frame is placed as written.
    """
    import copy
    from . import place
    from . import render as render_mod
    kept = ("com.example.Store -> com.example.Store:\n"
            "    1:50:void put(java.lang.String):100:149 -> put\n")
    with tempfile.TemporaryDirectory() as tmp:
        trace = Path(tmp) / "fixture.perfetto-trace"
        trace.write_bytes(fixture.build(sampling="arrived"))
        path = Path(tmp) / "mapping.txt"
        path.write_text(fixture.MAPPING + kept, encoding="utf-8")
        project = {**FIXTURE_CONFIG["project"], "mapping": str(path)}
        named = _analyze(trace, Config({**FIXTURE_CONFIG, "project": project}))
        root = Path(tmp) / "checkout"
        src = root / "app/src/main/java/com/example"
        src.mkdir(parents=True)
        (src / "Store.java").write_text(
            "package com.example;\n"
            "public class Store {\n"
            "    public void put(String key) { get(); }\n"
            "    public Object get() { return null; }\n"
            "}\n", encoding="utf-8")
        rep = copy.deepcopy(report)
        place.annotate(rep, root, path)
    names = named["environment"]["sampling"]["names"]
    assert names == {"methods": 8, "minified": 0, "renamed": 0}, names
    lines = render_mod._names_lines(names)
    assert lines and lines[0].startswith("> ⚠️") and "keeps its names" in lines[0], lines
    row = one_row(rep, "monitor_contention", "LockWaiter")
    assert row["code"] == "owner at Store.java:41 · blocked at Store.java:4", row.get("code")
    assert not any(p.get("retraced") for p in row["places"]), row["places"]


@check("R8 mapping: one lock frame the build's own mapping misses is not another build's")
def _(report):
    """The build's own mapping can miss a line: R8 merges lambdas into one
    synthetic class and writes no range for a line the runtime prints. In a
    field test that was one of a lock's two frames, half of them, and the
    header told the reader to check that the mapping was the build's (#913).
    One such frame is said, not warned about, and so are any number of them
    when the frames are named after the mapping itself; two of two, with no
    id to go by, are still a warning, in the Marker Report and in `anr`.
    """
    import copy
    from . import anr, place
    from . import render as render_mod
    map_id = "5e1fa7c0" * 8
    mapping_text = ("# compiler: R8\n"
                    f"# pg_map_id: {map_id}\n"
                    "com.example.Store -> a.a:\n"
                    '# {"id":"sourceFile","fileName":"Store.java"}\n'
                    "    1:5:void put(java.lang.String):39:43 -> b\n"
                    "com.example.Store$$ExternalSyntheticLambda0 -> a.b:\n"
                    '# {"id":"sourceFile","fileName":"R8$$SyntheticClass"}\n'
                    "    1:3:void com.example.Store.lambda$put$0():50:52 -> run\n")
    got = {}
    with tempfile.TemporaryDirectory() as tmp:
        mapping = Path(tmp) / "mapping.txt"
        mapping.write_text(mapping_text, encoding="utf-8")
        for file in ("SourceFile", f"r8-map-id-{map_id}"):
            rep = copy.deepcopy(report)
            # The owner at line 3 of `put`; the waiter at line 9 of the
            # lambda's `run`, which has lines 1 to 3.
            one_row(rep, "monitor_contention", "LockWaiter")["detail"] = (
                f"monitor contention with owner Thread-3 (4455) at void "
                f"a.a.b(java.lang.String)({file}:3) waiters=0 blocking from "
                f"void a.b.run()({file}:9)")
            place.annotate(rep, Path(tmp), mapping)
            got[file] = rep.get("retrace")
    plain, named = got["SourceFile"], got[f"r8-map-id-{map_id}"]
    assert plain == {"frames": 2, "outside": 1}, plain
    assert named == {"frames": 2, "outside": 1, "matched_map_id": map_id}, named
    for retrace, why in ((plain, "says nothing about the build"),
                         (named, "`5e1fa7c05e1f…`, so it is this build's")):
        for lines in (render_mod._retrace_lines(retrace), anr._retrace_note(retrace)):
            assert len(lines) == 1 and not lines[0].startswith(">") \
                and "1 had no place in it" in lines[0] and why in lines[0], lines
    both = {"frames": 2, "outside": 2}
    for lines in (render_mod._retrace_lines(both), anr._retrace_note(both)):
        assert lines[0].startswith("> ⚠️ 2 of the 2 frames"), lines
    for lines in (render_mod._retrace_lines({**both, "matched_map_id": map_id}),
                  anr._retrace_note({**both, "matched_map_id": map_id})):
        assert not lines[0].startswith(">"), lines


@check("R8 mapping: a lock frame on a synchronized method's entry line is the method, "
       "not another build's")
def _(report):
    """R8 writes no range for a method's prologue, and a `synchronized`
    method's prologue is its `monitor-enter`: a thread blocked entering it
    is printed one line before the method's first range. In a field test both
    sides of a lock sat there, two of two frames with no map id, and the
    header told the reader to check that the build's own mapping was the
    build's (#1308). A line below the method's first range is the method, with
    no line, and is not counted as no place. A line past its last range, or
    in a gap between two, still is: that is what another build's mapping
    leaves, and two of two still warn.
    """
    import copy
    from . import anr, place
    from . import render as render_mod
    mapping_text = ("# compiler: R8\n"
                    "com.example.Store -> a.a:\n"
                    '# {"id":"sourceFile","fileName":"Store.java"}\n'
                    "    4:7:java.util.List stats(boolean):615:615 -> c\n"
                    "    6:30:java.util.List load(int):225:225 -> d\n"
                    "    40:41:java.util.List load(int):230:231 -> d\n")
    got = {}
    with tempfile.TemporaryDirectory() as tmp:
        mapping = Path(tmp) / "mapping.txt"
        mapping.write_text(mapping_text, encoding="utf-8")
        # Entry lines: `stats` starts at 4, `load` at 6. Then a line in the
        # gap of `load`'s ranges and one past its last.
        for case, owner, waiter in (("entry", 3, 5), ("lost", 35, 50)):
            rep = copy.deepcopy(report)
            row = one_row(rep, "monitor_contention", "LockWaiter")
            row["detail"] = (
                f"monitor contention with owner Thread-3 (4455) at java.util.List "
                f"a.a.c(boolean)(SourceFile:{owner}) waiters=1 blocking from "
                f"java.util.List a.a.d(int)(SourceFile:{waiter})")
            place.annotate(rep, Path(tmp), mapping)
            got[case] = (rep.get("retrace"), row["places"])
    (entry, places), (lost, _) = got["entry"], got["lost"]
    assert entry == {"frames": 2, "outside": 0}, entry
    assert [(p["role"], p["symbol"], p["line"], p["retraced"]) for p in places] == [
        ("owner", "com.example.Store.stats", None, True),
        ("blocked", "com.example.Store.load", None, True)], places
    for lines in (render_mod._retrace_lines(entry), anr._retrace_note(entry)):
        assert len(lines) == 1 and not lines[0].startswith(">") \
            and "named back the 2 frames" in lines[0] \
            and "no place" not in lines[0], lines
    assert lost == {"frames": 2, "outside": 2}, lost
    for lines in (render_mod._retrace_lines(lost), anr._retrace_note(lost)):
        assert lines[0].startswith("> ⚠️ 2 of the 2 frames") \
            and "check that it is this build's" in lines[0], lines


@check("uninstrumented_cpu: coverage counts nested slices only once")
def _(report):
    """main: 835 ms of Running inside the window, with the AppStart slice
    covering the whole window on top. Adding parent to children would exceed
    everything the thread ever did. The arithmetic has to be honest or on a
    real trace it will mask a genuine blind spot.

    Every thread with nested slices is a negative control, so the shipped
    report cannot show it: counted twice, their coverage only rises, and they
    stay out of the rows either way. With both bars open every thread is
    listed, and the numbers can be read. Costs one more pass over the fixture.
    """
    with tempfile.TemporaryDirectory() as tmp:
        trace = Path(tmp) / "fixture.perfetto-trace"
        trace.write_bytes(fixture.build())
        every = _analyze(trace, Config(FIXTURE_CONFIG), cli_overrides={
            "uninstrumented_cpu": {"max_covered_pct": 101, "min_running_ms": 0}})
    by_thread = {r["location"]: r for r in rows(every, "uninstrumented_cpu")}
    main = by_thread.get("main")
    assert main and (main["covered_ms"], main["total_ms"]) == (835.0, 0.0), (
        "the main thread's slices nest; counted once they cover its 835 ms "
        f"on a CPU exactly, and leave none of it outside: {main}")
    heap = by_thread.get("HeapTaskDaemon")
    assert heap and (heap["covered_ms"], heap["total_ms"]) == (80.0, 20.0), (
        f"HeapTaskDaemon: 80 ms of slices over 100 ms on a CPU: {heap}")


# --- calibration -----------------------------------------------------------

@logic("calibrate: the measuring pass opens thresholds and strips LIMIT")
def _(report):
    from .analyze import DETECTOR_DIR
    from .tp import load_detectors
    d = next(x for x in load_detectors(DETECTOR_DIR)
             if x.id == "runnable_starvation")
    sql, _ = d.render()
    # A statistic over a truncated top twenty would be a statistic over the tail.
    assert "LIMIT" not in sql.upper(), "LIMIT must be stripped while measuring"
    # No threshold filters the rows: the predicate is a column of each (#832),
    # so the whole distribution comes through.
    head, _, rows = sql.rpartition("AS over_bar FROM (")
    assert head and ">= 20" in head and "1000000" not in rows.split("GROUP BY")[-1], sql[-400:]


@logic("calibrate: topN takes the Nth largest, not a percentile")
def _(report):
    from .tp import Calibration
    values = [10.0, 50.0, 30.0, 20.0, 40.0]
    assert Calibration("x", "top", 1, "c", 1.0).value(values) == 50.0
    assert Calibration("x", "top", 3, "c", 1.0).value(values) == 30.0
    # A rank, not a share: the same value holds on a twice-larger sample.
    assert Calibration("x", "top", 3, "c", 1.0).value(values * 2) == 40.0


@logic("calibrate: every directive points at a live param and column")
def _(report):
    from .analyze import DETECTOR_DIR
    from .tp import load_detectors
    from .render import COLUMNS
    for d in load_detectors(DETECTOR_DIR):
        for c in d.calibrations:
            # parse_header already validates the param; here it is the column —
            # a typo there would silently yield an empty sample and a "kept the
            # default".
            assert c.column in COLUMNS, (
                f"{d.id}: {c.expr} refers to a column outside the report "
                f"contract"
            )


@logic("collect: a previous set of traces is set aside, never overwritten")
def _(report):
    from .runner import set_aside
    with tempfile.TemporaryDirectory() as tmp:
        out = Path(tmp) / "traces"
        # Called outside the assert: under `python -O` an assert is not
        # evaluated, and neither would the call inside it be.
        nothing = set_aside(out, "run", log=lambda s: None)
        assert nothing is None, "nothing to move yet"
        out.mkdir()
        for i in range(3):
            (out / f"run_iter{i:03d}.perfetto-trace").write_bytes(b"x")
        # A capture of this scenario that `collect` did not write. One of
        # these sat in a live project through every round, and the documented
        # glob merged it into each report.
        (out / "run_probe_2026-09-05.perfetto-trace").write_bytes(b"p")
        (out / "other_iter000.perfetto-trace").write_bytes(b"y")
        # A scenario whose name begins with this one's, and a probe of it:
        # `run_*` took both along with this scenario's own set.
        (out / "run_warm_iter000.perfetto-trace").write_bytes(b"w")
        (out / "run_warm_probe_2026-09-06.perfetto-trace").write_bytes(b"q")
        said = []
        aside = set_aside(out, "run", log=said.append)
        assert aside and aside.parent == out and aside.name.startswith("run-"), aside
        assert sorted(p.name for p in aside.iterdir()) == [
            f"run_iter{i:03d}.perfetto-trace" for i in range(3)
        ] + ["run_probe_2026-09-05.perfetto-trace"], list(aside.iterdir())
        assert not list(out.glob("run_iter*.perfetto-trace")), "the old names are free again"
        assert (out / "other_iter000.perfetto-trace").exists(), "another scenario is not touched"
        assert sorted(p.name for p in out.glob("run_warm_*")) == [
            "run_warm_iter000.perfetto-trace", "run_warm_probe_2026-09-06.perfetto-trace",
        ], "a scenario whose name begins with this one's is another scenario"
        assert said and "set aside" in said[0], said


@logic("collect: the app is stopped before the device cools, and again if it is "
       "running by the recording")
def _(report):
    """Cooled with the app in front, a job the app had scheduled during the
    wait was due by the force-stop, and the system started the process for it
    at once: on an A51, 47 of 59 repeats that had waited for the device began
    warm, and 0 of 51 that had not (#611). Stopped before the wait, and looked
    for once more right before the recording, a set of 70 began cold 70 times.

    Driven through `runner._run`, the runner's one door to adb, by a device
    that is already cool and whose app is running again before the second
    recording.
    """
    from . import runner
    package, serial = "com.example.app", "emulator-5554"
    look = f"pidof {package} || true"
    asked: list[str] = []
    found = ["", "4242\n"]

    def adb(args, stdin=None, timeout=120):
        args = list(args)
        text = " ".join(args[4:]) if args[3:4] == ["shell"] else " ".join(args)
        asked.append(text)
        if text == "adb devices":
            return f"List of devices attached\n{serial}\tdevice\n\n"
        if text.startswith("pm path"):
            return f"package:/data/app/{package}/base.apk\n"
        if text == "dumpsys battery":
            return "  level: 85\n  temperature: 300\n"
        if text.startswith("dumpsys power"):
            return ("  mWakefulness=Awake\n  mIsPowered=true\n  mStayOn=true\n"
                    "    mShowingDream=false mDreamingLockscreen=false\n"
                    "    isKeyguardShowing=false\n")
        if text == look:
            return found.pop(0)
        if text.startswith("am start -W"):
            return "Status: ok\nLaunchState: COLD\nTotalTime: 523\nComplete\n"
        if args[3:4] == ["pull"]:
            Path(args[-1]).write_bytes(b"a trace")
        return ""

    said: list[str] = []
    real = runner._run
    runner._run = adb
    try:
        with tempfile.TemporaryDirectory() as tmp:
            runner.collect(package, Path(tmp) / "traces", 2, name="run",
                           section={"activity": f"{package}/.Main",
                                    "cooldown": {"max_c": 34}},
                           log=said.append)
    finally:
        runner._run = real
    starts = [i for i, q in enumerate(asked) if q.startswith("perfetto -c")]
    assert len(starts) == 2, asked
    for n, (begin, end) in enumerate(zip([0, starts[0]], starts, strict=True)):
        repeat = asked[begin:end]
        stops = [i for i, q in enumerate(repeat) if "am force-stop" in q]
        cool = max(i for i, q in enumerate(repeat) if q == "dumpsys battery")
        assert stops and stops[0] < cool < repeat.index(look), (
            f"repeat {n + 1}: the stop, the wait, then the last look: {repeat}")
        assert len(stops) == n + 1, (
            f"repeat {n + 1}: stopped again only when the look found the app: {repeat}")
    assert any("stopped before each wait" in s for s in said), said
    again = [s for s in said if "was running again" in s]
    assert len(again) == 1 and "(pid 4242), and was stopped again" in again[0], said
    assert said.index(again[0]) - 1 == next(
        i for i, s in enumerate(said) if "[2/2]" in s), "under the second repeat's line"
    assert not any("not a cold start" in s for s in said), said


@logic("collect: a recording copied off the phone is removed from it, and a removal "
       "adb refuses fails nothing")
def _(report):
    """The phone's copy went only when the next recording began, so the last
    one of every round stayed in /data/misc/perfetto-traces: 15 MB of the
    app's own work on an A51 after a field run (#1134).

    Driven through `runner._run` by a device of two repeats, once as it
    answers and once refusing every removal that follows a pull.
    """
    from . import runner
    package, serial = "com.example.app", "emulator-5554"
    clear = f"rm -f {runner.DEVICE_TRACE}"

    def round_of_two(refuse: bool) -> tuple[list[str], list[dict], list[str]]:
        asked: list[str] = []

        def adb(args, stdin=None, timeout=120):
            args = list(args)
            text = " ".join(args[4:] if args[3:4] == ["shell"]
                            else args[3:] if args[1:2] == ["-s"] else args)
            after_pull = bool(asked) and asked[-1].startswith("pull ")
            asked.append(text)
            if text == "adb devices":
                return f"List of devices attached\n{serial}\tdevice\n\n"
            if text.startswith("pm path"):
                return f"package:/data/app/{package}/base.apk\n"
            if text.startswith("dumpsys power"):
                return ("  mWakefulness=Awake\n  mIsPowered=true\n  mStayOn=true\n"
                        "    mShowingDream=false mDreamingLockscreen=false\n"
                        "    isKeyguardShowing=false\n")
            if text.startswith("am start -W"):
                return "Status: ok\nLaunchState: COLD\nTotalTime: 523\nComplete\n"
            if args[3:4] == ["pull"]:
                Path(args[-1]).write_bytes(b"a trace")
            if text == clear and after_pull and refuse:
                raise runner.RunnerError(f"adb -s {serial} shell {clear}\n"
                                         f"rm: {runner.DEVICE_TRACE}: Read-only file system",
                                         gist="rm: Read-only file system")
            return ""

        said: list[str] = []
        real = runner._run
        runner._run = adb
        try:
            with tempfile.TemporaryDirectory() as tmp:
                made = runner.collect(package, Path(tmp) / "traces", 2, name="run",
                                      section={"activity": f"{package}/.Main"},
                                      log=said.append)
        finally:
            runner._run = real
        return asked, made, said

    asked, made, said = round_of_two(refuse=False)
    pulls = [i for i, q in enumerate(asked) if q.startswith(f"pull {runner.DEVICE_TRACE} ")]
    assert len(pulls) == 2 and len(made) == 2, asked
    for n, i in enumerate(pulls):
        assert asked[i + 1:i + 2] == [clear], (
            f"repeat {n + 1}: the phone's copy removed right after the pull: {asked[i:]}")
    assert asked[-1] == clear, f"the round ends with the phone's copy gone: {asked[-3:]}"
    assert not any("kept its copy" in s for s in said), said

    asked, made, said = round_of_two(refuse=True)
    assert len(made) == 2 and all(r["size"] > 0 for r in made), (
        f"a refused removal fails nothing: {made}")
    kept = [s for s in said if "kept its copy" in s]
    assert len(kept) == 2 and all("Read-only file system" in s for s in kept), said
    assert said.index(kept[0]) - 1 == next(
        i for i, s in enumerate(said) if "[1/2]" in s), "under the repeat's own line"


@logic("collect: on a phone whose perfetto has no --background-wait, the recording "
       "starts detached, said once")
def _(report):
    """`--background-wait` came in Android 12, and Android 11's `perfetto`
    refused it before recording anything: every round without composable
    names stopped at its first repeat (#1403). The refusal is now the answer
    to whether the phone has it: said once, the recording started again with
    `--background`, and the round's later recordings start that way at once.
    A phone that has it, and a perfetto that fails for another reason, are
    left as they were.

    Driven through `runner._run` by perfettos of the two kinds, each refusing
    as `_run` says a refusal.
    """
    import types

    from . import runner

    def perfetto(knows_wait: bool, fails: str | None = None):
        asked: list[str] = []

        def adb(args, stdin=None, timeout=120):
            flag = args[-1]
            asked.append(flag)
            if fails or (flag == "--background-wait" and not knows_wait):
                said = fails or ("perfetto: unrecognized option `--background-wait'\n"
                                 "[202.975] perfetto_cmd.cc:187\nUsage: perfetto")
                raise runner.RunnerError(f"{' '.join(args)}\n{said}",
                                         gist=said.splitlines()[0])
            return ""
        return adb, asked

    def round_of(adb, n: int, names: bool = False):
        p = types.SimpleNamespace(device="emulator-5554", config="duration_ms: 1000",
                                  names=names, waits=None)
        said: list[str] = []
        real = runner._run
        runner._run = adb
        try:
            detached = [runner.start_recording(p, said.append) for _ in range(n)]
        finally:
            runner._run = real
        return p, detached, said

    adb, asked = perfetto(knows_wait=False)
    p, detached, said = round_of(adb, 3)
    assert asked == ["--background-wait", "--background", "--background", "--background"], (
        f"refused once, then detached without asking again: {asked}")
    assert detached == [True] * 3 and p.waits is False, (detached, p.waits)
    assert said == [runner.NO_BACKGROUND_WAIT_LINE], f"said once: {said}"
    assert "Android 12" in said[0] and f"{runner.TRACK_EVENT_START_S} s after" in said[0], said

    adb, asked = perfetto(knows_wait=True)
    p, detached, said = round_of(adb, 2)
    assert asked == ["--background-wait"] * 2 and detached == [False, False], asked
    assert p.waits is True and not said, (p.waits, said)

    adb, asked = perfetto(knows_wait=True)
    _, detached, said = round_of(adb, 1, names=True)
    assert asked == ["--background"] and detached == [True] and not said, (
        f"composable names detach as before, with nothing said: {asked}, {said}")

    adb, asked = perfetto(knows_wait=True, fails="perfetto: Could not connect to traced")
    try:
        round_of(adb, 1)
    except runner.RunnerError as e:
        assert "Could not connect to traced" in str(e), e
    else:
        raise AssertionError("a perfetto that fails for another reason fails the round")
    assert asked == ["--background-wait"], f"and is not tried another way: {asked}"


def _collect_starting(states: list[str], n: int, where: Path, section: dict | None = None,
                      pulled: list[bytes] | None = None,
                      **kw) -> tuple[list[dict], list[str]]:
    """`runner.collect` of `n` repeats on a fake device whose launches find
    the app as `states` says, one by one, the last for every launch after:
    the recordings made, and what was said. `pulled` is the trace each pull
    hands over, in the same way, a line of text by default. `section` goes on
    top of the runner section, and `kw` to `collect` as it is."""
    from . import runner
    package, serial = "com.example.app", "emulator-5554"
    states = list(states)
    pulled = list(pulled or [b"a trace"])

    def adb(args, stdin=None, timeout=120):
        args = list(args)
        text = " ".join(args[4:]) if args[3:4] == ["shell"] else " ".join(args)
        if text == "adb devices":
            return f"List of devices attached\n{serial}\tdevice\n\n"
        if text.startswith("pm path"):
            return f"package:/data/app/{package}/base.apk\n"
        if text.startswith("dumpsys power"):
            return ("  mWakefulness=Awake\n  mIsPowered=true\n  mStayOn=true\n"
                    "    mShowingDream=false mDreamingLockscreen=false\n"
                    "    isKeyguardShowing=false\n")
        if text.startswith("am start -W"):
            state = states.pop(0) if len(states) > 1 else states[0]
            return f"Status: ok\nLaunchState: {state}\nTotalTime: 523\nComplete\n"
        if args[3:4] == ["pull"]:
            Path(args[-1]).write_bytes(pulled.pop(0) if len(pulled) > 1 else pulled[0])
        return ""

    said: list[str] = []
    real = runner._run
    runner._run = adb
    try:
        made = runner.collect(package, where, n, name="run",
                              section={"activity": f"{package}/.Main", **(section or {})},
                              log=said.append, **kw)
    finally:
        runner._run = real
    return made, said


@logic("collect: a repeat that did not start cold is set aside and recorded again, "
       "at most as many times more as the set has repeats")
def _(report):
    """The app was stopped, and the system had its process running again by
    the launch: on an A51, 51 of 124 starts of a day came out WARM, each said
    and none recorded again, and a block of five kept one to three cold
    starts (#523). The warm trace went into the set, the next step's line
    and the medians. It is kept apart now, under a name no glob of the set's
    repeats takes, and the repeat is recorded again; a device that starts the
    app after every stop ends the set short rather than recording forever.
    """
    from . import runner
    with tempfile.TemporaryDirectory() as tmp:
        made, said = _collect_starting(["COLD", "WARM", "COLD"], 2, Path(tmp))
        names = [r["path"].name for r in made]
        assert names == ["run_iter000.perfetto-trace", "run_iter001-warm.perfetto-trace",
                         "run_iter001.perfetto-trace"], names
        assert [bool(r.get("aside")) for r in made] == [False, True, False], made
        assert not runner._ITERATION.match(names[1]), "a name the set's glob does not take"
        assert any("repeat 2 is recorded again (1 of the 2 re-recordings" in s
                   for s in said), said
    with tempfile.TemporaryDirectory() as tmp:
        try:
            _collect_starting(["COLD", "WARM"], 2, Path(tmp))
            made = sorted(p.name for p in Path(tmp).glob("*.perfetto-trace"))
        except runner.RunnerError as e:
            raise AssertionError(f"a set with a cold start is not a failure: {e}") from e
        assert made == ["run_iter000.perfetto-trace", "run_iter001-warm-2.perfetto-trace",
                        "run_iter001-warm-3.perfetto-trace",
                        "run_iter001-warm.perfetto-trace"], (
            f"two repeats, two recordings more, and no more: {made}")
    with tempfile.TemporaryDirectory() as tmp:
        try:
            _collect_starting(["WARM"], 1, Path(tmp))
        except runner.RunnerError as e:
            assert "none of the 2 recordings started cold" in str(e), e
        else:
            raise AssertionError("a set with no cold start at all ends in an error")


@logic("collect: once the re-recordings are spent, the next recording is the next "
       "repeat's")
def _(report):
    """A repeat left one cold start short counted for nothing: the repeat's
    number was the count of repeats kept, so the next recording was repeat 1
    once more, a fifth time after the line that said no re-recording was
    left, and `[3/3]` never came (#858). The set's names still run on
    without a gap."""
    from . import runner
    with tempfile.TemporaryDirectory() as tmp:
        made, said = _collect_starting(["WARM"] * 4 + ["COLD"], 3, Path(tmp))
        records = [runner.launch_record(r["path"]) for r in made]
        assert [(k["repeat"], k["attempt"]) for k in records] == [
            (1, 1), (1, 2), (1, 3), (1, 4), (2, 1), (3, 1)], records
        assert [r["path"].name for r in made if not r.get("aside")] == [
            "run_iter000.perfetto-trace", "run_iter001.perfetto-trace"], made
        shown = [m.group(1) for s in said if (m := re.match(r"\s*\[(\d+/\d+)\]", s))]
        assert shown == ["1/3"] * 4 + ["2/3", "3/3"], said


# --- the first launch since the app was installed (#1130) ----------------------

# What `dumpsys package` and the phone's clock print for an app installed five
# minutes before the read.
_INSTALLED = ("    lastUpdateTime=2026-12-02 10:00:00\n"
              "now=2026-12-02 10:05:00\n")


def _collect_installed(n: int, where: Path, last_launch: float | None,
                       section: dict | None = None, times: list[int] | None = None,
                       dump: str = _INSTALLED, log_began: float | None = None,
                       ) -> tuple[list[dict], list[str], list[str], list[float]]:
    """`runner.collect` of `n` cold starts on a fake device whose app was
    installed as `dump` says, with `last_launch` the run log's last launch
    and `log_began` its first line: the recordings, what was said, every adb
    shell command asked, and the launches `on_launch` was told of. `times`
    are the `TotalTime`s, one by one, the last for every launch after."""
    from . import runner
    package, serial = "com.example.app", "emulator-5554"
    times = list(times or [523])
    asked: list[str] = []

    def adb(args, stdin=None, timeout=120):
        args = list(args)
        text = " ".join(args[4:]) if args[3:4] == ["shell"] else " ".join(args)
        asked.append(text)
        if text == "adb devices":
            return f"List of devices attached\n{serial}\tdevice\n\n"
        if text.startswith("pm path"):
            return f"package:/data/app/{package}/base.apk\n"
        if text.startswith("dumpsys power"):
            return ("  mWakefulness=Awake\n  mIsPowered=true\n  mStayOn=true\n"
                    "    mShowingDream=false mDreamingLockscreen=false\n"
                    "    isKeyguardShowing=false\n")
        if text.startswith("dumpsys package") and "lastUpdateTime" in text:
            return dump
        if text.startswith("am start -W"):
            took = times.pop(0) if len(times) > 1 else times[0]
            return f"Status: ok\nLaunchState: COLD\nTotalTime: {took}\nComplete\n"
        if args[3:4] == ["pull"]:
            Path(args[-1]).write_bytes(b"a trace")
        return ""

    said: list[str] = []
    told: list[float] = []
    real = runner._run
    runner._run = adb
    try:
        made = runner.collect(package, where, n, name="run",
                              section={"activity": f"{package}/.Main", **(section or {})},
                              log=said.append, last_launch=last_launch, on_launch=told.append,
                              log_began=log_began)
    finally:
        runner._run = real
    return made, said, asked, told


@logic("collect: an app installed after the last launch the run log knows makes "
       "repeat 1 the first launch since, in the round's header, the spread note and "
       "the repeat's account; a launch after the install says nothing of it")
def _(report):
    """Each build of a field run was installed and then recorded five times,
    and in every round the first launch was 300–400 ms slower than the four
    after it: 1,569 ms against 1,259–1,270. `collect` said only that the
    spread was wide and the device under load (#1130). The phone says when
    the app was installed, and the run log when echolot last launched it."""
    from . import main as main_mod
    from . import runner
    said_first = ("repeat 1 is the first launch since the app was installed at "
                  "2026-12-02 10:00:00, and is often slower")
    with tempfile.TemporaryDirectory() as tmp:
        made, said, _, told = _collect_installed(3, Path(tmp), time.time() - 3600,
                                                 times=[1111, 681, 781])
        header = [s for s in said if said_first in s]
        assert len(header) == 1 and header[0].startswith("  [!] "), said
        assert said.index(header[0]) < next(i for i, s in enumerate(said) if "[1/3]" in s), (
            "said before the first repeat, in the round's header")
        assert "`runner.warmup: 1`" in header[0], header
        records = [runner.launch_record(r["path"]) for r in made]
        assert records[0]["first_since_install"] == "2026-12-02 10:00:00", records[0]
        assert all("first_since_install" not in k for k in records[1:]), records
        assert made[0]["first_since_install"] == "2026-12-02 10:00:00", made[0]
        assert len(told) == 3, f"each launch told to the run log: {told}"
        note = main_mod._spread_note(made, (1111 - 681) / 681 * 100, 0)
        assert note == [
            "Repeat 1 is the first launch since the app was installed at 2026-12-02 "
            "10:00:00, and is often slower: 1111 ms, against 681–781 ms for the rest. "
            "`runner.warmup: 1` launches the app once before the round without recording it.",
            "Without repeat 1 the spread is 15%: the first launch since the install widens "
            "it, not the device."], note
        assert not any("under load" in s for s in note), note
    for last in (time.time() + 60, None):
        with tempfile.TemporaryDirectory() as tmp:
            made, said, _, _ = _collect_installed(3, Path(tmp), last, times=[1111, 681, 781])
            assert not any("first launch since" in s for s in said), (last, said)
            assert not any(runner.launch_record(r["path"]).get("first_since_install")
                           for r in made), last
            note = main_mod._spread_note(made, 25.0, 0)
            assert note == [], (last, note)
            assert main_mod._spread_note(made, 40.0, 0)[-1].endswith("will be noisy."), last
    with tempfile.TemporaryDirectory() as tmp:
        made, said, _, _ = _collect_installed(2, Path(tmp), time.time() - 3600, dump="")
        assert not any("first launch since" in s for s in said), (
            f"a phone that does not say when it installed the app says nothing: {said}")


@logic("collect: runner.warmup launches the app before the round, one launch more "
       "than recorded, and the round's record keeps how many")
def _(report):
    """The launch the install makes slower, made before the round and kept
    out of it (#1130). It changes what a round records, so each repeat's
    account keeps it, for `compare` to say when two sides differ in it."""
    from . import recording, runner
    with tempfile.TemporaryDirectory() as tmp:
        made, said, asked, told = _collect_installed(2, Path(tmp), time.time() - 3600,
                                                     section={"warmup": 1})
        assert sum(q.startswith("am start -W") for q in asked) == 3, asked
        assert len(made) == 2 and len(told) == 3, (made, told)
        assert any(s == "  runner.warmup: the app is launched once before the round, and "
                        "not recorded; the first is the first launch since it was installed "
                        "at 2026-12-02 10:00:00" for s in said), said
        assert any(s.startswith("  [warm-up 1/1] am start -W: 523 ms (COLD), not recorded")
                   for s in said), said
        perfetto = [i for i, q in enumerate(asked) if q.startswith("perfetto")]
        warm = next(i for i, q in enumerate(asked) if q.startswith("am start -W"))
        assert warm < perfetto[0], "the warm-up launch comes before any recording"
        assert all(recording.read(r["path"])["warmup"] == 1 for r in made), made
        assert not any(runner.launch_record(r["path"]).get("first_since_install")
                       for r in made), "repeat 1 is not the first launch since"
        from . import main as main_mod
        assert main_mod._spread_note(made, 5.0, 1) == [
            "`runner.warmup`: one launch before the round was not recorded."]
    with tempfile.TemporaryDirectory() as tmp:
        made, _, asked, _ = _collect_installed(2, Path(tmp), None)
        assert sum(q.startswith("am start -W") for q in asked) == 2, asked
        assert all(recording.read(r["path"])["warmup"] == 0 for r in made), made
    for wrong in (-1, "1", True):
        try:
            runner.warmup({"warmup": wrong})
        except runner.RunnerError as e:
            assert "runner.warmup" in str(e), e
        else:
            raise AssertionError(f"runner.warmup: {wrong!r} is refused")
    assert runner.WARMUP.name in runner.RECORDING_KNOBS, "gradle mode says it does not apply"


# --- the app as a command round that stops nothing finds it (#1133) -------------

# What the read before a repeat prints: the app's pid, or none, and the
# resumed activities `dumpsys activity activities` names, as Android 14 and
# Android 10 print them.
_NOT_RUNNING = ("pid:\n  topResumedActivity=ActivityRecord{9f1e2d u0 "
                "com.example.launcher/.Home t1}\n")
_IN_FRONT = ("pid:4242\n  topResumedActivity=ActivityRecord{1a2b3c u0 "
             "com.example.app/.MainActivity t42}\n    ResumedActivity: ActivityRecord{"
             "1a2b3c u0 com.example.app/.MainActivity t42}\n")
_IN_FRONT_10 = ("pid:4242\n    mResumedActivity: ActivityRecord{1a2b3c u0 "
                "com.example.app/com.example.app.ui.SplashActivity t42}\n")
_BEHIND = ("pid:4242\n  topResumedActivity=ActivityRecord{9f1e2d u0 "
           "com.example.launcher/.Home t1}\n")


def _collect_command(n: int, where: Path, found: list[str], reset: str = "none",
                     ) -> tuple[list[dict], list[str], list[str]]:
    """`runner.collect` of `n` repeats of a command scenario on a fake device
    whose read of the app before each repeat answers `found`, one by one,
    the last for every read after: the recordings, what was said, and every
    adb shell command asked."""
    from . import runner
    package, serial = "com.example.app", "emulator-5554"
    found = list(found)
    asked: list[str] = []

    def adb(args, stdin=None, timeout=120):
        args = list(args)
        text = " ".join(args[4:]) if args[3:4] == ["shell"] else " ".join(args)
        asked.append(text)
        if text == "adb devices":
            return f"List of devices attached\n{serial}\tdevice\n\n"
        if text.startswith("dumpsys power"):
            return ("  mWakefulness=Awake\n  mIsPowered=true\n  mStayOn=true\n"
                    "    mShowingDream=false mDreamingLockscreen=false\n"
                    "    isKeyguardShowing=false\n")
        if "ResumedActivity" in text:
            return found.pop(0) if len(found) > 1 else found[0]
        if "am force-stop" in text:
            return "was:stopped\n"
        if args[3:4] == ["pull"]:
            Path(args[-1]).write_bytes(b"a trace")
        return ""

    said: list[str] = []
    real = runner._run
    runner._run = adb
    try:
        made = runner.collect(package, where, n, name="journey",
                              section={"mode": "command", "command": "true",
                                       "reset_policy": reset},
                              log=said.append)
    finally:
        runner._run = real
    return made, said, asked


@logic("collect: a command round with reset_policy: none says before its first repeat "
       "whether the app is running and which of its activities is in front, and keeps "
       "it with each repeat; with reset_policy: force-stop nothing is read or said")
def _(report):
    """A journey whose first step is `am start` on the running app, with
    `reset_policy: none`, measures the app as the run before left it. After an
    install the app is not running, the first run is a cold start that
    delivers no new intent, and its window has no start. In a field run the
    app was opened by hand before every check of such a journey, and nothing
    `collect` said before recording told that it mattered (#1133)."""
    from . import recording, runner
    with tempfile.TemporaryDirectory() as tmp:
        made, said, asked = _collect_command(3, Path(tmp), [_NOT_RUNNING, _IN_FRONT])
        line = "  the app is not running: the first run starts it cold"
        assert said.count(line) == 1, said
        assert said.index(line) < next(i for i, s in enumerate(said) if "[1/3]" in s), (
            "said before the first repeat")
        reads = [i for i, q in enumerate(asked) if "ResumedActivity" in q]
        perfetto = [i for i, q in enumerate(asked) if q.startswith("perfetto")]
        assert len(reads) == 3 and all(r < p for r, p in zip(reads, perfetto, strict=True)), (
            "read before each recording, never inside one", asked)
        states = [recording.read(r["path"]).get("app_at_start") for r in made]
        assert states == ["stopped", "resumed", "resumed"], states
        records = [runner.launch_record(r["path"]) for r in made]
        assert "resumed_at_start" not in records[0], records[0]
        assert [k["resumed_at_start"] for k in records[1:]] == [
            "com.example.app/com.example.app.MainActivity"] * 2, records
    with tempfile.TemporaryDirectory() as tmp:
        _, said, _ = _collect_command(1, Path(tmp), [_IN_FRONT])
        assert "  the app is running, on `MainActivity`" in said, said
    with tempfile.TemporaryDirectory() as tmp:
        made, said, _ = _collect_command(1, Path(tmp), [_IN_FRONT_10])
        assert "  the app is running, on `SplashActivity`" in said, said
        assert runner.launch_record(made[0]["path"])["resumed_at_start"] == (
            "com.example.app/com.example.app.ui.SplashActivity")
    with tempfile.TemporaryDirectory() as tmp:
        made, said, _ = _collect_command(1, Path(tmp), [_BEHIND])
        assert "  the app is running, with none of its activities in front" in said, said
        assert recording.read(made[0]["path"])["app_at_start"] == "running"
    with tempfile.TemporaryDirectory() as tmp:
        made, said, _ = _collect_command(1, Path(tmp), [""])
        assert not any("the app is" in s for s in said), (
            f"a device that does not answer says nothing: {said}")
        assert "app_at_start" not in recording.read(made[0]["path"]), made
    with tempfile.TemporaryDirectory() as tmp:
        made, said, asked = _collect_command(2, Path(tmp), [_NOT_RUNNING],
                                             reset="force-stop")
        assert not any("ResumedActivity" in q for q in asked), asked
        assert not any("the app is" in s for s in said), said
        assert all("app_at_start" not in recording.read(r["path"]) for r in made), made


@logic("analyze: a repeat of a command round with reset_policy: none that found the app "
       "in another state than the rest before its recording is named, with its window")
def _(report):
    """The issue's other half (#1133): kept with each repeat, the state a
    repeat started from lets `analyze` say that one started apart. In the
    field run the first repeat of every journey set, the first after a check
    of another scenario, held a trace half the size of the rest."""
    from . import main as main_mod
    from . import recording, render, runner
    with tempfile.TemporaryDirectory() as tmp:
        made, _, _ = _collect_command(4, Path(tmp), [_NOT_RUNNING, _IN_FRONT])
        reports = [{"trace": str(r["path"]), "window": {"duration_ms": ms}}
                   for r, ms in zip(made, (812, 1190, 1203, 1216), strict=True)]
        apart = main_mod.started_apart(reports)
        assert apart == {
            "most": {"state": "resumed",
                     "activity": "com.example.app/com.example.app.MainActivity",
                     "repeats": 3},
            "apart": [{"trace": reports[0]["trace"], "repeat": 1, "state": "stopped",
                       "activity": None, "window_ms": 812}]}, apart
        rep = {"traces": [r["trace"] for r in reports],
               "window": {"duration_ms": 1203}, "app_at_start": apart}
        lines = render.left_out_lines(rep)
        assert lines == [
            "> ⚠️ `journey_iter000.perfetto-trace` (repeat 1) with the app not running "
            "started from another state than the other 3 repeats, which found the app "
            "running, on `MainActivity`: its window 812 ms against the set's median of "
            "1203 ms. With `reset_policy: none` each run finds the app as the run before "
            "left it. It is in the medians: to leave it out, analyze the other traces "
            "by name."], lines
        assert main_mod.started_apart(reports[1:]) is None, "all found the same"
        assert main_mod.started_apart(reports[:1]) is None, "one repeat is no set"
        # The same state, another activity in front, is another start too.
        made2, _, _ = _collect_command(2, Path(tmp) / "b", [_IN_FRONT_10, _IN_FRONT])
        two = main_mod.started_apart([{"trace": str(r["path"])} for r in made2])
        assert two is not None and two["apart"][0]["activity"].endswith(".MainActivity"), two
        # A round that kept nothing of it, a launch round, says nothing.
        for r in made:
            recording.write(r["path"], {"runner": "launch", "reset_policy": "force-stop"})
        assert main_mod.started_apart(reports) is None
        assert render.left_out_lines({"traces": rep["traces"]}) == []
    assert recording.moved(
        {"recording": {"app_at_start": "resumed"}},
        {"recording": {"app_at_start": "stopped"}}, needs={})[0]["text"].startswith(
        "The two sides were not recorded the same way: before, the app was running, "
        "with an activity in front before the recording in every repeat; after, the "
        "app was not running"), "compare says two sides that started apart"
    assert runner.short_activity("com.example.app/.MainActivity") == "MainActivity"


@logic("compare: two sides whose runner.warmup differ were not recorded the same way")
def _(report):
    """`runner.warmup` changes what a round records: with it, the launch the
    install made slower is not among the repeats (#1130). As for the other
    ways of recording (#533), `compare` says the sides differ in it; a side
    recorded before it was kept says nothing either way."""
    from . import recording
    base = {"runner": "launch", "reset_policy": "force-stop"}
    said = recording.moved({"recording": {**base, "warmup": 0}},
                           {"recording": {**base, "warmup": 1}}, needs={})
    texts = [s["text"] for s in said if s["id"] == "recording"]
    assert len(texts) == 1 and ("`runner.warmup` 0 before and 1 after, the launches made "
                                "before the round and not recorded") in texts[0], said
    assert not recording.moved({"recording": {**base, "warmup": None}},
                               {"recording": {**base, "warmup": 1}}, needs={}), (
        "a side from before it was kept is no difference")
    with tempfile.TemporaryDirectory() as tmp:
        trace = Path(tmp) / "run_iter000.perfetto-trace"
        trace.write_bytes(b"a trace")
        recording.write(trace, {**base, "warmup": 2})
        assert recording.read(trace)["warmup"] == 2
        recording.write(trace, {**base, "warmup": True})
        assert "warmup" not in recording.read(trace), "a flag is no count"


@logic("runner.last_launch: the last launch of the package the run log knows")
def _(report):
    """The `launched` a `collect` notes, its package's alone, and for a
    `collect` from before it noted it, the end of one that ended well (#1130)."""
    from . import runner
    runs = [
        {"cmd": "collect", "exit": 0, "ts": "2026-12-01T10:00:00+00:00", "ms": 60000},
        {"cmd": "collect", "exit": 2, "ts": "2026-12-01T12:00:00+00:00", "ms": 1000},
        {"cmd": "collect", "exit": 0, "facts": {"launched": {"package": "com.example.other",
                                                             "at": 1.9e9}}},
        {"cmd": "analyze", "exit": 0, "ts": "2026-12-01T13:00:00+00:00", "ms": 1000},
        "a line that is no run",
    ]
    from datetime import datetime
    ended = datetime.fromisoformat("2026-12-01T10:01:00+00:00").timestamp()
    assert runner.last_launch(runs, "com.example.app") == ended, runner.last_launch(
        runs, "com.example.app")
    runs.append({"cmd": "collect", "exit": 130,
                 "facts": {"launched": {"package": "com.example.app", "at": 1.8e9}}})
    assert runner.last_launch(runs, "com.example.app") == 1.8e9
    assert runner.last_launch([], "com.example.app") is None
    got = runner.parse_installed(_INSTALLED, now=1000.0)
    assert got == runner.Installed(at=700.0, said="2026-12-02 10:00:00"), got
    assert runner.parse_installed("now=2026-12-02 10:05:00\n", now=1000.0) is None


@logic("analyze: the repeat collect recorded as the first launch since the install "
       "is named, with its window against the set's median")
def _(report):
    """`collect` keeps beside the round's first trace that it was the first
    launch since the app was installed (#1130), and the report names it
    where it names the recordings a set is not over: the medians still hold
    it, and the sentence says how to have it out."""
    from . import main as main_mod
    from . import recording, render
    with tempfile.TemporaryDirectory() as tmp:
        reports = []
        for i, ms in enumerate((1569.0, 1259.0, 1270.0)):
            trace = Path(tmp) / f"run_iter{i:03d}.perfetto-trace"
            trace.write_bytes(b"a trace")
            launch = {"repeat": i + 1, "attempt": 1,
                      **({"first_since_install": "2026-12-02 10:00:00"} if i == 0 else {})}
            recording.write(trace, {"runner": "launch", "launch": launch})
            reports.append({"trace": str(trace), "window": {"duration_ms": ms}})
        first = main_mod.first_since_install(reports)
        assert [(Path(e["trace"]).name, e["repeat"], e["installed_at"], e["window_ms"])
                for e in first] == [("run_iter000.perfetto-trace", 1,
                                     "2026-12-02 10:00:00", 1569.0)], first
        rep = {"traces": [r["trace"] for r in reports], "window": {"duration_ms": 1270.0},
               "first_since_install": first}
        lines = render.left_out_lines(rep)
        assert lines == [
            "> `run_iter000.perfetto-trace` (repeat 1) was the first launch since the app "
            "was installed at 2026-12-02 10:00:00, and such a launch is often slower: its "
            "window 1569 ms against the set's median of 1270 ms. It is in the medians: "
            "to leave it out, analyze the other traces by name; `runner.warmup: 1` "
            "launches the app once before a round without recording it."], lines
        assert main_mod.first_since_install(reports[1:]) == []


@logic("collect: a project's first collect after an install says repeat 1 may be the "
       "first launch since, where the run log began before the install and knows no "
       "launch; the report and the page's card name it")
def _(report):
    """A newcomer installs the app with `adb install -r` and presses Check the
    app: five launches, the first 1,373 ms against 1,065–1,165 for the rest.
    The run log held `init`, `scan` and the page's own lines, and no launch,
    so #1130's rule said nothing; the unmarked outlier made a planted 300 ms
    regression read as no change (#1307). From the log's first line on,
    every launch echolot made is in it: an install after that line was
    launched by nothing in echolot since. A person can have opened it by
    hand, which neither the phone nor the log says, so the words are "may
    be", the same with a hand launch as without."""
    from . import main as main_mod
    from . import runner
    from .pages import report_page
    said_first = ("repeat 1 may be the first launch since the app was installed at "
                  "2026-12-02 10:00:00, as echolot has not launched it since, and such a "
                  "launch is often slower")
    runs = [{"cmd": "init", "exit": 0, "ts": "2026-12-01T09:00:00+00:00", "ms": 900},
            {"cmd": "scan", "exit": 0, "ts": "2026-12-01T08:59:00+00:00", "ms": 900},
            {"cmd": "ui", "ts": "a time that is no time"}, "a line that is no run"]
    from datetime import datetime
    assert runner.log_began(runs) == datetime.fromisoformat(
        "2026-12-01T08:59:00+00:00").timestamp(), runner.log_began(runs)
    assert runner.log_began([]) is None and runner.last_launch(runs, "com.example.app") is None
    with tempfile.TemporaryDirectory() as tmp:
        made, said, _, _ = _collect_installed(5, Path(tmp), None, log_began=time.time() - 3600,
                                              times=[1373, 1165, 1120, 1065, 1073])
        header = [s for s in said if said_first in s]
        assert len(header) == 1 and header[0].startswith("  [!] "), said
        assert said.index(header[0]) < next(i for i, s in enumerate(said) if "[1/5]" in s), said
        assert not any("is the first launch since" in s for s in said), said
        assert runner.launch_record(made[0]["path"])["first_since_install"] == "2026-12-02 10:00:00"
        assert not any(runner.launch_record(r["path"]).get("first_since_install")
                       for r in made[1:]), made
        note = main_mod._spread_note(made, (1373 - 1065) / 1065 * 100, 0)
        assert note[0] == (
            "Repeat 1 may be the first launch since the app was installed at 2026-12-02 "
            "10:00:00, as echolot has not launched it since, and such a launch is often "
            "slower: 1373 ms, against 1065–1165 ms for the rest. `runner.warmup: 1` "
            "launches the app once before the round without recording it."), note
        reports = [{"trace": str(r["path"]), "window": {"duration_ms": float(ms)}}
                   for r, ms in zip(made, (1373, 1165, 1120, 1065, 1073), strict=True)]
        first = main_mod.first_since_install(reports)
        assert [(e["repeat"], e["installed_at"]) for e in first] == [
            (1, "2026-12-02 10:00:00")], first
        rep = {"traces": [r["trace"] for r in reports], "window": {"duration_ms": 1120.0},
               "first_since_install": first}
        card = [s for s in report_page.window_notes(rep) if "first launch since" in s]
        assert len(card) == 1 and card[0].startswith(
            f"`{Path(made[0]['path']).name}` (repeat 1) was the first launch since the app "
            f"was installed at 2026-12-02 10:00:00"), report_page.window_notes(rep)
    with tempfile.TemporaryDirectory() as tmp:
        made, said, _, _ = _collect_installed(2, Path(tmp), None, log_began=time.time() - 3600,
                                              section={"warmup": 1})
        assert ("  runner.warmup: the app is launched once before the round, and not "
                "recorded; the first may be the first launch since it was installed at "
                "2026-12-02 10:00:00") in said, said
    # A launch the run log knows after the install, a log that began after
    # it, and an empty log: none can say, and nothing is said. An empty log
    # does not ask the phone.
    for last, began in ((time.time() + 60, time.time() - 3600), (None, time.time() - 60),
                        (None, None)):
        with tempfile.TemporaryDirectory() as tmp:
            made, said, asked, _ = _collect_installed(3, Path(tmp), last, log_began=began)
            assert not any("first launch since" in s for s in said), (last, began, said)
            assert not any(runner.launch_record(r["path"]).get("first_since_install")
                           for r in made), (last, began)
            if began is None:
                assert not any("lastUpdateTime" in q for q in asked), asked


def main_thread_trace(path: Path, slices: list[tuple[str, float, float]],
                      launched_as: str | None = None) -> Path:
    """A trace of `com.example.app` (pid 7300) whose main thread ran from 130
    to 900 ms and left `slices`, `(name, start_ms, dur_ms)` side by side, and
    nothing else: what the window's frames are read from, and nothing to blur
    it. With `launched_as`, system_server records a launch from 100 to 400 ms
    that completed as that package's: the app's own, or the permission
    dialog's that came up over it (#810)."""
    pid, app, system = 7300, "com.example.app", 1000
    builder = fixture.TraceProtoBuilder()
    fixture.process_tree(builder, [(pid, app, {pid: app}),
                                   (system, "system_server", {system: "system_server"})])
    seq = iter(range(10**6))
    by_cpu: dict[int, list] = {0: [
        (fixture.ms(130), next(seq), "sched", "swapper/0", 0, fixture.R, app, pid),
        (fixture.ms(900), next(seq), "sched", app, pid, fixture.S, "swapper/0", 0)]}
    for ts, order, kind, name in fixture._flatten(
            [(name, at, dur, []) for name, at, dur in sorted(slices, key=lambda s: s[1])],
            [], seq):
        by_cpu[0].append((ts, order, "print", pid,
                          f"B|{pid}|{name}\n" if kind == "B" else f"E|{pid}\n"))
    if launched_as:
        name = "launchingActivity#1"
        for at, buf in ((100, f"S|{system}|{name}|1"), (400, f"F|{system}|{name}|1"),
                        (400, f"B|{system}|{name}:completed:{launched_as}"),
                        (400, f"E|{system}")):
            by_cpu[0].append((fixture.ms(at), next(seq), "print", system, buf + "\n"))
    fixture.ftrace(builder, by_cpu)
    path.write_bytes(builder.serialize())
    return path


# A cold start whose first frame comes after `activityStart`, and a window
# cut from `bindApplication` to it: the app's start up to its first Activity,
# which draws nothing because nothing was drawn yet (#849).
BEFORE_FIRST_FRAME = [("bindApplication", 140, 60), ("activityStart", 210, 5),
                      ("Choreographer#doFrame 1", 260, 20), ("Choreographer#doFrame 2", 300, 10)]
BIND_TO_ACTIVITY = {"project": {"package": "com.example.app", "process": "com.example.app"},
                    "scenario": {"name": "bind", "start": {"name": "bindApplication"},
                                 "end": {"name": "activityStart"}}}


@check("analyze: a window that closes before the app's first frame is not one where "
       "the scenario drew nothing")
def _(report):
    """A window from `bindApplication` to `activityStart` closes before any
    frame of a cold start, and `analyze` said of it that the app drew no
    frame and the scenario did not reach its screen; `collect` stopped its
    round on the same reading, so it could never be recorded with more than
    one repeat (#849). A frame there was none of yet says nothing. A window
    the app drew nothing in after its first frame still does (#536)."""
    from . import report as report_mod
    with tempfile.TemporaryDirectory() as tmp:
        early = _analyze(main_thread_trace(Path(tmp) / "bind.perfetto-trace",
                                           BEFORE_FIRST_FRAME), Config(BIND_TO_ACTIVITY))
        assert early["window"]["drawn"] is None, early["window"]["drawn"]
        assert "drew no frame" not in report_mod.to_markdown(early), "nothing said"
        late = _analyze(main_thread_trace(Path(tmp) / "list.perfetto-trace", [
            *BEFORE_FIRST_FRAME, ("list_open", 400, 1), ("list_shown", 700, 1)]),
            Config({**BIND_TO_ACTIVITY, "scenario": {
                "name": "list", "start": {"name": "list_open"},
                "end": {"name": "list_shown"}}}))
        assert late["window"]["drawn"] == {"count": 0}, late["window"]["drawn"]
        assert "The app drew no frame in its recording" in report_mod.to_markdown(late)


@logic("collect: a round its first repeat stops leaves the set before where it was")
def _(report):
    """The first trace is read before the rest are recorded, and a round whose
    scenario never reached its screen stops there (#536). The set before had
    moved out of .echolot/traces by then, for a trace that was deleted with
    the stop, and inside an investigation it was filed as a round nothing
    followed (#857). The trace now waits for its check beside the set, and
    the set moves once the check lets it in."""
    from . import runner
    stop = "the app drew no frame in the scenario's window"
    with tempfile.TemporaryDirectory() as tmp:
        out = Path(tmp)
        before = [f"run_iter{i:03d}.perfetto-trace" for i in range(3)]
        for name in before:
            (out / name).write_bytes(b"the baseline")
        moved: list[Path] = []
        try:
            _collect_starting(["COLD"], 3, out, check_first=lambda t: (stop, None),
                              on_set_aside=moved.append)
        except runner.RunnerError as e:
            assert stop in str(e), e
        else:
            raise AssertionError("a first repeat that never reached its screen stops the round")
        assert sorted(p.name for p in out.iterdir()) == before, list(out.iterdir())
        assert not moved, f"nothing set aside, nothing filed: {moved}"
        seen: list[list[str]] = []

        def look(trace: Path) -> tuple[None, None]:
            seen.append(sorted(p.name for p in out.glob("*.perfetto-trace")))
            return None, None
        made, _ = _collect_starting(["COLD"], 2, out, check_first=look,
                                    on_set_aside=moved.append)
        assert seen == [before], f"the set before is there while the first trace is read: {seen}"
        assert len(moved) == 1 and sorted(p.name for p in moved[0].iterdir()) == before, moved
        assert [r["path"].name for r in made] == [
            "run_iter000.perfetto-trace", "run_iter001.perfetto-trace"], made
        assert all(r["path"].parent == out and r["path"].exists()
                   and runner.launch_record(r["path"]) for r in made), made
        assert not [p for p in out.iterdir() if p.name.startswith(".")], list(out.iterdir())


@logic("status: the repeats that started nothing are left out of the next step")
def _(report):
    """With `reset_policy: none` nothing stops the app between repeats, and
    from the second one on `am start -W` starts nothing. `collect` said to
    leave those traces out of `analyze`, and the `next` line named every one
    of them (#856). The account beside each says it started nothing, and the
    step names the others."""
    from . import state as state_mod
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        (root / "echolot.yml").write_text(
            "project:\n  package: com.example.app\nscenario:\n  name: run\n", encoding="utf-8")
        _collect_starting(["COLD", "UNKNOWN (0)"], 3, root / ".echolot" / "traces",
                          section={"reset_policy": "none"})
        st = state_mod.project_state(root)
        step, line = state_mod.by_hand(st)
        assert step == "analyze" and "run_iter000.perfetto-trace" in line \
            and "run_iter001" not in line and "run_iter002" not in line, line
        said = state_mod.starts_line(st) or ""
        assert said.startswith("run: 2 UNKNOWN (0), 1 COLD · started nothing, left out of "
                               "`next`: run_iter001.perfetto-trace (UNKNOWN (0)), "
                               "run_iter002.perfetto-trace (UNKNOWN (0))"), said


@logic("status and an interrupted collect name the recordings set aside when no repeat "
       "was kept")
def _(report):
    """Every recording set aside as not cold, and the `starts` line read
    `startup:  · set aside, …` with nothing after the colon; interrupted while
    the first repeat was recorded again, `collect` said no trace was kept with
    the warm one in .echolot/traces (#860)."""
    from . import runner
    from . import state as state_mod
    from .main import _interrupted_line
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        (root / "echolot.yml").write_text(
            "project:\n  package: com.example.app\nscenario:\n  name: run\n", encoding="utf-8")
        traces = root / ".echolot" / "traces"
        told: dict = {}
        try:
            _collect_starting(["WARM"], 1, traces, progress=lambda **kw: told.update(kw))
        except runner.RunnerError:
            pass
        aside = ["run_iter000-warm.perfetto-trace", "run_iter000-warm-2.perfetto-trace"]
        said = state_mod.starts_line(state_mod.project_state(root)) or ""
        assert said.startswith("run: no repeat kept · set aside, not cold: "), said
        assert told.get("not_cold") == aside, told
        line = _interrupted_line({"iterations": 3, "done": 0, "not_cold": aside[:1]},
                                 traces, root, [])
        assert "no trace was kept" not in line and aside[0] in line, line


@logic("collect keeps how each repeat started beside its trace, and analyze leaves a "
       "warm one out of a set of cold ones")
def _(report):
    """`collect` said per repeat whether it started cold, and said it only in
    its output. An agent that had cut that output with `tail` recorded a whole
    round of five again to read it back (#619). The launch state, the time,
    the verdict and the lines said under the repeat are kept beside each
    trace now, set aside or not, and go with it when its set is set aside;
    `analyze`, given the warm trace among the cold ones, leaves it out by
    what was kept rather than by a guess from the trace (#523).
    """
    from . import runner
    from .main import _cold_only
    with tempfile.TemporaryDirectory() as tmp:
        made, said = _collect_starting(["COLD", "WARM", "COLD"], 2, Path(tmp))
        kept = [runner.launch_record(r["path"]) for r in made]
        assert [(k["repeat"], k["attempt"], k["state"], k["cold"]) for k in kept] == [
            (1, 1, "COLD", True), (2, 1, "WARM", False), (2, 2, "COLD", True)], kept
        under = [s.strip() for s in said if "not a cold start" in s]
        assert kept[1]["notes"] == under and not kept[0]["notes"], (kept, said)
        paths = [str(r["path"]) for r in made]
        assert _cold_only(paths) == ([paths[0], paths[2]],
                                     [{"trace": paths[1], "state": "WARM"}]), paths
        assert _cold_only([paths[1]]) == ([paths[1]], []), "alone, it is read as given"


def _collect_ending(ended: list[str], n: int, where: Path, started: str = ".Main",
                    dump: str = "", pulled: bytes = b"a trace", resolved: str = "",
                    root: Path | None = None, **kw) -> tuple[list[dict], list[str]]:
    """`runner.collect` of `n` cold launches of `com.example.app/<started>` on
    a fake device whose `am start -W` says each ended on the next of `ended`,
    in the short form a phone prints, or as the component given where it
    holds a `/`: the recordings made, and what was said. `dump` is what
    `dumpsys package` answers, and every call of it is said as `dumpsys`;
    `resolved` is what `cmd package resolve-activity` answers, and every call
    of it is said as `resolve`; `root` is the project's checkout, an empty
    folder by default; `pulled` is every trace the device hands over, and
    `kw` goes to `collect` as it is."""
    from . import runner
    package, serial = "com.example.app", "emulator-5554"
    ended = list(ended)

    def adb(args, stdin=None, timeout=120):
        args = list(args)
        text = " ".join(args[4:]) if args[3:4] == ["shell"] else " ".join(args)
        if text == "adb devices":
            return f"List of devices attached\n{serial}\tdevice\n\n"
        if text.startswith("pm path"):
            return f"package:/data/app/{package}/base.apk\n"
        if text.startswith("dumpsys power"):
            return ("  mWakefulness=Awake\n  mIsPowered=true\n  mStayOn=true\n"
                    "    mShowingDream=false mDreamingLockscreen=false\n"
                    "    isKeyguardShowing=false\n")
        if text.startswith("am start -W"):
            to = ended.pop(0) if len(ended) > 1 else ended[0]
            to = to if "/" in to else f"{package}/{to}"
            return (f"Status: ok\nLaunchState: COLD\nActivity: {to}\n"
                    f"TotalTime: 523\nComplete\n")
        if text == f"dumpsys package {package}":
            said.append("dumpsys")
            return dump
        if text.startswith("cmd package resolve-activity"):
            said.append("resolve")
            return resolved
        if args[3:4] == ["pull"]:
            Path(args[-1]).write_bytes(pulled)
        return ""

    said: list[str] = []
    real = runner._run
    runner._run = adb
    try:
        with tempfile.TemporaryDirectory() as empty:
            made = runner.collect(package, where, n, name="run",
                                  section={"activity": f"{package}/{started}",
                                           "project_root": str(root or empty)},
                                  log=said.append, **kw)
    finally:
        runner._run = real
    return made, said


@logic("collect keeps the activity each launch ended on and says when it was not the "
       "one started; analyze leaves out the launches that ended elsewhere than most")
def _(report):
    """Wikipedia opens the page read last by itself when that was less than a
    day ago: 2 of 13 cold starts ended on `PageActivity`, 497 and 572 ms
    against 273–317 for the feed, and each was recorded as an ordinary `COLD`
    with nothing said (#909). `am start -W` names the activity a launch ended
    on; it is kept beside the trace, said under the repeat, counted at the end
    of the set, and `analyze` leaves out the repeats that ended where fewer
    did. A splash that hands over to the main activity ends every launch
    elsewhere, and that is the app's start: one line, nothing left out.
    """
    from . import runner
    from .main import _one_journey
    main, page = "com.example.app.Main", "com.example.app.Page"
    with tempfile.TemporaryDirectory() as tmp:
        made, said = _collect_ending([".Page", ".Main"], 3, Path(tmp))
        kept = [runner.launch_record(r["path"]) for r in made]
        assert [(k["activity"], k["asked"]) for k in kept] == [
            (f"com.example.app/{page}", f"com.example.app/{main}"),
            (f"com.example.app/{main}", f"com.example.app/{main}"),
            (f"com.example.app/{main}", f"com.example.app/{main}")], kept
        under = [s.strip() for s in said if "the launch ended on" in s]
        assert under == [f"the launch ended on {page}, not on the {main} it started: the "
                         f"app went on to another activity by itself"], said
        assert kept[0]["notes"] == under and not kept[1]["notes"], kept
        end = runner.activities_said(made) or ""
        assert f"{page} in repeat 1, {main} in the other 2" in end, end
        reports = [{"trace": str(r["path"]), "window": {}} for r in made]
        read, left, mixed = _one_journey(reports)
        assert [r["trace"] for r in read] == [str(r["path"]) for r in made[1:]], read
        assert left == [{"trace": str(made[0]["path"]), "activity": page, "repeat": 1,
                         "others": main}] and mixed is None, left
    with tempfile.TemporaryDirectory() as tmp:
        made, said = _collect_ending([".Main"], 3, Path(tmp), started=".Splash")
        under = [s for s in said if "the launch ended on" in s]
        assert len(under) == 1 and said.index(under[0]) - 1 == next(
            i for i, s in enumerate(said) if "[1/3]" in s), "said once, under repeat 1"
        end = runner.activities_said(made) or ""
        assert end.startswith(f"every launch of the 3 ended on {main}, not on the "
                              f"com.example.app.Splash it started"), end
        reports = [{"trace": str(r["path"]), "window": {}} for r in made]
        assert _one_journey(reports) == (reports, [], None), "one journey: all read"


# What `cmd package resolve-activity -n` prints of an `<activity-alias>`, cut
# to the lines `runner.alias_target` reads, and of an activity that is none.
_RESOLVED_ALIAS = """\
priority=0 preferredOrder=0 match=0x0 specificIndex=-1 isDefault=false
ActivityInfo:
  name=com.example.app.Launcher
  packageName=com.example.app
  enabled=true exported=true directBootAware=false
  taskAffinity=com.example.app targetActivity=com.example.app.SplashActivity persistableMode=PERSIST_ROOT_ONLY
"""
_RESOLVED_PLAIN = _RESOLVED_ALIAS.replace("targetActivity=com.example.app.SplashActivity",
                                          "targetActivity=null")
_ALIAS_MANIFEST = """\
<manifest xmlns:android="http://schemas.android.com/apk/res/android">
  <application>
    <activity android:name=".SplashActivity" />
    <!-- <activity-alias android:name=".Old" android:targetActivity=".Gone" /> -->
    <activity-alias android:name=".Launcher" android:targetActivity=".SplashActivity">
      <intent-filter>
        <action android:name="android.intent.action.MAIN" />
        <category android:name="android.intent.category.LAUNCHER" />
      </intent-filter>
    </activity-alias>
  </application>
</manifest>
"""


@logic("collect: a launcher that is an activity-alias ends on the activity it stands "
       "for, and that is said as no other activity")
def _(report):
    """An app whose launcher is an `<activity-alias>` has `scan` write the
    alias, the component the launcher starts; `am start -W` answers with the
    activity behind it, and `collect` said under every set that the app had
    gone on to another activity by itself, while `analyze` named the alias
    (#1007). What the alias stands for is read once, from the device, or from
    the project's manifests where the device does not say, and kept with the
    record. A launch that ends on another activity still is said."""
    from . import runner
    splash = "com.example.app/com.example.app.SplashActivity"
    with tempfile.TemporaryDirectory() as tmp:
        made, said = _collect_ending([".SplashActivity"], 3, Path(tmp), started=".Launcher",
                                     resolved=_RESOLVED_ALIAS)
        assert not any("ended on" in s for s in said), said
        assert said.count("resolve") == 1, "read once, at the first launch that looked elsewhere"
        kept = [runner.launch_record(r["path"]) for r in made]
        assert all(k["target"] == splash and k["activity"] == splash
                   and not k["notes"] for k in kept), kept
        assert runner.activities_said(made) is None, runner.activities_said(made)
    with tempfile.TemporaryDirectory() as tmp:
        checkout = Path(tmp) / "app"
        (checkout / "app/src/main").mkdir(parents=True)
        (checkout / "app/build.gradle.kts").write_text(
            'android {\n    namespace = "com.example.app"\n}\n', encoding="utf-8")
        (checkout / "app/src/main/AndroidManifest.xml").write_text(_ALIAS_MANIFEST,
                                                                    encoding="utf-8")
        made, said = _collect_ending([".SplashActivity"], 2, Path(tmp) / "traces",
                                     started=".Launcher", resolved=_RESOLVED_PLAIN,
                                     root=checkout)
        assert not any("ended on" in s for s in said), "the manifest says it: " + str(said)
        assert runner.launch_record(made[0]["path"])["target"] == splash
    with tempfile.TemporaryDirectory() as tmp:
        made, said = _collect_ending([".Main"], 2, Path(tmp), started=".Launcher",
                                     resolved=_RESOLVED_ALIAS)
        under = [s.strip() for s in said if "the launch ended on" in s]
        assert under == ["the launch ended on com.example.app.Main, not on the "
                         "com.example.app.Launcher it started: the app went on to another "
                         "activity by itself"], said
        assert (runner.activities_said(made) or "").startswith(
            "every launch of the 2 ended on com.example.app.Main"), made


@check("launch window: says which activity the launch ended on, and names the app's "
       "BOOT_COMPLETED receiver inside it as the reset's work")
def _(report):
    """On Android 15 `am force-stop` leaves an app stopped, and its next start
    is sent `BOOT_COMPLETED`: in 25 of 25 Wikipedia cold starts on an
    SM-F711B its receiver ran on the main thread between `bindApplication`
    and the first activity, 2.1–6.1 ms, and the report said nothing (#910). A
    user's cold start after the system reclaimed the process runs none of it.
    The trace's last `performCreate:` names where the launch ended (#909).
    """
    from . import report as report_mod
    from . import render as render_mod
    got = _launched(activities=("com.example.app.MainActivity",
                                "com.example.app.PageActivity"), boot=True)
    w = got["window"]
    assert w["activity"] == "com.example.app.PageActivity", w.get("activity")
    assert w["boot_receivers"] == [{"name": fixture.BOOT_RECEIVER, "count": 1,
                                    "ms": fixture.BOOT_MS}], w["boot_receivers"]
    text = report_mod.to_markdown(got)
    assert "The launch ended on `com.example.app.PageActivity`." in text, text[:1200]
    said = (f"> ⚠️ The main thread ran the app's `BOOT_COMPLETED` receiver inside the "
            f"window: `{fixture.BOOT_RECEIVER}` {fixture.BOOT_MS} ms.")
    assert said in text and "it is the reset's work, not the start's" in text, text[:1600]
    assert said in render_mod.overview(got), "and in the overview analyze prints"
    plain = report["window"]
    assert plain.get("boot_receivers") is None and "activity" not in plain, plain


def _handed(folder: str, **build) -> tuple[dict, Path]:
    """`fixture.handover` written into `folder` and analysed with `window:
    launch`: the report, and the trace."""
    trace = Path(folder) / "startup_iter000.perfetto-trace"
    trace.write_bytes(fixture.handover(**build))
    return _analyze(trace, Config(_HANDOVER_CONFIG)), trace


_HANDOVER_CONFIG = {"project": {"package": fixture.APP_NAME, "process": fixture.APP_NAME},
                    "scenario": {"name": "startup", "window": "launch"}}


@check("anchor window: one closed on a trampoline's frame says the app went on to another "
       "activity after it")
def _(report):
    """`bindApplication` to `Choreographer#doFrame*` is the cold start the
    docs show. A splash that only forwards draws one empty frame before it
    starts the main activity and finishes, and the window closed on it: on a
    real app at 151 ms, with the main activity's first frame at 346, and
    nothing said so (#1441). The end anchor says whose frame it closed on,
    and when the next activity began; one that closes on the main
    activity's frame, after it began, says nothing."""
    from . import render as render_mod

    def anchored(end: str) -> dict:
        cfg = {"project": {"package": fixture.APP_NAME, "process": fixture.APP_NAME},
               "scenario": {"name": "startup", "start": {"name": "bindApplication"},
                            "end": {"name": end}}}
        with tempfile.TemporaryDirectory() as tmp:
            trace = Path(tmp) / "startup_iter000.perfetto-trace"
            trace.write_bytes(fixture.handover(empty=True))
            return _analyze(trace, Config(cfg))
    early = anchored("Choreographer#doFrame*")
    seen = early["window"]["end_anchor"].get("trampoline")
    assert seen == {"from": fixture.HANDOVER_SPLASH, "to": fixture.HANDOVER_MAIN,
                    "frame_ms": 155.3, "next_ms": 460.0}, seen
    said = (f"End anchor `Choreographer#doFrame*` closed the window on "
            f"`{fixture.HANDOVER_SPLASH}`'s frame at 155 ms, and the app went on by "
            f"itself to `{fixture.HANDOVER_MAIN}` at 460 ms")
    assert said in render_mod.to_markdown(early), render_mod.to_markdown(early)[:1500]
    late = anchored("traversal")
    assert "trampoline" not in late["window"]["end_anchor"], late["window"]["end_anchor"]


@check("launch window: a start the app hands over after its first frame runs on to the "
       "end of the launch it went on to, and says so")
def _(report):
    """A splash that draws a frame and then, by itself, starts the app's
    main activity and finishes, is one launch for a person and two for the
    platform: the second `completed-same-process`. The window closed on the
    first: on an open-source app 181 ms of the 690 to the map, with 181 ms of
    the app's native start on the main thread after it, outside, and the
    report and the page called the work nobody names fine (#1008). The
    window runs on through each launch the app went on to by itself, with
    nothing touched between and the screen before finished, and says where
    the first frame was. A launch after a tap, or a screen opened over one
    that stays, is not followed."""
    import argparse

    from . import launch as launch_mod
    from . import plain as plain_mod
    from . import render as render_mod
    from .main import _scenario_ran
    with tempfile.TemporaryDirectory() as tmp:
        got, trace = _handed(tmp)
        stop, note = _scenario_ran(Config(_HANDOVER_CONFIG), trace,
                                   argparse.Namespace(tp_binary=_binary))
    w = got["window"]
    assert _window_ms(got) == (fixture.HANDOVER_LAUNCH_MS[0], fixture.HANDOVER_NEXT_MS[1]), \
        _window_ms(got)
    assert w["defined_by"] == launch_mod.HANDOVER, w["defined_by"]
    assert w["handover"] == {
        "from": fixture.HANDOVER_SPLASH, "to": fixture.HANDOVER_MAIN,
        "first_frame_ms": 260.0, "after_ms": 255.0, "launches": 1}, w["handover"]
    assert w["activity"] == fixture.HANDOVER_MAIN, w.get("activity")
    # The app's own start after the splash's frame is in the window now, and
    # is the main thread's work nobody named.
    blind = next(d for d in got["detectors"] if d["id"] == "uninstrumented_cpu")
    init = fixture.HANDOVER_INIT_MS[1] - fixture.HANDOVER_INIT_MS[0]
    assert [(r["location"], r["total_ms"]) for r in blind["rows"]] == [("main", init)], \
        blind["rows"]
    text = render_mod.to_markdown(got)
    said = (f"`{fixture.HANDOVER_SPLASH}` drew the launch's first frame at 260 ms. 255 ms "
            f"later, with nothing touched, the app went on by itself to "
            f"`{fixture.HANDOVER_MAIN}` and finished the one before")
    assert said in text and "the end of the launch the app handed its start over to" in text, \
        text[:1500]
    assert said in render_mod.overview(got), "and in the overview analyze prints"
    page = plain_mod.verdict(got)["text"]
    assert page.startswith("The launch takes 0.9 s. It runs past SplashActivity's first "
                           "frame at 0.3 s: the app went on to MainActivity by itself"), page
    # Over two repeats: the medians, and how many made it.
    both = launch_mod.merged([w, w], 2)
    assert both["defined_by"] == launch_mod.HANDOVER and both["handover"]["runs"] == "2/2", both
    # And never against a launch closed on its first frame.
    apart = launch_mod.differ({"window": {"defined_by": launch_mod.LAUNCH}}, got)
    assert apart and "run on through the launches the app handed over to" in apart, apart
    # collect's first look at the set says it.
    assert stop is None and note and note.startswith(
        "repeat 1 handed its start over: `SplashActivity` drew the launch's first frame at "
        "260 ms, and 255 ms later the app went on by itself to `MainActivity`"), note
    for build in ({"touched": True}, {"kept": True}):
        with tempfile.TemporaryDirectory() as tmp:
            alone, _ = _handed(tmp, **build)
        a = alone["window"]
        assert _window_ms(alone) == fixture.HANDOVER_LAUNCH_MS and a["defined_by"] == "launch" \
            and "handover" not in a and a["activity"] == fixture.HANDOVER_SPLASH, (build, a)
        assert "handed" not in render_mod.to_markdown(alone), build


@check("launch window: a launcher that is an activity-alias is named with the activity "
       "it stands for")
def _(report):
    """The trace names an alias by itself, `performCreate:<the alias>`, and
    `am start -W` by the activity behind it: `collect` said the launch ended
    on one, `analyze` on the other, and neither said they were one (#1007).
    The record `collect` keeps says what the alias stands for, and one kept
    before it did says it all the same: `am start -W` named an activity the
    trace never created, and the trace created the one started."""
    from . import recording
    from . import render as render_mod
    package = fixture.APP_NAME
    named = (f"`{fixture.HANDOVER_ALIAS}` (an alias of `{fixture.HANDOVER_SPLASH}`)")
    asked = {"asked": f"{package}/{fixture.HANDOVER_ALIAS}",
             "activity": f"{package}/{fixture.HANDOVER_SPLASH}"}
    for record, build in ((asked, {"kept": True}),
                          ({**asked, "target": asked["activity"]}, {"kept": True}),
                          (asked, {})):
        with tempfile.TemporaryDirectory() as tmp:
            trace = Path(tmp) / "startup_iter000.perfetto-trace"
            trace.write_bytes(fixture.handover(splash=fixture.HANDOVER_ALIAS, **build))
            recording.write(trace, {"runner": "launch", "launch": record})
            got = _analyze(trace, Config(_HANDOVER_CONFIG))
        assert got["window"]["alias"] == {"name": fixture.HANDOVER_ALIAS,
                                          "of": fixture.HANDOVER_SPLASH}, got["window"]
        text = render_mod.to_markdown(got)
        # Where it handed over, the first frame is the alias's.
        said = (f"{named} drew the launch's first frame" if not build else
                f"The launch ended on {named}.")
        assert said in text, text[:1500]
    # Without a record there is nothing to tell an alias by: the trace's name.
    with tempfile.TemporaryDirectory() as tmp:
        got, _ = _handed(tmp, splash=fixture.HANDOVER_ALIAS, kept=True)
    assert "alias" not in got["window"], got["window"]


def _went_on(folder: str, **build) -> tuple[dict, Path]:
    """`fixture.content_after` written into `folder` and analysed with
    `window: launch`: the report, and the trace."""
    trace = Path(folder) / "startup_iter000.perfetto-trace"
    trace.write_bytes(fixture.content_after(**build))
    return _analyze(trace, Config(_HANDOVER_CONFIG)), trace


@check("launch window: what the app drew after the first frame the window closed on is "
       "measured and said, with how to end the window on the content")
def _(report):
    """A launch closes on its first frame, and an app that draws a
    placeholder there goes on to its content after the window: on an
    open-source reader 41 frames over 582 ms and 241 ms of the main thread
    before the article showed, while the report said nothing of it beyond the
    missing `reportFullyDrawn` call and the page called 0.2 s the launch.
    The window stays what it is, the launch, and the stretch after
    it is measured to where the main thread goes quiet: its frames, its time,
    the WebView that first drew in it. Where the main thread's time there
    reaches a tenth of a second, the report, `report --window`, the page and
    collect's first look say it, with the two ways to end the window on the
    content; an app whose first frame is its content has it measured and not
    said."""
    import argparse

    from . import launch as launch_mod
    from . import plain as plain_mod
    from . import render as render_mod
    from .main import _scenario_ran
    with tempfile.TemporaryDirectory() as tmp:
        got, trace = _went_on(tmp)
        stop, note = _scenario_ran(Config(_HANDOVER_CONFIG), trace,
                                   argparse.Namespace(tp_binary=_binary))
    w = got["window"]
    launched, frames = fixture.CONTENT_LAUNCH_MS, fixture.CONTENT_FRAMES_MS
    assert _window_ms(got) == launched and w["defined_by"] == launch_mod.LAUNCH, w
    engine = fixture.CONTENT_ENGINE_MS[1] - fixture.CONTENT_ENGINE_MS[0]
    web = frames[fixture.CONTENT_WEBVIEW_FROM] + fixture.CONTENT_FRAME_MS + 1
    # The last frame's draw on the RenderThread ends the stretch, 4 ms after
    # its 6 ms on the main thread; the frame at 1300 comes after it went quiet.
    assert w["after"] == {
        "frames": len(frames), "ms": frames[-1] + fixture.CONTENT_FRAME_MS + 4 - launched[1],
        "main_cpu_ms": engine + len(frames) * fixture.CONTENT_FRAME_MS,
        "until": "quiet", "material": True,
        "content": [{"view": "WebView", "first_ms": web - launched[0],
                     "end": "WebViewFunctor::drawGl"}]}, w["after"]
    said = ("After the window: the app drew **20 more frames over 444.0 ms**, its main "
            "thread on a CPU for 230.0 ms of them, before it went quiet. A `WebView` first "
            "drew 429 ms after the intent. If the screen was not ready at the first frame")
    text = render_mod.to_markdown(got)
    assert said in text and "`end: WebViewFunctor::drawGl`" in text \
        and "`reportFullyDrawn()`, called once its content is there" in text, text[:1500]
    assert said in render_mod.window_view(got), "and in `report --window`"
    page = plain_mod.verdict(got)["text"]
    assert page.startswith("The launch takes 0.3 s. It closes on a first frame, and the app "
                           "drew 20 more frames over 0.4 s after it"), page
    # Over two repeats: the medians, the spread, and the view in both.
    both = launch_mod.merged([w, w], 2)["after"]
    assert (both["runs"], both["ms_min"], both["ms_max"], both["content"][0]["runs"]) == \
        ("2/2", 444.0, 444.0, "2/2"), both
    assert "(from 444.0 to 444.0 across repeats)" in launch_mod.after_said({"after": both})
    # collect's first look at the set says it.
    assert stop is None and note and note.startswith(
        "repeat 1's window closed on a first frame at 260 ms, and the app drew 20 more "
        "frames over 444 ms after it, its main thread 230 ms on a CPU"), note
    # An app whose first frame is its content: measured, said only on request.
    with tempfile.TemporaryDirectory() as tmp:
        settled, _ = _went_on(tmp, settled=True)
    s = settled["window"]["after"]
    assert (s["frames"], s["material"], "content" in s) == (2, False, False), s
    assert "After the window" not in render_mod.to_markdown(settled)
    assert "closes on a first frame" not in plain_mod.verdict(settled)["text"]
    quiet = render_mod.window_view(settled)
    assert ("After the window: the app drew **2 more frames over 36.0 ms**" in quiet
            and "reportFullyDrawn()`, called" not in quiet), quiet


@check("launch window: the stretch after it stops at input or at the recording's end, "
       "and names a surface that first drew in it")
def _(report):
    """A tap is a person's doing and not the start's, so the stretch after the
    window stops at the first input to the app; a recording that stops while
    the app still draws ends it too, and the line says which. A view other
    than a WebView, a surface a map or a video draws on, is named by its
    surface, with the call that presented to it as the end to name."""
    from . import render as render_mod
    for build, until, words in (({"touched": True}, "input",
                                 "up to the first input it was given."),
                                ({"cut": True}, "trace",
                                 "and was still at it when the recording stopped.")):
        with tempfile.TemporaryDirectory() as tmp:
            got, _ = _went_on(tmp, **build)
        a = got["window"]["after"]
        assert (a["frames"], a["ms"], a["until"], a["material"]) == \
            (11, fixture.CONTENT_TAP_MS - fixture.CONTENT_LAUNCH_MS[1], until, True), (build, a)
        assert words in render_mod.to_markdown(got), build
    with tempfile.TemporaryDirectory() as tmp:
        got, _ = _went_on(tmp, surface=True)
    content = got["window"]["after"]["content"]
    first = fixture.CONTENT_SURFACE_MS[0] + 0.7 - fixture.CONTENT_LAUNCH_MS[0]
    assert content[1] == {"view": fixture.SURFACE, "first_ms": round(first, 2),
                          "end": "QueuePresentKHR"}, content
    assert (f"; the surface `{fixture.SURFACE}` first drew 481 ms after the intent."
            in render_mod.to_markdown(got)), "named after the WebView"


# A permission dialog's component as `am start -W` names it, and what
# `dumpsys package` lists of an app's permissions on an SM-A515F (Android 13),
# cut to the sections `runner.ungranted` reads (#810).
_DIALOG = ("com.google.android.permissioncontroller/"
           "com.android.permissioncontroller.permission.ui.GrantPermissionsActivity")
_PERMISSIONS_DUMP = """\
Packages:
  Package [com.example.app] (2c4e3f1):
    requested permissions:
      android.permission.INTERNET
      android.permission.CAMERA
      android.permission.POST_NOTIFICATIONS
    install permissions:
      android.permission.INTERNET: granted=true
    User 0: ceDataInode=4321 installed=true hidden=false suspended=false stopped=false
      gids=[3003]
      runtime permissions:
        android.permission.CAMERA: granted=false, flags=[ USER_SENSITIVE_WHEN_GRANTED|USER_SENSITIVE_WHEN_DENIED]
        android.permission.POST_NOTIFICATIONS: granted=false, flags=[ USER_SENSITIVE_WHEN_GRANTED|USER_SENSITIVE_WHEN_DENIED]
        android.permission.ACCESS_FINE_LOCATION: granted=true, flags=[ USER_SET]
      disabledComponents:
        com.example.app.Unused
"""


@logic("collect: a launch a permission dialog took is said as the dialog's, with the "
       "command that grants the permission")
def _(report):
    """A debug build that asks for `POST_NOTIFICATIONS` before its first frame,
    on Android 13 and never granted: the dialog comes up over the app and the
    platform's launch ends on it, every repeat (#810). The line under the
    repeat said the app went on to another activity by itself, and `analyze`
    then sent a person who had recorded with `runner.mode: launch` to set it.
    The permissions the app holds ungranted are read once, kept with each
    repeat the dialog took, and the grant command names the likely one."""
    from . import runner
    grant = "`adb shell pm grant com.example.app android.permission.POST_NOTIFICATIONS`"
    with tempfile.TemporaryDirectory() as tmp:
        made, said = _collect_ending([_DIALOG], 3, Path(tmp), dump=_PERMISSIONS_DUMP)
        under = [s.strip() for s in said if "permission dialog took" in s]
        assert len(under) == 1 and said.index(next(
            s for s in said if "permission dialog took" in s)) - 1 == next(
            i for i, s in enumerate(said) if "[1/3]" in s), said
        assert under[0].startswith("[!] a permission dialog took the launch: it ended on "
                                   "com.google.android.permissioncontroller's "
                                   "GrantPermissionsActivity"), under
        assert grant in under[0] and "`android.permission.CAMERA` ungranted too" in under[0], under
        assert not any("by itself" in s for s in said), said
        assert said.count("dumpsys") == 1, "read once, at the first launch it took"
        kept = [runner.launch_record(r["path"]) for r in made]
        assert all(k["ungranted"] == ["android.permission.CAMERA",
                                      "android.permission.POST_NOTIFICATIONS"]
                   for k in kept), kept
        end = runner.activities_said(made) or ""
        assert end.startswith("a permission dialog took every launch of the 3") \
            and grant in end, end
    with tempfile.TemporaryDirectory() as tmp:
        made, said = _collect_ending([".Main"], 2, Path(tmp), dump=_PERMISSIONS_DUMP)
        assert "dumpsys" not in said and not any("permission" in s for s in said), said
        assert "ungranted" not in runner.launch_record(made[0]["path"]), "only when it took one"


class _Startups:
    """What `launch.find` asks of a trace_processor, answered for a trace of
    `process` whose launches are `startups`."""

    def __init__(self, process: str, startups: list[dict]):
        self.process, self.startups = process, startups

    def exec_script(self, sql: str) -> None:
        pass

    def query(self, sql: str) -> list[dict]:
        if "FROM android_startups" in sql:
            return self.startups
        return [{"name": self.process}] if "FROM _proc" in sql else []


@logic("launch window: a trace whose launch a permission dialog took says so, and does "
       "not send a launch-mode recording to set the launch mode")
def _(report):
    """The trace's launch was `com.google.android.permissioncontroller`'s, and
    the error said to record with `runner.mode: launch`, which is how it had
    been recorded (#810). The dialog is named from the trace's launches, or
    from the activity `collect` kept beside the trace where the trace holds
    none, and the grant command from the permissions it kept with it."""
    from . import launch as launch_mod
    from . import recording
    dialog = {"startup_id": 1, "ts": 100, "ts_end": 900, "own": 0,
              "package": "com.google.android.permissioncontroller"}
    with tempfile.TemporaryDirectory() as tmp:
        trace = Path(tmp) / "startup_iter000.perfetto-trace"
        trace.write_bytes(b"a trace")
        try:
            launch_mod.find(_Startups("com.example.app", [dialog]), 1, str(trace))
        except launch_mod.NoLaunch as e:
            said = str(e)
        else:
            raise AssertionError("a trace with the dialog's launch only has no window")
        assert said.startswith("no launch of com.example.app in trace "
                               "startup_iter000.perfetto-trace: its launch is "
                               "com.google.android.permissioncontroller's. A permission "
                               "dialog came up over the app"), said
        assert "`adb shell pm grant com.example.app <permission>`" in said \
            and launch_mod.NOTIFICATIONS in said and "runner.mode" not in said, said
        recording.write(trace, {"runner": "launch", "launch": {
            "activity": _DIALOG, "ungranted": ["android.permission.POST_NOTIFICATIONS"]}})
        try:
            launch_mod.find(_Startups("com.example.app", []), 1, str(trace))
        except launch_mod.NoLaunch as e:
            said = str(e)
        assert ("its launch is com.google.android.permissioncontroller's" in said
                and "`adb shell pm grant com.example.app "
                    "android.permission.POST_NOTIFICATIONS`" in said), said
        recording.write(trace, {"runner": "launch", "launch": {"activity": None}})
        try:
            launch_mod.find(_Startups("com.example.app", []), 1, str(trace))
        except launch_mod.NoLaunch as e:
            said = str(e)
        assert "permission" not in said and "does that" not in said \
            and "`collect` started the app inside this recording" in said, said


@check("collect: under `window: launch` a first repeat a permission dialog took stops "
       "the round, and the stop names the dialog")
def _(report):
    """The first look at repeat 1 read the window `analyze` would cut, and a
    trace with no launch of the app made it say nothing: all five repeats of
    a round the dialog took were recorded, and `analyze` refused each (#810).
    It stops there now with `analyze`'s reason; a window cut by anchors is
    measured with the dialog up, and its round goes on."""
    import argparse

    from . import runner
    from .main import _scenario_ran
    launch_cfg = Config({**BIND_TO_ACTIVITY, "scenario": {"name": "run", "window": "launch"}})
    # On the binary this run checks, as every trace a check opens is.
    on_binary = argparse.Namespace(tp_binary=_binary)
    with tempfile.TemporaryDirectory() as tmp:
        trace = main_thread_trace(Path(tmp) / "dialog.perfetto-trace", BEFORE_FIRST_FRAME,
                                  launched_as="com.google.android.permissioncontroller")
        body = trace.read_bytes()
        out = Path(tmp) / "traces"
        try:
            _collect_ending([_DIALOG], 3, out, dump=_PERMISSIONS_DUMP, pulled=body,
                            check_first=lambda t: _scenario_ran(launch_cfg, t, on_binary))
        except runner.RunnerError as e:
            said = str(e)
        else:
            raise AssertionError("a round whose first launch the dialog took goes on")
        assert said.startswith("repeat 1 of 3: no launch of com.example.app in trace "
                               "run_iter000.perfetto-trace: its launch is "
                               "com.google.android.permissioncontroller's"), said
        assert ("`adb shell pm grant com.example.app android.permission.POST_NOTIFICATIONS`"
                in said), said
        assert not list(out.glob("*.perfetto-trace")), "nothing kept"
        made, _ = _collect_ending([_DIALOG], 2, out, dump=_PERMISSIONS_DUMP, pulled=body,
                                  check_first=lambda t: _scenario_ran(
                                      Config(BIND_TO_ACTIVITY), t, on_binary))
        assert len(made) == 2, "anchors cut a window the dialog leaves alone"


@check("collect: a repeat after the first whose `am start -W` measured no start says the "
       "crash its trace holds, under its line, and the round goes on")
def _(report):
    """`collect` named a crash while the app started only in its first
    repeat, whose trace it reads (#1123). A later repeat whose `am start -W`
    measured no start was judged by that alone, "this trace may hold none",
    and only `analyze` said the app had crashed (#1159). Such a repeat's
    trace is read now, and the crash said in its place, with when the
    process ended and where its main thread was; the repeat is kept and the
    round goes on, and `analyze` leaves it out. A no-start repeat whose trace
    holds a launch reads as it did, and a round where every repeat started
    reads no trace past the first."""
    import argparse
    import itertools

    from . import launch as launch_mod
    from . import runner
    from .main import _crashed_in, _scenario_ran
    cfg = Config({"project": {"package": fixture.APP_NAME, "process": fixture.APP_NAME},
                  "scenario": {"name": "run", "window": "launch"}})
    on_binary = argparse.Namespace(tp_binary=_binary)
    started, crashed = fixture.build(), fixture.crashed()
    facts = ("its process started 0.1 s into the recording and ended 500 ms later, before "
             "its first frame, with its main thread still in `bindApplication`")

    def look(t: Path) -> tuple[str | None, str | None]:
        return _scenario_ran(cfg, t, on_binary)

    read: list[str] = []

    def crash(t: Path) -> str | None:
        read.append(t.name)
        return _crashed_in(cfg, t, on_binary)

    def under(said: list[str], repeat: int) -> list[str]:
        at = next(i for i, s in enumerate(said) if s.startswith(f"  [{repeat}/3] "))
        return [s.strip() for s in itertools.takewhile(
            lambda s: s.startswith("      "), said[at + 1:])]
    with tempfile.TemporaryDirectory() as tmp:
        out = Path(tmp) / "crash"
        made, said = _collect_starting(["COLD", "UNKNOWN (0)", "COLD"], 3, out,
                                       pulled=[started, crashed, started],
                                       check_first=look, check_unmeasured=crash)
        assert [r["path"].name for r in made] == [
            f"run_iter{i:03d}.perfetto-trace" for i in range(3)], made
        assert read == ["run_iter001.perfetto-trace"], read
        line = under(said, 2)
        assert line == [runner.crashed_line(
            f"{fixture.APP_NAME} crashed while it started: {facts}, where the app's "
            f"Application and its content providers are created. {launch_mod.CRASH_LOG}")], line
        assert runner.MAY_HOLD_NONE not in said, said
        kept = runner.launch_record(made[1]["path"]) or {}
        assert kept.get("notes") == line, kept
        # The trace holds a launch: said as it was.
        read.clear()
        made, said = _collect_starting(["COLD", "UNKNOWN (0)", "COLD"], 3,
                                       Path(tmp) / "launched", pulled=[started],
                                       check_first=look, check_unmeasured=crash)
        assert len(made) == 3 and read == ["run_iter001.perfetto-trace"], read
        assert under(said, 2) == [runner.MAY_HOLD_NONE], said
        # Every repeat started: no trace past the first is read.
        read.clear()
        made, _ = _collect_starting(["COLD"], 3, Path(tmp) / "cold", pulled=[started],
                                    check_first=look, check_unmeasured=crash)
        assert len(made) == 3 and not read, read


def _powered(plugged: bool, level: int, saver: str = "0",
             status: int | None = None) -> str:
    """What the read before a repeat answers (screen.READ), cut to its lines:
    the screen on and unlocked, the phone plugged in or not, its battery
    charging on the cable (2) and discharging off it (3) unless told."""
    if status is None:
        status = 2 if plugged else 3
    return (f"  mWakefulness=Awake\n  mIsPowered={'true' if plugged else 'false'}\n"
            f"  mBatteryLevel={level}\n  mStayOn=true\n    isKeyguardShowing=false\n"
            f"low_power={saver}\nbattery_status=  status: {status}\n")


def _collect_powered(reads: list[str], n: int, where: Path,
                     section: dict | None = None) -> tuple[list[dict], list[str], list[str]]:
    """`runner.collect` of `n` repeats on a fake device whose reads before the
    set and before each repeat answer `reads` in order, the last for every read
    after: the recordings made, what was said, and what adb was asked."""
    from . import runner
    package, serial = "com.example.app", "emulator-5554"
    reads, asked = list(reads), []

    def adb(args, stdin=None, timeout=120):
        args = list(args)
        text = " ".join(args[4:]) if args[3:4] == ["shell"] else " ".join(args)
        asked.append(text)
        if text == "adb devices":
            return f"List of devices attached\n{serial}\tdevice\n\n"
        if text.startswith("pm path"):
            return f"package:/data/app/{package}/base.apk\n"
        if text.startswith("dumpsys power"):
            return reads.pop(0) if len(reads) > 1 else reads[0]
        if text.startswith("am start -W"):
            return "Status: ok\nLaunchState: COLD\nTotalTime: 523\nComplete\n"
        if args[3:4] == ["pull"]:
            Path(args[-1]).write_bytes(b"a trace")
        return ""

    said: list[str] = []
    real = runner._run
    runner._run = adb
    try:
        made = runner.collect(package, where, n, name="run",
                              section={"activity": f"{package}/.Main", **(section or {})},
                              log=said.append)
    finally:
        runner._run = real
    return made, said, asked


@logic("collect: a phone that is not charging stops the set under runner.min_battery, "
       "gets one line above it, and each trace keeps how it was powered")
def _(report):
    """An SM-A515F ran a whole session on battery, 49% to 45%, and a later
    hunt on it from 44% to 39%: `collect` read `mIsPowered` before every
    repeat for the screen's sake and said nothing of it, and the agent asked
    adb itself (#524). Macrobenchmark refuses below 25%; launch and command
    modes had no floor. A phone that charges, with battery saver off, gets no
    line: the normal case stays quiet.
    """
    from . import recording, runner
    with tempfile.TemporaryDirectory() as tmp:
        out = Path(tmp) / "low"
        try:
            _collect_powered([_powered(False, 20)], 3, out)
        except runner.RunnerError as e:
            said = str(e)
        else:
            raise AssertionError("a phone not charging at 20% was recorded")
        assert "20%" in said and "runner.min_battery" in said, said
        assert not out.exists() or not list(out.iterdir()), "nothing recorded under the floor"

        made, said, _ = _collect_powered([_powered(False, 20)], 1, Path(tmp) / "off",
                                         section={"min_battery": 0})
        assert len(made) == 1, "min_battery: 0 turns the check off"

        made, said, _ = _collect_powered([_powered(False, 50)], 2, Path(tmp) / "battery")
        lines = [s for s in said if "power" in s]
        assert len(lines) == 1 and "not charging, 50%" in lines[0], said
        kept = [recording.read(r["path"]) for r in made]
        assert all(k.get("power") == "not charging" and k.get("battery_saver") == "off"
                   for k in kept), kept
        assert recording.kept(made[0]["path"], "battery_level") == 50

        made, said, _ = _collect_powered([_powered(True, 90)], 2, Path(tmp) / "charging")
        assert not any("power" in s for s in said), said
        assert recording.read(made[0]["path"]).get("power") == "charging"


@logic("collect: a phone on a cable that powers it and does not charge it is "
       "`powered`, not `charging`, and compare weighs the two alike")
def _(report):
    """An SM-A515F on a USB port that powered it and did not charge it read
    `mIsPowered=true`; its battery service said status 4, not charging, and
    its level stayed at 85% for the whole run, and every recording said
    `charging` (#1131). The battery's status is read with the rest, and a
    phone on the cable is `charging` only while it says 2. A full battery is
    on the cable too. Both are the cable, and a set that went from one to the
    other, or set against an account from before, is recorded alike."""
    from . import power, recording, screen
    held = screen.parse(_powered(True, 85, status=4))
    assert held.power == "powered" and power.phrase(held) == "powered, 85%", held
    assert screen.parse(_powered(True, 100, status=5)).power == "powered"
    assert screen.parse(_powered(True, 60)).power == "charging"
    assert screen.parse(_powered(False, 60, status=4)).power == "not charging"
    assert screen.parse("  mIsPowered=true\n").power == "powered", \
        "a status not said is the cable, never `charging`"
    assert power.facts(held)["power"] == "powered"
    with tempfile.TemporaryDirectory() as tmp:
        made, said, _ = _collect_powered([_powered(True, 85, status=4)], 2, Path(tmp))
        assert not any("power" in s for s in said), said
        assert all(recording.read(r["path"]).get("power") == "powered" for r in made)
    filled = recording.merge([{"runner": "launch", "power": p, "battery_saver": "off"}
                              for p in ("charging", "charging", "powered")])
    before = recording.merge([{"runner": "launch", "power": "charging",
                               "battery_saver": "off"}])
    assert recording.moved({"recording": before}, {"recording": filled}, needs={}) == []


@logic("ui: the time to read a recording is the median of the last few reads, "
       "trace by trace, so one cold read does not stand for the warm ones")
def _(report):
    """A one-trace `analyze` made while setting up read the build's R8
    mapping for the first time, 29 s; the five-trace check after it read the
    mapping from its cache, 1.05 s a trace. The estimate took the last run
    alone, and the start page said "about 4 minutes" before the first check
    and "about a minute and a half" before the second, both 90 s (#1131)."""
    import json as json_mod
    from . import check as check_mod

    def analyzed(ms: int, traces: int) -> str:
        return json_mod.dumps({"cmd": "analyze", "argv": ["analyze", "--scenario", "coldStart"],
                               "exit": 0, "ms": ms, "facts": {"traces": traces}})

    with tempfile.TemporaryDirectory() as tmp:
        log = Path(tmp) / recorder.LOG_FILE
        log.parent.mkdir(parents=True, exist_ok=True)
        log.write_text(analyzed(29000, 1) + "\n", encoding="utf-8")
        assert check_mod.read_s(Path(tmp), "coldStart") == 29.0
        with log.open("a", encoding="utf-8") as f:
            f.write(analyzed(5250, 5) + "\n")
        took = check_mod.read_s(Path(tmp), "coldStart")
        assert took == 1.05, took


@logic("collect: the cable out or battery saver on during a set is said at that "
       "repeat, and compare reads the set as not recorded alike")
def _(report):
    """The read before each repeat already knew whether the phone charged
    (screen.py); a set that lost its power halfway recorded its second half
    on a draining battery with nothing said (#524). The change is said once,
    before the repeat that found it, and the set's merged account splits, so
    `compare` says its repeats were not recorded alike."""
    from . import recording
    with tempfile.TemporaryDirectory() as tmp:
        made, said, _ = _collect_powered(
            [_powered(True, 80), _powered(True, 80), _powered(False, 79),
             _powered(False, 79, saver="1")], 3, Path(tmp))
        lines = [s for s in said if s.startswith("  [!] power")]
        assert [line.split(":")[0] for line in lines] == [
            "  [!] power before repeat 2 of 3", "  [!] power before repeat 3 of 3"], said
        assert "battery saver on" in lines[1], lines
        block = recording.merge([recording.read(r["path"]) for r in made])
        assert set(block["mixed"]) == {"power", "battery_saver"}, block
        alike = recording.merge([{"runner": "launch", "power": "charging",
                                  "battery_saver": "off"}])
        said = recording.moved({"recording": block}, {"recording": alike}, needs={})
        assert [m["id"] for m in said] == ["recording", "recording-mixed"], said
        assert "power" in said[0]["text"] and "power" in said[1]["text"], said


@logic("collect: a gradle round that uninstalled the app it measured says so, "
       "passed or failed")
def _(report):
    """The connected test task uninstalls the app it tested when it ends,
    passed or failed, and the person's own install went with it; the next
    launch-mode round stopped on an app that was not installed, and nothing
    had said why (#524). An app that was not there before the round is not
    said: the round left the phone as it found it."""
    from . import runner
    package, serial = "com.example.app", "emulator-5554"

    def round_(paths: list[str], fails: bool = False) -> tuple[list[str], str | None]:
        paths = list(paths)

        def adb(args, stdin=None, timeout=120):
            text = " ".join(args[4:]) if list(args[3:4]) == ["shell"] else " ".join(args)
            if text == "adb devices":
                return f"List of devices attached\n{serial}\tdevice\n\n"
            if text.startswith("pm path"):
                return paths.pop(0)
            if text.startswith("dumpsys power"):
                return _powered(True, 90)
            return ""

        def task(*a, **kw):
            if fails:
                raise runner.RunnerError("the scenario command returned 1")
            return runner.Ran(1.0, "", "")

        said: list[str] = []
        saved = runner._run, runner.run_command, runner.harvest
        runner._run, runner.run_command = adb, task
        runner.harvest = lambda *a, **kw: [{"path": Path(tmp) / "t.perfetto-trace", "size": 1}]
        error = None
        try:
            runner.collect(package, Path(tmp) / "traces", 1, name="run", log=said.append,
                           section={"mode": "gradle", "gradle_task": "x",
                                    "project_root": tmp})
        except runner.RunnerError as e:
            error = str(e)
        finally:
            runner._run, runner.run_command, runner.harvest = saved
        return [s for s in said if "no longer installed" in s], error

    there = f"package:/data/app/{package}/base.apk\n"
    with tempfile.TemporaryDirectory() as tmp:
        gone, error = round_([there, ""])
        assert error is None and len(gone) == 1, gone
        assert serial in gone[0] and runner.KEEP_INSTALLED in gone[0], gone
        assert round_([there, there]) == ([], None), "still installed: nothing said"
        assert round_(["", ""]) == ([], None), "not there before: nothing said"
        gone, error = round_([there, ""], fails=True)
        assert len(gone) == 1 and error, (gone, error)


@logic("collect: a failed scenario command says the line that failed and what to do")
def _(report):
    """Gradle's useful half is on stdout, and the message showed stderr.

    A macrobenchmark that could not set up the Perfetto SDK half of its
    tracing printed the exception on stdout and "Build failed with an
    exception" on stderr, and `collect` relayed the second. The agent
    re-read the gradle output by hand to arrive at a flag it then wrote into
    local.yml. The lines that matter come out of both streams now, and a
    failure this tool knows comes with the one thing that fixes it.
    """
    from .runner import RunnerError, run_command
    cmd = ("echo 'test FAILED'; "
           "echo 'java.lang.IllegalStateException: Issue while enabling Perfetto SDK "
           "tracing in com.example.app: binary verification error'; "
           "echo 'FAILURE: Build failed with an exception.' >&2; "
           "echo '* Try:' >&2; echo '> Run with --stacktrace' >&2; exit 1")
    try:
        run_command(cmd, timeout=20)
    except RunnerError as e:
        text = str(e)
    else:
        raise AssertionError("a command that exits 1 must be a RunnerError")
    # The first two lines are the verdict and the command itself — which,
    # being a shell one-liner here, spells out every line it will print.
    # The lines picked out of the output start after them.
    body = text.split("\n", 2)[2]
    assert "binary verification error" in body, text
    assert "--stacktrace" not in body, f"gradle's advice is not the failure: {text}"
    assert "perfettoSdkTracing.enable=false" in body, f"no hint: {text}"


def _failed_gradle_round(tmp: Path) -> tuple[Exception, Path]:
    """A gradle round run through a stand-in for the wrapper that leaves what
    the connected test task left when one test of three failed
    (fixture.connected_round), prints its console and exits 1. Returns the
    error `collect` raised and the directory of the set, which held a set
    before the round."""
    from . import runner
    staged, app = tmp / "staged", tmp / "app"
    fixture.connected_round(staged)
    app.mkdir()
    (tmp / "out.txt").write_text(fixture.GRADLE_TEST_FAILED_OUT, encoding="utf-8")
    (tmp / "err.txt").write_text(fixture.GRADLE_TEST_FAILED_ERR, encoding="utf-8")
    script = app / "fake-gradlew"
    # Copied while the task runs, so that it is newer than the round's start,
    # as what the task wrote is.
    script.write_text(f"#!/bin/sh\ncp -R {shlex.quote(str(staged / 'benchmark'))} .\n"
                      f"cat {shlex.quote(str(tmp / 'out.txt'))}\n"
                      f"cat {shlex.quote(str(tmp / 'err.txt'))} >&2\nexit 1\n",
                      encoding="utf-8")
    script.chmod(0o755)
    out = tmp / "traces"
    out.mkdir()
    (out / "run_iter000.perfetto-trace").write_bytes(b"the set before")
    saved = runner._run
    # No device adb can name: the round asks the phone nothing. Nor does
    # ANDROID_SERIAL name one: the run clears it (`own_environment`).
    runner._run = lambda args, stdin=None, timeout=120: "List of devices attached\n\n"
    try:
        runner.collect("com.example.app", out, 1, name="run", log=lambda m: None,
                       section={"mode": "gradle", "gradle": "./fake-gradlew",
                                "gradle_task": ":benchmark:connectedBenchmarkAndroidTest",
                                "project_root": str(app)})
    except runner.RunnerError as e:
        return e, out
    finally:
        runner._run = saved
    raise AssertionError("a round whose task exits 1 must be a RunnerError")


@logic("collect: a gradle round whose test failed names that test and what it "
       "threw, not the first task gradle ran")
def _(report):
    """The console of a connected test task that failed named the task and
    none of its tests, and its first line was a skipped task whose name
    holds `Errors`: that line became the cause in `collect`'s error, in
    `status` and in the run log, while the test that failed and what it threw
    were in the result file the task wrote. The file is read now."""
    with tempfile.TemporaryDirectory() as tmp:
        error, _ = _failed_gradle_round(Path(tmp))
    text, gist = str(error), error.gist
    assert gist.startswith("StartupBenchmark.startupWarm failed: "
                           "java.lang.IllegalStateException: Observed no renderthread"), gist
    assert "checkKotlinGradlePluginConfigurationErrors" not in text, text
    assert "reportReleaseComposeMappingErrors" not in text, text
    assert "1 of 3 failed" in text and f"TEST-{fixture.CONNECTED_DEVICE}.xml" in text, text
    assert "passed: StartupBenchmark.startupHot, StartupBenchmark.startupCold" in text, text


@logic("collect: a gradle round that failed keeps the traces its tests wrote beside "
       "the set, by the test that wrote them, and the set before where it was")
def _(report):
    """The task's own output directory, where the traces of the tests that
    passed were left, is emptied by its next run; nothing said they were
    there. They are copied into a folder that says the round failed, under
    the names the benchmark gave them, and listed by test."""
    from . import recording
    with tempfile.TemporaryDirectory() as tmp:
        error, out = _failed_gradle_round(Path(tmp))
        text = str(error)
        assert [p.name for p in out.glob("*.perfetto-trace")] == ["run_iter000.perfetto-trace"], \
            list(out.iterdir())
        folders = [d for d in out.iterdir() if d.is_dir()]
        assert len(folders) == 1 and folders[0].name.startswith("run-failed-"), folders
        kept = sorted(p.name for p in folders[0].glob("*.perfetto-trace"))
        assert len(kept) == 6 and kept[0].startswith("StartupBenchmark_startupCold_iter000_"), kept
        assert all(recording.kept(p, "scenario") == "run"
                   for p in folders[0].glob("*.perfetto-trace")), "each keeps its account"
        assert f"the 6 traces the round wrote are kept beside the set, in {folders[0]}/" in text, text
    assert "StartupBenchmark_startupWarm: 2, its test failed" in text, text
    assert "StartupBenchmark_startupCold: 2, its test passed" in text, text


@logic("collect: composable names in a set that stops nothing are switched on in the "
       "running app, and the app is not stopped for them")
def _(report):
    """`reset_policy: none` leaves the app on the screen the scenario scrolls,
    and the names force-stopped it to switch the SDK on for a cold start: the
    scroll ran on whatever screen the app opened on. A running app is
    switched on where it runs now; one that was not running is switched on
    for its next start and left stopped, as it was found."""
    from . import composenames

    def device(running: bool):
        asked: list[str] = []

        def run(args, stdin=None, timeout=120):
            text = " ".join(args[4:]) if list(args[3:4]) == ["shell"] else " ".join(args)
            asked.append(text)
            if text.startswith("pidof"):
                return "4100\n" if running else ""
            if text.startswith("am broadcast"):
                return 'Broadcast completed: result=1, data="{\\"exitCode\\":1}"\n'
            return ""
        return asked, run

    for running in (True, False):
        asked, run = device(running)
        with composenames.Names("com.example.app", "emulator-5554", run=run,
                                log=lambda m: None, stays=True):
            pass
        on = next(q for q in asked if q.startswith("am broadcast"))
        stopped = any("force-stop" in q for q in asked)
        if running:
            assert f"-a {composenames.ENABLE_NOW} " in on and "persistent" not in on, asked
            assert not stopped, asked
            assert not any(composenames.DISABLE in q for q in asked), asked
        else:
            assert f"-a {composenames.ENABLE} " in on and "persistent true" in on, asked
            assert stopped and composenames.DISABLE in asked[-1], asked
    asked, run = device(True)
    with composenames.Names("com.example.app", "emulator-5554", run=run, log=lambda m: None):
        pass
    assert not any(q.startswith("pidof") for q in asked) and any("force-stop" in q for q in asked), \
        f"a set that stops the app before each repeat is switched on for its cold starts: {asked}"


@logic("collect: the run log keeps the sentence a failure printed")
def _(report):
    """`exit: 2` and nothing else is a line nobody can read a cause off."""
    import time as _time
    with tempfile.TemporaryDirectory() as tmp, recorder.isolated():
        root = Path(tmp)
        recorder.at(root)
        recorder.failed("collection error: no device")
        # Put back as it was, and only if it was there. Set to "1"
        # unconditionally, it stayed set in the `doctor` process after this
        # check, and no doctor run — nor the `init` that runs the self-check
        # — reached the run log again.
        quiet = os.environ.pop("ECHOLOT_NO_RECORD", None)
        try:
            recorder.record(type("A", (), {"cmd": "collect", "config": None})(),
                            ["collect"], _time.time(), exit_code=2)
        finally:
            if quiet is not None:
                os.environ["ECHOLOT_NO_RECORD"] = quiet
        runs = recorder.read(root / recorder.LOG_FILE)
    assert runs and runs[0].get("error") == "collection error: no device", runs


@logic("run log: a line names the agent session that ran it, and never a path in its place")
def _(report):
    """Parallel sessions in one checkout write to one log at the same
    seconds; the id is what keeps `reflect` from reading one session's runs
    as another's (#543). It is written as the host gave it, an opaque token —
    and nothing that is not one, since a home directory has no place here."""
    import time as _time
    claude = {"CLAUDE_CODE_SESSION_ID": "0f1e2d3c-0000-4000-8000-000000000001"}
    assert recorder.session(claude) == (claude["CLAUDE_CODE_SESSION_ID"], "claude-code")
    assert recorder.session({"CODEX_THREAD_ID": "019a0000-aaaa"}) == ("019a0000-aaaa", "codex")
    assert recorder.session({"ECHOLOT_SESSION": "ci-42", **claude}) == ("ci-42", None), \
        "a session the caller named outranks the host's"
    for bad in ("/home/someone/work", "two words", "a/b", "x" * 200, ""):
        assert recorder.session({"CLAUDE_CODE_SESSION_ID": bad}) == (None, None), bad
    assert recorder.session({}) == (None, None)
    with tempfile.TemporaryDirectory() as tmp, recorder.isolated():
        root = Path(tmp)
        recorder.at(root)
        saved = {k: os.environ.pop(k, None) for k in ("ECHOLOT_NO_RECORD", "ECHOLOT_SESSION")}
        try:
            os.environ["ECHOLOT_SESSION"] = "doctor-check-1"
            recorder.record(type("A", (), {"cmd": "status", "config": None})(),
                            ["status"], _time.time(), exit_code=0)
        finally:
            for k, v in saved.items():
                os.environ.pop(k, None)
                if v is not None:
                    os.environ[k] = v
        runs = recorder.read(root / recorder.LOG_FILE)
    assert runs and runs[0].get("session") == "doctor-check-1" and "agent" not in runs[0], runs


@logic("status: a collect in flight, interrupted or failed is a line of its own")
def _(report):
    import time as _time
    from . import state as state_mod
    from .runner import PROGRESS_FILE, Progress
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        # One writer for the run, as `collect` has: each update carries the
        # state so far, and the file always holds the whole record.
        progress = Progress(root / PROGRESS_FILE)
        progress.update(scenario="cold", mode="launch", started=_time.time() - 30,
                        pid=os.getpid(), iterations=5, done=3)
        st = {"collect": state_mod.collect_state(root), "traces": {"newest": None}}
        line = state_mod.collect_line(st)
        assert line and "running: cold, 3/5 iterations" in line, line
        progress.update(finished=_time.time(), exit=2,
                        error="collection error: no device")
        st = {"collect": state_mod.collect_state(root), "traces": {"newest": None}}
        line = state_mod.collect_line(st)
        assert line and line.startswith("failed") and "no device" in line, line


@logic("collect: a scenario that overruns is an error, and it stops")
def _(report):
    """Two halves of one failure, and neither used to hold.

    `subprocess.TimeoutExpired` went straight past `collect`'s
    `except RunnerError` and out of the CLI as a traceback, which `reflect`
    then files under "a traceback is a bug in echolot".

    And killing a `shell=True` child kills `sh -c` and nothing it started. The
    scenario carried on into the next iteration, driving the app while the
    next trace was being recorded — the one failure mode a repeat cannot
    survive.
    """
    import time
    from . import runner

    with tempfile.TemporaryDirectory() as tmp:
        sentinel = Path(tmp) / "still-running"
        # A grandchild that outlives the shell, and says so if it does.
        started = time.monotonic()
        try:
            runner.run_command(
                f"(sleep 1; touch {shlex.quote(str(sentinel))}) & sleep 30",
                timeout=0.4,
                knob="runner.duration_ms")
        except runner.RunnerError as e:
            assert "still running after 0.4s" in str(e), e
            assert "runner.duration_ms" in str(e), e
        else:
            raise AssertionError("an overrunning scenario must be a RunnerError")
        assert time.monotonic() - started < 5, "the timeout did not stop it"
        time.sleep(1.4)
        assert not sentinel.exists(), (
            "the shell was killed and its scenario kept going — it would drive "
            "the app through the next iteration's recording")

    # A command that merely fails is the other error, and still says so.
    try:
        runner.run_command("echo boom >&2; exit 3", timeout=30)
    except runner.RunnerError as e:
        assert "returned 3" in str(e) and "boom" in str(e), e
    else:
        raise AssertionError("a non-zero scenario must be a RunnerError")


@logic("thresholds: --set is typed and refuses what does not exist")
def _(report):
    from .analyze import DETECTOR_DIR
    from .main import parse_set
    from .tp import load_detectors
    dets = load_detectors(DETECTOR_DIR)
    got = parse_set(["main_thread_block.min_slice_ms=16",
                     "binder_txn.name_glob=binder*",
                     "gc_pressure.max_total_ms=4.5"], dets)
    assert got == {"main_thread_block": {"min_slice_ms": 16},
                   "binder_txn": {"name_glob": "binder*"},
                   "gc_pressure": {"max_total_ms": 4.5}}, got
    for bad in ("nope.min_slice_ms=1", "main_thread_block.nope=1", "garbage"):
        try:
            parse_set([bad], dets)
        except ConfigError:
            continue
        raise AssertionError(f"--set accepted '{bad}'")


@check("thresholds: the report says where each detector's numbers came from")
def _(report):
    from .analyze import plan_detectors
    # every detector in the fixture run uses the shipped defaults
    assert all(d["params_source"] == "default" for d in report["detectors"]), \
        [(d["id"], d["params_source"]) for d in report["detectors"]]
    assert not any("defaults" in d for d in report["detectors"])

    # The rules, without a trace: which detectors, which overrides, from
    # where. Four analyze runs here once cost doctor four seconds.
    cfg = Config({**FIXTURE_CONFIG,
                  "detectors": {"main_thread_block": {"min_slice_ms": 40}}})
    plan = plan_detectors(cfg)
    # Naming one detector tunes that one. It does not switch off the rest —
    # see `Config.disabled_detectors` for what that used to cost.
    by_id = {d.id: (over, src) for d, over, src in plan}
    assert len(by_id) == _shipped(), sorted(by_id)
    assert by_id["main_thread_block"] == ({"min_slice_ms": 40}, "config"), by_id
    assert by_id["gc_pressure"] == ({}, "default"), by_id
    # --set on a detector the config says nothing about: marked cli
    plan = plan_detectors(cfg, cli_overrides={"gc_pressure": {"max_events": 1}})
    by_id = {d.id: (over, src) for d, over, src in plan}
    assert by_id["gc_pressure"] == ({"max_events": 1}, "cli"), by_id
    # --set on top of the config: cli wins, both are named
    plan = plan_detectors(cfg, cli_overrides={"main_thread_block": {"min_slice_ms": 5}})
    _, over, src = next((d, o, s) for d, o, s in plan if d.id == "main_thread_block")
    assert src == "config+cli" and over["min_slice_ms"] == 5, (over, src)
    # --defaults: every detector, shipped numbers, the config ignored
    plan = plan_detectors(cfg, use_defaults=True)
    assert len(plan) == _shipped(), plan
    assert all(src == "default" and not over for _, over, src in plan), plan


@logic("detectors: tuning some does not switch off the rest")
def _(report):
    """The config's `detectors:` section says thresholds, and only thresholds.

    It used to say *which detectors run* as well, and the two are different
    sentences. `calibrate` prints a ready section; a human pastes it and tidies
    the entries that came back with nothing but comments — and detectors leave
    the config that way, without anyone deciding.

    That happened. On a real project the section listed six, four sat out, and
    three reports in a row said so at the top while nobody acted on it. Being
    told is not the same as having chosen, so choosing is now something you
    write.
    """
    from .analyze import DETECTOR_DIR, plan_detectors
    from .tp import load_detectors

    shipped = _shipped()

    # Six tuned, nothing turned off: everything still runs.
    six = Config({**FIXTURE_CONFIG, "detectors": {
        "binder_txn": {"min_txn_ms": 14.4},
        "gc_pressure": {"max_events": 8},
        "main_thread_block": {"min_slice_ms": 83.3},
        "monitor_contention": {},
        "runnable_starvation": {"min_runnable_ms": 80},
        "uninstrumented_cpu": {"min_running_ms": 71.1},
    }})
    by_id = {d.id: (over, src) for d, over, src in plan_detectors(six)}
    assert len(by_id) == shipped, (
        f"a config tuning 6 detectors ran {len(by_id)} of {shipped} — the "
        f"section is a set of thresholds, not an allowlist")
    assert by_id["main_thread_block"] == ({"min_slice_ms": 83.3}, "config"), by_id
    assert by_id["frame_jank"] == ({}, "default"), by_id
    assert not six.disabled_detectors, six.disabled_detectors

    # `false` is how you turn one off, and it is not a threshold.
    off = Config({**FIXTURE_CONFIG, "detectors": {
        "frame_jank": False,
        "main_thread_block": {"min_slice_ms": 40},
    }})
    assert off.disabled_detectors == {"frame_jank"}, off.disabled_detectors
    assert "frame_jank" not in off.detector_overrides, off.detector_overrides
    ran = {d.id for d, _, _ in plan_detectors(off)}
    assert "frame_jank" not in ran, "a detector written off still ran"
    assert len(ran) == shipped - 1, sorted(ran)

    # Asking for it by name outranks the config saying no.
    ran = {d.id for d, _, _ in
           plan_detectors(off, cli_overrides={"frame_jank": {"min_frames": 1}})}
    assert "frame_jank" in ran, "--set could not bring back a disabled detector"

    # `--defaults` ignores the whole section, the `false` included.
    ran = {d.id for d, _, _ in plan_detectors(off, use_defaults=True)}
    assert len(ran) == shipped and "frame_jank" in ran, sorted(ran)

    # Everything off is a config error rather than an empty report.
    everything = Config({**FIXTURE_CONFIG, "detectors": {
        d.id: False for d in load_detectors(DETECTOR_DIR)}})
    try:
        plan_detectors(everything)
    except ConfigError as e:
        assert "turned off" in str(e), str(e)
    else:
        raise AssertionError("a config with every detector off produced a plan")


@logic("detectors: the report names what was turned off, as a decision")
def _(report):
    """`absent_ids` used to mean "the config did not mention these".

    That warning was written for the silent-allowlist failure and printed
    faithfully through all of it. Now the only way into that list is to have
    written `false`, so the line says a decision rather than an oversight —
    and on a config that turns nothing off, there is no line at all.
    """
    from .analyze import DETECTOR_DIR, plan_detectors
    from .report import to_markdown
    from .tp import load_detectors

    def rendered(cfg):
        plan = plan_detectors(cfg)
        planned = {d.id for d, _, _ in plan}
        absent = sorted(d.id for d in load_detectors(DETECTOR_DIR)
                        if d.id not in planned)
        return to_markdown({
            "window": {"duration_ms": 10.0}, "trace": "t", "detectors": [],
            "summary": {"detectors_run": len(plan), "detectors_fired": 0,
                        "fired_ids": [], "absent_ids": absent},
        }), absent

    text, absent = rendered(Config({**FIXTURE_CONFIG, "detectors": {
        "main_thread_block": {"min_slice_ms": 40}}}))
    assert absent == [], f"tuning one detector reported {absent} as not run"
    assert "turned off" not in text and "did not run" not in text, text

    text, absent = rendered(Config({**FIXTURE_CONFIG,
                                    "detectors": {"frame_jank": False}}))
    assert absent == ["frame_jank"], absent
    assert "turned off in this config" in text, text
    assert "`frame_jank`" in text, text


@logic("thresholds: a value the parameter cannot mean is refused, not rendered")
def _(report):
    """The quiet one, which is why this is a check and not a comment.

    Thresholds go into the query body unquoted — `>= {{min_slice_ms}} *
    1000000` — so whatever the config holds lands in the arithmetic as itself.
    `16ms` is a SQL error, reported against the detector, which is at least
    visible. `16 OR 1=1` is valid SQL that means something else: the HAVING
    clause stops filtering, the detector reports the whole trace, and the run
    finishes green with a report nobody can trust.

    `@param` already says which kind each one is, by what its default is.
    Nothing was reading it.
    """
    from .analyze import plan_detectors

    for value in ("16 OR 1=1", "16ms", None, True, [16]):
        cfg = Config({**FIXTURE_CONFIG,
                      "detectors": {"main_thread_block": {"min_slice_ms": value}}})
        try:
            plan_detectors(cfg)
        except ConfigError as e:
            assert "min_slice_ms" in str(e) and "number" in str(e), str(e)
            assert "from the config" in str(e), \
                f"the message does not say where the value came from: {e}"
            continue
        raise AssertionError(f"a threshold of {value!r} was accepted")

    # And from the flag, named as the flag.
    cfg = Config({**FIXTURE_CONFIG, "detectors": {"main_thread_block": {}}})
    try:
        plan_detectors(cfg, cli_overrides={"main_thread_block": {"min_slice_ms": "x"}})
    except ConfigError as e:
        assert "from --set" in str(e), str(e)
    else:
        raise AssertionError("--set accepted a threshold that is not a number")

    # A mask is a string, and a number is not one of those either.
    cfg = Config({**FIXTURE_CONFIG,
                  "detectors": {"binder_txn": {"name_glob": 16}}})
    try:
        plan_detectors(cfg)
    except ConfigError as e:
        assert "string" in str(e), str(e)
    else:
        raise AssertionError("a mask of 16 was accepted")

    # What must keep working: `calibrate` derives 41.2 for a default of 16,
    # and refusing that would break the feature this guards.
    cfg = Config({**FIXTURE_CONFIG,
                  "detectors": {"main_thread_block": {"min_slice_ms": 41.2}}})
    over = next(o for d, o, _ in plan_detectors(cfg) if d.id == "main_thread_block")
    assert over == {"min_slice_ms": 41.2}, over


# --- frame_jank ------------------------------------------------------------
#
# The fixture plants 24 frames inside the window: 5 the app was 44 ms late for,
# 3 more of the same kind but only 2 ms late, 4 that SurfaceFlinger was late
# for, 10 healthy ones and 2 stuffed. Outside the window sits the worst frame
# in the trace, and in other processes sit eight more. `fixture.build(stuffed=
# True)` draws the app's frames of a list that runs a frame behind instead.

@check("frame_jank: found the app's late frames, at the right size")
def _(report):
    row = next(r for r in rows(report, "frame_jank")
               if r["location"] == "App Deadline Missed")
    assert row["count"] == 5, f"5 frames cleared the overrun floor: {row}"
    assert row["total_ms"] == 220.0, f"5 frames, 44 ms over each: {row}"
    assert row["max_ms"] == 44.0, f"the worst single overrun: {row}"


@check("frame_jank: the floor is applied per frame, before the grouping")
def _(report):
    # Three more frames of the same jank type missed by 2 ms. Filtering after
    # the GROUP BY would leave the row at 8 frames and add 6 ms of overrun to
    # a finding that is supposed to be about the 44 ms ones.
    row = next(r for r in rows(report, "frame_jank")
               if r["location"] == "App Deadline Missed")
    assert row["count"] == 5, f"the 2 ms frames must not swell the row: {row}"


@check("frame_jank: two bad frames are an anecdote, not a row")
def _(report):
    loc = locations(report, "frame_jank")
    assert "Buffer Stuffing" not in loc, \
        f"2 frames must not clear a floor of 3: {loc}"


@check("frame_jank: healthy frames count in the denominator and nowhere else")
def _(report):
    loc = locations(report, "frame_jank")
    assert "None" not in loc, f"'No Jank' is not a finding: {loc}"
    row = next(r for r in rows(report, "frame_jank")
               if r["location"] == "App Deadline Missed")
    # "5 of 24 frames" — the share is what makes the number mean anything.
    # Against a denominator of only the janky ones it would read 5 of 11.
    assert "5 of 24 frames" in row["detail"], row["detail"]


@check("frame_jank: the platform's verdict on whose deadline it was")
def _(report):
    by_loc = {r["location"]: r for r in rows(report, "frame_jank")}
    assert by_loc["App Deadline Missed"]["detail"].startswith("Self Jank"), \
        by_loc["App Deadline Missed"]["detail"]
    # The app finished on time and the compositor did not. Same table, same
    # window, and nobody should be sent into the app's code over it.
    other = by_loc["SurfaceFlinger CPU Deadline Missed"]
    assert other["detail"].startswith("Other Jank"), other["detail"]
    assert other["count"] == 4 and other["total_ms"] == 56.0, other


@check("frame_jank: frames queued behind the one before are latency, "
       "ranked after the late ones and outside their time")
def _(report):
    """A list that runs a frame behind (`fixture.STUFFED_FRAMES`): 12 of 25
    frames the platform tags Buffer Stuffing, 24 ms past their deadlines
    each, 288 ms in all, 29% of the window; 4 the app missed, 20 ms over
    each; 3 it missed while queued, 18 ms over each. On a real scroll the
    queued frames were 1263 of 1446 and 16 s past the deadline in 40 s: the
    first row, and a level that needed attention, above the 28 frames the
    app really missed.

    The late frames rank first, by what they cost. The queued ones keep
    their row and their count, and count nothing past a deadline, so no
    summed wait is there for a rank, a level or `compare` to read as late
    frames; their evidence says what they are and how far behind they were.
    The frames that missed while queued stay the app's late frames, and say
    that their overrun holds the wait. The plain reading leads with the
    app's late frames, all 7 of them as the window counts them, and is worth
    a look: 80 ms of the costliest kind is under the floor. On `main`'s
    query the queued row came first, at 288 ms.
    """
    from . import plain
    got = _recorded(stuffed=True)
    found = [(r["location"], r["count"], r["total_ms"], r["max_ms"], r["detail"])
             for r in rows(got, "frame_jank")]
    assert found == [
        ("App Deadline Missed", 4, 80.0, 20.0,
         "Self Jank · 4 of 25 frames · longest 36.0 ms"),
        ("App Deadline Missed, Buffer Stuffing", 3, 54.0, 18.0,
         "Self Jank · 3 of 25 frames · longest 34.0 ms"
         " · the overrun includes the wait in the queue"),
        ("Buffer Stuffing", 12, 0.0, 0.0,
         "latency, not jank · 12 of 25 frames queued behind the one before"
         " · up to 24.0 ms late"),
    ], found
    det = next(d for d in plain.annotate(got)["detectors"] if d["id"] == "frame_jank")
    assert det["attention"] == plain.WORTH_A_LOOK, det["attention"]
    said = det["plain"]["found"]
    assert got["window"]["frames"]["late"] == 7, got["window"]["frames"]
    assert said.startswith("7 of 25 frames came late because of the app. The 4 of the kind "
                           "that cost the most were 80 ms past their deadlines together"), said
    assert "12 of 25 frames waited in a queue" in said and "without a stutter" in said, said


@check("frame_jank: frames never shown are a row of their own after the late "
       "ones, with nothing past a deadline, and none of them is a late frame")
def _(report):
    """A scroll whose RenderThread skips draws (`fixture.DROPPED_FRAMES`): 6
    frames dropped for a later one, whose slices end where the replacement
    came, 30 ms past the deadline each, 180 ms; 1 more dropped that the
    platform also gave `App Deadline Missed`, which trace_processor tags
    Self Jank by; 2 dropped whose replacement came in time; and 4 the app
    was late for and showed, 20 ms over each. On a WebView article the
    dropped frames were the first row, 209 ms "past the deadline", and the
    plain reading said 21 frames came late where the window kept 13 (#1044).

    The frames never shown are one row by their present type, whatever
    their tag: the 7, nothing past a deadline, after the late frames, their
    evidence saying what they are and how late the replacement came. The
    window's late frames and the plain reading's are the 4 the app showed
    late, and the dropped ones a sentence of their own. On `main` the
    dropped row came first at 180 ms, the plain reading said "6 of 21
    frames came late" and needed attention, and the window kept 5 late.
    """
    from . import plain
    got = _recorded(dropped=True)
    found = [(r["location"], r["count"], r["total_ms"], r["max_ms"], r["detail"])
             for r in rows(got, "frame_jank")]
    assert found == [
        ("App Deadline Missed", 4, 80.0, 20.0,
         "Self Jank · 4 of 21 frames · longest 36.0 ms"),
        ("Dropped Frame", 7, 0.0, 0.0,
         "never shown · 7 of 21 frames dropped for a later one"
         " · replaced up to 30.0 ms after the deadline"),
    ], found
    assert got["window"]["frames"] == {"count": 21, "late": 4}, got["window"]["frames"]
    det = next(d for d in plain.annotate(got)["detectors"] if d["id"] == "frame_jank")
    assert det["attention"] == plain.WORTH_A_LOOK, det["attention"]
    said = det["plain"]["found"]
    assert said.startswith("4 of 21 frames came late because of the app: 80 ms past "
                           "their deadlines together, 20 ms at worst."), said
    assert said.endswith(" 7 of 21 frames were never shown. Each was dropped for a later "
                         "one: whatever moved on the screen skipped a step there. Whose "
                         "that was, the platform does not say."), said


@check("frame_jank: the window keeps how many of its frames the app made late")
def _(report):
    """The frames whose rows the platform tags `Self Jank`, by the
    detector's own floors: the 5 the app was 44 ms late for, not the 3 of
    the same kind 2 ms late, nor the system's 4, nor the 2 queued ones. Per
    recording, beside the frames they are a share of, so `compare --plain`
    can judge a frame-paced scenario by each run's share (#586)."""
    assert report["window"]["frames"] == {"count": 24, "late": 5}, report["window"]["frames"]


# What the report says of the surface `fixture.build(surface=…)` plants.
_UNJUDGED_SAID = (
    f"> ⚠️ `frame_jank` judged the 24 frames the frame timeline holds of the app. The "
    f"app also presented 60 frames on `{fixture.SURFACE}` with `QueuePresentKHR` on "
    f"`Thread-7`, and the timeline holds none of those: whether that surface moved "
    f"smoothly is not in `frame_jank`'s rows, silent or not.")


@check("frame_jank: frames a thread of the app presents on a surface the timeline "
       "does not hold are counted and said, by surface, thread and call")
def _(report):
    """A map drawn by Vulkan into a `SurfaceView` from a native thread: 1000
    presents in a pan-and-zoom, none of them in the frame timeline, which
    held the 321 frames of the app's window; the report said "Hardly any
    frame came late" of a map `frame_jank` never saw (#1011). Here 60 such
    presents in the window and 3 after it, the RenderThread's 5 frames of the
    window beside them, and the timeline's 24: the surface is listed with
    the 60 of the window, its thread and its call, and said in the full
    report, the overview, the window, `frame_jank`'s own view and its plain
    reading. The window's own queue is not a surface the timeline misses,
    and a surface whose frames the timeline holds (40 of 60) is not listed
    at all, nor is anything in the fixture without one.
    """
    from . import plain
    from . import render as render_mod
    from . import report as report_mod
    got = _recorded(surface="unjudged")
    frames = got["window"]["frames"]
    assert frames == {"count": 24, "late": 5, "unjudged": [
        {"surface": fixture.SURFACE, "thread": "Thread-7", "call": "QueuePresentKHR",
         "presents": 60, "judged": 0}]}, frames
    assert _UNJUDGED_SAID in report_mod.to_markdown(got), "in the full report"
    for view in (render_mod.overview(got), render_mod.window_view(got),
                 render_mod.detector_view(got, "frame_jank")):
        assert _UNJUDGED_SAID in view, view[:1500]
    det = next(d for d in plain.annotate(got)["detectors"] if d["id"] == "frame_jank")
    assert det["plain"]["also"] == (
        f"This checked the 24 frames of the app's windows. The app drew 60 more on a "
        f"surface of its own (`{fixture.SURFACE}`), and none of those were checked, so "
        f"this says nothing about whether it moved smoothly."), det["plain"]
    held = _recorded(surface="judged")["window"]["frames"]
    assert held == {"count": 64, "late": 5}, held
    assert "unjudged" not in report["window"]["frames"], report["window"]["frames"]
    assert not any("judged the" in line for line in report_mod.to_markdown(report).splitlines())


@check("frame_jank: over repeats a surface the timeline does not hold keeps each run's "
       "presents, and a fine check still says what it did not see")
def _(report):
    """Merged, the presents are the median with each repeat's in `values`,
    none in a repeat that did not list the surface, and the sentence says in
    how many repeats it was there. When `frame_jank` found nothing, the page
    and `report --plain` say its clean sentence with what it did not see,
    rather than calling the frames fine and stopping there (#1011).
    """
    import copy

    from . import plain
    from . import render as render_mod
    from . import report as report_mod
    from .pages import report_page
    one = _recorded(surface="unjudged")
    runs = [copy.deepcopy(one) for _ in range(3)]
    del runs[2]["window"]["frames"]["unjudged"]
    merged = report_mod.aggregate(runs)
    listed = merged["window"]["frames"]["unjudged"]
    assert listed == [{"surface": fixture.SURFACE, "thread": "Thread-7",
                       "call": "QueuePresentKHR", "presents": 60, "values": [60, 60, 0],
                       "judged": 0, "runs": "2/3"}], listed
    said = render_mod.overview(merged)
    assert (f"60 frames on `{fixture.SURFACE}` with `QueuePresentKHR` on `Thread-7`, "
            f"in 2 of 3 repeats, and the timeline holds none of those") in said, said[:1500]
    quiet = copy.deepcopy(one)
    jank = next(d for d in quiet["detectors"] if d["id"] == "frame_jank")
    jank["rows"] = []
    plain.annotate(quiet)
    assert jank["attention"] == plain.FINE, jank["attention"]
    shown = next(c for c in report_page._checks(quiet) if c["id"] == "frame_jank")["said"]
    assert shown == f"{jank['plain']['clean']} {jank['plain']['also']}", shown
    lines = plain.render(quiet, width=100)
    assert " ok Frames that came late" in lines and "Hardly any frame came late. This " \
        "checked the 24 frames" in lines.replace("\n    ", " "), lines


@check("frame_jank: a window with none of the app's frames in the frame timeline says "
       "the app drew none, and one with frames says hardly any came late")
def _(report):
    """A recording with a frame timeline is a check that looked, whether the
    app drew in the window or not. With none of its frames there and no
    surface the timeline does not hold, `frame_jank` is silent, and its plain
    reading said "Hardly any frame came late." of frames that do not exist
    (#1212). Here the timeline holds the other process's frames and none of
    the app's: the plain reading, the page, `report --plain` and every view
    of the report say that the app drew no frames in the window. The fixture
    with its frames keeps the sentence it had.
    """
    import copy

    from . import plain
    from . import render as render_mod
    from . import report as report_mod
    from .pages import report_page
    got = _recorded(own_frames=False)
    assert got["window"]["frames"] == {"count": 0, "late": 0}, got["window"]["frames"]
    det = next(d for d in plain.annotate(got)["detectors"] if d["id"] == "frame_jank")
    assert det["attention"] == plain.FINE and not det["rows"], det
    assert det["plain"]["clean"] == plain.NONE_DRAWN, det["plain"]
    shown = next(c for c in report_page._checks(got) if c["id"] == "frame_jank")["said"]
    assert shown == plain.NONE_DRAWN, shown
    assert plain.NONE_DRAWN in plain.render(got, width=100).replace("\n    ", " ")
    said = f"`frame_jank`: {plain.NONE_DRAWN}"
    for view in (report_mod.to_markdown(got), render_mod.overview(got),
                 render_mod.window_view(got), render_mod.detector_view(got, "frame_jank")):
        assert said in view, view[:1500]
    drew = copy.deepcopy(report)
    for d in drew["detectors"]:
        d.pop("plain", None)
    det = next(d for d in plain.annotate(drew)["detectors"] if d["id"] == "frame_jank")
    assert det["plain"]["clean"] == "Hardly any frame came late.", det["plain"]
    assert said not in report_mod.to_markdown(drew)


def _drag(variant: dict) -> dict:
    """The fixture recorded three times the way `variant` says, with no end
    anchor: a drag recorded for a fixed time, whose window runs to the end
    of the recording."""
    import copy

    from . import report as report_mod
    cfg = Config({**FIXTURE_CONFIG, "scenario": {"name": "drag", "start": {"name": "AppStart"}}})
    with tempfile.TemporaryDirectory() as tmp:
        # Named by the build: two builds of one fixture have one pid and one
        # window, and under one name `compare` reads them as the same
        # recordings, whose checks it does not compare (#713).
        trace = Path(tmp) / f"drag-{'-'.join(sorted(variant)) or 'janky'}.perfetto-trace"
        trace.write_bytes(fixture.build(**variant))
        one = _analyze(trace, cfg)
    return report_mod.aggregate([copy.deepcopy(one) for _ in range(3)])


@check("compare --plain judges a window that runs to the end of the recording "
       "by the frames the app made late")
def _(report):
    """A drag recorded for a fixed time takes as long whatever the app does:
    five pairs of sets of one, a build that janked against the build before
    and the fix after, all read "No clear change", the window 8.6 ms apart
    at most, while the app's own late frames went from 3% to 21% and back to
    10%. Here the build that keeps up (`fixture.SMOOTH_FRAMES`, 3 of 60
    frames late) against the one that janks (6 of 25 in a window open to the
    end of the recording), 1.3 s each: worse by the share of late frames,
    and the fix the other way round better. On `main` both read no change."""
    from . import compare as compare_mod
    from . import moves
    smooth, janky = _drag({"smooth": True}), _drag({})
    for before, after, movement, shares in ((smooth, janky, moves.WORSE, "5% of its frames late before and 24%"),
                                            (janky, smooth, moves.BETTER, "24% of its frames late before and 5%")):
        cmp = compare_mod.build(before, after, before_path="a.json", after_path="b.json")
        v = moves.read(before, after, cmp)["verdict"]
        assert (v["movement"], v["by"]) == (movement, "frames"), v
        assert shares in v["text"] and "its length is the recording's" in v["text"], v["text"]


def _set_of(tag: str, runs: int) -> dict:
    """A merged report of `runs` repeats with no rows, its traces named by
    `tag`: two sides under one set of names are the same recordings to
    `compare`, which then compares nothing (#713)."""
    side = _side_with({})
    side.update(runs=runs, traces=[f"{tag}{i}.perfetto-trace" for i in range(runs)])
    return side


@logic("compare --plain says beside a share of late frames the counts of the run it is the share of")
def _(report):
    """Late 4, 3, 4, 3, 3 of 16, 15, 15, 16, 16 frames: each run's share is
    25, 20, 26.7, 18.8 and 18.8%, and their median, which the verdict
    reads, is 20%, the 3 of 15 of the second run. The sentence put beside
    it the median late frames and the median frames drawn, 3 of 16, two
    other runs and 19%: "20% … 3 of 16 frames a launch", and the same 3 of
    16 read 18% in another pair (#846). The counts are the middle run's
    now; with an even number of runs, the two the median lies halfway
    between."""
    from . import compare as compare_mod
    from . import moves
    from . import report as report_mod

    def drag(tag: str, frames: tuple, late: tuple) -> dict:
        side = _set_of(tag, len(frames))
        side["window"].update({"start_anchor": None, "end_anchor": None, "duration_ms": 14900.0,
                               "frames": report_mod._merge_frames(
                                   [{"window": {"frames": {"count": n, "late": k}}}
                                    for n, k in zip(frames, late, strict=True)])})
        return side
    five = drag("a", (16, 15, 15, 16, 16), (4, 3, 4, 3, 3))
    for after, said in ((drag("b", (16, 15, 15, 16, 17), (3, 4, 3, 3, 3)),
                         "The app made 20% of its frames late before and 19% after: 3 of 15 frames in the "
                         "middle run, then 3 of 16."),
                        (drag("c", (16, 15, 15, 16), (3, 4, 3, 4)),
                         "The app made 20% of its frames late before and 22% after: 3 of 15 frames in the "
                         "middle run, then 3 of 15 and 4 of 16 in the two middle runs.")):
        cmp = compare_mod.build(five, after, before_path="a.json", after_path="b.json")
        v = moves.read(five, after, cmp)["verdict"]
        assert v["by"] == "frames" and v["text"].startswith(said), v["text"]


@check("frame_jank: the worst frame in the trace is outside the window")
def _(report):
    # 200 ms, 184 over, at ts 1200 — after Screen.firstFrame ends the window.
    # It would be the top row of the report if the clip were missing.
    for row in rows(report, "frame_jank"):
        assert row["max_ms"] < 184.0, f"a frame outside the window leaked: {row}"
        assert "of 25 frames" not in row["detail"], \
            f"it must not reach the denominator either: {row}"


@check("frame_jank: other processes and display frames stay out")
def _(report):
    # com.other.app janks four times inside our window, 74 ms over each, and
    # surfaceflinger's own display frames sit in the same table with no
    # surface token. Neither is ours.
    for row in rows(report, "frame_jank"):
        assert row["max_ms"] != 74.0, f"a foreign process leaked in: {row}"
        assert row["max_ms"] != 54.0, f"a display frame leaked in: {row}"
    row = next(r for r in rows(report, "frame_jank")
               if r["location"] == "SurfaceFlinger CPU Deadline Missed")
    assert row["count"] == 4, f"ours are the four surface frames: {row}"


@check("frame_jank: frames never reach the slice-based detectors")
def _(report):
    # The frame timeline lands in the `slice` table too, named by the frame
    # token — but on its own track types rather than a thread track, so _slice
    # cannot see it. If that ever changes, main_thread_block starts reporting
    # rows called "1", "2", "3".
    #
    # Only main_thread_block can show it this way: binder_txn,
    # monitor_contention and uninstrumented_cpu put the thread's name in
    # `location`, and gc_pressure's masks match no string of digits.
    for row in rows(report, "main_thread_block"):
        assert not str(row["location"]).isdigit(), \
            f"a frame token surfaced in main_thread_block: {row}"


@check("frame_jank: a trace without a frame timeline is silence, not an error")
def _(report):
    # Android 11 and below, and anything recorded without the frametimeline
    # data source, have no frame timeline. The two tables still exist in
    # trace_processor and are simply empty — but "still exist" is an
    # assumption, and if it ever stops holding, every such trace comes back
    # with an error in detectors[].error instead of a clean silent detector.
    plain = _recorded(frames=False)
    det = next(d for d in plain["detectors"] if d["id"] == "frame_jank")
    assert det["error"] is None, f"empty tables must not be an error: {det['error']}"
    assert det["rows"] == [], det["rows"]
    # And the rest of the report is exactly what it was before frames existed.
    assert plain["summary"]["detectors_fired"] \
        == _shipped() - 1 - len(SILENT_ON_FIXTURE) - len(_debugging_only()), plain["summary"]


# --- a detector says when the trace did not hold what it reads (#441) -------
#
# One case per source (`needs.SOURCES`): the fixture recorded without it, and
# the detectors that read it come back not checked, with a reason that names
# what is missing — and no other detector does. A silent detector and one
# that could not look are different answers, and a list that marks every
# silent check fine would tick the ones that never looked.

def _recorded(**variant) -> dict:
    """The fixture recorded the way `variant` says (`fixture.build`), analysed
    once a process for each binary and variant: several checks read the same
    one (#491). A copy, since checks write to what they are given."""
    import copy
    return copy.deepcopy(_variant(_binary, tuple(sorted(variant.items()))))


@functools.cache
def _variant(binary: str | None, variant: tuple) -> dict:
    from .analyze import analyze_trace
    with tempfile.TemporaryDirectory() as tmp:
        trace = Path(tmp) / "variant.perfetto-trace"
        trace.write_bytes(fixture.build(**dict(variant)))
        return analyze_trace(trace, Config(FIXTURE_CONFIG), binary)


def _categories_without(name: str) -> tuple[str, ...]:
    return tuple(c for c in fixture.RECORDED_CATEGORIES if c != name)


def _not_checked(rep: dict, ids: set[str], said: str) -> None:
    """`ids` could not look, for a reason that says `said`, and nothing else could."""
    got = {d["id"]: d["reason"] for d in rep["detectors"] if d["checked"] is False}
    assert set(got) == ids, (sorted(got), sorted(ids))
    for detector, why in got.items():
        assert said in why, (detector, why)


@check("needs: on the fixture every detector looked, and none has a reason")
def _(report):
    for d in report["detectors"]:
        assert d["checked"] is True, (d["id"], d["checked"], d.get("reason"))
        assert "reason" not in d, d


@check("needs: a recording without the platform's state could not look at the disk")
def _(report):
    _not_checked(_recorded(environment=False),
                 {"io_wait", "main_thread_kernel_waits"}, "phone's own state")


@check("needs: a trace without a frame timeline could not look at frames")
def _(report):
    _not_checked(_recorded(frames=False), {"frame_jank"}, "no frame timeline")


@check("needs: a recording without composable names could not look at composables")
def _(report):
    plain = _recorded(composables=False)
    _not_checked(plain, {"composables"}, "does not carry the names of composables")
    assert plain["environment"]["compose_names"] is None, plain["environment"]
    # A recording that asked for them, from an app that wrote none, says that
    # instead: the cause is not the recording's.
    asked = _recorded(composables=False, names=True)
    _not_checked(asked, {"composables"}, "asked for the names of composables")


@check("needs: an app that composed nothing is told the composables check does not apply")
def _(report):
    """A build with no Compose writes no composable names however it is
    recorded, and "switch them on when recording" sent a person to record
    again for the other sentence (#1309). The Compose runtime's own sections
    tell it apart: a Compose app writes `Compose:recompose` with the names
    off. Not checked all the same, as `app_init` on a warm start is, and
    said in report.md's line for a window that holds nothing to read, not
    under the warning that asks for another recording."""
    from . import report as report_mod
    views = _recorded(compose=False)
    _not_checked(views, {"composables"}, "the check does not apply")
    md = report_mod.to_markdown(views)
    assert "could not run" not in md, md
    said = next(ln for ln in md.splitlines() if "did not look" in ln)
    assert "`composables` — Nothing in the app was composed" in said, said
    # Asking for the names changes nothing: there are none to ask for.
    _not_checked(_recorded(compose=False, names=True), {"composables"},
                 "the check does not apply")
    # A Compose app with the names off is still told to switch them on: its
    # runtime wrote `Recomposer:recompose` and `AndroidOwner:onMeasure`.
    _not_checked(_recorded(composables=False), {"composables"},
                 "have to be switched on when recording")
    # A recording that did not ask for the app's own sections cannot tell
    # an app with no Compose from one whose sections nobody asked for.
    _not_checked(_recorded(compose=False, app_sections=False), {"composables"},
                 "have to be switched on when recording")


@check("needs: a recording that did not ask for the activity manager could not look at freezes")
def _(report):
    _not_checked(_recorded(categories=_categories_without("am")),
                 {"anr", "app_init"}, "activity records")


@check("needs: a recording that did not ask for the runtime's records could not look at the collector")
def _(report):
    _not_checked(_recorded(categories=_categories_without("dalvik")),
                 {"gc_pressure", "monitor_contention"}, "runtime's records")


@check("needs: a recording that did not ask for binder could not look at calls between processes")
def _(report):
    _not_checked(_recorded(categories=_categories_without("binder_driver")),
                 {"binder_txn"}, "calls between processes")


@check("needs: report.md names what could not run, and does not call it silent")
def _(report):
    from . import report as report_mod
    assert "could not run" not in report_mod.to_markdown(report)
    md = report_mod.to_markdown(_recorded(environment=False))
    said = next(ln for ln in md.splitlines() if "could not run" in ln)
    assert "`io_wait`, `main_thread_kernel_waits`" in said, said
    silent = next(ln for ln in md.splitlines() if ln.startswith("**Silent:**"))
    assert "io_wait" not in silent and "kernel_waits" not in silent, silent
    assert "anr_risk" in silent, silent


@check("needs: a set is checked only when every repeat was")
def _(report):
    from . import report as report_mod
    bare = _recorded(environment=False)
    merged = report_mod.aggregate([report, bare, report])
    by_id = {d["id"]: d for d in merged["detectors"]}
    assert by_id["io_wait"]["checked"] is False, by_id["io_wait"]
    assert "1 of the 3 recordings" in by_id["io_wait"]["reason"], by_id["io_wait"]
    assert by_id["gc_pressure"]["checked"] is True, by_id["gc_pressure"]
    assert "reason" not in by_id["gc_pressure"], by_id["gc_pressure"]


@check("needs: compare does not call what one side could not look at gone")
def _(report):
    from . import compare as compare_mod
    bare = _recorded(environment=False)
    cmp = compare_mod.build(report, bare, before_path="a.json", after_path="b.json")
    # `io_wait` has rows on the full recording and none on the bare one. That
    # is not a row that went away.
    assert not [r for r in cmp["rows"]
                if r["detector"] in ("io_wait", "main_thread_kernel_waits")], cmp["rows"]
    assert cmp["summary"]["vanished"] == 0, cmp["summary"]
    not_compared = {c["id"]: c for c in cmp["summary"]["not_compared"]}
    assert set(not_compared) == {"io_wait", "main_thread_kernel_waits"}, not_compared
    assert not_compared["io_wait"]["before"] is None and not_compared["io_wait"]["after"], \
        not_compared["io_wait"]
    assert "not-checked-after" in {w["id"] for w in cmp["warnings"]}, cmp["warnings"]
    assert "io_wait" not in cmp["summary"]["silent_both"], cmp["summary"]


# --- which echolot, and how the recording was made (#507, #533) -------------

@check("the report says which echolot wrote it, and what each detector read the trace with")
def _(report):
    """`compare` took a detector reworked between two versions for a change in
    the app: 0.7.0 and 0.17.0 on the very same traces gave rows that held.
    Each report now names its echolot, and each detector the code it read the
    trace with, so a difference in either can be said."""
    from . import __version__
    from .analyze import DETECTOR_DIR
    from .tp import load_detectors
    got = report["toolchain"].get("echolot")
    assert got == __version__, (got, __version__)
    shipped = {d.id: d.sha for d in load_detectors(DETECTOR_DIR)}
    for d in report["detectors"]:
        assert d.get("sha") == shipped[d["id"]], (d["id"], d.get("sha"), shipped[d["id"]])
        assert len(d["sha"]) == 12 and int(d["sha"], 16) >= 0, d["sha"]


@check("the report says what its recording asked the device for, from the trace's own config")
def _(report):
    """The data sources, atrace categories and ftrace events, as the trace's
    own config lists them. The fixture was not recorded by `collect`, so how
    its repeats were driven is unknown, never a guess."""
    rec = report["recording"]
    assert rec["data_sources"] == sorted(["linux.ftrace", "linux.process_stats",
                                          "android.surfaceflinger.frametimeline",
                                          "linux.system_info"]), rec
    assert rec["atrace_categories"] == sorted(fixture.RECORDED_CATEGORIES), rec
    assert rec["ftrace_events"] == sorted([*fixture.SCHED_EVENTS, *fixture.STATE_EVENTS]), rec
    assert rec["runner"] is None and rec["app_at_stop"] is None, rec


def _side_with(detectors: dict[str, list[float]], *, echolot: str | None = "1.0.0",
               shas: dict[str, str] | None = None, **extra) -> dict:
    """A merged report of four repeats, one row per detector with these values."""
    dets = []
    for det_id, values in detectors.items():
        mid = sorted(values)[len(values) // 2]
        dets.append({"id": det_id, "title": det_id, "why": "", "params": {},
                     "params_source": "default", "error": None,
                     **({"sha": (shas or {}).get(det_id, "a" * 12)} if echolot else {}),
                     "rows": [{"location": f"{det_id} row", "runs": "4/4", "count": 1,
                               "self_ms": mid, "spread": {"self_ms": {
                                   "min": min(values), "max": max(values),
                                   "values": values}}}]})
    return {"schema": 1, "runs": 4,
            "traces": [f"run{i}.perfetto-trace" for i in range(4)],
            "toolchain": {"echolot": echolot} if echolot else {},
            "window": {"process": "com.example.app", "duration_ms": 1000.0},
            "config": {"sha": "aaaa"}, "environment": {},
            "summary": {"fired_ids": list(detectors)}, "detectors": dets, **extra}


SLOWER = [100.0, 102.0, 98.0, 101.0], [200.0, 204.0, 196.0, 202.0]


@logic("compare --plain calls no move across a changed window anchor, and names the anchor")
def _(report):
    """The same recordings analysed with the end anchor on
    `Choreographer#doFrame*` and then on `traversal`: 151 ms and 357 ms, and
    the verdict said "Slower by 0.2 s … 137% more" with `movement: worse`,
    the anchor named only in the technical comparison (#1443). It is not
    compared now, under a headline that names the anchor, and the pair stays
    comparable row by row (#534). Two equivalent anchors 0.5 ms apart keep
    their verdict."""
    from . import compare as compare_mod
    from . import moves

    def side(tag: str, end: str, sha: str, values: list[float]) -> dict:
        out = _set_of(tag, len(values))
        out["window"].update(duration_ms=sorted(values)[len(values) // 2], values=values,
                             start_anchor={"glob": "bindApplication", "matches": 1},
                             end_anchor={"glob": end, "matches": 1})
        out["config"] = {"sha": sha}
        return out
    before = side("a", "Choreographer#doFrame*", "aaaa", [149.0, 150.0, 151.0, 152.0])
    after = side("b", "traversal", "bbbb", [355.0, 356.0, 357.0, 358.0])
    cmp = compare_mod.build(before, after, before_path="a.json", after_path="b.json")
    v = moves.read(before, after, cmp)["verdict"]
    assert (v["movement"], v["headline"]) == (
        moves.NOT_COMPARED, "The window changed: end anchor Choreographer#doFrame* → traversal"), v
    assert cmp["comparable"] is True, cmp["warnings"]
    near = side("b", "list_shown", "bbbb", [149.5, 150.5, 151.5, 152.5])
    same = side("b", "Choreographer#doFrame*", "bbbb", [149.5, 150.5, 151.5, 152.5])
    v, was = (moves.read(before, s, compare_mod.build(before, s, before_path="a.json", after_path="b.json"))
              ["verdict"] for s in (near, same))
    assert v == was and v["movement"] == moves.NO_CHANGE, (v, was)


@logic("compare --plain says the launch after in the form the note of its limit says it")
def _(report):
    """A launch of 2,118 ms before and 1,421 ms after against a limit of
    520 ms: the verdict said it "went from 2.1 s to 1.4 s", the note under it
    "takes 1.42 s. You allowed 0.52 s, so it takes 2.7 times as long", one
    median in two ways (#1482). Both times are said now in the note's form,
    and without a limit as before."""
    import re

    from . import compare as compare_mod
    from . import moves, plain

    def side(tag: str, values: list[float], budget: float | None) -> dict:
        out = _set_of(tag, len(values))
        out["window"].update(duration_ms=sorted(values)[len(values) // 2], values=values,
                             duration_ms_min=min(values), duration_ms_max=max(values))
        out["budget_ms"] = budget
        out["verdict"] = plain.verdict(out)
        return out
    for budget, said in ((520.0, ("2.12 s", "1.42 s")), (None, ("2.1 s", "1.4 s"))):
        before = side("a", [1968.0, 2118.0, 2166.0], budget)
        after = side("b", [1418.0, 1421.0, 1477.0], budget)
        got = moves.read(before, after, compare_mod.build(before, after, before_path="a.json", after_path="b.json"))
        went = re.search(r"went from (\S+ s) to (\S+ s)", got["verdict"]["text"])
        assert went and went.groups() == said, got["verdict"]["text"]
        if budget:
            note = next(n["text"] for n in got["notes"] if n["id"] == "budget")
            assert f"takes {said[1]}." in note and "2.7 times as long" in note, note


@logic("compare gives no verdict on a detector whose code differs between the sides")
def _(report):
    """The rows stay, since a wrong-looking table is more useful than none;
    the verdict that they hold does not, since the move may be the tool's.
    A side that does not say which echolot wrote it leaves every row
    without one: which of its detectors read like the other side's cannot
    be known."""
    from . import compare as compare_mod
    before = _side_with({"main_thread_block": SLOWER[0], "io_wait": SLOWER[0]})
    after = _side_with({"main_thread_block": SLOWER[1], "io_wait": SLOWER[1]},
                       echolot="1.1.0", shas={"main_thread_block": "b" * 12})
    cmp = compare_mod.build(before, after, before_path="a.json", after_path="b.json")
    holds = {r["detector"]: r["holds"] for r in cmp["rows"]}
    assert holds == {"main_thread_block": None, "io_wait": True}, holds
    said = {w["id"]: w["text"] for w in cmp["warnings"]}
    assert "1.0.0 before, 1.1.0 after" in said.get("version", ""), said
    assert "`main_thread_block`" in said.get("detector-changed", ""), said
    unstamped = _side_with({"main_thread_block": SLOWER[0], "io_wait": SLOWER[0]},
                           echolot=None)
    cmp = compare_mod.build(unstamped, after, before_path="a.json", after_path="b.json")
    assert [r["holds"] for r in cmp["rows"]] == [None, None], cmp["rows"]
    assert "does not say which echolot" in {w["id"]: w["text"] for w in cmp["warnings"]}.get(
        "version", ""), cmp["warnings"]


@check("calls: a detector whose count is calls says so, a set keeps each run's count, "
       "and compare judges it there alone")
def _(report):
    """`main_thread_block` counts its slices, calls of the code under them;
    `frame_jank` counts frames. Four repeats of the fixture against four with
    every count of the main thread's rows doubled: the set keeps each run's
    count where the entry says `calls`, `compare` says the calls doubled and
    the move holds, and no row of a count that is not calls is judged as
    calls."""
    import copy
    from . import compare as compare_mod
    from . import report as report_mod
    ran = {d["id"] for d in report["detectors"] if not d.get("error")}
    said = {d["id"] for d in report["detectors"] if d.get("calls")}
    want = compare_mod._shipped_calls() & ran
    assert said == want, sorted(said ^ want)

    def runs(times: int) -> dict:
        out = [copy.deepcopy(report) for _ in range(4)]
        for i, run in enumerate(out):
            # Other recordings on each side: the same ones read twice give no verdict.
            run["trace"] = f"side{times}-run{i}.perfetto-trace"
            for row in next(d for d in run["detectors"] if d["id"] == "main_thread_block")["rows"]:
                row["count"] *= times
        return report_mod.aggregate(out)
    before, after = runs(1), runs(2)
    for det in before["detectors"]:
        kept = [r for r in det["rows"] if "count" in (r.get("spread") or {})]
        if det.get("calls"):
            assert det["rows"] and len(kept) == len(det["rows"]), det["id"]
            assert all(r["spread"]["count"]["values"] == [r["count"]] * 4 for r in kept), det["id"]
        else:
            assert not kept, det["id"]
    cmp = compare_mod.build(before, after, before_path="a.json", after_path="b.json")
    block = [r for r in cmp["rows"] if r["detector"] == "main_thread_block" and r["change"] != "vanished"]
    assert block and all(r["calls"]["after"] == 2 * r["calls"]["before"] and r["calls"]["moved"]
                         and r["calls"]["holds"] for r in block if r["calls"]["before"] >= 1), block
    assert not [r["detector"] for r in cmp["rows"] if "calls" in r and r["detector"] not in want]


def _found_in(values: list[float | None]) -> dict:
    """A merged report of len(values) repeats of one row; None is a repeat
    the row was not found in."""
    from . import report as report_mod
    reps = []
    for v in values:
        found = [] if v is None else [{"location": "work", "count": 1, "self_ms": v,
                                       "total_ms": v, "max_ms": v, "detail": "main"}]
        reps.append({"schema": 1, "generated_at": "2026-08-19T10:00:00+00:00",
                     "trace": "t.perfetto-trace", "toolchain": {},
                     "window": {"process": "com.example.app", "duration_ms": 1000.0},
                     "environment": {},
                     "summary": {"detectors_run": 1, "fired_ids": ["d"] if found else []},
                     "detectors": [{"id": "d", "title": "d", "why": "", "params": {},
                                    "params_source": "default", "error": None,
                                    "rows": found}]})
    return report_mod.aggregate(reps)


@logic("compare marks a Δ counted with a run without the row as 0, where the sides "
       "found it in different shares of runs, and says so in the legend")
def _(report):
    """Before and After are the median of the runs that found a row, with the
    share beside them; Δ, where the shares differ, is the move of the median
    with a run that lacked the row as 0, so that a row in 1 of 5 runs and then
    in 5 of 5 is not steady. Side by side the two read as a sum that does not
    add up: `75.68 (3/5) | 187.11 (2/5) | -46.2` (#1127). The Δ says how it
    was counted, and the legend what that means; equal shares are read and
    printed as before."""
    from . import compare as compare_mod
    cmp = compare_mod.build(_found_in([46.2, 75.68, 330.0, None, None]),
                            _found_in([137.0, 237.22, None, None, None]),
                            before_path="a.json", after_path="b.json")
    page = compare_mod.to_markdown(cmp)
    line = next(ln for ln in page.splitlines() if ln.startswith("| work"))
    assert "75.68 ±254 (3/5) | 187.11 ±50 (2/5) | -46.2 *(missing runs as 0)* |" in line, line
    assert "A Δ marked (missing runs as 0): the two sides found the row in different " \
           "shares of runs" in page, page
    cmp = compare_mod.build(_found_in([100.0, 101.0, 99.0, None, None]),
                            _found_in([300.0, 302.0, 298.0, None, None]),
                            before_path="a.json", after_path="b.json")
    page = compare_mod.to_markdown(cmp)
    assert "| 100.0 ±1 (3/5) | 300.0 ±2 (3/5) | **+200.0 ×3.0** |" in page, page
    assert "missing runs as 0" not in page, page


PINNED_TP = {"source": "pinned", "trace_processor": "v59.1", "perfetto_package": "0.59.1",
             "binary": None}
MAIN_TP = {"source": "--tp-binary", "binary": "/opt/perfetto/main/trace_processor_shell",
           "trace_processor": "Perfetto v59.1-54c5635dc (54c5635dc31c9ad8d3c2e2aad1a3ea2bbc6b8a05)"}


def _read_by(before_tp: dict, after_tp: dict, **kw) -> tuple[dict, dict[str, str], dict]:
    """A slower pair whose sides name these trace_processors: its rows'
    verdicts, its notes by id, and the comparison."""
    from . import compare as compare_mod
    sides = []
    for values, tp in zip(SLOWER, (before_tp, after_tp), strict=True):
        side = _side_with({"main_thread_block": values, "io_wait": values}, **kw)
        side["toolchain"].update(tp)
        sides.append(side)
    cmp = compare_mod.build(*sides, before_path="a.json", after_path="b.json")
    return ({r["detector"]: r["holds"] for r in cmp["rows"]},
            {w["id"]: w["text"] for w in cmp["warnings"]}, cmp)


@logic("compare gives no verdict on two reports read by different builds of trace_processor")
def _(report):
    """trace_processor turns the trace into the rows, and the same five cold
    starts read by v59.1 and by a build of Perfetto's main gave the startup's
    `inflate` +20 ms in every run (#1035). `compare` read only which echolot
    wrote each side, and called such a pair two recordings of the app
    (#1037). Two builds now leave every row without a verdict and say which
    two; a pinned side against a binary somebody named counts as two."""
    holds, said, _ = _read_by(PINNED_TP, {**PINNED_TP, "trace_processor": "v60.0"})
    assert holds == {"main_thread_block": None, "io_wait": None}, holds
    assert "the pinned v59.1 before, the pinned v60.0 after" in said.get("trace-processor", ""), said
    holds, said, _ = _read_by(PINNED_TP, MAIN_TP)
    assert holds == {"main_thread_block": None, "io_wait": None}, holds
    text = said.get("trace-processor", "")
    assert "the pinned v59.1 before, `Perfetto v59.1-54c5635dc` from `--tp-binary` after" in text, text
    assert "Whether that binary is the pinned build cannot be told" in text, text
    # A pin bump comes with a release: the versions are said, and not that
    # the rows compare as they are because every detector's code is one.
    from . import moves
    from .compare import build
    before = _side_with({"main_thread_block": SLOWER[0]})
    after = _side_with({"main_thread_block": SLOWER[1]}, echolot="1.1.0")
    before["toolchain"].update(PINNED_TP)
    after["toolchain"].update({**PINNED_TP, "trace_processor": "v60.0"})
    cmp = build(before, after, before_path="a.json", after_path="b.json")
    said = {w["id"]: w["text"] for w in cmp["warnings"]}
    assert said.get("version") == "Written by different versions of echolot: 1.0.0 before, 1.1.0 after.", said
    assert "trace-processor" in said and [r["holds"] for r in cmp["rows"]] == [None], cmp
    # And the reading in a person's words says why no check is called.
    got = moves.read(before, after, cmp)
    assert [c["movement"] for c in got["checks"]] == [moves.NOT_COMPARED], got["checks"]
    assert got["checks"][0]["text"].startswith(
        "The two were read by different builds of trace_processor, so a move here may be the tool's."), got["checks"]
    unlike = next(n for n in got["notes"] if n["id"] == "unlike")
    assert "different builds of trace_processor read them" in unlike["text"], unlike
    assert unlike["warnings"] == ["version", "trace-processor"], unlike


@logic("compare keeps the verdicts of one build of trace_processor, and of a side that does not say")
def _(report):
    """One pin on both sides, or one version line from two binaries named two
    ways, is one build. A pinned side whose report does not name it is the
    pin of its perfetto package. A side that says nothing of it is unknown,
    said so, and no reason to take the verdicts: a report put together by
    hand is no sign that the build moved (#1037)."""
    both = {"main_thread_block": True, "io_wait": True}
    for before_tp, after_tp in ((PINNED_TP, PINNED_TP),
                                (MAIN_TP, {**MAIN_TP, "source": "toolchain.tp_binary",
                                           "binary": "/elsewhere/trace_processor_shell"}),
                                ({**PINNED_TP, "trace_processor": None},
                                 {**PINNED_TP, "trace_processor": None})):
        holds, said, _ = _read_by(before_tp, after_tp)
        assert holds == both, (before_tp, after_tp, holds)
        assert not {"trace-processor", "trace-processor-unknown"} & set(said), said
    holds, said, _ = _read_by({}, PINNED_TP)
    assert holds == both, holds
    assert "trace-processor" not in said, said
    assert "(not said before, the pinned v59.1 after)" in said.get("trace-processor-unknown", ""), said
    holds, said, _ = _read_by({}, {})
    assert holds == both and not {"trace-processor", "trace-processor-unknown"} & set(said), said


def _cold_starts(rows: dict[tuple[str, str], list[float]]) -> dict:
    """A merged report of four 5.5 s cold starts, with a row per
    (detector, location) and these values. `com.example.app` is the main
    thread's location: the last 15 characters of the process's name."""
    side = _side_with({})
    side["window"]["duration_ms"] = 5480.0
    by_det: dict[str, list[dict]] = {}
    for (det_id, location), values in rows.items():
        by_det.setdefault(det_id, []).append(
            {"location": location, "runs": f"{len(values)}/4", "count": 1,
             "self_ms": sorted(values)[len(values) // 2],
             "spread": {"self_ms": {"min": min(values), "max": max(values), "values": values}}})
    side["detectors"] = [{"id": d, "title": d, "why": "", "params": {}, "params_source": "default",
                          "error": None, "sha": "a" * 12, "rows": found} for d, found in by_det.items()]
    side["summary"] = {"fired_ids": list(by_det)}
    return side


@logic("compare lists the main thread's move that holds above a sum over a pool")
def _(report):
    """Faults injected into one app, 5 cold starts against 18: a 400 ms
    sleep on the main thread in an initializer moved `main_thread_block` by
    +419 ms, ninth, and over it sat `monitor_contention` on the coroutine
    workers, −3996 ms, holding — the workers contended less while the main
    thread was held — and pool rows that did not hold. The main thread's
    300 ms wait on a monitor was thirteenth, under the same pool row at
    −4286 ms (#595).

    Both causes lead now. A pool row whose move does not hold goes after the
    rest. A cause off the main thread keeps its place: a pool that burns the
    CPU, with a main-thread knock-on that holds but is under a twentieth of
    the window, is still first."""
    from . import compare as compare_mod

    def order(before: dict, after: dict) -> list[tuple[str, str]]:
        cmp = compare_mod.build(_cold_starts(before), _cold_starts(after),
                                before_path="a.json", after_path="b.json")
        return [(r["detector"], r["location"]) for r in cmp["rows"] if r["change"] != "steady"]

    pool = {("monitor_contention", "DefaultDispatch"): [8600.0, 8700.0, 8500.0, 8650.0],
            ("runnable_starvation", "DefaultDispatch"): [900.0, 1500.0, 600.0, 1300.0]}
    sleep = {("main_thread_block", "Initializer.create"): [40.0, 42.0, 38.0, 41.0], **pool}
    got = order(sleep, {("main_thread_block", "Initializer.create"): [460.0, 458.0, 462.0, 459.0],
                        ("monitor_contention", "DefaultDispatch"): [4600.0, 4650.0, 4700.0, 4620.0],
                        ("runnable_starvation", "DefaultDispatch"): [700.0, 400.0, 900.0, 600.0]})
    assert got == [("main_thread_block", "Initializer.create"), ("monitor_contention", "DefaultDispatch"),
                   ("runnable_starvation", "DefaultDispatch")], got
    wait = {("monitor_contention", "main"): [20.0, 22.0, 19.0, 21.0], **pool}
    got = order(wait, {("monitor_contention", "main"): [350.0, 348.0, 352.0, 349.0],
                       ("monitor_contention", "DefaultDispatch"): [4300.0, 4350.0, 4280.0, 4320.0],
                       ("runnable_starvation", "DefaultDispatch"): [700.0, 400.0, 900.0, 600.0]})
    assert got[:2] == [("monitor_contention", "main"), ("monitor_contention", "DefaultDispatch")], got
    burn = {("uninstrumented_cpu", "Thread-25"): [10.0, 12.0, 9.0, 11.0],
            ("runnable_starvation", "main"): [60.0, 62.0, 58.0, 61.0]}
    got = order(burn, {("uninstrumented_cpu", "Thread-25"): [850.0, 860.0, 840.0, 855.0],
                       ("runnable_starvation", "main"): [100.0, 102.0, 98.0, 101.0]})
    assert got == [("uninstrumented_cpu", "Thread-25"), ("runnable_starvation", "main")], got


@logic("compare holds a move whose range clears the floor, not zero, and says so")
def _(report):
    """Two hundred rows judged at once, and at 95% one in twenty that did
    not move lands on one side of zero by chance: three sets of fifteen cold
    starts of one build, each split seven against eight a hundred ways, held
    4.0 rows a split, 3.0 of them listed as moved (#506). Asked to clear the
    floor that listed it, a row held 0.5 times a split; one made twice as
    slow still held in 88 splits of a hundred, against 91.

    A row 15 ms slower on a 100 ms row, four runs a side, every run after
    above every run before: its range, +6 … +27, clears zero and not the
    10 ms floor, so it does not hold, and its cell says which floor and how
    many runs would settle it. A 400 ms sleep holds. The line under the
    header counts both."""
    from . import compare as compare_mod

    cmp = compare_mod.build(
        _cold_starts({("main_thread_block", "Row.load"): [98.0, 100.0, 100.0, 102.0],
                      ("main_thread_block", "Initializer.create"): [40.0, 42.0, 38.0, 41.0]}),
        _cold_starts({("main_thread_block", "Row.load"): [108.0, 115.0, 115.0, 125.0],
                      ("main_thread_block", "Initializer.create"): [460.0, 458.0, 462.0, 459.0]}),
        before_path="a.json", after_path="b.json")
    rows = {r["location"]: r for r in cmp["rows"]}
    near, sleep = rows["Row.load"], rows["Initializer.create"]
    assert near["change"] == "grew" and near["shift"]["low_ms"] == 6.0, near
    assert near["shift"]["floor_ms"] == 10.0 and near["holds"] is False, near
    assert compare_mod._holds(near) == "no, +6.0 … +27.0 · floor 10.0 · ~13 runs a side", near
    assert sleep["holds"] is True and sleep["shift"]["floor_ms"] == 5.0, sleep
    assert cmp["holds_against"] == "floor", cmp.get("holds_against")
    text = compare_mod.to_markdown(cmp)
    assert ("Holds asks each range to clear the floor, not zero: 1 of 2 row(s) with a "
            "verdict do, and 1 more that clear zero alone read no.") in text, text


@check("compare says when the two sides were recorded differently, and what reads it")
def _(report):
    """Another trace config: the side without a frame timeline names
    `frame_jank`, the detector that reads one. Another way of driving the
    repeats: a stop that found the app running against one that found it
    gone is said, with how many repeats each."""
    from . import compare as compare_mod
    bare = _recorded(frames=False)
    cmp = compare_mod.build(report, bare, before_path="a.json", after_path="b.json")
    text = {w["id"]: w["text"] for w in cmp["warnings"]}.get("recording", "")
    assert "only before `android.surfaceflinger.frametimeline`" in text, cmp["warnings"]
    assert "`frame_jank` read what one side recorded" in text, text

    def driven(*states: str) -> dict:
        from . import recording as recording_mod
        return recording_mod.merge([{**report["recording"], "runner": "launch",
                                     "reset_policy": "force-stop", "app_at_stop": s}
                                    for s in states])
    before = _side_with({"main_thread_block": SLOWER[0]},
                        recording=driven("stopped", *["running"] * 3))
    after = _side_with({"main_thread_block": SLOWER[1]},
                       recording=driven(*["stopped"] * 4))
    cmp = compare_mod.build(before, after, before_path="a.json", after_path="b.json")
    text = {w["id"]: w["text"] for w in cmp["warnings"]}.get("recording", "")
    assert "found the app still running in 3 of 4 repeats" in text, cmp["warnings"]
    assert "found the app already stopped in every repeat" in text, text
    assert "recording-mixed" not in {w["id"] for w in cmp["warnings"]}, cmp["warnings"]


@check("collect records the aidl category, and a side without it is another way of "
       "recording that names binder_txn")
def _(report):
    """`aidl` writes a slice around every AIDL call, in the app's own threads
    too, inside the scenario: on a phone's cold start about a hundred in the
    app and two thousand around it, against the one packet of
    `linux.system_info` before it (#1024). So, unlike that packet, a side
    recorded without it is said, and the detector whose `detail` it names
    the method in is named."""
    from . import compare as compare_mod
    from . import runner
    assert "aidl" in runner.DEFAULT_CATEGORIES, runner.DEFAULT_CATEGORIES
    assert set(fixture.RECORDED_CATEGORIES) == set(runner.DEFAULT_CATEGORIES)
    old = _recorded(categories=_categories_without("aidl"))
    cmp = compare_mod.build(old, report, before_path="a.json", after_path="b.json")
    text = {w["id"]: w["text"] for w in cmp["warnings"]}.get("recording", "")
    assert "atrace categories, only after `aidl`" in text, cmp["warnings"]
    assert "`binder_txn`, `main_thread_block` read what one side recorded" in text, text


def _set_to(scale: float | None, dont_keep: bool | None, runner: str = "launch") -> dict:
    """The fixture's block as four repeats of a round on a device whose
    animation scales are all `scale` and "Don't keep activities" `dont_keep`;
    None for both is a `collect` from before they were read."""
    from . import recording as recording_mod
    device = {} if scale is None and dont_keep is None else {
        "animation_scales": {"window": scale, "transition": scale, "animator": scale},
        "always_finish_activities": dont_keep}
    return recording_mod.merge([{"runner": runner, "reset_policy": "force-stop",
                                 "app_at_stop": "running", **device}] * 4)


@logic("compare says when the device's animation scales or \"Don't keep activities\" differ")
def _(report):
    """A list scroll on an SM-A515F with all three animation scales at 5 on
    one side and 1 on the other gave 5 to 17 rows that held and no warning
    (#612); "Don't keep activities" turns a return to a living process into a
    warm start (#616). Both are said, and the verdicts stand. A set from a
    `collect` before they were read cannot say them: that is said, and never
    taken for the same settings."""
    from . import compare as compare_mod

    def said(before: dict, after: dict) -> tuple[dict[str, str], dict[str, bool | None]]:
        cmp = compare_mod.build(
            _side_with({"main_thread_block": SLOWER[0]}, recording=before),
            _side_with({"main_thread_block": SLOWER[1]}, recording=after),
            before_path="a.json", after_path="b.json")
        return ({w["id"]: w["text"] for w in cmp["warnings"]},
                {r["detector"]: r["holds"] for r in cmp["rows"]})

    text, holds = said(_set_to(5.0, True), _set_to(1.0, False))
    assert ("the device's animation scales all three `5` before and all three `1` after"
            in text.get("recording", "")), text
    assert '"Don\'t keep activities" on before and off after' in text["recording"], text
    assert holds == {"main_thread_block": True}, holds
    text, _ = said(_set_to(1.0, False), _set_to(1.0, False))
    assert not {"recording", "recording-unknown"} & set(text), text
    text, _ = said(_set_to(None, None), _set_to(1.0, False))
    assert "recording" not in text, text
    assert "does not say the device's animation scales" in text.get("recording-unknown", ""), text
    text, _ = said(_set_to(None, None), _set_to(None, None))
    assert not {"recording", "recording-unknown"} & set(text), text


@check("the header says when animations were scaled or \"Don't keep activities\" was on")
def _(report):
    """Nothing for a phone as it comes, nor for a set nobody read the
    settings of; a line for scales that are not 1, and a warning for the
    option where the scenario returns to the app rather than starting it
    cold."""
    from . import report as report_mod
    plain = report_mod.to_markdown({**report, "recording": _set_to(1.0, False)})
    assert "Animation scales" not in plain and "Don't keep activities" not in plain, plain
    old = report_mod.to_markdown({**report, "recording": _set_to(None, None)})
    assert "Animation scales" not in old and "Don't keep activities" not in old, old
    rec = {**_set_to(5.0, True), "runner": "command", "reset_policy": "none"}
    head = report_mod.to_markdown({**report, "recording": rec})
    assert "Animation scales: all three `5`, where a phone comes with 1" in head, head[:3000]
    assert '> ⚠️ "Don\'t keep activities" was on' in head, head[:3000]
    cold = report_mod.to_markdown({**report, "recording": _set_to(1.0, True)})
    assert "A cold start creates its activity anyway" in cold, cold[:3000]
    assert '> ⚠️ "Don\'t keep activities"' not in cold, cold[:3000]


@logic("\"Don't keep activities\" is read from ActivityManager, not from the setting")
def _(report):
    """`settings put global always_finish_activities 0` changed the setting
    and not ActivityManager: `dumpsys activity` still said
    `mAlwaysFinishActivities=true`, and starts stayed warm. The dump prints
    that line only while the option is on, so a dump without it is off
    whatever the setting says. A scale never set animates at 1."""
    from . import recording as recording_mod
    head = "ACTIVITY MANAGER RUNNING PROCESSES (dumpsys activity processes)\n"
    stored = ("window_animation_scale=5.0\ntransition_animation_scale=null\n"
              "animator_duration_scale=0.5\nalways_finish_activities={}\n")
    got = recording_mod.parse_settings(stored.format(0) + head + "  mAlwaysFinishActivities=true\n")
    assert got == {"animation_scales": {"window": 5.0, "transition": 1.0, "animator": 0.5},
                   "always_finish_activities": True}, got
    got = recording_mod.parse_settings(stored.format(1) + head)
    assert got["always_finish_activities"] is False, got
    got = recording_mod.parse_settings("")
    assert got == {"animation_scales": None, "always_finish_activities": None}, got


@logic("compare says throttling on one side when the other has no thermal record")
def _(report):
    """Nothing is claimed about the side nobody measured; what the measured
    side says about itself is said. Neither side measured: nothing."""
    from . import compare as compare_mod
    hot = {"cpu": None, "memory": None, "thermal": {
        "max_celsius": 82.0, "hottest_zone": "BIG", "throttled": True,
        "throttle_device": "thermal-cpufreq-1", "throttled_runs": "4/4", "runs": "4/4"}}
    blind = {"cpu": None, "thermal": None, "memory": None,
             "missing": ["cpu", "thermal", "memory"]}
    before = _side_with({"main_thread_block": SLOWER[0]}, environment=blind)
    after = _side_with({"main_thread_block": SLOWER[1]}, environment=hot)
    cmp = compare_mod.build(before, after, before_path="a.json", after_path="b.json")
    text = " ".join(w["text"] for w in cmp["warnings"]
                    if w["id"] == "environment-thermal-one-side")
    assert "during the after round in every repeat" in text, cmp["warnings"]
    assert "cannot be ruled out there" in text, text
    cmp = compare_mod.build(before, {**after, "environment": blind},
                            before_path="a.json", after_path="b.json")
    assert not {"environment-thermal", "environment-thermal-one-side"} & {
        w["id"] for w in cmp["warnings"]}, cmp["warnings"]


@logic("compare: the same recordings on both sides are said, with no verdict")
def _(report):
    """The same trace names, the same pid and the same window to the
    hundredth: one set of recordings read twice, so whatever moved is the
    tool's or the config's."""
    from . import compare as compare_mod
    window = {"process": "com.example.app", "pid": 4242, "duration_ms": 1000.0,
              "duration_ms_min": 990.0, "duration_ms_max": 1010.0}
    before = _side_with({"main_thread_block": SLOWER[0]}, window=window)
    after = _side_with({"main_thread_block": SLOWER[1]}, window=window)
    cmp = compare_mod.build(before, after, before_path="a.json", after_path="b.json")
    assert "same-traces" in {w["id"] for w in cmp["warnings"]}, cmp["warnings"]
    assert [r["holds"] for r in cmp["rows"]] == [None], cmp["rows"]
    moved = {**window, "pid": 4343}
    cmp = compare_mod.build(before, {**after, "window": moved},
                            before_path="a.json", after_path="b.json")
    assert [r["holds"] for r in cmp["rows"]] == [True], cmp["rows"]


# --- the window opening inside a block --------------------------------------

def _anchored_at(anchor: str):
    """The fixture with the window pointed at one of the two late anchors.

    Both sit inside the 800..860 stretch the main thread spends asleep, and
    they differ only in whether a message was open at that moment. Everything
    else is the shipped behaviour: this is a config a project could
    legitimately have, not a special mode.
    """
    with tempfile.TemporaryDirectory() as tmp:
        trace = Path(tmp) / "late.perfetto-trace"
        trace.write_bytes(fixture.build())
        return _analyze(trace, Config({
            **FIXTURE_CONFIG,
            "scenario": {**FIXTURE_CONFIG["scenario"],
                         "start": {"name": anchor}},
        }))


@check("a window that opened mid-block says how much of it is outside")
def _(report):
    # A partial account looks exactly like a complete one, which is the whole
    # reason this exists. The main thread sleeps 800..860; anchored at 840,
    # 40 ms of that sleep is behind the window and 20 ms inside it, and the
    # report would otherwise show the 20 with nothing to say the 40 happened.
    got = _anchored_at("LateAnchor")["window"]["opened_inside"]
    assert got["state"] == "S", got
    assert (got["before_ms"], got["inside_ms"]) == (40.0, 20.0), got
    assert got["material"] is True, (
        f"more of the block fell outside the window than inside it: {got}")


@check("a main thread idle at the message queue is not a block")
def _(report):
    # Seven milliseconds later in the same sleep, and the opposite answer:
    # `Steady_heavy` has ended, nothing is open below the anchor, and the
    # looper had reached the queue. The state alone cannot tell these apart —
    # on a real command-driven scenario the main thread sat in this exact
    # state for 1615 ms waiting for a finger, and a rule reading the sleep
    # would have called that a stall.
    got = _anchored_at("IdleAnchor")["window"]["opened_inside"]
    assert got is None, (
        f"an idle looper was reported as a block: {got}. `IdleAnchor` sits at "
        f"ms 847, in the only stretch of that sleep with no message open "
        f"(845..850). A main-thread slice moved over it makes this control a "
        f"duplicate of the check above rather than its opposite.")


@check("a window that opened on a working main thread says nothing")
def _(report):
    # The fixture's own window opens at ms 100 with the main thread on a CPU
    # since 50. Being busy before the scenario is not a stall the report is
    # missing — and the slices covering it kept their full length anyway, so
    # there is nothing truncated to warn about.
    assert report["window"]["opened_inside"] is None, report["window"]


# --- a window that is the launch ---------------------------------------------
#
# `scenario.window: launch` (launch.py): no anchor, the bounds come from the
# launch system_server recorded, 40..1105 here, and from the app's
# `reportFullyDrawn()` when it calls it. The fixture's own launch has no
# call; `fixture.build(fully_drawn=...)` plants one.

LAUNCH_CONFIG = {
    "project": FIXTURE_CONFIG["project"],
    "scenario": {"name": "fixture", "window": "launch"},
}


def _launched(**build) -> dict:
    """The fixture analysed with the window taken from its launch."""
    with tempfile.TemporaryDirectory() as tmp:
        trace = Path(tmp) / "launch.perfetto-trace"
        trace.write_bytes(fixture.build(**build))
        return _analyze(trace, Config(LAUNCH_CONFIG))


def _window_ms(report) -> tuple[float, float]:
    w = report["window"]
    return ((w["ts_start"] - fixture.BASE_NS) / 1e6, (w["ts_end"] - fixture.BASE_NS) / 1e6)


@check("launch window: the launch as the platform records it, with no anchor")
def _(report):
    got = _launched()
    w = got["window"]
    # From the intent to the first frame, 60 ms earlier than the anchored
    # window opens: the app said nothing, so the launch's end closes it.
    assert _window_ms(got) == (fixture.LAUNCH_AT_MS, fixture.LAUNCH_DRAWN_MS), _window_ms(got)
    assert (w["defined_by"], w["report_fully_drawn"]) == ("launch", None), w
    assert w["start_anchor"] is None and w["end_anchor"] is None, w
    # The startup block is the launch the window was built from: the two
    # coincide, where the anchored report has the startup begin 60 ms early.
    s = w["startup"]
    assert (s["dur_ms"], s["from_window_start_ms"], s["from_window_end_ms"]) \
        == (1065.0, 0.0, 0.0), s
    # The window opens before the process exists. The main thread's first
    # state is at 50, and those 10 ms are named, not missing: with them the
    # budget accounts for the whole window, and nothing warns of a hole.
    b = w["main_thread"]
    assert b["before_process_ms"] == s["reasons"]["launch_delay"] == 10.0, b
    assert round(b["accounted_ms"] + b["before_process_ms"], 2) == b["window_ms"], b
    from . import report as report_mod
    text = report_mod.to_markdown(got)
    assert "of the window is accounted for" not in text, text[:900]
    # Every detector ran on it: none reads an anchor.
    assert [d["id"] for d in got["detectors"] if d["error"]] == [], got["detectors"]
    # And the anchored report says none of this: it is what it was.
    assert "defined_by" not in report["window"], report["window"]
    assert "before_process_ms" not in report["window"]["main_thread"], report["window"]


@check("launch window: runs on to reportFullyDrawn when the app calls it")
def _(report):
    # The app's call at 1160, 55 ms after the first frame: two nested slices
    # on the main thread, and the window closes with the outer one.
    got = _launched(fully_drawn="app")
    w = got["window"]
    end = fixture.FULLY_DRAWN_AT_MS + fixture.FULLY_DRAWN_MS
    assert _window_ms(got) == (fixture.LAUNCH_AT_MS, end), _window_ms(got)
    assert (w["defined_by"], w["report_fully_drawn"]) == ("launch+reportFullyDrawn", "app"), w
    # The launch is still the platform's 1065 ms, and ended before the window.
    assert (w["startup"]["dur_ms"], w["startup"]["from_window_end_ms"]) == (1065.0, -55.4), \
        w["startup"]
    # Without the app's own slices, system_server's record of the same call
    # closes it, 2.4 ms later.
    seen = _launched(fully_drawn="system_server")
    assert _window_ms(seen) == (
        fixture.LAUNCH_AT_MS, fixture.FULLY_DRAWN_SEEN_AT_MS + fixture.FULLY_DRAWN_SEEN_MS), \
        _window_ms(seen)
    assert (seen["window"]["defined_by"], seen["window"]["report_fully_drawn"]) \
        == ("launch+reportFullyDrawn", "system_server"), seen["window"]


@check("launch window: a call before the first frame does not close it")
def _(report):
    # Called at 1099, six milliseconds before the launch ended. The window
    # ends at the later of the two, so a claim made early cannot cut the
    # launch short. It is still the window of an app that calls it (#1279):
    # which came first is said, as a fact about the repeat.
    got = _launched(fully_drawn="early")
    w = got["window"]
    assert _window_ms(got) == (fixture.LAUNCH_AT_MS, fixture.LAUNCH_DRAWN_MS), _window_ms(got)
    assert (w["defined_by"], w["report_fully_drawn"], w.get("before_first_frame")) \
        == ("launch+reportFullyDrawn", "app", True), w
    from . import report as report_mod
    text = report_mod.to_markdown(got)
    assert "`reportFullyDrawn` was called before that frame, and the later of the two " \
        "closes the window." in text, text[:1500]


@check("compare refuses two reports whose windows were defined differently")
def _(report):
    from . import compare as cmp_mod
    plain, drawn = _launched(), _launched(fully_drawn="app")

    def compared(before, after):
        cmp = cmp_mod.build(before, after, before_path="b.json", after_path="a.json")
        return cmp["comparable"], [w["text"] for w in cmp["warnings"] if w["id"] == "window"]

    # A launch against a launch that ran on to reportFullyDrawn: one scenario
    # name, one config, two windows.
    comparable, said = compared(plain, drawn)
    assert comparable is False and said, said
    assert "closed at its end before" in said[0] \
        and "run on to the app's `reportFullyDrawn` call after" in said[0], said
    # The anchored report against the launch window of the same trace.
    comparable, said = compared(report, plain)
    assert comparable is False and "by the config's start and end anchors before" in said[0], said
    # One definition on both sides is compared as ever.
    for same in (plain, drawn, report):
        assert compared(same, same) == (True, []), compared(same, same)


# --- an app that calls reportFullyDrawn every time, racing its first frame (#1279) --
#
# One rule closes the window: the later of the launch's end and the app's
# call. Which came later is a race the app runs in every launch, and a change
# that delays the first frame moves it. Repeats that called it before the
# first frame and repeats that called it after are one window; repeats that
# never called it are another.

def _fully_drawn_sets(*sets: tuple) -> list[dict]:
    """Each set of `fixture.FULLY_DRAWN_*` kinds, analysed and merged: one
    analysis per kind, copied into every repeat of that kind."""
    import copy

    from . import report as report_mod
    kinds = {k for kinds in sets for k in kinds}
    one = {k: _launched(fully_drawn=k) for k in kinds}
    return [report_mod.aggregate([copy.deepcopy(one[k]) for k in kinds]) for kinds in sets]


@check("launch window: a set that calls reportFullyDrawn in every repeat is one window, "
       "before the first frame or after")
def _(report):
    from . import compare as cmp_mod
    from . import moves
    from . import report as report_mod
    raced, late = _fully_drawn_sets(fixture.FULLY_DRAWN_RACED, fixture.FULLY_DRAWN_LATE)
    w = raced["window"]
    assert w["defined_by"] == "launch+reportFullyDrawn" and "defined_by_runs" not in w, w
    assert w["before_first_frame_runs"] == "1/3" and w["report_fully_drawn"] == "app", w
    text = report_mod.to_markdown(raced)
    assert "⚠️ The app called" not in text and "two windows" not in text, text[:1500]
    assert "the call came before the first frame in 1 of 3 repeats" in text, text[:1500]
    assert "before_first_frame_runs" not in late["window"], late["window"]
    # Against the same app with every call after its first frame, the pair is
    # compared, both ways round, and the reading gives a verdict.
    for before, after in ((late, raced), (raced, late)):
        cmp = cmp_mod.build(before, after, before_path="b.json", after_path="a.json")
        assert cmp["comparable"] is True, cmp["warnings"]
        assert "window" not in {x["id"] for x in cmp["warnings"]}, cmp["warnings"]
        verdict = moves.read(before, after, cmp)["verdict"]
        assert verdict.get("headline") and verdict.get("movement"), verdict


@check("launch window: a set where some repeats never call reportFullyDrawn is two windows, "
       "warned about and refused")
def _(report):
    from . import compare as cmp_mod
    from . import report as report_mod
    sometimes, late = _fully_drawn_sets(fixture.FULLY_DRAWN_SOMETIMES, fixture.FULLY_DRAWN_LATE)
    w = sometimes["window"]
    assert w["defined_by_runs"] == {"launch": "1/3", "launch+reportFullyDrawn": "2/3"}, w
    assert w["report_fully_drawn"] is None, w
    text = report_mod.to_markdown(sometimes)
    assert "> ⚠️ The app called `reportFullyDrawn` in 2 of 3 repeats and not in 1. Those " \
        "are two windows" in text, text[:1500]
    for other in (late, sometimes):
        cmp = cmp_mod.build(other, sometimes, before_path="b.json", after_path="a.json")
        said = [x["text"] for x in cmp["warnings"] if x["id"] == "window"]
        assert cmp["comparable"] is False and said, cmp["warnings"]
        assert "did not all call `reportFullyDrawn`" in said[0], said


@check("launch window: one side that calls reportFullyDrawn against one that never does "
       "is refused")
def _(report):
    from . import compare as cmp_mod
    raced, never = _fully_drawn_sets(fixture.FULLY_DRAWN_RACED, fixture.FULLY_DRAWN_NEVER)
    assert never["window"]["defined_by"] == "launch" and "defined_by_runs" not in never["window"]
    for before, after in ((never, raced), (raced, never)):
        cmp = cmp_mod.build(before, after, before_path="b.json", after_path="a.json")
        said = [x["text"] for x in cmp["warnings"] if x["id"] == "window"]
        assert cmp["comparable"] is False and said, cmp["warnings"]
        assert "the windows were defined differently" in said[0], said


# --- a set with a trace that gives no window (#466) ------------------------------
#
# One trace of a macrobenchmark's fifteen carried the app's process under a
# name cut to fifteen characters, and the whole set ended in exit 2 with no
# report. Such a trace is left out of the set and named, while the traces
# with a window are more than half of it.

class _Owned(_Startups):
    """`_Startups`, for a trace that holds the app's own process as well."""

    def query(self, sql: str) -> list[dict]:
        if "FROM process WHERE" in sql:
            return [{"name": "com.example.app"}]
        return super().query(sql)


@logic("launch window: a trace where the mask took another process than the app's says "
       "so, and names the one it took")
def _(report):
    """`com.example.app*` matched only `com.example.app.benchmark` in a trace
    whose app process was named by its last fifteen characters, and the
    sentence was `no launch of com.example.app.benchmark`: the wrong process,
    with advice about how to start it (#466). It names the app now, the
    process it took instead, and that the app's is not there by its name."""
    from . import launch as launch_mod
    app = "com.example.app"
    theirs = {"startup_id": 1, "ts": 100, "ts_end": 900, "own": 0, "package": app}

    def said(tp, app: str | None = app) -> str:
        with tempfile.TemporaryDirectory() as tmp:
            trace = Path(tmp) / "startup_iter008.perfetto-trace"
            try:
                launch_mod.find(tp, 1, str(trace), app=app)
            except launch_mod.NoLaunch as e:
                return str(e)
        raise AssertionError("a trace with no launch of its process has no window")

    bench = "com.example.app.benchmark"
    got = said(_Startups(bench, [theirs]))
    assert got.startswith(
        "no launch of com.example.app in trace startup_iter008.perfetto-trace: "
        "`project.process` took com.example.app.benchmark in it, which is not the app's "
        "own process, and com.example.app's process is not in this trace under its name. "
        "The platform recorded com.example.app's launch, so the app was started"), got
    assert "`project.process = '*com.example.app'`" in got, got
    # No launch of the app either: nothing is said of a cut name.
    got = said(_Startups(bench, []))
    assert "not in this trace under its name" in got and "platform recorded" not in got \
        and "`echolot probe`" in got, got
    # The app's process is there, and the mask took the other one.
    got = said(_Owned(bench, [theirs]))
    assert got.endswith("the app's, com.example.app, is in the trace too. Narrow "
                        "`project.process` to `com.example.app`."), got
    # The app's own process, one of its own, or a config with no package: as before.
    for process, package in ((app, app), (f"{app}:push", app), (bench, None)):
        got = said(_Startups(process, []), package)
        assert got.startswith(f"no launch of {process} in trace "), got


class _NoProcess:
    """What `_resolve_process` asks of a trace with named processes, none of
    them the mask's (`named=True`), or with no named process at all."""

    def __init__(self, named: bool):
        self.named = named

    def query(self, sql: str) -> list[dict]:
        return [{"n": 3 if self.named else 0}] if "COUNT(*)" in sql else []


@logic("a trace with no process the mask matches gives no window, whatever the window; "
       "a file with no process at all is no trace")
def _(report):
    """Every window is read from the process: with none, there is no window,
    anchored or not, and `analyze` leaves the trace out of a set as it does
    one with no launch (#466). A file that is no trace data at all is a
    mistake in what was given, and is still refused (#567)."""
    from .analyze import _resolve_process
    from .config import NoWindow
    try:
        _resolve_process(_NoProcess(named=True), "com.example.app", "a.perfetto-trace")
    except NoWindow as e:
        assert "no process in trace a.perfetto-trace matches" in str(e), e
    else:
        raise AssertionError("no process matched, and no NoWindow")
    try:
        _resolve_process(_NoProcess(named=False), "com.example.app", "report.json")
    except NoWindow as e:
        raise AssertionError(f"a file that is no trace was left out as a trace: {e}") from e
    except ConfigError as e:
        assert "holds no process with a name" in str(e), e


@check("process: a start the platform recorded as failed, before any process of the app, "
       "is said as that, with no mask to try, under any window (#1157)")
def _(report):
    """`fixture.failed_start`: `am start -W` inside the recording, and the
    platform's `launchingActivity#1` failed 3 ms after the intent, with no
    process of the app ever started. The sentence was the one for a name cut
    to comm's fifteen characters, with a mask of the name's last fifteen to
    try: following it changed nothing, and the config was right. It names the
    failed start now, and where to read why, under `window: launch` and an
    anchored window alike. A process that carries the name's last fifteen
    characters is the app's under a cut name, and is read as the app's: what
    is said is of that process, not of the start; a trace with no launch at
    all keeps its sentence."""
    from . import render
    from .config import NoWindow
    app = "com.example.longername.app"
    tail = f"project.process = '*{app[-15:]}'"

    def said(scene: bytes, window: dict) -> str:
        with tempfile.TemporaryDirectory() as tmp:
            trace = Path(tmp) / "coldStart_iter000.perfetto-trace"
            trace.write_bytes(scene)
            try:
                _analyze(trace, Config({"project": {"package": app, "process": app},
                                        "scenario": {"name": "coldStart", **window}}))
            except NoWindow as e:
                return str(e)
        raise AssertionError("a trace with no process of the app gave a window")

    failed = (f"no process in trace coldStart_iter000.perfetto-trace matches "
              f"project.process = '{app}'. The platform's start of an activity failed "
              f"3 ms after the intent (`launchingActivity#1:failed`), before any process "
              f"of the app existed, so the trace holds nothing of the app to read. The "
              f"trace does not say why: the output of `am start -W` and `adb logcat` on "
              f"the phone do.")
    for window in ({"window": "launch"}, {"start": "a", "end": "b"}):
        got = said(fixture.failed_start(), window)
        assert got.startswith(failed) and "*" not in got and "probe" not in got, (window, got)
    # In a set, the left-out line says the same.
    line = render.no_window_said([{"trace": "/t/coldStart_iter000.perfetto-trace",
                                   "said": said(fixture.failed_start(), {"window": "launch"})}],
                                 14)
    assert line.startswith("Left out: `coldStart_iter000.perfetto-trace`. It gives no window "
                           f"to read: no process matches project.process = '{app}'. The "
                           f"platform's start of an activity failed 3 ms after the intent"), line
    # The app's process under its last fifteen characters is taken by them,
    # and it drew no slice: said of the process, not of the start.
    got = said(fixture.failed_start(beside=app[-15:]), {"window": "launch"})
    assert "no thread slices" in got and "failed" not in got, got
    # No launch at all: as before.
    got = said(fixture.debug_beside(), {"window": "launch"})
    assert tail in got and "failed" not in got, got


@logic("report: a trace left out of a set is named with its folder where two share a file "
       "name, and one unfinished launch reads \"Its launch\" (#1151)")
def _(report):
    """A set merged from several `collect` rounds names its files the same
    way in every round: the "Left out" sentences named
    `startup_iter000.perfetto-trace` twice and said neither which, and one
    trace whose launch had not ended read "Its's launch"."""
    from . import render
    left = [{"trace": f"/r/round-{i}/startup_iter000.perfetto-trace", "state": "WARM",
             "said": "no launch of com.example.app in trace startup_iter000.perfetto-trace"}
            for i in (1, 2)]
    for line in (render.unfinished_said(left, 3), render.not_cold_said(left, 3),
                 render.no_window_said(left, 3), render.crashed_said(left, 3)):
        assert ("`round-1/startup_iter000.perfetto-trace`" in line
                and "`round-2/startup_iter000.perfetto-trace`" in line), line
    one = render.unfinished_said(left[:1], 3)
    assert one.startswith("Left out: `startup_iter000.perfetto-trace`. Its launch had not"), one


def _candidates(scene: bytes, mask: str) -> tuple[list[dict], str]:
    """`_resolve_process` on a scene, with what it said on stderr."""
    import io

    from .analyze import _resolve_process
    from .tp import TraceSession
    err = io.StringIO()
    with tempfile.TemporaryDirectory() as tmp:
        trace = Path(tmp) / "scene.perfetto-trace"
        trace.write_bytes(scene)
        with TraceSession(trace, _binary) as tp, contextlib.redirect_stderr(err):
            found = _resolve_process(tp, mask, str(trace))
    return found, err.getvalue()


@check("process: the app's fork that still carries the app's name is no process of its own, "
       "and every process a mask matched is said by its pid, name and life (#1073)")
def _(report):
    """`fixture.native_child`: the app forks a native helper at 300 ms, as
    Crashpad does; the fork lives 60 ms under the app's exact name and its
    child runs the helper. The exact mask matched the fork too, and the
    warning named it as the app. It is the app's child, not a process the
    mask could mean: the exact mask matches the app alone and says nothing.
    A mask wide enough to reach the helper names it by its path and pid, and
    when it lived from the recording's start, its first event at 20 ms."""
    found, said = _candidates(fixture.native_child(), fixture.APP_NAME)
    assert [r["pid"] for r in found] == [fixture.APP_PID] and not said, (found, said)
    found, said = _candidates(fixture.native_child(), f"*{fixture.APP_NAME}*")
    assert [r["pid"] for r in found] == [fixture.APP_PID, fixture.CHILD_HELPER_PID], found
    assert (f"Took pid {fixture.APP_PID} {fixture.APP_NAME} (40 slices). "
            f"Others: pid {fixture.CHILD_HELPER_PID} {fixture.CHILD_HELPER} "
            f"(from 282 ms to the end, 0 slices)." in said), said
    assert str(fixture.CHILD_FORK_PID) not in said, said


@check("process: the app's exact name takes the release build beside its debug build, "
       "and says nothing of other processes (#1113)")
def _(report):
    """`fixture.debug_beside`: the release build and its `.debug` build,
    which `applicationIdSuffix` installs beside it, both alive, the debug
    one with more slices. `com.example.app*`, the mask scan drafted, took
    the debug build and said it matched several; the exact name scan now
    drafts takes the release build and says nothing."""
    found, said = _candidates(fixture.debug_beside(), f"{fixture.APP_NAME}*")
    assert [r["pid"] for r in found] == [fixture.DEBUG_PID, fixture.APP_PID], found
    assert "matched" in said, said
    found, said = _candidates(fixture.debug_beside(), fixture.APP_NAME)
    assert [r["pid"] for r in found] == [fixture.APP_PID] and not said, (found, said)


def _restart_config(**scenario) -> Config:
    return Config({**FIXTURE_CONFIG, "scenario": {"name": "restart", **scenario}})


@functools.cache
def _restart_reports(binary: str | None) -> dict[str, tuple[dict, str]]:
    """`fixture.restarted` analysed under three scenarios, with stderr, once a
    process for each binary: no anchors, a start anchor only the second life
    has, and the launch."""
    import io
    from .analyze import analyze_trace
    out = {}
    with tempfile.TemporaryDirectory() as tmp:
        trace = Path(tmp) / "restarted.perfetto-trace"
        trace.write_bytes(fixture.restarted())
        for key, scenario in (("none", {}), ("start", {"start": {"name": "bindApplication"}}),
                              ("launch", {"window": "launch"})):
            err = io.StringIO()
            with contextlib.redirect_stderr(err):
                out[key] = (analyze_trace(trace, _restart_config(**scenario), binary), err.getvalue())
    return out


@check("process: the app's process that died and was started again inside the recording is "
       "read for one life, the scenario's, and the report says which and why (#1072)")
def _(report):
    """`fixture.restarted`: the app's process ends at 500 ms and zygote
    starts it again at 560, one name and uid, while its `:clear` process
    lives across the gap. The life with the most slices was read and the
    other was "another process the mask matched", with nothing to narrow,
    while the startup the report showed was the second life's launch.

    A launch window reads the life the launch started, a start anchor the
    life it is first in, and with neither the life with the most slices.
    The window says every life with the pid read and why, and the startup
    is the life's own or none."""
    import json
    reports = _restart_reports(_binary)
    none, said = reports["none"]
    w = none["window"]
    assert (w["pid"], w["restart"]["by"]) == (fixture.APP_PID, "slices"), w.get("restart")
    lives = [(x["pid"], x["start_ms"], x["end_ms"], x["slices"]) for x in w["restart"]["lives"]]
    # The window opens on the first life's first frame, at 20 ms.
    assert lives == [(fixture.APP_PID, None, 480.0, 21),
                     (fixture.RESTART_NEW_PID, 540.0, None, 11)], lives
    assert w["restart"]["beside"] == [{"pid": fixture.RESTART_CLEAR_PID,
                                       "name": fixture.RESTART_CLEAR_NAME,
                                       "start_ms": 430.0, "end_ms": 680.0}], w["restart"]
    assert w.get("startup") is None, f"the second life's launch, read as the first's: {w}"
    assert "process_alternatives" not in w, w["process_alternatives"]
    # On stderr from the recording's start, its first event at 20 ms.
    assert (f"Took pid {fixture.APP_PID} {fixture.APP_NAME} (from before the recording to "
            f"480 ms, 21 slices). Others: pid {fixture.RESTART_NEW_PID} {fixture.APP_NAME} "
            f"(from 540 ms to the end, 11 slices). {fixture.APP_NAME} died and was started "
            f"again inside the recording, as pid {fixture.APP_PID}, then pid "
            f"{fixture.RESTART_NEW_PID}, and one life is read: the one with the most slices"
            in said) and "Narrow" not in said, said
    for key, by in (("start", "start"), ("launch", "launch")):
        w = reports[key][0]["window"]
        assert (w["pid"], w["restart"]["by"]) == (fixture.RESTART_NEW_PID, by), (key, w["restart"])
    assert reports["launch"][0]["window"]["startup"]["type"] == "cold", reports["launch"][0]
    # The same trace, the same report: but for when it was written, and where
    # the trace lay, which is a temporary directory of its own each time.
    again = _restart_reports.__wrapped__(_binary)["none"][0]
    assert json.dumps({**again, "generated_at": None, "trace": None}, sort_keys=True) == (
        json.dumps({**none, "generated_at": None, "trace": None}, sort_keys=True)), (
        "two reads of one trace differ")


@check("report: a restart inside the recording is a line above the findings, with the pid "
       "read, and in a set the recordings it happened in (#1072)")
def _(report):
    """The line names each life by pid and when it ended and began, the pid
    the report reads and why, and the app's processes across the gap; in a
    set of two, in how many recordings, and one of them in full."""
    from . import report as report_mod
    from .render import window_view
    none = _restart_reports(_binary)["none"][0]
    md = report_mod.to_markdown(none)
    line = next((x for x in md.splitlines() if "died and was started again" in x), "")
    assert line == (
        f"> ⚠️ `{fixture.APP_NAME}` died and was started again inside the recording: pid "
        f"{fixture.APP_PID} ended 480 ms into the window and pid {fixture.RESTART_NEW_PID} "
        f"began 60 ms later. The report reads pid {fixture.APP_PID}, the life with the most "
        f"slices, and what pid {fixture.RESTART_NEW_PID} did is not in its numbers. A start "
        f"anchor in the scenario reads the life it is first in instead. Across the restart "
        f"the app ran `{fixture.RESTART_CLEAR_NAME}` (pid {fixture.RESTART_CLEAR_PID}, from "
        f"430 to 680 ms into the window)."), line
    assert (f"Restarted inside the recording: pid {fixture.APP_PID} (to 480 ms) → pid "
            f"{fixture.RESTART_NEW_PID} (from 540 ms)" in window_view(none)), window_view(none)
    plain = {**none, "window": {k: v for k, v in none["window"].items() if k != "restart"}}
    both = report_mod.aggregate([{**none, "trace": "/x/restart_iter000.perfetto-trace"},
                                 {**plain, "trace": "/x/restart_iter001.perfetto-trace"}])
    assert both["window"]["restart"]["runs"] == "1/2", both["window"].get("restart")
    md = report_mod.to_markdown(both)
    assert ("died and was started again inside 1 of the 2 recordings; in `restart_iter000`, "
            f"pid {fixture.APP_PID} ended 480 ms" in md), md


@check("analyze leaves out of a set the trace that gives no window, names it, and reads "
       "the rest as it reads them alone; too few left is refused")
def _(report):
    """One trace of fifteen with no launch of the app stopped the whole set
    with exit 2 and no report (#466). It is left out, on stderr and in the
    report: `runs` the traces read, `no_window` the ones left out with what
    was said of each, a line under the header. The rest are the report they
    make alone, to the byte, but for that line and key. With the traces that
    give a window half the set or fewer, or none of them, the set is refused:
    by the first one's own sentence when none does.

    `analyze_trace` hands back this check's own report, so no trace is read.
    """
    import copy
    import json

    from . import analyze as analyze_mod
    from . import compare as cmp_mod
    from . import report as report_mod
    from .config import NoWindow
    from .pages import report_page

    def read(trace, *a, **kw):
        if "cut" in Path(trace).name:
            raise NoWindow(f"no process in trace {Path(trace).name} matches "
                           f"project.process = 'com.example.app'.")
        return {**copy.deepcopy(report), "trace": str(trace)}

    with tempfile.TemporaryDirectory() as tmp:
        project = Path(tmp).resolve()
        config = project / "echolot.yml"
        config.write_text("project:\n  process: com.example.app\nscenario:\n  name: startup\n",
                          encoding="utf-8")
        traces = {}
        for name in ("startup_iter000", "startup_iter001", "startup_iter002-cut",
                     "startup_iter003-cut"):
            traces[name] = project / f"{name}.perfetto-trace"
            traces[name].write_bytes(name.encode())

        def run(*names: str) -> tuple[int, str, dict | None, str]:
            out = project / "out" / "-".join(n[-3:] for n in names)
            code, said = _quietly(["analyze", *(str(traces[n]) for n in names),
                                   "-c", str(config), "-o", str(out)])
            if code:
                return code, said, None, ""
            rep = json.loads((out / "report.json").read_text(encoding="utf-8"))
            rep.pop("generated_at", None)
            return code, said, rep, (out / "report.md").read_text(encoding="utf-8")

        # Patched where it lives: `analyze` imports it from there when it runs.
        real, here = analyze_mod.analyze_trace, Path.cwd()
        analyze_mod.analyze_trace = read
        try:
            os.chdir(project)
            code, said, rep, md = run("startup_iter000", "startup_iter001", "startup_iter002-cut")
            _, _, alone, alone_md = run("startup_iter000", "startup_iter001")
            two, said_two, _, _ = run("startup_iter000", "startup_iter002-cut")
            none, said_none, _, _ = run("startup_iter002-cut", "startup_iter003-cut")
            _, said_one, _, _ = run("startup_iter002-cut")
        finally:
            os.chdir(here)
            analyze_mod.analyze_trace = real

    assert code == 0, said[-600:]
    left = rep.get("no_window") or []
    assert rep["runs"] == 2 and [Path(e["trace"]).name for e in left] \
        == ["startup_iter002-cut.perfetto-trace"] and "matches project.process" in left[0]["said"], rep
    line = ("> ⚠️ Left out: `startup_iter002-cut.perfetto-trace`. It gives no window to read: "
            "no process matches project.process = 'com.example.app'. The numbers are over the "
            "other 2.")
    assert f"[!] {line[5:]}" in said, said[-600:]
    head = md.split("\n## ", 1)[0]
    assert line in head.splitlines(), head
    # The rest, as they read alone: the same report, but for what says one was left out.
    assert {k: v for k, v in rep.items() if k != "no_window"} == alone, \
        sorted(k for k in rep if rep.get(k) != alone.get(k))
    assert md.replace(f"{line}\n", "") == alone_md, md[:900]
    assert "no_window" not in alone and "Left out" not in alone_md, alone_md[:900]
    # The page says it beside the window's length, and `compare` beside the comparison.
    notes = report_page.window_notes(rep)
    assert any(n.startswith("⚠️ Left out: `startup_iter002-cut.perfetto-trace`") for n in notes), notes
    assert not any("Left out" in n for n in report_page.window_notes(alone)), alone
    warnings = {w["id"]: w["text"] for w in cmp_mod.build(
        alone, rep, before_path="b.json", after_path="a.json")["warnings"]}
    assert warnings.get("left-out-after") == (
        "The after report's medians are over 2 of the 3 recordings it was given. It left "
        "out `startup_iter002-cut.perfetto-trace`, no window to read, and that one is in "
        "neither its rows nor this comparison."), warnings
    assert "left-out-before" not in warnings, warnings
    assert report_mod.to_markdown(rep).split("\n## ", 1)[0] == head
    # One of two is not a set.
    assert two == 2 and "error: 1 of the 2 traces gives no window to read, and the one that " \
        "does is not more than half of the set" in said_two \
        and "The first: no process in trace startup_iter002-cut.perfetto-trace" in said_two, said_two
    # None of them: the first one's sentence, as when it is given alone.
    assert none == 2 and said_none.strip().endswith(
        "error: no process in trace startup_iter002-cut.perfetto-trace matches "
        "project.process = 'com.example.app'."), said_none[-400:]
    assert said_one.strip().endswith(said_none.strip().splitlines()[-1]), said_one[-400:]


# --- a directory named to analyze (#154) ------------------------------------
#
# A directory is one set: one scenario of `collect`'s, or one Macrobenchmark
# test's latest sitting, with what was left out said on stderr, in the report
# and on the page. `analyze_trace` hands back the check's own report in each,
# so no trace is read; a file's bytes are its name, so no two are one
# recording.

def _read_in(project: Path, report, *argv: str) -> tuple[int, str, dict | None, str]:
    """`echolot analyze …` run in `project`, every trace read as `report`:
    the exit code, what it printed, report.json and report.md."""
    import copy
    import json

    from . import analyze as analyze_mod

    def read(trace, *a, **kw):
        return {**copy.deepcopy(report), "trace": str(trace)}

    out = project / "out" / f"run{len(list(project.glob('out/run*')))}"
    real, here = analyze_mod.analyze_trace, Path.cwd()
    analyze_mod.analyze_trace = read
    try:
        os.chdir(project)
        code, said = _quietly(["analyze", *argv, "-o", str(out)])
    finally:
        os.chdir(here)
        analyze_mod.analyze_trace = real
    if code:
        return code, said, None, ""
    rep = json.loads((out / "report.json").read_text(encoding="utf-8"))
    return code, said, rep, (out / "report.md").read_text(encoding="utf-8")


def _names(rep: dict | None) -> list[str]:
    """The file names a report read, in its order."""
    rep = rep or {}
    return [Path(t).name for t in rep.get("traces") or [rep.get("trace")] if t]


def _files(where: Path, names: list[str]) -> None:
    where.mkdir(parents=True, exist_ok=True)
    for name in names:
        (where / name).write_bytes(f"{where.name}/{name}".encode())


_STARTUP = "project:\n  process: com.example.app\nscenario:\n  name: startup\n"


@check("analyze reads a Macrobenchmark's directory as one test's latest sitting, the test "
       "named by --test or by runner.gradle_args; what it left out is said, and several "
       "tests with none named are refused with a command for each")
def _(report):
    """A benchmark module keeps every trace it has written, every test's, in
    one directory, `<Class>_<method>_iterNNN_<when>.perfetto-trace`. Named to
    `analyze`, it was "no such trace", and the glob that stood in for it
    merged two sittings of one test, or two tests, by median, into a report
    like any other (#154).

    The directory is one test's latest sitting: a sitting is a run of
    iteration numbers that rise in the order they were written. The test is
    `--test` (as analyze lists it, or `Class#method`, a parameterized
    method's every parameter set), else the one the scenario's instrumentation
    filter runs, else the only one there. Two tests and none named: refused,
    each with the command that reads it. What was read and what was left out
    (the earlier sitting, the other test, the directory under it) is one line
    on stderr, under the report's header, in what a pipe is printed and on the
    page, and `directories` in report.json. A release before 1.1 wrote
    `.trace`.
    """
    from . import render as render_mod
    from .pages import report_page

    earlier = [f"StartupBenchmark_cold_iter{i:03d}_2026-11-20-10-0{i}-00.perfetto-trace"
               for i in range(3)]
    latest = [f"StartupBenchmark_cold_iter{i:03d}_2026-11-26-17-5{i}-03.perfetto-trace"
              for i in range(3)]
    scroll = [f"ScrollBenchmark_scroll[mode=FAST]_iter{i:03d}_2026-11-26-18-0{i}-00.trace"
              for i in range(2)]
    with tempfile.TemporaryDirectory() as tmp:
        project = Path(tmp).resolve()
        config = project / "echolot.yml"
        config.write_text(_STARTUP, encoding="utf-8")
        _files(project / "connected", earlier + latest + scroll)
        _files(project / "connected" / "old",
               ["StartupBenchmark_cold_iter000_2026-11-01-09-00-00.perfetto-trace"])

        def run(*argv: str, cfg: Path = config):
            return _read_in(project, report, "connected", "-c", str(cfg), *argv)

        refused, said_refused, _, _ = run()
        code, said, rep, md = run("--test", "StartupBenchmark_cold")
        _, _, by_filter, _ = run("--test", "com.example.benchmark.StartupBenchmark#cold")
        _, _, by_method, _ = run("--test", "ScrollBenchmark_scroll")
        missing, said_missing, _, _ = run("--test", "nosuch")
        named = project / "named.yml"
        named.write_text(_STARTUP + "runner:\n  mode: gradle\n  gradle_args:\n    - "
                         "-Pandroid.testInstrumentationRunnerArguments.class="
                         "com.example.benchmark.StartupBenchmark#cold\n", encoding="utf-8")
        _, said_named, by_config, _ = run(cfg=named)
        other = project / "other.yml"
        other.write_text(named.read_text(encoding="utf-8").replace(
            "StartupBenchmark#cold", "LoginBenchmark"), encoding="utf-8")
        elsewhere, said_elsewhere, _, _ = run(cfg=other)

    assert refused == 2, said_refused[-600:]
    assert ("error: connected holds the traces of 2 Macrobenchmark tests, and a report is of "
            "one. Read one, with this command's other options:\n"
            "  echolot analyze connected --test 'ScrollBenchmark_scroll[mode=FAST]'  "
            "# 2 traces from 2026-11-26 18:00\n"
            "  echolot analyze connected --test StartupBenchmark_cold                "
            "# 3 traces from 2026-11-26 17:50, 3 more of an earlier sitting") in said_refused, \
        said_refused[-600:]
    assert code == 0 and _names(rep) == latest, (_names(rep), said[-600:])
    assert rep["directories"] == [{
        "path": "connected", "shape": "macrobenchmark", "read": 3,
        "test": "StartupBenchmark_cold",
        "sitting": {"from": "2026-11-26 17:50:03", "to": "2026-11-26 17:52:03", "by": "names"},
        "left_out": {"sittings": [{"from": "2026-11-20 10:00:00", "to": "2026-11-20 10:02:00",
                                   "traces": 3}],
                     "tests": {"ScrollBenchmark_scroll[mode=FAST]": 2},
                     "directories": ["old"]}}], rep["directories"]
    line = ("> Read from `connected`: the 3 traces of the Macrobenchmark test "
            "`StartupBenchmark_cold`, its latest sitting, 2026-11-26 17:50:03–17:52:03. "
            "Left out: 3 traces of an earlier sitting of it, begun 2026-11-20 10:00; the "
            "other test, `ScrollBenchmark_scroll[mode=FAST]` (2); the directories under it, "
            "`old/`: name one to read it.")
    assert f"[i] {line[2:]}" in said, said[-900:]
    assert line in md.split("\n## ", 1)[0].splitlines(), md[:900]
    assert line in render_mod.overview(rep).splitlines() and line in said, said[-900:]
    assert line[2:] in report_page.window_notes(rep), report_page.window_notes(rep)
    # The filter's way of naming it, and a parameterized method by its name alone.
    assert _names(by_filter) == latest, _names(by_filter)
    assert _names(by_method) == scroll, _names(by_method)
    assert by_method["directories"][0]["test"] == "ScrollBenchmark_scroll[mode=FAST]", by_method
    assert missing == 2 and "error: connected holds no trace of a test `nosuch`. Read one" \
        in said_missing, said_missing[-600:]
    # The config names it: gradle mode runs the scenario's test by that filter.
    assert _names(by_config) == latest, (_names(by_config), said_named[-600:])
    assert by_config["directories"][0]["named_by"] == "runner.gradle_args", by_config
    assert "`StartupBenchmark_cold` (named by runner.gradle_args), its latest sitting" \
        in said_named, said_named[-600:]
    assert elsewhere == 2 and (
        "error: connected holds no trace of what scenario startup runs: "
        "com.example.benchmark.LoginBenchmark, as runner.gradle_args names it. Read one"
    ) in said_elsewhere, said_elsewhere[-600:]


@check("analyze takes a Macrobenchmark test's sitting from benchmarkData.json when it lists "
       "that test's files, and from the iteration numbers when it lists none of them")
def _(report):
    """The benchmark rewrites benchmarkData.json on every run, and a release
    that lists each test's `profilerOutputs` names that run's trace files:
    those are the sitting, and a later run that never finished, its
    iteration 0 left behind, is another sitting, left out and said. A test
    the file does not list, and a file that does not read, leave the line to
    the iteration numbers (#154)."""
    import json

    listed = [f"StartupBenchmark_cold_iter{i:03d}_2026-11-26-17-5{i}-03.perfetto-trace"
              for i in range(3)]
    crashed = ["StartupBenchmark_cold_iter000_2026-11-26-19-00-00.perfetto-trace"]
    scroll_then = [f"ScrollBenchmark_scroll_iter{i:03d}_2026-11-25-08-0{i}-00.perfetto-trace"
                   for i in range(2)]
    scroll_now = [f"ScrollBenchmark_scroll_iter{i:03d}_2026-11-26-18-0{i}-00.perfetto-trace"
                  for i in range(2)]
    with tempfile.TemporaryDirectory() as tmp:
        project = Path(tmp).resolve()
        config = project / "echolot.yml"
        config.write_text(_STARTUP, encoding="utf-8")
        bench = project / "connected"
        _files(bench, listed + crashed + scroll_then + scroll_now)
        (bench / "com.example.benchmark-benchmarkData.json").write_text(json.dumps({
            "context": {}, "benchmarks": [{
                "name": "cold", "className": "com.example.benchmark.StartupBenchmark",
                "profilerOutputs": [{"type": "PerfettoTrace", "label": f"Trace Iteration {i}",
                                     "filename": name} for i, name in enumerate(listed)]}]}),
            encoding="utf-8")
        (bench / "old-benchmarkData.json").write_text("{not json", encoding="utf-8")
        _, said, cold, _ = _read_in(project, report, "connected", "-c", str(config),
                                    "--test", "StartupBenchmark_cold")
        _, _, scroll, _ = _read_in(project, report, "connected", "-c", str(config),
                                   "--test", "ScrollBenchmark_scroll")

    assert _names(cold) == listed, (_names(cold), said[-600:])
    account = cold["directories"][0]
    assert account["sitting"]["by"] == "benchmarkData.json" and account["left_out"]["sittings"] \
        == [{"from": "2026-11-26 19:00:00", "to": "2026-11-26 19:00:00", "traces": 1}], account
    assert ("the 3 traces of the Macrobenchmark test `StartupBenchmark_cold`, the sitting "
            "benchmarkData.json lists, 2026-11-26 17:50:03–17:52:03. Left out: 1 trace of "
            "another sitting of it, begun 2026-11-26 19:00;") in said, said[-600:]
    assert _names(scroll) == scroll_now, _names(scroll)
    assert scroll["directories"][0]["sitting"]["by"] == "names", scroll["directories"]


@check("analyze reads collect's directory as one scenario's set: the other scenario, a stray "
       "trace and the sets put aside under it left out and said; two of the config's "
       "scenarios and none named, refused with a command for each")
def _(report):
    """`.echolot/traces/` holds the set `collect` recorded last, beside
    another scenario's, and the sets it put aside before each round in
    directories under it, `<scenario>-<stamp>/`. An agent handed it to
    `analyze` and was refused as "no such trace" (#154, #915); read whole, it
    merged the two scenarios and a probe saved beside them.

    The scenario is the one named (or the open investigation's), else the
    one of the config's scenarios the directory holds; a set put aside is
    read by naming its directory. A directory with sets under it and no
    trace of its own is refused, naming them; `--test` is a Macrobenchmark
    directory's flag, and refused without one.
    """
    multi = ("project:\n  process: com.example.app\nscenarios:\n"
             "  coldStart: {start: {name: AppStart}, end: {name: Screen.firstFrame}}\n"
             "  scroll: {start: {name: AppStart}, end: {name: Screen.loaded}}\n")
    cold = [f"coldStart_iter{i:03d}.perfetto-trace" for i in range(3)]
    scroll = [f"scroll_iter{i:03d}.perfetto-trace" for i in range(2)]
    aside = [f"coldStart_iter{i:03d}.perfetto-trace" for i in range(2)]
    with tempfile.TemporaryDirectory() as tmp:
        project = Path(tmp).resolve()
        (project / "echolot.yml").write_text(multi, encoding="utf-8")
        (project / "one.yml").write_text(
            "project:\n  process: com.example.app\nscenario:\n  name: coldStart\n",
            encoding="utf-8")
        traces = project / ".echolot" / "traces"
        _files(traces, [*cold, *scroll, "coldStart_probe_2026-09-05.perfetto-trace"])
        _files(traces / "coldStart-20261120-1000", aside)
        _files(project / "rounds" / "coldStart-20261121-0900", aside)

        def run(*argv: str):
            return _read_in(project, report, *argv)

        refused, said_refused, _, _ = run(".echolot/traces")
        _, said, rep, md = run(".echolot/traces", "--scenario", "scroll")
        _, _, one, _ = run(".echolot/traces", "-c", "one.yml")
        _, said_aside, put_aside, _ = run(".echolot/traces/coldStart-20261120-1000",
                                          "--scenario", "coldStart")
        empty, said_empty, _, _ = run("rounds")
        flag, said_flag, _, _ = run(".echolot/traces", "--scenario", "scroll", "--test", "x")

    assert refused == 2 and (
        "error: .echolot/traces holds the traces of 2 scenarios, and a report is of one. Read "
        "one, with this command's other options:\n"
        "  echolot analyze .echolot/traces --scenario coldStart  # 3 traces\n"
        "  echolot analyze .echolot/traces --scenario scroll     # 2 traces") in said_refused, \
        said_refused[-600:]
    assert _names(rep) == scroll, (_names(rep), said[-600:])
    assert rep["directories"] == [{
        "path": ".echolot/traces", "shape": "collect", "read": 2, "scenario": "scroll",
        "left_out": {"scenarios": {"coldStart": 3},
                     "files": ["coldStart_probe_2026-09-05.perfetto-trace"],
                     "directories": ["coldStart-20261120-1000"]}}], rep["directories"]
    line = ("> Read from `.echolot/traces`: the 2 traces of `scroll`. Left out: the traces of "
            "`coldStart` (3); `coldStart_probe_2026-09-05.perfetto-trace`; the directories "
            "under it, `coldStart-20261120-1000/`: name one to read it.")
    assert line in md.split("\n## ", 1)[0].splitlines() and f"[i] {line[2:]}" in said, md[:900]
    # The config's one scenario among those there.
    assert _names(one) == cold, _names(one)
    assert _names(put_aside) == aside and put_aside["directories"][0]["left_out"] == {}, \
        put_aside["directories"]
    assert ("[i] Read from `.echolot/traces/coldStart-20261120-1000`: the 2 traces of "
            "`coldStart`.\n") in said_aside, said_aside[-600:]
    assert empty == 2 and "error: no trace in rounds: analyze takes trace files, or a " \
        "directory of them (`*.perfetto-trace`, `*.pftrace`, `*.trace`). The directories " \
        "under it hold traces: rounds/coldStart-20261121-0900; name one to read it" \
        in said_empty, said_empty[-600:]
    assert flag == 2 and "error: --test x: it picks a test in a Macrobenchmark's directory, " \
        "and none was named" in said_flag, said_flag[-600:]


@logic("calibrate reads a directory as analyze does: collect's of two scenarios and none "
       "named is refused with a calibrate command for each, a Macrobenchmark's test is "
       "--test, and one with no trace of its own gets analyze's sentence; not \"no such "
       "trace\"")
def _(report):
    """`calibrate` took trace files only: the folder `analyze` had just read
    as one set reached `TraceSession` as a trace and ended the run with "no
    such trace", of a folder that is there (#1148). It reads a directory
    through `analyze`'s function now. What it refuses before a trace is read
    is held here; that it reads the set `analyze` reads, and prints the
    section those traces make named one by one, to the byte, is held in
    tests/test_calibrate_set.py, on traces it measures.

    The commands a refusal offers are `calibrate`'s, and so is the command
    the sentence names: a person runs what is printed.
    """
    multi = ("project:\n  process: com.example.app\nscenarios:\n"
             "  coldStart: {window: launch}\n  scroll: {window: launch}\n")
    with tempfile.TemporaryDirectory() as tmp:
        project = Path(tmp).resolve()
        (project / "echolot.yml").write_text(multi, encoding="utf-8")
        _files(project / "traces", [f"coldStart_iter{i:03d}.perfetto-trace" for i in range(3)]
               + [f"scroll_iter{i:03d}.perfetto-trace" for i in range(2)])
        _files(project / "rounds" / "coldStart-20261121-0900", ["coldStart_iter000.perfetto-trace"])
        _files(project / "connected", [
            f"StartupBenchmark_cold_iter000_2026-11-26-17-50-0{i}.perfetto-trace"
            for i in range(2)])
        here = Path.cwd()
        try:
            os.chdir(project)
            two = _quietly(["calibrate", "traces"])
            empty = _quietly(["calibrate", "rounds"])
            missing = _quietly(["calibrate", "--scenario", "coldStart", "--test", "nosuch",
                                "connected"])
            stray = _quietly(["calibrate", "--test", "x", "traces/scroll_iter000.perfetto-trace"])
        finally:
            os.chdir(here)
    assert two[0] == 2 and (
        "error: traces holds the traces of 2 scenarios, and thresholds are taken from one. "
        "Read one, with this command's other options:\n"
        "  echolot calibrate traces --scenario coldStart  # 3 traces\n"
        "  echolot calibrate traces --scenario scroll     # 2 traces") in two[1], two
    assert empty[0] == 2 and empty[1].strip().endswith(
        "error: no trace in rounds: calibrate takes trace files, or a directory of them "
        "(`*.perfetto-trace`, `*.pftrace`, `*.trace`). The directories under it hold traces: "
        "rounds/coldStart-20261121-0900; name one to read it"), empty
    assert missing[0] == 2 and ("error: connected holds no trace of a test `nosuch`. Read "
                                "one, with this command's other options:\n"
                                "  echolot calibrate connected --test StartupBenchmark_cold") \
        in missing[1], missing
    assert stray[0] == 2 and ("error: --test x: it picks a test in a Macrobenchmark's "
                              "directory, and none was named") in stray[1], stray
    assert "no such trace" not in two[1] + empty[1] + missing[1], (two, empty, missing)


@logic("analyze build/outputs, with no trace in it or directly under it, is refused naming "
       "each device's directory four down that holds a Macrobenchmark's traces, and reads "
       "none of them; a directory with none further down is refused as before")
def _(report):
    """A person handed `analyze` the folder a build log points at,
    `benchmark/build/outputs`, and was told only that it holds no trace: the
    Android Gradle plugin keeps a connected test's files four down, in
    `connected_android_test_additional_output/<variant>/connected/<device>/`
    (#1164). Named one level above the device's directory, the refusal said
    where they were; from here it said nothing.

    Each directory further down that holds traces is named, so that two
    devices or two variants are both said, and none is read: a directory
    under the one named is another set. A build's own work
    (`intermediates/`) is not looked into, and a directory with nothing
    holding traces under it is refused as it was.
    """
    with tempfile.TemporaryDirectory() as tmp:
        project = Path(tmp).resolve()
        (project / "echolot.yml").write_text(_STARTUP, encoding="utf-8")
        outputs = Path("benchmark", "build", "outputs")
        connected = outputs / "connected_android_test_additional_output" / \
            "benchmarkRelease" / "connected"
        trace = "StartupBenchmark_startup_iter000_2026-11-30-10-00-00.perfetto-trace"
        _files(project / connected / "device-a", [trace, "com.example.benchmark-benchmarkData.json"])
        _files(project / "benchmark" / "build" / "intermediates" / "x" / "y", [trace])
        (project / "nothing" / "a" / "b").mkdir(parents=True)
        here = Path.cwd()
        try:
            os.chdir(project)
            one = _quietly(["analyze", str(outputs)])
            _files(project / connected / "device-b", [trace])
            two = _quietly(["analyze", str(outputs)])
            none = _quietly(["analyze", "nothing"])
        finally:
            os.chdir(here)
    head = (f"error: no trace in {outputs}: analyze takes trace files, or a directory of them "
            "(`*.perfetto-trace`, `*.pftrace`, `*.trace`)")
    assert one[0] == 2 and (f"{head}. The directories further down that hold traces: "
                            f"{connected / 'device-a'}; name one to read it") in one[1], one
    assert two[0] == 2 and (f"traces: {connected / 'device-a'}, {connected / 'device-b'}; "
                            "name one to read it") in two[1], two
    assert "intermediates" not in two[1], two
    assert none[0] == 2 and none[1].strip().endswith(
        "error: no trace in nothing: analyze takes trace files, or a directory of them "
        "(`*.perfetto-trace`, `*.pftrace`, `*.trace`)"), none


# --- the whole trace (#519)------------------------------------------------
#
# `analyze --whole-trace`, and a scenario with `window: whole`: a recording
# made outside the config's scenarios, measured without letting its anchors
# miss. The window is the trace's own first and last moments, and the one
# window a report may call the whole trace.

def _whole(build=fixture.build, scenario: dict | None = None) -> tuple[dict, dict]:
    """A trace analysed over its whole length, and the trace's own bounds.

    Under `--whole-trace` by default; with `scenario`, a config whose
    scenario names the window instead."""
    from .tp import TraceSession
    with tempfile.TemporaryDirectory() as tmp:
        trace = Path(tmp) / "whole.perfetto-trace"
        trace.write_bytes(build())
        cfg = Config({**FIXTURE_CONFIG, "scenario": scenario or FIXTURE_CONFIG["scenario"]})
        cfg.whole_trace = scenario is None
        got = _analyze(trace, cfg)
        with TraceSession(trace, _binary) as tp:
            bounds = tp.query("SELECT start_ts AS ts_start, end_ts AS ts_end FROM trace_bounds")[0]
    return got, bounds


@check("whole trace: the window is the trace, named so, with no anchor to miss")
def _(report):
    from . import report as report_mod
    got, bounds = _whole()
    w = got["window"]
    assert (w["ts_start"], w["ts_end"]) == (bounds["ts_start"], bounds["ts_end"]), (w, bounds)
    assert w["defined_by"] == "whole" and "report_fully_drawn" not in w, w
    # The config's anchors are not looked for: there is nothing to miss.
    assert w["start_anchor"] is None and w["end_anchor"] is None, w
    assert got["scenario"] == "whole-trace", got["scenario"]
    text = report_mod.to_markdown(got)
    head = text.split("\n## ", 1)[0]
    assert "The window is the whole trace" in head, head
    assert "Scenario window" not in head and "anchor" not in head.lower(), head
    # The startup the trace holds is described against it, as the platform's.
    assert w["startup"]["dur_ms"] == 1065.0, w["startup"]
    # `window: whole` in the config is the same window under the scenario's name.
    named, _ = _whole(scenario={"name": "adhoc", "window": "whole"})
    assert (named["window"]["ts_start"], named["window"]["ts_end"]) == (w["ts_start"], w["ts_end"])
    assert named["scenario"] == "adhoc" and named["window"]["defined_by"] == "whole", named["window"]
    # And the anchored report says none of it.
    assert "defined_by" not in report["window"], report["window"]


# --- a range of one trace (#1256) -------------------------------------------
#
# `analyze --range <start>..<end>`: a stretch someone spotted in Perfetto,
# given as raw trace nanoseconds or as milliseconds from the trace's start.
# The window is exactly that stretch, says so both ways, and looks for no
# anchor; the scenario's process and thresholds are the ones it is read with.

@check("range: the window is exactly the stretch asked for, in either form, with no anchor")
def _(report):
    from . import report as report_mod
    from .config import parse_range
    from .tp import TraceSession
    with tempfile.TemporaryDirectory() as tmp:
        trace = Path(tmp) / "range.perfetto-trace"
        trace.write_bytes(fixture.build())
        with TraceSession(trace, _binary) as tp:
            first = tp.query("SELECT start_ts FROM trace_bounds")[0]["start_ts"]
        cfg = Config(FIXTURE_CONFIG)
        cfg.range = parse_range("100ms..600ms")
        got = _analyze(trace, cfg)
        start, end = first + 100_000_000, first + 600_000_000
        cfg.range = parse_range(f"{start}..{end}")
        raw = _analyze(trace, cfg)
        cfg.range = parse_range("100ms..99999ms")
        try:
            _analyze(trace, cfg)
            outside = None
        except ConfigError as e:
            outside = str(e)
    w = got["window"]
    assert (w["ts_start"], w["ts_end"], w["duration_ms"]) == (start, end, 500.0), w
    assert w["defined_by"] == "range" and w["range"] == {
        "asked": "100ms..600ms", "start_ns": start, "end_ns": end,
        "start_ms": 100.0, "end_ms": 600.0}, w
    # Perfetto's own timestamps are the same stretch.
    assert (raw["window"]["ts_start"], raw["window"]["ts_end"]) == (start, end), raw["window"]
    assert raw["window"]["range"]["start_ms"] == 100.0, raw["window"]["range"]
    # The scenario's anchors are not looked for, and the end is walked back from.
    assert w["start_anchor"] is None and w["end_anchor"] is None, w
    assert (w["critical_path"] or {}).get("root", {}).get("by") == "main_thread", w
    assert got["scenario"] == "fixture" and got["window"]["process"] == "com.example.app", got
    head = report_mod.to_markdown(got).split("\n## ", 1)[0]
    assert f"{start} to {end} ns" in head and "100.0 to 600.0 ms" in head, head
    assert "Scenario window" not in head and "anchor" not in head.lower(), head
    # Not all inside the trace: refused, with where the trace runs.
    assert outside and "not all inside it" in outside and f"from {first} to" in outside, outside
    # And the anchored report says none of it.
    assert "defined_by" not in report["window"], report["window"]


@check("whole trace: app_init with no start of the process in the window is not checked, not silent")
def _(report):
    from . import report as report_mod
    got, _ = _whole(fixture.pool)
    by_id = {d["id"]: d for d in got["detectors"]}
    app_init = by_id["app_init"]
    assert app_init["checked"] is False and app_init["rows"] == [], app_init
    assert "no start of the app's process" in app_init["reason"], app_init["reason"]
    # The activity manager's records were there: only the window lacks what
    # the check reads, and `anr`, which reads the whole trace, looked.
    assert "activity records" not in app_init["reason"], app_init["reason"]
    assert by_id["anr"]["checked"] is True, by_id["anr"]
    text = report_mod.to_markdown(got)
    said = next(ln for ln in text.splitlines() if "what they read is not in this window" in ln)
    assert "`app_init`" in said and not said.startswith("> ⚠️"), said
    silent = next(ln for ln in text.splitlines() if ln.startswith("**Silent:**"))
    assert "app_init" not in silent, silent
    # A window that holds the start looks, as the fixture's own does.
    assert next(d for d in report["detectors"] if d["id"] == "app_init")["checked"] is True


@check("compare refuses the whole trace against a scenario's window")
def _(report):
    from . import compare as cmp_mod
    whole, _ = _whole()
    cmp = cmp_mod.build(report, whole, before_path="b.json", after_path="a.json")
    said = [w["text"] for w in cmp["warnings"] if w["id"] == "window"]
    assert cmp["comparable"] is False and said, cmp["warnings"]
    assert "by the config's start and end anchors before" in said[0] \
        and "as the whole trace" in said[0], said
    again = cmp_mod.build(whole, whole, before_path="b.json", after_path="a.json")
    assert again["comparable"] is True, again["warnings"]


@functools.cache
def _asleep_report(started: bool, wakings: bool = True) -> dict:
    """`fixture.asleep_before` under `window: whole`, once for each reading."""
    got, _ = _whole(functools.partial(fixture.asleep_before, started=started, wakings=wakings),
                    scenario={"name": "scroll", "window": "whole"})
    return got


@check("whole trace: a main thread asleep from before the recording is named so, "
       "not a process that did not exist (#1310)")
def _(report):
    """The kernel writes no state for a sleeping thread until it is woken.
    A main thread idle since before the recording has none until its first
    wake, 600 ms into the fixture's 1000: on AntennaPod's episode list the
    first 2.8 s of 11.1, and the report said the thread did not exist then
    and put it down to a process started inside the window or a hole in the
    recording. Neither: the process was there all along. The stretch is
    measured, named in the line and on the page, and counted as seen."""
    from . import report as report_mod
    from .pages import report_page
    from . import render as render_mod
    got = _asleep_report(False)
    b = got["window"]["main_thread"]
    assert b["asleep_before_ms"] == float(fixture.ASLEEP_WOKEN_MS), b
    assert round(b["accounted_ms"] + b["asleep_before_ms"], 2) == b["window_ms"] == 1000.0, b
    text = report_mod.to_markdown(got)
    line = next(ln for ln in text.splitlines() if ln.startswith("Main thread: "))
    assert line.endswith("· 60% asleep from before the recording"), line
    assert "did not exist" not in text and "accounted for" not in text, text[:1500]
    page = report_page.render(got)
    assert "asleep from before the recording" in page \
        and "no state of the main thread: asleep until its first wake" in page, page[-3000:]
    # `--window` says it beside the sums it is not in.
    said = render_mod.window_view(got)
    assert "Of the rest, asleep from before the recording: 600.0 ms" in said, said
    # Of several recordings, the median, as of every part of the budget.
    merged = report_mod.aggregate([got, got])["window"]["main_thread"]
    assert merged["asleep_before_ms"] == 600.0, merged
    # A thread asleep from before the recording that still has a stretch
    # with no state later: that is a hole, and the warning says only that.
    lines = render_mod._budget_lines({**b, "on_cpu": 0.0, "accounted_ms": 320.0,
                                      "accounted_pct": 32.0})
    assert lines[-1].startswith("> ⚠️ Only 92% of the window is accounted for on the main "
                                "thread, the 600 ms it slept from before the recording "
                                "included.") and "the recording has a hole there" in lines[-1] \
        and "did not exist" not in lines[-1], lines


@check("whole trace: a main thread whose process started inside the window did not exist "
       "before it, and the report says so as before (#1310)")
def _(report):
    """The same gap, read the other way: zygote forks the app 590 ms in, and
    the trace saw it. Its main thread did not exist before then, nothing is
    named asleep, and the warning is the one it always was."""
    from . import report as report_mod
    got = _asleep_report(True)
    b = got["window"]["main_thread"]
    assert "asleep_before_ms" not in b and b["accounted_pct"] == 41.0, b
    text = report_mod.to_markdown(got)
    assert "asleep from before the recording" not in text, text[:1500]
    assert "> ⚠️ Only 41% of the window is accounted for on the main thread. It did not " \
           "exist for the rest of it — the process started inside the window, or the " \
           "recording has a hole there" in text, text[:1500]


@check("whole trace: a main thread asleep from before the recording is named so when "
       "the trace holds no wakeup of it, its first state a switch in")
def _(report):
    """Some phones write no wakeup of a main thread at all, whatever the
    recording asks for, and its first state is then `Running` rather than a
    wait for a CPU. Switched in, it was runnable just before, so it was there
    and asleep until then: the same 600 ms, the same reading."""
    from . import report as report_mod
    got = _asleep_report(False, wakings=False)
    b = got["window"]["main_thread"]
    assert b["asleep_before_ms"] == float(fixture.ASLEEP_WOKEN_MS), b
    assert round(b["accounted_ms"] + b["asleep_before_ms"], 2) == b["window_ms"] == 1000.0, b
    text = report_mod.to_markdown(got)
    line = next(ln for ln in text.splitlines() if ln.startswith("Main thread: "))
    assert line.endswith("· 60% asleep from before the recording"), line
    assert "did not exist" not in text and "accounted for" not in text, text[:1500]
    # A process forked inside the window, with no wakeup either, still did
    # not exist before then.
    started = _asleep_report(True, wakings=False)
    b = started["window"]["main_thread"]
    assert "asleep_before_ms" not in b and b["accounted_pct"] == 41.0, b
    text = report_mod.to_markdown(started)
    assert "asleep from before the recording" not in text, text[:1500]
    assert "It did not exist for the rest of it — the process started inside the " \
           "window" in text, text[:1500]


# --- anr, anr_risk ---------------------------------------------------------

def _lowered_bar():
    """The fixture analysed with anr_risk's bar dropped to a fixture's size.

    The bar itself is the platform's and is checked at its shipped value below.
    What is checked here is everything else the detector does — merging,
    splitting, naming, the breakdown — on the only trace whose contents are
    known exactly. Costs one more pass over the fixture, which is the price of
    testing a five-second rule on a one-second scenario.
    """
    with tempfile.TemporaryDirectory() as tmp:
        trace = Path(tmp) / "lowered.perfetto-trace"
        trace.write_bytes(fixture.build())
        return _analyze(trace, Config({
            **FIXTURE_CONFIG,
            "detectors": {"anr_risk": {"min_stall_ms": 100}},
        }))


@check("a block still running when the trace stopped is the longest one, not a zero")
def _(report):
    # trace_processor gives an unfinished slice dur = -1, and the window view
    # used to fold that to zero with MAX(dur, 0). The effect was not a rounding
    # error: on a real freeze the main thread sat in ART's contention slice for
    # twenty seconds, the lock was never released, the slice never closed, and
    # every detector in the report saw nothing at all. The worst thing in the
    # trace was the one thing invisible in it.
    #
    # The fixture's `StuckForever` opens such a slice 60 ms before the window
    # closes and never ends it. Sixty is the whole of what is left of the
    # window, which is the reading being pinned: an open slice runs to the
    # edge.
    row = next(r for r in rows(report, "monitor_contention")
               if r["location"] == "StuckForever")
    assert row["max_ms"] == 60.0, row
    assert row["count"] == 1, row


@check("a finished block beside it keeps the length it actually had")
def _(report):
    # The other half of the same claim. Reading an open slice to the window's
    # edge must not stretch the ones that ended on their own.
    row = next(r for r in rows(report, "monitor_contention")
               if r["location"] == "main")
    assert row["max_ms"] == 30.0, row
    assert row["total_ms"] == 42.0, row


@check("anr: the record the system wrote, with its own subject")
def _(report):
    found = rows(report, "anr")
    assert len(found) == 1, found
    row = found[0]
    assert row["location"] == fixture.ANR_SUBJECT, row
    # The platform's own id, so this report and a `dumpsys dropbox` entry off
    # the device can be matched to each other by hand.
    assert fixture.ANR_UUID in row["detail"], row["detail"]


@check("anr: the report's tile of a recorded freeze shows no figure, and a check that measured one keeps it")
def _(report):
    """#1524: a recorded ANR has no duration in the trace, and its tile
    showed "0.0 ms", a freeze that took no time. The figure is a
    measurement or nothing, as the start page's board already had it."""
    from . import plain
    from .pages import report_page
    page = report_page.render(report)
    tile = page.split('id="check-anr"', 1)[1].split("</article>", 1)[0]
    assert "0.0 ms" not in tile and 'class="n-big"' not in tile, tile
    # Its reason once on the tile, in the sentence that says what the
    # system recorded; the tick still hands it to the agent, unseen.
    shown = tile.split('<details class="more"', 1)[0]
    text = re.sub(r"<[^>]+>", "", shown)
    assert text.count(fixture.ANR_SUBJECT) == 1 and 'class="num-row"' not in shown, text
    board = {c["id"]: c for c in report_page.board(plain.annotate(report))}
    assert board["anr"]["figure"] == "", board["anr"]
    measured = page.split('id="check-main_thread_block"', 1)[1].split("</article>", 1)[0]
    assert re.search(r'class="n-big">\d+(\.\d+)?(&nbsp;| )m?s<', measured), measured


@check("anr: a record whose counter carries no pid is still ours")
def _(report):
    # The counter is named either `ErrorId:<process> <pid>#<uuid>` or, on
    # older platforms, `ErrorId:<process>#<uuid>` — and the stdlib can only
    # read a pid out of the first. The fixture writes the second, which is
    # what an Android 13 phone produced: no pid, no upid, and a detector
    # joining on either finds nothing while the record sits in plain sight.
    found = rows(report, "anr")
    assert len(found) == 1, found
    assert found[0]["location"] == fixture.ANR_SUBJECT, found[0]


@check("anr: another application's freeze is not ours")
def _(report):
    for row in rows(report, "anr"):
        assert "other app" not in row["location"], row
        assert fixture.OTHER_UUID not in row["detail"], row


@check("anr: a record outside the scenario window is still a record")
def _(report):
    # The one decision this detector makes differently from every other: it
    # reads the whole trace. An ANR fires five seconds after the event that
    # could not be served, and a cold start's window closes at the first
    # frame — clip this to the window and it is absent from nearly every trace
    # that contains one, which reads as "no freeze".
    row = rows(report, "anr")[0]
    assert "after the window" in row["detail"], row["detail"]
    window_end_ms = 1105
    expected = fixture.ANR_AT_MS - window_end_ms
    assert f"{expected}" in row["detail"], (row["detail"], expected)


# --- io_wait ---------------------------------------------------------------

@check("io_wait: the main thread waiting for a block device is found")
def _(report):
    # The headline case, and the one no other detector can reach: there is no
    # slice, no CPU time and nothing to profile. 60 ms planted at ms 200.
    row = one_row(report, "io_wait", "m.example.app")
    assert row["total_ms"] == 60.0, row
    assert row["detail"] == "main", (
        f"the main thread has to be marked as such — a background thread "
        f"waiting on the disk is a different sentence: {row}")


@check("io_wait: uninterruptible sleep is not the signal, the disk is")
def _(report):
    # OtherBlocked spends 400 ms in state D and the kernel does not call it
    # io_wait: it is parked in the kernel for some other reason. A detector
    # matching on the state alone would report a thread waiting for a disk it
    # never touched — and it would outrank every real finding here, being the
    # longest such interval in the fixture.
    got = locations(report, "io_wait")
    assert "OtherBlocked" not in got, (
        f"400 ms of non-disk uninterruptible sleep reached the answer: {got}")
    assert "DiskWaiter" in got, got


@check("io_wait: the waits are counted, not merged")
def _(report):
    # Three separate parks of 150, 90 and 60 ms. A reader picks the next step
    # from whether this was one long stall or many small ones, so the count
    # and the largest have to survive alongside the total.
    row = one_row(report, "io_wait", "DiskWaiter")
    assert (row["count"], row["total_ms"], row["max_ms"]) == (3, 300.0, 150.0), row


@check("io_wait: does not repeat what the other state detectors already say")
def _(report):
    # Three detectors read thread_state and they must not answer each other's
    # question. `runnable_starvation` is state R — ready and held off by the
    # scheduler. `uninstrumented_cpu` is Running with nothing instrumented.
    # This one is D, where the thread burns no CPU at all and is not ready
    # either, so a thread found here has no business in either of those.
    waiting = set(locations(report, "io_wait"))
    for other in ("runnable_starvation", "uninstrumented_cpu"):
        overlap = waiting & set(locations(report, other))
        assert not overlap, (
            f"{other} and io_wait both claim {overlap}, so one of them is "
            f"answering the other's question")


@check("anr_risk: silent at the bar the platform sets")
def _(report):
    # Five seconds cannot happen inside a one-second scenario, and a detector
    # that found one anyway would be measuring something other than what it
    # says. The rest of its behaviour is checked below with the bar lowered.
    assert rows(report, "anr_risk") == [], rows(report, "anr_risk")


@check("anr_risk: an idle moment ends the stretch, and the anchor does not span it")
def _(report):
    # The fixture's main thread sleeps 800..860, and 845..850 of that has no
    # slice open below `AppStart`. The looper reached the queue there: a
    # pending event would have been served, and no ANR would have fired.
    #
    # `AppStart` runs straight across that moment at depth 0. Counting depth 0
    # would join the two halves into one 1005 ms stretch — the whole scenario,
    # on any project that has an anchor, which is every project this tool asks
    # to add one. Two rows is the proof that depth 0 is not evidence.
    found = _lowered_bar()
    got = rows(found, "anr_risk")
    assert len(got) == 2, [(r["location"], r["max_ms"]) for r in got]
    longest = max(r["max_ms"] for r in got)
    assert longest < 1000, (longest, "the anchor was counted as a stretch")


@check("anr_risk: the breakdown adds up to the stretch it describes")
def _(report):
    # `detail` splits the longest stretch into time on a CPU, time waiting for
    # one, and the rest. A reader picks the next detector from that split, so
    # the three parts have to be the stretch and not merely near it.
    row = max(rows(_lowered_bar(), "anr_risk"), key=lambda r: r["max_ms"])
    parts = [float(p.strip().split(" ")[0]) for p in row["detail"].split("·")[:3]]
    assert abs(sum(parts) - row["max_ms"]) <= 0.3, (parts, row["max_ms"])


@logic("the trace config asks for the frame timeline, and parses")
def _(report):
    # frame_jank has exactly one source, and it is off unless the config asks.
    # A detector nobody can ever trigger is worse than no detector.
    from .runner import trace_config
    text = trace_config("com.example.app", 12000, ["view", "gfx"], 65536)
    assert "android.surfaceflinger.frametimeline" in text, text

    # Perfetto reads this as protobuf text format, where a comment is `#`.
    # A `--` in here parses as SQL nowhere and as a syntax error on the
    # device — every capture fails, and the message points at the config
    # rather than at whoever wrote the sentence.
    assert "--" not in text, "a SQL comment in a protobuf text config"
    opens = text.count("{") - text.count("{{")
    assert opens == text.count("}") - text.count("}}"), "unbalanced braces"
    assert "{{" not in text and "}}" not in text, \
        "a doubled brace survived str.format"


@logic("the trace config asks for ftrace's compact sched, which keeps the kernel's flags "
       "with each wakeup (#1336)")
def _(report):
    """The critical path reads whether a wakeup came from an interrupt off
    those flags (`irq_context`), and guesses where a recording has none.
    Only the compact form carries them."""
    from google.protobuf import text_format
    from perfetto.protos.perfetto.trace import perfetto_trace_pb2 as pb
    from .runner import DEFAULT_CATEGORIES, trace_config
    cfg = text_format.Parse(trace_config("com.example.app", 12000, DEFAULT_CATEGORIES, 65536),
                            pb.TraceConfig())
    ftrace = [ds.config.ftrace_config for ds in cfg.data_sources
              if ds.config.name == "linux.ftrace"]
    assert len(ftrace) == 1 and ftrace[0].compact_sched.enabled, ftrace


@logic("a pipe in a cell does not shift the table")
def _(report):
    # A slice name is whatever someone passed to trace{}, and one pipe in it
    # used to move every column of that row one to the right — in a table an
    # agent reads as data. Two of the five renderers this replaced escaped it
    # and three did not, which is what having five of them costs.
    from . import table
    rows = [{"location": "a|b", "count": 1}]
    line = table.render(rows).splitlines()[-1]
    assert line.count("|") == 3 + 1, f"the pipe was not escaped: {line}"
    assert "a\\|b" in line, line

    # And the same through the Marker Report, which is where it would show up.
    from .report import to_markdown
    text = to_markdown({
        "window": {"duration_ms": 1.0}, "trace": "t",
        "summary": {"detectors_run": 1, "detectors_fired": 1, "fired_ids": ["d"]},
        "detectors": [{"id": "d", "title": "T", "why": "", "params": {},
                       "params_source": "default", "error": None,
                       "rows": [{"location": "a|b", "self_ms": 1.0}]}],
    })
    assert "a\\|b" in text, text


@logic("doctor: a check that breaks fails itself, and says which kind of not")
def _(report):
    """`run` caught AssertionError and nothing else.

    A check is ordinary Python over a report — it indexes dicts, reads files,
    builds temp trees. Any of that can raise something that is not an
    assertion, and that exception went all the way up to `cmd_doctor`, which
    prints "could not run" and "The environment is broken. Until this is
    fixed, no report from it can be trusted" — on a machine where every other
    check would have passed, and without naming the one that did not.

    Each check fails on its own now, and the two kinds of failure are told
    apart: the claim not holding is the pipeline's problem, the check raising
    is the check's, and they are fixed in different places.
    """
    from . import selftest as st

    def passes(_report):
        pass

    def claims(_report):
        assert 1 == 2, "120 ms became 240 ms"

    def bare(_report):
        assert "x" in []

    def breaks(_report):
        {"a": 1}["b"]

    out = dict(st.run_checks({}, [("passes", passes), ("claims", claims),
                                  ("bare", bare), ("breaks", breaks)]))
    assert out["passes"] is None, out["passes"]
    assert out["claims"] == "120 ms became 240 ms", out["claims"]
    # A bare assert carries no message; an empty string reads as "passed".
    assert out["bare"] and "assertion failed at selftest.py:" in out["bare"], out["bare"]
    assert out["breaks"] and out["breaks"].startswith(
        "the check itself raised KeyError at selftest.py:"), out["breaks"]
    # And the run went on: one broken check is one failure, not none of them.
    assert sum(1 for why in out.values() if why) == 3, out


@logic("doctor: a check the sandbox does not let run is a skip, and only that one")
def _(report):
    """Cursor's sandbox refuses a `.cursor/` it did not make. A check that
    writes one says so there and is not a failure; the same refusal anywhere
    else, or another error there, still is.

    Both environments are named here rather than set: the one doctor runs in
    may carry another agent's marks, and Codex's, which `sandbox.host()`
    reads first, failed this check whenever Codex ran doctor (#700)."""
    from . import selftest as st
    cursor = {"CURSOR_SANDBOX": "seatbelt"}

    def refused_in(env):
        def refused(_report):
            with st._cursor_may_refuse(env):
                raise PermissionError(1, "Operation not permitted", "/tmp/x/.cursor")
        return refused

    def other(_report):
        with st._cursor_may_refuse(cursor):
            raise PermissionError(1, "Operation not permitted", "/tmp/x/.idea")

    inside = dict(st.run_checks({}, [("refused", refused_in(cursor)), ("other", other)]))
    outside = dict(st.run_checks({}, [("refused", refused_in({}))]))
    assert st.skipped(inside["refused"]) and "Cursor's sandbox" in inside["refused"], inside
    assert inside["other"] and not st.skipped(inside["other"]), inside
    assert outside["refused"] and not st.skipped(outside["refused"]), outside


@logic("doctor: what a check prints stays out of the run hosting it, stderr too")
def _(report):
    """The self-check's own noise, on the terminal of whoever ran `init`.

    Several checks feed the CLI a trace that is not there and assert the exit
    code is 2. The error proving it goes to stderr, and only stdout was
    redirected — so `echolot init`, which ends in `doctor -q`, printed
    `error: no such trace: nosuch.perfetto-trace` four times in the middle of
    installing a layer that was fine. On a terminal a deliberate error looks
    exactly like a real one.
    """
    import contextlib
    import io
    import sys

    from . import selftest as st

    def noisy(_report):
        print("the layer went into /tmp/nowhere")
        print("error: no such trace: nosuch.perfetto-trace", file=sys.stderr)

    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        results = st.run_checks({}, [("noisy", noisy)])
    assert results == [("noisy", None)], results
    assert not out.getvalue(), f"stdout leaked: {out.getvalue()!r}"
    assert not err.getvalue(), f"stderr leaked: {err.getvalue()!r}"


@logic("doctor: a check runs without the device ANDROID_SERIAL names, and the variable is back after")
def _(report):
    """`ANDROID_SERIAL` is adb's own variable, and anyone with two devices
    attached exports it. A check that fakes `adb devices` drove a round that
    picks its device as gradle does, so the variable won over the fake list:
    the check failed whenever it was set, and `init` and the page with it,
    which then refused every check (#1120). The run clears it for its
    checks, whichever is written next."""
    from . import selftest as st

    seen = []

    def reads(_report):
        seen.append(os.environ.get("ANDROID_SERIAL"))
        os.environ["ANDROID_SERIAL"] = "set-by-a-check"

    before = os.environ.get("ANDROID_SERIAL")
    os.environ["ANDROID_SERIAL"] = "0123456789ABCDEF"
    try:
        results = st.run_checks({}, [("reads", reads)])
        after = os.environ.get("ANDROID_SERIAL")
    finally:
        if before is None:
            os.environ.pop("ANDROID_SERIAL", None)
        else:
            os.environ["ANDROID_SERIAL"] = before
    assert results == [("reads", None)], results
    assert seen == [None], f"the check saw ANDROID_SERIAL={seen[0]!r}"
    assert after == "0123456789ABCDEF", f"after the run: {after!r}"


@logic("reflect: a word after `echolot` is not a subcommand")
def _(report):
    """The readers and the facts disagreed on what counts as a call.

    `facts` filters the match against the verbs the parser registers, and says
    at length why: a real report once counted `ran`, `call`, `calls` and
    `without` as subcommands, and its "By subcommand" line read like a
    sentence. The Claude Code reader had a second regex beside it with no such
    filter, so `echo "echolot never ran here"` put `never` in the count a
    session is listed by — and made a session that never touched the tool the
    newest candidate to reflect on.
    """
    from .reflect import claude_code
    from .reflect import facts as facts_mod
    from .reflect.model import Call, Session

    assert facts_mod.subcommands('echo "echolot never ran here" && ls') == []
    assert facts_mod.subcommands(
        "cd x && echolot doctor -q && echolot analyze t.perfetto-trace") == \
        ["doctor", "analyze"]
    assert facts_mod.subcommands("echolot --help") == ["help"]
    # A heredoc body is the config being written, not calibrate being run.
    assert facts_mod.subcommands(
        "cat > echolot.yml <<EOF\necholot calibrate a b\nEOF") == []

    def session(*commands):
        s = Session(id="s", agent="claude-code")
        s.calls = [Call(id=str(i), ts="", tool="Bash", input={}, command=c)
                   for i, c in enumerate(commands)]
        return s

    prose = session('echo "echolot was never run in this session"')
    assert claude_code.echolot_subcommands(prose) == [], \
        claude_code.echolot_subcommands(prose)
    assert not claude_code.involves_echolot(prose), \
        "a session that only talked about the tool is not one to reflect on"
    real = session("echolot doctor", "echolot analyze x.perfetto-trace")
    assert claude_code.echolot_subcommands(real) == ["doctor", "analyze"]
    assert claude_code.involves_echolot(real)


@logic("names: a marker the agent placed comes back under the name it was given")
def _(report):
    """The tool folded away the distinction it had asked the agent to make.

    `names.across_builds` collapses digits so an inventory of a real trace does not run to
    thousands of rows: `worker-2` and `worker-5` are one pool, a tid inside a
    lock note is noise. Every number it folds is one the runtime chose.

    A marker is the opposite case. The agent writes the digits itself, to tell
    two things apart, and `mark` is the tool telling it to. On a real hunt an
    agent bracketed the two rungs of a migration ladder as
    `AGENTTMP_fill_v4` and `AGENTTMP_fill_v6` — and `names` handed back one
    row, `AGENTTMP_fill_v# · N=2 · 1447 ms`. One stage that happens twice is
    an ordinary thing to see. Two rungs where the second repeats the first is
    the bug it was hunting, worth ~300 ms, and it went unreported in all three
    runs of that experiment.

    So the folding stops at the instrumentation prefix, and only there.
    """
    from .main import group_families
    from .mark import DEFAULT_PREFIX
    from .names import across_builds

    # What the runtime numbered still folds — that is what `across_builds` is for.
    assert across_builds("DefaultDispatcher-worker-2") == \
        across_builds("DefaultDispatcher-worker-5"), "the pool stopped folding"
    assert across_builds("DefaultDispatcher-worker-2", keep=DEFAULT_PREFIX) == \
        across_builds("DefaultDispatcher-worker-5", keep=DEFAULT_PREFIX), \
        "the prefix rule folded something it does not own"

    # What the agent numbered does not.
    a, b = DEFAULT_PREFIX + "fill_v4", DEFAULT_PREFIX + "fill_v6"
    assert across_builds(a) == across_builds(b), "the fixture no longer reproduces the fold"
    assert across_builds(a, keep=DEFAULT_PREFIX) == a, across_builds(a, keep=DEFAULT_PREFIX)
    assert across_builds(a, keep=DEFAULT_PREFIX) != across_builds(b, keep=DEFAULT_PREFIX), \
        "two markers the agent numbered apart still come back as one"

    # And through the grouping `names` actually prints, which is where it bit.
    rows = [
        {"name": a, "thread": "main", "n": 1, "total_ns": 1_100_000_000},
        {"name": b, "thread": "main", "n": 1, "total_ns": 347_000_000},
        {"name": "DefaultDispatcher-worker-2", "thread": "w2", "n": 3, "total_ns": 5_000_000},
        {"name": "DefaultDispatcher-worker-5", "thread": "w5", "n": 4, "total_ns": 6_000_000},
    ]
    folded = group_families(rows, {}, {}, keep=None)
    kept = group_families(rows, {}, {}, keep=DEFAULT_PREFIX)
    assert len(folded) == 2, sorted(folded)
    assert sorted(kept) == [a, b, "DefaultDispatcher-worker-#"], sorted(kept)
    assert kept[a]["ns"] == 1_100_000_000 and kept[b]["ns"] == 347_000_000, (
        "the two rungs came back merged, which is the whole failure")


@logic("compare: a pipe does not shift either of its tables")
def _(report):
    """`compare` printed the sixth hand-rolled markdown table.

    `table` exists because there were five, three column orders and two of
    them not escaping `|`. This file assembled its own header, its own
    separator and its own `_escape` — and the second table, the one listing
    detectors that changed state, escaped nothing at all.
    """
    from . import compare as cmp_mod

    def side(moved_ms, quiet_rows):
        return {"schema": 1, "trace": "t", "window": {"duration_ms": 100.0},
                "summary": {"detectors_run": 2, "detectors_fired": 1,
                            "fired_ids": ["d|x"]},
                "detectors": [
                    {"id": "d|x", "title": "T", "why": "", "params": {},
                     "params_source": "default", "error": None,
                     "rows": [{"location": "a|b", "total_ms": moved_ms}]},
                    {"id": "q|t", "title": "Q", "why": "", "params": {},
                     "params_source": "default", "error": None,
                     "rows": quiet_rows},
                ]}

    text = cmp_mod.to_markdown(cmp_mod.build(
        side(10.0, []), side(300.0, [{"location": "z", "total_ms": 9.0}]),
        before_path="before.json", after_path="after.json"))
    # the moved table: the location and the detector id
    assert "a\\|b" in text, text
    assert "d\\|x" in text, text
    # and the one below it, which never escaped anything
    assert "## Detectors that changed state" in text, text
    assert "q\\|t" in text, text
    # An escaped pipe is not a cell boundary: every body row of both tables
    # has to come out with the column count its header declared.
    for line in text.splitlines():
        if line.startswith("|") and set(line) - set("|- "):
            assert line.replace("\\|", "").count("|") in (4, 8), line


@logic("one way to say how long ago, on every screen that says it")
def _(report):
    """`status` and `hunt --show` print this one under the other.

    They were two copies of the same eleven lines — the same three thresholds,
    the same four spellings — in two files that cannot import each other,
    because `state` already imports `hunt`. Nothing compared them, so editing
    one would have made the two lines disagree in silence.
    """
    import time
    from . import hunt as hunt_mod
    from . import when

    now = time.time()
    assert when.ago(None) == "never"
    assert when.ago(now - 30) == "30s ago"
    assert when.ago(now - 3600) == "60m ago"
    assert when.ago(now - 86400) == "24h ago"
    assert when.ago(now - 86400 * 3) == "3d ago"
    assert when.iso_epoch(None) is None and when.iso_epoch("not a date") is None
    assert when.iso_epoch("2020-01-01T00:00:00Z") == \
        when.iso_epoch("2020-01-01T00:00:00+00:00")
    # One definition, reached from both, rather than two that happen to agree.
    assert hunt_mod._ago is when.ago, "hunt has grown its own copy again"
    assert hunt_mod._epoch is when.iso_epoch, "and its own parse"


@logic("a table keeps the columns it knows in order, and shows the rest")
def _(report):
    from . import table
    # Registered columns first, in the order the report declares them; a
    # column a detector invented follows rather than disappearing.
    rows = [{"detail": "d", "invented": 7, "location": "x"}]
    cols = table.columns(rows, order=["location", "detail"])
    assert cols == ["location", "detail", "invented"], cols
    assert table.columns(rows, order=["location"], skip=["invented"]) \
        == ["location", "detail"], "skip drops a column entirely"
    assert table.render([]) == "_empty_"


@logic("analyze: a relative -o is taken from the config's directory")
def _(report):
    from .main import _out_dir
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp).resolve()
        (root / "echolot.yml").write_text("project:\n  process: app\n", encoding="utf-8")
        cfg = Config.load(root / "echolot.yml")
        assert _out_dir(".echolot/out", cfg) == root / ".echolot" / "out"
        assert _out_dir("/abs/elsewhere", cfg) == Path("/abs/elsewhere")
        # an in-memory config has no directory: cwd it is, as before
        assert _out_dir(".echolot/out", Config({})) == Path(".echolot/out")


@logic("a config kept in a folder of the project is the project's, for its run log and reports")
def _(report):
    import argparse
    from .main import _out_dir
    from .project import resolve
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp).resolve()
        (root / ".git").mkdir()
        (root / ".echolot").mkdir()
        (root / "echolot.yml").write_text("project:\n  process: app\n", encoding="utf-8")
        (root / ".echolot" / "try.yml").write_text("project:\n  process: app\n", encoding="utf-8")
        found = resolve(argparse.Namespace(config=".echolot/try.yml"), here=root)
        # #1132: its folder made a project of its own, `.echolot/.echolot/`
        assert (found.folder, found.config) == (root, root / ".echolot" / "try.yml"), found
        assert _out_dir(".echolot/out", Config.load(found.config)) == root / ".echolot" / "out"


# --- local.yml -------------------------------------------------------------

def _write_pair(root: Path, project: str, local: str | None) -> Path:
    path = root / "echolot.yml"
    path.write_text(project, encoding="utf-8")
    if local is not None:
        (root / "local.yml").write_text(local, encoding="utf-8")
    return path


@logic("local.yml: overrides precisely, without wiping its section neighbours")
def _(report):
    with tempfile.TemporaryDirectory() as tmp:
        path = _write_pair(
            Path(tmp),
            "project:\n  process: com.example.app\n"
            "runner:\n  iterations: 5\n  duration_ms: 12000\n",
            "runner:\n  device: ABC123\n  duration_ms: 9000\n")
        cfg = Config.load(path)

    assert cfg.local_path is not None, "the adjacent local.yml was not picked up"
    assert cfg.runner["duration_ms"] == 9000, "the local value did not override"
    assert cfg.runner["device"] == "ABC123", "the local value was not added"
    # The merge is recursive: a whole section is never swapped out.
    assert cfg.runner["iterations"] == 5, "a section neighbour was wiped"
    assert cfg.process == "com.example.app", "another section was wiped"


@logic("local.yml: its absence alongside is normal, not an error")
def _(report):
    with tempfile.TemporaryDirectory() as tmp:
        cfg = Config.load(_write_pair(
            Path(tmp), "project:\n  process: com.example.app\n", None))
    assert cfg.local_path is None
    assert cfg.process == "com.example.app"


@logic("local.yml: named explicitly and missing is an error, not silence")
def _(report):
    with tempfile.TemporaryDirectory() as tmp:
        path = _write_pair(Path(tmp), "project:\n  process: x\n", None)
        try:
            Config.load(path, Path(tmp) / "no-such-file.yml")
        except ConfigError:
            return
    raise AssertionError("stayed quiet about a missing file named explicitly")


# --- the run log ------------------------------------------------------------

@logic("the run log goes to the project, not to wherever the command was typed")
def _(report):
    """Everything a run leaves behind follows the config. This did not.

    `analyze` is called from wherever the traces are — inside a
    macrobenchmark's output directory, named after a build variant and a
    device model. The report follows the config, and so does the open
    investigation, both deliberately. The run log was resolved against the
    working directory while every reader looks under the project, so the two
    could not meet: `status` said "doctor: never run here" on a project where
    doctor had just passed, and `reflect` saw only the runs that happened to
    be typed in the right place.

    From inside the project, that is. A draft config kept outside it, in a
    scratch directory, is no project: the line stays where the command ran.
    """
    import json

    from .main import main

    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        project = root / "proj"
        elsewhere = project / "bench" / "build" / "outputs" / "x"
        elsewhere.mkdir(parents=True)
        config = _write_pair(project, "project:\n  process: com.example.app\n"
                                      "scenario:\n  name: firstLaunch\n", None)

        here = Path.cwd()
        # The recorder is what is under test, so it has to be on. pytest turns
        # it off for every test in the suite — no test may append to whatever
        # run log it happens to run beside — and this one writes into a
        # temporary directory that is about to go away.
        quiet = os.environ.pop("ECHOLOT_NO_RECORD", None)
        try:
            os.chdir(elsewhere)
            # Its own scope: this runs inside the doctor run that hosts it,
            # and neither the facts nor the project may leak into that line.
            # Called outside the assert: under `python -O` an assert is not
            # evaluated at all, and the run this check is about never happens.
            with recorder.isolated():
                code = main(["status", "-c", str(config)])
        finally:
            os.chdir(here)
            if quiet is not None:
                os.environ["ECHOLOT_NO_RECORD"] = quiet

        assert code == 0, f"`status` exited {code}"
        stray = list((project / "bench").rglob("runs.jsonl"))
        assert not stray, f"the run log was left in the working directory: {stray}"

        landed = project / recorder.LOG_FILE
        assert landed.exists(), (
            "nothing was written under the project the config names — "
            "`status` there would report the run as never having happened")

        entry = json.loads(landed.read_text(encoding="utf-8").splitlines()[-1])
        assert entry["cmd"] == "status", entry
        # Where the command ran is still a fact, and a useful one. It is a
        # different question from where the log lives, and the two had one
        # answer between them.
        assert Path(entry["cwd"]).resolve() == elsewhere.resolve(), (
            f"the working directory stopped being recorded: {entry['cwd']}")


# --- the repository, scanned -------------------------------------------------

def _android_repo(root: Path) -> None:
    """An app with two flavours and a benchmark build type, and a macrobenchmark."""
    (root / "build.gradle").write_text("", encoding="utf-8")
    app = root / "app"
    (app / "src/main/java/com/example/app").mkdir(parents=True)
    (app / "build.gradle").write_text(
        "publishing { defaultConfig { other = true } }\n"
        "android {\n"
        "  defaultConfig { applicationId = \"com.example.app\"\n"
        "    signingConfig signingConfigs.debug }\n"
        "  productFlavors { beta { applicationIdSuffix = \".beta\" }\n prod { } }\n"
        "  buildTypes { debug { debuggable = true }\n"
        "    benchmark { initWith release; debuggable = false; profileable = true } }\n"
        "}\n", encoding="utf-8")
    (app / "src/main/AndroidManifest.xml").write_text(
        '<manifest xmlns:android="http://schemas.android.com/apk/res/android">'
        '<application><activity android:name=".MainActivity"><intent-filter>'
        '<action android:name="android.intent.action.MAIN" />'
        '<category android:name="android.intent.category.LAUNCHER" />'
        '</intent-filter></activity></application></manifest>\n', encoding="utf-8")
    (app / "src/main/java/com/example/app/App.kt").write_text("class App\n", encoding="utf-8")
    bench = root / "benchmark"
    (bench / "src/main/java").mkdir(parents=True)
    (bench / "build.gradle").write_text(
        "plugins { id 'com.android.test' }\n"
        "android { productFlavors { beta { } }\n buildTypes { benchmark { } } }\n", encoding="utf-8")
    (bench / "src/main/java/StartupBenchmark.kt").write_text(
        "package com.example.benchmark\n"
        "import androidx.benchmark.macro.junit4.MacrobenchmarkRule\n"
        "class StartupBenchmark {\n"
        "  @Test\n  fun startup() = rule.measureRepeated(packageName = \"com.example.app.beta\",\n"
        "    metrics = listOf(StartupTimingMetric(), TraceSectionMetric(\"home_shown\"))) {}\n"
        "}\n", encoding="utf-8")


def _apps_with_shared_benchmark(root: Path, *, apps: tuple[str, ...] = ("one", "two")) -> None:
    """Two apps, `:app-one` and `:app-two`, and a startup benchmark that each
    app's test module runs from an abstract class of a shared library, the
    shape of a repository of several apps (#1104). The settings include the
    apps named in `apps`. The test modules apply a convention plugin of
    `build-logic` whose filter builds their variants only with
    `-Pbenchmark=true`."""
    files = {
        "settings.gradle.kts": 'pluginManagement { includeBuild("build-logic") }\n'
                               "include(" + ", ".join(f'":app-{a}", ":app-{a}:benchmarks"' for a in apps)
                               + ', ":benchmarks")\n',
        "build.gradle.kts": "",
        "gradle/libs.versions.toml": '[plugins]\nexample-benchmark = { id = "com.example.benchmark" }\n',
        "build-logic/build.gradle.kts": (
            "plugins { `kotlin-dsl` }\n"
            "gradlePlugin {\n  plugins {\n    register(\"benchmark\") {\n"
            "      id = \"com.example.benchmark\"\n      implementationClass = \"BenchmarkConventionPlugin\"\n"
            "    }\n  }\n}\n"),
        "build-logic/src/main/kotlin/BenchmarkConventionPlugin.kt": (
            "import org.gradle.api.Plugin\nimport org.gradle.api.Project\n\n"
            "class BenchmarkConventionPlugin : Plugin<Project> {\n"
            "  override fun apply(target: Project): Unit = with(target) {\n"
            "    pluginManager.apply(\"com.android.test\")\n"
            "    androidComponents {\n"
            "      // They double the build: built when asked for.\n"
            "      if (!isBenchmarkEnabled()) {\n"
            "        beforeVariants { variant -> variant.enable = false }\n"
            "      }\n    }\n  }\n}\n"),
        "build-logic/src/main/kotlin/BenchmarkProperty.kt": (
            "import org.gradle.api.Project\n\n"
            "internal fun Project.isBenchmarkEnabled(): Boolean =\n"
            "  providers.gradleProperty(\"benchmark\").map(String::toBoolean).getOrElse(false) ||\n"
            "    providers.gradleProperty(\"android.injected.invoked.from.ide\").isPresent\n"),
        "benchmarks/build.gradle.kts": (
            "plugins { id(\"com.android.library\") }\nandroid { namespace = \"com.example.benchmarks\" }\n"),
        "benchmarks/src/main/kotlin/com/example/benchmarks/BaseStartupBenchmarks.kt": (
            "package com.example.benchmarks\n\n"
            "import androidx.benchmark.macro.junit4.MacrobenchmarkRule\n"
            "import org.junit.Rule\nimport org.junit.Test\n\n"
            "/** A cold start, for the test module of each app to extend. */\n"
            "abstract class BaseStartupBenchmarks {\n"
            "  @get:Rule\n  val rule = MacrobenchmarkRule()\n\n"
            "  @Test\n  fun startup() = rule.measureRepeated(\n"
            "    packageName = InstrumentationRegistry.getArguments().getString(\"targetAppId\")!!,\n"
            "    metrics = listOf(StartupTimingMetric()),\n"
            "    startupMode = StartupMode.COLD,\n"
            "  ) {\n    pressHome()\n    startActivityAndWait()\n  }\n}\n"),
    }
    for a in ("one", "two"):
        files |= {
            f"app-{a}/build.gradle.kts": (
                "plugins { id(\"com.android.application\") }\n"
                f"android {{\n  namespace = \"com.example.{a}\"\n"
                f"  defaultConfig {{ applicationId = \"com.example.{a}\" }}\n}}\n"),
            f"app-{a}/src/main/AndroidManifest.xml": (
                '<manifest xmlns:android="http://schemas.android.com/apk/res/android"><application>'
                '<activity android:name=".MainActivity"><intent-filter>'
                '<action android:name="android.intent.action.MAIN" />'
                '<category android:name="android.intent.category.LAUNCHER" />'
                '</intent-filter></activity></application></manifest>\n'),
            f"app-{a}/src/main/kotlin/com/example/{a}/MainActivity.kt": f"package com.example.{a}\n\nclass MainActivity\n",
            f"app-{a}/benchmarks/build.gradle.kts": (
                "plugins { alias(libs.plugins.example.benchmark) }\n"
                f"android {{\n  namespace = \"com.example.{a}.benchmarks\"\n  targetProjectPath = \":app-{a}\"\n}}\n"
                "dependencies { implementation(projects.benchmarks) }\n"),
            f"app-{a}/benchmarks/src/main/kotlin/com/example/{a}/benchmarks/StartupBenchmarks.kt": (
                f"package com.example.{a}.benchmarks\n\n"
                "import androidx.test.ext.junit.runners.AndroidJUnit4\n"
                "import com.example.benchmarks.BaseStartupBenchmarks\n"
                "import org.junit.runner.RunWith\n\n"
                "@RunWith(AndroidJUnit4::class)\nclass StartupBenchmarks : BaseStartupBenchmarks()\n"),
        }
    for rel, text in files.items():
        path = root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")


@logic("scan: a benchmark kept in an abstract class of a shared library runs in each app's test module, "
       "and a variant built only with a Gradle property is drafted with it")
def _(report):
    """A repository of two apps kept its startup benchmark in `abstract
    class BaseStartupBenchmarks` of a library, and each app's test module
    ran it as `class StartupBenchmarks : BaseStartupBenchmarks()`. `scan`
    took every source with `MacrobenchmarkRule` in it, so it drafted the
    library, a module with no test to run, with a filter on a class that
    cannot run, and never named the modules that do (#1104). A class that
    cannot run is not drafted now; the classes that extend it and run are,
    each in its module, and of several the one whose targetProjectPath is
    the app read comes first. Their convention plugin turns every variant
    off unless `-Pbenchmark=true` is passed: the draft passes it.
    """
    from . import scan
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        _apps_with_shared_benchmark(root)
        facts = scan.describe(root, devices=False)
        draft = "\n".join(scan.skeleton(facts))
        text = scan.render(facts)
    assert [b["module"] for b in facts.benchmarks] == [":app-one:benchmarks", ":app-two:benchmarks"], facts.benchmarks
    b = facts.benchmarks[0]
    assert [c["name"] for c in b["classes"]] == ["com.example.one.benchmarks.StartupBenchmarks"], b
    assert b["classes"][0]["tests"] == ["startup"] and b["classes"][0]["kind"] == scan.LAUNCH, b
    assert b["package_name"] == "com.example.one", b
    assert b["needs"]["property"] == "benchmark" and b["needs"]["value"] == "true", b
    assert 'gradle_task: ":app-one:benchmarks:connectedReleaseAndroidTest"' in draft, draft
    assert ('  gradle_args:\n    - "-Pbenchmark=true"\n'
            '    - "-Pandroid.testInstrumentationRunnerArguments.class=com.example.one.benchmarks.StartupBenchmarks"'
            ) in draft, draft
    assert "class=com.example.benchmarks" not in draft and 'gradle_task: ":benchmarks:' not in draft, draft
    assert "its variants exist only with `-Pbenchmark=true`" in text, text
    assert ("several modules have a macrobenchmark, and `:app-one:benchmarks` is drafted: its targetProjectPath "
            "is `:app-one`, the app module read. The others: `:app-two:benchmarks`") in text, text


@logic("scan and mark: a module's manifest is the file its build script names with manifest.srcFile, "
       "and its code the folders java.srcDirs names")
def _(report):
    """A project laid out as Android Studio's older ones were kept a library's
    manifest beside its build script, `manifest.srcFile 'AndroidManifest.xml'`,
    and its code in `src/`. That manifest declared the launcher Activity.
    Read off `src/main` alone, `scan` found no app and `mark` nothing to
    mark, and `instrumentation.allowed` left the library's code out (#1101).
    """
    from . import mark, scan
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        files = {
            "settings.gradle": "include ':app', ':core'\n",
            "app/build.gradle": ("apply plugin: 'com.android.application'\nandroid { namespace 'com.example.app' }\n"
                                 "dependencies { implementation project(':core') }\n"),
            "app/src/main/AndroidManifest.xml": (
                '<manifest xmlns:android="http://schemas.android.com/apk/res/android">'
                '<application android:name=".App" /></manifest>\n'),
            "app/src/main/java/com/example/app/App.kt": "package com.example.app\n\nclass App : Application()\n",
            "core/build.gradle": (
                "apply plugin: 'com.android.library'\n"
                "android {\n    namespace 'com.example.core'\n    sourceSets {\n        main {\n"
                "            manifest.srcFile 'AndroidManifest.xml'\n            java.srcDirs = ['src']\n"
                "        }\n    }\n}\n"),
            "core/AndroidManifest.xml": (
                '<manifest xmlns:android="http://schemas.android.com/apk/res/android"><application>'
                f'<activity android:name=".MainActivity">{_LAUNCHER_FILTER}</activity></application></manifest>\n'),
            "core/src/com/example/core/MainActivity.kt": (
                "package com.example.core\n\nclass MainActivity : Activity() {\n"
                "    override fun onCreate(savedInstanceState: Bundle?) {\n"
                "        super.onCreate(savedInstanceState)\n    }\n}\n"),
        }
        for rel, text in files.items():
            (root / rel).parent.mkdir(parents=True, exist_ok=True)
            (root / rel).write_text(text, encoding="utf-8")
        facts = scan.describe(root, devices=False)
        pl = mark.plan(root, allowed=facts.allowed)
    assert facts.app and facts.app["activity"] == "com.example.core.MainActivity", (facts.app, facts.notes)
    assert facts.allowed == ["app/src/main", "core/src"], facts.allowed
    started = [(p.file, p.applicable) for p in pl.proposals if p.kind == "activity_oncreate"]
    assert started == [("core/src/com/example/core/MainActivity.kt", True)], (started, pl.notes)


@logic("setup: the app's icon is read from its sources: the densest PNG, an adaptive icon as one SVG, "
       "the variant's placeholder, and no file but a reason where there is no icon")
def _(report):
    """The start page names the app by its icon too, and the icon is in the
    app module's sources: `app_icon` reads it at setup for the variant
    `scan` drafts and writes `.echolot/out/app-icon.png` or `.svg`."""
    from . import app_icon, scan
    android = 'xmlns:android="http://schemas.android.com/apk/res/android"'

    def manifest(icon: str) -> str:
        return (f'<manifest {android}><application{icon}><activity android:name=".MainActivity">'
                f'{_LAUNCHER_FILTER}</activity></application></manifest>\n')

    def vector(side: int, color: str) -> str:
        return (f'<vector {android} android:width="108dp" android:height="108dp" android:viewportWidth="{side}" '
                f'android:viewportHeight="{side}"><path android:fillColor="{color}" '
                f'android:pathData="M0,0h{side}v{side}h-{side}z"/></vector>\n')

    script = ('plugins { id("com.android.application") }\nandroid {\n    namespace = "com.example.app"\n'
              '    defaultConfig {\n        applicationId = "com.example.app"\n'
              '        manifestPlaceholders["appIcon"] = "@mipmap/ic_launcher"\n    }\n'
              '    buildTypes {\n        create("benchmark") {\n            initWith(getByName("release"))\n'
              '            manifestPlaceholders += mapOf("appIcon" to "@mipmap/ic_launcher_bench")\n'
              '        }\n    }\n}\n')
    res = "app/src/main/res/"
    projects: dict[str, dict[str, str | bytes]] = {
        "png": {"app/src/main/AndroidManifest.xml": manifest(' android:icon="@mipmap/ic_launcher"'),
                **{f"{res}mipmap-{d}/ic_launcher.png": d.encode() for d in ("mdpi", "hdpi", "xxxhdpi", "xxhdpi")}},
        "adaptive": {"app/src/main/AndroidManifest.xml": manifest(' android:icon="@mipmap/ic_launcher"'),
                     f"{res}mipmap-xxxhdpi/ic_launcher.png": b"bitmap",
                     f"{res}mipmap-anydpi-v26/ic_launcher.xml": (
                         f'<adaptive-icon {android}><background android:drawable="@drawable/back"/>'
                         '<foreground android:drawable="@drawable/front"/></adaptive-icon>\n'),
                     f"{res}drawable/back.xml": vector(24, "@color/brand"),
                     f"{res}drawable/front.xml": vector(108, "#80FFFFFF"),
                     f"{res}values/colors.xml": '<resources><color name="brand">#3366CC</color></resources>\n'},
        "placeholder": {"app/src/main/AndroidManifest.xml": manifest(' android:icon="${appIcon}"'),
                        f"{res}mipmap-xxxhdpi/ic_launcher.png": b"main",
                        "app/src/benchmark/res/mipmap-xxhdpi/ic_launcher_bench.png": b"benchmark"},
        "none": {"app/src/main/AndroidManifest.xml": manifest("")},
    }
    out: dict[str, tuple[dict, dict[str, bytes]]] = {}
    for name, files in projects.items():
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            for rel, body in {"settings.gradle.kts": 'include(":app")\n', "app/build.gradle.kts": script,
                              **files}.items():
                (root / rel).parent.mkdir(parents=True, exist_ok=True)
                (root / rel).write_bytes(body if isinstance(body, bytes) else body.encode())
            said = app_icon.save(root, scan.describe(root, devices=False))
            folder = root / app_icon.FOLDER
            out[name] = said, {p.name: p.read_bytes() for p in folder.iterdir()} if folder.is_dir() else {}
    said, wrote = out["png"]
    assert wrote == {"app-icon.png": b"xxxhdpi"}, out["png"]
    assert said == {"file": ".echolot/out/app-icon.png", "from": f"{res}mipmap-xxxhdpi/ic_launcher.png"}, said
    said, wrote = out["adaptive"]
    svg = wrote.get("app-icon.svg", b"").decode()
    assert list(wrote) == ["app-icon.svg"] and said["from"] == f"{res}mipmap-anydpi-v26/ic_launcher.xml", out["adaptive"]
    assert 'viewBox="18 18 72 72"' in svg and '<rect x="18" y="18" width="72" height="72" rx="6"/>' in svg, svg
    assert '<g transform="scale(4.5 4.5)"><path d="M0,0h24v24h-24z" fill="#3366cc"/></g>' in svg, svg
    assert '<path d="M0,0h108v108h-108z" fill="#ffffff" fill-opacity="0.502"/>' in svg, svg
    said, wrote = out["placeholder"]
    assert wrote == {"app-icon.png": b"benchmark"}, out["placeholder"]
    assert said["from"] == "app/src/benchmark/res/mipmap-xxhdpi/ic_launcher_bench.png", said
    assert out["none"] == ({"reason": "the app's manifest names no android:icon and no android:roundIcon"}, {}), \
        out["none"]


@logic("scan: a library's source folders named in a script its script applies are allowed, "
       "and one it cannot place is said")
def _(report):
    """A library the app depends on kept its code in `main/src`, named only
    in a script its script applied through another. `scan` read the
    module's script alone and left the library out of
    `instrumentation.allowed` without a word, and `mark` refused a path no
    one saw left out (#1444)."""
    from . import scan
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        files = {
            "settings.gradle": "include ':app', ':onboarding', ':core'\n",
            "app/build.gradle": ("apply plugin: 'com.android.application'\nandroid { namespace 'com.example.app' }\n"
                                 "dependencies {\n    implementation project(':onboarding')\n"
                                 "    implementation project(':core')\n}\n"),
            "app/src/main/AndroidManifest.xml": (
                '<manifest xmlns:android="http://schemas.android.com/apk/res/android"><application>'
                f'<activity android:name=".MainActivity">{_LAUNCHER_FILTER}</activity></application></manifest>\n'),
            "app/src/main/java/com/example/app/MainActivity.kt": "package com.example.app\n\nclass MainActivity\n",
            "onboarding/build.gradle": "apply plugin: 'com.android.library'\napply from: 'standalone.gradle'\n",
            "onboarding/standalone.gradle": "apply from: 'rules.gradle'\n",
            "onboarding/rules.gradle": "android { sourceSets.main.java.srcDirs = ['main/src'] }\n",
            "onboarding/main/src/com/example/onboarding/Wizard.kt": "package com.example.onboarding\n\nclass Wizard\n",
            "core/build.gradle": "apply plugin: 'com.android.library'\napply from: \"$rules/core.gradle\"\n",
            "core/java/com/example/core/StoreRepository.kt": "package com.example.core\n\nclass StoreRepository\n",
        }
        for rel, text in files.items():
            (root / rel).parent.mkdir(parents=True, exist_ok=True)
            (root / rel).write_text(text, encoding="utf-8")
        facts = scan.describe(root, devices=False)
    assert facts.allowed == ["app/src/main", "onboarding/main/src"], facts.allowed
    said = [n for n in facts.notes if n.startswith("instrumentation.allowed has no line for core,")]
    assert said and '`apply from: "$rules/core.gradle"` in core/build.gradle' in said[0], facts.notes


@logic("scan: the app, its variants and the one to measure on, off the build script as text")
def _(report):
    """The facts setup starts from, which an agent used to read by hand.

    On a real project that reading was the largest thing to enter the
    agent's window during setup, part of it a `.class` file caught by a
    glob, and the human still had to say which variant to install. A
    publishing plugin's own `defaultConfig` came first in the file, which
    is why the applicationId is read under `android`.
    """
    from . import scan
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        _android_repo(root)
        facts = scan.describe(root, devices=False)
        script = root / "app/build.gradle"
        script.write_text(script.read_text(encoding="utf-8").replace("; profileable = true", ""),
                          encoding="utf-8")
        bare = scan.describe(root, devices=False)
    assert facts.app and facts.app["application_id"] == "com.example.app", facts.app
    assert facts.app["module"] == ":app", facts.app
    names = {v["name"]: v for v in facts.variants}
    assert names["betaBenchmark"]["application_id"] == "com.example.app.beta", names
    assert names["betaDebug"]["measure"].startswith("no"), names["betaDebug"]
    assert scan.preferred(facts.variants)["name"] == "betaBenchmark", facts.variants
    # The benchmark build type sets `profileable`, so the build it recommends
    # traces with the app's slices whatever the manifest says.
    assert facts.app.get("profileable_by") == ["benchmark"], facts.app
    assert not any("profileable" in n for n in facts.notes), facts.notes
    # With neither, no <profileable> in the manifest is the first thing setup
    # must say.
    assert any("profileable" in n for n in bare.notes), bare.notes


@logic("scan: a minified build to measure gets its mapping in the draft")
def _(report):
    """The first round of a minified build would go on `a.b.c` everywhere.

    A benchmark build type starts from release with `initWith`, and is
    minified when release is: the draft names the mapping AGP will write
    for that variant, and a config naming a file not built yet is read
    without it rather than refused. A build that is not minified gets no
    such key.
    """
    from . import scan
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        _android_repo(root)
        plain = "\n".join(scan.skeleton(scan.describe(root, devices=False)))
        script = root / "app/build.gradle"
        script.write_text(script.read_text(encoding="utf-8").replace(
            "debug { debuggable = true }", "debug { debuggable = true }\n    release { minifyEnabled true }"),
            encoding="utf-8")
        facts = scan.describe(root, devices=False)
        text = "\n".join(scan.skeleton(facts))
        (root / "echolot.yml").write_text(text, encoding="utf-8")
        cfg = Config.load(root / "echolot.yml")
        expected = root / "app/build/outputs/mapping/betaBenchmark/mapping.txt"
        assert cfg.mapping is None and cfg.missing_mapping == expected, cfg.missing_mapping
    assert "mapping:" not in plain, plain
    assert "  mapping: app/build/outputs/mapping/betaBenchmark/mapping.txt" in text, text
    assert "minifyEnabled in buildTypes.release of app/build.gradle, which benchmark starts" in text, text


@logic("scan: the benchmark, what it measures, and the task that runs it")
def _(report):
    from . import scan
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        _android_repo(root)
        facts = scan.describe(root, devices=False)
        text = "\n".join(scan.skeleton(facts))
    b = facts.benchmarks[0]
    assert b["module"] == ":benchmark" and b["package_name"] == "com.example.app.beta", b
    assert b["classes"][0]["tests"] == ["startup"] and b["metrics"] == ["home_shown"], b
    assert scan.gradle_tasks(b, facts.variants) == [":benchmark:connectedBetaBenchmarkAndroidTest"]
    # The skeleton carries them, each value with where it came from — and
    # the test module is not a place for the app's markers.
    assert 'gradle_task: ":benchmark:connectedBetaBenchmarkAndroidTest"' in text, text
    assert 'end: {name: "home_shown"' in text and "_evidence" in text, text
    assert facts.allowed == ["app/src/main"], facts.allowed


@logic("scan: a variant the benchmark module's script turns off has no task in the draft")
def _(report):
    """The task of a variant `beforeVariants` turns off is one gradle does not have (#1074).

    A benchmark module of an open-source browser applies
    androidx.baselineprofile and builds `release` and `nonMinifiedRelease`
    only. `scan` drafted `connectedBenchmarkReleaseAndroidTest`, which
    `./gradlew` does not list. The filter is read for each variant now: the
    draft's task is one that exists, its variant the app's build that task
    installs, and the output says what was turned off and how to measure it.
    """
    from . import scan
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        (root / "settings.gradle").write_text("include ':app', ':bench'\n", encoding="utf-8")
        app = root / "app"
        (app / "src/main").mkdir(parents=True)
        (app / "build.gradle").write_text(
            "plugins { id 'com.android.application'; id 'androidx.baselineprofile' }\n"
            "android {\n  defaultConfig { applicationId \"com.example.app\" }\n"
            "  buildTypes { release { minifyEnabled true } }\n}\n", encoding="utf-8")
        (app / "src/main/AndroidManifest.xml").write_text(
            '<manifest xmlns:android="http://schemas.android.com/apk/res/android"><application>'
            '<profileable android:shell="true" /><activity android:name=".Main"><intent-filter>'
            '<action android:name="android.intent.action.MAIN" />'
            '<category android:name="android.intent.category.LAUNCHER" />'
            '</intent-filter></activity></application></manifest>\n', encoding="utf-8")
        bench = root / "bench"
        (bench / "src/main/java").mkdir(parents=True)
        (bench / "build.gradle").write_text(
            "plugins { id 'com.android.test'; id 'androidx.baselineprofile' }\n"
            "android { buildTypes { release { } }\n  targetProjectPath = \":app\" }\n"
            "androidComponents {\n  beforeVariants(selector().all()) { variant ->\n"
            "    variant.enable = variant.buildType in [\"release\", \"nonMinifiedRelease\"]\n  }\n}\n",
            encoding="utf-8")
        (bench / "src/main/java/Startup.kt").write_text(
            "class Startup {\n  @Test\n  fun cold() = rule.measureRepeated(packageName = \"com.example.app\",\n"
            "    metrics = listOf(StartupTimingMetric()), startupMode = StartupMode.COLD) {}\n}\n"
            "val rule = MacrobenchmarkRule()\n", encoding="utf-8")
        facts = scan.describe(root, devices=False)
        text = "\n".join(scan.skeleton(facts))
        words = scan.render(facts)
    b = facts.benchmarks[0]
    assert b["off"] == ["benchmarkRelease"], b
    assert scan.gradle_tasks(b, facts.variants) == [":bench:connectedReleaseAndroidTest",
                                                    ":bench:connectedNonMinifiedReleaseAndroidTest"], b
    assert scan.preferred(facts.variants)["name"] == "release", facts.variants
    assert 'gradle_task: ":bench:connectedReleaseAndroidTest"' in text, text
    assert "mapping: app/build/outputs/mapping/release/mapping.txt" in text, text
    assert "turns its benchmarkRelease off, so the task runs against release, not benchmarkRelease" in text, text
    assert "let that script build `benchmarkRelease` too" in words, words


@logic("scan: a benchmark whose own package begins with the app's is left out of the process")
def _(report):
    """`com.example.app*` matched the benchmark's own process too (#467).

    Android Studio's template names a benchmark module after the app,
    `com.example.app.benchmark`, and every trace it wrote held two processes
    the draft's mask matched: `analyze` took the app and said so in the
    header of every report, about a process the newcomer reading it had
    never heard of. A GLOB cannot leave one name out and keep the rest, so
    the draft names the app's exactly where no manifest of the project
    declares another process of the app, and keeps the mask where one does.
    """
    from . import scan
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        _android_repo(root)
        (root / "benchmark/build.gradle").write_text(
            "plugins { id 'com.android.test' }\n"
            "android { namespace = 'com.example.app.beta.benchmark'\n"
            "  productFlavors { beta { } }\n buildTypes { benchmark { } } }\n", encoding="utf-8")
        exact = "\n".join(scan.skeleton(scan.describe(root, devices=False)))
        lib = root / "core/src/main"
        lib.mkdir(parents=True)
        (lib / "AndroidManifest.xml").write_text(
            '<manifest xmlns:android="http://schemas.android.com/apk/res/android"><application>'
            '<service android:name=".Sync" android:process=":remote" /></application></manifest>\n',
            encoding="utf-8")
        masked = "\n".join(scan.skeleton(scan.describe(root, devices=False)))
    assert '  process: "com.example.app.beta"\n' in exact, exact
    assert ("the benchmark's own, `com.example.app.beta.benchmark` (namespace in "
            "benchmark/build.gradle), begins with it, and no manifest here declares another "
            "process of the app") in exact, exact
    assert '  process: "com.example.app.beta*"\n' in masked, masked
    assert "`:remote` in core/src/main/AndroidManifest.xml" in masked, masked


@logic("scan: the app's own variant whose package begins with the app's is left out of the "
       "process (#1113)")
def _(report):
    """`com.example.app*` matched the app's debug build too, which
    `applicationIdSuffix ".debug"` installs beside the release one: when its
    process ran during a recording, `analyze` could read it for the app. The
    draft names the app's process exactly where no manifest declares
    another, and where one does keeps the mask and names the variant it
    also reaches."""
    from . import scan
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        _android_repo(root)
        script = root / "app/build.gradle"
        script.write_text(script.read_text(encoding="utf-8").replace(
            "debug { debuggable = true }",
            "debug { debuggable = true; applicationIdSuffix = \".debug\" }"),
            encoding="utf-8")
        exact = "\n".join(scan.skeleton(scan.describe(root, devices=False)))
        lib = root / "core/src/main"
        lib.mkdir(parents=True)
        (lib / "AndroidManifest.xml").write_text(
            '<manifest xmlns:android="http://schemas.android.com/apk/res/android"><application>'
            '<service android:name=".Sync" android:process=":sync" /></application></manifest>\n',
            encoding="utf-8")
        masked = "\n".join(scan.skeleton(scan.describe(root, devices=False)))
    assert '  process: "com.example.app.beta"\n' in exact, exact
    assert ("not `com.example.app.beta*`: another variant's, `com.example.app.beta.debug` "
            "(betaDebug), begins with it, and no manifest here declares another process of "
            "the app") in exact, exact
    assert '  process: "com.example.app.beta*"\n' in masked, masked
    assert ("the mask matches another variant's process too, `com.example.app.beta.debug` "
            "(betaDebug)") in masked, masked
    assert "`:sync` in core/src/main/AndroidManifest.xml" in masked, masked


@logic("scan: a scenario for each benchmark class, a scroll's window the whole trace")
def _(report):
    """A startup class and a scroll class were one scenario, the start (#517).

    The scroll was listed as a test and left, and a scroll that starts cold
    and names a section was taken for the cold start, its section the end
    of a window from bindApplication. Each class is now a scenario of its
    own, its class the filter laid over one gradle runner. A class that
    measures frames and not the launch gets the whole trace, and its draft
    says that the sections the test writes are the benchmark's process.
    """
    from . import scan
    from .config import NO_ANCHOR, Config
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        _android_repo(root)
        # Read before the startup class, and the one taken when it was.
        (root / "benchmark/src/main/java/ListScrollBenchmark.kt").write_text(
            "package com.example.benchmark\n"
            "import androidx.benchmark.macro.junit4.MacrobenchmarkRule\n"
            "class ListScrollBenchmark {\n"
            "  @Test\n  fun scroll() = rule.measureRepeated(packageName = \"com.example.app.beta\",\n"
            "    metrics = listOf(FrameTimingMetric(), TraceSectionMetric(\"row_bind\")),\n"
            "    startupMode = StartupMode.COLD) { traced(\"PHASE_FLING\") { fling() } }\n"
            "}\n", encoding="utf-8")
        facts = scan.describe(root, devices=False)
        text = "\n".join(scan.skeleton(facts))
        described = scan.render(facts)
        path = root / "echolot.yml"
        path.write_text(text + "\n", encoding="utf-8")
        first = Config.load(path)
        scroll = Config.load(path, scenario="ListScrollBenchmark")
    kinds = {c["name"].rsplit(".", 1)[-1]: c["kind"] for c in facts.benchmarks[0]["classes"]}
    assert kinds == {"ListScrollBenchmark": "frames", "StartupBenchmark": "section"}, kinds
    assert first.scenarios == ["StartupBenchmark", "ListScrollBenchmark"], first.raw
    assert first.scenario_name == "StartupBenchmark" and first.scenario_end == "home_shown", text
    assert scroll.scenario_window == "whole" and scroll.scenario_end == NO_ANCHOR, text
    assert scroll.runner["gradle_args"] == [
        "-Pandroid.testInstrumentationRunnerArguments.class=com.example.benchmark."
        "ListScrollBenchmark", "-Pandroid.injected.androidTest.leaveApksInstalledAfterRun=true"], scroll.runner
    assert "`PHASE_FLING`, which the test writes itself, is a slice of the benchmark's own " \
           "process" in text, text
    assert "drives `com.example.app.beta`, a cold start and frame timing" in described, described


@logic("scan: the build types androidx.baselineprofile adds are variants, and its benchmark one is measured on")
def _(report):
    """No build script names them, and `scan` read only the scripts.

    On an open-source app it recommended `release`, said the app was not
    profileable, named release's mapping and a task the benchmark module
    does not have, and left the package the benchmark drives as `?`: its
    code takes it from the instrumentation arguments. The plugin's
    `benchmarkRelease` is release-like, profileable and minified as release
    is; the module runs it with no flavour in its task name, against the
    app its `targetProjectPath` names (#906).
    """
    from . import scan
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        _android_repo(root)
        script = root / "app/build.gradle"
        script.write_text(
            "plugins { id 'com.android.application'; id 'androidx.baselineprofile' }\n"
            "android {\n  defaultConfig { applicationId = \"com.example.app\" }\n"
            "  buildTypes { release { minifyEnabled true } }\n}\n", encoding="utf-8")
        (root / "benchmark/build.gradle").write_text(
            "plugins { id 'com.android.test'; id 'androidx.baselineprofile' }\n"
            "android { targetProjectPath = ':app' }\n", encoding="utf-8")
        bench = root / "benchmark/src/main/java/StartupBenchmark.kt"
        bench.write_text(bench.read_text(encoding="utf-8").replace(
            '"com.example.app.beta"', 'InstrumentationRegistry.getArguments().getString("targetAppId")'),
            encoding="utf-8")
        facts = scan.describe(root, devices=False)
        text = "\n".join(scan.skeleton(facts))
        install = scan.install_tasks(root, "com.example.app")
    chosen = scan.preferred(facts.variants)
    assert chosen["name"] == "benchmarkRelease" and chosen["debuggable"] is False, facts.variants
    assert facts.app.get("profileable_by") == ["benchmarkRelease", "nonMinifiedRelease"], facts.app
    assert not any("profileable" in n for n in facts.notes), facts.notes
    assert "mapping: app/build/outputs/mapping/benchmarkRelease/mapping.txt" in text, text
    assert 'gradle_task: ":benchmark:connectedBenchmarkReleaseAndroidTest"' in text, text
    assert facts.benchmarks[0]["package_name"] == "com.example.app", facts.benchmarks
    # What `mark --apply` says to install: the build measured, and never the
    # one built without R8 to generate profiles.
    assert install == [":app:installBenchmarkRelease", ":app:installRelease"], install


_LAUNCHER_FILTER = ('<intent-filter><action android:name="android.intent.action.MAIN" />'
                    '<category android:name="android.intent.category.LAUNCHER" /></intent-filter>')


def _build_logic_repo(root: Path) -> None:
    """A Kotlin app whose build code decides its package: an included
    `build-logic` registers the flavours, one for each entry of an enum, in a
    convention plugin the app applies by a catalog alias, and the build types
    take their suffix from another enum. The launcher is an alias of a
    trampoline, beside a second alias that is off."""
    (root / "settings.gradle.kts").write_text(
        'pluginManagement { includeBuild("build-logic") }\ninclude(":app")\n', encoding="utf-8")
    (root / "gradle").mkdir()
    (root / "gradle/libs.versions.toml").write_text(
        '[versions]\nagp = "8.7.0"\n\n[plugins]\n'
        'example-android-application = { id = "example.android.application" }\n'
        'example-android-application-flavors = { id = "example.android.application.flavors" }\n',
        encoding="utf-8")
    logic = root / "build-logic/convention"
    (logic / "src/main/kotlin/com/example/build").mkdir(parents=True)
    (logic / "build.gradle.kts").write_text(
        "plugins { `kotlin-dsl` }\n"
        "gradlePlugin {\n  plugins {\n"
        '    register("androidApplicationFlavors") {\n'
        "      id = libs.plugins.example.android.application.flavors.get().pluginId\n"
        '      implementationClass = "AndroidApplicationFlavorsConventionPlugin"\n    }\n  }\n}\n',
        encoding="utf-8")
    (logic / "src/main/kotlin/AndroidApplicationFlavorsConventionPlugin.kt").write_text(
        "import com.example.build.configureFlavors\n"
        "class AndroidApplicationFlavorsConventionPlugin : Plugin<Project> {\n"
        "    override fun apply(target: Project) {\n"
        "        with(target) { extensions.configure<ApplicationExtension> { configureFlavors(this) } }\n"
        "    }\n}\n", encoding="utf-8")
    (logic / "src/main/kotlin/com/example/build/AppFlavor.kt").write_text(
        "package com.example.build\n\n"
        "enum class FlavorDimension { contentType }\n\n"
        '@Suppress("EnumEntryName")\n'
        "enum class AppFlavor(val dimension: FlavorDimension, val applicationIdSuffix: String? = null) {\n"
        '    demo(FlavorDimension.contentType, applicationIdSuffix = ".demo"),\n'
        "    prod(FlavorDimension.contentType),\n}\n\n"
        "fun configureFlavors(\n    commonExtension: CommonExtension<*, *, *, *, *, *>,\n"
        "    block: ProductFlavor.(flavor: AppFlavor) -> Unit = {},\n) {\n"
        "    commonExtension.apply {\n"
        "        FlavorDimension.entries.forEach { dimension -> flavorDimensions += dimension.name }\n"
        "        productFlavors {\n"
        "            AppFlavor.entries.forEach { flavor ->\n"
        "                register(flavor.name) {\n"
        "                    dimension = flavor.dimension.name\n"
        "                    block(this, flavor)\n"
        "                    if (this is ApplicationProductFlavor && flavor.applicationIdSuffix != null) {\n"
        "                        applicationIdSuffix = flavor.applicationIdSuffix\n"
        "                    }\n                }\n            }\n        }\n    }\n}\n",
        encoding="utf-8")
    (logic / "src/main/kotlin/com/example/build/AppBuildType.kt").write_text(
        "package com.example.build\n\n"
        'enum class AppBuildType(val applicationIdSuffix: String? = null) {\n    DEBUG(".debug"),\n'
        "    RELEASE,\n}\n", encoding="utf-8")
    app = root / "app"
    (app / "src/main/java/com/example/app").mkdir(parents=True)
    (app / "build.gradle.kts").write_text(
        "import com.example.build.AppBuildType\n\n"
        "plugins {\n    alias(libs.plugins.example.android.application)\n"
        "    alias(libs.plugins.example.android.application.flavors)\n}\n\n"
        "android {\n"
        '    namespace = "com.example.app"\n'
        '    defaultConfig { applicationId = "com.example.app" }\n'
        "    buildTypes {\n"
        "        debug { applicationIdSuffix = AppBuildType.DEBUG.applicationIdSuffix }\n"
        "        release { applicationIdSuffix = AppBuildType.RELEASE.applicationIdSuffix }\n"
        "    }\n}\n", encoding="utf-8")
    (app / "src/main/AndroidManifest.xml").write_text(
        '<manifest xmlns:android="http://schemas.android.com/apk/res/android"><application>'
        '<activity android:name=".TrampolineActivity" android:exported="false" />'
        '<activity-alias android:name=".IconAlt" android:targetActivity=".TrampolineActivity" '
        f'android:enabled="false" android:exported="true">{_LAUNCHER_FILTER}</activity-alias>'
        '<activity-alias android:name=".Launcher" android:targetActivity=".TrampolineActivity" '
        f'android:exported="true">{_LAUNCHER_FILTER}</activity-alias>'
        '</application></manifest>\n', encoding="utf-8")
    (app / "src/main/java/com/example/app/TrampolineActivity.kt").write_text(
        "package com.example.app\nclass TrampolineActivity\n", encoding="utf-8")


def _build_src_repo(root: Path) -> None:
    """A Groovy app whose applicationId and a flavour's suffix are constants
    of `buildSrc`, and whose `qa` build type takes its suffix from somewhere
    nothing here reads."""
    (root / "buildSrc/src/main/kotlin").mkdir(parents=True)
    (root / "buildSrc/build.gradle.kts").write_text("plugins { `kotlin-dsl` }\n", encoding="utf-8")
    (root / "buildSrc/src/main/kotlin/AppConfig.kt").write_text(
        'object AppConfig {\n    const val APPLICATION_ID = "com.example.app"\n'
        '    const val FREE_SUFFIX = ".free"\n}\n', encoding="utf-8")
    app = root / "app"
    (app / "src/main/java/com/example/app").mkdir(parents=True)
    (app / "build.gradle").write_text(
        "plugins { id 'com.android.application' }\n"
        "android {\n"
        "    namespace 'com.example.app'\n"
        "    defaultConfig { applicationId AppConfig.APPLICATION_ID }\n"
        "    flavorDimensions 'tier'\n"
        "    productFlavors {\n"
        "        free { dimension 'tier'; applicationIdSuffix AppConfig.FREE_SUFFIX }\n"
        "        paid { dimension 'tier' }\n"
        "    }\n"
        "    buildTypes {\n"
        "        debug { applicationIdSuffix '.debug' }\n"
        "        qa { initWith debug; applicationIdSuffix rootProject.ext.qaSuffix }\n"
        "    }\n}\n", encoding="utf-8")
    (app / "src/main/AndroidManifest.xml").write_text(
        '<manifest xmlns:android="http://schemas.android.com/apk/res/android"><application>'
        f'<activity android:name=".MainActivity">{_LAUNCHER_FILTER}</activity>'
        '</application></manifest>\n', encoding="utf-8")
    (app / "src/main/java/com/example/app/MainActivity.kt").write_text(
        "package com.example.app\nclass MainActivity\n", encoding="utf-8")


@logic("scan: the flavours a convention plugin registers for each entry of an enum are the app's, "
       "and every variant's package carries the suffixes the build code gives it")
def _(report):
    """Read off the script alone, an app that keeps its build logic in an
    included build had no flavours and one package: every variant installed
    as the base applicationId, the debug one too, and the draft named a
    package no phone had (#816). The suffixes are the arguments of enum
    entries, and the flavours are registered in a loop over another enum by a
    plugin the app applies through its version catalog's alias.
    """
    from . import scan
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        _build_logic_repo(root)
        facts = scan.describe(root, devices=False)
        text = scan.render(facts)
    names = {v["name"]: v["application_id"] for v in facts.variants}
    assert names == {"demoDebug": "com.example.app.demo.debug", "prodDebug": "com.example.app.debug",
                     "demoRelease": "com.example.app.demo", "prodRelease": "com.example.app"}, names
    assert [f["dimension"] for f in facts.flavors] == ["contentType", "contentType"], facts.flavors
    assert "the plugin `example.android.application.flavors`" in text, text
    assert "`AppBuildType.DEBUG.applicationIdSuffix` in build-logic/" in text, text
    # Which one the draft names, and the packages the others install as.
    assert "  package: com.example.app.demo" in text and "  _source: derived" in text, text
    assert "install as 4 packages in all" in text, text
    assert not any(v.get("unread") for v in facts.variants), facts.variants


@logic("scan: a suffix the script takes from a constant of buildSrc is read, and one it cannot read "
       "is said, not dropped")
def _(report):
    """A constant is read where the build code declares it; a suffix set any
    other way leaves the package unread rather than a base name passed off as
    the variant's. When the variant to start from is one of those, the draft
    is no longer `derived`, and says how to find the package (#816).
    """
    from . import scan
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        _build_src_repo(root)
        facts = scan.describe(root, devices=False)
        script = root / "app/build.gradle"
        script.write_text(script.read_text(encoding="utf-8").replace(
            "qa { initWith debug;", "release { applicationIdSuffix rootProject.ext.storeSuffix }\n"
                                    "        qa { initWith debug;"), encoding="utf-8")
        unread = scan.describe(root, devices=False)
        draft = "\n".join(scan.skeleton(unread))
    by = {v["name"]: v for v in facts.variants}
    assert facts.app["application_id"] == "com.example.app", facts.app
    assert by["freeDebug"]["application_id"] == "com.example.app.free.debug", by["freeDebug"]
    assert by["freeRelease"]["application_id"] == "com.example.app.free", by["freeRelease"]
    assert by["paidQa"]["unread"] == ["`applicationIdSuffix rootProject.ext.qaSuffix` "
                                      "in buildTypes.qa of app/build.gradle"], by["paidQa"]
    assert not by["paidRelease"].get("unread"), by["paidRelease"]
    assert any("rootProject.ext.qaSuffix" in n and "pm list packages" in n for n in facts.notes), facts.notes
    assert "  _source: default" in draft and "not read: `applicationIdSuffix rootProject.ext.storeSuffix`" \
        in draft, draft


@logic("scan: the launch draft names the launcher it starts, by its full class name, an alias by the alias")
def _(report):
    """A debug build with a leak detector has a second launcher, and the
    device answers a package with two with its chooser: collect stopped, and
    the config `scan` drafted had no `runner.activity` to settle it (#930).
    The draft names the app's own launcher, the one that is enabled, by the
    name `am start` takes: an alias's own, never the trampoline behind it.
    A class's full name, so the line holds for every variant's package.
    """
    from . import runner, scan
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        _build_logic_repo(root)
        facts = scan.describe(root, devices=False)
        draft = "\n".join(scan.skeleton(facts))
        (root / "echolot.yml").write_text(draft, encoding="utf-8")
        named = runner.ACTIVITY.read(Config.load(root / "echolot.yml").runner)
    assert facts.app["launcher"] == ".TrampolineActivity", facts.app
    assert facts.app["activity"] == "com.example.app.Launcher", facts.app
    assert '  activity: "com.example.app.Launcher"' in draft, draft
    assert named == "com.example.app.Launcher", named


def _gradle_in_a_folder_repo(root: Path) -> None:
    """A repository whose Gradle build is in `android/`, beside a git
    submodule with an example app of its own that sorts first (#1003). The
    root build script keeps the applicationId in `ext` (#1004), and a build
    type is made profileable by its own source set's manifest, with two
    flavours of which the second is marked `isDefault` (#1006)."""
    (root / ".gitmodules").write_text('[submodule "vendor/lib"]\n\tpath = vendor/lib\n'
                                      '\turl = https://example.com/lib.git\n', encoding="utf-8")
    demo = root / "vendor/lib/examples/demo/android"
    (demo / "app/src/main").mkdir(parents=True)
    (demo / "settings.gradle").write_text("include ':app'\n", encoding="utf-8")
    (demo / "app/build.gradle").write_text(
        "android { namespace 'org.example.demo'\n defaultConfig { applicationId 'org.example.demo' } }\n",
        encoding="utf-8")
    (demo / "app/src/main/AndroidManifest.xml").write_text(
        '<manifest xmlns:android="http://schemas.android.com/apk/res/android"><application>'
        f'<activity android:name=".MainActivity">{_LAUNCHER_FILTER}</activity></application></manifest>\n',
        encoding="utf-8")
    android = root / "android"
    app = android / "app"
    (app / "src/main/java/com/example/app").mkdir(parents=True)
    (app / "src/profileable").mkdir(parents=True)
    (android / "settings.gradle").write_text("rootProject.name = 'Example'\ninclude ':app'\n", encoding="utf-8")
    (android / "build.gradle").write_text(
        "rootProject.ext {\n    def ver = version()\n    versionCode = ver.V1\n"
        "    appId = 'com.example.app'\n}\n", encoding="utf-8")
    (app / "build.gradle").write_text(
        "plugins { id 'com.android.application' }\n"
        "android {\n"
        "    namespace 'com.example.app'\n"
        "    defaultConfig { applicationId rootProject.ext.appId }\n"
        "    flavorDimensions += 'store'\n"
        "    productFlavors {\n"
        "        a { dimension 'store' }\n"
        "        b { dimension 'store'\n            isDefault = true }\n"
        "    }\n"
        "    buildTypes {\n"
        "        release { minifyEnabled true }\n"
        "        profileable { initWith release\n            applicationIdSuffix '.profileable' }\n"
        "    }\n}\n", encoding="utf-8")
    (app / "src/main/AndroidManifest.xml").write_text(
        '<manifest xmlns:android="http://schemas.android.com/apk/res/android"><application>'
        f'<activity android:name=".MainActivity">{_LAUNCHER_FILTER}</activity></application></manifest>\n',
        encoding="utf-8")
    (app / "src/profileable/AndroidManifest.xml").write_text(
        '<manifest xmlns:android="http://schemas.android.com/apk/res/android"><application>\n'
        '  <profileable\n    android:shell="true" />\n</application></manifest>\n', encoding="utf-8")
    (app / "src/main/java/com/example/app/MainActivity.kt").write_text(
        "package com.example.app\nclass MainActivity\n", encoding="utf-8")


@logic("scan: the app is the module the project's own Gradle build includes, read in the folder that "
       "build is in, not a git submodule's example that sorts first")
def _(report):
    """A repository that keeps its Gradle build in `android/`, beside a C++
    core and git submodules, had a launcher Activity in a submodule's example
    too. `3party` sorts before `android`, the first was read, and the whole
    draft was the example's: its package, its launcher, its folders (#1003).
    A module a settings file of the project includes now comes before one
    in a submodule or a third-party folder, its module path is its own
    build's, and the paths in the draft are from the root, where the config
    goes.
    """
    from . import scan
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        _gradle_in_a_folder_repo(root)
        facts = scan.describe(root, devices=False)
        draft = "\n".join(scan.skeleton(facts))
    app = facts.app
    assert app and app["dir"] == "android/app" and app["module"] == ":app", app
    assert app["gradle_root"] == "android", app
    assert any("in the git submodule vendor/lib" in n for n in facts.notes), facts.notes
    assert any(n.startswith("the Gradle build is in android/") for n in facts.notes), facts.notes
    assert facts.allowed == ["android/app/src/main"], facts.allowed
    assert "org.example.demo" not in draft, draft
    assert "  mapping: android/app/build/outputs/mapping/bProfileable/mapping.txt" in draft, draft


@logic("scan: an applicationId the root build script keeps in ext is read, as each form writes and reads it")
def _(report):
    """`applicationId rootProject.ext.appId` in the app's script, `appId =
    'com.example.app'` in an `ext` block of the root one: the note quoted the
    expression, and the draft said `com.example.app`'s placeholder for want
    of a file one away (#1004). The older Groovy way to share a value
    between modules, and still a common one.
    """
    from . import scan
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        _gradle_in_a_folder_repo(root)
        facts = scan.describe(root, devices=False)
    assert facts.app["application_id"] == "com.example.app", facts.app
    assert facts.app["application_id_from"] == "`rootProject.ext.appId` in android/build.gradle", facts.app
    by = {v["name"]: v for v in facts.variants}
    assert by["bProfileable"]["application_id"] == "com.example.app.profileable", by["bProfileable"]
    assert not any(v.get("unread") for v in facts.variants), facts.variants
    assert scan.extra_values(scan._strip(
        "ext.appId = 'a'\next { other = \"b\"; def local = 'c' }\nextra[\"k\"] = \"d\"\n"
        "val v by extra(\"e\")\n")) == {"other": "b", "appId": "a", "k": "d", "v": "e"}
    code = scan.BuildCode(extra={"appId": "com.example.app"}, extra_file="build.gradle")
    for read in ("rootProject.ext.appId", "rootProject.appId", 'rootProject.extra["appId"] as String',
                 "project.appId", "appId"):
        assert scan.resolve(read, code) == ("com.example.app", "build.gradle"), read
    # The module's own `ext` is its own: the root's is not it.
    assert scan.resolve("ext.appId", code) is None


@logic("scan: a build type its own source set's manifest makes profileable is the one to measure on, "
       "of the flavour isDefault marks")
def _(report):
    """`profileable { initWith release }` carried `<profileable
    android:shell="true"/>` in `src/profileable/AndroidManifest.xml`, which
    AGP merges into that build type's variants alone. Read off `src/main`
    only, it was "unknown" and ranked below release, which shows no
    application slices; and of two flavours the one first by name was taken
    over the one `isDefault = true` marks (#1006).
    """
    from . import scan
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        _gradle_in_a_folder_repo(root)
        facts = scan.describe(root, devices=False)
        text = scan.render(facts)
        (root / "android/app/src/profileable/AndroidManifest.xml").unlink()
        bare = scan.describe(root, devices=False)
    chosen = scan.preferred(facts.variants)
    assert chosen["name"] == "bProfileable", chosen
    assert chosen["measure"].startswith("yes") and "src/profileable/AndroidManifest.xml" in chosen["measure"], chosen
    assert facts.app["profileable_by"] == ["profileable"], facts.app
    assert not any("has no <profileable" in n for n in facts.notes), facts.notes
    assert "profileable: yes for `profileable`, by its own manifest, " \
           "android/app/src/profileable/AndroidManifest.xml" in text, text[:800]
    assert scan.preferred(bare.variants)["name"] == "bRelease", bare.variants
    assert any("has no <profileable" in n for n in bare.notes), bare.notes


def _plugin_build_types_repo(root: Path) -> None:
    """A Kotlin app that sets no applicationId, and whose `release` a plugin
    of `buildSrc` minifies: the plugin is applied by its class and hands the
    app's configuration to a class of its own, and configures the libraries'
    `release` too, under their extension. The app's script derives `store`
    and `beta` from `release` with `initWith`, and its main manifest is
    profileable."""
    plugin = root / "buildSrc/src/main/kotlin/plugin"
    plugin.mkdir(parents=True)
    (root / "buildSrc/build.gradle.kts").write_text("plugins { `kotlin-dsl` }\n", encoding="utf-8")
    (plugin / "AppPlugin.kt").write_text(
        "package plugin\n\n"
        "class AppPlugin : Plugin<Project> {\n"
        "  private val appConfigurer = AppConfigurer()\n\n"
        "  override fun apply(target: Project) {\n"
        '    target.pluginManager.withPlugin("com.android.library") { configureLibrary(target) }\n'
        '    target.pluginManager.withPlugin("com.android.application") { appConfigurer.configure(target) }\n'
        "  }\n\n"
        "  private fun configureLibrary(target: Project) {\n"
        "    target.extensions.configure<LibraryExtension> {\n"
        '      buildTypes { getByName("release") { isMinifyEnabled = false } }\n'
        "    }\n  }\n}\n", encoding="utf-8")
    (plugin / "AppConfigurer.kt").write_text(
        "package plugin\n\n"
        "class AppConfigurer {\n"
        "  fun configure(target: Project) {\n"
        "    target.configureExtension<ApplicationExtension> {\n"
        "      buildTypes {\n"
        '        getByName("release") {\n'
        "          isMinifyEnabled = true\n"
        "          isShrinkResources = true\n"
        "        }\n"
        '        getByName("debug") { isDebuggable = true }\n'
        "      }\n    }\n  }\n}\n", encoding="utf-8")
    app = root / "app"
    (app / "src/main/java/com/example/app").mkdir(parents=True)
    (app / "build.gradle.kts").write_text(
        "import plugin.AppPlugin\n\n"
        'plugins { id("com.android.application") }\n'
        "plugins.apply(AppPlugin::class)\n\n"
        "android {\n"
        '  namespace = "com.example.app"\n'
        "  defaultConfig { versionCode = 1 }\n"
        "  buildTypes {\n"
        '    getByName("release") { buildConfigField("boolean", "STORE", "false") }\n'
        '    create("store") {\n'
        '      initWith(getByName("release"))\n'
        '      matchingFallbacks += "release"\n'
        "    }\n"
        '    create("beta") {\n'
        '      initWith(getByName("release"))\n'
        '      applicationIdSuffix = ".beta"\n'
        "    }\n  }\n}\n", encoding="utf-8")
    (app / "src/main/AndroidManifest.xml").write_text(
        '<manifest xmlns:android="http://schemas.android.com/apk/res/android"><application>'
        '<profileable android:shell="true" />'
        f'<activity android:name=".MainActivity">{_LAUNCHER_FILTER}</activity>'
        '</application></manifest>\n', encoding="utf-8")
    (app / "src/main/java/com/example/app/MainActivity.kt").write_text(
        "package com.example.app\nclass MainActivity\n", encoding="utf-8")


@logic("scan: an app that sets no applicationId installs as its namespace, and the draft names it so")
def _(report):
    """AGP installs an app that sets no applicationId as its namespace. Read
    for the applicationId alone, every variant of such an app installed as
    `?`, and the draft said `com.example.app`'s placeholder with a note that
    blamed a constant or a convention plugin, while the namespace was printed
    on the line above (#1033). Before namespace existed, the manifest's
    `package` was the default. Where the build code does set one, in a way
    not read, nothing is taken and the note quotes it.
    """
    from . import scan
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        _plugin_build_types_repo(root)
        facts = scan.describe(root, devices=False)
        draft = "\n".join(scan.skeleton(facts))
        text = scan.render(facts)
        configurer = root / "buildSrc/src/main/kotlin/plugin/AppConfigurer.kt"
        configurer.write_text(configurer.read_text(encoding="utf-8").replace(
            "      buildTypes {", "      defaultConfig { applicationId = Ids.APP }\n      buildTypes {"),
            encoding="utf-8")
        elsewhere = scan.describe(root, devices=False)
        placeholder = "\n".join(scan.skeleton(elsewhere))
        configurer.write_text(configurer.read_text(encoding="utf-8").replace(
            "      defaultConfig { applicationId = Ids.APP }\n", ""), encoding="utf-8")
        script = root / "app/build.gradle.kts"
        script.write_text(script.read_text(encoding="utf-8").replace('  namespace = "com.example.app"\n', ""),
                          encoding="utf-8")
        manifest = root / "app/src/main/AndroidManifest.xml"
        manifest.write_text(manifest.read_text(encoding="utf-8").replace(
            "<manifest ", '<manifest package="com.example.legacy" '), encoding="utf-8")
        legacy = scan.describe(root, devices=False)
    assert facts.app["application_id"] == "com.example.app", facts.app
    assert facts.app["application_id_by"] == "namespace", facts.app
    by = {v["name"]: v["application_id"] for v in facts.variants}
    assert by == {"release": "com.example.app", "store": "com.example.app", "beta": "com.example.app.beta",
                  "debug": "com.example.app"}, by
    assert "applicationId `com.example.app` (the namespace: no applicationId is set" in text, text[:400]
    assert "  package: com.example.app\n" in draft and "  _source: derived" in draft, draft
    assert ("no applicationId in app/build.gradle.kts or in the build code it runs, and AGP installs the "
            "app as its namespace, `com.example.app` in app/build.gradle.kts") in draft, draft
    assert not any("could not be read" in n for n in facts.notes), facts.notes
    # Set where this does not read it: said, and nothing taken.
    assert elsewhere.app["application_id"] is None, elsewhere.app
    assert any("applicationId = Ids.APP }` in buildSrc/src/main/kotlin/plugin/AppConfigurer.kt" in n
               for n in elsewhere.notes), elsewhere.notes
    assert "  _source: default" in placeholder and "constant or a convention" not in placeholder, placeholder
    assert legacy.app["application_id"] == "com.example.legacy", legacy.app
    assert legacy.app["application_id_by"] == "manifest", legacy.app


@logic("scan: what a plugin of buildSrc sets of release is read, initWith carries it, and the main "
       "manifest makes every variant profileable")
def _(report):
    """A plugin applied by its class, `plugins.apply(AppPlugin::class)`,
    minified `release` in a class of its own, and the app's `store` and
    `beta` start from `release`. None of it was read: `release` came out
    `debuggable ?`, the two others `unknown`, every variant not profileable
    though the main manifest said so, and the draft named no mapping, so the
    first report left R8's names as they were (#1034). The libraries'
    `release`, configured by the same plugin under their own extension, is
    not the app's. A build type the build code configures in a way not read
    is said, in the notes and in the draft.
    """
    from . import scan
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        _plugin_build_types_repo(root)
        facts = scan.describe(root, devices=False)
        draft = "\n".join(scan.skeleton(facts))
        text = scan.render(facts)
        configurer = root / "buildSrc/src/main/kotlin/plugin/AppConfigurer.kt"
        configurer.write_text(configurer.read_text(encoding="utf-8").replace(
            "      buildTypes {", "      buildTypes.configureEach { isProfileable = wanted }\n      buildTypes {"),
            encoding="utf-8")
        wide = scan.describe(root, devices=False)
        wide_draft = "\n".join(scan.skeleton(wide))
    by = {v["name"]: v for v in facts.variants}
    configurer_rel = "buildSrc/src/main/kotlin/plugin/AppConfigurer.kt"
    for name in ("release", "store", "beta"):
        v = by[name]
        assert v["debuggable"] is False and v["profileable"] and v["minified"], v
        assert v["minified_by"] == "release" and v["minified_in"] == configurer_rel, v
        assert v["measure"] == "yes — release-like, and profileable by app/src/main/AndroidManifest.xml", v
    assert by["debug"]["debuggable"] is True and not by["debug"]["minified"], by["debug"]
    assert scan.preferred(facts.variants)["name"] == "release", facts.variants
    assert "  mapping: app/build/outputs/mapping/release/mapping.txt" in draft, draft
    assert (f"minifyEnabled in buildTypes.release of {configurer_rel}, run by the plugin `AppPlugin` "
            "app/build.gradle.kts applies") in draft, draft
    assert f"buildTypes.release in {configurer_rel}, run by the plugin `AppPlugin`" in text, text
    assert "| store | `com.example.app` | no | yes — release-like" in text, text
    assert not any("not read here" in n for n in facts.notes), facts.notes
    assert any("`buildTypes.configureEach { … }` in " + configurer_rel in n for n in wide.notes), wide.notes
    assert "not read: `buildTypes.configureEach { … }` in " + configurer_rel in wide_draft, wide_draft


@logic("scan: a benchmark class whose tests start the app in different ways is a scenario for each test")
def _(report):
    """One class held a cold start with no compiled code, a cold start, a
    warm one and a hot one. The draft named its one scenario after the first
    test, and its filter was the class: `collect` ran all four for 26 minutes
    on a phone, and `analyze` refused the set the window could not read as
    one (#1045). Each test is now a scenario of its own with a filter for
    that test alone, a cold start first; the page sets the first up. How a
    test starts the app may be in a function it calls. A class whose tests
    all start the app one way stays one scenario, named after the class its
    filter runs.
    """
    from . import project_setup, scan
    from .config import Config
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        _android_repo(root)
        (root / "benchmark/src/main/java/StartupBenchmark.kt").write_text(
            "package com.example.benchmark\n"
            "import androidx.benchmark.macro.junit4.MacrobenchmarkRule\n"
            "class StartupBenchmark {\n"
            "  @Test\n  fun hot() = rule.measureRepeated(packageName = \"com.example.app.beta\",\n"
            "    metrics = listOf(StartupTimingMetric()), startupMode = StartupMode.HOT) { startActivityAndWait() }\n\n"
            "  @Test\n  fun coldNone() = start(CompilationMode.None())\n\n"
            "  @Test\n  fun cold() = start(CompilationMode.Partial())\n\n"
            "  private fun start(mode: CompilationMode) = rule.measureRepeated(\n"
            "    packageName = \"com.example.app.beta\", metrics = listOf(StartupTimingMetric()),\n"
            "    compilationMode = mode, startupMode = StartupMode.COLD,\n"
            "  ) { pressHome(); startActivityAndWait() }\n"
            "}\n", encoding="utf-8")
        facts = scan.describe(root, devices=False)
        draft = "\n".join(scan.skeleton(facts))
        text = scan.render(facts)
        path = root / "echolot.yml"
        path.write_text(draft + "\n", encoding="utf-8")
        cfg = Config.load(path)
        hot = Config.load(path, scenario="hot")
        drafted = project_setup.draft(facts)
        written = project_setup.config_text(drafted, 1500) if drafted["can"] else ""
    modes = {t["name"]: (t["start"], t["compilation"]) for t in facts.benchmarks[0]["classes"][0]["modes"]}
    assert modes == {"hot": ("HOT", None), "coldNone": ("COLD", "None()"), "cold": ("COLD", "Partial()")}, modes
    assert cfg.scenarios == ["cold", "coldNone", "hot"] and cfg.scenario_window == "launch", cfg.raw
    assert cfg.runner["gradle_args"] == [
        "-Pandroid.testInstrumentationRunnerArguments.class=com.example.benchmark.StartupBenchmark#cold",
        "-Pandroid.injected.androidTest.leaveApksInstalledAfterRun=true"], cfg.runner
    assert hot.runner["gradle_args"][0].endswith("StartupBenchmark#hot"), hot.runner
    assert "the platform may record no launch for it" in draft, draft
    assert "drives `com.example.app.beta`, cold and hot starts" in text, text
    assert "Its tests start the app in different ways (`hot` HOT; `coldNone` COLD, None(); " in text, text
    assert drafted["can"], drafted
    assert "scenarios:\n  cold:\n    window: {name: launch" in written and "\n    budget_ms: 1500  #" in written, \
        written
    # Which build of the app the module installs, where its own build type
    # is not the app's: the one its matchingFallbacks names.
    variants = [{"name": n, "build_type": n, "flavor_names": []} for n in ("debug", "release")]
    assert scan.app_build_types({"build_types": ["benchmark"], "fallbacks": {"benchmark": ["release"]}},
                                variants) == {"benchmark": "release"}


@logic("collect: several launchers are listed and the project's own is named; runner.activity takes a class name")
def _(report):
    """`… has more than one launcher activity … Set runner.activity` was all
    the error said, with nothing to set it to (#930). It lists what the device
    has and names the one the project's manifest declares. And a class's
    full name in `runner.activity` starts in the configured package, which a
    suffix of the variant's makes another name than the namespace.
    """
    from . import runner
    answers = {
        "resolve-activity": "priority=0 preferredOrder=0 match=0x108000 specificIndex=-1 isDefault=false\n"
                            "android/com.android.internal.app.ResolverActivity\n",
        "query-activities": "2 activities found:\n  Activity #0:\n    priority=0 preferredOrder=0\n"
                            "    com.example.app.demo.debug/com.example.app.Launcher\n"
                            "  Activity #1:\n    priority=0 preferredOrder=0\n"
                            "    com.example.app.demo.debug/leakcanary.internal.activity.LeakLauncherActivity\n",
    }
    real = runner._run
    runner._run = lambda args, **kw: next(v for k, v in answers.items() if k in args)
    try:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _build_logic_repo(root)
            try:
                runner.resolve_activity("SERIAL", "com.example.app.demo.debug", root)
            except runner.RunnerError as e:
                said = str(e)
            else:
                raise AssertionError("the chooser was taken for the app's launcher")
    finally:
        runner._run = real
    assert "com.example.app.demo.debug/leakcanary.internal.activity.LeakLauncherActivity" in said, said
    assert 'declares com.example.app.Launcher, so `activity: "com.example.app.Launcher"`' in said, said
    assert runner.started("com.example.app.Launcher", "com.example.app.demo") == \
        "com.example.app.demo/com.example.app.Launcher"
    assert runner.started("com.example.app/.Main", "com.example.app.demo") == "com.example.app/.Main"
    try:
        runner.started(".Launcher", "com.example.app.demo")
    except runner.RunnerError as e:
        assert "full name" in str(e), e
    else:
        raise AssertionError("a name under the namespace was started under the package")


# --- the markers table -----------------------------------------------------

@check("markers: every planted name is measured, whatever the detectors say")
def _(report):
    """The number an agent wants about a marker it planted, every time.

    A detector shows a marker only where a threshold says so. On a real hunt
    the subagent ran `names` once per trace in a shell loop and wrote a
    python script to get a table of its own markers with medians per run.
    The report carries that table now: the temporary prefix and whatever
    `domains` lists, thread sections and async ones, self time from the same
    child sum the detectors use.
    """
    m = report["markers"]
    assert m["prefix"] == "AGENTTMP_", m
    rows = {r["location"]: r for r in m["rows"]}
    assert "AGENTTMP_seed_first" in rows, sorted(rows)
    first = rows["AGENTTMP_seed_first"]
    # 60 ms wrapping 2 + 2 + 24 + 24 ms of children: 8 ms of its own.
    assert first["count"] == 1 and first["total_ms"] == 60.0, first
    assert first["self_ms"] == 8.0, f"self time is the difference: {first}"
    assert first["detail"] == "SeedWorker", first
    # The one-level-too-deep marker is a row too, three times in each of two
    # wrappers: six occurrences, 52 ms.
    preset = rows["AGENTTMP_insert_preset"]
    assert (preset["count"], preset["total_ms"]) == (6, 52.0), preset
    # Nothing but the prefix, since this config lists no domains.
    assert all(n.startswith("AGENTTMP_") for n in rows), sorted(rows)
    assert m["absent"] == [], m["absent"]


@check("markers: a domains entry is measured, async or not, and an unseen one is named")
def _(report):
    from .config import Config
    from .report import to_markdown
    cfg = {**FIXTURE_CONFIG, "domains": [
        {"slice": "Screen.loaded", "module": ":app"},
        {"slice": "collection_mapping", "module": ":feature:collection"},
        {"slice": "never_there", "module": ":app"},
    ]}
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp) / "markers.perfetto-trace"
        path.write_bytes(fixture.build())
        rep = _analyze(path, Config(cfg))
    rows = {r["location"]: r for r in rep["markers"]["rows"]}
    # The async section: 700 ms on no thread, and the table says so.
    assert rows["Screen.loaded"]["total_ms"] == 700.0, rows["Screen.loaded"]
    assert rows["Screen.loaded"]["detail"] == "(async)", rows["Screen.loaded"]
    # A thread's section, on the thread it ran on.
    assert rows["collection_mapping"]["total_ms"] == 120.0, rows["collection_mapping"]
    assert rows["collection_mapping"]["detail"] == "m.example.app", rows["collection_mapping"]
    # And the one the window never held is a fact, not a silence.
    assert rep["markers"]["absent"] == ["never_there"], rep["markers"]["absent"]
    text = to_markdown(rep)
    assert "## Markers" in text and "| Screen.loaded |" in text, text[:2000]
    assert "Not in the window: `never_there`" in text, text[:2000]


@logic("markers: the build on the phone is read whether its grep ends a name with a zero "
       "byte or a line break, and a grep that answers otherwise is the reason given")
def _(report):
    """`collect` reads every prefixed name out of the code of the build on the
    phone before it records (#393), with the phone's own `grep -z -o`. How
    grep ends what it prints is its own: toybox, on Android, ends each name
    with the zero byte it read it by, BSD grep on a Mac with a line break.
    Read by lines only, a phone with Android 15 never answered: grep's own
    test took in the line after it, and the reason given was that `pm path`
    lists no APK, while it listed it fine (#907). A phone that cannot tell
    says why, and never reads as a build without the markers.
    """
    from . import runner
    read = runner._build_names_read
    test = "echolot-selftest AGENTTMP_echolot"
    apk = "echolot-apk  14678464                     3 files\n"
    for end in ("\0", "\n"):
        out = f"{test}{end}\n{apk}AGENTTMP_a{end}AGENTTMP_load_42{end}\necholot-grep 0\n"
        for said in (out, out.replace("\n", "\r\n")):
            assert read(said, "AGENTTMP_") == ({"AGENTTMP_a", "AGENTTMP_load_42"}, ""), \
                (repr(said), read(said, "AGENTTMP_"))
    # What that phone answered the first version of the script: no name found.
    first = f"{test}\0{apk}echolot-grep 1\n"
    assert read(first, "AGENTTMP_") == (set(), ""), read(first, "AGENTTMP_")
    # A grep that printed nothing for its test is the reason, APK or none.
    names, why = read("\n\necholot-grep 2\n", "AGENTTMP_")
    assert names is None and why.startswith("`grep` on the phone") \
        and why.endswith("it printed nothing)"), why


@check("markers: the code's temporary markers, none of them in the traces, are said with the build")
def _(report):
    """A round recorded straight after `mark --apply` holds none of its markers.

    In launch and command modes `collect` records the build on the phone, and
    a hunt that recorded with no build in between found its markers missing,
    put that down to the trace, and closed at medium confidence (#390). The
    names on the code's tagged lines are held against every prefixed name in
    the traces, and the report says so only when none of them is there, with
    the task that builds and installs the variant the config measures.
    """
    import copy

    from .main import _markers_against_code
    from .report import to_markdown
    assert report["markers"]["in_trace"] == [
        "AGENTTMP_insert_preset", "AGENTTMP_parse_json", "AGENTTMP_seed_again",
        "AGENTTMP_seed_first", "AGENTTMP_seed_third"], report["markers"]["in_trace"]

    def said(root: Path) -> tuple[dict | None, str]:
        rep = copy.deepcopy(report)
        with recorder.isolated():
            _markers_against_code(rep, Config.load(root / "echolot.yml"))
        return rep["markers"].get("unbuilt"), to_markdown(rep)

    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        _android_repo(root)
        (root / "echolot.yml").write_text(
            "project:\n  package: com.example.app\nrunner:\n  mode: launch\n", encoding="utf-8")
        source = root / "app/src/main/java/com/example/app/App.kt"
        pair = ('    android.os.Trace.beginSection("{}") // echolot:mark\n'
                "    android.os.Trace.endSection() // echolot:mark\n")
        source.write_text("class App {\n" + pair.format("AGENTTMP_app_oncreate") + "}\n",
                          encoding="utf-8")
        unbuilt, text = said(root)
        source.write_text(source.read_text(encoding="utf-8")
                          + pair.format("AGENTTMP_seed_first"), encoding="utf-8")
        one_there, _ = said(root)
        (root / "echolot.yml").write_text(
            "project:\n  package: com.example.app\nrunner:\n  mode: gradle\n", encoding="utf-8")
        source.write_text("class App {\n" + pair.format("AGENTTMP_app_oncreate") + "}\n",
                          encoding="utf-8")
        gradle, gradle_text = said(root)
    assert unbuilt == {"names": ["AGENTTMP_app_oncreate"],
                       "files": ["app/src/main/java/com/example/app/App.kt"],
                       "mode": "launch",
                       "install": [":app:installProdBenchmark", ":app:installProdRelease"]}, unbuilt
    assert ("The temporary marker `AGENTTMP_app_oncreate` is in the code and not in these "
            "traces: the app on the phone was built before it. Build and install the app "
            "with `./gradlew :app:installProdBenchmark`") in text, text[:3000]
    # One of them is in the build: the rest wrap code the scenario does not run.
    assert one_there is None, one_there
    # The macrobenchmark builds the app, so it is the recording that is older.
    assert gradle["install"] == [] and "In gradle mode `echolot collect` builds" in gradle_text, \
        gradle_text[:3000]


@check("markers: names the traces hold and no string in the code makes are said with the build")
def _(report):
    """A round recorded from the build made before `mark --remove`.

    The build on the phone keeps the markers until it is built again, and with
    them it lacks every change made to the code since: a round from it,
    compared as if it had the fix, says the fix did nothing (#393). Every
    prefixed name in the traces is held against every string in the code,
    tagged or not, and a name the code puts together at run time makes every
    name that starts with its fixed part.
    """
    import copy

    from .main import _markers_against_code
    from .report import to_markdown

    def said(root: Path) -> tuple[dict | None, str]:
        rep = copy.deepcopy(report)
        with recorder.isolated():
            _markers_against_code(rep, Config.load(root / "echolot.yml"))
        return rep["markers"].get("removed"), to_markdown(rep)

    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        _android_repo(root)
        (root / "echolot.yml").write_text(
            "project:\n  package: com.example.app\nrunner:\n  mode: launch\n", encoding="utf-8")
        source = root / "app/src/main/java/com/example/app/App.kt"
        # Four of the trace's five: two tagged, one added by hand without the
        # tag, one put together from a template.
        kept = ("class App {\n"
                '    android.os.Trace.beginSection("AGENTTMP_seed_first") // echolot:mark\n'
                "    android.os.Trace.endSection() // echolot:mark\n"
                '    android.os.Trace.beginSection("AGENTTMP_seed_again") // echolot:mark\n'
                "    android.os.Trace.endSection() // echolot:mark\n"
                '    fun parse() = trace("AGENTTMP_parse_json") { }\n'
                '    fun insert(n: String) = trace("AGENTTMP_insert_$n") { }\n')
        source.write_text(kept + "}\n", encoding="utf-8")
        removed, text = said(root)
        source.write_text(kept + '    val third = "AGENTTMP_seed_third"\n}\n', encoding="utf-8")
        every_one, _ = said(root)
        (root / "echolot.yml").write_text(
            "project:\n  package: com.example.app\nrunner:\n  mode: gradle\n", encoding="utf-8")
        source.write_text(kept + "}\n", encoding="utf-8")
        gradle, gradle_text = said(root)
    assert removed == {"names": ["AGENTTMP_seed_third"], "mode": "launch",
                       "install": [":app:installProdBenchmark", ":app:installProdRelease"]}, removed
    assert ("The temporary marker `AGENTTMP_seed_third` is in these traces and nowhere in the "
            "code: the app on the phone was built before it was taken out, and has none of the "
            "changes made to the code since. Build and install the app with `./gradlew "
            ":app:installProdBenchmark`") in text, text[:3000]
    # The code makes every name the traces hold: nothing was taken out.
    assert every_one is None, every_one
    # The macrobenchmark builds the app from the code, so the traces are older.
    assert gradle["install"] == [] and ("the traces were recorded before it was taken out. In "
                                        "gradle mode `echolot collect` builds the app from the "
                                        "code as it is now") in gradle_text, gradle_text[:3000]


@check("markers: a temporary marker in C or C++ is in the code, not taken out of it")
def _(report):
    """The last marker of a hunt behind a JNI call goes into the C++ body.

    The walk was Kotlin and Java alone, and `analyze` said the name in the
    traces was "nowhere in the code" and asked for a build and a new
    recording, over a build that was current (#1009). C and C++ are read
    like the rest; a literal the compiler joins to the next one — a macro's
    `"AGENTTMP_" #x` — is the fixed start of the names it makes.
    """
    import copy

    from .main import _markers_against_code

    def removed(root: Path) -> dict | None:
        rep = copy.deepcopy(report)
        with recorder.isolated():
            _markers_against_code(rep, Config.load(root / "echolot.yml"))
        return rep["markers"].get("removed")

    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        _android_repo(root)
        (root / "echolot.yml").write_text(
            "project:\n  package: com.example.app\nrunner:\n  mode: launch\n", encoding="utf-8")
        (root / "app/src/main/java/com/example/app/App.kt").write_text(
            "class App {\n"
            '    fun a() = trace("AGENTTMP_seed_first") { }\n'
            '    fun b() = trace("AGENTTMP_seed_again") { }\n'
            '    fun c() = trace("AGENTTMP_parse_json") { }\n'
            '    fun d(n: String) = trace("AGENTTMP_insert_$n") { }\n}\n', encoding="utf-8")
        native = root / "app/src/main/cpp/bridge.cpp"
        native.parent.mkdir(parents=True)
        native.write_text('void Seed() {\n  ATrace_beginSection("AGENTTMP_seed_third");\n'
                          "  Load();\n  ATrace_endSection();\n}\n", encoding="utf-8")
        in_cpp = removed(root)
        native.unlink()
        header = root / "app/src/main/cpp/trace.h"
        header.write_text('#define SEED(x) ATrace_beginSection("AGENTTMP_seed_" #x)\n',
                          encoding="utf-8")
        joined = removed(root)
        header.unlink()
        gone = removed(root)
    assert in_cpp is None, in_cpp
    assert joined is None, joined
    # Without either, the name is one the code no longer makes, as before.
    assert gone is not None and gone["names"] == ["AGENTTMP_seed_third"], gone


# --- the domains map -------------------------------------------------------

def _sample_repo(root: Path) -> None:
    """A mini repo: two modules, three forms of instrumentation, one trap."""
    (root / "build.gradle.kts").write_text("", encoding="utf-8")
    for module in ("app", "feature/collection"):
        (root / module).mkdir(parents=True, exist_ok=True)
        (root / module / "build.gradle.kts").write_text("", encoding="utf-8")

    src = root / "feature/collection/src/main/kotlin"
    src.mkdir(parents=True)
    (src / "Mapper.kt").write_text(
        "package feature.collection\n"
        "import androidx.tracing.trace\n"
        "\n"
        "class CollectionMapper {\n"
        "    fun mapEntities(raw: List<Raw>) = trace(\"collection_mapping\") {\n"
        "        raw.map { it.toDomain() }\n"
        "    }\n"
        "}\n", encoding="utf-8")

    java = root / "app/src/main/java"
    java.mkdir(parents=True)
    (java / "Startup.java").write_text(
        "package app;\n"
        "import android.os.Trace;\n"
        "public class Startup {\n"
        "    public void initGraph() {\n"
        "        Trace.beginSection(\"di_graph_init\");\n"
        "    }\n"
        "    public void dynamic(String tag) {\n"
        "        Trace.beginSection(tag);\n"
        "    }\n"
        "}\n", encoding="utf-8")

    # The trap: a logging function with the same name but no tracing import,
    # and a logger's own `trace` handed a variable.
    (java / "Noise.kt").write_text(
        "package app\n"
        "fun handle() { trace(\"this is a log line, not instrumentation\") }\n"
        "fun report(message: String) { log.trace(message) }\n",
        encoding="utf-8")

    # Names held in constants and passed through a wrapper of the project's
    # own — the shape every marker took on a real project, where the map
    # came back empty over the whole tree. The declaration is one
    # module, the calls another, and one constant is split across two lines
    # the way a formatter leaves a long one.
    (src / "Marks.kt").write_text(
        "package feature.collection\n"
        "object Marks {\n"
        "    const val LOAD = \"collection_load\"\n"
        "    const val SPLIT =\n"
        "        \"collection_split\"\n"
        "    const val RESULT = \"result_error\"\n"
        "}\n", encoding="utf-8")
    (java / "Loader.kt").write_text(
        "package app\n"
        "import feature.collection.Marks\n"
        "import feature.collection.Marks.LOAD\n"
        "class CollectionLoader(private val traces: Traces) {\n"
        "    fun load(): Items {\n"
        "        AppTraces.start(LOAD)\n"
        "        TimeProfiler.start(Marks.LOAD)\n"
        "        trace.putAttribute(Marks.RESULT, \"x\")\n"
        "        AppTraces.start(NOT_A_CONSTANT)\n"
        "        log.trace(Marks.RESULT)\n"
        "        AppTraces.stop(LOAD)\n"
        "        return traces.trace<Items>(Marks.SPLIT) { fetch() }\n"
        "    }\n"
        "}\n", encoding="utf-8")
    # A benchmark reading the marker is not the app writing it, and a test
    # faking it is not either. The benchmark is a macrobenchmark module, whose
    # code lives in `src/main` where the scan does look, so the rule that
    # keeps `TraceSectionMetric` out is what holds it back; the fake sits in
    # `androidTest`, which the scan skips whole.
    (root / "benchmark").mkdir()
    (root / "benchmark/build.gradle.kts").write_text("", encoding="utf-8")
    bench = root / "benchmark/src/main/java"
    bench.mkdir(parents=True)
    (bench / "Bench.kt").write_text(
        "package benchmark\n"
        "import feature.collection.Marks\n"
        "val metrics = listOf(TraceSectionMetric(Marks.LOAD))\n",
        encoding="utf-8")
    fake = root / "app/src/androidTest/java"
    fake.mkdir(parents=True)
    (fake / "Fake.kt").write_text(
        "package app\n"
        "import feature.collection.Marks\n"
        "fun fake() { AppTraces.start(Marks.LOAD) }\n",
        encoding="utf-8")

    # The build directory must not be scanned.
    build = root / "app/build/generated"
    build.mkdir(parents=True)
    (build / "Gen.kt").write_text(
        "import androidx.tracing.trace\n"
        "fun g() { trace(\"generated_noise\") }\n", encoding="utf-8")


@logic("domains: names, modules and hints are gathered from the sources")
def _(report):
    from . import domains as dm
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        _sample_repo(root)
        sites, _ = dm.scan(root)
        found = {s.name: s for s in sites}

    assert set(found) == {"collection_mapping", "di_graph_init",
                          "collection_load", "collection_split"}, sorted(found)
    assert found["collection_mapping"].module == ":feature:collection"
    assert found["di_graph_init"].module == ":app"
    # The hint must lead into the method, not the class: otherwise it is
    # useless in a file with two dozen methods.
    assert found["di_graph_init"].symbol == "method initGraph", found
    assert found["collection_mapping"].symbol == "fun mapEntities", found


@logic("domains: a name held in a constant is mapped to the call, not the declaration")
def _(report):
    """`object Marks { const val X = "x" }` and `AppTraces.start(X)`.

    Every marker on a real project was written this way, through a wrapper
    of the project's own, and the map came back empty over the whole
    tree: "no instrumentation", to an agent that then asked the human how
    to make the markers visible. The literal is at the declaration; the
    place worth naming is the call, which is where the work is.
    """
    from . import domains as dm
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        _sample_repo(root)
        sites, stats = dm.scan(root)
        by_name = {}
        for s in sites:
            by_name.setdefault(s.name, []).append(s)
        text = "\n".join(dm.render(sites, stats, root))

    loading = by_name["collection_load"]
    assert [s.path.name for s in loading] == ["Loader.kt"], loading
    assert loading[0].line == 6 and loading[0].via == "LOAD", loading
    assert loading[0].symbol == "fun load", loading
    # The one across two lines, called with a type argument and qualified.
    split = by_name["collection_split"]
    assert len(split) == 1 and split[0].via == "Marks.SPLIT", split
    # What must not be a site: a profiler handed the same constant, an
    # attribute the trace was given, a logger handed a constant, an
    # identifier no constant declares, the end of the section, a benchmark
    # reading the marker, a test faking it.
    assert "result_error" not in by_name, sorted(by_name)
    assert len(loading) == 1, "the profiler, the end, the benchmark or the test got in"
    # And the reader is told at the line what to grep for, since the literal
    # is not there.
    assert "Loader.kt:6 — fun load, via LOAD" in text, text
    assert "2 of them name the slice through a constant" in text, text


@logic("domains: a logger named trace is not mistaken for instrumentation")
def _(report):
    from . import domains as dm
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        _sample_repo(root)
        sites, stats = dm.scan(root)
        names = {s.name for s in sites}
        noise = [s for s in stats.values() if s.module == ":app"]
    # Without an androidx.tracing import, a bare trace(...) is someone else's
    # function.
    assert "this is a log line, not instrumentation" not in names, names
    # And `log.trace(message)` is no name built at runtime: the one counted in
    # :app is `Trace.beginSection(tag)`.
    assert sum(s.dynamic for s in noise) == 1, noise
    # And generated code is no place for hypotheses.
    assert "generated_noise" not in names, names


@logic("domains: non-literal names are counted, not lost")
def _(report):
    from . import domains as dm
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        _sample_repo(root)
        _, stats = dm.scan(root)
    # Trace.beginSection(tag) is visible in the trace but will never reach the
    # map — that has to be said out loud, or the gap looks like its absence.
    assert sum(s.dynamic for s in stats.values()) == 1, stats


@logic("process mask: a wide match names a few alternatives, not hundreds")
def _(report):
    import contextlib
    import io
    from .analyze import _OTHERS_SHOWN, _resolve_process

    class _FakeTP:
        # 641 processes, as `*` gives on a real device: the chosen one plus
        # six hundred others that must not become a fifteen-kilobyte line.
        def query(self, sql):
            return [{"upid": i, "pid": 1000 + i, "name": f"proc{i}",
                     "slices": 1000 - i} for i in range(641)]

    err = io.StringIO()
    with contextlib.redirect_stderr(err):
        procs = _resolve_process(_FakeTP(), "*")
    assert len(procs) == 641, "every candidate is still returned to the caller"
    line = err.getvalue()
    assert "matched 641 processes" in line, line
    assert f"and {641 - 1 - _OTHERS_SHOWN} more" in line, line
    assert len(line) < 400, f"the warning is {len(line)} chars long"


# --- mark ------------------------------------------------------------------

def _mark_repo(root: Path, *, app="ExampleApp", act="MainActivity", theme="AppTheme",
               nav="AppNavHost", pkg="com.example.app", app_return=False,
               launcher=True, second_app=False, one_line=False,
               unclosed=False) -> None:
    """A Kotlin + Compose app: manifest, Application, launcher Activity with
    setContent, a theme and a nav host in two modules, Room in a core module.

    Every name is a parameter so the same tree can be built with nonsense
    names — `mark` must give the same skeleton, source for source.
    """
    (root / "settings.gradle.kts").write_text("", encoding="utf-8")
    for module in ("app", "feature/home", "core/database", "core/ui"):
        (root / module).mkdir(parents=True, exist_ok=True)
        (root / module / "build.gradle.kts").write_text(
            f'android {{ namespace = "{pkg}{"" if module == "app" else "." + module.replace("/", ".")}" }}\n',
            encoding="utf-8")
    main = root / "app/src/main"
    (main / "kotlin/x").mkdir(parents=True)
    filt = ("<intent-filter><action android:name=\"android.intent.action.MAIN\" />"
            "<category android:name=\"android.intent.category.LAUNCHER\" /></intent-filter>"
            if launcher else "")
    (main / "AndroidManifest.xml").write_text(
        f'<manifest xmlns:android="http://schemas.android.com/apk/res/android">\n'
        f'  <application android:name=".{app}">\n'
        f'    <activity android:name=".ui.{act}" android:exported="true">{filt}</activity>\n'
        f'    <activity android:name=".ui.Other" />\n'
        f'  </application>\n</manifest>\n', encoding="utf-8")
    ret = "        if (BuildConfig.DEBUG) return\n" if app_return else ""
    (main / f"kotlin/x/{app}.kt").write_text(
        f"package {pkg}\n\nclass {app} : Application() {{\n"
        f"    override fun onCreate() {{\n        super.onCreate()\n{ret}"
        f"        // a string with a brace: \"}}\" and a comment }} here\n"
        f"        init()\n    }}\n}}\n", encoding="utf-8")
    if unclosed:
        # A `setContent {` whose brace is never closed — what a file caught
        # mid-edit looks like. Deliberately three `}` short of balancing to the
        # end of the file — the theme's, `setContent`'s and `onCreate`'s — so
        # `match_brace` walks off it and returns None.
        body = (
            f"    override fun onCreate(savedInstanceState: Bundle?) {{\n"
            f"        super.onCreate(savedInstanceState)\n"
            f"        setContent {{\n            {theme} {{\n"
            f"                {nav}(start = true)\n")
    body = body if unclosed else (
        f"    override fun onCreate(b: Bundle?) {{ super.onCreate(b); "
        f"setContent {{ {theme} {{ {nav}(start = true) }} }} }}\n"
        if one_line else
        f"    override fun onCreate(savedInstanceState: Bundle?) {{\n"
        f"        super.onCreate(savedInstanceState)\n"
        f"        setContent {{\n            {theme} {{\n                Surface(modifier = Modifier) {{\n"
        f"                    {nav}(start = true)\n                }}\n            }}\n        }}\n"
        f"    }}\n")
    (main / f"kotlin/x/{act}.kt").write_text(
        f"package {pkg}.ui\n\nclass {act} : ComponentActivity() {{\n"
        + body + "}\n", encoding="utf-8")
    ui = root / "core/ui/src/main/kotlin"
    ui.mkdir(parents=True)
    (ui / "Theme.kt").write_text(
        f"package {pkg}.core.ui\n\n@Composable\nfun {theme}(content: @Composable () -> Unit) {{\n"
        f"    MaterialTheme(content = content)\n}}\n", encoding="utf-8")
    home = root / "feature/home/src/main/kotlin"
    home.mkdir(parents=True)
    (home / "Nav.kt").write_text(
        f"package {pkg}.feature.home\n\n@Composable\nfun {nav}(start: Boolean) {{\n"
        f"    NavHost(startDestination = \"home\") {{ }}\n}}\n", encoding="utf-8")
    # --pools: one pool the JDK will name, and two shapes that must stay out.
    # `setNameFormat` and `HandlerThread` both answer the question already —
    # counting them found fifteen sites on a real project where four were real.
    conc = root / "core/ui/src/main/kotlin"
    (conc / "Pools.kt").write_text(
        f"package {pkg}.core.ui\n\n"
        "val io = Executors.newSingleThreadExecutor()\n"
        "val named = Executors.newFixedThreadPool(\n"
        "    2, ThreadFactoryBuilder().setNameFormat(\"sync-%d\").build())\n"
        "val looper = HandlerThread(\"tracker\")\n", encoding="utf-8")

    db = root / "core/database/src/main/kotlin"
    db.mkdir(parents=True)
    (db / "Db.kt").write_text(
        f"package {pkg}.core.database\n\nfun open(ctx: Context) =\n"
        f"    Room.databaseBuilder(ctx, AppDb::class.java, \"app.db\").build()\n",
        encoding="utf-8")
    if second_app:
        wear = root / "wear/src/main"
        (wear / "kotlin").mkdir(parents=True)
        (root / "wear/build.gradle.kts").write_text(
            f'android {{ namespace = "{pkg}.wear" }}\n', encoding="utf-8")
        (wear / "AndroidManifest.xml").write_text(
            '<manifest xmlns:android="http://schemas.android.com/apk/res/android">\n'
            '  <application><activity android:name=".WearActivity">'
            '<intent-filter><action android:name="android.intent.action.MAIN" />'
            '<category android:name="android.intent.category.LAUNCHER" /></intent-filter>'
            '</activity></application>\n</manifest>\n', encoding="utf-8")
        # A block body over several lines: this tree is about which module
        # `--module` picks, and a one-line body is refused for its own
        # reasons in "mark: a block written on one line is refused, never
        # mangled".
        (wear / "kotlin/WearActivity.kt").write_text(
            f"package {pkg}.wear\nclass WearActivity : ComponentActivity() {{\n"
            f"    override fun onCreate(b: Bundle?) {{\n"
            f"        super.onCreate(b)\n    }}\n}}\n",
            encoding="utf-8")


def _shape(pl) -> list[tuple[str, str, bool]]:
    return [(p.kind, p.source, p.applicable) for p in pl.proposals]


@logic("mark: the skeleton comes from the platform's vocabulary, not the project's names")
def _(report):
    from . import mark as mk
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        _mark_repo(root)
        pl = mk.plan(root, package="com.example.app",
                     allowed=["app/src/main", "feature/home/src/main"])
        assert pl.module == ":app" and not pl.ambiguity, (pl.module, pl.ambiguity)
        shape = _shape(pl)
        assert shape == [
            ("app_oncreate", "manifest+lifecycle", True),
            ("activity_oncreate", "manifest+lifecycle", True),
            ("set_content", "api", True),
            # composables one hop from setContent, ordered by file: never
            # applicable, since a composable is wrapped at its call site; the
            # theme, in core/ui, is outside allowed as well
            ("compose_root", "call-from-setContent", False),
            ("compose_root", "call-from-setContent", False),
            ("room_open", "api", False),
        ], shape
    by = {p.marker: p for p in pl.proposals}
    assert by["AGENTTMP_compose_AppTheme"].file == "core/ui/src/main/kotlin/Theme.kt"
    assert "outside instrumentation.allowed" in by["AGENTTMP_compose_AppTheme"].reason
    assert by["AGENTTMP_compose_AppNavHost"].file == "feature/home/src/main/kotlin/Nav.kt"
    assert by["AGENTTMP_room_open"].file == "core/database/src/main/kotlin/Db.kt"
    # the string "}" and the comment "}" in onCreate did not confuse the brace match
    assert by["AGENTTMP_app_oncreate"].applicable and by["AGENTTMP_app_oncreate"].close_at
    assert any("runtime-tracing" in n for n in pl.notes), pl.notes

    # the same tree, every name nonsense: same skeleton, source for source
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        _mark_repo(root, app="Zq1", act="Yx2", theme="Wv3", nav="Ut4", pkg="a.b.c")
        pl2 = mk.plan(root, package="a.b.c", allowed=["app/src/main", "feature/home/src/main"])
        assert _shape(pl2) == shape, (_shape(pl2), shape)
        # and it says so in the markers, with the project's own words
        assert {p.marker for p in pl2.proposals} >= {"AGENTTMP_compose_Wv3", "AGENTTMP_compose_Ut4"}


@logic("mark: what it cannot see it says — no launcher, two launchers; an early return is closed")
def _(report):
    from . import mark as mk
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        _mark_repo(root, launcher=False)
        pl = mk.plan(root)
        assert not pl.proposals and any("no launcher Activity" in n for n in pl.notes), pl.notes
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        _mark_repo(root, second_app=True)
        pl = mk.plan(root)   # no package to break the tie
        assert pl.ambiguity and not pl.proposals, (pl.ambiguity, pl.proposals)
        pl = mk.plan(root, package="com.example.app")
        assert pl.module == ":app" and not pl.ambiguity, (pl.module, pl.ambiguity)
        pl = mk.plan(root, module=":wear")
        assert pl.module == ":wear" and _shape(pl)[:1] == [("activity_oncreate", "manifest+lifecycle", True)], _shape(pl)
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        _mark_repo(root, app_return=True)
        pl = mk.plan(root, package="com.example.app")
        app = next(p for p in pl.proposals if p.kind == "app_oncreate")
        # A function body takes its end in a `finally`: the return skips nothing.
        assert app.applicable, app
    # Every refusal carries its reason. A row printed with `·` and nothing
    # after it reads as the tool declining without saying why, and a reader
    # cannot tell that from a bug. An unclosed brace was the one shape that
    # produced it: `find_lambda` finds the `{`, `match_brace` returns None,
    # and the proposal came out not applicable with an empty reason.
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        _mark_repo(root, unclosed=True)
        pl = mk.plan(root, package="com.example.app")
        for p in pl.proposals:
            assert p.applicable or p.reason, \
                f"refused without saying why: {p.kind} in {p.file}"
        sc = next((p for p in pl.proposals if p.kind == "set_content"), None)
        assert sc is not None and not sc.applicable, _shape(pl)
        assert "closing brace" in sc.reason, sc.reason

    # the same tree twice: byte-identical
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        _mark_repo(root)
        a = "\n".join(mk.render(mk.plan(root, package="com.example.app")))
        b = "\n".join(mk.render(mk.plan(root, package="com.example.app")))
        assert a == b


@logic("mark: the base class is the supertype written with a constructor call, wherever "
       "it stands in the list, and a base without a body has no onCreate of its own")
def _(report):
    """`class App : Injectable, Middle()` names an interface first. The first
    name after the colon was taken for the base, no source declares it as a
    class, and the walk to the onCreate the app inherits never started: on
    DuckDuckGo's browser, "does not override onCreate" over the method that
    holds its cold start (#1075). And `abstract class Middle : BaseApp()`,
    written without a body, took the body of the next class in its file —
    an Activity's onCreate would have been the Application's row."""
    from . import mark as mk
    files = {
        "app/src/main/AndroidManifest.xml":
            '<manifest xmlns:android="http://schemas.android.com/apk/res/android">\n'
            '  <application android:name=".App">\n'
            '    <activity android:name=".Settings" android:exported="true"><intent-filter>'
            '<action android:name="android.intent.action.MAIN" />'
            '<category android:name="android.intent.category.LAUNCHER" />'
            '</intent-filter></activity>\n  </application>\n</manifest>\n',
        "app/src/main/kotlin/x/App.kt":
            "@Keep\nopen class App :\n    Injectable, // an interface, written first\n"
            "    Middle<Component>() {\n    override fun hook() {}\n}\n",
        "app/src/main/kotlin/x/Middle.kt":
            "abstract class Middle<T : Any> : BaseApp()\n\n"
            "class Settings : Activity() {\n"
            "    override fun onCreate(state: Bundle?) {\n        super.onCreate(state)\n    }\n}\n",
        "app/src/main/kotlin/x/BaseApp.kt":
            "abstract class BaseApp : Application() {\n"
            "    final override fun onCreate() {\n        super.onCreate()\n        hook()\n    }\n\n"
            "    abstract fun hook()\n}\n",
        "app/src/main/kotlin/x/Injectable.kt": "interface Injectable\n",
    }
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        for rel, text in files.items():
            (root / rel).parent.mkdir(parents=True, exist_ok=True)
            (root / rel).write_text(text, encoding="utf-8")
        pl = mk.plan(root)
        app = next((p for p in pl.proposals if p.kind == "app_oncreate"), None)
        assert app is not None and app.file == "app/src/main/kotlin/x/BaseApp.kt" \
            and app.line == 2 and app.applicable and "which App inherits" in app.what, \
            (app, pl.notes)
        act = next((p for p in pl.proposals if p.kind == "activity_oncreate"), None)
        assert act is not None and act.file == "app/src/main/kotlin/x/Middle.kt", act
    # Java: the base after `extends`, not a type parameter's bound, nor a
    # comment's word; `implements` and `permits` name no base.
    assert mk.base_classes("public class A<T extends Bound> extends /* Old */ Base<T>"
                           " implements I, J {", "A") == ["Base"]
    assert mk.base_classes("public sealed class A implements I permits B, C {", "A") == []
    # Kotlin: delegation is to an interface; a primary constructor calls the base.
    assert mk.base_classes("class A(val f: () -> Int = { g(h()) }) : I by impl(), J, Base() {",
                           "A") == ["Base"]
    assert mk.base_classes("class A(val x: Int) : I, J {", "A") == []


@logic("mark: what the project has for composition tracing is looked up, not assumed")
def _(report):
    """The note read two build scripts and spoke about the whole project.

    `runtime-tracing` is what puts composable names in a trace, and the check
    for it read `app/build.gradle{.kts}` and nothing else. A project that
    declares the library in `gradle/libs.versions.toml`, or applies it from a
    convention plugin in another module, was told it had nothing — and so was
    a project carrying `androidx.tracing:tracing-perfetto`, the library
    runtime-tracing is built on. Being told to start from zero by a tool that
    did not look is worse than not being told.
    """
    from . import mark as mk

    def note(root):
        return next((n for n in mk.plan(root, package="com.example.app").notes
                     if "tracing" in n), "")

    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        _mark_repo(root)
        assert "not among the app module's" in note(root), note(root)

        catalog = root / "gradle" / "libs.versions.toml"
        catalog.parent.mkdir()
        catalog.write_text('androidx-tracing-perfetto = { module = '
                           '"androidx.tracing:tracing-perfetto" }\n', encoding="utf-8")
        said = note(root)
        assert "tracing-perfetto is already here" in said and "libs.versions.toml" in said, said

        catalog.write_text(catalog.read_text(encoding="utf-8")
                           + 'androidx-compose-runtime-tracing = { module = '
                             '"androidx.compose.runtime:runtime-tracing" }\n',
                           encoding="utf-8")
        assert "in the version catalog" in note(root), note(root)

        # applied somewhere else in the build: named, not called absent
        home = root / "feature" / "home" / "build.gradle.kts"
        home.write_text(home.read_text(encoding="utf-8")
                        + "dependencies { implementation(libs.androidx.compose.runtime.tracing) }\n",
                        encoding="utf-8")
        said = note(root)
        assert "feature/home/build.gradle.kts" in said and ":app" in said, said

        # and in the app module itself: nothing left to say
        app = root / "app" / "build.gradle.kts"
        app.write_text(app.read_text(encoding="utf-8")
                       + "dependencies { implementation(libs.androidx.compose.runtime.tracing) }\n",
                       encoding="utf-8")
        assert note(root) == "", note(root)


@logic("mark --pools: the places the JDK will name, and the ones already named")
def _(report):
    """The third way in, and the only one that starts from the report.

    A detector says a thread burned three seconds. The thread is called
    `pool-7-thread-1`, and nothing in the repository is called that — the JDK
    named it. Marking the work is the wrong first move: you do not know what
    the work is, which is the complaint. Naming the pool is cheaper and does
    not need to know — one edit at the place it is made covers everything that
    will ever run on it, and every detector already groups by thread name.

    Two shapes must stay out, and both were found on real projects: a factory
    that already sets a name, and `HandlerThread`, which takes one as its
    first argument. Counting those found fifteen sites on a codebase where
    four were real.
    """
    from . import mark as mk

    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        _mark_repo(root)
        pl = mk.plan_pools(root)
        found = {(p.file, p.line): p for p in pl.proposals}
        assert len(found) == 1, _shape(pl)

        p = next(iter(found.values()))
        assert p.kind == "pool_name" and p.source == "jdk", p
        assert "newSingleThreadExecutor" in p.what, p.what
        # There is nothing to insert, and nothing may claim otherwise: the
        # name has to be read off the call, and a guess from the surrounding
        # code came out as `provideproductr` and `capacity` on real projects.
        assert not p.applicable and p.marker == "(name it)", p
        assert p.open_at is None and p.close_at is None, p

        text = "\n".join(mk.render(pl))
        assert "--apply" not in text, (
            "the footer sends the reader to a flag with nothing to do here")
        assert str(mk.COMM_MAX) in text, \
            "the 15-character limit is not stated, and a longer name is unreadable"

    # A tree with nothing to name says so, rather than printing an empty list.
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        (root / "app/src/main/kotlin").mkdir(parents=True)
        (root / "app/src/main/kotlin/A.kt").write_text(
            "class A { fun go() = HandlerThread(\"named\") }\n", encoding="utf-8")
        pl = mk.plan_pools(root)
        assert not pl.proposals, _shape(pl)
        assert any("already carries a name" in n for n in pl.notes), pl.notes


def _views_app(root: Path, *extra: tuple[str, str]) -> None:
    """A Views-only app in Java: a launcher with `setContentView`, and a
    widget with a `setContent(…)` method of its own, written Allman-style
    with the brace on the next line."""
    files = {
        "app/src/main/AndroidManifest.xml":
            '<manifest xmlns:android="http://schemas.android.com/apk/res/android">\n'
            '  <application><activity android:name="com.example.app.MainActivity">'
            '<intent-filter><action android:name="android.intent.action.MAIN" />'
            '<category android:name="android.intent.category.LAUNCHER" /></intent-filter>'
            '</activity></application>\n</manifest>\n',
        "app/src/main/java/com/example/app/MainActivity.java":
            "package com.example.app;\n\npublic class MainActivity extends Activity\n{\n"
            "  @Override\n  protected void onCreate(Bundle b)\n  {\n"
            "    super.onCreate(b);\n    setContentView(R.layout.main);\n  }\n}\n",
        "app/src/main/java/com/example/app/EmptyState.java":
            "package com.example.app;\n\npublic class EmptyState extends View\n{\n"
            "  public void setContent(@StringRes int title, @StringRes int subtitle)\n  {\n"
            "    mTitle.setText(title);\n  }\n}\n",
        **dict(extra),
    }
    for rel, text in files.items():
        (root / rel).parent.mkdir(parents=True, exist_ok=True)
        (root / rel).write_text(text, encoding="utf-8")


@logic("mark: a Views-only app with a setContent method of its own is not told to add Compose tracing")
def _(report):
    """A declaration read as a call (#1005).

    `setContent\\s*(…)?\\s*{` let the whitespace run over the newline and the
    optional group take a parameter list, so a Java widget's
    `public void setContent(int title, int subtitle)` with its brace on the
    next line read as Compose's `setContent(…) { … }` — and an app with no
    Compose in it was told runtime-tracing was the first thing to add. The
    Compose compiler is a Kotlin plugin, so a Java file never calls Compose's
    `setContent`; and in Kotlin, a `fun` before the name declares it.
    """
    from . import mark as mk

    def note(root):
        return next((n for n in mk.plan(root).notes if "runtime-tracing" in n), None)

    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        _views_app(root)
        assert note(root) is None, note(root)
        # the same method in Kotlin, on one line, is a declaration too
        (root / "app/src/main/java/com/example/app/Banner.kt").write_text(
            "package com.example.app\n\nclass Banner : View() {\n"
            "    fun setContent(title: Int) {\n        text = title\n    }\n}\n",
            encoding="utf-8")
        assert note(root) is None, note(root)
        assert all(p.kind != "set_content" for p in mk.plan(root).proposals), \
            _shape(mk.plan(root))

    for rel, text in (("app/src/main/java/com/example/app/Home.kt",
                       "package com.example.app\n\nfun show(view: ComposeView) {\n"
                       "    view.setContent { AppRoot() }\n}\n"),
                      ("app/src/main/java/com/example/app/Screen.kt",
                       "package com.example.app\n\n@Composable\nfun Screen() {\n"
                       "    Text(\"home\")\n}\n")):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _views_app(root, (rel, text))
            assert note(root) is not None, (rel, mk.plan(root).notes)


@logic("mark --pools: a native thread attached to the VM with no name is found where it is attached")
def _(report):
    """ART calls such a thread `Thread-N`, and the JDK's places do not name it (#1010).

    A C++ core's renderer and workers, started with `pthread_create` and
    attached with `AttachCurrentThread(&env, 0)`, were the hot `Thread-#`
    row of a map pan, and `--pools` listed only Java executors — one of them,
    a `ThreadPoolExecutor`, said to make `Thread-N` threads when its default
    factory makes `pool-N-thread-M`. An agent following it named the
    executors, re-recorded, and got the same anonymous row.
    """
    from . import mark as mk

    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        cpp = root / "core/src/main/cpp"
        cpp.mkdir(parents=True)
        (cpp / "attach.cpp").write_text(
            "void Attach() {\n  JNIEnv * env;\n"
            "  // vm->AttachCurrentThread(&env, nullptr) in a comment is not a call\n"
            "  g_vm->AttachCurrentThread(&env, 0);\n}\n", encoding="utf-8")
        (cpp / "attach_c.c").write_text(
            "void attach(JavaVM *vm) {\n  JNIEnv *env;\n"
            "  (*vm)->AttachCurrentThreadAsDaemon(vm, &env, NULL);\n}\n", encoding="utf-8")
        (cpp / "named.cpp").write_text(
            "void Named(JavaVM * vm) {\n  JNIEnv * env;\n"
            "  JavaVMAttachArgs args{JNI_VERSION_1_6, \"render\", nullptr};\n"
            "  vm->AttachCurrentThread(&env, &args);\n}\n", encoding="utf-8")
        java = root / "core/src/main/java/a"
        java.mkdir(parents=True)
        (java / "Pool.java").write_text(
            "class Pool {\n  final ThreadPoolExecutor p =\n"
            "      new ThreadPoolExecutor(1, 1, 5, TimeUnit.SECONDS, new LinkedBlockingQueue<>());\n}\n",
            encoding="utf-8")
        pl = mk.plan_pools(root)
        rows = [(p.file, p.line, p.source, p.kind) for p in pl.proposals]
        # the attach calls first: each names every thread that attaches there
        assert rows == [
            ("core/src/main/cpp/attach.cpp", 4, "jni", "thread_name"),
            ("core/src/main/cpp/attach_c.c", 3, "jni", "thread_name"),
            ("core/src/main/java/a/Pool.java", 3, "jdk", "pool_name"),
        ], rows
        assert all("`Thread-N`" in p.what for p in pl.proposals if p.source == "jni")
        assert "`pool-N-thread-M`" in pl.proposals[-1].what, pl.proposals[-1].what
        said = " ".join(pl.notes)
        assert "JavaVMAttachArgs" in said and "native" in said, pl.notes


@logic("mark --pools: a git submodule's threads are counted, not listed, and allowed places come first")
def _(report):
    """Another repository's perf tests led the list (#1010).

    The vendored folder sorted before the app's: a library's notifier thread and
    its perf-test harness, both in a git submodule and outside
    `instrumentation.allowed`, came first in a list capped at seven. A place
    in a submodule is now a count in a note; a place outside `allowed` comes
    after the ones the project can write a name into.
    """
    from . import mark as mk

    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        (root / ".gitmodules").write_text(
            '[submodule "vendor/lib"]\n  path = vendor/lib\n  url = https://example.com/lib.git\n',
            encoding="utf-8")
        for rel in ("vendor/lib/core/src/main/java/v/Notifier.java",
                    "vendor/lib/perf-tests/src/main/java/v/PerfTest.java",
                    "aaa/src/main/java/a/Outside.java",
                    "app/src/main/java/a/Inside.java"):
            (root / rel).parent.mkdir(parents=True, exist_ok=True)
            (root / rel).write_text("class X {\n  void go() { new Thread(r).start(); }\n}\n",
                                    encoding="utf-8")
        pl = mk.plan_pools(root, allowed=["app/src/main"])
        rows = [(p.file, p.applicable, p.reason) for p in pl.proposals]
        assert rows == [
            ("app/src/main/java/a/Inside.java", False, ""),
            ("aaa/src/main/java/a/Outside.java", False, "outside instrumentation.allowed"),
        ], rows
        assert any("2 more in git submodules" in n and "vendor/lib (2)" in n
                   for n in pl.notes), pl.notes


@logic("mark: --apply inserts tagged pairs, --remove restores the bytes")
def _(report):
    from . import mark as mk
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        _mark_repo(root)
        before = {p: p.read_bytes() for p in mk.source_files(root)}
        pl = mk.plan(root, package="com.example.app", allowed=["app/src/main"])
        done, _ = mk.apply(root, pl)
        files = {rel for rel, _ in done}
        assert files == {"app/src/main/kotlin/x/ExampleApp.kt", "app/src/main/kotlin/x/MainActivity.kt"}, files
        act = (root / "app/src/main/kotlin/x/MainActivity.kt").read_text(encoding="utf-8")
        tagged = [ln for ln in act.splitlines() if mk.TAG in ln]
        # onCreate: begin, `try {`, `} finally { … }`; setContent, a lambda
        # whose body Compose will not let a `try` wrap: a bare pair.
        assert len(tagged) == 5, tagged
        assert tagged[0].strip().startswith('android.os.Trace.beginSection("AGENTTMP_activity_oncreate")'), tagged
        assert tagged[1].strip().startswith("try {"), tagged
        assert "AGENTTMP_set_content" in tagged[2], tagged
        assert tagged[3].strip().startswith("android.os.Trace.endSection()"), tagged
        assert tagged[4].strip().startswith("} finally {"), tagged
        # the inner pair indented one level deeper
        indent = [len(t) - len(t.lstrip()) for t in tagged]
        assert indent[0] == indent[1] == indent[4] < indent[2] == indent[3], indent
        # applying twice does not double the markers
        again, _ = mk.apply(root, mk.plan(root, package="com.example.app",
                                          allowed=["app/src/main"]))
        assert again == [], again
        touched, kept = mk.remove(root)
        assert {rel for rel, _ in touched} == files and all(n in (3, 5) for _, n in touched), touched
        assert kept == [], f"every tagged line here is one apply wrote: {kept}"
        after = {p: p.read_bytes() for p in mk.source_files(root)}
        assert after == before, "remove must restore every file byte for byte"


@logic("mark: a block written on one line is refused, never mangled")
def _(report):
    """`setContent { AppRoot() }` — half of Compose is written this way.

    apply puts the begin line after the `{` and the end line at the start of
    the `}`'s line; on one line those two inserts cross. The end marker came
    out above the block, the body ended up inside the begin line's comment,
    and `--remove` — which deletes tagged lines whole — then took the body
    with it. The file could not be got back.
    """
    from . import mark as mk
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        _mark_repo(root, one_line=True)
        before = {p: p.read_bytes() for p in mk.source_files(root)}
        pl = mk.plan(root, package="com.example.app", allowed=["app/src/main"])
        flat = [p for p in pl.proposals
                if p.kind in ("activity_oncreate", "set_content")]
        assert len(flat) == 2, _shape(pl)
        for p in flat:
            assert not p.applicable, f"a one-line block is not applicable: {p}"
            assert "one line" in p.reason, p.reason
        done, _ = mk.apply(root, pl)
        # The Application, whose onCreate spans lines, is still marked: the
        # refusal is about the block, not about the file or the run.
        assert [rel for rel, _ in done] == ["app/src/main/kotlin/x/ExampleApp.kt"], done
        act = root / "app/src/main/kotlin/x/MainActivity.kt"
        assert act.read_bytes() == before[act], \
            "a one-line block must come out of --apply untouched"
        mk.remove(root)
        after = {p: p.read_bytes() for p in mk.source_files(root)}
        assert after == before, "remove must restore every file byte for byte"


@logic("the investigation keeps every round, even after one is deleted by hand")
def _(report):
    """`.echolot/out/report.json` is overwritten by every `analyze`.

    The copies under the investigation are the only record of what it
    concluded at each step, and their number came from counting the files
    rather than from the highest name in use. Delete one from the middle —
    they are just files in a directory — and the next `analyze` wrote over
    the round before it, silently, in the one place a round is kept.
    """
    import json

    from . import hunt as hunt_mod

    with tempfile.TemporaryDirectory() as tmp:
        project, out = Path(tmp), Path(tmp) / "out"
        out.mkdir()
        hunt_mod.save(project, {"n": 1, "status": "open", "question": "why"})

        kept = []
        for i in range(3):
            (out / "report.json").write_text(json.dumps({"round": i}),
                                             encoding="utf-8")
            kept.append(hunt_mod.record_report(project, out))
        assert [p.name for p in kept] == ["001.json", "002.json", "003.json"], kept

        kept[1].unlink()
        (out / "report.json").write_text(json.dumps({"round": 3}), encoding="utf-8")
        fourth = hunt_mod.record_report(project, out)

        assert fourth.name == "004.json", f"the number was reused: {fourth.name}"
        assert json.loads(kept[2].read_text(encoding="utf-8"))["round"] == 2, \
            "the previous round was written over"


# A project with investigation #1 open and untouched for months, about a
# question the runs below have nothing to do with.
_STALE = "2026-01-01T00:00:00+00:00"


def _stale_investigation(project: Path, config: str) -> None:
    from . import hunt as hunt_mod
    (project / "echolot.yml").write_text(config, encoding="utf-8")
    hunt_mod.open_new(project, "the list stutters when scrolling")
    h = hunt_mod.load(project)
    h["touched_at"] = _STALE
    hunt_mod.save(project, h)


def _quietly(argv: list[str]) -> tuple[int, str]:
    """`echolot …` with its output kept, and its run log line out of the doctor's."""
    import io

    from .main import main
    said = io.StringIO()
    with recorder.isolated(), contextlib.redirect_stdout(said), contextlib.redirect_stderr(said):
        code = main(argv)
    return code, said.getvalue()


@check("analyze: a run outside the open investigation files nothing under it, "
       "and one with --hunt N is filed there")
def _(report):
    """With an investigation about scrolling open and untouched for two
    months, a cold-start baseline's report went into it as its eighth, and
    renewed it as worked on that day: the next `/echolot` carried on with the
    scroll question on cold-start traces without asking (#498). A run is the
    investigation's when it says so, `--hunt N`.

    `analyze_trace` hands back this check's own report, so no trace is read.
    """
    import copy

    from . import analyze as analyze_mod
    from . import hunt as hunt_mod

    with tempfile.TemporaryDirectory() as tmp:
        project = Path(tmp)
        _stale_investigation(project, "project:\n  process: com.example.app\n"
                                      "scenario:\n  name: coldStart\n")
        before = hunt_mod.load(project)
        trace, config = str(project / "a.perfetto-trace"), str(project / "echolot.yml")
        Path(trace).write_bytes(b"a trace")
        # Patched where it lives: `analyze` imports it from there when it runs.
        real = analyze_mod.analyze_trace
        analyze_mod.analyze_trace = lambda *a, **kw: copy.deepcopy(report)
        try:
            code, said = _quietly(["analyze", trace, "-c", config])
            assert code == 0, said[-400:]
            assert hunt_mod.load(project) == before, (
                f"a run outside the investigation changed its record: {hunt_mod.load(project)}")
            assert not (project / ".echolot" / "hunts" / "1" / "reports").exists(), \
                "a run outside the investigation filed its report there"
            assert "[i] outside investigation #1" in said, said[-400:]

            code, said = _quietly(["analyze", trace, "-c", config, "--hunt", "2"])
            assert code == 2 and "the open investigation is #1" in said, (
                f"--hunt with a number that is not the open one ran: {said[-400:]}")

            code, said = _quietly(["analyze", trace, "-c", config, "--hunt", "1"])
        finally:
            analyze_mod.analyze_trace = real
        after = hunt_mod.load(project)
        assert code == 0 and (project / ".echolot/hunts/1/reports/001.json").is_file(), said[-400:]
        assert after["analyzes"] == 1 and after["touched_at"] != _STALE, after


@check("analyze: the scenario's latest report adds a line to history.jsonl, a look adds none")
def _(report):
    """The line holds the scenario, the time, the version and the headline
    medians of the report it is of, keys in one order. `analyze_trace` hands
    back this check's own report, so no trace is read."""
    import copy
    import json

    from . import __version__, journal
    from . import analyze as analyze_mod

    with tempfile.TemporaryDirectory() as tmp:
        project = Path(tmp)
        (project / "echolot.yml").write_text(
            "project:\n  process: com.example.app\nscenario:\n  name: coldStart\n",
            encoding="utf-8")
        trace, config = str(project / "a.perfetto-trace"), str(project / "echolot.yml")
        Path(trace).write_bytes(b"a trace")
        real = analyze_mod.analyze_trace
        analyze_mod.analyze_trace = lambda *a, **kw: copy.deepcopy(report)
        try:
            code, said = _quietly(["analyze", trace, "-c", config])
            assert code == 0, said[-400:]
            code, said = _quietly(["analyze", trace, "-c", config, "--defaults"])
            assert code == 0, said[-400:]
        finally:
            analyze_mod.analyze_trace = real
        got = journal.read(journal.path(project))
        written = json.loads((project / ".echolot/out/report.json").read_text(encoding="utf-8"))
    assert not got.skipped and len(got.lines) == 1, (
        f"one run of the scenario and one look should leave one line: {got}")
    line = got.lines[0]
    assert list(line) == ["kind", "at", "scenario", "version", "runs", "medians"], list(line)
    assert (line["kind"], line["scenario"], line["version"], line["at"]) == (
        "analyze", report["scenario"], __version__, written["generated_at"]), line
    window, frames = report["window"], report["window"]["frames"]
    assert line["medians"] == {"window_ms": window["duration_ms"],
                               "startup_ms": window["startup"]["dur_ms"],
                               "frames": frames["count"], "late_frames": frames["late"]}, (
        f"the medians are not the report's: {line['medians']}")


# --- a trace read again (#571) ------------------------------------------------

def _cache_project(tmp: str) -> Path:
    """A project for the cache's checks: the fixture's config, in a file."""
    import yaml
    project = Path(tmp).resolve()
    (project / "echolot.yml").write_text(yaml.safe_dump(FIXTURE_CONFIG), encoding="utf-8")
    return project


def _cached_analyze(project: Path, out: str, *argv: str) -> tuple[int, str, str]:
    """`analyze` in the cache's project, on the binary this run checks: its
    exit, what it said, and its report.json with `generated_at` blanked, the
    one line in which two runs of the same traces may differ. Blanked only
    where it is written as `report.build` writes it, so a hit stamped
    another way differs."""
    binary = ["--tp-binary", _binary] if _binary else []
    code, said = _quietly(["analyze", *argv, "-c", str(project / "echolot.yml"), "-o", out,
                           *binary])
    path = project / out / "report.json"
    text = path.read_text(encoding="utf-8") if code == 0 and path.is_file() else ""
    return code, said, re.sub(r'"generated_at": "\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d\+00:00"',
                              '"generated_at": ""', text)


def _entries(project: Path) -> dict[str, dict]:
    """The cache's entries in a project, by file name, as kept."""
    import json
    import zlib

    from . import trace_cache
    folder = project / ".echolot" / trace_cache.FOLDER
    return {f.name: json.loads(zlib.decompress(f.read_bytes()))
            for f in sorted(folder.glob(f"*{trace_cache.SUFFIX}"))}


@check("analyze: a trace read again comes from the cache without a trace_processor, "
       "and report.json is byte for byte what it is without the cache")
def _(report):
    """A hunt reads one set again and again — plain, with `--defaults`, with
    `--set`, a few more repeats, then halves of it — and every reading paid
    for every trace again, while what one trace gives does not depend on the
    traces beside it (#571). Each trace's own report is kept, and a trace read
    again with everything the same is handed back from there: no
    trace_processor is started, the run says so, and the report is the one
    the miss wrote and the one `--no-cache` writes, but for `generated_at`.

    One trace alone too: the merge hands a lone report back as it is, and
    `analyze` writes into it (#571, check 3), so the kept one must be a copy.
    And `--no-cache` keeps nothing it read. The second trace has a sampler
    behind it, so the rows' stacks and functions go through the cache too.
    """
    from . import analyze as analyze_mod
    with tempfile.TemporaryDirectory() as tmp:
        project = _cache_project(tmp)
        traces = []
        for name, kw in (("cold_iter000", {}), ("cold_iter001", {"sampling": "arrived"})):
            path = project / f"{name}.perfetto-trace"
            path.write_bytes(fixture.build(**kw))
            traces.append(str(path))
        code, said, miss = _cached_analyze(project, "miss", *traces)
        assert code == 0 and miss, said[-400:]
        assert "from the cache" not in said, f"a first reading said it was a hit: {said[-400:]}"
        kept = _entries(project)

        def refused(*a, **kw):
            raise AssertionError("a trace_processor was started for a trace the cache holds")

        real = analyze_mod.TraceSession
        analyze_mod.TraceSession = refused
        try:
            hit_code, hit_said, hit = _cached_analyze(project, "hit", *traces)
            alone = [_cached_analyze(project, f"alone{n}", traces[0]) for n in (1, 2)]
        finally:
            analyze_mod.TraceSession = real
        _, _, uncached = _cached_analyze(project, "uncached", "--no-cache", *traces)
        _, _, alone_uncached = _cached_analyze(project, "alone-uncached", "--no-cache", traces[0])
        after = _entries(project)
    assert len(kept) == 2, f"one entry for each trace: {sorted(kept)}"
    assert hit_code == 0 and "Every trace from the cache" in hit_said, hit_said[-400:]
    assert hit == miss, "the report from the cache differs from the one the traces gave"
    assert uncached == miss, "the report with --no-cache differs from the one the cache gave"
    assert all(c == 0 for c, _, _ in alone) and alone[0][2] == alone[1][2] == alone_uncached, (
        "one trace alone from the cache, twice, is not what it is without the cache")
    assert after == kept, "--no-cache wrote into the cache"
    asked = [e["checkout"].get("composables") for e in kept.values()]
    assert all(a and "com.vendor.chart.Chart (Chart.kt:12)" in a["names"] for a in asked), (
        f"the composables the checkout was asked about are not kept to ask again: {asked}")
    declared = [e["checkout"] for e in kept.values() if "declared" in e["checkout"]]
    assert len(declared) == 1, (
        f"the sampled trace's stacks asked the checkout which packages it declares, "
        f"and that is not kept to ask again: {[e['checkout'] for e in kept.values()]}")


@logic("the cache's key moves with each thing a trace's report is read from, "
       "and not with the trace's path or a key of the config it does not read")
def _(report):
    """Keyed by content, never by name: the trace's bytes and the account
    `collect` kept beside it; echolot's code; trace_processor; each read of
    the config `trace_cache.KEYED` names, by value; each detector's
    thresholds and whether it runs; the build's mapping (#571). Each is moved
    alone here and each gives a key of its own. A copy of the trace under
    another name is the same key, and so is a config that differs only in
    what the trace's reading does not read, and `--defaults` over a config's
    thresholds, which reads the trace with the numbers a config without them
    does: the report says `--defaults` in its `config`, written after the
    merge."""
    import copy

    from . import trace_cache
    from .analyze import plan_detectors
    from .config import parse_range

    def scenario(**kw):
        return {**FIXTURE_CONFIG, "scenario": {**FIXTURE_CONFIG["scenario"], **kw}}

    def project(**kw):
        return {**FIXTURE_CONFIG, "project": {**FIXTURE_CONFIG["project"], **kw}}

    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp).resolve()
        trace = root / "a.perfetto-trace"
        trace.write_bytes(b"a recording")

        def key_of(raw=FIXTURE_CONFIG, path=trace, at=root, **kw) -> str:
            cfg = Config(copy.deepcopy(raw), at / "echolot.yml")
            if kw.get("range"):
                cfg.range = parse_range(kw["range"])
            plan = plan_detectors(cfg, cli_overrides=kw.get("cli"),
                                  use_defaults=kw.get("defaults", False))
            return trace_cache.key(path, cfg, plan, kw.get("binary"), kw.get("source"))

        base = key_of()
        moved = {
            "process": project(process="com.example.app:remote"),
            "scenario_name": scenario(name="another"),
            "scenario_start": scenario(start={"name": "Another.start"}),
            "scenario_end": scenario(end={"name": "Another.end"}),
            "scenario_window": {**FIXTURE_CONFIG, "scenario": {"name": "fixture", "window": "whole"}},
            "scenario_budget_ms": scenario(budget_ms=900),
            "temp_prefix": {**FIXTURE_CONFIG, "instrumentation": {"temp_prefix": "MINE_"}},
            "value:PACKAGE": project(package="com.example.other"),
            "get:domains": {**FIXTURE_CONFIG, "domains": [{"slice": "Feed*", "module": "feed"}]},
            # The config as it is: `analyze --range` is the flag's (#1256).
            "range": FIXTURE_CONFIG,
        }
        flags = {"range": "100ms..600ms"}
        assert set(moved) == set(trace_cache.KEYED), (
            f"each read the key takes by value is moved here: {sorted(set(trace_cache.KEYED) ^ set(moved))}")
        keys = {name: key_of(raw, range=flags.get(name)) for name, raw in moved.items()}
        other = root / "b.perfetto-trace"
        other.write_bytes(b"another recording")
        keys["the trace's bytes"] = key_of(path=other)
        beside = trace.with_name(trace.name + ".recording.json")
        beside.write_text('{"runner": "launch"}', encoding="utf-8")
        keys["collect's account beside it"] = key_of()
        beside.unlink()
        threshold = {**FIXTURE_CONFIG, "detectors": {"main_thread_block": {"min_slice_ms": 33}}}
        keys["a threshold in the config"] = key_of(threshold)
        keys["the same threshold from --set"] = key_of(cli={"main_thread_block": {"min_slice_ms": 33}})
        keys["a detector turned off"] = key_of({**FIXTURE_CONFIG, "detectors": {"io_wait": False}})
        keys["trace_processor"] = key_of(binary=str(root / "trace_processor_shell"),
                                         source="--tp-binary")
        for n, text in enumerate(("a.b -> x:\n", "a.b -> y:\n")):
            mapping = root / f"mapping{n}.txt"
            mapping.write_text(text, encoding="utf-8")
            keys[f"the mapping, {n}"] = key_of(project(mapping=str(mapping)))
        real = trace_cache.code_digest
        trace_cache.code_digest = lambda: "an echolot with another detector"
        try:
            keys["echolot's code"] = key_of()
        finally:
            trace_cache.code_digest = real
        copied = root / "elsewhere" / "renamed.perfetto-trace"
        copied.parent.mkdir()
        copied.write_bytes(trace.read_bytes())
        (root / "moved").mkdir()
        # `--defaults` over the config's threshold reads the trace with the
        # shipped numbers, as a config without it does.
        same = {"the trace under another name": key_of(path=copied),
                "--defaults over a threshold": key_of(threshold, defaults=True),
                "the config in another directory": key_of(at=root / "moved"),
                "a key the reading does not read": key_of({**FIXTURE_CONFIG, "runner": {"iterations": 9}})}
    alike = [name for name, k in keys.items() if k == base]
    assert not alike, f"the key did not move with: {alike}"
    assert len(set(keys.values())) == len(keys), "two of the moves gave one key"
    assert all(k == base for k in same.values()), (
        f"the key moved with: {[n for n, k in same.items() if k != base]}")
    from .analyze import DETECTOR_DIR
    covered = {p.name for p in trace_cache.code_files()}
    assert {"analyze.py", "context.sql"} | {p.name for p in DETECTOR_DIR.glob("*.sql")} <= covered, (
        "echolot's code in the key leaves out a detector or the step that reads them")


@check("a kept report cut short, of another shape or under another key is read past and made again")
def _(report):
    """An entry is trusted only whole and only where it says it is the
    answer to this key: a kill in the middle of a write, a disk that lost a
    block, an entry from another release of the format, or a file copied
    under another trace's name is a miss, and the reading that follows
    writes the entry again (#571). A hit says again what the reading said."""
    import copy
    import io
    import json
    import sys
    import zlib

    from . import trace_cache
    from .analyze import plan_detectors

    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp).resolve()
        trace = root / "a.perfetto-trace"
        trace.write_bytes(b"a recording")
        cfg = Config(copy.deepcopy(FIXTURE_CONFIG), root / "echolot.yml")
        plan = plan_detectors(cfg)
        kept = trace_cache.Kept(root / ".echolot" / trace_cache.FOLDER)
        reads = []

        def read(asked):
            reads.append(trace)
            print("[!] a line the reading printed", file=sys.stderr)
            return {**copy.deepcopy(report), "trace": str(trace)}

        def get() -> tuple[dict, str]:
            err = io.StringIO()
            with contextlib.redirect_stderr(err):
                got = kept.report(trace, cfg, plan, _binary, None, read=read,
                                  holds=lambda asked: True)
            got.pop("generated_at")
            return got, err.getvalue()

        first, _ = get()
        name = trace_cache.key(trace, cfg, plan, _binary, None)
        file = kept.folder / f"{name}{trace_cache.SUFFIX}"
        good = file.read_bytes()
        entry = json.loads(zlib.decompress(good))
        hit, said = get()
        assert len(reads) == 1 and hit == first, "the second asking read the trace again"
        assert said == "[!] a line the reading printed\n", f"the hit did not say what the reading said: {said!r}"

        def packed(**kw) -> bytes:
            return zlib.compress(json.dumps({**entry, **kw}).encode("utf-8"))

        bad = {"cut short": good[:len(good) // 2],
               "not compressed": b"not an entry",
               "no JSON": zlib.compress(b"{"),
               "another format": packed(format=trace_cache.FORMAT + 1),
               "another trace's key": packed(key="0" * 32),
               "no report in it": packed(report={"rows": []})}
        for why, data in bad.items():
            file.write_bytes(data)
            n = len(reads)
            got, _ = get()
            assert len(reads) == n + 1, f"an entry {why} was trusted"
            assert got == first, f"the report made again after an entry {why} differs"
            assert file.read_bytes() != data and get()[0] == first and len(reads) == n + 1, (
                f"an entry {why} was not written again whole")


@logic("every read of the config a trace's reading makes is in the cache's key, "
       "or said why it need not be")
def _(report):
    """The key must move whenever the report could, and a report moves with
    what the reading reads of the config (#571). The reads are taken off the
    code of analyze.py, every function `analyze_trace` reaches, so that one
    added there without a line in `trace_cache.KEYED` or `ELSEWHERE` stops
    here rather than serving a report made under the old value; a config
    handed to code outside analyze.py, whose reads this cannot see, stops too.
    The scan itself is held to a planted read first."""
    import inspect

    from . import analyze as analyze_mod
    from . import trace_cache
    planted = ("def analyze_trace(trace, cfg):\n"
               "    return cfg.new_knob + _helper(cfg) + other.thing(cfg)\n"
               "def _helper(c: Config):\n"
               "    return c.get('domains') + c.value(PACKAGE)\n"
               "def _unreached(cfg):\n"
               "    return cfg.runner\n")
    assert trace_cache.config_reads(planted) == (
        {"new_knob", "get:domains", "value:PACKAGE"}, {"other.thing"}), (
        f"the scan misses a planted read: {trace_cache.config_reads(planted)}")
    reads, handed = trace_cache.config_reads(inspect.getsource(analyze_mod))
    named = set(trace_cache.KEYED) | set(trace_cache.ELSEWHERE)
    assert reads <= named, (
        f"read by a trace's reading and not in the cache's key: {sorted(reads - named)}. "
        f"Add each to trace_cache.KEYED, or to ELSEWHERE with why it need not be")
    assert named <= reads, f"named in the cache's key and read no more: {sorted(named - reads)}"
    assert handed <= set(trace_cache.HANDED), (
        f"the config handed outside analyze.py, where its reads are not seen: "
        f"{sorted(handed - set(trace_cache.HANDED))}")


@logic("a kept report whose checkout answers otherwise now is made again")
def _(report):
    """Which composables are the project's, and which packages its sources
    declare, are answered by the checkout, not by the trace or the config,
    and walking it for the key would cost a hit what a miss costs. So the
    answer is kept with the entry and asked again (#571): a library's
    composable whose file the checkout now holds in its package's folder,
    or a package its sources now declare, is a report made anew. A trace
    that asked nothing holds wherever it is read."""
    import copy

    from . import stacks as stacks_mod
    from .analyze import _declared, checkout_holds
    with tempfile.TemporaryDirectory() as tmp:
        bare, held = Path(tmp, "bare").resolve(), Path(tmp, "held").resolve()
        bare.mkdir()
        source = held / "src/main/java/com/vendor/chart/Chart.kt"
        source.parent.mkdir(parents=True)
        source.write_text("package com.vendor.chart\n\nfun Chart() {}\n", encoding="utf-8")

        def cfg(root: Path) -> Config:
            return Config(copy.deepcopy(FIXTURE_CONFIG), root / "echolot.yml")

        names = ["com.example.app.ui.FeedItem (FeedItem.kt:31)", "com.vendor.chart.Chart (Chart.kt:12)"]
        composables = {"composables": {"names": names, "own": names[:1]}}
        declared = {"declared": _declared(stacks_mod.ownership("com.example.app", bare))}
        got = {"composables, same checkout": checkout_holds(composables, cfg(bare)),
               "composables, the checkout holds the file": checkout_holds(composables, cfg(held)),
               "packages, same checkout": checkout_holds(declared, cfg(bare)),
               "packages, the checkout declares one more": checkout_holds(declared, cfg(held)),
               "nothing asked": checkout_holds({}, cfg(held))}
    assert got == {"composables, same checkout": True,
                   "composables, the checkout holds the file": False,
                   "packages, same checkout": True,
                   "packages, the checkout declares one more": False,
                   "nothing asked": True}, got


@check("analyze: outside a terminal it prints the overview `report` prints, "
       "and --full the whole report")
def _(report):
    """`analyze` printed the whole report wherever its output went, and an
    agent reads what a command prints into its context: on a large app's
    cold start that was 35 KB, 466 lines, in every round of a hunt, of a
    report the layer then has it read again with `echolot report` (#492).
    Outside a terminal — a pipe, an agent, this check's StringIO — it is the
    overview `echolot report` prints for the same report, word for word, and
    a line that says where the rest is; `--full` is the whole report, as a
    terminal gets it.

    `analyze_trace` hands back this check's own report, so no trace is read.
    """
    import copy
    import io
    import json

    from . import analyze as analyze_mod
    from . import main as main_mod
    from . import report as report_mod

    def run(argv: list[str]) -> str:
        out, err = io.StringIO(), io.StringIO()
        with recorder.isolated(), contextlib.redirect_stdout(out), \
                contextlib.redirect_stderr(err):
            code = main_mod.main(argv)
        assert code == 0, f"`echolot {' '.join(argv)}` exited {code}: {err.getvalue()[-400:]}"
        return out.getvalue()

    with tempfile.TemporaryDirectory() as tmp:
        project = Path(tmp).resolve()
        (project / "echolot.yml").write_text(
            "project:\n  process: com.example.app\nscenario:\n  name: coldStart\n",
            encoding="utf-8")
        trace = project / "a.perfetto-trace"
        trace.write_bytes(b"a trace")
        real, here = analyze_mod.analyze_trace, Path.cwd()
        analyze_mod.analyze_trace = lambda *a, **kw: copy.deepcopy(report)
        try:
            # From the config's directory, the way the layer runs it: there
            # `echolot report` with no path reads what `analyze` just wrote.
            os.chdir(project)
            piped = run(["analyze", str(trace)])
            shown = run(["report"])
            full = run(["analyze", str(trace), "--full"])
            written = json.loads((project / ".echolot/out/report.json").read_text(encoding="utf-8"))
        finally:
            os.chdir(here)
            analyze_mod.analyze_trace = real

    assert "# Marker Report" not in piped, f"a pipe got the whole report: {piped[:300]}"
    assert piped.startswith(shown), (
        f"a pipe got something other than `echolot report`'s overview:\n{piped[:600]}\n"
        f"---\n{shown[:600]}")
    assert "`analyze --full` prints it" in piped[len(shown):], (
        f"the overview does not say where the rest is: {piped[len(shown):]!r}")
    assert full == report_mod.to_markdown(written) + "\n", (
        f"--full is not the whole report: {full[:300]}")


@logic("collect: a run outside the open investigation leaves it as it was, and "
       "does not stand in for its work while it runs")
def _(report):
    """A collect in flight kept `/echolot` from asking "carry on, or something
    new?", whoever had started it, and once done it renewed the investigation
    and filed the round it pushed aside (#498). Only a collect started inside
    it (`--hunt N`) counts now. The round it pushes aside is still filed under
    the investigation that recorded it, whoever pushes it: that is its
    evidence, and the record is the only place that says where it went.

    Driven through `runner._run`, the runner's one door to adb.
    """
    import json
    import time

    from . import hunt as hunt_mod
    from . import runner, state

    package = "com.example.app"

    def adb(args, stdin=None, timeout=120):
        args = list(args)
        text = " ".join(args[4:]) if args[3:4] == ["shell"] else " ".join(args)
        if text == "adb devices":
            return "List of devices attached\nemulator-5554\tdevice\n\n"
        if text.startswith("pm path"):
            return f"package:/data/app/{package}/base.apk\n"
        if text.startswith("dumpsys power"):
            return ("  mWakefulness=Awake\n  mIsPowered=true\n  mStayOn=true\n"
                    "    mShowingDream=false mDreamingLockscreen=false\n"
                    "    isKeyguardShowing=false\n")
        if text.startswith("am start -W"):
            return "Status: ok\nLaunchState: COLD\nTotalTime: 523\nComplete\n"
        if args[3:4] == ["pull"]:
            Path(args[-1]).write_bytes(b"a trace")
        return ""

    real = runner._run
    runner._run = adb
    try:
        with tempfile.TemporaryDirectory() as tmp:
            project = Path(tmp)
            _stale_investigation(project, f"project:\n  package: {package}\n"
                                          f"scenario:\n  name: coldStart\nrunner:\n"
                                          f"  activity: {package}/.Main\n  iterations: 1\n")
            config = str(project / "echolot.yml")
            code, said = _quietly(["collect", "-c", config, "--hunt", "1"])
            assert code == 0, said[-400:]
            inside = hunt_mod.load(project)
            assert inside["collects"] == 1 and inside["touched_at"] != _STALE, inside
            inside["touched_at"] = _STALE
            hunt_mod.save(project, inside)

            code, said = _quietly(["collect", "-c", config])
            assert code == 0 and "[i] outside investigation #1" in said, said[-400:]
            after = hunt_mod.load(project)
            assert after["collects"] == 1 and after["touched_at"] == _STALE, (
                f"a collect outside the investigation renewed it: {after}")
            assert len(after.get("traces") or []) == 1, (
                f"the investigation's round, pushed aside by a run outside it, is not "
                f"recorded where it went: {after.get('traces')}")
            assert hunt_mod.needs_choice(after, state.project_state(project)), \
                "after a run outside it, the investigation is no longer asked about"

            progress = project / runner.PROGRESS_FILE
            for n, asked in ((None, True), (1, False)):
                progress.write_text(json.dumps({"started": time.time(), "pid": os.getpid(),
                                                "scenario": "coldStart", "hunt": n}),
                                    encoding="utf-8")
                st = state.project_state(project)
                assert st["collect"]["status"] == "running", st["collect"]
                assert hunt_mod.needs_choice(after, st) == asked, (
                    f"a collect running {'inside' if n else 'outside'} the investigation: "
                    f"asked {not asked}, should be {asked}")
    finally:
        runner._run = real


@logic("repeats: the merged report describes the run, not the repeat that failed")
def _(report):
    """`params` says which thresholds a detector actually used.

    A detector that failed cannot say: `analyze_trace` has no resolved values
    to report when rendering is what raised, so it falls back to the shipped
    defaults. Merging took everything about the detector from repeat one, so
    a run whose first trace happened to trip a SQL error described its
    thresholds as the built-in ones — and `compare` read that against the
    next report and announced a threshold change nobody had made.
    """
    from . import report as rep

    def one(error, params):
        return {"window": {"duration_ms": 10.0}, "trace": "t",
                "summary": {"fired_ids": [], "absent_ids": []},
                "detectors": [{"id": "d", "title": "d", "why": "",
                               "identity": ["location"], "params": params,
                               "params_source": "config", "rows": [],
                               "error": error}]}

    merged = rep.aggregate([one("boom", {"min_slice_ms": 16}),
                            one(None, {"min_slice_ms": 40}),
                            one(None, {"min_slice_ms": 40})])
    only = merged["detectors"][0]
    assert only["params"] == {"min_slice_ms": 40}, only["params"]
    # The failure is still reported. Taking the description from a repeat
    # that ran must not turn into hiding that another one did not.
    assert only["error"] == "boom", only["error"]


@check("compare: a row the other side has under its bar is compared with that, not called gone")
def _(report):
    """A row is dropped from a report when it misses the threshold. With the
    after side's bar above every slice, every slice is still there: `analyze`
    keeps what its open query found as `below`, and `compare` looks a row up
    there before it calls it gone and counts all of it as saved (#715)."""
    from . import compare
    from . import report as rep
    with tempfile.TemporaryDirectory() as tmp:
        trace = Path(tmp) / "fixture.perfetto-trace"
        trace.write_bytes(fixture.build())
        before = rep.aggregate([_analyze(trace, Config(FIXTURE_CONFIG))])
        after = rep.aggregate([_analyze(trace, Config(FIXTURE_CONFIG), cli_overrides={
            "main_thread_block": {"min_slice_ms": 1e6}})])
    det = next(d for d in after["detectors"] if d["id"] == "main_thread_block")
    assert not det["rows"] and (det.get("below") or {}).get("rows"), (
        f"a bar over every slice: no row, and the slices under it kept: {det.get('below')}")
    cmp = compare.build(before, after, before_path="before.json", after_path="after.json")
    blocks = [r for r in cmp["rows"] if r["detector"] == "main_thread_block"]
    assert blocks and all(r["change"] == compare.STEADY and r.get("under_bar") == "after"
                          for r in blocks), [(r["location"], r["change"], r.get("under_bar")) for r in blocks]


# The window's own sets, stored once per session rather than recomputed on
# every reference (#486), and the scripts that make them.
WINDOW_TABLES = ("_slice", "_slice_win", "_child_sum", "_aslice_win", "_tstate_win")


@check("window: _slice_win and its siblings are built once, and building them again gives the same rows")
def _(report):
    """A view is a query with a name: every reference to `_slice_win` ran the
    join under it again, over every slice of the process, and every detector
    reads it. On trace_processor v56.1 `app_init` alone took 25 of 48
    seconds of five cold starts of a large app that way. The five sets are
    PERFETTO TABLEs now.

    What can go wrong with that is the drop in front of each. trace_processor
    refuses `DROP VIEW` on a table, and a second CREATE without a drop, so a
    script whose drop and create disagree works once and fails the second
    time it runs in a session. Nothing runs them twice today; this does, and
    holds every drop in the shipped scripts to its create. And `_slice_win` is
    indexed by `slice_id`: the view handed a join on the id to slice's own
    lookup, and without one app_init's walk down the startup tree read the
    whole window for every row.
    """
    import re as _re
    from .analyze import SQL_DIR, _resolve_process, _setup_context
    from .tp import TraceSession

    made: dict[str, str] = {}
    for script in ("context.sql", "window.sql", "environment.sql"):
        text = (SQL_DIR / script).read_text(encoding="utf-8")
        for kind, name in _re.findall(
                r"^CREATE (VIEW|PERFETTO TABLE|VIRTUAL TABLE|TABLE) (\w+)", text, _re.M):
            dropped = "VIEW" if kind == "VIEW" else "TABLE"
            assert _re.search(rf"^DROP {dropped} IF EXISTS {name};", text, _re.M), (
                f"{script}: {name} is made with CREATE {kind} and not dropped "
                f"as a {dropped.lower()} first")
            made[name] = kind
    for name in WINDOW_TABLES:
        assert made.get(name) == "PERFETTO TABLE", (name, made.get(name))
    # A view over `slice` had slice's lookup by id; the table has its own, or
    # every join on `slice_id` reads the whole window per row.
    assert _re.search(r"^CREATE PERFETTO INDEX \w+ ON _slice_win\(slice_id\);",
                      (SQL_DIR / "window.sql").read_text(encoding="utf-8"), _re.M), (
        "window.sql: _slice_win is not indexed by slice_id")

    cfg = Config(FIXTURE_CONFIG)

    def rows(tp) -> dict:
        return {name: tp.query(f"SELECT COUNT(*) AS n, TOTAL(dur) AS dur FROM {name}"
                               if name != "_child_sum" else
                               f"SELECT COUNT(*) AS n, TOTAL(ns) AS dur FROM {name}")[0]
                for name in WINDOW_TABLES}

    with tempfile.TemporaryDirectory() as tmp:
        trace = Path(tmp) / "fixture.perfetto-trace"
        trace.write_bytes(fixture.build())
        with TraceSession(trace, _binary) as tp:
            upid = _resolve_process(tp, cfg.process, str(trace))[0]["upid"]
            _setup_context(tp, cfg, upid)
            kinds = {r["name"]: r["type"] for r in tp.query(
                "SELECT name, type FROM sqlite_master WHERE name IN ("
                + ", ".join(f"'{n}'" for n in WINDOW_TABLES) + ")")}
            assert kinds == dict.fromkeys(WINDOW_TABLES, "table"), kinds
            first = rows(tp)
            assert all(r["n"] for r in first.values()), first
            _setup_context(tp, cfg, upid)
            again = rows(tp)
    assert again == first, (first, again)


def _two_fixtures(tmp: str) -> list[Path]:
    """Two recordings of the fixture that differ, in an order that is not
    their names'."""
    crowded, plain = Path(tmp) / "b-crowded.perfetto-trace", Path(tmp) / "a.perfetto-trace"
    crowded.write_bytes(fixture.build(crowded=True))
    plain.write_bytes(fixture.build())
    return [crowded, plain]


@check("analyze: the traces of a set read side by side give the report one after another gives, in the set's order")
def _(report):
    """Each trace is read by a trace_processor of its own, and `analyze` now
    reads the set's traces at once (#488). The merge is where the order could
    leak in — the report is sensitive to the order of its inputs — so the
    reports have to reach it in the set's order, the one `analyze` puts the
    recordings in first (#581), however the workers finish. Two recordings,
    handed in out of name order, analysed side by side and one after another,
    merge into the same report, and both list the traces as handed in.
    """
    from . import parallel
    from . import report as rep

    cfg = Config(FIXTURE_CONFIG)
    with tempfile.TemporaryDirectory() as tmp:
        traces = _two_fixtures(tmp)

        def merged(jobs: int) -> dict:
            out = rep.aggregate(parallel.in_order(traces, lambda t: _analyze(t, cfg), jobs))
            out.pop("generated_at", None)
            return out

        apart, together = merged(1), merged(2)
    assert together["traces"] == [str(t) for t in traces], together["traces"]
    assert together == apart, "the merged report depends on how the traces were read"


@check("analyze: a trace that cannot be read ends a run read side by side with its error, and closes the sessions still reading")
def _(report):
    """The first failure in the set's order is the run's, as it was one trace
    at a time. The traces still being read when it comes are not waited out:
    their trace_processors are closed from the main thread — a worker is out
    of reach of signals and of Ctrl-C, and only the group that opened its
    session can end it — and each worker ends at its next query.
    """
    import threading
    from . import orphans, parallel
    from .tp import TraceSession

    with tempfile.TemporaryDirectory() as tmp:
        good = _two_fixtures(tmp)
        bad = Path(tmp) / "not-a-trace.perfetto-trace"
        bad.write_text("not a trace\n" * 64, encoding="utf-8")
        pids: list[int] = []
        closed: list[str] = []
        both_open = threading.Event()

        def read(trace: Path):
            if trace == bad:
                both_open.wait(30)
                with TraceSession(trace, _binary):
                    return None
            with TraceSession(trace, _binary) as tp:
                pids.append(orphans.pid_of(tp._tp))
                if len(pids) == len(good):
                    both_open.set()
                until = time.monotonic() + 20
                while time.monotonic() < until:   # reading, until the run closes it
                    try:
                        tp.query("SELECT 1")
                    except BaseException:   # Stopped, or the query it cut off
                        closed.append(trace.name)
                        raise
            raise AssertionError(f"{trace.name} was read to the end")

        try:
            parallel.in_order([bad, *good], read, 3)
        except ConfigError as e:
            assert bad.name in str(e), str(e)
        else:
            raise AssertionError("the run did not end with the trace that cannot be read")
    assert len(pids) == 2, pids
    assert sorted(closed) == sorted(t.name for t in good), (
        f"closed from outside: {closed} of {[t.name for t in good]}")
    for pid in pids:
        try:
            os.kill(pid, 0)
        except ProcessLookupError:
            continue
        raise AssertionError(f"trace_processor {pid} is still running")


# A trace_processor_shell that takes its time to listen, then answers its
# /status: the wait measured is the start's, not this machine's. It says
# where it listens as trace_processor does, before it serves (#807).
_SLOW_SHELL = """
import sys, time
from http.server import BaseHTTPRequestHandler, HTTPServer
time.sleep(0.2)
port = int(sys.argv[sys.argv.index("--http-port") + 1])
class Status(BaseHTTPRequestHandler):
    def do_GET(self):
        self.send_response(200)
        self.end_headers()
    def log_message(self, *_):
        pass
server = HTTPServer(("127.0.0.1", port), Status)
print(f"[HTTP] Starting HTTP server on [::1]:{port}", file=sys.stderr, flush=True)
server.serve_forever()
"""


@logic("trace_processor: a shell that is not listening yet is asked again in 10 ms, not a second later")
def _(report):
    """perfetto asked a starting shell for its /status, and when nothing
    listened yet it slept a whole second before asking again. A shell listens
    in 20–30 ms, so every session but a process's first waited a second for
    it: 34 of `doctor`'s 40 s, and a second per trace of `analyze -j 1`
    (#487). The shell is started by echolot now and asked every 10 ms.

    Held on a stand-in that listens after 0.2 s, and held to the wait it
    took on this machine: a shell asked once a second is asked at most once
    for each whole second of the wait, and once more. Every 10 ms it is asked
    a dozen times and more at rest. On a busy machine the stand-in takes
    seconds to start, and the wait with it (#1230): so the bar is more than
    twice what a retry once a second could ask in that wait, three at rest.
    """
    import shlex
    import sys
    from . import tpshell

    with tempfile.TemporaryDirectory() as tmp:
        script = Path(tmp) / "slow.py"
        script.write_text(_SLOW_SHELL, encoding="utf-8")
        binary = Path(tmp) / "trace_processor_shell"
        binary.write_text(f"#!/bin/sh\nexec {shlex.quote(sys.executable)} "
                          f"{shlex.quote(str(script))} \"$@\"\n", encoding="utf-8")
        binary.chmod(0o755)
        shell = tpshell.Shell(str(binary))
        try:
            shell.wait()
        finally:
            shell.close()
    assert shell.waited is not None, "the shell was taken without a wait"
    once_a_second = int(shell.waited) + 1
    assert shell.asked > 2 * once_a_second, (
        f"asked {shell.asked} times in {shell.waited:.2f} s: a retry once a "
        f"second asks up to {once_a_second}")
    assert shell.pid is None, "the shell is still held after close()"


@check("trace_processor: sessions opened side by side each get a shell and a port of their own, and read their own trace")
def _(report):
    """`analyze` reads the traces of a set side by side (#488), each in a
    session of its own, and each session's shell is started on a port the
    kernel names and lets go of first. A shell whose port another took in
    between does not stop: it listens on [::1] alone, and the session would
    read the other one's trace. Within a run a port handed to a shell is not
    handed out again until that shell listens on it (tpshell.py, #487).
    """
    import threading
    from .tp import TraceSession

    with tempfile.TemporaryDirectory() as tmp:
        traces = _two_fixtures(tmp) * 3
        alone = {}
        for trace in traces[:2]:
            with TraceSession(trace, _binary) as tp:
                alone[trace] = tp.query("SELECT COUNT(*) AS n FROM sched")[0]["n"]
        assert len(set(alone.values())) == 2, f"the two fixtures read alike: {alone}"

        both = threading.Barrier(len(traces))
        seen: dict[int, tuple] = {}

        def read(i: int, trace: Path) -> None:
            both.wait(30)
            with TraceSession(trace, _binary) as tp:
                seen[i] = (tp._tp.shell.port,
                           tp.query("SELECT COUNT(*) AS n FROM sched")[0]["n"])

        workers = [threading.Thread(target=read, args=(i, t))
                   for i, t in enumerate(traces)]
        for w in workers:
            w.start()
        for w in workers:
            w.join(60)
    assert len(seen) == len(traces), f"{len(traces) - len(seen)} sessions did not open"
    ports = [port for port, _ in seen.values()]
    assert len(set(ports)) == len(ports), f"two shells on one port: {sorted(ports)}"
    wrong = [traces[i].name for i, (_, n) in seen.items() if n != alone[traces[i]]]
    assert not wrong, f"read another session's trace: {wrong}"


@check("trace_processor: a shell whose port another process holds is stopped before anything is sent to it, and the session starts on a port of its own")
def _(report):
    """A shell whose port on 127.0.0.1 another process took before it
    listened does not stop: it listens on [::1] alone, and the client
    reached the other one, fed it its trace and ran its SQL there. Between
    test workers starting shells side by side on Linux that read `view _proc
    already exists`, `no such table: process` and a connection reset (#807).

    The shell says so on stderr, and that is what is held, on two real
    shells and one port: the second is `Taken` and stopped, the first still
    answers and says it is its own. A session whose first port is taken
    opens on another and reads its own trace.
    """
    from . import tpshell
    from .tp import TraceSession, resolve_binary_path

    binary = resolve_binary_path(_binary)
    draw = tpshell._free_port
    with tempfile.TemporaryDirectory() as tmp:
        trace = _two_fixtures(tmp)[1]
        with TraceSession(trace, _binary) as tp:
            alone = tp.query("SELECT COUNT(*) AS n FROM sched")[0]["n"]
        first = tpshell.Shell(binary)
        try:
            first.wait()
            assert first.listens() is True, f"the first shell did not say: {first._heard()!r}"
            tpshell._free_port = lambda: first.port
            try:
                second = tpshell.Shell(binary)
            finally:
                tpshell._free_port = draw
            pid = second.pid
            try:
                second.wait()
            except tpshell.Taken as e:
                said = str(e)
            else:
                second.close()
                raise AssertionError("a shell on a port another holds was taken for the one that answered")
            assert tpshell.TAKEN in said, said
            assert second.pid is None, "the shell whose port was taken is still held"
            with contextlib.suppress(ProcessLookupError):
                os.kill(pid, 0)
                raise AssertionError(f"trace_processor {pid} is still running")
            assert tpshell._answers(first.port) and first.listens() is True

            ports = iter([first.port])
            tpshell._free_port = lambda: next(ports, None) or draw()
            try:
                with TraceSession(trace, _binary) as tp:
                    port = tp._tp.shell.port
                    n = tp.query("SELECT COUNT(*) AS n FROM sched")[0]["n"]
            finally:
                tpshell._free_port = draw
        finally:
            first.close()
    assert port != first.port, "the session opened on the port another holds"
    assert n == alone, f"read {n} sched rows, its trace has {alone}"


_LEASE = """
import sys
from echolot import tpshell
assert tpshell._lease(int(sys.argv[1]))
print("held", flush=True)
sys.stdin.read()
"""


@check("trace_processor: a port another echolot drew for its shell is not drawn here until that one lets go",
       environment="a lock on a byte of a file in this machine's temporary directory, which "
                   "keeps two runs side by side off one port, and out of each other's traces")
def _(report):
    """Between drawing a port and its shell listening on it, the port is
    free as far as the kernel knows, and on Linux the next process to ask
    may be handed it (#807). The draw takes a lease on it first — a lock on
    the port's byte of one file in the temporary directory — and a draw
    that finds another process's lease draws again. Held on a process that
    leases a port and keeps it: the lease is refused here, and granted once
    that process has ended, however it ends.
    """
    import signal
    import socket
    import subprocess
    import sys
    from . import tpshell

    with tpshell._lock:
        if tpshell._lease_file() < 0:
            raise Skipped("the temporary directory refuses the lease file")
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    root = str(Path(__file__).resolve().parent.parent)
    holder = subprocess.Popen(
        [sys.executable, "-c", _LEASE, str(port)], stdin=subprocess.PIPE,
        stdout=subprocess.PIPE, env={**os.environ, "PYTHONPATH": root})
    try:
        held = holder.stdout.readline().strip() == b"held"
        with tpshell._lock:
            refused = not tpshell._lease(port)
            if not refused:
                tpshell._lease(port, take=False)
    finally:
        holder.send_signal(getattr(signal, "SIGKILL", signal.SIGTERM))
        holder.wait(10)
        holder.stdin.close()
        holder.stdout.close()
    assert held, "the other process took no lease"
    assert refused, f"port {port} was leased here while another process held it"
    with tpshell._lock:
        granted = tpshell._lease(port)
        tpshell._lease(port, take=False)
    assert granted, f"the lease on {port} outlived the process that took it"


@logic("reflect: a signal that broke is not checked, and does not read as checked")
def _(report):
    """`skip` and not `info`, for the reason `skip` exists at all.

    A signal that raised examined nothing. Filed as `info` it sat among the
    friction hints, where a reader looking for what the session did wrong
    would take it for one more observation about the session rather than a
    hole in the report.
    """
    from .reflect import signals as sig_mod
    from .reflect.model import EVERYTHING, Session

    def broken(session, facts, cfg):
        raise RuntimeError("nope")

    saved = sig_mod.SIGNALS[:]
    sig_mod.SIGNALS[:] = [broken]
    try:
        got = sig_mod.run(Session(id="s", agent="x", carries=list(EVERYTHING)),
                          sig_mod.Facts(), None)
    finally:
        sig_mod.SIGNALS[:] = saved

    assert len(got) == 1 and got[0].severity == "skip", got
    assert "RuntimeError" in got[0].why, got[0].why


@logic("reflect: writing local.yml is the project's config, not somebody else's")
def _(report):
    """`config_bypassed` is about analysis that did not use the project's
    config. `local.yml` IS the project's config — the half that is merged on
    top, holds the device serial and the path to this machine's
    trace_processor, and is gitignored precisely because it is per-machine.
    Every session that set a device serial was reported as having gone around
    the config it had just finished filling in.
    """
    from .reflect import signals as sig_mod
    from .reflect.model import Call, Session

    def session(*calls):
        s = Session(id="s", agent="claude-code")
        s.calls = list(calls)
        return s

    ts = "2026-01-01T10:00:00.000Z"
    local = Call(id="1", ts=ts, tool="Write", input={"content": "runner:\n  device: R5\n"},
                 path="/p/local.yml")
    shell = Call(id="2", ts=ts, tool="Bash", input={},
                 command="cat > local.yml <<'YML'\nrunner:\n  device: R5\nYML")
    assert sig_mod.config_bypassed(session(local, shell), sig_mod.Facts(), None) is None, \
        "the project's own local overlay was reported as a config of the agent's own"

    # A YAML of the agent's own is one a command was then given: written and
    # never passed with -c, it is no config at all — a GitHub workflow.
    from .reflect import facts as facts_mod
    mine = Call(id="3", ts=ts, tool="Write", input={"content": "project:\n  process: x\n"},
                path="/tmp/mine.yml")
    assert sig_mod.config_bypassed(session(local, mine), sig_mod.Facts(), None) is None, \
        "a YAML file nobody passed to echolot was reported as a config"
    used = Call(id="4", ts="2026-01-01T10:01:00.000Z", tool="Bash", input={},
                command="echolot analyze t.perfetto-trace -c /tmp/mine.yml")
    s = session(local, mine, used)
    got = sig_mod.config_bypassed(s, facts_mod.gather(s, None, []), None)
    assert got and got.severity == "warn", got
    assert all(r["config"].endswith("mine.yml") for r in got.rows), got.rows


@logic("reflect: a config rewrite that leaves the numbers alone is not a threshold edit")
def _(report):
    """The test was "the written text mentions a min_* key", and a `Write`
    carries the whole file. An agent that rewrote echolot.yml to add a domain
    shipped the untouched detectors section with it, and the edit came back as
    thresholds tuned by hand — on a session where no number had moved.

    The numbers have to move. Each write is compared with what the file said
    before it: the previous write in the session, or the config on disk.
    """
    from .reflect import signals as sig_mod
    from .reflect.model import Call, Session

    body = ("project:\n  process: com.example.app\n"
            "detectors:\n  main_thread_block:\n    min_slice_ms: 40\n")
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp) / "echolot.yml"
        path.write_text(body, encoding="utf-8")
        cfg = Config.load(path)

        def wrote(content, tool="Write", before=None):
            s = Session(id="s", agent="claude-code")
            inp = {"content": content} if tool == "Write" else \
                {"new_string": content, "old_string": before or ""}
            s.calls = [Call(id="1", ts="2026-01-01T10:00:00.000Z", tool=tool,
                            input=inp, path=str(path))]
            return sig_mod.thresholds_by_hand(s, sig_mod.Facts(), cfg)

        assert wrote(body + "domains:\n  - slice: \"x\"\n") is None, \
            "a rewrite that carried the same thresholds was read as tuning them"
        moved = wrote(body.replace("40", "12"))
        assert moved and moved.severity == "warn", moved
        assert wrote("  process: com.example.other\n", tool="Edit",
                     before="  process: com.example.app\n") is None, \
            "an edit that never touched a threshold line"
        edited = wrote("    min_slice_ms: 12\n", tool="Edit",
                       before="    min_slice_ms: 40\n")
        assert edited and edited.severity == "warn", edited
        # a key the config did not have is a new threshold, not a rewrite
        added = wrote(body + "  frame_jank:\n    min_frames: 3\n")
        assert added and added.severity == "warn", added


def _reflect_session(pdir: Path, sid: str, cwd: Path, at: float, commands: list[str]) -> None:
    """A Claude Code transcript that ran `commands`, a minute apart from `at`."""
    import json
    from datetime import datetime, timezone

    def ts(t: float) -> str:
        return datetime.fromtimestamp(t, timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.000Z")

    rows: list[dict] = [{"type": "user", "timestamp": ts(at), "sessionId": sid, "cwd": str(cwd),
                         "message": {"role": "user", "content": "/echolot"}}]
    for i, command in enumerate(commands):
        t = at + 60 * (i + 1)
        rows.append({"type": "assistant", "timestamp": ts(t), "sessionId": sid, "cwd": str(cwd),
                     "message": {"id": f"{sid}-{i}", "role": "assistant", "content": [
                         {"type": "tool_use", "id": f"u{i}", "name": "Bash",
                          "input": {"command": command}}]}})
        rows.append({"type": "user", "timestamp": ts(t + 1), "sessionId": sid, "cwd": str(cwd),
                     "message": {"role": "user", "content": [
                         {"type": "tool_result", "tool_use_id": f"u{i}", "content": "ok"}]}})
    path = pdir / f"{sid}.jsonl"
    path.write_text("".join(json.dumps(r) + "\n" for r in rows), encoding="utf-8")
    os.utime(path, (at + 3600, at + 3600))


@logic("reflect: --hunt N reads the session that worked inside investigation N, not the newest "
       "one, and the investigation's answer page names the command")
def _(report):
    """After an investigation the page started, the newest session that used
    echolot is most often the person's own: the one that started `echolot
    ui`, or tried a command since. `--last` read that one, and finding the
    agent's meant reading `--list` and guessing (#826). The run log ties
    them: a `collect` or `analyze` run with `--hunt N` notes `inside: N`, and
    the line carries the id of the session whose command it was.
    """
    import io
    import json

    from .main import main

    agent, person = "a6e47000-0000-4000-8000-000000000001", "9e550000-0000-4000-8000-000000000002"
    at = 1_790_000_000.0
    with tempfile.TemporaryDirectory() as tmp:
        project, pdir = Path(tmp) / "app", Path(tmp) / "transcripts"
        (project / ".echolot" / "log").mkdir(parents=True)
        pdir.mkdir()
        (project / "echolot.yml").write_text("project:\n  process: com.example.app\n", encoding="utf-8")
        (project / ".echolot" / "hunt.json").write_text(json.dumps(
            {"schema": 1, "n": 3, "question": "why is cold start slow", "status": "concluded"}),
            encoding="utf-8")
        _reflect_session(pdir, agent, project, at, [
            "echolot collect -n 3 --hunt 3", "echolot analyze .echolot/traces/a.perfetto-trace --hunt 3"])
        _reflect_session(pdir, person, project, at + 7200, [
            "echolot status", "echolot analyze .echolot/traces/a.perfetto-trace"])

        def line(sid: str, t: float, cmd: str, **facts) -> str:
            from datetime import datetime, timezone
            return json.dumps({"ts": datetime.fromtimestamp(t, timezone.utc).isoformat(timespec="seconds"),
                               "cmd": cmd, "argv": [cmd], "exit": 0, "ms": 900, "version": "0.19.0",
                               "session": sid, "agent": "claude-code", **({"facts": facts} if facts else {})})
        (project / recorder.LOG_FILE).write_text("\n".join([
            line(agent, at + 60, "collect", inside=3), line(agent, at + 120, "analyze", inside=3),
            line(person, at + 7260, "status"), line(person, at + 7320, "analyze")]) + "\n", encoding="utf-8")

        def reflect(*how: str) -> tuple[int, dict | None, str]:
            out = project / ".echolot" / "reflect"
            for old in out.glob("*.json") if out.is_dir() else ():
                old.unlink()
            err = io.StringIO()
            with recorder.isolated(), contextlib.redirect_stdout(io.StringIO()), \
                    contextlib.redirect_stderr(err):
                code = main(["reflect", *how, "--transcripts", str(pdir), "--project", str(project)])
            got = sorted(out.glob("*.json")) if out.is_dir() else []
            return code, (json.loads(got[0].read_text(encoding="utf-8")) if got else None), err.getvalue()

        code, rep, _ = reflect("--last")
        assert code == 0 and rep and rep["source"]["session"] == person, \
            f"--last is the newest session that used echolot: {code}, {rep and rep['source']['session']}"
        code, rep, err = reflect("--hunt", "3")
        assert code == 0 and rep and rep["source"]["session"] == agent, \
            f"--hunt 3 read {rep and rep['source']['session']}, not the session that ran inside #3: {err}"
        inv = rep["context"].get("investigation") or {}
        assert inv.get("n") == 3 and inv.get("by") == "session" and inv.get("runs") == 2, inv
        code, rep, err = reflect("--hunt", "9")
        assert code == 2 and rep is None and "no investigation #9" in err, (code, err)

    from .pages import answer_page
    page = answer_page.render({"n": 3, "question": "why is cold start slow", "status": "concluded",
                               "conclusion": "A sync read on the main thread."}, {})
    assert "<code>echolot reflect --hunt 3</code>" in page, "the answer page does not name reflect --hunt 3"


@logic("reflect: the advice names what the session did, not the signal's stock sentence")
def _(report):
    """`help_lookups`, `report_sliced_by_hand`, `doctor_first`: the same
    sentence in every session, "if this repeats, put doctor into analyze
    itself", while the facts that make it concrete — which help the agent
    read and what it then ran, which part of report.json it took, where the
    last doctor was — stayed in the rows (#547).
    """
    from .reflect import facts as facts_mod
    from .reflect import signals as sig_mod
    from .reflect.model import Call, Session

    def ts(minute: int) -> str:
        return f"2026-01-01T10:{minute:02d}:00.000Z"

    s = Session(id="s", agent="claude-code", started=ts(0), ended=ts(40))
    for i, command in enumerate([
            "echolot anr --help",
            "echolot anr .echolot/traces/a.perfetto-trace --hunt 3 --top 5",
            "python3 -c \"import json; r=json.load(open('.echolot/out/report.json')); "
            "print(r['window']['duration_ms'])\"",
            "echolot analyze .echolot/traces/a.perfetto-trace"]):
        s.calls.append(Call(id=f"c{i}", ts=ts(i + 1), tool="Bash", input={"command": command},
                            command=command))
    runs = [{"ts": "2026-01-01T08:00:00+00:00", "cmd": "doctor", "exit": 1, "version": "0.19.0",
             "facts": {"failed": ["adb"]}}]
    f = facts_mod.gather(s, None, runs)
    helped = sig_mod.help_lookups(s, f, None)
    assert helped and "`anr --help` (then ran with `--hunt` and `--top`) before the first use" \
        in (helped.hint or ""), helped and helped.hint
    sliced = sig_mod.report_sliced_by_hand(s, f, None)
    assert sliced and "`window.duration_ms` (1×)" in (sliced.hint or ""), sliced and sliced.hint
    doctor = sig_mod.doctor_first(s, f, None)
    assert doctor and doctor.severity == "warn" and "failed (adb)" in (doctor.hint or "") \
        and "never ran `echolot`" in (doctor.hint or ""), doctor and doctor.hint


@logic("reflect: each command of a batch is matched to its own line of the run log")
def _(report):
    """A batch tool runs its commands one after another, and reflect hands
    each over as a call with the batch's start. The `analyze` after a
    five-minute `collect` started five minutes past it, outside the
    seconds a call is matched within, and went without its line: its exit
    code and what its report said were lost (#547).
    """
    from .reflect import facts as facts_mod
    from .reflect.model import Call, Session

    s = Session(id="s", agent="claude-code")
    for i, command in enumerate(["echolot collect -n 3 --hunt 3",
                                 "echolot analyze .echolot/traces/*.perfetto-trace --hunt 3"]):
        s.calls.append(Call(id="b" + (f"#{i}" if i else ""), ts="2026-01-01T10:00:00.000Z",
                            tool="mcp__x__ctx_batch_execute", input={}, command=command,
                            duration_s=330.0))
    runs = [{"ts": "2026-01-01T10:00:01+00:00", "cmd": "collect", "exit": 0, "ms": 300000},
            {"ts": "2026-01-01T10:05:02+00:00", "cmd": "analyze", "exit": 3, "ms": 25000}]
    f = facts_mod.gather(s, None, runs)
    got = {c.sub: c for c in f.echolot_calls}
    assert got["analyze"].recorded is not None and got["analyze"].exit == 3, \
        f"the analyze after the collect lost its line: {got['analyze']}"
    assert got["collect"].recorded is not None and got["collect"].shared == 2, got["collect"]


@logic("CLI: what the user typed wrong is a sentence and an exit code, never a traceback")
def _(report):
    """Three ways the tool used to end in a Python traceback.

    A traceback out of the CLI is a bug in echolot, and it is not a private
    matter: `reflect` reads the run log, sees one, and files it as exactly
    that. None of these were bugs in echolot at all — a path that is not
    there, a `--since` nobody spelled right, a source file that is not UTF-8.
    A fourth, a race with gradle tidying up its own output directory, is
    handled in `runner.harvest` and not exercised here.
    """
    from . import mark as mk
    from .main import main
    from .tp import TraceSession

    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        (root / "echolot.yml").write_text(
            "project:\n  process: com.example.app\n", encoding="utf-8")

        # A trace that is not there, from every verb that opens one. A glob
        # that matched nothing arrives here as itself, which is how an empty
        # .echolot/traces produced a bare FileNotFoundError.
        try:
            TraceSession(root / "nosuch.perfetto-trace")
        except ConfigError as e:
            assert "no such trace" in str(e), str(e)
        else:
            raise AssertionError("a missing trace opened a session")

        here = Path.cwd()
        try:
            os.chdir(root)
            with recorder.isolated():
                for argv in (["analyze", "nosuch.perfetto-trace"],
                             ["probe", "nosuch.perfetto-trace"],
                             ["names", "nosuch.perfetto-trace"],
                             ["calibrate", "nosuch.perfetto-trace"],
                             ["reflect", "--since", "2weeks"]):
                    # Outside the assert, which `python -O` would skip
                    # together with the command it was checking.
                    code = main(argv)
                    assert code == 2, f"{argv} exited {code}, not 2"
        finally:
            os.chdir(here)

    # A source file that is not UTF-8. `plan` reads it leniently and computes
    # offsets on what that produced; `apply` cannot read it the same way
    # without those offsets shifting, so it skips the file and says which.
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        rel = "app/src/main/kotlin/Foo.kt"
        path = root / rel
        path.parent.mkdir(parents=True)
        path.write_bytes(
            b"package a\n\n// caf\xe9\nclass Foo {\n"
            b"    fun onCreate() {\n        bar()\n    }\n}\n")
        was = path.read_bytes()

        pl = mk.plan_from_anr(root, [("a.Foo.onCreate", rel, 6)])
        assert pl.proposals and pl.proposals[0].applicable, _shape(pl)
        done, unreadable = mk.apply(root, pl)
        assert done == [] and unreadable == [rel], (done, unreadable)
        assert path.read_bytes() == was, "a file that could not be read was written"


@logic("mark: --remove deletes its own lines and nothing that carries code")
def _(report):
    """The other half of the same promise.

    `remove` used to delete any line holding the tag. That is safe only while
    every such line is one apply wrote — and the moment one was not, the code
    sharing the line went too. Now the shape is the predicate, and a tag
    someone typed onto a line of their own code is left where it is.
    """
    from . import mark as mk
    assert mk.is_applied_line(
        f'    android.os.Trace.beginSection("AGENTTMP_x") {mk.TAG}')
    assert mk.is_applied_line(f'  android.os.Trace.endSection(); {mk.TAG}')  # Java
    assert not mk.is_applied_line(f'    doWork() {mk.TAG}')
    assert not mk.is_applied_line(f'    // TODO {mk.TAG} clean this up')


@logic("mark: a marker added by hand in C or C++ is left in the code, by its place, "
       "until it is taken out")
def _(report):
    """`hunt`, its cleanup check and `--remove` all read the markers off one walk.

    It was Kotlin and Java alone. A hunt put its last marker in the C++ body
    of a JNI call, a project's wrapper object inside a block opened for its
    scope; `hunt` counted the Java ones, and once those were gone `hunt
    --verdict` said the sources were clean with it compiled in (#1009).
    `--remove` deletes only the lines `--apply` writes, and a native marker
    has no one shape, so it is named for removal by hand, file and line,
    and the file is left as it was.
    """
    from . import hunt as hunt_mod
    from . import mark as mk
    from . import verdict as verdict_mod

    rel = "app/src/main/cpp/bridge.cpp"
    text = ('#include "scoped_trace.h"\n\nvoid SetDir(const char* dir) {\n'
            "  {\n"
            '    ScopedTrace section("AGENTTMP_set_dir");\n'
            "    Store(dir);\n"
            "  }\n}\n")
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        path = root / rel
        path.parent.mkdir(parents=True)
        path.write_text(text, encoding="utf-8")
        (root / "app/build").mkdir()
        (root / "app/build/gen.cpp").write_text('"AGENTTMP_built"\n', encoding="utf-8")
        markers = mk.Markers(root)
        left = markers.leftovers()
        hand: list[tuple[str, int, str]] = []
        touched, kept = markers.remove(hand=hand)
        after = path.read_text(encoding="utf-8")
    assert (left["markers"], left["removable"], left["hand"]) == (1, 0, [f"{rel}:5"]), left
    assert left["places"] == [rel], left
    note = " ".join(hunt_mod.leftover_lines(left))
    assert ("1 AGENTTMP_ marker(s) still in 1 file(s) — `echolot mark --remove` takes out 0, "
            f"1 were added by hand and need removing by hand: {rel}:5") in note, note
    assert verdict_mod.cleanup_agrees("removed", left) is False
    assert touched == [] and kept == [], (touched, kept)
    assert hand == [(rel, 5, 'ScopedTrace section("AGENTTMP_set_dir");')], hand
    assert after == text, after


@logic("domains: no instrumentation is a report, not an empty output")
def _(report):
    from . import domains as dm
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        (root / "build.gradle.kts").write_text("", encoding="utf-8")
        src = root / "app/src/main/kotlin"
        src.mkdir(parents=True)
        (root / "app/build.gradle.kts").write_text("", encoding="utf-8")
        (src / "Big.kt").write_text("fun a() {}\n" * 500, encoding="utf-8")
        sites, stats = dm.scan(root)
        text = "\n".join(dm.render(sites, stats, root))
    assert not sites
    assert "domains: []" in text
    assert ":app" in text and "500 lines" in text, text


# --- merging repeats -------------------------------------------------------

@check("merging repeats: median, not mean and not maximum")
def _(report):
    # Three runs, one of them an outlier: 120, 120 and 900 ms. The median is
    # 120, the mean 380 and the maximum 900, so each of the three readings
    # gives a different number. With two runs the median and the mean are
    # the same number, and a check of two could not tell them apart.
    import copy
    from .report import aggregate
    runs = [copy.deepcopy(report) for _ in range(3)]
    runs[2]["trace"] = "third"
    for d in runs[2]["detectors"]:
        if d["id"] != "main_thread_block":
            continue
        for r in d["rows"]:
            if r["location"] == "collection_mapping":
                r["self_ms"] = 900.0        # the one run that went wrong

    merged = aggregate(runs)
    rows = {r["location"]: r for r in next(
        d for d in merged["detectors"]
        if d["id"] == "main_thread_block")["rows"]}

    assert merged["runs"] == 3, merged["runs"]
    assert rows["collection_mapping"]["self_ms"] == 120.0, (
        f"the median of 120, 120 and 900 — not 380, the mean, nor 900: "
        f"{rows['collection_mapping']}"
    )


@check("merging repeats: a one-off finding is marked as one-off")
def _(report):
    import copy
    from .report import aggregate
    first, second = copy.deepcopy(report), copy.deepcopy(report)
    second["trace"] = "second"
    for d in second["detectors"]:
        if d["id"] == "main_thread_block":
            d["rows"].append({"location": "flaky_once", "count": 1,
                              "self_ms": 999.0, "total_ms": 999.0,
                              "detail": "—"})
    merged = aggregate([first, second])
    rows = {r["location"]: r for r in next(
        d for d in merged["detectors"]
        if d["id"] == "main_thread_block")["rows"]}
    # This is what repeats are for: 999 ms in one run out of two is not a
    # finding but an accident, and the report must tell it from a reproducible
    # one.
    assert rows["flaky_once"]["runs"] == "1/2", rows["flaky_once"]
    assert rows["collection_mapping"]["runs"] == "2/2", rows["collection_mapping"]


@check("merging repeats: a row in every repeat ranks above a longer one seen "
       "once, and a cut says how many of the rows it left out one repeat found")
def _(report):
    """The first rows of a detector are what an agent reads: `report -d` shows
    five and the overview one. Ranked by the median of the repeats that found
    a row, 500 ms in one repeat of five came before 180 ms in all five, and on
    a large app's cold start a third of a detector's 38 rows were found once
    (#495). The cut changes what is read, not what is kept: report.md, which a
    person and the GitHub Action read, and report.json hold every row."""
    import copy

    from . import report as report_mod
    from . import render as render_mod
    runs = [copy.deepcopy(report) for _ in range(5)]
    for i, run in enumerate(runs):
        run["trace"] = f"run{i}"
    block = next(d for d in runs[3]["detectors"] if d["id"] == "main_thread_block")
    for name, ms in (("spike_once", 500.0), ("spike_twice", 450.0)):
        block["rows"].append({"location": name, "count": 1, "self_ms": ms,
                              "total_ms": ms, "detail": "—"})
    merged = report_mod.aggregate(runs)
    rows = next(d for d in merged["detectors"] if d["id"] == "main_thread_block")["rows"]
    order = [r["location"] for r in rows]
    # 500 ms × 1/5 is 100: below the 180, 120, 104 and 101 found every time,
    # above the 64 that was. One trace orders by the median, as before.
    assert order[:4] == ["waitWhileAllocatingLocked", "collection_mapping",
                         "Steady_heavy", "AppStart"], order
    assert order[4:6] == ["spike_once", "spike_twice"], order
    single = next(d for d in report["detectors"] if d["id"] == "main_thread_block")["rows"]
    assert [r["self_ms"] for r in single] == sorted(
        (r["self_ms"] for r in single), reverse=True), single

    view = render_mod.detector_view(merged, "main_thread_block", top=3)
    shown = [loc for loc in order if f"| {loc}" in view]
    assert shown == order[:3], (shown, view)
    assert (f"_Showing 3 of {len(order)}; of the {len(order) - 3} left, 2 were "
            f"found in one run of 5. `--top {len(order)}` for all._") in view, view
    # Every row found in every repeat: the cut says no more than it did.
    whole = render_mod.detector_view(report_mod.aggregate(runs[:3]), "main_thread_block", top=3)
    assert f"_Showing 3 of {len(single)}; `--top {len(single)}` for all._" in whole, whole

    assert "| waitWhileAllocatingLocked" in render_mod.overview(merged), "the overview's top row"
    md, js = report_mod.to_markdown(merged), report_mod.to_json(merged)
    assert all(f"| {loc}" in md for loc in order), "report.md keeps every row"
    assert all(f'"location": "{loc}"' in js for loc in order), "report.json keeps every row"


@logic("merging repeats: rows a detector kept apart stay apart")
def _(report):
    """Two rows, one location, one run — and the merge used to eat one.

    `runnable_starvation` groups by thread and state, so a thread that was
    both preempted (R) and runnable-on-another-cpu (R+) is two rows carrying
    one thread name. Merged on the name alone they became a single row whose
    median was taken over both: `runs 6/3` for three repeats, `N 2.5`, and a
    spread reading 20→110 where each phenomenon had been steady. The fixture
    plants only state R, so nothing here could ever have caught it.
    """
    import copy
    from .report import aggregate

    def run(r_ms, rplus_ms):
        return {"schema": 1, "trace": f"t{r_ms}", "window": {"duration_ms": 1000.0},
                "summary": {"detectors_run": 1, "detectors_fired": 1,
                            "fired_ids": ["runnable_starvation"]},
                "detectors": [{
                    "id": "runnable_starvation", "title": "t", "why": "",
                    "params": {}, "params_source": "default", "error": None,
                    "identity": ["location", "state"],
                    "rows": [
                        {"location": "RenderThread", "count": 3, "state": "R",
                         "total_ms": r_ms, "max_ms": r_ms, "detail": "state R"},
                        {"location": "RenderThread", "count": 2, "state": "R+",
                         "total_ms": rplus_ms, "max_ms": rplus_ms, "detail": "state R+"},
                    ]}]}

    merged = aggregate([run(100.0, 20.0), run(110.0, 22.0), run(105.0, 21.0)])
    rows = {r["detail"]: r for r in merged["detectors"][0]["rows"]}
    assert set(rows) == {"state R", "state R+"}, merged["detectors"][0]["rows"]
    assert rows["state R"]["runs"] == "3/3", rows["state R"]
    assert rows["state R"]["total_ms"] == 105.0, rows["state R"]
    assert rows["state R+"]["total_ms"] == 21.0, rows["state R+"]
    # Each phenomenon was steady; the merged spread has to say so.
    assert rows["state R"]["spread"]["total_ms"] == {
        "min": 100.0, "max": 110.0, "values": [100.0, 110.0, 105.0]}, rows["state R"]

    # A report from before the field existed keeps the old behaviour rather
    # than failing: location alone, exactly as it was merged then.
    old = copy.deepcopy([run(100.0, 20.0), run(110.0, 22.0)])
    for r in old:
        del r["detectors"][0]["identity"]
    assert len(aggregate(old)["detectors"][0]["rows"]) == 1


@check("every detector names one row per run, by its own @identity")
def _(report):
    """The declaration and the query's GROUP BY, checked against each other.

    @identity is written by hand in the .sql header and nothing in SQLite can
    be asked whether it is right. What can be checked is the consequence: if
    the declared columns leave two rows of one run indistinguishable, merging
    repeats will fold them together and the declaration is short a column.
    """
    from .report import identity_of
    for d in report["detectors"]:
        identity = identity_of(d)
        assert "location" in identity, (d["id"], identity)
        keys = [tuple(r.get(c) for c in identity) for r in d["rows"]]
        assert len(set(keys)) == len(keys), (
            f"{d['id']} declares @identity {', '.join(identity)} and produced "
            f"two rows that share it: {[k for k in keys if keys.count(k) > 1]}"
        )


@logic("merging repeats: rows that climb from the first run to the last are said to drift")
def _(report):
    """A set is read as one state of the device measured again, and nothing
    checked that it was (#508). Eight rows that grow 4% a run, with a
    wobble of their own, are a slope; the same ten runs interleaved are
    not, and a comparison with the sloped set says which side drifted."""
    from . import compare as compare_mod
    from .report import aggregate, to_markdown

    wobble = (1.00, 0.97, 1.03, 0.99, 1.02, 0.98, 1.01, 1.04, 0.96, 1.00)

    def run(i, at):
        rows = [{"location": f"work{r}", "count": 1,
                 "self_ms": round((40 + 30 * r) * (1 + 0.04 * i) * wobble[(i + 3 * r) % 10], 2),
                 "total_ms": 500.0, "max_ms": 500.0} for r in range(8)]
        return {"schema": 1, "trace": f"s_iter{at:03d}.perfetto-trace",
                "window": {"duration_ms": 1000.0, "process": "com.example.app"},
                "summary": {"detectors_run": 1, "detectors_fired": 1,
                            "fired_ids": ["main_thread_block"]},
                "detectors": [{"id": "main_thread_block", "title": "t", "why": "",
                               "params": {}, "params_source": "default", "error": None,
                               "identity": ["location"], "rows": rows}]}

    sloped = aggregate([run(i, i) for i in range(10)])
    mixed = aggregate([run(i, at) for at, i in enumerate((4, 9, 0, 6, 2, 8, 1, 5, 7, 3))])
    assert sloped["drift"]["drifts"] is True and sloped["drift"]["p"] <= 0.01, sloped["drift"]
    assert "> ⚠️ The runs drift" in to_markdown(sloped).split("## ")[0], sloped["drift"]
    assert mixed["drift"]["drifts"] is False, mixed["drift"]
    assert "The runs drift" not in to_markdown(mixed), mixed["drift"]
    said = [w["text"] for w in compare_mod.build(sloped, mixed, before_path="a.json",
                                                 after_path="b.json")["warnings"]
            if w["id"] == "drift"]
    assert len(said) == 1 and said[0].startswith("The runs before drift"), said


@logic("merging repeats: a drift in the first runs names them and runner.warmup, "
       "a drift from end to end says to record the sides by turns")
def _(report):
    """A drift warning that says only that the runs drift leaves the reader
    to work out the remedy (#1423). Twelve runs of a quiet device whose
    first three are 30% slower drift, and without those three the rest
    does not: the warning names three and `runner.warmup: 3`, and the trace
    the rest starts at. Twelve runs growing 3% a run drift however many of
    the first are left out: record the sides by turns."""
    from .report import aggregate, to_markdown

    wobble = (1.00, 0.97, 1.03, 0.99, 1.02, 0.98, 1.01, 1.04, 0.96, 1.00, 1.02, 0.98)

    def run(i, grow, head):
        rows = [{"location": f"work{r}", "count": 1,
                 "self_ms": round((40 + 30 * r) * wobble[(i + 5 * r) % 12]
                                  * (1 + grow * i) * (1.3 if i < head else 1.0), 2),
                 "total_ms": 500.0, "max_ms": 500.0} for r in range(8)]
        return {"schema": 1, "trace": f"s_iter{i:03d}.perfetto-trace",
                "window": {"duration_ms": 1000.0, "process": "com.example.app"},
                "summary": {"detectors_run": 1, "detectors_fired": 1,
                            "fired_ids": ["main_thread_block"]},
                "detectors": [{"id": "main_thread_block", "title": "t", "why": "",
                               "params": {}, "params_source": "default", "error": None,
                               "identity": ["location"], "rows": rows}]}

    settling = aggregate([run(i, 0.0, 3) for i in range(12)])
    block = settling["drift"]
    assert block["drifts"] is True and block["where"] == "head" and block["head"] == 3, block
    top = to_markdown(settling).split("## ")[0]
    assert "Without its first 3 runs the set no longer drifts" in top, top
    assert "`runner.warmup: 3`" in top and "`s_iter003.perfetto-trace`" in top, top
    sloped = aggregate([run(i, 0.03, 0) for i in range(12)])
    assert sloped["drift"]["where"] == "through", sloped["drift"]
    top = to_markdown(sloped).split("## ")[0]
    assert "by turns" in top and "runner.warmup" not in top, top


def _windowed_runs(report, windows, plus=0.0, at=0):
    """The fixture's report once per window, each run's startup as long as
    its window plus the fixture's 60 ms before it and `bind_application`
    taking what the run gained."""
    import copy
    runs = []
    for i, ms in enumerate(windows):
        one = copy.deepcopy(report)
        one["trace"] = f"w_iter{at + i:03d}.perfetto-trace"
        one["window"]["duration_ms"] = ms + plus
        s = one["window"]["startup"]
        s["dur_ms"] = ms + plus + 60.0
        s["reasons"]["bind_application"] = round(98.0 + ms + plus - 1005.0, 2)
        runs.append(one)
    return runs


# Eight cold starts of one build, as far apart as a quiet phone's are.
_WINDOWS = (1005.0, 1062.0, 988.0, 1031.0, 1019.0, 975.0, 1050.0, 996.0)


@check("merging repeats: each run's window and startup are kept, in the order of the traces")
def _(report):
    """The window's median, shortest and longest were all a merged report
    kept of it, so `compare` could subtract two medians and no more (#532).
    Each run's window now stays under `window.values`, and its startup and
    the startup's reasons under `startup.values` and `reason_values`."""
    from .report import aggregate
    merged = aggregate(_windowed_runs(report, _WINDOWS))
    w = merged["window"]
    assert w["values"] == list(_WINDOWS), w["values"]
    assert (w["duration_ms"], w["duration_ms_min"], w["duration_ms_max"]) == (1012.0, 975.0, 1062.0), w
    s = w["startup"]
    assert s["values"] == [ms + 60.0 for ms in _WINDOWS], s["values"]
    assert s["reason_values"]["bind_application"] == [ms - 907.0 for ms in _WINDOWS], s["reason_values"]
    assert s["reason_values"]["io"] == [60.0] * 8, s["reason_values"]
    assert list(s["reason_values"]) == list(s["reasons"]), "the reasons in two orders"


@check("compare: the window's move is tested as a row's — one build against itself "
       "does not hold, a slower build does")
def _(report):
    """The window is the number echolot exists for, and `compare` gave it
    two medians and their difference, whatever the runs' scatter (#532).
    The eight runs of one build, four against four, are 1.5 ms apart by
    their medians, and the range that move lies in, -75 to +74 ms, runs
    through zero: it does not hold. The same four against four of a build
    300 ms slower hold, +225 to +374 ms, and so does the platform's startup
    beside it; its reasons are judged the same way, `bind_application`
    holding the 300 ms and `io` steady."""
    from . import compare as compare_mod
    from .report import aggregate
    before = aggregate(_windowed_runs(report, _WINDOWS[0::2]))
    alike = aggregate(_windowed_runs(report, _WINDOWS[1::2], at=4))
    slower = aggregate(_windowed_runs(report, _WINDOWS[1::2], plus=300.0, at=4))
    same = compare_mod.build(before, alike, before_path="a.json", after_path="b.json")
    w = same["window"]
    assert w["shift"] is not None and w["holds"] is False, w
    assert w["shift"]["low_ms"] < 0 < w["shift"]["high_ms"], w["shift"]
    assert same["startup"]["holds"] is False, same["startup"]
    moved = compare_mod.build(before, slower, before_path="a.json", after_path="b.json")
    w = moved["window"]
    assert w["holds"] is True and w["shift"]["low_ms"] > 200.0, w
    assert moved["startup"]["holds"] is True, moved["startup"]
    by = {r["reason"]: r for r in moved["startup"]["reasons"]}
    assert by["bind_application"]["holds"] is True and by["io"]["change"] == "steady", by
    page = compare_mod.to_markdown(moved)
    assert ("Scenario window: **1012.0 → 1313.5 ms**  (+301.5, ×1.3) · holds: yes, "
            "+225.0 … +374.0") in page, page
    assert "Startup (platform): **1072.0 → 1373.5 ms**" in page, page


@check("compare --plain names a launch slower in every launch, short of a fifth, "
       "and does not call it worse")
def _(report):
    """150 ms planted in a browser's `Application.onCreate` made its 1.16 s
    cold start 158 ms slower, every launch after slower than every launch
    before, and the verdict said "No clear change … a change under 20% is
    not counted" over a window the table held at +140 to +182 ms (#1076).
    The eight runs here against the same eight 130 ms slower, 13%: the move
    holds past a twentieth of the launch, so it is named slower, with its
    range, and not worse. One build four against four holds nothing and
    stays no clear change. On `main` both read no clear change."""
    from . import compare as compare_mod
    from . import moves
    from .report import aggregate
    before = aggregate(_windowed_runs(report, _WINDOWS))
    slower = aggregate(_windowed_runs(report, _WINDOWS, plus=130.0, at=8))
    cmp = compare_mod.build(before, slower, before_path="a.json", after_path="b.json")
    v = moves.read(before, slower, cmp)["verdict"]
    assert (v["movement"], v["headline"]) == (moves.SLOWER, "Slower by 130 ms, under 20%"), v
    low, high = cmp["window"]["shift"]["low_ms"], cmp["window"]["shift"]["high_ms"]
    assert f"it lies between +{low:.0f} ms and +{high:.0f} ms" in v["text"], (v["text"], cmp["window"])
    assert "A move under 20% is not called a change" in v["text"], v["text"]
    assert moves.render(moves.read(before, slower, cmp)).startswith("SLOWER "), v
    one = aggregate(_windowed_runs(report, _WINDOWS[0::2]))
    alike = aggregate(_windowed_runs(report, _WINDOWS[1::2], at=4))
    same = compare_mod.build(one, alike, before_path="a.json", after_path="b.json")
    assert moves.read(one, alike, same)["verdict"]["movement"] == moves.NO_CHANGE, same["window"]


@check("merging repeats: a single trace stays itself")
def _(report):
    from .report import aggregate
    assert aggregate([report]) is report, "a needless wrapper on a single run"


@logic("the source walk stops at a worktree, and goes on into a submodule")
def _(report):
    """A checkout parked inside the project is not more of the project.

    Claude Code keeps its worktrees under `.claude/worktrees/`, and each one
    is a full copy of the tree. `domains` counted every module twice — `:app`
    and `:.claude:worktrees:feature-x:app`, the same code under two names —
    and `mark` found two manifests declaring the same launcher Activity and
    refused to pick without `--module`, on a project with exactly one app
    module.

    A submodule is the opposite case: its `.git` is a file too, but its
    sources are built into the app and belong in the map. The two are told
    apart by where that file points — `.git/worktrees/` against
    `.git/modules/` — and not by the presence of the file.
    """
    import shutil

    from . import domains
    from . import mark as mk

    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        _mark_repo(root)
        alone = len(domains.source_files(root))
        assert mk.plan(root, package="com.example.app").module == ":app"

        # where Claude Code puts them, and one somewhere else entirely: the
        # rule is what the .git file says, not the directory it sits in.
        for where, name in ((root / ".claude" / "worktrees" / "feature-x", "feature-x"),
                            (root / "wt" / "feature-y", "feature-y")):
            where.mkdir(parents=True)
            shutil.copytree(root / "app", where / "app")
            (where / ".git").write_text(
                f"gitdir: /repo/.git/worktrees/{name}\n", encoding="utf-8")

        assert len(domains.source_files(root)) == alone, \
            "a worktree's copies of the sources were counted as the project's"
        assert [str(m.path.relative_to(root)) for m in mk.manifests(root)] == \
            ["app/src/main/AndroidManifest.xml"], mk.manifests(root)
        pl = mk.plan(root, package="com.example.app")
        assert pl.module == ":app" and not pl.ambiguity, pl.ambiguity

        sub = root / "vendor" / "shared"
        sub.mkdir(parents=True)
        shutil.copytree(root / "core" / "ui", sub / "core" / "ui")
        (sub / ".git").write_text("gitdir: /repo/.git/modules/shared\n",
                                  encoding="utf-8")
        assert len(domains.source_files(root)) > alone, \
            "a submodule's sources are the project's own and must be walked"


# --- the .claude/ layer ----------------------------------------------------

@check(".claude/ layer: every part of the template is present",
       environment="the files the package installed here carries: the layer `init` installs "
                   "and every page `guide` prints, which an install that left out its "
                   "package-data lacks")
def _(report):
    import json as _json
    from .layer import CLAUDE_DIR, guide_topics
    required = [
        "skills/echolot/SKILL.md",
        "agents/perf-hunter.md",
        "commands/echolot-setup.md",
        "commands/echolot-hunt.md",
        "commands/echolot-reflect.md",
        "settings.json",
    ]
    for rel in required:
        assert (CLAUDE_DIR / rel).exists(), f"the template has no {rel}"
    # And every file `echolot guide` prints from, so the next topic or command
    # is covered without editing the list above.
    for topic, path in guide_topics().items():
        assert path.is_file(), f"`echolot guide {topic}` reads {path}, which is missing"
    # A broken settings.json quietly removes the permissions, and the agent
    # starts asking for confirmation on every call.
    _json.loads((CLAUDE_DIR / "settings.json").read_text(encoding="utf-8"))


@logic(".claude/ layer: doctor tells stale from customised from current, "
       "and init leaves a newer one alone")
def _(report):
    import argparse
    import contextlib
    import io
    import json as _json
    from .main import cmd_init
    from .layer import LAYER_MANIFEST, assess, audit, write_manifest
    with tempfile.TemporaryDirectory() as tmp:
        project = Path(tmp)
        assert audit(project) is None, "no layer yet must be None"
        with contextlib.redirect_stdout(io.StringIO()):
            cmd_init(argparse.Namespace(into=str(project), force=False, no_doctor=True))
        assert (project / ".claude" / LAYER_MANIFEST).exists(), "init writes the manifest"
        st = audit(project)
        assert st and st["manifest"], st
        assert {r["state"] for r in st["rows"]} == {"current"}, st["rows"]

        skill = project / ".claude" / "skills" / "echolot" / "SKILL.md"
        agent = project / ".claude" / "agents" / "perf-hunter.md"
        # the project edits one file: customised, not stale
        skill.write_text(skill.read_text(encoding="utf-8") + "\n# ours\n", encoding="utf-8")
        # the template moves on for another. Stale means: the file equals
        # what init wrote and the template no longer does — emulated by
        # changing the installed copy and recording that as what init wrote.
        from .layer import sha
        agent.write_text(agent.read_text(encoding="utf-8") + "\n# older\n", encoding="utf-8")
        write_manifest(project / ".claude", {"agents/perf-hunter.md": sha(agent)})
        # and one file goes missing
        (project / ".claude" / "commands" / "echolot-hunt.md").unlink()

        by = {r["file"]: r["state"] for r in audit(project)["rows"]}
        assert by["skills/echolot/SKILL.md"] == "customised", by
        assert by["agents/perf-hunter.md"] == "stale", by
        assert by["commands/echolot-hunt.md"] == "missing", by
        assert by["settings.json"] == "current", by

        # init without --force keeps both edited files, restores the missing one
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            cmd_init(argparse.Namespace(into=str(project), force=False, no_doctor=True))
        assert "≠ .claude/skills/echolot/SKILL.md (already there and customised" in out.getvalue(), out.getvalue()
        assert "+ .claude/commands/echolot-hunt.md" in out.getvalue(), out.getvalue()
        assert "# ours" in skill.read_text(encoding="utf-8")
        # --force overwrites and says which one had local edits
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            cmd_init(argparse.Namespace(into=str(project), force=True, no_doctor=True))
        assert "! .claude/skills/echolot/SKILL.md" in out.getvalue(), out.getvalue()
        assert {r["state"] for r in audit(project)["rows"]} == {"current"}

        # the door goes, the manifest stays: still a layer, with the skill
        # missing, and one init puts it back (#502)
        skill.unlink()
        st = audit(project)
        assert st is not None, "a manifest without SKILL.md read as no layer"
        by = {r["file"]: r["state"] for r in st["rows"]}
        assert by["skills/echolot/SKILL.md"] == "missing", by
        with contextlib.redirect_stdout(io.StringIO()):
            cmd_init(argparse.Namespace(into=str(project), force=False, no_doctor=True))
        assert {r["state"] for r in audit(project)["rows"]} == {"current"}

        # a newer echolot wrote it: a file it changed reads as stale against
        # this template, and an older `init` used to put this template's
        # copy back. The manifest's version is read first now, and neither
        # a file nor the manifest moves — `--all` included.
        agent.write_text(agent.read_text(encoding="utf-8") + "\n# newer\n", encoding="utf-8")
        write_manifest(project / ".claude", {"agents/perf-hunter.md": sha(agent)})
        manifest = project / ".claude" / LAYER_MANIFEST
        manifest.write_text(_json.dumps(dict(
            _json.loads(manifest.read_text(encoding="utf-8")), echolot="999.0")),
            encoding="utf-8")
        by = {r["file"]: r["state"] for r in audit(project)["rows"]}
        assert by["agents/perf-hunter.md"] == "stale", by
        assert assess(project)["verdict"] == "newer", assess(project)
        layer_before = {p: p.read_bytes() for p in (project / ".claude").rglob("*")
                        if p.is_file()}
        with contextlib.redirect_stdout(io.StringIO()), \
                contextlib.redirect_stderr(io.StringIO()):
            refused = cmd_init(argparse.Namespace(into=str(project), force=True,
                                                  no_doctor=True))
        assert refused == 1, f"init over a newer layer exited {refused}"
        assert {p: p.read_bytes() for p in (project / ".claude").rglob("*")
                if p.is_file()} == layer_before, "init wrote into a newer layer"

        # a layer installed before the manifest existed: differs, not stale
        (project / ".claude" / LAYER_MANIFEST).unlink()
        skill.write_text("edited", encoding="utf-8")
        st = audit(project)
        assert not st["manifest"]
        by = {r["file"]: r["state"] for r in st["rows"]}
        assert by["skills/echolot/SKILL.md"] == "differs", by


@logic("init: the traces and the machine-local config go into .gitignore")
def _(report):
    """Both have been documented as gitignored since the first commit.

    "`.echolot/` ← traces, reports, run log; in .gitignore", says the project
    layout, and `local.yml` beside it — "device serials, binary path; in
    .gitignore". Nothing ever put them there. A trace is several megabytes and
    a collect writes five, so the first `git add -A` after a run staged
    thirty-five megabytes of binary, and the person found out from git.

    Appended, never rewritten, and only what is missing: a .gitignore is the
    project's file, the same as settings.json. Written only at a git root —
    and anywhere else said, with the lines, rather than skipped in silence.

    Every `ensure` is called outside its assert: under `python -O` an assert
    is not evaluated, and the write it wraps would not happen.
    """
    from . import ignore as ig
    with tempfile.TemporaryDirectory() as tmp:
        project = Path(tmp)
        # not a checkout: nothing written, and the two lines said instead
        said = ig.ensure(project)
        assert not (project / ".gitignore").exists(), \
            "wrote a .gitignore outside a repository"
        assert said and "not written" in said \
            and all(p in said for p in ig.PATTERNS), (
                f"a .gitignore left unwritten went unsaid: {said!r}")

        (project / ".git").mkdir()
        (project / ".gitignore").write_text("build/\n*.iml\n", encoding="utf-8")
        said = ig.ensure(project)
        text = (project / ".gitignore").read_text(encoding="utf-8")
        assert said and "/.echolot/" in said and "/local.yml" in said, said
        assert text.startswith("build/\n*.iml\n"), text
        assert "/.echolot/" in text and "/local.yml" in text, text

        # twice is once: the second run has nothing to add
        said = ig.ensure(project)
        assert said is None, f"added the same lines again: {said!r}"
        assert (project / ".gitignore").read_text(encoding="utf-8") == text

    # the spellings a person may already have used, and the one that says no
    for line in (".echolot/", ".echolot", "/.echolot", "**/.echolot/"):
        assert ig.missing(line + "\n") == ["/local.yml"], line
    assert ig.missing("!local.yml\n") == ["/.echolot/"], \
        "a project that deliberately tracks local.yml is not overruled"
    assert ig.missing("# local.yml\n") == list(ig.PATTERNS), "a comment is not a rule"
    # a worktree's .git is a file, and a worktree is still a checkout
    with tempfile.TemporaryDirectory() as tmp:
        project = Path(tmp)
        (project / ".git").write_text("gitdir: /repo/.git/worktrees/x\n", encoding="utf-8")
        ig.ensure(project)
        assert (project / ".gitignore").exists(), \
            "a worktree has a history to keep traces out of"


@logic(".claude/ layer: settings.json is merged into, never written over")
def _(report):
    """The file is the project's, and `--force` was taking it.

    `.claude/settings.json` is Claude Code's own configuration: a project
    keeps its hooks and its enabled plugins there. The template contributes
    one permission, so the agent can call `echolot` without asking for
    confirmation every time. Copied like the rest of the layer, `init
    --force` handed the project back that one permission and took a wiki hook
    and two plugins with it. Recovered from git — which is not where a tool
    should leave the person who ran it.

    So the file is merged: our part goes in, everything else stays, and a
    file that will not parse is left alone rather than replaced.
    """
    import argparse
    import contextlib
    import io
    import json as _json
    from .layer import audit
    from .main import cmd_init

    theirs = {
        "hooks": {"SessionStart": [{"hooks": [{"type": "command",
                                               "command": "wiki.sh"}]}]},
        "enabledPlugins": {"kaiten@hub": True, "ktalk@hub": True},
        "permissions": {"allow": ["Bash(git status)"]},
    }

    def state_of(project):
        return {r["file"]: r["state"] for r in audit(project)["rows"]}

    with tempfile.TemporaryDirectory() as tmp:
        project = Path(tmp)
        (project / ".claude").mkdir()
        settings = project / ".claude" / "settings.json"
        settings.write_text(_json.dumps(theirs, indent=2), encoding="utf-8")

        def init(force=False):
            out = io.StringIO()
            with contextlib.redirect_stdout(out):
                cmd_init(argparse.Namespace(into=str(project), force=force,
                                            no_doctor=True))
            return out.getvalue()

        init()
        after = _json.loads(settings.read_text(encoding="utf-8"))
        # Their hook stays as it was, and echolot's go in beside it (#1064).
        from .hook import wiring
        assert after["hooks"] == {**theirs["hooks"], **wiring()}, after
        assert after["enabledPlugins"] == theirs["enabledPlugins"], after
        assert after["permissions"]["allow"] == ["Bash(git status)",
                                                 "Bash(echolot:*)"], after
        assert state_of(project)["settings.json"] == "current", state_of(project)

        # --force is about the copies of our files, not about theirs
        init(force=True)
        assert _json.loads(settings.read_text(encoding="utf-8")) == after, \
            "`init --force` overwrote the project's settings.json"

        # the permission is added once, not once per run
        init()
        assert _json.loads(settings.read_text(encoding="utf-8")) == after, after

        # taking it back out is a stale file, and plain `init` puts it back
        del after["permissions"]["allow"][1]
        settings.write_text(_json.dumps(after, indent=2), encoding="utf-8")
        assert state_of(project)["settings.json"] == "stale", state_of(project)
        init()
        assert "Bash(echolot:*)" in _json.loads(
            settings.read_text(encoding="utf-8"))["permissions"]["allow"]

        # a key set to null holds no configuration and is filled in
        settings.write_text('{"permissions": null, "model": "opus"}',
                            encoding="utf-8")
        init()
        filled = _json.loads(settings.read_text(encoding="utf-8"))
        assert filled["permissions"]["allow"] == ["Bash(echolot:*)"], filled
        assert filled["model"] == "opus", filled

        # and a file we cannot parse is reported, not replaced
        settings.write_text("{ hooks: 'not json' }", encoding="utf-8")
        assert state_of(project)["settings.json"] == "unreadable", state_of(project)
        said = init(force=True)
        assert settings.read_text(encoding="utf-8") == "{ hooks: 'not json' }", \
            "a settings.json that could not be read was written anyway"
        assert "not valid JSON" in said, said
        assert '"Bash(echolot:*)"' in said, said

        # — and `next` goes to the person who can fix it, not back to the
        # `init` that just could not. It was `stale`, `next: init`, for good.
        from .state import next_kind, project_state
        (project / "echolot.yml").write_text(
            "project:\n  process: app\nscenario:\n  name: checkout\n",
            encoding="utf-8")
        routed = next_kind(project_state(project))
        assert routed == "fix-settings", \
            f"an unreadable settings.json routes to {routed!r}"
        # The start page says the same above the step, which goes on as for
        # `hunt`: the file is the person's to fix, and nothing waits on it.
        from .ready import next_step
        note = next_step(project_state(project), {}, None)["note"]
        assert note.key == "ready.next.fix_settings" and "does not parse" in note, note


def _hook_answer(event):
    """What `echolot hook` prints for one event: the parsed JSON, or None."""
    import contextlib
    import io
    import json as _json
    import sys as _sys
    from .hook import main as hook_main
    out = io.StringIO()
    stdin = _sys.stdin
    try:
        _sys.stdin = io.StringIO(event if isinstance(event, str) else _json.dumps(event))
        with contextlib.redirect_stdout(out):
            code = hook_main([event["hook_event_name"]] if isinstance(event, dict) else [])
    finally:
        _sys.stdin = stdin
    assert code == 0, f"echolot hook exited {code}"
    text = out.getvalue().strip()
    return _json.loads(text) if text else None


def _denied(answer):
    """The reason a PreToolUse answer denies with, None when it lets the call through."""
    if answer is None:
        return None
    out = answer.get("hookSpecificOutput") or {}
    assert out.get("hookEventName") == "PreToolUse", answer
    return out.get("permissionDecisionReason") if out.get("permissionDecision") == "deny" \
        else None


@logic("hook: perf-hunter's edit outside instrumentation.allowed, or under build/, is "
       "refused with the allowed folders named; inside them, and for anyone else, it goes through")
def _(report):
    """`reflect` warned about edits outside `allowed` after the session, when
    the round they cost was spent (#1064). The hook refuses them as they are
    made, with the folders the hunter may write into in the reason it reads
    instead of the edit's result. Under `build/` and `generated/` is refused
    even inside `allowed`: the build writes those files over, and a marker
    there never reaches a trace. The same predicate as `reflect`'s and
    `mark`'s decides, so the three cannot disagree about a path.
    """
    with tempfile.TemporaryDirectory() as tmp:
        root = fixture.hook_project(Path(tmp))
        allowed = fixture.HOOK_ALLOWED
        inside = f"{allowed}/java/com/example/app/StoreRepository.kt"
        outside = str(root / "lib/src/main/java/Cache.kt")
        made = f"{allowed}/build/generated/Binding.kt"

        why = _denied(_hook_answer(fixture.hook_call(root, "Edit", file_path=outside)))
        assert why and why.startswith("echolot hook:"), why
        assert "lib/src/main/java/Cache.kt" in why and f"`{allowed}`" in why, why
        why = _denied(_hook_answer(fixture.hook_call(
            root, "Write", agent_type=f"echolot:{fixture.HOOK_HUNTER}", file_path=made)))
        assert why and "`build/`" in why and f"`{allowed}`" in why, \
            f"a plugin's perf-hunter writing under build/ went through: {why}"

        for path in (inside, str(root / inside), ".echolot/verdict.json", "notes/plan.md"):
            assert _denied(_hook_answer(fixture.hook_call(root, "Edit", file_path=path))) \
                is None, f"perf-hunter's edit of {path} was refused"
        for who in ("Explore", "general-purpose", None):
            assert _hook_answer(fixture.hook_call(root, "Edit", agent_type=who,
                                                  file_path=outside)) is None, \
                f"an edit by {who or 'the main conversation'} was held to the hunt's rules"


@logic("hook: report.json read with cat, jq or python, or a trace opened, is refused "
       "with the echolot command that answers the same; echolot's own calls go through")
def _(report):
    """perf-hunter.md says never to cat report.json or cut it up with jq or
    python, and never to open the trace; transcripts show both done anyway.
    The reason names the view that prints what the one-liner went for —
    `.window` is `echolot report --window --json` — so the round goes on
    through echolot instead of around it. A command that names report.json
    to echolot, or text in a heredoc written to a file, is no read.
    """
    with tempfile.TemporaryDirectory() as tmp:
        root = fixture.hook_project(Path(tmp))

        def why(command, who=fixture.HOOK_HUNTER):
            return _denied(_hook_answer(fixture.hook_call(root, "Bash", agent_type=who,
                                                          command=command)))

        jq = why("jq '.window.duration_ms' .echolot/out/report.json")
        assert jq and "never with jq" in jq and "`echolot report --window --json`" in jq, jq
        filed = why("python3 - <<'PY'\nimport json\n"
                    "print(json.load(open('.echolot/hunts/2/reports/003.json'))['markers'])\nPY")
        assert filed and "`echolot report .echolot/hunts/2/reports/003.json --markers" in filed, \
            filed
        assert "echolot report" in (why("cat .echolot/out/report.json | head -50") or ""), \
            "cat on report.json went through"
        tp = why("trace_processor_shell -q q.sql .echolot/traces/cold-1.perfetto-trace")
        assert tp and "does not open the trace" in tp and "`echolot names <trace>`" in tp, tp
        assert why("python3 -c 'from perfetto.trace_processor import TraceProcessor'"), \
            "python opening a trace went through"
        assert why("strings .echolot/traces/cold-1.perfetto-trace | grep AGENTTMP_"), \
            "a trace's bytes read went through"

        for fine in ("echolot report --markers",
                     "echolot compare .echolot/hunts/2/reports/001.json "
                     ".echolot/out/report.json",
                     "ls -la .echolot/out/report.json",
                     "cat > notes.md <<'EOF'\njq . report.json\nEOF",
                     "trace_processor_shell --version",
                     "./gradlew :app:installRelease"):
            assert why(fine) is None, f"perf-hunter's `{fine}` was refused"
        assert why("cat .echolot/out/report.json", who="Explore") is None, \
            "another agent's read of the report was refused"


@logic("hook: the hunter's stop is sent back once over a verdict the check refuses or "
       "markers left in the sources; the second stop goes through")
def _(report):
    """A SubagentStop hook can keep a subagent working with a reason it reads
    as its next instruction. The hunter is sent back when, with an
    investigation open, it wrote no verdict since it opened, when
    `echolot hunt --verdict` would refuse the one it wrote — the same check,
    the same problems — or when markers are still in the sources and the
    verdict does not say it left them. `stop_hook_active` is the second stop
    after a refusal, and it always goes through: a hunt cannot loop on it.
    """
    import contextlib
    import io
    import json as _json
    from . import hunt as hunt_mod
    with tempfile.TemporaryDirectory() as tmp:
        root = fixture.hook_project(Path(tmp))

        def stop(**fields):
            answer = _hook_answer(fixture.hook_event(root, "SubagentStop", **fields))
            if answer is None:
                return None
            assert answer.get("decision") == "block", answer
            return answer["reason"]

        assert stop() is None, "a stop with no investigation open was sent back"
        with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
            hunt_mod.open_new(root, "the launch got slower", "unknown")
        missing = stop()
        assert missing and "`.echolot/verdict.json` is not there" in missing, missing
        verdict = root / ".echolot" / "verdict.json"
        verdict.write_text(_json.dumps({"summary": "StoreRepository.fill", "causes": [
            {"title": "fill", "where": ["StoreRepository.kt:2"],
             "evidence": [{"report": 4, "location": "AGENTTMP_fill"}]}]}), encoding="utf-8")
        refused = stop()
        assert refused and "would refuse the verdict" in refused and "report 4" in refused, \
            refused
        assert stop(stop_hook_active=True) is None, "the second stop was sent back again"

        verdict.write_text(_json.dumps({"summary": "nothing measured stands out",
                                        "causes": [], "cleanup": "removed"}),
                           encoding="utf-8")
        assert stop() is None, "an accepted verdict over clean sources was sent back"
        src = root / fixture.HOOK_ALLOWED / "java/com/example/app/StoreRepository.kt"
        src.write_text('class StoreRepository {\n    fun fill() {\n'
                       '        android.os.Trace.beginSection("AGENTTMP_fill") // echolot:mark\n'
                       '    }\n}\n', encoding="utf-8")
        left = stop()
        assert left and "AGENTTMP_ marker(s) still in" in left and "`cleanup: removed`" in left \
            and "echolot mark --remove" in left, left
        verdict.write_text(_json.dumps({"summary": "nothing measured stands out",
                                        "causes": [], "cleanup": "left"}), encoding="utf-8")
        assert stop() is None, "markers the verdict says were left were sent back"
        assert stop(agent_type="Explore", agent_id="other") is None, \
            "another subagent's stop was held to the hunt"

        log = (root / ".echolot/log/hooks.jsonl").read_text(encoding="utf-8").splitlines()
        rules = [_json.loads(line)["rule"] for line in log]
        assert rules == ["verdict", "verdict", "cleanup_balance"], rules


@logic("hook: a subagent that runs `echolot guide loop` is held to the loop's rules until "
       "its stop goes through, by its session and its id")
def _(report):
    """The plugin carries no agents (Codex drops them), so its hunt hands the
    loop to a subagent with no name of its own, whose brief starts it on
    `echolot guide loop`. A hook keyed on the agent's type alone did nothing
    there. The hook notes that subagent in a file of its own under
    `.echolot/hook/`, named by the session and the agent — an agent id from
    another session is another subagent — and takes the file away when the
    subagent's stop goes through. No file, or one it cannot read, is no
    hunter: the call goes through.
    """
    from .hook import STATE
    with tempfile.TemporaryDirectory() as tmp:
        root = fixture.hook_project(Path(tmp))
        read = "cat .echolot/out/report.json"
        plain = fixture.hook_call(root, "Bash", agent_type="general-purpose", command=read)
        assert _hook_answer(plain) is None, "a subagent not on the loop was refused"
        guide = fixture.hook_call(root, "Bash", agent_type="general-purpose",
                                  command="echolot guide loop")
        assert _hook_answer(guide) is None, "`echolot guide loop` itself was refused"
        noted = root / STATE / f"{fixture.HOOK_SESSION}.{fixture.HOOK_AGENT}"
        assert noted.is_file(), sorted(p.name for p in (root / STATE).iterdir())
        assert _denied(_hook_answer(plain)), "the subagent on the loop read report.json by hand"
        for other in (dict(plain, agent_id="b52e"), dict(plain, session_id="another")):
            assert _hook_answer(other) is None, f"{other['session_id']}/{other['agent_id']} " \
                                                f"was taken for the hunter"
        main_thread = fixture.hook_call(root, "Bash", agent_type=None, command=read)
        assert _hook_answer(main_thread) is None, "the main conversation was held to the loop"

        stop = fixture.hook_event(root, "SubagentStop", agent_type="general-purpose")
        assert _hook_answer(stop) is None, "a stop with no investigation open was sent back"
        assert not noted.exists(), "the subagent's stop went through and it stayed on the loop"
        assert _hook_answer(plain) is None, "a subagent that stopped was still held"
        noted.mkdir(parents=True)          # in the file's place, nothing to read
        assert _hook_answer(plain) is None, "a state the hook cannot read held the subagent"


@logic("hook: the wired line leaves before Python for the main conversation, a project with "
       "no echolot.yml and a subagent no hunt holds, and hands a hunter's call to echolot")
def _(report):
    """The hook runs on every Edit, Write and Bash call of every session in
    the project, and with the plugin, of every project. A few words of sh
    read the event first and leave without starting Python — some 5 ms
    against some 110 — unless the call is a subagent's that may be the
    hunter's. They may let through more than the hunter's calls, never
    fewer: echolot decides those, and its answer is what Claude Code reads.
    """
    import json as _json
    import shutil
    import subprocess
    from .hook import COMMAND, STATE
    if shutil.which("sh") is None:
        raise Skipped("no sh here: Claude Code runs the wired line in sh or Git Bash")
    with tempfile.TemporaryDirectory() as tmp:
        root = fixture.hook_project(Path(tmp) / "app")
        bare = Path(tmp) / "elsewhere"
        bare.mkdir()
        bin_dir = Path(tmp) / "bin"
        bin_dir.mkdir()
        seen = Path(tmp) / "seen"
        stub = bin_dir / "echolot"
        stub.write_text(f"#!/bin/sh\ncat > '{seen}'\nexit 2\n", encoding="utf-8")
        stub.chmod(0o755)
        # Started once before the lines below, with no limit: the first
        # start of a file written a moment before is the system looking at
        # it, 3 to 4 s on a busy Mac where a second start is 10 ms, and their
        # limit is about the line (#1249).
        with contextlib.suppress(OSError):
            subprocess.run([str(stub)], input="", capture_output=True, text=True)

        def reaches(where, event, project_dir=None):
            seen.unlink(missing_ok=True)
            env = {k: v for k, v in os.environ.items() if k != "CLAUDE_PROJECT_DIR"}
            env["PATH"] = f"{bin_dir}{os.pathsep}{env.get('PATH', '')}"
            if project_dir:
                env["CLAUDE_PROJECT_DIR"] = str(project_dir)
            run = subprocess.run(["sh", "-c", COMMAND.format(event=event["hook_event_name"])],
                                 input=_json.dumps(event), capture_output=True, text=True,
                                 cwd=where, env=env, timeout=30)
            assert run.returncode == 0, ("the line did not exit 0", run.returncode, run.stderr)
            if not seen.exists():
                return False
            assert _json.loads(seen.read_text(encoding="utf-8")) == event, \
                "echolot was handed something other than the event"
            return True

        call = fixture.hook_call(root, "Bash", command="cat .echolot/out/report.json")
        assert reaches(root, call), "perf-hunter's call never reached echolot"
        assert reaches(root, dict(call, agent_type="echolot:perf-hunter"))
        assert reaches(root / fixture.HOOK_ALLOWED, call, project_dir=root), \
            "from a folder inside the project, the session's own folder was not read"
        assert reaches(root, fixture.hook_event(root, "SubagentStop"))
        assert reaches(root, fixture.hook_call(root, "Bash", agent_type="general-purpose",
                                               command="echolot guide loop"))
        assert not reaches(root, fixture.hook_call(root, "Bash", agent_type=None,
                                                   command="cat .echolot/out/report.json")), \
            "the main conversation's call started echolot"
        assert not reaches(bare, call), "a project with no echolot.yml started echolot"
        nobody = fixture.hook_call(root, "Edit", agent_type="general-purpose",
                                   file_path="lib/src/main/java/Cache.kt")
        assert not reaches(root, nobody), "a subagent no hunt holds started echolot"
        (root / STATE).mkdir(parents=True)
        (root / STATE / f"{fixture.HOOK_SESSION}.b52e").write_text("", encoding="utf-8")
        assert reaches(root, nobody), "with a subagent on the loop, its calls never reached echolot"


@logic("hook: input it cannot read, a project with no config and an unknown event let the "
       "step through, and the command never exits 2")
def _(report):
    """The hook runs on every Edit, Write and Bash call of every session in the
    project, and a broken one must not stop anything. It exits 0 and prints
    nothing on whatever it cannot read. Exit 2 from a PreToolUse hook is a
    refusal of the call, and argparse exits 2 on a word it does not know — so
    `main` hands `hook` its arguments before the parser is built, and the
    command `init` and the plugin wire ends in `; exit 0`, for an echolot
    from before this command.
    """
    import contextlib
    import io
    import sys as _sys
    from .hook import COMMAND, EVENTS, TIMEOUT, wiring
    from .main import main as cli
    with tempfile.TemporaryDirectory() as tmp:
        bare = Path(tmp)
        for event in ("not json", "[]", "", '{"hook_event_name": "Elsewhere"}',
                      fixture.hook_call(bare, "Edit", file_path=str(bare / "lib/A.kt"))):
            assert _hook_answer(event) is None, f"{event!r} was answered"
        stdin = _sys.stdin
        try:
            _sys.stdin = io.StringIO("{")
            with contextlib.redirect_stdout(io.StringIO()) as out, \
                    contextlib.redirect_stderr(io.StringIO()):
                code = cli(["hook", "NoSuchEvent", "--and", "more"])
        finally:
            _sys.stdin = stdin
        assert code == 0 and out.getvalue() == "", (code, out.getvalue())
    wired = wiring()
    assert set(wired) == set(EVENTS), wired
    for event, groups in wired.items():
        for group in groups:
            for handler in group["hooks"]:
                assert handler["command"] == COMMAND.format(event=event), handler
                assert handler["command"].endswith("; exit 0"), handler
                assert handler["timeout"] == TIMEOUT[event], handler
    # PowerShell, which runs hooks on Windows without Git Bash, cannot read
    # the sh of the line; there a PreToolUse hook that fails blocks the call
    # unless it says otherwise.
    assert all(h.get("onFailure") == "continue" for g in wired["PreToolUse"] for h in g["hooks"])


@logic(".claude/ layer: init wires echolot hook into settings.json beside the permission, "
       "a layer from before reads stale, and uninit takes the hooks out")
def _(report):
    """Claude Code ignores `hooks` in the frontmatter of an agent a plugin
    ships, so the hooks live in `.claude/settings.json` — merged in, the
    project's own hooks kept — and in the plugin's hooks file. A layer
    installed before them has the permission alone: the audit reads it as
    stale, so `next` asks for the `init` that puts them in.
    """
    import argparse
    import contextlib
    import io
    import json as _json
    from . import uninit as uninit_mod
    from .hook import wiring
    from .layer import CLAUDE_DIR, audit
    from .main import cmd_init

    template = _json.loads((CLAUDE_DIR / "settings.json").read_text(encoding="utf-8"))
    assert template["hooks"] == wiring(), template
    with tempfile.TemporaryDirectory() as tmp:
        project = Path(tmp)
        with contextlib.redirect_stdout(io.StringIO()):
            cmd_init(argparse.Namespace(into=str(project), force=False, no_doctor=True))
        settings = project / ".claude" / "settings.json"
        written = _json.loads(settings.read_text(encoding="utf-8"))
        assert written["hooks"] == wiring(), written
        before = {"permissions": {"allow": ["Bash(echolot:*)"]}}
        settings.write_text(_json.dumps(before, indent=2), encoding="utf-8")
        state = {r["file"]: r["state"] for r in audit(project)["rows"]}
        assert state["settings.json"] == "stale", state
        assert uninit_mod.unfold(template, written) is uninit_mod._GONE, \
            "taking echolot's part out of its own settings left something behind"
        theirs = {**written, "hooks": {**written["hooks"], "SessionStart": [
            {"hooks": [{"type": "command", "command": "wiki.sh"}]}]}}
        assert uninit_mod.unfold(template, theirs) == {"hooks": {"SessionStart": [
            {"hooks": [{"type": "command", "command": "wiki.sh"}]}]}}, \
            uninit_mod.unfold(template, theirs)


@logic("reflect: a step the hook refused is marked so, a signal whose every row was refused "
       "is no warning, and hook_refused lists every refusal")
def _(report):
    """The transcript still holds a call the hook refused — the agent tried
    it — and the call did not run. Read as before, `reflect` warned about a
    trace opened that was never opened. Each refusal is a line of the hook's
    log with the call's id; the row of that call says `refused`, a signal
    with nothing but refused rows is `info`, and `hook_refused` lists them
    all, the stops that have no call among them.
    """
    import json as _json
    from .hook import RULES
    from .recorder import HOOK_LOG
    from .reflect import facts as facts_mod
    from .reflect import signals as sig_mod
    from .reflect.model import Call, Session, SubAgent

    assert set(sig_mod._HOOK_RULES) == set(RULES), \
        "reflect does not name every rule the hook refuses by"

    with tempfile.TemporaryDirectory() as tmp:
        root = fixture.hook_project(Path(tmp))
        ts = "2026-11-29T10:00:00.000Z"
        s = Session(id=fixture.HOOK_SESSION, agent="claude-code", cwd=str(root))
        s.subagents = [SubAgent(id=fixture.HOOK_AGENT, type=fixture.HOOK_HUNTER)]
        tried = Call(id="toolu_01HOOK0001", ts=ts, tool="Bash", input={},
                     agent=fixture.HOOK_AGENT,
                     command="trace_processor_shell .echolot/traces/cold-1.perfetto-trace")
        ran = Call(id="toolu_01HOOK0002", ts=ts, tool="Bash", input={}, agent=fixture.HOOK_AGENT,
                   command="strings .echolot/traces/cold-1.perfetto-trace")
        log = root / HOOK_LOG
        log.parent.mkdir(parents=True)
        lines = [{"ts": "2026-11-29T10:00:01+00:00", "event": "PreToolUse",
                  "rule": "trace_opened_directly", "session": fixture.HOOK_SESSION,
                  "agent_type": fixture.HOOK_HUNTER, "tool_use_id": tried.id,
                  "what": tried.command},
                 {"ts": "2026-11-29T10:05:00+00:00", "event": "SubagentStop",
                  "rule": "verdict", "session": fixture.HOOK_SESSION,
                  "agent_type": fixture.HOOK_HUNTER, "what": ".echolot/verdict.json"},
                 {"ts": "2026-11-29T10:06:00+00:00", "event": "PreToolUse",
                  "rule": "report_sliced_by_hand", "session": "another-session",
                  "tool_use_id": "toolu_elsewhere", "what": "cat report.json"}]
        # The plugin's hook and the layer's both logged the first: one step.
        log.write_text("\n".join(_json.dumps(x) for x in [lines[0], *lines]) + "\n",
                       encoding="utf-8")

        s.calls = [tried]
        f = facts_mod.gather(s, None, [], root)
        assert [r["rule"] for r in f.refused] == ["trace_opened_directly", "verdict"], f.refused
        sig = sig_mod.trace_opened_directly(s, f, None)
        assert sig.severity == "info" and sig.rows[0].get("refused") == "by echolot hook", sig
        assert all("id" not in r for r in sig.rows), sig.rows

        s.calls = [tried, ran]
        f = facts_mod.gather(s, None, [], root)
        sig = sig_mod.trace_opened_directly(s, f, None)
        assert sig.severity == "warn", "a trace read the hook let through was no warning"
        assert [r.get("refused") for r in sig.rows] == ["by echolot hook", None], sig.rows
        assert "1 of the 2" in sig.why, sig.why

        listed = sig_mod.hook_refused(s, f, None)
        assert listed and listed.severity == "info" and len(listed.rows) == 2, listed
        assert [r["refused"] for r in listed.rows] == [
            "the trace opened directly", "a verdict the check refuses, or none"], listed.rows
        s.id, s.subagents = "nobody", []
        s.calls = []
        assert sig_mod.hook_refused(s, facts_mod.gather(s, None, [], root), None) is None


@logic("status: the next step follows the project's state, first visit to return")
def _(report):
    import argparse
    import contextlib
    import io
    from .main import cmd_init
    from .state import NEXT_KINDS, next_step, project_state
    from .state import next_kind as decide
    produced: set[str] = set()

    def next_kind(st):
        kind = decide(st)
        produced.add(kind)
        return kind

    with tempfile.TemporaryDirectory() as tmp:
        project = Path(tmp)
        # nothing here yet: install the layer
        st = project_state(project)
        assert next_kind(st) == "init" and next_step(st).startswith("echolot init"), next_step(st)
        with contextlib.redirect_stdout(io.StringIO()):
            cmd_init(argparse.Namespace(into=str(project), force=False, no_doctor=True))
        # layer, no config: build the config — /echolot does that
        st = project_state(project)
        assert next_kind(st) == "setup" and "/echolot" in next_step(st), next_step(st)
        # the same layer as a newer echolot left it: nothing this one runs
        # helps, so upgrading comes before everything else
        import json as _json
        from .layer import LAYER_MANIFEST
        manifest = project / ".claude" / LAYER_MANIFEST
        kept = manifest.read_text(encoding="utf-8")
        manifest.write_text(_json.dumps(dict(_json.loads(kept), echolot="999.0")),
                            encoding="utf-8")
        st = project_state(project)
        assert next_kind(st) == "upgrade" and "pipx upgrade echolot" in next_step(st), \
            next_step(st)
        manifest.write_text(kept, encoding="utf-8")
        (project / "echolot.yml").write_text(
            "project:\n  process: app\nscenario:\n  name: checkout\n", encoding="utf-8")
        # config, no traces: hunt (it collects), or collect by hand
        st = project_state(project)
        assert st["config"]["scenario"] == "checkout" and st["config"]["thresholds"] == "built-in defaults", st["config"]
        assert next_kind(st) == "hunt" and "collect" in next_step(st), next_step(st)
        # another scenario's traces only: this one still has to be recorded
        (project / ".echolot" / "traces").mkdir(parents=True)
        (project / ".echolot" / "traces" / "scroll_iter000.perfetto-trace").write_bytes(b"x")
        st = project_state(project)
        assert st["traces"]["count"] == 1 and "collect" in next_step(st), next_step(st)
        # traces present: hunt or analyze, over this scenario's repeats alone
        (project / ".echolot" / "traces" / "checkout_iter000.perfetto-trace").write_bytes(b"x")
        st = project_state(project)
        assert st["traces"]["scenario"] == 1 and \
            "analyze .echolot/traces/checkout_iter000.perfetto-trace -c" in next_step(st), next_step(st)
        # named, not globbed: Codex keeps a line with a glob in its sandbox
        assert "*" not in next_step(st), next_step(st)
        # a dangling symlink among them is left out, not a traceback
        (project / ".echolot" / "traces" / "checkout_iter001.perfetto-trace").symlink_to(
            project / "nowhere.perfetto-trace")
        st = project_state(project)
        assert st["traces"]["scenario"] == 1, st["traces"]
        # a config that does not load is said, not swallowed
        (project / "echolot.yml").write_text("project: [\n", encoding="utf-8")
        st = project_state(project)
        assert st["config"] and st["config"].get("error"), st["config"]
        assert next_kind(st) == "fix-config" and next_step(st).startswith("fix echolot.yml"), next_step(st)
        # an open investigation nobody has touched for a while, with history
        # on disk: the human is asked rather than attached to it silently
        from . import hunt as hunt_mod
        (project / "echolot.yml").write_text(
            "project:\n  process: app\nscenario:\n  name: checkout\n", encoding="utf-8")
        hunt_mod.open_new(project, "checkout got slower", scenario="checkout")
        st = project_state(project)
        assert next_kind(st) == "hunt", "just opened — the same sitting, do not ask"
        aged = hunt_mod.load(project)
        aged["touched_at"] = "2020-01-01T00:00:00+00:00"
        hunt_mod.save(project, aged)
        st = project_state(project)
        assert next_kind(st) == "resume-or-new", next_kind(st)
        assert "carry on" in next_step(st), next_step(st)
        # and the loop is never asked: its own work keeps the hunt current
        hunt_mod.touch(project, analyze=True)
        assert next_kind(project_state(project)) == "hunt", \
            "the loop must never be interrupted by the choice"
    # Every kind the skill switches on is one the decision produces, and the
    # decision produces nothing the skill has no branch for. The three steps
    # the flow above does not reach are reached from a state built for each.
    base = {"layer_verdict": "current", "last_doctor": None,
            "config": {"scenario": "checkout"}, "hunt": None}
    for st in (dict(base, last_doctor={"facts": {"failed": ["a check"]}}),
               dict(base, layer_verdict="differs"),
               dict(base, layer_verdict="unreadable")):
        next_kind(st)
    assert produced == set(NEXT_KINDS), (
        f"next_kind produced {sorted(produced)}; the skill switches on "
        f"{sorted(NEXT_KINDS)}")


@logic("init: `--all` is the flag, and `--force` still means the same")
def _(report):
    """A flag named for what it does, not for insistence.

    An agent's harness that screens shell commands for harm refused
    `echolot init --force` twice on a real project, and the person had to
    type it themselves. The flag brings every file of the layer up to date,
    the edited ones included — echolot's own copies, under the project's git
    — and nothing outside `.claude/` is touched either way. `--all` says
    that; `--force` stays for whoever has it in a script, and every message
    that points at the flag names the new one.
    """
    from .main import build_parser
    from .state import next_step
    parser = build_parser()
    assert parser.parse_args(["init", "--all"]).force is True
    assert parser.parse_args(["init", "--force"]).force is True
    assert parser.parse_args(["init"]).force is False
    import argparse as _argparse
    sub = next(a for a in parser._actions if isinstance(a, _argparse._SubParsersAction))
    help_text = sub.choices["init"].format_help()
    assert "--all" in help_text and "--force" not in help_text, help_text
    # A config that loads, so the route reaches the layer's own question: it
    # is asked right before a hunt, after everything that does not need it.
    line = next_step({"layer_verdict": "differs", "layer_line": "",
                      "config": {"scenario": "coldStart"},
                      "traces": {"count": 0}, "report": None, "hunt": None,
                      "collect": None})
    assert "--all" in line and "--force" not in line, line


@logic("guide: printed knowledge covers every `next` the tool can produce")
def _(report):
    """The guide is what an agent outside Claude Code has to work from.

    `.claude/` is a Claude Code mechanism; in Cursor or Codex it is an
    invisible directory, and the reported symptom was a tool that "sometimes
    follows the instructions" — the model found SKILL.md by chance or it did
    not. `echolot guide` replaces chance with a command, which only works if
    the guide actually answers every state the tool can report.
    """
    from .state import NEXT_KINDS
    from .layer import GUIDE_DIR, guide_topics

    overview = (GUIDE_DIR / "overview.md").read_text(encoding="utf-8")
    missing = [k for k in NEXT_KINDS if f"`{k}`" not in overview]
    assert not missing, f"`next` words with no branch in the guide: {missing}"
    topics = guide_topics()
    for topic in ("setup", "hunt", "loop"):
        assert topics.get(topic) and topics[topic].exists(), \
            f"guide {topic} is missing"
        assert f"guide {topic}" in overview, \
            f"the overview never sends anyone to `guide {topic}`"
    # The rule the whole design rests on, in the words an agent will act on.
    assert "Never open the trace yourself" in overview


@logic("guide: a client pointer sends the agent to the guide, not to a copy")
def _(report):
    """Stubs must stay stubs.

    One knowledge file per client is how four copies drift apart. Each pointer
    is a few lines naming the command; the text lives in the package, so it
    cannot go stale inside somebody's repository the way a committed copy
    does. A pointer that grew into a copy would bring the drift back.
    """
    from . import hosts as hosts_mod

    for host in hosts_mod.HOSTS:
        # Codex's rule is a file of its own, not a pointer to the guide.
        if host.key == "claude" or not host.pointer:
            continue
        text = host.render()
        assert "echolot guide" in text, f"{host.key} never names the guide"
        assert hosts_mod.MARKER in text, f"{host.key} carries no marker to find it by"
        assert hosts_mod.END_MARKER in text, \
            f"{host.key} has no end marker, so nothing can say where it stops"
        assert len(text.splitlines()) < 40, \
            f"{host.key} is turning into a copy of the guide ({len(text.splitlines())} lines)"

    # A file the project wrote itself is never rewritten.
    with tempfile.TemporaryDirectory() as d:
        project = Path(d)
        own = project / "AGENTS.md"
        own.write_text("# our own rules\n", encoding="utf-8")
        what, _ = hosts_mod.write_stub(project, hosts_mod.BY_KEY["agents"])
        assert what == "exists-without-ours", what
        assert own.read_text(encoding="utf-8") == "# our own rules\n", \
            "a project's own AGENTS.md was edited"


@logic("guide: `guide report` is a page of 8 KB at most, and every part it "
       "leaves out is a topic it names")
def _(report):
    """The report reference was one file, 77 KB, and `guide report` printed
    it whole: an agent that wanted one field paid for all of them (#493).
    The page is how to read a report; the schema, the window, the device, the
    markers, the checks, the columns, the detectors and `compare` are a topic
    each, and a topic the page does not name is text nobody is sent to (#854).
    """
    from .layer import GUIDE_REPORT_LIMIT, REPORT_TOPIC_PREFIX, guide_text, guide_topics

    topics = guide_topics()
    page = guide_text(topics["report"])
    size = len(page.encode("utf-8"))
    assert size <= GUIDE_REPORT_LIMIT, \
        f"`echolot guide report` prints {size} bytes, over {GUIDE_REPORT_LIMIT}"
    parts = sorted(t for t in topics if t.startswith(REPORT_TOPIC_PREFIX))
    assert parts, "the report reference has no topics of its own"
    unnamed = [t for t in parts if f"`echolot guide {t}`" not in page]
    assert not unnamed, f"`guide report` never sends anyone to {unnamed}"
    for t in parts:
        assert guide_text(topics[t]).startswith("# "), f"`guide {t}` prints no title"


@logic("explain: a detector says how to read its rows, from the report "
       "reference's page on the detectors")
def _(report):
    """What the header has no room for — `frame_jank`'s Buffer Stuffing is
    latency, `io_wait` has nothing to profile — was in the 77 KB reference
    alone. `explain <id>` prints that detector's notes after its columns, so
    one detector is one screen (#854). A heading that is no detector's is
    notes nobody reads; a detector the table leaves out is one the page
    does not list.
    """
    from . import explain as explain_mod
    from .analyze import DETECTOR_DIR
    from .layer import REFERENCES_DIR
    from .tp import load_detectors

    detectors = load_detectors(DETECTOR_DIR)
    ids = [d.id for d in detectors]
    explain_mod._all_notes.cache_clear()
    notes = explain_mod._all_notes()
    stray = sorted(set(notes) - set(ids))
    assert not stray, f"{explain_mod.NOTES}: notes under no detector's id: {stray}"
    assert "frame_jank" in notes and "io_wait" in notes, sorted(notes)
    page = (REFERENCES_DIR / explain_mod.NOTES).read_text(encoding="utf-8")
    listed = re.findall(r"^\| `([a-z0-9_]+)` \|", page, re.M)
    assert sorted(listed) == sorted(ids), \
        f"the table lists {sorted(set(ids) - set(listed))} short, {sorted(set(listed) - set(ids))} over"
    entries = explain_mod.entries(detectors, None)
    for e in entries:
        text = explain_mod.one(e, None, None)
        said = notes.get(e["id"])
        if said is None:
            assert "Reading its rows" not in text, f"{e['id']}: notes from nowhere"
            continue
        first = " ".join(said.split("\n\n")[0].split())
        assert first in text, f"`explain {e['id']}` leaves out its notes"


# The pointer 0.4.0 wrote, as it wrote it: the only release whose section had
# no end marker. Kept as text rather than built from today's, so that the
# migration below is checked against a file a real install left behind.
_POINTER_040 = """<!-- echolot -->
## Performance work: echolot

This project uses [echolot](https://github.com/grishan0v/echolot) to find where
Android startup time goes, from a Perfetto trace down to a place in the code.

**Never open a `.perfetto-trace` yourself** — it is tens of megabytes and
hundreds of thousands of slices. The tool turns it into about twenty rows.

```bash
echolot          # where this project stands, and what to do next
echolot guide    # how to work with it — read this before performance work
```

`echolot guide` is printed by the installed package, so it always matches the
version in use. `echolot guide hunt` is the loop; `echolot guide setup` builds
the config.
"""
# The four files 0.4.0 put it in. Cursor's rule carries frontmatter first.
_STUBS_040 = {
    "agents": _POINTER_040,
    "gemini": _POINTER_040,
    "copilot": _POINTER_040,
    "cursor": ("---\n"
               "description: echolot — Android performance, trace to code\n"
               "alwaysApply: true\n"
               "---\n\n" + _POINTER_040),
}


@logic("init: run again, the pointer is updated and the project's own text is not")
@_writes_cursor
def _(report):
    """The file these stubs go in belongs to the project, not to echolot.

    `AGENTS.md` is where a team keeps its instructions for its own agents, and
    `init` is meant to be run again — it says so, and it is the one command a
    person has to know. So the ordinary sequence is: install, write your own
    rules underneath, install again.

    That sequence used to delete the rules. The guard asked only whether our
    marker was in the file; when it was, and the content differed, the whole
    file was rewritten and reported as `updated`. Nothing said what had gone.
    """
    from . import hosts as hosts_mod

    agents = hosts_mod.BY_KEY["agents"]
    theirs = "\n## Our build rules\n\nRun ./gradlew spotlessApply first.\n"

    # Every write_stub call below is made outside its assert: under `python
    # -O` an assert is not evaluated, and the write it wraps would not happen.
    with tempfile.TemporaryDirectory() as d:
        project = Path(d)
        what, _ = hosts_mod.write_stub(project, agents)
        assert what == "written", what
        own = project / "AGENTS.md"

        # Nothing to do the second time round.
        what, _ = hosts_mod.write_stub(project, agents)
        assert what == "current", \
            f"a freshly written stub reads as out of date ({what!r})"

        own.write_text(own.read_text(encoding="utf-8") + theirs, encoding="utf-8")
        what, _ = hosts_mod.write_stub(project, agents)
        after = own.read_text(encoding="utf-8")
        assert theirs in after, (
            f"`init` deleted the project's own section from AGENTS.md "
            f"(reported {what!r})")
        assert hosts_mod.MARKER in after and hosts_mod.END_MARKER in after, \
            "the pointer went missing while the project's text was kept"

        # And a stale section really is brought up to date, in place.
        stale = after.replace("echolot guide", "echolot gide")
        own.write_text(stale, encoding="utf-8")
        what, _ = hosts_mod.write_stub(project, agents)
        assert what == "updated", what
        fixed = own.read_text(encoding="utf-8")
        assert "echolot gide" not in fixed, "a stale pointer was left stale"
        assert theirs in fixed, "updating the pointer took the project's text"

    # A file from before the section had an end, plus something written after
    # it: where ours stops cannot be known, so nothing is written at all.
    with tempfile.TemporaryDirectory() as d:
        project = Path(d)
        own = project / "AGENTS.md"
        legacy = _STUBS_040["agents"] + theirs
        own.write_text(legacy, encoding="utf-8")
        what, _ = hosts_mod.write_stub(project, agents)
        assert what == "ours-without-an-end", what
        assert own.read_text(encoding="utf-8") == legacy, \
            "a file with no end marker was rewritten on a guess"

    # The same file untouched is exactly what 0.4.0 wrote, so it is ours alone
    # and this run gives it the end marker it lacks — in each of the four
    # files that release wrote it to.
    for key, stub in _STUBS_040.items():
        host = hosts_mod.BY_KEY[key]
        with tempfile.TemporaryDirectory() as d:
            project = Path(d)
            own = project / host.path
            own.parent.mkdir(parents=True, exist_ok=True)
            own.write_text(stub, encoding="utf-8")
            what, _ = hosts_mod.write_stub(project, host)
            assert what == "updated", (key, what)
            assert hosts_mod.END_MARKER in own.read_text(encoding="utf-8"), (
                f"{host.path} from 0.4.0 was not migrated to the marked form")


@logic("init: the picker can never hang an agent or the self-check")
def _(report):
    """The one way this feature could be worse than not having it.

    `echolot init` is run by agents, and by this very self-check many times
    over. A prompt that appears there is a hang, not a question. Two gates
    have to hold: only the CLI parser turns prompting on, so a direct call
    with a bare Namespace is silent whatever the terminal is doing; and even
    with the flag there must be a terminal on both ends.
    """
    import argparse
    import contextlib
    import io
    import sys

    from . import hosts as hosts_mod
    from .main import build_parser, cmd_init

    class Tty:
        def isatty(self): return True
        def write(self, *a): pass
        def flush(self): pass

    class NotTty(Tty):
        def isatty(self): return False

    # The first gate: only the CLI parser turns prompting on. A bare Namespace
    # — what the self-check itself passes — must not reach the picker even on
    # a terminal that would answer, so both are faked to say yes.
    assert build_parser().parse_args(["init"]).interactive is True, \
        "the CLI no longer turns the picker on"

    def no_picker(*a, **k):
        raise AssertionError("a bare call reached the picker — the self-check would hang")

    real_interactive, real_pick = hosts_mod.interactive, hosts_mod.pick
    hosts_mod.interactive, hosts_mod.pick = (lambda stream: True), no_picker
    try:
        with tempfile.TemporaryDirectory() as d:
            project = Path(d)
            with recorder.isolated(), contextlib.redirect_stdout(io.StringIO()):
                cmd_init(argparse.Namespace(into=str(project), force=False,
                                            no_doctor=True))
            # And it really does install, silently, when called the bare way.
            assert (project / ".claude").is_dir(), "the bare call installed nothing"
    finally:
        hosts_mod.interactive, hosts_mod.pick = real_interactive, real_pick

    # The second gate: a terminal on both ends, and no CI. stdin is faked as
    # well, since an agent, CI or a pipe gives a stdin that is no terminal and
    # would answer "no" for every case below whatever the variables said.
    names = ("CI", "ECHOLOT_NO_INPUT")
    saved = {name: os.environ.get(name) for name in names}
    real_stdin = sys.stdin
    try:
        for name in names:
            os.environ.pop(name, None)
        sys.stdin = Tty()
        assert hosts_mod.interactive(Tty()), \
            "a terminal on both ends and no CI should be asked — the checks below would mean nothing"
        os.environ["CI"] = "1"
        assert not hosts_mod.interactive(Tty()), "CI is not a place to ask questions"
        os.environ.pop("CI")
        os.environ["ECHOLOT_NO_INPUT"] = "1"
        assert not hosts_mod.interactive(Tty()), "ECHOLOT_NO_INPUT was ignored"
        os.environ.pop("ECHOLOT_NO_INPUT")
        assert not hosts_mod.interactive(NotTty()), "asked without a terminal"
    finally:
        sys.stdin = real_stdin
        for name, value in saved.items():
            if value is None:
                os.environ.pop(name, None)
            else:
                os.environ[name] = value


@logic("init: declining Claude Code is remembered, not asked again forever")
@_writes_cursor
def _(report):
    """Opting out must not become a loop.

    `.claude/` absent normally means "run init". On a project that chose
    Cursor only, that same absence would have `next` demand `echolot init`
    every time — on a project that had just declined it.

    And the choice has to be read back, not only written. `init` without
    `--for` detected afresh every run, detection always names Claude Code,
    and so the next plain `init` installed `.claude/` and wrote the opt-out
    over.
    """
    import argparse
    import contextlib
    import io

    from . import hosts as hosts_mod
    from .main import cmd_init
    from .state import next_kind, project_state

    with tempfile.TemporaryDirectory() as d:
        project = Path(d)
        (project / "echolot.yml").write_text(
            "project:\n  process: com.example.app\n", encoding="utf-8")
        with recorder.isolated(), contextlib.redirect_stdout(io.StringIO()):
            cmd_init(argparse.Namespace(into=str(project), force=False,
                                        no_doctor=True, for_hosts="cursor"))
        assert not (project / ".claude").exists(), \
            "the layer went in despite not being chosen"
        assert (project / ".cursor" / "rules" / "echolot.mdc").exists()
        assert hosts_mod.load_choice(project) == ["cursor"], \
            hosts_mod.load_choice(project)

        st = project_state(project, "echolot.yml")
        assert st["layer_verdict"] == "opted-out", st["layer_verdict"]
        assert next_kind(st) != "init", "a project that declined is still asked to init"

        # A plain `init` later — the one command a person has to know.
        with recorder.isolated(), contextlib.redirect_stdout(io.StringIO()):
            cmd_init(argparse.Namespace(into=str(project), force=False,
                                        no_doctor=True))
        assert not (project / ".claude").exists(), \
            "a plain `init` installed the layer this project had declined"
        assert hosts_mod.load_choice(project) == ["cursor"], \
            f"a plain `init` wrote the choice over: {hosts_mod.load_choice(project)}"


def _tree(project: Path) -> dict[str, bytes | None]:
    """Every file under a project with its bytes, and every folder as None."""
    return {p.relative_to(project).as_posix(): (None if p.is_dir() else p.read_bytes())
            for p in sorted(project.rglob("*"))}


def _uninit(project: Path, **flags) -> tuple[int, str]:
    """`uninit` on a project as the parser would call it, and what it printed."""
    import argparse
    import io
    from .main import cmd_uninit
    args = argparse.Namespace(into=str(project), yes=False, dry_run=False, force=False,
                              data=False, interactive=False)
    for key, value in flags.items():
        setattr(args, key, value)
    out = io.StringIO()
    with recorder.isolated(), contextlib.redirect_stdout(out), \
            contextlib.redirect_stderr(out):
        code = cmd_uninit(args)
    return code, out.getvalue()


@logic("uninit: init then uninit leaves a project as it was, and keeps a file "
       "edited there until --all")
def _(report):
    """`init` writes into a project in a dozen places, and `uninit` is the
    one command that takes all of them out again (#562).

    The project here has its own `.gitignore`, its own `settings.json` and
    its own `AGENTS.md`, and every agent is chosen, so `init` writes into
    every place it can. The claim is the whole tree: after `uninit`, every
    file holds the bytes it held before `init`, and nothing `init` made is
    left, `.echolot/` included. A file of the layer edited in between is
    named and kept, with the manifest that describes it, and `--all` takes
    it; and without a yes, nothing moves.
    """
    import argparse
    import io
    import json as _json
    from .main import cmd_init
    with tempfile.TemporaryDirectory() as tmp:
        project = Path(tmp)
        (project / ".git").mkdir()
        (project / ".gitignore").write_text("build/\n", encoding="utf-8")
        (project / "AGENTS.md").write_text("# The team's rules\n", encoding="utf-8")
        (project / ".claude").mkdir()
        # In the layout `init` writes a merged file in: without git there
        # is no committed copy for `uninit` to put back.
        (project / ".claude" / "settings.json").write_text(_json.dumps(
            {"hooks": {"Stop": []}}, indent=2) + "\n", encoding="utf-8")
        before = _tree(project)
        with _cursor_may_refuse(), recorder.isolated(), \
                contextlib.redirect_stdout(io.StringIO()):
            cmd_init(argparse.Namespace(
                into=str(project), force=False, no_doctor=True,
                for_hosts="claude,agents,codex,gemini,cursor,copilot"))
        installed = _tree(project)
        assert installed != before, "init wrote nothing"

        code, said = _uninit(project)
        assert code == 1 and "--yes" in said, f"exit {code} without a yes:\n{said}"
        assert _tree(project) == installed, "uninit removed something without a yes"
        code, said = _uninit(project, dry_run=True)
        assert code == 0 and _tree(project) == installed, said

        skill = project / ".claude" / "skills" / "echolot" / "SKILL.md"
        skill.write_text(skill.read_text(encoding="utf-8") + "\n# ours\n", encoding="utf-8")
        code, said = _uninit(project, yes=True)
        assert code == 0, said
        assert skill.is_file() and "≠ .claude/skills/echolot/SKILL.md" in said, \
            f"an edited file went, or went unsaid:\n{said}"
        assert (project / ".claude" / "echolot-layer.json").is_file(), \
            "the manifest went while a file it describes stayed"
        assert not (project / ".claude" / "agents").exists(), said

        code, said = _uninit(project, yes=True, force=True)
        assert code == 0, said
        after = _tree(project)
        assert after == before, (
            "init then uninit --all left the project otherwise than it was: "
            f"added {sorted(set(after) - set(before))}, "
            f"gone {sorted(set(before) - set(after))}, "
            f"changed {sorted(k for k in before if k in after and before[k] != after[k])}")


@logic("uninit: the record of the work and the config stay unless --data, and a "
       "section between the project's lines leaves them as they were")
def _(report):
    """What `uninit` keeps unless asked, and how it takes a section out (#562).

    Traces and reports are the person's, so `.echolot/` stays with them, and
    so does the `.gitignore` line that keeps them from git: taking it away
    beside a folder of traces is how they reach a commit. The saved choice of
    agents goes, since `init` wrote it. `--data` takes the rest. And a
    section a person pasted between their own lines comes out with the lines
    around it as they were before the paste, line endings included.
    """
    from . import hosts as hosts_mod
    with tempfile.TemporaryDirectory() as tmp:
        project = Path(tmp)
        (project / ".git").mkdir()
        (project / ".echolot" / "traces").mkdir(parents=True)
        (project / ".echolot" / "traces" / "cold-1.perfetto-trace").write_bytes(b"x")
        (project / ".echolot" / "hosts.json").write_text('{"hosts": ["agents"]}\n',
                                                          encoding="utf-8")
        (project / "echolot.yml").write_text("project:\n  process: a.b\n",
                                             encoding="utf-8")
        from . import ignore as ig
        ig.ensure(project)
        ours = hosts_mod.section(hosts_mod.BY_KEY["agents"].render())
        team = "# Rules\r\n\r\nOne.\r\n\r\nTwo.\r\n"
        (project / "AGENTS.md").write_bytes(
            ("# Rules\r\n\r\nOne.\r\n\r\n" + ours.replace("\n", "\r\n")
             + "\r\n\r\nTwo.\r\n").encode("utf-8"))

        code, said = _uninit(project, yes=True)
        assert code == 0, said
        assert (project / "AGENTS.md").read_bytes() == team.encode("utf-8"), \
            repr((project / "AGENTS.md").read_bytes())
        assert (project / ".echolot" / "traces" / "cold-1.perfetto-trace").is_file()
        assert not (project / ".echolot" / "hosts.json").exists(), \
            "the choice init saved stayed"
        assert (project / "echolot.yml").is_file(), "the config went without --data"
        assert "/.echolot/" in (project / ".gitignore").read_text(encoding="utf-8"), \
            "the line that keeps the traces from git went while they stayed"

        code, said = _uninit(project, yes=True, data=True)
        assert code == 0, said
        left = sorted(_tree(project))
        assert left == [".git", "AGENTS.md"], left


@logic("CLI: every verb is grouped by audience and shown in --help")
def _(report):
    """The header of `--help` is generated, so nothing can quietly fall out.

    Three audiences share this CLI. While the split lived in prose, `--help`
    showed a flat list of equals and argparse printed a second copy below it.
    Both the grouping and the reading order now come from the registration —
    and a verb added without a place in either would silently vanish from the
    only list a person reads.
    """
    from .main import ORDER, build_parser

    parser = build_parser()
    verbs = set()
    for action in parser._actions:
        if hasattr(action, "choices") and action.choices:
            verbs = set(action.choices)
            break
    assert verbs, "no subcommands are registered"
    assert verbs <= set(ORDER), f"no place in the reading order: {sorted(verbs - set(ORDER))}"

    help_text = parser.format_help()
    missing = [v for v in verbs if f"  {v} " not in help_text
               and f"  {v}\n" not in help_text]
    assert not missing, f"registered but absent from --help: {sorted(missing)}"
    # The second, ungrouped copy argparse prints when a subparser carries
    # help= — and the literal it prints when that help is SUPPRESS.
    assert "==SUPPRESS==" not in help_text, "a subparser was given help=SUPPRESS"
    for title in ("Yours:", "The pipeline:", "The agent's:"):
        assert title in help_text, f"the {title} group is missing from --help"


# What every command imports before argparse has read which command it is
# (#561): the parser, which reads the layer's clients, the guide's topics and
# flags.py, and `main`, which finds the project and opens its run log. The
# layer brings codex, hosts, plugin and sandbox, and sandbox the config.
BEFORE_ANY_COMMAND = frozenset({
    "echolot", "echolot.main", "echolot.codex", "echolot.config", "echolot.files",
    "echolot.flags", "echolot.hosts", "echolot.layer", "echolot.plugin",
    "echolot.project", "echolot.recorder", "echolot.sandbox", "echolot.table",
    "echolot.when",
})

# Parsed, not run: each would import its own modules once it ran.
PARSED_ONLY = (["status"], ["analyze", "a.perfetto-trace", "--noise"],
               ["compare", "a.json", "b.json"], ["reflect", "--last"])


def imported_before_any_command(argv: list[str]) -> set[str]:
    """The modules of echolot and of rich a fresh interpreter has loaded
    once `echolot <argv>` is parsed and before the command would run.

    A fresh one, since this one has imported every command by now. From a
    folder of its own, so that an `echolot/` in the working directory is not
    the one imported, with the package this self-check is part of first.
    """
    import json
    import subprocess
    import sys

    probe = ("import json, sys\n"
             "from echolot.main import build_parser\n"
             f"build_parser().parse_args({json.dumps(argv)})\n"
             "print(json.dumps(sorted(n for n in sys.modules\n"
             "                        if n.split('.')[0] in ('echolot', 'rich'))))\n")
    root = str(Path(__file__).resolve().parent.parent)
    path = os.pathsep.join(p for p in (root, os.environ.get("PYTHONPATH")) if p)
    with tempfile.TemporaryDirectory() as tmp:
        run = subprocess.run([sys.executable, "-c", probe], cwd=tmp, capture_output=True,
                             text=True, env={**os.environ, "PYTHONPATH": path}, timeout=120)
    assert run.returncode == 0, f"parsing `echolot {' '.join(argv)}` failed: {run.stderr[-600:]}"
    return set(json.loads(run.stdout))


@logic("CLI: a command is parsed before anything only some commands need is imported")
def _(report):
    """`echolot --version` used to start as slowly as `echolot analyze` (#561).

    `main` imported every module a command stands on, and the parser made a
    Rich formatter for every argument it added: some 270 modules, the
    trace_processor client and the HTML pages among them, before argparse
    knew the command. Every call an agent makes paid for them, `echolot` and
    `echolot guide` included. Now a command imports its own modules when it
    runs (`_OnFirstUse` in main.py), the numbers the parser prints come from
    flags.py, and rich is imported when something is printed.

    The set is exact on purpose: a module that joins it is paid for by every
    command, and that is a decision to make here, in sight.
    """
    for argv in PARSED_ONLY:
        loaded = imported_before_any_command(argv)
        rich = sorted(n for n in loaded if n.split(".")[0] == "rich")
        assert not rich, f"`echolot {' '.join(argv)}` imported rich before printing anything: {rich}"
        more = sorted(loaded - BEFORE_ANY_COMMAND)
        assert not more, (
            f"`echolot {' '.join(argv)}` imported {more} before the command ran. Import "
            f"it in the command that needs it, or add it to BEFORE_ANY_COMMAND if every "
            f"command does")


@logic("CLI: status reports and does not mutate")
def _(report):
    """`status` grew four hidden flags that opened and closed investigations.

    That was deliberate and temporary — the verbs were due a rethink and a
    published name would have had to be carried. The rethink happened: the
    state lives in `hunt`. A reporting command must not change what it reports
    on, or `echolot` in a loop stops being safe to run.
    """
    from .main import build_parser

    parser = build_parser()
    for action in parser._actions:
        if hasattr(action, "choices") and action.choices:
            flags = {s for a in action.choices["status"]._actions for s in a.option_strings}
            assert not any("hunt" in f for f in flags), \
                f"status can still mutate the investigation: {sorted(flags)}"
            assert "--resume" in {s for a in action.choices["hunt"]._actions
                                  for s in a.option_strings}, \
                "hunt has no --resume"
            return
    raise AssertionError("no subcommands are registered")


@logic(".claude/ layer: the skill knows every `next` the tool can produce")
def _(report):
    """A word `status --next` prints that SKILL.md does not list is a dead end.

    The skill dispatches on that one word. Adding a state to `next_kind` and
    forgetting the row leaves the agent holding a value it has no branch for,
    and what it does then is anyone's guess.
    """
    from .state import NEXT_KINDS
    from .layer import CLAUDE_DIR
    skill = (CLAUDE_DIR / "skills" / "echolot" / "SKILL.md").read_text(encoding="utf-8")
    missing = [k for k in NEXT_KINDS if f"`{k}`" not in skill]
    assert not missing, f"SKILL.md has no branch for: {missing}"


@logic(".claude/ layer: the skill says the loop does not run in the main context")
def _(report):
    """The rule has to survive a reader who never takes the next hop.

    `SKILL.md` routes on one word from `status --next`, and its `hunt` row
    sends the reader to the `echolot-hunt` skill. Everything about how a hunt
    is run — hand it to `perf-hunter`, wait for it — lives in that command,
    one hop away. A reader who loads the skill, follows its references and
    starts running `echolot` by hand never opens it, and there is nothing in
    the row to stop them.

    The failure is silent, and it is the one the whole design exists to
    prevent: the loop generates raw output, repository searches and
    instrumentation diffs, and in the main context that fills the window
    within two rounds. No error, no exit code, no line in the run log — the
    answers just get worse.

    The row states the boundary and nothing else. The mechanism stays in the
    command, because one knowledge file per client is how copies drift, and
    the check below exists to keep a pointer from growing into a copy.
    """
    from .layer import CLAUDE_DIR

    skill = (CLAUDE_DIR / "skills" / "echolot" / "SKILL.md").read_text(encoding="utf-8")
    row = next((ln for ln in skill.splitlines()
                if ln.startswith("| `hunt`")), None)
    assert row is not None, "SKILL.md has no `hunt` row to route on"
    assert "never run the loop here" in row, (
        "the `hunt` row points at the command and does not say the loop stays "
        "out of this context — a reader who never opens the command has "
        "nothing telling them so")
    assert "`echolot-hunt`" in row, \
        "the row stopped naming the skill it routes to"
    # And it stays a pointer: the mechanism belongs to the command.
    assert "run_in_background" not in skill, (
        "SKILL.md has grown a copy of the command's own instructions — that is "
        "the drift `guide: a client pointer sends the agent to the guide` is "
        "about, one file over")


@logic(".claude/ layer: the hunt says to wait for the agent it hands the work to")
def _(report):
    """A backgrounded hunt is a hunt whose answer nobody reads.

    The host's own default is to run a subagent in the background and notify
    the caller later. `perf-hunter`'s conclusion is the entire output of the
    command, so there is nothing to do while it runs — and whether a later
    turn arrives at all is not this command's to decide. Under `claude -p` it
    does not: the turn ends with a promise, the process exits, and the agent's
    answer goes nowhere.

    Seen once in six recorded runs of this command, which is the shape that
    makes it worth a check rather than a comment. Five times out of six the
    model read the intent correctly from prose that never stated it; the sixth
    did the whole hunt and printed "I will come back with its output".

    The guide carries the same warning for hosts with no such flag to pass.
    """
    from .layer import CLAUDE_DIR, GUIDE_DIR

    hunt = (CLAUDE_DIR / "commands" / "echolot-hunt.md").read_text(encoding="utf-8")
    assert "run_in_background: false" in hunt, (
        "echolot-hunt.md hands the loop to a subagent without saying to wait "
        "for it — backgrounded, its conclusion reaches nobody")
    assert "wait for it" in hunt, \
        "the instruction is there but nothing says what it is for"

    overview = (GUIDE_DIR / "overview.md").read_text(encoding="utf-8")
    assert "wait for it" in overview, (
        "the guide tells other hosts to use a subagent and does not tell them "
        "to wait for it")


@logic(".claude/ layer: the door sends a measurement, an ANR and traces on disk "
       "outside any investigation, and asks before a hunt closes the open one")
def _(report):
    """`/echolot` sent every request in words to a new hunt: "record a
    baseline", an ANR from a crash console and a question about last month's
    traces each opened an investigation, and opening one closed the open one
    as abandoned without a word (#497). Twenty lines apart, the door said to
    ask and said not to, and an agent could not tell which rule won.

    The words are routed by what they ask for, and only a regression is a
    hunt. The other routes run without `--hunt`, so nothing of theirs is
    filed under the open investigation (#498). The plugin's door, the guide
    and the hunt command say the same.
    """
    from .layer import CLAUDE_DIR, GUIDE_DIR

    skill = (CLAUDE_DIR / "skills" / "echolot" / "SKILL.md").read_text(encoding="utf-8")
    table = skill[skill.index("| the words ask for | the route |"):].split("\n\n")[0]
    rows = table.splitlines()[2:]
    assert len(rows) == 4 and rows[-1].startswith("| a regression to find"), (
        f"the door's words go four ways, a hunt last: {[r[:40] for r in rows]}")
    anr, disk, measure, hunt = rows
    assert "`echolot anr " in anr and "echolot collect" not in anr, anr
    assert "echolot analyze" in disk and "echolot collect" not in disk, disk
    assert "`echolot collect" in measure and "without `--hunt`" in measure, measure
    assert "ask first" in hunt and 'never `echolot hunt "<words>"`' in hunt, (
        "with an investigation open, words go to a new hunt without the question")
    flat = " ".join(skill.split())
    assert "`resume-or-new` question is not asked" not in flat, \
        "the rule that skipped the question for words is back"
    assert "| a new report, outside it |" in skill, \
        "resume-or-new offers no way to record a report without the investigation"

    plugin = CLAUDE_DIR.parent.parent / "plugins" / "echolot" / "skills" / "echolot" / "SKILL.md"
    if plugin.is_file():            # a source checkout; the wheel ships no plugin
        door = " ".join(plugin.read_text(encoding="utf-8").split())
        assert "the open investigation is not asked about" not in door and \
            "With an investigation open, ask first" in door, \
            "the plugin's door still sends words to a hunt without the question"
    overview = " ".join((GUIDE_DIR / "overview.md").read_text(encoding="utf-8").split())
    assert "A request in words is not always a hunt" in overview, \
        "the guide sends every request in words to a hunt"
    command = (CLAUDE_DIR / "commands" / "echolot-hunt.md").read_text(encoding="utf-8")
    assert 'echolot hunt --done "<what it came to>"' in command, (
        "a new investigation closes the open one as abandoned without asking what it "
        "came to")


@logic(".claude/ layer: the hunter names work, and hands back what it measured")
def _(report):
    """Two rules the subagent had no way to know, and one hunt lost to each.

    **Name after the work.** `repeated_work` finds the same named work entered
    from two callers, which is the whole shape of "this was already done".
    Named after the call site instead, a migration ladder redoing a rung came
    back as `AGENTTMP_fill_main` and `AGENTTMP_fill_presets_v6` — two names,
    and a detector built for exactly that finding with nothing to compare.

    **Hand back every number.** The same agent measured
    `AGENTTMP_fill_presets_v6` at 252.7 ms — the redundant work itself — and
    returned a conclusion about something else. The return shape had six
    fields, all of them about the one finding, and no room for a measurement
    that turned out not to be it. `Also measured` is that room, and `reflect`
    reads the field like the rest.
    """
    from .layer import CLAUDE_DIR
    from .reflect.facts import _CONCLUSION_FIELDS

    hunter = (CLAUDE_DIR / "agents" / "perf-hunter.md").read_text(encoding="utf-8")

    assert "after the work it wraps" in hunter, (
        "perf-hunter.md does not say to name a marker after the work — named "
        "after the call site, two entries to one thing get two names and "
        "`repeated_work` has nothing to compare")
    assert "repeated_work" in hunter, \
        "the rule is stated without the detector that depends on it"

    # The fenced block under "What to return upward", not the page. Prose
    # about a field is not a field: dropping `Ruled out:` from the shape while
    # leaving the paragraph that argues for it kept this check green, which
    # made it a check on the argument rather than on the form.
    shape = hunter.split("## What to return upward", 1)[-1].split("```")[1]

    assert "Also measured" in shape, (
        "the return shape has no room for a measurement that was not the "
        "finding — which is how 252.7 ms of the answer stayed on one screen")
    assert "also_measured" in _CONCLUSION_FIELDS, \
        "reflect does not check the field the agent is asked to fill"

    # **Say what you ruled out.** An unproven suspect is not a wrong suspect,
    # it is one nobody measured to the end — and without the line the next
    # hunt spends a round rediscovering that this one already looked there.
    assert "Ruled out" in shape, (
        "the return shape has no room for a candidate that was checked and "
        "not carried to a cause")
    assert "ruled_out" in _CONCLUSION_FIELDS, \
        "reflect does not check the field the agent is asked to fill"

    # **Measured and reasoned do not look alike.** `Evidence` is numbers and
    # `Mechanism` is usually not, they sit next to each other, and a reader
    # who takes both as measured was misled by the shape rather than by the
    # agent.
    assert "(inferred)" in shape and "(gap)" in shape, (
        "the shape does not ask the hunter to mark the steps it did not "
        "measure, so a story half made of reasoning reads as a measurement")

    # And every field is recognised in both languages.
    import re
    for field, said in (
            ("also_measured", ("Also measured: x 4 ms", "Ещё измерено: x 4 ms")),
            ("ruled_out", ("Ruled out: gc_pressure", "Отброшено: gc_pressure")),
    ):
        for phrase in said:
            assert re.search(_CONCLUSION_FIELDS[field], phrase), (field, phrase)


@logic(".claude/ layer: a delay read in the code is a hypothesis until the trace and "
       "compare measure it (#1030)")
def _(report):
    """An agent read a splash's `runLater(init, 100)` and wrote down 100 ms of
    idle on the way to the map; the trace held 54, and taking the delay out
    brought the map no earlier. The hunter is told the constant is not the
    cost, where the measured idle is in the report — in the words the report
    prints, so the two cannot drift apart — that the gain needs `compare`,
    and how to mark such a place in its answer."""
    from .layer import CLAUDE_DIR
    from .render import IDLE_AT_QUEUE, _woken_words
    hunter = (CLAUDE_DIR / "agents" / "perf-hunter.md").read_text(encoding="utf-8")
    flat = " ".join(hunter.split())
    assert "A delay you read in the code is a hypothesis, not a cost." in flat, \
        "the hunter is not told a delay in the code is unmeasured"
    for call in ("postDelayed", "runLater", "Handler", "delay()"):
        assert call in flat, f"the rule does not name {call}"
    said = IDLE_AT_QUEUE[0].upper() + IDLE_AT_QUEUE[1:]
    assert f"`{said}: **54.0 ms**" in flat, "the rule quotes a line the report does not print"
    assert _woken_words({"woken_by": "timer"}).startswith("woken by a timer"), \
        "the report's words for a timer changed under the rule that quotes them"
    assert "echolot compare" in flat.split("A delay you read in the code", 1)[1][:2000], \
        "the rule does not send the gain to compare"
    shape = hunter.split("## What to return upward", 1)[-1].split("```")[1]
    assert "(from the code, not measured)" in shape, \
        "the return shape has no mark for a delay read in the code"


@check(".claude/ layer: the hunter reads what the window's end waited for before it "
       "picks what to cut, in the words the report prints (#1031)")
def _(report):
    """An init moved 55–60 ms earlier on a map app's main thread brought the
    map no earlier: the end was waiting on system_server and on another init.
    The hunter is told that work off the critical path does not bring the end
    closer, how to read a `Waited on` line's states, and that no line is no
    path — quoting the lines `critical.lines` prints, so the two cannot drift
    apart."""
    from . import critical
    from .layer import CLAUDE_DIR
    hunter = (CLAUDE_DIR / "agents" / "perf-hunter.md").read_text(encoding="utf-8")
    flat = " ".join(hunter.split())
    rule = flat.split("Read what the end waited for before you pick what to cut.", 1)
    assert len(rule) == 2, "the hunter is not told to read the critical path"
    rule = rule[1][:3000]
    got = critical.lines(_critical_report(_binary)["window"]["critical_path"])
    for quoted in ("Critical path to the window's end, from ", "of it in other processes",
                   "Waited on: **", "while the main thread was in ",
                   "asleep, woken by no thread"):
        assert quoted in rule, f"the rule does not quote {quoted!r}"
        assert any(quoted in x for x in got), f"the report no longer prints {quoted!r}"
    for detector in ("runnable_starvation", "io_wait", "monitor_contention", "binder_txn"):
        assert detector in rule, f"the rule does not send a held-up thread to {detector}"
    assert "(gap)" in rule, "the rule does not say what to write without a path"


@logic(".claude/ layer: the hunter leaves a value a person confirmed to them")
def _(report):
    """A value under `_source: confirmed_by_user` is the person's.

    A live hunt found that the end of the scenario matched nothing, took
    step 2's "fix the config" at its word, and rewrote the end a person had
    confirmed as the moment the app is ready: every report after that
    measured a window nobody had agreed to (#196). Setup calls such a value
    untouchable, and the loop reads neither setup nor the config reference,
    so the loop's own step 2 has to say it.
    """
    from .layer import CLAUDE_DIR

    hunter = (CLAUDE_DIR / "agents" / "perf-hunter.md").read_text(encoding="utf-8")
    step = " ".join(hunter.split("## The protocol", 1)[-1].split("```")[1].split())
    assert "confirmed_by_user" in step, (
        "the loop's step 2 says to fix the config and never says that a value "
        "a person confirmed is theirs")
    assert "exit with that as the conclusion" in step, (
        "the loop is told the value is the person's, and not what to do "
        "instead of changing it")


@logic("hunt verdict: a regression names the reference it was set against, and "
       "without one its causes read as where the build spends its time")
def _(report):
    """Five blind hunts with no build from before the change all named the
    same long-standing hotspot, a control with no change among them, and the
    answer form called it the place of the regression (#538). A sentence in
    the summary cannot be held to the difference; `against` can.

    With it, the reference is a report the investigation filed, of the same
    scenario, and every cause cites a row outside it. Without it, the verdict
    is recorded as set against nothing, and reads back as the costliest
    places, the agent's confidence as what they cost and "what changed" as
    not measured. A record from before the field says neither.
    """
    from . import verdict as v

    def rep(scenario, *locations):
        return {"scenario": scenario, "markers": {"rows": []},
                "detectors": [{"id": "main_thread_block",
                               "rows": [{"location": loc} for loc in locations]}]}

    reports = {1: rep("coldStart", "Store.fill"), 2: rep("coldStart", "Store.fill", "inflate")}
    cause = {"title": "t", "where": ["Store.kt:70"], "confidence": "high",
             "evidence": [{"report": 2, "location": "Store.fill"}]}
    regression = {"summary": "s", "causes": [cause],
                  "against": {"report": 1, "what": "the release before the change"}}
    assert v.validate(regression, reports) == [], v.validate(regression, reports)
    before_only = {**regression, "causes": [{**cause, "evidence": [
        {"report": 1, "location": "Store.fill"}]}]}
    why = v.validate(before_only, reports)
    assert len(why) == 1 and "the reference — a change shows in a row of the build measured" \
        in why[0], why
    other = {1: rep("feed_scroll", "Store.fill"), 2: reports[2]}
    assert any("a reference is the same scenario on another build" in w
               for w in v.validate(regression, other)), v.validate(regression, other)
    assert any(w.startswith("against.what: required")
               for w in v.validate({**regression, "against": {"report": 1}}, reports))

    hotspots = {"summary": "s", "causes": [cause]}
    assert v.validate(hotspots, reports) == []
    record = v.record(hotspots, reports, {}, "2026-11-24T00:00:00+00:00")
    assert record["against"] is None and v.reads_as(hotspots, record) == "hotspots", record
    text = "\n".join(v.lines(hotspots, record))
    assert v.NO_REFERENCE in text and "high that it costs this" in text \
        and v.NOT_MEASURED in text, text
    said = "\n".join(v.lines(regression, v.record(regression, reports, {}, "now")))
    assert "against: report 1 — the release before the change" in said \
        and "that it costs this" not in said and v.NOT_MEASURED not in said, said
    old = {"checked_at": "then", "reports": [1, 2], "cited": 1}
    assert v.reads_as(hotspots, old) is None and "against:" not in "\n".join(v.lines(hotspots, old))


@logic("hunt verdict: unresolved_alternatives keeps what was left open, and a detector "
       "named there is one its report says did not look (#1208)")
def _(report):
    """`ruled_out` and `also_measured` had no room for what a hunt could not
    settle either way, so a detector that could not look went unsaid, and
    its absence read as checked. The field holds words, and where an entry
    names a detector, the report holds it: `checked: false` or an error. A
    detector that looked has rows or silence, evidence or a `ruled_out`
    line, and calling it missing data is refused. A report from before
    `checked` is unknown, not held to have looked. A verdict without the
    field is accepted as it always was.
    """
    from . import verdict as v

    rep = {"markers": {"rows": []}, "detectors": [
        {"id": "main_thread_block", "checked": True, "rows": [{"location": "Store.fill"}]},
        {"id": "frame_jank", "checked": False, "rows": []},
        {"id": "gc_pressure", "checked": True, "error": "no such table", "rows": []},
        {"id": "io_wait", "rows": []}]}
    reports = {1: rep}
    base = {"summary": "s", "causes": [{"title": "t", "where": ["Store.kt:70"],
                                        "evidence": [{"report": 1, "location": "Store.fill"}]}]}
    assert v.validate(base, reports) == []

    def why(*entries):
        return v.validate({**base, "unresolved_alternatives": list(entries)}, reports)

    assert why({"what": "a lock nobody measured"}) == []
    for did in ("frame_jank", "gc_pressure", "io_wait"):
        assert why({"what": "w", "report": 1, "detector": did}) == [], did
    looked = why({"what": "w", "report": 1, "detector": "main_thread_block"})
    assert len(looked) == 1 and "looked in report 1 (checked: true)" in looked[0], looked
    assert any("has no detector binder_txn" in w
               for w in why({"what": "w", "report": 1, "detector": "binder_txn"}))
    assert any("report and detector go together" in w for w in why({"what": "w", "report": 1}))
    assert any("not one of this investigation's reports" in w
               for w in why({"what": "w", "report": 5, "detector": "frame_jank"}))
    assert any(w.startswith("unresolved_alternatives[0].what: required") for w in why({}))
    assert any("no such field why" in w for w in why({"what": "w", "why": "x"}))
    assert any(w.startswith("unresolved_alternatives: has to be a list")
               for w in v.validate({**base, "unresolved_alternatives": "x"}, reports))

    left = {**base, "unresolved_alternatives": [
        {"what": "a lock nobody measured"},
        {"what": "late frames", "report": 1, "detector": "frame_jank"}]}
    text = "\n".join(v.lines(left))
    assert "unresolved (2):" in text and "- a lock nobody measured" in text \
        and "late frames (report 1 · frame_jank: did not look)" in text, text


@logic(".claude/ layer: a cause says how far it climbed, four observations do not read "
       "as mechanisms, and a bounded sweep precedes the exit (#1208)")
def _(report):
    """Agents read a `D` state as the disk, a low clock as throttling,
    `Buffer Stuffing` as jank and a long app frame as the GPU's, and stopped
    at the first detector row they could explain. The hunter is told the
    rungs and that `high` is the last one, each of the four with the field
    that settles it, and a sweep of at most three unread detectors before
    exiting, which ends early on repetition. What it could not settle has a
    line of its own in the return shape and in the verdict.
    """
    from .layer import CLAUDE_DIR, REFERENCES_DIR

    hunter = " ".join((CLAUDE_DIR / "agents" / "perf-hunter.md").read_text(encoding="utf-8").split())
    for said in ("Observation:", "Correlation:", "Mechanism:", "Verified root cause:",
                 "`confidence: high` is the last rung only",
                 "`D` state is not the disk", "A low clock is not throttling",
                 "`Buffer Stuffing` and `Dropped Frame` are not late frames",
                 "A long app frame is not the GPU's",
                 "the closing sweep", "up to three detectors that fired",
                 "Stop at the first that only repeats your cause",
                 "is an `Unresolved` line", "`unresolved_alternatives`"):
        assert said in hunter, f"perf-hunter.md lacks {said!r}"
    shape = (CLAUDE_DIR / "agents" / "perf-hunter.md").read_text(encoding="utf-8") \
        .split("## What to return upward", 1)[-1].split("```")[1]
    assert "\nUnresolved:" in shape, "the return shape has no room for what was left open"

    checks = " ".join((REFERENCES_DIR / "report-checks.md").read_text(encoding="utf-8").split())
    assert "an `unresolved_alternatives` entry" in checks and "is not throttling" in checks
    detectors = " ".join((REFERENCES_DIR / "report-detectors.md").read_text(encoding="utf-8").split())
    assert "*`Self Jank` is the app's frame, not the GPU's.*" in detectors
    assert "no mechanism calls it I/O" in detectors


@logic(".claude/ layer: a hunt with no reference says what counts as slow, skips "
       "compare between rounds, and names hotspots, not a regression")
def _(report):
    """A complaint about how it is now — "the list stutters" — has no earlier
    build to compare with, and the loop was built around `compare` between
    rounds, which with nothing changed in the app compares only the markers
    the agent added (#538). The door asks for a reference first, the brief
    carries what it got, and the loop's branch for one build holds it to the
    scenario's measure and keeps it from calling a hotspot a regression.
    """
    from .layer import CLAUDE_DIR, GUIDE_DIR

    hunter = (CLAUDE_DIR / "agents" / "perf-hunter.md").read_text(encoding="utf-8")
    branch = " ".join(hunter.split("## What the build is set against", 1)[-1]
                      .split("## The protocol", 1)[0].split())
    for said in ("`Reference: none`", "What counts as slow, first", "`budget_ms`",
                 "`window.frames.late` of `count`", "`Buffer Stuffing` is latency",
                 "No `compare` between rounds", "The answer names hotspots, not a regression",
                 "The verdict has no `against`"):
        assert said in branch, f"perf-hunter's branch for one build lacks {said!r}"
    step4 = " ".join(hunter.split("4. from round 2 on", 1)[-1].split("echolot compare", 1)[0].split())
    assert "not with `Reference: none`" in step4, step4
    shape = hunter.split("## What to return upward", 1)[-1].split("```")[1]
    assert shape.lstrip().startswith("Against:"), shape[:80]

    texts = {"echolot-hunt.md": (CLAUDE_DIR / "commands" / "echolot-hunt.md").read_text(encoding="utf-8"),
             "guide/hunt.md": (GUIDE_DIR / "hunt.md").read_text(encoding="utf-8")}
    plugin = CLAUDE_DIR.parent.parent / "plugins" / "echolot" / "skills" / "echolot-hunt" / "SKILL.md"
    if plugin.is_file():            # a source checkout; the wheel ships no plugin
        texts["the plugin's hunt"] = plugin.read_text(encoding="utf-8")
    for name, text in texts.items():
        flat = " ".join(text.split())
        assert "A reference" in flat and "not what changed" in flat, \
            f"{name} does not ask for a reference before a hunt with no change named"
    for name in ("guide/hunt.md", "the plugin's hunt"):
        if name in texts:
            assert "\nReference: <" in texts[name].replace("   Reference: <", "Reference: <"), \
                f"{name}'s brief does not carry the reference"


@logic(".claude/ layer: a question no scenario measures gets a scenario of its own, "
       "and --scenario's refusal says the two shapes one takes")
def _(report):
    """A question about a list stuttering went into the one scenario there
    was, a cold start, and its scroll traces were recorded by hand outside
    `collect` (#539). With one scenario the hunt never asked. Now the words
    are held to the scenario even when there is one, a journey none measures
    is added through setup first, and a name the config lacks is refused
    with the two shapes that work.
    """
    from .config import NEW_SCENARIO, Config, ConfigError
    from .layer import CLAUDE_DIR, GUIDE_DIR

    command = " ".join((CLAUDE_DIR / "commands" / "echolot-hunt.md").read_text(encoding="utf-8").split())
    guide = " ".join((GUIDE_DIR / "hunt.md").read_text(encoding="utf-8").split())
    setup = (CLAUDE_DIR / "commands" / "echolot-setup.md").read_text(encoding="utf-8")
    assert "With one, the words still have to fit it" in command \
        and "propose adding one before anything is recorded" in command, \
        "the hunt command takes the one scenario whatever the question"
    assert "With one, the words still have to fit it" in guide and "Adding a scenario" in guide, \
        "the guide takes the one scenario whatever the question"
    adding = " ".join(setup.split("## Adding a scenario", 1)[-1].split())
    for said in ("400 ms or more a swipe", "`reset_policy: none`", "`FrameTimingMetric`"):
        assert said in adding and said in NEW_SCENARIO, f"{said!r} is not in both places"

    one = Config({"project": {"package": "com.example.app", "process": "com.example.app"},
                  "scenario": {"name": "coldStart", "window": "launch"}}, None)
    try:
        one.select("feed_scroll")
    except ConfigError as e:
        assert "this config has one scenario, `coldStart`" in str(e) and NEW_SCENARIO in str(e), str(e)
    else:
        raise AssertionError("a scenario the config lacks was taken")


@logic(".claude/ layer: the skill and the agent have frontmatter")
def _(report):
    from .layer import CLAUDE_DIR
    for rel in ("skills/echolot/SKILL.md", "agents/perf-hunter.md"):
        text = (CLAUDE_DIR / rel).read_text(encoding="utf-8")
        assert text.startswith("---\n"), f"{rel}: no frontmatter"
        head = text.split("---", 2)[1]
        assert "description:" in head, \
            f"{rel}: no description — it will never trigger"


@check(".claude/ layer: reference links are not broken",
       environment="the references the skill installed here points at, which an install "
                   "that left out its package-data lacks")
def _(report):
    import re as _re
    from .layer import CLAUDE_DIR
    root = CLAUDE_DIR / "skills" / "echolot"
    skill = (root / "SKILL.md").read_text(encoding="utf-8")
    mentioned = set(_re.findall(r"references/([\w-]+\.md)", skill))
    assert mentioned, "the skill references no document at all"
    for name in mentioned:
        assert (root / "references" / name).exists(), (
            f"SKILL.md points at references/{name}, but the file is missing"
        )
    on_disk = {p.name for p in (root / "references").glob("*.md")}
    assert on_disk <= mentioned, (
        f"a reference exists but the skill does not know about it: "
        f"{on_disk - mentioned}"
    )


@logic("docs: every document under docs/ is reachable, and no link dangles")
def _(report):
    """Reachable from the README or from the index the README points at.

    Three link forms have to count. The README is also the PyPI long
    description, where a relative path resolves against pypi.org, so its links
    are absolute, and since #406 they name a document's page on the site,
    `https://<site>/name/`, which is built from docs/name.md; docs/README.md
    is only ever read on GitHub, so its links are relative. An earlier version
    of this check knew only the relative form and passed vacuously — it went
    green on a README that linked nothing at all, and a later one still did,
    letting a complete index stand in for it.
    """
    import re as _re
    from .layer import CLAUDE_DIR
    # The repo root, when we are running from a source checkout. An installed
    # package has neither README nor docs/ — nothing to verify there, so the
    # check passes trivially rather than failing for every user.
    root = CLAUDE_DIR.parent.parent
    readme = root / "README.md"
    index = root / "docs" / "README.md"
    if not readme.exists() or not (root / "docs").is_dir():
        return

    # (docs/name.md) and (https://github.com/…/docs/name.md) alike, the
    # site's (https://….github.io/echolot/name/), plus the index's own
    # (name.md) written from inside docs/.
    def links(path, bare=False):
        if not path.exists():
            return set()
        text = path.read_text(encoding="utf-8")
        found = set(_re.findall(r"\((?:[^)\s]*/)?docs/([\w-]+\.md)\)", text))
        found |= {f"{name}.md" for name in _re.findall(
            r"\(https://[\w.-]+\.github\.io/[\w-]+/([\w-]+)/(?:#[^)\s]*)?\)", text)}
        if bare:
            found |= set(_re.findall(r"\(([\w-]+\.md)\)", text))
        return found

    from_readme = links(readme)
    assert from_readme, "the README links nothing under docs/"
    # The index's links count only when the README leads to the index, as
    # docs/README.md or as the GitHub folder view `tree/<branch>/docs`.
    # Without that, a complete index made up for a README that linked nothing.
    to_index = _re.search(r"\((?:[^)\s]*/)?docs/README\.md\)"
                          r"|\([^)\s]*/tree/[\w.-]+/docs/?\)",
                          readme.read_text(encoding="utf-8"))
    linked = from_readme | (links(index, bare=True) if to_index else set())
    for name in sorted(linked):
        assert (root / "docs" / name).exists(), (
            f"a link points at docs/{name}, but the file is missing"
        )
    # The index is the way in, not a document to be indexed by itself.
    on_disk = {p.name for p in (root / "docs").glob("*.md")} - {"README.md"}
    assert on_disk <= linked, (
        f"a document exists under docs/ but nothing links it: "
        f"{sorted(on_disk - linked)}"
    )
    if index.exists():
        assert on_disk <= links(index, bare=True), (
            f"the index does not list: {sorted(on_disk - links(index, bare=True))}"
        )


# --- the report as a page --------------------------------------------------


@logic("report page: a detector's plain title and the threshold its line is drawn at "
       "are what its file says now, not what it said at the first page")
def _(report):
    """`echolot ui` kept the plain texts and the threshold lines of its first
    page until it was restarted (#1156): `plain._shipped()` and
    `report_page._floors()` each read the detectors once a process. Both now
    read them through `load_detectors` at every call, which parses a file
    again when its text changed. Here a copy of the shipped detectors is
    edited under one process: a `@plain_title`, the column a threshold is
    calibrated from, and which threshold is calibrated."""
    import shutil

    from . import plain
    from .pages import report_page
    shipped = plain.DETECTOR_DIR

    def edit(name: str, old: str, new: str) -> None:
        path = plain.DETECTOR_DIR / f"{name}.sql"
        text = path.read_text(encoding="utf-8")
        assert text.count(old) == 1, (name, old)
        path.write_text(text.replace(old, new), encoding="utf-8")

    with tempfile.TemporaryDirectory() as tmp:
        plain.DETECTOR_DIR = Path(tmp) / "detectors"
        try:
            shutil.copytree(shipped, plain.DETECTOR_DIR)
            assert plain.fixed_texts("main_thread_block")[0] == "Heavy work on the main thread", \
                plain.fixed_texts("main_thread_block")
            edit("main_thread_block", "-- @plain_title: Heavy work on the main thread",
                 "-- @plain_title: An edited title")
            assert plain.fixed_texts("main_thread_block")[0] == "An edited title", \
                plain.fixed_texts("main_thread_block")
            annotated = plain.annotate({"detectors": [{"id": "main_thread_block", "rows": []}]})
            assert annotated["detectors"][0]["plain"]["title"] == "An edited title", annotated

            composables = {"id": "composables", "params": {"min_self_ms": 8}}
            self_rows, total_rows = [{"self_ms": 20.0}], [{"total_ms": 20.0}]
            assert report_page._fires_at(composables, self_rows) == ("min_self_ms", 8.0, "self_ms")
            edit("composables", "@calibrate: min_self_ms = top10(self_ms)",
                 "@calibrate: min_self_ms = top10(total_ms)")
            assert report_page._fires_at(composables, self_rows) is None, \
                "calibrated from total_ms now: no line on rows drawn by self time"
            assert report_page._fires_at(composables, total_rows) == ("min_self_ms", 8.0, "total_ms")

            binder = {"id": "binder_txn", "params": {"min_txn_ms": 30, "max_total_ms": 200}}
            assert report_page._fires_at(binder, total_rows) is None, "two calibrated thresholds: no line"
            edit("binder_txn", "-- @calibrate: min_txn_ms = top10(max_ms) * 1.5\n", "")
            assert report_page._fires_at(binder, total_rows) == ("max_total_ms", 200.0, "total_ms"), \
                report_page._fires_at(binder, total_rows)
        finally:
            plain.DETECTOR_DIR = shipped
    assert plain.fixed_texts("main_thread_block")[0] == "Heavy work on the main thread"


@logic("report page: where to start is never more checks than Dig deeper takes without "
       "saying to flag fewer")
def _(report):
    """The page said "Tick the 4 that need attention and press Dig deeper",
    and the dialog, with those 4 ticked, said "Tick fewer" (#932). The advice
    took every check that needs attention; the dialog spoke past
    `kit.FOCUS`. The advice now stops at `kit.FOCUS`: of more that need
    attention, the ones that found the largest thing, and the sentence and
    the button say how many of how many. The dialog's note names the same
    number, and three that need attention are still all three.
    """
    from . import files, plain
    from .pages import kit, report_page
    ids = ("main_thread_block", "main_thread_waits", "monitor_contention", "uninstrumented_cpu")

    def made(n: int) -> dict:
        rows = [{"id": d, "checked": True,
                 "rows": [{"location": "main", "runs": "3/3", "count": 1, "total_ms": 300.0 + 50 * i}]}
                for i, d in enumerate(ids[:n])]
        return plain.annotate({"schema": files.REPORT_SCHEMA, "scenario": "coldStart", "runs": 3,
                               "window": {"process": "com.example.app", "duration_ms": 2000.0}, "detectors": rows})

    four = made(4)
    assert [d["attention"] for d in four["detectors"]] == [plain.NEEDS_ATTENTION] * 4, four["detectors"]
    picks = [c["key"] for c in report_page.where_to_start(report_page.checks(four))]
    assert picks == ["uninstrumented_cpu", "monitor_contention", "main_thread_waits"] and len(picks) == kit.FOCUS, picks
    page = report_page.render(four)
    assert f">Flag the {kit.FOCUS} largest that need attention</button>" in page, page
    assert f"Flag the {kit.FOCUS} largest of the 4 that need attention and press <b>Dig deeper</b>" in page, page
    assert f'data-focus="{kit.FOCUS}"' in page and f"Flag fewer, at most {kit.FOCUS}: " in kit.many_note()
    three = made(3)
    assert len(report_page.where_to_start(report_page.checks(three))) == 3
    assert "Flag the 3 that need attention and press" in report_page.render(three)


@logic("pages: the top bar of every served page names the phone on two lines, and the language is one press")
def _(report):
    """`echolot ui` reads the phone for the top bar of whatever page it
    draws (`kit.phone_from`), not only the start page's: the model, then the
    Android version where adb gives it, beside a green phone; with none
    ready, a red one that says so. A page written to disk has no chip. The
    language is one press that shows the code of the language it switches
    to."""
    from .pages import i18n, kit
    ready_ = kit.phone_chip({"ready": True, "model": "Pixel_8", "android": "14"})
    assert ready_.startswith('<span class="phone ok">') and "<b>Pixel_8</b><small>Android 14</small>" in ready_, ready_
    none = kit.phone_chip({"ready": False, "attached": False})
    assert none.startswith('<span class="phone off">') and "<b>No phone</b><small>Connect it by USB</small>" in none
    assert "<small>" not in kit.phone_chip({"ready": False, "attached": True})
    assert "<b>Phone</b>" in kit.phone_chip({"ready": True}) and kit.phone_chip(None) == ""
    asked: list[int] = []
    with kit.phone_from(lambda: asked.append(1) or {"ready": True, "model": "Pixel_8"}):
        served = kit.topbar(["com.example.app", "coldStart", "Round 2"])
    assert asked == [1] and "<b>Pixel_8</b>" in served and "Round 2</span>" in served, served
    assert 'class="phone' not in kit.topbar(["com.example.app"]), "a page on disk has no chip"
    with i18n.use("en", {"action": "/t/lang"}):
        switch = kit.languages()
    assert ('<button type="submit" class="ib" name="lang" value="ru" lang="ru" aria-label="Switch to Русский">RU</button>'
            in switch), switch


@logic("pages: the rail leads to each page with something to show, and says the rest off by "
       "aria-disabled, with no address")
def _(report):
    """The top bar of `echolot ui` draws the rail of its pages (#1455): the
    page on show is `aria-current`, a page with something to show is a link
    to it, and one with nothing yet keeps its place and is off, by
    `aria-disabled` and no address, never by a look of its own. The top bar
    names the app first, then the scenario, and the phone by its model, and
    leads to All settings on the start page."""
    from .pages import kit
    bar = kit.topbar(["com.example.app", "coldStart"],
                     [("start", "Overview", "/t/", True), ("report", "Report", "/t/report", False),
                      ("answer", "Answer", None, False), ("after", "Comparison", None, False)],
                     phone={"ready": True, "model": "Pixel_8", "android": "14"})
    icons = re.findall(r'<a class="rl"([^>]*)>.*?<span class="lb" data-short="[^"]*">([^<]*)</span></a>', bar)
    assert [(said, "href" in at, "aria-current" in at, 'aria-disabled="true"' in at) for at, said in icons] == [
        ("Overview", True, True, False), ("Report", True, False, False),
        ("Answer", False, False, True), ("Comparison", False, False, True)], icons
    assert ('<span class="crumb"><b class="mono">com.<wbr>example.<wbr>app</b> <i aria-hidden="true"></i> '
            '<span class="mono">coldStart</span></span>') in bar, bar
    assert '<b>Pixel_8</b><small>Android 14</small>' in bar and 'href="/t/#settings"' in bar, bar
    assert "opacity" not in "".join(re.findall(r"\.rl\b[^{}]*\{([^{}]*)\}", kit.asset("base.css")))


@logic("pages: the checks' grid closes up: no half of a row is left empty, whatever the mix of check cards "
       "and groups")
def _(report):
    """A check's card and a group of one row take a column of the grid; a
    group of more takes the grid's width. When the cards of a column are
    odd, the first check's card spans the row, so that the rest pair up in
    order: the masonry left a card alone beside a hole (#1491). A page puts
    its groups of one row before longer ones, and then every mix closes up."""
    from .pages import kit
    assert kit.spans([]) == []
    assert kit.spans([None, None, 3]) == [False, False, True]
    assert kit.spans([None, None, None, 1, 5]) == [False, False, False, False, True]
    assert kit.spans([None, None, None, 5]) == [True, False, False, True]
    for checks in range(5):
        for groups in ([], [1], [4], [1, 1], [1, 4], [4, 4]):
            cards = [None] * checks + sorted(groups, key=lambda n: n > 1)
            wide = kit.spans(cards)
            column = [i for i, w in enumerate(wide) if not w]
            assert len(column) % 2 == 0, (cards, wide)
            # the cards of a column stand together, so they pair up in the page's order
            assert not column or column == list(range(column[0], column[0] + len(column))), (cards, wide)
            assert all(w for n, w in zip(cards, wide, strict=True) if n is not None and n > 1), (cards, wide)
            if checks and (checks + groups.count(1)) % 2:
                assert wide[0] and sum(wide[:checks]) == 1, (cards, wide)
    assert kit.spans([1]) == [True] and kit.spans([None, 1]) == [False, False]


@logic("compare page: the counts keep their height in the first column and the cards fill every row beside and "
       "under them")
def _(report):
    """The comparison's checks are one grid of three columns: the counts at
    the top of the first, two rows high, and the cards flowing beside and then
    under them (`kit.areas`). The counts stretched to the grid's height and
    held a card of nothing under their list (#1491). Every row up to the last
    card's is full, no two cards share a place, and a group of more than one
    row is at least two columns wide."""
    from .pages import kit
    assert kit.areas([None] * 5 + [1, 1]) == [(1, 2, 1), (1, 3, 1), (2, 2, 1), (2, 3, 1), (3, 1, 1), (3, 2, 1),
                                               (3, 3, 1)]
    assert kit.areas([None] * 3) == [(1, 2, 1), (1, 3, 1), (2, 2, 2)] and kit.areas([None]) == [(1, 2, 2)]
    assert kit.areas([None] * 3 + [1, 4]) == [(1, 2, 1), (1, 3, 1), (2, 2, 1), (2, 3, 1), (3, 1, 3)]
    for checks in range(7):
        for groups in ([], [1], [4], [1, 1], [1, 4], [4, 4]):
            cards = [None] * checks + sorted(groups, key=lambda n: n > 1)
            at = kit.areas(cards)
            cells = [(r, c + i) for r, c, w in at for i in range(w)]
            assert len(cells) == len(set(cells)) and not {(1, 1), (2, 1)} & set(cells), (cards, at)
            last = max((r for r, _, _ in at), default=0)
            held = {(1, 1), (2, 1)} | set(cells)
            assert all((r, c) in held for r in range(1, last + 1) for c in (1, 2, 3)), (cards, at)
            assert all(w >= 2 for n, (_, _, w) in zip(cards, at, strict=True) if n is not None and n > 1), (cards, at)


@logic("pages: a chart draws launches on one spot as one dot, and near ones stepped apart, never as rings run "
       "together")
def _(report):
    """Each launch is a ring on a row of a chart; two launches 3 ms apart on
    an axis of 2,400 drew two rings over each other, read as "oo" (#1491).
    Launches closer than `kit.DOT_ROOM` of the axis are one ring; the
    tooltip keeps every value. Rings nearer than `kit.DOT_NEAR` carry their
    distances and the way they step, up and then down on a lane of its own,
    away from the other lane on a row of two (#1507)."""
    from .pages import kit
    assert kit.apart([1418.0, 1421.0, 1477.0], 2400.0) == [1418.0, 1477.0]
    assert kit.apart([1968.0, 2118.0, 2166.0], 2400.0) == [1968.0, 2118.0, 2166.0]
    assert kit.apart([100.0, 2000.0], 2400.0) == [100.0, 2000.0] and kit.apart([], 1.0) == []
    near = kit.dots([1000.0, 1030.0, 2000.0], 2400.0)
    assert near.count('class="dot"') == 3, near
    assert "--s:-1;--gn:0.0125" in near and "--s:1;--gp:0.0125" in near, near
    assert 'style="left:83.33%"' in near, "a ring far from the others does not step"
    lane = kit.dots([1000.0, 1030.0], 2400.0, "b")
    assert lane.startswith('<i class="dot b" style="left:41.67%"></i>') and "--s:-1;--gp:0.0125" in lane, lane
    assert "--s:1;" in kit.dots([1000.0, 1030.0], 2400.0, "a"), "the lane after steps down"
    row = {"name": "Before", "mono": False, "value": 1421.0, "dots": [1418.0, 1421.0, 1477.0], "figure": "1,421 ms"}
    assert kit.chart([row], 1600.0).count('class="dot"') == 2
    lanes = kit.chart2([{**row, "before": {"value": 1421.0, "dots": [1418.0, 1421.0]}, "after": None}], 2400.0)
    assert lanes.count('class="dot b"') == 1, lanes
    css = (Path(kit.__file__).with_name("base.css")).read_text(encoding="utf-8")
    assert ".cr-p { container-type: inline-size; }" in css and "var(--gp, 1) * 100cqw" in css, "the step is the axis's"


@logic("ui: the answer, the report and the comparison say a step of the overview's as the overview's, with a "
       "link to it; a scenario's card says what it measures in words, its marks under it, in --ink once picked, "
       "and not when it was checked beside the Scenarios table; the table's ratio is red and Other scenario opens "
       "a drawer; the report folds what sets the limit; a share bar's part is as wide as its share")
def _(report):
    """A page says only what is on it (#1507). Every reason Check again cannot
    start that the engine says as "the step under What to do next" is said
    on the other pages as the overview's, with a link there
    (`start_page._why_here`). A card of a stretch between two marks says what
    it is in words, and the marks' names stand under it. A share bar's part
    is as wide as its share and at least 2 px."""
    import json

    from . import words
    from .pages import kit, start_page
    english = json.loads((Path(kit.__file__).parent / "locales" / "en.json").read_text(encoding="utf-8"))
    named = [k for k, v in english.items() if k.startswith("check.why.") and "What to do next" in str(v)]
    assert named, "the overview's reasons"
    for key in named:
        said = start_page._why_here(words.Said(key, english[key]), "/t/")
        assert said and '<a href="/t/">' in said and "What to do next" not in said, (key, said)
    marked = english["check.card.marked"]
    assert "`" not in marked and "{" not in marked, "a stretch is said in words"
    assert "{marks}" in english["check.card.marks"]
    css = (Path(kit.__file__).with_name("base.css")).read_text(encoding="utf-8")
    assert ".split i { display: block; height: 100%; min-width: 2px; flex: 0 1 auto; }" in css
    bar = kit.split([{"value": 97.0, "figure": "97", "name_html": "a"}, {"value": 3.0, "figure": "3", "name_html": "b"}])
    assert 'style="width:97.00%"' in bar and 'style="width:3.00%"' in bar, bar
    choice = {"name": "feedScroll", "do": "record", "chosen": True, "text": "A stretch. Last checked now.",
              "measures": "A stretch.", "checked": True, "marks": "In the code: `a` → `b`"}
    assert "Last checked" not in start_page._card(choice, table=True) and "Last checked" in start_page._card(choice)
    assert '<span class="opt-m">In the code: <code>a</code> → <code>b</code></span>' in start_page._card(choice)
    start_css = (Path(kit.__file__).with_name("start.css")).read_text(encoding="utf-8")
    assert ".opt:has(input:checked) :is(.opt-d, .opt-m) { color: var(--ink); }" in start_css
    assert ".sc-x { color: var(--red); }" in start_css and ".sc-bar { max-width: 200px; }" in start_css
    over = start_page._to_limit({"verdict": {"budget_ms": 500.0, "ratio": 3.8, "level": "needs_attention"},
                                 "took_ms": 1900.0})
    assert '<span class="sc-x">· 3.8×</span>' in over, over
    other = start_page._scenarios({"latest": []}, lambda name, **kw: None, {})
    assert 'href="#more-scenario"' in other and ">Other scenario<" in other and "`scenarios:`" not in other, other
    from .pages import report_page
    rep = {"verdict": {"budget_ms": 500.0, "level": "needs_attention", "text": "The launch takes 1.9 s."},
           "window": {"duration_ms": 1900.0}}
    tile = report_page._limit_tile(rep, {"html": "<section>field</section>", "now": 500.0})
    assert '<details class="tg lim-f"><summary>' in tile and "Change the limit" in tile, tile
    behind = report_page._limit_tile(rep, {"html": "<section>field</section>", "now": 900.0, "behind": True})
    assert '<details class="tg lim-f" open>' in behind, behind


@logic("compare page: a check's before and after are in one unit, a side with nothing in words, and the "
       "window's chart in the unit of its axis")
def _(report):
    """"0.2 s → 50 ms" made the reader convert before comparing, "nothing" was
    set as a figure, and the window's chart labelled seconds on an axis of
    milliseconds (#1491). The two sides of a card take the unit of the
    larger; a side said in words is set as text; the window's axis is in
    seconds where its figures are."""
    from .pages import compare_page
    assert compare_page.in_one_unit([200.0, 50.0]) == ["200 ms", "50 ms"]
    assert compare_page.in_one_unit([2120.0, 1418.0]) == ["2.12 s", "1.42 s"]
    assert compare_page.in_one_unit([2400.0, 3.0, 0.4]) == ["2.4 s", "0.003 s", "< 0.001 s"]
    c = {"movement": "worse", "before": {}, "after": {"ms": 240.0}}
    figures = compare_page._figures(c)
    assert '<span class="ba-b ba-w">nothing</span>' in figures, figures
    assert re.search(r'<span class="ba-a">240(&nbsp;|\s)ms</span>', figures), figures
    w = {"ms": 2118.0, "low_ms": 1968.0, "high_ms": 2166.0, "runs": 3}
    row, _ = compare_page._window_row("Before", w, "launch", "launches", quiet=True)
    assert row["figure"] == "2.1 s" and row["notes"][0] == "2.0 – 2.2 s", row
    side = {"ms": 1418.0, "low_ms": 1418.0, "high_ms": 1418.0, "runs": 1}
    page = compare_page._window({"window": {"before": w, "after": side, "budget_ms": 520.0, "noun": "launch"}})
    ticks = re.findall(r'<span style="left:\d+%">([^<]*)</span>', page)
    assert ticks == ["0", "0.6", "1.2", "1.8", "2.4"] and '<span class="ax-u">s, median</span>' in page, page
    assert ">2.12&nbsp;s<" in page.replace(" s<", "&nbsp;s<") and "1.97 – 2.17" in page.replace("&nbsp;", " "), page


@logic("pages: More leads to its drawer by an address, and the drawer is set outside the page, "
       "with Close leading back to More")
def _(report):
    """A drawer (#1456) is drawn where its More is and set by `kit.document`
    after the page, so a page made inert under it leaves the drawer alive.
    More is a link to the drawer's id, and Close and the scrim are links back
    to More: with script switched off the address alone opens and closes it."""
    from .pages import kit
    drawn = kit.document("t", '<div class="page"><p>Before ' + kit.drawer("x", "About x", "<p>Long.</p>")
                         + " after.</p></div>", css=(), js=())
    page, rest = drawn.split("<body>\n", 1)[1].split("</div>\n", 1)
    assert '<a class="dr-o" id="more-x-at" href="#more-x"' in page and 'aria-controls="more-x"' in page, page
    assert 'class="drawer"' not in page and "<!--drawer-->" not in drawn, drawn
    assert rest.startswith('<div class="drawer" id="more-x" role="dialog" aria-labelledby="more-x-h">'), rest
    assert rest.count('href="#more-x-at" data-close') == 2 and "<p>Long.</p>" in rest, rest


@logic("pages: the app's mark is its icon from the server that drew the page, else the first letter of its id's "
       "last part, and stands before the id in the top bar")
def _(report):
    """The app's mark (#1475): the icon setup wrote, by the address of the
    server that serves it, at 20 px and with no words of its own, the id
    beside it saying which app it is; with no icon, the first letter of the
    id's last part on a surface, hidden from a screen reader. A page that
    names no app has none, and a top bar with no mark is as it was. The
    served pages' policy lets an image come from that server and from no
    other."""
    from .pages import kit
    img = kit.app_mark("com.example.app", "/t/app-icon")
    assert img == '<img class="appi" src="/t/app-icon" alt="" width="20" height="20">', img
    letters = {name: kit.app_mark(name, None) for name in ("com.example.notes", "com.example._2go", "app.", "")}
    assert letters == {"com.example.notes": '<span class="appi ltr" aria-hidden="true">N</span>',
                       "com.example._2go": '<span class="appi ltr" aria-hidden="true">2</span>',
                       "app.": '<span class="appi ltr" aria-hidden="true">A</span>', "": ""}, letters
    bar = kit.topbar(["com.example.app", "coldStart"], icon=img)
    assert (f'<span class="crumb">{img}<span class="cr-t"><b class="mono">com.<wbr>example.<wbr>app</b> <i aria-hidden="true"></i> '
            '<span class="mono">coldStart</span></span></span>') in bar, bar
    assert 'class="crumb"' not in kit.topbar([], icon=img)
    assert "img-src 'self'" in kit.SERVED and "img-src" not in kit._POLICY, kit.SERVED


def _narrow_launch() -> dict:
    """A launch of the four main-thread states, read from a directory, with
    one recording left out for giving no window: what the three checks of
    #1167 draw."""
    from . import files, plain
    return plain.annotate({
        "schema": files.REPORT_SCHEMA, "scenario": "coldStart", "runs": 3, "trace": "coldStart.perfetto-trace",
        "window": {"process": "com.example.app", "duration_ms": 4529.0,
                   "main_thread": {"on_cpu": 2131.0, "sleeping": 1132.0, "waiting_for_cpu": 227.0,
                                   "in_kernel": 999.0, "window_ms": 4529.0}},
        "detectors": [], "directories": [{"path": "connected", "read": 3, "scenario": "coldStart"}],
        "no_window": [{"trace": "coldStart_iter000.perfetto-trace", "said": "no launch of com.example.app in it"}]})


@logic("report page: a state's name is written inside the main thread's bar only where it fits whole")
def _(report):
    """The bar wrote a state's name and time inside any segment of 14% or
    more, and the segment clipped what did not fit: "asleep or i" at a 25%
    segment (#1167). A name is written inside now only where it fits whole
    at the narrowest bar that shows names, 700 px; under that the page
    leaves them all to the key, which has every state whole."""
    from .pages import report_page
    page = report_page.render(_narrow_launch())
    bar = re.search(r'<div class="seg" [^>]*>(.*?)</div>', page).group(1)
    inside = [(float(ms), said) for ms, said in re.findall(r'flex:([\d.]+) 1 0"[^>]*>([^<]*)</i>', bar) if said]
    assert [said for _, said in inside] == ["working · 2.1&nbsp;s"], bar
    assert all(report_page._fits_inside(said.replace("&nbsp;", " "), ms / 4529.0 * 100) for ms, said in inside)
    assert bar.count(' s-small"') == 3, bar
    assert not report_page._fits_inside("asleep or idle · 1.1 s", 25.0)
    key = re.search(r'<ul class="seg-k">(.*?)</ul>', page).group(1)
    words = [re.sub(r"<[^>]*>", "", li).replace("&nbsp;", " ") for li in re.findall(r"<li>(.*?)</li>", key)]
    assert words == ["working 2.1 s 47%", "asleep or idle 1.1 s 25%", "waiting for a free core 0.2 s 5%",
                     "held up in the system 1.0 s 22%"], words


@logic("pages: \"Read from …\" carries the info icon and a line the CLI warns with the warning icon, "
       "on the start page and the report page alike")
def _(report):
    """Both pages draw the CLI's notes on the window, and drew them each
    with one icon: the start page every note with the warning triangle,
    the report page all of them in one tile with the info icon. "Read from
    `connected`: the 3 traces of …" only says what was read; "Left out: …"
    warns, and the CLI marks it with ⚠️ (#1167). `window_notes` keeps the
    mark now, and each page draws a line by it."""
    from .pages import kit, report_page, start_page
    rep = _narrow_launch()
    notes = report_page.window_notes(rep)
    said = "Read from `connected`: the 3 traces of `coldStart`."
    assert notes[0] == said and notes[1].startswith(f"{kit.WARN_MARK} Left out: "), notes
    assert kit.marked(notes[0]) == (False, said) and kit.marked(notes[1])[0], notes
    page = report_page.render(rep)
    grey = re.search(r'<div class="tile warn lv-grey" id="window-said" role="note">(.*?)</div></div>', page).group(1)
    yellow = re.search(r'<div class="tile warn lv-yellow" id="window-notes" role="note">(.*?)</div></div>', page).group(1)
    assert grey.startswith(kit.icon_tile("info")) and "Read from <code>connected</code>" in grey, grey
    assert "Left out" not in grey and kit.WARN_MARK not in page, grey
    assert yellow.startswith(kit.icon_tile("warn")) and "<p>Left out: " in yellow, yellow
    view = {"latest": [{"key": "coldStart", "scenario": "coldStart", "path": "out/report.json",
                        "verdict": rep["verdict"], "plain": "Measured on 3 launches.", "notes": notes}],
            "investigations": []}
    cards = start_page._reports(view, lambda *a, **k: "/report")
    # On the start page the notes are behind More, in a drawer (#1504): one
    # line stays, with the warning icon while one of them warns.
    card, drawer = cards.split("<!--drawer-->")
    assert card.endswith(f'<div class="callout">{kit.icon("yellow")}<p class="small">How it was measured '
                         '<a class="dr-o" id="more-notes-0-at" href="#more-notes-0" aria-haspopup="dialog" '
                         'aria-controls="more-notes-0" aria-label="More: How it was measured">More'
                         + kit.drawn("chev") + "</a>"), card
    callouts = re.findall(r'<div class="callout">(<svg.*?</svg>)<p class="small">(.*?)</p></div>', drawer)
    assert [(icon, text[:9]) for icon, text in callouts] == [
        (kit.note_icon(False), "Read from"), (kit.icon("yellow"), "Left out:")], callouts
    assert kit.note_icon(False) != kit.icon("yellow") and kit.note_icon(True) == kit.icon("yellow")


@logic("pages: every word a page sets reads at 4.5:1 or more on its ground, in the light theme and the dark, "
       "and the pages' face is Outfit, its two weights written into the page")
def _(report):
    """The pages' colours are the tokens of `base.css` (#1454): warm glass
    cards, ink in two strengths, a black button, a pale ground for each
    level's word. A token changed by hand could take a pair of them under
    WCAG's 4.5:1 in one theme only; `tokens.pairs` measures every pair a
    page sets text in, glass laid over what is under it, in both."""
    from .pages import kit, tokens
    for theme in tokens.THEMES:
        low = [(word, on, round(ratio, 2)) for word, on, ratio in tokens.pairs(theme) if ratio < tokens.MINIMUM]
        assert not low, (theme, low)
    faces = kit.fonts()
    assert faces.count('font-family: "Outfit"') == 2 and "font-weight: 400;" in faces and "font-weight: 500;" in faces, faces[:300]
    assert kit.asset("base.css").count('--sans: "Outfit",') == 1


@logic("pages: the app is a lit frame on the darker stage, a secondary button is filled and only one that "
       "cannot be pressed has a ring, a card's title is 16 px and the page's title 30 px at weight 400")
def _(report):
    """The glass of the dashboard (#1487): stage, frame, card and cell are
    four layers, and the cards read as glass only on the frame. A ring of
    `--ink2` says a button cannot be pressed, so no button that can wears it;
    a field in a card is the cell's glass, not an outline."""
    from .pages import kit
    base = kit.asset("base.css")

    def rule(sheet: str, selector: str) -> str:
        found = re.search(r"(?:^|[}\n])\s*" + re.escape(selector) + r"\s*\{([^{}]*)\}", sheet)
        assert found, selector
        return found.group(1)
    assert "background: var(--stage)" in rule(base, "html:has(> body > .page)")
    frame = rule(base, ".page")
    for said in ("max-width: 1440px", "linear-gradient(180deg, var(--app), var(--app2))",
                 "border: 1px solid var(--cardb)", "border-radius: var(--r-l)"):
        assert said in frame, (said, frame)
    assert "background: var(--cell)" in rule(base, ".btn") and "box-shadow" not in rule(base, ".btn")
    assert "inset 0 0 0 1px var(--ink2)" in rule(base, ".btn:disabled, .btn.primary:disabled")
    assert ".btn.line" not in base
    rings = [sel.strip() for name in ("start.css", "limit.css", "elsewhere.css")
             for sel, body in re.findall(r"([^{}]*)\{([^{}]*)\}", kit.asset(name))
             if re.search(r"\binput\b", sel) and ":disabled" not in sel and "box-shadow: inset 0 0 0 1" in body]
    assert not rings, rings
    title = rule(base, ".h1")
    assert "font-weight: 400" in title and "letter-spacing: -.01em" in title, title
    assert "font-size: var(--t-md)" in rule(base, ".tile .h2, .sheet > * + * .h2")
    assert "font-size: var(--t-md)" in rule(kit.asset("start.css"), ".dash-card .h2")


@logic("report page: each card says what it shows, and what explains it waits in the page under a closed "
       "Details; the squares of the checks are one Tab stop")
def _(report):
    """The report on the dashboard's cards (#1465): how the window was
    measured, what the main thread is, what every check says and how a
    colour is chosen, what a fine check said and what the agent does with a
    tick fold under Details at a card's foot, `<details>` that open without
    script, so the page is shorter and holds every sentence it held."""
    from . import plain
    from .pages import report_page
    rep = plain.annotate({"schema": 2, "scenario": "coldStart", "budget_ms": 500.0, "runs": 3,
                          "window": {"process": "com.example.app", "duration_ms": 1920.0, "duration_ms_min": 1900.0,
                                     "duration_ms_max": 1980.0, "startup": {"type": "cold", "dur_ms": 1920.0},
                                     "main_thread": {"on_cpu": 900.0, "sleeping": 600.0, "window_ms": 1920.0}},
                          "detectors": [{"id": "gc_pressure", "title": "GC", "params": {}, "rows": [], "checked": True},
                                        {"id": "main_thread_waits", "title": "waits", "params": {},
                                         "rows": [{"location": "main", "runs": "3/3", "total_ms": 700.0}],
                                         "checked": True}]})
    page = report_page.render(rep)
    folds = re.findall(r'<details class="tg foot"><summary>.*?</details>', page, re.S)
    assert len(folds) == 3 and all("Details" in f for f in folds), len(folds)
    said = " ".join(folds)
    for words in ("Measured on 3 launches", "The main thread draws the screen", "How the colours are chosen",
                  "Flag the checks an agent should take"):
        assert words in said, words
    rows = re.findall(r'<details class="grp-r".*?</details>', page, re.S)
    assert rows and all('class="grp-s"' not in r.split("</summary>")[0] for r in rows), rows[:1]
    assert '<div class="dots" data-rove' in page and "[data-rove]" in page, "rove"


@logic("compare page: each card says what it shows, and what explains it waits in the page under a closed "
       "Details, but for why a move its figures show is not counted; the counts of the movements are one Tab stop")
def _(report):
    """The comparison on the dashboard's cards (#1466): what a colour means,
    how many checks there are and how a movement is decided, what a check's
    figures add up to, what a fine check said and what each button does next
    fold under Details, `<details>` that open without script, so the page is
    shorter and holds every sentence it held."""
    from . import compare as compare_mod
    from . import moves
    from .pages import compare_page

    def rep(ms: float, rows: list[dict]) -> dict:
        return {"schema": 2, "scenario": "coldStart", "budget_ms": 500.0, "runs": 3,
                "window": {"process": "com.example.app", "duration_ms": ms, "duration_ms_min": ms - 20,
                           "duration_ms_max": ms + 60, "startup": {"type": "cold", "dur_ms": ms}},
                "detectors": [{"id": "gc_pressure", "title": "GC", "params": {}, "rows": [], "checked": True},
                              {"id": "main_thread_waits", "title": "waits", "params": {}, "rows": rows,
                               "checked": True}]}
    before = rep(1920.0, [{"location": "main", "runs": "3/3", "total_ms": 300.0}])
    after = rep(2420.0, [{"location": "main", "runs": "3/3", "total_ms": 800.0}])
    cmp = moves.annotate(compare_mod.build(before, after, before_path="b.json", after_path="a.json"), before, after)
    page = compare_page.render(cmp, ahead={"report": "/t/report"})
    folds = re.findall(r'<details class="tg foot"><summary>.*?</details>', page, re.S)
    assert len(folds) == 3 and all("Details" in f for f in folds), len(folds)
    said = " ".join(folds)
    for words in ("A colour on this page says", "the ones that got worse first", "How a movement is decided",
                  "Every check as it stands after"):
        assert words in said, words
    tile = re.search(r'<article class="tile chk .*?</article>', page, re.S)
    assert tile and tile.group(0).index('class="c-said"') > tile.group(0).index('<details class="more">'), "said"
    rows = re.findall(r'<details class="grp-r".*?</details>', page, re.S)
    assert rows and all('class="grp-s"' not in r.split("</summary>")[0] for r in rows), rows[:1]
    assert '<nav class="legend" data-rove' in page and "[data-rove]" in page, "rove"
    # A sum that moved and is not called a change says why beside the figures, outside the fold.
    held = {"item": {"uncounted": "overlap"}, "movement": moves.NO_CHANGE, "before": {"ms": 200.0},
            "after": {"ms": 50.0}}
    assert compare_page._resolved(held, "launch") == '<p class="c-held">Launches overlap, so not counted.</p>'
    assert compare_page._resolved({**held, "after": {"ms": 200.0}}, "launch") == "", "figures alike"


@logic("answer page: each card says what it shows, what explains it waits in the page under a closed Details, "
       "and what it shows reads right without them")
def _(report):
    """The answer on the dashboard's cards (#1467): how a cause happens, how
    sure the agent is, what an estimate is, how the causes are ordered, what
    "No reference" means at length and what checking again does fold under
    Details, `<details>` that open without script. What stays on a card's
    face reads right alone: an estimate is called one beside its chip, and
    "No reference" says in a line that the causes are not shown to be what
    changed, or stands alone where there is no cause."""
    from .pages import answer_page
    cause = {"title": "Every item card is inflated", "mechanism": "Each `inflate` runs on the main thread.",
             "where": ["app/ItemCard.kt:22"], "fix": "Reuse one layout.", "cost_ms": 223, "expected_ms": [120, 160],
             "confidence": "high", "evidence": []}
    hunt = {"n": 1, "status": "concluded", "question": "why is cold start slow", "verdict_check": {"against": None},
            "verdict": {"summary": "One screen is built before the first frame.", "causes": [cause]}}
    page = answer_page.render(hunt, {}, again="echolot collect")
    face = re.sub(r"<details.*?</details>", "", page, flags=re.S)
    folded = " ".join(re.findall(r"<details.*?</details>", page, re.S))
    for words in ("runs on the main thread", "How sure", "The agent&#x27;s estimate, not a measurement.",
                  "One cause.", "Nothing was recorded before the change", "Check the app again: this records it"):
        assert words in folded and words not in face, words
    assert '<span class="st plain est">120 to 160&nbsp;ms</span><span class="small sub">estimate</span>' in face, "estimate"
    assert "<b>No reference.</b> The causes are where it spends its time; none is shown" in face, "no reference"
    assert '<div class="chart" data-rove' not in page and "[data-tip]" in page, "rove"
    bare = answer_page.render({**hunt, "verdict": {**hunt["verdict"], "causes": []}}, {})
    assert "<b>No reference.</b></p>" in bare, "no cause, no causes to speak of"


@logic("report and answer pages open with a head: the conclusion with its number as the h1, its numbers "
       "under it and the page's one primary action, before any card")
def _(report):
    """The start page's shape on the pages after it (#1492): the report's h1
    is its verdict's first sentence, the time in it, and its line names the
    verdict, the limit and the launches; Dig deeper leads to the tile that
    starts it. The answer's h1 is the answer, its line the state and the
    rounds, and Check again stands in the head. Neither page puts a heading
    of a section on the ground, and the report's caveats follow the head."""
    from .pages import answer_page, report_page
    rep = _narrow_launch()
    page = report_page.render(rep)
    main = page.split("<main>", 1)[1]
    assert main.startswith('<header class="pg-head">'), main[:80]
    h1 = re.search(r'<h1 class="pg-h" id="report-h">(.*?)</h1>', page, re.S)
    assert h1 and "4.5&nbsp;s" in h1.group(1) and page.count("<h1") == 1, h1
    assert '<p class="pg-sub">' in main and 'class="sec-h"' not in page, "sub, and no section heading"
    launch = re.search(r'<article class="tile launch.*?</article>', page, re.S).group(0)
    assert "v-num" not in launch and 'class="st ' not in launch, "the launches' tile says nothing the head says"
    assert page.count('id="agent-go"') <= 1, "one Dig deeper"
    if 'id="agent-go"' in page:
        assert 'id="agent-head-why"' in main, "the head says why Dig deeper is off"
    three = {**rep, "runs": 3, "window": {**rep["window"], "duration_ms_min": 4400.0, "duration_ms": 4500.0,
                                          "duration_ms_max": 4700.0}}
    cells = re.search(r'<ul class="cal".*?</ul>', report_page.render(three), re.S)
    assert cells and cells.group(0).count('class="cl md"') == 1, "the launches as cells, the median larger"
    hunt = {"n": 1, "status": "concluded", "question": "why is cold start slow", "verdict_check": {"against": None},
            "verdict": {"summary": "One screen is built before the first frame. It costs the most.",
                        "causes": [{"title": "Every item card is inflated", "where": ["app/ItemCard.kt:22"],
                                    "fix": "Reuse one layout.", "cost_ms": 223, "evidence": []}]}}
    page = answer_page.render(hunt, {}, again="echolot collect", action_html='<button class="btn primary">x</button>')
    head = page.split("<main>", 1)[1].split("</header>", 1)[0]
    assert '<h1 class="pg-h" id="ans-h">One screen is built before the first frame</h1>' in head, head
    assert '<span>Investigation finished</span>' in head and 'id="check-again-action"' in head, head
    assert page.count("<h1") == 1 and 'class="sec-h"' not in page, "one h1, no section heading"


@logic("pages: a number and its unit are joined by a no-break space on a page, and the CLI's words keep "
       "the plain space")
def _(report):
    """`plain.hum` joins a number and its unit with a plain space, right
    for a terminal; on a page at a phone's width the line broke between
    them, "1.2" at a line's end and "s" at the next one's start (#1167).
    `kit.document` joins them in the page's text, and leaves the tags, the
    attributes, scripts, styles and code as they are."""
    from . import plain
    from .pages import kit, report_page
    rep = _narrow_launch()
    page = report_page.render(rep)
    body = page.split("<body>", 1)[1].rsplit("<script>", 1)[0]
    text = re.sub(r"<(script|style|pre|code)\b.*?</\1>|<[^>]*>", " ", body, flags=re.S)
    assert not re.findall(r"\d (?:ms|s|min|MB)\b", text), re.findall(r".{20}\d (?:ms|s|min|MB)\b", text)[:5]
    assert "<b>2.1&nbsp;s</b>" in page and 'aria-label="How the main thread spent the 4.5 s"' in page
    assert not re.findall(r'="[^"]*&nbsp;[^"]*"', page)
    assert plain.hum(1132.0) == "1.1 s" and "4.5 s" in rep["verdict"]["text"], rep["verdict"]
    said = kit.keep_units('<p data-tip="2 s">took 2 s and 30 ms, <code>sleep 5 s</code></p><script>x = "1 s"</script>')
    assert said == ('<p data-tip="2 s">took 2&nbsp;s and 30&nbsp;ms, <code>sleep 5 s</code></p>'
                    '<script>x = "1 s"</script>'), said
    assert kit.keep_units("<p>the 5 traces, 3 sittings</p>") == "<p>the 5 traces, 3 sittings</p>"


def catalog_faults() -> list[str]:
    """What the catalogs of the pages' words get wrong against `en.json`
    (#1368), one line each, or nothing: a key English has that a catalog
    lacks, or one English does not have; a message whose placeholders are
    not English's; a count whose forms are not the ones its language's rule
    names, or a rule that does not read; a word a script asks for that
    English lacks."""
    from .pages import i18n
    faults: list[str] = []

    def names(message: object) -> set[str]:
        held = message.values() if isinstance(message, dict) else [message]
        return {n for m in held for n in re.findall(r"\{(\w+)\}", str(m))}

    en = i18n.catalog(i18n.SOURCE)
    for code in i18n.languages():
        held = i18n.catalog(code)
        if not held.get("@name"):
            faults.append(f"{code}: no @name")
        try:
            forms = {cat for cat, _ in i18n.rules(code)}
        except ValueError as err:
            faults.append(f"{code}: the plural rule does not read: {err}")
            continue
        if any(cond for _, cond in i18n.rules(code)[-1:]):
            faults.append(f"{code}: the last plural category has a condition, so some numbers have no form")
        faults += [f"{code}: no {key}" for key in en if not key.startswith("@") and key not in held]
        faults += [f"{code}: {key} is no key of en" for key in held if not key.startswith("@") and key not in en]
        for key, message in held.items():
            if key.startswith("@") or key not in en:
                continue
            if isinstance(message, dict) != isinstance(en[key], dict):
                faults.append(f"{code}: {key} counts where en does not, or the other way round")
            elif isinstance(message, dict) and set(message) != forms:
                faults.append(f"{code}: {key} has the forms {', '.join(sorted(message))} where its rule names "
                              f"{', '.join(sorted(forms))}")
            if names(message) != names(en[key]):
                faults.append(f"{code}: {key} has {', '.join('{' + n + '}' for n in sorted(names(message)))} where en "
                              f"has {', '.join('{' + n + '}' for n in sorted(names(en[key])))}")
    pages = Path(i18n.__file__).parent
    asked = i18n.script_keys(p.read_text(encoding="utf-8") for p in sorted(pages.glob("*.js")))
    faults += [f"a script asks for {key}, which en lacks" for key in asked if key not in en]
    return faults


@logic("pages: every catalog of the pages' words has every key of English and no other, the same "
       "placeholders, the plural forms its own rule names, and every word a script asks for")
def _(report):
    """A page in another language reads its words from that language's
    catalog and falls back to English for a key it lacks (#1368): a missing
    key is a sentence in English on a Russian page, a placeholder spelled
    otherwise is a `{n}` left in the text, a form the rule does not name is
    a count that reads in the wrong case."""
    from .pages import i18n
    faults = catalog_faults()
    assert not faults, "\n".join(faults)
    assert i18n.category("ru", 21) == "one" and i18n.category("ru", 3) == "few" and i18n.category("ru", 11) == "many"
    with i18n.use("ru"):
        assert i18n.t("start.head.recorded", n=5) == "из 5 запусков записано", i18n.t("start.head.recorded", n=5)


@logic("collect: what a round that failed or was stopped left is offered from its own record alone — a failed "
       "round's half set at once, its kept traces and a stopped round's half set once a later round passes, "
       "never a report's trace or a path outside")
def _(report):
    """A round that ends badly leaves half a set, kept traces, copies on
    the phone. The list is what the round recorded it wrote
    (`runner.Wrote`), filed when it ended (`leftovers.ended`); deleting
    removes exactly that list. A stopped round's half set is there to be
    read, and is held as the kept traces are."""
    from . import leftovers, recording
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        traces = root / ".echolot" / "traces"
        kept = traces / "startup-failed-20261203-101010"
        kept.mkdir(parents=True)
        half = traces / "startup_iter000.perfetto-trace"
        half.write_bytes(b"half a set")
        recording.write(half, {"scenario": "startup"})
        (kept / "Bench_iter000.perfetto-trace").write_bytes(b"kept")
        outside = root / "elsewhere" / "startup_iter000.perfetto-trace"
        outside.parent.mkdir()
        outside.write_bytes(b"looks like one")
        whole = traces / "startup-20261202-090909"
        whole.mkdir()
        (whole / "startup_iter000.perfetto-trace").write_bytes(b"a complete set")
        now = time.time()
        leftovers.ended(root, {"scenario": "startup", "started": now - 60, "out": str(traces),
                               "kept": str(kept), "wrote": [str(outside)]}, "failed")
        leftovers.ended(root, {"scenario": "startup", "started": now - 30, "out": str(traces),
                               "wrote": [str(half), str(whole / "startup_iter000.perfetto-trace")]}, "failed")
        found = leftovers.find(root, look=lambda serial, paths: {})
        assert [(i.kind, Path(i.path).name, i.files) for i in found.offered] == [
            ("set", half.name, 2)], found.offered
        assert [i.kind for i in found.held] == ["kept"], found.held
        leftovers.ended(root, {"scenario": "startup", "started": now - 30, "out": str(traces),
                               "wrote": [str(half)]}, "stopped")
        found = leftovers.find(root, look=lambda serial, paths: {})
        assert not found.offered and sorted(i.kind for i in found.held) == ["kept", "set"], found
        leftovers.passed(root, "startup")
        found = leftovers.find(root, look=lambda serial, paths: {})
        assert sorted(i.kind for i in found.offered) == ["kept", "set"], found.offered
        assert not leftovers.remove(root, found.offered)
        assert not half.exists() and not recording.sidecar(half).exists() and not kept.exists()
        assert outside.exists() and (whole / "startup_iter000.perfetto-trace").exists()
        assert not leftovers.find(root, look=lambda serial, paths: {}).offered


@check("pages: the catalogs of the pages' words are installed, English among them",
       environment="the files the package installed here carries: the catalogs of the words of "
                   "`echolot ui`'s pages, which an install that left out its package-data lacks")
def _(report):
    from .pages import i18n
    have = i18n.languages()
    assert i18n.SOURCE in have and (i18n.LOCALES / "en.json").is_file(), \
        f"no en.json under {i18n.LOCALES}: the pages cannot say a word"
    for code in have:
        assert i18n.catalog(code).get("@name"), f"{code}.json does not read"


# --- echolot ui ------------------------------------------------------------


@logic("ui: a reload of what a press drew sends the browser where that press is made, "
       "and starts nothing")
def _(report):
    """A page a press drew stays in the address bar under the press's
    address: the screen before an agent starts, a refusal. A reload, or a
    step back to it in the history, reads that address, and the server
    answered a bare 405 with no way back to anything (#811). The screen
    before an agent starts goes back to the report it came from, where Dig
    deeper is pressed; what is done to an agent, to its investigation's
    page; the rest, to the start page. A read starts nothing and writes
    nothing.
    """
    from . import ready, ui
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        site = ui.Site(project=root, config="echolot.yml", token="selftest", port=1,
                       src=ready.Sources(scan=lambda here: None, pick_device=lambda serial: ""))
        for path, home in (("dig/ask", "report"), ("dig/ask/coldStart", "report/coldStart"),
                           ("dig/with/codex/ask", "report"), ("dig/start", "report"), ("dig/stop", ""),
                           ("check", ""), ("check/stop", ""), ("setup", ""), ("limit", ""), ("doctor", "")):
            for method in ("GET", "HEAD"):
                reply = ui.answer(site, method, f"/selftest/{path}", {"Host": site.host})
                assert reply.status == 303 and dict(reply.headers).get("Location") == f"/selftest/{home}", \
                    (method, path, reply.status, reply.headers)
        # A press of a read-only address is still no request for it.
        reply = ui.answer(site, "POST", "/selftest/report", {"Host": site.host, "Origin": site.origin}, b"")
        assert reply.status == 405, reply.status
        assert not any(root.iterdir()), sorted(p.name for p in root.iterdir())


@logic("ui: the phone that keeps a recording from starting is said whole, what to do "
       "included, on every page that says it, and no red line is named")
def _(report):
    """The reason a recording cannot start is said beside a button that
    cannot be pressed: on the start page, under the ready lines, and also
    where those lines are not drawn, on the screen before an agent starts,
    beside the answer's Check again, on the page that refuses a press. It
    was the ready line's first sentence and "The line marked red says what
    to do.", which on those pages pointed at nothing (#867). It is the line
    whole, the phone's own advice included: here, `collect`'s words for no
    phone at all.
    """
    from . import check as check_mod
    from . import ready, runner
    saved = runner._run
    runner._run = lambda argv, **kw: "List of devices attached\n\n"
    try:
        phone = ready.phone(None, None, {}, ready.Sources(scan=lambda here: None, pick_device=runner.pick_device))
    finally:
        runner._run = saved
    computer = ready._line(ready.GREEN, "This computer", "is ready.", [])
    app = ready._line(ready.GREEN, "The app", "can be measured.", [])
    said = check_mod._stops_recording([computer, phone, app])
    assert phone["tone"] == ready.RED and said == f"{phone['lead']} {phone['text']}", (phone, said)
    assert said == ("The phone is not ready: adb sees no devices at all. Plug in a phone or start an "
                    "emulator."), said
    assert "marked red" not in said, said
    assert check_mod._stops_recording([computer, {**phone, "tone": ready.GREEN}, app]) is None


# --- the build on the phone decides whether the app can be traced (#1281) -------

def _binary_manifest(profileable: bool = False, debuggable: bool = False,
                     enabled: bool | None = None, names: bool = True) -> bytes:
    """A merged manifest as an APK carries it, in Android's binary XML: the
    string pool, the resource map of the attributes' ids, and the start tags
    of `<manifest>`, `<application>` and, where asked, `<profileable>`. With
    `names` False the attributes' names are left empty, as a shrunk manifest
    leaves them, and only their ids say which is which."""
    import struct
    from . import installed
    attrs = ["shell", "debuggable", "enabled"] if names else ["", "", ""]
    strings = attrs + ["manifest", "application", "profileable", "http://schemas.android.com/apk/res/android"]
    ns = len(strings) - 1
    body = b"".join(struct.pack("<H", len(s)) + s.encode("utf-16-le") + b"\0\0" for s in strings)
    body += b"\0" * (-len(body) % 4)
    offsets, at = [], 0
    for s in strings:
        offsets.append(at)
        at += 4 + 2 * len(s)
    head = 28 + 4 * len(strings)
    pool = struct.pack("<HHIIIIII", 0x0001, 28, head + len(body), len(strings), 0, 0, head, 0)
    pool += struct.pack(f"<{len(strings)}I", *offsets) + body
    ids = [installed.ATTR_SHELL, installed.ATTR_DEBUGGABLE, installed.ATTR_ENABLED]
    rmap = struct.pack("<HHI", 0x0180, 8, 8 + 4 * len(ids)) + struct.pack(f"<{len(ids)}I", *ids)

    def tag(name: int, flags: list[tuple[int, bool]]) -> bytes:
        attrs = b"".join(struct.pack("<IIIHBBI", ns, key, 0xFFFFFFFF, 8, 0, 0x12, 0xFFFFFFFF if on else 0)
                         for key, on in flags)
        ext = struct.pack("<IIHHHHHH", 0xFFFFFFFF, name, 20, 20, len(flags), 0, 0, 0)
        return struct.pack("<HHIII", 0x0102, 16, 16 + len(ext) + len(attrs), 1, 0xFFFFFFFF) + ext + attrs

    tags = tag(3, []) + tag(4, [(1, True)] if debuggable else [])
    if profileable:
        tags += tag(5, [(0, True)] + ([(2, enabled)] if enabled is not None else []))
    whole = pool + rmap + tags
    return struct.pack("<HHI", 0x0003, 8, 8 + len(whole)) + whole


def _installed_answer(package: str, manifest: bytes | None, gzipped: bool = True) -> str:
    """What `installed.read`'s script prints on a phone that has `package`
    installed with `manifest` in its base APK; None, a phone without it."""
    import base64
    import gzip
    if manifest is None:
        return "echolot-none\n"
    data = gzip.compress(manifest) if gzipped else manifest
    text = base64.b64encode(data).decode()
    lines = "\n".join(text[i:i + 76] for i in range(0, len(text), 76))
    return f"echolot-apk /data/app/~~a==/{package}-b==/base.apk\n{lines}\n\necholot-end\n"


@logic("ui: whether the app can be traced is the build installed on the phone's, read from its "
       "merged manifest, where the phone has one; the sources', where it has none")
def _(report):
    """The start page read `profileable` from the source manifest alone, and
    refused Check the app for a build on the phone that had the tag: a
    plugin had put it into the merged manifest of the build type it made,
    and no source manifest had it (#1281). `collect` recorded the same build
    with no complaint. The phone's own `unzip` hands over the base APK's
    manifest, read here as binary XML: profileable by the shell, or
    debuggable, is a build a recording shows. A build that is neither keeps
    the line red, and the line names it as the one on the phone. A phone
    with no build of the package, or a manifest that does not read, leaves
    the sources to decide, as before.
    """
    from . import installed, ready
    from . import scan as scan_mod
    pkg = "com.example.app"

    def build(answer: str) -> installed.Build | None:
        return installed.read("EXAMPLE0001", pkg, run=lambda args, **kw: answer)

    seen = build(_installed_answer(pkg, _binary_manifest(profileable=True)))
    assert seen and seen.installed and seen.profileable and not seen.debuggable and seen.traceable, seen
    assert seen.apk == f"/data/app/~~a==/{pkg}-b==/base.apk", seen
    plain = build(_installed_answer(pkg, _binary_manifest(profileable=True, names=False), gzipped=False))
    assert plain and plain.profileable is True, plain
    debug = build(_installed_answer(pkg, _binary_manifest(debuggable=True)))
    assert debug and debug.debuggable and not debug.profileable and debug.traceable, debug
    neither = build(_installed_answer(pkg, _binary_manifest()))
    assert neither and neither.traceable is False, neither
    off = build(_installed_answer(pkg, _binary_manifest(profileable=True, enabled=False)))
    assert off and off.traceable is False, off
    absent = build(_installed_answer(pkg, None))
    assert absent and not absent.installed and absent.traceable is None, absent
    garbled = build(f"echolot-apk /data/app/{pkg}/base.apk\nbm90IGEgbWFuaWZlc3Q=\n\necholot-end\n")
    assert garbled and garbled.installed and garbled.traceable is None, garbled
    assert build("") is None

    facts = scan_mod.Facts(root=".", app={"manifest": "app/src/main/AndroidManifest.xml", "profileable": False},
                           variants=[{"name": "benchmark", "build_type": "benchmark", "application_id": pkg,
                                     "debuggable": False}])
    line = ready.app(None, facts, {}, seen)
    assert line["tone"] == ready.GREEN and "can be measured" in line["text"], line
    assert any(where == "the phone" and "profileable by the shell" in said for where, said in line["behind"]), line
    assert ready.app(None, facts, {}, debug)["tone"] == ready.GREEN
    red = ready.app(None, facts, {}, neither)
    assert red["tone"] == ready.RED and "installed on the phone is neither profileable nor debuggable" in red["text"] \
        and "app/src/main/AndroidManifest.xml" in red["text"], red
    for unknown in (None, absent, garbled):
        line = ready.app(None, facts, {}, unknown)
        assert line["tone"] == ready.RED and "a release-like build of it shows nothing" in line["text"], line
    tagged = scan_mod.Facts(root=".", app={**facts.app, "profileable": True}, variants=facts.variants)
    assert ready.app(None, tagged, {}, neither)["tone"] == ready.RED, "an old build on the phone lacks the tag"
    assert ready.app(None, tagged, {}, absent)["tone"] == ready.GREEN


@logic("ui: the app's line reads the build on the phone before Set it up as after it, and a build "
       "older than the tag already in the source is told to build and install, not to add the tag")
def _(report):
    """Before **Set it up** the page asked the phone nothing, as no config
    named a package, and read the sources: a source manifest just given the
    tag turned the line green while the build on the phone still lacked it.
    After setup the phone was read, the line went red, and asked for the tag
    the source already had (#1306). The package is now `app_name`'s, the
    config's or the build script's, and a source with the tag leaves the
    build and the install as the step left.
    """
    from . import installed, ready
    from . import scan as scan_mod
    pkg = "com.example.app"
    asked: list[tuple[str, str]] = []

    def read(serial: str, package: str) -> installed.Build | None:
        asked.append((serial, package))
        return installed.read(serial, package, run=lambda args, **kw: _installed_answer(package, _binary_manifest()))

    src = ready.Sources(scan=lambda root: None, pick_device=lambda wanted: "EXAMPLE0001", installed=read)
    phone = {"tone": ready.GREEN, "serial": "EXAMPLE0001"}
    tagged = scan_mod.Facts(root=".", app={"manifest": "app/src/main/AndroidManifest.xml", "profileable": True},
                            variants=[{"name": "release", "build_type": "release", "application_id": pkg,
                                       "debuggable": False}])
    old = ready.on_phone(None, phone, src, tagged)
    assert asked == [("EXAMPLE0001", pkg)] and old is not None and old.traceable is False, (asked, old)
    assert ready.on_phone(None, {"tone": ready.RED}, src, tagged) is None, "no phone, no question"
    assert ready.on_phone(None, phone, src, None) is None and len(asked) == 1, "no package, no question"
    line = ready.app(None, tagged, {}, old)
    assert line["tone"] == ready.RED, line
    assert "`app/src/main/AndroidManifest.xml` already has" in line["text"] \
        and "build the app and install it again" in line["text"] and "Add " not in line["text"], line
    bare = scan_mod.Facts(root=".", app={**tagged.app, "profileable": False}, variants=tagged.variants)
    line = ready.app(None, bare, {}, old)
    assert line["tone"] == ready.RED and "Add `<profileable" in line["text"], line


@logic("ui: the time limit is set in an echolot.yml the page did not write: a press changes "
       "the number on its line, or adds the line, and every other byte stays")
def _(report):
    """The field under the time limit was offered only for a config that
    began with the two lines the page writes at its top: a config written by
    hand, by `scan` or by an agent lost it with no word, and so did one with
    several scenarios (#818). Which file the page may change is now a matter
    of what it holds. A `budget_ms` line keeps its comment and its spacing
    and gets a new number; an empty field turns it into a comment, which the
    next press turns back; a scenario with no limit gets the page's own line
    as the first of its keys. Every other byte of the file stays.
    """
    from . import project_setup, time_limit
    hand = ("# the team's config\nproject:\n  package: com.example.app\n  process: com.example.app\n\n"
            "scenario:\n  name: coldStart   # the launch\n  window: launch\n  budget_ms: 500    # agreed\n\n"
            "runner:\n  mode: launch\n")

    def press(root: Path, ms: int | None) -> dict:
        found = time_limit.reading(root, "echolot.yml")
        assert found is not None and found["can"], found
        time_limit.write(root, "echolot.yml", {"limit_ms": ms, "scenario": None, "seen": found["seen"],
                                               "rest": found["rest"], "back": "start"})
        return found

    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        path = root / "echolot.yml"
        path.write_text(hand, encoding="utf-8")
        assert press(root, 2000)["line"] == 9
        assert path.read_text(encoding="utf-8") == hand.replace("budget_ms: 500", "budget_ms: 2000"), \
            path.read_text(encoding="utf-8")
        assert Config.load(path).scenario_budget_ms == 2000
        press(root, None)
        assert path.read_text(encoding="utf-8") == hand.replace("  budget_ms: 500", "  # budget_ms: 2000"), \
            path.read_text(encoding="utf-8")
        assert Config.load(path).scenario_budget_ms is None
        press(root, 800)
        assert path.read_text(encoding="utf-8") == hand.replace("budget_ms: 500", "budget_ms: 800")
        none = hand.replace("  budget_ms: 500    # agreed\n", "")
        path.write_text(none, encoding="utf-8")
        press(root, 1500)
        assert path.read_text(encoding="utf-8") == none.replace(
            "scenario:\n", "scenario:\n" + project_setup.limit_line(1500) + "\n", 1), path.read_text(encoding="utf-8")
        assert Config.load(path).scenario_budget_ms == 1500


@check("ui: an investigation that recorded nothing itself is not said to have taken a round")
def _(report):
    """An agent started by Dig deeper that answers from the recordings
    behind the report it was handed files them as round 1, records nothing,
    and closes the investigation. Its page said "1 round" beside the state,
    as if it had recorded the app once (#823). With no `collect --hunt` in
    the investigation it says "no new recording", and the rounds say what
    they read. One recording in it, and the rounds are counted as before.
    """
    from .pages import answer_page
    hunt = {"n": 1, "question": "Why is the launch slow?", "status": "concluded", "scenario": "coldStart",
            "opened_at": "2026-11-01T09:00:00+00:00", "closed_at": "2026-11-01T09:04:00+00:00",
            "collects": 0, "analyzes": 1, "reports": 1,
            "conclusion": "The store is read on the main thread. It waits for the disk."}
    page = answer_page.render(hunt, {1: report})
    assert '<span>no new recording · 4&nbsp;min</span>' in page, page[:2000]
    assert "Nothing was recorded in this investigation: its round read recordings made before it opened, " \
           "or outside it." in page
    assert '<span>1 round' not in page
    page = answer_page.render({**hunt, "collects": 1}, {1: report})
    assert '<span>1 round · 4&nbsp;min</span>' in page, page[:2000]
    assert "Nothing was recorded in this investigation" not in page


@logic("ui: the agent's panel says the page closed its investigation when the page did, "
       "and that the agent did only when it did, while it ran")
def _(report):
    """An agent that wrote down no answer, or failed, leaves its
    investigation open, and Close the investigation closes it with the
    page's words. The panel took any closed investigation for the agent's:
    "It closed the investigation with a few words" under the headline
    "Closed from echolot ui.", and, of a run that failed first, "It ended
    with an error after the investigation was closed" (#864). The page's
    words say the page closed it; a close stamped after the run finished
    was not the agent's either.
    """
    import json
    from datetime import datetime, timezone
    from . import dig

    def at(seconds: float) -> str:
        return datetime.fromtimestamp(seconds, timezone.utc).isoformat(timespec="seconds")

    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        log = root / ".echolot" / "log"
        log.mkdir(parents=True)
        now = time.time()

        def said(end: str, closed: float, words: str) -> str:
            step = {"id": dig.STEP, "status": end, "started": now - 120, "finished": now - 60}
            (log / f"{dig.JOB}.json").write_text(json.dumps({
                "job": dig.JOB, "started": now - 120, "finished": now - 60, "end": end,
                "what": {"client": "claude", "hunt": 1}, "steps": [step]}), encoding="utf-8")
            (root / ".echolot" / "hunt.json").write_text(json.dumps({
                "n": 1, "question": "Why is the launch slow?", "status": "concluded", "opened_at": at(now - 120),
                "closed_at": at(closed), "conclusion": words, "collects": 1, "reports": 0}), encoding="utf-8")
            seen = dig.view(root, {}, procs=lambda: [], count=False)
            assert seen is not None
            return seen["text"]

        page = dig.closing_words({"who": "Claude Code", "status": "done", "rounds": 1})
        assert page.endswith(dig.CLOSED_HERE), page
        text = said("done", now - 90, "Store.fill is slow.")
        assert text.startswith("It closed the investigation with a few words"), text
        text = said("done", now - 30, page)
        assert text.startswith("It left the investigation open, and it was closed from this page after that"), text
        assert "It closed the investigation" not in text, text
        text = said("failed", now - 30, dig.closing_words({"who": "Claude Code", "status": "failed", "rounds": 1}))
        assert text.startswith("It ended before it had an answer, and the investigation was closed from this page "
                               "after that."), text
        text = said("failed", now - 90, "Store.fill is slow.")
        assert text.startswith("It ended with an error after the investigation was closed."), text
        text = said("done", now - 30, "Store.fill is slow; closed by hand.")
        assert text.startswith("It left the investigation open, and it was closed after that"), text


@logic("ui: Check again from an investigation's page names the round it compared with, "
       "not the report before it")
def _(report):
    """The answer's Check again gives `compare` the investigation's first
    round, as its page promises. The comparison's row and the start page
    said "Comparing with the report before it" and "It was compared with
    the report before it", which is the last report on the start page
    (#866). The press keeps which round of which investigation it is, and
    every sentence that names the comparison says that.
    """
    from . import check as check_mod
    from .pages import start_page
    what = {"do": "record", "scenario": "coldStart", "against": {"hunt": 5, "round": 1}}
    run = {"status": "done", "what": what, "steps": [
        {"id": "analyze", "status": "done"}, {"id": "compare", "status": "done"}]}
    assert check_mod.rows(run, None)[-1]["name"] == "Comparing with round 1 of investigation #5", \
        check_mod.rows(run, None)
    assert check_mod.against(run) == "round 1 of investigation #5"
    view = {"status": "done", "rows": check_mod.rows(run, None), "title": "Done.", "text": "", "counts": None,
            "compare": "Faster by 0.4 s", "compared": "reading", "against": check_mod.against(run), "said": None,
            "todo": ""}
    html = start_page._run(view, lambda *a, **k: None)
    assert "It was compared with round 1 of investigation #5. " in html, html
    assert "the report before it" not in html, html
    plain = {**run, "what": {"do": "record", "scenario": "coldStart"}}
    assert check_mod.rows(plain, None)[-1]["name"] == "Comparing with the report before it"
    for wrong in ({"hunt": "5", "round": 1}, {"hunt": 5, "round": True}, "round 1"):
        assert check_mod.against({**run, "what": {**what, "against": wrong}}) == "the report before it", wrong


@logic("ui: a macrobenchmark round says where it is once, in its line of stages, each stage's name "
       "centred in a column of its own with its time under it")
def _(report):
    """The round's head named the stage under way beside its stages, in
    other words, with the round's time where the stage showed its own; and
    the names under the line of stages stood at different heights, the one
    under way bold and taller (#1391). The stages alone say where the round
    is now, the head keeps the time since the press as a total, and each
    stage is a mark, a name and a time as pieces of their own, which the
    style lines up row by row across the stages (a subgrid), every name laid
    out as wide as it is set under way (`data-n`).
    """
    import re as re_mod

    from . import check as check_mod
    from .pages import kit, start_page
    t0 = 1_796_200_000.0
    run = {"job": "check", "status": "running", "started": t0,
           "what": {"do": "record", "scenario": "startup", "mode": "gradle", "launches": None, "expect": 5},
           "steps": [{"id": "collect", "status": "running", "started": t0}, {"id": "analyze", "status": "waiting"}]}
    own = {"scenario": "startup", "mode": "gradle", "started": t0 + 1, "pid": 1, "iterations": None, "done": 0,
           "stages": ["build", "phone", "launches", "collect"], "phase": "phone", "stage_at": t0 + 126}
    html = start_page.live(check_mod.rows(run, own, now=t0 + 183))
    head = html[html.index('<div class="lx-h">'):html.index("</div>", html.index('<div class="lx-h">'))]
    assert "lx-now" not in head and "getting the app ready" not in head.lower(), head
    assert '<p class="lx-all"><time class="lx-for" datetime="PT183S">3 min 3 s</time> so far</p>' in head, head
    stages = re_mod.findall(r'<li class="(\w+)"[^>]*><span class="ld-i">.*?</span><span class="ld-n" data-n="([^"]+)">'
                            r'<span>([^<]+)</span><span class="vh">[^<]*</span></span>(<time class="ld-t"[^>]*>[^<]*</time>)?'
                            r'(<span class="ld-s[^"]*">[^<]*</span>)?</li>', html)
    assert [(how, n == shown) for how, n, shown, *_ in stages] == [
        ("done", True), ("now", True), ("wait", True), ("wait", True)], stages
    assert stages[1][3].endswith(">57 s</time>"), stages[1]
    css = kit.asset("start.css")
    wide = css[css.index("@container (min-width: 560px)"):]
    assert "grid-template-rows: subgrid" in wide and "grid-auto-columns: minmax(0, 1fr)" in wide, wide[:400]
    assert ".ld-n::after { content: attr(data-n); font-weight: 500; visibility: hidden;" in css


@logic("ui: every stage, step and time of a run on the start page is said in the reader's language, "
       "and none in English on a page in another")
def _(report):
    """The block of a run said "Launching", "Reading the recordings" and
    "уже 2 min 48 s" on a Russian page: the engine's words, shown as they
    came (#1391). Each stage and step is now named by its id from the
    catalogs, how it stands by its state, and a time in the language's own
    units (`kit.lasted`). Every catalog names every stage the engine has.
    """
    from . import check as check_mod
    from .pages import i18n, start_page
    t0 = 1_796_200_000.0
    run = {"job": "check", "status": "running", "started": t0,
           "what": {"do": "record", "scenario": "startup", "mode": "gradle", "launches": None, "expect": 5},
           "steps": [{"id": "collect", "status": "running", "started": t0}, {"id": "analyze", "status": "waiting"}]}
    own = {"scenario": "startup", "mode": "gradle", "started": t0 + 1, "pid": 1, "iterations": None, "done": 0,
           "stages": ["build", "phone", "launches", "collect"], "phase": "phone", "stage_at": t0 + 160, "written": 2}
    rows = check_mod.rows(run, own, now=t0 + 168)
    english = [name for name, _ in check_mod.STAGE_WORDS.values()] + ["Reading the recordings", "so far", " s<", " min "]
    for code in i18n.languages():
        with i18n.use(code):
            missing = [ident for ident in check_mod.STAGE_WORDS if i18n.t(f"start.stage.name.{ident}")
                       == f"start.stage.name.{ident}"]
            assert not missing, (code, missing)
            html = start_page.live(rows)
        if code != "en":
            said = [word for word in english if word in html.replace("data-n=", "")]
            assert not said, (code, said)
    with i18n.use("ru"):
        html = start_page.live(rows)
    assert "Запускаем" in html and "Читаем записи" in html and ">уже <time" in html and ">2\u00a0мин 48\u00a0с</time>" in html, html


def _dig_project(root: Path, allowed: str | None) -> dict:
    """A project both clients could start in but for what the config says:
    Claude Code's commands, a git repository and Codex's rules. The state the
    page reads, as much of it as the reading before a press looks at."""
    from . import codex, dig
    for rel in (*dig.LAYER, codex.RULE_PATH):
        (root / rel).parent.mkdir(parents=True, exist_ok=True)
        (root / rel).write_text(codex.RULE_FILE if rel == codex.RULE_PATH else "the layer\n", encoding="utf-8")
    (root / ".git").mkdir()
    path = root / "echolot.yml"
    path.write_text("project:\n  package: com.example.app\n  process: com.example.app\nscenario:\n  name: coldStart\n"
                    "  window: launch\n" + (f"instrumentation:\n  allowed: {allowed}\n" if allowed is not None else ""),
                    encoding="utf-8")
    return {"project": str(root), "layer_verdict": "current", "last_doctor": None, "hunt": None, "collect": None,
            "config": {"path": str(path), "scenario": None}}


@logic("ui: with no folder in instrumentation.allowed, Dig deeper offers no agent and says "
       "so once, with where to name one and how")
def _(report):
    """`instrumentation.allowed` naming no folder was read at the press and
    not before it. The dialog offered Start it from here (#813), and the
    screen of each client led to the other's, refused alike, and back (#863).
    The folder is now part of the reading before a press: every client is
    refused for it, the reason is one and said once, and no screen offers a
    client.
    """
    from . import dig
    from .pages import dig_page
    claude = dig.Client(program="/bin/claude", version="2.1.300", key="claude")
    codex_ = dig.Client(program="/bin/codex", version="0.159.2", key="codex")
    for allowed in (None, "[]"):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            st = _dig_project(root, allowed)
            offered = dig.offer(root, [claude, codex_], st, [])
            whys = [why for _, why in offered]
            assert whys[0] and whys[0] == whys[1] == dig.unplaced(st), whys
            assert "names no folder" in whys[0] and "under `instrumentation:`" in whys[0] \
                and "`allowed: [\"app/src/main\"" in whys[0], whys[0]
            assert dig.reasons(offered) == [whys[0]] and dig.aside(offered) == [], dig.reasons(offered)
            ask = dig_page.report_parts([], "/t/dig/ask", False, dig.reasons(offered), who=[])["ask"]
            assert "ask-start" not in ask and ask.count("names no folder") == 1, ask
            (root / "echolot.yml").write_text((root / "echolot.yml").read_text(encoding="utf-8").replace(
                "instrumentation:\n  allowed: []\n", "") + 'instrumentation:\n  allowed: ["app/src/main"]\n',
                encoding="utf-8")
            assert [why for _, why in dig.offer(root, [claude, codex_], st, [])] == [None, None]


@logic("ui: where one agent can start, Dig deeper says why each other one on this computer "
       "cannot")
def _(report):
    """The page read why it could not start Codex, and said it only when it
    could start no agent at all: a project set up for Claude Code alone never
    learned that Codex needed `.codex/rules/echolot.rules`, nor which command
    writes it (#819). Where one client can start, the dialog and the screen
    before the start say why each other one installed here cannot. One that
    is not installed is not named: nothing says it is wanted.
    """
    from . import codex, dig, dig_codex
    from .pages import dig_page
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        _dig_project(root, '["app/src/main"]')
        (root / codex.RULE_PATH).unlink()
        lacks = dig_codex.ready(root)
        assert lacks and "`.codex/rules/echolot.rules`" in lacks and "`echolot init --for " in lacks, lacks
        claude = dig.Client(program="/bin/claude", key="claude")
        offered = [(claude, None), (dig.Client(program="/bin/codex", key="codex"), lacks)]
        assert dig.aside(offered) == [lacks] and dig.aside(offered, "codex") == [], dig.aside(offered)
        ask = dig_page.report_parts([], "/t/dig/ask", True, None, who=["Claude Code"], aside=dig.aside(offered))["ask"]
        assert 'id="ask-start"' in ask and 'class="small sub dig-aside"' in ask \
            and "<code>.codex/rules/echolot.rules</code>" in ask, ask
        absent = dig.Client(key="codex", why="Codex is not installed on this computer.")
        assert dig.aside([(claude, None), (absent, absent.why)]) == []


def _compared_row(location: str, change: str, after: float | None, *, before: float | None = None,
                  holds: bool | None = None, runs: str = "5/5", low: float | None = None,
                  detail: str | None = None) -> dict:
    """One row of a comparison.json, as `compare.build` writes it, with what
    the request reads of it."""
    row: dict = {"location": location, "detector": "main_thread_block", "metric": "self_ms", "change": change,
                 "before": None if before is None else {"self_ms": before, "runs": runs},
                 "after": None if after is None else {"self_ms": after, "runs": runs},
                 "delta_ms": (after or 0.0) - (before or 0.0), "holds": holds,
                 "shift": None if low is None else {"ms": (after or 0.0) - (before or 0.0), "low_ms": low,
                                                     "high_ms": low + 80.0, "floor_ms": 12.0}}
    if detail:
        row["detail"] = detail
    return row


@logic("ui: the report's button that flags a check draws the board's flag, outlined, filled and dark as the "
       "board's once flagged (#1525)")
def _report_flag_icon_check(_report):
    from .pages import kit

    box = kit.tick_box("binder_txn", "yellow", "Calls", "row")
    assert kit.drawn("flag") in box, box
    css = kit.asset("picks.css")
    assert ".tick-b svg.i {" in css and "fill-opacity: 0;" in css, "outlined while not flagged"
    assert ".tick:has(input:checked) .tick-b svg.i { fill-opacity: 1; }" in css, "filled once flagged"
    board = kit.asset("start.css")
    assert ".fl:has(:checked) { background: var(--btn); color: var(--btnt); }" in board, "the board's flagged flag"
    assert ".tick:has(input:checked) { background: var(--btn); color: var(--btnt); }" in css, "dark as the board's once flagged"


@logic("ui: one under the other, the start page's checks flagged for the agent follow the board, ahead of the "
       "report's card: each card names its part, and the stacked columns order the agent's card after the board (#1461)")
def _board_then_agent_check(_report):
    import re as re_

    from .pages import dash, kit, start_page

    grid = start_page._grid(dash.Cards(left=("board",), right=("for_agent",), wide=()),
                            {"board": "B", "reports": "R", "for_agent": "A"}, "")
    assert re_.findall(r'data-holds="(\w+)"', grid) == ["board", "reports", "for_agent"], grid
    css = kit.asset("start.css")
    stacked = css[css.index("@media (max-width: 1120px)"):]
    stacked = stacked[:stacked.index("\n}\n")]
    assert re_.search(r'\[data-holds="board"\]\) \{ order: -2; \}', stacked), stacked
    assert re_.search(r'> \[data-holds="for_agent"\] \{ order: -1; \}', stacked), stacked


@check("ui: the start page's Checks board puts the report's checks in lanes by level, three open in a lane "
       "with more, the ones that need attention flagged for the agent, and a flag sends its check")
def _(report):
    """The start page listed a report's checks as one long list. Its board
    lays them out by level (#1461): Needs attention and Worth a look open,
    each with its first three and the rest behind "N more", Fine and Not
    checked a folded row each. A check that found something has a flag beside
    its title, and the ones the report suggests starting from are flagged;
    each flag is a box of the board's form, named as the report's ticks are,
    so what it sends is what the screen before the agent reads
    (`dig.asked`, `dig.picked`)."""
    import re

    from . import dig
    from .pages import kit, report_page, start_page
    from .plain import with_reading
    checks = report_page.board(with_reading(report))
    kinds = [c["kind"] for c in checks]
    assert kinds == sorted(kinds, key=kit.TONES.index), kinds
    html = start_page._board({"checks": checks, "key": None, "noun": "launch"}, lambda *a, **k: "/r", True)
    lanes = re.findall(r'data-lane="(\w+)"', html)
    assert lanes == [k for k in kit.TONES if k in kinds], lanes
    yellow = [c for c in checks if c["kind"] == "yellow"]
    lane = html.split('data-lane="yellow"')[1].split("data-lane=")[0]
    if len(yellow) > 3:
        shown = lane.split('class="tk-more"')[0]
        assert shown.count('class="tk"') == 3 and f">{len(yellow) - 3} more<" in lane, lane[:400]
    red = [c for c in checks if c["kind"] == "red" and c["hot"]]
    flagged = re.findall(r'name="(pick\.[\w-]+)" value="1" data-key="[\w-]+" aria-label="[^"]*" checked', html)
    assert flagged == [f"pick.{c['key']}" for c in report_page.where_to_start(report_page.checks(report))], flagged
    assert red and set(flagged) <= {f"pick.{c['key']}" for c in red}, (flagged, red)
    picked = dig.picked(report, dig.asked({name: "1" for name in flagged}))
    assert [c["key"] for c in picked] == [name.removeprefix("pick.") for name in flagged], picked


@check("ui: the request of Dig deeper carries what the scenario's last comparison found new in every "
       "run or grown for sure, first and marked as such, and nothing of a comparison of another report")
def _(report):
    """The request carried the report's rows and nothing of what changed
    since the report before it. In a field run the clearest evidence, a new
    558 ms wait of the main thread, was the tenth of sixteen rows and Worth a
    look, while the comparison against the report before had it new in 5 of
    5 runs (#933). Where `echolot compare` left a comparison of this report
    beside it, its rows new in every run and those that grew and hold come
    after the question and the report's warnings, before the report's rows,
    each marked. A row new in some runs only, one that moved and does not
    hold, one that shrank, and a marker the hunt planted are left out; a
    comparison whose newer side is another report, one that says the two
    cannot be compared, or one whose bar moved says nothing of new rows, nor
    does one whose sides two builds of trace_processor read (#1037).
    """
    import json

    from . import dig, files
    from .pages import report_page
    picks = [c for c in report_page.checks(report) if c["hot"]][:1]
    stamp = "2026-11-24T10:00:00+00:00"
    rep = {**report, "generated_at": stamp}
    where = ".echolot/out/report.json"
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        out = root / ".echolot" / "out"
        out.mkdir(parents=True)

        def compared(rows: list[dict], *, of: str = stamp, comparable: bool = True,
                     warnings: tuple[str, ...] = ()) -> str:
            (out / "comparison.json").write_text(json.dumps({
                "schema": files.COMPARISON_SCHEMA, "kind": "comparison", "comparable": comparable,
                "warnings": [{"id": w, "text": w} for w in warnings],
                "before": {"path": str(out / "earlier.json"), "runs": 5},
                "after": {"path": str(out / "report.json"), "runs": 5, "generated_at": of}, "rows": rows}),
                encoding="utf-8")
            return dig.request_text(root, rep, picks, where)

        plain = report_page.request_text(rep, picks, where, last=True)
        rows = [_compared_row("inflate", "steady", 40.0, before=40.0, holds=False, low=-5.0),
                _compared_row("Thread.sleep in an initializer", "appeared", 558.0, detail="the main thread waits"),
                _compared_row("now and then", "appeared", 90.0, runs="2/5"),
                _compared_row("loadConfig", "grew", 340.0, before=120.0, holds=True, low=180.0),
                _compared_row("draw", "grew", 140.0, before=100.0, holds=False, low=-6.0),
                _compared_row("bind", "shrank", 20.0, before=200.0, holds=True, low=-220.0),
                _compared_row("AGENTTMP_parse", "appeared", 300.0)]
        text = compared(rows)
        new = "- new in 5 of 5 runs: Thread.sleep in an initializer · main_thread_block · 558 ms · the main thread waits"
        grew = "- grew for sure: loadConfig · main_thread_block · 120 → 340 ms (+220 ms, at least +180 ms)"
        head = dig.COMPARED_HEAD.format(source="`.echolot/out/comparison.md`, against `.echolot/out/earlier.json`")
        block = "\n".join([head, new, grew])
        assert block in text, text
        assert text.index(block) < text.index(report_page.ROWS_HEAD), text
        assert text.replace(block + "\n\n", "") == plain, text
        for gone in ("now and then", "· draw ·", "bind", "AGENTTMP_", "inflate"):
            assert gone not in text.split(report_page.ROWS_HEAD)[0], gone
        # Nothing of a comparison of another report, of two that cannot be
        # compared, or of no row that got worse.
        assert compared(rows, of="2026-11-23T09:00:00+00:00") == plain
        assert compared(rows, comparable=False) == plain
        assert compared(rows[:1]) == plain
        # The bar moved: a row it calls new says nothing; one that grew still holds.
        moved = compared(rows, warnings=("thresholds",))
        assert grew in moved and new not in moved, moved
        # So did the trace_processor: a new build can find what the old one did not (#1037).
        built = compared(rows, warnings=("trace-processor",))
        assert grew in built and new not in built, built
        # At most COMPARED_ROWS, and where the rest are.
        many = compared([_compared_row(f"init{i}", "appeared", 100.0 + i) for i in range(dig.COMPARED_ROWS + 2)])
        assert many.count("- new in 5 of 5 runs: init") == dig.COMPARED_ROWS \
            and "- and 2 more in `.echolot/out/comparison.md`" in many, many
        # The agent is handed the same, before what nobody there means.
        copied = compared(rows)
        handed = dig.request(rep, picks, where, 3, None, ["app/src/main"], project=root)
        assert handed.startswith(copied + "\n\n") and "- The investigation is open: #3" in handed, handed


@logic("ui: Dig deeper starts no agent whose shell runs another echolot than the page's own, says "
       "which and what to do, and puts the page's own first in the agent's PATH")
def _(report):
    """Dig deeper starts the person's own Claude Code or Codex, which runs
    `echolot` through its shell: Codex in a login shell, Claude Code from a
    snapshot of one that read the rc file. A page served by 0.17.0 started
    Claude Code on a 0.14.1 from pipx, first in PATH, which stopped with no
    answer (#704). The agent now gets the page's own folder first in PATH,
    and before Start its shell is asked, the way the client asks it and with
    that environment, which `echolot` it runs. Another one (another file,
    and another version or none it says) is a reason that client cannot
    start, with both named and what to do; one of this same version is this
    one; the page's own is no reason. The report's dialog asks no shell.
    Where the other one's path says how it was installed (pipx, say), that
    is said, with the command that puts the page's version there first
    (#1121).
    """
    import subprocess

    from . import __version__, dig, job
    saved_shell, saved_bin = dig._shell, dig.own_bin
    asked: list[tuple[list[str], str]] = []

    def shell_says(found: str, version: str | None = None):
        def answer(argv, cwd, env):
            asked.append((list(argv), env.get("PATH", "")))
            if argv[1:] == ["--version"]:
                return subprocess.CompletedProcess(argv, 0, stdout=f"echolot {version}\n" if version else "", stderr="")
            return subprocess.CompletedProcess(argv, 0, stdout=f"Welcome back!\n{dig._AT}{found}\n", stderr="")
        return answer
    claude = dig.Client(program="/bin/claude", key="claude")
    codex_ = dig.Client(program="/bin/codex", key="codex")
    if os.name != "posix":
        # Claude Code and Codex run commands in no login shell there to ask.
        assert dig.runs_own(claude, Path.cwd()) is None
        return
    try:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            own = root / "venv" / "bin"
            own.mkdir(parents=True)
            (own / "echolot").write_text("#!/bin/sh\n", encoding="utf-8")
            (root / "link").symlink_to(own / "echolot")
            dig.own_bin = lambda: own
            dig._shell = shell_says("/opt/elsewhere/bin/echolot", "0.14.1")
            for client, name in ((claude, "Claude Code"), (codex_, "Codex")):
                asked.clear()
                why = dig.runs_own(client, root)
                assert why and why.startswith(f"Not with this echolot: {name} runs commands in your login shell, "
                                              "and there `echolot` is `/opt/elsewhere/bin/echolot`, echolot 0.14.1, "
                                              f"while this page is echolot {__version__} "
                                              f"(`{dig._whole(own / 'echolot')}`).") \
                    and "Remove the other echolot, or keep it and " in why and why.endswith(" Then come back."), why
                argv, path = asked[0]
                assert path.split(os.pathsep)[0] == os.fspath(own), path
                assert argv[-1].endswith(dig.LOOK) and argv[1:3] == (["-c", "-l"] if name == "Claude Code"
                                                                    else ["-lc", dig.LOOK]), argv
            # Where its path says how it was installed, the step that fixes it
            # in that installer's words comes first, before removing it (#1121).
            piped = root / "pipx" / "venvs" / "echolot" / "bin" / "echolot"
            piped.parent.mkdir(parents=True)
            piped.write_text("#!/bin/sh\n", encoding="utf-8")
            dig._shell = shell_says(str(piped), "0.14.1")
            why = dig.runs_own(claude, root) or ""
            assert "echolot 0.14.1, installed with pipx, while this page" in why, why
            upgrade = (f"Upgrade it to this page's version: `pipx install --force echolot=={__version__}`. "
                       if dig._RELEASE.fullmatch(__version__) else "")
            assert f"{upgrade}Or remove it: `pipx uninstall echolot`." in why if upgrade else \
                "Remove it: `pipx uninstall echolot`." in why, why
            dig._shell = shell_says("/opt/elsewhere/bin/echolot", __version__)
            assert dig.runs_own(claude, root) is None
            dig._shell = shell_says("/opt/elsewhere/bin/echolot")
            assert "an echolot that does not say its version" in (dig.runs_own(claude, root) or "")
            asked.clear()
            dig._shell = shell_says(str(root / "link"), "0.14.1")
            assert dig.runs_own(claude, root) is None and len(asked) == 1, asked
            dig._shell = shell_says("")
            assert (dig.runs_own(codex_, root) or "").startswith("Not yet: Codex runs commands in your login shell, "
                                                                 "and that shell has no `echolot` command")
            dig._shell = shell_says("alias echolot='python -m echolot'")
            assert "an alias or a function of your shell" in (dig.runs_own(claude, root) or "")
            dig._shell = lambda argv, cwd, env: None
            assert (dig.runs_own(claude, root) or "").startswith(
                "The page could not tell which `echolot` Claude Code would run: the login shell it runs commands in "
                f"did not answer within {dig.SHELL_S} s.")
            # Last of the reasons, and asked only where the caller asks it.
            dig._shell = shell_says("/opt/elsewhere/bin/echolot", "0.14.1")
            st = _dig_project(root, '["app/src/main"]')
            asked.clear()
            assert dig.why_not(root, st, [], claude) is None and asked == []
            assert dig.why_not(root, st, [], claude, shell=True) == dig.runs_own(claude, root)
        # The job puts the folder first, once.
        env = job._env({"path": ["/opt/own/bin"], "unset": []})
        parts = env["PATH"].split(os.pathsep)
        assert parts[0] == "/opt/own/bin" and parts.count("/opt/own/bin") == 1, env["PATH"]
        assert job.path_first(["/a"], os.pathsep.join(["/b", "/a", "/c"])) == os.pathsep.join(["/a", "/b", "/c"])
    finally:
        dig._shell, dig.own_bin = saved_shell, saved_bin


@logic("ui: Dig deeper's refusal where the agent's shell has no echolot names the file to add the line to, and "
       "the screen lays out each refusal's ways a line each, every command on a line of its own to copy")
def _(report):
    """Where the agent's login shell has no `echolot` at all, the refusal
    said only to put the page's folder first in PATH, while the one where
    another echolot is first named the line and which file of your home it
    goes at the end of (#1121). Both now say it the same way. And the
    screen before the start laid that refusal out as one paragraph, three
    ways and their commands in it, which at a phone's width broke inside a
    command (`pipx install --` / `force`): it is now a list, a way a line,
    each command alone with Copy beside it; the sentence is still the text
    where a place reads it as text (#1272).
    """
    import subprocess

    from . import dig
    from .pages import dig_page
    if os.name != "posix":
        return
    saved_shell, saved_bin = dig._shell, dig.own_bin
    try:
        with tempfile.TemporaryDirectory() as tmp:
            own = Path(tmp) / "venv" / "bin"
            dig.own_bin = lambda: own
            dig._shell = lambda argv, cwd, env: subprocess.CompletedProcess(argv, 0, f"{dig._AT}\n", "")
            codex = dig.Client(program="/bin/codex", key="codex")
            why = dig.runs_own(codex, Path(tmp))
            said, way = dig._first_in_path("Codex", dig.adapter("codex").shell(dig.LOOK))
            assert isinstance(why, dig.Ways) and why.endswith(f" {dig._up(said)}. Then come back.") \
                and why.ways == (dig.Way(dig._up(way.say), way.command, way.note),), why
            callout = dig_page._why_callout(why)
            assert ('<ul class="dig-ways one">' in callout) == bool(why.ways) and (
                way.command is None or 'data-copy="dig-way-0-0"' in callout), callout
    finally:
        dig._shell, dig.own_bin = saved_shell, saved_bin


@logic("ui: what scan read of the repository is kept between pages, and read again when a file it "
       "reads changes or a source comes or goes, not when a source is edited")
def _(report):
    """The start page ran `scan` at every view and once more for every
    press: on a repository of about a million lines that was 9.6 s of CPU
    idle and 88 s under load, and a page took up to two and a half minutes
    (#931). The reading is kept with a stamp of the tree and taken again when
    a build script, a manifest or the build code changes, or a source comes
    or goes. A source edited in an ordinary module does not change what
    `scan` says, and is the moment the page is opened again. Each page gets
    the facts as they were read, not as the page before left them.
    """
    import os
    from . import scan as scan_mod
    from . import scan_cache
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        main = root / "app" / "src" / "main"
        (main / "java").mkdir(parents=True)
        (main / "AndroidManifest.xml").write_text("<manifest/>", encoding="utf-8")
        (root / "app" / "build.gradle.kts").write_text("android {}\n", encoding="utf-8")
        screen = main / "java" / "Screen.kt"
        screen.write_text("class Screen\n", encoding="utf-8")
        read: list[Path] = []

        def describe(here: Path) -> scan_mod.Facts:
            read.append(here)
            return scan_mod.Facts(root=str(here), notes=["read"])
        kept = scan_cache.Kept(describe=describe, ask_devices=lambda facts: None)

        def later(path: Path) -> None:
            st = path.stat()
            os.utime(path, ns=(st.st_atime_ns, st.st_mtime_ns + 5_000_000_000))
        first = kept(root)
        first.notes.append("a page's own")
        assert kept(root).notes == ["read"] and len(read) == 1, (kept(root).notes, len(read))
        later(screen)
        kept(root)
        assert len(read) == 1, "a source edited read the repository again"
        later(root / "app" / "build.gradle.kts")
        kept(root)
        assert len(read) == 2, "a build script changed and the reading was kept"
        (main / "java" / "Feed.kt").write_text("class Feed\n", encoding="utf-8")
        kept(root)
        assert len(read) == 3, "a source came and the reading was kept"
        later(main / "AndroidManifest.xml")
        kept(root)
        assert len(read) == 4, "a manifest changed and the reading was kept"


@logic("ui: Refresh forgets what scan read of the repository and sends the browser to the start page")
def _(report):
    """Refresh says it reads everything anew. With the repository's reading
    kept between pages (#931) it has to forget that reading too, or a change
    the stamp does not see, a constant a benchmark names from another file,
    would stay unsaid until the server stops. A read that writes nothing."""
    from . import ready, scan_cache, ui
    from . import scan as scan_mod
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        kept = scan_cache.Kept(describe=lambda here: scan_mod.Facts(root=str(here)), ask_devices=lambda facts: None)
        site = ui.Site(project=root, config="echolot.yml", token="selftest", port=1,
                       src=ready.Sources(scan=kept, pick_device=lambda serial: "", kept=kept))
        kept(root)
        assert kept.reads == 1 and kept.read_at is not None
        reply = ui.answer(site, "GET", "/selftest/anew", {"Host": site.host})
        assert reply.status == 303 and dict(reply.headers).get("Location") == "/selftest/", (reply.status,
                                                                                            reply.headers)
        assert kept.read_at is None, "the reading was kept after Refresh"
        kept(root)
        assert kept.reads == 2, kept.reads
        assert not any(root.iterdir()), sorted(p.name for p in root.iterdir())


@logic("ui: a folder named on the start page is listed by the names of its recordings, and nothing in it "
       "is read but their heads")
def _(report):
    """Recordings made elsewhere had no way in from the page (#479). A look
    lists the folder one level deep and takes in only files whose names end
    in a recording's suffix: `collect`'s names say the scenario, a
    macrobenchmark's the test, and an iteration there twice is two sittings.
    A file nobody may read is listed all the same: its name and size are
    all a look takes. What a form names is held to a path."""
    from . import check as check_mod
    from . import elsewhere
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        folder = root / "ci"
        folder.mkdir()
        for name in ("coldStart_iter000.perfetto-trace", "coldStart_iter001.perfetto-trace",
                     "Startup_cold_iter000_2026-11-20-14-02-12.trace",
                     "Startup_cold_iter000_2026-11-08-09-30-01.trace",
                     "sent.pftrace", "notes.txt"):
            (folder / name).write_bytes(b"x")
        (folder / "coldStart_iter000.perfetto-trace").chmod(0)
        try:
            found = elsewhere.look(root, folder)
        finally:
            (folder / "coldStart_iter000.perfetto-trace").chmod(0o644)
        assert found.state == "found" and found.count == 5, (found.state, found.count)
        by = {g.key: g for g in found.groups}
        assert set(by) == {"coldStart", "Startup_cold", ""}, sorted(by)
        assert len(by["coldStart"].files) == 2 and not by["coldStart"].test
        assert by["Startup_cold"].test and by["Startup_cold"].repeats == [0], by["Startup_cold"]
        assert found.groups[-1].name is None, "names that say nothing come last"
        assert elsewhere.look(root, root / "missing").state == "missing"
        assert elsewhere.look(root, folder / "notes.txt").state == "file"
        assert elsewhere.asked(root, {"folder": "ci"}) == folder
        assert elsewhere.asked(root, {"folder": "  "}) is None
        for text in ("ci\nx", "ci\x00", "/" + "a" * elsewhere.PATH_CAP):
            try:
                elsewhere.asked(root, {"folder": text})
            except check_mod.Refusal as e:
                assert e.status == 400, e.status
            else:
                raise AssertionError(f"{text[:20]!r} was taken for a path")


@logic("ui: recordings from elsewhere are dated by their own clock, the date in a macrobenchmark's names or "
       "the wall clock at the trace's head, and by the files' time only where neither says, said as such")
def _(report):
    """A set copied this morning read as made 27 minutes ago when it was six
    weeks old (#1111): a look dated a group by its files' time, which is
    when a file came to this computer. A group is dated by its recordings'
    own clock: a macrobenchmark's names carry the date, and a trace carries
    the wall clock its tracing service started at in the clock snapshot at
    its head. The files' time is left for a group where none of them says,
    and the page says it is that."""
    import gzip
    from datetime import datetime
    from . import elsewhere, ready, tp
    weeks = time.time() - 42 * 86400
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        copied = root / "copied"
        copied.mkdir()
        for i in range(2):
            (copied / f"coldStart_iter{i:03d}.perfetto-trace").write_bytes(
                fixture.build(realtime_ns=int((weeks + i * 60) * 1e9)))
        group = elsewhere.look(root, copied).groups[0]
        assert not group.by_files and abs(group.newest - (weeks + 60)) < 1, (group.newest, weeks)
        said = elsewhere.group_text(group, ["coldStart"])
        assert "the newest made 42 days ago." in said and "files' time" not in said, said

        stamp = datetime.fromtimestamp(time.time() - 20 * 86400).strftime("%Y-%m-%d-%H-%M-%S")
        macro = root / "macro"
        macro.mkdir()
        (macro / f"Startup_cold_iter000_{stamp}.perfetto-trace").write_bytes(b"x")
        group = elsewhere.look(root, macro).groups[0]
        assert group.test and not group.by_files, group
        said = elsewhere.group_text(group, [])
        assert "the newest made 20 days ago." in said, said

        plain = root / "plain"
        plain.mkdir()
        (plain / "coldStart_iter000.perfetto-trace").write_bytes(b"x")
        gz = plain / "sent.pftrace"
        gz.write_bytes(gzip.compress(fixture.build(realtime_ns=int(weeks * 1e9))))
        os.utime(gz, (weeks, weeks))
        found = elsewhere.look(root, plain)
        by = {g.key: g for g in found.groups}
        assert by["coldStart"].by_files and by[""].by_files, found.groups
        said = elsewhere.group_text(by["coldStart"], ["coldStart"])
        assert f"the newest made {ready._ago(by['coldStart'].newest)} by the files' time." in said, said
        assert "42 days ago by the files' time" in elsewhere.group_text(by[""], []), "a gzip is not opened up"
        assert tp.wall_start(root / "missing.perfetto-trace") is None
        assert tp.wall_start(plain / "coldStart_iter000.perfetto-trace") is None
        assert abs(tp.wall_start(copied / "coldStart_iter000.perfetto-trace") - weeks) < 1e-3


@logic("ui: recordings read from a folder become a report of their own, by `analyze` alone, and the "
       "scenario's report is not touched")
def _(report):
    """Someone else's recordings read as the report of this project's
    scenario would stand beside this phone's runs in the next comparison
    (#479). Read them runs the one command a person would, `analyze` over
    the recordings chosen with `-o .echolot/out/elsewhere`: no `collect`, no
    `compare`, and the scenario's window by `--scenario` only where the
    config names several."""
    from . import elsewhere
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        folder = root.parent / (root.name + "-ci")
        folder.mkdir()
        try:
            for i in range(3):
                (folder / f"coldStart_iter{i:03d}.perfetto-trace").write_bytes(b"x")
            found = elsewhere.look(root, folder)
            group = found.groups[0]
            one = elsewhere.command(root, "echolot.yml", found, group, "coldStart", False)
            argv = one["argv"]
            assert argv[3] == "analyze" and argv[-3:] == ["--html", "-o", str(root / elsewhere.OUT)], argv
            assert argv[4:7] == [str(folder / f"coldStart_iter{i:03d}.perfetto-trace") for i in range(3)], argv
            assert "--scenario" not in argv and "collect" not in argv and "compare" not in argv, argv
            assert one["shown"].endswith("-c echolot.yml --html -o .echolot/out/elsewhere"), one["shown"]
            several = elsewhere.command(root, "echolot.yml", found, group, "feedScroll", True)["argv"]
            assert several[several.index("--scenario") + 1] == "feedScroll", several
            assert elsewhere.report_path(root) == root / ".echolot" / "out" / "elsewhere" / "report.json"
        finally:
            for f in folder.iterdir():
                f.unlink()
            folder.rmdir()


# --- the device to record on, and an emulator (#1390) -------------------------


@logic("ui: with several devices the Readiness card lists them by model, one Tab stop, and pressing one writes "
       "runner.device to local.yml, the phone's row passing on the next page with nothing to refresh")
def _(report):
    """The page used to name the serials and send the person to edit a file.
    A pick now writes the one line itself, held against the devices adb lists
    at the press, and the line reads it straight back. The start page draws
    the line as the phone's row of its Readiness card (#1458): red with More
    while none is picked, a tick once one is (#1490). The devices are a double
    here: adb is not asked."""
    from . import ready, runner, ui
    from . import scan as scan_mod
    attached = [{"serial": "EXAMPLE0001", "state": "device", "model": "Pixel_8"},
                {"serial": "emulator-5554", "state": "device", "model": "sdk_gphone64"}]

    def pick_device(serial):
        if serial:
            return serial
        raise runner.SeveralDevices([d["serial"] for d in attached])

    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        site = ui.Site(project=root, config="echolot.yml", token="selftest", port=1,
                       src=ready.Sources(scan=lambda here: scan_mod.Facts(root=str(here), devices=attached),
                                         pick_device=pick_device))
        page = ui.answer(site, "GET", "/selftest/", {"Host": site.host}).body
        # A list of one Tab stop, each device a button by its model, labelled by its model and serial; the row red.
        assert page.count('name="serial"') == 2 and 'aria-label="sdk_gphone64, serial emulator-5554, an emulator"' in page
        assert 'class="devs" role="group" aria-labelledby="device-found" data-rove>' in page, "one Tab stop"
        assert '<li class="rd" data-row="phone" data-tone="red"><details>' in page, "the phone's row, red, with More"
        assert 'class="dv-pick"' in page, "each device shows a radio's ring"
        line = ready.read(root, "echolot.yml", site.src)["ready"][1]
        assert line["tone"] == "red" and [d["serial"] for d in line["choice"]["devices"]] == [
            "EXAMPLE0001", "emulator-5554"], line
        assert [d["emulator"] for d in line["choice"]["devices"]] == [False, True], line["choice"]
        sent = {"Host": site.host, "Origin": site.origin, "Sec-Fetch-Site": "same-origin", "Content-Type": ui.FORM}
        refused = ui.answer(site, "POST", "/selftest/device", sent, b"serial=EXAMPLE9999")
        assert refused.status == 409 and not (root / "local.yml").exists(), refused.status
        reply = ui.answer(site, "POST", "/selftest/device", sent, b"serial=emulator-5554")
        assert reply.status == 303, (reply.status, reply.body[:300])
        assert (root / "local.yml").read_text(encoding="utf-8") == "runner:\n  device: emulator-5554\n"
        line = ready.read(root, "echolot.yml", site.src)["ready"][1]
        assert line["tone"] == "green" and line["emulator"] is True and line["choice"]["current"] == "emulator-5554", line
        page = ui.answer(site, "GET", "/selftest/", {"Host": site.host}).body
        assert 'value="emulator-5554" class="dv dv-emu" aria-pressed="true"' in page, "the device in force"
        assert '<li class="rd rd-tick" data-row="phone" data-tone="green">' in page \
            and 'class="rd-ok"' in page, "the phone is a tick once one is in force, the devices under the ticks"


@logic("ui: the Readiness card is All ready over a line of ticks where every line passes, and opens a row only for "
       "a line that does not, its sentence behind More; Refresh is an icon named for a screen reader")
def _(report):
    """The card used to draw three two-line rows and a text button whatever
    the lines said, 267 px high with everything green (#1490). A line that
    passes and says no more than its name is now a tick, its sentence kept
    for a screen reader; any other opens as a row ahead of the ticks."""
    from .pages import start_page
    from .words import Said

    def line(tone, lead, said, state):
        return {"tone": tone, "lead": lead, "text": said, "state": state}

    green = [line("green", "This computer", Said("ready.computer.ok", "is ready."), "ready"),
             line("green", "The phone", Said("ready.phone.connected", "is connected: Pixel_8.", device="Pixel_8"),
                  "ready"),
             line("green", "The app", Said("ready.app.ok", "can be measured on the `benchmark` build.",
                                          build="benchmark"), "ready")]
    view = {"ready": green}
    html = start_page._readiness(view, start_page.said_of(view), "/anew")
    assert '<h2 class="t-title" id="ready-h">All ready</h2>' in html, html
    assert html.count('class="rd rd-tick"') == 3 and "rd-row" not in html and "<details>" not in html, html
    assert '<p class="vh rd-says"><span class="vh">ready: </span><b>The phone</b> is connected: Pixel_8.</p>' in html
    assert '<a class="ib rd-again" href="/anew" aria-label="Refresh"' in html and "<svg" in html.split("rd-again")[1]
    gone = line("red", "The phone", Said("ready.phone.not_ready", "is not ready: adb sees no devices at all.",
                                         said="adb sees no devices at all."), "in the way")
    view = {"ready": [green[0], gone, green[2]]}
    html = start_page._readiness(view, start_page.said_of(view), "/anew")
    assert '<h2 class="t-title" id="ready-h">Readiness</h2>' in html, html
    rows = html.split('<li class="')[1:]
    assert [r.split('"')[0] + ":" + r.split('data-row="')[1].split('"')[0] for r in rows] == [
        "rd:phone", "rd rd-tick:computer", "rd rd-tick:app"], rows
    assert '<li class="rd" data-row="phone" data-tone="red"><details><summary class="rd-row">' in html
    assert '<span class="rd-go">More' in rows[0] and "is not ready: adb sees no devices at all." in rows[0]


@logic("an emulator: one line of local.yml changes and no other, a gradle round passes EMULATOR to the "
       "benchmark, and compare refuses its report against a phone's")
def _(report):
    from . import local_device, runner
    from . import main as cli
    text = "# this computer\ntoolchain:\n  tp_binary: /opt/tp\nrunner:\n  cooldown: true\n"
    assert local_device.with_device(text, "R58NB3P6X9M") == (
        "# this computer\ntoolchain:\n  tp_binary: /opt/tp\nrunner:\n  device: R58NB3P6X9M\n  cooldown: true\n")
    try:
        local_device.with_device("runner: {device: A}\n", "B")
        raise AssertionError("a flow mapping was rewritten")
    except local_device.Unwritten as e:
        assert e.reason == "by_hand" and e.line == 1, (e.reason, e.line)
    suppress = runner.SUPPRESS
    assert runner.suppress_emulator([f"{suppress}DEBUGGABLE"]) == ([f"{suppress}DEBUGGABLE,EMULATOR"], True)
    assert runner.suppress_emulator([f"{suppress}EMULATOR"]) == ([f"{suppress}EMULATOR"], False)
    emulator, phone = {"environment": {"emulator": True}}, {"environment": {"emulator": False}}
    try:
        cli._same_device_kind(emulator, phone, Path("a.json"), Path("b.json"))
        raise AssertionError("an emulator's report was compared against a phone's")
    except ConfigError as e:
        assert "a.json was recorded on an emulator, b.json on a phone" in str(e), str(e)
    cli._same_device_kind(emulator, dict(emulator), Path("a.json"), Path("b.json"))
    cli._same_device_kind({}, phone, Path("a.json"), Path("b.json"))


# --- the run ---------------------------------------------------------------

# The trace_processor this self-check is checking: what `doctor
# --tp-binary` or `toolchain.tp_binary` named, set by `run` for the length of
# the run, and None for the pinned build. Only the main report was given it,
# so seventeen of the eighteen trace sessions ran the pin: vouching for a
# binary they never started, or failing where the pin has no build for the
# machine — which is when a person is told to name a binary in the first
# place.
_binary: str | None = None


def _analyze(trace, cfg: Config, **kwargs) -> dict:
    """`analyze_trace` on the binary this run is checking. Every trace a check
    opens goes through here."""
    from .analyze import analyze_trace
    return analyze_trace(trace, cfg, _binary, **kwargs)


def build_report(tp_binary: str | None = None, sampling: str | None = None) -> dict:
    """Builds the fixture into a temp file and runs the detectors over it.

    `sampling` is `fixture.build`'s: the same trace with a callstack sampler
    behind it, for the checks that are about one.
    """
    from .analyze import analyze_trace

    with tempfile.TemporaryDirectory() as tmp:
        trace = Path(tmp) / "fixture.perfetto-trace"
        trace.write_bytes(fixture.build(sampling=sampling))
        return analyze_trace(trace, Config(FIXTURE_CONFIG), tp_binary or _binary)


def sampled_report() -> dict:
    """The fixture with a callstack sampler behind it, analysed once a process
    for each binary.

    Several checks read it, and building it for each would run trace_processor
    again in every `doctor`. None of them writes to it.
    """
    return _sampled(_binary)


@functools.lru_cache(maxsize=2)
def _sampled(binary: str | None) -> dict:
    return build_report(binary, sampling="arrived")


def pool_report() -> dict:
    """`fixture.pool` analysed once a process for each binary, for the checks
    that read it. None of them writes to it."""
    return _pooled(_binary)


@functools.lru_cache(maxsize=2)
def _pooled(binary: str | None) -> dict:
    from .analyze import analyze_trace
    with tempfile.TemporaryDirectory() as tmp:
        trace = Path(tmp) / "pool.perfetto-trace"
        trace.write_bytes(fixture.pool())
        return analyze_trace(trace, Config(FIXTURE_CONFIG), binary)


def minified_report(mapping: str, sampling: str = "minified") -> dict:
    """The sampled fixture from a minified build, analysed with `mapping` as its mapping.txt.

    `sampling="benchmark"` is that build installed under a suffix (`fixture.BENCHMARK`).
    """
    with tempfile.TemporaryDirectory() as tmp:
        trace = Path(tmp) / "fixture.perfetto-trace"
        trace.write_bytes(fixture.build(sampling=sampling))
        path = Path(tmp) / "mapping.txt"
        path.write_text(mapping, encoding="utf-8")
        project = {**FIXTURE_CONFIG["project"], "mapping": str(path)}
        return _analyze(trace, Config({**FIXTURE_CONFIG, "project": project}))


def _where(e: BaseException) -> str:
    """`at selftest.py:412` — the line the check gave up on.

    The check's own line, and where it was raised beside it when that is
    somewhere else. The deepest frame alone named a library file —
    `decoder.py:361` — and the check's line was nowhere in the message.
    """
    import traceback
    frames = traceback.extract_tb(e.__traceback__)
    if not frames:
        return ""
    here = Path(__file__).name
    deepest = frames[-1]
    ours = next((f for f in reversed(frames) if Path(f.filename).name == here), deepest)
    where = f" at {Path(ours.filename).name}:{ours.lineno}"
    if ours is not deepest:
        where += f" (raised in {Path(deepest.filename).name}:{deepest.lineno})"
    return where


def _why(e: BaseException) -> str:
    """Why a check did not pass, in a sentence that says which kind of not.

    An AssertionError is the claim failing: the pipeline computed something
    other than what the fixture plants, which is the whole point of the
    check. Anything else is the check itself breaking — a KeyError over a
    renamed field, an OSError on a temp directory — and that is a different
    problem with a different fix, so it does not get to wear the first one's
    words.
    """
    if isinstance(e, AssertionError):
        # A bare `assert x in y` raises with no message at all, and `str(e)`
        # is then the empty string — which the caller's `if why` reads as
        # "this one passed". doctor reported 65 of 65 while a check was
        # failing, for as long as that stood.
        return str(e) or f"assertion failed{_where(e)}"
    return f"the check itself raised {type(e).__name__}{_where(e)}: {e}"


# What the person's environment names that a check's own stand-ins must not
# hear: adb's device, which `collect` and gradle take before the devices a
# check fakes. Anyone with two devices attached exports it, and a check that
# fakes `adb devices` then drove the real phone's serial and failed (#1120).
THEIRS = ("ANDROID_SERIAL",)


@contextlib.contextmanager
def own_environment():
    """The checks run without `THEIRS`, which is put back as it was after:
    a self-check holds echolot to itself, whatever shell it is run from."""
    saved = {name: os.environ.pop(name) for name in THEIRS if name in os.environ}
    try:
        yield
    finally:
        for name in THEIRS:
            os.environ.pop(name, None)
        os.environ.update(saved)


@logic("runs-for: a comparison estimate uses the set's spread and needs four runs")
def _runs_for_check(_report):
    from . import main, stats

    values = [100.0, 120.0, 180.0, 200.0, 220.0]
    reach = stats.resolves(values)
    report = {"window": {"values": values}, "detectors": [{
        "id": "main_thread_block", "rows": [{
            "location": "work", "self_ms": 180.0,
            "spread": {"self_ms": {"values": values, "resolves_ms": reach}},
        }],
    }]}
    needed = stats.runs_needed(len(values), len(values), reach, 50.0)
    text = main._runs_for(report, 50.0)
    assert f"Scenario window: about {needed} runs a side." in text, text
    assert (f"main_thread_block / work (self_ms): about {needed} runs a side "
            "(counting runs where this row was found)." in text), text
    report["window"]["values"] = values[:3]
    text = main._runs_for(report, 50.0)
    assert "too few runs" in text and "\n" not in text, text


@logic("install line: a device named to record on goes in front as ANDROID_SERIAL, so Gradle installs on it "
       "alone; with none named the line is as it was")
def _install_pinned_check(_report):
    import os
    from unittest import mock

    from . import render, runner

    class Named:
        def __init__(self, serial):
            self.serial = serial

        def value(self, key):
            assert key is runner.DEVICE, key
            return self.serial

    with mock.patch.dict(os.environ, {}, clear=False):
        os.environ.pop("ANDROID_SERIAL", None)
        assert runner.named_device(Named("EXAMPLE0001")) == "EXAMPLE0001"
        assert runner.named_device(Named("EXAMPLE0001"), "EXAMPLE0002") == "EXAMPLE0002"
        assert runner.named_device(Named(None)) is None
        os.environ["ANDROID_SERIAL"] = "EXAMPLE0003"
        assert runner.named_device(Named(None)) == "EXAMPLE0003"
    said = render.install_command([":app:installRelease"], device="EXAMPLE0001")
    assert said == ("`ANDROID_SERIAL=EXAMPLE0001 ./gradlew :app:installRelease` "
                    f"({runner.PINNED_SAID})"), said
    plain = render.install_command([":app:installRelease"])
    assert plain == "`./gradlew :app:installRelease`", plain


@logic("ui: the dashboard puts a project with a report on disk into report_ok, or regress where the "
       "report's launch is over its limit")
def _dash_report_check(_report):
    from .pages import dash

    phone = {"kind": "phone", "tone": "green"}
    view = {"ready": [{"tone": "green"}, phone, {"tone": "green"}], "next": {"kind": "collect"},
            "investigations": []}
    offer = {"why": None, "choices": [{"name": "coldStart", "chosen": True, "do": "record", "why": None}]}

    def report(level):
        return [{"key": None, "scenario": "coldStart", "path": "report.json",
                 "verdict": {"level": level, "budget_ms": 500, "ratio": 1.2}}]

    for level, want in (("fine", dash.REPORT_OK), ("worth_a_look", dash.REPORT_OK),
                        ("needs_attention", dash.REGRESS)):
        # Whether or not the page's last run made it, and with the phone gone.
        for run in (None, {"status": "done", "report": True, "rows": []}):
            for tone in ("green", "red"):
                phone["tone"] = tone
                out = dash.layout(view, {"offer": offer, "run": run}, None, None, report(level))
                assert out.state == want, (level, run, tone, out.state)
                took = out.kpis[0]
                assert took.key == "dash.kpi.took.run" and abs(took.value - 600) < 1e-6, out.kpis
    # A file that is there and does not read is no report: the page is ready.
    unread = [{"key": None, "scenario": "coldStart", "path": None, "verdict": None}]
    phone["tone"] = "green"
    out = dash.layout(view, {"offer": offer, "run": None}, None, None, unread)
    assert out.state == dash.READY, out.state


@check("ui: the dashboard's Launches card says the report's fastest, median and slowest launch in the unit "
       "of the head's time, one digit more where two would read alike, and how its main thread spent the window")
def _(report):
    """The card beside the checks of a report (#1505): the start page put
    the launch-count form there, and no figure of the launches. The fixture's
    report is made three launches here, its main thread as trace_processor
    read it, and read back as the start page reads a report on disk."""
    import json
    from . import plain, ready, state
    from .pages import dash, i18n, start_page
    w = report["window"]
    low, mid, high = w["duration_ms"] - 40, w["duration_ms"], w["duration_ms"] + 260
    rep = plain.annotate({**report, "budget_ms": 2000.0, "runs": 3, "traces": ["a", "b", "c"],
                          "window": {**w, "duration_ms_min": low, "duration_ms_max": high}})
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp) / "report.json"
        path.write_text(json.dumps(rep), encoding="utf-8")
        latest = ready.latest({"project": Path(tmp), "config": None, "report": state._report(path)})
    assert latest[0]["spread"] == [("fastest", low), ("median", mid), ("slowest", high)], latest[0].get("spread")
    view = {"ready": [], "next": {"kind": "collect"}, "investigations": []}
    offer = {"why": None, "choices": [{"name": "coldStart", "chosen": True, "do": "record", "why": None}]}
    out = dash.layout(view, {"offer": offer, "run": None}, None, None, latest)
    assert out.state == dash.REPORT_OK and "launches" in out.cards.right and "check" in out.cards.wide, out
    with i18n.use("en"):
        card = start_page._spread_card(latest[0], out.kpis)
        head = start_page._kpi_values(out.kpis)[0]
    said = re.findall(r'<li class="ln-c[^"]*"><span>(\w+)</span><b>([\d.]+) (s|ms)</b></li>', card)
    assert [x[0] for x in said] == ["fastest", "median", "slowest"], card
    # The head's unit; its digits would read the fastest as the median, "1.0 · 1.0 · 1.3 s",
    # so all three take one more and the spread stays (#1522), the median still the head's.
    assert {x[2] for x in said} == {head.split(" ")[1]} and len({x[1] for x in said}) == 3, (said, head)
    assert {len(x[1].partition(".")[2]) for x in said} == {len(head.split(" ")[0].partition(".")[2]) + 1}, \
        (said, head)
    assert f"{float(said[1][1]):.{len(head.split(' ')[0].partition('.')[2])}f} {said[1][2]}" == head, (said, head)
    # The key in one unit, the largest time's: no "88 ms" beside "0.8 s".
    units = re.findall(r'</i>[^<]*<b>[\d.]+ (s|ms)</b></li>', card)
    assert len(set(units)) == 1, units
    # The launches and the limit are the figures': the card says neither again.
    assert 'class="ln-sub"' not in card, card
    with i18n.use("en"):
        alone = start_page._spread_card(latest[0], ())
    assert '<p class="ln-sub">3 launches · limit 2.0 s</p>' in alone, alone
    budget = w["main_thread"]
    keyed = re.findall(r'<i class="ln-sw (ln-\w+)"></i>', card)
    assert keyed == [cls for k, cls in start_page._STATES if budget.get(k)], (keyed, budget)
    assert 'role="img" aria-label="How the main thread spent the 1.0 s"' in card, card


@logic("ui: the dashboard's head names the step that sets a project up: echolot's files to bring up to date, "
       "echolot to upgrade or the config to fix, and the project to set up only where it has no config yet")
def _dash_setup_head_check(_report):
    from .pages import dash

    ready = [{"tone": "green"}, {"kind": "phone", "tone": "green"}, {"tone": "green"}]
    offer = {"why": None, "choices": [{"name": "coldStart", "chosen": True, "do": "record", "why": None}]}
    report = [{"key": None, "scenario": "coldStart", "path": "report.json",
               "verdict": {"level": "fine", "budget_ms": 500, "ratio": 0.5}}]
    for step, head in (({"kind": "init", "older": True}, "dash.head.update"),
                       ({"kind": "upgrade"}, "dash.head.upgrade"),
                       ({"kind": "fix-config"}, "dash.head.fix_config")):
        view = {"ready": ready, "next": step, "investigations": []}
        out = dash.layout(view, {"offer": offer, "run": None}, None, None, report)
        assert (out.state, out.headline.key) == (dash.SETUP, head), (step, out.headline)
        # The step is made elsewhere: no Set it up to press.
        assert out.primary.target == "refresh", (step, out.primary)
    # No config yet: the page offers to set the project up.
    view = {"ready": ready, "next": {"kind": "setup"}, "investigations": []}
    out = dash.layout(view, None, {"state": "offer"}, None, [])
    assert (out.headline.key, out.primary.target) == ("dash.head.setup", "setup"), out


@logic("ui: Check computer runs doctor's checks for the project and answers with a row for each that failed, "
       "what it said behind a fold")
def _ui_check_computer_check(_report):
    """The route of the card `dash.PC_FAILED` draws (#1469): it runs the
    checks the way the site runs `doctor`'s (`Site.doctor`, here a stub) for
    the project, the config and the trace_processor the server was given,
    and its rows are the checks that failed: none for one that passed or
    that this machine did not let run. A press with script off runs them
    and goes back to the start page; one where all passed says so."""
    from . import ready, ui
    from .main import NOT_RUN
    asked: list[tuple] = []
    results = [("frames are counted", None), ("the launch window", "expected 312 ms, got 298 ms"),
               ("a check this machine skips", SKIPPED + "not here")]

    def checks(project, config, tp_binary):
        asked.append((project, config, tp_binary))
        return results

    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        site = ui.Site(project=root, config="echolot.yml", token="selftest", port=1, tp_binary="/opt/tp",
                       src=ready.Sources(scan=lambda here: None, pick_device=lambda serial: ""), doctor=checks)
        sent = {"Host": site.host, "Origin": site.origin, "Sec-Fetch-Site": "same-origin", "Content-Type": ui.FORM}
        reply = ui.answer(site, "POST", "/selftest/doctor", sent, b"rows=1")
        assert reply.status == 200, (reply.status, reply.body[:300])
        assert asked == [(root, "echolot.yml", "/opt/tp")], asked
        assert reply.body.count("<li>") == 1 and "<b>the launch window</b>" in reply.body, reply.body
        assert '<details class="tg">' in reply.body and "expected 312 ms, got 298 ms</pre>" in reply.body, reply.body
        assert "frames are counted" not in reply.body and "this machine skips" not in reply.body, reply.body
        # A self-check that did not run is a row of its own, with the reason.
        results[:] = [(NOT_RUN, "no trace_processor here")]
        reply = ui.answer(site, "POST", "/selftest/doctor", sent, b"rows=1")
        assert reply.body.count("<li>") == 1 and "no trace_processor here</pre>" in reply.body, reply.body
        # All passed: no row, and Refresh, for the rest of the page.
        results[:] = [("frames are counted", None)]
        reply = ui.answer(site, "POST", "/selftest/doctor", sent, b"rows=1")
        assert "<li>" not in reply.body and 'href="/selftest/anew"' in reply.body, reply.body
        # With script off the form is sent as it is, and the page comes back.
        reply = ui.answer(site, "POST", "/selftest/doctor", sent, b"")
        assert reply.status == 303 and dict(reply.headers).get("Location") == "/selftest/", reply
        assert len(asked) == 4, asked


@logic("ui: the start page's head holds its one primary button, the press of the form in its card, and each part "
       "of the page stands once in the grid, at the first card that names it; its figures read as the verdict's")
def _dash_head_check(_report):
    from .pages import dash, start_page

    def link(name, **_):
        return f"/{name}"

    lay = dash.Layout(dash.READY, dash.Headline("dash.head.ready", {}), dash.Primary("dash.primary.check", "check"),
                      (), dash.Cards(("check", "scenarios"), ("ready",)), frozenset())
    button, id_ = start_page._primary(lay, link, None, {"check"})
    assert id_ == "check-go" and 'form="check-form"' in button and "btn primary" in button, button
    # With no form drawn, nothing on the page can make the press: no button.
    button, id_ = start_page._primary(lay, link, None, set())
    assert (button, id_) == ("", None), button
    # Stop sends nothing but itself: a form of its own, to the route's address.
    stop = dash.Layout(dash.RECORDING, dash.Headline("dash.head.running", {}),
                       dash.Primary("dash.primary.stop", "check-stop"), (), dash.Cards(("run",)), frozenset())
    button, id_ = start_page._primary(stop, link, None, {"check"})
    assert id_ == "dash-go" and 'action="/check-stop"' in button and "disabled" not in button, button
    parts = {"check": "<i>check</i>", "ready": "<i>ready</i>", "reports": "<i>reports</i>", "next": "<i>next</i>",
             "dig": ""}
    grid = start_page._grid(lay.cards, parts, "")
    assert all(grid.count(parts[name]) == 1 for name in ("check", "reports", "ready")), grid
    order = [grid.index(parts[name]) for name in ("check", "reports", "ready")]
    assert order == sorted(order) and 'class="dash-cols"' in grid, grid
    # The figures say a time and its limit as the verdict does: seconds from
    # 100 ms on, milliseconds under, and a count as it is.
    kpis = (dash.Kpi("dash.kpi.took.launch", 1919.4, "took"), dash.Kpi("dash.kpi.limit", 500, "limit"),
            dash.Kpi("dash.kpi.attention", 3))
    assert start_page._kpi_values(kpis) == ["1.9 s", "0.5 s", "3"], start_page._kpi_values(kpis)
    kpis = (dash.Kpi("dash.kpi.took.run", 61.6, "took"), dash.Kpi("dash.kpi.limit", 80, "limit"))
    assert start_page._kpi_values(kpis) == ["62 ms", "80 ms"], start_page._kpi_values(kpis)
    # A time and its limit are in one unit, the limit's, at one precision:
    # never "1005 ms" or "620 ms" beside "0.5 s", never "1.21 s" beside "2.0 s".
    for took, limit, said in ((1005, 300, ["1.0 s", "0.3 s"]), (620, 500, ["0.6 s", "0.5 s"]),
                              (1209.6, 2000, ["1.2 s", "2.0 s"]), (1919.4, 500, ["1.9 s", "0.5 s"])):
        kpis = (dash.Kpi("dash.kpi.took.launch", took, "took"), dash.Kpi("dash.kpi.limit", limit, "limit"))
        assert start_page._kpi_values(kpis) == said, (took, limit, start_page._kpi_values(kpis))
    # One digit more only where the time would read as its limit and is not.
    kpis = (dash.Kpi("dash.kpi.took.launch", 520, "took"), dash.Kpi("dash.kpi.limit", 500, "limit"))
    assert start_page._kpi_values(kpis) == ["0.52 s", "0.50 s"], start_page._kpi_values(kpis)
    # With no limit, the time as `plain` says it.
    kpis = (dash.Kpi("dash.kpi.took.launch", 1209.6, "took"), dash.Kpi("dash.kpi.took.run", 61.6, "took"))
    assert [start_page._kpi_values(kpis[i:i + 1])[0] for i in (0, 1)] == ["1.2 s", "62 ms"], kpis


@logic("ui: a time under a minute ago is \"just now\" in every language, from a minute on it is counted")
def _just_now_check(_report):
    """#1534: right after a run the line under the start page's head said
    "0 seconds ago"."""
    import time

    from . import ready
    from .pages import i18n

    now = time.time()
    said = ready._ago(now)
    assert said == "just now" and i18n.said(said, "ru") == "только что", said
    assert ready._ago(now - 59) == "just now"
    assert ready._ago(now - 75) == "75 seconds ago" and i18n.said(ready._ago(now - 75), "ru") == "75 секунд назад"
    assert ready._ago(now - 600) == "10 minutes ago"
    assert ready._ago(None) is None


@logic("ui: a report's head is the time it judges with its unit, the line under it how that stands to the limit and "
       "when, never the app, the scenario or a figure; four figures, the pill in the verdict's words, an icon on the "
       "primary but Set it up, no skip link to a button that is off, and no button where nothing can press it")
def _dash_report_head_check(_report):
    from .pages import dash, start_page
    from .pages.i18n import use

    view = {"name": "com.example.app", "scenario": "coldStart", "ready": [{"kind": "phone", "tone": "green"}],
            "next": {"kind": "collect"}, "investigations": []}
    rep = {"key": None, "scenario": "coldStart", "path": "report.json", "noun": "launch", "took_ms": 1209.6,
           "runs": 5, "attention": 1, "at": "2 hours ago", "verdict": {"level": "fine", "budget_ms": 2000, "ratio": .6}}
    check = {"offer": {"why": None, "choices": [{"name": "coldStart", "chosen": True, "do": "record"}]}, "run": None}
    with use("en"):
        for level, state, ratio, against in (("fine", dash.REPORT_OK, .6, "60% of the limit"),
                                             ("needs_attention", dash.REGRESS, 3.8, "3.8 times as long as the limit")):
            rep["verdict"].update(level=level, ratio=ratio)
            lay = dash.layout(view, check, None, None, [rep])
            assert lay.state == state, lay.state
            head = start_page._headline(lay, {})
            assert head == "coldStart — 1.2 s", head
            assert start_page._headline(lay, {"coldStart": "Cold start"}) == "Cold start — 1.2 s"
            sub = start_page._subtitle(lay, {**view, "latest": [rep]}, check)
            assert sub == [against, "2 hours ago"], sub
            kpis = start_page._kpis(lay.kpis)
            pill = "Within the limit" if level == "fine" else "Over the limit"
            assert kpis.count('class="dash-kpi"') == 4 and f">{pill}<" in kpis, kpis
        # A project ready to check says what a press makes, not the crumb.
        check["offer"]["choices"][0].update(counted=True, launches=5)
        lay = dash.layout(view, check, None, None, [])
        assert start_page._subtitle(lay, view, check) == ["5 launches to record"], start_page._subtitle(lay, view, check)

        def link(name, **_):
            return f"/{name}"
        button, go = start_page._primary(lay, link, None, {"check"})
        assert go == "check-go" and button.index("<svg") < button.index("Check the app"), button
        # A form's button that is off now, which its card's script turns on:
        # there, and no id for a skip link to lead to.
        check["offer"]["why"] = "check.why.phone"
        lay = dash.layout(view, check, None, None, [])
        button, go = start_page._primary(lay, link, None, {"check"})
        assert go is None and "disabled" in button and "<svg" in button, button
        # Nothing on the page can make it (setting up runs, a Stop pressed
        # already): no button at all, the headline names the step.
        for off in (dash.Primary("dash.primary.setup", None, False), dash.Primary("dash.primary.stop", "check-stop", False)):
            lay = dash.Layout(dash.SETUP, dash.Headline("dash.head.setup", {}), off, (), dash.Cards(), frozenset())
            assert start_page._primary(lay, link, None, set()) == ("", None), off
        # Set it up is a word alone.
        setup = dash.Layout(dash.SETUP, dash.Headline("dash.head.setup", {}), dash.Primary("dash.primary.setup", "setup"),
                            (), dash.Cards(), frozenset())
        button, go = start_page._primary(setup, link, None, {"setup"})
        assert go == "setup-go" and "<svg" not in button and "Set it up" in button, button


@logic("ui: a check's name, why and clean line are said in the page's language where they are its header's words, "
       "and the header's English everywhere else")
def _detector_words_check(_report):
    """#1528: the names of the checks stayed English on a Russian page,
    read from each detector's header. The catalogs hold them now, and a
    page asks for one where the report's text is the header's own."""
    from . import plain
    from .pages import i18n
    title, why, clean = plain.shipped_texts()["anr"]
    with i18n.use("ru"):
        assert i18n.detector("anr", "title", title) == "Зависания, которые записала система"
        assert i18n.detector("anr", "why", why).startswith("Когда приложение перестаёт отвечать"), why
        assert i18n.detector("anr", "clean", clean).startswith("За время записи система"), clean
        # A text the reading made of its own, or a header a newer version
        # wrote, is not the message's: it stays as the report says it.
        assert i18n.detector("frame_jank", "clean", plain.NONE_DRAWN) == plain.NONE_DRAWN
        assert i18n.detector("anr", "title", "Freezes") == "Freezes"
        assert i18n.detector("not_shipped", "title", "A newer check") == "A newer check"
        assert i18n.detector("anr", "title", "") == ""
    with i18n.use("en"):
        assert i18n.detector("anr", "title", title) is title


@logic("ui: the start page draws only the cards its layout names, keeps Check again in every state with a report, "
       "opens All settings from the gear with Readiness in it where no card has it, says the note before a first "
       "check and each line of the setup card in one line, and draws the self-check as the card's rows")
def _dash_only_its_cards_check(_report):
    """#1504: a part no card of `dash.layout` named followed the grid, as
    wide as both columns, and All settings followed that: `setup` was 2457
    px tall at 1440. Now a part no card names is not drawn. The answer has
    no Check card, so the head's Check again is a form of its own that sends
    the choice the page is about; off, it says why. A report over its limit
    has Dig deeper at its head and Check again beside it. All settings is a
    drawer the gear opens, the Readiness card first in it where the state
    draws none, and the note before a first check keeps one line, the rest
    behind More. So does the setup card: the question, the app, the limit
    and the line of the button, each a line. The self-check is the rows of
    its card, no tile with an icon inside it."""
    from .pages import dash, doctor_page, kit, setup_page, start_page

    def link(name, **_):
        return f"/{name}"

    cards = dash.Cards(("setup",), ("ready",))
    parts = {"setup": "<i>setup</i>", "ready": "<i>ready</i>", "check": "<i>check</i>", "reports": "<i>reports</i>",
             "investigations": "<i>investigations</i>", "dig": "", "next": ""}
    grid = start_page._grid(cards, parts, "")
    assert re.findall(r"<i>(\w+)</i>", grid) == ["setup", "ready"], grid
    assert [card for column in start_page.drawn_parts(cards, parts) for card, _ in column] == ["setup", "ready"]
    # Nothing on the left: the right takes its place, as one column.
    grid = start_page._grid(dash.Cards(("causes",), ("investigation",)), parts, "")
    assert 'class="dash-cols one"' in grid and grid.count("dash-col\"") == 1 and "<i>investigations</i>" in grid, grid
    answer = dash.Layout(dash.ANSWER, dash.Headline("dash.head.answer", {}),
                         dash.Primary("dash.primary.check_again", "check"), (),
                         dash.Cards(("causes",), ("investigation",)), frozenset())
    chosen = {"do": "record", "name": "coldStart", "asks": True, "launches": 5}
    button, id_ = start_page._primary(answer, link, None, set(), chosen)
    assert id_ == "dash-go" and 'action="/check"' in button and "disabled" not in button, button
    assert ('name="what" value="record:coldStart"' in button and 'name="launches" value="5"' in button), button
    button, _ = start_page._primary(answer, link, None, set(), {**chosen, "do": "read", "asks": False})
    assert 'value="read:coldStart"' in button and "launches" not in button, button
    off = dataclasses.replace(answer, primary=dash.Primary("dash.primary.check_again", "check", False))
    button, _ = start_page._primary(off, link, None, set(), chosen, "Not now: an investigation is open.")
    assert 'title="Not now: an investigation is open." disabled' in button and 'action="/check"' in button, button
    # Over the limit, the head's one press digs; Check again is the Check card's.
    view = {"name": "com.example.app", "scenario": "coldStart", "ready": [], "next": None, "investigations": []}
    offer = {"why": None, "choices": [{"name": "coldStart", "chosen": True, "do": "record"}]}
    over = {"key": None, "scenario": "coldStart", "path": "report.json", "noun": "launch", "took_ms": 1900.0,
            "verdict": {"level": "needs_attention", "budget_ms": 500, "ratio": 3.8}}
    regress = dash.layout(view, {"offer": offer, "run": None}, None, None, [over])
    assert regress.state == dash.REGRESS and regress.primary.target == "dig-ask" and "check" in regress.cards.wide
    settings = start_page._settings({"settings": [], "behind": [], "project": "/work/app"})
    assert settings.startswith('<!--drawer--><div class="drawer" id="settings"') and "<details" not in settings, settings
    settings = start_page._settings({"settings": [], "behind": [], "project": "/work/app"}, ready="<i>ready</i>")
    assert settings.index("<i>ready</i>") < settings.index("small sub measure"), "Readiness comes first"
    bar = kit.topbar(["com.example.app"], [("start", "Overview", "/t/", True)])
    assert 'href="/t/#settings" id="settings-at"' in bar, bar
    note = setup_page._first("Before the first check, `com.example.app` has to be on the phone.",
                             "project_setup.first.install")
    page, drawer = note.split("<!--drawer-->")
    assert "Install the build to measure on the phone first." in page and 'href="#more-first"' in page, page
    assert "has to be on the phone" not in page and "has to be on the phone" in drawer, drawer
    found = {"choices": [{"name": "launch", "title": "How the app opens", "text": "From the tap to the first screen.",
                          "checked": True, "config": "scenario: coldStart"}],
             "package": "com.example.app", "script": "app/build.gradle.kts", "noted": [], "limit": (0.1, 60.0),
             "hint": "Writes echolot.yml.", "writes": [], "init": True,
             "other": {"text": "Something else?", "command": "echolot init"}}
    offer = setup_page._offer(found, "/setup")
    drawer = "".join(kit._DRAWN.findall(offer))
    card = kit._DRAWN.sub("", offer)
    assert 'href="#more-setup"' in card and "Is this your app?" not in card and 'id="setup-other"' not in card, card
    assert ('<b>com.example.app</b> <code>app/build.gradle.kts</code>' in card and 'id="limit"' in card
            and 'id="setup-hint"' in card), card
    assert ("Is this your app?" in drawer and 'id="limit-h"' in drawer and 'id="setup-writes"' in drawer
            and 'id="setup-other"' in drawer), drawer
    doctor = doctor_page.pc_failed({"last_doctor": {"facts": {"failed": ["frame_jank"]}}}, {"kind": "doctor"}, link)
    assert doctor and 'class="ic"' not in doctor["html"] and '<div class="rd-head"><h2 class="t-title">' in doctor["html"]


@logic("ui: while a check records, the line under the head counts the launch under way, or a round's launches "
       "recorded, and the run's card counts it no more and has no button of its own")
def _dash_run_card_check(_report):
    from .pages import dash, start_page

    rows = [{"launch": 1, "state": "done", "part": 1.0}, {"launch": 2, "state": "now", "part": 0.4},
            {"launch": 3, "state": "wait", "part": 0.0}]
    assert dash.recording_numbers(rows) == {"launch": 2, "n": 3}, dash.recording_numbers(rows)
    assert start_page._recording_sub(dash.recording_numbers(rows)) == "Launch 2 of 3"
    # Between launches, the one last recorded; a round, its launches written.
    between = [dict(r, state="done") if r["launch"] < 3 else r for r in rows]
    assert dash.recording_numbers(between) == {"launch": 2, "n": 3}, dash.recording_numbers(between)
    round_ = [{"round": "startup", "state": "now", "cells": {"of": 20, "done": 7}}]
    assert start_page._recording_sub(dash.recording_numbers(round_)) == "7 of 20 launches recorded", round_
    assert dash.recording_numbers(()) == {} and start_page._recording_sub({}) == ""
    cells = start_page._cells(rows, None)
    assert [c.split('"')[1] for c in cells.split("<li class=")[1:]] == ["done", "now", "wait"], cells
    assert "Launch 2 of 3" not in cells and "btn primary" not in cells, cells
    # While it runs, the Check card has nothing to show for one scenario
    # with no fold for recordings from elsewhere: no card at all.
    going = {"offer": {"choices": [{"what": "record:coldStart"}]}, "run": {"status": "running"}}
    assert start_page._check(going, {}, lambda name, **_: f"/{name}") == ""


@logic("ui: beside Launches the columns' last cards grow to end level, and what they hold keeps its own height at "
       "the card's top, so the Launches card's cells do not stretch (#1518)")
def _launches_cells_check(_report):
    import re as re_

    from .pages import kit

    css = kit.asset("start.css")
    grows = re_.search(r'\.dash-cols\.level:has\(\[data-card="launches"\]\) > \.dash-col > \.dash-card:last-child '
                       r'\{([^}]*)\}', css)
    assert grows and "flex-grow: 1" in grows.group(1), "the last cards grow"
    assert "align-content: start" in grows.group(1), grows.group(1)


@logic("ui: beside Launches the columns end level only where their own ends are at most 64 px apart: the stretch "
       "is the `level` grid's, which start.js sets after measuring them, so with script off no card stretches (#1520)")
def _side_card_gap_check(_report):
    import re as re_

    from .pages import kit

    css, js = kit.asset("start.css"), kit.asset("base.js")
    stretched = re_.findall(r'([^{}\n]*)\{[^}]*(?:align-items: stretch|flex-grow: 1)[^}]*\}', css)
    beside = [sel.strip() for sel in stretched if 'data-card="launches"' in sel]
    assert beside and all(sel.startswith(".dash-cols.level") for sel in beside), beside
    assert re_.search(r"var NEAR = 64;", js), "base.js measures against 64 px"
    assert "classList.toggle('level'" in js, "and sets the grid's level"
    assert "[data-level]" in js, "on the grids that name their columns"


@logic("ui: the report's side column ends level with its tiles only where the two nearly do, 64 px or less, as the "
       "start page's columns: further apart each keeps its own height (#1531)")
def _report_side_gap_check(_report):
    from .pages import kit, report_page

    page = report_page.render(_report)
    assert '<section class="checks"' in page and 'data-level=".c-side, .grid"' in page, "the checks name their columns"
    css = kit.asset("tiles.css")
    assert ".checks { display: grid; grid-template-columns: repeat(3, minmax(0, 1fr)); gap: var(--s5); align-items: start; }" in css
    assert ".checks.level { align-items: stretch; }" in css


@logic("report: the head, the limit, the launches and the main thread's key say the launch's times as the start page "
       "does, in one unit and to one decimal, by the one helper of both pages (#1530)")
def _report_one_unit_check(_report):
    from . import plain
    from .pages import kit, report_page
    from .pages import i18n

    assert kit.took_said(1005.0, 300.0) == ("1.0 s", "0.3 s"), kit.took_said(1005.0, 300.0)
    assert kit.one_unit([800.0, 88.0, 82.0], "1.0 s") == ["0.8 s", "0.1 s", "0.1 s"]
    assert kit.one_unit([800.0, 20.0], "1.0 s") == ["0.8 s", "under 0.1 s"]
    report = {"window": {"duration_ms": 1005.0, "duration_ms_min": 990.0, "duration_ms_max": 1210.0, "runs": 3,
                         "main_thread": {"on_cpu": 800.0, "sleeping": 88.0, "window_ms": 1005.0}},
              "budget_ms": 300.0, "detectors": []}
    report["verdict"] = plain.verdict(report)
    ctx = plain._Ctx(report)
    with i18n.use("en"):
        assert report_page._times(report, ctx) == ("1.0 s", "1.0 s", "0.3 s"), report_page._times(report, ctx)
        bar = report_page._main_thread(report, "1.0 s", "1.0 s")
    assert "<b>0.8 s</b>" in bar and "<b>0.1 s</b>" in bar and " ms<" not in bar, bar


@logic("ui: the Launches cells, on the start page and the report, take one digit more where two would read alike, "
       "\"1.21 · 1.24 · 1.31 s\", and keep the head's digits where they read apart or are alike (#1522)")
def _launch_cells_apart_check(_report):
    from .pages import i18n, kit

    with i18n.use("en"):
        assert kit.beside([1210.0, 1240.0, 1310.0], "1.2 s") == ["1.21 s", "1.24 s", "1.31 s"]
        assert kit.beside([1020.0, 1210.0, 1480.0], "1.2 s") == ["1.0 s", "1.2 s", "1.5 s"]
        assert kit.beside([1200.0, 1200.0, 1310.0], "1.2 s") == ["1.2 s", "1.2 s", "1.3 s"]
        assert kit.beside([412.0, 414.0, 480.0], "414 ms") == ["412 ms", "414 ms", "480 ms"]
    with i18n.use("ru"):
        assert kit.beside([1210.0, 1240.0, 1310.0], "1.2 s") == ["1,21\u00a0с", "1,24\u00a0с", "1,31\u00a0с"]


@logic("ui: the main thread's four states are one neutral scale on the start page and the report, from base.css's "
       "--st-*, and a segment's word reads at 4.5:1 on it in both themes (#1542)")
def _state_scale_check(_report):
    import re as _re
    from .pages import i18n, kit, report_page, tokens

    for sheet, prefix in (("start.css", "ln"), ("report.css", "s")):
        css = kit.asset(sheet)
        for state in ("on", "sleep", "wait", "kernel"):
            rule = _re.search(rf"\.{prefix}-{state} \{{([^}}]*)\}}", css)
            assert rule and f"background: var(--st-{state});" in rule.group(1), (sheet, state)
    for theme in tokens.THEMES:
        low = [(w, g) for w, g, r in tokens.pairs(theme) if g.startswith("--st-") and r < tokens.MINIMUM]
        assert len(tokens.states(theme)) == 4 and not low, (theme, low)
    report = {"window": {"main_thread": {"on_cpu": 700.0, "waiting_for_cpu": 1200.0, "window_ms": 1900.0}}}
    with i18n.use("en"):
        bar = report_page._main_thread(report, "1.9 s", "1.9 s")
    assert '<i class="s-wait s-small"' in bar and '<i class="s-on s-small"' not in bar, bar


@logic("ui: a page in Russian writes a decimal with a comma, \"1,9 с\", and thousands apart by a space; in English a "
       "figure is as the CLI writes it (#1517)")
def _decimal_sign_check(_report):
    from .pages import i18n, kit
    from .words import Figure

    with i18n.use("ru"):
        assert i18n.figure("1.9 s") == "1,9\u00a0с" and i18n.figure("480 ms") == "480 мс", i18n.figure("1.9 s")
        assert i18n.figure(Figure("3.8")) == "3,8" and i18n.figure("0.19.0") == "0.19.0"
        assert i18n.t("dash.scenarios.times", n=Figure("3.8")) == "· 3,8×"
        assert kit.ms(1919) == "1\u00a0919" and kit.ms(61.6) == "61,6" and kit.exact(0.5) == "0,50", kit.ms(1919)
        assert kit.figure("1.92 s").count("1,92\u00a0с") == 1
    with i18n.use("en"):
        assert i18n.figure("1.9 s") == "1.9 s" and kit.ms(1919) == "1,919" and kit.exact(0.5) == "0.50"
        assert i18n.t("dash.scenarios.times", n=Figure("3.8")) == "· 3.8×"


@logic("ui: the verdict's pill and sentence are said in the page's language, from the report's figures; in English "
       "they are the file's words to the letter, and a report another version wrote keeps its own (#1513)")
def _verdict_said_check(_report):
    import json

    from . import plain
    from .pages import i18n, kit

    report = {"window": {"duration_ms": 1920.0}, "budget_ms": 500.0, "detectors": []}
    v = plain.verdict(report)
    english = "The run takes 1.9 s. You allowed 0.5 s, so it takes 3.8 times as long."
    assert v["text"] == english and v["level"] == "needs_attention", v
    # What a page reads is the file: the sentence comes back with its messages.
    stored = json.loads(json.dumps({**report, "verdict": v}))
    again = plain.said_verdict(stored)["text"]
    assert again == english and i18n.said(again, "ru") == \
        "Прогон длится 1,9 с. Вы задали 0,5 с, так что это в 3,8 раза дольше.", i18n.said(again, "ru")
    with i18n.use("ru"):
        assert kit.verdict_word("needs_attention") == "За пределами лимита", kit.verdict_word("needs_attention")
        assert "За пределами лимита" in kit.verdict_pill("needs_attention")
    with i18n.use("en"):
        assert kit.verdict_word("needs_attention") == "Over the limit"
    # Every sentence the verdict can say has its message in each language.
    window = {"duration_ms": 1920.0, "after": {"material": True, "frames": 3, "ms": 120.0, "runs": "2/3"},
              "handover": {"first_frame_ms": 400.0, "from": "com.example.SplashActivity"}}
    for budget in (None, 400.0, 1900.0, 2000.0, 1000.0):
        text = plain.verdict({"window": window, "budget_ms": budget, "detectors": []})["text"]
        ru = i18n.said(text, "ru")
        assert i18n.english(text) == text and ru != text and "takes" not in ru and "allowed" not in ru, ru
    # A sentence the file says otherwise is left as the file says it.
    stored["verdict"]["text"] = "The launch took long."
    assert type(plain.said_verdict(stored)["text"]) is str


@logic("ui: what each check found, and the main thread's name, are said in the page's language from the report's "
       "rows; in English they are the file's words to the letter, and words another version wrote stay (#1533)")
def _found_said_check(_report):
    import json

    from . import plain
    from .pages import i18n

    spread = {"max_ms": {"values": [40.0, 90.0, 60.0]}}
    rows = {
        "main_thread_waits": [{"location": "worker_pool_#", "total_ms": 300.0, "detail": "blocked in readSession",
                               "runs": "3/3"}, {"location": "io_#", "total_ms": 20.0, "detail": "blocked in x"}],
        "uninstrumented_cpu": [{"location": "main", "total_ms": 200.0, "runs": "2/3"},
                               {"location": "pool-#", "total_ms": 90.0, "threads": 3}],
        "main_thread_outlier": [{"location": "inflate", "total_ms": 300.0, "count": 4, "max_ms": 90.0,
                                 "detail": "median 4 ms of 12 · mostly in a › bindViews (70 ms)", "spread": spread},
                                {"location": "measure", "total_ms": 10.0}],
        "binder_txn": [{"location": "pool-#", "total_ms": 80.0, "threads": 2, "max_ms": 30.0, "spread": spread}],
        "monitor_contention": [{"location": "StoreRepository", "total_ms": 60.0, "max_ms": 50.0}],
        "repeated_work": [{"location": "fill_presets", "total_ms": 200.0, "detail": "entered from 21 places"}],
        "app_init": [{"location": "(no section)", "total_ms": 48.0}, {"location": "Firebase", "total_ms": 22.0}],
        "gc_pressure": [{"location": "young", "total_ms": 180.0, "count": 3, "max_ms": 60.0, "thread": "main"}],
        "frame_jank": [{"location": "App Deadline Missed", "total_ms": 200.0, "count": 5, "max_ms": 44.0,
                        "detail": "Self Jank · 5 of 24 frames"},
                       {"location": "Dropped Frame", "total_ms": 30.0, "count": 2},
                       {"location": "Buffer Stuffing", "total_ms": 20.0, "count": 3}],
        "anr": [{"location": "Input dispatching timed out", "total_ms": 0.0, "detail": "inside"},
                {"location": "Broadcast", "total_ms": 0.0, "detail": "after"}],
        "anr_risk": [{"location": "uninstrumented work on the main thread", "total_ms": 5200.0, "count": 2,
                      "max_ms": 3000.0, "spread": spread}],
        "recomposition_causes": [{"location": "FeedScreen", "groups": 1, "total_ms": 1.0}],
        "a_newer_check": [{"location": "something", "total_ms": 12.0}],
    }
    report = {"window": {"duration_ms": 1000.0, "frames": {"count": 24}}, "detectors": [
        {"id": did, "rows": r, "checked": True} for did, r in rows.items()]}
    plain.annotate(report)
    for det in report["detectors"]:
        said = det["plain"]["found"]
        ru = i18n.said(said, "ru")
        assert i18n.english(said) == said, (det["id"], i18n.english(said), said)
        assert ru != said and not re.search(r"\b(?:the|was|took|more|of)\b", re.sub(r"`[^`]*`", "", ru)), ru
    # The pieces said by what the window is: a launch, a run, the recording.
    ctx = plain._Ctx({"window": {"duration_ms": 1000.0}})
    once = [{"location": "inflate", "total_ms": 40.0, "max_ms": 90.0, "spread": spread}]
    risk = [{"location": "onBind", "total_ms": 5200.0, "count": 3, "max_ms": 3000.0}]
    for noun in ("launch", "run", "recording"):
        ctx.noun = noun
        pieces = [plain._f_outlier(once, ctx), plain._f_risk(risk, ctx), plain._whose("Other Jank"),
                  *(plain._when(detail, ctx) for detail in ("inside", "before", "after", ""))]
        for said in pieces:
            assert i18n.english(said) == said and i18n.said(said, "ru") != said, said
    surfaces = {"count": 24, "unjudged": [{"surface": "MapView", "presents": 90},
                                          {"surface": "GameView", "presents": 30}]}
    many = plain.unjudged_said({"window": {"frames": surfaces}})
    assert i18n.english(many) == many and "поверхностях" in i18n.said(many, "ru"), many
    # What a page reads is the file: each sentence comes back with its messages.
    stored = json.loads(json.dumps(report))
    by_id = {d["id"]: d for d in stored["detectors"]}
    waits = plain.said_plain(by_id["main_thread_waits"], stored)["found"]
    assert type(waits) is not str and i18n.said(waits, "ru").startswith("Главный поток ждал `worker_pool_#`"), \
        i18n.said(waits, "ru")
    assert plain.said_plain(by_id["main_thread_waits"], stored, plain._Ctx(stored))["found"] == waits
    # A sentence the file says otherwise, one already a message, a row this
    # version cannot read, and a check with nothing found keep what they had.
    by_id["main_thread_waits"]["plain"]["found"] = "The main thread waited."
    assert type(plain.said_plain(by_id["main_thread_waits"], stored)["found"]) is str
    held = plain.annotate(json.loads(json.dumps(report)))["detectors"][0]
    assert plain.said_plain(held, report)["found"] is held["plain"]["found"]
    by_id["main_thread_outlier"]["rows"][0]["count"] = "many"
    assert type(plain.said_plain(by_id["main_thread_outlier"], stored)["found"]) is str
    assert plain.said_plain({"plain": {"found": None}}, stored) == {"found": None}
    # The main thread's own row is named in the page's language.
    main = plain.where_said("uninstrumented_cpu", {"location": "main"}, main=True)
    assert main == "the main thread" and i18n.said(main, "ru") == "главный поток"
    assert i18n.said(plain.where_said("io_wait", {"location": ""}), "ru") == "(без имени)"


@logic("ui: with several scenarios the start page has a Scenarios table, a row for the last report of each with its "
       "pill, a bar to the limit, the time as the head says it and Report; one scenario keeps the list of reports")
def _dash_scenarios_check(_report):
    from .pages import start_page

    def link(name, **kw):
        return f"/{name}/{kw.get('scenario', '')}"

    def rep(key, took, budget, level):
        return {"key": key, "scenario": key, "path": f"{key}/report.json", "took_ms": took, "at": "2 hours ago",
                "verdict": {"level": level, "budget_ms": budget, "ratio": took / budget if budget else None}}

    view = {"latest": [rep("coldStart", 1920.0, 500.0, "needs_attention"), rep("feedScroll", 300.0, 500.0, "fine"),
                       {"key": "openCart", "scenario": "openCart", "path": None, "verdict": None}],
            "investigations": []}
    html = start_page._scenarios(view, link, {"feedScroll": "The feed"})
    rows = html.split("<tr data-scenario=")[1:]
    assert [r.split('"')[1] for r in rows] == ["coldStart", "feedScroll", "openCart"], rows
    # Over the limit, how many times the limit: the verdict's ratio to one decimal.
    assert 'class="sc-bar over"' in rows[0] and "width:100.0%" in rows[0] and '>1.9 s <span class="sc-x">· 3.8×</span><' in rows[0], rows[0]
    assert 'class="sc-bar"' in rows[1] and "width:60.0%" in rows[1] and ">0.3 s<" in rows[1], rows[1]
    # A test's words over its id, the id alone in mono where there are none.
    assert '"sc-nm">The feed<' in rows[1] and '"sc-id mono">feedScroll<' in rows[1], rows[1]
    assert '"sc-nm mono">coldStart<' in rows[0], rows[0]
    assert 'href="/report-of/coldStart"' in rows[0] and "No report yet" in rows[2] and "<a " not in rows[2], rows[2]
    assert "<tbody data-rove>" in html
    # A report with no time of its window takes the verdict's; with neither, no bar.
    by_ratio = dict(rep("coldStart", 1000.0, 500.0, "needs_attention"), took_ms=None)
    assert '>1.0 s <span class="sc-x">· 2.0×</span><' in start_page._to_limit(by_ratio), start_page._to_limit(by_ratio)
    # The ratio is the verdict's, to one decimal: 1919 ms against 520 ms is 3.69, "3.7 times as long".
    near = rep("coldStart", 1919.0, 520.0, "needs_attention")
    near["verdict"]["ratio"] = round(1919.0 / 520.0, 3)
    assert '>1.92 s <span class="sc-x">· 3.7×</span><' in start_page._to_limit(near), start_page._to_limit(near)
    assert start_page._to_limit(dict(by_ratio, verdict={"level": "no_limit"})) == ""
    # Several: the table has the scenarios' reports, and the list none; one: the list, as before.
    assert start_page._reports(view, link, own=False) == ""
    one = {"latest": [dict(rep("coldStart", 1920.0, 500.0, "needs_attention"), key=None, plain="", notes=[])],
           "investigations": []}
    assert 'class="reps"' in start_page._reports(one, link)


@logic("ui: a run the reader started and watched says how it ended: a recording that ends in a report is ready, one "
       "that broke or lost its phone failed, an agent left with its investigation open waits; a page opened straight "
       "into its report, and a run the reader stopped, say nothing")
def _dash_chime_check(_report):
    from .pages import dash, kit

    assert dash.chime(dash.RECORDING, dash.REPORT_OK) == dash.chime(dash.RECORDING, dash.REGRESS) == dash.DONE
    assert dash.chime(dash.HUNTING, dash.ANSWER) == dash.DONE
    assert dash.chime(dash.RECORDING, dash.REC_FAILED) == dash.chime(dash.RECORDING, dash.NO_PHONE) == dash.FAIL
    assert dash.chime(dash.HUNTING, dash.HUNTING, broke=True) == dash.FAIL
    assert dash.chime(dash.HUNTING, dash.HUNTING) == dash.chime(dash.RECORDING, dash.READY) == dash.WAITING
    assert dash.chime(None, dash.REPORT_OK) == dash.chime(dash.READY, dash.REPORT_OK) == dash.NONE
    assert dash.chime(dash.RECORDING, dash.REC_FAILED, stopped=True) == dash.NONE
    assert dash.chime(dash.RECORDING, dash.RECORDING) == dash.NONE
    # What names it: a report or the agent's answer, and the page says it only where there is something to say.
    assert dash.chime_said(dash.DONE, dash.REGRESS) == "chime.report"
    assert dash.chime_said(dash.DONE, dash.ANSWER) == "chime.answer"
    assert kit.chime(dash.NONE, "") == "" and 'data-chime="fail"' in kit.chime(dash.FAIL, "chime.fail")


def run_checks(report: dict, checks) -> list[tuple[str, str | None]]:
    """[(check name, None if it passed else why)] — the judging half.

    Separated from `run` so that what happens to a check that breaks can be
    checked over made-up checks, rather than by breaking a real one.

    What the checks print is swallowed — both streams. Several of them run
    real commands — `init` into a temp directory, `status` against a config in
    another one — and those commands print, into the output of the run hosting
    them. `doctor -q` promises three lines and the failures and was printing
    thirty-one: the layer `init` installed somewhere in /tmp, a `next` step
    for a project that no longer exists, a Cursor stub. All of it true about
    a directory nobody will ever see again, and all of it between a reader
    and the verdict.

    stderr was left out of that, and the checks that feed the CLI a trace
    which is not there put `error: no such trace: nosuch.perfetto-trace` in
    front of everyone who ran `echolot init`. A deliberate error, proof that
    the exit code is 2 — and indistinguishable, on the terminal, from the
    run having gone wrong.

    Same argument as `recorder.isolated()` below, which exists so those
    commands' notes do not land in the log entry of the run hosting them.
    Their output is the other half of it.
    """
    import contextlib
    import io

    from . import recorder
    out = []
    # Checks call commands of their own (`init` into a temp dir); their notes
    # must not land in the log line of the doctor run that hosts them.
    with recorder.isolated(), own_environment(), \
            contextlib.redirect_stdout(io.StringIO()), \
            contextlib.redirect_stderr(io.StringIO()):
        for name, fn in checks:
            try:
                fn(report)
                out.append((name, None))
            except Skipped as e:
                out.append((name, SKIPPED + str(e)))
            except Exception as e:
                # Every check fails on its own. Letting anything but an
                # AssertionError out of here took the whole run with it:
                # doctor caught it far above, printed "could not run" and
                # declared the environment broken — on a machine where 78 of
                # the 79 checks would have passed, and without naming the one
                # that did not.
                out.append((name, _why(e)))
    return out


def run(tp_binary: str | None = None) -> list[tuple[str, str | None]]:
    """[(check name, None if it passed else the mismatch text)]: `doctor`'s
    checks, which `init` and the start of every hunt run too."""
    return _run(tp_binary, CHECKS)


def run_full(tp_binary: str | None = None) -> list[tuple[str, str | None]]:
    """`doctor --full`: `doctor`'s checks, then those of the CLI's own logic."""
    return _run(tp_binary, CHECKS + LOGIC)


def _run(tp_binary: str | None, checks) -> list[tuple[str, str | None]]:
    global _binary
    _binary, before = tp_binary, _binary
    try:
        return run_checks(build_report(tp_binary), checks)
    finally:
        _binary = before


@logic("ui: the start page's board says the report's lines, its window's warning and notes, a hunt.json that "
       "does not load, where an old report is and the way to it, the verdict only where the head shows no time, and "
       "stands in place of the report's card (#1516)")
def _board_says_the_report_check(_report):
    from .pages import start_page
    from .words import Said

    rep = {"key": None, "checks": [], "verdict": {"warning": "The end anchor was not found.", "text": "The launch takes 1.9 s."},
           "notes": ["Repeat windows diverged 3.3x."], "plain_beside": Said("t.made", "Made from 3 launches."),
           "old": Said("t.old", "It is at `out/report.json`.")}
    board = start_page._board(rep, lambda name, **kw: f"/t/{name}", False, "hunt.json does not load")
    warned = board.split('<div class="bd-warn">', 1)[1].split('<div class="lanes">', 1)[0]
    assert all(x in warned for x in ("The end anchor was not found.", "notes-board", "hunt.json does not load")), warned
    foot = board.split('<div class="bd-foot">', 1)[1]
    assert all(x in foot for x in ("out/report.json", 'href="/t/report"')), foot
    assert not any(x in foot for x in ("The launch takes 1.9 s.", "Made from 3 launches.")), "the head says those"
    bare = start_page._board(rep, lambda name, **kw: f"/t/{name}", False, timed=False).split('<div class="bd-foot">', 1)[1]
    assert "The launch takes 1.9 s." in bare and "Made from" not in bare, "a head with no time leaves it the sentence"
    view = {"latest": [rep]}
    assert start_page._reports(view, lambda name, **kw: f"/t/{name}", own=False) == "", "no card of the report"
