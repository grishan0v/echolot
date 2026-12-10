"""The agent's answer as a page: `answer.html`, in the investigation's folder.

A hunt ends in a text in the agent's own window. This is the same answer for
the person who asked, in the shape the report page taught them to read: a
verdict in a card at the top, then a card per cause with what it costs, where
it is in the code, what to do about it and what that should win back. Its
Details opens it in place: how the cause happens, how sure the agent is, and
the measurements the cause stands on, from the round they were measured in.

A card says what it shows and no more. What explains it (what "No reference"
means, how the causes are ordered, what a check of the app again does, what
a round is) waits under the card's Details, in the page all the same, for a
reader who opens it. What a card shows never needs its Details to be read
right: a figure keeps its unit and what it is of, and an estimate is called
one beside its chip.

Everything said about a cause is the verdict's (`echolot/verdict.py`): the
page adds labels and nothing else. It ranks nothing and gives a cause no
level of attention. A level is worked out by the engine from measurements
(`echolot/plain.py`); a cause has the figures the agent gave. What it
measured (`cost_ms`) and what it estimates (`expected_ms`) are worded apart
and never look the same.

The page is drawn from two things on disk and nothing else: the
investigation's record (`hunt.json`) and the reports it filed. The rows a
cause cites are looked up in those reports when the page is written, by the
rule the check of a verdict uses (`verdict.rows_at`), and nothing is copied
into the record. A report that was deleted since leaves a sentence where its
rows were, and the page is written all the same.

An investigation with no verdict has a page too: one closed with a text shows
the text and its rounds, and an open one shows the rounds so far, which is
its progress.

One file, nothing fetched, and the same files give the same bytes: no clock
is read and no path of this machine is written.
"""

from __future__ import annotations

import re
from datetime import datetime, timezone
from typing import Any, Sequence

from .. import plain
from ..config import DEFAULT_PREFIX
from .. import merge as merge_mod
from .. import render as render_mod
from .. import verdict as verdict_mod
from .. import when as when_mod
from . import i18n, kit, report_page
from .i18n import Html, markup, message, t
from .kit import e
from ..files import runs as _runs
from ..words import Figure
from ..words import as_dict as _dict
from ..words import as_list as _list
from ..words import is_ms as _ms

CSS = ("base.css", "tiles.css", "answer.css")
JS = ("base.js", "answer.js", "rove.js")

# A first sentence longer than this is no headline: the page says its own, and
# the sentence stands under it whole.
HEADLINE = 120
# How much of a row's evidence a cause's Details shows under its name.
PANEL_DETAIL = 160
# How many of the rows a round is cited for are named in its line.
ROUND_NAMES = 6

_FIRST_SENTENCE = re.compile(r"(.+?[.!?])\s+(.+)", re.S)
# How sure the agent is, in the words the start page's Causes card says it in (#1632): the reader who
# follows a cause's "›" from the card finds the same word here.
_CONFIDENCE = {"high": "dash.causes.sure.high", "medium": "dash.causes.sure.medium", "low": "dash.causes.sure.low"}


def _count(n: int, what: str) -> str:
    """`3 rounds`, `1 row`: a number of things, in the page's language."""
    return t(f"answer.count.{what}", n=n)


def _kind(base: str, kind: str, **params: Any) -> str:
    """A message that names what a round recorded, a launch or a run, in
    the words the language has for it; a run's where the catalog has no other."""
    try:
        message(f"{base}.{kind}")
    except KeyError:
        kind = "run"
    return t(f"{base}.{kind}", **params)


# ---------------------------------------------------------------------------
# reading what is stored: a record can be edited by hand, so a field of the
# wrong kind is left out and the page is written without it


def _str(value: Any) -> str:
    return value.strip() if isinstance(value, str) else ""


def _span(value: Any) -> tuple[float, float] | None:
    """A figure in milliseconds as the verdict holds one: a number, or `[low, high]`."""
    if _ms(value):
        return float(value), float(value)
    if isinstance(value, list) and len(value) == 2 and all(_ms(v) for v in value) and value[0] <= value[1]:
        return float(value[0]), float(value[1])
    return None


def _hum(span: tuple[float, float]) -> str:
    """A figure of the agent's, kept as exact as it was given: "223 ms",
    "1.15 s", "120 to 160 ms". Seconds from one second up, and one unit for
    both ends of a range. (`plain.hum` rounds to a tenth of a second, which
    is right for a sentence about a launch and would turn 120 to 160 ms into
    "0.1 to 0.2 s".) In the page's language, its unit and its decimal sign
    from the catalogs: «от 62 до 66 мс», «1,15 с»."""
    low, high = span
    if high >= 1000:
        said = [f"{v / 1000:.2f}".rstrip("0").rstrip(".") for v in (low, high)]
        unit = "s"
    else:
        said = [f"{v:.0f}" if v >= 10 or v == int(v) else f"{v:.1f}" for v in (low, high)]
        unit = "ms"
    if said[0] == said[1]:
        return str(i18n.figure(f"{said[0]} {unit}"))
    # The range's end carries its unit, which `i18n.figure` says in the page's language.
    return t("answer.range", low=Figure(said[0]), high=f"{said[1]} {unit}")


def _expected(span: tuple[float, float] | None) -> str:
    """What a change should win back is the agent's estimate, and reads as one."""
    if span is None:
        return ""
    return _hum(span) if span[0] != span[1] else t("answer.about", figure=_hum(span))


def _said(text: str) -> str:
    """The agent's words as markup: a name in backticks is code, a line stays a line."""
    return "<br>".join(kit.prose(line) for line in text.splitlines() if line.strip())


def _at(stamp: Any) -> datetime | None:
    try:
        when = datetime.fromisoformat(str(stamp).replace("Z", "+00:00"))
    except ValueError:
        return None
    return when if when.tzinfo else when.replace(tzinfo=timezone.utc)


def _stamp(stamp: Any, local: bool = False) -> str:
    """A moment as the record holds it. On a page `echolot ui` serves, in the
    local time of this machine with its zone, as the start page and `hunt
    --show` say the same moment (#734). In a file, in the one zone that needs
    no clock of this machine: the same file reads the same wherever the page
    is written."""
    at = _at(stamp)
    if at is None:
        return _str(stamp)
    return when_mod.local(at.isoformat(), seconds=False) if local else \
        at.astimezone(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")


def _between(start: Any, end: Any) -> float | None:
    a, b = _at(start), _at(end)
    if a is None or b is None or b < a:
        return None
    return (b - a).total_seconds()


def _ctx(report: dict[str, Any]) -> Any:
    """What a sentence needs to know of a report (`plain._Ctx`): how long its
    window is, and whether it is a launch. Read from a file, so a window that
    is not one reads as none."""
    window = _dict(report.get("window"))
    return plain._Ctx({"window": {**window, "duration_ms": window["duration_ms"] if _ms(window.get("duration_ms")) else 0}})


def rounds_of(hunt: dict[str, Any] | None, reports: verdict_mod.Reports) -> list[tuple[int, dict[str, Any] | None]]:
    """The reports an investigation filed, the oldest first, but for its
    reference (`reference_of`). One round is one report: the app recorded,
    and the recordings analysed."""
    ref = reference_of(hunt, reports)
    return [(n, reports[n]) for n in sorted(reports) if ref is None or n != ref[0]]


def reference_of(hunt: dict[str, Any] | None, reports: verdict_mod.Reports) -> tuple[int, dict[str, Any] | None] | None:
    """The report the page filed as what the investigation is set against,
    the report before a regression, by its number and as it reads: no round
    of the investigation's, since nobody recorded it in it, and the state
    before the change it asks about (#1718). None where it filed none."""
    n = (hunt or {}).get("reference")
    return (n, reports[n]) if isinstance(n, int) and not isinstance(n, bool) and n in reports else None


def before_said(found: tuple[int, dict[str, Any] | None], local: bool = True) -> str:
    """The reference in a line, as markup: "Before: report <n> of <when>,
    <its time>", as much of that as its report says. Its number is the one it
    is filed under, as a round's is, so the round after it reads as the next
    (#1743). Its day is said as the answer's line on it says it (`_day`), so
    both date the same report the same way (#1736)."""
    n, report = found[0], found[1] or {}
    at, today = _day(report.get("generated_at"), local) if report.get("generated_at") else ("", False)
    took = round_ms(report) if report else None
    if at and took is not None:
        said = t("answer.before.today_took" if today else "answer.before.at_took", n=n, at=_SLOT,
                 took=plain.hum(took))
    elif at:
        said = t("answer.before.today" if today else "answer.before.at", n=n, at=_SLOT)
    else:
        said = t("answer.before.plain", n=n)
    return e(said).replace(_SLOT, at)


def _none_recorded(hunt: dict[str, Any], rounds: int) -> bool:
    """Whether the investigation has rounds and recorded none of them itself:
    no `collect --hunt` ran in it, so what its rounds read was recorded
    before it opened or outside it. An agent started by Dig deeper that
    answers from the recordings behind the report it was handed files them
    as round 1 and records nothing, and the page said "1 round" as if it had
    (#823). A record that does not count its recordings says nothing."""
    collects = hunt.get("collects")
    return bool(rounds) and isinstance(collects, int) and not isinstance(collects, bool) and collects == 0


def _causes(verdict: dict[str, Any]) -> list[dict[str, Any]]:
    out = []
    for c in _list(verdict.get("causes")):
        if not isinstance(c, dict):
            continue
        confidence = c.get("confidence") if isinstance(c.get("confidence"), str) else ""
        out.append({
            "key": f"cause-{len(out) + 1}",
            "title": _str(c.get("title")) or t("answer.no_title"),
            "where": [str(p).strip() for p in _list(c.get("where")) if _str(p)],
            "mechanism": _str(c.get("mechanism")),
            "fix": _str(c.get("fix")),
            "cost": _span(c.get("cost_ms")),
            "cost_of": _str(c.get("cost_of")),
            "expected": _span(c.get("expected_ms")),
            "confidence": t(_CONFIDENCE[confidence]) if confidence in _CONFIDENCE else confidence.strip(),
            # The reason follows the confidence word's full stop: a sentence of its own.
            "why": _sentence(_str(c.get("confidence_why"))),
            "evidence": _list(c.get("evidence")),
        })
    return out


def _suggestions(verdict: dict[str, Any]) -> list[dict[str, Any]]:
    """Changes that belong to no one cause. Each is a row after the causes."""
    found = [s for s in _list(verdict.get("suggestions")) if isinstance(s, dict) and _str(s.get("fix"))]
    return [{"key": f"more-{i}", "fix": _str(s["fix"]), "expected": _span(s.get("expected_ms")),
             "title": t("answer.free.title_of", i=i, n=len(found)) if len(found) > 1 else t("answer.free.title")}
            for i, s in enumerate(found, 1)]


# ---------------------------------------------------------------------------
# the evidence: the rows a cause cites, from the round they were measured in


class _Cited:
    """What the verdict cites, looked up once: how many rows it points at, how
    many of them the reports on disk still hold, and which round each is from."""

    def __init__(self, reports: verdict_mod.Reports) -> None:
        self.reports = reports
        self.asked = 0
        self.held = 0
        self.by_round: dict[int, list[str]] = {}

    def rows(self, entry: Any) -> tuple[list[tuple[str | None, dict[str, Any]]], str | None]:
        found, why = verdict_mod.rows_at(self.reports, entry)
        self.asked += 1
        if found:
            self.held += 1
            names = self.by_round.setdefault(entry["report"], [])
            if entry["location"] not in names:
                names.append(entry["location"])
        return found, why


def _source(report: dict[str, Any], det_id: str | None, location: str) -> str:
    """Where a cited row stands in its report, in words."""
    if det_id is None:
        prefix = _dict(report.get("markers")).get("prefix")
        temporary = isinstance(prefix, str) and prefix and location.startswith(prefix)
        return t("answer.source.temporary") if temporary else t("answer.source.own")
    for det in _list(report.get("detectors")):
        if isinstance(det, dict) and det.get("id") == det_id:
            title = _dict(det.get("plain")).get("title") or plain.fixed_texts(det_id, str(det.get("title") or ""))[0]
            return t("answer.source.check", title=i18n.detector(det_id, "title", str(title)))
    return det_id


def _evidence(c: dict[str, Any], cited: _Cited, rove: bool = False) -> str:
    """The rows a cause cites, as bars on one axis, and a sentence for each
    one that can no longer be shown. With `rove` the bars are one Tab stop,
    moved along with the arrow keys (`rove.js`)."""
    marks, values, gone, several, nouns = [], [], [], [], []
    for entry in c["evidence"]:
        rows, why = cited.rows(entry)
        if not rows:
            gone.append((entry, why))
            continue
        n = entry["report"]
        report = cited.reports[n] or {}
        ctx = _ctx(report)
        many = _runs(report) > 1
        for det_id, row in rows:
            subs = [t("answer.round_source", n=n, source=_source(report, det_id, entry["location"])),
                    render_mod.clip_evidence(row.get("detail"), PANEL_DETAIL)]
            # A marker is drawn by the time between its two ends, which is the
            # number an agent reads off it; a detector's row by the column
            # the report judges it by.
            own = row.get("self_ms") if det_id is None and _ms(row.get("total_ms")) else None
            if own is not None:
                row = {k: v for k, v in row.items() if k != "self_ms"}
            try:
                mark, seen = report_page.chart_row(row, ctx, subs, many)
            except (TypeError, ValueError, AttributeError, KeyError):
                gone.append((entry, t("answer.gone_unread")))
                continue
            if _ms(own):
                mark["tip"].append(t("answer.tip.own", value=kit.exact(own)))
            marks.append(mark)
            values += seen
            several.append(many)
            nouns.append(ctx.noun)
    out = []
    if marks:
        ctx = plain._Ctx({"window": {}})
        ctx.noun = nouns[0] if len(set(nouns)) == 1 else "recording"
        out.append(kit.chart(marks, kit.nice_top(max(values)), unit=report_page.chart_unit(all(several)),
                             title=t("answer.behind"), rove=rove))
        out.append(kit.chart_key(t("report.key.median") if any(several) else report_page.noun_said("report.key.this", ctx),
                                 report_page.noun_said("report.key.each", ctx) if any(several) else None))
    elif not gone:
        out.append(f'<p class="small sub">{e(t("answer.cites_none"))}</p>')
    for entry, why in gone:
        # echolot's own reason, in the page's language (#1639), its names as code.
        why = Html(kit.prose(i18n.said(why)))
        if isinstance(entry, dict) and _str(entry.get("location")):
            what = markup("answer.gone_at", n=entry.get("report"), location=entry["location"], why=why)
        else:
            what = markup("answer.gone", why=why)
        out.append(f'<p class="small sub gone">{what}</p>')
    return "".join(out)


# ---------------------------------------------------------------------------
# a cause: a tile, and what its Details opens


def _measured(c: dict[str, Any]) -> str:
    """What the cause costs, as the agent measured it: the figure large, and
    what it measures beside it. Nothing when the verdict gives none."""
    if c["cost"] is None:
        return ""
    return kit.figure(_hum(c["cost"]), e(t("answer.measured")) + (f": {kit.prose(c['cost_of'])}" if c["cost_of"] else ""))


def _places(c: dict[str, Any]) -> str:
    return "".join(f'<span class="at-l">{kit.place(p)}</span>' for p in c["where"])


def _do_block(where: str, fix: str, expected: str) -> str:
    """Where it is, what to do, and what that should win back: the estimate
    in a chip of its own, called one beside it, so that it never looks like a
    figure measured."""
    rows = []
    if where:
        rows.append((t("answer.do.where"), where))
    if fix:
        rows.append((t("answer.do.what"), fix))
    if expected:
        rows.append((t("answer.do.back"),
                     f'<span class="st plain est">{e(expected)}</span><span class="small sub">{e(t("answer.do.estimate_k"))}</span>'))
    return kit.pairs(rows, "do") if rows else ""


def _capital(text: str) -> str:
    """Text to start a sentence with: its first letter a capital."""
    return text[:1].upper() + text[1:]


def _sentence(text: str) -> str:
    """The agent's words as a sentence of their own: from a capital, to a
    full stop where they end with none. Nothing stays nothing."""
    text = _capital(text.rstrip())
    return text + "." if text and not text.endswith((".", "!", "?", "…")) else text


def _sure(c: dict[str, Any]) -> str:
    """How sure the agent is of a cause, to start a sentence with: "Likely"."""
    return _capital(c["confidence"])


def _cause_tile(c: dict[str, Any], cited: _Cited) -> str:
    """A cause as a card: its title and what it costs as measured; where it
    is, what to do and what that wins back, an estimate called one; under
    Details how it happens, how sure the agent is, and the measurements the
    cause stands on."""
    key = c["key"]
    said = f'<p class="c-said">{_said(c["mechanism"])}</p>' if c["mechanism"] else ""
    if c["confidence"]:
        said += (f'<div><h4 class="more-k">{e(t("answer.how_sure"))}</h4><p><b>{e(_sure(c))}.</b>'
                 + (f" {_said(c['why'])}" if c["why"] else "") + "</p></div>")
    expected = _expected(c["expected"])
    do = _do_block(_places(c), _said(c["fix"]), expected)
    return (f'<article class="tile cause" id="{e(key)}" aria-labelledby="t-{e(key)}">'
            f'<div class="cause-h"><h3 class="t-title" id="t-{e(key)}">{e(c["title"])}</h3>{_measured(c)}</div>{do}'
            + kit.more(f'<div class="more-txt">{said}</div>'
                       f'<div class="more-m">{_evidence(c, cited, rove=True)}</div>')
            + "</article>")


def _more_tile(s: dict[str, Any]) -> str:
    """A change tied to no one cause, as a card: what to do and what it wins
    back, an estimate called one; under Details that it belongs to no one
    cause, and that it cites no measurement of its own."""
    key = s["key"]
    expected = _expected(s["expected"])
    said = (f'<p class="c-said">{e(t("answer.free.said"))}</p>'
            f'<p class="small sub">{e(t("answer.free.no_measure"))}</p>')
    return (f'<article class="tile cause free" id="{e(key)}" aria-labelledby="t-{e(key)}">'
            f'<div class="cause-h"><h3 class="t-title" id="t-{e(key)}">{e(s["title"])}</h3></div>'
            f'{_do_block("", _said(s["fix"]), expected)}'
            + kit.more(f'<div class="more-txt">{said}</div>') + "</article>")


def _found(tiles: str) -> str:
    """What it found, and what to do: the group's name as a meta line over
    its cards."""
    return ('<section class="found" id="causes" aria-labelledby="causes-h">'
            f'<h2 class="grp-k" id="causes-h">{e(t("answer.found.title"))}</h2>'
            f'<div class="causes">{tiles}</div></section>')


def _found_said(causes: list[dict[str, Any]], more: list[dict[str, Any]]) -> str:
    """How many causes there are, in what order, and what a figure in large
    type is beside an estimate: for the Details of the card under the head."""
    said = (t("answer.found.one") if len(causes) == 1 else t("answer.found.many", n=len(causes))) if causes else ""
    if more:
        said += " " + (t("answer.found.free_one") if len(more) == 1 else t("answer.found.free_many", n=len(more)))
    said += " " + t("answer.found.legend", back=t("answer.do.back"))
    return f'<p class="small sub measure found-said">{e(said.strip())}</p>'


# ---------------------------------------------------------------------------
# the blocks of the page, top to bottom


def _how_long(hunt: dict[str, Any], rounds: int, is_open: bool) -> str:
    """Beside the state: how many rounds, and how long it was open. Rounds of
    recordings made outside it are no work of its own, and are not counted
    as that (#823)."""
    if not rounds:
        said = t("answer.rounds.none")
    elif _none_recorded(hunt, rounds):
        said = t("answer.rounds.no_new_yet" if is_open else "answer.rounds.no_new")
    else:
        said = t("answer.rounds.so_far", n=rounds) if is_open else _count(rounds, "round")
    took = _between(hunt.get("opened_at"), hunt.get("closed_at")) if not is_open else None
    return said + (f" · {kit.lasted(took)}" if took else "")


def _headline(text: str, own: str) -> tuple[str, str]:
    """The first sentence as the headline and the rest under it; `own` is the
    page's headline for a text that opens with no sentence short enough."""
    first = text.splitlines()[0].strip() if text else ""
    m = _FIRST_SENTENCE.fullmatch(first)
    head = m.group(1) if m else first
    if not head or len(head) > HEADLINE:
        return own, text
    rest = text[text.index(head) + len(head):].strip()
    return head.rstrip("."), rest


def _head(state: str, beside: str, headline: str, action_html: str | None = None) -> str:
    """The page's head, as the start page's: the answer as the h1; under it
    the investigation's state, its rounds and how long it took; and the one
    primary action, Check again, in the place a served page puts it
    (`check-again-action`). An investigation that is open, or was left,
    has no answer to check, and no such place (`action_html` None)."""
    action = f'<div class="rowf" id="check-again-action">{action_html}</div>' if action_html is not None else ""
    return kit.page_head(kit.heading(headline), [state, beside], action, title_id="ans-h")


def _first(lead: str, more: str = "", told: str = "") -> str:
    """The card under the head: the rest of the answer, what it was set
    against and the piece it found, drawn; `told`, what explains them,
    under its Details. None where there is nothing of that to show."""
    if not (lead or more):
        return ""
    return ('<article class="tile ans-h" aria-labelledby="ans-h">'
            + (f'<p class="lead">{lead}</p>' if lead else "") + more
            + (kit.fold(t("kit.details"), told, "foot") if told else "") + "</article>")


def _inside(verdict: dict[str, Any], cited: _Cited) -> tuple[str | None, float, float, int, dict[str, Any]] | None:
    """The piece that was found, when the verdict names one (`inside`) and
    the report still holds it as a part of the window: its name, its time,
    the window's, the round and its report."""
    inside = verdict.get("inside")
    if not isinstance(inside, dict):
        return None
    rows, _ = cited.rows(inside)
    if not rows:
        return None
    n, location = inside["report"], inside["location"]
    report = cited.reports[n] or {}
    row = rows[0][1]
    value = row.get("total_ms") if _ms(row.get("total_ms")) else row.get(merge_mod.metric_of(row))
    window = _dict(report.get("window")).get("duration_ms")
    # A piece of the window is less than the window. Time summed over several
    # threads can pass it, and is no part of it to draw.
    if not _ms(value) or not _ms(window) or not 0 < value < window:
        return None
    return _named(location, report), value, window, n, report


def _named(location: str, report: dict[str, Any]) -> str | None:
    """What the head and the bar call the piece: its name in the report.
    None where that is one of the agent's temporary markers, by the prefix
    the report's markers carry or the default one (#1721). The agent put the
    marker into the code for a round and took it out before it closed, so
    it is nowhere in the app the reader wrote. No cause takes its place: a
    cause's own time is not the marker's. The summary heads the page, and
    the bar says what the agent marked."""
    prefix = _dict(report.get("markers")).get("prefix")
    return None if location.startswith(prefix if isinstance(prefix, str) and prefix else DEFAULT_PREFIX) else location


def _cause_headline(found: tuple[str, float, float, int, dict[str, Any]]) -> str:
    """The head's h1 where the answer names its piece: what it is, and its
    time of the window's, short enough for a line."""
    location, value, window, _, _ = found
    return t("answer.head.cause", what=location, took=plain.hum(value), of=plain.hum(window))


def _piece(found: tuple[str | None, float, float, int, dict[str, Any]] | None) -> str:
    """The piece that was found against the rest of the window, drawn
    (`_inside`); one of the agent's markers is what the agent marked."""
    if found is None:
        return ""
    location, value, window, n, report = found
    ctx = _ctx(report)
    runs = _runs(report)
    rest = window - value
    share = value / window * 100
    measured = report_page.noun_said("answer.piece.median", ctx, n=runs) if runs > 1 else report_page.noun_said("report.one", ctx)
    parts = [
        {"value": value, "figure": plain.hum(value),
         "name_html": f"<code>{e(location)}</code>" if location else e(t("answer.piece.marked")),
         "tip": [location or t("answer.piece.marked"), f"{kit.exact(value)} ms", report_page.noun_said("answer.piece.share", ctx, share=Figure(f"{share:.1f}")),
                 t("answer.piece.round", measured=measured, n=n)]},
        {"value": rest, "figure": plain.hum(rest), "name_html": e(report_page.noun_said("answer.piece.rest", ctx)),
         "tip": [report_page.noun_said("answer.piece.else", ctx), f"{kit.exact(rest)} ms",
                 t("report.tip.share_of", share=Figure(f"{100 - share:.1f}"), of=kit.exact(window))]},
    ]
    return f'<div class="piece">{kit.split(parts, t("answer.piece.note", n=n, measured=measured))}</div>'


# Where a piece of markup goes in a message of the catalogs, which is escaped.
_SLOT = "\x00when\x00"
# The months as a date names them, by number (`_day`).
_MONTHS = ("answer.month.1", "answer.month.2", "answer.month.3", "answer.month.4", "answer.month.5", "answer.month.6",
           "answer.month.7", "answer.month.8", "answer.month.9", "answer.month.10", "answer.month.11",
           "answer.month.12")


def _day(stamp: Any, local: bool, now: datetime | None = None) -> tuple[str, bool]:
    """A moment as people say it, as a `<time>` with the moment itself on
    hover: "today, 08:31" or "9 December, 08:31", the year only where it is
    not this one (#1736). On a page `echolot ui` serves, in this machine's
    local time and with no zone; in a file, in UTC and named so, and never
    "today", which the file would go on saying. With it, whether the day
    is today, which a sentence may say otherwise than a date."""
    at = _at(stamp)
    if at is None:
        return "", False
    when = at.astimezone() if local else at.astimezone(timezone.utc)
    now = (now or datetime.now(timezone.utc))
    now = now.astimezone() if local else now.astimezone(timezone.utc)
    clock = when.strftime("%H:%M") + ("" if local else " UTC")
    if local and when.date() == now.date():
        words = t("answer.when.today", time=clock)
    else:
        month = t(_MONTHS[when.month - 1])
        words = (t("answer.when.day", day=when.day, month=month, time=clock) if when.year == now.year
                 else t("answer.when.day_year", day=when.day, month=month, year=when.year, time=clock))
    iso = at.isoformat()
    today = local and when.date() == now.date()
    return f'<time datetime="{e(iso)}" title="{e(iso)}">{e(words)}</time>', today


def _against(verdict: dict[str, Any], kind: str | None, causes: bool = True,
             reports: dict[int, Any] | None = None, local: bool = False) -> tuple[str, str]:
    """What the build measured was set against, under the headline, and what
    that means at length, for the card's Details.

    With a reference the causes are what changed since it. With none they are
    where the build spends its time, which a hunt with nothing to compare
    finds whether or not anything changed, and the page says so whatever the
    summary's words: in a short line beside "No reference", so that the
    headline is never read as what changed, and at length under Details. A
    verdict with no cause has no causes to say that of: "No reference" stands
    alone. A verdict recorded before echolot asked says neither."""
    entry = verdict.get("against")
    if kind == "regression" and isinstance(entry, dict):
        what = _str(entry.get("what"))
        # echolot's own words for the reference, which the agent copies from
        # its brief, in the page's language; the agent's own, as it wrote them
        # (#1722).
        ours = verdict_mod.reference_said(what) if what else None
        n = entry.get("report")
        if ours is not None:
            # The report before it, named so, and when it was written, as
            # the report itself says, or as the brief did (#1736).
            report = (reports or {}).get(n) if isinstance(n, int) else None
            day, today = _day(_dict(report).get("generated_at"), local)
            written = ours.args.get("written")
            when = day or (e(str(written)) if written else "")
            said = t("answer.against.from_today" if today else "answer.against.from", when=_SLOT)
            return (f'<p class="measure"><b>{e(t("answer.against.before_title", n=n))}</b>'
                    + (f", {e(said).replace(_SLOT, when)}" if when else "")
                    + f'{e(t("answer.against.since"))}</p>'), ""
        said = _said(what) if what else ""
        return (f'<p class="measure"><b>{e(t("answer.against.title", n=n))}</b>'
                + (f", {said}" if said else "") + f'{e(t("answer.against.since"))}</p>'), ""
    if kind == "hotspots":
        short = f' {e(t("answer.against.none_short"))}' if causes else ""
        return (f'<p class="measure"><b>{e(t("answer.against.none_title"))}</b>{short}</p>',
                f'<p class="small sub measure">{e(t("answer.against.none"))}</p>')
    return "", ""


def _nothing(verdict: dict[str, Any]) -> str:
    """A verdict with no cause: said plainly, with what was looked at shown
    at once, because that is what this answer holds; why that is a result,
    under Details."""
    return (f'<section class="tile"><h2 class="t-title">{e(t("answer.nothing.title"))}</h2>' + _lists(verdict)
            + kit.fold(t("kit.details"), f'<p class="small sub measure">{e(t("answer.nothing.text"))}</p>', "foot")
            + "</section>")


def _lists(verdict: dict[str, Any]) -> str:
    out = []
    for key, name in (("ruled_out", t("answer.lists.ruled_out")), ("also_measured", t("answer.lists.also"))):
        items = [_str(s) for s in _list(verdict.get(key)) if _str(s)]
        if items:
            out.append(f'<div class="stack gap-2"><h3 class="more-k">{e(name)}</h3><ul class="said">'
                       + "".join(f"<li>{_said(s)}</li>" for s in items) + "</ul></div>")
    left = [verdict_mod.unresolved_text(u) for u in _list(verdict.get("unresolved_alternatives"))
            if isinstance(u, dict) and _str(u.get("what"))]
    if left:
        out.append(f'<div class="stack gap-2"><h3 class="more-k">{e(t("answer.lists.unresolved"))}</h3><ul class="said">'
                   + "".join(f"<li>{_said(s)}</li>" for s in left) + "</ul></div>")
    return "".join(out)


def _again(again: str | None, note: str = "") -> str:
    """What to do once the code is changed, as a card: the question as its
    title, the command to copy and, under Details, what it does. A file on
    disk cannot record the app, so it gives the command; the button of a page
    that is served, which can, is the head's (`_head`), and `note`, the line
    that says how long it takes or why it cannot, is this card's. With no
    command to give, what to do is said on the card's face."""
    head = f'<h2 class="t-title">{e(t("answer.again.lead"))}</h2>'
    if not again:
        return f'<div class="tile again" id="check-again">{head}<p class="measure">{e(t("answer.again.file"))}</p>{note}</div>'
    command = (f'<div class="cmd"><pre class="cmd-t" id="again-cmd" tabindex="0">{e(again)}</pre>'
               '<button type="button" class="btn line needs-js" id="again-copy" data-copy="again-cmd" '
               f'data-said="again-said">{e(t("kit.copy"))}</button><span class="vh" id="again-said" role="status"></span>'
               '</div>')
    return (f'<div class="tile again" id="check-again">{head}{command}{note}'
            + kit.fold(t("kit.details"), f'<p class="small sub measure">{e(t("answer.again.command"))}</p>', "foot")
            + "</div>")


# ---------------------------------------------------------------------------
# the tiles that are one fold, closed


def _trust(causes: list[dict[str, Any]], check: dict[str, Any], cited: _Cited,
           kind: str | None = None) -> str:
    """How sure the agent is of each cause, in its own words, and what echolot
    looked at itself: the rows the answer cites, and the markers in the code.
    With no reference the agent's word is about what a place costs, and that
    it is what changed was not measured: two answers, the second echolot's."""
    out = []
    if any(c["confidence"] for c in causes):
        items = []
        for c in causes:
            said = (f"<b>{e(_sure(c))}.</b>" + (f" {_said(c['why'])}" if c["why"] else "")) \
                if c["confidence"] else e(t("answer.trust.unsaid"))
            if kind == "hotspots":
                said = (f'{e(t("answer.trust.costs"))} {said} {e(t("answer.trust.changed"))} '
                        f'<b>{e(t("answer.trust.not_measured"))}</b>{e(t("answer.trust.nothing_against"))}')
            items.append(f"<li><b>{e(c['title'])}</b><p>{said}</p></li>")
        out.append(f'<ul class="sure">{"".join(items)}</ul>')
    elif causes:
        out.append(f'<p class="small sub">{e(t("answer.trust.unsaid_all"))}</p>')
    seen = []
    if cited.asked:
        if cited.held == cited.asked:
            seen.append(("green", t("answer.trust.there_title"), t("answer.trust.there", n=cited.asked)))
        else:
            lost = cited.asked - cited.held
            seen.append(("yellow", t("answer.trust.lost_title"),
                         t("answer.trust.points", rows=_count(cited.asked, "row")) + " "
                         + t("answer.trust.lost", n=lost) + " " + t("answer.trust.lost_then")))
    left = _markers_left(check)
    if left:
        seen.append(left)
    if seen:
        out.append((f'<p class="small sub">{e(t("answer.trust.looked_k"))}</p>' if causes else "") + kit.quiet_list(seen))
    # With no cause there is nothing for an agent to be sure of: the fold is
    # then what echolot looked at, and is named so.
    name = t("answer.trust.title") if causes else t("answer.trust.looked")
    return kit.closed_tile("agent", name, "".join(out)) if out else ""


_CLAIM = {"removed": "answer.claim.removed", "none_added": "answer.claim.none_added", "left": "answer.claim.left"}


def _markers_left(check: dict[str, Any]) -> tuple[str, str, str] | None:
    """The markers echolot counted in the sources when the investigation
    closed, beside what the agent said of them. A tagged line `mark --remove`
    leaves is counted with its place, and goes by hand (#703)."""
    cleanup = _dict(check.get("cleanup"))
    found = _dict(cleanup.get("found"))
    if not found:
        return None
    claim = t(_CLAIM[cleanup.get("claimed")]) if cleanup.get("claimed") in _CLAIM else None
    markers = found.get("markers") if isinstance(found.get("markers"), int) else 0
    lines = found.get("lines") if isinstance(found.get("lines"), int) else 0
    kept = _list(found.get("kept"))
    files = _count(len(_list(found.get("files"))), "file")
    if markers:
        seen = t("answer.mk.found_markers", markers=_count(markers, "marker"), prefix=found.get("prefix") or "",
                 files=files)
    elif lines:
        seen = t("answer.mk.found_lines", lines=_count(lines, "line"), files=files)
    elif kept:
        seen = t("answer.mk.found_kept", n=len(kept))
    else:
        if cleanup.get("claimed") == "left":
            return "yellow", t("answer.mk.disagree_title"), t("answer.mk.disagree", claim=claim)
        return "green", t("answer.mk.clean_title"), \
            t("answer.mk.clean_claim", claim=claim) if claim else t("answer.mk.clean")
    removable = found.get("removable")
    how = (" " + t("answer.mk.removable", n=removable)
           if markers and isinstance(removable, int) and removable > 0 else "")
    where = verdict_mod.places(kept)
    if kept and (markers or lines):
        how += " " + t("answer.mk.kept_more", n=len(kept), where=where)
    elif kept:
        how += " " + t("answer.mk.kept_only", n=len(kept), where=where)
    return "yellow", t("answer.mk.left_title"), \
        (t("answer.mk.claim_and", claim=claim, seen=seen) if claim else seen[0].upper() + seen[1:] + ".") + how


def round_facts(report: dict[str, Any]) -> list[str]:
    """What one round's report measured, first of what a round says: how
    long the window took, and how much was recorded. The answer's rounds and
    the start page's Investigation card say it alike (#1462)."""
    ctx = _ctx(report)
    facts = []
    # A window whose anchor missed, in some recordings or in all, or that
    # never closed, is not the scenario's: the report page gives it no time
    # (#557), and nor does its round here. What was recorded is counted with
    # the scenario's own word, as for a round with no miss.
    kind = ctx.kind
    if plain.window_warning({"window": _dict(report.get("window"))}):
        facts.append(_kind("answer.fact.no_measured", kind))
    elif ctx.window_ms:
        facts.append(_kind("answer.fact.takes", kind, took=plain.hum(ctx.window_ms)))
    facts.append(_kind("answer.fact.recorded", kind, n=_runs(report)))
    return facts


def round_ms(report: dict[str, Any]) -> float | None:
    """How long one round's window took, in ms: None where its report gives
    it no time (`round_facts`)."""
    if plain.window_warning({"window": _dict(report.get("window"))}):
        return None
    return _ctx(report).window_ms or None


def runs_of(report: dict[str, Any]) -> int:
    """How many recordings a round's report read."""
    return _runs(report)


def causes(verdict: Any) -> list[dict[str, Any]]:
    """The causes of an answer as its page reads them: each one's `key` (its
    tile's id there), title, places, fix, measured cost and estimate, as
    spans in ms, and how sure the agent is, in the words of both pages. The
    start page's Causes card says them alike (#1462)."""
    return _causes(verdict) if isinstance(verdict, dict) else []


def causes_of(verdict: Any) -> int:
    """How many causes an answer's verdict names."""
    return len(_causes(verdict)) if isinstance(verdict, dict) else 0


def _round(n: int, report: dict[str, Any] | None, opened: Any, cited: _Cited | None) -> str:
    """What the report of one round showed: the window, how many checks found
    something, how much of the main thread's time its rows name, how many of
    the agent's markers were in the app."""
    if report is None:
        return (f'<li><span class="when"></span><div><b>{e(t("answer.round", n=n))}</b>'
                f'<p class="small sub">{e(t("answer.round_unread"))}</p></div></li>')
    since = _between(opened, report.get("generated_at"))
    when = t("answer.after", took=kit.lasted(since)) if since is not None else ""
    facts = round_facts(report)
    summary = _dict(report.get("summary"))
    ran, fired = summary.get("detectors_run"), summary.get("detectors_fired")
    if isinstance(ran, int) and isinstance(fired, int) and ran:
        facts.append(t("answer.fact.fired", fired=fired, n=ran))
    markers = _dict(report.get("markers"))
    prefix = markers.get("prefix")
    if isinstance(prefix, str) and prefix:
        names = markers.get("in_trace")
        if not isinstance(names, list):
            names = [r.get("location") for r in _list(markers.get("rows"))
                     if isinstance(r, dict) and str(r.get("location") or "").startswith(prefix)]
        facts.append(t("answer.fact.markers", n=len(names)) if names else t("answer.fact.no_markers"))
    line = " · ".join(facts)
    card = [f"<p>{e(line[0].upper() + line[1:])}</p>"]
    share = _dict(_dict(report.get("window")).get("main_thread")).get("in_rows_pct")
    if _ms(share):
        share = min(float(share), 100.0)
        card.append(f'<div class="rowf meter-h"><span class="sub">{e(t("answer.meter"))}</span>'
                    f'<b class="num">{share:.0f}%</b></div><div class="meter"><i style="width:{share:.1f}%"></i></div>')
    names = cited.by_round.get(n) if cited else None
    if names:
        shown = Html(", ".join(f"<code>{e(name)}</code>" for name in names[:ROUND_NAMES]))
        more = " " + t("answer.round_more", n=len(names) - ROUND_NAMES) if len(names) > ROUND_NAMES else ""
        card.append(f'<p class="sub">{markup("answer.round_cites", rows=_count(len(names), "row"), shown=shown, more=more)}</p>')
    return (f'<li><span class="when">{e(when)}</span><div><b>{e(t("answer.round", n=n))}</b>'
            f'<div class="repcard">{"".join(card)}</div></div></li>')


def _timeline(rounds: list[tuple[int, dict[str, Any] | None]], hunt: dict[str, Any], cited: _Cited | None,
              card: bool = False, before: str = "") -> str:
    """The rounds, the oldest first, under a line on what a round is. On a
    `card` of their own that line is the card's Details, at its foot, unless
    it says the rounds recorded nothing, which the line beside the state
    says too and the card says on its face. `before`, the report it is set
    against in a line (`before_said`), stands above them, apart (#1718)."""
    ahead = f'<p class="ans-before" id="ans-before">{before}</p>' if before else ""
    if not rounds:
        return ahead + f'<p class="small sub measure">{e(t("answer.loop.empty"))}</p>'
    loop, shown = t("answer.loop.one"), not card
    if _none_recorded(hunt, len(rounds)):
        loop = t("answer.loop.none_one") if len(rounds) == 1 else t("answer.loop.none_many", n=len(rounds))
        shown = True
    said = f'<p class="small sub measure">{e(loop)} {e(t("answer.loop.fills"))}</p>'
    timeline = ('<ol class="timeline">'
                + "".join(_round(n, report, hunt.get("opened_at"), cited) for n, report in rounds) + "</ol>")
    return ahead + (said + timeline if shown else timeline + kit.fold(t("kit.details"), said, "foot"))


# Each question's times: the word its sentence names one by, and the fact.
_ASKED: dict[str, tuple[tuple[str, str], ...]] = {
    "dig.question.slower": (("by", "slower_ms"),), "dig.question.worse": (), "dig.question.found": (),
    "dig.question.change": (),
    "dig.question.over": (("took", "took_ms"), ("limit", "budget_ms")),
    "dig.question.within": (("took", "took_ms"), ("limit", "budget_ms")),
    "dig.question.took": (("took", "took_ms"),)}


def question_times(ms: list[float]) -> list[str]:
    """A question's times in one unit (`kit.one_unit`), to the digits its
    limit, the second, needs, up to hundredths of a second: a limit set at
    520 ms reads "0.52 s", not a "0.5 s" nobody typed, and a round one keeps
    a tenth (#1601)."""
    if len(ms) < 2 or not plain.hum(max(ms)).endswith(" s"):
        return kit.one_unit(ms) if ms else []
    limit = ms[1] / 1000
    digits = 1 if round(limit, 1) == round(limit, 2) else 2
    return kit.one_unit(ms, f"{max(ms) / 1000:.{digits}f} s")


def asked(hunt: dict[str, Any]) -> str:
    """The investigation's question in the page's language, its times in one
    unit and the page's figures (#1601), said from the facts `dig.asking`
    kept beside it; the question as its record keeps it where there are
    none, or they made another question: one typed in, or asked again."""
    question = _str(hunt.get("question"))
    facts = hunt.get("asked")
    if not isinstance(facts, dict) or not question or facts.get("question") != question:
        return question
    times = _ASKED.get(_str(facts.get("key")))
    ms = [facts.get(fact) for _, fact in times or ()]
    if times is None or not all(isinstance(v, (int, float)) and not isinstance(v, bool) and v > 0 for v in ms):
        return question
    said = dict(zip([word for word, _ in times], question_times(ms), strict=True))
    return t(facts["key"], name=_str(facts.get("scenario")) or t("dig.question.the_window"), **said)


def _since(hunt: dict[str, Any], reports: verdict_mod.Reports | None, local: bool) -> str:
    """After which change the investigation is, as markup: echolot's own
    words for it (`dig.since`) in the page's language, with the day its
    reference was written as the answer's line says it; anyone else's as
    they were written (#1744)."""
    text = _str(hunt.get("since"))
    if text == verdict_mod.UNKNOWN:
        return e(t("answer.about.since_unknown"))
    ours = verdict_mod.reference_said(text[len(verdict_mod.SINCE):]) if text.startswith(verdict_mod.SINCE) else None
    if ours is None:
        return e(text)
    ref = reference_of(hunt, reports or {})
    stamp = _dict(ref[1] if ref is not None else None).get("generated_at")
    day, today = _day(stamp, local) if stamp else ("", False)
    written = ours.args.get("written")
    at = day or (e(str(written)) if written else "")
    if not at:
        return e(t("answer.about.since_before_plain"))
    said = t("answer.about.since_before_today" if today else "answer.about.since_before", at=_SLOT)
    return e(said).replace(_SLOT, at)


def _when(stamp: Any, local: bool) -> str:
    """When the investigation opened or closed, as markup: the day as the
    rows beside it say a day (`_day`), the moment itself on hover; a stamp
    that is no moment, as the record holds it."""
    return _day(stamp, local)[0] or e(_str(stamp))


def _about(hunt: dict[str, Any], rounds: list[tuple[int, dict[str, Any] | None]], is_open: bool,
           local: bool = False, on_disk: int | None = None, reports: verdict_mod.Reports | None = None) -> str:
    """What the investigation was: its question, when it ran, its rounds and
    what they recorded. `on_disk`, how many of the reports it filed are
    still there, its reference too (`reference_of`), else its rounds."""
    rows = []
    if _str(hunt.get("question")):
        rows.append((t("answer.about.asked"), e(asked(hunt))))
    if _str(hunt.get("since")):
        rows.append((t("answer.about.since"), _since(hunt, reports, local)))
    if _str(hunt.get("scenario")):
        rows.append((t("answer.about.scenario"), f"<code>{e(_str(hunt['scenario']))}</code>"))
    if hunt.get("opened_at"):
        rows.append((t("answer.about.opened"), _when(hunt["opened_at"], local)))
    if is_open and hunt.get("touched_at"):
        rows.append((t("answer.about.touched"), e(_stamp(hunt["touched_at"], local))))
    if not is_open and hunt.get("closed_at"):
        took = _between(hunt.get("opened_at"), hunt["closed_at"])
        rows.append((t("answer.about.closed"), _when(hunt["closed_at"], local)
                     + (e(t("answer.about.closed_after", took=kit.lasted(took))) if took else "")))
    recordings = sum(_runs(report) for _, report in rounds if report is not None)
    work = _count(len(rounds), "round") + (t("answer.about.in_all", recordings=_count(recordings, "recording"))
                                           if recordings else "")
    if _none_recorded(hunt, len(rounds)):
        work += t("answer.about.none_recorded") if recordings else t("answer.about.nothing_recorded")
    filed = hunt.get("reports")
    kept = len(rounds) if on_disk is None else on_disk
    if isinstance(filed, int) and not isinstance(filed, bool) and filed > kept:
        gone = filed - kept
        work += t("answer.about.gone", n=gone, filed=_count(filed, "report"))
    rows.append((t("answer.about.rounds"), e(work)))
    n = hunt.get("n")
    files = markup("answer.about.files")
    if isinstance(n, int) and not isinstance(n, bool):
        files += " " + markup("answer.about.files_n", n=n)
    rows.append((t("answer.about.files_k"), files))
    return kit.closed_tile("info", t("answer.about.title"), kit.pairs(rows))


def _process(rounds: list[tuple[int, dict[str, Any] | None]]) -> Any:
    for _, report in rounds:
        name = _dict(_dict(report).get("window")).get("process")
        if name:
            return name
    return None


def render(hunt: dict[str, Any], reports: verdict_mod.Reports, again: str | None = None,
           action_html: str = "", steps: kit.Steps = (), action_note: str = "",
           crumb: str | Sequence[str] | None = None, policy: str | None = None,
           agent: dict[str, Any] | None = None, local_time: bool = False) -> str:
    """The page for an investigation, as one self-contained HTML document.

    `hunt` is its record as `hunt.json` holds it and `reports` are the
    reports it filed, by number (`hunt.archived_reports`). `again` is the
    command that checks the app once more, for the reader to copy.

    The rest is for a page that is served, and a file on disk passes none of
    it. `action_html` goes into the one place kept for a button that can
    start that check itself, in the page's head, and `action_note`, the line
    under it, into the card of the command. `steps` is the path in the top bar to the other
    pages, each `(label, href, is_this_page)`, and `crumb` is what the bar
    says the page is about in place of the process and the scenario: one
    string, or several. Both go to `kit.topbar` as they are. `policy` is
    the content policy of a served page (`kit.SERVED`), which lets the button
    in `action_html` send its form. `local_time` says each moment in the
    local time of this machine, with its zone, as the start page does; a file
    keeps UTC, which reads the same wherever it was written.

    `agent` is an agent the server started in this investigation
    (`pages/dig_page.panel`): `html`, drawn under the page's headline, with
    its own `css` and `js`, `head` for a page that loads itself again, and
    `lead`, the line under the headline of an open investigation once no
    agent works in it.
    """
    hunt = _dict(hunt)
    rounds = rounds_of(hunt, reports)
    ref = reference_of(hunt, reports)
    before = before_said(ref, local_time) if ref is not None else ""
    status = hunt.get("status") or "open"
    is_open = status == "open"
    verdict = hunt.get("verdict") if isinstance(hunt.get("verdict"), dict) else None
    question = asked(hunt)
    conclusion = _str(hunt.get("conclusion"))
    beside = _how_long(hunt, len(rounds), is_open)
    cited = _Cited(reports)
    parts: list[str] = []
    folds: list[str] = []

    if verdict is not None:
        causes, more = _causes(verdict), _suggestions(verdict)
        rows = bool(causes or more)
        summary = _str(verdict.get("summary"))
        # The piece first: it looks the cited rows up, and what the page says
        # of the rounds and of the citations is counted from that.
        inside = _inside(verdict, cited)
        if inside is not None and inside[0]:
            # The head names the piece in a line; the summary leads the card under it, whole.
            headline, lead = _cause_headline(inside), _said(summary)
        else:
            headline, rest = _headline(summary, t("answer.head.found"))
            # The summary is the agent's and stands alone: a sentence of the
            # page's after it said again what a summary says already.
            lead = _said(rest)
        # `--done "<text>" --verdict <file>` keeps both: the text is said too.
        words = f'<p class="measure">{_said(conclusion)}</p>' \
            if conclusion and conclusion != _str(verdict.get("summary")) else ""
        kind = verdict_mod.reads_as(verdict, hunt.get("verdict_check"))
        against, told = _against(verdict, kind, rows, reports, local_time)
        words += against
        # The causes before the rest, for the same reason as the piece.
        piece = _piece(inside)
        tiles = "".join(_cause_tile(c, cited) for c in causes) + "".join(_more_tile(s) for s in more)
        head = _head(t("answer.state.finished"), beside, headline, action_html if rows else None)
        parts.append(_first(lead, words + piece, told + (_found_said(causes, more) if rows else "")))
        if rows:
            parts += [_found(tiles), _again(again, action_note)]
        else:
            parts.append(_nothing(verdict))
        folds.append(_trust(causes, _dict(hunt.get("verdict_check")), cited, kind))
        folds.append(kit.closed_tile("checks", t("answer.folds.rounds"), _timeline(rounds, hunt, cited, before=before)))
        if rows and _lists(verdict):
            folds.append(kit.closed_tile("doc", t("answer.folds.ruled_out"), _lists(verdict)))
    elif is_open:
        head = _head(t("answer.state.open"), beside, question or t("answer.head.open"))
        parts.append(_first((agent or {}).get("lead") or e(t("answer.head.open_lead"))))
        parts.append(f'<section class="tile"><h2 class="t-title">{e(t("answer.rounds_so_far"))}</h2>'
                     + _timeline(rounds, hunt, None, card=True, before=before) + "</section>")
    elif status == "concluded":
        headline, rest = _headline(conclusion, t("answer.head.came_to"))
        paragraphs = [p for p in re.split(r"\n\s*\n", rest) if p.strip()]
        lead = _said(paragraphs[0]) if paragraphs else ""
        text = "".join(f'<p class="measure">{_said(p)}</p>' for p in paragraphs[1:])
        note = f'<p class="small sub measure">{e(t("answer.text_only"))}</p>'
        head = _head(t("answer.state.finished"), beside, headline, action_html)
        parts.append(_first(lead, text, note))
        parts.append(_again(again, action_note))
        folds.append(kit.closed_tile("checks", t("answer.folds.rounds"), _timeline(rounds, hunt, None, before=before)))
    else:
        left = t("answer.left.abandoned") if status == "abandoned" else t("answer.left.none")
        head = _head(t("answer.state.left"), beside, question or t("answer.head.left"))
        parts.append(_first(e(left)))
        parts.append(f'<section class="tile"><h2 class="t-title">{e(t("answer.rounds_went"))}</h2>'
                     + _timeline(rounds, hunt, None, card=True, before=before) + "</section>")
    folds.append(_about(hunt, rounds, is_open, local_time, on_disk=len(reports), reports=reports))
    if agent and agent.get("html"):
        parts.insert(0, agent["html"])

    main = ('<main>' + head + '<div class="stack ans">' + "".join(parts)
            + f'<div class="stack folds">{"".join(folds)}</div></div></main>')
    crumbs = [_process(rounds), hunt.get("scenario")] if crumb is None else \
        [crumb] if isinstance(crumb, str) else list(crumb)
    body = f'<div class="page">{kit.topbar(crumbs, steps)}{main}</div>'
    title = t("answer.doc_title_of", question=render_mod.clip(question, 80)) if question else t("answer.doc_title")
    extra = agent or {}
    return kit.document(title, body, css=CSS + tuple(extra.get("css") or ()), js=JS + tuple(extra.get("js") or ()),
                        policy=policy, head_html=extra.get("head") or "")
