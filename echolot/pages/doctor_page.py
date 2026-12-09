"""The card of a computer that did not pass its self-check, the start page's
`dash.PC_FAILED`: the checks that failed, and Check computer, which runs
`doctor`'s checks from the page (`ui._doctor`) and redraws the rows.

The rows are first read off the run log, which keeps the names of the checks
that failed and not why. A press brings back what each one said, behind a
fold under its name. The card holds the form and the start page's head its
button (`start_page._primary`): with script switched off a press
runs the checks and comes back to the start page, which reads the new
verdict off the log; with script on, `doctor.js` redraws the rows in place,
and where every check passed brings the whole page to the new verdict.
"""

from __future__ import annotations

from typing import Any, Callable, Sequence

from . import dash, kit
from .i18n import t
from .kit import e

CSS = ("doctor.css",)
JS = ("doctor.js",)

Link = Callable[..., "str | None"]


def pc_failed(st: dict[str, Any], step: dict[str, Any], link: Link) -> dict[str, Any] | None:
    """The card, for a server that takes the press and a project whose next
    step is `doctor` (`state.next_kind`): what the last self-check left in
    the run log (`st["last_doctor"]`), and the form the head's button sends.
    None otherwise."""
    action = link("doctor")
    if not action or step.get("kind") != "doctor":
        return None
    facts = (st.get("last_doctor") or {}).get("facts") or {}
    failed = [(name, None) for name in facts.get("failed") or () if isinstance(name, str)]
    # A card of the page's grid, as plain as the cards beside it: a title and
    # More, no tile of its own inside the card (#1504).
    more = kit.drawer("doctor", t("doctor.title"), f'<p>{e(t("doctor.sub"))}</p>')
    head = f'<div class="rd-head"><h2 class="t-title">{e(t("doctor.title"))}</h2>{more}</div>'
    button = f'<form method="post" action="{e(action)}" id="doctor-form"></form>'
    html = (f'<article class="tile doc" id="doctor" data-state="{dash.PC_FAILED}">{head}'
            f'<div id="doctor-rows" aria-live="polite">{_rows(failed, facts.get("checks"))}</div>{button}</article>')
    return {"html": html, "css": CSS, "js": JS}


def rows(results: Sequence[tuple[str, str | None]], again: str) -> str:
    """What a press answers: the rows of the checks that failed, each with
    what it said behind a fold, out of `doctor`'s results. Where none
    failed, that all passed, and Refresh (`again`): the head and Readiness
    still read the last verdict, so `doctor.js` sends the page to `again`
    at once (`data-again`), and the link is there for a page that cannot."""
    from .. import selftest
    failed = [(name, why) for name, why in results if why and not selftest.skipped(why)]
    if failed:
        return _rows(failed, len(results))
    ran = sum(1 for _, why in results if not why)
    return (f'<p class="small" data-again="{e(again)}">{kit.icon("green")} {e(t("doctor.passed", n=ran))} '
            f'<a class="lnk" href="{e(again)}">{e(t("start.refresh"))}</a></p>')


def _rows(failed: Sequence[tuple[str, str | None]], ran: Any) -> str:
    """The checks that failed, each by its name, and what it said where that
    is known; above them, how many failed of how many ran, and, where the
    log alone drew them, that a press says what each one found."""
    from ..main import NOT_RUN
    said = []
    if isinstance(ran, int) and not isinstance(ran, bool) and ran >= len(failed) and NOT_RUN not in dict(failed):
        said.append(t("doctor.failed_of", n=len(failed), of=ran))
    if not any(why for _, why in failed):
        said.append(t("doctor.press"))
    lead = f'<p class="small sub">{e(" ".join(said))}</p>' if said else ""
    items = "".join(
        f'<li>{kit.icon("red")}<span><b>{e(t("doctor.not_run") if name == NOT_RUN else name)}</b>'
        + (kit.fold(t("doctor.more"), f'<pre class="doc-why">{e(why)}</pre>') if why else "") + "</span></li>"
        for name, why in failed)
    return f'{lead}<ul class="doc-rows">{items}</ul>'
