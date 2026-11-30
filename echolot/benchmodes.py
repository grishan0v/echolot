"""How a startup macrobenchmark's test opens the app and compiles it before it
measures, read from the words its code says them in: in plain words for a
person, and ranked by how close each comes to what the app's users run.

`scan` reads both off each test of a class (`scan.test_modes`): `start` is
`COLD`, `WARM` or `HOT`, and `compilation` the `CompilationMode` as the code
writes it, `Partial(baselineProfileMode = BaselineProfileMode.Require)`. The
draft orders a class's tests by `order` and writes the two into each test's
`window._evidence`. The start page reads them back from there (`of_config`):
tests that differ only in how the app is compiled read apart on their cards,
and the one closest to what users run is the one to start with
(`start_here`).

The compilations, closest to what users run first: with the app's baseline
profile, as an install from the Play Store has it (`Partial()`, which requires
the profile; `DEFAULT`, which takes it where the build has one, and which a
test that names no compilation gets); compiled from what warm-up launches
ran, without the profile (`Partial(BaselineProfileMode.Disable, 3)`); all of
the app compiled ahead of time (`Full()`); nothing compiled ahead of time
(`None()`); and the phone's compilation left as it is (`Ignore()`).
"""

from __future__ import annotations

import re
from typing import NamedTuple

from .config import LAUNCH, Config, ConfigError

# A cold start first: the start the launch window was decided on.
START_ORDER = {"COLD": 0, "WARM": 1, "HOT": 2}

PROFILE, WARMED, FULL, NONE, AS_IS = "profile", "warmed", "full", "none", "as_is"
_ORDER = {PROFILE: 0, WARMED: 1, FULL: 2, NONE: 3, AS_IS: 4}

_START = re.compile(r"\bStartupMode\s*\.\s*(\w+)")
_COMPILATION = re.compile(r"\bCompilationMode\s*\.\s*(\w+)")
_PROFILE_MODE = re.compile(r"(?:BaselineProfileMode\s*\.\s*)?(Require|UseIfAvailable|Disable)")
_NAMED = re.compile(r"(\w+)\s*=\s*(.+)")
_OR = re.compile(r"\s+or\s+")


class Mode(NamedTuple):
    """How one test prepares the app: its start (`COLD`, `WARM`, `HOT`; None
    where the test names none), the kind of its compilation (None where it
    is named in a way not read here), how many warm-up launches it is
    compiled from (None where it names none), and whether the profile is
    taken only where the build has one."""
    start: str | None
    kind: str | None
    warmups: int | None = None
    if_there: bool = False


# Macrobenchmark's own, for a test that names no compilation.
_DEFAULT = Mode(None, PROFILE, None, True)


def _closing(text: str, i: int) -> int | None:
    """One past the parenthesis that closes the one opening at `i`."""
    depth = 0
    for j in range(i, len(text)):
        if text[j] == "(":
            depth += 1
        elif text[j] == ")":
            depth -= 1
            if depth == 0:
                return j + 1
    return None


def _partial(args: str) -> Mode | None:
    """A `Partial(…)` by its arguments, named or in their order: the
    baseline profile's mode, then the warm-up launches. None where one of
    them is not read here, as a value the code computes."""
    profile, warmups = "Require", None
    for i, part in enumerate(p.strip() for p in args.split(",") if p.strip()):
        named = _NAMED.fullmatch(part)
        key, value = (named.group(1), named.group(2).strip()) if named else (
            ("baselineProfileMode", "warmupIterations")[i] if i < 2 else "", part)
        said = _PROFILE_MODE.fullmatch(value)
        if key == "baselineProfileMode" and said:
            profile = said.group(1)
        elif key == "warmupIterations" and value.isdigit():
            warmups = int(value)
        else:
            return None
    if profile == "Disable":
        return Mode(None, WARMED, warmups)
    return Mode(None, PROFILE, warmups or None, profile == "UseIfAvailable")


def compiled(compilation: str | None) -> Mode | None:
    """A compilation as `scan` reads it off a test, `Partial()`, `None()`:
    its kind, warm-ups and whether the profile is taken where there is one,
    with no start. Macrobenchmark's default for None, a test that names no
    compilation. None where it is not read here: named as several (`None()
    or Partial()`), or with an argument the code computes."""
    if compilation is None:
        return _DEFAULT
    if _OR.search(compilation):
        return None
    word, _, rest = compilation.partition("(")
    word = word.split(".", 1)[0].strip()
    args = rest[:-1] if rest.endswith(")") else rest
    if word == "Partial":
        return _partial(args)
    if word == "DEFAULT":
        return _DEFAULT
    kind = {"Full": FULL, "None": NONE, "Ignore": AS_IS}.get(word)
    return Mode(None, kind) if kind and not args.strip() else None


def rank(mode: Mode) -> tuple[int, int]:
    """Closest to what users run first: a cold start before a warm and a hot
    one, then by the compilation. What is not read goes after what is."""
    return (START_ORDER.get(mode.start or "", len(START_ORDER)), _ORDER.get(mode.kind or "", len(_ORDER)))


def order(start: str | None, compilation: str | None) -> tuple[int, int]:
    """`rank` of a test as `scan` reads it, for the order the draft writes a
    class's tests in."""
    mode = compiled(compilation)
    return rank(Mode(start, *(mode[1:] if mode else (None,))))


def from_evidence(said: str) -> Mode | None:
    """The start and the compilation a scenario's `_evidence` names, as the
    draft writes them for one test of a class, `(StartupMode.COLD,
    CompilationMode.Partial())`; None where it names neither. A start named
    as several (`COLD or WARM`) is no start, as a compilation named as
    several is no kind."""
    start = None
    m = _START.search(said)
    if m and m.group(1) in START_ORDER and not _OR.match(said, m.end()):
        start = m.group(1)
    m = _COMPILATION.search(said)
    if m is None:
        return Mode(start, *_DEFAULT[1:]) if start else None
    end = _closing(said, m.end()) if said[m.end():m.end() + 1] == "(" else m.end()
    mode = (compiled(m.group(1) + said[m.end():end])
            if end is not None and not _OR.match(said, end) else None)
    return Mode(start, *(mode[1:] if mode else (None,)))


def of_config(cfg: Config) -> Mode | None:
    """How the selected scenario's benchmark test prepares the app, from its
    window's evidence; None for a scenario that is no launch, or whose
    evidence names neither a start nor a compilation."""
    try:
        if cfg.scenario_window != LAUNCH:
            return None
    except ConfigError:
        return None
    window = cfg.get(f"scenarios.{cfg.scenario_name}.window")
    said = window.get("_evidence") if isinstance(window, dict) else None
    return from_evidence(said) if isinstance(said, str) else None


def start_here(modes: dict[str, Mode]) -> str | None:
    """Of scenarios that are tests of a benchmark, by their names in the
    config's order, the one to start with: the closest to what users run,
    the first of those on a tie. None where they do not read apart, as there
    is nothing to choose between."""
    if len(set(modes.values())) < 2:
        return None
    return min(modes, key=lambda name: rank(modes[name]))


def apart(modes: dict[str, Mode]) -> tuple[bool, bool]:
    """Whether the tests differ in how they start the app, and in the kind of
    compilation: what they share goes without saying on their cards."""
    return len({m.start for m in modes.values()}) > 1, len({m.kind for m in modes.values()}) > 1


# ---------------------------------------------------------------------------
# in words

_START_TITLE = {"COLD": "The cold launch", "WARM": "The warm launch", "HOT": "The hot launch"}
_START_SAID = {
    "COLD": "Each launch starts the app's process from nothing.",
    "WARM": "Each launch finds the app's process still running and makes its screen again.",
    "HOT": "Each launch brings back a screen that is still there, and the platform may record no launch for it.",
}
_KIND_TITLE = {
    PROFILE: ", as users get it from the Play Store",
    WARMED: " without the baseline profile",
    FULL: " with all of the app compiled ahead of time",
    NONE: " with nothing compiled ahead of time",
    AS_IS: ", compiled as the phone has it",
}


def _warmed(n: int | None) -> str:
    return f"{n} warm-up launch{'' if n == 1 else 'es'}" if n else "a few warm-up launches"


def _kind_said(mode: Mode) -> str:
    """What the benchmark does to the app's code before it measures, and what
    that makes of the numbers."""
    if mode.kind == PROFILE:
        with_it = "its baseline profile" + (", where the build has one," if mode.if_there else "")
        if mode.warmups:
            with_it += f" and what {_warmed(mode.warmups)} ran"
        return f"The benchmark compiles the app with {with_it} before it measures: the closest to what your users run."
    if mode.kind == WARMED:
        return (f"The benchmark compiles only what {_warmed(mode.warmups)} ran and leaves the baseline profile "
                "out: set against the launch with the profile, it shows what the profile saves.")
    if mode.kind == FULL:
        return ("The benchmark compiles all of the app ahead of time before it measures, which no install from "
                "the Play Store does.")
    if mode.kind == NONE:
        return ("The benchmark clears what the phone compiled ahead of time, so the app's code is compiled only "
                "as it runs: the slowest case, like the first launches after an install with no profile.")
    if mode.kind == AS_IS:
        return "The benchmark leaves the app compiled as the phone has it, so the numbers depend on what ran before."
    return ""


def title(mode: Mode, starts: bool, kinds: bool) -> str:
    """The first line of a test's card: the launch, and what sets it apart
    from its class's other tests (`apart`)."""
    head = _START_TITLE.get(mode.start or "", "The launch") if starts else "The launch"
    return head + (_KIND_TITLE.get(mode.kind or "", "") if kinds else "")


def said(mode: Mode, starts: bool, kinds: bool) -> str:
    """The sentences under it: how the start and the compilation that line
    names are made, and what their numbers mean."""
    return " ".join(p for p in (_START_SAID.get(mode.start or "", "") if starts else "",
                                _kind_said(mode) if kinds else "") if p)
