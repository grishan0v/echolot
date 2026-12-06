"""`.echolot/out/history.jsonl`: one line per run of `analyze` and per answer.

The reports under `.echolot/out/` are each scenario's latest; the next run
writes over them. The journal is what is kept of every one, in the order
they came: one JSON object per line, appended and never rewritten.

    {"kind": "analyze", "at": …, "scenario": …, "version": …, "runs": …, "medians": {…}}
    {"kind": "hunt", "at": …, "hunt": …, "question": …, "answer": …}

`analyze` appends its line when it writes a scenario's latest report, and
only then: a look on other thresholds, or a report sent elsewhere with `-o`,
is not what the scenario measured. `hunt --done` appends one when it closes
an investigation with its answer. Keys come in the order above, and the
medians in the order of `MEDIANS`, so two lines of one kind diff field by
field. A median the report does not have is left out, never written as 0.

The reader takes what it can. A line that is not a JSON object of a kind
it knows is skipped, and its number and why are said, so a hand edit or a
write cut short by a full disk costs that line and never the rest.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, NamedTuple

from . import __version__

FILE = Path(".echolot") / "out" / "history.jsonl"
ANALYZE = "analyze"
HUNT = "hunt"
KINDS = (ANALYZE, HUNT)

# What a line of `analyze` keeps of its report, by the name it is kept under:
# each the median over the set's repeats, as the merged report holds it.
MEDIANS: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("window_ms", ("window", "duration_ms")),
    ("startup_ms", ("window", "startup", "dur_ms")),
    ("frames", ("window", "frames", "count")),
    ("late_frames", ("window", "frames", "late")),
)


def path(project: Path) -> Path:
    """The project's journal, beside the reports it is a record of."""
    return project / FILE


def _at(report: dict[str, Any], keys: tuple[str, ...]) -> Any:
    node: Any = report
    for key in keys:
        node = node.get(key) if isinstance(node, dict) else None
    return node


def analyze_line(report: dict[str, Any]) -> dict[str, Any]:
    """The line `analyze` appends for `report`, with the echolot that wrote it."""
    medians = {name: value for name, keys in MEDIANS
               if (value := _at(report, keys)) is not None}
    return {"kind": ANALYZE, "at": report.get("generated_at"),
            "scenario": report.get("scenario"), "version": __version__,
            "runs": report.get("runs") or 1, "medians": medians}


def hunt_line(hunt: dict[str, Any]) -> dict[str, Any]:
    """The line closing `hunt` appends: its number, question and answer."""
    return {"kind": HUNT, "at": hunt.get("closed_at"), "hunt": hunt.get("n"),
            "question": hunt.get("question"), "answer": hunt.get("conclusion")}


def append(file: Path, line: dict[str, Any]) -> str | None:
    """Add `line` at the end of `file`; None once it is there, else why not.

    One write of one whole line, in append mode: two commands appending at
    once each land a line of their own. A journal that cannot be written
    never fails the command that measured or answered; the caller says it.
    """
    text = json.dumps(line, ensure_ascii=False) + "\n"
    try:
        file.parent.mkdir(parents=True, exist_ok=True)
        with file.open("a", encoding="utf-8") as out:
            out.write(text)
    except OSError as e:
        return f"{file}: not written: {e.strerror or e}"
    return None


class Journal(NamedTuple):
    """The lines read, oldest first, and each line skipped with why."""

    lines: list[dict[str, Any]]
    skipped: list[str]


def _why_not(text: str) -> tuple[dict[str, Any] | None, str | None]:
    try:
        line = json.loads(text)
    except ValueError as e:
        return None, f"not JSON ({e.msg})"
    if not isinstance(line, dict):
        return None, f"a JSON {type(line).__name__}, not an object"
    if line.get("kind") not in KINDS:
        return None, f"kind {line.get('kind')!r} is none of {', '.join(KINDS)}"
    return line, None


def read(file: Path) -> Journal:
    """Every line of `file` that reads, and each one that does not, named.

    No file is an empty journal. A blank line is no line and is not said.
    """
    try:
        text = file.read_text(encoding="utf-8", errors="replace")
    except FileNotFoundError:
        return Journal([], [])
    lines: list[dict[str, Any]] = []
    skipped: list[str] = []
    for n, raw in enumerate(text.splitlines(), 1):
        if not raw.strip():
            continue
        line, why = _why_not(raw)
        if line is None:
            skipped.append(f"{file.name}:{n}: skipped: {why}")
        else:
            lines.append(line)
    return Journal(lines, skipped)
