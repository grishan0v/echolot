"""Recordings made elsewhere, on the pages of `echolot ui` (#479): the fold
on the start page that asks for a folder, the screen that says what the folder
holds before anything is read, and the card of the report they make.

Drawn from `echolot.elsewhere`, which judges: every sentence here is one it
says. Every press is a form, so it all works with script switched off.
"""

from __future__ import annotations

from typing import Any, Callable, Sequence

from . import kit
from .i18n import t
from .kit import e
from .start_page import CSS as START_CSS
from .start_page import JS as START_JS

CSS = START_CSS + ("elsewhere.css",)
JS = START_JS

Link = Callable[..., "str | None"]


def field(action: str, value: str = "", frozen: bool = False, label: str | None = None) -> str:
    """The folder as text, and the press that looks in it. Nothing is read
    by looking: the next screen says what is there. `frozen` while a check
    runs: both are off, and a line beside them says until when: the page
    is drawn anew once it ends."""
    off = " disabled" if frozen else ""
    wait = f'<p class="small sub far-wait" id="far-wait">{e(t("elsewhere.waits"))}</p>' if frozen else ""
    label = label or t("elsewhere.look")
    return (f'<form method="post" action="{e(action)}" class="far-form">'
            f'<label class="far-label" for="far-path">{e(t("elsewhere.folder_label"))}</label>'
            f'<div class="rowf far-row"><input type="text" id="far-path" name="folder" value="{e(value)}" '
            'autocomplete="off" autocapitalize="off" spellcheck="false" inputmode="url" '
            f'placeholder="{e(t("elsewhere.placeholder"))}" aria-describedby="far-h{" far-wait" if frozen else ""}"{off}>'
            f'<button type="submit" class="btn line"{off}>{e(label)}</button>{wait}</div></form>')


def on_start(action: str, frozen: bool, folder: str = "") -> str:
    """The fold on the start page, under the button: open, with the folder in
    its field, where the last check's round kept recordings there."""
    said = f'<p class="small sub measure" id="far-h">{e(t("elsewhere.lead"))}</p>'
    return ('<div class="far" id="elsewhere">'
            + kit.fold(t("elsewhere.title"), said + field(action, value=folder, frozen=frozen), opened=bool(folder))
            + "</div>")


def _groups(view: dict[str, Any]) -> str:
    groups = view["groups"]
    if len(groups) == 1:
        g = groups[0]
        return (f'<input type="hidden" name="group" value="{e(g["key"])}">'
                f'<p class="measure">{kit.prose(g["text"])}</p>')
    cards = "".join(
        f'<label class="opt"><input type="radio" name="group" value="{e(g["key"])}"'
        f'{" checked" if g["key"] == view["group"] else ""}><span class="rd"></span>'
        f'<span class="opt-t">{e(g["title"])}</span><span class="opt-d">{kit.prose(g["text"])}</span></label>'
        for g in groups)
    return (f'<div class="stack gap-3"><h2 class="h2" id="far-which">{e(t("elsewhere.which"))}</h2>'
            f'<div class="opts" role="radiogroup" aria-labelledby="far-which">{cards}</div></div>')


def _scenarios(view: dict[str, Any]) -> str:
    names = view["scenarios"]
    if len(names) <= 1:
        value = names[0] if names else ""
        return (f'<input type="hidden" name="scenario" value="{e(value)}">' if value else "")
    cards = "".join(
        f'<label class="opt"><input type="radio" name="scenario" value="{e(name)}"'
        f'{" checked" if name == view["scenario"] else ""}><span class="rd"></span>'
        f'<span class="opt-t">{e(name)}</span><span class="opt-d">{e(t("elsewhere.window_one"))}</span></label>'
        for name in names)
    return (f'<div class="stack gap-3"><h2 class="h2" id="far-window">{e(t("elsewhere.window"))}</h2>'
            f'<p class="small sub measure">{e(t("elsewhere.window_lead"))}</p>'
            f'<div class="opts" role="radiogroup" aria-labelledby="far-window">{cards}</div></div>')


def _inside(view: dict[str, Any]) -> str:
    """The folders inside one that holds no recordings, where some do: each
    a press that looks in it."""
    if not view.get("inside"):
        return ""
    items = "".join(
        f'<li><form method="post" action="{e(view["look"])}" class="rowf">'
        f'<input type="hidden" name="folder" value="{e(path)}">'
        f'<button type="submit" class="btn line">{e(name)}</button>'
        f'<span class="small sub">{e(count)}</span></form></li>'
        for name, path, count in view["inside"])
    return f'<ul class="far-inside stack gap-2" aria-label="{e(t("elsewhere.inside"))}">{items}</ul>'


def look(view: dict[str, Any], link: Link, steps: Sequence[tuple[str, str | None, bool]] = ()) -> str:
    """The screen a look draws: what the folder holds and, where it holds
    recordings, the press that reads them. `view` is `ui._look`'s, from
    `echolot.elsewhere`."""
    home = link("start")
    back = f'<a class="btn quiet" href="{e(home)}">{e(t("notice.back"))}</a>' if home else ""
    parts = [f'<div class="stack gap-3"><h1 class="h1">{e(t("elsewhere.page_title"))}</h1>'
             f'<p class="lead">{kit.prose(view["summary"])}</p></div>']
    if view.get("groups") and view.get("action"):
        why = view.get("why")
        said = why or view["hint"]
        status = ' role="status"' if why else ""
        command = (kit.fold(t("start.commands.label"), f'<p>{e(t("elsewhere.runs"))}</p>'
                            f'<pre class="yaml" tabindex="0">{e(view["command"])}</pre>') if view.get("command")
                   else "")
        parts.append(
            f'<form method="post" action="{e(view["action"])}" class="stack gap-5" id="far-read">'
            f'<input type="hidden" name="folder" value="{e(view["path"])}">'
            f'{_groups(view)}{_scenarios(view)}'
            f'<p class="measure">{kit.prose(view["whose"])}</p>'
            f'<div class="rowf go"><button type="submit" class="btn primary press"{" disabled" if why else ""}>'
            f'{e(t("elsewhere.read"))}</button>{back}<p class="small sub go-hint"{status}>'
            f'{kit.prose(said)}</p></div></form>{command}')
    else:
        parts.append(_inside(view))
        if back:
            parts.append(f'<div class="rowf">{back}</div>')
    if view.get("look"):
        parts.append(f'<div class="stack gap-3"><h2 class="h2">{e(t("elsewhere.another"))}</h2>'
                     + field(view["look"], view.get("typed") or "", label=t("elsewhere.look_in_it")) + "</div>")
    main = f'<main><div class="col stack gap-6 sheet">{"".join(parts)}</div></main>'
    return kit.document(f'echolot: {t("elsewhere.page_title")}',
                        f'<div class="page no-dock">{kit.topbar([], steps)}{main}</div>',
                        css=CSS, js=JS, policy=kit.SERVED)


def card(latest: dict[str, Any] | None, link: Link) -> str:
    """The report of recordings from elsewhere, in the start page's list."""
    if not latest:
        return ""
    href = link("elsewhere-report")
    name = f'<span class="small sub">{e(t("elsewhere.card"))}</span>'
    verdict = latest.get("verdict")
    if verdict is None or not href:
        return (f'<li class="rep empty"><p class="sub"><b>{e(t("elsewhere.card"))}</b> {kit.prose(latest["plain"])}</p>'
                '</li>')
    return (f'<li class="rep"><div class="rowf">{kit.verdict_pill(verdict.get("level"))}{name}</div>'
            f'<p class="measure">{e(verdict.get("text") or "")}</p>'
            f'<p class="small sub measure">{kit.prose(latest["plain"])}</p>'
            f'<div class="rowf"><a class="btn line" href="{e(href)}">{e(t("start.see_report"))}</a></div></li>')
