"""The screen before `echolot.yml` is switched to echolot's own launches: what
a press takes out of the file and puts in, line for line, what stays, where
the file as it was is kept, and the press (#1173).

It is drawn from `echolot.own_launch.view` and judges nothing: whether the
file can be switched, and why not, is in that reading. The press is a form
and the way back a link, so the screen works with script switched off.
"""

from __future__ import annotations

from typing import Any, Sequence

from .. import plain
from . import kit, start_page
from .i18n import Html, markup, t
from .kit import e

CSS = ("base.css", "start.css", "setup.css")
JS = ("base.js",)



def _names(names: Sequence[str]) -> str:
    """Names in code, joined as a sentence joins them."""
    shown = [f"`{name}`" for name in names]
    return shown[0] if len(shown) == 1 else ", ".join(shown[:-1]) + t("setup.by_hand.and") + shown[-1]


def _who(name: str) -> Html:
    """The command whose words follow, as `setup_page` names it."""
    return Html(f'<span class="who">{e(name)}</span>')


def _limit(found: dict[str, Any]) -> str:
    """What becomes of the time limit, in a sentence."""
    ms = found.get("budget_ms")
    if ms:
        return t("switch.limit.some", limit=plain.hum_limit(ms))
    return t("switch.limit.none", setup=t("setup.go"))


def render(found: dict[str, Any], link: start_page.Link, steps: Sequence[tuple[str, str | None, bool]] = ()) -> str:
    """The screen for one reading of the file (`own_launch.view`)."""
    back = link("start") or ""
    way = f'<a class="btn quiet" href="{e(back)}">{e(t("notice.back"))}</a>' if back else ""
    title = t("switch.title")
    if not found["can"]:
        says = "".join(f'<p class="says small sub">{markup("setup.says", who=_who(who), said=Html(kit.prose(said)))}</p>'
                       for who, said in found.get("says") or () if said)
        body = (f'<div class="callout" id="switch-cannot">{kit.icon("grey")}<div class="stack gap-2">'
                f'<p class="measure"><b>{e(t("switch.cannot"))}</b> {kit.prose(found["why"])}</p>'
                f'{says}</div></div><div class="rowf">{way}</div>')
        lead = t("switch.lead_cannot")
    else:
        lead = t("switch.lead", package=found["package"])
        several = len(found["scenarios"]) > 1
        gone = (t("switch.gone_some", names=_names(found["scenarios"])) if several else
                t("switch.gone_one", name=found["scenarios"][0]))
        stays = t("switch.stays", names=_names(found["stays"])) if found["stays"] else t("switch.stays_none")
        busy = found.get("busy")
        action = link("switch-press") or ""
        press = (f'<form method="post" action="{e(action)}" class="rowf go" id="switch-form">'
                 f'<input type="hidden" name="seen" value="{e(found["seen"])}">'
                 f'<button type="submit" class="btn primary press" id="switch-go"{" disabled" if busy else ""}>'
                 f'{e(t("switch.button"))}</button>{way}'
                 + (f'<p class="small sub go-hint" role="status">{kit.prose(busy)}</p>' if busy else "")
                 + "</form>" if action else f'<div class="rowf">{way}</div>')
        # The lines that leave are all the benchmark's scenarios, often a
        # screenful: behind a fold, under the sentence that names them.
        leaving = kit.fold(t("switch.leaving"),
                           f'<pre class="yaml" id="switch-gone" tabindex="0">{e(found["gone"])}</pre>')
        body = (f'<section class="stack gap-3" aria-labelledby="switch-h"><h2 class="h2" id="switch-h">'
                f'{markup("switch.changes")}</h2><p class="measure">{kit.prose(gone)}</p>{leaving}'
                f'<p class="measure">{e(t("switch.comes"))}</p>'
                f'<pre class="yaml" id="switch-comes" tabindex="0">{e(found["comes"])}</pre>'
                f'<p class="small sub measure">{kit.prose(stays)} {kit.prose(_limit(found))}</p>'
                f'<p class="small sub measure" id="switch-kept">{markup("switch.kept", backup=found["backup"])}'
                f'</p></section>{press}')
    head = (f'<div class="stack gap-3"><h1 class="h1">{e(title)}</h1><p class="lead">{kit.prose(lead)}</p></div>')
    main = f'<main><div class="col stack gap-6 sheet" id="switch">{head}{body}</div></main>'
    page = f'<div class="page no-dock">{kit.topbar([title], steps)}{main}</div>'
    return kit.document(f"echolot: {title}", page, css=CSS, js=JS, policy=kit.SERVED)
