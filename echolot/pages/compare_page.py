"""The comparison as a page a person reads: `comparison.html`, beside
`comparison.json`.

`comparison.md` is a table for an agent and a terminal. This is the same
comparison for someone who has just changed their code and pressed "Check
again": a verdict (better, worse, no clear change) and the notes under it in
a tile beside the whole window before and after as a chart; then the counts
of which way the checks moved, beside a tile per check that found something,
with its findings added up on each side. A check's Details opens it in place:
its sentence, what each report said of that check, and its rows as bars,
before above after. Served by `echolot ui`, it ends with what to do next:
dig deeper into what got worse, see the report, check again.

A tile says what it shows and no more: what explains it (that the "After"
was read again, what a colour means, how many checks there are and how a
movement is decided, what a check's figures add up to, what each button
leads to) waits under the tile's Details, in the page all the same, for a
reader who opens it. A check's card whose pill seems to say otherwise than
its two figures (no change while they moved, worse while they went down)
keeps one line in sight that says why.

Everything said about a check is the comparison's own plain reading
(`echolot/moves.py`, the key `plain`): the verdict, the notes, each check's
movement and sentence. The page adds labels and nothing else, and judges
nothing. The bars are the comparison's rows as they are, and the technical
comparison under the last fold is comparison.md itself, as HTML.

A colour here says which way something moved. On the report the same colour
says how much attention a check needs, and the page says so in words, once,
under the verdict's Details, where a reader meets the first pill.

One file, nothing fetched, and the same comparison gives the same bytes.
"""

from __future__ import annotations

import re
from collections.abc import Callable
from typing import Any

from .. import compare as compare_mod
from .. import files, moves, plain
from .. import merge as merge_mod
from .. import render as render_mod
from ..words import Said, said_from
from . import answer_page, i18n, kit, md, report_page
from .i18n import markup, t
from .kit import e
from ..words import is_number as _is_number

CSS = ("base.css", "tiles.css", "compare.css")
JS = ("base.js", "rove.js")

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
_BECAME = {compare_mod.VANISHED: "cmp.became.gone", compare_mod.APPEARED: "cmp.became.new",
           compare_mod.GREW: "cmp.became.larger", compare_mod.SHRANK: "cmp.became.smaller",
           compare_mod.STEADY: "cmp.became.same"}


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


# A report an investigation filed, by where it files them (`hunt.home`).
_FILED = re.compile(r"[\\/]hunts[\\/](\d+)[\\/]reports[\\/](\d+)\.json$")


def filed_round(cmp: dict[str, Any]) -> tuple[int, int] | None:
    """The investigation and its round whose report is the comparison's
    "Before", where an investigation filed it (the answer's Check again
    compares with its last round); None for the check before."""
    filed = _FILED.search(str((cmp.get("before") or {}).get("path") or ""))
    return (int(filed[1]), int(filed[2])) if filed else None


def _n(base: str, noun: str, **params: Any) -> str:
    """A message that names what the window is, a launch or a run, in the
    words the language has for it (the catalog has one for each)."""
    return t(f"{base}.{noun if noun in ('launch', 'run') else 'launch'}", **params)


# ---------------------------------------------------------------------------
# the verdict, its notes, and the window before and after


def _colours(noted: bool) -> str:
    """What a colour means here, said once: a direction. The notes under the
    verdict, where there are any, carry a level of attention as the report
    does, so the sentence names them."""
    return t("cmp.colours_noted" if noted else "cmp.colours")


_SLOT = "\x00when\x00"


def _again(again: dict[str, Any] | None, made: Any) -> str:
    """Where the latest report is this comparison's "After" read again, the
    same recordings with the same config: when, whose agent where an
    investigation filed it, and that the comparison still holds. Read again
    with a new time limit (`limit`), that the comparison was made before the
    limit changed: what it measured holds, what it says of the limit is of
    the old one. Nothing otherwise. Both moments are said as the pages say a
    day, the moment itself on hover (#1794)."""
    if not again:
        return ""
    day, today = answer_page._day(again.get("at"), True)
    if day:
        head = e(t("cmp.again.at_today" if today else "cmp.again.at", at=_SLOT)).replace(_SLOT, day)
    else:
        head = e(t("cmp.again.since"))
    who = t("cmp.again.who_hunt", n=again["hunt"]) if again.get("hunt") else t("cmp.again.who")
    then = _made(made, again.get("at"))
    if again.get("limit"):
        read = t("cmp.again.read_limit", who=who)
        holds = e(t("cmp.again.limit_made", then=_SLOT)).replace(_SLOT, then) if then else e(t("cmp.again.limit"))
    else:
        read = t("cmp.again.read", who=who)
        holds = e(t("cmp.again.holds_made", then=_SLOT)).replace(_SLOT, then) if then else e(t("cmp.again.holds"))
    return f'<p class="small sub" id="cmp-again"><b>{head}</b> {e(read)} {holds}</p>'


def _made(made: Any, read: Any) -> str:
    """When the comparison was made, as markup for the sentence after the
    reading again: on the day of that reading, its clock alone, "at 11:05",
    the day said once; on another, the day as the pages say a day, "on 7
    December, 11:05", "today, 11:05". The moment itself on hover; nothing
    for no moment."""
    at, then = answer_page._at(read), answer_page._at(made)
    if then is None:
        return ""
    if at is not None and at.astimezone().date() == then.astimezone().date():
        iso = e(then.isoformat())
        clock = f'<time datetime="{iso}" title="{iso}">{e(then.astimezone().strftime("%H:%M"))}</time>'
        return e(t("cmp.again.made_at", time=_SLOT)).replace(_SLOT, clock)
    day, today = answer_page._day(made, True)
    return e(t("cmp.again.made_today" if today else "cmp.again.made_on", day=_SLOT)).replace(_SLOT, day)


def _emulator(cmp: dict[str, Any]) -> str:
    """That both rounds were recorded on an emulator, where they were
    (#1390): `compare` refuses an emulator's round against a phone's, so
    two that went through are both of one kind."""
    sides = [cmp.get(side) for side in ("before", "after")]
    if not all(isinstance(side, dict) and side.get("emulator") is True for side in sides):
        return ""
    return f'<p class="small sub measure" id="cmp-emulator" role="note">{e(t("cmp.emulator"))}</p>'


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
    kinds = t("cmp.side.kinds", n=n)
    if sides["after"] and sides["before"]:
        where = t("cmp.side.both", after=len(sides["after"]), before=len(sides["before"]))
    else:
        where = t("cmp.side.after_only") if sides["after"] else t("cmp.side.before_only")
    longest = max((float(r["total_ms"]) for rows in sides.values() for r in rows if _is_number(r.get("total_ms"))),
                  default=None)
    each = "" if longest is None else (_n("cmp.side.each_one", noun, took=plain.hum(longest)) if n == 1
                                       else _n("cmp.side.each_most", noun, took=plain.hum(longest)))
    return t("cmp.side.ran", kinds=kinds, where=where, each=each) + t("cmp.side.tail")


# The report's words for the stretch it measured, which it keeps as they are
# for the files it wrote before, and the page's word for it (#1635): the page
# in English says "measurement" where the report's English says "window".
_MEASUREMENT = (("The window changed", "cmp.measurement.changed"),
                ("The window is not the same on the two sides", "cmp.measurement.not_same"),
                ("the config changed the window's", "cmp.measurement.anchors"))


def measurement(text: Any) -> Any:
    """`text` as the page in English says it: the report's "window" in it as
    the measurement. A page in another language says its sentences through
    its catalog, and a text it could not say stays the report's, whole."""
    if i18n.active() != i18n.SOURCE or not isinstance(text, str):
        return text
    for english, key in _MEASUREMENT:
        text = text.replace(english, t(key))
    return text


def _notes(reading: dict[str, Any], names: Any = None) -> str:
    """The reading's notes under the verdict. The one on work only one side
    has is said in one line, with what the reading says of it, names and
    all, in a fold under it (`_one_side`)."""
    noun, _ = _words((reading.get("window") or {}).get("noun"))
    items = []
    for n in moves.said_notes(reading):
        tone, title, text = kit.tone(n.get("attention")), str(i18n.said(n["title"])), str(i18n.said(n["text"]))
        text = measurement(str(i18n.engine(text)) if not isinstance(n["text"], Said) else text)
        short = _one_side(names, noun) if n.get("id") == "names" else None
        listed = text.removesuffix(moves.NAMES_TAIL)
        items.append((tone, title, short, kit.fold(t("cmp.names"),
                                                   f'<p class="small">{kit.prose(i18n.engine(listed))}</p>'))
                     if short else (tone, title, text))
    return kit.notes(items)


def _verdict(reading: dict[str, Any], again: str = "", go: str = "", names: Any = None, warned: str = "",
             go_said: str = "") -> str:
    """The tile at the top: the large pill with the scenario's name beside
    it, the headline, the sentence, that both rounds were an emulator's,
    Dig deeper where something got worse and a served page can start it,
    the page's one primary, and the notes; under Details, what Dig deeper
    ticks (`go_said`), a line where the latest report is this comparison's
    "After" read again, and what a colour means on this page; beside them
    the whole window before and after."""
    v = reading["verdict"]
    headline, text = (measurement(i18n.said(part)) for part in moves.said_verdict(reading))
    scenario = f'<span class="small sub">{e(reading["scenario"])}</span>' if reading.get("scenario") else ""
    noted = _notes(reading, names)
    told = f'{go_said}{again}<p class="small sub">{e(_colours(bool(noted)))}</p>'
    return (f'<article class="tile cmp-h" aria-labelledby="cmp-h"><div class="cmp-say">'
            f'<div class="rowf">{kit.move_pill(v.get("movement"), large=True)}{scenario}</div>'
            f'<h1 class="h1" id="cmp-h">{kit.heading(headline)}</h1>'
            f'<p class="lead">{kit.prose(text)}</p>{warned}{go}{noted}'
            f'{kit.fold(t("kit.details"), told, "foot")}</div>{_window(reading)}</article>')


# ---------------------------------------------------------------------------
# what to do next, on a served page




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
            f'<button type="submit" class="btn primary">{e(t("cmp.dig_worse"))}</button></form>')


def _ahead(ahead: dict[str, Any]) -> str:
    """What to do once the page is read, each where the server offers it, as
    a row of buttons: see the report the comparison's "After" is, and check
    the app again; under Details, what each of them does. Dig deeper into
    what got worse is the page's primary and stands under the verdict
    alone: a card never repeats it."""
    do, said = [], []
    if ahead.get("report"):
        do.append(f'<a class="btn line" href="{e(ahead["report"])}">{e(t("start.see_report"))}</a>')
        said.append(f'<p><b>{e(t("cmp.ahead.report"))}</b> {e(t("cmp.ahead.report_said"))}</p>')
    if ahead.get("check"):
        do.append(ahead["check"])
        said.append(f'<p><b>{e(t("answer.again.lead"))}</b> {e(t("cmp.ahead.check"))}</p>')
    if not do:
        return ""
    return ('<section class="tile next" id="next" aria-labelledby="next-h">'
            f'<h2 class="t-title" id="next-h">{e(t("cmp.ahead.title"))}</h2>'
            f'<div class="next-do">{"".join(do)}</div>'
            + kit.fold(t("kit.details"), "".join(said), "foot") + "</section>")


def _window_row(name: str, side: dict[str, Any], noun: str, plural: str, quiet: bool,
                say: Callable[[float], str] = plain.hum) -> tuple[dict[str, Any], list[float]]:
    """One side of the window as a row of a chart. A report keeps the median,
    the fastest and the slowest launch: with three launches those are all of
    them, with more they are the two ends. `say` says the median and the
    range, as the verdict above says it, in the unit of the chart's axis
    (`_window`)."""
    ms, low, high, runs = float(side["ms"]), float(side["low_ms"]), float(side["high_ms"]), side.get("runs") or 1
    if runs == 1:
        dots, notes = [ms], [_n("report.one", noun)]
        tip = [name, i18n.figure(f"{kit.exact(ms)} ms")]
    else:
        dots = [low, ms, high] if runs == 3 else [low, high]
        notes = [_range(say(low), say(high))] if low != high else []
        notes.append(_n("cmp.runs", noun, n=runs))
        tip = [name, t("report.tip.median", value=kit.exact(ms)),
               _n("report.tip.each", noun, values=" · ".join(kit.exact(v) for v in dots)) if runs == 3 else
               _n("cmp.tip.ends", noun, low=kit.exact(low), high=kit.exact(high), n=runs)]
    return ({"name": name, "mono": False, "value": ms, "dots": dots, "figure": say(ms),
             "notes": notes, "tip": tip, "quiet": quiet}, [ms, low, high])


def _range(low: str, high: str) -> str:
    """From one time to another, the unit said once when both have it: "2.0 – 2.2 s"."""
    for unit in (" ms", " s"):
        if low.endswith(unit) and high.endswith(unit):
            return f"{i18n.decimal(low[:-len(unit)])} – {i18n.figure(high)}"
    return f"{i18n.figure(low)} – {i18n.figure(high)}"


def _measured(*sides: dict[str, Any]) -> bool:
    return all(_is_number(s.get(k)) and s[k] > 0 for s in sides for k in ("ms", "low_ms", "high_ms"))


# How far past the largest median the window's chart reaches to draw the
# limit on its axis; a limit further off is a mark past the axis's end.
LIMIT_REACH = 2.0


def _as_set(budget: float) -> str:
    """A limit past the axis's end, said the way a person set it, "5 s":
    a label and no tick, so the chart's unit does not bind it."""
    said = plain.hum_limit(budget)
    return said.replace(".0 s", " s") if said.endswith(".0 s") else said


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
    budget = w.get("budget_ms") if _is_number(w.get("budget_ms")) and w["budget_ms"] > 0 else None

    # The chart's axis is in the unit the verdict says the two medians in, and every figure on it too (#1491):
    # whole milliseconds where both are under a second (`plain.hum_pair`, #1643).
    seconds = max(float(b["ms"]), float(a["ms"])) >= 1000

    def say(ms: float) -> str:
        # The whole window's median in the form the note of the limit says the one after in (#1482).
        said = plain.hum_beside(ms, float(a["ms"]), budget)
        if said.endswith(" s") == seconds:
            return said
        return f"{ms / 1000:.2f} s" if seconds else f"{kit.ms(ms)} ms"

    before, seen_b = _window_row(_n("cmp.win.whole_before", noun) if two else t("cmp.before"), b, noun, plural,
                                 quiet=True, say=say)
    after, seen_a = _window_row(_n("cmp.win.whole_after", noun) if two else t("cmp.after"), a, noun, plural,
                                quiet=False, say=say)
    rows, seen = [before, after], seen_b + seen_a
    if two:
        for name, side, quiet in ((t("cmp.win.first_before"), fb, True), (t("cmp.win.first_after"), fa, False)):
            row, values = _window_row(name, side, noun, plural, quiet=quiet, say=say)
            rows.append({**row, "unmarked": True})
            seen += values
    # A limit far past the medians would squeeze their bars into the axis's
    # first eighth: past twice the largest of them, the axis ends at them and
    # the limit is a mark past its end (#1645).
    past = bool(budget) and budget > LIMIT_REACH * max(seen)
    top = kit.nice_top(max(seen + ([budget] if budget and not past else [])))
    exact = b.get("runs") == 3 and a.get("runs") == 3
    several = (b.get("runs") or 1) > 1 or (a.get("runs") or 1) > 1
    dot = (_n("report.key.each", noun) if exact else _n("cmp.key.ends", noun)) if several else None
    set_at = (plain.hum_limit(budget) if seconds else f"{kit.ms(budget)} ms") if budget else ""
    limit = ((_n("cmp.key.limit_whole", noun, limit=set_at) if two else
              t("cmp.key.limit", limit=set_at)) if budget and not past else None)
    key = kit.chart_key(t("report.key.median") if several else _n("cmp.key.the", noun), dot, limit)
    title = _n("cmp.win.title_first", noun) if two else _n("cmp.win.title", noun)
    return ('<div class="cmp-fig">'
            + kit.chart(rows, top, mark=budget, title=title, per=1000.0 if seconds else 1.0,
                        past=t("cmp.limit_past", limit=_as_set(budget)) if past else "",
                        unit=(t("cmp.unit.s_median") if several else t("cmp.unit.s")) if seconds else report_page.chart_unit(several))
            + key + "</div>")


# ---------------------------------------------------------------------------
# a check: one item of the reading, as the page shows it


# A check gone or new opens with a sentence of the comparison's and quotes
# what its report found on the other side: the message, and the side it quotes.
_QUOTED = {moves.GONE: ("cmp.said.gone_text", "This check finds nothing now. Before: ", "before"),
           moves.NEW: ("cmp.said.new_text", "This check found nothing before. Now: ", "after")}
# `frame_jank` where one side drew none of the app's frames (`moves._drew_none`):
# that side's sentence, then what the other side's report said of its frames.
_DREW = {side: (key, f"{side.capitalize()}, {plain.NONE_DRAWN[0].lower()}{plain.NONE_DRAWN[1:]} "
                     f"{other.capitalize()}: ", other)
         for side, other, key in (("after", "before", "cmp.said.drew_none.after"),
                                  ("before", "after", "cmp.said.drew_none.before"))}


def _said_check(did: str, item: dict[str, Any], times: Callable[[float], str] | None = None) -> str:
    """What the reading says of a check, in the page's language (#1606): its
    sentences read back as the comparison's messages (`i18n.engine`); for a
    check gone or new, or one whose side drew no frames, its opening and
    what its report found, where that is said in the page's language too
    (`i18n.said`, or the detector's own words); for a check fine both
    times, its detector's own words where they are the header's
    (`i18n.detector`). Anything else keeps the reading's English. `times`
    writes the times of a report's sentence, as the card's head does."""
    text = str(item.get("text") or "")
    drew = _drew_none_said(did, item, text)
    if drew is not None:
        return drew
    quoted = _QUOTED.get(item.get("movement"))
    if quoted:
        key, lead, side = quoted
        found = (item.get(side) or {}).get("found")
        said = i18n.said(found, times=times or False)
        if found and text == lead + str(found) and said is not found:
            return t(key, found=str(said))
    if i18n.active() == i18n.SOURCE:
        return text
    said = i18n.engine(text)
    return said if said != text else i18n.detector(did, "clean", text)


def _drew_none_said(did: str, item: dict[str, Any], text: str) -> str | None:
    """A check's sentence that says a side drew no frames, as the page says
    it in every language (#1635): through the catalogs, which say "during the
    measurement" where the report's own sentence (`plain.NONE_DRAWN`) says
    "in the window", as a report keeps it for its older files. What the
    other side's report said goes in its words, said in the page's language
    where it can be; where it cannot, the reading's text as it is. None for
    any other sentence."""
    if text == plain.NONE_DRAWN:
        return t("cmp.said.none_drawn")
    for key, lead, side in _DREW.values():
        if item.get("movement") == moves.NOT_COMPARED and text.startswith(lead):
            rest, found = text[len(lead):], (item.get(side) or {}).get("found")
            said = (t("cmp.said.none_drawn") if rest == plain.NONE_DRAWN
                    else i18n.said(found) if found and rest == str(found) else i18n.detector(did, "clean", rest))
            if i18n.active() == i18n.SOURCE or (said is not found and said != rest):
                return t(key, found=str(said))
            return None
    return None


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
        item = {**item, "before": _found_said(item.get("before")), "after": _found_said(item.get("after"))}
        c = {"item": item, "id": did, "key": key, "movement": movement,
             "group": GROUP.get(movement, "unchecked"), "quiet": movement in _QUIET or movement not in GROUP,
             "title": i18n.detector(did, "title", str(item.get("title") or did)),
             "why": i18n.detector(did, "why", str(item.get("why") or "")),
             "before": item.get("before") or {}, "after": item.get("after") or {}}
        # Every time the card says, in its head's unit and precision (#1627).
        unit = _unit(c)
        c["times"] = lambda ms, unit=unit: in_unit(ms, unit)
        c["text"] = _said_check(did, {**item, "text": _as_head(str(item.get("text") or ""), c)}, c["times"])
        out.append(c)
    return out


def _found_said(side: Any) -> dict[str, Any]:
    """A side of a check, its `found` the `Said` that `comparison.json` keeps
    beside the English (`found_said`), so that a page drawn from the file
    says the report's sentence in its language as one drawn as it is built
    does. Where the two no longer agree, the English as it is."""
    side = side if isinstance(side, dict) else {}
    found = side.get("found")
    if isinstance(found, str) and not isinstance(found, Said) and "found_said" in side:
        said = said_from(side["found_said"], found)
        if said is not None:
            return {**side, "found": said}
    return side


def _figure(c: dict[str, Any], side: dict[str, Any]) -> float | str:
    """A side's findings added up, as a cell says it: its milliseconds, or in
    words `nothing` for a side that found none and `at times` for findings no
    typical launch has, and a dash where there is no figure to give."""
    if c["movement"] == moves.FINE_BOTH or side.get("attention") == plain.NOT_CHECKED:
        return "–"
    ms = side.get("ms")
    if ms is None:
        return "–" if c["movement"] == moves.NOT_CHECKED else t("cmp.fig.nothing")
    if not _is_number(ms):
        return "–"
    return float(ms) if ms > 0 else t("cmp.fig.at_times")


def in_one_unit(values: list[float]) -> list[str]:
    """Times said in one unit, the one the largest of them takes: seconds
    from a second up, to the hundredth ("2.12 s", "0.05 s"), milliseconds
    below it ("200 ms", "50 ms"). A comparison that reads "0.2 s → 50 ms"
    makes the reader convert before they can compare."""
    unit = "s" if values and max(values) >= 1000 else "ms"
    return [in_unit(v, unit) for v in values]


def in_unit(v: float, unit: str) -> str:
    """A time in `unit` as `in_one_unit` says it: "304 ms", or "3.16 s"."""
    if unit == "ms":
        return f"{kit.ms(v)} ms"
    return f"{v / 1000:.{2 if v >= 10 else 3}f}".rstrip("0").rstrip(".") + " s" if v >= 1 else "< 0.001 s"


def _unit(c: dict[str, Any]) -> str:
    """The unit a card's head says its two figures in (`in_one_unit`)."""
    sides = [v for v in (_figure(c, c["before"]), _figure(c, c["after"])) if isinstance(v, float)]
    return "s" if sides and max(sides) >= 1000 else "ms"


def _as_head(text: str, c: dict[str, Any]) -> str:
    """The reading's sentence of a check with its two sums as the card's head
    writes them, "went from 304 ms to 858 ms" under "304 ms → 858 ms", not
    "from 0.3 s to 0.9 s" (#1627). A sum said in words stays in words, and a
    sentence that does not say the two sums as the reading writes them
    stays as it is."""
    unit = _unit(c)

    def amount(ms: Any) -> str:
        return "nothing" if ms is None else plain.hum(ms) if ms > 0 else "next to nothing"

    def head(ms: Any) -> str:
        return in_unit(float(ms), unit) if _is_number(ms) and ms > 0 else amount(ms)

    b, a = c["before"].get("ms"), c["after"].get("ms")
    if not all(ms is None or _is_number(ms) for ms in (b, a)):
        return text
    for lead, mid, end in (("went from ", " to ", "."), ("was ", " before and ", " after.")):
        old = f"{lead}{amount(b)}{mid}{amount(a)}{end}"
        if old in text:
            return text.replace(old, f"{lead}{head(b)}{mid}{head(a)}{end}", 1)
    return text


def _pair(c: dict[str, Any], before: dict[str, Any], after: dict[str, Any]) -> list[tuple[str, bool]]:
    """A side before and after as a card says them (`_figure`), the two times
    in one unit (`in_one_unit`), each with whether it is said in words."""
    sides = [_figure(c, before), _figure(c, after)]
    numbers = iter(in_one_unit([v for v in sides if isinstance(v, float)]))
    return [(next(numbers), False) if isinstance(v, float) else (v, v != "–") for v in sides]


def _figures(c: dict[str, Any]) -> str:
    """What a check found, added up, before and after, the after large, the
    two in one unit; a side said in words is set as words, not as a figure.
    The arrow is a picture: a screen reader hears which figure is which."""
    (b, bw), (a, aw) = _pair(c, c["before"], c["after"])
    return (f'<div class="ba"><span class="vh">{e(t("cmp.vh.before"))} </span>'
            f'<span class="ba-b{" ba-w" if bw else ""}">{e(i18n.figure(b))}</span>'
            f'<span class="ba-to" aria-hidden="true">{kit.drawn("arrow")}</span>'
            f'<span class="vh">{e(t("cmp.vh.after"))} </span>'
            f'<span class="ba-a{" ba-w" if aw else ""}">{e(i18n.figure(a))}</span></div>')


# Why a sum that moved is not called a change (`moves._check`, `uncounted`), in a line.
_UNCOUNTED = ("few", "share", "launch", "overlap")


def _resolved(c: dict[str, Any], noun: str) -> str:
    """The line a card keeps in sight where its pill says what its figures
    seem not to: a check judged by its main thread's findings, their sums
    before and after; a check whose figures moved and that is not called a
    change, why not. Nothing where the two agree."""
    main = c["item"].get("main")
    if isinstance(main, dict):
        (before, _), (after, _) = _pair(c, {"ms": main.get("before")}, {"ms": main.get("after")})
        said = t("cmp.held.main", before=before, after=after)
    elif (c["movement"] == moves.NO_CHANGE and c["item"].get("uncounted") in _UNCOUNTED
          and len({said for said, _ in _pair(c, c["before"], c["after"])}) > 1):
        why = c["item"]["uncounted"]
        share = _pct(moves.LAUNCH_SHARE if why == "launch" else moves.SHARE)
        said = t("cmp.held.share", share=share) if why == "share" else _n(f"cmp.held.{why}", noun, share=share)
    else:
        return ""
    return f'<p class="c-held">{e(said)}</p>'


def _side_face(face: Any, metric: str) -> dict[str, Any] | None:
    """One side of a comparison row as a lane: the bar to its median, a dot
    for each launch it was found in."""
    if not isinstance(face, dict) or not _is_number(face.get(metric)):
        return None
    return {"value": float(face[metric]), "dots": [float(v) for v in face.get("values") or [] if _is_number(v)]}


def _said(face: Any, lane: dict[str, Any] | None, when: str, noun: str, plural: str) -> str:
    """One side's exact figures, for the tooltip."""
    side = t(f"cmp.side.{when}")
    if lane is None:
        return t("cmp.tip.not_found", side=side)
    text = t("cmp.tip.value", side=side, value=kit.exact(lane["value"]))
    if len(lane["dots"]) > 1:
        text += " · " + _n("report.tip.each", noun, values=" · ".join(kit.exact(v) for v in lane["dots"]))
    runs = merge_mod.short_runs(face.get("runs")) if isinstance(face, dict) else None
    if runs:
        text += " · " + _n("report.in_k_of_n", noun, k=runs[0], n=runs[1])
    return text


def _mark(row: dict[str, Any], noun: str, plural: str, subs: list[Any],
          seconds: bool = False) -> tuple[dict[str, Any], list[float]]:
    """One row of the comparison as a row of a two-lane chart, named as the
    report page names it (`plain.where_said`). `seconds`: its figures in
    seconds, as the card's head says them (#1634)."""
    metric = str(row.get("metric") or "total_ms")
    before, after = _side_face(row.get("before"), metric), _side_face(row.get("after"), metric)
    name = plain.where_said(str(row.get("detector") or ""), row, main=bool(row.get("on_main")))

    def number(v: float) -> str:
        return str(i18n.figure(in_unit(v, "s"))).rsplit(maxsplit=1)[0] if seconds else kit.ms(v)

    unit, gone, came = (" s", "cmp.fig.gone_s", "cmp.fig.came_s") if seconds else (" ms", "cmp.fig.gone", "cmp.fig.came")
    if before and after:
        figure = f"{number(before['value'])} → {i18n.figure(number(after['value']) + unit)}"
    elif before:
        figure = t(gone, value=number(before["value"]))
    elif after:
        figure = t(came, value=number(after["value"]))
    else:
        figure = "–"
    notes = [t(_BECAME[row.get("change")]) if row.get("change") in _BECAME else ""]
    if row.get("matched_by") == "family":
        notes.append(t("cmp.family"))
    notes.append(_calls_note(row.get("calls"), noun))
    seen = [v for lane in (before, after) if lane for v in (lane["value"], *lane["dots"])]
    mono, name = not plain.is_word(name), str(i18n.said(name))
    mark = {"name": name, "mono": mono, "subs": subs, "before": before, "after": after,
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
    text = _n("cmp.calls", noun, before=f"{calls['before']:g}", after=f"{calls['after']:g}")
    if calls.get("with_frames"):
        text += t("cmp.calls_frames")
    if calls.get("shares"):
        text += _n("cmp.calls_zero", noun)
    return text


def _evidence(row: dict[str, Any]) -> str | None:
    """What tells this row from its twins, or what the detector said of it on
    the side that has it: in the page's language, a name from the trace as
    it is."""
    def say(part: str) -> str:
        return i18n.caption(part, str(row.get("detector") or ""))
    if row.get("detail"):
        return render_mod.clip_evidence(row["detail"], PANEL_DETAIL, say)
    for side in ("after", "before"):
        face = row.get(side)
        if isinstance(face, dict) and face.get("detail"):
            return render_mod.clip_evidence(face["detail"], PANEL_DETAIL, say)
    return None


def _bars(rows: list[dict[str, Any]], noun: str, plural: str, several: bool, by_check: bool = False,
          title: str = "", seconds: bool = False) -> str:
    """Rows before and after as a two-lane chart; `seconds`, its axis and
    figures in seconds, for a card whose head is (#1634)."""
    marks, values = [], []
    for row in rows:
        subs = [str(row.get("detector") or "")] if by_check else [_evidence(row)]
        mark, seen = _mark(row, noun, plural, subs, seconds)
        marks.append(mark)
        values += seen
    if not marks or not values:
        return ""
    unit = (t("cmp.unit.s_median") if several else t("cmp.unit.s")) if seconds else report_page.chart_unit(several)
    return (kit.chart2(marks, kit.nice_top(max(values)), unit=unit, title=title, per=1000.0 if seconds else 1.0)
            + kit.chart2_key(_n("report.key.each", noun) if several else None))


def _measurements(c: dict[str, Any], rows: list[dict[str, Any]], noun: str, plural: str, several: bool) -> str:
    """The technical layer of one check: its name in echolot, and its rows
    before and after as bars. For a check with no rows, that it has none."""
    out = [f'<p class="small sub">{markup("cmp.name", id=c["id"])}</p>']
    bars = _bars(rows, noun, plural, several, seconds=_unit(c) == "s")
    if bars:
        out.append(bars)
    elif c["movement"] == moves.NOT_CHECKED:
        out.append(f'<p class="small sub">{e(t("cmp.norows.unchecked"))}</p>')
    else:
        out.append(f'<p class="small sub">{e(t("cmp.norows.none"))}</p>')
    return "".join(out)


def _side(side: dict[str, Any], times: Callable[[float], str] | None = None) -> str:
    """What one report said of a check, and its level there in words: a level
    is the report's, and has no colour on this page. `times` writes the
    times of the report's sentence, as the card's head does (#1627)."""
    level = side.get("attention")
    said = i18n.said(side.get("found"), times=times or False) or (i18n.reason(side.get("reason")) if level == plain.NOT_CHECKED else None) or (
        t("cmp.side.fine") if level == plain.FINE else "")
    words = f'<span class="small sub">{e(t("cmp.side.level", level=kit.word(level).lower()))}</span>' if level else ""
    return f'<div class="side"><span>{kit.prose(said)}</span>{words}</div>'


def _sides(c: dict[str, Any]) -> str:
    times = c.get("times")
    return kit.pairs([(t("cmp.before"), _side(c["before"], times)), (t("cmp.after"), _side(c["after"], times))])


def _why(c: dict[str, Any]) -> str:
    return f'<div><h4 class="more-k">{e(t("report.why"))}</h4><p class="c-why">{e(c["why"])}</p></div>' if c["why"] else ""


# A direction as a tile's tint: green got better, red got worse, grey was not
# called a change. The checks that were fine both times keep the report's green.
_TINT = {"better": "lv-green", "worse": "lv-red", "same": "lv-grey", "uncompared": "lv-grey",
         "fine": "lv-green", "unchecked": "lv-grey"}


def _check_tile(c: dict[str, Any], rows: list[dict[str, Any]], noun: str, plural: str, several: bool,
                wide: bool = False, at: str = "") -> str:
    """A check that found something on a side: its icon, its title and which
    way it moved; before and after, and the line that says why where the
    pill seems to say otherwise (`_resolved`); under Details its sentence,
    why it matters, what each report said of it, and its rows before and
    after. `wide`: whether it takes the grid's whole width where it has two
    columns (`kit.spans`); `at`, its place where it has three (`_place`)."""
    key = c["key"]
    head = kit.tile_head(c["id"], e(c["title"]), right_html=kit.move_pill(c["movement"]), tag="h3",
                         title_id=f"t-{key}")
    return (f'<article class="tile chk{" wide" if wide else ""} {_TINT[c["group"]]}" id="check-{e(key)}" data-id="{e(key)}" '
            f'data-group="{c["group"]}" aria-labelledby="t-{e(key)}"{at}>{head}{_figures(c)}{_resolved(c, noun)}'
            + kit.more('<div class="more-txt">' + (f'<p class="c-said">{kit.prose(c["text"])}</p>' if c["text"] else "")
                       + f'{_why(c)}{_sides(c)}</div>'
                       f'<div class="more-m">{_measurements(c, rows, noun, plural, several)}</div>')
            + "</article>")


_QUIET_TILE = {"fine": ("fine", "move.fine_both", "cmp.quiet.fine"),
               "unchecked": ("not_checked", "move.not_checked", "cmp.quiet.unchecked")}
# The movement each of those tiles is named after: a row says its own only
# where it is another.
_OWN = {"fine": moves.FINE_BOTH, "unchecked": moves.NOT_CHECKED}


def _quiet(group: str, items: list[dict[str, Any]], by_check: dict[str, list[dict[str, Any]]], noun: str,
           plural: str, several: bool, wide: bool = True, at: str = "") -> str:
    """The checks that were fine both times, or that were not checked: one
    tile, as wide as the grid where `wide` (`kit.spans`), a row per check, its name, that opens to its sentence, why it
    matters, what each report said of it, and its rows."""
    if not items:
        return ""
    icon, word, sub = _QUIET_TILE[group]
    n = len(items)
    word, sub = t(word), t(sub, n=n)
    out = []
    for c in items:
        chip = "" if c["movement"] == _OWN[group] else f'<span class="grp-w">{kit.move_pill(c["movement"])}</span>'
        out.append(f'<details class="grp-r" id="check-{e(c["key"])}" data-id="{e(c["key"])}" data-group="{c["group"]}">'
                   f'<summary>{kit.icon_tile(c["id"])}<span class="grp-t"><span class="grp-n">{e(c["title"])}</span>{chip}'
                   f'</span>{kit.drawn("chev")}</summary>'
                   f'<div class="grp-b"><p class="grp-s">{kit.prose(c["text"])}</p>{_why(c)}{_sides(c)}'
                   f'{_measurements(c, by_check.get(c["id"], []), noun, plural, several)}</div></details>')
    return (f'<article class="tile grp{" wide" if wide else ""} {_TINT[group]}" id="group-{group}" '
            f'aria-labelledby="group-{group}-h"{at}>'
            + kit.tile_head(icon, e(f"{word} · {n}"), sub, tag="h3", title_id=f"group-{group}-h")
            + f'<div class="grp-list">{"".join(out)}</div></article>')


# ---------------------------------------------------------------------------
# the blocks of the page, top to bottom


def _overview(checks: list[dict[str, Any]], rule: str) -> str:
    """How many checks moved which way, each count leading to the first check
    it counts, one Tab stop moved with the arrow keys (`rove.js`); under
    Details, how many checks there are and how a movement is decided."""
    count: dict[str, int] = {}
    first: dict[str, str] = {}
    for c in checks:
        count[c["group"]] = count.get(c["group"], 0) + 1
        first.setdefault(c["group"], f'check-{c["key"]}')
    items = [("better", kit.move_icon(moves.BETTER), t("cmp.ov.better")),
             ("same", kit.move_icon(moves.NO_CHANGE), t("cmp.ov.same"))]
    if count.get("worse"):
        items.append(("worse", kit.move_icon(moves.WORSE), t("cmp.ov.worse")))
    if count.get("uncompared"):
        items.append(("uncompared", kit.move_icon(moves.NOT_COMPARED), t("move.not_compared")))
    items += [("fine", kit.icon("green"), t("move.fine_both")), ("unchecked", kit.icon("grey"), t("move.not_checked"))]
    rows = []
    for group, icon, word in items:
        n = count.get(group, 0)
        inner = f'{icon}<span>{e(word)}</span><b>{n}</b>'
        rows.append(f'<a class="lgd" href="#{e(first[group])}" data-view="{group}">{inner}</a>' if n
                    else f'<span class="lgd zero" data-view="{group}">{inner}</span>')
    total = len(checks)
    return ('<aside class="tile ov" aria-labelledby="ov-h">'
            + kit.tile_head("checks", e(t("report.checks_n", n=total)), title_id="ov-h")
            + f'<nav class="legend" data-rove aria-label="{e(t("cmp.ov.label"))}">{"".join(rows)}</nav>{rule}</aside>')


def _pct(share: float) -> str:
    """A share as the page's language writes it, `20%` or «20 %»."""
    return t("unit.pct", n=f"{share * 100:.0f}")


def _rule(noun: str, plural: str, said: str) -> str:
    """The overview's Details: how many checks there are and in what order
    (`said`), and how a movement is decided, in a sentence each, with the
    numbers `moves` holds."""
    share, launch = _pct(moves.SHARE), _pct(moves.LAUNCH_SHARE)
    rows = [
        (moves.BETTER, t("cmp.rule.better_k"), _n("cmp.rule.better", noun, share=share, launch=launch,
                                                   least=moves.LEAST_RUNS)),
        (moves.GONE, t("cmp.rule.gone_k"), t("cmp.rule.gone")),
        (moves.NO_CHANGE, t("move.no_change"), _n("cmp.rule.same", noun)),
        (moves.NOT_COMPARED, t("move.not_compared"), t("cmp.rule.uncompared")),
        (moves.FINE_BOTH, t("move.fine_both"), t("report.rule.fine")),
        (moves.NOT_CHECKED, t("move.not_checked"), t("cmp.rule.unchecked")),
    ]
    listed = '<ul class="quiet-list">' + "".join(
        f"<li>{kit.move_icon(m)}<div><b>{e(name)}</b><p>{e(said)}</p></div></li>" for m, name, said in rows) + "</ul>"
    tail = f'<p class="small sub">{e(_n("cmp.rule.tail", noun, share=share, launch=launch))}</p>'
    return kit.fold(t("kit.details"), f'<p class="small sub">{e(said)}</p>'
                    f'<h4 class="more-k">{e(t("cmp.rule.title"))}</h4>' + listed + tail, "foot")


def _section(checks: list[dict[str, Any]], by_check: dict[str, list[dict[str, Any]]], noun: str, plural: str,
             several: bool) -> str:
    """What changed, check by check: its name as a meta line, then one grid
    of the counts and a card per check that found something, in the
    reading's order, then the ones fine both times and the ones not checked,
    a group of one row before a longer one. The counts keep their natural
    height in the first column and the cards flow beside and under them
    (`kit.areas`); where the grid has two columns, the counts take its width
    and the cards pair up (`kit.spans`)."""
    said = t("cmp.section.said", n=len(checks))
    loud = [c for c in checks if not c["quiet"]]
    fine = [c for c in checks if c["quiet"] and c["group"] == "fine"]
    unchecked = [c for c in checks if c["quiet"] and c["group"] != "fine"]
    groups = sorted((g for g in (("fine", fine), ("unchecked", unchecked)) if g[1]), key=lambda g: len(g[1]) > 1)
    cards = [None] * len(loud) + [len(items) for _, items in groups]
    wide, at = kit.spans(cards), kit.areas(cards)
    tiles = "".join(_check_tile(c, by_check.get(c["id"], []), noun, plural, several, wide=w, at=_place(a))
                    for c, w, a in zip(loud, wide, at, strict=False))
    tiles += "".join(_quiet(group, items, by_check, noun, plural, several, wide=w, at=_place(a))
                     for (group, items), w, a in zip(groups, wide[len(loud):], at[len(loud):], strict=True))
    return ('<section class="moved" aria-labelledby="mv-h">'
            f'<h2 class="grp-k" id="mv-h">{e(t("cmp.section.title"))}</h2><div class="flow">'
            f'{_overview(checks, _rule(noun, plural, said))}{tiles}</div></section>')


def _place(at: tuple[int, int, int]) -> str:
    """A card's place in the grid of three columns (`kit.areas`), which
    `compare.css` reads at that width alone."""
    row, col, width = at
    return f' style="--at:{row} / {col} / auto / span {width}"'


def _every_row(cmp: dict[str, Any], noun: str, plural: str, several: bool) -> str:
    """Every row of the comparison on one axis, the largest moves first."""
    rows = [r for r in cmp.get("rows") or [] if isinstance(r, dict)]
    shown = rows[:ROWS_SHOWN]
    bars = _bars(shown, noun, plural, several, by_check=True)
    if not bars:
        return ""
    more = len(rows) - len(shown)
    said = t("cmp.rows.some", k=len(shown), n=len(rows)) if more > 0 else t("cmp.rows.all", n=len(rows))
    return kit.closed_tile("checks", t("cmp.rows.title"), f'<p class="small sub measure">{e(said)}</p><div>{bars}</div>')


def _technical(cmp: dict[str, Any]) -> str:
    """The last fold: comparison.md as it is written."""
    try:
        written = md.to_html(compare_mod.to_markdown(cmp))
    except (KeyError, TypeError, AttributeError, ValueError) as err:
        # A file that is a comparison by its reading and holds little else.
        written = f'<p class="sub">{e(t("cmp.tech.unwritten", why=f"{type(err).__name__}: {err}"))}</p>'
    return kit.closed_tile("doc", t("cmp.tech.title"), f'<div class="md">{written}</div>')


def render(cmp: dict[str, Any], *, steps: kit.Steps = (),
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
    titles = (ahead.get("dig") or {}).get("titles") or []
    go_said = (f'<p class="small"><b>{e(t("cmp.ahead.worse"))}</b> {e("; ".join(titles))}'
               f'{e(t("cmp.ahead.agent", n=len(titles)))}</p>' if go else "")
    main = ('<main><div class="stack cmp">' + _verdict(reading, _again(again, cmp.get("generated_at")), go,
                                                         cmp.get("names"), _emulator(cmp), go_said)
            + section + _ahead(ahead)
            + f'<div class="stack folds">{_every_row(cmp, noun, plural, several)}{_technical(cmp)}</div>'
            + "</div></main>")
    body = f'<div class="page">{kit.topbar([reading.get("process"), reading.get("scenario")], steps)}{main}</div>'
    title = t("cmp.doc_title_of", scenario=reading["scenario"]) if reading.get("scenario") else t("cmp.doc_title")
    return kit.document(title, body, css=CSS, js=JS, policy=policy)
