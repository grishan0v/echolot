"""One name for one thing: the numbers the runtime chose, folded once (#831).

Slice and thread names carry numbers the runtime picks anew in every run: a
thread id inside a lock note, a frame's vsync id, the number of a pool's
worker. Two names that differ only there are one phenomenon, and one row.

`runtime_name` is the one rule that says which numbers those are. `analyze`
applies it once per trace, to every slice and thread name in the window, and
writes the result down as `_name_family`; a detector that groups by a name
groups by `COALESCE(f.family, name)`. So a row's name is folded before its
numbers are added up, the same way in every detector, in a report of one
recording and in a set (#504, #714, #728, #511 each folded it somewhere else,
with a rule of their own).

The two looser rules below are for one question only: is a name of one build
the same as a name of another? `compare` asks it as its second matching pass,
`names` to keep an inventory short. They fold every number, which no row's
name may do: `Store.java:41` in a lock note is a place in the code. Two
kinds of digits are no number: R8's map id, `r8-map-id-<hex>`, which is one
token, and the digits of a name R8 gave a class, `ab0`, which are its name.

The last part is the other way round: a name the user wrote, held against
the names of a trace (#1012). An anchor, a `domains` entry or a detector's
mask matches a slice of that very name, and every slice it matches as a
GLOB besides. A renderer that names its sections by subsystem writes
`[render] DrawFrame`, `probe` showed it so, and as a GLOB alone the `[render]`
was a class of one letter: the name written as shown matched nothing.
"""

from __future__ import annotations

import fnmatch
import re

from .mapping import minified
from .tp import sql_value

# Any number: what the matches across builds fold.
NUMBER = re.compile(r"0x[0-9a-fA-F]+|\d+")

# An object's identity hash as `Object.toString()` writes it, in hex with no
# `0x`, after the name of what it is: `VRI[MainActivity]@5c1f3e2`, the window
# ViewRootImpl names its slices and its buffer queue after, `BinderProxy@b4c1`.
# Picked anew in every process, so the same window in two processes is one
# window. Its digits are partly letters, which no number pattern folds: two
# processes left `@#a#bd##` and `@#ee#a##`. After a name, `]` or `}` and
# followed by no letter, digit, `.` or `@`, so a version such as
# `bluetooth@1.0` keeps its `@1.0`.
IDENTITY_HASH = re.compile(r"(?<=[\w\]}])@[0-9a-f]{1,8}(?![\w.@])")

# The numbers inside a name that the runtime picks anew in every run, and only
# those (#504). Every digit is right for a match across builds and wrong for a
# row's name: `(Store.java:41)` in a lock note is where the code is, and
# folding it would cost `place` its line.
_RUNTIME = [
    # An address: `Lock contention on 0x7f3a2b`.
    (re.compile(r"0x[0-9a-fA-F]+"), "0x#"),
    # An identity hash: `draw-VRI[MainActivity]@5c1f3e2`.
    (IDENTITY_HASH, "@#"),
    # A tid: `(owner tid: 13533)`, `tid 4202`, and ART's `for tid=23762` (#847).
    (re.compile(r"\b(tid[:=]?\s*)\d+"), r"\g<1>#"),
    # The owner's tid in ART's long lock note: `with owner Thread-3 (4455) at`.
    (re.compile(r"(with owner .+? \()\d+(\))"), r"\g<1>#\g<2>"),
    # How many waited, in the same note: `waiters=0`, `waiters=1`.
    (re.compile(r"\b(waiters=)\d+"), r"\g<1>#"),
    # A frame's vsync id, and what a resync says beside it:
    # `Choreographer#doFrame 55112`, `… - resynced to 55120 in 21.1ms`.
    (re.compile(r"(Choreographer#doFrame\b.*)$"),
     lambda m: NUMBER.sub("#", m.group(1))),
    # A binder thread's pid: `binder:1234_5`.
    (re.compile(r"\b((?:Hw)?[Bb]inder:)\d+"), r"\g<1>#"),
    # The number of a pool's or an unnamed thread: `Thread-31`,
    # `pool-3-thread-2`, `DefaultDispatcher-worker-3`, `AsyncTask #2`,
    # `binder:#_5`. After `-`, `_` or `#` only, so `Store.java:41` and
    # `Lambda$1` keep theirs, and so does the unknown line `(:-1)`.
    (re.compile(r"(?<=[-_])(?<!:-)\d+\b"), "#"),
    (re.compile(r"#\d+\b"), "#"),
]

# How much of a thread's name the kernel keeps: `TASK_COMM_LEN` is sixteen
# bytes, the terminating NUL among them.
COMM_KEPT = 15

# A thread's name the kernel cut, as the name whole folds (#1077). A number
# the runtime chose is as wide as it happens to be, and a wider one moves the
# cut: the binder pool of a process with a four-digit pid is `HwBinder:1234_1`,
# `HwBinder:#_#`, and the same pool under a five-digit pid `HwBinder:12345_`,
# which folded to `HwBinder:#_`. `compare` of one build against itself read the
# two as one row gone and another new, and called them moves that hold. Only
# the shapes of the names the fold above knows, left unfinished by the cut,
# and each is written the way its name whole folds.
_CUT = [
    # A binder thread's, cut after its pid or inside it: `HwBinder:12345_`,
    # `HwBinder:123456`, `binder:12345678`.
    (re.compile(r"^((?:Hw)?[Bb]inder:#)_?$"), r"\g<1>_#"),
    # A worker of `Executors.defaultThreadFactory` and of the factories that
    # copy its names, cut inside `-thread-`: `pool-12-thread-`,
    # `pool-123-thread`, `lottie-1-thread`.
    (re.compile(r"^(.+-#)-t(?:h(?:r(?:e(?:a(?:d-?)?)?)?)?)?$"), r"\g<1>-thread-#"),
    # A worker's number after its pool's, cut away whole: `FlowExecutor-12-`.
    (re.compile(r"([-_:]#[-_])$"), r"\g<1>#"),
]


def _whole(raw: str, folded: str) -> str:
    """`folded`, the fold of `raw`, as the name the kernel cut folds whole.

    Only a name of fifteen bytes can have been cut, and only one of the
    shapes in `_CUT` is written whole: `DefaultDispatch` is every coroutine
    worker, whatever its number, and stays as it is. A slice's name of
    fifteen bytes in one of those shapes reads as a cut one: a slice is
    named by its code, never after a pool's worker by a number."""
    if len(raw.encode("utf-8")) != COMM_KEPT:
        return folded
    for pattern, to in _CUT:
        whole, cut = pattern.subn(to, folded)
        if cut:
            return whole
    return folded


def runtime_name(name: str, keep: str | None = None,
                 names: frozenset[str] | set[str] = frozenset()) -> str:
    """A name with the numbers the runtime chose folded to `#`.

    One wait that happens in every run is one row: `Lock contention on a
    monitor lock (owner tid: 15427)` in one run and `… 10359` in the next are
    the same wait, and `Thread-31` … `Thread-39` across fifteen runs are one
    unnamed thread, started once in each. Merged by the raw name, a 15/15
    wait read as fifteen 1/15 accidents (#504).

    A thread's name the kernel cut is folded as the name whole would be:
    `pool-12-thread-` is `pool-#-thread-#`, as `pool-3-thread-1` is (#1077).

    `keep` is the instrumentation prefix and `names` the project's own marker
    names, which are left as they are: their digits were written by someone
    to tell two things apart — see `across_builds`.
    """
    if name in names or (keep and name.startswith(keep)):
        return name
    folded = name
    for pattern, to in _RUNTIME:
        folded = pattern.sub(to, folded)
    return _whole(name, folded)


# What the folds across builds take whole rather than digit by digit. R8 names
# a minified class's source file after its mapping, `r8-map-id-<sha256 of the
# mapping>`, and every frame of the build carries it: folded as numbers, its
# 64 hex digits came out as `r#-map-id-#b#dca#afd#…`, a different string for
# every mapping and nothing a reader can read. It is one token, `r8-map-id-#`,
# whatever the mapping; `runtime_name` may already have written an id of
# digits alone as `#`. And a method as a frame names it, `pkg.Class.method(`,
# whose class has the shape R8 gives a class it renames (`mapping.minified`):
# its digits are R8's names, `ab0` and `ab3` two classes, and are kept.
_APART = re.compile(r"(?P<id>r8-map-id-(?:[0-9a-fA-F]+|#)(?!\w))"
                    r"|(?P<symbol>[A-Za-z_$][\w$]*(?:\.[\w$<>-]+)+)(?=\()")
_MAP_ID_FOLDED = "r8-map-id-#"


def _apart(name: str, fold) -> str:
    """`fold` applied to a name around what `_APART` takes whole: an R8 map id
    as `r8-map-id-#`, and a method of a class R8 renamed as written."""
    out: list[str] = []
    at = 0
    for m in _APART.finditer(name):
        if m.group("symbol") is not None and not minified(m.group("symbol")):
            continue
        out.append(fold(name[at:m.start()]))
        out.append(_MAP_ID_FOLDED if m.group("id") is not None else m.group(0))
        at = m.end()
    if not out:
        return fold(name)
    out.append(fold(name[at:]))
    return "".join(out)


def _numbers(text: str) -> str:
    """Every number of a text folded, an address as `0x#` and an identity hash
    as `@#`. One pass: the digits pass after the hex one rewrote its `0x#` as
    `#x#`."""
    return NUMBER.sub(lambda m: "0x#" if m.group(0).startswith("0x") else "#",
                      IDENTITY_HASH.sub("@#", text))


def across_builds(name: str, keep: str | None = None) -> str:
    """A name with every number folded: the looser match across two builds.

    Never a row's name, which `runtime_name` gives. Used by `names` to keep
    an inventory of a real trace from running to thousands of rows, and by
    `compare` as its second matching pass: without it a thread pool that
    handed the work to another worker reads as one row vanishing and an
    unrelated one appearing.

    `keep` is a prefix whose numbers are nobody's accident. Everything this
    collapses — a tid inside a lock note, a frame number, worker-2 against
    worker-5 — is a number the runtime chose, and two names differing only
    there are one phenomenon. A marker the agent placed is the opposite case:
    it wrote the digits itself, to tell two things apart.

    That cost a real finding. An agent instrumenting a migration ladder wrote
    `AGENTTMP_fill_v4` and `AGENTTMP_fill_v6` around the two rungs, and got
    back one row — `AGENTTMP_fill_v# · N=2 · 1447 ms`. One stage that happens
    twice looks ordinary; two rungs where the second repeats the first is the
    bug it was hunting. The tool had both rows and merged them.

    R8's map id is one token, and a method of a class R8 renamed keeps its
    digits (see `_APART`): they are names, not numbers.
    """
    if keep and name.startswith(keep):
        return name
    return _whole(name, _apart(name, _numbers))


# Where an installed APK lives: `/data/app/~~<random>==/<package>-<random>==/`
# since Android 11, `/data/app/<package>-<random>==/` before it. Picked anew at
# every install, so the two builds of a comparison name every JIT compilation
# of the app's own code differently: `JIT compiling void Foo.bar() (kind=
# Baseline) from /data/app/~~…`. A package name holds no `-`, so the first one
# ends it.
_INSTALL = re.compile(r"/data/app/(~~[^/]+/)?([^/]+?)-[^/]+/")
# `across_builds`' numbers, and an address `runtime_name` already wrote as
# `0x#`: folded by the pattern of the numbers, its `0` made it `#x#`.
_DIGITS = re.compile(r"0x(?:[0-9a-fA-F]+|#)|\d+")


def slice_across_builds(name: str, keep: str | None = None,
                        names: frozenset[str] | set[str] = frozenset()) -> str:
    """A slice's name as two builds' traces can share it (#610).

    Every number folded, as `across_builds` folds them, and the APK's install
    directory as well. `runtime_name` folds only the numbers the runtime
    picks anew in every run, which is right for one row across repeats of
    one build and leaves too much for a name across two: a fence number
    (`waiting for HWC release 313`) is not among them, and on a real cold
    start it made five names of one set that the other set had under
    other numbers. A line number in a lock note is one place in the code,
    and a build that moved the code by two lines would show it gone and new.

    `keep` and `names` are the project's own markers, kept as written, and
    R8's map id and the names R8 gave are taken as `across_builds` takes
    them. Applied to a name `runtime_name` folded, it gives what it gives for
    the raw one.
    """
    if name in names or (keep and name.startswith(keep)):
        return name
    folded = _INSTALL.sub(lambda m: f"/data/app/{'~~#/' if m.group(1) else ''}{m.group(2)}-#/",
                          name)
    return _whole(name, _apart(folded, lambda text: _DIGITS.sub(
        lambda m: "0x#" if m.group(0).startswith("0x") else "#", IDENTITY_HASH.sub("@#", text))))


# --- a name the user wrote (#1012) ---------------------------------------------
#
# Read two ways at once, and never one or the other by guessing: as the name
# it is, and as a GLOB. A GLOB alone took `[render] DrawFrame` for one of the
# letters r, e, n, d followed by ` DrawFrame`, and the name written as the
# trace has it, as `probe` showed it, matched nothing. Read as a name first
# and a GLOB only when no slice had that name, the same anchor would have cut
# two recordings two ways. Both at once, a GLOB keeps every wildcard it has,
# and a written name is never worse off than before: what it matched it still
# matches. What it costs is that a name with a `[`, `*` or `?` of its own
# matches what its GLOB matches as well — `d DrawFrame` for the name above.
# `escaped` writes the GLOB that matches one name and nothing else.

_GLOB_SPECIAL = re.compile(r"([\[*?])")


def escaped(name: str) -> str:
    """A name as the GLOB that matches it and nothing else: each `[`, `*` and
    `?` of its own in a class of one, `[[]render] DrawFrame`."""
    return _GLOB_SPECIAL.sub(r"[\1]", name)


def matches(name: str, written: str) -> bool:
    """Whether a slice's name is what the user wrote: that very name, or one
    the GLOB matches."""
    return name == written or fnmatch.fnmatchcase(name, written)


def matches_sql(column: str, written: str) -> str:
    """`matches` as an SQL condition over `column`."""
    value = sql_value(written)
    return f"({column} = '{value}' OR {column} GLOB '{value}')"


def _folded(name: str) -> str:
    """Each number of a name written as `*`, an address as `0x*` and an
    identity hash as `@*`."""
    return NUMBER.sub(lambda m: "0x*" if m.group(0).startswith("0x") else "*",
                      IDENTITY_HASH.sub("@*", name))


def as_written(name: str) -> str:
    """A slice's name as an anchor is written to match it in every recording.

    A number that differs in every recording, a frame's vsync id or a tid,
    is written `*`. A name with no number is written as it is: it matches
    itself. One with a number is a GLOB, in which a `[`, `*` or `?` of the
    name's own is escaped: `[[]render] Frame *` for `[render] Frame 12`.
    """
    folded = _folded(name)
    return name if folded == name else _folded(escaped(name))
