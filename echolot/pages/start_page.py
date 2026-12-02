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


def progress(found: dict[str, Any] | None) -> str:
    """What a page that shows a run asks for while it runs: the rows as they
    stand now, and whether it is still running. A piece of markup, not a page:
    `start.js` puts the rows where the old ones are."""
    status = (found or {}).get("status") or "none"
    rows = run_rows((found or {}).get("rows") or ())
    return (f'<div id="run-now" data-state="{e(status)}" data-said="{e(_plain((found or {}).get("words")))}">'
            f'<ol>{rows}</ol></div>')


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
    field holds the folder already (`check.kept_round`)."""
    n = kept["n"]
    said = (f'The {"recording" if n == 1 else f"{n} recordings"} the round made before it failed '
            f'{"is" if n == 1 else "are"} kept in <code>{e(kept["folder"])}</code>.')
    if far:
        said += (f' <a class="lnk" href="#elsewhere">Analyse trace files</a>, below, reads '
                 f'{"it" if n == 1 else "them"}: the folder is filled in.')
    return f'<p class="small sub measure" id="run-kept">{said}</p>'


def _run(run: dict[str, Any], link: Link) -> str:
    """The last run: while it goes, Stop and the list that ticks itself; once
    it ended, the list as it stood and what the page says of the end."""
    going = run["status"] == "running"
    rows = f'<ol class="run" id="run-rows" aria-label="The check, step by step">{run_rows(run["rows"])}</ol>'
    if going:
        stop = link("check-stop")
        button = (f'<form method="post" action="{e(stop)}" class="rowf"><button type="submit" class="btn line press"'
                  f'{" disabled" if run["stopping"] else ""}>Stop</button></form>' if stop else "")
        poll = link("check-state")
        note = f'<p class="small sub measure" id="run-note">{kit.prose(run["note"])}</p>'
        return ('<div class="stack gap-3" id="run" data-state="running"'
                + (f' data-poll="{e(poll)}"' if poll else "") + f'>{button}{bar(run["rows"])}{rows}{note}'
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


def _card(c: dict[str, Any], frozen: bool) -> str:
    """One scenario's card: its name, or what it measures in words with the
    name under that; the mark of the one to start with; and the sentence
    that says what it measures and where it stands."""
    start = ' <span class="opt-start">Start here</span>' if c.get("start") else ""
    named = f'<span class="opt-n"><code>{e(c["name"])}</code></span>' if c.get("title") else ""
    return (f'<label class="opt"><input type="radio" name="what" form="check-form" value="{e(c["do"] + ":" + c["name"])}"'
            f'{" checked" if c["chosen"] else ""}{" disabled" if frozen else ""}><span class="rd"></span>'
            f'<span class="opt-t">{e(c.get("title") or c["name"])}{start}</span>{named}'
            f'<span class="opt-d">{kit.prose(c["text"])}</span></label>')


def _choices(offer: dict[str, Any], frozen: bool) -> str:
    """One card per scenario of the config, when it names several. A radio:
    the one the page is about is chosen."""
    cards = "".join(_card(c, frozen) for c in offer["choices"])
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
    press, with script or without; the server checks it again
    (`check.asked`). It starts at the chosen scenario's number. None of the
    choices records launches echolot counts (a macrobenchmark's test decides
    how many it takes): no field. With several, the script hides it for a
    choice that takes none, and the server ignores it there (#1331)."""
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
