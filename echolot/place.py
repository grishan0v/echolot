"""From a row of the report to a line in the checkout.

ART's contention slice names both sides of a lock — the thread holding it
and where it is, the method waiting for it and where that is — with the
file and line the runtime had for each. The report carried that string as
evidence and stopped there, so the reader's next move was a grep: on a real
hunt the subagent spent forty-six percent of its window reading the
application to find `StoreRepository.update`, whose file
name was in the row all along. `main_thread_block` names a class the same
way — `com.example.app.ui.AnimatedBanner` is a file
in the checkout, and the row did not say which. A composable's row names its
declaration outright: runtime-tracing writes `Feed.<anonymous> (Feed.kt:42)`.

This module reads those names off a row and puts the file next to them:
`places` in the json with the symbol, the path and the line, and one short
`code` column in the markdown. Nothing here moves a measurement.

A row with callstack samples behind it names a third kind of place: the
frame of the project's own code the samples put first (stacks.py). The
runtime gives a sampled frame no file, so the class decides, and a Kotlin
top-level function's class is its file's name with `Kt` after it.

A minified build writes the lock's two frames as R8 named them,
`void a.a.run()(SourceFile:6)`, which is in no file of the checkout. With
the build's mapping, those frames are retraced before they are placed (see
`mapping.Retracer`): the place is the method that held the line, inlined or
not, at the line it came from. The evidence keeps the frame as the runtime
wrote it, so rows still match by what was recorded, and `named` holds it as
the source names it, which is what a reader is shown (`name_back`): there
and in the other slice names that carry a method, `JIT compiling …` and
`Lock contention on …`.

The walk is `domains.source_files`, in the direction that keeps the import
graph a tree: `domains` and `mapping` import nothing of ours.
"""

from __future__ import annotations

import re
from dataclasses import asdict, dataclass, replace
from pathlib import Path
from typing import Any

from . import mapping as mapping_mod
from .domains import source_index as index

# The informative shape of ART's contention slice:
#   monitor contention with owner <thread> (<tid>) at <frame> waiters=<n>
#   blocking from <frame>
# ` at <frame>` is there only when ART knew the owner's method:
# `Monitor::PrettyContentionInfo` leaves it out when the owner's current
# method is null, and about one contention slice in fifty on real cold starts
# comes without it. The waiter's frame is there either way, and it is usually
# the project's own code (#269).
# The other shape, `Lock contention on a monitor lock (owner tid: N)`, names
# nobody and is left alone. What the detector adds after the slice's name,
# ` · owner: running 60%, …` (#417), is not part of the waiter's frame.
_CONTENTION = re.compile(
    r"^monitor contention with owner (?P<owner>.+?) \((?P<tid>\d+)\)"
    r"(?: at (?P<at>.+?))? waiters=(?P<waiters>\d+) blocking from (?P<blocked>.+?)"
    r"(?: · .*)?$")

# A frame as the runtime prints it: `<ret> pkg.Class.method(args)(File.kt:41)`.
# The return type is a single token and is not always there. What is in the
# last parentheses is the file and line when the runtime had them, `:-1` or
# `:-2` when it did not — a release build, a native method — and a
# dependency's coordinate for code that came out of a dynamite module.
#
# Kotlin writes a hyphen into a method's name: `load$lambda-0` before 1.8,
# `update-Wv2hJ0w` for a function that takes an inline class.
_FRAME = re.compile(
    r"^(?:\S+\s+)?(?P<symbol>[\w$.<>-]+)\((?P<args>[^()]*)\)\((?P<where>[^()]*)\)$")
_WHERE = re.compile(r"^(?P<file>[\w$]+\.(?:kt|java)):(?P<line>-?\d+)$")

# A location that is a class rather than a slice: two or more lowercase
# package segments and a capitalised name. `bindApplication` and
# `Choreographer#doFrame` are not that, and neither is `inflate`.
_CLASS = re.compile(r"^(?:[a-z_]\w*\.){2,}(?P<cls>[A-Z]\w*)$")

# A composable call as `androidx.compose.runtime:runtime-tracing` names it:
# the fully qualified name, then the file and line of its declaration, as in
# `com.example.app.ui.Feed.<anonymous> (Feed.kt:42)`.
_COMPOSABLE = re.compile(
    r"^(?P<symbol>[\w$.<>-]+) \((?P<file>[\w$]+\.kt):(?P<line>\d+)\)$")


@dataclass
class Place:
    role: str            # owner, blocked, location, or sampled
    symbol: str          # pkg.Class.method, or pkg.Class for a location
    file: str | None     # relative to the root; None when not in this checkout
    line: int | None
    exact: bool          # one candidate, or the package agreed
    # Named by the build's mapping, the frame having been R8's. Written into
    # the json only when it is so.
    retraced: bool = False


def parse_contention(detail: str) -> dict[str, Any] | None:
    """The two frames out of a contention slice, or None for any other name.

    `at`, the owner's frame, is None when the runtime did not know it.
    """
    m = _CONTENTION.match(detail or "")
    if not m:
        return None
    return {"owner_thread": m.group("owner"), "owner_tid": int(m.group("tid")),
            "at": m.group("at"), "blocked": m.group("blocked"),
            "waiters": int(m.group("waiters"))}


def parse_composable(name: str) -> tuple[str, str, int] | None:
    """(symbol, file name, line) out of a composable's slice name, or None."""
    m = _COMPOSABLE.match(name.strip())
    if not m:
        return None
    return m.group("symbol"), m.group("file"), int(m.group("line"))


def _composable_package(symbol: str) -> str:
    """The directory a composable's package spells: its segments up to the
    first that names a class or a lambda. A top-level function is lowercase
    all the way, and its last segment is the function."""
    parts = symbol.split(".")
    package = []
    for part in parts:
        if part[:1].isupper() or part.startswith("<"):
            break
        package.append(part)
    if len(package) == len(parts):
        package = package[:-1]
    return "/".join(package)


def own_composables(names: list[str], root: Path | None,
                    package: str | None) -> list[str]:
    """The composables among `names` that are the project's own.

    A name under the project's package is, and so is one whose file the
    checkout holds in the directory its package spells. Both, since neither
    is enough alone: a benchmark build's package carries a suffix the code
    does not (`com.example.app.beta`), and a config kept in memory has no
    checkout. A file of the same name elsewhere is somebody else's, which
    is why the package has to agree where `_choose` would settle for one
    candidate.
    """
    idx: dict[str, list[Path]] | None = None
    own = []
    for name in names:
        found = parse_composable(name)
        if not found:
            continue
        symbol, file, _ = found
        if package and symbol.startswith(package + "."):
            own.append(name)
            continue
        if root is None or not root.is_dir():
            continue
        if idx is None:
            idx = index(root)
        wanted = _composable_package(symbol)
        if wanted and any(("/" + p.parent.as_posix()).endswith("/" + wanted)
                          for p in idx.get(file) or []):
            own.append(name)
    return own


def parse_frame(frame: str) -> tuple[str, str | None, int | None] | None:
    """(symbol, file name, line) — file and line None when the runtime had none."""
    m = _FRAME.match(frame.strip())
    if not m:
        return None
    where = _WHERE.match(m.group("where").strip())
    if not where:
        return m.group("symbol"), None, None
    line = int(where.group("line"))
    return m.group("symbol"), where.group("file"), (line if line > 0 else None)


def _choose(candidates: list[Path], symbol: str) -> tuple[Path, bool]:
    """The file for a symbol among the files of that name.

    Two modules holding a `Mapper.kt` is ordinary, and the package from the
    symbol settles it. One file of that name in the whole checkout is taken
    whatever the package says — Kotlin lets a class live in a directory
    that does not spell out its package — and `exact` says which of the two
    happened.
    """
    owner = symbol.split("$", 1)[0]
    parts = owner.split(".")
    # The class is the first capitalised segment; everything before it is
    # the package. `pkg.Class.method` and `pkg.Class` both come here.
    package = []
    for part in parts:
        if part[:1].isupper():
            break
        package.append(part)
    wanted = "/".join(package)
    # The directory has to end in the package, as `anr.place` reads it. As a
    # plain substring `com/example` is inside `com/example/feature`, and
    # `com.example.Mapper` was placed, as certain, in a subpackage's file
    # that sorted first. Several that end in it are a guess like any other.
    agree = [path for path in candidates
             if wanted and ("/" + path.parent.as_posix()).endswith("/" + wanted)]
    if agree:
        return agree[0], len(agree) == 1
    return candidates[0], len(candidates) == 1


_KOTLIN_FUN = r"\bfun\s+(?:<[^>]*>\s*)?(?:[\w.]+\.)?{name}\s*\("
_JAVA_METHOD = r"\b[\w<>\[\],.]+\s+{name}\s*\([^;{{}}]*\)\s*(?:throws[^{{;]*)?\{{"


def declared_at(path: Path, method: str) -> int | None:
    """The line a method is declared on, for a frame the runtime gave no line.

    A release build strips line numbers, and `(File.kt:-1)` is what every
    frame then says. The declaration is the next best address: it is where
    a reader opens the file anyway. Kotlin's synthetic names are cut back to
    what was written — `store_delegate$lambda$0` is the initialiser
    of `val store by lazy`.
    """
    name = re.split(r"[$-]", method, maxsplit=1)[0]
    if not name or name.startswith("<"):
        return None
    patterns = [_KOTLIN_FUN.format(name=re.escape(name)),
                _JAVA_METHOD.format(name=re.escape(name))]
    if name.endswith("_delegate"):
        patterns.append(rf"\bva[lr]\s+{re.escape(name[:-len('_delegate')])}\b")
    try:
        # On `\n` alone, as a compiler counts: `splitlines` breaks at a form
        # feed too, and the declaration came out a line late.
        lines = path.read_text(encoding="utf-8", errors="replace").split("\n")
    except OSError:
        return None
    for pattern in patterns:
        rx = re.compile(pattern)
        for i, line in enumerate(lines, 1):
            if rx.search(line):
                return i
    return None


def locate(symbol: str, file: str | None, line: int | None,
           idx: dict[str, list[Path]], root: Path, role: str) -> Place:
    """Where a symbol is in this checkout, or a Place with no file."""
    owner = symbol.split("$", 1)[0]
    parts = owner.split(".")
    cls = next((p for p in parts if p[:1].isupper()), None)
    names = [file] if file else []
    if cls:
        names += [f"{cls}.kt", f"{cls}.java"]
        if cls.endswith("Kt") and len(cls) > 2:
            names.append(f"{cls[:-2]}.kt")
    candidates = next((idx[n] for n in names if idx.get(n)), None)
    if not candidates:
        return Place(role, symbol, None, None, False)
    path, exact = _choose(candidates, symbol)
    if line is None and cls and parts and parts[-1] != cls and not parts[-1][:1].isupper():
        line = declared_at(path, parts[-1])
    return Place(role, symbol, path.relative_to(root).as_posix(), line, exact)


def places_of(row: dict[str, Any], idx: dict[str, list[Path]], root: Path,
              traced: dict[str, mapping_mod.Retraced] | None = None) -> list[Place]:
    """Everything a row names that could be a file, placed where it can be.

    Both frames of a contention slice are kept whether or not they are in
    the checkout: an owner parked in `Unsafe.park` is a fact about the lock —
    the holder is waiting on something else while holding it — and dropping
    it because the JDK is not in the repository would lose that. A location
    that names a class is kept only when the class is here; `android.view.View`
    placed nowhere says nothing. A frame R8 wrote is placed by what `traced`
    says it was.
    """
    out: list[Place] = []
    found = parse_contention(str(row.get("detail") or ""))
    if found:
        for role, text in (("owner", found["at"]), ("blocked", found["blocked"])):
            if text and traced and text in traced:
                out.append(_place_traced(traced[text], idx, root, role))
                continue
            frame = parse_frame(text) if text else None
            if frame:
                out.append(locate(*frame, idx, root, role))
    m = _CLASS.match(str(row.get("location") or ""))
    if m:
        here = locate(m.group(0), None, None, idx, root, "location")
        if here.file:
            out.append(here)
    # A composable's name carries its declaration's file and line, so the
    # row goes straight there.
    composable = parse_composable(str(row.get("location") or ""))
    if composable:
        here = locate(*composable, idx, root, "location")
        if here.file:
            out.append(here)
    sampled = _sampled(row)
    if sampled:
        here = locate(sampled, None, None, idx, root, "sampled")
        if here.file:
            out.append(here)
    return out


def _place_traced(traced: mapping_mod.Retraced, idx: dict[str, list[Path]],
                  root: Path, role: str) -> Place:
    """Where a frame R8 wrote is, by the names the mapping gave back.

    The innermost frame is the place: the method the runtime stood in, at its
    line, whether it was inlined into another or not. A frame that could be
    several methods is placed by the first, since the file is their class's,
    and given no line, since nothing says which of them it was. Nor is a
    frame the mapping has no place for: its method keeps R8's name, and a
    method declared under that name would be another one.
    """
    first = traced.frames[0]
    here = locate(first.symbol, first.file, first.line, idx, root, role)
    if len(traced.chains) > 1:
        names = dict.fromkeys(chain[0].symbol for chain in traced.chains)
        here = replace(here, symbol=" | ".join(names), line=None)
    elif traced.outside:
        here = replace(here, line=None)
    return replace(here, retraced=True)


def _retrace(report: dict[str, Any], mapping: Path
             ) -> tuple[mapping_mod.Batch, set[str]] | None:
    """Every frame R8 wrote into the rows' slice names, by what it was in the
    source, and which of them are a contention slice's two.

    The frames are gathered first and retraced together: the mapping is read
    once for the classes they name and no others, and each frame says
    something about the build the rest came from (`mapping.retrace_frames`).
    So does the trace's own word, when the mapping named sampled methods back.
    The classes of the frames' arguments and return types are read too, to be
    named back with them (see `_named_text`).
    """
    frames: dict[str, tuple[str, str, str | None, int | None]] = {}
    types: set[str] = set()
    locks: set[str] = set()
    for det in report.get("detectors") or []:
        for row in det.get("rows") or []:
            found = parse_contention(str(row.get("detail") or ""))
            for text in (found["at"], found["blocked"]) if found else ():
                m = _FRAME.match(text.strip()) if text else None
                if not m:
                    continue
                cls, _, method = m.group("symbol").rpartition(".")
                if cls:
                    frames[text] = (cls, method, *mapping_mod.where(m.group("where")))
                    locks.add(text)
            for field in _carrying(row):
                for m in _NAMED.finditer(row[field]):
                    cls, _, method = m.group("symbol").rpartition(".")
                    where = m.group("where")
                    frames[_key(m)] = (cls, method, *(mapping_mod.where(where)
                                                      if where is not None else (None, None)))
                    types.update(_TYPE.findall(f"{m.group('ret') or ''} {m.group('args')}"))
    if not frames:
        return None
    names = ((report.get("environment") or {}).get("sampling") or {}).get("names") or {}
    return mapping_mod.retrace_frames(mapping, frames, also=types,
                                      minified=bool(names.get("renamed"))), locks


def _sampled(row: dict[str, Any]) -> str | None:
    """The frame of the project's own code the samples behind a row put first.

    The first one with a name: `none` and `cut` ahead of it say how much of
    the work had no frame of ours on the stack that came back, and are no
    place. A frame the build's mapping named as several methods of one class
    is placed by the first: the file is the class's either way.
    """
    for entry in (row.get("stacks") or {}).get("ours") or []:
        if entry.get("frame"):
            return str(entry["frame"]).split(" | ", 1)[0]
    return None


def code_column(places: list[Place]) -> str | None:
    """The markdown cell: file names and lines, roles where there are two."""
    parts = []
    for p in places:
        if not p.file:
            continue
        name = p.file.rsplit("/", 1)[-1]
        where = f"{name}:{p.line}" if p.line else name
        parts.append(where if p.role == "location" else f"{p.role} at {where}")
    return " · ".join(parts) or None


def wants_place(row: dict[str, Any]) -> bool:
    """Whether a row names something a checkout could place: a contention's
    frames, a class, a composable, or a sampled stack."""
    return bool(_CONTENTION.match(str(row.get("detail") or ""))
                or _CLASS.match(str(row.get("location") or ""))
                or _COMPOSABLE.match(str(row.get("location") or ""))
                or _sampled(row))


def annotate(report: dict[str, Any], root: Path, mapping: Path | None = None) -> int:
    """Adds `places` and `code` to every row that names something placeable.

    Returns how many rows were placed. The index is built on first use, so a
    report with nothing to place costs no walk at all. The whole checkout is
    walked rather than one module's sources (`project.source_root`, refused
    since 0.21.0, named `app/src/main/kotlin`): a lock in `domain/` is
    exactly the kind of place a project with several modules has.

    With the build's `mapping`, the frames of contention slices that R8
    wrote are retraced first, and the report says how many there were and
    how many the mapping had no place for, in `retrace`: the sign of a
    mapping from another build (see `render._retrace_lines`). A map id the
    frames carry goes there too: the mapping's own, `matched_map_id`, says
    it is the build's; another, `map_id`, that it is not, and then nothing
    is retraced. The rows whose slice names carry R8's names get them back
    to show, as `named` (see `name_back`).
    """
    idx: dict[str, list[Path]] | None = None
    placed = 0
    retraced = _retrace(report, mapping) if mapping is not None else None
    batch, locks = retraced if retraced is not None else (None, set())
    traced = batch.traced if batch is not None else {}
    for det in report.get("detectors") or []:
        for row in det.get("rows") or []:
            if not wants_place(row):
                continue
            if idx is None:
                idx = index(root) if root.is_dir() else {}
            found = places_of(row, idx, root, traced)
            if not found:
                continue
            row["places"] = [_json(p) for p in found]
            cell = code_column(found)
            if cell:
                row["code"] = cell
                placed += 1
    if batch is not None and not batch.foreign:
        name_back(report, batch)
    lock = {text: got for text, got in traced.items() if text in locks}
    if batch is not None and (lock or batch.foreign):
        report["retrace"] = {"frames": len(lock),
                             "outside": sum(1 for got in lock.values() if got.outside)}
        if batch.matched:
            report["retrace"]["matched_map_id"] = batch.matched
        if batch.foreign:
            report["retrace"]["map_id"] = {"frames": batch.foreign[0],
                                           "mapping": batch.foreign[1]}
    return placed


# --- slice names, named back -------------------------------------------------
#
# The runtime writes a method into a slice's name as text, and a minified
# build's as R8 named it: `JIT compiling void ab0.run() (kind=Osr)`, both
# frames of a monitor contention, `… at void cd3.f(int)(r8-map-id-…:12) …
# blocking from int ef1.b()(r8-map-id-…:3)`, and a frame in `Lock contention
# on …`. trace_processor names none of them, and a reader finds none of them
# in the code.

# The slice names that carry a method.
_CARRIERS = ("JIT compiling ", "monitor contention with owner ", "Lock contention on ")
# The columns of a row that hold a slice's name.
NAMED = ("location", "detail")
# A method in such a name: its return type when the runtime wrote one, the
# method, its arguments, and its file and line when the runtime had them.
_NAMED = re.compile(
    r"(?:(?P<ret>[\w$.\[\]]+) )?(?P<symbol>[\w$]+(?:\.[\w$<>-]+)+)"
    r"\((?P<args>[^()]*)\)(?:\((?P<where>[^()]*)\))?")
# A class among a method's argument and return types.
_TYPE = re.compile(r"[A-Za-z_$][\w$.]*")


def _carrying(row: dict[str, Any]) -> list[str]:
    """The columns of a row that are, or hold, a slice name with a method in it."""
    return [field for field in NAMED
            if isinstance(row.get(field), str) and any(c in row[field] for c in _CARRIERS)]


def _key(m: re.Match[str]) -> str:
    """A method found in a slice name, as the batch knows it: what the
    runtime wrote of it, without its return type."""
    where = m.group("where")
    return f"{m.group('symbol')}({m.group('args')})" + (f"({where})" if where is not None else "")


def name_back(report: dict[str, Any], batch: mapping_mod.Batch) -> int:
    """Each row whose slice names carry methods the mapping lists gets them
    back, as `named`: the columns of `NAMED` that read otherwise with the
    source's names. Returns how many rows got one.

    The row's own columns stay as the runtime wrote them: they are what
    repeats are merged by and what `compare` matches, and two builds of one
    app write their own minified names. `named` is what a reader is shown.
    """
    count = 0
    for det in report.get("detectors") or []:
        for row in det.get("rows") or []:
            got = {}
            for field in _carrying(row):
                back = _named_text(row[field], batch)
                if back != row[field]:
                    got[field] = back
            if got:
                row["named"] = got
                count += 1
    return count


def _named_text(text: str, batch: mapping_mod.Batch) -> str:
    """A slice's name with each method the mapping lists by its source's name.

    A method R8 kept as the runtime ran it reads as the runtime writes one,
    by the source's names: `void com.example.Store.save(int)(Store.kt:42)`.
    One the frame's line puts in a method R8 inlined is the method the
    runtime stood in, at its line, as `place` places it, and without the
    signature, which is the outer method's. A name that could be several
    methods is all of them, `A.load | A.save`, with no line.
    """
    def one(m: re.Match[str]) -> str:
        got = batch.traced.get(_key(m))
        ret = _types(m.group("ret"), batch.retracer) if m.group("ret") else None
        args = _types(m.group("args"), batch.retracer)
        symbol, where = m.group("symbol"), m.group("where")
        if got is not None:
            if len(got.chains) == 1 and len(got.frames) > 1:
                return got.frames[0].text()
            first = got.frames[0]
            symbol = " | ".join(dict.fromkeys(chain[0].symbol for chain in got.chains))
            if where is not None:
                where = (f"{first.file}:{first.line}"
                         if first.line and len(got.chains) == 1 else first.file)
        out = f"{ret} " if ret else ""
        return out + f"{symbol}({args})" + (f"({where})" if where is not None else "")
    return _NAMED.sub(one, text)


def _types(text: str, reader: mapping_mod.Retracer) -> str:
    """Argument or return types with each class R8 renamed by its own name."""
    return _TYPE.sub(lambda t: reader.real(t.group(0)) or t.group(0), text)


def _json(place: Place) -> dict[str, Any]:
    """A place as `report.json` has it: `retraced` only on a place that was."""
    out = asdict(place)
    if not place.retraced:
        del out["retraced"]
    return out
