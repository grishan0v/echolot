"""The start page of `echolot ui`: is the setup ready, the button that checks
the app, the reports there are, and every setting with what stands behind it.

It is drawn from `echolot.ready.read` and, for the button and a run, from
`echolot.check.view`, and judges nothing itself: every tone and every sentence
is in those readings, and the CLI's own words behind a sentence are shown
under "All settings". `link(name, **params)` gives the address of another
page of the same server, or None when the server has no such page: then no
link, and no button, is drawn.

The button is a form, and the page of a run refreshes itself, so everything
works with script switched off. With script on, the list of a run is redrawn
in place and the line beside the button follows the choices (`start.js`).
"""

from __future__ import annotations

import json
import math
from typing import Any, Callable, Sequence

from ..words import lasted
from . import kit
from .kit import e

CSS = ("base.css", "start.css")
JS = ("base.js", "start.js")

Link = Callable[..., "str | None"]
Steps = Sequence[tuple[str, str | None, bool]]

# How often the page of a run asks again where script is off, in seconds.
# With script on the list is asked for once a second and redrawn in place.
REFRESH_S = 3
_REFRESH = f'<noscript><meta http-equiv="refresh" content="{REFRESH_S}"></noscript>\n'

# The mark of a row that is waiting, and of the one in progress: a ring, and
# a ring with a dot in it that breathes while the page waits.
_RING, _NOW = '<i class="ring"></i>', '<i class="beat"></i>'
_ROW_ICON = {"done": "green", "failed": "red", "stopped": "grey", "cut": "grey"}


def _ready(view: dict[str, Any], again: str, lead: bool = True) -> str:
    """The three sentences, each after its icon, and Refresh. The link is the
    screen's one next step while something is in the way, unless the page
    has another (`lead` is off): a project is set up with no phone at hand.
    It reads the repository anew as well, where the server keeps what `scan`
    read of it (#931)."""
    lines = view["ready"]
    items = "".join(
        f'<li>{kit.icon(line["tone"])}<span><span class="vh">{e(line["state"])}: </span>'
        f'<b>{e(line["lead"])}</b> {kit.prose(line["text"])}</span></li>' for line in lines)
    blocked = lead and any(line["tone"] == "red" for line in lines)
    button = (f'<a class="btn {"primary" if blocked else "line"}" href="{e(again)}">Refresh</a>')
    return (f'<div class="start-ready stack gap-3"><ul class="ready" aria-label="Is everything ready">{items}</ul>'
            f'<div class="rowf">{button}<span class="small sub">Reads everything anew.</span></div></div>')


def _next(step: dict[str, Any], red: bool = True) -> str:
    """The next step: a sentence, the command to copy, and where to run it."""
    said = " ".join(filter(None, [step.get("note"), step.get("red") if red else None]))
    note = (f'<div class="callout">{kit.icon("yellow")}<p class="small">{kit.prose(said)}</p></div>' if said else "")
    command = ""
    if step.get("command"):
        command = kit.command("next-cmd", step["command"], "next-said")
    how = f'<p class="small sub measure">{kit.prose(step["how"])}</p>' if step.get("how") and command else ""
    return (f'<section class="stack gap-3" aria-labelledby="next-h"><h2 class="h2" id="next-h">What to do next</h2>'
            f'{note}<p class="measure">{kit.prose(step["text"])}</p>{command}{how}</section>')


# ---------------------------------------------------------------------------
# the button, and a run


def _plain(text: Any) -> str:
    """A sentence for a place that takes no markup: a name without its backticks."""
    return str(text or "").replace("`", "")


def run_rows(rows: Sequence[dict[str, Any]]) -> str:
    """The rows of a run, every one there from the start: an icon that says
    the same as the words after the name, and for a step under way, how long
    it has run. `start.js` moves that time on in place, so the step's mark
    keeps breathing."""
    out = []
    for row in rows:
        how = row["state"]
        mark = _NOW if how == "now" else kit.icon(_ROW_ICON[how]) if how in _ROW_ICON else _RING
        elapsed = row.get("elapsed")
        since = (f' <time class="run-for" datetime="PT{elapsed}S">{e(lasted(elapsed))}</time>'
                 if isinstance(elapsed, int) and not isinstance(elapsed, bool) else "")
        out.append(f'<li class="{e(how)}"><span class="run-i">{mark}</span><span class="run-t"><b>{e(row["name"])}</b> '
                   f'<span>{e(row["note"])}</span>{since}</span></li>')
    return "".join(out)


def bar(rows: Sequence[dict[str, str]]) -> str:
    """How far a run is, as a bar: the share of its steps done, and nothing
    more, so it moves when a step ends and never runs ahead of the run. It
    says nothing the list does not, and a screen reader hears the list and
    the line under it (`run-said`)."""
    share = sum(1 for row in rows if row["state"] == "done") / len(rows) if rows else 0.0
    return f'<div class="run-bar" id="run-bar" aria-hidden="true"><i style="transform:scaleX({share:.4f})"></i></div>'


# ---------------------------------------------------------------------------
# a recording under way: the launches at a glance, the stages of the one under
# way, and a wait for the phone in numbers

_CELL_SAID = {"done": "recorded", "now": "under way", "wait": "to come", "failed": "did not finish",
              "stopped": "stopped", "cut": "cut short"}
_TICK = '<svg viewBox="0 0 16 16" aria-hidden="true"><path d="m3.6 8.4 2.9 2.9 5.9-6.5"/></svg>'
# The sensors `runner.cooldown` reads, as the page names them.
_SENSOR = {"cpu": "CPU sensor", "gpu": "GPU sensor", "skin": "Skin sensor", "battery": "Battery sensor"}


def _since(seconds: Any, cls: str = "run-for") -> str:
    """How long something has run or took, as a `<time>` the page's script moves on."""
    if not isinstance(seconds, int) or isinstance(seconds, bool):
        return ""
    return f'<time class="{cls}" datetime="PT{seconds}S">{e(lasted(seconds))}</time>'


def _c(value: float) -> str:
    return f"{value:.1f}"


def _cooled_words(cooled: dict[str, Any]) -> str:
    """How a kept launch's wait for the phone ended, after "recorded"."""
    took, c = lasted(int(round(cooled["s"]))), _c(cooled["c"])
    if cooled["end"] == "target":
        return f"after {took} cooling to {c} °C"
    if cooled["end"] == "limit":
        return f"at {c} °C, after the {took} cooling limit"
    return f"at {c} °C, after {took}: it had stopped cooling"


def _cells(rows: Sequence[dict[str, Any]], gradle: dict[str, Any] | None) -> str:
    """A cell for each launch, filled as far as the launch is (`part`), with a
    tick once it is recorded; a round's as many as it is expected to make,
    filled as the phone writes them. A launch recorded warmer than its target
    carries an amber dot."""
    cells = []
    if gradle is not None:
        of, done = gradle["cells"]["of"], gradle["cells"]["done"]
        going = gradle["state"] == "now" and gradle.get("stage") == "launches"
        for i in range(1, of + 1):
            how = "done" if i <= done else "now" if i == done + 1 and going else "wait"
            cells.append((i, how, 1.0 if how == "done" else 0.0, None))
    else:
        for i, row in enumerate(rows, 1):
            part = 1.0 if row["state"] == "done" else float(row.get("part") or 0.0) if row["state"] == "now" else 0.0
            cooled = row.get("cooled")
            warm = cooled if cooled and cooled["end"] != "target" else None
            cells.append((i, row["state"], part, warm))
    out = []
    for i, how, part, warm in cells:
        mark = _TICK if how == "done" else "<b>!</b>" if how == "failed" else ""
        said = _CELL_SAID.get(how, "")
        dot = ""
        if warm:
            dot = '<u class="warm"></u>'
            said += f", at {_c(warm['c'])} °C, warmer than its target of {_c(warm['target_c'])} °C"
        out.append(f'<li class="{e(how)}" data-k="cell-{i}"><i style="transform:scaleY({part:.4f})"></i>{mark}{dot}'
                   f'<span class="vh">Launch {i}: {e(said)}</span></li>')
    many = " lx-many" if len(cells) > 12 else ""
    return f'<ol class="lx-cells{many}" aria-label="Launches">{"".join(out)}</ol>'


def _left(window: dict[str, Any]) -> str:
    left = max(1, int(math.ceil(window["of"] - window["at"])))
    return f"{lasted(left)} left of the {lasted(int(round(window['of'])))} trace; perfetto ends it on time"


# A stage's state as a reader hears it after its name.
_STAGE_SAID = {"done": "done", "now": "under way", "wait": "to come", "failed": "did not finish",
               "stopped": "stopped", "cut": "cut short"}


def _ladder(row: dict[str, Any], who: str, key: str) -> str:
    """The stages of the launch under way, or of the one that did not finish
    as they stood when it ended: each one's mark, its name, what it took or
    has taken, and a line under the one under way."""
    items = []
    stages = row["stages"]
    for st in stages:
        how = st["state"]
        mark = {"done": kit.icon("green"), "now": _NOW}.get(how) or (
            kit.icon(_ROW_ICON[how]) if how in _ROW_ICON else _RING)
        sub = ""
        if how == "now":
            if st["id"] == "record" and row.get("window"):
                w = row["window"]
                sub = (f'<span class="ld-m" aria-hidden="true"><i style="transform:scaleX({min(w["at"] / w["of"], 1):.4f})">'
                       f'</i></span><span class="ld-s">{e(_left(w))}</span>')
            elif st["id"] == "launches" and row.get("cells"):
                sub = f'<span class="ld-s">{row["cells"]["done"]} of {row["cells"]["of"]} written on the phone</span>'
            elif st["id"] == "cool" and row.get("cool"):
                c = row["cool"]
                sub = f'<span class="ld-s">{_c(c["c"])} °C, waiting for {_c(c["target_c"])} °C</span>'
            elif st.get("slow"):
                sub = f'<span class="ld-s slow">{e(st["slow"])}</span>'
        time_cls = "ld-t took" if how == "done" else "ld-t"
        took = _since(st.get("elapsed"), time_cls) if how != "wait" else ""
        if st["id"] == "cool" and how == "done" and st.get("elapsed") == 0:
            took = f'<span class="{time_cls}">no wait</span>'
        current = ' aria-current="step"' if how == "now" else ""
        state = _STAGE_SAID[how]
        items.append(f'<li class="{how}"{current}><span class="ld-i">{mark}</span><span class="ld-c">'
                     f'<span class="ld-n">{e(st["name"])}<span class="vh">: {state}</span></span>'
                     f' {took} {sub}</span></li>')
    here = next((i for i, st in enumerate(stages, 1) if st["state"] not in ("done", "wait")), 1)
    return (f'<p class="ld-k" aria-hidden="true">Stage {here} of {len(stages)}</p>'
            f'<ol class="ladder" aria-label="{e(who)}, stage by stage" data-k="ladder-{e(key)}">{"".join(items)}</ol>')


# A wait for the phone has hardly moved when it fell less than this over the
# last minute: `stabilize` ends such a wait (LEVEL_C over LEVEL_S).
_LEVEL_C, _LEVEL_S = 0.3, 50


def _chart(cool: dict[str, Any], gradle: bool) -> str:
    """The readings of the wait so far on a chart as wide as its limit: the
    target as a dashed line, the reading before the set as a dotted one, a
    dot on the last reading. Every point is a reading the server was given."""
    seen = cool.get("seen") or [(cool["waited"], cool["c"])]
    limit = cool.get("limit_s") or max(60, int(seen[-1][0]) + 60)
    values = [c for _, c in seen] + [cool["target_c"]] + ([cool["rest_c"]] if cool.get("rest_c") is not None else [])
    lo, hi = min(values) - 1.5, max(max(values), cool["target_c"] + 2) + 0.5

    def x(t: float) -> float:
        return 100.0 * min(max(t, 0.0), limit) / limit

    def y(c: float) -> float:
        return 100.0 * (hi - c) / (hi - lo)

    points = " ".join(f"{x(t) * 10:.1f},{y(c):.2f}" for t, c in seen)
    rest = cool.get("rest_c")
    lines = (f'<line class="cool-tl" x1="0" x2="1000" y1="{y(cool["target_c"]):.2f}" y2="{y(cool["target_c"]):.2f}"/>'
             + (f'<line class="cool-rl" x1="0" x2="1000" y1="{y(rest):.2f}" y2="{y(rest):.2f}"/>' if rest is not None else ""))
    end = "starts anyway" if gradle else "records anyway"
    last_t, last_c = seen[-1]
    return (f'<div class="cool-g" aria-hidden="true"><svg viewBox="0 0 1000 100" preserveAspectRatio="none">{lines}'
            f'<polyline class="cool-ln" points="{points}"/></svg>'
            f'<span class="cool-tg" style="top:{y(cool["target_c"]):.2f}%">{_c(cool["target_c"])} °C</span>'
            + (f'<span class="cool-rg" style="top:{y(rest):.2f}%">before the check: {_c(rest)} °C</span>' if rest is not None else "")
            + f'<em class="cool-dot" style="transform:translate({x(last_t):.2f}cqw,{y(last_c):.2f}cqh)"></em>'
            f'<span class="cool-end">{end}</span></div>'
            f'<div class="cool-ax" aria-hidden="true"><span>0</span><span>{e(lasted(limit // 2))}</span>'
            f'<span>{e(lasted(limit))}</span></div>')


def _cool(cool: dict[str, Any], gradle: bool, later: int) -> str:
    """A wait for the phone to cool, in numbers (#1300): the reading against
    the target, the readings so far, how long it has waited and what happens
    at its limit, and why it waits."""
    source = _SENSOR.get(cool.get("sensor") or "", "Sensor")
    limit = cool.get("limit_s")
    then = ("the macrobenchmark starts anyway, and runs its launches back to back" if gradle else
            "this launch is recorded anyway, and the report says how hot it ran")
    bound = f", at most {lasted(limit)}, or sooner once it stops cooling" if limit else ", or until it stops cooling"
    seen = cool.get("seen") or []
    flat = ""
    last_t, last_c = seen[-1] if seen else (cool["waited"], cool["c"])
    then_c = next((c for t, c in reversed(seen) if t <= last_t - _LEVEL_S), None)
    if then_c is not None and then_c - last_c < _LEVEL_C:
        flat = (f'<p class="cool-flat">It has hardly cooled over the last minute ({_c(then_c)} → {_c(last_c)} °C): once '
                f'it stops falling, echolot stops waiting and {"starts the macrobenchmark" if gradle else "records this launch"} '
                f'as the phone is.</p>')
    rest = cool.get("rest_c")
    rest_line = ""
    if rest is not None:
        plus = "; the target is that + 2 °C" if abs(cool["target_c"] - (rest + 2.0)) < 0.05 else ""
        rest_line = f'<p class="cool-rest">Before the check it read {_c(rest)} °C at rest{plus}.</p>'
    ahead = ""
    if later > 0 and limit:
        ahead = (" The last launch may wait too, up to " + lasted(limit) + "." if later == 1 else
                 f" The {later} launches after this one may wait too, up to {lasted(limit)} each.")
    why = ("so the round starts from a known temperature" if gradle else
           "so every launch starts from about the same temperature")
    return (f'<div class="cool" role="group" aria-label="Waiting for the phone to cool down">'
            f'<p class="cool-fig"><span class="cool-c"><b>{_c(cool["c"])}</b> °C</span>'
            f'<span class="cool-to">now, waiting for <b>{_c(cool["target_c"])} °C</b></span>'
            f'<span class="cool-src">{e(source)}, read every 10 s</span></p>'
            f'{_chart(cool, gradle)}'
            f'<p class="cool-t">{_since(cool["waited"], "cool-w")} so far{e(bound)}: then {e(then)}.</p>'
            f'{flat}{rest_line}'
            f'<p class="cool-why">Why: a hot phone starts apps slower and less evenly, {why}. '
            f'<code>runner.cooldown</code> in the config asks for this.{e(ahead)}</p></div>')


def _head(launches: Sequence[dict[str, Any]], round_: dict[str, Any] | None,
          under: dict[str, Any] | None) -> str:
    """Which launch, in a figure that rolls, and the stage it is in with the
    time in it: a name that changes over as the stage does. A round is named,
    with where it is and the time since the press. Once the run ended, the
    launch that did not finish, or the round, says how it ended instead."""
    if round_ is not None:
        fig = '<span class="lx-t">The macrobenchmark</span>'
    elif under is not None:
        fig = f'<span>Launch</span> <b data-count>{under["launch"]}</b> <span>of {len(launches)}</span>'
    else:
        done = sum(1 for r in launches if r["state"] == "done")
        fig = f'<b data-count>{done}</b> <span>of {len(launches)} launches recorded</span>'
    now = ""
    if under is not None and under["state"] == "now":
        # A round says where it is in its own words, its launches counted
        # in them; a launch, by the name of its stage.
        stage = next((s for s in under.get("stages") or () if s["state"] == "now"), None)
        label = stage["name"] if stage and round_ is None else under["note"].rstrip("…")
        label = label[:1].upper() + label[1:]
        now = f'<p class="lx-now"><span data-say>{e(label)}</span> {_since(under.get("elapsed"))}</p>'
    elif under is not None and under["note"]:
        said = under["note"][:1].upper() + under["note"][1:]
        now = f'<p class="lx-now {e(under["state"])}"><span>{e(said)}</span></p>'
    return f'<div class="lx-h"><p class="lx-fig">{fig}</p>{now}</div>'


def live(rows: Sequence[dict[str, Any]]) -> str:
    """A run as the page draws it, under way and once it ended, and as
    `start.js` puts it in place every second while it runs: a cell for each
    launch, filled as far as it is and never further (`check.share`'s
    parts); the stages of the launch under way, each done, under way or to
    come, and of the one that did not finish, as they stood when it ended;
    a wait for the phone in numbers; and the steps after the launches as a
    list. A run of no launches to count (recordings read from a folder, a
    count that is no number) is the bar and the list it always was."""
    launches = [r for r in rows if r.get("launch")]
    round_ = next((r for r in rows if r.get("round")), None)
    rest = [r for r in rows if not r.get("launch") and not r.get("round")]
    if not launches and round_ is None:
        return (bar(rows) + '<ol class="run" id="run-rows" aria-label="The check, step by step">'
                f'{run_rows(rows)}</ol>')
    under = round_ if round_ is not None else next(
        (r for r in launches if r["state"] in ("now", "failed", "stopped", "cut")), None)
    parts = [_head(launches, round_, under)]
    if launches or (round_ is not None and (round_.get("cells") or {}).get("of")):
        parts.append(_cells(launches, round_))
    if under is not None and under.get("stages"):
        who = "The macrobenchmark" if round_ is not None else f"Launch {under['launch']}"
        parts.append(_ladder(under, who, "round" if round_ is not None else str(under["launch"])))
    if under is not None and under.get("cool"):
        later = sum(1 for r in launches if r["state"] == "wait")
        parts.append(_cool(under["cool"], round_ is not None, later))
    then = (f'<ol class="run" id="run-rows" aria-label="Then">{run_rows(rest)}</ol>' if rest else "")
    return f'<div class="lx">{"".join(parts)}</div>{then}'


def progress(found: dict[str, Any] | None) -> str:
    """What a page that shows a run asks for while it runs: the run as it
    stands now (`live`), and whether it is still running. A piece of markup,
    not a page: `start.js` puts it in place of the one on show."""
    status = (found or {}).get("status") or "none"
    return (f'<div id="run-now" data-state="{e(status)}" data-said="{e(_plain((found or {}).get("words")))}">'
            f'{live((found or {}).get("rows") or ())}</div>')


def _counts(tally: Sequence[tuple[str, int, str]]) -> str:
    return '<ul class="counts">' + "".join(
        f"<li>{kit.icon(kind)}<b>{n}</b> {e(words)}</li>" for kind, n, words in tally) + "</ul>"


def _said(said: dict[str, Any] | None) -> str:
    """What the command that failed printed, as it printed it, under which
    command it was, and the files with all of it: its own, and the one with
    everything a macrobenchmark's task printed."""
    if not said:
        return ""
    lines = said.get("lines") or ["(it printed nothing)"]
    gradle = (f', and everything gradle printed in <code>{e(said["gradle"])}</code>' if said.get("gradle")
              else "")
    where = (f'<p class="small sub">Everything it printed is in <code>{e(said["log"])}</code>{gradle}.</p>'
             if said.get("log") else "")
    return (f'<div class="stack gap-2"><p class="small"><code>{e(said["who"])}</code> said:</p>'
            f'<pre class="printed" tabindex="0">{e(chr(10).join(lines))}</pre>{where}</div>')


def _kept(kept: dict[str, Any], far: bool) -> str:
    """Where a macrobenchmark round that failed kept the recordings it made,
    and, where the page has Analyse trace files, that it reads them: its
    field holds the folder already (`check.kept_round`). Then what the
    recordings of each test that failed say of the scenario's end, as
    `collect` said it, named by test where there are several."""
    n = kept["n"]
    said = (f'The {"recording" if n == 1 else f"{n} recordings"} the round made before it failed '
            f'{"is" if n == 1 else "are"} kept in <code>{e(kept["folder"])}</code>.')
    reached = kept.get("reached") or []
    for one in reached:
        line = one["said"][:1].upper() + one["said"][1:] if len(reached) == 1 else f'{one["test"]}: {one["said"]}'
        said += f" {kit.prose(line)}."
    if far:
        said += (f' <a class="lnk" href="#elsewhere">Analyse trace files</a>, below, reads '
                 f'{"it" if n == 1 else "them"}: the folder is filled in.')
    return f'<p class="small sub measure" id="run-kept">{said}</p>'


def _run(run: dict[str, Any], link: Link) -> str:
    """The last run, drawn the same way from its start to its end (`live`):
    while it goes, Stop and the run that moves on by itself; once it ended,
    the run as it stood and what the page says of the end."""
    going = run["status"] == "running"
    rows = live(run["rows"])
    if going:
        rows = f'<div id="run-live" class="stack gap-3">{rows}</div>'
        stop = link("check-stop")
        button = (f'<form method="post" action="{e(stop)}" class="rowf"><button type="submit" class="btn line press"'
                  f'{" disabled" if run["stopping"] else ""}>Stop</button></form>' if stop else "")
        poll = link("check-state")
        note = f'<p class="small sub measure" id="run-note">{kit.prose(run["note"])}</p>'
        return ('<div class="stack gap-3" id="run" data-state="running"'
                + (f' data-poll="{e(poll)}"' if poll else "") + f'>{button}{rows}{note}'
                f'<p class="vh" role="status" id="run-said">{e(_plain(run["words"]))}</p></div>')
    parts = [rows]
    if run["title"] or run["text"]:
        text = f" {kit.prose(run['text'])}" if run["text"] else ""
        parts.append(f'<p class="measure" id="run-end"><b>{e(run["title"])}</b>{text}</p>')
    if run["counts"]:
        parts.append(_counts(run["counts"]))
    if run["compare"]:
        after = link("after-of", scenario=run["compared_of"]) if run.get("compared_of") else link("after")
        more = (f' <a class="lnk" href="{e(after)}">See what changed</a>' if after else
                " The whole comparison is in <code>comparison.md</code>, beside the report.")
        # The comparison's own plain reading, where it carries one: a sentence
        # for a person. Without one, the two lines `compare` printed.
        said = (kit.prose(run["compare"]) if run.get("compared") == "reading" else
                f'<code>echolot compare</code> says: {e(run["compare"])}.')
        parts.append(f'<p class="small sub measure" id="run-compare">It was compared with '
                     f'{e(run.get("against") or "the report before it")}. {said}{more}</p>')
    parts.append(_said(run["said"]))
    if run["todo"]:
        parts.append(f'<p class="small sub measure">{kit.prose(run["todo"])}</p>')
    if run.get("kept"):
        parts.append(_kept(run["kept"], bool(link("look"))))
    return f'<div class="stack gap-3" id="run" data-state="{e(run["status"])}">{"".join(parts)}</div>'


def _switch(href: str) -> str:
    """After a macrobenchmark's round that wrote no trace, the other way,
    which builds nothing (#1173): a sentence, and the screen that shows what
    it changes in `echolot.yml` before anything is changed."""
    return (f'<div class="callout" id="run-switch">{kit.icon("grey")}<div class="stack gap-2">'
            '<p class="small measure"><b>Or measure the build that is on the phone.</b> echolot can open the app '
            'installed there itself, as it does in a project with no macrobenchmark: nothing is built, signed or '
            'installed on this computer. The next screen shows what that changes in <code>echolot.yml</code> before '
            'anything does.</p>'
            f'<div class="rowf"><a class="btn line" href="{e(href)}" id="run-switch-go">Measure the build on the phone '
            'instead</a></div></div></div>')


# On a macrobenchmark's card while the form has the field of the number of
# launches: with script off the field stays beside the button whichever card
# is chosen, and a press of this card does not use it.
OWN_COUNT = "Its macrobenchmark decides how many launches it takes: the number beside the button is not used for it."


def _card(c: dict[str, Any], frozen: bool, field: bool = False) -> str:
    """One scenario's card: its name, or what it measures in words with the
    name under that; the mark of the one to start with; and the sentence
    that says what it measures and where it stands. A macrobenchmark's card
    says, while the form has the field of the number (`field`), that a press
    of it does not use that number (`OWN_COUNT`)."""
    start = ' <span class="opt-start">Start here</span>' if c.get("start") else ""
    named = f'<span class="opt-n"><code>{e(c["name"])}</code></span>' if c.get("title") else ""
    text = f'{c["text"]} {OWN_COUNT}' if field and c.get("mode") == "gradle" else c["text"]
    return (f'<label class="opt"><input type="radio" name="what" form="check-form" value="{e(c["do"] + ":" + c["name"])}"'
            f'{" checked" if c["chosen"] else ""}{" disabled" if frozen else ""}><span class="rd"></span>'
            f'<span class="opt-t">{e(c.get("title") or c["name"])}{start}</span>{named}'
            f'<span class="opt-d">{kit.prose(text)}</span></label>')


def _choices(offer: dict[str, Any], frozen: bool) -> str:
    """One card per scenario of the config, when it names several. A radio:
    the one the page is about is chosen."""
    field = any(c.get("asks") for c in offer["choices"])
    cards = "".join(_card(c, frozen, field) for c in offer["choices"])
    return ('<div class="stack gap-3"><h2 class="h2" id="q-what">What do you want to check?</h2>'
            f'<div class="opts" role="radiogroup" aria-labelledby="q-what">{cards}</div></div>')


def _why(offer: dict[str, Any], choice: dict[str, Any] | None) -> str | None:
    """Why a press would start nothing now: for every choice, or for this one."""
    return offer.get("why") or (choice or {}).get("why")


def _form(offer: dict[str, Any], run: dict[str, Any] | None, link: Link, report: str | None) -> str:
    """The button with the line beside it: what a press does, how long it
    takes, and that the code is not touched; or, disabled, why it cannot run.
    After a run that left a report, See the report comes first."""
    action = link("check")
    choices = offer["choices"]
    several = len(choices) > 1
    choice = next((c for c in choices if c["chosen"]), choices[0] if choices else None)
    why = _why(offer, choice)
    label = choice["label"] if choice else "Check the app"
    # With several scenarios and script off, the button cannot follow the
    # choice: it says what holds for every card. "Check the app" is the label
    # of a press that records, and a card may read instead (#556).
    if several and len({c["label"] for c in choices}) > 1:
        label = "Start"
    said = why or (choice["hint"] if choice else "")
    if several and not why and len({c["hint"] for c in choices}) > 1:
        said = "Each choice says where it stands. Nothing in your code changes."
    seen = bool(run and run.get("report") and report)
    look = "line" if seen else "primary press"
    # What the script needs to follow the choice and the number of launches:
    # each choice's own number to start at, and whether it takes one at all.
    offers = {f'{c["do"]}:{c["name"]}': {
        "label": c["label"], "hint": c["hint"], "why": _why(offer, c) or "", "hints": c["hints"],
        "anew": c["do"] == "read" and not offer.get("why") and not c.get("no_record"),
        "n": c["launches"], "asks": bool(c.get("asks"))} for c in choices}
    hidden = "" if several or not choice else f'<input type="hidden" name="what" value="{e(choice["do"] + ":" + choice["name"])}">'
    # Recordings that wait can be read, or left: the second button records anew.
    anew = ""
    if choice and not offer.get("why") and any(c["do"] == "read" and not c.get("no_record") for c in choices):
        anew = (f'<button type="submit" name="anew" value="1" class="btn line{"" if seen else " press"}" id="check-anew"'
                f'{"" if choice["do"] == "read" else " hidden"}>Record again</button>')
    see = f'<a class="btn primary" href="{e(report)}">See the report</a>' if seen else ""
    # The line says what a press does, and while the number beside it is
    # wrong, what is wrong with it: a reader in the field hears it change.
    status = ' role="status"' if why else ' aria-live="polite"'
    return (f'<form method="post" action="{e(action)}" id="check-form" class="rowf go" data-offers="{e(json.dumps(offers))}">'
            f'{hidden}{see}{_count(offer, choice)}'
            f'<button type="submit" class="btn {look}" id="check-go"{" disabled" if why else ""}>{e(label)}</button>'
            f'{anew}<p class="small sub go-hint" id="check-hint"{status}>{kit.prose(said)}</p></form>')


def _count(offer: dict[str, Any], choice: dict[str, Any] | None) -> str:
    """The field beside the button: how many launches a press records, from
    1 to `check.MOST`, a whole number the browser checks before it sends a
    press, with script or without; the server checks it again for a press
    that records launches echolot counts, and for no other
    (`check.typed_launches`). It starts at the chosen scenario's number. None
    of the choices records launches echolot counts (a macrobenchmark's test
    decides how many it takes): no field. With several, the script hides it
    for a choice that takes none, and the server ignores it there; with
    script off, a macrobenchmark's card says so (`OWN_COUNT`)."""
    if choice is None or not any(c.get("asks") for c in offer["choices"]):
        return ""
    return (f'<div class="go-n" id="launches-f"><label class="go-l" for="launches">Launches</label>'
            f'<input type="number" id="launches" name="launches" min="1" max="{offer["most"]}" step="1" required '
            f'inputmode="numeric" autocomplete="off" value="{choice["launches"]}" aria-describedby="check-hint"></div>')


def _check(found: dict[str, Any], step: dict[str, Any], link: Link, far_html: str = "") -> str:
    """The part of the page that checks the app: the choice of a scenario
    when there are several, a run when one is on show, and the button; then
    the fold that reads recordings from elsewhere (`far_html`)."""
    offer, run = found["offer"], found["run"]
    going = bool(run) and run["status"] == "running"
    parts = []
    if len(offer["choices"]) > 1:
        parts.append(_choices(offer, going))
    if step.get("note") and "what" in step:
        parts.append(f'<div class="callout">{kit.icon("yellow")}<p class="small">{kit.prose(step["note"])}</p></div>')
    if run:
        parts.append(_run(run, link))
        swap = link("switch") if run.get("switch") else None
        if swap:
            parts.append(_switch(swap))
    if not going:
        scenario = (run or {}).get("scenario")
        several = len(offer["choices"]) > 1
        report = (link("report-of", scenario=scenario) if several and scenario else link("report")) if run else None
        if run and run.get("do") == "elsewhere":
            # Recordings from a folder made a report of their own (#479).
            report = link("elsewhere-report")
        parts.append(_form(offer, run, link, report))
    parts.append(far_html)
    return f'<section class="stack gap-5" id="check" aria-label="Check the app">{"".join(parts)}</section>'


def _launches(offer: dict[str, Any]) -> tuple[str, str] | None:
    """Where the number beside the button starts, and what a comparison
    needs of it. The field is the form's own, beside the button (#1331)."""
    if not any(c.get("asks") for c in offer["choices"]):
        return None
    return "Launches in one check", (
        f'<p>Set beside the button, from 1 to {offer["most"]}. It starts at the number of the last check of the same '
        'scenario started here, and otherwise at <code>runner.iterations</code> in the config, the number '
        '<code>echolot collect</code> takes in a terminal.</p>'
        '<p class="small sub">Three is quick and already shows how much the launches differ. To be sure which changes '
        'hold, a comparison needs four a side, or three against five. Nothing writes it to <code>echolot.yml</code> '
        'or <code>local.yml</code>: to change it for every check, a terminal\'s too, set '
        '<code>runner.iterations</code> there.</p>')


def _commands(offer: dict[str, Any]) -> tuple[str, str] | None:
    """What a press runs, as a person would type it: the commands of the
    choice the page is about, one after another."""
    choice = next((c for c in offer["choices"] if c["chosen"]), None)
    if choice is None or not choice.get("runs"):
        return None
    several = len(offer["choices"]) > 1
    # The line that records follows the field: `data-n` marks it, and the
    # start page's script puts the number typed in place of its `-n` (#825).
    lines = "".join(f'<pre class="yaml" tabindex="0"{" data-n" if " -n " in line else ""}>{e(line)}</pre>'
                    for line in choice["runs"])
    whose = f" for <code>{e(choice['name'])}</code>" if several else ""
    return "What a press runs", (
        f"<p>The button runs these{whose}, one after another, in the project's folder: the commands you would "
        f"type in a terminal, so the report is the same one.</p>{lines}")


def _reports(view: dict[str, Any], link: Link, far_card: str = "") -> str:
    """The last report of each scenario, the report of recordings from
    elsewhere (`far_card`), then every investigation with the reports it
    filed. A report opens; what does not read is said, not linked."""
    several = len(view["latest"]) > 1
    cards = []
    for rep in view["latest"]:
        href = link("report-of", scenario=rep["key"]) if rep["key"] else link("report")
        verdict = rep.get("verdict")
        if rep.get("path") is None or verdict is None or not href:
            name = f'<b>{e(rep["scenario"])}</b> ' if several and rep.get("scenario") else ""
            cards.append(f'<li class="rep empty"><p class="sub">{name}{kit.prose(rep["plain"])}</p></li>')
            continue
        name = f'<span class="small sub">{e(rep["scenario"])}</span>' if rep.get("scenario") else ""
        # A window that is not the scenario's is said on the card too (#557).
        warning = verdict.get("warning")
        warned = (f'<div class="callout">{kit.icon("red")}<p class="small">{kit.prose(warning)}</p></div>'
                  if warning else "")
        # And what the CLI says of the window beside its length (#927).
        # The info line with the info icon, a warning with the warning one, as the report page draws them (#1167).
        warned += "".join(f'<div class="callout">{kit.note_icon(warns)}<p class="small">{kit.prose(note)}</p></div>'
                          for warns, note in map(kit.marked, rep.get("notes") or []))
        cards.append(
            f'<li class="rep"><div class="rowf">{kit.verdict_pill(verdict.get("level"))}{name}</div>{warned}'
            f'<p class="measure">{e(verdict.get("text") or "")}</p>'
            f'<p class="small sub measure">{kit.prose(rep["plain"])}</p>'
            f'<div class="rowf"><a class="btn primary" href="{e(href)}">See the report</a></div></li>')
    cards.append(far_card)
    past = "".join(_investigation(inv, link) for inv in view["investigations"])
    damaged = view.get("hunt_unreadable")
    lost = f'<p class="small measure">{kit.prose(damaged)}.</p>' if damaged else ""
    listed = f'<ul class="invs">{past}</ul>' if past else ""
    earlier = (f'<div class="stack gap-3"><h3 class="h3">Investigations</h3>'
               f'<p class="small sub measure">What an agent was asked to find, newest first, with the reports '
               f'each one filed.</p>{lost}{listed}</div>' if past or lost else "")
    return (f'<section class="stack gap-5" aria-labelledby="reps-h"><div class="stack gap-3">'
            f'<h2 class="h2" id="reps-h">Reports</h2><ul class="reps">{"".join(cards)}</ul></div>{earlier}</section>')


def _investigation(inv: dict[str, Any], link: Link) -> str:
    n = inv.get("n")
    state = "open now" if inv["current"] and inv["status"] == "open" else inv["status"]
    head = (f'<p class="inv-h"><b>{e("#" + str(n) if n else "An earlier one")}</b>'
            f'<span class="small sub">{e(inv["when"])} · {e(state)}</span></p>')
    question = f'<p>{e(inv["question"])}</p>' if inv["question"] else ""
    did = f'<p class="small sub">{kit.prose(inv["plain"])}</p>'
    came = f'<p class="small">{e(inv["conclusion"])}</p>' if inv.get("conclusion") else ""
    opens = []
    # Its own page first: the agent's answer, or the rounds of one without.
    own = link("answer-of", n=n) if n else None
    if own:
        opens.append(f'<a href="{e(own)}" aria-label="Investigation {e(n)}: {e(inv["page"])}">{e(inv["page"])}</a>')
    for k in inv["reports"] if n else ():
        href = link("hunt-report", n=n, k=k)
        if href:
            opens.append(f'<a href="{e(href)}" aria-label="Investigation {e(n)}, report {k}">Report {k}</a>')
    filed = f'<p class="inv-r small">{"".join(opens)}</p>' if opens else ""
    lost = ""
    if inv["unread"]:
        which = ", ".join(str(k) for k in inv["unread"])
        lost = (f'<p class="small sub">Report {e(which)} is there and does not read.</p>' if len(inv["unread"]) == 1
                else f'<p class="small sub">Reports {e(which)} are there and do not read.</p>')
    return f'<li class="inv">{head}{question}{did}{came}{filed}{lost}</li>'


def _behind(pairs: Sequence[tuple[str, str]]) -> str:
    """The CLI's own words behind a row: which command says it, and what."""
    return "".join(f'<p class="says"><span class="who">{e(who)}</span> {kit.prose(said)}</p>' for who, said in pairs)


def _repo_read(view: dict[str, Any]) -> str:
    """When `scan` read the repository, where the server keeps that reading
    between pages (#931), as `ready.read` says it."""
    said = view.get("repo_read")
    return f" {kit.prose(said)}" if said else ""


def _settings(view: dict[str, Any], launches: Sequence[tuple[str, str]] = (),
              limit: dict[str, Any] | None = None) -> str:
    """The fold: where the number of launches beside the button starts and
    the commands the button runs (`launches`), every setting the page reads,
    then what `echolot` prints behind the sentences the page says in its own
    words. All but the time limit (`limit`, `limit_page.setting`) is
    read-only."""
    rows = list(launches or ())
    for row in [*view["settings"], *view["behind"]]:
        more = "".join(f'<pre class="yaml" tabindex="0">{e(text)}</pre>' if "\n" in text
                       else f"<p>{kit.prose(text)}</p>" for text in row.get("more") or ())
        if limit and row["label"] == "Time limit":
            # The field stands in place of the line to edit; a reason not to
            # change the file stands before it.
            more = limit["html"] + (more if limit.get("keep") else "")
        each = ""
        if row.get("each"):
            items = "".join(
                "<li>" + (f'<b>{e(t["title"])}</b> ' if t.get("title") else "") + f'<code>{e(t["id"])}</code> '
                + (f'<span>{e(t["numbers"])}</span> ' if t.get("numbers") else "")
                + f'<span class="sub">{e(t["source"])}</span></li>' for t in row["each"])
            each = kit.fold("Each threshold", f'<ul class="each">{items}</ul>')
        said = f'<p>{kit.prose(row["text"])}</p>' if row.get("text") else ""
        rows.append((row["label"], f'{said}{more}{each}{_behind(row.get("behind") or ())}'))
    one = ""
    if limit and not limit.get("keep"):
        one = " but the time limit, in the one line of <code>echolot.yml</code> that holds it"
    intro = ('<p class="small sub measure">What this page reads, and what <code>echolot</code> and '
             f'<code>echolot scan</code> say behind each line. Nothing here is changed from the page{one}: '
             'the values live in <code>echolot.yml</code>.</p>')
    folder = f'<p class="small sub">Read from <code>{e(view["project"])}</code>.{_repo_read(view)}</p>'
    return ('<div class="start-set"><details class="tg big" id="settings"><summary>' + kit.TW
            + f'<span>All settings</span></summary><div class="tg-b">{intro}{kit.pairs(rows, "props settings")}'
            f'{folder}</div></details></div>')


def render(view: dict[str, Any], link: Link, steps: Steps = (), check: dict[str, Any] | None = None,
           setup: dict[str, Any] | None = None, limit: dict[str, Any] | None = None,
           dig_html: str = "", far_html: str = "", far_card: str = "") -> str:
    """The start page for one reading of the project (`ready.read`).

    `check` is the button and the last run (`check.view`), for a server that
    takes a press. Without it the page reads only, and the next step is a
    command to copy.

    `setup` is the part that sets a project up, already drawn
    (`setup_page.parts`): what stands in place of the button and the next
    step, or in front of them, with its own styles and script.

    `limit` is the time limit under "All settings", already drawn
    (`limit_page.setting`), for a server that takes a press of it.

    `dig_html` says that an agent the page started is at work, or left its
    investigation open (`dig_page.on_start`): it stands first, above the
    button, and in place of the next step, which would be about that
    investigation too.

    `far_html` is the fold that reads recordings from a folder elsewhere
    (`elsewhere_page.on_start`), under the button, and `far_card` the report
    they made, last in the list of reports (#479).
    """
    name = view.get("name")
    step = view["next"]
    head = (f'<div class="start-head stack gap-3"><h1 class="h1">Let\'s see how fast {kit.heading(name or "your app")} is</h1>'
            '<p class="lead">echolot opens the app on your phone a few times, records what happens inside and '
            'tells you in plain words what is fine and what needs attention. Nothing in your code changes.</p></div>')
    launches: list[tuple[str, str]] = []
    going = False
    if check is not None and link("check"):
        going = bool(check["run"]) and check["run"]["status"] == "running"
        launches = [row for row in (_launches(check["offer"]), _commands(check["offer"])) if row]
        # The button takes the step a person would take by hand, so that
        # step is not said twice. A step that is not the button's (set the
        # project up, write a config) keeps its place, after the button.
        body = (_check(check, step, link, far_html)
                + ("" if "what" in step or dig_html else _next(step, red=False)))
    else:
        body = _next(step)
    css, js, lead = CSS, JS, True
    if setup:
        going = going or bool(setup.get("going"))
        # Where setup has the screen's one next step, Refresh is not it.
        lead = not setup.get("instead")
        body = setup.get("instead") or (setup.get("before") or "") + body
        css, js = CSS + tuple(setup.get("css") or ()), JS + tuple(setup.get("js") or ())
    if limit:
        css += tuple(limit.get("css") or ())
        js += tuple(limit.get("js") or ())
    if far_html or far_card:
        css += ("elsewhere.css",)
    body = f'<div class="start-body stack gap-6">{dig_html}{body}{_reports(view, link, far_card)}</div>'
    main = (f'<main><div class="wide start">{head}{_ready(view, link("anew") or link("start") or "", lead)}{body}'
            f'{_settings(view, launches, limit)}</div></main>')
    page = f'<div class="page no-dock">{kit.topbar([name, view.get("scenario")], steps)}{main}</div>'
    return kit.document("echolot" + (f": {name}" if name else ""), page, css=css, js=js, policy=kit.SERVED,
                        head_html=_REFRESH if going else "")


def again(choice: dict[str, Any] | None, why: str | None, hint: str, link: Link, hunt: Any,
          running: str | None = None, primary: bool = True) -> str:
    """The button for the answer's page, in the place that page keeps for it:
    Check again, which records the app once more and sets the new report
    against the investigation's first; with `hunt` None, the comparison's
    page, where it sets it against the report before it, as the start
    page's button does. `why` is why it cannot run now, and `running` what
    to say while a check runs already. Not `primary` where another button
    on the page is the next step."""
    action, home = link("check"), link("start")
    if not action or choice is None:
        return ""
    if running:
        where = f'<a class="btn line" href="{e(home)}">See how far it is</a>' if home else ""
        return f'<p class="small sub" role="status">{kit.prose(running)}</p>{where}'
    said = why or hint
    against = f'<input type="hidden" name="hunt" value="{e(hunt)}">' if hunt is not None else ""
    return (f'<form method="post" action="{e(action)}" class="rowf go">'
            f'<input type="hidden" name="what" value="{e("record:" + choice["name"])}">{against}'
            f'<button type="submit" class="btn {"primary" if primary else "line"}"{" disabled" if why else ""}>'
            "Check again</button>"
            f'<p class="small sub go-hint">{kit.prose(said)}</p></form>')


def notice(title: str, text: str, back: str | None = None, steps: Steps = ()) -> str:
    """A page that has one thing to say: there is no such page, nothing to
    show on it yet, or a press that started nothing. `text` is prose, with
    names in backticks."""
    way = f'<div class="rowf"><a class="btn line" href="{e(back)}">Back to the start</a></div>' if back else ""
    main = (f'<main><div class="col"><div class="tile stack gap-5"><div class="stack gap-3"><h1 class="h1">{kit.heading(title)}</h1>'
            f'<p class="lead">{kit.prose(text)}</p></div>{way}</div></div></main>')
    return kit.document(f"echolot: {title}", f'<div class="page no-dock">{kit.topbar([], steps)}{main}</div>',
                        css=CSS, js=JS, policy=kit.SERVED)
