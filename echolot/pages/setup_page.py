"""The part of the start page that sets a project up: "What do you want to
check?", the time limit, what a press writes, and **Set it up**.

It is drawn from `echolot.project_setup.view` and judges nothing: every state
and every sentence is in that reading. `parts` hands the start page what to
put where: a block that stands in place of the button and the next step (the
question while there is no config, the list while setup is under way), or a
block before them (why the page cannot set this project up, the lines to add
to a config that names no scenario, a setup that ended badly, what comes
before the first check).

The press is a form, and the page of a setup under way refreshes itself, so
every step works with script switched off. With script on the list is redrawn
in place by the start page's own script, and a second click sends nothing.
"""

from __future__ import annotations

from typing import Any, Sequence

from . import kit, start_page
from .i18n import Html, localised, markup, t
from .kit import e

CSS = ("setup.css",)
JS = ("setup.js",)



def _copy(ident: str, command: str) -> str:
    """A command to copy, each word kept whole where it fits."""
    words = " ".join(f'<span class="w">{e(word)}</span>' for word in command.split(" "))
    return (f'<div class="command"><code id="{e(ident)}" tabindex="0">{words}</code>'
            f'<button type="button" class="btn line needs-js" data-setup-copy="{e(ident)}">{e(t("kit.copy"))}</button>'
            '<span class="vh" role="status"></span></div>')


def _other(other: dict[str, Any]) -> str:
    """Anything but the launch: one plain sentence, and the command to copy.
    It stands under the button, after the page's own way."""
    command = _copy("setup-agent", other["command"]) if other.get("command") else ""
    how = f'<p class="small sub measure">{kit.prose(other["how"])}</p>' if other.get("how") else ""
    return (f'<div class="stack gap-2 other" id="setup-other"><p class="small sub measure">{kit.prose(other["text"])}</p>'
            f'{command}{how}</div>')


def _says(pairs: Sequence[tuple[str, str]]) -> str:
    """The CLI's own words under a sentence of the page's. "says" after the
    command: a line that begins with a class name read as a command to run,
    `echolot scan FeedBenchmark`, which is none (#817)."""
    out = []
    for who, said in pairs:
        if said:
            whom = Html(f'<span class="who">{e(who)}</span>')
            out.append(f'<p class="says small sub">{markup("setup.says", who=whom, said=Html(kit.prose(said)))}</p>')
    return "".join(out)


# Over the text of each answer, where there are two: which it is. Where the
# browser hides the other's (`setup.css`), it hides these too.
FOR = {"benchmark": "setup.for.benchmark", "launch": "setup.for.launch"}


def _texts(choices: Sequence[dict[str, Any]]) -> str:
    """The text of `echolot.yml` a press writes: one, or one for each answer,
    the one of the answer that is chosen shown and, where the browser can
    tell, the other hidden. With styles off both stand, each under its name."""
    if len(choices) == 1:
        return f'<pre class="yaml" tabindex="0" aria-labelledby="setup-yaml-h">{e(choices[0]["config"])}</pre>'
    return "".join(
        f'<div class="for stack gap-2" data-for="{e(c["name"])}"><p class="small sub for-h">{e(t(FOR[c["name"]]) if c["name"] in FOR else c["title"])}'
        f'</p><pre class="yaml" tabindex="0" aria-labelledby="setup-yaml-h">{e(c["config"])}</pre></div>'
        for c in choices)


def _writes(found: dict[str, Any]) -> str:
    """The fold: every file a press writes, by what it is for, and the text
    of the config."""
    groups = []
    for group in found["writes"]:
        files = "".join(f'<li><code>{e(path)}</code>' + (f' <span class="sub">{e(note)}</span>' if note else "") + "</li>"
                        for path, note in group["files"])
        groups.append(f'<li><p>{kit.prose(group["title"])}</p><ul class="files">{files}</ul></li>')
    same = markup("setup.writes.same_init" if found["init"] else "setup.writes.same")
    which = " " + t("setup.writes.which") if len(found["choices"]) > 1 else ""
    body = (f'<p class="small measure">{markup("setup.writes.new")}</p>'
            f'<ol class="writes small">{"".join(groups)}</ol>'
            f'<p class="small measure" id="setup-yaml-h">{markup("setup.writes.text")}{e(which)}</p>'
            f'{_texts(found["choices"])}'
            f'<p class="small sub measure">{same}</p>')
    return (f'<details class="tg" id="setup-writes"><summary>{kit.TW}<span>{e(t("setup.writes.title"))}</span></summary>'
            f'<div class="tg-b">{body}</div></details>')


def _offer(found: dict[str, Any], action: str, icon: str | None = None) -> str:
    """The question with its answers, the app, the limit and the line beside
    the button: one form, each a line. The button is the start page's
    primary one, in its head, and sends this form (`form="setup-form"`).
    The app opens with its mark (`kit.app_mark`): the icon at `icon`, where
    an earlier setup wrote one, else the first letter of its id.

    What explains them at length is in the drawer More opens beside the
    question (#1504): whether the app is yours, what the limit does, what a
    press writes, and the way an agent sets up anything else."""
    cards = "".join(
        f'<label class="opt"><input type="radio" name="what" value="{e(c["name"])}"{" checked" if c["checked"] else ""}>'
        f'<span class="rd"></span><span class="opt-t">{e(c["title"])}</span>'
        f'<span class="opt-d">{kit.prose(c["text"])}</span></label>' for c in found["choices"])
    key = "setup.app.found" + ("_in" if found.get("script") else "") + ("_variant" if found.get("variant") else "")
    found_it = markup(key, package=found["package"], script=found.get("script") or "", variant=found.get("variant") or "")
    where = found.get("script") or ""
    app = (f'<div class="found" id="setup-app">{kit.app_mark(found["package"], icon)}'
           f'<p class="small"><b>{e(found["package"])}</b>' + (f' <code>{e(where)}</code>' if where else "")
           + '</p></div>')
    low, high = found["limit"]
    limit = (f'<label class="field" for="limit">{e(t("limit.before"))} '
             '<input type="text" inputmode="decimal" maxlength="6" id="limit" name="limit" autocomplete="off" '
             f'aria-describedby="limit-h"> {e(t("limit.seconds"))}</label>')
    button = f'<div class="rowf go"><p class="small sub go-hint" id="setup-hint">{kit.prose(found["hint"])}</p></div>'
    more = kit.drawer("setup", t("setup.more.title"), (
        f'<div class="stack gap-2" id="setup-mine"><p class="measure"><b>{e(t("setup.app.lead"))}</b> {found_it}</p>'
        f'{_says(found["noted"])}'
        + (f'<p class="small sub measure" id="setup-benchmark">{kit.prose(found["benchmark"])}</p>'
           if found.get("benchmark") else "") + '</div>'
        f'<p class="small sub measure" id="limit-h">{e(t("setup.limit.hint", low=f"{low:g}", high=f"{high:g}"))}</p>'
        f'{_writes(found)}{_other(found["other"])}'))
    return (f'<section class="stack gap-4" id="setup" aria-labelledby="q-what">'
            f'<form method="post" action="{e(action)}" id="setup-form" class="stack gap-4">'
            f'<div class="stack gap-3"><div class="rd-head"><h2 class="h2" id="q-what">{e(t("start.choices"))}</h2>'
            f'{more}</div><div class="opts" role="radiogroup" aria-labelledby="q-what">{cards}</div></div>'
            f'{app}{limit}{button}</form></section>')


def _cannot(found: dict[str, Any]) -> str:
    """Why this project cannot be set up from the page: a sentence of the
    page's, `scan`'s own words under it, and where the agent's path is."""
    # With no app in the folder there is nothing for an agent to set up here
    # either: the sentence above says where to start instead (#556).
    way = (t("setup.cannot.exists") if found.get("exists") else "" if found.get("no_app") else
           t("setup.cannot.agent", next=t("start.next")))
    return ('<section class="stack gap-3" id="setup" aria-labelledby="setup-h">'
            f'<h2 class="h2" id="setup-h">{e(t("setup.cannot.title"))}</h2>'
            f'<div class="callout" id="setup-cannot">{kit.icon("grey")}<div class="stack gap-2">'
            f'<p class="measure"><b>{e(t("setup.cannot.lead"))}</b> {kit.prose(found["plain"])}</p>'
            f'{_says(found["says"])}' + (f'<p class="small sub measure">{e(way)}</p>' if way else "")
            + '</div></div></section>')


def _by_hand(found: dict[str, Any]) -> str:
    """A config with no scenario: the lines that make the launch its
    scenario, for a person to add."""
    more = ""
    if found["sections"]:
        named = Html(t("setup.by_hand.and").join(f"<code>{e(key)}</code>" for key in found["sections"]))
        more = " " + markup("setup.by_hand.missing_some" if len(found["sections"]) > 1 else "setup.by_hand.missing_one",
                            named=named)
    return (f'<section class="stack gap-3" id="setup" aria-labelledby="q-what"><h2 class="h2" id="q-what">'
            f'{e(t("start.choices"))}</h2>'
            f'<p class="measure" id="setup-by-hand">{markup("setup.by_hand.text")}{more}</p>'
            f'<pre class="yaml" id="setup-lines" tabindex="0">{e(found["lines"])}</pre>'
            '<div class="rowf"><button type="button" class="btn line needs-js" data-setup-copy="setup-lines">'
            f'{e(t("setup.by_hand.copy"))}</button><span class="vh" role="status"></span>'
            f'<span class="small sub">{e(t("setup.by_hand.then", refresh=t("start.refresh")))}</span></div>'
            f'{_other(found["other"])}</section>')


def _running(found: dict[str, Any], poll: str | None) -> str:
    """A setup under way: both rows from the start. The ids are the ones the
    start page's script keeps a run current by."""
    rows = (f'<ol class="run" id="run-rows" aria-label="{e(t("setup.steps_label"))}">'
            f'{start_page.run_rows(found["rows"])}</ol>')
    return ('<section class="stack gap-3" id="setup" aria-labelledby="setup-h">'
            f'<h2 class="h2" id="setup-h">{e(t("setup.running"))}</h2>'
            '<div class="stack gap-3" id="run" data-state="running"' + (f' data-poll="{e(poll)}"' if poll else "")
            + f'>{rows}<p class="small sub measure" id="run-note">{kit.prose(found["note"])}</p>'
            f'<p class="vh" role="status" id="run-said">{e(found["words"])}</p></div></section>')


def _ended(found: dict[str, Any]) -> str:
    """A setup that ended badly: what was written, and what `init` said."""
    rows = f'<ol class="run" aria-label="{e(t("setup.steps_label"))}">{start_page.run_rows(found["rows"])}</ol>'
    return (f'<section class="stack gap-3" id="setup" aria-label="{e(t("setup.running"))}" data-state="{e(found["status"])}">'
            f'{rows}'
            f'<p class="measure" id="setup-end"><b>{e(found["title"])}</b> {kit.prose(found["text"])}</p>'
            f'{start_page._said(found["said"])}<p class="small sub measure">{kit.prose(found["todo"])}</p></section>')


# The one line the note before the first check keeps on the page, by the
# message of the whole note (`project_setup`): More opens the rest.
_FIRST_LINE = {"project_setup.first.on_phone": "setup.first.line.on_phone",
               "project_setup.first.install": "setup.first.line.install",
               "project_setup.first.unsigned": "setup.first.line.unsigned",
               "project_setup.first.profileable": "setup.first.line.profileable",
               "project_setup.first.reinstall": "setup.first.line.reinstall",
               "project_setup.first.app": "setup.first.line.app"}
# The notes whose line is the App row's step (#1668): the Check card's line
# beside its button need not point at that row again (#1706).
_APP_STEP = frozenset({"project_setup.first.profileable", "project_setup.first.reinstall", "project_setup.first.app"})


def _first(text: str, key: str | None = None) -> str:
    """What comes before the first check: a note beside the page, not a step
    of it. One line of it stays (`key` names the whole note's message), and
    More opens the whole note in a drawer."""
    title = t("setup.first.title")
    line = t(_FIRST_LINE[key]) if key in _FIRST_LINE else title
    more = kit.drawer("first", title, f"<p>{kit.prose(text)}</p>")
    return (f'<aside class="callout" id="setup-first">{kit.icon("yellow")}<p class="small">{e(line)} {more}</p>'
            '</aside>')


def parts(found: dict[str, Any] | None, link: start_page.Link, icon: str | None = None) -> dict[str, Any] | None:
    """What the start page puts where, for one reading of the setup: `instead`
    stands in place of the button and the next step, `before` goes in front
    of them, `going` says the page shows something under way, `state` is the
    setup's (`offer` while its form waits for a press), and `css` and `js`
    are this part's own files, and `app_step` says the note before the first
    check names the App row's step. None where there is nothing to draw. `icon` is
    the address of the app's icon, where setup wrote one (`ui._icon`)."""
    action = link("setup")
    if found is None or not action:
        return None
    first_key = getattr(found.get("first"), "key", None)
    found = localised(found)
    kind = found.get("state")
    out: dict[str, Any] = {"css": CSS, "js": JS, "instead": None, "before": "", "going": False, "state": kind,
                           "app_step": first_key in _APP_STEP}
    if kind == "offer":
        out["instead"] = _offer(found, action, icon)
    elif kind == "running":
        out.update(instead=_running(found, link("setup-state")), going=True)
    elif kind == "cannot":
        out["before"] = _cannot(found)
    elif kind == "by-hand":
        out["before"] = _by_hand(found)
    elif kind == "ended":
        out["before"] = _ended(found)
    if found.get("first"):
        out["before"] += _first(found["first"], first_key)
    return out if out["instead"] or out["before"] else None


def progress(found: dict[str, Any] | None) -> str:
    """What the page of a setup under way asks for: its rows as they stand
    now, in the shape the start page's script reads a run in."""
    return start_page.progress(found)
