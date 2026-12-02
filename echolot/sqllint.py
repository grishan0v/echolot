"""Static guardrails over the PerfettoSQL echolot ships, read without a trace.

Every finding comes from the text alone: comments and the insides of string
literals are blanked first, so a sentence or a GLOB pattern that names a
keyword is never taken for one, and nothing here runs a query or changes one.

An error is a rule a `SPAN_JOIN` breaks, and trace_processor would not say so:
fed overlap inside a partition it drops or double-counts time without a word,
and a second run of a script fails on a virtual table that was not dropped.
So each `SPAN_JOIN`, `SPAN_LEFT_JOIN` and `SPAN_OUTER_JOIN` is dropped with
`DROP TABLE IF EXISTS` before it is written, partitions both sides by the same
column when both are partitioned, and carries a `-- non-overlap-proof:` line in
the comment right above it (above its drop, when the drop is the statement
before it) that says why neither side overlaps itself inside a partition.

An advisory is a shape that is usually a mistake and sometimes deliberate:
`LIKE` where `GLOB` or `=` says what is matched, `dur` added to `ts` or summed
over a raw trace table with no guard for an open interval's `dur = -1`, a
window filter on the start alone, a `CREATE TABLE` or `CREATE VIEW` that fails
the second time a script runs, and a join on `args` where `EXTRACT_ARG` reads
one value. Advisories are reported and fail nothing unless asked to.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path

SQL_DIR = Path(__file__).parent / "sql"

# The marker of the comment that says why a SPAN_JOIN's inputs do not overlap.
PROOF = "non-overlap-proof:"

_SPAN_JOIN = re.compile(
    r"^CREATE\s+VIRTUAL\s+TABLE\s+(\w+)\s+USING\s+(SPAN_(?:LEFT_|OUTER_)?JOIN)"
    r"\s*\((.*)\)\s*$", re.IGNORECASE | re.DOTALL)
_SIDE = re.compile(r"^(\w+)(?:\s+PARTITIONED\s+(\w+))?$", re.IGNORECASE)
_CREATE = re.compile(
    r"^CREATE\s+(OR\s+REPLACE\s+)?(?:TEMP(?:ORARY)?\s+)?(?:PERFETTO\s+)?"
    r"(?:TABLE|VIEW)\s+(IF\s+NOT\s+EXISTS\s+)?(\w+)", re.IGNORECASE)
_DROP = re.compile(r"^DROP\s+(?:TABLE|VIEW)\s+IF\s+EXISTS\s+(\w+)\s*$", re.IGNORECASE)
_DROP_TABLE = re.compile(r"^DROP\s+TABLE\s+IF\s+EXISTS\s+(\w+)\s*$", re.IGNORECASE)
_LIKE = re.compile(r"\bLIKE\b", re.IGNORECASE)
# `dur` summed, or added to `ts`, with the name it is read through if any.
_DUR_MATH = re.compile(
    r"\b(?:SUM|TOTAL)\s*\(\s*(?:(\w+)\.)?dur\b|\b(?:\w+\.)?ts\s*\+\s*(?:(\w+)\.)?dur\b",
    re.IGNORECASE)
_DUR_GUARD = re.compile(
    r"\b(?:\w+\.)?dur\s*(?:>=?\s*0\b|<\s*0\b|(?:==?|!=|<>)\s*-\s*1\b)"
    r"|\bMAX\s*\(\s*(?:\w+\.)?dur\s*,\s*0\s*\)", re.IGNORECASE)
# A table read, and the name it is read through when it is given one.
_READS = re.compile(r"\b(?:FROM|JOIN)\s+(\w+)(?:\s+(?:AS\s+)?(\w+))?", re.IGNORECASE)
# A name `WITH` gives a query: `name AS (`, `name (a, b) AS (`, `name AS
# MATERIALIZED (`.
_CTE = re.compile(r"\b(\w+)(?:\s*\([^()]*\))?\s+AS\s+(?:NOT\s+)?(?:MATERIALIZED\s+)?\(",
                  re.IGNORECASE)
_START_ONLY = re.compile(
    r"\b(?:\w+\.)?ts\s*>=?\s*(?:\{\{\s*ts_start\s*\}\}|(?:\w+\.)?(?:ts_start|start_ts)\b)"
    r"|\b(?:\w+\.)?ts\s+BETWEEN\b", re.IGNORECASE)
_ARGS_JOIN = re.compile(r"\b(?:FROM|JOIN)\s+args\b", re.IGNORECASE)


@dataclass(frozen=True)
class Finding:
    """One rule a statement breaks, at the line its statement starts on."""

    where: str
    line: int
    rule: str
    message: str
    error: bool

    def __str__(self) -> str:
        kind = "error" if self.error else "advisory"
        return f"{self.where}:{self.line}: {kind} [{self.rule}] {self.message}"


def mask(text: str) -> str:
    """The text with every comment and the inside of every string literal
    turned to spaces: the same length, each newline where it was."""
    out = list(text)
    i, n = 0, len(text)

    def blank(a: int, b: int) -> None:
        for k in range(a, b):
            if out[k] != "\n":
                out[k] = " "

    while i < n:
        if text.startswith("--", i):
            end = text.find("\n", i)
            end = n if end < 0 else end
            blank(i, end)
            i = end
        elif text.startswith("/*", i):
            end = text.find("*/", i + 2)
            end = n if end < 0 else end + 2
            blank(i, end)
            i = end
        elif text[i] == "'":
            j = i + 1
            while j < n:
                if text[j] == "'":
                    if text.startswith("''", j):
                        j += 2
                        continue
                    break
                j += 1
            blank(i + 1, j)
            i = j + 1
        else:
            i += 1
    return "".join(out)


@dataclass(frozen=True)
class _Statement:
    text: str     # masked, without its `;` and the space around it
    line: int     # 1-based, where its first word is


def _statements(text: str) -> list[_Statement]:
    masked = mask(text)
    found: list[_Statement] = []
    start = 0
    for part in masked.split(";"):
        body = part.strip()
        if body:
            at = start + (len(part) - len(part.lstrip()))
            found.append(_Statement(body, masked.count("\n", 0, at) + 1))
        start += len(part) + 1
    return found


def _comment_above(lines: list[str], line: int) -> str:
    """The contiguous `--` lines right above 1-based `line`, joined."""
    above: list[str] = []
    k = line - 2
    while k >= 0 and lines[k].strip().startswith("--"):
        above.append(lines[k])
        k -= 1
    return "\n".join(reversed(above))


def _span_join(stmts: list[_Statement], i: int, lines: list[str],
               where: str) -> list[Finding]:
    m = _SPAN_JOIN.match(stmts[i].text)
    if not m:
        return []
    name, op, args = m.group(1), m.group(2).upper(), m.group(3)
    line = stmts[i].line
    found: list[Finding] = []
    dropped = [k for k in range(i)
               if (d := _DROP_TABLE.match(stmts[k].text)) and d.group(1) == name]
    if not dropped:
        found.append(Finding(
            where, line, "span-join-drop",
            f"`{name}` is a {op} and is not dropped before it is written: a "
            f"virtual table has no OR REPLACE, and the script's second run "
            f"fails on it. Write DROP TABLE IF EXISTS {name}; in front of it",
            True))
    sides = [_SIDE.match(" ".join(a.split())) for a in args.split(",")]
    keys = [s.group(2) for s in sides if s and s.group(2)]
    if len(keys) == 2 and keys[0].lower() != keys[1].lower():
        found.append(Finding(
            where, line, "span-join-partition",
            f"`{name}` partitions one side by `{keys[0]}` and the other by "
            f"`{keys[1]}`: {op} pairs partitions by one column, the same on both",
            True))
    anchor = stmts[i - 1].line if dropped and dropped[-1] == i - 1 else line
    if PROOF not in _comment_above(lines, anchor):
        found.append(Finding(
            where, line, "span-join-proof",
            f"`{name}` has no `-- {PROOF}` line in the comment right above it. "
            f"{op} drops or double-counts time without a word when a side "
            f"overlaps itself inside a partition: say why neither does",
            True))
    return found


def _raw_dur(text: str) -> list[str]:
    """The trace tables whose own `dur` the statement sums or adds to `ts`
    with no guard for `dur = -1` anywhere in it.

    A table is a trace's own when its name has no leading `_`: echolot's
    views and tables (`_slice_win`, `_tstate_win`, a detector's `_det_`) are
    built from the window, where an open interval already runs to its end.
    A `dur` read through a name is that name's table's; one read through no
    name is any trace table's the statement reads."""
    if _DUR_GUARD.search(text):
        return []
    own = {c.lower() for c in _CTE.findall(text)}
    tables: dict[str, str] = {}
    for table, alias in _READS.findall(text):
        tables[table.lower()] = table
        if alias:
            tables[alias.lower()] = table
    trace = {t for t in tables.values()
             if not t.startswith("_") and t.lower() not in own}
    raw: set[str] = set()
    for m in _DUR_MATH.finditer(text):
        via = m.group(1) or m.group(2)
        if via is None:
            raw |= trace
        elif tables.get(via.lower()) in trace:
            raw.add(tables[via.lower()])
    return sorted(raw)


def _advisories(stmts: list[_Statement], i: int, where: str) -> list[Finding]:
    s = stmts[i]
    found: list[Finding] = []

    def say(rule: str, message: str) -> None:
        found.append(Finding(where, s.line, rule, message, False))

    if _LIKE.search(s.text):
        say("like", "LIKE matches without case and reads `_` as any character: "
                    "GLOB, or =, says what it matches")
    raw = _raw_dur(s.text)
    if raw:
        say("open-dur",
            f"`dur` is summed or added to `ts` over {', '.join(raw)} with no "
            f"guard for an open interval's dur = -1: clip it, or read a "
            f"window view that did")
    if _START_ONLY.search(s.text):
        say("start-only-window",
            "a range filter on `ts` alone misses what began before the window "
            "and ran into it: an interval overlaps it when ts < end and "
            "ts + dur > start")
    c = _CREATE.match(s.text)
    if c and not c.group(1) and not c.group(2):
        name = c.group(3)
        if not any((d := _DROP.match(stmts[k].text)) and d.group(1) == name
                   for k in range(i)):
            say("create-not-idempotent",
                f"`{name}` is created with no DROP ... IF EXISTS in front of it, "
                f"no IF NOT EXISTS and no OR REPLACE: the script's second run "
                f"fails on it")
    if _ARGS_JOIN.search(s.text):
        say("args-join", "`args` is read by a join: EXTRACT_ARG reads one value "
                         "by its key")
    return found


def lint_text(text: str, where: str = "<sql>") -> list[Finding]:
    """Every finding in one script, in the order its statements come."""
    stmts = _statements(text)
    lines = text.split("\n")
    found: list[Finding] = []
    for i in range(len(stmts)):
        found += _span_join(stmts, i, lines, where)
        found += _advisories(stmts, i, where)
    return found


def lint_tree(root: Path = SQL_DIR) -> list[Finding]:
    """Every finding in every `.sql` file under `root`, by path."""
    found: list[Finding] = []
    for path in sorted(root.rglob("*.sql")):
        where = path.relative_to(root.parent).as_posix()
        found += lint_text(path.read_text(encoding="utf-8"), where)
    return found
