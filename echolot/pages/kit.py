"""The pieces a page is arranged from. Nothing here knows which page it is in.

Every function returns HTML as a string and escapes what it is given, unless
its argument is named `html` or its docstring says the text is already markup.
The classes are the ones `base.css`, `table.css` and `picks.css` style, and the
ids are the ones `base.js`, `table.js` and `picks.js` look for.
"""

from __future__ import annotations

import functools
import html
import math
import re
from pathlib import Path
from typing import Any, Iterable, Sequence

from ..plain import (FINE, MOVE_MARKER, NEEDS_ATTENTION, NO_LIMIT, NOT_CHECKED, WORTH_A_LOOK,
                     verdict_word)

HERE = Path(__file__).parent


def e(text: Any) -> str:
    """Text for an element or for a quoted attribute."""
    return html.escape("" if text is None else str(text), quote=True)


@functools.lru_cache(maxsize=None)
def asset(name: str) -> str:
    """A stylesheet or a script of the package, as text."""
    return (HERE / name).read_text(encoding="utf-8").strip("\n")


_CODE = re.compile(r"`([^`]+)`")


def prose(text: Any) -> str:
    """A sentence of the report as markup: a name written in backticks, the
    way `plain` writes one, becomes <code>."""
    parts = _CODE.split("" if text is None else str(text))
    return "".join(f"<code>{e(p)}</code>" if i % 2 else e(p) for i, p in enumerate(parts))


# ---------------------------------------------------------------------------
# the document

# Nothing is fetched, and the browser is told to hold the page to that: with
# this policy an address that got into the page by any road is not loaded.
_POLICY = ("default-src 'none'; style-src 'unsafe-inline'; script-src 'unsafe-inline'; "
           "base-uri 'none'; form-action 'none'")
# A page that `echolot ui` serves may do two things more, both with the
# server it came from and with no other: send it a form (a button that starts
# a check is one), and ask it again how far a run is. A page written to disk
# has no server, and keeps the policy above.
SERVED = ("default-src 'none'; style-src 'unsafe-inline'; script-src 'unsafe-inline'; "
          "base-uri 'none'; form-action 'self'; connect-src 'self'")


def document(title: str, body_html: str, *, css: Iterable[str], js: Iterable[str],
             policy: str | None = None, head_html: str = "") -> str:
    """One self-contained file: the named stylesheets and scripts of the
    package are written into it, in the order given.

    The root carries `no-js` until the first script runs, so a style can tell
    a reader with script switched off (`.needs-js` is hidden for them).

    `policy` is the content policy the page carries, the strict one unless a
    served page names `SERVED`. `head_html` is markup for the head, for the
    one page that needs it: a run in progress that refreshes itself where
    script is off.
    """
    style = "\n".join(asset(name) for name in css)
    script = "\n".join(asset(name) for name in js)
    return (
        '<!doctype html>\n<html lang="en" class="no-js">\n<head>\n<meta charset="utf-8">\n'
        '<meta name="viewport" content="width=device-width, initial-scale=1, viewport-fit=cover">\n'
        f'<meta http-equiv="Content-Security-Policy" content="{policy or _POLICY}">\n'
        '<meta name="color-scheme" content="light dark">\n'
        f"<title>{e(title)}</title>\n{head_html}"
        '<script>document.documentElement.className = "js";</script>\n'
        f"<style>\n{style}\n</style>\n</head>\n<body>\n{body_html}\n"
        f"<script>\n{script}\n</script>\n</body>\n</html>\n")


MARK = ('<svg viewBox="0 0 28 28" aria-hidden="true"><circle cx="14" cy="14" r="13" fill="var(--mark)"/>'
        '<circle cx="14" cy="8" r="2.6" fill="var(--mark-a)"/><circle cx="9.5" cy="14.5" r="2.6" fill="var(--mark-b)"/>'
        '<circle cx="18.5" cy="14.5" r="2.6" fill="var(--mark-b)"/><circle cx="14" cy="20.5" r="2.6" fill="var(--mark-c)"/></svg>')


def topbar(crumbs: Sequence[str], steps: Sequence[tuple[str, str, bool]] = ()) -> str:
    """The bar at the top: the mark, the name, where this page is about (the
    app, the scenario), and the steps as a path when there are other pages to
    go to. A step is `(label, href, is_this_page)`."""
    # A space either side of the slash: the line breaks there, between two
    # names, and never inside one ("col / dStart", #825).
    crumb = ' <i aria-hidden="true"></i> '.join(e(c) for c in crumbs if c)
    path = ""
    if steps:
        here_attr = ' aria-current="page"'
        links = "".join(f'<a href="{e(href)}"{here_attr if here else ""}>{e(label)}</a>'
                        for label, href, here in steps)
        path = f'<nav class="steps" aria-label="Steps">{links}</nav>'
    return (f'<header class="top"><div class="top-in"><span class="brand">{MARK}<span>echolot</span></span>'
            + (f'<span class="crumb">{crumb}</span>' if crumb else "") + path + "</div></header>")


# ---------------------------------------------------------------------------
# a level of attention: an icon with its own shape, a word, a tint

TONE = {NEEDS_ATTENTION: "red", WORTH_A_LOOK: "yellow", FINE: "green", NOT_CHECKED: "grey",
        MOVE_MARKER: "grey", NO_LIMIT: "grey"}
WORD = {NEEDS_ATTENTION: "Needs attention", WORTH_A_LOOK: "Worth a look",
        FINE: "Fine", NOT_CHECKED: "Not checked", MOVE_MARKER: "A marker to move",
        NO_LIMIT: "No time limit"}

_SHAPE = {
    "red": ('<circle cx="8" cy="8" r="7" fill="var(--red)"/>'
            '<path d="M8 4.3v4.4" stroke="var(--glyph)" stroke-width="1.8" stroke-linecap="round"/>'
            '<circle cx="8" cy="11.4" r="1.05" fill="var(--glyph)"/>'),
    "yellow": ('<path d="M8 1.7 15 14H1L8 1.7Z" fill="var(--amber)" stroke="var(--amber)" stroke-width="1.2" stroke-linejoin="round"/>'
               '<path d="M8 6.1v3.6" stroke="var(--glyph-amber)" stroke-width="1.6" stroke-linecap="round"/>'
               '<circle cx="8" cy="11.9" r=".95" fill="var(--glyph-amber)"/>'),
    "green": ('<circle cx="8" cy="8" r="7" fill="var(--green)"/>'
              '<path d="m4.7 8.3 2.2 2.2 4.4-4.8" stroke="var(--glyph)" stroke-width="1.8" fill="none" stroke-linecap="round" stroke-linejoin="round"/>'),
    "grey": ('<circle cx="8" cy="8" r="6.2" fill="none" stroke="var(--grey)" stroke-width="1.6"/>'
             '<path d="M5.2 8h5.6" stroke="var(--grey)" stroke-width="1.6" stroke-linecap="round"/>'),
}
TONES = tuple(_SHAPE)

TW = '<svg class="tw" viewBox="0 0 16 16" aria-hidden="true"><path d="M6 3.8 11 8l-5 4.2Z" fill="currentColor"/></svg>'
_LINE = 'fill="none" stroke="currentColor" stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round"'
CHECK = '<svg viewBox="0 0 16 16" aria-hidden="true"><path d="m3.6 8.4 2.9 2.9 5.9-6.5"/></svg>'
CLOSE = f'<svg class="ico" viewBox="0 0 16 16" aria-hidden="true"><path d="m4 4 8 8M12 4l-8 8" {_LINE}/></svg>'
CHEV = f'<svg viewBox="0 0 16 16" aria-hidden="true"><path d="m6 4 4 4-4 4" {_LINE}/></svg>'
BACK = f'<svg class="ico" viewBox="0 0 16 16" aria-hidden="true"><path d="m10 4-4 4 4 4" {_LINE}/></svg>'
UP = f'<svg class="ico" viewBox="0 0 16 16" aria-hidden="true"><path d="m4 10 4-4 4 4" {_LINE}/></svg>'
DOWN = f'<svg class="ico" viewBox="0 0 16 16" aria-hidden="true"><path d="m4 6 4 4 4-4" {_LINE}/></svg>'


def tone(level: Any) -> str:
    """The colour family of a level. A level this version does not know is
    grey: it is not claimed to be fine, nor to need anything."""
    return TONE.get(level, "grey")


def word(level: Any) -> str:
    return WORD.get(level) or str(level or "unknown").replace("_", " ").capitalize()


def icon(kind: str) -> str:
    return f'<svg class="ico" viewBox="0 0 16 16" aria-hidden="true">{_SHAPE[kind]}</svg>'


def pill(level: Any, large: bool = False) -> str:
    """A level as it is always shown: the icon, the word and the tint together."""
    kind = tone(level)
    return f'<span class="st {kind}{" lg" if large else ""}">{icon(kind)}{e(word(level))}</span>'


def verdict_pill(level: Any, large: bool = False) -> str:
    """The report's verdict as a pill: a check's colour, and words of the
    time limit it judges (`plain.verdict_word`, #824)."""
    kind = tone(level)
    return (f'<span class="st {kind}{" lg" if large else ""}">{icon(kind)}'
            f'{e(verdict_word(level))}</span>')


def sprites() -> str:
    """One icon of each level, hidden, for a script to copy from."""
    return '<div hidden>' + "".join(f'<span data-icon="{k}">{icon(k)}</span>' for k in TONES) + "</div>"


# ---------------------------------------------------------------------------
# a fold, a list


def fold(summary: str, body_html: str, cls: str = "") -> str:
    """<details>: a triangle and a name, no box. `big` is a large fold."""
    return (f'<details class="tg{" " + cls if cls else ""}"><summary>{TW}<span>{e(summary)}</span></summary>'
            f'<div class="tg-b">{body_html}</div></details>')


def quiet_list(items: Iterable[tuple[str, str, str]]) -> str:
    """Rows of an icon, a name and a sentence: `(tone, name, sentence)`."""
    return '<ul class="quiet-list">' + "".join(
        f"<li>{icon(k)}<div><b>{e(name)}</b><p>{e(said)}</p></div></li>" for k, name, said in items) + "</ul>"


# ---------------------------------------------------------------------------
# figures and charts


def ms(v: float) -> str:
    """Milliseconds as a figure: 1,919 · 61.6 · 0.44."""
    if v >= 100:
        return f"{v:,.0f}"
    text = f"{v:.1f}" if v >= 1 else f"{v:.2f}"
    return text.rstrip("0").rstrip(".") if "." in text else text


def exact(v: float) -> str:
    """The same number as the report holds it, for a tooltip."""
    return f"{v:,.2f}"


_STEPS = (1, 1.2, 1.6, 2, 2.4, 3, 4, 5, 6, 8, 10)


def nice_top(v: float) -> float:
    """A round maximum for an axis: the first of 1, 1.2, 1.6, 2, 2.4, 3, 4, 5,
    6, 8 times a power of ten that holds `v`. Each quarters into round ticks."""
    if not v or v <= 0 or not math.isfinite(v):
        return 1.0
    power = 10.0 ** math.floor(math.log10(v))
    for step in _STEPS:
        if step * power >= v * (1 - 1e-9):
            return round(step * power, 6)
    return round(10 * power, 6)


def _pct(v: float, top: float) -> str:
    return f"{max(0.0, min(v, top)) / top * 100:.2f}%"


def _tick(v: float) -> str:
    text = f"{v:,.2f}".rstrip("0").rstrip(".")
    return text or "0"


def chart(rows: Sequence[dict[str, Any]], top: float, *, mark: float | None = None,
          unit: str = "ms, median", title: str = "") -> str:
    """One form for every chart: a row per thing measured, a thin bar from a
    common baseline, a dot per run, the figures in text at the right.

    A row is a dict: `name`, and `mono` when the name is an identifier; `subs`,
    the lines under the name; `value`, where the bar ends; `dots`, one per run;
    `figure`, the bold text at the right, and `notes`, the lines under it;
    `tip`, the exact figures for the tooltip (a row with one can take focus).
    `mark` is where the check fires on the same axis, or None.

    A row with `quiet` is drawn in the chart's soft neutral: it stands beside
    the others to make up the whole and is no measure of what they measure.
    The colour is set on that bar alone and not by a class, because the
    stylesheet is written into every page: a page with no such row keeps the
    bytes it had.
    """
    out = [f'<p class="chart-h">{e(title)}</p>' if title else "",
           '<div class="cr ax" aria-hidden="true"><span></span><div class="ticks">'
           + "".join(f'<span style="left:{i * 25}%">{_tick(top * i / 4)}</span>' for i in range(5))
           + f'</div><span class="ax-u">{e(unit)}</span></div>']
    line = f'<i class="thr" style="left:{_pct(mark, top)}"></i>' if mark and mark <= top else ""
    for r in rows:
        name = f'<span class="mono">{e(r["name"])}</span>' if r.get("mono", True) else f'<span>{e(r["name"])}</span>'
        subs = "".join(f'<span class="cr-s">{e(s)}</span>' for s in r.get("subs") or () if s)
        dots = "".join(f'<i class="dot" style="left:{_pct(v, top)}"></i>' for v in r.get("dots") or ())
        notes = "".join(f"<span>{e(n)}</span>" for n in r.get("notes") or () if n)
        tip = r.get("tip")
        focus = f' tabindex="0" data-tip="{e(chr(10).join(tip))}"' if tip else ""
        fill = ";background:var(--data-soft)" if r.get("quiet") else ""
        out.append(f'<div class="cr"{focus}><div class="cr-n">{name}{subs}</div>'
                   f'<div class="cr-p">{line}<i class="bar" style="width:{_pct(r["value"], top)}{fill}"></i>{dots}</div>'
                   f'<div class="cr-v"><b>{e(r["figure"])}</b>{notes}</div></div>')
    return f'<div class="chart">{"".join(out)}</div>'


def chart_key(bar: str = "median", dot: str | None = None, mark: str | None = None) -> str:
    """What the marks of a chart are, under it: the bar, the dot, the threshold."""
    return (f'<p class="key"><span><i class="k-bar"></i>{e(bar)}</span>'
            + (f'<span><i class="k-dot"></i>{e(dot)}</span>' if dot else "")
            + (f'<span><i class="k-thr"></i>{e(mark)}</span>' if mark else "") + "</p>")


# ---------------------------------------------------------------------------
# the table: a filter by level, a grid with table roles, one panel


def views(items: Sequence[tuple[str, str, str, int]], label: str = "Show") -> str:
    """The filter above a table, which is the page's counts as well:
    `(group, icon_html, word, count)`, the first one pressed. A button is
    written disabled and the script enables it, so that it reads as a count
    and nothing else where script is off, or where it counts nothing."""
    return f'<div class="views" role="group" aria-label="{e(label)}">' + "".join(
        f'<button type="button" class="view" data-view="{e(k)}" data-n="{n}" aria-pressed="{"true" if i == 0 else "false"}" disabled>'
        f'<span class="v-i">{ic}</span><span class="v-w">{e(w)}</span><b>{n}</b></button>'
        for i, (k, ic, w, n) in enumerate(items)) + "</div>"


def head(cells: Sequence[tuple[str, str, bool]]) -> str:
    """The head row: `(class, text, shown)`. A column with no visible name
    still has one for a screen reader."""
    return '<div class="tb-h" role="row">' + "".join(
        f'<span role="columnheader" class="{cls}">' + (e(text) if shown else f'<span class="vh">{e(text)}</span>') + "</span>"
        for cls, text, shown in cells) + "</div>"


def details_btn(ident: str, what: str) -> str:
    """The keyboard's way into the panel: one per row."""
    return (f'<button type="button" class="rowbtn needs-js" data-open="{e(ident)}" aria-expanded="false" aria-controls="peek" '
            f'aria-label="Details: {e(what)}">Details{CHEV}</button>')


def template(ident: str, inner_html: str) -> str:
    """What the panel shows for one row, kept until the row is opened."""
    return f'<template id="peek-{e(ident)}">{inner_html}</template>'


def deep(inner_html: str) -> str:
    """The technical layer of a panel, under a hairline: shown at once."""
    return f'<div class="deep"><h3 class="deep-h">Details</h3>{inner_html}</div>'


def peek(what: str = "check", back: str = "Back to the report") -> str:
    """The one panel of a page. `what` names a row in the labels of Previous
    and Next; `back` is what Close reads on a phone."""
    return (
        '<dialog class="peek" id="peek"><div class="peek-bar">'
        f'<button type="button" class="btn quiet" id="peek-close"><span class="on-desk">{CLOSE}</span><span class="on-phone">{BACK}</span>'
        f'<span class="on-desk">Close</span><span class="on-phone">{e(back)}</span></button><span class="pos" id="peek-pos"></span>'
        f'<button type="button" class="btn quiet" id="peek-prev" aria-label="The previous {e(what)}"><span class="on-desk">Previous</span><span class="on-phone">{UP}</span></button>'
        f'<button type="button" class="btn quiet" id="peek-next" aria-label="The next {e(what)}"><span class="on-desk">Next</span><span class="on-phone">{DOWN}</span></button>'
        '</div><div class="peek-b" id="peek-b"></div></dialog>')


# ---------------------------------------------------------------------------
# ticking rows, and the request for an agent


def tick_box(ident: str, kind: str, title: str, request: str, twin: bool = False,
             weight: float | None = None) -> str:
    """A box to tick. `request` is what goes to the agent when it is ticked,
    one line per row. A `twin` is the same tick drawn a second time, in the
    panel: the two move together. `weight` is how large the largest thing
    the check found is, for the button that ticks where to start."""
    own = "" if twin else f'id="pick-{e(ident)}" '
    heavy = f'data-weight="{weight:.3f}" ' if weight is not None else ""
    return (f'<label class="ck needs-js"><input type="checkbox" class="pick" {own}data-id="{e(ident)}" data-level="{e(kind)}" '
            f'{heavy}data-title="{e(title)}" data-req="{e(request)}" aria-label="Tick: {e(title)}">'
            f'<span class="ck-box">{CHECK}</span></label>')


def dock(total: int, start: str = "Tick where to start") -> str:
    """The bar at the bottom that leads to the agent, there before anything
    is ticked. `total` is how many rows can be ticked, and `start` the words
    of the button that ticks the ones to start from (`picks.js` picks them:
    those that need attention, the `FOCUS` largest of them when there are
    more, or the two largest)."""
    return (f'<div class="dock needs-js" id="dock" data-n="0"><div class="dock-in"><p class="dock-t" id="dock-t" role="status">Nothing ticked yet</p><div class="dock-b">'
            f'<button type="button" class="btn quiet" id="dock-all" data-n="{total}">{e(start)}</button>'
            '<button type="button" class="btn quiet" id="dock-clear" hidden>Clear</button></div>'
            '<button type="button" class="btn primary" id="dock-go" disabled>Dig deeper</button></div></div>')


# The request for an agent, block by block: the question, what the report
# warns, the rows it stands on, the report and the traces. The page's script
# puts the blocks together from what the page holds (`picks.js`), and
# `report_page.request_text` does it the same way for a page that is served.
WARN_HEAD = "The report warns, and these come first:"
ROWS_HEAD = "The rows of the report it stands on:"
# The most checks one question holds. More than this ticked, and the dialog
# says it is too much for one question; `{n}` is how many. The report's advice
# on where to start ticks no more than this: it said "Tick the 4 that need
# attention" and the dialog, with those 4 ticked, "Tick fewer" (#932). Both
# take the number from here, and so do the screen before an agent starts
# and `picks.js`, from the dialog's `data-focus`.
FOCUS = 3
MANY_NOTE = ("One investigation looks at one question. With {n} checks ticked, the agent has {n} things to chase at "
             "once: that costs the most and is the least likely to come back with exact places. Tick fewer, at "
             f"most {FOCUS}: the ones that matter most.")


def ask(question: str, warnings: Sequence[str], tail: str, *, start_html: str = "", starts: bool = False) -> str:
    """The request for an agent, to copy. The text is put together in the
    page from the rows of what is ticked, in blocks: the question, the
    report's warnings, the rows, and the last line (`tail`), as
    `report_page.request_text` does it.

    `start_html` is what a served page adds in place of the line on where
    to paste: the way to have the agent started from the page, which
    `starts` says it holds (Copy the request is then the second choice), or
    why the page cannot start one."""
    warned = "\n".join(f"- {said}" for said in warnings)
    copy_look = "line" if starts else "primary"
    return (
        f'<dialog class="ask" id="ask" aria-labelledby="ask-h" data-question="{e(question)}" '
        f'data-warn-head="{e(WARN_HEAD)}" data-warn="{e(warned)}" data-rows-head="{e(ROWS_HEAD)}" '
        f'data-tail="{e(tail)}" data-focus="{FOCUS}" data-many-note="{e(MANY_NOTE)}"><div class="ask-in">'
        '<h2 class="h2" id="ask-h">Dig deeper with an agent</h2>'
        '<p>An agent takes these items into your code. It puts temporary markers around the suspect places and runs '
        'the app again. It comes back with the exact lines and what to change.</p>'
        '<div class="callout" id="ask-many" hidden><p class="small"></p></div>'
        '<ul class="ask-list" id="ask-list"></ul>'
        + (start_html or '<p class="small sub">Paste the request into Claude Code, Codex or Cursor opened on the project.</p>')
        + f'<details class="tg"><summary>{TW}<span>The request text</span></summary>'
        '<div class="tg-b"><pre class="req" id="ask-text" tabindex="0"></pre></div></details>'
        f'<div class="rowf"><button type="button" class="btn {copy_look}" id="ask-copy"{"" if starts else " autofocus"}>Copy the request</button>'
        '<button type="button" class="btn quiet" id="ask-close">Close</button></div>'
        '<p class="vh" id="ask-said" role="status"></p></div></dialog>')


# ---------------------------------------------------------------------------
# what the pages after the report add: a state that is no level, a whole cut
# in parts, label and value, a place in the code


_STATE = {
    "found": ('<circle cx="8" cy="8" r="7" fill="var(--ink)"/>'
              '<circle cx="8" cy="8" r="3.9" fill="none" stroke="var(--bg)" stroke-width="1.5"/>'
              '<circle cx="8" cy="8" r="1.4" fill="var(--bg)"/>'),
    "open": ('<circle cx="8" cy="8" r="6.2" fill="none" stroke="var(--ink-2)" stroke-width="1.6"/>'
             '<circle cx="8" cy="8" r="2.2" fill="var(--ink-2)"/>'),
    "left": ('<circle cx="8" cy="8" r="6.2" fill="none" stroke="var(--ink-2)" stroke-width="1.6"/>'
             '<path d="M5.2 8h5.6" stroke="var(--ink-2)" stroke-width="1.6" stroke-linecap="round"/>'),
}
STATES = tuple(_STATE)


def state(text: str, kind: str = "found", large: bool = False) -> str:
    """A state said the way a level is, an icon and a word on a ground, in ink
    and in no status colour: it is no level. `found` is something that came to
    an end, `open` something still going, `left` something given up."""
    return (f'<span class="st plain{" lg" if large else ""}">'
            f'<svg class="ico" viewBox="0 0 16 16" aria-hidden="true">{_STATE[kind]}</svg>{e(text)}</span>')


# A part narrower than this share of the whole has no room for its figure.
SPLIT_ROOM = 0.12


def split(parts: Sequence[dict[str, Any]], note: str = "") -> str:
    """One bar cut in parts that make up a whole: the piece that was found
    against the rest. The first part is drawn in the colour of measured time,
    the others in its soft neutral.

    A part is a dict: `value`, its share of the bar; `figure`, printed inside
    it where it has the room; `name_html`, what it is in the key under the
    bar, already markup; `tip`, the exact figures for the tooltip. `note` is
    one more thing the key says, where the bar was measured.
    """
    total = sum(max(float(p["value"]), 0.0) for p in parts) or 1.0
    bar, key = [], []
    for i, p in enumerate(parts):
        share = max(float(p["value"]), 0.0) / total
        look = "s-a" if i == 0 else "s-b"
        tip = p.get("tip")
        focus = f' tabindex="0" data-tip="{e(chr(10).join(tip))}"' if tip else ""
        room = share >= SPLIT_ROOM
        bar.append(f'<i class="{look}{"" if room else " s-t"}" style="flex:{max(float(p["value"]), 0.0):g} 1 0"{focus}>'
                   f'{e(p["figure"]) if room else ""}</i>')
        key.append(f'<span><i class="sw {look}"></i><span>{p["name_html"]}, {e(p["figure"])}, {share * 100:.0f}%</span></span>')
    if note:
        key.append(f"<span>{e(note)}</span>")
    return f'<div><div class="split">{"".join(bar)}</div><p class="split-k">{"".join(key)}</p></div>'


def pairs(rows: Sequence[tuple[str, str]], cls: str = "props") -> str:
    """Rows of a label and its value between hairlines: `(label, value)`, the
    value already markup. `props` is a list of facts; `do` is the "Where /
    What to do" block, with a narrow label and text of the size of a
    sentence. In a narrow box the label stands above its value."""
    return f'<dl class="{cls}">' + "".join(
        f"<div><dt>{e(label)}</dt><dd>{value}</dd></div>" for label, value in rows) + "</dl>"


def place(text: Any) -> str:
    """A place in the code, read file first: its last part, the file with its
    lines, in ink, and the folders that file is in after it on a line of
    their own, quieter and smaller. A path is long and the eye looks for the
    file. Nothing is cut: the two parts are the whole place. The folders may
    break after a slash, and a part longer than its box breaks where it must.
    A place with no slash in it is one line."""
    whole = "" if text is None else str(text)
    folders, slash, name = whole.rpartition("/")
    if not slash or not name:
        return f'<code class="at">{e(whole).replace("/", "/<wbr>")}</code>'
    return (f'<span class="at-p"><code class="at">{e(name)}</code><span class="vh"> in </span>'
            f'<span class="at-in">{e(folders + slash).replace("/", "/<wbr>")}</span></span>')


# ---------------------------------------------------------------------------
# what the comparison adds: which way something moved, said the way a level
# is said; notes under a verdict; a chart with a lane before and a lane after.
# The pills take their tints from `base.css`; the notes and the two lanes are
# styled by `compare.css`, so a page without them keeps the bytes it had.

# A movement's colour family and its icon. Green is a move for the better and
# red one for the worse; grey is no move called, and a verdict's slower or
# faster is grey with the arrow of its direction. On a report the same three colours
# say how much attention a check needs, so a page that shows movements says
# in words which of the two it means.
MOVE_TONE = {"better": "green", "gone": "green", "worse": "red", "new": "red", "no_change": "grey",
             "fine_both": "green", "not_checked": "grey", "not_compared": "grey",
             "slower": "grey", "faster": "grey"}
MOVE_WORD = {"better": "Better", "gone": "Gone", "worse": "Worse", "new": "New", "no_change": "No change",
             "fine_both": "Fine both times", "not_checked": "Not checked", "not_compared": "Not compared",
             "slower": "Slower", "faster": "Faster"}
_ARROW = 'stroke="var(--glyph)" stroke-width="1.7" fill="none" stroke-linecap="round" stroke-linejoin="round"'
_MOVE = {
    # an arrow down: less time
    "better": f'<circle cx="8" cy="8" r="7" fill="var(--green)"/><path d="M8 4.4v6.6M5.2 8.4 8 11.2l2.8-2.8" {_ARROW}/>',
    # an arrow up: more time
    "worse": f'<circle cx="8" cy="8" r="7" fill="var(--red)"/><path d="M8 11.6V5M5.2 7.6 8 4.8l2.8 2.8" {_ARROW}/>',
    # an equals sign: no move
    "no_change": ('<circle cx="8" cy="8" r="6.2" fill="none" stroke="var(--grey)" stroke-width="1.6"/>'
                  '<path d="M5.4 6.6h5.2M5.4 9.4h5.2" stroke="var(--grey)" stroke-width="1.5" stroke-linecap="round"/>'),
    # a verdict's move that holds and is not called a change (#1076): the
    # arrow of its direction in grey, the ring of no change around it
    "faster": ('<circle cx="8" cy="8" r="6.2" fill="none" stroke="var(--grey)" stroke-width="1.6"/>'
               '<path d="M8 4.8v6M5.6 8.6 8 11l2.4-2.4" stroke="var(--grey)" stroke-width="1.5" fill="none" '
               'stroke-linecap="round" stroke-linejoin="round"/>'),
    "slower": ('<circle cx="8" cy="8" r="6.2" fill="none" stroke="var(--grey)" stroke-width="1.6"/>'
               '<path d="M8 11.2v-6M5.6 7.4 8 5l2.4 2.4" stroke="var(--grey)" stroke-width="1.5" fill="none" '
               'stroke-linecap="round" stroke-linejoin="round"/>'),
    # the rest are the shapes a level has: gone and fine are a tick, new is an
    # exclamation mark, what could not be looked at is a dash
    "gone": _SHAPE["green"], "fine_both": _SHAPE["green"], "new": _SHAPE["red"],
    "not_checked": _SHAPE["grey"], "not_compared": _SHAPE["grey"],
}
MOVES = tuple(_MOVE)


def move_icon(movement: Any) -> str:
    """The icon of a movement. One this version does not know is a dash."""
    return f'<svg class="ico" viewBox="0 0 16 16" aria-hidden="true">{_MOVE.get(movement, _SHAPE["grey"])}</svg>'


def move_pill(movement: Any, large: bool = False) -> str:
    """Which way something moved, as a level is shown: the icon, the word and
    the tint together. A movement this version does not know is grey."""
    kind = MOVE_TONE.get(movement, "grey")
    said = MOVE_WORD.get(movement) or str(movement or "unknown").replace("_", " ").capitalize()
    return f'<span class="st {kind}{" lg" if large else ""}">{move_icon(movement)}{e(said)}</span>'


def notes(items: Iterable[tuple[str, str, str]]) -> str:
    """What follows a verdict in its own block: `(tone, title, sentence)`,
    each an icon and a sentence whose first words are bold. Names written in
    backticks become <code>. Nothing for no notes."""
    rows = "".join(f"<li>{icon(k if k in _SHAPE else 'grey')}<p><b>{e(title)}</b> {prose(said)}</p></li>"
                   for k, title, said in items)
    return f'<ul class="notes">{rows}</ul>' if rows else ""


def chart2(rows: Sequence[dict[str, Any]], top: float, *, unit: str = "ms, median", title: str = "") -> str:
    """Before and after in one row: two lanes on one axis, before above in the
    chart's soft neutral, after below in the colour of measured time.

    A row is a dict as for `chart`, with a side in place of `value` and `dots`:
    `before` and `after`, each `{"value": …, "dots": […]}` or None for a side
    that has nothing. The side with nothing has no bar: its lane stays empty.
    """
    out = [f'<p class="chart-h">{e(title)}</p>' if title else "",
           '<div class="cr ax" aria-hidden="true"><span></span><div class="ticks">'
           + "".join(f'<span style="left:{i * 25}%">{_tick(top * i / 4)}</span>' for i in range(5))
           + f'</div><span class="ax-u">{e(unit)}</span></div>']
    for r in rows:
        name = f'<span class="mono">{e(r["name"])}</span>' if r.get("mono", True) else f'<span>{e(r["name"])}</span>'
        subs = "".join(f'<span class="cr-s">{e(s)}</span>' for s in r.get("subs") or () if s)
        lanes = ""
        for side, lane in (("before", "b"), ("after", "a")):
            got = r.get(side)
            if not got:
                continue
            lanes += f'<i class="bar {lane}" style="width:{_pct(got["value"], top)}"></i>' + "".join(
                f'<i class="dot {lane}" style="left:{_pct(v, top)}"></i>' for v in got.get("dots") or ())
        said = "".join(f"<span>{e(n)}</span>" for n in r.get("notes") or () if n)
        tip = r.get("tip")
        focus = f' tabindex="0" data-tip="{e(chr(10).join(tip))}"' if tip else ""
        out.append(f'<div class="cr"{focus}><div class="cr-n">{name}{subs}</div>'
                   f'<div class="cr-p two">{lanes}</div>'
                   f'<div class="cr-v"><b>{e(r["figure"])}</b>{said}</div></div>')
    return f'<div class="chart">{"".join(out)}</div>'


def chart2_key(dot: str | None = None, before: str = "before", after: str = "after") -> str:
    """What the marks of a two-lane chart are, under it."""
    return (f'<p class="key"><span><i class="k-bar b"></i>{e(before)}</span><span><i class="k-bar"></i>{e(after)}</span>'
            + (f'<span><i class="k-dot"></i>{e(dot)}</span>' if dot else "") + "</p>")
