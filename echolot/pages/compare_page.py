"""The comparison as a page a person reads: `comparison.html`, beside
`comparison.json`.

`comparison.md` is a table for an agent and a terminal. This is the same
comparison for someone who has just changed their code and pressed "Check
again": a verdict (better, worse, no clear change) and the notes under it in
a tile beside the whole window before and after as a chart; then the counts
of which way the checks moved, beside a tile per check that found something,
with its findings added up on each side. A check's Details opens it in place:
what each report said of that check, and its rows as bars, before above
after. Served by `echolot ui`, it ends with what to do next: dig deeper into
what got worse, see the report, check again.

Everything said about a check is the comparison's own plain reading
(`echolot/moves.py`, the key `plain`): the verdict, the notes, each check's
movement and sentence. The page adds labels and nothing else, and judges
nothing. The bars are the comparison's rows as they are, and the technical
comparison under the last fold is comparison.md itself, as HTML.

A colour here says which way something moved. On the report the same colour
says how much attention a check needs, and the page says so in words, once,
under the verdict, where a reader meets the first pill.

One file, nothing fetched, and the same comparison gives the same bytes.
"""

from __future__ import annotations

import re
from typing import Any, Sequence

from .. import compare as compare_mod
from .. import files, moves, plain
from .. import merge as merge_mod
from .. import render as render_mod
from .. import when as when_mod
from . import kit, md
from .kit import e
from ..words import is_number as _is_number

CSS = ("base.css", "tiles.css", "compare.css")
JS = ("base.js",)

# How many rows the chart of every row holds: the ones that moved most. All of
# them are in the table of the technical comparison, in the last tile.
ROWS_SHOWN = 40
# How much of a row's evidence a check's Details shows under its name.
PANEL_DETAIL = 160

# Which way a check moved, as the page counts it: a movement's direction.
GROUP = {moves.BETTER: "better", moves.GONE: "better", moves.WORSE: "worse", moves.NEW: "worse",
         moves.NO_CHANGE: "same", moves.FINE_BOTH: "fine", moves.NOT_CHECKED: "unchecked",
         moves.NOT_COMPARED: "uncompared"}
_QUIET = (moves.FINE_BOTH, moves.NOT_CHECKED)

_SAFE_ID = re.compile(r"[A-Za-z0-9_-]+")
# What became of one row, as the bars say it beside the figures.
_BECAME = {compare_mod.VANISHED: "gone", compare_mod.APPEARED: "new", compare_mod.GREW: "larger",
           compare_mod.SHRANK: "smaller", compare_mod.STEADY: "about the same"}


def has_reading(cmp: Any) -> bool:
    """Whether a comparison carries the plain reading a page is drawn from:
    one written by `compare --plain` or `--html`."""
    got = cmp.get("plain") if isinstance(cmp, dict) else None
    return (isinstance(got, dict) and isinstance(got.get("verdict"), dict)
            and isinstance(got.get("checks"), list) and isinstance(got.get("window"), dict))


def misshapen(cmp: dict[str, Any]) -> str | None:
    """The first part of a comparison that does not hold what `compare`
    writes there, in words, or None: `files.check_comparison`, the one
    reader of comparison.json (#833). A field of the wrong type ended the
    "Comparison" page of `echolot ui` in a 500, in the plain reading
    (#733) and in the rows (#870). `has_reading` is asked first."""
    got = files.check_comparison(cmp)
    return got.why if isinstance(got, files.Refusal) else None


def _words(noun: Any) -> tuple[str, str]:
    noun = noun if noun in ("launch", "run") else "launch"
    return noun, noun + ("es" if noun == "launch" else "s")


# ---------------------------------------------------------------------------
# the verdict, its notes, and the window before and after


def _colours(noted: bool) -> str:
    """What a colour means here, said once: a direction. The notes under the
    verdict, where there are any, carry a level of attention as the report
    does, so the sentence names them."""
    where = "On the report, and beside the notes above," if noted else "On the report"
    return ("A colour on this page says which way something moved: green got better, red got worse, grey "
            f"was not called a change. {where} a colour says how much attention something needs.")


def _again(again: dict[str, Any] | None, made: Any) -> str:
    """Where the latest report is this comparison's "After" read again, the
    same recordings with the same config: when, whose agent where an
    investigation filed it, and that the comparison still holds. Nothing
    otherwise."""
    if not again:
        return ""
    at = when_mod.local(again.get("at"), seconds=False)
    head = f"Read again at {at}." if at else "Read again since."
    who = (f'The agent of investigation #{again["hunt"]} read the recordings of "After" again'
           if again.get("hunt") else 'The recordings of "After" were read again')
    then = when_mod.local(made, seconds=False)
    if at and then[:11] == at[:11]:
        then = then[11:]   # the same day: its date is said once
    return (f'<p class="small sub measure" id="cmp-again"><b>{e(head)}</b> {e(who)} with the same config, and the '
            f"latest report comes from that reading. This comparison{e(f', made at {then},' if then else '')} "
            "still holds.</p>")


def _one_side(names: Any, noun: str) -> str | None:
    """The note on the work only one side has, as this page says it: how many
    kinds, on which side, how long the longest took a launch, and the line
    that lists them, in one sentence; the names themselves, oat files, JIT
    signatures and lock descriptions of a hundred characters and more, are
    in its fold. None where the comparison keeps no names to count."""
    if not isinstance(names, dict):
        return None
    sides = {side: [r for r in names.get(side) or [] if isinstance(r, dict)] for side in ("after", "before")}
    n = sum(len(rows) for rows in sides.values())
    if not n:
        return None
    kinds = "1 kind of work" if n == 1 else f"{n} kinds of work"
    if sides["after"] and sides["before"]:
        where = f"on one side only: {len(sides['after'])} after and {len(sides['before'])} before"
    else:
        where = "after only" if sides["after"] else "before only"
    longest = max((float(r["total_ms"]) for rows in sides.values() for r in rows if _is_number(r.get("total_ms"))),
                  default=None)
    each = "" if longest is None else (f", {plain.hum(longest)} a {noun}" if n == 1
                                       else f", none of them more than {plain.hum(longest)} a {noun}")
    return f"{kinds} ran {where}{each}.{moves.NAMES_TAIL}"


def _notes(reading: dict[str, Any], names: Any = None) -> str:
    """The reading's notes under the verdict. The one on work only one side
    has is said in one line, with what the reading says of it, names and
    all, in a fold under it (`_one_side`)."""
    noun, _ = _words((reading.get("window") or {}).get("noun"))
    items = []
    for n in reading.get("notes") or []:
        tone, title, text = kit.tone(n.get("attention")), str(n.get("title") or ""), str(n.get("text") or "")
        short = _one_side(names, noun) if n.get("id") == "names" else None
        listed = text.removesuffix(moves.NAMES_TAIL)
        items.append((tone, title, short, kit.fold("The names", f'<p class="small">{kit.prose(listed)}</p>'))
                     if short else (tone, title, text))
    return kit.notes(items)


def _verdict(reading: dict[str, Any], again: str = "", go: str = "", names: Any = None) -> str:
    """The tile at the top: the large pill with the scenario's name beside
    it, the headline, the sentence, a line where the latest report is this
    comparison's "After" read again, Dig deeper where something got worse
    and a served page can start it, the notes and what a colour means on
    this page; beside them the whole window before and after."""
    v = reading["verdict"]
    scenario = f'<span class="small sub">{e(reading["scenario"])}</span>' if reading.get("scenario") else ""
    noted = _notes(reading, names)
    return (f'<article class="tile cmp-h" aria-labelledby="cmp-h"><div class="cmp-say">'
            f'<div class="rowf">{kit.move_pill(v.get("movement"), large=True)}{scenario}</div>'
            f'<h1 class="h1" id="cmp-h">{kit.heading(v.get("headline"))}</h1>'
            f'<p class="lead">{kit.prose(v.get("text"))}</p>{again}{go}{noted}'
            f'<p class="small sub measure">{e(_colours(bool(noted)))}</p></div>{_window(reading)}</article>')


# ---------------------------------------------------------------------------
# what to do next, on a served page


DIG_WORSE = "Dig deeper into what got worse"


def worse(cmp: Any) -> list[dict[str, Any]]:
    """The checks the comparison found worse, in its reading's order: the
    ones that got worse and the ones that are new, which the page counts
    under "Got worse"."""
    reading = cmp.get("plain") if isinstance(cmp, dict) else None
    return [c for c in _checks(reading) if c["group"] == "worse"] if isinstance(reading, dict) else []


def _dig(dig: dict[str, Any], ident: str) -> str:
    """Dig deeper into what got worse: the checks of the report that got
    worse, ticked, sent to the screen before an agent starts."""
    return (f'<form method="post" action="{e(dig["action"])}" class="rowf" id="{ident}">{dig["fields"]}'
            f'<button type="submit" class="btn primary">{e(DIG_WORSE)}</button></form>')


def _ahead(ahead: dict[str, Any]) -> str:
    """What to do once the page is read, each where the server offers it:
    dig into what got worse, see the report the comparison's "After" is,
    and check the app again."""
    parts = []
    dig = ahead.get("dig")
    if dig:
        them = "it" if len(dig["titles"]) == 1 else "them"
        parts.append(f'<div class="stack gap-2"><p class="measure"><b>What got worse:</b> {e("; ".join(dig["titles"]))}'
                     f". An agent can take {them} into your code and come back with the exact places and what "
                     f'to change.</p>{_dig(dig, "next-dig")}</div>')
    if ahead.get("report"):
        parts.append('<div class="stack gap-2"><p class="measure"><b>The report.</b> Every check as it stands after, '
                     "with what it found and why that matters.</p>"
                     f'<div class="rowf"><a class="btn line" href="{e(ahead["report"])}">See the report</a></div></div>')
    if ahead.get("check"):
        parts.append(f'<div class="stack gap-2"><p class="measure"><b>Changed the code?</b> Check the app again.</p>'
                     f'{ahead["check"]}</div>')
    if not parts:
        return ""
    return ('<section class="tile stack" id="next" aria-labelledby="next-h"><h2 class="h2" id="next-h">What next</h2>'
            + "".join(parts) + "</section>")


def _window_row(name: str, side: dict[str, Any], noun: str, plural: str, quiet: bool) -> tuple[dict[str, Any], list[float]]:
    """One side of the window as a row of a chart. A report keeps the median,
    the fastest and the slowest launch: with three launches those are all of
    them, with more they are the two ends."""
    ms, low, high, runs = float(side["ms"]), float(side["low_ms"]), float(side["high_ms"]), side.get("runs") or 1
    if runs == 1:
        dots, notes = [ms], [f"one {noun}"]
        tip = [name, f"{kit.exact(ms)} ms"]
    else:
        dots = [low, ms, high] if runs == 3 else [low, high]
        notes = [f"{plain.hum(low)} – {plain.hum(high)}"] if low != high else []
        notes.append(f"{runs} {plural}")
        tip = [name, f"median: {kit.exact(ms)} ms",
               (f"each {noun}: " + " · ".join(kit.exact(v) for v in dots)) if runs == 3 else
               f"fastest {kit.exact(low)} ms, slowest {kit.exact(high)} ms, of {runs} {plural}"]
    return ({"name": name, "mono": False, "value": ms, "dots": dots, "figure": plain.hum(ms),
             "notes": notes, "tip": tip, "quiet": quiet}, [ms, low, high])


def _measured(*sides: dict[str, Any]) -> bool:
    return all(_is_number(s.get(k)) and s[k] > 0 for s in sides for k in ("ms", "low_ms", "high_ms"))


def _window(reading: dict[str, Any]) -> str:
    """The whole window before and after, on one axis, with the time limit;
    and its first frame, when the reading has a launch that runs past it
    (`moves._first_frame`): the verdict is read from both lines, and the
    limit's line is not drawn across the first frame's, which it is not for."""
    w = reading["window"]
    b, a = w.get("before") or {}, w.get("after") or {}
    if not _measured(b, a):
        return ""
    noun, plural = _words(w.get("noun"))
    first = w.get("startup") if isinstance(w.get("startup"), dict) else {}
    fb, fa = first.get("before") or {}, first.get("after") or {}
    two = isinstance(fb, dict) and isinstance(fa, dict) and _measured(fb, fa)
    whole = f"Whole {noun}, " if two else ""
    before, seen_b = _window_row(f"{whole}before".capitalize(), b, noun, plural, quiet=True)
    after, seen_a = _window_row(f"{whole}after".capitalize(), a, noun, plural, quiet=False)
    rows, seen = [before, after], seen_b + seen_a
    if two:
        for name, side, quiet in (("First frame, before", fb, True), ("First frame, after", fa, False)):
            row, values = _window_row(name, side, noun, plural, quiet=quiet)
            rows.append({**row, "unmarked": True})
            seen += values
    budget = w.get("budget_ms") if _is_number(w.get("budget_ms")) and w["budget_ms"] > 0 else None
    top = kit.nice_top(max(seen + ([budget] if budget else [])))
    exact = b.get("runs") == 3 and a.get("runs") == 3
    several = (b.get("runs") or 1) > 1 or (a.get("runs") or 1) > 1
    dot = (f"each {noun}" if exact else f"the fastest and the slowest {noun}") if several else None
    limit = f"your limit, {plain.hum_limit(budget)}" + (f", on the whole {noun}" if two else "") if budget else None
    key = kit.chart_key("median" if several else f"the {noun}", dot, limit)
    title = f"The whole {noun} and its first frame, before and after" if two else f"The whole {noun}, before and after"
    return ('<div class="cmp-fig">'
            + kit.chart(rows, top, mark=budget, unit="ms, median" if several else "ms", title=title) + key + "</div>")


# ---------------------------------------------------------------------------
# a check: one item of the reading, as the page shows it


def _checks(reading: dict[str, Any]) -> list[dict[str, Any]]:
    """The reading's items, in its order, each with a key that is safe in a
    selector and one of its own."""
    out, taken = [], set()
    for i, item in enumerate(reading.get("checks") or []):
        did = str(item.get("id") or "")
        key = f"mv-{did}" if _SAFE_ID.fullmatch(did) else f"mv-check-{i}"
        if key in taken:
            key = f"mv-check-{i}"
        taken.add(key)
        movement = item.get("movement")
        out.append({"item": item, "id": did, "key": key, "movement": movement,
                    "group": GROUP.get(movement, "unchecked"), "quiet": movement in _QUIET or movement not in GROUP,
                    "title": str(item.get("title") or did), "text": str(item.get("text") or ""),
                    "why": str(item.get("why") or ""),
                    "before": item.get("before") or {}, "after": item.get("after") or {}})
    return out


def _figure(c: dict[str, Any], side: dict[str, Any]) -> str:
    """A side's findings added up, as a cell says it: a time, `nothing` for a
    side that found none, `at times` for findings no typical launch has, and
    a dash where there is no figure to give."""
    if c["movement"] == moves.FINE_BOTH or side.get("attention") == plain.NOT_CHECKED:
        return "–"
    ms = side.get("ms")
    if ms is None:
        return "–" if c["movement"] == moves.NOT_CHECKED else "nothing"
    if not _is_number(ms):
        return "–"
    return plain.hum(ms) if ms > 0 else "at times"


def _figures(c: dict[str, Any]) -> str:
    """What a check found, added up, before and after, the after large. The
    arrow is a picture: a screen reader hears which figure is which."""
    return (f'<div class="ba"><span class="vh">Before: </span><span class="ba-b">{kit.fig(_figure(c, c["before"]))}</span>'
            f'<span class="ba-to" aria-hidden="true">{kit.drawn("arrow")}</span>'
            f'<span class="vh">, after: </span><span class="ba-a">{kit.fig(_figure(c, c["after"]))}</span></div>')


def _side_face(face: Any, metric: str) -> dict[str, Any] | None:
    """One side of a comparison row as a lane: the bar to its median, a dot
    for each launch it was found in."""
    if not isinstance(face, dict) or not _is_number(face.get(metric)):
        return None
    return {"value": float(face[metric]), "dots": [float(v) for v in face.get("values") or [] if _is_number(v)]}


def _said(face: Any, lane: dict[str, Any] | None, when: str, noun: str, plural: str) -> str:
    """One side's exact figures, for the tooltip."""
    if lane is None:
        return f"{when}: not found"
    text = f"{when}: {kit.exact(lane['value'])} ms"
    if len(lane["dots"]) > 1:
        text += f" · each {noun}: " + " · ".join(kit.exact(v) for v in lane["dots"])
    runs = merge_mod.short_runs(face.get("runs")) if isinstance(face, dict) else None
    if runs:
        text += f" · in {runs[0]} of {runs[1]} {plural}"
    return text


def _mark(row: dict[str, Any], noun: str, plural: str, subs: list[Any]) -> tuple[dict[str, Any], list[float]]:
    """One row of the comparison as a row of a two-lane chart, named as the
    report page names it (`plain.where_said`)."""
    metric = str(row.get("metric") or "total_ms")
    before, after = _side_face(row.get("before"), metric), _side_face(row.get("after"), metric)
    name = plain.where_said(str(row.get("detector") or ""), row, main=bool(row.get("on_main")))
    if before and after:
        figure = f"{kit.ms(before['value'])} → {kit.ms(after['value'])} ms"
    elif before:
        figure = f"{kit.ms(before['value'])} ms → none"
    elif after:
        figure = f"none → {kit.ms(after['value'])} ms"
    else:
        figure = "–"
    notes = [_BECAME.get(row.get("change"), "")]
    if row.get("matched_by") == "family":
        notes.append("one thing under two names")
    notes.append(_calls_note(row.get("calls"), noun))
    seen = [v for lane in (before, after) if lane for v in (lane["value"], *lane["dots"])]
    mark = {"name": name, "mono": name != plain.MAIN_SAID, "subs": subs, "before": before, "after": after,
            "figure": figure, "notes": notes,
            "tip": [name, _said(row.get("before"), before, "before", noun, plural),
                    _said(row.get("after"), after, "after", noun, plural)]}
    return mark, seen


def _calls_note(calls: Any, noun: str) -> str:
    """A row's calls a launch or a run, where the comparison says them
    (`compare.calls_said`): moved and held, or moved with the frame count,
    which the note says. A move the runs do not back is said by no note, as
    the Calls column of the technical comparison leaves it out (#1287).
    Calls counted with a run that lacked the row as 0 (`shares`) say so, as
    that column's cell does."""
    if not compare_mod.calls_said(calls):
        return ""
    if not (_is_number(calls.get("before")) and _is_number(calls.get("after"))):
        return ""
    text = f"{calls['before']:g} → {calls['after']:g} calls a {noun}"
    if calls.get("with_frames"):
        text += ", as the frame count moved"
    if calls.get("shares"):
        text += f", a {noun} without it counted as 0"
    return text


def _evidence(row: dict[str, Any]) -> str | None:
    """What tells this row from its twins, or what the detector said of it on
    the side that has it."""
    if row.get("detail"):
        return render_mod.clip_evidence(row["detail"], PANEL_DETAIL)
    for side in ("after", "before"):
        face = row.get(side)
        if isinstance(face, dict) and face.get("detail"):
            return render_mod.clip_evidence(face["detail"], PANEL_DETAIL)
    return None


def _bars(rows: list[dict[str, Any]], noun: str, plural: str, several: bool, by_check: bool = False,
          title: str = "") -> str:
    marks, values = [], []
    for row in rows:
        subs = [str(row.get("detector") or "")] if by_check else [_evidence(row)]
        mark, seen = _mark(row, noun, plural, subs)
        marks.append(mark)
        values += seen
    if not marks or not values:
        return ""
    return (kit.chart2(marks, kit.nice_top(max(values)), unit="ms, median" if several else "ms", title=title)
            + kit.chart2_key(f"each {noun}" if several else None))


def _measurements(c: dict[str, Any], rows: list[dict[str, Any]], noun: str, plural: str, several: bool) -> str:
    """The technical layer of one check: its name in echolot, and its rows
    before and after as bars. For a check with no rows, that it has none."""
    out = [f'<p class="small sub"><code>{e(c["id"])}</code> is this check\'s name in the technical comparison.</p>']
    bars = _bars(rows, noun, plural, several)
    if bars:
        out.append(bars)
    elif c["movement"] == moves.NOT_CHECKED:
        out.append('<p class="small sub">No rows to compare: the check could not look on one side or on both, '
                   "so the comparison leaves its rows out.</p>")
    else:
        out.append('<p class="small sub">No rows: the check found nothing on either side.</p>')
    return "".join(out)


def _side(side: dict[str, Any]) -> str:
    """What one report said of a check, and its level there in words: a level
    is the report's, and has no colour on this page."""
    level = side.get("attention")
    said = side.get("found") or (side.get("reason") if level == plain.NOT_CHECKED else None) or (
        "It found nothing above its limit." if level == plain.FINE else "")
    words = f'<span class="small sub">Its level in that report: {e(kit.word(level).lower())}.</span>' if level else ""
    return f'<div class="side"><span>{kit.prose(said)}</span>{words}</div>'


def _sides(c: dict[str, Any]) -> str:
    return kit.pairs([("Before", _side(c["before"])), ("After", _side(c["after"]))])


def _why(c: dict[str, Any]) -> str:
    return f'<div><h4 class="more-k">Why it matters</h4><p class="c-why">{e(c["why"])}</p></div>' if c["why"] else ""


# A direction as a tile's tint: green got better, red got worse, grey was not
# called a change. The checks that were fine both times keep the report's green.
_TINT = {"better": "lv-green", "worse": "lv-red", "same": "lv-grey", "uncompared": "lv-grey",
         "fine": "lv-green", "unchecked": "lv-grey"}


def _check_tile(c: dict[str, Any], rows: list[dict[str, Any]], noun: str, plural: str, several: bool) -> str:
    """A check that found something on a side: its icon, its title and which
    way it moved; before and after; its sentence; under Details why it
    matters, what each report said of it, and its rows before and after."""
    key = c["key"]
    head = kit.tile_head(c["id"], e(c["title"]), right_html=kit.move_pill(c["movement"]), tag="h3",
                         title_id=f"t-{key}")
    return (f'<article class="tile chk {_TINT[c["group"]]}" id="check-{e(key)}" data-id="{e(key)}" '
            f'data-group="{c["group"]}" aria-labelledby="t-{e(key)}">{head}{_figures(c)}'
            + (f'<p class="c-said">{kit.prose(c["text"])}</p>' if c["text"] else "")
            + kit.more(f'<div class="more-txt">{_why(c)}{_sides(c)}</div>'
                       f'<div class="more-m">{_measurements(c, rows, noun, plural, several)}</div>')
            + "</article>")


_QUIET_TILE = {"fine": ("fine", "Fine both times", "{n} {checks} ran both times and found nothing above {their} limit"),
               "unchecked": ("not_checked", "Not checked", "{n} {checks} with nothing to compare")}
# The movement each of those tiles is named after: a row says its own only
# where it is another.
_OWN = {"fine": moves.FINE_BOTH, "unchecked": moves.NOT_CHECKED}


def _quiet(group: str, items: list[dict[str, Any]], by_check: dict[str, list[dict[str, Any]]], noun: str,
           plural: str, several: bool) -> str:
    """The checks that were fine both times, or that were not checked: one
    wide tile, a row per check that opens to why it matters, what each report
    said of it, and its rows."""
    if not items:
        return ""
    icon, word, sub = _QUIET_TILE[group]
    n = len(items)
    sub = sub.format(n=n, checks="check" if n == 1 else "checks", their="its" if n == 1 else "their")
    out = []
    for c in items:
        chip = "" if c["movement"] == _OWN[group] else f'<span class="grp-w">{kit.move_pill(c["movement"])}</span>'
        out.append(f'<details class="grp-r" id="check-{e(c["key"])}" data-id="{e(c["key"])}" data-group="{c["group"]}">'
                   f'<summary>{kit.icon_tile(c["id"])}<span class="grp-t"><span class="grp-n">{e(c["title"])}</span>{chip}'
                   f'<span class="grp-s">{kit.prose(c["text"])}</span></span>{kit.drawn("chev")}</summary>'
                   f'<div class="grp-b">{_why(c)}{_sides(c)}'
                   f'{_measurements(c, by_check.get(c["id"], []), noun, plural, several)}</div></details>')
    return (f'<article class="tile grp wide {_TINT[group]}" id="group-{group}" aria-labelledby="group-{group}-h">'
            + kit.tile_head(icon, e(f"{word} · {n}"), sub, tag="h3", title_id=f"group-{group}-h")
            + f'<div class="grp-list">{"".join(out)}</div></article>')


# ---------------------------------------------------------------------------
# the blocks of the page, top to bottom


def _overview(checks: list[dict[str, Any]], rule: str) -> str:
    """How many checks moved which way, each count leading to the first check
    it counts, and under them how a movement is decided."""
    count: dict[str, int] = {}
    first: dict[str, str] = {}
    for c in checks:
        count[c["group"]] = count.get(c["group"], 0) + 1
        first.setdefault(c["group"], f'check-{c["key"]}')
    items = [("better", kit.move_icon(moves.BETTER), "Got better"),
             ("same", kit.move_icon(moves.NO_CHANGE), "Did not change")]
    if count.get("worse"):
        items.append(("worse", kit.move_icon(moves.WORSE), "Got worse"))
    if count.get("uncompared"):
        items.append(("uncompared", kit.move_icon(moves.NOT_COMPARED), "Not compared"))
    items += [("fine", kit.icon("green"), "Fine both times"), ("unchecked", kit.icon("grey"), "Not checked")]
    rows = []
    for group, icon, word in items:
        n = count.get(group, 0)
        inner = f'{icon}<span>{e(word)}</span><b>{n}</b>'
        rows.append(f'<a class="lgd" href="#{e(first[group])}" data-view="{group}">{inner}</a>' if n
                    else f'<span class="lgd zero" data-view="{group}">{inner}</span>')
    total = len(checks)
    return ('<aside class="tile ov" aria-labelledby="ov-h">'
            + kit.tile_head("checks", e(f"{total} {'check' if total == 1 else 'checks'}"), title_id="ov-h")
            + f'<nav class="legend" aria-label="Checks by which way they moved">{"".join(rows)}</nav>{rule}</aside>')


def _rule(noun: str, plural: str) -> str:
    """How a movement is decided, in a sentence each, with the numbers `moves` holds."""
    share, launch = f"{moves.SHARE:.0%}", f"{moves.LAUNCH_SHARE:.0%}"
    rows = [
        (moves.BETTER, "Better, worse",
         f"What the check found, added up, changed by at least {share} and by at least {launch} of the {noun}, "
         f"and every {noun} of one side is beyond every {noun} of the other. It takes {moves.LEAST_RUNS} {plural} a side."),
        (moves.GONE, "Gone, new", "The same, where one of the two sides found nothing at all."),
        (moves.NO_CHANGE, "No change",
         f"The check found something on a side, and the change is smaller than that, or single {plural} of the two "
         f"sides overlap, or the {plural} are too few. Its sentence says which."),
        (moves.NOT_COMPARED, "Not compared",
         "The check ran both times, but not by one measure: its thresholds changed, the version of echolot "
         "that read it did, or both sides are the same recordings. Its sentence says which."),
        (moves.FINE_BOTH, "Fine both times", "The check ran both times and found nothing above its limit."),
        (moves.NOT_CHECKED, "Not checked",
         "The check could not run on one side or on both, so there is nothing to compare."),
    ]
    listed = '<ul class="quiet-list">' + "".join(
        f"<li>{kit.move_icon(m)}<div><b>{e(name)}</b><p>{e(said)}</p></div></li>" for m, name, said in rows) + "</ul>"
    tail = (f'<p class="small sub measure">What a check found is added up as a typical {noun} has it: something '
            f"seen in one {noun} of three adds nothing. The verdict at the top is decided the same way, by the "
            f"whole {noun}: a change of at least {share}, with more than half of the faster side's {plural} "
            f"beating the fastest {noun} of the slower side, and, where both reports keep each {noun}'s window, a "
            f"move that holds as the technical comparison's rows do, 95% sure. A move that holds past "
            f"{launch} of the {noun}, 95% sure, and is not called a change, under {share} or with single "
            f"{plural} of the two sides overlapping, is slower or faster. A launch that runs past its first frame, "
            "to the app's reportFullyDrawn, is judged to that first frame as well, the same way: the verdict is "
            "the one of the two that moved, and two that moved opposite ways are not called a change. "
            f"A window that runs to the end of "
            f"the recording is as "
            f"long as the recording, and is judged by the share of frames the app made late instead, the same way "
            f"and by at least one frame in a hundred.</p>")
    return kit.fold("How a movement is decided", listed + tail)


def _section(checks: list[dict[str, Any]], by_check: dict[str, list[dict[str, Any]]], noun: str, plural: str,
             several: bool) -> str:
    """What changed, check by check: the counts beside a tile per check that
    found something, in the reading's order, then the ones fine both times
    and the ones not checked."""
    total = len(checks)
    said = (f"{total} {'check' if total == 1 else 'checks'}, the ones that got worse first. Each says what it "
            "looked at and what changed between the two.")
    tiles = "".join(_check_tile(c, by_check.get(c["id"], []), noun, plural, several) for c in checks if not c["quiet"])
    fine = [c for c in checks if c["quiet"] and c["group"] == "fine"]
    unchecked = [c for c in checks if c["quiet"] and c["group"] != "fine"]
    tiles += (_quiet("fine", fine, by_check, noun, plural, several)
              + _quiet("unchecked", unchecked, by_check, noun, plural, several))
    return ('<section aria-labelledby="mv-h"><div class="sec-h"><h2 class="h2" id="mv-h">What changed, check by check</h2>'
            f'<p class="sub measure">{e(said)}</p></div><div class="checks"><div class="c-side">'
            f'{_overview(checks, _rule(noun, plural))}</div><div class="grid">{tiles}</div></div></section>')


def _every_row(cmp: dict[str, Any], noun: str, plural: str, several: bool) -> str:
    """Every row of the comparison on one axis, the largest moves first."""
    rows = [r for r in cmp.get("rows") or [] if isinstance(r, dict)]
    shown = rows[:ROWS_SHOWN]
    bars = _bars(shown, noun, plural, several, by_check=True)
    if not bars:
        return ""
    more = len(rows) - len(shown)
    said = (f"The {len(shown)} rows that moved most, of {len(rows)}. The others are in the table of the technical "
            "comparison below." if more > 0 else
            f"{len(rows)} {'row' if len(rows) == 1 else 'rows'}, the ones that moved most first.")
    return kit.closed_tile("checks", "Every row, before and after", f'<p class="small sub measure">{e(said)}</p><div>{bars}</div>')


def _technical(cmp: dict[str, Any]) -> str:
    """The last fold: comparison.md as it is written."""
    try:
        written = md.to_html(compare_mod.to_markdown(cmp))
    except (KeyError, TypeError, AttributeError, ValueError) as err:
        # A file that is a comparison by its reading and holds little else.
        written = (f'<p class="sub">The technical comparison cannot be written out: this comparison.json lacks '
                   f'what it is written from ({e(type(err).__name__)}: {e(err)}).</p>')
    return kit.closed_tile("doc", "The full technical comparison", f'<div class="md">{written}</div>')


def render(cmp: dict[str, Any], *, steps: Sequence[tuple[str, str | None, bool]] = (),
           policy: str | None = None, again: dict[str, Any] | None = None,
           ahead: dict[str, Any] | None = None) -> str:
    """The page for a comparison, as one self-contained HTML document.

    `cmp` is a comparison with its plain reading in it (`has_reading`): what
    `compare --html` builds and what it writes to comparison.json. `steps` is
    the path in the top bar, for a page that has others to go to (`echolot
    ui`); a page written to disk has none. `policy` is the content policy of
    a page that is served (`kit.SERVED`).

    `again` is said where the scenario's latest report is the comparison's
    newer side read again since (`check.Compared`): `at`, when that report
    was written, and `hunt`, the investigation that filed it, or None. Only
    a served page knows the report beside it; one on disk has none.

    `ahead` is what a served page offers once it is read, each part where
    the server takes it: `report`, the address of the report the
    comparison's "After" is; `dig`, Dig deeper into what got worse, with
    `action`, where it is sent, `fields`, the press's fields already drawn
    (`dig_page.hidden`), and `titles`, the checks it ticks; `check`, the
    Check again button already drawn (`start_page.again`). Dig deeper also
    stands under the verdict. A page on disk has none of them.
    """
    if not has_reading(cmp):
        raise ValueError("this comparison carries no plain reading: write it with `echolot compare --html`")
    wrong = misshapen(cmp)
    if wrong:
        raise ValueError(f"this comparison does not read: {wrong}; write it again with `echolot compare --html`")
    reading = cmp["plain"]
    w = reading["window"]
    noun, plural = _words(w.get("noun"))
    several = max((w.get("before") or {}).get("runs") or 1, (w.get("after") or {}).get("runs") or 1) > 1
    checks = _checks(reading)
    by_check: dict[str, list[dict[str, Any]]] = {}
    for row in cmp.get("rows") or []:
        if isinstance(row, dict):
            by_check.setdefault(str(row.get("detector") or ""), []).append(row)
    section = _section(checks, by_check, noun, plural, several) if checks else ""
    ahead = ahead or {}
    go = _dig(ahead["dig"], "go-dig") if ahead.get("dig") else ""
    main = ('<main><div class="stack cmp">' + _verdict(reading, _again(again, cmp.get("generated_at")), go, cmp.get("names"))
            + section + _ahead(ahead)
            + f'<div class="stack folds">{_every_row(cmp, noun, plural, several)}{_technical(cmp)}</div>'
            + "</div></main>")
    body = f'<div class="page">{kit.topbar([reading.get("process"), reading.get("scenario")], steps)}{main}</div>'
    title = "echolot comparison" + (f": {reading['scenario']}" if reading.get("scenario") else "")
    return kit.document(title, body, css=CSS, js=JS, policy=policy)
