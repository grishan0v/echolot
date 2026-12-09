"""Loading and access for echolot.yml.

Deliberately a thin layer: no external schema validation, only what the
detectors actually need. Anything absent from the config falls back to the
default declared in the detector's own .sql file.
"""

from __future__ import annotations

import hashlib
import json
import math
import re
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import yaml


class ConfigError(Exception):
    pass


class NoWindow(ConfigError):
    """A trace the window cannot be taken from at all: no process the mask
    matches, a process with no thread slices, or, under `window: launch`, no
    launch of it. Alone, it is refused, as any trace the config does not fit.
    In a set, `analyze` leaves it out and names it, as long as the traces
    that do give a window are more than half of the set (#466)."""


# No anchor configured. The string is substituted where an anchor is matched,
# as a name and as a GLOB (#1012), and must match no real slice name either
# way; context.sql then collapses onto the whole trace.
NO_ANCHOR = "__echolot_no_anchor__"


class _Repeated(yaml.YAMLError):
    """A key written twice in one mapping."""


class _Loader(yaml.SafeLoader):
    """yaml's safe loader, refusing a key written twice in one mapping.

    yaml keeps the last and says nothing: a second `project:` block with
    another package won, and `analyze` then refused the recording because no
    process matched a package the person did not know was in force (#582).
    """

    def construct_mapping(self, node: yaml.MappingNode, deep: bool = False) -> dict:
        seen: dict[Any, int] = {}
        for key_node, _ in node.value:
            key = self.construct_object(key_node, deep=deep)
            line = key_node.start_mark.line + 1
            try:
                first = seen.get(key)
            except TypeError:
                continue  # an unhashable key: yaml says so itself
            if first is not None:
                raise _Repeated(f"the key {key!r} is written twice, on lines {first} "
                                f"and {line}: keep one")
            seen[key] = line
        return super().construct_mapping(node, deep=deep)


def _measured(node: Any) -> Any:
    """A config's values without the notes beside them (`_source`,
    `_evidence`, any key that starts with `_`), for `Config.sha`."""
    if isinstance(node, dict):
        return {str(k): _measured(v) for k, v in node.items() if not str(k).startswith("_")}
    if isinstance(node, list):
        return [_measured(v) for v in node]
    return node


def _load_yaml(p: Path) -> Any:
    """A file that does not parse is a config error, said with the line.

    Left as yaml's own exception it came out of every command as a
    traceback — for a missing colon in echolot.yml.
    """
    try:
        with p.open(encoding="utf-8") as f:
            return yaml.load(f, Loader=_Loader) or {}
    except _Repeated as e:
        raise ConfigError(f"{p}: {e}") from e
    except yaml.YAMLError as e:
        mark = getattr(e, "problem_mark", None)
        where = f" (line {mark.line + 1}, column {mark.column + 1})" if mark else ""
        problem = getattr(e, "problem", None) or str(e).splitlines()[0]
        raise ConfigError(f"{p}: does not parse{where}: {problem}") from e
    except UnicodeDecodeError as e:
        # A config saved in another encoding, with one non-ASCII comment.
        raise ConfigError(f"{p}: is not UTF-8 (byte {e.start}): save it as UTF-8") from e
    except OSError as e:
        raise ConfigError(f"{p}: cannot be read: {e.strerror or e}") from e


def merge(base: dict[str, Any], over: dict[str, Any]) -> dict[str, Any]:
    """Recursive merge: values on the right override the ones on the left."""
    result = dict(base)
    for key, value in over.items():
        if isinstance(value, dict) and isinstance(result.get(key), dict):
            result[key] = merge(result[key], value)
        else:
            result[key] = value
    return result


def local_value(path: Path, declared_key: Key) -> Any:
    """What `local.yml` at `path` alone says of a declared key, None when the
    file is not there or does not say it: for a reader that has no
    `echolot.yml` to lay it over yet. The start page asks it for
    `runner.device` before the first **Set it up** (#1282); after, `load`
    reads the two together. Read as `load` reads it: a file it would refuse
    is a ConfigError here too."""
    if not path.exists():
        return None
    if not path.is_file():
        raise ConfigError(f"{path}: is not a file")
    raw = _load_yaml(path)
    if not isinstance(raw, dict):
        raise ConfigError(f"{path}: expected a mapping")
    _known_sections(raw, path)
    _keys_of_sections(raw, path)
    section = raw.get(declared_key.section)
    return declared_key.read(section if isinstance(section, dict) else None)


# A scenario's name goes into the names of its traces,
# `feed_scroll_iter000.perfetto-trace`, so it is held to what a file name
# carries everywhere.
_SCENARIO_NAME = re.compile(r"[A-Za-z0-9][\w.-]*")
# What a scenario under `scenarios:` may hold: what `scenario:` holds, less
# the name its key already gives, and the runner keys and the thresholds it
# changes.
_SCENARIO_KEYS = ("start", "end", "window", "budget_ms", "runner", "detectors")

# A journey the config does not measure — a scroll beside a cold start — is a
# scenario of its own, never a question put to the one there is: a question
# about a list stuttering was hunted on a cold start, and its scroll traces
# were recorded by hand outside `collect` (#539). The two shapes that work,
# said where a name the config lacks is refused.
NEW_SCENARIO = (
    "A journey this config does not measure gets a scenario of its own under "
    "`scenarios:` (`echolot guide setup`, \"Adding a scenario\"), in one of two shapes:\n"
    "  - a `command` runner that drives the screen, such as `adb shell input swipe "
    "500 1500 500 300 600` (400 ms or more a swipe: a shorter one lands as a tap on a "
    "loaded phone), with `reset_policy: none`, no `start` or `end`, so the whole "
    "recording is the scenario, and `duration_ms` longer than the script;\n"
    "  - the project's own frame-timing macrobenchmark (`FrameTimingMetric`), as a "
    "`runner:` in `gradle` mode with its class in `gradle_args`: `echolot scan` lists "
    "the project's benchmarks")

# The sections of echolot.yml and local.yml. A key that is none of these was
# dropped without a word: `detectros:` ran on the built-in thresholds, and
# `instrumentaton:` on no allowed paths (#582). `threads` is read by nobody
# yet and documented as such; `tp_binary` is the older place of
# `toolchain.tp_binary`. Keys that start with `_` are setup's own notes.
_SECTIONS = ("project", "scenario", "scenarios", "runner", "detectors",
             "instrumentation", "domains", "loop", "threads", "toolchain", "tp_binary")


# --- the keys of each section -------------------------------------------------
#
# A key is declared once, by `key()`, and the declaration is both what lets a
# config set it and how the code reads it (#828). The lists of allowed keys
# used to be kept by hand beside the code that read them, and the two drifted:
# `power.py` read `runner.min_battery`, no list named it, and 0.18.0 refused
# every config that set it, the local.yml `collect` itself advised (#834).
#
# So `Config.get` refuses to read a key of these sections nobody declared,
# `Config.load` refuses a config that sets one, and both answer from the same
# table. A module that reads keys of its own declares them at its top and
# reads them through `Key.read` or `Config.value`.


class Kind:
    """What a key's value is, in the words a refusal or the reference uses."""

    def __init__(self, said: str, accepts: Callable[[Any], bool]):
        self.said = said
        self.accepts = accepts

    def __repr__(self) -> str:
        return f"Kind({self.said!r})"


def finite(value: Any) -> bool:
    """A number, and one arithmetic can use: not a bool, not `.nan`, not
    `.inf`. YAML reads `.nan` and `.inf` as floats, and a threshold of either
    went into a detector's SQL as the bare word `nan` (#852)."""
    return (not isinstance(value, bool) and isinstance(value, (int, float))
            and math.isfinite(value))


TEXT = Kind("text", lambda v: isinstance(v, str))
NUMBER = Kind("a number", finite)
INTEGER = Kind("a whole number", lambda v: not isinstance(v, bool) and isinstance(v, int))
FLAG = Kind("true or false", lambda v: isinstance(v, bool))
TEXTS = Kind("text, or a list of text",
             lambda v: isinstance(v, str)
             or isinstance(v, list) and all(isinstance(x, str) for x in v))
# A key whose reader takes more than one shape, and says which in its own
# refusal: `runner.sampling` is `true`, `false` or a rate; `runner.cooldown`
# is `false` or a block.
SHAPES = Kind("one of the shapes its reader names", lambda v: True)


@dataclass(frozen=True)
class Key:
    """One key of one section: what it holds, what it is when the config does
    not set it, and what it means."""

    section: str
    name: str
    kind: Kind
    default: Any
    meaning: str

    @property
    def dotted(self) -> str:
        return f"{self.section}.{self.name}"

    def read(self, block: dict[str, Any] | None) -> Any:
        """The value in `block`, the section already read, or the default
        when the key is not there. `null` written out is read as `null`,
        as it always was."""
        return (block or {}).get(self.name, self.default)


_TABLE: dict[tuple[str, str], Key] = {}

# The sections whose keys are declared, and so checked on load and on read.
# `scenario`, `scenarios` and `detectors` check their own shape where they
# are read; `domains` and `threads` hold names of the project's own.
DECLARED_SECTIONS = ("project", "runner", "toolchain", "loop", "instrumentation")

# The modules that declare keys of their own, imported before the table is
# read so that every declaration has run. A test fails on a module that
# calls `key()` and is not here.
_DECLARING = ("runner", "stabilize", "composenames", "power")


def key(section: str, name: str, kind: Kind, default: Any, meaning: str) -> Key:
    """Declare a key, once. Its section is one of DECLARED_SECTIONS."""
    if section not in DECLARED_SECTIONS:
        raise ValueError(f"{section} is not a section whose keys are declared")
    if (section, name) in _TABLE:
        raise ValueError(f"{section}.{name} is declared twice")
    declared_key = Key(section, name, kind, default, meaning)
    _TABLE[(section, name)] = declared_key
    return declared_key


def declared(section: str | None = None) -> list[Key]:
    """Every declared key, or a section's, in the order they were declared."""
    import importlib
    for name in _DECLARING:
        importlib.import_module(f"{__package__}.{name}")
    return [k for k in _TABLE.values() if section is None or k.section == section]


def keys_of(section: str) -> tuple[str, ...]:
    """The names a section takes."""
    return tuple(k.name for k in declared(section))


def declaration(dotted: str) -> Key | None:
    """The declaration of `section.key`, or None when there is none."""
    section, _, name = dotted.partition(".")
    declared()
    return _TABLE.get((section, name))


PACKAGE = key("project", "package", TEXT, None,
              "The app's package as installed on the device. Every command that "
              "looks for the app reads it.")
PROCESS = key("project", "process", TEXT, None,
              "The process to measure, as a glob, when it is not the package.")
ROOT = key("project", "root", TEXT, None,
           "The checkout rows are placed in, from the config's directory.")
MAPPING = key("project", "mapping", TEXT, None,
              "The build's R8 or ProGuard mapping.txt, from the config's directory.")
INSTALL = key("project", "install", TEXT, None,
              "The command that builds the measured build and puts it on the phone, typed in the "
              "config's folder. The agent started from `echolot ui` is told it, and so is its screen.")
TP_BINARY = key("toolchain", "tp_binary", TEXT, None,
                "Your own trace_processor_shell. Usually in local.yml.")
MAX_ROUNDS = key("loop", "max_rounds", INTEGER, 3,
                 "How many rounds an investigation takes before it stops; read by "
                 "`reflect`, the hunt and the page.")
ON_EXHAUSTED = key("loop", "on_exhausted", TEXT, None,
                   "What the agent does when the rounds run out, as its skill says.")
ALLOWED = key("instrumentation", "allowed", TEXTS, None,
              "The folders `mark` may put markers in, as globs. Empty allows "
              "every place.")
TEMP_PREFIX = key("instrumentation", "temp_prefix", TEXT, "AGENTTMP_",
                  "What every temporary marker's name starts with.")
# The prefix when the config names none. Every reader takes the prefix from
# `Config.temp_prefix`, or from `mark.Markers` for a project without a
# config, and nowhere else (#829).
DEFAULT_PREFIX = TEMP_PREFIX.default
CLEANUP = key("instrumentation", "cleanup", TEXT, None,
              "When the agent takes its markers out, as its skill says.")


def _known_sections(raw: dict[str, Any], p: Path) -> None:
    """Refuse a section echolot.yml or local.yml does not have, by name."""
    unknown = [k for k in raw if k not in _SECTIONS and not str(k).startswith("_")]
    if unknown:
        raise ConfigError(
            f"{p}: no section {', '.join(repr(k) for k in unknown)}. "
            f"The sections are {', '.join(_SECTIONS)}")


# Keys a release took out, each with what to write instead. Refused in
# their own words: the generic "no key ... It takes ..." does not say what
# replaced them. `project.source_root` was read by no command from 0.19.0,
# which said the release after it would refuse it, and 0.20.0 still only warned
# (#830, #1165).
GONE: dict[tuple[str, str], str] = {
    ("project", "source_root"):
        "project.source_root is gone since 0.21.0: no command read it since 0.19.0. "
        "Take the line out; project.root names the checkout when it is not the "
        "config's folder.",
}


def _line_of(p: Path, section: str, name: str) -> int | None:
    """The line `name` is written on under `section` in `p`, or None when
    the file does not say (it is read again: the values keep no lines)."""
    try:
        node = yaml.compose(p.read_text(encoding="utf-8"), Loader=yaml.SafeLoader)
    except (OSError, UnicodeError, yaml.YAMLError):
        return None
    for level in (section, name):
        if not isinstance(node, yaml.MappingNode):
            return None
        found = next(((k, v) for k, v in node.value if k.value == level), None)
        if found is None:
            return None
        if level == name:
            return found[0].start_mark.line + 1
        node = found[1]
    return None


def _gone_keys(node: dict[str, Any], p: Path, section: str) -> None:
    """Refuse a key a release took out, with the file, its line and what to
    write instead."""
    for name in node:
        said = GONE.get((section, str(name)))
        if said is not None:
            line = _line_of(p, section, str(name))
            raise ConfigError(f"{p}, line {line}: {said}" if line else f"{p}: {said}")


def _section_keys(raw: dict[str, Any], p: Path, section: str,
                  keys: tuple[str, ...], where: str | None = None) -> None:
    """Refuse a key `section` does not have, by name, with the keys it has.

    A key nobody asks for was never looked at: `instrumentation.alowed` was
    dropped, and the empty list left behind allows every place (#735).
    Keys that start with `_` are setup's own notes.
    """
    node = raw.get(section)
    where = where or section
    if node is None or section in ("project", "runner") and not isinstance(node, dict):
        # Refused where they are read, in their own words: a runner with the
        # mode it most likely means (`Config.runner`), a project with the
        # two names it holds (`_named_by_text`).
        return
    if not isinstance(node, dict):
        raise ConfigError(f"{p}: {where} must be a mapping with "
                          f"{', '.join(keys)} under it, got {node!r}")
    if where == section:
        _gone_keys(node, p, section)
    unknown = [k for k in node if k not in keys and not str(k).startswith("_")]
    if unknown:
        raise ConfigError(
            f"{p}: no key {', '.join(repr(k) for k in unknown)} under {where}. "
            f"It takes {', '.join(keys)}")


def _keys_of_sections(raw: dict[str, Any], p: Path) -> None:
    """Refuse a key a section does not declare, in every section whose keys
    are declared (#737, #828). `detectors:` and the scenarios check their
    own, and `runner:` is a mapping in a scenario under `scenarios:` too."""
    for section in DECLARED_SECTIONS:
        _section_keys(raw, p, section, keys_of(section))
    many = raw.get("scenarios")
    if isinstance(many, dict):
        for name, block in many.items():
            if isinstance(block, dict) and isinstance(block.get("runner"), dict):
                _section_keys(block, p, "runner", keys_of("runner"),
                              where=f"scenarios.{name}.runner")


def _named_by_text(raw: dict[str, Any], p: Path) -> None:
    """`project.package` and `project.process` are text, the glob a process matches.

    A list given as the package was never looked at while `process` was set,
    and a number given as the process was taken as the glob "12345".
    """
    project = raw.get("project")
    if project is None:
        return
    if not isinstance(project, dict):
        raise ConfigError(f"{p}: project must be a mapping with `package` and "
                          f"`process` under it, got {project!r}")
    for key in ("package", "process"):
        value = project.get(key)
        if value is not None and not isinstance(value, str):
            raise ConfigError(
                f"{p}: project.{key} must be one name, written as text, got {value!r}"
                + (". One package per config: name another app's in a config of its own"
                   if isinstance(value, list) and key == "package" else ""))

# `scenario.window: launch`: the window is how the app opens, as the platform
# records it, and the trace says where it ends (see launch.py).
# `scenario.window: whole`: the window is the whole trace, from its first
# moment to its last, for a recording made outside any scenario (#519);
# `analyze --whole-trace` takes it without a word in the config. The two
# windows a scenario can name without an anchor; any other scenario says
# where it starts and ends with `start` and `end`.
LAUNCH = "launch"
WHOLE = "whole"
_WINDOWS = (LAUNCH, WHOLE)
# What `analyze --whole-trace` calls the scenario it measures, and the
# directory its report goes to: the name of no scenario in the config, so
# that it never takes the place of one's latest report.
WHOLE_TRACE = "whole-trace"
# `analyze --range`: the window is a stretch of one trace given on the
# command line (#1256). No config names it, so it is no `_WINDOWS` word: it
# is what `scenario_window` reads while `Config.range` is set.
RANGE = "range"


@dataclass(frozen=True)
class Range:
    """`analyze --range <start>..<end>`, as it was typed and as it was read.

    The bounds are raw trace nanoseconds, as Perfetto shows a timestamp
    (`unit` `ns`), or milliseconds from the trace's first moment, written
    with `ms` (`unit` `ms`). Which one is in the syntax, so that a number is
    never guessed at by its size. Both bounds are in one form: a raw
    timestamp and an offset cannot be ordered before the trace is open, and
    the order is refused here, before it is.
    """
    start: float
    end: float
    unit: str
    text: str


# A bound: a whole number of nanoseconds, or a number of milliseconds.
_BOUND = re.compile(r"(?P<n>\d+(?:\.\d+)?)(?P<ms>ms)?")


def parse_range(text: str) -> Range:
    """`--range <start>..<end>`, or a ConfigError that says what it takes."""
    takes = ("--range takes <start>..<end>: two raw trace timestamps in "
             "nanoseconds, as Perfetto shows them (184239100000000..184239900000000), "
             "or two offsets from the trace's start in milliseconds (500ms..900ms)")
    raw = str(text).strip()
    first, sep, second = raw.partition("..")
    parts = [_BOUND.fullmatch(b.strip()) for b in (first, second)]
    if not sep or not all(parts):
        raise ConfigError(f"--range {raw}: {takes}")
    a, b = parts
    if bool(a["ms"]) != bool(b["ms"]):
        raise ConfigError(
            f"--range {raw}: one bound is in milliseconds from the trace's start "
            f"and the other a raw timestamp. Write both one way: {takes}")
    unit = "ms" if a["ms"] else "ns"
    if unit == "ns" and ("." in a["n"] or "." in b["n"]):
        raise ConfigError(f"--range {raw}: a raw timestamp is a whole number of "
                          f"nanoseconds. {takes}")
    start, end = (float(m["n"]) if unit == "ms" else int(m["n"]) for m in (a, b))
    if end <= start:
        raise ConfigError(
            f"--range {raw}: the end is not after the start. The first bound is "
            f"where the stretch starts, the second where it ends")
    return Range(start, end, unit, raw)


def _detectors_section(node: Any, where: str) -> dict[str, Any]:
    """A `detectors:` section, refused in a sentence when it has no shape.

    Under a detector go its thresholds, or `false`, or nothing at all.
    `frame_jank: true` used to pass here and fail two calls later as
    `dict(True)` — a traceback for what reads like switching a detector
    on, which is what every detector already is. `where` is the section's
    place in the file: `detectors`, or a scenario's own.
    """
    node = node or {}
    if not isinstance(node, dict):
        lead = "the detectors section" if where == "detectors" else where
        raise ConfigError(
            f"{lead} must be a mapping of detector names, "
            f"got a {type(node).__name__}. Each detector is a key: "
            f"`frame_jank: false` turns one off, and thresholds go under "
            f"its name — `main_thread_block:` with `min_slice_ms: 16` "
            f"beneath it.")
    for name, value in node.items():
        if value is None or value is False or isinstance(value, dict):
            continue
        said = "true" if value is True else repr(value)
        raise ConfigError(
            f"{where}.{name}: {said} is not a setting. Every detector "
            f"runs unless the config turns it off: leave `{name}` out to "
            f"run it on its shipped thresholds, write thresholds under it "
            f"to tune it (`echolot explain {name}` lists them), or `{name}: "
            f"false` to turn it off.")
    return node


def _window_named(where: str, block: dict[str, Any]) -> str | None:
    """A scenario's `window`, refused in a sentence when it cannot be meant.

    `where` is the scenario's place in the file, `scenario` or
    `scenarios.<name>`. A window and an anchor are two answers to one
    question, where the scenario starts and ends, so a scenario holds one of
    them: `window: launch` beside `end: Screen.loaded` would have to drop one
    without saying which.
    """
    node = block.get("window")
    if isinstance(node, dict):
        if "name" not in node:
            raise ConfigError(
                f"{where}.window: the block has no `name`. Write `name: "
                f"{LAUNCH}` there, or leave `window` out and name `start` and "
                f"`end`")
        node = node["name"]
    if node is None or str(node).strip() == "":
        return None
    if node not in _WINDOWS:
        raise ConfigError(
            f"{where}.window: {node!r} is no window. It takes `{LAUNCH}`: how "
            f"the app opens, from the launch the platform records; or "
            f"`{WHOLE}`: the whole trace, for a recording made outside any "
            f"scenario. Any other scenario says where it starts and ends with "
            f"`start` and `end`")
    beside = [key for key in ("start", "end") if _anchor_named(block.get(key))]
    if beside:
        raise ConfigError(
            f"{where}: `window: {node}` and "
            + " and ".join(f"`{key}`" for key in beside)
            + " are two ways to say where the window is: keep one. "
            + ("The launch window takes its start and its end from the trace"
               if node == LAUNCH else
               "The whole trace starts and ends where the recording does"))
    # The whole trace is as long as somebody let the recording run: a limit
    # held against that length is a limit on the recording, and its verdict
    # would read as one about the app.
    if node == WHOLE and block.get("budget_ms") is not None:
        raise ConfigError(
            f"{where}: `window: {WHOLE}` and `budget_ms` cannot go together. The "
            f"whole trace is as long as the recording ran, so a time limit on it "
            f"says nothing about the app: name `start` and `end` to give the "
            f"scenario a window a limit can be held against")
    return str(node)


def _anchor_named(node: Any) -> bool:
    """Whether a scenario's `start` or `end` names an anchor at all."""
    if isinstance(node, dict):
        node = node.get("name")
    return node is not None and str(node).strip() != ""


def _one_scenario_keys(block: dict[str, Any]) -> None:
    """The keys of a single `scenario:` block, checked as `scenarios:` checks its own.

    `scenario:` written for `scenarios:` read the two scenario names under it
    as keys of one scenario called `run`. The anchors went with them, and
    the whole recording was measured: a complete report about something
    other than the scenario (#582). A key that is a block with `start`,
    `end` or `window` under it is most likely such a name, and is said so.
    """
    keys = ("name",) + _SCENARIO_KEYS
    unknown = [k for k in block if k not in keys and not str(k).startswith("_")]
    if not unknown:
        return
    named = [k for k in unknown if isinstance(block[k], dict)
             and any(a in block[k] for a in ("start", "end", "window"))]
    if named:
        raise ConfigError(
            f"scenario: {', '.join(repr(k) for k in named)} reads as a scenario's name: "
            f"several scenarios go under `scenarios:`, each named by its key. "
            f"`scenario:` holds one, with {', '.join(keys)}")
    raise ConfigError(
        f"scenario: no key {', '.join(repr(k) for k in unknown)} in a scenario. "
        f"It takes {', '.join(keys)}")


def _not_a_block(node: Any) -> str:
    """Why a `scenario:` that is not a block is refused, and how to write one.

    `scenario: coldStart` was read as a scenario with no name and no anchors:
    a complete report, called `run`, about the whole recording (#736).
    """
    hint = ""
    if node == LAUNCH:
        hint = (f" How the app opens is `window: {LAUNCH}` under it, in place "
                f"of `start` and `end`.")
    elif isinstance(node, str) and _SCENARIO_NAME.fullmatch(node):
        hint = f" `{node}` reads as its name: `name: {node}`, indented under `scenario:`."
    return (f"scenario must be a block, got {node!r}: `scenario:` on a line of "
            f"its own, then `name`, `start` and `end` under it, indented "
            f"(or `window: {LAUNCH}` in place of `start` and `end`). Several "
            f"scenarios go under `scenarios:`, each named by its key.{hint}")


class Config:
    def __init__(self, raw: dict[str, Any], path: Path | None = None,
                 local_path: Path | None = None):
        self.raw = raw
        self.path = path
        self.local_path = local_path
        # Which of `scenarios:` the scenario's accessors read. None is the
        # first, and the only one of a config with one `scenario:`.
        self.scenario_key: str | None = None
        # `analyze --root`: the checkout named on the command line, over
        # `project.root` (see `sources`).
        self.root_override: Path | None = None
        # `analyze --whole-trace`: the window is the whole trace, whatever
        # scenario the config names (see `_scenario`).
        self.whole_trace = False
        # `analyze --range`: the window is this stretch of the trace, in
        # place of the scenario's own; its thresholds and process stay.
        self.range: Range | None = None

    @classmethod
    def load(cls, path: str | Path, local: str | Path | None = None,
             scenario: str | None = None) -> "Config":
        """The project config, with local overrides layered on top, reading
        the scenario called `scenario` (see `select`).

        Reads like `gradle.properties` next to `local.properties`: `echolot.yml`
        is committed and identical for everyone, `local.yml` sits beside it in
        `.gitignore` and holds machine-specific things — device serials, a path
        to your own `trace_processor_shell`. The merge is recursive; local wins.
        """
        p = Path(path)
        if not p.exists():
            raise ConfigError(f"config not found: {p}")
        if not p.is_file():
            raise ConfigError(f"{p}: is not a file — -c takes the path to echolot.yml")
        raw = _load_yaml(p)
        if not isinstance(raw, dict):
            raise ConfigError(f"{p}: expected a mapping at the top level")
        _known_sections(raw, p)
        _keys_of_sections(raw, p)
        _named_by_text(raw, p)

        local_path = Path(local) if local else p.parent / "local.yml"
        used_local = None
        if local_path.exists():
            if not local_path.is_file():
                raise ConfigError(f"{local_path}: is not a file")
            overlay = _load_yaml(local_path)
            if not isinstance(overlay, dict):
                raise ConfigError(f"{local_path}: expected a mapping")
            _known_sections(overlay, local_path)
            _keys_of_sections(overlay, local_path)
            _named_by_text(overlay, local_path)
            raw = merge(raw, overlay)
            used_local = local_path
        elif local:
            # A file named explicitly but missing is almost certainly a typo.
            raise ConfigError(f"local config not found: {local_path}")

        cfg = cls(raw, p, used_local)
        # Checked on load rather than on first use, because the first use
        # is not always inside a command that turns a ConfigError into a
        # sentence: `reflect` reads the thresholds for its snapshot outside
        # any such handler, and `detectors:` written as a list took it down
        # with a traceback. Every loader already answers a config that does
        # not load. The scenarios too, for the same reason.
        cfg._detectors()
        # The guard `mark` applies, for the same reason: a value it cannot
        # read must not reach it as no guard at all.
        cfg.allowed  # noqa: B018
        cfg.select(scenario)
        # And the window a single `scenario:` names, for the same reason.
        _window_named(*cfg._scenario())
        return cfg

    @property
    def sha(self) -> str | None:
        """A short hash of what in the file applies to the selected scenario:
        enough to tell two configs apart.

        Goes into report.json and the run log, so a report can be matched to
        the config that produced it, and a config edited where it applies
        shows as a different one. What applies is every section of
        `echolot.yml` (project, runner, detectors, instrumentation and the
        rest) and, under `scenarios:`, the selected scenario's block alone.
        An edit to another scenario changed the hash of the whole file, and
        `compare` said "the config changed" between two rounds of one that
        nothing had touched (#928). Comments, layout and the `_source` and
        `_evidence` notes measure nothing and are left out.

        The scenario is hashed as one scenario, whichever way it is written:
        `scenario: {name: X, …}` and `X:` under `scenarios:` are the same
        scenario, and the config the page writes has to become the second to
        take another journey. Hashed as written, the move alone read as "the
        config changed" and the page's check as "not recorded alike" (#1312).
        Both are hashed as the single `scenario:` they amount to, the form
        most configs are written in, so its hash stays what it was.
        """
        return self._digest(limit=True)

    @property
    def measure_sha(self) -> str | None:
        """`sha` with the scenario's time limit (`budget_ms`) left out: what
        decides what is measured and found, without what decides the verdict
        on it. Two reports alike here and not in `sha` differ in their time
        limit alone, and the same recordings read with either measured the
        same."""
        return self._digest(limit=False)

    def _digest(self, limit: bool) -> str | None:
        """`sha`, or with `limit` False `measure_sha`."""
        if self.path is None or not Path(self.path).exists():
            return None
        try:
            raw = _load_yaml(Path(self.path))
        except ConfigError:
            raw = None
        if not isinstance(raw, dict):
            return hashlib.sha256(Path(self.path).read_bytes()).hexdigest()[:12]
        many = raw.get("scenarios")
        if isinstance(many, dict) and many:
            name = self.scenario_key if self.scenario_key in many else next(iter(many))
            block = many[name] if isinstance(many[name], dict) else {}
            raw = {k: v for k, v in raw.items() if k != "scenarios"}
            raw["scenario"] = {**block, "name": name}
        one = raw.get("scenario")
        if isinstance(one, dict) and str(one.get("name") or "run") == "run":
            # A scenario with no name is called `run`, and one named `run`
            # under `scenarios:` is that scenario.
            raw = {**raw, "scenario": {k: v for k, v in one.items() if k != "name"}}
        one = raw.get("scenario")
        if not limit and isinstance(one, dict):
            raw = {**raw, "scenario": {k: v for k, v in one.items() if k != "budget_ms"}}
        applied = json.dumps(_measured(raw), sort_keys=True, default=str, ensure_ascii=False)
        return hashlib.sha256(applied.encode("utf-8")).hexdigest()[:12]

    @property
    def tp_binary(self) -> str | None:
        """Your own trace_processor_shell. Usually arrives from local.yml.

        `~` is expanded and a relative path is taken from the config's
        directory, as `project.mapping` is: `analyze` is often run from the
        directory that holds the traces, and `tools/trace_processor_shell`
        resolved there was no file. A bare name is a command on PATH unless
        the config's directory holds a file of that name.
        """
        value = self.value(TP_BINARY) or self.get("tp_binary")
        if not value:
            return None
        text = str(value)
        path = Path(text).expanduser()
        if path.is_absolute() or self.path is None:
            return str(path)
        beside = Path(self.path).parent / path
        if len(path.parts) == 1 and not text.startswith(".") and not beside.is_file():
            return text
        return str(beside)

    def get(self, dotted: str, default: Any = None) -> Any:
        """The raw value at `dotted`, or `default`.

        A key of a section whose keys are declared is read only when it is
        declared: a key nobody declared is one `Config.load` refuses, so
        reading it is a mistake in the code, said here rather than found
        as a config nobody can write (#828). Setup's own notes, the keys
        that start with `_`, are read as the load lets them through.
        """
        section, _, rest = dotted.partition(".")
        if (section in DECLARED_SECTIONS and rest and not rest.startswith("_")
                and declaration(dotted) is None):
            raise KeyError(f"{dotted} is read but not declared: declare it with "
                           f"config.key(), which also lets a config set it")
        node: Any = self.raw
        for part in dotted.split("."):
            if not isinstance(node, dict) or part not in node:
                return default
            node = node[part]
        return node

    def value(self, declared_key: Key) -> Any:
        """A declared key's value, or its default. A runner key is read from
        the runner section with the selected scenario's laid over it."""
        if declared_key.section == "runner":
            return declared_key.read(self.runner)
        block = self.get(declared_key.section)
        return declared_key.read(block if isinstance(block, dict) else None)

    def written(self, declared_key: Key) -> Any:
        """What the config itself writes for a declared key, None when it
        writes nothing: for a record of the config as it is, where the
        default would claim something nobody wrote."""
        if declared_key.section == "runner":
            return self.runner.get(declared_key.name)
        block = self.get(declared_key.section)
        return block.get(declared_key.name) if isinstance(block, dict) else None

    @property
    def install(self) -> str | None:
        """`project.install`: the command that builds and installs the
        measured build, as the agent and the screen before it starts are
        told it. None where the config names none."""
        found = self.value(INSTALL)
        return (found.strip() or None) if isinstance(found, str) else None

    @property
    def temp_prefix(self) -> str:
        """`instrumentation.temp_prefix`: what every temporary marker's name
        starts with. Read here and nowhere else, with its one default.

        It was read in fifteen places with a fallback each, and a detector
        parameter that holds the same prefix was read in none: a project with
        its own prefix lost `repeated_work`'s near misses without a word (#874).
        """
        value = self.value(TEMP_PREFIX)
        return str(value) if value else TEMP_PREFIX.default

    def confirmed(self) -> dict[str, Any]:
        """Every value a person confirmed, by its dotted key.

        Setup marks a block `_source: confirmed_by_user` when a human chose
        it — the end of the scenario, most often — and that choice is theirs:
        an agent that finds it wrong asks, and does not change it. Each key of
        such a block is listed, the provenance keys (`_source`, `_evidence`)
        left out.
        """
        found: dict[str, Any] = {}

        def walk(node: Any, prefix: str) -> None:
            if not isinstance(node, dict):
                return
            if node.get("_source") == "confirmed_by_user":
                for key, value in node.items():
                    if not str(key).startswith("_"):
                        found[f"{prefix}{key}"] = value
            for key, value in node.items():
                walk(value, f"{prefix}{key}.")

        walk(self.raw, "")
        return found

    # --- the fields context.sql relies on ---

    @property
    def process(self) -> str:
        proc = self.value(PROCESS) or self.value(PACKAGE)
        if not proc:
            raise ConfigError("neither project.process nor project.package set")
        return str(proc)

    @property
    def sources(self) -> Path:
        """The checkout whose sources rows are placed in and composables are
        told apart by: `analyze --root`, then `project.root`, then the
        config's own directory.

        A relative `project.root` is taken from the config's directory, as
        `project.mapping` is. Without either, a config copied out of the
        checkout to analyze traces on their own placed nothing and found no
        composable of the project's, and nothing said so (#499).
        """
        if self.root_override is not None:
            return self.root_override.resolve()
        here = Path(self.path).resolve().parent if self.path else Path.cwd()
        value = self.value(ROOT)
        if value is None or value == "":
            return here
        if not isinstance(value, str):
            raise ConfigError(f"{self.path}: project.root must be a path, written as text, got {value!r}")
        return (here / Path(value).expanduser()).resolve()

    @property
    def allowed(self) -> list[str]:
        """`instrumentation.allowed`: the folders `mark` may put markers in,
        as globs. Empty allows every place.

        One folder written as text is a list of one, as the page reads it
        (`dig.allowed`). `list()` of the text was one entry per letter:
        `app/src/main` refused every place, and the lone `*` of `feature/*`
        allowed every one (#735). Anything else is refused by name.
        """
        value = self.value(ALLOWED)
        if value is None:
            return []
        if isinstance(value, str):
            return [value]
        if isinstance(value, list) and all(isinstance(v, str) for v in value):
            return list(value)
        raise ConfigError(
            f"instrumentation.allowed must be a folder or a list of folders, "
            f"written as text, got {value!r}. For example "
            f'`allowed: ["app/src/main", "feature/*/src/main"]`')

    @property
    def mapping(self) -> Path | None:
        """The build's R8 or ProGuard `mapping.txt`, or None when there is none to read.

        A relative path is taken from the config's directory, where the build
        outputs live as well. It names back the frames of whatever package
        they were installed under, so it needs no `project.package`: a
        benchmark build is often installed as the release's package with a
        suffix, and the mapping that once had to name that package found none
        of its frames when the config held the release's (#576).

        A file that is not there yet is no mistake of the config's: AGP
        writes it when the variant is built, and `scan` names it before
        anything has been. It reads as None here, and `missing_mapping`
        names it for whoever says so.
        """
        path = self._mapping_named()
        return path if path is not None and path.is_file() else None

    @property
    def missing_mapping(self) -> Path | None:
        """The mapping the config names, when there is no file there yet."""
        path = self._mapping_named()
        return path if path is not None and not path.is_file() else None

    def _mapping_named(self) -> Path | None:
        """The path `project.mapping` names, whether or not the file is there.

        What the value cannot mean is the config's mistake and is refused: a
        value that is no path.
        """
        value = self.value(MAPPING)
        if value is None or value == "":
            return None
        if not isinstance(value, str):
            raise ConfigError(
                f"project.mapping must be a path to the build's mapping.txt — "
                f"got {value!r}")
        path = Path(value).expanduser()
        if not path.is_absolute():
            path = (Path(self.path).parent if self.path else Path.cwd()) / path
        return path

    @property
    def scenario_start(self) -> str:
        """The start anchor; none under `--range`, whose window no anchor cuts."""
        if self.range is not None:
            return NO_ANCHOR
        return self._anchor("start")

    @property
    def scenario_end(self) -> str:
        if self.range is not None:
            return NO_ANCHOR
        return self._anchor("end")

    @property
    def scenario_budget_ms(self) -> float | None:
        """What the scenario may take, in milliseconds, or None when it says
        nothing. The report carries it and the verdict is the window against
        it; nothing fails when it is exceeded, because there is no gate (see
        docs/compare.md).

        A value that is no positive number is refused in a sentence rather
        than read as "no budget": `budget_ms: 2.5s` would otherwise leave a
        verdict that says no limit was set, over a limit somebody wrote down.

        None under `--range`: the budget is what the scenario's window may
        take, and a range is as long as whoever typed it made it.
        """
        where, block = self._scenario()
        value = block.get("budget_ms")
        if value is None or self.range is not None:
            return None
        if (isinstance(value, bool) or not isinstance(value, (int, float))
                or not math.isfinite(value) or value <= 0):
            raise ConfigError(
                f"{where}.budget_ms must be a number of milliseconds above zero, "
                f"like `budget_ms: 2500` for 2.5 s, got {value!r}")
        return float(value)

    @property
    def scenario_window(self) -> str | None:
        """The window the scenario names instead of two anchors: `launch` or
        `whole`, or None for a scenario that says where it starts and ends.

        Written as the anchors are: the word itself, or a block with `name`
        beside its `_source` and `_evidence`. `range` under `analyze
        --range`, whatever the scenario names: the range replaces it.
        """
        where, block = self._scenario()
        named = _window_named(where, block)
        return RANGE if self.range is not None else named

    @property
    def scenarios(self) -> list[str]:
        """The scenarios this config names, in its order.

        `scenarios:` maps each name to a scenario; `scenario:` is one, named
        by its `name`. A config with neither has one scenario too, the whole
        trace, named `run` as before.
        """
        many = self._many()
        return list(many) if many is not None else [self.scenario_name]

    def select(self, name: str | None) -> "Config":
        """Read the scenario called `name` from here on: its window, its
        name, and its runner keys and thresholds over the config's.

        None reads the first. A name this config does not have is refused,
        with the names it does have and the two shapes a scenario for another
        journey takes, so that the refusal says how to add one (#539).
        """
        many = self._many()
        if name is None:
            self.scenario_key = None
        elif many is None:
            if name != self.scenario_name:
                raise ConfigError(
                    f"--scenario {name}: this config has one scenario, "
                    f"`{self.scenario_name}`. Name several under `scenarios:` "
                    f"to choose among them.\n{NEW_SCENARIO}")
        elif name not in many:
            raise ConfigError(
                f"--scenario {name}: no such scenario in this config. It has "
                + ", ".join(f"`{n}`" for n in many) + f".\n{NEW_SCENARIO}")
        else:
            self.scenario_key = name
        return self

    def _many(self) -> dict[str, dict[str, Any]] | None:
        """`scenarios:`, refused in a sentence when it has no shape; None
        for a config that writes one `scenario:` or none."""
        many = self.get("scenarios")
        if many is None:
            return None
        if self.get("scenario") is not None:
            raise ConfigError(
                "scenario and scenarios are two ways to write the scenarios: "
                "keep one. One scenario goes under `scenario:`; several go "
                "under `scenarios:`, each named by its key")
        if not isinstance(many, dict) or not many:
            raise ConfigError(
                f"scenarios must map a name to a scenario, got {many!r}: "
                f"`scenarios:`, then `cold_start:` indented, with its `start` "
                f"and `end` under it")
        out: dict[str, dict[str, Any]] = {}
        for name, block in many.items():
            if not isinstance(name, str) or not _SCENARIO_NAME.fullmatch(name):
                raise ConfigError(
                    f"scenarios: {name!r} cannot name a scenario. The name goes "
                    f"into its traces' file names: letters, digits, `_`, `.` "
                    f"and `-`, starting with a letter or a digit")
            block = {} if block is None else block
            if not isinstance(block, dict):
                raise ConfigError(
                    f"scenarios.{name} must be a mapping with `start` and "
                    f"`end` under it, got {block!r}")
            if "name" in block:
                raise ConfigError(
                    f"scenarios.{name}: a scenario under `scenarios:` is named "
                    f"by its key, so it has no `name`")
            unknown = [k for k in block
                       if k not in _SCENARIO_KEYS and not str(k).startswith("_")]
            if unknown:
                raise ConfigError(
                    f"scenarios.{name}: no key {', '.join(repr(k) for k in unknown)} "
                    f"in a scenario. It takes {', '.join(_SCENARIO_KEYS)}")
            if block.get("runner") is not None and not isinstance(block["runner"], dict):
                raise ConfigError(
                    f"scenarios.{name}.runner must be a mapping of the runner "
                    f"keys this scenario changes, got {block['runner']!r}")
            _detectors_section(block.get("detectors"), f"scenarios.{name}.detectors")
            # Every scenario's, the ones not being measured included, as the
            # thresholds are: a window this config cannot mean would wait for
            # the day that scenario is measured.
            _window_named(f"scenarios.{name}", block)
            out[name] = block
        return out

    def _scenario(self) -> tuple[str, dict[str, Any]]:
        """The scenario the accessors read: where it is written, and its block.

        Under `analyze --whole-trace` it is a scenario of its own, which the
        config does not write: called `whole-trace`, its window the whole
        trace, with no anchor, no limit, and no runner keys or thresholds of
        its own. The config's top-level thresholds are what it runs on. The
        config's scenarios are still read, so that one it cannot mean is
        refused as on any other run.
        """
        many = self._many()
        if self.whole_trace:
            return "scenario", {"name": WHOLE_TRACE, "window": WHOLE}
        if many is None:
            node = self.get("scenario")
            if node is None:
                return "scenario", {}
            if not isinstance(node, dict):
                raise ConfigError(_not_a_block(node))
            _one_scenario_keys(node)
            return "scenario", node
        name = self.scenario_key or next(iter(many))
        return f"scenarios.{name}", many[name]

    def _anchor(self, key: str) -> str:
        where, block = self._scenario()
        dotted = f"{where}.{key}"
        node = block.get(key)
        if node is None:
            return NO_ANCHOR
        if isinstance(node, dict):
            if "name" not in node:
                raise ConfigError(
                    f"{dotted}: the block has no `name`. Write the slice name "
                    f"there, or `name: null` when nothing was found")
            name = node["name"]
            # `name: null` beside `_source` and `_evidence` is how setup
            # writes "nothing found", and it means no anchor.
            if name is None or str(name).strip() == "":
                return NO_ANCHOR
            return str(name)
        return str(node)

    def _shared_detectors(self) -> dict[str, Any]:
        """The top-level `detectors:` section, every scenario's."""
        return _detectors_section(self.get("detectors"), "detectors")

    def _own_detectors(self) -> dict[str, Any]:
        """The selected scenario's own `detectors:`, empty for a config with
        one `scenario:`, which keeps its thresholds at the top level."""
        where, block = self._scenario()
        if where == "scenario":
            # Read nowhere, and so refused rather than left to look as if it
            # tuned something: one scenario's thresholds are the config's.
            if block.get("detectors") is not None:
                raise ConfigError(
                    "scenario.detectors: a config with one scenario keeps its "
                    "thresholds in the top-level `detectors:`. A scenario's own "
                    "go under its name in `scenarios:`, beside the others'")
            return {}
        return _detectors_section(block.get("detectors"), f"{where}.detectors")

    def _detectors(self) -> dict[str, Any]:
        """The thresholds this scenario runs on: `detectors:`, with the
        scenario's own section laid over it, a threshold at a time.

        Two journeys of one app can differ two- or threefold in what is
        normal for them, and one set calibrated on either hid rows in the
        other or listed the other's normal run (#351). So a scenario under
        `scenarios:` may carry a `detectors:` of its own. What it names wins
        for it alone; what it leaves out comes from the top. `false` there
        turns a detector off for that scenario, thresholds there turn on one
        the top turned off, and an entry with nothing under it adds nothing.
        """
        out = dict(self._shared_detectors())
        for name, value in self._own_detectors().items():
            if value is None:
                continue
            base = out.get(name)
            out[name] = (merge(base, value) if isinstance(value, dict) and isinstance(base, dict)
                         else value)
        return out

    @property
    def detector_overrides(self) -> dict[str, dict[str, Any]]:
        """Thresholds, per detector. `false` is not a threshold — see below.

        An entry with nothing under it tunes nothing: `calibrate` prints the
        name with only comments beneath for a threshold it could not derive,
        and pasted as it was, it made `status` and `analyze` say the config
        tuned a detector that ran on its defaults.
        """
        return {k: v for k, v in self._detectors().items() if v}

    @property
    def scenario_overrides(self) -> dict[str, dict[str, Any]]:
        """The thresholds the selected scenario sets itself, per detector:
        what makes a detector's `params_source` say `scenario`."""
        return {k: v for k, v in self._own_detectors().items() if isinstance(v, dict) and v}

    @property
    def shared_overrides(self) -> dict[str, dict[str, Any]]:
        """The thresholds of the top-level `detectors:`, per detector."""
        return {k: v for k, v in self._shared_detectors().items() if isinstance(v, dict) and v}

    @property
    def overrides_by_scenario(self) -> dict[str, dict[str, dict[str, Any]]]:
        """Each scenario's own thresholds, by name, for the ones that set
        any, whichever is selected; empty for a config with one `scenario:`."""
        out = {}
        for name, block in (self._many() or {}).items():
            own = _detectors_section(block.get("detectors"), f"scenarios.{name}.detectors")
            mine = {k: v for k, v in own.items() if isinstance(v, dict) and v}
            if mine:
                out[name] = mine
        return out

    @property
    def scenario_disabled(self) -> set[str]:
        """The detectors the selected scenario turns off itself."""
        return {k for k, v in self._own_detectors().items() if v is False}

    def unknown_detectors(self, known: set[str]) -> None:
        """Refuse a name under `detectors:` that is no detector.

        `frame_jnk: false` left `frame_jank` running, and the thresholds under
        a misspelled name were dropped, both without a word — while `--set`
        refuses the same typo, because a silently ignored one is worse than
        none. Every scenario's own section is read too, the ones not being
        measured included: a typo there would wait for the day that scenario
        is measured.
        """
        sections = [("detectors", self._shared_detectors())]
        sections += [(f"scenarios.{name}.detectors",
                      _detectors_section(block.get("detectors"), f"scenarios.{name}.detectors"))
                     for name, block in (self._many() or {}).items()]
        for where, section in sections:
            unknown = sorted(str(k) for k in section if k not in known)
            if unknown:
                names = ", ".join(f"'{u}'" for u in unknown)
                raise ConfigError(
                    f"{where}: no detector {names}. Known: {', '.join(sorted(known))}")

    @property
    def disabled_detectors(self) -> set[str]:
        """The detectors this config turned off, and only those.

        `detectors:` says what the thresholds are. It used to say *which
        detectors run* as well, and the two are not the same sentence: writing
        down a calibrated number for six detectors switched off the other
        four, which nobody had decided.

        That is how it went wrong on a real project. `calibrate` prints a
        ready section, a human pastes it and tidies the entries that came back
        with nothing but comments — and four detectors left the config that
        way. Three runs in a row then measured six of ten. The report said so
        at the top of every one of them, and being told is not the same as
        having chosen.

        So turning one off is now a thing you write:

            detectors:
              main_thread_block:
                min_slice_ms: 83.3
              frame_jank: false       # this device has no frame timeline

        A section that names some detectors and not others means what it
        looks like it means: those have tuned thresholds, the rest run on the
        numbers they shipped with.
        """
        return {k for k, v in self._detectors().items() if v is False}

    @property
    def runner(self) -> dict[str, Any]:
        """The runner section, with the selected scenario's runner keys laid
        over it. Absence is fine: the defaults are enough."""
        node = self.get("runner") or {}
        if not isinstance(node, dict):
            # `runner: gradle` is the likely shape of it: the mode written
            # where the section goes.
            raise ConfigError(
                f"the runner section must be a mapping, got {node!r}. The mode "
                f"is one key under it: `runner:`, then `mode: "
                f"{node if node in ('launch', 'command', 'gradle') else 'launch'}`"
                f" on the next line, indented.")
        where, block = self._scenario()
        own = block.get("runner") if where != "scenario" else None
        return merge(node, own) if own else node

    @property
    def report_dir(self) -> str:
        """Where `analyze` writes the report by default, from the config's
        directory, and where `report`, `compare` and `status` look for it.

        `.echolot/out`, as it has always been. A config that names its
        scenarios under `scenarios:` keeps a directory per scenario under it,
        `.echolot/out/feed_scroll`, so that measuring one does not overwrite
        the other's latest report. `--whole-trace` measures no scenario of the
        config, and has `.echolot/out/whole-trace` in any config, for the
        same reason.
        """
        if self.get("scenarios") is None and not self.whole_trace:
            return ".echolot/out"
        return f".echolot/out/{self.scenario_name}"

    @property
    def scenario_name(self) -> str:
        """What the scenario is called, and what its traces are named after."""
        where, block = self._scenario()
        if where != "scenario":
            return where.split(".", 1)[1]
        return str(block.get("name") or "run")

    def context_params(self, upid: int) -> dict[str, Any]:
        """upid is resolved against the trace in analyze.py — see _resolve_process."""
        return {
            "upid": upid,
            "scenario_start": self.scenario_start,
            "scenario_end": self.scenario_end,
        }
