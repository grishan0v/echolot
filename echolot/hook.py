"""`echolot hook <event>`: a step against the hunt's protocol, refused as it is taken (#1064).

`reflect` finds the steps perf-hunter must not take — an edit outside
`instrumentation.allowed`, `report.json` cut up by hand, a trace opened
directly, a verdict the check refuses, markers left in the sources — in the
transcript, after the session, when the round each one cost is spent. Claude
Code can stop the same steps while the hunt runs: a `PreToolUse` hook denies a
call with a reason the model reads instead of the call's result, and a
`SubagentStop` hook keeps a subagent working with a reason it reads as its
next instruction. This module is that hook. Claude Code runs it with the
event's JSON on stdin; it answers on stdout in Claude Code's hook format, or
says nothing, which lets the step through.

It acts on perf-hunter alone. A tool event inside a subagent carries the
subagent's `agent_type`: `perf-hunter` for the layer's agent, and
`<plugin>:perf-hunter` for one a plugin ships. The plugin's own hunt hands the
loop to a subagent with no name of its own (the plugin carries no agents:
Codex drops them), and that subagent's brief starts it on `echolot guide
loop`; so a subagent is also the hunter from the call in which it runs that
command. The hook notes it in a file of its own under `.echolot/hook/`, named
by the session and the agent, and takes the file away when the subagent's
stop goes through. The main conversation carries no `agent_id` and is never
the hunter; every other session, agent and tool goes through at once.

The rules are `reflect`'s, read off the same predicates, so a step the hook
lets through is one `reflect` does not count against the hunt either:

    edits_outside_allowed   Edit or Write on a source file outside
                            `instrumentation.allowed` (`mark.Markers`), or
                            under `build/` or `generated/`
    report_sliced_by_hand   `report.json`, or a report an investigation filed,
                            read with cat, jq, python and their kind
    trace_opened_directly   trace_processor started, code that opens a trace,
                            or a trace's bytes read
    verdict                 at SubagentStop, with an investigation open: a
                            verdict `echolot hunt --verdict` would refuse, or
                            none written since the investigation opened
    cleanup_balance         at SubagentStop: temporary markers still in the
                            sources and a verdict that does not say `left`

Each refusal is a line of `.echolot/log/hooks.jsonl`, so that `reflect` can
say which of its rows a hook already refused. The second stop of a subagent
(`stop_hook_active`) always goes through: a hunt cannot loop on the hook.

A hook runs on every matching tool call of every session in the project, and
a broken one must not stop a hunt — or anything else. So it never starts
trace_processor, and lets the step through on anything it cannot read: input
that is not JSON, a project with no `echolot.yml`, a config that does not load
(for the one rule that reads it), an error of its own. It always exits 0.

Most calls never reach it. The command `init` and the plugin wire (`COMMAND`)
is a few words of sh that read the event and leave before Python starts when
there is no `echolot.yml`, when the call is the main conversation's (no
`agent_id`), and when it names neither perf-hunter nor a guide and no
subagent is on the loop. It ends in `exit 0`: an echolot from before this
command exits 2 on it, and exit 2 from a PreToolUse hook denies the call.
PowerShell, which runs hooks on Windows without Git Bash, cannot read sh, so
the PreToolUse hook says `onFailure: continue`: a hook that cannot run lets
the call through there, as it does everywhere else.
"""

from __future__ import annotations

import contextlib
import json
import re
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from .recorder import HOOK_LOG

HUNTER = "perf-hunter"
EVENTS = ("PreToolUse", "SubagentStop")
# The tools whose calls the hook reads, as the matcher names them.
TOOLS = ("Edit", "Write", "Bash")
# How Claude Code runs it, by event: sh, as Claude Code runs a hook on macOS
# and Linux and in Git Bash on Windows. It finds the project the way `echolot`
# does from where the session is (the working directory, or the one the
# session started in), then leaves without starting Python unless the call is
# a subagent's that may be the hunter's: one that names perf-hunter or a
# guide, or any while a subagent is on the loop (`STATE`). Those may be let
# through by Python after all; a hunter's call is never let through here.
# `exit 0` last, for an echolot that does not know the command: its argparse
# exits 2, and on PreToolUse exit 2 denies the call.
COMMAND = ('d=.; [ -f echolot.yml ] || d="${{CLAUDE_PROJECT_DIR:-.}}"; '
           '[ -f "$d/echolot.yml" ] || exit 0; e=$(cat); '
           'case $e in *\'"agent_id"\'*) ;; *) exit 0;; esac; '
           'case $e in *perf-hunter*|*guide*) ;; *) set -- "$d"/.echolot/hook/*; '
           '[ -e "$1" ] || exit 0;; esac; '
           'printf \'%s\' "$e" | echolot hook {event}; exit 0')
# Where the hook keeps the subagents on the loop, a file each.
STATE = Path(".echolot") / "hook"
# How long Claude Code waits, in seconds. A tool call waits on the first one
# every time; the stop reads the investigation's reports and walks the tree
# for markers, once.
TIMEOUT = {"PreToolUse": 10, "SubagentStop": 60}

RULE_EDIT = "edits_outside_allowed"
RULE_REPORT = "report_sliced_by_hand"
RULE_TRACE = "trace_opened_directly"
RULE_VERDICT = "verdict"
RULE_CLEANUP = "cleanup_balance"
RULES = (RULE_EDIT, RULE_REPORT, RULE_TRACE, RULE_VERDICT, RULE_CLEANUP)

# Folders whose files the build writes and writes over: a marker there never
# reaches a trace.
GENERATED = ("build", "generated")
# Programs that print or parse a file they are handed.
READERS = {"cat", "head", "tail", "less", "more", "bat", "jq", "gojq", "jaq", "yq"}
# Of those, the ones whose first word is a path into the json, and the key
# such a path starts with.
JQ = {"jq", "gojq", "jaq", "yq"}
_FILTER_KEY = re.compile(r"(?:^|\s)\.([A-Za-z_][\w-]*)")
# Programs that run code: python and the like.
INTERPRETERS = re.compile(r"^(?:python[\d.]*|pypy[\d.]*|node|deno|bun|ruby|perl)$")
# A report on disk: the latest analysis, or one an investigation filed.
REPORT = re.compile(r"[^\s'\"<>]*(?:report\.json|reports/\d+\.json)\b")
# The most of a script the hook reads to see what it opens.
SCRIPT_LIMIT = 256 * 1024
# What a reason may cost the window it lands in.
SHOWN = 5


def hunting(event: dict[str, Any], folder: Path | None) -> bool:
    """Whether the event is perf-hunter's: by its type, or a subagent that
    started on the loop's guide."""
    kind = str(event.get("agent_type") or "")
    if kind == HUNTER or kind.endswith(":" + HUNTER):
        return True
    noted = _noted(event, folder)
    try:
        return noted is not None and noted.is_file()
    except OSError:
        return False


def _noted(event: dict[str, Any], folder: Path | None) -> Path | None:
    """The file that says this subagent of this session is on the loop."""
    session, agent = (_safe(event.get(k)) for k in ("session_id", "agent_id"))
    if folder is None or not session or not agent:
        return None
    return folder / STATE / f"{session}.{agent}"


def _safe(value: Any) -> str:
    return re.sub(r"[^A-Za-z0-9_-]", "", str(value or ""))[:80]


def answer(event: dict[str, Any], here: Path) -> dict[str, Any] | None:
    """The JSON to print for one event, None to let it through."""
    name = event.get("hook_event_name")
    if name not in EVENTS:
        return None
    # The main conversation carries no agent_id: it is never the hunter.
    if not event.get("agent_id"):
        return None
    found = _project(here)
    if found is None:
        return None
    if name == "PreToolUse":
        _note_hunter(event, found.folder)
    if not hunting(event, found.folder):
        return None
    if name == "PreToolUse":
        refused = pre_tool_use(event, found, here)
        if refused is None:
            return None
        _log(found.folder, event, *refused)
        return {"hookSpecificOutput": {
            "hookEventName": "PreToolUse",
            "permissionDecision": "deny",
            "permissionDecisionReason": f"echolot hook: {refused[1]}"}}
    refused = None if event.get("stop_hook_active") else subagent_stop(found)
    if refused is None:
        _forget_hunter(event, found.folder)
        return None
    _log(found.folder, event, *refused)
    return {"decision": "block", "reason": f"echolot hook: {refused[1]}"}


def _project(here: Path):
    """The project the session works in, as `echolot` finds it from `here`,
    else from where the session started; None when neither is set up."""
    import os

    from . import project as project_mod
    for where in (here, os.environ.get("CLAUDE_PROJECT_DIR")):
        if not where:
            continue
        found = project_mod.resolve(here=Path(where))
        if found.set_up:
            return found
    return None


def _note_hunter(event: dict[str, Any], folder: Path) -> None:
    """A subagent that runs `echolot guide loop` is hunting from then on."""
    if event.get("tool_name") != "Bash" or hunting(event, None):
        return
    command = str((event.get("tool_input") or {}).get("command") or "")
    noted = _noted(event, folder)
    if noted is None or "guide" not in command or not _runs_guide_loop(command):
        return
    with contextlib.suppress(OSError):
        noted.parent.mkdir(parents=True, exist_ok=True)
        noted.write_text(str(event.get("agent_type") or "") + "\n", encoding="utf-8")


def _forget_hunter(event: dict[str, Any], folder: Path) -> None:
    """The subagent stopped for good: it is on the loop no more."""
    noted = _noted(event, folder)
    if noted is not None:
        with contextlib.suppress(OSError):
            noted.unlink()


def _runs_guide_loop(command: str) -> bool:
    from .reflect import shell
    from .reflect.model import strip_heredocs
    for cmd, h, _ in shell.runs(strip_heredocs(command)):
        words = [w.value for w in cmd.words[h:]]
        if shell.name(words[0]) == "echolot" and words[1:3] == ["guide", "loop"]:
            return True
    return False


# ------------------------------------------------------------- PreToolUse

def pre_tool_use(event: dict[str, Any], found, here: Path) -> tuple[str, str, str] | None:
    """(rule, reason, what) for a call against the protocol, None for one that is not."""
    tool = event.get("tool_name")
    data = event.get("tool_input")
    if not isinstance(data, dict):
        return None
    if tool in ("Edit", "Write"):
        return edit(str(data.get("file_path") or ""), found, here)
    if tool == "Bash":
        return bash(str(data.get("command") or ""), here)
    return None


def edit(path: str, found, here: Path) -> tuple[str, str, str] | None:
    """An edit of a source file outside the allowed folders, or one the build writes."""
    from .config import Config, ConfigError
    from .mark import Markers
    from .reflect.facts import _is_source as is_source
    if not path:
        return None
    try:
        cfg = Config.load(found.config)
        root = cfg.sources
        markers = Markers.of(root, cfg)
    except (ConfigError, OSError, ValueError):
        return None
    target = Path(path).expanduser()
    target = (target if target.is_absolute() else here / target).resolve()
    try:
        rel = target.relative_to(root.resolve()).as_posix()
    except ValueError:
        return None        # not the checkout's: no rule of the hunt's is about it
    if not is_source(rel):
        return None
    where = _folders(markers.roots)
    made = next((seg for seg in rel.split("/")[:-1] if seg in GENERATED), None)
    if made:
        return RULE_EDIT, (
            f"`{rel}` is under `{made}/`: the build writes it and writes over it, so a "
            f"marker there never reaches a trace, and perf-hunter does not write "
            f"there. Mark the source it is made from, {where}."), rel
    if not markers.allowed(rel):
        return RULE_EDIT, (
            f"`{rel}` is outside `instrumentation.allowed` ({_listed(markers.roots)}), "
            f"the only folders perf-hunter writes into (\"Rules for temporary "
            f"instrumentation\"). Put the marker in code {where} that the work runs "
            f"through, or name this place in your conclusion for a person to "
            f"instrument."), rel
    return None


def _listed(roots: list[str]) -> str:
    return ", ".join(f"`{r}`" for r in roots)


def _folders(roots: list[str]) -> str:
    return f"under {_listed(roots)}" if roots else "in the app's own sources"


def bash(command: str, here: Path) -> tuple[str, str, str] | None:
    """A shell line that opens a trace or reads a report around echolot."""
    if not command:
        return None
    from .reflect import shell
    from .reflect.facts import _BYTE_READERS as byte_readers
    from .reflect.facts import _heredocs as heredocs
    from .reflect.facts import RE_TRACE_LITERAL
    from .reflect.model import strip_heredocs
    what = " ".join(command.split())[:200]
    runs = shell.runs(strip_heredocs(command))
    # What a jq anywhere on the line selects — `cat report.json | jq .window`
    # took the window — unquoted or not.
    filters = " ".join(next((w.value for w in c.words[h + 1:] if not w.value.startswith("-")),
                            "") for c, h, _ in runs if shell.name(c.words[h].value) in JQ)
    for cmd, h, text in runs:
        words = [w.value for w in cmd.words]
        prog, args = shell.name(words[h]), words[h + 1:]
        if prog == "echolot":
            continue
        typed = text[cmd.words[h].start:cmd.end]      # quotes kept: jq's paths are in them
        if prog.startswith("trace_processor") and not _asks_only(args):
            return RULE_TRACE, _trace_reason(prog), what
        if prog in byte_readers and any(RE_TRACE_LITERAL.search(a) for a in args):
            return RULE_TRACE, _trace_reason(f"{prog} on the trace file"), what
        report = next((m.group(0) for a in args for m in [REPORT.search(a)] if m), None)
        if INTERPRETERS.match(prog):
            code = _code(args, here)
            if _opens_trace(code):
                return RULE_TRACE, _trace_reason(f"{prog} code that opens a trace"), what
            report = report or _report_in(code)
            if report:
                return RULE_REPORT, _report_reason(prog, report, code), what
        elif prog in READERS and report:
            return RULE_REPORT, _report_reason(prog, report, f"{typed} {filters}"), what
    for first, body in heredocs(command):
        runs = [shell.name(c.words[i].value) for c, i, _ in shell.runs(first)]
        prog = next((p for p in runs if INTERPRETERS.match(p)), None)
        if prog is None:
            continue
        if _opens_trace(body):
            return RULE_TRACE, _trace_reason(f"{prog} code that opens a trace"), what
        report = _report_in(body)
        if report:
            return RULE_REPORT, _report_reason(prog, report, body), what
    return None


def _asks_only(args: list[str]) -> bool:
    """`trace_processor --version` opens nothing."""
    return bool(args) and all(a in ("--version", "-v", "--help", "-h") for a in args)


def _opens_trace(code: str) -> bool:
    from .reflect.facts import opens_trace
    return bool(code) and opens_trace(code)


def _report_in(code: str) -> str | None:
    m = REPORT.search(code or "")
    return m.group(0) if m else None


def _code(args: list[str], here: Path) -> str:
    """What an interpreter is handed to run: `-c`/`-e` code, or the script it is given."""
    for flag in ("-c", "-e", "--eval"):
        if flag in args and args.index(flag) + 1 < len(args):
            return args[args.index(flag) + 1]
    if "-m" in args:
        return ""
    script = next((a for a in args if not a.startswith("-")), None)
    if not script:
        return ""
    path = Path(script).expanduser()
    path = path if path.is_absolute() else here / path
    try:
        if path.is_file() and path.stat().st_size <= SCRIPT_LIMIT:
            return path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        pass
    return ""


def _trace_reason(how: str) -> str:
    return (f"perf-hunter does not open the trace ({how}): \"What you do not do\". "
            f"echolot answers what the trace is asked: `echolot report` and its views "
            f"for the numbers, `echolot names <trace>` for how slices are named, "
            f"`echolot probe <trace>` for what the trace holds. A question none of "
            f"them answers is a finding: say it in your conclusion.")


# Where a part of the report is printed, by the first key a one-liner took.
_VIEWS = {"window": "--window", "anchors": "--window", "environment": "--window",
          "startup": "--window", "main_thread": "--window", "device": "--window",
          "markers": "--markers", "names": "--markers"}


def _report_reason(prog: str, report: str, code: str) -> str:
    from .reflect.facts import report_paths
    path = "" if report in ("report.json", ".echolot/out/report.json") else f" {report}"
    keys = [p.split(".")[0] for p in report_paths(code)] + _FILTER_KEY.findall(code)
    view = next((_VIEWS[k] for k in keys if k in _VIEWS), None)
    if view is None and any(k in ("detectors", "rows", "summary") for k in keys):
        view = "-d <detector>"
    lead = (f"What it took is printed by `echolot report{path} {view} --json`. "
            if view else "")
    return (f"perf-hunter reads a report through `echolot report`, never with {prog}: "
            f"report.json is the file compare, the verdict check and the `--json` "
            f"views read. {lead}`echolot report{path}` is the overview, `-d <detector>` "
            f"one detector's rows, `--markers` your markers, `--window` the window and "
            f"the device, and `--json` gives any of them as fields; `echolot guide "
            f"report` names the view that holds a key.")


# ----------------------------------------------------------- SubagentStop

def subagent_stop(found) -> tuple[str, str, str] | None:
    """(rule, reason, what) when the hunter stops with its answer not in order."""
    from . import hunt as hunt_mod
    from . import verdict as verdict_mod
    from .config import Config, ConfigError
    from .mark import Markers
    from .when import iso_epoch, since
    folder = found.folder
    last = hunt_mod.load(folder)
    if not last or last.get("status", "open") != "open":
        return None
    n = last.get("n")
    shown = ".echolot/verdict.json"
    path = folder / ".echolot" / "verdict.json"
    check = f"`echolot hunt --verdict {shown}`"
    opened = iso_epoch(last.get("opened_at"))
    try:
        mtime = path.stat().st_mtime if path.is_file() else None
    except OSError:
        mtime = None
    if mtime is None or (opened and not since(mtime, opened)):
        said = "is not there" if mtime is None else "was written before it opened"
        return RULE_VERDICT, (
            f"investigation #{n} is open and `{shown}` {said}. Write your answer "
            f"there as perf-hunter.md says (\"What to return upward\"), run {check} "
            f"until it says the verdict would be accepted, then return."), shown
    try:
        raw = path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as e:
        return RULE_VERDICT, f"`{shown}` cannot be read: {e}. Write it again.", shown
    verdict, why = verdict_mod.parse(raw)
    problems = [why] if why else verdict_mod.validate(
        verdict, hunt_mod.archived_reports(folder, last))
    if problems:
        listed = "\n".join(f"  - {p}" for p in problems[:SHOWN])
        more = (f"\n  … and {len(problems) - SHOWN} more" if len(problems) > SHOWN else "")
        return RULE_VERDICT, (
            f"{check} would refuse the verdict for investigation #{n}, "
            f"{len(problems)} problem(s):\n{listed}{more}\nPut them right and run "
            f"the check until it says the verdict would be accepted, then return."), shown
    try:
        cfg = Config.load(found.config)
    except (ConfigError, OSError, ValueError):
        cfg = None
    left = Markers.of(folder, cfg).leftovers()
    notes = hunt_mod.leftover_lines(left)
    said = verdict.get("cleanup") if isinstance(verdict, dict) else None
    if notes and said != "left":
        claim = f"says `cleanup: {said}`" if said else "says nothing of cleanup"
        return RULE_CLEANUP, (
            f"{' '.join(notes)}. The verdict {claim}. Cleanup is mandatory: run "
            f"`echolot mark --remove`, take out by hand what it lists, confirm with "
            f"the grep in perf-hunter.md, then return. Markers left on purpose are "
            f"`\"cleanup\": \"left\"` in the verdict."), shown
    return None


# -------------------------------------------------------------------- log

def _log(folder: Path, event: dict[str, Any], rule: str, reason: str, what: str) -> None:
    _append(folder, {"event": event.get("hook_event_name"), "rule": rule,
                     "session": event.get("session_id"),
                     "agent_type": event.get("agent_type"),
                     "agent_id": event.get("agent_id"),
                     "tool": event.get("tool_name"),
                     "tool_use_id": event.get("tool_use_id"),
                     "what": what, "reason": reason[:400]})


def _append(folder: Path, row: dict[str, Any]) -> None:
    """One line of the hook log; nothing when it cannot be written."""
    row = {"ts": datetime.now(timezone.utc).isoformat(timespec="seconds"),
           **{k: v for k, v in row.items() if v is not None}}
    with contextlib.suppress(OSError):
        path = folder / HOOK_LOG
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("a", encoding="utf-8") as f:
            f.write(json.dumps(row, ensure_ascii=False) + "\n")


# -------------------------------------------------------------- the entry

def wiring() -> dict[str, list[dict[str, Any]]]:
    """The hooks as Claude Code's settings and a plugin's hooks.json hold them.

    `onFailure` is set where it acts: on SubagentStop Claude Code ignores it.
    """
    def handler(event: str) -> dict[str, Any]:
        out = {"type": "command", "command": COMMAND.format(event=event),
               "timeout": TIMEOUT[event]}
        if event == "PreToolUse":
            out["onFailure"] = "continue"
        return out
    return {
        "PreToolUse": [{"matcher": "|".join(TOOLS), "hooks": [handler("PreToolUse")]}],
        "SubagentStop": [{"hooks": [handler("SubagentStop")]}],
    }


def main(argv: list[str] | None = None) -> int:
    """Read the event, print the answer, exit 0 whatever happened."""
    with contextlib.suppress(BaseException):
        named = (argv or [None])[0]
        if sys.stdin is None or sys.stdin.isatty():
            print("echolot hook reads a Claude Code hook event on stdin; `echolot "
                  "init` and the plugin wire it, and nobody types it",
                  file=sys.stderr)
            return 0
        event = json.loads(sys.stdin.read() or "null")
        if not isinstance(event, dict):
            return 0
        if named and event.get("hook_event_name") not in (None, named):
            return 0
        event.setdefault("hook_event_name", named)
        here = Path(str(event.get("cwd") or ".")).expanduser()
        if not here.is_dir():
            here = Path.cwd()
        out = answer(event, here.resolve())
        if out is not None:
            sys.stdout.write(json.dumps(out) + "\n")
            sys.stdout.flush()
    return 0
