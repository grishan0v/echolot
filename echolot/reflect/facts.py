"""Derived facts over a normalised session.

Almost everything here is a pure function of the `Session` (plus the config
and the recorder log). Five are not: `tree_check` and `building_the_tool`
read the checkout, `run_logs` looks for the logs the session's commands
wrote, `reports` reads the reports its runs left, and `match_runs` writes
each run's outcome onto the calls it matches. What comes out: the echolot invocations as a table, the milestones of the
protocol, the number of hunt rounds, the cost, the balance of temporary
instrumentation per file. Signals and the report both read from here, so a
number appears the same way in both.
"""

from __future__ import annotations

import contextlib
import json
import os
import re
import shlex
from dataclasses import asdict, dataclass, field
from functools import lru_cache
from pathlib import Path
from typing import Any

from .. import files
from ..config import DEFAULT_PREFIX, MAX_ROUNDS, PROCESS, SOURCE_ROOT, TEMP_PREFIX, Config
from ..domains import NATIVE_EXT
from ..mark import TAG, Markers
from ..recorder import HOOK_LOG, LOG_FILE
from . import shell
from .model import MAIN, TOOLS, Call, Session, SubAgent, strip_heredocs, ts_to_epoch


class EcholotMatch:
    """One echolot invocation in a shell line, read the way `re.Match` is:
    `group(0)` the invocation's text, `group(1)` the word after `echolot`,
    `group(2)` the rest of its command."""

    def __init__(self, whole: str, word: str, rest: str) -> None:
        self._groups = (whole, word, rest)

    def group(self, i: int = 0) -> str:
        return self._groups[i]


@lru_cache(maxsize=8192)
def _invocations(text: str) -> tuple[EcholotMatch, ...]:
    out = []
    for cmd, h, src in shell.runs(text):
        w = cmd.words
        prog = shell.name(w[h].value)
        # `python -m echolot …` runs it too.
        if prog.startswith("python"):
            k = next((i for i in range(h + 1, len(w) - 1)
                      if w[i].value == "-m" and w[i + 1].value == "echolot"), None)
            if k is not None:
                h, prog = k + 1, "echolot"
        if prog != "echolot" or h + 1 >= len(w):
            continue
        sub = w[h + 1]
        m = re.match(r"[a-zA-Z-]+", sub.value)
        if not m:
            continue
        rest = sub.value[m.end():] + src[sub.end:cmd.end]
        out.append(EcholotMatch(src[w[h].start:cmd.end], m.group(0), rest))
    return tuple(out)


class _EcholotCalls:
    """`echolot <word>` where the shell runs it, and nowhere else.

    With the interface the regex it replaces had, so every reader of it
    keeps its loop. The regex matched the words after any space, inside
    quotes too: `echo "… echolot collect …"` and `sed -n '/echolot report/p'`
    were calls, and `gh … -R owner/echolot --json title,body` a help lookup,
    because `/` before the name was there to catch `~/.local/bin/echolot`
    (#529). A path to the binary is still the binary — `shell.name`.
    """

    def finditer(self, text: str):
        return iter(_invocations(text))

    def search(self, text: str) -> EcholotMatch | None:
        found = _invocations(text)
        return found[0] if found else None


class _ReRecord:
    """A capture made again: gradle's connected run, perfetto by hand, or a
    `collect` that runs — not one quoted in an `echo`."""

    _by_hand = re.compile(
        r"gradlew\b(?![^\n]*\btasks\b)[^\n]*\bconnected\w+|"
        r"adb\s+shell\s+perfetto|record_android_trace", re.I | re.S)

    def search(self, text: str):
        return self._by_hand.search(text) or next(
            (m for m in RE_ECHOLOT.finditer(text) if m.group(1) == "collect"), None)


# Shared with signals.py — the vocabulary of what an agent does around the tool.
RE_ECHOLOT = _EcholotCalls()
# A launch is not a recording: `adb shell am start -W` reads TotalTime, or
# opens a screen to look at, and no trace file is touched. Counted, it warned
# that the baseline was lost and opened hunt rounds that never happened. A
# capture made by hand still matches through its perfetto part.
RE_RE_RECORD = _ReRecord()
RE_TRACE_LITERAL = re.compile(r"\.(perfetto-trace|pftrace)\b")
RE_TRACE_OPEN = re.compile(
    r"trace_processor|from\s+perfetto|import\s+perfetto|TraceProcessor\(", re.I)
RE_REPORT_BY_HAND = re.compile(
    r"(json\.load|jq\b|python3?\s+-c).*report\.json|report\.json.*(json\.load|jq\b)",
    re.S)
# Code that reads report.json: python's json, or a reader of the file in any
# other language an execute tool runs.
RE_CODE_READS_REPORT = re.compile(
    r"report\.json[\s\S]*(?:json\.loads?|JSON\.parse|read_text|readFile|open\()|"
    r"(?:json\.loads?|JSON\.parse|read_text|readFile|open\()[\s\S]*report\.json")
RE_HELP_FLAG = re.compile(r"(?:^|\s)(?:--help|-h)(?:\s|$)")
# What a one-liner took out of report.json: a key in brackets or `.get`, and
# the numbers or slices between keys that keep them one path; a jq path.
_KEY = re.compile(r"""\[\s*(['"])([A-Za-z_][\w-]*)\1\s*\]|\.get\(\s*(['"])([A-Za-z_][\w-]*)\3""")
_BETWEEN_KEYS = re.compile(r"(?:\s*\[\s*-?\d*\s*(?::\s*-?\d*\s*)?\])*\s*")
_JQ_PATH = re.compile(r"""\bjq\b[^'"\n]*['"]\s*((?:\.[A-Za-z_][\w-]*(?:\[[^\]]*\])?)+)""")


def report_paths(code: str) -> list[str]:
    """The parts of report.json a one-liner selected, as paths: `window`,
    `summary.fired_ids`, `detectors.rows`. The advice names them; it used
    to say "look at what the one-liners select" whatever they had (#547)."""
    out: list[str] = []
    chain: list[str] = []
    end = None
    for m in _KEY.finditer(code or ""):
        key = m.group(2) or m.group(4)
        if chain and end is not None and _BETWEEN_KEYS.fullmatch(code[end:m.start()]):
            chain.append(key)
        else:
            if chain:
                out.append(".".join(chain))
            chain = [key]
        end = m.end()
    if chain:
        out.append(".".join(chain))
    out += [re.sub(r"\[[^\]]*\]", "", m.group(1)).strip(".") for m in _JQ_PATH.finditer(code or "")]
    return list(dict.fromkeys(p for p in out if p))

_EXIT = re.compile(r"Exit code (\d+)")
_SHELL_ERROR = re.compile(r"\(eval\):|\bcd:\d*:|no matches found|command not found: (?!echolot)")
# zsh names the glob that matched nothing; that names the invocation that
# never ran when several share one Bash line. Paths carry spaces (device
# names do), so take the whole rest of the line.
_GLOB_MISS = re.compile(r"no matches found: ([^\n]+)")
_REDIRECT = re.compile(r"(?:^|\s+)\d?[<>]\S*.*$")
_CONFIG_ARG = re.compile(r"(?:^|\s)(?:-c|--config)\s+(\S+)")
# A variable assigned in the command: at the start of a line or after `;`,
# `&&` or `|`, and up to the next of those when it is not quoted.
_ASSIGN = re.compile(
    r"(?:^|[;&|]\s*)(?:export\s+)?([A-Za-z_][A-Za-z0-9_]*)=(\"[^\"]*\"|'[^']*'|[^\s;&|]+)",
    re.M)
# A native one among them: `ATrace_beginSection` and the `ATRACE_*` macros
# over it, which a hunt behind a JNI call puts in C or C++ (#1009).
_TRACE_CALL = re.compile(
    r"\btrace\s*\(\s*\"|Trace\.beginSection\s*\(|beginAsyncSection\s*\(|"
    r"androidx\.tracing|\bATrace_beginSection\s*\(|\bATRACE_(?:NAME|BEGIN|CALL)\b", re.S)
_CONCLUSION_FIELDS = {
    "place": r"\bPlace\b|Место",
    "evidence": r"\bEvidence\b|Улик|Доказательств",
    "mechanism": r"\bMechanism\b|Механизм",
    "suggestion": r"\bSuggestion\b|\bFix\b|Предложен|Что делать|Что чинить|Что исправ|Рекоменд",
    "confidence": r"\bConfidence\b|Уверенност",
    # Everything the hunt bracketed, with its number, whether or not it was
    # the answer. The one field that is not about the conclusion — and the
    # reason it exists: an agent measured the redundant work it was hunting,
    # at 252.7 ms, and returned a conclusion about something else. A finding
    # held and not passed on is a finding nobody has.
    "also_measured": r"Also measured|Ещё измер|Также измер",
    # Candidates looked at and not carried to a cause. An unproven suspect is
    # not a wrong one, and without this line the next hunt spends a round
    # rediscovering that somebody already looked there.
    "ruled_out": r"Ruled out|Отброшен|Исключен|Исключён|Проверено и отброшен",
    "cleanup": r"\bCleanup\b|Уборк|Очистк",
}
# A field counts where it is a heading: at the start of a line, behind
# markdown's `#`, a list mark or `**`, and followed by its colon, a dash,
# closing emphasis or the end of the line. Anywhere in the text, a brief
# quoted back in a refusal — "Place / Evidence / … / Cleanup" — had all eight
# (#541). A few words may sit between the name and the colon: "Place
# (file:line):", "Отброшено:".
_HEAD_START = r"^[ \t]*(?:#{1,6}[ \t]*|>[ \t]*|[*+\-•][ \t]+|\d+[.)][ \t]+)*(?:\*\*|__)?[ \t]*"
_HEAD_END = (r"(?:\*\*|__|[^\n:*_]{0,30}?[ \t]*(?:\*\*|__)?[ \t]*"
             r"(?::|—|–|-[ \t]|$))")


def _heading(name: str) -> re.Pattern[str]:
    return re.compile(_HEAD_START + r"(?:" + name + r")(?P<end>)" + _HEAD_END,
                      re.I | re.M)


_CONCLUSION_HEADINGS = {k: _heading(p) for k, p in _CONCLUSION_FIELDS.items()}
_PHRASE = re.compile(r"[^\n.*(]{0,60}")


def confidence(text: str) -> str | None:
    """What the conclusion says under its Confidence heading, or None.

    The rest of the heading's line, up to the end of the phrase — markdown
    emphasis, a bracket or a full stop close it — or, for a heading on a line
    of its own, the next line that has anything on it. Only from a heading:
    the 60 characters after the word anywhere were once
    `/ Ruled out / Also measured / Cleanup)`, and the summary printed that
    as the hunt's confidence (#541).
    """
    text = text or ""
    m = _CONCLUSION_HEADINGS["confidence"].search(text)
    if not m:
        return None
    # The rest of the word first: the name matched is a stem, `Уверенност`.
    line, _, after = re.sub(r"^\w*", "", text[m.start("end"):]).partition("\n")
    for candidate in [line, *after.splitlines()]:
        value = _PHRASE.match(candidate.strip(" \t*_:—–-")).group(0).strip(" *_:")
        if value or candidate.strip(" \t*_:—–-"):
            return value or None
    return None
# A traceback whose first frame is the shell's inline python belongs to the
# agent's one-liner, not to echolot.
_TB_FIRST_FRAME = re.compile(r"Traceback \(most recent call last\):\s*File \"([^\"]*)\"")
# Python in a shell command writing some file; which file is usually in a
# variable, so this is paired with "the name is mentioned somewhere".
_PY_WRITES = re.compile(r"open\([^)]*[\"'](?:w|a|r\+)[\"']|\.write_text\(|\.write\(", re.S)


@dataclass
class EcholotCall:
    ts: str
    agent: str
    sub: str                      # subcommand: analyze, doctor, ...
    argv: str                     # the rest of the line, clipped
    command: str                  # the whole Bash command, clipped
    is_error: bool
    exit: int | None
    duration_s: float | None
    output_chars: int
    output_head: str
    config: str | None            # -c value, if any
    traceback: bool
    is_help: bool
    shell_error: bool = False     # the shell failed before echolot ran (cd, glob)
    shared: int = 1               # echolot invocations in the same Bash call
    ran: bool = True              # False when the shell skipped this one (glob miss)
    recorded: dict[str, Any] | None = None   # matched runs.jsonl entry


@dataclass
class Facts:
    echolot_calls: list[EcholotCall] = field(default_factory=list)
    milestones: list[dict[str, Any]] = field(default_factory=list)
    hunts: list[dict[str, Any]] = field(default_factory=list)   # per perf-hunter
    cost: dict[str, Any] = field(default_factory=dict)
    top_outputs: list[dict[str, Any]] = field(default_factory=list)
    instrumentation: dict[str, Any] = field(default_factory=dict)
    gaps: list[dict[str, Any]] = field(default_factory=list)
    entry: dict[str, Any] = field(default_factory=dict)
    config: dict[str, Any] = field(default_factory=dict)
    runs: list[dict[str, Any]] = field(default_factory=list)
    # How `runs` were told from other sessions' lines: by id, by time alone.
    runs_by: dict[str, int] = field(default_factory=dict)
    # The reports the session's analyze runs built, and what each said.
    reports: list[dict[str, Any]] = field(default_factory=list)
    building: dict[str, Any] = field(default_factory=dict)
    conclusion: dict[str, Any] | None = None
    prior_doctor: dict[str, Any] | None = None
    # What `echolot hook` refused in this session, a line of its log each (#1064).
    refused: list[dict[str, Any]] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


# ------------------------------------------------------------ echolot calls

def _glob_score(argv: str, missing: str) -> int:
    """How much of the glob the shell could not expand appears in this argv.

    zsh prints the glob after variable expansion; the argv still has `$BASE`
    and its quotes. So compare on suffixes: the number of trailing path
    segments of the missing glob that the (unquoted) argv contains. Two
    invocations that differ only in a directory tie on the file name and
    part on the directory.
    """
    plain = argv.replace('"', "").replace("'", "")
    parts = missing.strip().split("/")
    best = 0
    for i in range(len(parts)):
        suffix = "/".join(parts[len(parts) - 1 - i:])
        if suffix and suffix in plain:
            best = i + 1
        else:
            break
    return best


def _skipped_by_glob(argvs: list[str], missing: str) -> int | None:
    """Index of the invocation the shell skipped, or None when it is unclear."""
    scores = [_glob_score(a, missing) for a in argvs]
    top = max(scores) if scores else 0
    if top == 0 or scores.count(top) != 1:
        return None
    return scores.index(top)


def _is_echolot_traceback(head: str) -> bool:
    """A traceback in the output, and not from the agent's inline python."""
    if "Traceback (most recent call last)" not in head:
        return False
    first = _TB_FIRST_FRAME.search(head)
    return not (first and first.group(1) in ("<stdin>", "<string>"))


def writes_file(cmd: str, name: str) -> bool:
    """Does this shell command write the named file (a name, or a path tail)?

    A redirect into it, `sed -i` / `perl -pi` / `tee` / `cp` / `mv` with it as
    an argument, or python that opens something for writing while the name
    is mentioned in the same command (the path is usually in a variable by
    then). Edit/Write-only reading missed all of these.
    """
    # The name has to end where the name ends. Without the boundary,
    # `echolot.yml` matches inside `echolot.yml.example` — and writing the
    # documented example, in this tool's own repository, was reported as
    # editing a project's config by hand.
    n = re.escape(name) + r"(?![\w.-])"
    if not re.search(n, cmd):
        return False
    if re.search(r">>?\s*[\"']?[^\s\"'|;&]*" + n, cmd):
        return True
    if re.search(r"(?:^|[\s;&|(])(?:sed\s+-[a-zA-Z]*i\S*|perl\s+-[a-zA-Z]*i\S*|tee|cp|mv)\b"
                 r"[^\n;|&]*" + n, cmd):
        return True
    return bool(_PY_WRITES.search(cmd))


def verbs() -> frozenset[str]:
    """Every subcommand the installed package registers.

    Late import: main imports reflect, so this cannot be a module-level one.
    Read from the parser rather than written down here, for the same reason
    `--help` is generated from it — a list kept by hand goes stale on the next
    verb, and what it produces in the meantime is plausible.
    """
    from ..main import ORDER
    return frozenset(ORDER)


def is_invocation(word: str, known: frozenset[str] | None = None) -> bool:
    """Is this word after `echolot` a subcommand, or is it English?

    The word `echolot` followed by a word is not a call. It is also an echo, a
    comment, a leftover heredoc line and, most often, prose: a real report once
    counted `ran`, `call`, `calls` and `without` as subcommands, and its "By
    subcommand" line read like a sentence. Everything downstream — the
    timeline, the tally, the signals — was measuring English.

    A leading `-` is `echolot --help`, which is a call and is spelled `help`.
    """
    return word.startswith("-") or word in (known if known is not None else verbs())


def resolve(word: str, rest: str, known: frozenset[str]) -> tuple[str | None, str]:
    """The subcommand an invocation runs, and the rest of its line.

    A global option may come first. `--help` and `-h` are `help`, `-V` and
    `--version` are `version`, and `--tp-binary` with its value is stepped
    over to the subcommand behind it — kept in the rest, where the checks
    that read the line look for it. Every leading `-` used to be `help`, so
    `echolot --tp-binary bin/tp analyze …` was a help lookup and the analyze
    was gone from every check that reads one.
    """
    if not word.startswith("-"):
        return (word if word in known else None), rest
    tokens = (word + rest).split()
    kept: list[str] = []
    i = 0
    while i < len(tokens) and tokens[i].startswith("-"):
        t = tokens[i]
        if t in ("-h", "--help"):
            return "help", " ".join(tokens[i + 1:])
        if t in ("-V", "--version"):
            return "version", " ".join(tokens[i + 1:])
        if t == "--tp-binary":
            kept += tokens[i:i + 2]
            i += 2
        elif t.startswith("--tp-binary="):
            kept.append(t)
            i += 1
        else:
            return "help", " ".join(tokens[i + 1:])
    if i < len(tokens) and tokens[i] in known:
        return tokens[i], " ".join([*tokens[i + 1:], *kept])
    return "help", " ".join(tokens[i:])


def expand_vars(cmd: str, token: str) -> str:
    """`$OUT` and `${OUT}` from assignments in the same command, one level.

    Enough for the shape agents write — `OUT="…/SM-A515F - 13"` two lines
    above `mv "$OUT" "${OUT}_before"` — without pretending to be a shell.
    """
    env = {m.group(1): m.group(2).strip("\"'") for m in _ASSIGN.finditer(cmd)}
    for name, value in env.items():
        token = token.replace("${" + name + "}", value).replace("$" + name, value)
    return token


def config_arg(argv: str, command: str = "") -> str | None:
    """The config path one invocation was given, as the shell passes it.

    Split the way a shell splits, so a quoted path keeps its spaces, and read
    in every form argparse takes: `-c path`, `--config path`, `--config=path`
    and `-cpath`. A regex over the line cut `"../Android Projects/…"` at the
    space and missed the last two forms, so an analyze on the project's own
    config was reported as a bypass and a real one written as
    `--config=draft.yml` was not. A variable assigned in the same command is
    expanded; one that is not stays unknown, and unknown is not a bypass.
    """
    try:
        words = shlex.split(argv)
    except ValueError:
        m = _CONFIG_ARG.search(argv)
        return m.group(1) if m else None
    for i, w in enumerate(words):
        if w in ("-c", "--config"):
            value = words[i + 1] if i + 1 < len(words) else None
        elif w.startswith("--config="):
            value = w[len("--config="):]
        elif w.startswith("-c") and not w.startswith("--") and len(w) > 2:
            value = w[2:]
        else:
            continue
        if value is not None:
            value = expand_vars(command, value)
        return None if value is None or "$" in value else value
    return None


def reflecting(sub: str, argv: str) -> bool:
    """Whether one echolot invocation is part of a reflection rather than work:
    `reflect` itself, or `guide reflect`, which the reflect skill runs first."""
    return sub == "reflect" or (sub == "guide" and argv.split()[:1] == ["reflect"])


def work(command: str) -> list[str]:
    """The subcommands one shell command invokes, leaving out a reflection's.

    What tells a session that used the tool from the one reflecting on it.
    Only `reflect` used to be left out, so the `guide reflect` the reflect
    skill runs first counted as work, and `reflect --last` picked the
    session that was running it.
    """
    known = verbs()
    out = []
    for m in RE_ECHOLOT.finditer(strip_heredocs(command)):
        if not is_invocation(m.group(1), known):
            continue
        # The way `subcommands` reads one: a global option first is not help.
        sub, rest = resolve(m.group(1), m.group(2) or "", known)
        if sub and not reflecting(sub, rest):
            out.append(sub)
    return out


def reflection_slash(command: str | None, args: str | None) -> bool:
    """A slash command that runs a reflection: `/echolot-reflect` under any
    prefix the host adds (`/echolot:echolot-reflect`), or `/echolot reflect`."""
    name = (command or "").lstrip("/").rsplit(":", 1)[-1]
    return name == "echolot-reflect" or (
        name == "echolot" and (args or "").split()[:1] == ["reflect"])


def subcommands(command: str) -> list[str]:
    """The subcommands one shell command really invokes, in order.

    What the readers report as "this session used echolot". Heredoc bodies are
    data, not commands — `cat > x.yml <<EOF … echolot calibrate … EOF` is a
    config being written.
    """
    known = verbs()
    found = (resolve(m.group(1), m.group(2) or "", known)[0]
             for m in RE_ECHOLOT.finditer(strip_heredocs(command))
             if is_invocation(m.group(1), known))
    return [s for s in found if s]


def echolot_calls(session: Session) -> list[EcholotCall]:
    out: list[EcholotCall] = []
    known = verbs()
    # The invocations of one tool call: of one shell line, or of the commands
    # of one batch, which the reader hands over as a call each (`X`, `X#1`).
    together: dict[str, list[EcholotCall]] = {}
    for c in session.bash():
        cmd = c.shell
        head = c.output_head or ""
        matches = [m for m in RE_ECHOLOT.finditer(cmd)
                   if is_invocation(m.group(1), known)]
        exit_m = _EXIT.search(head)
        shell_err = bool(_SHELL_ERROR.search(head))
        glob_miss = _GLOB_MISS.search(head)
        resolved = [resolve(m.group(1), m.group(2) or "", known) for m in matches]
        argvs = [_REDIRECT.sub("", rest).strip() for _, rest in resolved]
        skipped = _skipped_by_glob(argvs, glob_miss.group(1)) if glob_miss else None
        for i in range(len(matches)):
            argv = argvs[i]
            cfg = config_arg(argv, cmd)
            sub = resolved[i][0] or "help"
            # Per invocation, not per Bash line: `echolot doctor; echolot
            # names --help` is one lookup, not two.
            is_help = sub in ("help", "explain") or bool(RE_HELP_FLAG.search(argv))
            # One Bash line, several invocations: the tool's exit code,
            # duration and output belong to the line, not to any one of
            # them. A glob that matched nothing names the one zsh skipped;
            # the rest ran and share the numbers.
            ran = True
            if skipped is not None:
                ran = i != skipped
            elif shell_err and c.is_error and len(matches) == 1:
                ran = False
            this_shell_err = shell_err and (not ran or c.is_error)
            exit_code: int | None
            if exit_m:
                exit_code = int(exit_m.group(1))
            elif not ran or c.is_error:
                exit_code = None
            else:
                exit_code = 0
            out.append(EcholotCall(
                ts=c.ts, agent=c.agent, sub=sub, argv=argv[:200],
                command=cmd[:300], is_error=c.is_error,
                exit=exit_code,
                duration_s=c.duration_s if ran else None,
                output_chars=c.output_chars,
                output_head=head,
                config=cfg,
                traceback=_is_echolot_traceback(head),
                is_help=is_help,
                shell_error=this_shell_err,
                shared=len(matches),
                ran=ran,
            ))
            together.setdefault(c.id.split("#", 1)[0], []).append(out[-1])
    # A batch's commands share its time, exit and output as a line's do, and
    # its later ones start when the earlier end — as `match_runs` reads
    # `shared` (#547).
    for group in together.values():
        for e in group:
            e.shared = max(e.shared, len(group))
    out.sort(key=lambda e: ts_to_epoch(e.ts))
    return out


def session_ids(session: Session) -> set[str]:
    """The ids a run-log line written by this session can carry.

    The session's own, which is what Claude Code exports to its commands and
    names the transcript after, and its subagents': a Codex subagent is a
    thread of its own and its commands carry that thread's id (#543).
    """
    return {i for i in [session.id, *(s.id for s in session.subagents)] if i}


def match_runs(calls: list[EcholotCall], runs: list[dict[str, Any]],
               window: tuple[float, float] | None, slack_s: float = 15.0,
               ids: set[str] | None = None) -> list[dict[str, Any]]:
    """Attach recorder entries to transcript calls by session, subcommand and time.

    Returns the session's own view of the runs, having stamped the matching
    ones onto the calls. A line that names this session (`ids`) is its own,
    and is matched first; a line that names another is never its own,
    whatever its time — three sessions in one checkout write to one log at
    the same seconds, and a call took another session's exit code (#543). A
    line that names none, written by an older echolot or under a host that
    gives its commands no id, is taken by time as before: inside the session
    window. The recorder's timestamp is the start of the run; the
    transcript's is when the agent issued the Bash call — the two differ by
    the shell's own startup, so a few seconds of slack is expected.
    """
    inside = []
    for r in runs:
        own = r.get("session")
        if own is not None and ids is not None:
            if own in ids:
                inside.append(r)
            continue
        t = ts_to_epoch(r.get("ts"))
        if window and not (window[0] - slack_s <= t <= window[1] + slack_s):
            continue
        inside.append(r)
    used: set[int] = set()
    for c in calls:
        best, best_key = None, None
        start = ts_to_epoch(c.ts)
        # The second command of a line or a batch starts when the first one
        # ends: a `collect` of five minutes put the `analyze` after it five
        # minutes past the call, and it went without its line (#547). Such a
        # call's own run is anywhere in the time the call took.
        late = (c.duration_s or 0.0) if c.shared > 1 else 0.0
        for i, r in enumerate(inside):
            if i in used or r.get("cmd") != c.sub:
                continue
            t = ts_to_epoch(r.get("ts"))
            d = start - t if t <= start else max(0.0, t - start - late)
            # The session's own line before one that names nobody, and the
            # nearer of two after that.
            key = (r.get("session") is None, d)
            if d <= slack_s and (best_key is None or key < best_key):
                best, best_key = i, key
        if best is not None:
            used.add(best)
            c.recorded = inside[best]
            if c.exit is None or c.exit == 0:
                c.exit = inside[best].get("exit", c.exit)
    return inside


def runs_by_session(runs: list[dict[str, Any]], inside: list[dict[str, Any]],
                    ids: set[str]) -> dict[str, int]:
    """How the session's runs were told from the rest: by the id they carry,
    by time alone, and how many lines of other sessions were left out."""
    own = sum(1 for r in inside if r.get("session") in ids)
    return {"by_session": own, "by_time": len(inside) - own,
            "other_sessions": sum(1 for r in runs
                                  if r.get("session") not in (None, *ids))}


def log_dirs(session: Session, project: Path | None = None) -> list[Path]:
    """The directories this session's echolot commands were about, each
    once, in the order they came, whether a run log is there or not: where
    the session worked, the one a `cd` took a command into, and the one its
    `-c` named. Read off the commands alone; `run_logs` is what looks.
    """
    base = Path(session.cwd or project or ".")
    out: list[Path] = []
    for c in echolot_calls(session):
        if not c.ran or c.is_help:
            continue
        dirs = [base]
        for _, target in _CD_INTO.findall(c.command):
            here = Path(target).expanduser()
            dirs.append(here if here.is_absolute() else base / here)
        if c.config:
            cfg = Path(c.config.strip("\"'")).expanduser()
            dirs += [(cfg if cfg.is_absolute() else d / cfg).parent for d in dirs]
        for d in dirs:
            if d not in out:
                out.append(d)
    return out


def run_logs(session: Session, project: Path | None = None) -> list[Path]:
    """The run logs besides the project's that this session's commands wrote.

    A line goes to the project its command was about: the directory a
    `cd` took it into, or the one a `-c <dir>/echolot.yml` named
    (`log_dirs`). A session that worked on a copy of the config in a
    directory of its own logged its calls there, in nothing `reflect` read
    (#543). Only logs that exist; every line in them is still matched by
    session and time like the project's own.
    """
    seen: set[Path] = set()
    if project is not None:
        with contextlib.suppress(OSError):
            seen.add((project / LOG_FILE).resolve())
    out: list[Path] = []
    for d in log_dirs(session, project):
        try:
            log = (d / LOG_FILE).resolve()
            if log in seen or not log.is_file():
                continue
        except OSError:
            continue
        seen.add(log)
        out.append(log)
    return out


# ------------------------------------------------------- what reports said

# A call that reads a report back: its file by name, or `echolot report`.
_READS_REPORT = re.compile(r"report\.(?:json|md)\b|(?:^|[\s;&|(])echolot\s+report\b")
# A report bigger than this is not parsed; its size is still reported.
_REPORT_PARSE_MAX = 8 * 1024 * 1024


def _report_on_disk(path: str | None, rec: dict[str, Any]) -> dict[str, Any]:
    """The report a run wrote, if the file is still the one it wrote.

    Every `analyze` writes `.echolot/out/report.json` over the one before, so
    the file there is the last run's: read for an earlier run it would put
    the last round's numbers on the first. The run's own window decides — the
    file was written between the start the log stamped and its end, which the
    recorder measures after the report is in place. Two seconds either side,
    for a start stamped to the second and a filesystem's coarse clock.
    """
    if not path:
        return {"on_disk": "not recorded"}
    p = Path(path)
    try:
        st = p.stat()
    except OSError:
        return {"on_disk": "gone"}
    start = ts_to_epoch(rec.get("ts"))
    end = start + (rec.get("ms") or 0) / 1000.0
    if not start or not (start - 2 <= st.st_mtime <= end + 2):
        return {"on_disk": "a later run's" if st.st_mtime > end else "not this run's"}
    out: dict[str, Any] = {"on_disk": "this run's", "json_bytes": st.st_size}
    with contextlib.suppress(OSError):
        out["md_bytes"] = p.with_suffix(".md").stat().st_size
    if st.st_size <= _REPORT_PARSE_MAX:
        # The report's one reader: a file another version wrote, or one that
        # does not read, says nothing here about its window.
        report = files.read_report(p)
        window = {} if isinstance(report, files.Refusal) else report.get("window") or {}
        if isinstance(window, dict):
            drawn = window.get("drawn")
            if isinstance(drawn, dict) and isinstance(drawn.get("count"), int):
                out["drawn"] = drawn["count"]
            end_anchor = window.get("end_anchor")
            if isinstance(end_anchor, dict) and end_anchor.get("unfinished"):
                out["unfinished"] = str(end_anchor.get("glob") or "the end anchor")
    return out


def size_text(n: int | None) -> str:
    """A file's size the way a person reads it: bytes below a kilobyte."""
    if not n:
        return "—"
    return f"{n} B" if n < 1024 else f"{n / 1024:.0f} KB"


def _count(value: Any) -> int:
    return value if isinstance(value, int) and not isinstance(value, bool) else 0


def reports(session: Session, calls: list[EcholotCall]) -> list[dict[str, Any]]:
    """The reports this session's `analyze` runs built: what each said about
    its own window, how big it was, and how much of it the agent took in.

    An `analyze` that exits 0 counted as a success whatever its header said.
    On one day the costliest events of a session were exactly those: a round
    recorded on a phone that had lost its network drew no frame, an anchor
    that matched nothing turned the window into the whole trace, and `reflect`
    raised nothing for either (#545). Most of what decides it is on the run's
    line in the log, kept for every round: the anchors' matches, markers not
    in the build, runs that were not cold, the frames drawn. The report file
    adds what the log does not carry, and only while it is still that run's.

    `printed` is what the call put into the agent's context; `read_after`
    the calls that read the report back before the agent's next `analyze`.
    Both None when the source holds echolot's calls alone: the run log does
    not know what reached the agent.
    `round_s` is what the round built on it cost: until that next `analyze`,
    or the end of the session.
    """
    analyzes = [c for c in calls if c.sub == "analyze" and c.ran and not c.is_help]
    marks = [c for c in calls if c.sub == "mark" and "--apply" in c.argv and c.ran]
    later = sorted(session.calls, key=lambda x: ts_to_epoch(x.ts))
    agent_seen = session.shows(TOOLS)
    drawn_before: dict[str, int] = {}
    out: list[dict[str, Any]] = []
    for c in analyzes:
        rec = c.recorded or {}
        f = rec.get("facts") if isinstance(rec.get("facts"), dict) else {}
        disk = _report_on_disk(f.get("report") if isinstance(f.get("report"), str) else None,
                               rec) if rec else {"on_disk": "not recorded"}
        drawn = f.get("drawn") if "drawn" in f else disk.get("drawn")
        drawn = drawn if isinstance(drawn, int) and not isinstance(drawn, bool) else None
        t = ts_to_epoch(c.ts)
        said: list[str] = []
        if f.get("start_anchor_matches") == 0:
            said.append("the start anchor matched nothing: the window opened at the trace's start")
        if f.get("end_anchor_matches") == 0:
            said.append("the end anchor matched nothing: the window ran to the trace's end")
        if disk.get("unfinished"):
            said.append(f"`{disk['unfinished']}` never closed: the scenario had not "
                        f"reached its end when the recording stopped")
        if _count(f.get("unbuilt_markers")):
            applied = [m for m in marks if ts_to_epoch(m.ts) < t]
            said.append(f"{f['unbuilt_markers']} marker(s) not in the build on the phone"
                        + (f", after `mark --apply` at {applied[-1].ts[11:19]}"
                           if applied else ""))
        if _count(f.get("not_cold")):
            said.append(f"{f['not_cold']} run(s) of the set were not cold")
        last = drawn_before.get(c.agent)
        if drawn == 0:
            said.append("the app drew no frame in the window: the scenario did not run")
        elif drawn is not None and last and drawn * 10 <= last:
            said.append(f"the app drew {drawn} frame(s), against {last} in the round before")
        if drawn:
            drawn_before[c.agent] = drawn
        nxt = next((a for a in analyzes if a.agent == c.agent and ts_to_epoch(a.ts) > t), None)
        until = ts_to_epoch(nxt.ts) if nxt else ts_to_epoch(session.ended)
        reads = sum(1 for x in later
                    if x.agent == c.agent and t < ts_to_epoch(x.ts) <= until
                    and _READS_REPORT.search(" ".join(filter(None, (x.command, x.path, x.code)))))
        out.append({
            "ts": c.ts, "agent": c.agent, "argv": c.argv[:120],
            "exit": c.exit, "recorded": bool(rec), "said": said,
            "drawn": drawn, "window_ms": f.get("window_ms"),
            "printed": c.output_chars if agent_seen else None,
            "read_after": reads if agent_seen else None,
            "round_s": round(until - t) if until and until > t else None,
            **disk,
        })
    return out


# How long a passing self-check in the run log answers for the environment.
# `echolot` prints "doctor 15m ago, passed" and its `next` sends nobody back
# to doctor after one: a session that followed it was doing what it was told.
DOCTOR_FRESH_S = 24 * 3600


def _self_check(run: dict[str, Any]) -> bool:
    """A doctor, or the self-check `init` runs — its facts carry `checks`,
    and `status` reads it as the last doctor the same way."""
    return run.get("cmd") == "doctor" or "checks" in (run.get("facts") or {})


def prior_doctor(calls: list[EcholotCall], runs: list[dict[str, Any]]
                 ) -> dict[str, Any] | None:
    """The run log's last self-check before the session's first analyze.

    The transcript only has the doctors this session ran. The project's run
    log has the one `echolot` reported a quarter of an hour earlier, and
    whether it passed; looking in the transcript alone, three sessions of
    one day were each warned for skipping a doctor their own `next` had not
    asked for (#544). None when the log holds none before that analyze.
    """
    analyzes = sorted((c for c in calls if c.sub == "analyze" and not c.is_help and c.ran),
                      key=lambda c: ts_to_epoch(c.ts))
    if not analyzes:
        return None
    first = ts_to_epoch(analyzes[0].ts)
    before = [r for r in runs if _self_check(r) and 0 < ts_to_epoch(r.get("ts")) <= first]
    if not before:
        return None
    last = max(before, key=lambda r: ts_to_epoch(r.get("ts")))
    failed = (last.get("facts") or {}).get("failed")
    analyze_version = (analyzes[0].recorded or {}).get("version")
    return {
        "ts": last.get("ts"),
        "cmd": last.get("cmd"),
        "age_s": round(first - ts_to_epoch(last.get("ts"))),
        "exit": last.get("exit"),
        "passed": last.get("exit") == 0 and not failed,
        # What it failed on, for the advice to name (#547).
        "failed": [str(x) for x in failed] if isinstance(failed, list) else [],
        "version": last.get("version"),
        # Unknown is no mismatch: a transcript call the log did not match.
        "same_version": (analyze_version is None or last.get("version") is None
                         or analyze_version == last.get("version")),
    }


# The commands that read the config the protocol checks are about.
CONFIG_SUBS = ("analyze", "calibrate", "collect", "names")


def session_configs(session: Session, runs: list[dict[str, Any]],
                    base: Path | None = None) -> list[dict[str, Any]]:
    """The configs this session's own commands read: a path each, and the
    hashes the run log stamped on them.

    From each call's own run-log line where it has one: the path as typed and
    the directory it ran in, which is where that path starts. Without one,
    the call's own `-c`, or the default, from the session's directory. Every
    run of the session's window would bring in another session's runs
    working beside it on the same project.
    """
    calls = echolot_calls(session)
    window = None
    if session.started and session.ended:
        window = (ts_to_epoch(session.started), ts_to_epoch(session.ended))
    match_runs(calls, runs, window, ids=session_ids(session))
    found: dict[str, list[str]] = {}
    for c in calls:
        if c.sub not in CONFIG_SUBS or c.is_help or not c.ran:
            continue
        rec = c.recorded or {}
        stamp = rec.get("config") or {}
        if stamp.get("path"):
            raw, where, sha = str(stamp["path"]), rec.get("cwd"), stamp.get("sha")
        else:
            raw = (c.config or "echolot.yml").strip("\"'")
            where, sha = None, None
        p = Path(raw).expanduser()
        if not p.is_absolute():
            p = Path(where or session.cwd or base or ".") / p
        shas = found.setdefault(str(p.resolve()), [])
        if sha and sha not in shas:
            shas.append(sha)
    return [{"path": p, "shas": s} for p, s in found.items()]


# ------------------------------------------------------- the trace itself

# What reads a file's bytes when handed one. `cp`, `mv`, `ls`, `du`, `md5`
# and `stat` take the file without reading it as a trace and are left out.
_BYTE_READERS = {"strings", "xxd", "hexdump", "od", "head", "tail", "cat", "less", "more",
                 "base64", "grep", "egrep", "fgrep", "zgrep", "rg", "protoc"}
_INTERPRETERS = re.compile(r"^(?:python[\d.]*|node|deno|bun|ruby|perl|bash|sh|zsh)$")
_PY_OPENS_TRACE = re.compile(r"\bopen\([^)]*\.(?:perfetto-trace|pftrace)\b", re.S)
_HEREDOC_HEAD = re.compile(r"<<-?\s*(['\"]?)([A-Za-z_][A-Za-z0-9_]*)\1")
_WRITE_TARGET = re.compile(r"(?:>>?|\btee\s+(?:-a\s+)?)\s*[\"']?([^\s\"';&|<>]+)")


def opens_trace(code: str) -> bool:
    """Code that opens a trace: trace_processor's API, or python's `open`
    on a trace file."""
    return bool(RE_TRACE_OPEN.search(code) or _PY_OPENS_TRACE.search(code))


def _heredocs(command: str) -> list[tuple[str, str]]:
    """Each heredoc of a command: the line it starts on, and its body."""
    from .model import _HEREDOC
    out = []
    for m in _HEREDOC.finditer(command):
        line = command[command.rfind("\n", 0, m.start()) + 1:m.start()]
        rest = m.group(0).partition("\n")[2]
        out.append((line, rest.rsplit("\n", 1)[0] if "\n" in rest else ""))
    return out


# A string literal, of python or of a shell line: triple-quoted, or on one line.
_SQL_STRING = re.compile(
    r'"""(.*?)"""'
    r"|'''(.*?)'''"
    r'|"((?:[^"\\\n]|\\.)*)"'
    r"|'((?:[^'\\\n]|\\.)*)'", re.S)
_SQL_SOURCE = re.compile(r"\b(?:from|join)\s+([A-Za-z_][A-Za-z0-9_]*)\b(?!\s*[.(])", re.I)
_SQL_SELECT = re.compile(r"\bselect\b", re.I)


def sql_tables(code: str) -> list[str]:
    """The tables a script's queries read: what follows `from` and `join` in
    a string that holds a `select`. What the agent went looking for in the
    trace, which is the view echolot did not give it (#547). Strings only: a
    python `from x import y`, and a comment saying where a number came from,
    are no query."""
    out: list[str] = []
    for m in _SQL_STRING.finditer(code or ""):
        text = next((g for g in m.groups() if g is not None), "")
        if not _SQL_SELECT.search(text):
            continue
        for name in _SQL_SOURCE.findall(text):
            if name.lower() not in ("select", "where") and name not in out:
                out.append(name)
    return out


def trace_reads(session: Session) -> list[dict[str, Any]]:
    """Every time a shell line read a trace without echolot, and how.

    `trace_processor_shell` run on one; python handed code that opens one,
    with `-c` or through a heredoc; a script written in the session — by
    Write or a heredoc — that opens one, then run; a tool that reads the
    file's bytes, `strings` among them. A word anywhere on the line is not
    enough: `ls ~/.local/pipx/…/perfetto/trace_processor` fired, and the
    four `python -I verify*.py` that did open the traces went unseen, their
    code having gone in through a heredoc the line's reader strips (#529).

    `queried` names the tables the code's queries read, where it shows them.
    """
    written: dict[str, str] = {}      # a script's file name → its code
    rows = []

    def row(c: Call, how: str, code: str) -> dict[str, Any]:
        out = {"ts": c.ts, "agent": c.agent, "how": how, "command": c.shell[:120], "id": c.id}
        tables = sql_tables(code)
        if tables:
            out["queried"] = ", ".join(tables)
        return out

    for c in sorted(session.calls, key=lambda x: ts_to_epoch(x.ts)):
        if c.tool in ("Write", "Edit", "MultiEdit") and c.path:
            inp = c.input or {}
            text = str(inp.get("content") or inp.get("new_string") or "")
            if opens_trace(text):
                written[Path(c.path).name] = text
            continue
        if c.command is None:
            continue
        for first, body in _heredocs(c.command):
            if not opens_trace(body):
                continue
            target = _WRITE_TARGET.search(first)
            runs_it = any(_INTERPRETERS.match(shell.name(cmd.words[h].value))
                          for cmd, h, _ in shell.runs(first))
            if target and not runs_it:
                written[Path(target.group(1)).name] = body
            elif runs_it:
                rows.append(row(c, "code through a heredoc", body))
        for cmd, h, _ in shell.runs(c.shell):
            words = [w.value for w in cmd.words]
            prog, args = shell.name(words[h]), words[h + 1:]
            how = None
            code = ""
            if prog == "echolot":
                continue
            if prog.startswith("trace_processor"):
                how, code = prog, c.shell
            elif prog.startswith("python") and "-c" in args \
                    and args.index("-c") + 1 < len(args) and opens_trace(args[args.index("-c") + 1]):
                how, code = "python -c", args[args.index("-c") + 1]
            elif prog in written or (_INTERPRETERS.match(prog)
                                     and any(Path(a).name in written for a in args)):
                script = prog if prog in written else next(
                    Path(a).name for a in args if Path(a).name in written)
                how, code = f"ran {script}, written to open the trace", written[script]
            elif prog in _BYTE_READERS and any(RE_TRACE_LITERAL.search(a) for a in args):
                how = f"{prog} on the trace file"
            if how:
                rows.append(row(c, how, code))
                break
    return rows


# ------------------------------------------------------------ config writes

_COPIES = {"cp", "mv", "install", "rsync", "ditto"}
_IN_PLACE = re.compile(r"^-[a-zA-Z]*i")


def _is_project_file(path: str, name: str, cwd: str | None) -> bool:
    """Whether a path, as written in the session, is the project's own file
    of that name — the one beside the session's working directory."""
    p = path.strip("\"'")
    if Path(p).name != name:
        return False
    if not cwd:
        return True
    p = p.replace("${PWD}", cwd).replace("$PWD", cwd)
    full = Path(p).expanduser()
    if not full.is_absolute():
        full = Path(cwd) / full
    return os.path.normpath(full) == os.path.normpath(Path(cwd) / name)


def _write_targets(command: str, name: str) -> list[str]:
    """The paths a shell line writes, as far as it shows them: redirects,
    a copy's destination (a directory taking the copied file's name), and
    what `tee` and an in-place `sed`/`perl` edit."""
    out = [m.group(1) for m in _WRITE_TARGET.finditer(command)]
    for cmd, h, _ in shell.runs(strip_heredocs(command)):
        words = [w.value for w in cmd.words]
        prog, args = shell.name(words[h]), [a for a in words[h + 1:] if not a.startswith("-")]
        if prog in _COPIES and len(args) >= 2:
            dest = args[-1]
            if Path(dest).name != name and any(Path(a).name == name for a in args[:-1]):
                dest = str(Path(dest) / name)
            out.append(dest)
        elif prog == "tee":
            out += args
        elif prog in ("sed", "perl") and any(_IN_PLACE.match(w) for w in words[h + 1:]):
            out += [a for a in args if Path(a).name == name]
    return out


def config_writes(session: Session, names: tuple[str, ...] = ("echolot.yml", "local.yml")
                  ) -> list[dict[str, Any]]:
    """Every time the project config was written — by a tool or from the shell.

    Write/Edit on the file is the obvious way; agents also do it with a
    python heredoc, `sed -i`, or a redirect, and that used to be invisible.
    Each entry: ts, agent, file, tool ("Bash" for the shell), text — the new
    content or the command, for whoever wants to look for detector keys — and
    `before`, the text an Edit replaced. Only an Edit has one: a Write and a
    shell redirect say what the file will hold and nothing about what it held,
    which is why a reader of these entries cannot tell a changed threshold
    from an untouched one on the write alone.
    """
    out = []
    cwd = session.cwd
    for c in session.calls:
        if c.tool in ("Edit", "Write", "MultiEdit") and c.path \
                and any(_is_project_file(c.path, n, cwd) for n in names):
            inp = c.input or {}
            out.append({"ts": c.ts, "agent": c.agent, "file": Path(c.path).name,
                        "tool": c.tool,
                        "text": str(inp.get("new_string") or inp.get("content") or ""),
                        "before": str(inp.get("old_string") or "")})
            continue
        if c.command is not None:
            for name in names:
                if not writes_file(c.command, name):
                    continue
                # The project's own file, not a copy of it elsewhere: two
                # "shell wrote echolot.yml" were copies in another
                # directory (#529). Python writing a path from a variable
                # shows no target, and then the file's mentions speak.
                targets = _write_targets(c.command, name) or re.findall(
                    r"[\w./~${}-]*" + re.escape(name) + r"(?![\w.-])", c.command)
                if any(_is_project_file(t, name, cwd) for t in targets):
                    out.append({"ts": c.ts, "agent": c.agent, "file": name,
                                "tool": c.tool, "text": c.command, "before": ""})
                    break
    out.sort(key=lambda e: ts_to_epoch(e["ts"]))
    return out


# --------------------------------------------------------------- milestones

def _mark(ts: str, label: str, agent: str, detail: str = "") -> dict[str, Any]:
    return {"ts": ts, "label": label, "agent": agent, "detail": detail}


def milestones(session: Session, calls: list[EcholotCall],
               prefix: str = DEFAULT_PREFIX) -> list[dict[str, Any]]:
    marks: list[dict[str, Any]] = []
    for t in session.turns:
        if t.kind == "slash":
            marks.append(_mark(t.ts, f"slash {t.command}", t.agent, t.args or ""))
        elif t.kind == "interrupt":
            marks.append(_mark(t.ts, "user interrupted", t.agent))
    firsts: dict[str, EcholotCall] = {}
    for c in calls:
        firsts.setdefault(c.sub, c)
    for sub, c in firsts.items():
        marks.append(_mark(c.ts, f"first echolot {sub}", c.agent, c.argv[:80]))
    for a in session.asks:
        marks.append(_mark(a.ts, "asked the human", a.agent, a.question[:80]))
    for w in config_writes(session):
        how = w["tool"] if w["tool"] in ("Edit", "Write", "MultiEdit") else "shell wrote"
        marks.append(_mark(w["ts"], f"{how} {w['file']}", w["agent"]))
    for s in session.subagents:
        marks.append(_mark(s.started or "", f"agent {s.type or '?'} launched",
                           MAIN, s.description or ""))
        if s.ended:
            marks.append(_mark(s.ended, f"agent {s.type or '?'} finished", MAIN))
    # The first marker by time, under the config's prefix. Calls are stored
    # main context first, so the first in storage order was a later
    # main-context marker before an earlier subagent one; and `AGENTTMP_`
    # alone missed every project with a prefix of its own.
    added = [_mark(c.ts, "temporary instrumentation added", c.agent, short_path(c.path))
             for c in session.calls
             if c.tool in ("Edit", "Write") and _has_prefix_added(c, prefix)]
    added += [_mark(e["ts"], "temporary instrumentation added (shell)", e["agent"],
                    ", ".join(short_path(f) for f in e["files"][:2]))
              for e in shell_edits(session, prefix)]
    if added:
        marks.append(min(added, key=lambda m: ts_to_epoch(m["ts"])))
    marks.sort(key=lambda m: ts_to_epoch(m["ts"]))
    return marks


def short_path(path: str | None, keep: int = 3) -> str:
    """The last `keep` parts of a path, as a fact or a signal names a file."""
    if not path:
        return ""
    return "/".join(Path(path).parts[-keep:])


def describe(c: Call, limit: int = 80) -> str:
    """`tool: what` — the command, the path, or the first string argument."""
    what = c.command or c.path
    if not what:
        inp = c.input or {}
        for key in ("description", "prompt", "code", "query", "skill", "url"):
            if isinstance(inp.get(key), str) and inp[key]:
                what = inp[key]
                break
        else:
            what = next((v for v in inp.values() if isinstance(v, str) and v), "")
    return f"{c.tool}: {' '.join(str(what).split())[:limit]}"


# --------------------------------------------------------------------- hunt

# The commands of one shell line, in the order they run.
SEGMENT = re.compile(r"\n|;|&&|\|\||\|")


def runs_guide(command: str, topic: str | None = None) -> str | None:
    """The topic of an `echolot guide` this line runs — "" for the overview —
    or None when it runs none; with `topic`, only that one."""
    for m in RE_ECHOLOT.finditer(command):
        if m.group(1) == "guide":
            words = m.group(2).split()
            found = words[0] if words and not words[0].startswith("-") else ""
            if topic is None or found == topic:
                return found
    return None


def runs_analyze(command: str) -> bool:
    return any(m.group(1) == "analyze" for m in RE_ECHOLOT.finditer(command))


def hunt_agents(session: Session) -> list[SubAgent]:
    """The subagents that ran the hunt's loop, and none of the others.

    Every Agent call is a subagent, and an Explore helper that read twelve
    sources was taken for a hunt: told its conclusion lacked all eight
    fields and its brief the traces, and warned for reading code, which was
    its job. The type alone does not tell: the plugin ships no
    `perf-hunter`, and its hunt skill hands the loop to a subagent of
    whatever type the host picks. That subagent runs `echolot guide loop`
    first, which is how the Codex reader already knew it.
    """
    return [s for s in session.subagents
            if s.type == "perf-hunter"
            or any(runs_guide(c.shell, "loop") is not None
                   for c in session.bash(f"sub:{s.id}"))]


def hunts(session: Session, cfg: Config | None) -> list[dict[str, Any]]:
    """One entry per run of the hunt's loop: rounds, tools, tokens, conclusion."""
    out = []
    # From the commands without their heredoc bodies, and the analyzes from
    # the calls themselves: a note whose body mentioned `echolot collect`
    # and `echolot analyze` counted as both and opened rounds, and so did
    # `echolot analyze --help`.
    real = {(c.ts, c.agent) for c in echolot_calls(session)
            if c.sub == "analyze" and not c.is_help and c.ran}
    for s in hunt_agents(session):
        label = f"sub:{s.id}"
        calls = session.calls_of(label)
        bash = session.bash(label)
        analyzes = [c for c in bash if (c.ts, c.agent) in real]
        rerecords = [c for c in bash if RE_RE_RECORD.search(c.shell)]
        # A round is an analyze that follows a re-record; the first analyze
        # opens round one. Ordering by time, per protocol, and within a line
        # by the order its commands run: `echolot collect … && echolot
        # analyze …` is a whole round, and taking the line as a re-record
        # alone counted a hunt written that way as no rounds at all.
        rounds = 0
        seen_record = False
        for c in sorted(bash, key=lambda x: ts_to_epoch(x.ts)):
            for seg in SEGMENT.split(c.shell):
                if RE_RE_RECORD.search(seg):
                    seen_record = True
                elif (runs_analyze(seg) and not RE_HELP_FLAG.search(seg)
                      and (c.ts, c.agent) in real and (rounds == 0 or seen_record)):
                    rounds += 1
                    seen_record = False
        tools: dict[str, int] = {}
        for c in calls:
            tools[c.tool] = tools.get(c.tool, 0) + 1
        fields_present = {
            k: bool(p.search(s.final_text or "")) for k, p in _CONCLUSION_HEADINGS.items()
        }
        dur = None
        if s.started and s.ended:
            dur = round(ts_to_epoch(s.ended) - ts_to_epoch(s.started))
        out.append({
            "id": s.id,
            "type": s.type,
            "description": s.description,
            "started": s.started,
            "ended": s.ended,
            "duration_s": dur,
            "prompt_chars": len(s.prompt),
            "prompt_head": s.prompt[:400],
            # Not judged where the source does not carry the brief.
            "prompt_mentions": (_prompt_mentions(s.prompt)
                                if session.shows("briefs") else None),
            "rounds": rounds,
            "max_rounds": (cfg.written(MAX_ROUNDS) if cfg else None),
            "analyze_calls": len(analyzes),
            "re_records": len(rerecords),
            "tools": tools,
            "usage": asdict(s.usage),
            "window": window_mix(session, label,
                                 cfg.temp_prefix if cfg else DEFAULT_PREFIX),
            "thinking_blocks": s.thinking_blocks,
            "conclusion_fields": fields_present,
            "confidence": confidence(s.final_text),
            "final_text": s.final_text,
            "has_transcript": bool(s.source),
        })
    return out


def _prompt_mentions(prompt: str) -> dict[str, bool]:
    """The three things echolot-hunt.md says to pass down.

    Read off the values, not the brief's own labels: the template always
    carries `Traces:` and `Regressed:`, and its placeholders mention
    `.echolot/traces`, so a brief sent unfilled passed both. A `<…>` left in
    is no value. And the change is given when anything follows `after`,
    `unknown` included, which is what the template asks for.
    """
    p = re.sub(r"<[^<>\n]*>", " ", prompt or "")
    bare = re.sub(r"(?im)^\s*(?:traces|regressed)\s*:", " ", p)
    return {
        "traces": bool(RE_TRACE_LITERAL.search(p) or re.search(r"\btraces?\b|трейс", bare, re.I)),
        "regression": bool(re.search(
            r"было|стало|regress|was\b.*\bnow\b|просел|P9\d|\d+\s*(?:ms|мс|s|с)\b", bare, re.I)),
        "since_change": bool(re.search(
            r"после\s+(?:какого|коммит|измен)|after\s+(?:which|the)\s+(?:change|commit)|"
            r"since\s+commit|\bcommit\b|\bPR\b|\bMR\b|\bafter[ \t]+[\w\"'«]|\bunknown\b",
            p, re.I)),
    }


# --------------------------------------------------------------------- cost

_SOURCE_FILE = re.compile(r"\.(?:kt|java|kts|xml|toml|properties|gradle|json|proto)\b|/src/")
_READ_VERB = re.compile(r"(?:^|[\s;&|(])(?:cat|sed\s+-n|head|tail|grep|rg|find|ls|wc|awk|less)\b")
_BUILD = re.compile(r"gradlew|\badb\s|\bsleep\s+\d|emulator\b")
_REPORT = re.compile(r"report\.(?:json|md)|\.echolot/out/")

ACTIVITIES = ("echolot", "report reading", "source reading",
              "instrumentation edit", "source edit", "build/device", "other")


def activity_of(c: Call, prefix: str = DEFAULT_PREFIX) -> str:
    """What one tool call was for — the buckets the window is split by.

    Deliberately coarse; the question it answers is "did the agent reason
    over the report or go read the app by hand", and for that a handful of
    buckets is enough. `echolot` wins over everything else in the same
    command, so a `names … | grep` is echolot, not reading.
    """
    if c.tool in ("Read",):
        p = c.path or ""
        if _REPORT.search(p):
            return "report reading"
        return "source reading" if _SOURCE_FILE.search(p) else "other"
    if c.tool in ("Edit", "Write", "MultiEdit"):
        # Instrumentation is what carries the prefix. Any source edit used to
        # count — a saved note, a build.gradle, the fix itself — and ended
        # the reads counted before the first marker early.
        inp = c.input or {}
        if any(prefix in str(inp.get(k) or "") for k in ("new_string", "old_string", "content")):
            return "instrumentation edit"
        return "source edit" if c.path and _SOURCE_FILE.search(c.path) else "other"
    cmd = c.command
    if cmd is None:
        return "other"
    if RE_ECHOLOT.search(strip_heredocs(cmd)):
        return "echolot"
    if _REPORT.search(cmd):
        return "report reading"
    if prefix in cmd and (_PY_WRITES.search(cmd) or _EDIT_VERB.search(cmd)):
        return "instrumentation edit"
    if _BUILD.search(cmd):
        return "build/device"
    if _SOURCE_FILE.search(cmd) and _READ_VERB.search(cmd):
        return "source reading"
    return "other"


def window_mix(session: Session, agent: str, prefix: str = DEFAULT_PREFIX) -> dict[str, Any]:
    """What fed one agent's window, by activity: calls and tool-output chars.

    Characters are what the transcript has exactly; tokens are roughly a
    quarter of that for code and English, and the report says so rather
    than pretending to know. `first_edit_ts` lets a signal separate reading
    done to decide where to instrument from reading done instead of it.
    """
    mix: dict[str, dict[str, int]] = {a: {"calls": 0, "chars": 0} for a in ACTIVITIES}
    calls = sorted(session.calls_of(agent), key=lambda c: ts_to_epoch(c.ts))
    first_edit = None
    reads_before_edit = 0
    for c in calls:
        a = activity_of(c, prefix)
        mix[a]["calls"] += 1
        mix[a]["chars"] += c.output_chars
        if a == "instrumentation edit" and first_edit is None:
            first_edit = c.ts
        if a == "source reading" and first_edit is None:
            reads_before_edit += 1
    total = sum(v["chars"] for v in mix.values())
    for v in mix.values():
        v["share"] = round(100 * v["chars"] / total) if total else 0
    return {
        "by_activity": {a: v for a, v in mix.items() if v["calls"]},
        "total_chars": total,
        "source_reads_before_first_edit": reads_before_edit,
        "first_edit_ts": first_edit,
    }


def cost(session: Session) -> dict[str, Any]:
    tools_main: dict[str, int] = {}
    tools_sub: dict[str, int] = {}
    for c in session.calls:
        target = tools_main if c.agent == MAIN else tools_sub
        target[c.tool] = target.get(c.tool, 0) + 1
    sub_usage = {"input": 0, "cache_read": 0, "cache_create": 0, "output": 0,
                 "messages": 0}
    for s in session.subagents:
        for k in sub_usage:
            sub_usage[k] += getattr(s.usage, k)
    total_output_chars = sum(c.output_chars for c in session.calls)
    return {
        "duration_s": (round(session.duration_s()) if session.duration_s() else None),
        "usage_main": asdict(session.usage),
        "usage_subagents": sub_usage,
        "window_main": window_mix(session, MAIN),
        "tools_main": dict(sorted(tools_main.items(), key=lambda kv: -kv[1])),
        "tools_subagents": dict(sorted(tools_sub.items(), key=lambda kv: -kv[1])),
        "thinking_blocks_main": session.thinking_blocks,
        "tool_output_chars": total_output_chars,
        # The human's turns: a subagent's brief is a user row in its own
        # transcript, and counted, every subagent added one.
        "user_turns": sum(1 for t in session.turns
                          if t.role == "user" and t.kind == "text" and t.agent == MAIN),
        "asks": len(session.asks),
    }


def top_outputs(session: Session, n: int = 5) -> list[dict[str, Any]]:
    ranked = sorted(session.calls, key=lambda c: -c.output_chars)[:n]
    known = verbs()
    # Whose output it was, from the command without its heredoc bodies:
    # echolot named in a note being written is not echolot running.
    return [{
        "chars": c.output_chars, "tool": c.tool, "agent": c.agent,
        "what": (c.shell if c.command is not None else (c.path or ""))[:120],
        "echolot": c.command is not None and any(
            is_invocation(m.group(1), known) for m in RE_ECHOLOT.finditer(c.shell)),
    } for c in ranked if c.output_chars]


# ------------------------------------------------------- instrumentation

def _has_prefix_added(c: Call, prefix: str = DEFAULT_PREFIX) -> bool:
    inp = c.input or {}
    new = str(inp.get("new_string") or inp.get("content") or "")
    old = str(inp.get("old_string") or "")
    return prefix in new and prefix not in old


# A path may start with `/`: an absolute one is made relative to the
# session's directory below. Refused after a `/`, it gave no file at all.
_SRC_PATH = re.compile(r"(?<![\w.-])(/?(?:[\w.-]+/)*[\w.-]+\.(?:kt|java|kts))\b")
_CD_INTO = re.compile(r"(?:^|[\s;&|])cd\s+([\"']?)([^\s;&|\"']+)\1")
_EDIT_VERB = re.compile(r"(?:^|[\s;&|(])(?:sed\s+-[a-zA-Z]*i|perl\s+-[a-zA-Z]*i)\b")


def shell_edits(session: Session, prefix: str) -> list[dict[str, Any]]:
    """Source edits made through the shell that mention the prefix.

    A python heredoc with `open(path, 'w').write(...)`, a `sed -i`: the
    perf-hunter is given Edit, and still writes files this way — 45 Bash
    calls, zero Edit, in one session, and the whole "Temporary
    instrumentation" section went missing. Which files: every .kt/.java
    path in the command, made relative to a leading `cd`. Whether the prefix
    was added or removed cannot be told from an edit helper's arguments;
    the grep after the last edit settles that.
    """
    out = []
    for c in session.bash():
        cmd = c.command or ""
        if prefix not in cmd:
            continue
        if not (_PY_WRITES.search(cmd) or _EDIT_VERB.search(cmd)):
            continue
        base = ""
        m = _CD_INTO.search(cmd)
        if m:
            base = m.group(2)
        files = []
        for p in dict.fromkeys(_SRC_PATH.findall(cmd)):
            rel = p if p.startswith("/") or not base else base.rstrip("/") + "/" + p
            rel = _relative(rel, session.cwd)
            if _is_source(rel) and rel not in files:
                files.append(rel)
        out.append({"ts": c.ts, "agent": c.agent, "files": files,
                    "command": cmd[:200]})
    return out


_LABEL = re.compile(r"^\s*(?:[=\-#*]{2,}|\[.*\]\s*$)")
_HIT = re.compile(r"^[^\s:]+\.\w+(?::\d+)?:")
_CLEAN = re.compile(r"exit=1\b|\(1 = clean\)|\bclean\b|no matches|nothing found", re.IGNORECASE)
# The exit code a command printed after a label: `exit: 1`, `exit code=0`.
_EXIT_LABEL = re.compile(r"\bexit(?:\s+code)?\s*[:=]\s*(\d+)\s*$", re.IGNORECASE)
_PATH_LINE = re.compile(r"^[^\s:]+\.\w+$")


def _marked(line: str, prefix: str) -> bool:
    """A line of grep's output that is a temporary marker: the prefix, or the
    tag. The grep the agent texts give looks for both, and the line
    `--remove` leaves carries only the tag (#749)."""
    return prefix in line or TAG.removeprefix("// ") in line


def _grep_verdict(output: str, prefix: str, command: str = "") -> bool | None:
    """What the cleanup grep found: True = nothing, False = still there.

    `grep -rn PREFIX … | wc -l` → "0"; an `echo "label: $(… | wc -l)"` →
    ends with ": 0"; a bare grep with no matches exits 1 and prints nothing;
    a match prints the line — `path:line:text`, prefix and all.

    The agent's own labels are not hits. On a real hunt the last grep was
    wrapped as `echo "=== AGENTTMP_ in sources ==="; grep …; echo "exit=$?
    (1 = clean)"`, the tree was clean, and the verdict read the prefix off
    the label and said the marker was still there. A hit is a line shaped
    like grep's output, and a label line is dropped before anything is read.
    """
    lines = [ln for ln in output.splitlines() if ln.strip()]
    if lines and lines[0].startswith("Exit code"):
        lines = lines[1:]
    lines = [ln for ln in lines if not _LABEL.match(ln)]
    if not lines:
        return True
    # `$?` printed after a label is grep's exit code: 1 is nothing found,
    # 0 a match. Read as a count, `exit: 1` said the marker was still there.
    code = next((m for ln in reversed(lines) if (m := _EXIT_LABEL.search(ln))), None)
    if code is not None:
        return code.group(1) == "1"
    # `grep -l` prints the files that still hold it, and a bare path is
    # neither a `path:line:` hit nor a line with the prefix in it.
    if re.search(r"\bgrep\s+(?:-\w*l\w*\b|.*\s-\w*l\w*\b)", command) \
            and any(_PATH_LINE.match(ln.strip()) for ln in lines):
        return False
    first = lines[0].strip()
    m = re.search(r"(?:^|[\s:])(\d+)\s*$", first)
    if m and not _HIT.match(first):
        return int(m.group(1)) == 0
    if any(_HIT.match(ln.strip()) and _marked(ln, prefix) for ln in lines):
        return False
    if any(_CLEAN.search(ln) for ln in lines):
        return True
    if not any(_marked(ln, prefix) for ln in lines):
        return True
    return None


def tree_check(project: Path | None, prefix: str, allowed: list[str]) -> dict[str, Any]:
    """Whether the source tree carries temporary markers now — read, not inferred.

    The transcript says what the agent checked; this says what is there.
    A `git checkout` that restored a file leaves no edit the transcript can
    balance, and a grep wrapped in labels can be misread. The tree cannot.

    The count is `mark.Markers.leftovers`, the one `hunt`, `status`, the
    page and `mark --remove` read (#829): the whole tree, and a line tagged
    `echolot:mark` with no prefix on it as well as the prefix. This walked
    only the allowed roots and looked for the prefix alone, so a marker
    the agent put outside them (#838) and the `endSection()` wrap
    `--remove` leaves (#749) read as a clean tree. `outside` is the files
    of these outside `allowed`, and `kept` the tagged lines that go by hand.
    """
    if project is None or not Path(project).is_dir():
        return {"checked": False, "files": []}
    left = Markers(Path(project), prefix, allowed).leftovers()
    return {"checked": True, "files": left["places"], "kept": left["kept"],
            "outside": left["outside"]}


def instrumentation(session: Session, cfg: Config | None,
                    project: Path | None = None) -> dict[str, Any]:
    prefix = cfg.temp_prefix if cfg else DEFAULT_PREFIX
    allowed = cfg.allowed if cfg else []
    markers = Markers(project or Path("."), prefix, allowed)
    per_file: dict[str, dict[str, int]] = {}
    unprefixed: list[dict[str, Any]] = []
    outside: list[dict[str, Any]] = []
    for c in session.edits():
        if not c.path:
            continue
        rel = _relative(c.path, session.cwd)
        inp = c.input or {}
        new = str(inp.get("new_string") or inp.get("content") or "")
        old = str(inp.get("old_string") or "")
        entry = per_file.setdefault(rel, {"added": 0, "removed": 0, "shell": 0})
        if prefix in new and prefix not in old:
            entry["added"] += 1
        elif prefix in old and prefix not in new:
            entry["removed"] += 1
        # A tracing call inserted without the prefix: cleanup by grep will
        # miss it.
        if _TRACE_CALL.search(new) and prefix not in new and not _TRACE_CALL.search(old):
            unprefixed.append({"ts": c.ts, "file": rel, "agent": c.agent})
        # `allowed` governs the agent's temporary instrumentation. A fix the
        # human asked for in the main context is a different matter, so only
        # subagent edits and prefixed edits are held against the list.
        temporary = prefix in new or prefix in old
        if _is_source(rel) and not markers.allowed(rel) \
                and (c.agent != MAIN or temporary):
            outside.append({"ts": c.ts, "file": rel, "agent": c.agent,
                            "temporary": temporary, "id": c.id})
    # Edits made through the shell: counted per file, direction unknown.
    shell = shell_edits(session, prefix)
    for e in shell:
        for rel in e["files"]:
            entry = per_file.setdefault(rel, {"added": 0, "removed": 0, "shell": 0})
            entry["shell"] += 1
            if _is_source(rel) and not markers.allowed(rel):
                outside.append({"ts": e["ts"], "file": rel, "agent": e["agent"],
                                "temporary": True})
    touched = {f: v for f, v in per_file.items()
               if v["added"] or v["removed"] or v["shell"]}
    outside.sort(key=lambda r: ts_to_epoch(r["ts"]))
    # The cleanup grep must follow the last edit that touched the prefix —
    # not the last edit of the session, which may be a fix made much later.
    last_edit = max(
        [ts_to_epoch(c.ts) for c in session.edits()
         if prefix in str((c.input or {}).get("new_string", ""))
         or prefix in str((c.input or {}).get("old_string", ""))
         or prefix in str((c.input or {}).get("content", ""))]
        + [ts_to_epoch(e["ts"]) for e in shell],
        default=0.0)
    def is_grep(c: Call) -> bool:
        cmd = c.command or ""
        if "grep" not in cmd or prefix not in cmd or _PY_WRITES.search(cmd):
            return False
        # `echolot names … | grep AGENTTMP_` reads the trace, not the tree:
        # it was counted as the cleanup grep on a real hunt, and its rows
        # of marker names read as markers left in the sources. Judged per
        # pipeline, and only an echolot invocation piped into the grep: the
        # word anywhere before it dropped `cat echolot.yml; grep -rn …` and
        # `echolot mark --remove; grep -rn …`, the cleanup itself.
        known = verbs()
        for pipeline in re.split(r"\n|;|&&|\|\|", c.shell):
            stages = pipeline.split("|")
            for i, stage in enumerate(stages):
                if "grep" in stage and prefix in stage and not any(
                        is_invocation(m.group(1), known)
                        for before in stages[:i] for m in RE_ECHOLOT.finditer(before)):
                    return True
        return False
    # Calls are stored main-first, then subagents: sort by time, the verdict
    # is the latest grep's.
    final_grep = sorted((c for c in session.bash()
                         if is_grep(c) and ts_to_epoch(c.ts) >= last_edit),
                        key=lambda c: ts_to_epoch(c.ts))
    verdict = (_grep_verdict(final_grep[-1].output_head or "", prefix,
                             final_grep[-1].shell) if final_grep else None)
    # Read off the tree only when the session touched instrumentation: a
    # walk over a checkout is not free, and a session with no marker in it
    # has nothing to be checked for.
    tree = tree_check(project, prefix, allowed) if touched else {"checked": False, "files": []}
    return {
        "prefix": prefix,
        "allowed": allowed,
        "files": touched,
        "tree": tree,
        # Balance is judged on tool edits only; a file edited through the
        # shell has no direction to balance, the grep verdict speaks for it.
        "unbalanced": {f: v for f, v in touched.items()
                       if v["added"] != v["removed"] and not v["shell"]},
        "shell_edits": len(shell),
        "unprefixed_trace_calls": unprefixed,
        "edits_outside_allowed": outside,
        "cleanup_grep_after_last_edit": len(final_grep),
        "cleanup_grep_clean": verdict,
        "grep_calls_total": sum(1 for c in session.bash() if is_grep(c)),
    }


def _relative(path: str, cwd: str | None) -> str:
    if cwd and path.startswith(cwd.rstrip("/") + "/"):
        return path[len(cwd.rstrip("/")) + 1:]
    return path


def _is_source(rel: str) -> bool:
    if rel.startswith("/") or "/scratchpad/" in rel or rel.startswith(".echolot/"):
        return False
    return rel.endswith((".kt", ".java", ".kts", ".xml", *NATIVE_EXT))


# --------------------------------------------------------------------- gaps

def gaps(session: Session, min_s: float = 120.0,
         keep: int | None = 8) -> list[dict[str, Any]]:
    """Silences between consecutive events, per agent, above the floor.

    Long ones are usually the agent waiting for gradle or a device — worth
    seeing, but not the agent's fault.
    """
    out = []
    by_agent: dict[str, list[tuple[float, str]]] = {}
    for c in session.calls:
        by_agent.setdefault(c.agent, []).append((ts_to_epoch(c.ts), describe(c)))
    spans = _outstanding(session)
    for agent, events in by_agent.items():
        events.sort()
        for (t0, what), (t1, _) in zip(events, events[1:], strict=False):
            if t1 - t0 >= min_s:
                why = _gap_reason(what)
                if why != "waiting for the human to answer":
                    why = _waited_on(session, spans, agent, t0, t1) or why
                out.append({"agent": agent, "seconds": round(t1 - t0),
                            "after": what, "why": why})
    out.sort(key=lambda g: -g["seconds"])
    return out[:keep] if keep else out


_BG_ID = re.compile(r"(?:with ID|task id|task-id)[:\s]*([A-Za-z0-9_-]{4,})", re.I)
_BG_HOST = re.compile(r"still running after \d+s|moved to the background|"
                      r"running in background", re.I)


def _outstanding(session: Session) -> list[tuple[float, float, str, str]]:
    """What the session had started and not yet heard back from, with when.

    Each: start, end, the label, and whose silence it explains — a subagent
    explains everybody's but its own, a background shell its launcher's. A
    subagent runs until its hand-back or notification; a background shell
    until the notification that names its id; without one, to the end of
    the session.
    """
    last = ts_to_epoch(session.ended) or max(
        (ts_to_epoch(c.ts) for c in session.calls), default=0.0)
    spans: list[tuple[float, float, str, str]] = []
    for s in session.subagents:
        if s.started:
            end = ts_to_epoch(s.ended) if s.ended else last
            spans.append((ts_to_epoch(s.started), end, "a subagent was running",
                          f"!sub:{s.id}"))
    notes = [(ts_to_epoch(t.ts), t.text) for t in session.turns if t.kind == "notification"]
    for c in session.calls:
        head = c.output_head or ""
        if (c.input or {}).get("run_in_background") is not True and not _BG_HOST.search(head):
            continue
        start = ts_to_epoch(c.ts)
        m = _BG_ID.search(head)
        end = next((t for t, text in notes if t >= start and m and m.group(1) in text), last)
        spans.append((start, end, "waiting on a background task", c.agent))
    return spans


def _waited_on(session: Session, spans: list[tuple[float, float, str, str]],
               agent: str, t0: float, t1: float) -> str | None:
    """Why a silence was waiting, from what was outstanding during it.

    The call just before a silence says little about it: a 953-second one
    followed a plain `Bash` while the subagent that call had started in the
    background was at work, and was filed as unknown (#546). What counts is
    what the session was waiting on for most of the silence. And a silence
    that starts after the agent said its last word and ends when a message
    comes in is the turn handed back — to the human, or to another session
    that writes back.
    """
    half = (t1 - t0) / 2
    for start, end, label, whose in spans:
        if whose == f"!{agent}" or (not whose.startswith("!") and whose != agent):
            continue
        if min(t1, end) - max(t0, start) >= half:
            return label
    said = [ts_to_epoch(t.ts) for t in session.turns
            if t.agent == agent and t.role == "assistant" and t0 <= ts_to_epoch(t.ts) <= t1]
    heard = [ts_to_epoch(t.ts) for t in session.turns
             if t.agent == agent and t.role == "user" and t0 <= ts_to_epoch(t.ts) <= t1]
    for ta in said:
        tu = next((t for t in sorted(heard) if t >= ta), None)
        if tu is not None and tu - ta >= half:
            return "waiting for the human or another session"
    return None


def _gap_reason(after: str) -> str:
    """What a silence most likely was, from the call it followed.

    A list of seconds without a cause reads as the agent idling. On a real
    session the longest was a subagent running for twenty-five minutes, the
    next two were the human answering four questions and a gradle build in
    the background — none of them the agent's, and none of them said so.
    """
    head = after.split(":", 1)[0]
    body = after.lower()
    if head == "Agent":
        return "a subagent was running"
    if head == "AskUserQuestion":
        return "waiting for the human to answer"
    if head == "TaskOutput" or "background" in body:
        return "waiting on a background task"
    if any(k in body for k in ("collect", "gradlew", "gradle ", "adb ", "perfetto")):
        return "collect, gradle or the device"
    if head == "Skill":
        return "reading a skill"
    return "unknown"


# -------------------------------------------------------------------- entry

def entry(session: Session, calls: list[EcholotCall]) -> dict[str, Any]:
    """How the session got into the tool: prompts, slash commands, skills.

    The entry window closes when real work starts: the first analyze /
    calibrate / collect, or the launch of a subagent — whichever comes first.
    Slash commands and interruptions inside it are the cost of finding the
    door.
    """
    first_call = ts_to_epoch(calls[0].ts) if calls else None
    work = [ts_to_epoch(c.ts) for c in calls if c.sub in ("analyze", "calibrate", "collect")]
    work += [ts_to_epoch(s.started) for s in session.subagents if s.started]
    window_end = min(work) if work else (first_call or float("inf"))
    before = [t for t in session.turns
              if t.role == "user" and ts_to_epoch(t.ts) < window_end]
    return {
        "user_prompts": [
            {"ts": t.ts, "text": t.text} for t in session.turns
            if t.role == "user" and t.kind == "text" and t.agent == MAIN
        ][:12],
        "slash_commands": [
            {"ts": t.ts, "command": t.command, "args": t.args}
            for t in session.turns if t.kind == "slash"
        ],
        "skills_loaded": list(session.skills_loaded),
        "interruptions": sum(1 for t in session.turns if t.kind == "interrupt"),
        "interruptions_in_entry": sum(1 for t in before if t.kind == "interrupt"),
        "slash_in_entry": sum(1 for t in before if t.kind == "slash"),
        "slash_before_first_call": sum(
            1 for t in session.turns
            if t.kind == "slash" and first_call is not None
            and ts_to_epoch(t.ts) < first_call),
        "entry_seconds": (round(window_end - ts_to_epoch(session.started))
                          if work and session.started else None),
        "seconds_to_first_call": (
            round(first_call - ts_to_epoch(session.started))
            if first_call and session.started else None),
    }


# ------------------------------------------------------------------- config

def config_snapshot(cfg: Config | None) -> dict[str, Any]:
    if cfg is None:
        return {"present": False}
    return {
        "present": True,
        "path": str(cfg.path) if cfg.path else None,
        "local": str(cfg.local_path) if cfg.local_path else None,
        "scenario": cfg.get("scenario.name"),
        # A config with several: their names, and the thresholds each one
        # sets itself over the top-level ones.
        "scenarios": cfg.scenarios if cfg.get("scenarios") is not None else None,
        "process": cfg.written(PROCESS),
        "source_root": cfg.written(SOURCE_ROOT),
        "max_rounds": cfg.written(MAX_ROUNDS),
        "instrumentation_allowed": cfg.allowed or None,
        "temp_prefix": cfg.written(TEMP_PREFIX),
        "detector_overrides": cfg.shared_overrides,
        "scenario_overrides": cfg.overrides_by_scenario,
    }


# ------------------------------------------------------------------ gather

# The tool's own package name, as its own build declares it, matched against
# the checkout's pyproject. The name is written here, not read from the
# package: a rename that misses this line would quietly turn the check below
# off, and nothing would say so.
_OWN_NAME = re.compile(r"^\s*name\s*=\s*[\"']echolot[\"']", re.M)


def building_the_tool(project: Path | None,
                      calls: list[EcholotCall]) -> dict[str, Any]:
    """Whether this session was building echolot rather than using it.

    Every protocol signal is a rule for a hunt: do not open the trace
    yourself, analyse against the project's config, capture through the tool.
    A session spent writing detectors breaks all three by definition, and the
    report then leads with warnings about a hunt that never happened.

    That is not hypothetical. Run against the transcript of the session that
    wrote this function, reflect returned `trace_opened_directly` and
    `config_bypassed` as warnings, plus `bypass_tools` — three findings, all
    true, none of them about anything anyone did wrong.

    Two conditions, both cheap. The project is a checkout of echolot itself,
    which its own `pyproject.toml` says. And the session ran neither `collect`
    nor `hunt`: those are what using it looks like, and somebody dogfooding a
    real hunt from inside the checkout should get the ordinary report.
    """
    if project is None:
        return {}
    try:
        text = (project / "pyproject.toml").read_text(encoding="utf-8")
    except OSError:
        return {}
    if not _OWN_NAME.search(text):
        return {}
    used = sorted({c.sub for c in calls})
    if {"collect", "hunt"} & set(used):
        return {}
    return {"project": str(project), "subcommands": used}


def gather(session: Session, cfg: Config | None,
           runs: list[dict[str, Any]],
           project: Path | None = None) -> Facts:
    calls = echolot_calls(session)
    window = None
    if session.started and session.ended:
        window = (ts_to_epoch(session.started), ts_to_epoch(session.ended))
    ids = session_ids(session)
    inside = match_runs(calls, runs, window, ids=ids)
    return Facts(
        echolot_calls=calls,
        milestones=milestones(session, calls,
                              cfg.temp_prefix if cfg else DEFAULT_PREFIX),
        hunts=hunts(session, cfg),
        cost=cost(session),
        top_outputs=top_outputs(session),
        instrumentation=instrumentation(session, cfg, project),
        gaps=gaps(session),
        entry=entry(session, calls),
        config=config_snapshot(cfg),
        runs=inside,
        runs_by=runs_by_session(runs, inside, ids),
        reports=reports(session, calls),
        building=building_the_tool(project, calls),
        conclusion=conclusion(session),
        # Over the whole log: the self-check that counts usually ran before
        # this session started.
        prior_doctor=prior_doctor(calls, runs),
        refused=hook_refusals(session, project),
    )


def hook_refusals(session: Session, project: Path | None) -> list[dict[str, Any]]:
    """The steps `echolot hook` refused in this session, oldest first (#1064).

    Read from the project's hook log: a line is this session's when its tool
    call is one of the session's calls, or its session is this one or one of
    its subagents'. A hook wired twice, by the plugin and by the layer, logs
    the same refusal twice; it is one step and counted once.
    """
    if project is None:
        return []
    ids = session_ids(session)
    calls = {c.id for c in session.calls if c.id}
    out: list[dict[str, Any]] = []
    seen: set[tuple[Any, ...]] = set()
    with contextlib.suppress(OSError):
        with (project / HOOK_LOG).open(encoding="utf-8") as f:
            for line in f:
                try:
                    row = json.loads(line)
                except ValueError:
                    continue
                if not isinstance(row, dict) or not row.get("rule"):
                    continue
                if row.get("tool_use_id") not in calls and row.get("session") not in ids:
                    continue
                key = (row.get("tool_use_id") or row.get("ts"), row.get("rule"),
                       row.get("agent_id"))
                if key in seen:
                    continue
                seen.add(key)
                out.append(row)
    out.sort(key=lambda r: ts_to_epoch(r.get("ts")))
    return out


def conclusion(session: Session) -> dict[str, Any] | None:
    """What the main context said last — its own conclusion.

    A subagent's final text was kept and a hunt was judged by it; the main
    context's was not, and for a session that reads an ANR or a report
    without a hunt that text is the whole result. None when the transcript
    carried no assistant text at all.
    """
    if not session.final_text:
        return None
    return {"agent": MAIN, "text": session.final_text}
