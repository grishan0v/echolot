"""The time limit as `echolot ui` sets it (`echolot.time_limit`): the sentence
with a field in it, beside the report's verdict and under "All settings",
with the line of `echolot.yml` a press changes; why the page leaves the file
to the person and which line to edit, where it does; and, while the
report is one made with another limit, that it is, with the button that
reads the recordings again.

Drawn from `time_limit.view`, it judges nothing. The field and the button
are forms, so both work with script switched off; the one script opens "All
settings" when a press sends the browser back to the limit inside it. A
report written to disk has none of this: a file cannot change a config.
"""

from __future__ import annotations

from typing import Any, Callable

from .. import plain
from ..words import Figure
from . import i18n, kit
from .i18n import Html, markup, t
from .kit import e

CSS = ("limit.css",)
JS = ("limit.js",)
ID = "time-limit"

Link = Callable[..., "str | None"]


def _does(found: dict[str, Any]) -> str:
    """What a press writes, in a sentence: the one line it changes or adds."""
    line, under = found.get("line"), found.get("under") or "scenario"
    if found.get("kind") == "insert":
        return t("limit.does.insert", under=under, line=line)
    return t("limit.does.change", under=under, line=line)


def _field(found: dict[str, Any], action: str, back: str) -> str:
    """The sentence with the field, as on the page that sets a project up, the
    limit in force in it, and the button: one form."""
    low, high = found["range"]
    # The limit in force as the page's language writes a number, "1,5" in
    # Russian; either sign reads back (`project_setup.limit_ms`, #1655).
    value = f' value="{e(i18n.decimal(found["seconds"]))}"' if found.get("seconds") else ""
    scenario = (f'<input type="hidden" name="scenario" value="{e(found["scenario"])}">'
                if found.get("scenario") else "")
    # The bounds as the page's language writes a number: "0,1" in Russian.
    hint = t("limit.range_off" if found.get("off", True) else "limit.range",
             low=Figure(f"{low:g}"), high=Figure(f"{high:g}"))
    return (f'<form method="post" action="{e(action)}" class="lim-form" id="{ID}-form">'
            f'<input type="hidden" name="seen" value="{e(found["seen"])}">'
            f'<input type="hidden" name="rest" value="{e(found["rest"])}">'
            f'<input type="hidden" name="back" value="{e(back)}">{scenario}'
            f'<div class="lim-row"><label class="lim-field" for="{ID}-in">{e(t("limit.before"))} '
            f'<span class="lim-in"><input type="text" inputmode="decimal" maxlength="6" id="{ID}-in" name="limit"{value} '
            f'autocomplete="off" aria-describedby="{ID}-h"> {e(t("limit.seconds"))}</span></label>'
            f'<button type="submit" class="btn line">{e(t("limit.set"))}</button></div>'
            f'<p class="small sub measure" id="{ID}-h">{e(hint)} {kit.prose(_does(found))}</p>'
            '</form>')


def _behind(found: dict[str, Any], link: Link, look: str) -> str:
    """The report is one made with another limit: a sentence, and the press
    that reads the recordings again."""
    behind = found.get("behind")
    if not behind:
        return ""
    was = t("limit.was.none") if behind["was"] is None else t("limit.was.some", limit=plain.hum_limit(behind["was"]))
    text = f'<b>{e(t("limit.behind.lead", was=was))}</b> {e(t("limit.behind.text"))}'
    action = link("check")
    press = ""
    if action and behind.get("n") and behind.get("what"):
        why = behind.get("why")
        status = ' role="status"' if why else ""
        press = (f'<form method="post" action="{e(action)}" class="rowf lim-go">'
                 f'<input type="hidden" name="what" value="{e(behind["what"])}">'
                 '<input type="hidden" name="again" value="1">'
                 f'<button type="submit" class="btn {look}"{" disabled" if why else ""}>{e(t("limit.again"))}</button>'
                 f'<p class="small sub lim-hint"{status}>{kit.prose(i18n.said(why or behind["hint"]))}</p></form>')
    elif not behind.get("n"):
        text += " " + e(t("limit.behind.none"))
    return (f'<div class="callout lim-was" id="{ID}-was">{kit.icon("grey")}<div class="stack gap-3">'
            f'<p class="small">{text}</p>{press}</div></div>')


def beside(found: dict[str, Any] | None, link: Link) -> dict[str, Any] | None:
    """What stands beside the verdict of a report the server shows: the field,
    or why the page changes nothing, in one quiet sentence with the line to
    edit; and whether the report is one made with another limit. None where
    the page has nothing to say of the limit, and `css` is the part's own.
    `now` is the config's limit and `behind` whether the report was made
    with another, for the tile the part stands in."""
    action = link("limit")
    if found is None or not action:
        return None
    if found["can"]:
        body = _field(found, action, "report")
    else:
        where = (t("limit.where.local") if found.get("reason") == "local" else
                 t("limit.where.file_line", under=found["under"], line=found["line"]) if found.get("line") else
                 t("limit.where.file", under=found["under"]))
        body = (f'<p class="small sub measure" id="{ID}-no">{kit.prose(found["why"])} '
                f'{markup("limit.is", where=Html(kit.prose(where)))}</p>')
    return {"html": f'<section class="lim" id="{ID}" aria-label="{e(t("limit.label"))}">{body}{_behind(found, link, "primary")}'
                    '</section>', "css": CSS, "js": JS, "now": found.get("now"), "behind": bool(found.get("behind"))}


def setting(found: dict[str, Any] | None, link: Link) -> dict[str, Any] | None:
    """What "All settings" shows under Time limit beside what it reads: the
    field, which stands in place of the line to edit (`keep` off), or why the
    page changes nothing, before that line (`keep` on). None where the page
    has nothing to add to the row."""
    action = link("limit")
    if found is None or not action:
        return None
    if found["can"]:
        body, keep = _field(found, action, "start"), False
    else:
        at = " " + t("limit.at_line", line=found["line"]) if found.get("line") else ""
        body, keep = f'<p id="{ID}-no">{kit.prose(found["why"] + at)}</p>', True
    return {"html": f'<div class="lim" id="{ID}">{body}{_behind(found, link, "line")}</div>', "keep": keep, "css": CSS,
            "js": JS}
