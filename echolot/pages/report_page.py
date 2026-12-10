"""The report as a page a person reads: `report.html`, beside `report.json`.

`report.md` is a table for an agent and a terminal. This is the same report
for someone who has never opened a trace, as tiles: the launch with its time
large, the launches and the main thread's states drawn; the time limit; every
check as a square of its level's colour; a tile per check that found
something, with what it found, its figure and its largest rows, and under
Details why that matters and its measurements; one tile for the checks that
are fine and one for those that did not run, a check's name to a row.
Ticking checks and pressing "Dig deeper" puts together the request for an
agent, to copy.

A tile says what it shows and no more: what explains it (how the window was
measured, what the main thread is, how a level is chosen, what each check
said of a fine result) waits under the tile's Details, in the page all the
same, for a reader who opens it.

Everything said about a check is the report's own: `plain`, `attention`,
`checked` and `reason` per detector, `verdict` at the top (`echolot/plain.py`).
The page adds labels and nothing else, and judges nothing: no level is worked
out here, except that a report written before those keys existed is read the
way `echolot report --plain` reads it. A tile's big figure is the first time
its own sentence says. The technical report at the end is report.md itself,
as HTML.

One file, nothing fetched, and the same report gives the same bytes: no clock
is read and nothing is numbered at random.
"""

from __future__ import annotations

import functools
import re
from typing import Any, Sequence

from .. import launch as launch_mod
from .. import plain
from .. import report as report_mod
from .. import merge as merge_mod
from .. import render as render_mod
from .. import timeline as timeline_mod
from ..tp import load_detectors
from . import kit, md, timeline_page, tokens
from . import i18n
from .i18n import markup, message, t
from .kit import e
from ..files import runs as _runs
from ..plain import found_in as _seen
from ..plain import with_reading as _read
from .. import words
from ..words import Figure, Said, Time, joined
from ..words import is_number as _is_number

CSS = ("base.css", "tiles.css", "picks.css", "report.css")
JS = ("base.js", "picks.js", "rove.js")

# How many rows of one check go into the request for an agent, and how much of
# a row's evidence: the agent reads the rest from the report itself.
REQUEST_ROWS = 4
REQUEST_DETAIL = 120
# How much of a row's evidence a check's Details shows under its name. All of
# it is in the technical report at the end.
PANEL_DETAIL = 160

_SAFE_ID = re.compile(r"[A-Za-z0-9_-]+")


def _of(base: str, ctx: Any, **params: Any) -> str:
    """A message that names what a share is of, in the words the language
    has for it: `base` followed by the context's noun (launch, run,
    recording), and a recording's where the noun is one the catalog lacks."""
    noun = getattr(ctx, "noun", "recording")
    try:
        message(f"{base}.{noun}")
    except KeyError:
        noun = "recording"
    return t(f"{base}.{noun}", **params)
_FIRST_SENTENCE = re.compile(r"(.+?[.!?])\s+(.+)", re.S)


# ---------------------------------------------------------------------------
# reading the report


def _value(row: dict[str, Any]) -> float:
    try:
        return float(row.get(merge_mod.metric_of(row)) or 0.0)
    except (TypeError, ValueError):
        return 0.0


def _number(value: Any) -> str:
    """A number as the report holds it, without the `.0` of a whole float."""
    text = str(value)
    return text[:-2] if isinstance(value, float) and text.endswith(".0") else text


# ---------------------------------------------------------------------------
# a check: one detector's entry, as the page shows it


def _checks(report: dict[str, Any]) -> list[dict[str, Any]]:
    """The detectors as rows of the table, the ones that need the reader first:
    by level, then by the largest thing found, then as the report lists them."""
    out = []
    ctx = plain._Ctx(report)
    for i, det in enumerate(report.get("detectors") or []):
        did = str(det.get("id") or "")
        # A detector's own texts in the page's language, where they are the
        # header's words (`i18n.detector`), and what it found, where the
        # engine says it with its messages (`plain.said_plain`).
        read = plain.said_plain(det, report, ctx)
        english = " ".join(str(t) for t in (read.get("found"), read.get("also")) if t)
        words = {k: i18n.detector(did, k, v) if k in i18n.DETECTOR_FIELDS and isinstance(v, str) else
                 i18n.reason(str(v)) if k == "reason" and v else i18n.said(v)
                 for k, v in read.items()}
        level = det.get("attention")
        # In the report's order, which a report this version did not write
        # may not keep: a row in every repeat before a longer one seen once.
        rows = sorted(det.get("rows") or [], key=merge_mod.standing, reverse=True)
        # The rows its tile's figure and bars are of, as its sentence says
        # them: its own, less those another check tells (`plain.own_rows`),
        # where the sentence is this version's reading, and every row where
        # it is the words another version wrote of them all.
        own = plain.own_rows(det, report, ctx) if isinstance(read.get("found"), Said) else rows
        said = words.get("found") or (words.get("clean") if level == plain.FINE else words.get("reason")) or ""
        # What the check did not see is said beside what it found, or beside
        # "fine": `frame_jank` sees no frame of a map's `SurfaceView` (#1011).
        said = " ".join(t for t in (said, words.get("also")) if t)
        # On its tile a time is written as the bars beside it write a row's,
        # "180 ms" (`words.Time`, #1612); the board keeps the engine's units.
        timed = {k: i18n.said(read.get(k), times=True) for k in ("found", "also")}
        tile = " ".join(str(t) for t in timed.values() if t) if read.get("found") else said
        kind = kit.tone(level)
        out.append({
            "det": det, "id": did, "rows": rows, "level": level, "kind": kind,
            "lead": [r for r in rows if any(r is o for o in own)],
            # An id is a file name and safe in a selector. One that is not, from
            # a report this version did not write, is replaced by its place.
            "key": did if _SAFE_ID.fullmatch(did) else f"check-{i}",
            "title": words.get("title") or det.get("title") or did,
            "why": words.get("why") or "",
            "said": said,
            # What its tile says, a time as its bars write it.
            "tile_said": tile,
            # What it found in English, which its tile's big figure is read
            # from (`_figure`) in every language.
            "english": english,
            # The times it says, with their milliseconds (`words.Time`).
            "times": [t for k in ("found", "also") for t in _said_times(read.get(k))],
            # What can be ticked: a check that found something.
            "hot": bool(rows) and kind in ("red", "yellow"),
            "order": (kit.TONES.index(kind), -max((_value(r) for r in rows), default=0.0), i),
        })
    return sorted(out, key=lambda c: c["order"])


# The detectors whose one threshold is a floor under the very column a row is
# drawn by: a row exists only at or above it, so it can be drawn on the row's
# axis as "where the check fires". Read from the headers the package ships: a
# detector says so by calibrating exactly one threshold, from one of the two
# columns a row is judged by (`merge.metric_of`). One with two thresholds
# fires on either (`binder_txn`: one long call, or many short ones), and one
# that is calibrated from another column (`main_thread_outlier`: the longest
# single occurrence) has its bar on another measure; a line on this axis would
# be wrong for both.
#
# A check of that shape which `calibrate` leaves alone is named here instead:
# `main_thread_block`'s bar is a frame, and a bar from a healthy tail
# silenced 100 ms blocks (#509). Its line is still drawn.
#
# Read from the files at each call, not kept: a threshold calibrated anew under
# a running `echolot ui` is on the next page it draws (#1156). `load_detectors`
# keeps each file's parse while its text stays the same.
_UNCALIBRATED_FLOORS = {"main_thread_block": ("min_slice_ms", "self_ms")}


def _floors() -> dict[str, tuple[str, str]]:
    out = dict(_UNCALIBRATED_FLOORS)
    for d in load_detectors(plain.DETECTOR_DIR):
        if len(d.calibrations) == 1 and d.calibrations[0].column in ("self_ms", "total_ms"):
            out[d.id] = (d.calibrations[0].param, d.calibrations[0].column)
    return out


def _fires_at(det: dict[str, Any], rows: list[dict[str, Any]]) -> tuple[str, float, str] | None:
    """`(param, value, column)` when this check's threshold is on the measure
    its rows are drawn by, else None."""
    floor = _floors().get(str(det.get("id")))
    if not floor or not rows:
        return None
    param, column = floor
    value = (det.get("params") or {}).get(param)
    if not _is_number(value) or value <= 0:
        return None
    if any(merge_mod.metric_of(r) != column for r in rows):
        return None
    return param, float(value), column


_SOURCE = {"config": "report.source.config", "scenario": "report.source.scenario", "cli": "report.source.cli"}
_FIRES = {"self_ms": "report.fires.self", "total_ms": "report.fires.total"}


def _thresholds(det: dict[str, Any], fires: tuple[str, float, str] | None) -> str:
    """A check's thresholds in one line: each number, where it came from, and
    what the shipped one is when it was moved. A pattern is not a threshold
    and is left to the technical report."""
    defaults = det.get("defaults") or {}
    bits = []
    for name, value in (det.get("params") or {}).items():
        if not _is_number(value):
            continue
        if fires and name == fires[0]:
            text = t(_FIRES.get(fires[2], "report.fires.at"), value=_number(value), name=name)
        else:
            text = f"{name} {_number(value)}"
        if _is_number(defaults.get(name)) and defaults[name] != value:
            text += t("report.built_in_is", value=_number(defaults[name]))
        bits.append(text)
    if not bits:
        return t("report.no_threshold")
    source = [t(_SOURCE[part]) if part in _SOURCE else part
              for part in str(det.get("params_source") or "default").split("+") if part != "default"]
    return " · ".join(bits + [t("report.and").join(source) if source else t("report.built_in")])


def _mark(row: dict[str, Any], ctx: Any, subs: list[str], several: bool,
          det_id: str | None = None) -> tuple[dict[str, Any], list[float]]:
    """One row of the report as a row of a chart: the bar to its value (the
    median over the recordings), a dot for each recording it was found in.
    Given the check it is of, it is named as a reader is shown it
    (`plain.where_said`), and the tip adds the name the trace gives it where
    that is another: a thread's, or one the build's mapping named back
    (`render.shown`); else by the name the report gives it."""
    metric = merge_mod.metric_of(row)
    value = _value(row)
    named = render_mod.shown(row)
    name = (plain.where_said(det_id, named, ctx) if det_id is not None else
            str(named.get("location")) if named.get("location") not in (None, "") else t("report.no_name"))
    # The main thread, or a row with no name or no section, is a word of the
    # page's, in its language (`plain.is_word`); a name from
    # the trace stays as it is, in mono.
    mono, name = not plain.is_word(name), str(i18n.said(name))
    spread = (row.get("spread") or {}).get(metric) or {}
    dots = [float(v) for v in spread.get("values") or [] if _is_number(v)] if several else []
    seen = _seen(row)
    notes, tip = [], [name]
    if row.get("location") not in (None, "") and name != str(row["location"]):
        tip.append(t("report.tip.in_trace", location=row["location"]))
    if several:
        if dots and min(dots) != max(dots):
            notes.append(f"{kit.ms(min(dots))} – {kit.ms(max(dots))}")
        tip.append(t("report.tip.median", value=kit.exact(value)))
        if dots:
            tip.append(_of("report.tip.each", ctx, values=" · ".join(kit.exact(v) for v in dots)))
        if seen:
            notes.append(_of("report.k_of_n", ctx, k=seen[0], n=seen[1]))
            tip.append(_of("report.tip.found_in", ctx, k=seen[0], n=seen[1]))
    else:
        notes.append(_of("report.one", ctx))
        tip.append(t("report.tip.value", value=kit.exact(value)))
    if _is_number(row.get("count")):
        tip.append(t("report.tip.count", n=f"{row['count']:,}"))
    if _is_number(row.get("max_ms")):
        tip.append(_of("report.tip.longest_any", ctx, value=kit.exact(row["max_ms"])) if several else
                   t("report.tip.longest", value=kit.exact(row["max_ms"])))
    # A pool's workers share one cut name, and the bar is their time together
    # (#511).
    threads = row.get(merge_mod.THREADS)
    if isinstance(threads, int) and threads > 1:
        notes.append(t("report.threads", n=threads))
        tip.append(t("report.tip.threads", n=threads))
    mark = {"name": name, "mono": mono, "subs": subs, "value": value, "dots": dots,
            "figure": words.time_figure(value), "notes": notes, "tip": tip}
    return mark, [value, *dots]


# The same under a name another page can call: the answer draws the rows a
# cause cites the way the report draws its own.
chart_row = _mark
# And the words around them: what a share is of, in the language's own words
# for the report's noun (`_of`); and `chart_unit`, what a chart's axis is in.
noun_said = _of


def _measurements(c: dict[str, Any], ctx: Any, several: bool) -> str:
    """The technical layer of one check: its name in echolot, its thresholds,
    its rows as bars. For a check with no rows, that it has none and why."""
    det, rows = c["det"], c["rows"]
    fires = _fires_at(det, rows)
    # The detector's own title, in the page's language where it is its
    # header's words (`i18n.detector`).
    title = i18n.detector(c["id"], "technical", str(det.get("title") or ""))
    out = [f'<p class="small sub"><code>{e(c["id"])}</code> {e(title)}<br>{e(_thresholds(det, fires))}</p>']
    if not rows:
        out.append(f'<p class="small sub">{e(t("report.norows.fine" if c["level"] == plain.FINE else "report.norows.failed"))}</p>')
        if det.get("error"):
            out.append(f'<p class="small sub">{markup("report.error", error=det["error"])}</p>')
        return "".join(out)
    marks, values = [], [fires[1]] if fires else []
    for row in rows:
        detail = render_mod.shown(row).get("detail")
        # The caption in the page's language, a name from the trace as it is.
        said = render_mod.clip_evidence(detail, PANEL_DETAIL, lambda part: i18n.caption(part, c["id"]))
        mark, seen = _mark(row, ctx, [row.get("code"), said], several, c["id"])
        marks.append(mark)
        values += seen
    out.append(kit.chart(marks, kit.nice_top(max(values)), mark=fires[1] if fires else None, unit=chart_unit(several)))
    out.append(kit.chart_key(t("report.key.median") if several else _of("report.key.this", ctx),
                             _of("report.key.each", ctx) if several else None,
                             t("report.key.fires") if fires else None))
    # Rows from a part of the recordings: the rest could not be read, or failed.
    if det.get("checked") is False and det.get("reason"):
        out.append(f'<p class="small sub">{kit.prose(i18n.reason(det["reason"]))}</p>')
    part = merge_mod.short_runs(det.get("failed_runs"))
    if part:
        out.append(f'<p class="small sub">{e(t("report.failed_repeats", k=part[0], n=part[1], error=det.get("error")))}</p>')
    return "".join(out)


def chart_unit(several: bool) -> str:
    """What a chart's axis is in: the median over the recordings, or one."""
    return t("report.unit.median") if several else t("report.unit.one")


def _request_lines(c: dict[str, Any]) -> str:
    """What goes to the agent for one check: its first rows in the report's
    order, each as the report names it, one to a line."""
    out = []
    for row in c["rows"][:REQUEST_ROWS]:
        figure = f"{_number(row.get(merge_mod.metric_of(row)))} ms"
        if row.get("runs"):
            figure += f", {row['runs']} runs"
        bits = [str(row.get("location")), c["id"], figure]
        if row.get("detail"):
            bits.append(render_mod.clip_evidence(row["detail"], REQUEST_DETAIL))
        out.append("- " + " · ".join(bits))
    more = len(c["rows"]) - REQUEST_ROWS
    if more > 0:
        out.append(f"- and {more} more of {c['id']}")
    return "\n".join(out)


def _weight(c: dict[str, Any]) -> float:
    """How large the largest thing a check found is: what "the largest"
    means when the page suggests where to start."""
    return max((_value(r) for r in c["rows"]), default=0.0)



# ---------------------------------------------------------------------------
# a check's tile


# A time as the sentences say it, "0.7 s" or "85 ms", outside a name in
# backticks: what a tile's big figure is read from.
_TIME = re.compile(r"(?<![\w.])(\d+(?:\.\d+)?) (ms|s)\b")
_POINTER = re.compile(r" \([^()\s]+:\d+\)$")


def short_name(name: str) -> str:
    """A name from the trace without what the tile's headline already says
    of it: the file and line a composable is declared at, and the package of
    a class. `com.example.app.ui.FeedScreen (FeedScreen.kt:24)` is
    `FeedScreen`; `com.example.app.StoreRepository.load` is
    `StoreRepository.load`. A name of no package is itself."""
    name = _POINTER.sub("", name)
    parts = name.split(".")
    if " " in name or len(parts) < 2:
        return name
    first = next((i for i, part in enumerate(parts) if part[:1].isupper()), len(parts) - 1)
    return ".".join(parts[first:])


def _said_ms(v: float) -> str:
    """A row's figure in a tile, as a page says a time (`words.time_figure`)."""
    return words.time_figure(v)


def _first(said: str) -> tuple[str, str]:
    """A check's sentences: the first one, which the tile shows, and the rest,
    which Details does."""
    m = _FIRST_SENTENCE.fullmatch(said or "")
    return (m.group(1), m.group(2)) if m else (said or "", "")


def _said_times(said: Any) -> list[Time]:
    """The `words.Time`s a sentence of the engine's says, in its order."""
    if isinstance(said, Time):
        return [said]
    if not isinstance(said, Said):
        return []
    return [t for part in (*said.parts, *said.args.values()) for t in _said_times(part)]


def _figure(c: dict[str, Any]) -> str:
    """The big figure of a check's tile: the first time its own first sentence
    says in the engine's English (`english`), whatever the page's language,
    so that the figure and the words never disagree ("waited 4 ms" under a
    figure of the row's 16 ms would), or its first own row's (`lead`) where
    the sentence says none. Nothing where that is no time at all: a check whose rows are
    moments, not stretches, measured no duration (`anr`), and "0.0 ms" would
    read as a freeze that took none."""
    found = _TIME.search(re.sub(r"`[^`]*`", "", _first(c.get("english") or "")[0]))
    if not found:
        ms = _value(c["lead"][0])
    else:
        # The time as the sentence holds it, by its milliseconds where it is
        # a `Time` ("0.2 s" of a row of 180 ms), and said as a page says one.
        said = f"{found.group(1)} {found.group(2)}"
        held = next((x for x in c.get("times") or () if str(x) == said), None)
        ms = held.ms if held is not None else float(found.group(1)) * (1000 if found.group(2) == "s" else 1)
    return _lead_said(c).get(ms) or _said_ms(ms) if ms > 0 else ""


def _lead_said(c: dict[str, Any]) -> dict[float, str]:
    """The times of a check's bars, its three largest own rows, by their
    milliseconds: those of a second or more at one precision
    (`words.times_figures`, #1787), the rest in whole milliseconds, where a
    bar of 40 ms said in seconds beside one of 1.2 s would read "0.0 s".
    The tile's figure takes its row's, so the two agree."""
    values = list(dict.fromkeys(sorted((_value(r) for r in c["lead"]), reverse=True)[:3]))
    long = [v for v in values if v >= 1000]
    said = dict(zip(long, words.times_figures(long), strict=True))
    return {v: said.get(v) or words.time_figure(v) for v in values}


def _runs_chip(row: dict[str, Any], ctx: Any) -> str:
    """In how many of the recordings the first row was found, as a quiet chip."""
    seen = _seen(row)
    if not seen:
        return ""
    k, n = seen
    said = _of("report.in_all", ctx, n=n) if k == n else _of("report.in_k_of_n", ctx, k=k, n=n)
    return f'<span class="runs-c">{e(said)}</span>'


def _bars(c: dict[str, Any], ctx: Any) -> str:
    """A check's largest own rows (`lead`), three at most, as bars in its
    tint: its measurements at a glance. A check of one row has its figure, and no bar.
    Each bar names its row by its short name (`short_name`), and the whole
    name is its tooltip: the headline above gives the first one whole."""
    rows = c["lead"]
    if len(rows) < 2:
        return ""
    biggest = sorted(rows, key=lambda r: -_value(r))
    top = _value(biggest[0]) or 1.0
    out = []
    figures = _lead_said(c)
    for r in biggest[:3]:
        name = plain.where_said(c["id"], r, ctx)
        word, said = plain.is_word(name), str(i18n.said(name))
        short = said if word else short_name(said)
        tip = f' title="{e(said)}"' if short != said else ""
        out.append(f'<div class="mb-r"><span class="mb-n{" mb-w" if word else ""}"{tip}>{e(short)}</span>'
                   f'<span class="mb-v">{e(i18n.figure(figures[_value(r)]))}</span>'
                   f'<span class="mb-t"><i style="width:{_value(r) / top * 100:.1f}%"></i></span></div>')
    if len(rows) > 3:
        out.append(f'<p class="mb-more">{e(t("report.bars.more", n=len(rows) - 3))}</p>')
    return f'<div class="mb" aria-hidden="true">{"".join(out)}</div>'


def _more(c: dict[str, Any], body_html: str) -> str:
    """The fold at the foot of a check's tile: the level's chip, then Details,
    which opens the tile to the full width."""
    return kit.more(body_html, kit.pill(c["level"]))


def _since(c: dict[str, Any], worse: dict[str, Any] | None) -> str:
    """The mark of a check the scenario's last comparison found worse: what
    it is worse than, in a pill that leads to the comparison where a served
    page has its address. Nothing for any other check."""
    if not worse or c["id"] not in worse["ids"]:
        return ""
    face = f'{kit.move_icon("worse")}{e(worse["said"])}'
    return (f'<a class="st plain since" href="{e(worse["href"])}">{face}</a>' if worse.get("href")
            else f'<span class="st plain since">{face}</span>')


def _check_tile(c: dict[str, Any], ctx: Any, several: bool, placed: str = "", at: str = "",
                since: str = "", wide: bool = False) -> str:
    """A check that found something: its icon and title, the tick, the mark
    of a check the last comparison found worse (`since`, already drawn), its
    figure and its largest rows, its first sentence; under Details the rest
    of what it found, why that matters, and its measurements. `placed` is the
    links to its rows' longest occurrences on the timeline, already drawn;
    `at`, its place in the page's arrival (`kit.arrive`), if it has one;
    `wide`, whether it takes the grid's whole width (`kit.spans`)."""
    first, rest = _first(c.get("tile_said") or c["said"])
    row = c["lead"][0] if c["lead"] else None
    tick = kit.tick_box(c["key"], c["kind"], c["title"], _request_lines(c), weight=_weight(c)) if c["hot"] else ""
    head = kit.tile_head(c["id"], e(c["title"]), right_html=tick, tag="h3", title_id=f"t-{c['key']}")
    head += f'<p class="c-since">{since}</p>' if since else ""
    where = plain.where_said(c["id"], row, ctx) if row is not None else ""
    big = _figure(c) if row is not None else ""
    said = str(i18n.said(where))
    # With no figure the line names its row only where the sentence under it
    # does not: a freeze's reason said twice, once alone, reads as two things.
    # The headline, the bars and the sentence name the first row short, its
    # whole name the headline's tooltip; Details names every row in full
    # (#1549, #1557, #1582).
    short = said if plain.is_word(where) else short_name(said)
    tip = f' title="{e(said)}"' if short != said else ""
    of = ("" if not big and said in first else e(said) if plain.is_word(where)
          else f"<code{tip}>{e(short)}</code>")
    if short != said:
        first = str(first).replace(f"`{said}`", f"`{short}`")
    chip = _runs_chip(row, ctx) if row is not None else ""
    figure = kit.figure(big, of, chip) if big or of or chip else ""
    words = ((f'<p class="c-rest">{kit.prose(rest)}</p>' if rest else "")
             + (f'<div><h4 class="more-k">{e(t("report.why"))}</h4><p class="c-why">{e(c["why"])}</p></div>' if c["why"] else "")
             + placed)
    return (f'<article class="tile chk{" wide" if wide else ""} {kit.TINT[c["kind"]]}" id="check-{e(c["key"])}" data-group="{c["kind"]}" '
            f'aria-labelledby="t-{e(c["key"])}"{at}>{head}{figure}{_bars(c, ctx)}<p class="c-said">{kit.prose(first)}</p>'
            + _more(c, f'<div class="more-txt">{words}</div><div class="more-m">{_measurements(c, ctx, several)}</div>')
            + "</article>")


def _group(kind: str, items: list[dict[str, Any]], ctx: Any, several: bool, links: Any, at: str = "",
           worse: dict[str, Any] | None = None, wide: bool = True) -> str:
    """The checks that found nothing, or that did not run, as one tile, as
    wide as the grid where `wide` (`kit.spans`): a row each, its icon and title, and the mark of one the last comparison
    found worse; a reason every one of them gives is said once above them.
    Each row opens to its sentence, why the check matters and its technical
    line."""
    if not items:
        return ""
    n = len(items)
    reasons = {c["said"] for c in items}
    shared = n > 1 and len(reasons) == 1
    if kind == "green":
        title = f"{kit.word(plain.FINE)} · {n}"
        sub = t("report.group.fine", n=n)
    else:
        title = f"{kit.word(plain.NOT_CHECKED)} · {n}"
        sub = t("report.group.grey", n=n)
        if all(c["level"] == plain.NOT_CHECKED for c in items):
            sub = t("report.group.grey_all", n=n)
    rows = []
    for c in items:
        word = "" if c["level"] in (plain.FINE, plain.NOT_CHECKED) else f'<span class="grp-w">{kit.pill(c["level"])}</span>'
        since = _since(c, worse)
        word += f'<span class="grp-w">{since}</span>' if since else ""
        said = "" if shared else f'<p class="grp-s">{kit.prose(c["said"])}</p>'
        why = f'<p class="c-why">{e(c["why"])}</p>' if c["why"] else ""
        rows.append(f'<details class="grp-r" id="check-{e(c["key"])}" data-group="{c["kind"]}"><summary>{kit.icon_tile(c["id"])}'
                    f'<span class="grp-t"><span class="grp-n">{e(c["title"])}</span>{word}</span>{kit.drawn("chev")}</summary>'
                    f'<div class="grp-b">{said}{why}{links(c)}{_measurements(c, ctx, several)}</div></details>')
    note = f'<div class="well grp-all"><p>{kit.prose(next(iter(reasons)))}</p></div>' if shared else ""
    return (f'<article class="tile grp{" wide" if wide else ""} {kit.TINT[kind]}" id="group-{kind}" '
            f'aria-labelledby="group-{kind}-h"{at}>'
            + kit.tile_head("fine" if kind == "green" else "not_checked", e(title), sub, tag="h3", title_id=f"group-{kind}-h")
            + f'{note}<div class="grp-list">{"".join(rows)}</div></article>')


# ---------------------------------------------------------------------------
# the top of the page: the launch, the time limit, what the report warns of


# The verdict's first sentence, "The launch takes 1.9 s.", with its time apart.
_LEAD = re.compile(r"(.*?\btakes) (\S+ (?:ms|s))\.?$")


def _in_unit(part: Any, unit: tuple[str, int], exact: Sequence[float]) -> Any:
    """A part of the verdict with each of its times (`plain._time`) in the
    page's unit and digits (`kit.limits_unit`): "You allowed 460 ms" under a
    head of "479 ms", not "0.46 s" (#1787). A time the sentence rounded is
    said from the one of `exact` it is, the window or its limit: "0.48 s" of
    a window of 478.51 ms is "479 ms", not "480 ms"."""
    if not isinstance(part, Said):
        return part
    if part.key in ("plain.unit.s", "plain.unit.ms"):
        shown = str(part.args.get("n") or "0")
        scale = 1000 if part.key == "plain.unit.s" else 1
        step = 10 ** -len(shown.partition(".")[2]) * scale
        ms = float(shown) * scale
        ms = next((x for x in exact if abs(x - ms) <= step / 2), ms)
        return kit.in_unit(ms, *unit)
    if part.key is None:
        return joined([_in_unit(p, unit, exact) for p in part.parts], part.sep) if part.parts else part
    args = {k: _in_unit(v, unit, exact) for k, v in part.args.items()}
    text = str(part)
    for k, v in part.args.items():
        if str(v) != str(args[k]):
            text = text.replace(str(v), str(args[k]), 1)
    return Said(part.key, text, **args)


def _told(report: dict[str, Any], ctx: Any) -> tuple[str, str, str, str]:
    """The verdict in the page's language (#1513): its first sentence with no
    full stop, the words of it before the time and the time, where it says
    one ("The launch takes", "1.9 s"), and the sentences after it. A verdict
    another version wrote is its own English, split where its sentences
    end."""
    text = plain.said_verdict(report, ctx).get("text") or ""
    parts = text.parts if isinstance(text, Said) and text.key is None else (text,) if isinstance(text, Said) else ()
    parts = tuple(plain.for_page(part) for part in parts)
    budget = (report.get("verdict") or {}).get("budget_ms")
    if parts and ctx.window_ms > 0 and _is_number(budget) and budget > 0:
        unit, exact = kit.limits_unit(ctx.window_ms, float(budget)), (ctx.window_ms, float(budget))
        parts = tuple(_in_unit(part, unit, exact) for part in parts)
    if parts:
        first = parts[0]
        headline = str(i18n.said(first)).strip().rstrip(".")
        rest = str(i18n.said(joined(parts[1:]))) if len(parts) > 1 else ""
        held = first.args.get("took") if isinstance(first, Said) and first.key and \
            first.key.startswith("plain.verdict.takes.") else None
        # A time `_in_unit` said in the page's unit is a plain "479 ms".
        took = str(i18n.said(held) if isinstance(held, Said) else i18n.figure(held) if held else "")
        words = headline[:-len(took)].strip() if took and headline.endswith(took) else ""
        return headline, words, took if words else "", rest
    m = _FIRST_SENTENCE.fullmatch(str(text).strip())
    headline, rest = (m.group(1), m.group(2)) if m else (str(text).strip(), "")
    headline = headline.rstrip(".")
    found = _LEAD.fullmatch(headline)
    return headline, found.group(1) if found else "", found.group(2) if found else "", rest


def spread(report: dict[str, Any]) -> list[tuple[str, float]]:
    """The launches' times as a reader is shown them, each by its word in
    `report.runs.*`: the fastest, the median and the slowest, or the fastest
    and the slowest of two recordings. None of them for one recording, or
    for a window that does not say all three."""
    w = report.get("window") or {}
    n, low, high, mid = _runs(report), w.get("duration_ms_min"), w.get("duration_ms_max"), w.get("duration_ms")
    if n < 2 or not all(_is_number(x) and x > 0 for x in (low, high, mid)):
        return []
    return [("fastest", low), ("slowest", high)] if n == 2 else [("fastest", low), ("median", mid), ("slowest", high)]


def _times(report: dict[str, Any], ctx: Any) -> tuple[str, str, str]:
    """The page's time and its limit, by the start page's rule (`kit.took_said`,
    #1530): in the limit's unit and digits, one unit and one precision for
    every time the page says of the launch. The time as `plain` writes it
    ("1.0 s"), for what is said beside it (`kit.beside`, `kit.one_unit`), and
    the time and the limit in the page's language. Empty where there is no
    time; the limit, where there is none."""
    budget = (report.get("verdict") or {}).get("budget_ms")
    budget = float(budget) if _is_number(budget) and budget > 0 else None
    if ctx.window_ms <= 0:
        return "", "", kit.said_ms(plain.hum_limit(budget)) if budget else ""
    head = kit.in_unit(ctx.window_ms, *kit.limits_unit(ctx.window_ms, budget))
    took, limit = kit.took_said(ctx.window_ms, budget)
    return head, took, limit


def _runs_cells(report: dict[str, Any], ctx: Any) -> str:
    """The launches as cells side by side (`spread`), larger for the median,
    each with its time; under them how many launches there were and the
    limit they are held to."""
    bits = spread(report)
    if not bits or launch_mod.is_whole(report.get("window") or {}):
        # The whole recording's length is the one the scenario set, and says
        # nothing of the app: no fastest, median or slowest of it (#1695).
        return ""
    n = _runs(report)
    head, _, limit = _times(report, ctx)
    # In the unit and to the digits of the head's time: the median reads as the head says it.
    said = kit.beside([x for _, x in bits], head) if head else [kit.said_ms(plain.hum(x)) for _, x in bits]
    cells = "".join(f'<li class="cl{" md" if word == "median" else ""}" tabindex="0" '
                    f'data-tip="{e(t("report.runs." + word))}&#10;{e(kit.exact(x))} ms">'
                    f'<span>{e(t("report.runs." + word))}</span><b>{e(time)}</b></li>'
                    for (word, x), time in zip(bits, said, strict=True))
    meta = " · ".join(x for x in (_of("report.head.runs", ctx, n=n),
                                  t("report.head.limit", limit=limit) if limit else "") if x)
    return (f'<div class="runs"><ul class="cal" style="--n:{len(bits)}">{cells}</ul>'
            f'<p class="runs-k">{e(meta)}</p></div>')


# The main thread's states as a reader says them, the report's own words in the tooltip.
_STATES = (("on_cpu", "report.state.on_cpu", "s-on"), ("sleeping", "report.state.sleeping", "s-sleep"),
           ("waiting_for_cpu", "report.state.waiting_for_cpu", "s-wait"), ("in_kernel", "report.state.in_kernel", "s-kernel"))
# The narrowest the bar is while it shows names inside it: under 700 px the page leaves them to the key (`report.css`),
# and at 700 px the bar is what is left of 700 after the page's gutters (2 x 24), the tile's padding (2 x 24), the well's
# (2 x 18) and a scrollbar: some 550 px, less the gaps between its segments. A name is written inside a segment only where
# it fits there whole at that width: the bar's face (Outfit, 14 px, medium) runs about 6.5 px a character in
# Chrome, counted here as 7 to leave room for a fallback face, plus the segment's own padding (2 x 12). The key under
# the bar has every state whole all the same (#1167). This is the page's guess with script off: with it on, `base.js`
# measures each segment at the width it has and writes the label wherever it fits there whole (#1572).
_BAR_PX, _BAR_CHAR_PX, _BAR_PAD_PX = 540, 7.0, 24


def _budget_label(key: str, said: str) -> str:
    """A state of the main thread by the name `report.md` gives it, in the
    page's language; one the catalog does not name, as `report.md` does."""
    try:
        message(f"report.budget.{key}")
    except KeyError:
        return said
    return t(f"report.budget.{key}")


def _fits_inside(label: str, share: float) -> bool:
    """Whether a state's label fits whole inside its segment, a share in
    percent of the bar, at the narrowest width that shows labels."""
    return share / 100 * _BAR_PX >= len(label) * _BAR_CHAR_PX + _BAR_PAD_PX


@functools.cache
def _mute() -> dict[str, str]:
    """The classes that keep a state's word out of its segment in each theme
    where it does not read there at 4.5:1 (`tokens.reads`, `report.css`), by
    the segment's class: `s-mute-dark` on the wait step's."""
    unread = {theme: tokens.reads(theme) for theme in tokens.THEMES}
    return {cls: "".join(f" s-mute-{theme}" for theme in tokens.THEMES if not unread[theme].get(cls[2:]))
            for *_, cls in _STATES}


def _main_thread(report: dict[str, Any], took: str, head: str = "") -> str:
    """How the main thread spent the window, as one bar of its states' shares:
    not when each came, how much of each there was. A state's label goes
    inside its segment where it fits there whole and, in each theme, only
    where it reads on the segment at 4.5:1 (`_mute`); the key under the bar
    and the tip name every state. Every segment holds its label: `s-small`
    hides it where `_fits_inside` guesses it does not fit, and `base.js`
    sets that class anew from what the browser measures (#1572). Every part in the unit
    and to the digits of the head's time (`kit.one_unit`), one under the
    least step "under 0.1 s"."""
    budget = (report.get("window") or {}).get("main_thread") or {}
    window = float(budget.get("window_ms") or 0)
    if not window:
        return ""
    labels = dict(render_mod.BUDGET_LABELS)
    seg, key = [], []
    shown = [(k, key_, cls, float(budget.get(k) or 0)) for k, key_, cls in _STATES if float(budget.get(k) or 0) > 0]
    times = kit.one_unit([ms for *_, ms in shown], head or None) if shown else []
    for (k, key_, cls, ms), time in zip(shown, times, strict=True):
        said = t(key_)
        share = ms / window * 100
        label = f"{said} · {time}"
        small = "" if _fits_inside(label, share) else " s-small"
        tip = f"{e(_budget_label(k, labels.get(k, k)))}&#10;{e(t('report.tip.share', value=kit.exact(ms), share=Figure(f'{share:.1f}'), of=kit.exact(window)))}"
        seg.append(f'<i class="{cls}{_mute()[cls]}{small}" style="flex:{ms:.2f} 1 0" tabindex="0" data-tip="{tip}">{e(label)}</i>')
        key.append(f'<li><i class="sw {cls}"></i>{e(said)} <b>{e(time)}</b> {e(t("unit.pct", n=f"{share:.0f}"))}</li>')
    spent = t("report.mt.title", took=took)
    return (f'<div class="well mt"><p class="mt-t">{e(spent)}</p>'
            f'<div class="seg" role="img" aria-label="{e(spent)}">{"".join(seg)}</div>'
            f'<ul class="seg-k">{"".join(key)}</ul></div>')


def _launch(report: dict[str, Any], ctx: Any, link_html: str, note: str = "") -> str:
    """The launches as a tile, under the page's head, which says the verdict
    (`_head`): the fastest, the median and the slowest, and how the main
    thread spent the window; `note`, Check again's line where the head has
    the button; under Details the rest of the verdict, how the window was
    measured and what the main thread is."""
    v = report.get("verdict") or {}
    rest = _told(report, ctx)[3]
    head, took, _ = _times(report, ctx)
    warning = v.get("warning")
    # How the window was measured is a range of recordings' lengths when the
    # window is the recording, and says nothing of the scenario.
    measured = "" if warning else _measured(report, ctx)
    spent = _main_thread(report, took or kit.said_ms(plain.hum(ctx.window_ms)), head)
    told = "".join(f'<p class="small sub">{e(said)}</p>'
                   for said in (rest, measured, t("report.mt.sub") if spent else "") if said)
    w = report.get("window") or {}
    head = kit.tile_head("launch", e(report.get("scenario") or t("report.the_window")), w.get("process") or "",
                         right_html=link_html, tag="h2", title_id="launch-h")
    return (f'<article class="tile launch lv-time" aria-labelledby="launch-h"{kit.arrive(0)}>{head}'
            + _runs_cells(report, ctx) + spent + note
            + (kit.fold(t("kit.details"), told, "foot") if told else "") + "</article>")


def _head(report: dict[str, Any], ctx: Any, hot: int, again: str = "") -> str:
    """The page's head, as the start page's: the verdict's first sentence as
    the h1, the launch's time in it; under it the verdict in words, the limit
    and how many launches it stands on; and the one primary action: Dig
    deeper where a check found something, which leads to the tile that
    starts it, else Check again where the page can start one (`again`)."""
    v = report.get("verdict") or {}
    headline, words, said, rest = _told(report, ctx)
    # The verdict's words, and its time by the page's rule (`_times`), not the
    # sentence's, which keeps the digits that make its ratio its own (#868).
    _, took, limit = _times(report, ctx)
    title = (f'{kit.heading(words)} <span class="pg-num">{e(took)}</span>' if said and took
             else kit.heading(headline or t("report.doc_title")))
    if v.get("level") == plain.NOT_CHECKED and v.get("warning") and took:
        # A time the verdict did not judge: the start page's head, what was
        # measured and its time. The callouts under the head say why it was
        # not judged; no line under it says so a third time (#1540).
        before, _, after = t("dash.head.took", what=t(f"dash.what.{ctx.noun}"), took="\0").partition("\0")
        title = f'{e(before)}<span class="pg-num">{e(took)}</span>{e(after)}'
    elif launch_mod.is_whole(report.get("window") or {}):
        # The whole recording runs as long as the scenario set: its length
        # says nothing of the app, and the head says what the checks found
        # instead (#1695).
        title = kit.heading(_found_head(report))
    sub = [kit.verdict_word(v.get("level")) if v.get("level") else "",
           t("report.head.limit", limit=limit) if limit else "",
           _of("report.head.runs", ctx, n=_runs(report)) if _runs(report) else ""]
    # Dig deeper is the agent's tile's button (`picks.js`), drawn here: off
    # until a check is ticked, which the tile's line under its count says.
    action = (f'<button type="button" class="btn primary needs-js" id="agent-go" aria-describedby="agent-why" disabled>'
              f'{e(t("kit.dig"))}</button>' if hot else again)
    # The reason Dig deeper is off stands in the head's line too, until a
    # tick turns it on (`picks.js` hides it).
    why = (f'<span id="agent-head-why"><span aria-hidden="true"> · </span>{e(t("report.head.dig_why"))}</span>'
           if hot else "")
    return kit.page_head(title, sub, action, title_id="report-h", sub_html=why)


def _found_head(report: dict[str, Any]) -> str:
    """The head of a report whose window is the whole recording: what the
    checks found, the ones that need attention first, else the ones worth a
    look, else that none found anything."""
    kinds = [c["kind"] for c in _checks(report) if c["hot"]]
    if "red" in kinds:
        return t("report.head.found.red", n=kinds.count("red"))
    if kinds:
        return t("report.head.found.yellow", n=len(kinds))
    return t("report.head.found.none")


def _limit_label(at: float, text: str) -> str:
    """A label of the limit's bar, on a line of its own: the limit's above the
    bar, the launch's under it, so that the two never print over each other
    however close they are. It runs on from its point in the bar's first half
    and up to it in the second, and so never past either end."""
    end = ' class="end"' if at > 50 else ""
    return f'<p class="lim-k"><span{end} style="left:{at:.1f}%">{e(text)}</span></p>'


def _limit_tile(report: dict[str, Any], limit: dict[str, Any] | None = None) -> str:
    """The time limit as a tile: the limit as its figure and the launch drawn
    against it, or that none is set; then what sets it, where the page can
    (`limit`, from `limit_page.beside`). Where the config's limit is not the
    one the report was made with, the figure is the config's, set, with
    nothing drawn against it: the note under the field says the report holds
    the launch against it once the recordings are read again. A page on disk
    with no limit has no such tile: the verdict's chip says it.

    What sets the limit is a fold, closed, so that the tile is as tall as
    the launch's beside it; open where the report was made with another
    limit, whose note is in it."""
    limit = limit or {}
    limit_html = limit.get("html", "")
    v = report.get("verdict") or {}
    budget, window = v.get("budget_ms"), float((report.get("window") or {}).get("duration_ms") or 0)
    has = _is_number(budget) and budget > 0
    if not has and not limit_html:
        return ""
    kind = kit.tone(v.get("level"))
    now = limit.get("now")
    if limit.get("behind"):
        body = (kit.figure(kit.said_ms(plain.hum_limit(now)), e(t("report.limit.set"))) if _is_number(now) and now > 0
                else f'<p class="lim-none">{e(t("report.limit.none_set"))}</p>')
    elif has:
        top = max(budget, window) * 1.08
        _, took, said = _times(report, plain._Ctx(report))
        took = took or kit.said_ms(plain.hum(window))
        at, upto = budget / top * 100, window / top * 100
        noun = plain._Ctx(report)
        drawn = _of("report.limit.label", noun, took=took, limit=said)
        body = (kit.figure(said, e(t("report.limit.allowed")))
                + f'<div class="lim-draw" role="img" aria-label="{e(drawn)}">'
                + _limit_label(at, t("report.limit.k", limit=said))
                + f'<div class="lim-bar"><i style="width:{upto:.1f}%"></i><b style="left:{at:.1f}%"></b></div>'
                + _limit_label(upto, _of("report.limit.took", noun, took=took)) + "</div>")
    else:
        body = (f'<p class="lim-none">{e(t("report.limit.none_set"))}</p>'
                + kit.fold(t("kit.details"), f'<p class="small sub">{e(t("report.limit.with"))}</p>', "foot"))
    if limit_html:
        set_now = has or (_is_number(now) and now > 0)
        limit_html = kit.fold(t("report.limit.change" if set_now else "report.limit.set_one"), limit_html, "lim-f",
                              opened=bool(limit.get("behind")))
    return (f'<article class="tile lim-tile {kit.TINT[kind]}" aria-labelledby="lim-h"{kit.arrive(1)}>'
            + kit.tile_head("limit", e(t("limit.label")), _of("report.limit.sub", plain._Ctx(report)), title_id="lim-h")
            + body + limit_html + "</article>")


def _warned(report: dict[str, Any]) -> str:
    """What the report warns of, above everything: a window that is not the
    scenario's (#557) makes every number under it about something else; a
    set recorded on an emulator, whose every number is the host's (#1390);
    then the CLI's own notes on the window."""
    # A report read from its file has the warning as its English: said anew
    # in the page's language where that says what the file says.
    v = plain.said_verdict(report) if (report.get("verdict") or {}).get("warning") else {}
    out = []
    lines, anchors, adds = split_notes(report)
    if v.get("warning"):
        # One message of the missed anchor (#1554): the CLI's note on it is not
        # a banner of its own, and the banner's More adds only what it does not say.
        details = "".join(f"<p>{kit.prose(n)}</p>" for n in dict.fromkeys(adds))
        more = kit.fold(t("kit.more"), details) if details else ""
        out.append(f'<div class="tile warn lv-red" id="window-warning" role="note">{kit.icon_tile("warn")}'
                   f'<div class="stack gap-2"><p>{kit.prose(i18n.said(v["warning"]))}</p>{more}</div></div>')
        lines = [n for n in lines if n not in anchors]
    if (report.get("environment") or {}).get("emulator") is True:
        # Every number under it is the host's (#1390).
        out.append(f'<div class="tile warn lv-yellow" id="emulator" role="note">{kit.icon_tile("warn")}'
                   f'<p>{markup("report.emulator")}</p></div>')
    # What only says what was read beside what warns, each with its own icon, as the start page draws them (#1167).
    notes = [kit.marked(n) for n in lines]
    for warns, ident, tint, face in ((False, "window-said", "lv-grey", "info"), (True, "window-notes", "lv-yellow", "warn")):
        said = "".join(f"<p>{kit.prose(n)}</p>" for w, n in notes if w is warns)
        if said:
            out.append(f'<div class="tile warn {tint}" id="{ident}" role="note">{kit.icon_tile(face)}'
                       f'<div class="stack gap-2">{said}</div></div>')
    return "".join(out)


# ---------------------------------------------------------------------------
# the checks, as a whole


def _overview(checks: list[dict[str, Any]], report: dict[str, Any], ctx: Any) -> str:
    """Every check at once: the count of the level that needs the reader most
    as the figure, a square per check in its colour that leads to it, and the
    counts of every level with what each colour means; under Details, what a
    check says and how its colour is chosen. The squares are one Tab stop,
    moved with the arrow keys (`rove.js`)."""
    count = {k: sum(1 for c in checks if c["kind"] == k) for k in kit.TONES}
    total = len(checks)
    order = (("red", plain.NEEDS_ATTENTION), ("yellow", plain.WORTH_A_LOOK), ("green", plain.FINE),
             ("grey", plain.NOT_CHECKED))
    kind, level = next(((k, lv) for k, lv in order if count[k]), order[-1])
    big = count[kind] if total else 0
    word = t("level.need_attention_many") if kind == "red" and big > 1 else kit.word(level)
    dots = "".join(f'<a href="#check-{e(c["key"])}" class="{kit.TINT[c["kind"]]}" style="--n:{n}" '
                   f'data-tip="{e(c["title"])}&#10;{e(kit.word(c["level"]))}" '
                   f'aria-label="{e(c["title"])}: {e(kit.word(c["level"]))}"></a>' for n, c in enumerate(checks))
    grey = (kit.word(plain.NOT_CHECKED) if not any(c["level"] == plain.MOVE_MARKER for c in checks)
            else t("report.legend.grey_both"))
    named = {"red": kit.word(plain.NEEDS_ATTENTION), "yellow": kit.word(plain.WORTH_A_LOOK), "green": kit.word(plain.FINE),
             "grey": grey}
    legend = []
    for k in kit.TONES:
        first = next((c for c in checks if c["kind"] == k), None)
        target = (f"#group-{k}" if k in ("green", "grey") and not first["hot"] else f'#check-{first["key"]}') if first else ""
        tag, href = ("a", f' href="{e(target)}"') if target else ("span", "")
        legend.append(f'<{tag}{href} class="lgd {kit.TINT[k]}{"" if count[k] else " zero"}" data-view="{k}">{kit.icon(k)}'
                      f'<span>{e(named[k])}</span><b>{count[k]}</b></{tag}>')
    return (f'<article class="tile sum {kit.TINT[kind]}" aria-labelledby="sum-h"{kit.arrive(3)}>'
            + kit.tile_head("checks", e(t("report.checks_n", n=total)), t("report.checks_sub"),
                            tag="h3", title_id="sum-h")
            + (kit.figure(str(big), chip_html=f'<span class="st {kind}">{kit.icon(kind)}{e(word)}</span>') if total else "")
            + (f'<div class="dots" data-rove role="group" aria-label="{e(t("report.dots_label"))}">{dots}</div>'
               if total else "")
            + f'<div class="legend">{"".join(legend)}</div>{_rule(checks, report, ctx)}</article>')


def _rule(checks: list[dict[str, Any]], report: dict[str, Any], ctx: Any) -> str:
    """The overview's Details: what every check says, the checks switched off
    in the config, and how a level is chosen, in a sentence each, with the
    numbers `plain` holds."""
    return kit.fold(t("kit.details"), f'<p class="small sub">{e(_checks_said(checks, report))}</p>'
                    f'<h4 class="more-k">{e(t("report.rule.title"))}</h4>' + colours(ctx), "foot")


def colours(ctx: Any) -> str:
    """How a level is chosen, a sentence each, with the numbers `plain`
    holds: what a launch (or a run, or a recording) needs to be red, and
    what each other colour says. `ctx` names what the window is (`noun`)."""
    share, floor = t("unit.pct", n=f"{plain.SHARE * 100:.0f}"), f"{plain.FLOOR_MS / 1000:g} s"
    return kit.quiet_list([
        ("red", kit.word(plain.NEEDS_ATTENTION), _of("report.rule.red", ctx, share=share, floor=floor)),
        ("yellow", kit.word(plain.WORTH_A_LOOK), _of("report.rule.yellow", ctx)),
        ("grey", kit.word(plain.MOVE_MARKER), t("report.rule.marker")),
        ("green", kit.word(plain.FINE), t("report.rule.fine")),
        ("grey", kit.word(plain.NOT_CHECKED), t("report.rule.not_checked")),
    ])


def _checks_said(checks: list[dict[str, Any]], report: dict[str, Any]) -> str:
    """How many checks there are and what each says, and how many more the
    config switched off."""
    said = t("report.checks_said", n=len(checks))
    off = len((report.get("summary") or {}).get("absent_ids") or [])
    return said + (" " + t("report.checks_off", n=off) if off else "")


def _checks_html(checks: list[dict[str, Any]], report: dict[str, Any], ctx: Any, several: bool,
                 placed: Any, worse: dict[str, Any] | None = None) -> str:
    """The section of the checks: its heading, the overview and the
    tile that leads to the agent beside the tiles of the checks that found
    something, then the ones that are fine and the ones that did not run, a
    group of one row before a longer one, so that the grid closes up
    (`kit.spans`). The checks the last comparison found worse carry its mark
    (`_since`)."""
    hot = [c for c in checks if c["hot"]]
    green = [c for c in checks if not c["hot"] and c["kind"] == "green"]
    grey = [c for c in checks if not c["hot"] and c["kind"] != "green"]
    agent = kit.agent(len(hot), *reversed(_start_words(checks)), at=kit.arrive(7)) if hot else ""
    # The first row of the grid comes back with the overview, the second a
    # step later; what is further down is not on the first screen.
    places = iter((4, 5, 6, 7))

    def at() -> str:
        i = next(places, None)
        return kit.arrive(i) if i is not None else ""
    groups = sorted((g for g in (("green", green), ("grey", grey)) if g[1]), key=lambda g: len(g[1]) > 1)
    wide = kit.spans([None] * len(hot) + [len(items) for _, items in groups])
    tiles = "".join(_check_tile(c, ctx, several, placed(c), at(), _since(c, worse), wide=w) for c, w in zip(hot, wide[:len(hot)], strict=True))
    groups_html = "".join(_group(kind, items, ctx, several, placed, at(), worse, wide=w)
                          for (kind, items), w in zip(groups, wide[len(hot):], strict=True))
    none = f'<p class="tile none"{at()}>{e(t("report.none"))}</p>' if not checks else ""
    checked = e(t("report.checked"))
    return (f'<section class="checks" aria-label="{checked}" data-level=".c-side, .grid"><div class="c-side">{_overview(checks, report, ctx)}{agent}</div>'
            f'<div class="grid">{tiles}{groups_html}{none}</div></section>')


def _timeline_html(found: list[tuple[int, "timeline_mod.Moment"]], href: Any, short: bool = False) -> str:
    """Links that open moments of the report in Perfetto UI with their trace
    (#132), on `echolot ui`'s timeline page: `href` gives its address for a
    moment, by the moment's index among the report's, or None for one whose
    recording is not on disk. Nothing on a page written to disk, which names
    no address outside itself: report.md has the links to Perfetto UI.

    `short` is the one link at the head of the launch's tile: it says what it
    does, and which moment it opens is its tooltip and, for a screen reader,
    the rest of its name."""
    links = []
    for i, m in found:
        served = href(i) if href else None
        said = timeline_page.words(m) if served else ""
        if served and short:
            links.append(f'<a class="pillink" href="{e(served)}" target="_blank" rel="noopener" '
                         f'title="{e(said.replace("`", ""))}">{e(t("report.open_perfetto"))}'
                         f'<span class="vh">: {md.inline(said)}</span>{kit.drawn("out")}</a>')
        elif served:
            links.append(f'<a class="pillink" href="{e(served)}" target="_blank" rel="noopener">'
                         f'{md.inline(said)}{kit.drawn("out")}</a>')
    if not links:
        return ""
    if short:
        return f'<p class="links">{" ".join(links)}</p>'
    return f'<p class="links"><span class="links-k">{e(t("report.open_perfetto_k"))}</span> {" ".join(links)}</p>'


# ---------------------------------------------------------------------------
# what the verdict says beside its sentence, and where to start


_UNIT = re.compile(r"[ \u00a0][^ \u00a0\d]+$")  # the unit after a figure, "84 ms"


class _Notes:
    """The notes on what was measured that a page says in its own words, in
    its language (#1546, #1560), where `report.md` says the window: the
    recordings that gave nothing to measure, launches that ended elsewhere
    or had not ended, first launches since an install, repeats that started
    apart, repeats several-fold apart, a start or end mark that matched
    only before the start, missed in some repeats, was not found, never
    ended, closed on a trampoline or is not named, a main thread blocked
    when the measurement began, ends the recording lost, boot receivers,
    and repeats that ended two ways. `render` and `launch` decide when each
    is said, for the file and the page alike; the rest of the notes are the
    file's lines. Each is marked as a warning where the file marks it.

    Their times are said as the rest of the page says them: from a second,
    in the unit and digits of the page's own time (`head`, as `plain` says
    it, "1.3 s"), so a note says "2.1 s against the set's median of 1.3 s"
    under a head of 1.3 s, not "2,100 ms"; under a second, in whole
    milliseconds, as the checks' cards say theirs: "84 ms", not "0.1 s"."""

    def __init__(self, head: str | None = None) -> None:
        self.head = head

    def _times(self, *ms: float) -> list[str]:
        times = [float(x) for x in ms]
        long = [x for x in times if x >= 1000]
        said = iter(kit.beside(long, self.head if self.head and self.head.endswith(" s") else plain.hum(max(long)))
                    if long else [])
        return [next(said) if x >= 1000 else kit.said_ms(f"{x:.0f} ms") for x in times]

    def no_window(self, groups: dict[str, list[str]], read: int) -> str:
        names = ", ".join(n for each in groups.values() for n in each)
        if len(groups) == 1:
            (reason, each), = groups.items()
            return "> ⚠️ " + t("report.note.no_window", n=len(each), names=names, reason=reason, read=read)
        reasons = " ".join(f"{', '.join(each)}: {reason}" for reason, each in groups.items())
        return "> ⚠️ " + t("report.note.no_window_several", names=names, reasons=reasons, read=read)

    def diverged(self, times: str, kind: str) -> str:
        return "> ⚠️ " + t(f"report.note.diverged.{kind}", times=Figure(times))

    def anchor(self, case: str, key: str, glob: str, **facts: Any) -> str:
        mark, fallback = t(f"report.note.mark.{key}"), t(f"report.note.fallback.{key}")
        if case == "not_found":
            near = facts.pop("near")
            facts["near"] = t("report.note.anchor.near", n=len(near), names=", ".join(f"`{n}`" for n in near)) \
                if near else ""
        return "> ⚠️ " + t(f"report.note.anchor.{case}", mark=mark, glob=glob, fallback=fallback, **facts)

    def opened_blocked(self, inside: dict[str, Any], launch: bool) -> str:
        total, before = self._times(inside["total_ms"], inside["before_ms"])
        return "> ⚠️ " + t(f"report.note.blocked.{'launch' if launch else 'anchored'}", state=inside["state"],
                            total=total, before=before)

    def mixed_drawn(self, called: int, total: int, rest: int) -> str:
        return "> ⚠️ " + t("report.note.mixed.drawn", called=called, n=total, rest=rest)

    def mixed_closed(self, counted: Sequence[tuple[str, int]], total: int) -> str:
        known = (launch_mod.LAUNCH, launch_mod.HANDOVER)
        said = t("report.note.and").join(
            t(f"report.note.ended.{kind}", n=n) if kind in known else t("report.note.ended.other", kind=kind, n=n)
            for kind, n in counted)
        return "> ⚠️ " + t("report.note.mixed.closed", counted=said, n=total)

    def elsewhere(self, left: Sequence[dict[str, Any]], names: Sequence[str], read: int) -> str:
        each = ", ".join(t("report.note.elsewhere.each_repeat" if e.get("repeat") else "report.note.elsewhere.each",
                           name=name, repeat=e.get("repeat") or "", activity=e.get("activity") or "")
                         for name, e in zip(names, left, strict=True))
        others = left[0].get("others")
        rest = t("report.note.elsewhere.others", read=read, activity=others) if others else ""
        return "> ⚠️ " + t("report.note.elsewhere", n=len(left), names=each, others=rest, read=read)

    def unfinished(self, names: Sequence[str], read: int) -> str:
        return "> ⚠️ " + t("report.note.unfinished", n=len(names), names=", ".join(f"`{n}`" for n in names), read=read)

    def _apart(self, entries: Sequence[dict[str, Any]], report: dict[str, Any], several: bool = True) -> str:
        """"Their times are 1.5 and 1.6 s against the set's median of 1.1 s.",
        in the page's unit,, where every entry has its time and the report its median."""
        median = (report.get("window") or {}).get("duration_ms")
        times = [e.get("window_ms") for e in entries]
        if not (several and median and all(isinstance(ms, (int, float)) for ms in times)):
            return ""
        *said, middle = self._times(*times, median)
        return t("report.note.against", n=len(times), times=t("report.note.and").join(said), median=middle)

    def first_since(self, first: Sequence[dict[str, Any]], names: Sequence[str], report: dict[str, Any]) -> str:
        named = t("report.note.and").join(
            t("report.note.repeat_named", name=f"`{name}`", repeat=e["repeat"]) if e.get("repeat") else f"`{name}`"
            for name, e in zip(names, first, strict=True))
        traces = report.get("traces")
        several = bool(traces) and len(traces) > 1
        said = (t("report.note.first_since.one", names=named, at=first[0].get("installed_at") or "")
                if len(first) == 1 else t("report.note.first_since.several", names=named))
        tail = t("report.note.first_since.in_medians", n=len(first)) if several else ""
        return "> " + " ".join(x for x in (said + ".", self._apart(first, report, several),
                                           tail + t("report.note.first_since.warmup")) if x)

    def _found(self, state: Any, activity: Any) -> str:
        from ..runner import short_activity
        if state == "stopped":
            return t("report.note.found.stopped")
        if state == "resumed":
            return t("report.note.found.on", activity=short_activity(activity)) if activity \
                else t("report.note.found.front")
        return t("report.note.found.behind")

    def started_apart(self, apart: dict[str, Any], entries: Sequence[dict[str, Any]], names: Sequence[str],
                      report: dict[str, Any]) -> str:
        named = "; ".join(
            t("report.note.apart.each", name=t("report.note.apart.repeat", name=f"`{name}`", repeat=e["repeat"])
              if e.get("repeat") else f"`{name}`", found=self._found(e.get("state"), e.get("activity")))
            for name, e in zip(names, entries, strict=True))
        most = apart.get("most") or {}
        n = most.get("repeats")
        rest = t("report.note.apart.others", n=n) if isinstance(n, int) and n > 1 else t("report.note.apart.other")
        said = t("report.note.apart", names=named, rest=rest, found=self._found(most.get("state"), most.get("activity")))
        return "> ⚠️ " + " ".join(x for x in (said, self._apart(entries, report),
                                              t("report.note.apart.tail", n=len(entries))) if x)

    def no_anchor(self, which: str) -> str:
        return "> " + t(f"report.note.no_anchor.{which}")

    def trampoline(self, glob: str, seen: dict[str, Any]) -> str:
        first = t("report.note.trampoline.frame_of", name=f"`{seen['from']}`") if seen.get("from") \
            else t("report.note.trampoline.frame")
        then = f"`{seen['to']}`" if seen.get("to") else t("report.note.trampoline.another")
        runs = t("report.note.trampoline.runs", n=seen["runs"]) if seen.get("runs") else ""
        frame, after = self._times(seen["frame_ms"], seen["next_ms"])
        return "> ⚠️ " + t("report.note.trampoline", glob=glob, first=first, then=then, frame=frame, next=after) + runs

    def _where(self, runs: tuple[int, int] | None) -> str:
        if runs is None:
            return t("report.note.where.one")
        k, n = runs
        if n == 1:
            return t("report.note.where.one")
        return t("report.note.where.each", n=n) if k == n else t("report.note.where.some", k=k, n=n)

    def lost_ends(self, lost: dict[str, Any], runs: tuple[int, int] | None) -> list[str]:
        """"In 2 of 5 recordings the recording does not show where 2 slices
        and 1 thread state ended", and what echolot takes instead; then the
        slices a process or thread died with open."""
        where, out, parts = self._where(runs), [], []
        n, m = lost.get("slices") or 0, lost.get("states") or 0
        if n:
            names = ", ".join(f"`{x}`" for x in lost.get("names") or [])
            parts.append(t("report.note.lost.slices", n=n) + (f" ({names})" if names else ""))
        if m:
            parts.append(t("report.note.lost.states", n=m))
        if parts:
            out.append("> " + t("report.note.lost", n=n + m, what=t("report.note.and").join(parts), where=where))
        if k := lost.get("died") or 0:
            names = ", ".join(f"`{x}`" for x in lost.get("died_names") or [])
            died = t("report.note.lost.slices", n=k) + (f" ({names})" if names else "")
            who = t("report.note.died.process" if lost.get("died_with") == "process" else "report.note.died.thread")
            out.append("> " + t("report.note.died", n=k, who=who, what=died, where=where))
        return out

    def boot(self, rows: Sequence[dict[str, Any]]) -> str:
        each = []
        for row in rows:
            ranged = row.get("ms_min") is not None and row["ms_min"] != row["ms_max"]
            said = self._times(row["ms"], row["ms_min"], row["ms_max"]) if ranged else self._times(row["ms"])
            # "84 ms (61–102 ms)": the unit once in the range, where both ends share it.
            spread = ""
            if ranged:
                same = _UNIT.search(said[1]).group() == _UNIT.search(said[2]).group()
                spread = f" ({_UNIT.sub('', said[1]) if same else said[1]}–{said[2]})"
            runs = str(row.get("runs") or "").split("/")
            where = t("report.note.boot.runs", k=runs[0], n=int(runs[1])) if len(runs) == 2 and int(runs[1]) > 1 else ""
            each.append(t("report.note.boot.each", name=row["name"], ms=said[0], spread=spread, where=where))
        return "> ⚠️ " + t("report.note.boot", each="; ".join(each))


def _notes_head(report: dict[str, Any]) -> str | None:
    """The page's time as `plain` says it, in the unit and digits `_times`
    puts it in; None where the report has no time."""
    took = (report.get("window") or {}).get("duration_ms")
    if not _is_number(took) or took <= 0:
        return None
    budget = (report.get("verdict") or {}).get("budget_ms")
    return kit.in_unit(float(took), *kit.limits_unit(float(took), float(budget) if _is_number(budget) and budget > 0 else None))


def window_notes(report: dict[str, Any]) -> list[str]:
    """What the CLI says of the window beside its length: the recordings the
    set left out, repeats that diverged several-fold, repeats that did not
    close the launch window the same way (#1283), and a scenario with no
    start or end anchor, whose window runs to the edge of what the process
    did. The page had none of them (#927), and said "measured on 14
    recordings" of a set of fifteen with one left out (#466). The functions
    that write `report.md`'s lines decide which are said; those that name the
    window the page says in its own words (`_Notes`, #1546), the rest as the
    file does.
    A line that warns keeps the CLI's ⚠️ before it (`kit.marked`), so that
    each page draws it with the warning icon and "Read from …" with the
    info icon (#1167)."""
    return split_notes(report)[0]


def split_notes(report: dict[str, Any]) -> tuple[list[str], list[str], list[str]]:
    """`window_notes`; those of them that say where an anchor missed or never
    closed, which the red banner says in its place (#1554); and what its More
    adds to the banner on each of those: why the numbers run where they do,
    and what to check (`_anchor_more`)."""
    w = report.get("window") or {}
    told: list[str] = []
    more: list[str] = []

    class Told(_Notes):
        def anchor(self, case: str, key: str, glob: str, **facts: Any) -> str:
            more.append(_anchor_more(case, key, **facts))
            told.append(line := super().anchor(case, key, glob, **facts))
            return line

    try:
        head = _notes_head(report)
        say = _Notes(head)
        lines = (render_mod.left_out_lines(report, say) + render_mod._diverged_lines(w, say)
                 + launch_mod.mixed_lines(w, say) + render_mod._window_warning_lines(w, Told(head)))
    except (KeyError, TypeError, ValueError, ZeroDivisionError):
        return [], [], []

    def bare(line: str) -> str:
        return re.sub(r"^>\s*", "", line).replace("**", "")

    return [bare(line) for line in lines], [bare(line) for line in told], more


def _anchor_more(case: str, key: str, **facts: Any) -> str:
    """What the banner of a missed or unfinished anchor does not say itself:
    where the measurement ran instead, the names the recording holds that
    read like the mark, and what to check, with the whole command."""
    if case == "unfinished":
        return t("report.more.unfinished")
    fallback = t(f"report.more.fallback.{key}")
    if case == "before_start":
        return t("report.more.before_start", fallback=fallback)
    near = [n for n in facts.get("near") or [] if isinstance(n, str)]
    said = t("report.note.anchor.near", n=len(near), names=", ".join(f"`{n}`" for n in near)) if near else ""
    return t("report.more.missed", fallback=fallback, near=said)


def _measured(report: dict[str, Any], ctx: Any) -> str:
    """How many recordings the window was measured on, and their range."""
    w = report.get("window") or {}
    if not w.get("duration_ms"):
        return ""
    n = _runs(report)
    if n == 1:
        return _of("report.measured_one", ctx)
    low, high = w.get("duration_ms_min"), w.get("duration_ms_max")
    if not _is_number(low) or not _is_number(high):
        return _of("report.measured", ctx, n=n)
    a, b = plain.hum_apart(low, high)
    # "from 1.9 to 2.0 s": the unit is said once when both have the same one.
    for unit in (" ms", " s"):
        if a.endswith(unit) and b.endswith(unit):
            a = Figure(a[:-len(unit)])
            break
    return _of("report.measured_range", ctx, n=n, low=a, high=b)



def where_to_start(checks: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """The checks to start from, as the button under the table ticks them:
    the ones that need attention, or with none of those the one or two that
    found the largest thing. One investigation answers one question, and
    every yellow at once is no question.

    Of more than `kit.FOCUS` that need attention, the `kit.FOCUS` that found
    the largest thing: the dialog says more is too much for one question,
    and the page suggested every red, four of them, and then told the reader
    who ticked them to tick fewer (#932)."""
    hot = [c for c in checks if c["hot"]]
    red = [c for c in hot if c["kind"] == "red"]
    return sorted(red or hot, key=lambda c: -_weight(c))[:kit.FOCUS if red else 2]


def _start_words(checks: list[dict[str, Any]]) -> tuple[str, str]:
    """Which checks the page suggests, in words: for the sentence under the
    table, and for the button that ticks them."""
    hot = [c for c in checks if c["hot"]]
    red = [c for c in hot if c["kind"] == "red"]
    if len(red) == 1:
        return t("report.start.red_one"), t("report.start.red_one_go")
    if len(red) > kit.FOCUS:
        return (t("report.start.red_many", focus=kit.FOCUS, n=len(red)), t("report.start.red_many_go", focus=kit.FOCUS))
    if red:
        return t("report.start.red", n=len(red)), t("report.start.red_go")
    if len(hot) == 1:
        return t("report.start.yellow_one"), t("report.start.yellow_one_go")
    return t("report.start.two"), t("report.start.two_go")



# The request's first words: the command that hunts, in an agent that has
# echolot's layer. The blocks after the question are named in `kit`.
REQUEST_LEAD = "/echolot-hunt "
WARN_HEAD, ROWS_HEAD, FOCUS = kit.WARN_HEAD, kit.ROWS_HEAD, kit.FOCUS


def not_found(report: dict[str, Any], who: str = "it") -> tuple[str, bool] | None:
    """What of the scenario's window echolot did not find, as both questions
    say it, from the facts `plain.window_warning` reads: "where it starts in
    1 of 5 recordings", "where it ends". True beside it when every part was
    missed in some recordings only, so that the others measured the
    scenario. None for a window that is the scenario's.

    The screen before Dig deeper said "has no measured window" where the
    start was missed in 1 of 5, and the investigation it opened asked about
    "the 545 ms startup takes", a time the report does not judge (#861)."""
    if not plain.window_warning(report):
        return None
    window = report.get("window") or {}
    said: list[Any] = []
    some = True
    # Said in the page's language, the English as it was (#1713).
    whom = Said("report.miss.it", "it") if who == "it" else who

    def where(part: str, k: int | None = None, n: int | None = None) -> Said:
        if k is None:
            return Said(f"report.miss.{part}", f"where {who} {part}", who=whom)
        return Said(f"report.miss.{part}_some", f"where {who} {part} in {k} of {n} recordings", who=whom, k=k, n=n)
    for key, part in (("start_anchor", "starts"), ("end_anchor", "ends")):
        anchor = window.get(key)
        if not isinstance(anchor, dict):
            continue
        seen = plain._of(anchor.get("missed"))
        if not anchor.get("matches") and anchor.get("before_start"):
            said.append(where("ends"))
            some = False
        elif seen and seen[0] < seen[1]:
            said.append(where(part, seen[0], seen[1]))
        elif seen or not anchor.get("matches"):
            said.append(where(part))
            some = False
        elif anchor.get("unfinished"):
            said.append(where("ends"))
            some = False
    said = list({str(x): x for x in said}.values())
    if not said:
        return Said("report.miss.either", f"where {who} starts or ends", who=whom), False
    if len(said) == 1:
        return said[0], some
    return Said("report.miss.or", f"{said[0]} or {said[1]}", a=said[0], b=said[1]), some


def question(report: dict[str, Any], change: bool = False) -> str:
    """The one question an investigation answers, in words: how long the
    scenario takes, against its limit when one is set, and what to find.
    With `change`, asked from the comparison's page: what got worse since
    the report before it, in the checks it names."""
    report = _read(report)
    w = report.get("window") or {}
    name = f"`{report['scenario']}`" if report.get("scenario") else "The recording"
    # The page says the question in its language (`i18n.said`, with times),
    # the request the agent gets in English, word for word (#1713).
    named = name if report.get("scenario") else Said("report.ask.the_window", name)
    if change:
        return (f"{name} got worse since the report before it, in the checks below, as `echolot compare` found "
                "them. Find what made them worse, and where that is in the code.")
    window = w.get("duration_ms")
    missed = not_found(report, name)
    if missed is not None:
        # No time of the scenario's: the report judges none (#861).
        words, some = missed
        if some:
            return Said("report.ask.missed_some", f"echolot did not find {words}. In those the rows below are about "
                        "everything the app did in the recording, and they are part of the numbers. Find what is "
                        "behind the rows, and where that is in the code.", words=words)
        it = not_found(report)[0]
        return Said("report.ask.missed", f"{name} has no measurement: echolot did not find {it}, so the rows "
                    "below are about everything the app did in the recording. Find what is behind them, and where "
                    "that is in the code.", name=named, words=it)
    if not (_is_number(window) and window > 0):
        return Said("report.ask.no_window", f"{name} has no measurement. Find what is behind the rows below, and "
                    "where that is in the code.", name=named)
    ctx = plain._Ctx(report)
    n = _runs(report)
    took = Time(f"{window:,.0f} ms", window)
    if launch_mod.is_whole(w):
        # No scenario's length, and no limit to hold it against: the
        # recording is as long as somebody let it run (#519).
        rest = ", and no scenario cuts it. Find what is behind the rows below, and where that is in the code."
        if n > 1:
            return Said("report.ask.whole_n", f"The whole trace runs {took} (the median of {n} recordings){rest}",
                        took=took, n=n)
        return Said("report.ask.whole", f"The whole trace runs {took}{rest}", took=took)
    takes = (Said(f"report.ask.takes_n.{ctx.noun}", f"{name} takes {took}, the median of {n} {ctx.plural},",
                  name=named, took=took, n=n) if n > 1 else
             Said("report.ask.takes", f"{name} takes {took}", name=named, took=took))
    budget = (report.get("verdict") or {}).get("budget_ms")
    if _is_number(budget) and budget > 0:
        limit = Time(f"{budget:,.0f} ms", budget)
        if window > budget:
            return Said("report.ask.over", f"{takes} against a time limit of {limit}. Find what makes it slower than "
                        "the limit, and where that is in the code.", takes=takes, limit=limit)
        return Said("report.ask.within", f"{takes} and stays within its time limit of {limit}. Find what is behind "
                    "the rows below, and where that is in the code.", takes=takes, limit=limit)
    return Said("report.ask.no_limit", f"{takes} and has no time limit set. Find what is behind the rows below, and "
                "where that is in the code.", takes=takes)


def warnings(report: dict[str, Any]) -> list[str]:
    """What the report warns of at its top, in its own words: the lines
    `report.md` marks with ⚠️ above the first check. A missed anchor first:
    it says whether the window is the scenario's at all."""
    try:
        written = report_mod.to_markdown(report)
    except (KeyError, TypeError, AttributeError):
        return []
    found = []
    for line in written.splitlines():
        if line.startswith("## "):
            break
        if line.startswith("> ⚠️"):
            found.append(line[len("> ⚠️"):].strip())
    return sorted(found, key=lambda said: 0 if " anchor `" in said else 1)


def _request(report: dict[str, Any], where: str | None, last: bool, change: bool = False,
             compared: str | None = None, since: str | None = None) -> tuple[str, str]:
    """The request's blocks that do not depend on what is ticked: every one
    before the rows, put together (the question, about the change with
    `change`; the report's warnings; and `compared`, what the last
    comparison found worse, `dig.worse`), and the last line, which names the
    report and its traces and says after which change: `since`, where the
    report before it is what it is set against (`dig.since`), else unknown.
    The rows between them are the ticked checks' own. The page's dialog
    holds these two as they are (`kit.ask`), so its copy is this request
    (#1124). Set against the report before it, the question is the change,
    as the investigation's own is (`dig.asking`): the agent answers the
    question the investigation is opened with (#1717)."""
    n = _runs(report)
    traces = "the one" if n == 1 else f"the {n}"
    which = " (the last report)" if last and where else ""
    tail = f"Traces: {traces} behind {where or 'that report'}{which}. After which change: {since or 'unknown'}."
    warned = warnings(_read(report))
    blocks = [REQUEST_LEAD + question(report, change or since is not None),
              *(["\n".join([WARN_HEAD, *(f"- {said}" for said in warned)])] if warned else []),
              *([compared] if compared else [])]
    return "\n\n".join(blocks), tail


def request_text(report: dict[str, Any], picked: Sequence[dict[str, Any]], where: str | None = None,
                 last: bool = True, change: bool = False, compared: str | None = None,
                 since: str | None = None) -> str:
    """The request for the ticked checks, put together as the page's script
    puts it together: the same blocks in the same order. With `change`, its
    question is what got worse since the report before it; `compared` is
    what the last comparison found worse, before the rows (`dig.worse`);
    `since`, after which change, where that is known (`dig.since`)."""
    head, tail = _request(report, where, last, change, compared, since)
    rows = [line for c in picked for line in _request_lines(c).split("\n")]
    return "\n\n".join([head, "\n".join([ROWS_HEAD, *rows]), tail])


def checks(report: dict[str, Any]) -> list[dict[str, Any]]:
    """The checks of a report as the page lists them, for whoever matches
    what was ticked against the report: each with its `key`, `hot`, `kind`,
    `title` and rows."""
    return _checks(_read(report))


def board(report: dict[str, Any]) -> list[dict[str, Any]]:
    """The checks of a report with its plain reading (`plain.with_reading`)
    as the start page's board holds them, in the page's order: each with its
    `key`, `id`, `title`, `level`, `kind` and `hot`, as the table has them; `where`
    its first own row (`lead`) is and its `figure`, as its tile says them, and in how many
    recordings that row was `seen` (`[k, n]`, or None), which the window's
    `noun` counts; whether that place is a word of the page's rather than a
    name from the trace (`word`, `plain.is_word`), read here, since a page
    that says `where` in its language no longer has the `Said` it is read
    off; its first sentence (`said`), the rest (`rest`) and `why`;
    and `start`, whether the report suggests starting there
    (`where_to_start`). Plain values only: the page says them in its words."""
    ctx = plain._Ctx(report)
    checks = _checks(report)
    start = {c["key"] for c in where_to_start(checks)}
    out = []
    for c in checks:
        row = c["lead"][0] if c["lead"] else None
        first, rest = _first(c["said"])
        seen = _seen(row) if row is not None else None
        where = plain.where_said(c["id"], row, ctx) if row is not None else ""
        out.append({"key": c["key"], "id": c["id"], "title": c["title"], "kind": c["kind"], "level": c["level"],
                    "hot": c["hot"], "where": where, "word": plain.is_word(where),
                    "figure": _figure(c) if row is not None else "",
                    "seen": list(seen) if seen else None, "noun": ctx.noun,
                    "said": first, "rest": rest, "why": c["why"], "start": c["key"] in start})
    return out




def _technical(report: dict[str, Any], ctx: Any, several: bool,
               links: dict[str, str] | None = None) -> str:
    """The tile at the end, closed: where the main thread was, every row of
    every detector on one axis, and report.md as it is written. `links` sends
    its links to Perfetto UI to a served page's timeline instead (`md.inline`)."""
    parts = []
    unit = chart_unit(several)
    budget = (report.get("window") or {}).get("main_thread") or {}
    window = budget.get("window_ms") or 0
    if window:
        states = [(_budget_label(key, label), float(budget.get(key) or 0)) for key, label in render_mod.BUDGET_LABELS]
        states = [(label, v) for label, v in states if v / window * 100 >= 1]
        marks = [{"name": label, "mono": False, "value": v, "figure": words.time_figure(v),
                  "notes": [t("report.tech.of_window", share=f"{v / window * 100:.0f}")],
                  "tip": [label, f"{kit.exact(v)} ms", _share_of(v, window)]}
                 for label, v in states]
        # A window that is the launch opens before the app's process exists,
        # and the main thread has no state until it does (launch.py). Without
        # this bar the chart stops short of such a window by a tenth of it,
        # which reads as a hole in the recording. It is no state of the
        # thread, so it is drawn quiet, says what it is, and comes last, in
        # the words of the line under the chart. Only a launch window has
        # the key.
        late = float(budget.get("before_process_ms") or 0)
        if late / window * 100 >= 1:
            said = t("report.tech.before_process")
            marks.append({"name": said, "mono": False, "value": late, "quiet": True,
                          "subs": [t("report.tech.before_process_sub")],
                          "figure": words.time_figure(late),
                          "notes": [t("report.tech.of_window", share=f"{late / window * 100:.0f}")],
                          "tip": [said, f"{kit.exact(late)} ms", _share_of(late, window)]})
        # A main thread asleep since before the recording has no state until
        # its first wake (analyze.py, #1310): the same quiet bar, in the
        # words of the line under the chart, and not a hole either.
        asleep = float(budget.get("asleep_before_ms") or 0)
        if asleep / window * 100 >= 1:
            said = t("report.tech.asleep_before")
            marks.append({"name": said, "mono": False, "value": asleep, "quiet": True,
                          "subs": [t("report.tech.asleep_before_sub")],
                          "figure": words.time_figure(asleep),
                          "notes": [t("report.tech.of_window", share=f"{asleep / window * 100:.0f}")],
                          "tip": [said, f"{kit.exact(asleep)} ms", _share_of(asleep, window)]})
        if marks:
            parts.append('<div class="lv-time">' + kit.chart(marks, kit.nice_top(max(m["value"] for m in marks)), unit=unit,
                                                             title=t("report.tech.where")) + "</div>")
    marks, values = [], []
    for det in report.get("detectors") or []:
        for row in det.get("rows") or []:
            mark, seen = _mark(row, ctx, [str(det.get("id") or "")], several, str(det.get("id") or ""))
            marks.append(mark)
            values += seen
    if marks:
        marks.sort(key=lambda m: -m["value"])
        parts.append('<div class="lv-time">' + kit.chart(marks, kit.nice_top(max(values)), unit=unit,
                                                         title=t("report.tech.every_row"))
                     + kit.chart_key(t("report.key.median") if several else _of("report.key.this", ctx),
                                     _of("report.key.each", ctx) if several else None) + "</div>")
    try:
        written = md.to_html(report_mod.to_markdown(report), links)
    except (KeyError, TypeError, AttributeError) as err:
        # A file that is a report by its `detectors` and holds little else.
        written = f'<p class="sub">{e(t("report.tech.unwritten", why=f"{type(err).__name__}: {err}"))}</p>'
    parts.append(f'<div class="md">{written}</div>')
    return kit.closed_tile("doc", t("report.tech.title"), "".join(parts), t("report.tech.sub"), "technical")


def _share_of(value: float, window: float) -> str:
    """A part of the window in a tooltip: its share of the exact whole."""
    return t("report.tip.share_of", share=Figure(f"{value / window * 100:.1f}"), of=kit.exact(window))


def _no_script(served: bool) -> str:
    """What a page says to a browser with script switched off: everything is
    here, and how to dig deeper without the ticks."""
    return (f'<noscript><div class="tile callout"><p><b>{e(t("report.noscript.lead"))}</b> '
            f'{e(t("report.noscript.served" if served else "report.noscript.file"))}</p></div></noscript>')


def render(report: dict[str, Any], where: str | None = None, last: bool = True, *,
           steps: kit.Steps = (), crumb: str | None = None,
           policy: str | None = None, limit: dict[str, Any] | None = None,
           dig: dict[str, Any] | None = None, timeline: Any = None, worse: dict[str, Any] | None = None,
           compared: str | None = None, since: str | None = None, again: tuple[str, str] = ("", "")) -> str:
    """The page for a report, as one self-contained HTML document.

    `where` is how the request for an agent names the report.json the page
    was written from, and `last` says whether that is the scenario's last
    report or one named by hand. Neither changes anything else.

    `steps` is the path in the top bar, for a page that has others to go to
    (`echolot ui`); a page written to disk has none. `crumb` says which report
    this is when it is not the scenario's last: "investigation 3, report 2".
    `policy` is the content policy of a page that is served (`kit.SERVED`).
    `limit` is the time limit's field, already drawn, with its own styles
    (`limit_page.beside`): only a served page has it, since a page on disk
    cannot change a config. It goes into the time limit's tile.

    `dig` is what a served page adds to start an agent from it
    (`pages/dig_page.report_parts`): `ask`, markup for the request dialog;
    `noscript`, the same as a form for a browser with script off; and its
    own `css` and `js`. A page written to disk has none.

    `timeline` gives the address of `echolot ui`'s page that opens a moment
    of this report with its trace (#132), by the moment's index among
    `timeline.moments(report)`, or None for one it cannot open. A page
    written to disk has none: its links open Perfetto UI on the moment, and
    say that the trace is opened there.

    `worse` marks the checks the scenario's last comparison found worse,
    where it is of this report (`check.compared`): `ids`, those checks;
    `said`, what they are worse than (`check.worse_since`); and `href`, the
    comparison's page. A page written to disk has none.

    `compared` is the block of the request with what that comparison found
    worse (`dig.worse`), which the dialog's copy carries as the request the
    page hands its own agent does (#1124), and `since` after which change
    its last line says, where the report before it is what an investigation
    of it is set against (`dig.since`). A page written to disk has neither.

    `again` is Check again and its line, already drawn and apart
    (`start_page.again_apart`): the head's primary action where no check
    found something to dig into, its line in the launches' tile. A page
    written to disk has neither.
    """
    report = _read(report)
    ctx = plain._Ctx(report)
    several = _runs(report) > 1
    checks = _checks(report)
    hot = sum(1 for c in checks if c["hot"])
    w = report.get("window") or {}
    dig = dig if dig and hot else None
    found = timeline_mod.moments(report)
    links = {timeline_mod.url(m): served for i, m in enumerate(found)
             if timeline and (served := timeline(i))}
    window = timeline_mod.window_of(found)

    def placed(c: dict[str, Any]) -> str:
        return _timeline_html(timeline_mod.of_detector(found, c["id"]), timeline)

    # Reading the recordings again with a changed limit is the limit card's
    # one primary action (`limit_page.beside`): Check again is no second one.
    action, note = again if again and not (limit or {}).get("behind") else ("", "")
    main = ("<main>" + _head(report, ctx, hot, action) + _no_script(bool(dig)) + _warned(report)
            + f'<section class="hero" aria-label="{e(t("report.hero_label"))}">'
            + _launch(report, ctx, _timeline_html([window], timeline, short=True) if window else "", "" if hot else note)
            + _limit_tile(report, limit) + "</section>"
            + _checks_html(checks, report, ctx, several, placed, worse)
            + ((dig.get("noscript") or "") if dig else "")
            + f'<div class="tech-wrap">{_technical(report, ctx, several, links)}</div></main>')
    head, tail = _request(report, where, last, compared=compared, since=since)
    body = (f'<div class="page">{kit.topbar([w.get("process"), report.get("scenario"), crumb], steps)}{main}</div>'
            + (kit.follow()
               + kit.ask(head, tail, start_html=(dig or {}).get("ask") or "", starts=bool((dig or {}).get("starts")))
               + kit.sprites() if hot else ""))
    title = (t("report.doc_title_of", scenario=report["scenario"]) if report.get("scenario") else t("report.doc_title"))
    extra = (limit or {}, dig or {})
    return kit.document(title, body, css=CSS + tuple(c for part in extra for c in part.get("css") or ()),
                        js=JS + tuple(j for part in extra for j in part.get("js") or ()), policy=policy)
