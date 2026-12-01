"""Measure the build on the phone instead: a config whose macrobenchmark
cannot run on this computer, rewritten at a press of `echolot ui` to the
config Set it up writes for echolot's own launches.

A macrobenchmark builds the app, signs it and installs it before it measures
anything, and all of that happens on this computer: the JDK its build wants,
the key that signs it, the phone's taking of the APK. Where a check of it
ended before the round wrote a single trace, the start page offers the way
Set it up offers beside the benchmark (`project_setup.drafts`): echolot opens
the build that is installed on the phone, force-stopping it between
launches, and builds nothing (#1173).

What a press changes, after a screen that shows it line for line:

- the sections that say what to measure and how, `scenario:` or
  `scenarios:`, and `runner:`, give way to the ones Set it up writes for
  echolot's own launches (`project_setup.draft` with `own`): one scenario,
  the launch, and `runner.mode: launch`;
- the time limit of the scenario the check was about comes along, in the
  line the page writes for it (`project_setup.limit_line`), so the page goes
  on changing it;
- every other section stays as it is, byte for byte, comments included:
  `project:`, `instrumentation:`, thresholds somebody set.

The file as it was is kept first in echolot's working folder, which git does
not see (`BACKUP`): the benchmark's scenarios, and arguments added to its
runner by hand, are there to put back once its build can be made here.

Which file the page changes follows the time limit's rules
(`echolot/time_limit.py`): `echolot.yml` in the project's folder, no link,
UTF-8, loading as every command loads it; no `local.yml` that says what to
measure or how, which would win over the new lines; each section a key at
the start of a line. The press carries the fingerprint of the file as the
screen showed it, and a file that changed since is left as it is. The new
text is read back before it is put in place: it must say what the old one
did, with those sections in place of the old ones, and load as a config of
echolot's own launches.
"""

from __future__ import annotations

import contextlib
import os
import re
import tempfile
from pathlib import Path
from typing import Any

import yaml
from yaml.nodes import MappingNode, ScalarNode

from . import check, job, project_setup
from . import scan as scan_mod
from .config import LAUNCH as LAUNCH_WINDOW
from .config import PACKAGE, Config, ConfigError
from .files import text_sha256 as _digest
from .runner import MODE

CONFIG = project_setup.CONFIG
LOCAL = "local.yml"
# Where the file as it was is kept, from the project's folder.
BACKUP = Path(".echolot") / "echolot.macrobenchmark.yml"
# The sections that say what to measure and how: a press puts the draft's
# in place of the file's.
SECTIONS = ("scenario", "scenarios", "runner")
_HASH = re.compile(r"[0-9a-f]{64}")
Refusal = check.Refusal

# Why the page leaves the file alone, a sentence for each reason.
WHY = {
    "none": "This project has no `echolot.yml`, so there is nothing to change.",
    "other": "This page reads `{config}`, and it changes no file but `echolot.yml`.",
    "link": "`echolot.yml` is a link to another file, or has another name as well, and the page changes no file "
            "through a link.",
    "unreadable": "`echolot.yml` does not read as text, so the page changes nothing in it.",
    "broken": "`echolot.yml` does not load, so the page changes nothing in it: the start page says which line to fix.",
    "launch": "`echolot.yml` already has echolot open the app on the phone itself: its runner is not the "
              "macrobenchmark's.",
    "local": "`local.yml`, beside `echolot.yml`, says what to measure or how, and it wins over `echolot.yml`, so the "
             "page changes neither.",
    "shape": "`echolot.yml` is not written as sections that each start a line, or the new lines would not read "
             "back as asked, so the page leaves the file to you.",
    "app": "`echolot.yml` measures `{package}`, and none of the builds of the app `echolot scan` reads here installs "
           "under that name, so the page does not know which screen opens it.",
}


# ---------------------------------------------------------------------------
# the file, as sections


def _sections(text: str) -> list[tuple[str, int, int]] | None:
    """The file as its sections, `(key, start, end)` in the text, in its
    order and covering all of it: each from the comments and blank lines
    right above its key to where the next begins. The lines before the first
    key go with it. None where the file is no mapping of keys that each start
    a line, as a press reads them."""
    try:
        root = yaml.compose(text, Loader=yaml.SafeLoader)
    except yaml.YAMLError:
        return None
    if not isinstance(root, MappingNode) or root.flow_style or not root.value:
        return None
    lines = text.splitlines(keepends=True)
    offsets = [0]
    for line in lines:
        offsets.append(offsets[-1] + len(line))
    starts, keys = [], []
    for key, _ in root.value:
        if not isinstance(key, ScalarNode) or key.style is not None or key.start_mark.column != 0:
            return None
        at = key.start_mark.line
        # The comments and blank lines right above a key are about it.
        while at > 0 and (not lines[at - 1].strip() or lines[at - 1].startswith("#")):
            at -= 1
        keys.append(key.value)
        starts.append(offsets[at])
    starts[0] = 0
    if len(set(keys)) != len(keys) or any(b <= a for a, b in zip(starts, starts[1:], strict=False)):
        return None
    ends = [*starts[1:], len(text)]
    return list(zip(keys, starts, ends, strict=True))


def _wanted(old: dict[str, Any], new: dict[str, Any]) -> dict[str, Any]:
    """What a file should read as with the sections of `new` in place of
    those of `old`, and the rest of `old` as it was."""
    out = {k: v for k, v in old.items() if k not in SECTIONS}
    out.update({k: v for k, v in new.items() if k in SECTIONS})
    return out


def rewritten(text: str, drafted: str) -> str | None:
    """`text` with its `scenario:`, `scenarios:` and `runner:` given way to
    the ones in `drafted`, a config as Set it up writes it, where the first
    of the old ones was; every other section as it is. None where either
    does not read as sections, or the result would not say what it should."""
    old, new = _sections(text), _sections(drafted)
    if old is None or new is None or not any(key in SECTIONS for key, _, _ in old):
        return None
    piece = "".join(drafted[a:b] for key, a, b in new if key in SECTIONS)
    out, placed, fresh = "", False, False
    for key, a, b in old:
        if key in SECTIONS:
            if not placed:
                if out and not out.endswith("\n"):
                    out += "\n"
                out += piece if out else piece.lstrip("\n")
                placed = fresh = True
            continue
        kept = text[a:b]
        # The new lines end with their own; a blank line parts them from the
        # section after them, as the draft parts its sections.
        out += ("\n" if fresh and not kept.startswith("\n") else "") + kept
        fresh = False
    try:
        before, after, made = yaml.safe_load(text), yaml.safe_load(out), yaml.safe_load(drafted)
    except yaml.YAMLError:
        return None
    if not all(isinstance(x, dict) for x in (before, after, made)) or after != _wanted(before, made):
        return None
    return out


# ---------------------------------------------------------------------------
# what a press would change


def _no(reason: str, **say: str) -> dict[str, Any]:
    return {"can": False, "reason": reason, "why": WHY[reason].format(**say)}


def _local_says(project: Path) -> bool:
    """Whether `local.yml` beside the config says what to measure or how:
    scenarios, or a runner mode, of its own."""
    path = project / LOCAL
    if not path.exists():
        return False
    try:
        raw = yaml.safe_load(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, yaml.YAMLError):
        return True
    if not isinstance(raw, dict):
        return False
    runner = raw.get("runner")
    return (raw.get("scenario") is not None or raw.get("scenarios") is not None
            or (isinstance(runner, dict) and "mode" in runner))


def _about(project: Path, cfg: Config) -> str:
    """The scenario the last check was about, where the config names it,
    else the one the config takes when none is named: whose time limit comes
    along."""
    run = job.read(project, check.JOB) or {}
    what = run.get("what") if isinstance(run.get("what"), dict) else {}
    named = what.get("scenario")
    return named if isinstance(named, str) and named in cfg.scenarios else cfg.scenarios[0]


def reading(project: Path, config: str, facts: scan_mod.Facts | None) -> dict[str, Any]:
    """`echolot.yml` as a press would find it: whether it may be switched to
    echolot's own launches (`can`), and then the text as it is and as a press
    leaves it, what goes and what stays, the time limit that comes along and
    the file's fingerprint; else the reason it may not, in a sentence."""
    path = project / CONFIG
    if not project_setup._only_config(config, project):
        return _no("other", config=Path(config).name)
    if path.is_symlink():
        return _no("link")
    if not path.is_file():
        return _no("none")
    with contextlib.suppress(OSError):
        if path.stat().st_nlink > 1:
            return _no("link")
    try:
        text = path.read_bytes().decode("utf-8")
    except (OSError, UnicodeDecodeError):
        return _no("unreadable")
    try:
        cfg = Config.load(path)
        modes = {name: str(MODE.read(dict(Config.load(path, scenario=name).runner))) for name in cfg.scenarios}
        about = _about(project, cfg)
        package = str(cfg.value(PACKAGE) or "")
        ms = Config.load(path, scenario=about).scenario_budget_ms
        # A whole number, as the page writes and rewrites the limit's line.
        ms = int(ms) if isinstance(ms, float) and ms.is_integer() else ms
    except ConfigError:
        return _no("broken")
    if "gradle" not in modes.values():
        return _no("launch")
    if _local_says(project):
        return _no("local")
    drafted = project_setup.draft(facts, own=True)
    if not drafted["can"]:
        return {"can": False, "reason": "draft", "why": drafted["plain"], "says": drafted.get("says") or []}
    # The runner starts the launcher by its class, which every build of one
    # app shares: the config has to measure one of those builds.
    if package and facts is not None and package not in {v.get("application_id") for v in facts.variants}:
        return _no("app", package=package)
    made = project_setup.config_text(drafted, ms)
    new = rewritten(text, made)
    if new is None:
        return _no("shape")
    old = _sections(text) or []
    return {"can": True, "text": text, "new": new, "seen": _digest(text), "budget_ms": ms, "about": about,
            "package": package or drafted["package"], "scenarios": list(cfg.scenarios),
            "gone": "".join(text[a:b] for key, a, b in old if key in SECTIONS).strip("\n") + "\n",
            "comes": "".join(made[a:b] for key, a, b in _sections(made) or [] if key in SECTIONS).strip("\n") + "\n",
            "stays": [key for key, _, _ in old if key not in SECTIONS]}


def _busy(project: Path, st: dict[str, Any]) -> str | None:
    """What keeps a press from changing how the app is measured now: a check
    or a recording under way, or an investigation whose rounds are recorded
    as the file says."""
    run = job.read(project, check.JOB)
    if run is not None and run["status"] == job.RUNNING:
        return "Not now: a check is running. The start page shows how far it is."
    if (st.get("collect") or {}).get("status") == "running":
        return "Not now: a recording is running. Wait for it to end."
    hunt = st.get("hunt") or {}
    if hunt and (hunt.get("status") or "open") == "open":
        return ("Not now: an investigation is open, and its rounds are recorded the way `echolot.yml` says. Its "
                "answer comes first.")
    return None


def view(project: Path, config: str, st: dict[str, Any], facts: scan_mod.Facts | None) -> dict[str, Any]:
    """What the screen before a press shows: the reading, and why a press
    would start nothing now (`busy`)."""
    found = reading(project, config, facts)
    found["busy"] = _busy(project, st) if found["can"] else None
    found["backup"] = BACKUP.as_posix()
    return found


def offered(project: Path, config: str, facts: scan_mod.Facts | None) -> bool:
    """Whether the start page offers the switch beside a macrobenchmark's
    check that ended before it wrote a trace: where a press could make it."""
    return reading(project, config, facts)["can"]


# ---------------------------------------------------------------------------
# a press


def asked(form: dict[str, str]) -> dict[str, Any]:
    """What a press asks for: the fingerprint of the file as the screen
    showed it. It is compared, never opened or written."""
    seen = form.get("seen") or ""
    if not _HASH.fullmatch(seen):
        raise Refusal("This press cannot be read", "The page did not say which `echolot.yml` it showed. Go back, "
                      "load the start page again and press there. Nothing was changed.", 400)
    return {"seen": seen}


def write(project: Path, config: str, st: dict[str, Any], facts: scan_mod.Facts | None,
          press: dict[str, Any]) -> bool:
    """Switch the config to echolot's own launches as the screen showed it,
    or raise `Refusal` with the reason and that nothing was changed. True
    when the file was rewritten, False when it already was by this very
    press: the same press, sent twice."""
    found = reading(project, config, facts)
    if not found["can"]:
        backup = project / BACKUP
        with contextlib.suppress(OSError, UnicodeDecodeError):
            if found["reason"] == "launch" and _digest(backup.read_bytes().decode("utf-8")) == press["seen"]:
                return False
        raise Refusal("echolot.yml was not changed", f"{found['why']} Nothing was changed.")
    busy = _busy(project, st)
    if busy:
        raise Refusal("echolot.yml was not changed", f"{busy} Nothing was changed.")
    if found["seen"] != press["seen"]:
        raise Refusal("echolot.yml was not changed", "`echolot.yml` changed after the page showed it, and it may hold "
                      "what somebody wrote meanwhile. Nothing was changed. Go back and load the page again: it reads "
                      "the file as it is now.")
    _replace(project, found["text"], found["new"])
    return True


def _write_new(path: Path, text: str, mode_of: Path | None = None) -> Path:
    """`text` in a new file beside `path`, on disk, with `mode_of`'s mode."""
    fd, name = tempfile.mkstemp(prefix=f".{path.name}.", suffix=".tmp", dir=path.parent)
    with os.fdopen(fd, "wb") as out:
        out.write(text.encode("utf-8"))
        out.flush()
        os.fsync(out.fileno())
    if mode_of is not None:
        with contextlib.suppress(OSError):
            os.chmod(name, mode_of.stat().st_mode & 0o7777)
    return Path(name)


def _replace(project: Path, old: str, new: str) -> None:
    """Keep the file as it is (`BACKUP`), then put `new` in its place in one
    step: written beside it, loaded as every command loads a config, and
    moved over it only while the file still holds `old`."""
    path, backup = project / CONFIG, project / BACKUP
    tmp: Path | None = None
    try:
        tmp = _write_new(path, new, mode_of=path)
        try:
            cfg = Config.load(tmp)
            launch = str(MODE.read(dict(cfg.runner))) == "launch" and cfg.scenario_window == LAUNCH_WINDOW
        except ConfigError as e:
            raise Refusal("echolot.yml was not changed", f"With the new lines the config would not load: {e}. Nothing "
                          "was changed.", 500) from None
        if not launch:
            raise Refusal("echolot.yml was not changed", "With the new lines the config would not measure the launch "
                          "with echolot's own runner. Nothing was changed.", 500)
        if path.read_bytes() != old.encode("utf-8"):
            raise Refusal("echolot.yml was not changed", "`echolot.yml` changed in the instant of the press. Nothing "
                          "was changed. Go back and load the page again.")
        backup.parent.mkdir(parents=True, exist_ok=True)
        os.replace(_write_new(backup, old), backup)
        os.replace(tmp, path)
    except OSError as e:
        raise Refusal("echolot.yml could not be written", f"{e.strerror or e}. Nothing was changed.", 500) from None
    finally:
        if tmp is not None:
            with contextlib.suppress(OSError):
                tmp.unlink()

