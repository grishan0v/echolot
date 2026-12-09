"""Set a project up from `echolot ui`: the first `echolot.yml`, and what
`echolot init` installs, at one press of **Set it up**.

A person who has never opened a terminal for echolot gets from the start page
to a first press of **Check the app** here. Nothing is decided in this module
that a command does not decide already:

    what the config holds     scan.skeleton, the draft `echolot scan` prints
    whether it can be drafted the draft itself, read back: its window is the
                              launch, its package was read, no value is a `?`
    echolot's own files       `echolot init`, run as the command it is
    where the project stands  state.next_kind, which the start page reads too

What a press writes:

- `echolot.yml`, the text `scan` drafts with one line more when a time limit
  was given (`scenario.budget_ms`). Created, never replaced: a file that is
  there, or that appears between the page and the press, stops the press.
- `.echolot/out/app-icon.png` or `app-icon.svg`, the app's icon as its
  sources have it (`echolot/app_icon.py`), where one is drawn there.
- what `echolot init` writes, where the project has never seen echolot. It
  runs as a job (`echolot/job.py`), a process beside the server, because its
  self-check takes about a minute and pages go on being drawn meanwhile. The
  page lists those files before the press (`init_writes`); a test holds the
  list to what `init` then does.

Two things are settled here and said on the page.

What a person confirms. The page shows the app's name as it installs and the
build that will be measured, read by `scan`, and asks whether that is their
app. That is what a newcomer can recognise. The press is the answer, and no
value in the file is marked `confirmed_by_user`: the draft keeps `scan`'s own
marks (`_source: derived`, with the evidence), because the person saw two
names and judged neither the process pattern nor the runner's numbers. An
agent that later finds one of those wrong may still put it right.

The time limit is written when the file is created, as one line with a comment
of the page's own (`LIMIT_SET`, or `LIMIT_OFF` where none was given). A config
is a file a person edits and may hold comments, and echolot has no writer that
keeps them; a second place for the limit would be a second source of truth
that neither `analyze` in a terminal nor CI reads. So afterwards the page
changes that one line and nothing else, while it still reads as the page
wrote it (`echolot/time_limit.py`), and shows the line to edit where it does
not.
"""

from __future__ import annotations

import contextlib
import copy
import dataclasses
import re
import sys
import time
from pathlib import Path
from typing import Any, Callable

import yaml

from . import app_icon, check, codex, hosts, ignore, job, layer, plain, ready, recorder, runner, state, when
from . import installed as installed_mod
from . import scan as scan_mod
from .config import LAUNCH as LAUNCH_WINDOW
from .config import Config, ConfigError
from .config import PACKAGE
from .runner import MODE
from .words import Said, joined

JOB = "setup"
STEP = "init"
CONFIG = "echolot.yml"

# The answers the page offers to "What do you want to check?", by the names
# its form sends: how the app opens, opened by echolot itself on the build
# that is on the phone, and, where the project has a macrobenchmark that
# measures the launch, opened by that benchmark on a build it makes. Anything
# else is the agent's setup.
LAUNCH = "launch"
BENCHMARK = "benchmark"

# A time limit, in seconds, as the field takes it. A launch that takes longer
# than a minute is past any limit worth setting, and the draft records 20 s.
LIMIT_MIN_S, LIMIT_MAX_S = 0.1, 60.0
_LIMIT = re.compile(r"[0-9]{1,2}(?:[.,][0-9]{1,3})?")

# A line of `scan` about one benchmark class: its name, the file, what it measures.
_CLASS_LINE = re.compile(r"`[\w.]+` \(")

HEADER = ("# Written by `echolot ui` from what `echolot scan` read in this repository.\n"
          "# Every value says where it came from (`_source`, `_evidence`). The file is yours to edit.\n\n")

# The line of the time limit, under the scenario's window: the number with a
# comment of the page's own, or, with no limit, the same key commented out.
# `echolot/time_limit.py` rewrites this one line later as it is written here,
# seconds and all, and any other `budget_ms` line by its number alone: other
# words here would leave the lines the page wrote before them with comments
# that a press no longer brings up to date.
LIMIT_SET = "  budget_ms: {ms}  # the time limit, {words}: change the number to change it"
LIMIT_OFF = ("  # budget_ms: {ms}  # a time limit in milliseconds: take the first `#` off, and the report holds "
             "the launch against it")
LIMIT_SHOWN = 2000

Refusal = check.Refusal


# ---------------------------------------------------------------------------
# the draft: what `scan` proposes, and whether the page can write it as it is


def _fresh(facts: scan_mod.Facts) -> scan_mod.Facts:
    """The same facts with notes of their own: `skeleton` adds a note to the
    ones it is given, and a page asks for the draft more than once."""
    return dataclasses.replace(facts, notes=list(facts.notes))


def _unfilled(node: Any, where: str = "") -> list[str]:
    """Every value of a draft that is a question mark: one `scan` left for
    whoever reads a probe."""
    if isinstance(node, dict):
        return [found for key, value in node.items() if not str(key).startswith("_")
                for found in _unfilled(value, f"{where}.{key}" if where else str(key))]
    if isinstance(node, list):
        return [found for value in node for found in _unfilled(value, where)]
    return [where] if node == "?" else []


def _said(facts: scan_mod.Facts, *about: str) -> list[tuple[str, str]]:
    """What `echolot scan` prints of these facts, for the lines named
    (`ready.scan_says`): the page's own sentence stands over them."""
    says = ready.scan_says(_fresh(facts))
    return [("echolot scan", line) for key in about for line in says.get(key, [])]


def draft(facts: scan_mod.Facts | None, own: bool = False) -> dict[str, Any]:
    """The config `scan` drafts for this repository, and whether a press may
    write it: `text` and `raw` when it may, else `plain`, a sentence of the
    page's, over `says`, the words of `scan` it stands on. With `own`, the
    draft of echolot's own launch runner where the project has a
    macrobenchmark too (`scan.skeleton`'s `own_runner`)."""
    if facts is None:
        return {"can": False, "plain": Said("project_setup.cannot.unread", "echolot could not read this folder, so "
                                            "it cannot tell which app is here."),
                "says": []}
    if not facts.app and facts.looked:
        looked = ready.looked_words(facts.looked)
        # The root of a project whose modules were read is no folder without
        # an app (#1101): it says where echolot looked, and the agent's way
        # stays open.
        return {"can": False, "says": [("echolot scan", note) for note in facts.notes[:1]],
                "plain": Said("project_setup.cannot.looked", f"echolot read the modules in {looked} and cannot "
                              "tell which one is the app: no manifest of theirs declares a screen that the launcher "
                              "opens.", looked=looked)}
    if not facts.app:
        return {"can": False, "no_app": True, "says": [("echolot scan", note) for note in facts.notes[:1]],
                "plain": Said("project_setup.cannot.no_app", "echolot found no Android app in this folder: no module "
                              "here has a screen that the launcher opens. Start `echolot ui` in the folder of the "
                              "app's project.")}
    lines = scan_mod.skeleton(_fresh(facts), own_runner=own)
    text = "\n".join(lines) + "\n"
    raw = _reads(text)
    if raw is None:
        # A name in the build files that is no plain word can leave a draft
        # that is no config. Nothing is written from it.
        return {"can": False, "says": _said(facts, "app"),
                "plain": Said("project_setup.cannot.draft", "The config `echolot scan` drafts for this project does "
                              "not read as one, so the page does not write it.")}
    project, scenario = raw["project"], first_scenario(raw)[1]
    if project.get("_source") != "derived":
        return {"can": False, "says": _said(facts, "app") + [("echolot scan", str(project.get("_evidence") or ""))],
                "plain": Said("project_setup.cannot.package", "echolot found the app and could not read its name "
                              "from the build files, the name it installs under on a phone. Without it a recording "
                              "cannot be told from any other app's.")}
    window = scenario.get("window")
    if (window.get("name") if isinstance(window, dict) else window) != LAUNCH_WINDOW:
        # A macrobenchmark that measures something of its own leaves its
        # window to be picked from a trial recording. How the app opens is
        # still there to set up: the draft `scan` writes for the same app
        # with no benchmark, the first-run flow of every other project (#817).
        # The benchmark stays the agent's, and the page says so.
        launch = draft(facts, own=True) if facts.benchmarks and not own else {"can": False}
        if launch["can"]:
            bench = facts.benchmarks[0]
            names = [c["name"].rsplit(".", 1)[-1] for c in bench.get("classes") or []]
            classes = f" ({', '.join(f'`{n}`' for n in names[:4])})" if names else ""
            launch["benchmark"] = Said(
                "project_setup.own_benchmark", f"This project's macrobenchmark in `{bench['module']}`{classes} "
                "measures something of its own, and where that begins and ends has to be picked from a trial "
                "recording. Set up here, echolot opens the app itself and measures how it opens. An agent can set "
                "the benchmark up afterwards: the way is under the button.", module=bench["module"], classes=classes)
            return launch
        # Of what `scan` says of the benchmarks, the module and what each
        # class measures: the lines that say why. The rest is for an agent.
        said = _said(facts, "benchmarks")
        return {"can": False, "says": said[:1] + [line for line in said[1:] if _CLASS_LINE.match(line[1])],
                "plain": Said("project_setup.cannot.benchmark", "This project has a macrobenchmark that measures "
                              "something of its own, and where that begins and ends has to be picked from a trial "
                              "recording.")}
    left = _unfilled(raw)
    if left:
        keys = ", ".join(f"`{key}`" for key in left)
        return {"can": False, "says": _said(facts, "benchmarks", "notes"),
                "plain": Said("project_setup.cannot.unfilled", "The draft has a value echolot could not fill in from "
                              f"the repository: {keys}.", keys=keys)}
    chosen = scan_mod.preferred(facts.variants)
    mode = str((raw.get("runner") or {}).get("mode") or "launch")
    # Which of several was taken: the app, with the others' packages where
    # they merge a library's launcher (#1100), and in gradle mode the
    # benchmark module, one for each app in a repository of several (#1104).
    # Which modules `instrumentation.allowed` leaves out, and why.
    several = [("echolot scan", note) for note in facts.notes
               if note.startswith(("several modules declare a launcher", "several application modules",
                                   "instrumentation.allowed"))
               or (mode == "gradle" and note.startswith("several modules have a macrobenchmark"))]
    return {"can": True, "text": text, "raw": raw, "package": str(project["package"]),
            "variant": (chosen or {}).get("name"), "script": facts.app.get("build_script"),
            "mode": mode, "noted": several}


def _reads(text: str) -> dict[str, Any] | None:
    """A draft as the loader reads it, or None for one that is no config:
    not YAML, not the sections a config has, or refused by `Config` where
    `collect` and `analyze` would first ask it something."""
    try:
        raw = yaml.safe_load(text)
    except yaml.YAMLError:
        return None
    if not isinstance(raw, dict) or not all(isinstance(raw.get(key), dict) for key in ("project", "runner")):
        return None
    many = raw.get("scenarios")
    if not isinstance(raw.get("scenario"), dict) and not (
            isinstance(many, dict) and many and all(isinstance(s, dict) for s in many.values())):
        return None
    cfg = Config(raw)
    try:
        cfg._detectors()
        cfg.select(None)
        if not isinstance(raw["project"].get("package"), str) or not cfg.process:
            return None
        for asked in ("scenario_window", "scenario_budget_ms", "runner", "scenario_name"):
            getattr(cfg, asked)
    except ConfigError:
        return None
    return raw


def limit_line(limit_ms: int | None) -> str:
    """The line of the time limit as the page writes it, without its end."""
    if limit_ms:
        return LIMIT_SET.format(ms=limit_ms, words=plain.hum_limit(limit_ms))
    return LIMIT_OFF.format(ms=LIMIT_SHOWN)


def limit_ms(text: str) -> int | None:
    """A time limit as the field takes it, in whole milliseconds: seconds from
    `LIMIT_MIN_S` to `LIMIT_MAX_S`, a point or a comma for the decimal, None
    for an empty field. `ValueError` for anything else."""
    text = (text or "").strip()
    if not text:
        return None
    seconds = float(text.replace(",", ".")) if _LIMIT.fullmatch(text) else None
    if seconds is None or not LIMIT_MIN_S <= seconds <= LIMIT_MAX_S:
        raise ValueError(text)
    return int(round(seconds * 1000))


def first_scenario(raw: dict[str, Any]) -> tuple[list[str], dict[str, Any]]:
    """The scenario a draft is run for first, and the keys that lead to it:
    `scenario`, or the first of `scenarios`, the one `collect` and `analyze`
    take when none is named. A draft of several, one for each test of a
    benchmark that starts the app in different ways, was no config to the
    page, and its press was not offered (#1045)."""
    if isinstance(raw.get("scenario"), dict):
        return ["scenario"], raw["scenario"]
    name, body = next(iter(raw["scenarios"].items()))
    return ["scenarios", str(name)], body


def config_text(drafted: dict[str, Any], limit_ms: int | None = None) -> str:
    """The file a press writes: the draft, and under the first scenario's
    window the time limit, as a line that says what it is. With no limit the
    line is there as a comment, for whoever sets one later."""
    keys, _ = first_scenario(drafted["raw"])
    pad = "  " * (len(keys) - 1)
    line = pad + limit_line(limit_ms)
    out, inside = [], False
    for text in drafted["text"].splitlines():
        out.append(text)
        if text.startswith(keys[0] + ":"):
            inside = True
        elif inside and text.startswith(pad + "  window:"):
            out.append(line)
            inside = False
    written = HEADER + "\n".join(out) + "\n"
    # The file is the draft and that line, and nothing else: read back, it
    # says what the draft said.
    raw = yaml.safe_load(written)
    wanted = copy.deepcopy(drafted["raw"])
    if limit_ms:
        first_scenario(wanted)[1]["budget_ms"] = limit_ms
    if raw != wanted:
        raise ValueError("the config to write does not read back as the draft")
    return written


# ---------------------------------------------------------------------------
# what `echolot init` writes into a project that has never seen echolot


def untouched(project: Path, st: dict[str, Any]) -> bool:
    """Whether echolot has never been set up here: no layer, no saved choice
    of agents, none of its lines in a file for another agent. Only then does
    a press run `echolot init`: what it writes is then new files, which a
    page can list before it writes them. Anywhere else `init` brings files
    up to date, and says itself which."""
    if st.get("layer_verdict") != "absent" or hosts.load_choice(project) is not None or hosts.load_private(project):
        return False
    if (project / codex.RULE_PATH).exists():
        return False
    for host in hosts.HOSTS:
        if host.key == "claude" or not host.path or not host.pointer:
            continue
        with contextlib.suppress(OSError):
            if hosts.MARKER in (project / host.path).read_bytes().decode("utf-8", "replace"):
                return False
    return True


def init_writes(project: Path) -> list[dict[str, Any]]:
    """Every file `echolot init` writes into a project it has never seen, in
    groups a person can read: `{"title", "files": [(path, note)]}`. Asked of
    the pieces `init` itself is made of (the agents it finds, the template,
    the lines for `.gitignore`), and read-only."""
    chosen = hosts.starting_set(project)
    groups: list[dict[str, Any]] = []
    root = project / ".claude"
    agent: list[tuple[str, str]] = []
    if any(h.key == "claude" for h in chosen):
        for src in layer.template_files():
            rel = src.relative_to(layer.CLAUDE_DIR).as_posix()
            dst = root / rel
            if not dst.exists():
                agent.append((f".claude/{rel}", ""))
            elif rel in layer.MERGED and layer.merge(src, dst)[0] not in ("current", "unreadable"):
                # The project's own file: echolot adds its permission and its
                # hooks (#1064) and keeps the rest.
                agent.append((f".claude/{rel}",
                              Said("project_setup.writes.merged", "yours already: a permission and two hooks are "
                                   "added to it")))
        agent.append((f".claude/{layer.LAYER_MANIFEST}", ""))
    for host in chosen:
        if host.key == "claude" or not host.path:
            continue
        if not host.pointer:
            agent.append((codex.RULE_SHOWN, ""))
        elif not (project / host.path).exists():
            agent.append((host.path, ""))
    if agent:
        groups.append({"title": Said("project_setup.writes.agent", "For an agent that works with echolot: what it "
                                     "reads to know the tool. You need none of them to check the app from this "
                                     "page."), "files": agent})
    path = project / ".gitignore"
    try:
        text = path.read_text(encoding="utf-8") if path.exists() else ""
    except (OSError, UnicodeDecodeError):
        text = None
    wanted = ignore.missing(text) if text is not None else []
    if wanted and (project / ".git").exists():
        # Appended to the project's own file, or the file made where there is none:
        # `ignore.ensure` adds its comment above the rules, after a blank line.
        note = "" if not path.exists() else (
            Said("project_setup.writes.ignore_rules", "yours already: a comment and two rules are added to it")
            if len(wanted) > 1 else
            Said("project_setup.writes.ignore_rule", "yours already: a comment and one rule are added to it"))
        groups.append({"title": Said("project_setup.writes.git", "So that recordings never reach git."),
                       "files": [(".gitignore", note)]})
    groups.append({"title": Said("project_setup.writes.notes", "echolot's own notes, in its working folder: which "
                                 "agents it found here, and a log of what it ran."),
                   "files": [(hosts.CHOICE_FILE.as_posix(), ""),
                             (job.state_path(Path(), JOB).as_posix(), ""),
                             (job.log_path(Path(), JOB, STEP).as_posix(), ""),
                             (recorder.LOG_FILE.as_posix(), "")]})
    return groups


# ---------------------------------------------------------------------------
# what the start page shows


def _only_config(config: str, project: Path) -> bool:
    """Whether the config this server reads is `echolot.yml` in the project's
    folder: the one file a press may create. Another name was asked for with
    `-c`, and the page writes no file under a name somebody typed."""
    with contextlib.suppress(OSError, ValueError):
        return (project / config).resolve() == (project / CONFIG).resolve()
    return False


def _loaded(st: dict[str, Any]) -> Config | None:
    known = st.get("config")
    if not known or known.get("error"):
        return None
    with contextlib.suppress(ConfigError):
        return Config.load(known["path"], scenario=known["scenario"])
    return None


def _other(st: dict[str, Any], step: dict[str, Any]) -> dict[str, Any]:
    """Anything but the launch stays the agent's setup: one sentence, and the
    command that leads there. It is the one `next` names for a project with
    no config, by the door this project chose; where echolot was never set
    up, the way to an agent starts with `echolot init`."""
    if step.get("kind") == "init":
        return {"text": Said("project_setup.other.init", "Something else, one screen or one action? An agent sets "
                             "that up, and that way starts in a terminal, with this command."),
                "command": "echolot init",
                "how": Said("project_setup.other.init_how", "Run it in the project's folder. `echolot` then says how "
                            "to ask the agent.")}
    ask, how = ready._AGENT[state.door(st)]
    return {"text": Said("project_setup.other.agent", "Something else, one screen or one action? An agent sets that "
                         "up: it learns from the code how to get there and where the wait begins and ends."),
            "command": "echolot guide setup" if ask == "echolot guide" else ask, "how": how}


def drafts(facts: scan_mod.Facts | None) -> dict[str, dict[str, Any]]:
    """The drafts a press may write, by the name of the answer that writes
    each, in the order the page offers them. One where the project has no
    macrobenchmark that measures the launch: echolot opens the app itself.
    Two where it has one: that benchmark, and echolot's own launch runner
    beside it, on the build that is on the phone (#1173). Its build had to
    build, sign and install on this computer, and nothing else was offered
    when it did not. The one draft that cannot be written stands alone, with
    its reason."""
    drafted = draft(facts)
    if not drafted["can"] or drafted["mode"] != "gradle":
        return {LAUNCH: drafted}
    own = draft(facts, own=True)
    return {BENCHMARK: drafted, LAUNCH: own} if own["can"] else {BENCHMARK: drafted}


def _unsigned_said(drafted: dict[str, Any], facts: scan_mod.Facts | None) -> str | None:
    """What `scan` says of the build a macrobenchmark's draft measures where
    it may come out unsigned on this computer: a phone installs no APK that
    is not signed. None where it is signed, or where that is not said."""
    if facts is None or not facts.app:
        return None
    chosen = next((v for v in facts.variants if v["name"] == drafted.get("variant")), None)
    return scan_mod.unsigned_said(chosen, facts)


def _answers(found: dict[str, dict[str, Any]], facts: scan_mod.Facts | None) -> list[dict[str, Any]]:
    """The cards of "What do you want to check?", each with what it needs
    and the text a press of it writes, the one the page chooses first
    marked `checked`: the benchmark, unless `scan` reads its build as
    unsigned here. Then echolot's own launch runner, and the benchmark's
    card says why."""
    if BENCHMARK not in found:
        return [{"name": LAUNCH, "title": Said("project_setup.answer.launch", "How the app opens"), "checked": True,
                 "config": config_text(found[LAUNCH]),
                 "text": Said("project_setup.answer.launch_text", "From the tap on its icon until the first screen "
                              "is there. echolot can set this up by itself.")}]
    bench = found[BENCHMARK]
    build = (Said("project_setup.answer.variant", f"the `{bench['variant']}` build", variant=bench["variant"])
             if bench.get("variant") else Said("project_setup.answer.its_build", "the build it measures"))
    unsigned = _unsigned_said(bench, facts) if LAUNCH in found else None
    text = Said("project_setup.answer.benchmark_text", "The macrobenchmark builds the app, puts it on the phone and "
                f"opens it, and echolot reads what it records. It needs {build} to build and sign on this computer, "
                "and a check takes minutes.", build=build)
    out = [{"name": BENCHMARK, "title": Said("project_setup.answer.benchmark", "How the app opens, by the project's "
                                             "macrobenchmark"),
            "checked": unsigned is None, "config": config_text(bench),
            "text": joined([text, unsigned]) if unsigned else text}]
    if LAUNCH in found:
        own = found[LAUNCH]
        out.append({"name": LAUNCH, "title": Said("project_setup.answer.on_phone", "How the app opens, on the build "
                                                  "on your phone"),
                    "checked": unsigned is not None, "config": config_text(own),
                    "text": Said("project_setup.answer.on_phone_text", f"echolot opens `{own['package']}` as it is "
                                 "installed on the phone, from the tap on its icon until the first screen is there. "
                                 "You install the build you want measured: nothing is built.",
                                 package=own["package"])})
    return out


def offer(project: Path, config: str, st: dict[str, Any], facts: scan_mod.Facts | None,
          step: dict[str, Any]) -> dict[str, Any] | None:
    """What the page offers where the project has no config: the question with
    its answers and what a press of each writes, or why it cannot be set up
    from here. None where another step comes first (a newer echolot's files,
    a self-check that did not pass, an `init` that brings older files up to
    date) or where the config is not `echolot.yml`: the page is then as it
    was, and that step is said under "What to do next"."""
    if st.get("config") is not None or not _only_config(config, project) or (project / CONFIG).exists():
        return None
    kind = state.next_kind(st)
    runs_init = kind == "init" and untouched(project, st)
    if kind != "setup" and not runs_init:
        return None
    found = drafts(facts)
    drafted = next(iter(found.values()))
    if not drafted["can"]:
        return {"state": "cannot", "plain": drafted["plain"], "says": drafted["says"],
                "no_app": bool(drafted.get("no_app"))}
    writes = [{"title": Said("project_setup.writes.config", "What to measure, and how. Its text is below."),
               "files": [(CONFIG, "")]}]
    icon = app_icon.read(project, facts).path
    if icon is not None:
        writes.append({"title": Said("project_setup.writes.icon", "The app's icon, read from its sources, for the "
                                     "pages to show beside its name."), "files": [(icon.as_posix(), "")]})
    if runs_init:
        writes += init_writes(project)
    return {
        "state": "offer", "init": runs_init, "package": drafted["package"], "variant": drafted["variant"],
        "script": drafted["script"], "noted": drafted["noted"], "benchmark": drafted.get("benchmark"), "writes": writes,
        "limit": (LIMIT_MIN_S, LIMIT_MAX_S), "other": _other(st, step), "choices": _answers(found, facts),
        "hint": (Said("project_setup.hint.init", "Writes `echolot.yml` and echolot's own files into this project, "
                      "then checks this computer: about a minute. Nothing in your code changes.") if runs_init else
                 Said("project_setup.hint.config", "Writes `echolot.yml` into this project. Nothing in your code "
                      "changes.")),
    }


def by_hand(st: dict[str, Any], facts: scan_mod.Facts | None, step: dict[str, Any]) -> dict[str, Any] | None:
    """A config that is there and names no scenario: a check of it measures
    everything a recording holds. The page writes over no file, so it shows
    the lines that make the launch its scenario, for a person to add."""
    cfg = _loaded(st)
    if cfg is None or cfg.get("scenario") is not None or cfg.get("scenarios") is not None:
        return None
    drafted = draft(facts)
    if not drafted["can"]:
        return {"state": "cannot", "plain": drafted["plain"], "says": drafted["says"], "exists": True}
    # Only the sections the file does not have yet: a key written twice is no YAML.
    wanted = [key for key in ("project", "scenario", "scenarios", "runner") if cfg.get(key) is None]
    blocks, keep = [], False
    for text in config_text(drafted).split(HEADER, 1)[1].splitlines():
        if text and not text.startswith((" ", "#")):
            keep = text.split(":", 1)[0] in wanted
            if keep and blocks:
                blocks.append("")
        if keep and text:
            blocks.append(text)
    return {"state": "by-hand", "lines": "\n".join(blocks) + "\n", "other": _other(st, step),
            "sections": [key for key in wanted if key not in ("scenario", "scenarios")]}


def first_check(project: Path, st: dict[str, Any], lines: list[dict[str, Any]],
                facts: scan_mod.Facts | None = None) -> str | None:
    """What stands between a config and the first press of **Check the app**,
    where the page can tell. In `launch` mode the build that is measured has
    to be on the phone: echolot records the build that is there and installs
    none. The phone is asked whether the app is installed (`pm path`, a read)
    and the page says so. Which of the builds that install under its name it
    is, the phone does not say: where `scan` would guess one of many, the
    APK there is held to the ones this computer built (`_install_task`). A
    build `scan` reads as unsigned installs only signed, so the command that
    installs it signs it with this computer's debug key (`_install_words`).
    In `gradle` mode the macrobenchmark builds and installs it, and a build
    `scan` reads as unsigned does not install (`_unsigned_first`). Said
    until the scenario has been recorded once."""
    cfg = _loaded(st)
    if cfg is None or state.next_kind(st) not in ("hunt", "init-force", "fix-settings"):
        return None
    traces = st.get("traces") or {}
    if st.get("report") or traces.get("count") or st.get("hunt"):
        return None
    collect = st.get("collect") or {}
    try:
        mode = str(cfg.value(MODE))
        if mode == "gradle":
            return None if collect else _unsigned_first(cfg, facts)
        # A recording that ended with none made leaves the build still to
        # put on the phone: a macrobenchmark's that stopped at its build,
        # before the config was switched to echolot's own launches, too.
        if mode != "launch" or collect.get("status") == "running" or collect.get("done"):
            return None
    except ConfigError:
        return None
    package = str(cfg.value(PACKAGE) or "")
    what = f"`{package}`" if package else Said("project_setup.first.the_app", "the app")
    device = runner.named_device(cfg)
    blocked = _app_first(project, cfg, package, facts, lines, what, device)
    if blocked is not None:
        return blocked
    if check._on_phone(lines, package or None):
        serial = next(str(line["serial"]) for line in lines if line.get("serial"))
        how = _install_words(project, cfg, package, facts, once=False, serial=serial, device=device)
        return Said("project_setup.first.on_phone", f"{what} is on the phone, and a check measures the build "
                    "installed there as it is: echolot opens what is installed, and installs nothing. To measure a "
                    f"change to the code, install the new build first. {how}", app=what, how=how)
    how = _install_words(project, cfg, package, facts, device=device)
    # A phone that is not ready is the Readiness card's to say, beside this
    # note on the same page (#1458).
    return Said("project_setup.first.install", f"Before the first check, {what} has to be on the phone as the build "
                f"you want measured: echolot opens what is installed there, and installs nothing. {how}",
                app=what, how=how)


def _app_first(project: Path, cfg: Config, package: str, facts: scan_mod.Facts | None,
               lines: list[dict[str, Any]], what: Any, device: str | None) -> Said | None:
    """What comes first where the App row is red (#1668): no build put on
    the phone can be measured until its step is made, so the note says that
    step, then the install. None where the App row is not red."""
    line = next((line for line in lines if line.get("kind") == "app"), {})
    if line.get("tone") != ready.RED:
        return None
    key = getattr(line.get("text"), "key", None)
    manifest = (getattr(line.get("text"), "args", None) or {}).get("manifest")
    how = _install_words(project, cfg, package, facts, device=device)
    if key in ("ready.app.not_profileable", "ready.app.not_traced") and manifest:
        return Said("project_setup.first.profileable", f"Before the first check, {what} has to be a build a "
                    "recording shows: add `<profileable android:shell=\"true\" />` inside `<application>` in "
                    f"`{manifest}`. Then build it and put it on the phone: echolot opens what is installed there, "
                    f"and installs nothing. {how}", app=what, manifest=manifest, how=how)
    if key == "ready.app.reinstall" and manifest:
        return Said("project_setup.first.reinstall", f"Before the first check, {what} on the phone has to be a "
                    f"build made after `{manifest}` became profileable: build it and install it again. echolot "
                    f"opens what is installed there, and installs nothing. {how}", app=what, manifest=manifest,
                    how=how)
    return Said("project_setup.first.app", f"Before the first check, the App row under Readiness has to be "
                f"ready: it says what is in the way. Then {what} has to be on the phone as the build you want "
                f"measured: echolot opens what is installed there, and installs nothing. {how}", app=what, how=how)


def _install_task(project: Path, cfg: Config, package: str, facts: scan_mod.Facts | None,
                  serial: str | None = None) -> scan_mod.Install | None:
    """The build to measure, with the gradle task that installs it and how
    it signs (`scan.Install`): the variant the config measures as `scan`
    read the whole project (`ready.measured`), whose name, flavour and
    mapping the config's own evidence names. `scan.installs` ranks the
    variants on the same reading, so its first, which `mark --apply`,
    `collect` and the report name, is this one wherever it names any, and
    where it is a guess of many, its `guess` says so in the lines' words.
    Where it is a guess and the phone `serial` names has the package, the
    build there, where its APK is one this computer built of one of those
    variants (`installed.which`), is named instead, as no guess: the page
    knows there what the CLI, with no phone, cannot. Where that variant is
    not one to install (`scan.to_install`), or the page has no reading of
    the project, the first `scan.installs` names, read as it signs all the
    same."""
    try:
        found = scan_mod.installs(project, package, facts)
    except OSError:
        found = []
    if serial and facts is not None and found and found[0].guess:
        among = scan_mod.guessed_among(facts, package)
        apks = scan_mod.built_apks(project, facts.app)
        name = installed_mod.which(serial, package, {v["name"]: apks.get(v["name"], []) for v in among})
        on_phone = next((v for v in among if v["name"] == name), None)
        if on_phone is not None:
            return scan_mod.install_of(facts, on_phone)
    variant = ready.measured(cfg, facts) if facts is not None and facts.app else None
    if variant is not None and scan_mod.to_install(variant, package):
        mine = scan_mod.install_of(facts, variant)
        return next((f for f in found if f.task == mine.task), mine)
    return found[0] if found else None


def _install_words(project: Path, cfg: Config, package: str, facts: scan_mod.Facts | None, once: bool = True,
                   serial: str | None = None, device: str | None = None) -> str:
    """How the build to measure gets on the phone, in a sentence: from
    Android Studio, or by the gradle task that installs it
    (`_install_task`, which `serial`, a phone with the package, may tell
    where `scan` guesses). A build `scan` reads as unsigned on this computer
    is installed by that task alone, with the four arguments that sign it with
    this computer's debug key: Android Studio refuses to run a build that is
    not signed, and a phone installs none. The command is the one
    `mark --apply`, `collect` and the report give first, from the same
    place (`scan.Install.line`, `render.gradlew`), and so are the words
    around it: how to make the debug key before it, where the key is not on
    this computer (`scan.no_debug_key`), and what the arguments do after it
    (`scan.DEBUG_KEY_SAID`). `device`, the one named to record on
    (`runner.named_device`), goes in front of the command as
    `ANDROID_SERIAL`, and a sentence after says why (`runner.PINNED_SAID`)."""
    from . import render as render_mod

    run = "Run that build from Android Studio once" if once else "Run it from Android Studio"
    found = _install_task(project, cfg, package, facts, serial)
    if found is None:
        return (Said("project_setup.install.studio_once", f"{run}.") if once
                else Said("project_setup.install.studio", f"{run}."))
    command = render_mod.gradlew(found.line, device) + (f" ({found.guess})" if found.guess else "")
    if found.unsigned is None:
        said: str = Said("project_setup.install.or_task_once" if once else "project_setup.install.or_task",
                         f"{run}, or install it with {command} in a terminal.", command=command)
    else:
        missing = scan_mod.no_debug_key(found.line)
        first = f" {missing[:1].upper()}{missing[1:]}." if missing else ""
        said = f"{found.unsigned}{first} So install it with {command} in a terminal: {scan_mod.DEBUG_KEY_SAID}."
    if not device:
        return said
    return joined([said, Said("project_setup.install.pinned", f"{runner.PINNED_SAID}.")])


def _unsigned_first(cfg: Config, facts: scan_mod.Facts | None) -> str | None:
    """Before a macrobenchmark's first round: the build it installs may come
    out unsigned on this computer, and a phone installs no APK that is not
    signed. The connected test task then runs no test, and minutes of build
    end with nothing recorded. Said where `scan` reads the variant the
    config measures as one that is, or may be, unsigned here
    (`scan.unsigned_said`): `signingConfig = null`, one set only in a branch
    of an `if`, none that anything gives it, or a keystore that is not on
    this computer. In `scan`'s words, and where the round's gradle_args
    name no key to sign with."""
    if facts is None or not facts.app or runner.signs(cfg.runner):
        return None
    chosen = ready.measured(cfg, facts)
    said = scan_mod.unsigned_said(chosen, facts)
    if chosen is None or said is None:
        return None
    sign = runner.sign_words()
    return Said("project_setup.first.unsigned", f"Before the first check: the macrobenchmark builds "
                f"`{chosen['name']}` and installs it on the phone. {said} The check would then stop before the app "
                f"is on the phone, after minutes of build. {sign}", build=chosen["name"], said=said, sign=sign)


# ---------------------------------------------------------------------------
# a press


def asked(form: dict[str, str]) -> dict[str, Any]:
    """What a press asks for, from the form it sent: `what` is one of the
    names the page offers, `limit` a number of seconds or nothing. Neither
    is used as a path, a command or a piece of the file: the name picks the
    draft, and the number is written as a whole number of milliseconds.
    Whether this project is offered that name is the press's to hold
    against the project (`start`)."""
    what = form.get("what")
    if what not in (LAUNCH, BENCHMARK):
        raise Refusal("This press cannot be read", "The page sent a choice echolot does not offer. Go back to the "
                      "start page and choose there.", 400)
    try:
        return {"what": what, "limit_ms": limit_ms(form.get("limit") or "")}
    except ValueError:
        raise Refusal("That is not a time limit", f"The limit is a number of seconds from {LIMIT_MIN_S:g} to "
                      f"{LIMIT_MAX_S:g}, like 2 or 2.5. Leave the field empty to set none. Go back, put it right "
                      "and press Set it up again. Nothing was written.", 400) from None


def steps(project: Path) -> list[dict[str, Any]]:
    """`echolot init` as the job runs it and as a person would type it: the
    echolot that serves the page, asking nobody anything."""
    return [{"id": STEP, "argv": [sys.executable, "-m", "echolot", "init", "--into", str(project), "--no-input"],
             "shown": "echolot init"}]


def start(project: Path, config: str, st: dict[str, Any], facts: scan_mod.Facts | None, step: dict[str, Any],
          press: dict[str, Any], *, spawn: Callable[[Path, str, dict[str, Any]], Any] = job._spawn) -> None:
    """Do what a press asks for, or raise `Refusal` with the reason. The
    press is held against the project as it is now, not as the page saw it:
    `st` and `facts` were read for this request."""
    run = job.read(project, JOB)
    if run is not None and run["status"] == job.RUNNING:
        raise Refusal("Setting up is already under way", "This press started nothing. The start page shows how "
                      "far it is.")
    if (project / CONFIG).exists() or st.get("config") is not None:
        drafted = drafts(facts).get(press["what"]) or {"can": False}
        with contextlib.suppress(OSError, UnicodeDecodeError, ValueError):
            if drafted["can"] and (project / CONFIG).read_text(encoding="utf-8") == config_text(drafted, press["limit_ms"]):
                # The same press, sent twice: the file it asks for is there, to the letter.
                return
        raise Refusal("echolot.yml is already there", "This project has an `echolot.yml`, and the page never "
                      "writes over one: it may hold what somebody set by hand. Nothing was written. Go back to "
                      "the start page: it reads the file that is there.")
    found = offer(project, config, st, facts, step)
    if found is None:
        raise Refusal("This project cannot be set up from here now", "Something changed since the page was "
                      "drawn, and another step comes first. Nothing was written. The start page says which.")
    if found["state"] != "offer":
        raise Refusal("This project cannot be set up from here", f"{found['plain']} Nothing was written.")
    drafted = drafts(facts).get(press["what"])
    if drafted is None or not drafted["can"]:
        raise Refusal("This press cannot be read", "The page sent a choice this project is not offered. Go back to "
                      "the start page and choose there. Nothing was written.", 400)
    text = config_text(drafted, press["limit_ms"])
    path = project / CONFIG
    try:
        # Created, or nothing: a file that appeared this instant stays as it is.
        with open(path, "x", encoding="utf-8", newline="\n") as out:
            out.write(text)
    except FileExistsError:
        raise Refusal("echolot.yml is already there", "An `echolot.yml` appeared in this project while the page "
                      "was open, and the page never writes over one. Nothing was written. Go back to the start "
                      "page: it reads the file that is there.") from None
    except OSError as e:
        raise Refusal("echolot.yml could not be written", f"{e.strerror or e}. Nothing was written.", 500) from None
    # Read where `scan` read the app, once: the file, or why there is none.
    recorder.note(app_icon=app_icon.save(project, facts))
    if not found["init"]:
        return
    try:
        job.start(project, JOB, steps(project), {"config": CONFIG}, spawn=spawn)
    except job.Refused as e:
        raise Refusal("Setting up stopped half way", f"`echolot.yml` is written. echolot's own files are not: "
                      f"the command that installs them could not be started ({e}). The start page says how "
                      "to run it in a terminal.", 500) from None


# ---------------------------------------------------------------------------
# a setup under way, read back from its files


def busy(project: Path) -> bool:
    """Whether a setup is under way here. A check waits for it: `init` is
    still checking this computer, and what it finds decides whether a report
    made here can be trusted."""
    run = job.read(project, JOB)
    return run is not None and run["status"] == job.RUNNING


# What the row of `echolot init` says after its name, by its state.
_ROW_NOTE = {"now": Said("project_setup.row.now", "under way, about a minute…"),
             "done": Said("project_setup.row.done", "done"), "wait": "",
             "failed": Said("project_setup.row.failed", check._ENDED["failed"]),
             "stopped": Said("project_setup.row.stopped", check._ENDED["stopped"]),
             "cut": Said("project_setup.row.cut", check._ENDED["cut"])}
# What a screen reader hears while a setup runs.
_GOING = Said("project_setup.going", "Setting up: echolot's own files, and a check of this computer.")


def rows(run: dict[str, Any]) -> list[dict[str, str]]:
    """The setup as a list, both rows there from the start: the config, which
    is written before the job starts, and `echolot init`."""
    step = next((s for s in run.get("steps") or [] if s.get("id") == STEP), {})
    how = check._state(run, step)
    note = _ROW_NOTE.get(how, "")
    return [{"state": "done", "name": Said("project_setup.row.config", "The config, echolot.yml"),
             "note": Said("project_setup.row.written", "written")},
            {"state": how, "name": Said("project_setup.row.init", "echolot's own files, and a check of this computer"),
             "note": note}]


def _stale(run: dict[str, Any], st: dict[str, Any], now: float) -> bool:
    """Whether a setup that ended badly is history: the step it left open was
    taken since (the next step is no longer `init` or the self-check, or a
    self-check ran after it), or it ended more than a day ago."""
    if state.next_kind(st) not in ("init", "doctor"):
        return True
    ended = run.get("finished") or run.get("started") or 0
    if now - ended > check.NEWS_S:
        return True
    last = when.iso_epoch((st.get("last_doctor") or {}).get("ts"))
    return last is not None and last > ended + 1


def reading(project: Path, st: dict[str, Any], run: dict[str, Any] | None,
            now: float | None = None) -> dict[str, Any] | None:
    """The setup as the start page shows it: its rows while it runs, and,
    where it ended badly and that is still the last word, what was written
    and what `echolot init` said. None where there is nothing to show: none
    was started here, it ended well (the page is then the button's), or what
    it would say is history."""
    if run is None:
        return None
    status = run["status"]
    if status == job.RUNNING:
        return {"state": "running", "rows": rows(run),
                "words": _GOING,
                "note": Said("project_setup.note", "This takes about a minute: echolot checks on this computer that "
                             "it computes correctly. The page moves on by itself.")}
    if status == job.DONE or _stale(run, st, time.time() if now is None else now):
        return None
    step = next((s for s in run.get("steps") or [] if s.get("id") == STEP), {})
    cut = status != job.FAILED
    return {
        "state": "ended", "status": status, "rows": rows(run),
        "title": (Said("project_setup.end.cut", "Setting up was cut short.") if cut
                  else Said("project_setup.end.failed", "Setting up did not finish.")),
        "text": (Said("project_setup.end.cut_text", "The process that ran it is gone: `echolot ui` was stopped, the "
                      "terminal was closed, or the computer went to sleep. `echolot.yml` is written, and echolot's "
                      "own files may be half there.")
                 if cut else
                 Said("project_setup.end.failed_text", "`echolot.yml` is written. `echolot init`, which installs "
                      "echolot's own files and checks this computer, ended with an error.")),
        "said": None if cut else {"who": step.get("shown") or "echolot init",
                                  "lines": job.said(project, JOB, STEP), "log": step.get("log") or ""},
        "todo": (Said("project_setup.end.cut_todo", "The step under What to do next finishes it.") if cut else
                 Said("project_setup.end.failed_todo", "What it says above is the reason. The step under What to do "
                      "next takes it from here.")),
    }


def view(project: Path, config: str, st: dict[str, Any], facts: scan_mod.Facts | None, step: dict[str, Any],
         lines: list[dict[str, Any]]) -> dict[str, Any] | None:
    """Everything the start page shows of setting a project up, or None where
    it has nothing to add to the page as it is."""
    found = (reading(project, st, job.read(project, JOB)) or offer(project, config, st, facts, step)
             or by_hand(st, facts, step))
    # A config that waits for its scenario has its own thing to do first.
    first = None if found is not None and found["state"] == "by-hand" else first_check(project, st, lines, facts)
    if found is None and first is None:
        return None
    return {**(found or {"state": None}), "first": first}


def progress(project: Path) -> dict[str, Any] | None:
    """The setup alone, for a page that is already drawn and asks how far it
    is: read from the job's file and from nothing else."""
    run = job.read(project, JOB)
    if run is None:
        return None
    going = run["status"] == job.RUNNING
    return {"status": run["status"], "rows": rows(run),
            "words": _GOING if going else ""}
