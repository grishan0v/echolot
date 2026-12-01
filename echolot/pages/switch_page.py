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
from .kit import e

CSS = ("base.css", "start.css", "setup.css")
JS = ("base.js",)

TITLE = "Measure the build on the phone instead"
BUTTON = "Measure the build on the phone"


def _names(names: Sequence[str]) -> str:
    """Names in code, joined as a sentence joins them."""
    shown = [f"`{name}`" for name in names]
    return shown[0] if len(shown) == 1 else ", ".join(shown[:-1]) + " and " + shown[-1]


def _limit(found: dict[str, Any]) -> str:
    """What becomes of the time limit, in a sentence."""
    ms = found.get("budget_ms")
    if ms:
        return (f"The time limit comes along, {plain.hum_limit(ms)}, in the line the start page changes it in.")
    return "No time limit was set, and none is: the line for one is there as a comment, as Set it up writes it."


def render(found: dict[str, Any], link: start_page.Link, steps: Sequence[tuple[str, str | None, bool]] = ()) -> str:
    """The screen for one reading of the file (`own_launch.view`)."""
    back = link("start") or ""
    way = f'<a class="btn quiet" href="{e(back)}">Back to the start</a>' if back else ""
    if not found["can"]:
        says = "".join(f'<p class="says small sub"><span class="who">{e(who)}</span> says: {kit.prose(said)}</p>'
                       for who, said in found.get("says") or () if said)
        body = (f'<div class="callout" id="switch-cannot">{kit.icon("grey")}<div class="stack gap-2">'
                f'<p class="measure"><b>The page does not change echolot.yml here.</b> {kit.prose(found["why"])}</p>'
                f'{says}</div></div><div class="rowf">{way}</div>')
        lead = ("echolot can open the app on the phone itself, in place of the project's macrobenchmark, where "
                "`echolot.yml` lets the page make that change.")
    else:
        lead = (f"echolot opens `{found['package']}` as it is installed on the phone, from the tap on its icon until "
                "the first screen is there, the way it does in a project with no macrobenchmark. Nothing is built, "
                "signed or installed on this computer: you put the build you want measured on the phone, and a check "
                "measures it as it is.")
        several = len(found["scenarios"]) > 1
        gone = (f"These lines leave it: how the macrobenchmark runs, and its scenarios {_names(found['scenarios'])}."
                if several else
                f"These lines leave it: how the macrobenchmark runs, and its scenario `{found['scenarios'][0]}`.")
        stays = (f"Everything else stays as it is, to the byte: {_names(found['stays'])}." if found["stays"] else
                 "Nothing else is in the file.")
        busy = found.get("busy")
        action = link("switch-press") or ""
        press = (f'<form method="post" action="{e(action)}" class="rowf go" id="switch-form">'
                 f'<input type="hidden" name="seen" value="{e(found["seen"])}">'
                 f'<button type="submit" class="btn primary press" id="switch-go"{" disabled" if busy else ""}>'
                 f'{BUTTON}</button>{way}'
                 + (f'<p class="small sub go-hint" role="status">{kit.prose(busy)}</p>' if busy else "")
                 + "</form>" if action else f'<div class="rowf">{way}</div>')
        # The lines that leave are all the benchmark's scenarios, often a
        # screenful: behind a fold, under the sentence that names them.
        leaving = kit.fold("The lines that leave it",
                           f'<pre class="yaml" id="switch-gone" tabindex="0">{e(found["gone"])}</pre>')
        body = (f'<section class="stack gap-3" aria-labelledby="switch-h"><h2 class="h2" id="switch-h">What changes in '
                f'echolot.yml</h2><p class="measure">{kit.prose(gone)}</p>{leaving}'
                '<p class="measure">These take their place: one scenario, the launch, which echolot opens itself.</p>'
                f'<pre class="yaml" id="switch-comes" tabindex="0">{e(found["comes"])}</pre>'
                f'<p class="small sub measure">{kit.prose(stays)} {kit.prose(_limit(found))}</p>'
                f'<p class="small sub measure" id="switch-kept">The file as it is now is kept first, as '
                f'<code>{e(found["backup"])}</code>, where git does not see it. To measure with the macrobenchmark '
                'again once its build can be made on this computer, copy that file back over <code>echolot.yml</code>.'
                f'</p></section>{press}')
    head = (f'<div class="stack gap-3"><h1 class="h1">{TITLE}</h1><p class="lead">{kit.prose(lead)}</p></div>')
    main = f'<main><div class="col stack gap-6 sheet" id="switch">{head}{body}</div></main>'
    page = f'<div class="page no-dock">{kit.topbar([TITLE], steps)}{main}</div>'
    return kit.document(f"echolot: {TITLE}", page, css=CSS, js=JS, policy=kit.SERVED)
