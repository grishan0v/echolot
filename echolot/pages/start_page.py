"""The start page of `echolot ui`: is the setup ready, the button that checks
the app, the reports there are, and every setting with what stands behind it.

It is drawn from `echolot.ready.read` and, for the button and a run, from
`echolot.check.view`, and judges nothing itself: every tone and every sentence
is in those readings, and the CLI's own words behind a sentence are shown
under "All settings". A sentence of those readings that names its message
(`words.Said`, #1415) is said in the reader's language (`i18n.localised`):
the ready lines, the next step, the button and its line, how a run ended. `link(name, **params)` gives the address of another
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

from .. import moves, plain, stats
from ..when import iso_epoch as when_epoch
from ..words import Figure
from . import answer_page, compare_page, dash, dig_page, i18n, kit, report_page
from .i18n import Html, localised, markup, t
from .kit import e, lasted

CSS = ("base.css", "start.css")
JS = ("base.js", "start.js", "rove.js", "board.js")

Link = Callable[..., "str | None"]
Steps = kit.Steps

# How often the page of a run asks again where script is off, in seconds.
# With script on the list is asked for once a second and redrawn in place.
REFRESH_S = 3
_REFRESH = f'<noscript><meta http-equiv="refresh" content="{REFRESH_S}"></noscript>\n'

# The mark of a row that is waiting, and of the one in progress: a ring, and
# a ring with a dot in it that breathes while the page waits.
_RING, _NOW = '<i class="ring"></i>', '<i class="beat"></i>'
_ROW_ICON = {"done": "green", "failed": "red", "stopped": "grey", "cut": "grey"}


# The rows of the Readiness card, in the order of `ready.read`'s lines, each
# by its name and the drawn icon it opens with.
_ROWS = (("computer", "computer"), ("phone", "phone"), ("app", "app"))
# A green line whose sentence says no more than its name: a tick stands for
# it. Any other line opens as a row and keeps its sentence behind More.
_PLAIN = frozenset({"ready.computer.ok", "ready.phone.connected", "ready.phone.emulator", "ready.app.ok"})

Message = tuple[str | None, dict[str, Any]]


def said_of(view: dict[str, Any]) -> list[Message]:
    """The message of each ready line's sentence and its placeholders, read
    before the page says the lines in its language (`i18n.localised`),
    which leaves a plain string: `_readiness` draws a row from them."""
    return [(getattr(line["text"], "key", None), dict(getattr(line["text"], "args", None) or {}))
            for line in view["ready"]]


def _readiness(view: dict[str, Any], said: Sequence[Message], again: str, pick: str | None = None,
               state: str = "", doctor: bool = False, head: str = "", mark: str = "") -> str:
    """The Readiness card: this computer, the phone and the app, and Refresh,
    an icon button at its head: the page's one primary button is in the
    page's head. Refresh reads the repository anew as well, where the server
    keeps what `scan` read of it (#931).

    A green line whose sentence says no more than its name is a tick, the
    name beside a check and the sentence there for a screen reader. Where
    every line is one, the card is compact: "All ready" over one line of
    three ticks (#1490), or, where `echolot.yml` is there and does not load
    (`config_broken`), "The config is in the way" over them: the lines are
    read without it, and the card is never all ready while a recording
    cannot start for it. Any other line opens as a row, ahead of the ticks:
    its icon, its name and a few words under it (`_short`), and More, which
    unfolds the sentence; a red computer's goes to its self-check card
    instead where the page has one (`doctor`), which runs the check the
    sentence would send to a terminal. A red row is drawn red. The phone's
    green emulator warning (`_on_emulator`) and the devices adb found, where
    there is a choice (`_devices`), go under the phone's row, or under the
    ticks where the phone is one.
    `state` is the page's (`dash.layout`) and `head` its headline's message:
    a row says nothing the head says. The app opens with its mark
    (`kit.app_mark`) where the page names the app: its row's icon, and on its
    tick beside the check."""
    rows, ticks, under = [], [], ""
    for (name, icon), line, (key, _) in zip(_ROWS, view["ready"], said, strict=True):
        tone = line["tone"]
        sentence = f'<span class="vh">{e(line["state"])}: </span><b>{e(line["lead"])}</b> {kit.prose(line["text"])}'
        extra = (_on_emulator(line) + _devices(line, pick)) if name == "phone" else ""
        face = f'<span class="rd-face">{mark}</span>' if name == "app" and mark else ""
        if tone == "green" and key in _PLAIN:
            ticks.append(f'<li class="rd rd-tick" data-row="{name}" data-tone="green">'
                         f'<span class="rd-ok">{kit.drawn("fine")}</span>{face}'
                         f'<span class="rd-name" aria-hidden="true">{e(t("dash.ready." + name))}</span>'
                         f'<p class="vh rd-says">{sentence}</p></li>')
            under += extra
            continue
        short = _short(name, line, state, head)
        words = (f'<span class="rd-tx"><span class="vh">{e(line["state"])}: </span><b>{e(t("dash.ready." + name))}</b>'
                 + (f'<span class="rd-sub">{short}</span>' if short else "") + "</span>")
        more = f'{e(t("dash.ready.more"))}{kit.drawn("chev")}'
        if name == "computer" and tone == "red" and doctor:
            row = f'<div class="rd-row">{face or kit.drawn(icon)}{words}<a class="rd-go" href="#doctor">{more}</a></div>'
        else:
            row = (f'<details><summary class="rd-row">{face or kit.drawn(icon)}{words}<span class="rd-go">{more}</span></summary>'
                   f'<p class="rd-says">{sentence}</p></details>')
        rows.append(f'<li class="rd" data-row="{name}" data-tone="{e(tone)}">{row}{extra}</li>')
    refresh = t("start.refresh")
    button = (f'<a class="ib rd-again" href="{e(again)}" aria-label="{e(refresh)}" '
              f'title="{e(refresh)}. {e(t("start.refresh_hint"))}">{kit.drawn("refresh")}</a>')
    title = t("dash.ready.title" if rows else "dash.ready.config" if view.get("config_broken") else "dash.ready.all")
    return (f'<section class="start-ready stack gap-3" aria-labelledby="ready-h">'
            f'<div class="rd-head"><h2 class="t-title" id="ready-h">{e(title)}</h2>{button}</div>'
            f'<ul class="ready" aria-label="{e(t("start.ready_label"))}">{"".join(rows + ticks)}</ul>{under}</section>')


def _short(name: str, line: dict[str, Any], state: str, head: str = "") -> str:
    """What an open row says under its name, as markup, by the line's tone:
    the few words of its sentence that matter at a glance. A green line
    opens only where its sentence says more than a tick (`_PLAIN`), which
    leaves the app among the three. A red computer says its self-check did
    not pass, under the head that says so too: it is the one row the
    reader scans for what is wrong (#1673). A phone with devices to pick
    from, under a head that asks for the pick (`head`), says how many there
    are."""
    tone = line["tone"]
    if tone == "grey":
        return e(t("dash.ready.not_checked"))
    if name == "computer":
        return e(t("dash.ready.computer_failed"))
    if name == "phone":
        choice = line.get("choice") or {}
        if head == "dash.head.pick_phone":
            return e(t("dash.ready.phones", n=len(choice.get("devices") or ()) + len(choice.get("others") or ())))
        return e(t("dash.ready.phone_pick" if choice.get("devices") else "dash.ready.phone_not_ready"))
    return e(t("dash.ready.app_ok" if tone == "green" else "dash.ready.app_not_ready"))


# The devices of the choice, as the icons of a row (#1390): a phone, and an
# emulator as a phone on a screen, the host's. Drawn in the colour of the
# button they are in.
_DEVICE_ICON = {
    "phone": ('<rect x="7" y="2" width="10" height="20" rx="2.6" fill="none" stroke="currentColor" '
              'stroke-width="1.6"/><path d="M10.5 18.6h3" stroke="currentColor" stroke-width="1.6" '
              'stroke-linecap="round"/>'),
    "emulator": ('<rect x="2" y="3" width="20" height="13.5" rx="2" fill="none" stroke="currentColor" '
                 'stroke-width="1.6"/><path d="M8.5 20.6h7M12 16.5v4.1" stroke="currentColor" stroke-width="1.6" '
                 'stroke-linecap="round"/><rect x="9.6" y="5.6" width="4.8" height="8.3" rx="1.1" fill="none" '
                 'stroke="currentColor" stroke-width="1.4"/>'),
}


def _breakable(name: str) -> str:
    """A model or serial as markup that wraps after its `_` and `-` before
    anywhere else: `sdk_gphone64_arm64` under an icon of a phone's width."""
    return "".join(e(c) + ("<wbr>" if c in "_-" else "") for c in name)


def _device_icon(kind: str) -> str:
    return f'<svg class="dev-i" viewBox="0 0 24 24" aria-hidden="true">{_DEVICE_ICON[kind]}</svg>'


def _on_emulator(line: dict[str, Any]) -> str:
    """What a green line on an emulator says under it (#1390): that its
    timings are the host's."""
    if line.get("tone") != "green" or not line.get("emulator"):
        return ""
    return f'<span class="dev-warn" id="emulator-warning" role="note">{markup("start.device.emulator_warning")}</span>'


def _devices(line: dict[str, Any], pick: str | None) -> str:
    """The devices adb found, under the phone's row or the ticks, where it
    has a choice and the server takes the press (#1390): a list, one a device, each by its
    model alone, and the list is the choice itself. It is one Tab stop, the
    arrow keys move along it (`rove.js`). Each is a button with a radio's
    ring at its end, so that it reads as one to pick; pressing a device
    records on it. The one in force is marked (`aria-pressed`), its ring
    filled, on the selected surface; an
    emulator has an icon of its own. A device adb lists and cannot use is
    off and presses nothing, why beside it. Every device is labelled by its
    model and serial, which tells two of one model apart, and an emulator
    also by what its timings are. Where the pick is written is said to a
    screen reader with how many were found; a sighted reader finds it in
    the phone's sentence, behind More, while none is picked."""
    choice = line.get("choice")
    if not choice or not pick:
        return ""
    current = choice.get("current")
    devices = list(choice.get("devices") or ())
    others = list(choice.get("others") or ())
    items = []
    for d in devices:
        serial, emulator = str(d["serial"]), bool(d.get("emulator"))
        name = str(d.get("model") or serial)
        label = t("start.device.label_emulator" if emulator else "start.device.label", model=name, serial=serial)
        on = serial == current
        title = f'{label}\n{t("start.device.emulator_note")}' if emulator else label
        items.append(f'<button type="submit" name="serial" value="{e(serial)}" class="dv{" dv-emu" if emulator else ""}" '
                     f'aria-pressed="{"true" if on else "false"}" aria-label="{e(label)}" title="{e(title)}">'
                     f'{_device_icon("emulator" if emulator else "phone")}<span class="dv-name">{_breakable(name)}</span>'
                     f'<span class="dv-pick" aria-hidden="true"></span></button>')
    for o in others:
        serial, state = str(o["serial"]), _state(o.get("state") or "")
        why = t("start.device.off", serial=serial, state=state)
        items.append(f'<button type="button" class="dv dv-off" aria-disabled="true" aria-label="{e(why)}" title="{e(why)}">'
                     f'{_device_icon("phone")}<span class="dv-name">{_breakable(serial)}</span>'
                     f'<span class="dv-why" aria-hidden="true">{e(state)}</span></button>')
    found = t("start.device.found" if current else "start.device.found_pick", n=len(devices) + len(others))
    writes = markup("start.device.writes", file=choice.get("file") or "local.yml")
    return (f'<form method="post" action="{e(pick)}" class="dev-pick" id="device-pick">'
            f'<p class="vh" id="device-found">{e(found)} {writes}</p>'
            f'<div class="devs" role="group" aria-labelledby="device-found" data-rove>{"".join(items)}</div></form>')


def _state(state: str) -> str:
    """Why adb lists a device that cannot be used, in the reader's words."""
    known = {"unauthorized", "offline", "no permissions", "recovery", "sideload", "bootloader"}
    return t(f"start.device.state.{state.replace(' ', '_')}") if state in known else state


def _next(step: dict[str, Any], red: bool = True) -> str:
    """The next step: a sentence, the command to copy, and where to run it."""
    said = " ".join(filter(None, [step.get("note"), step.get("red") if red else None]))
    note = (f'<div class="callout">{kit.icon("yellow")}<p class="small">{kit.prose(said)}</p></div>' if said else "")
    command = ""
    if step.get("command"):
        command = kit.command("next-cmd", step["command"], "next-said")
    how = f'<p class="small sub measure">{kit.prose(step["how"])}</p>' if step.get("how") and command else ""
    # What echolot itself says of the step, quoted under the page's sentence (#1676).
    says = _behind(step.get("says") or [])
    return (f'<section class="stack gap-3" aria-labelledby="next-h"><h2 class="h2" id="next-h">{e(t("start.next"))}</h2>'
            f'{note}<p class="measure">{kit.prose(step["text"])}</p>{says}{command}{how}</section>')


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
        name, note = _step_words(row)
        out.append(f'<li class="{e(how)}"><span class="run-i">{mark}</span><span class="run-t"><b>{e(name)}</b> '
                   f'<span>{e(note)}</span>{since}</span></li>')
    return "".join(out)


def _step_words(row: dict[str, Any]) -> tuple[str, str]:
    """A step's name and what is said after it, in the reader's language
    where the row says which step it is (`check.rows`: `step`); a row that
    does not, as setup's, as it was written (#1391)."""
    step = row.get("step")
    if step not in ("collect", "analyze", "compare"):
        return row["name"], row["note"]
    if row.get("gathered"):
        return t(f"start.step.{step}"), t("start.round.gathered", n=row["gathered"])
    of = row.get("of")
    name = (t("start.step.compare_round", round=of["round"], hunt=of["hunt"]) if step == "compare" and of
            else t(f"start.step.{step}"))
    return name, _said_of(row, t(f"start.step.{step}_now"))


def _said_of(row: dict[str, Any], going: str) -> str:
    """What is said of a step, a round or a launch by its state alone:
    `going` while it runs, done, or how it ended."""
    how = row["state"]
    if how == "now":
        return going
    if how == "done":
        return t("start.step.done")
    return t(f"start.ended.{how}") if how in ("failed", "stopped", "cut") else ""


def _stage_name(stage: dict[str, Any]) -> str:
    """A stage's name in the reader's language, by its id (`check.STAGE_WORDS`)."""
    return t(f"start.stage.name.{stage['id']}")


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

_CELL_SAID = {"done": "start.cell.done", "now": "start.cell.now", "wait": "start.cell.wait",
              "failed": "start.cell.failed", "stopped": "start.cell.stopped", "cut": "start.cell.cut"}
_TICK = '<svg viewBox="0 0 16 16" aria-hidden="true"><path d="m3.6 8.4 2.9 2.9 5.9-6.5"/></svg>'
# The sensors `runner.cooldown` reads, as the page names them.
_SENSOR = {"cpu": "start.sensor.cpu", "gpu": "start.sensor.gpu", "skin": "start.sensor.skin",
           "battery": "start.sensor.battery"}


def _since(seconds: Any, cls: str = "run-for") -> str:
    """How long something has run or took, as a `<time>` the page's script moves on."""
    if not isinstance(seconds, int) or isinstance(seconds, bool):
        return ""
    return f'<time class="{cls}" datetime="PT{seconds}S">{e(lasted(seconds))}</time>'


def _c(value: float) -> str:
    """A temperature's figure, to a tenth, with the page's decimal sign."""
    return i18n.decimal(f"{value:.1f}")


def _cooled_words(cooled: dict[str, Any]) -> str:
    """How a kept launch's wait for the phone ended, after "recorded"."""
    took, c = lasted(int(round(cooled["s"]))), _c(cooled["c"])
    if cooled["end"] == "target":
        return f"after {took} cooling to {c} °C"
    if cooled["end"] == "limit":
        return f"at {c} °C, after the {took} cooling limit"
    return f"at {c} °C, after {took}: it had stopped cooling"


def _cells(rows: Sequence[dict[str, Any]], gradle: dict[str, Any] | None) -> str:
    """A cell for each launch, by its number: one recorded is filled, with a
    tick; the one under way stands on the selected surface and fills from the
    bottom as far as the launch is (`part`), which only moves forward, by the
    trace's own clock while it records (`start.left`, its title then); one to
    come is an outline, empty; the one that did not finish is red, with a
    `!`. A round's are as many as it is expected to make, filled as the phone
    writes them. A launch recorded warmer than its target carries an amber
    dot."""
    cells = []
    if gradle is not None:
        of, done = gradle["cells"]["of"], gradle["cells"]["done"]
        going = gradle["state"] == "now" and gradle.get("stage") == "launches"
        for i in range(1, of + 1):
            how = "done" if i <= done else "now" if i == done + 1 and going else "wait"
            cells.append((i, how, 1.0 if how == "done" else 0.0, None, None))
    else:
        for i, row in enumerate(rows, 1):
            part = 1.0 if row["state"] == "done" else float(row.get("part") or 0.0) if row["state"] == "now" else 0.0
            cooled = row.get("cooled")
            warm = cooled if cooled and cooled["end"] != "target" else None
            window = row.get("window") if row["state"] == "now" else None
            cells.append((i, row["state"], part, warm, window))
    out = []
    for i, how, part, warm, window in cells:
        mark = _TICK if how == "done" else "<b>!</b>" if how == "failed" else ""
        said = t(_CELL_SAID[how]) if how in _CELL_SAID else ""
        dot = ""
        if warm:
            dot = '<u class="warm"></u>'
            said = t("start.cell.warm", said=said, c=_c(warm["c"]), target=_c(warm["target_c"]))
        title = f' title="{e(_left(window))}"' if window else ""
        out.append(f'<li class="{e(how)}" data-k="cell-{i}"{title}><i style="transform:scaleY({part:.4f})"></i>'
                   f'<span class="lx-k" aria-hidden="true">{i}</span>{mark}{dot}'
                   f'<span class="vh">{e(t("start.cell.launch", i=i, said=said))}</span></li>')
    many = " lx-many" if len(cells) > 12 else ""
    return f'<ol class="lx-cells{many}" aria-label="{e(t("start.cells_label"))}">{"".join(out)}</ol>'


def _left(window: dict[str, Any]) -> str:
    left = max(1, int(math.ceil(window["of"] - window["at"])))
    return t("start.left", left=lasted(left), of=lasted(int(round(window["of"]))))


# A stage's state as a reader hears it after its name.
_STAGE_SAID = {"done": "start.stage.done", "now": "start.cell.now", "wait": "start.cell.wait",
               "failed": "start.cell.failed", "stopped": "start.cell.stopped", "cut": "start.cell.cut"}


def _ladder(row: dict[str, Any], who: str, key: str) -> str:
    """The stages of the launch under way, or of the one that did not finish
    as they stood when it ended: each one's mark, its name, what it took or
    has taken, and a line under the one under way. A wait for the phone says
    its numbers in the cooling row under the stages (`_cool`), not here.

    Each piece of a stage is a piece of its own, in one order, so that where
    the stages stand in a row the style lines them up across it (#1391): the
    marks on one line, every name from one top line, every time on a line of
    its own under its name. A name carries itself in `data-n` as well: the
    style lays every name out as wide as the one under way is set, so a stage
    that becomes the one under way changes colour and weight, never size."""
    items = []
    stages = row["stages"]
    for i, st in enumerate(stages):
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
                sub = (f'<span class="ld-s">{e(t("start.ladder.written", done=row["cells"]["done"], n=row["cells"]["of"]))}'
                       '</span>')
            elif st.get("slow_of"):
                slow = st["slow_of"]
                said = t("start.stage.slow_one" if slow["after"] == 1 else "start.stage.slow_many", took=lasted(slow["s"]))
                sub = f'<span class="ld-s slow">{e(said)}</span>'
        time_cls = "ld-t took" if how == "done" else "ld-t"
        took = _since(st.get("elapsed"), time_cls) if how != "wait" else ""
        if st["id"] == "cool" and how == "done" and st.get("elapsed") == 0:
            took = f'<span class="{time_cls}">{e(t("start.ladder.no_wait"))}</span>'
        current = ' aria-current="step"' if how == "now" else ""
        state = e(t(_STAGE_SAID[how]))
        items.append(f'<li class="{how}"{current} style="--k:{i}"><span class="ld-i">{mark}</span>'
                     f'<span class="ld-n" data-n="{e(_stage_name(st))}"><span>{e(_stage_name(st))}</span>'
                     f'<span class="vh">: {state}</span></span>{took}{sub}</li>')
    here = next((i for i, st in enumerate(stages, 1) if st["state"] not in ("done", "wait")), 1)
    return (f'<p class="ld-k" aria-hidden="true">{e(t("start.ladder.stage", here=here, n=len(stages)))}</p>'
            f'<ol class="ladder" aria-label="{e(t("start.ladder.label", who=who))}" data-k="ladder-{e(key)}">'
            f'{"".join(items)}</ol>')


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

    points = " ".join(f"{x(at) * 10:.1f},{y(c):.2f}" for at, c in seen)
    rest = cool.get("rest_c")
    lines = (f'<line class="cool-tl" x1="0" x2="1000" y1="{y(cool["target_c"]):.2f}" y2="{y(cool["target_c"]):.2f}"/>'
             + (f'<line class="cool-rl" x1="0" x2="1000" y1="{y(rest):.2f}" y2="{y(rest):.2f}"/>' if rest is not None else ""))
    end = t("start.cool.end_round") if gradle else t("start.cool.end_launch")
    last_t, last_c = seen[-1]
    return (f'<div class="cool-g" aria-hidden="true"><svg viewBox="0 0 1000 100" preserveAspectRatio="none">{lines}'
            f'<polyline class="cool-ln" points="{points}"/></svg>'
            f'<span class="cool-tg" style="top:{y(cool["target_c"]):.2f}%">{_c(cool["target_c"])} °C</span>'
            + (f'<span class="cool-rg" style="top:{y(rest):.2f}%">{e(t("start.cool.rest_tag", c=_c(rest)))}</span>'
               if rest is not None else "")
            + f'<em class="cool-dot" style="transform:translate({x(last_t):.2f}cqw,{y(last_c):.2f}cqh)"></em>'
            f'<span class="cool-end">{e(end)}</span></div>'
            f'<div class="cool-ax" aria-hidden="true"><span>0</span><span>{e(lasted(limit // 2))}</span>'
            f'<span>{e(lasted(limit))}</span></div>')


def _cool(cool: dict[str, Any], gradle: bool, later: int) -> str:
    """A wait for the phone to cool, in numbers (#1300), as a row under the
    stages: the reading against the target, how long it has waited and what
    happens at its limit, and a reading that stopped falling. Details
    unfolds the readings so far, the sensor, the reading at rest and why it
    waits."""
    source = t(_SENSOR.get(cool.get("sensor") or "", "start.sensor.other"))
    limit = cool.get("limit_s")
    then = t("start.cool.then_round") if gradle else t("start.cool.then_launch")
    bound = t("start.cool.bound", limit=lasted(limit)) if limit else t("start.cool.bound_none")
    seen = cool.get("seen") or []
    flat = ""
    last_t, last_c = seen[-1] if seen else (cool["waited"], cool["c"])
    then_c = next((c for at, c in reversed(seen) if at <= last_t - _LEVEL_S), None)
    if then_c is not None and then_c - last_c < _LEVEL_C:
        flat = t("start.cool.flat_round" if gradle else "start.cool.flat_launch", then=_c(then_c), now=_c(last_c))
        flat = f'<p class="cool-flat">{e(flat)}</p>'
    rest = cool.get("rest_c")
    rest_line = ""
    if rest is not None:
        plus = abs(cool["target_c"] - (rest + 2.0)) < 0.05
        rest_line = f'<p class="cool-rest">{e(t("start.cool.rest_plus" if plus else "start.cool.rest", c=_c(rest)))}</p>'
    ahead = ""
    if later > 0 and limit:
        ahead = (" " + t("start.cool.ahead_last", limit=lasted(limit)) if later == 1 else
                 " " + t("start.cool.ahead", n=later, limit=lasted(limit)))
    why = t("start.cool.why_round") if gradle else t("start.cool.why_launch")
    target = Html(f'<b>{_c(cool["target_c"])} °C</b>')
    more = (f'{_chart(cool, gradle)}<p class="cool-src">{e(t("start.cool.source", source=source))}</p>{rest_line}'
            f'<p class="cool-why">{markup("start.cool.why", why=why)}{e(ahead)}</p>')
    return (f'<div class="cool" role="group" aria-label="{e(t("start.cool.label"))}">'
            f'<div class="cool-row">{kit.drawn("thermo")}<div class="cool-tx">'
            f'<p class="cool-fig"><span class="cool-c"><b>{_c(cool["c"])}</b> °C</span> '
            f'<span class="cool-to">{markup("start.cool.now", target=target)}</span></p>'
            f'<p class="cool-t">{markup("start.cool.so_far", since=Html(_since(cool["waited"], "cool-w")), bound=bound, then=then)}</p>'
            f'</div></div>{flat}'
            f'<details class="cool-more"><summary>{e(t("kit.details"))}{kit.drawn("chev")}</summary>'
            f'<div class="cool-b">{more}</div></details></div>')


def _head(round_: dict[str, Any] | None, under: dict[str, Any] | None) -> str:
    """A round is named, with where it is and the time since the press, or
    how it ended once the run did. A round whose stages are drawn says where
    it is there alone (#1391), and keeps the time since the press, quietly,
    as a total.

    Launches have no head of their own: the page's head says which launch of
    how many, and where the run stopped short (`dash.layout`), the cells say
    each launch, and the stages where the one under way is. Only a launch
    whose `collect` names no stages says here what it is doing, with the time
    in it."""
    if round_ is None and not (under is not None and under["state"] == "now" and not under.get("stages")):
        return ""
    fig = f'<p class="lx-fig"><span class="lx-t">{e(t("start.head.round"))}</span></p>' if round_ is not None else ""
    now = ""
    if round_ is not None and under is not None and under["state"] == "now" and under.get("stages"):
        took = _since(under.get("elapsed"), "lx-for")
        now = f'<p class="lx-all">{markup("start.head.so_far", time=Html(took))}</p>' if took else ""
    elif under is not None and under["state"] == "now":
        # A round says where it is in its own words, its launches counted
        # in them; a launch, by what it is doing.
        if under.get("doing") == "cool":
            label = t("start.round.cooling" if round_ is not None else "start.launch.cooling")
        elif round_ is None and under.get("doing") == "record":
            label = t("start.launch.recording")
        elif round_ is not None and under["note"] == "running…":
            label = t("start.round.running")
        else:
            label = under["note"]
        label = label.rstrip("…")
        label = label[:1].upper() + label[1:]
        now = f'<p class="lx-now"><span data-say>{e(label)}</span> {_since(under.get("elapsed"))}</p>'
    elif under is not None and under["note"]:
        said = (t("start.round.gathered", n=under["gathered"]) if under.get("gathered")
                else _said_of(under, under["note"]))
        said = said[:1].upper() + said[1:]
        now = f'<p class="lx-now {e(under["state"])}"><span>{e(said)}</span></p>'
    return f'<div class="lx-h">{fig}{now}</div>'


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
        return (bar(rows) + f'<ol class="run" id="run-rows" aria-label="{e(t("start.run_label"))}">'
                f'{run_rows(rows)}</ol>')
    under = round_ if round_ is not None else next(
        (r for r in launches if r["state"] in ("now", "failed", "stopped", "cut")), None)
    parts = [_head(round_, under)]
    if round_ is not None and round_.get("emulator"):
        # The round runs on an emulator, by the suppress `collect` passed
        # to the benchmark where it had to (#1390).
        said = "start.run.emulator" if round_.get("emulator") == "suppressed" else "start.run.emulator_kept"
        parts.append(f'<p class="small dev-warn" id="round-emulator" role="note">{markup(said)}</p>')
    if launches or (round_ is not None and (round_.get("cells") or {}).get("of")):
        parts.append(_cells(launches, round_))
    if under is not None and under.get("stages"):
        who = t("start.head.round") if round_ is not None else t("start.who_launch", i=under["launch"])
        parts.append(_ladder(under, who, "round" if round_ is not None else str(under["launch"])))
    if under is not None and under.get("cool"):
        later = sum(1 for r in launches if r["state"] == "wait")
        parts.append(_cool(under["cool"], round_ is not None, later))
    then = (f'<ol class="run" id="run-rows" aria-label="{e(t("start.then_label"))}">{run_rows(rest)}</ol>' if rest else "")
    return f'<div class="lx">{"".join(parts)}</div>{then}'


def progress(found: dict[str, Any] | None, watched: str = "") -> str:
    """What a page that shows a run asks for while it runs: the run as it
    stands now (`live`), and whether it is still running. A piece of markup,
    not a page: `start.js` puts it in place of the one on show. `watched` is
    what the page watches while it waits (`ui._watched`), which `start.js`
    holds against the word the page was drawn with (`render`)."""
    found = localised(found)
    status = (found or {}).get("status") or "none"
    rows = (found or {}).get("rows") or ()
    # The line under the page's headline, which names the launch: the
    # script puts it in place with the run (`dash.recording`).
    sub = _recording_sub(dash.recording_numbers(rows)) if status == "running" else ""
    return (f'<div id="run-now" data-state="{e(status)}" data-said="{e(_plain((found or {}).get("words")))}"'
            + (f' data-sub="{e(sub)}"' if sub else "") + (f' data-mark="{e(watched)}"' if watched else "")
            + f'>{live(rows)}</div>')


def _recording_sub(numbers: dict[str, Any]) -> str:
    """The line under the headline of a check under way, in words: which
    launch of how many, or how many of a round's launches are recorded;
    empty where there is nothing to count."""
    if "launch" in numbers:
        return t("dash.sub.recording", launch=numbers["launch"], n=numbers["n"])
    if "done" in numbers:
        return t("dash.sub.recording_round", done=numbers["done"], n=numbers["n"])
    return ""


def _counts(tally: Sequence[tuple[str, int, str]]) -> str:
    return '<ul class="counts">' + "".join(
        f"<li>{kit.icon(kind)}<b>{n}</b> {e(words)}</li>" for kind, n, words in tally) + "</ul>"


def _said(said: dict[str, Any] | None, todo: Any = "") -> str:
    """What the command that failed printed, as a red row: the last line it
    printed, which most often names the reason, over the command that
    printed it. Output unfolds all of it as it printed it, the files with
    everything (its own, and the one with everything a macrobenchmark's task
    printed), and what to do about it (`todo`). A command that printed
    nothing says so, the command under that, with nothing to unfold: its own file
    is as empty, and only a macrobenchmark's, with everything its task
    printed, is said under it (#1593, #1603)."""
    if not said:
        return ""
    lines = said.get("lines") or []
    last = next((line.strip() for line in reversed(lines) if line.strip()), None)
    where = ""
    if said.get("log"):
        where = (markup("start.said.log_gradle", log=said["log"], gradle=said["gradle"]) if said.get("gradle")
                 else markup("start.said.log", log=said["log"]))
        where = f'<p class="small sub">{where}</p>'
    todo_html = f'<p class="small">{kit.prose(todo)}</p>' if todo else ""
    if last is None:
        where = where if said.get("gradle") else ""
        # What came of it first, then the command on a line of its own: a
        # long command is cut, never the outcome (#1603).
        row = (f'{kit.drawn("printed")}<span class="rd-tx"><b>{e(t("dash.run.silent"))}</b>'
               f'<code class="rd-cmd">{e(said["who"])}</code></span>')
        rest = f'<div class="rd-says stack gap-2">{where}{todo_html}</div>' if where or todo_html else ""
        return f'<div class="rd" data-tone="red" id="run-printed"><div class="rd-row">{row}</div>{rest}</div>'
    return (f'<details class="rd" data-tone="red" id="run-printed"><summary class="rd-row">{kit.drawn("printed")}'
            f'<span class="rd-tx"><b class="rd-last">{e(last)}</b>'
            f'<span class="rd-sub">{markup("dash.run.printed_by", who=said["who"])}</span></span>'
            f'<span class="rd-go">{e(t("dash.run.output"))}{kit.drawn("chev")}</span></summary>'
            f'<div class="rd-says stack gap-2"><pre class="printed" tabindex="0">{e(chr(10).join(lines))}</pre>'
            f'{where}{todo_html}</div></details>')


def _kept(kept: dict[str, Any], far: bool) -> str:
    """Where a macrobenchmark round that failed kept the recordings it made,
    and, where the page has Trace files from elsewhere, that it reads them: its
    field holds the folder already (`check.kept_round`). Then what the
    recordings of each test that failed say of the scenario's end, as
    `collect` said it, named by test where there are several."""
    n = kept["n"]
    said = markup("start.kept.where", n=n, folder=kept["folder"])
    reached = kept.get("reached") or []
    for one in reached:
        line = one["said"][:1].upper() + one["said"][1:] if len(reached) == 1 else f'{one["test"]}: {one["said"]}'
        said += f" {kit.prose(line)}."
    if far:
        link = Html(f'<a class="lnk" href="#elsewhere">{e(t("elsewhere.title"))}</a>')
        said += " " + markup("start.kept.far", n=n, link=link)
    return f'<p class="small sub measure" id="run-kept">{said}</p>'


def _leftovers(left: dict[str, Any], action: str | None) -> str:
    """What recordings that failed or were stopped left, of no further use
    (`check.left_over`), as a row: one line that counts the entries of the
    list, Delete at its end, which carries the list it was drawn with and
    removes nothing when that list has changed since, and the list in a fold
    under it."""
    said = markup("start.left.this" if left["this"] else "start.left.earlier", n=left["entries"],
                  size=left["size"])
    rows = "".join(f'<li><code>{e(i["path"])}</code> {e(i["size"])} — {e(t("start.left.kind." + i["kind"]))}</li>'
                   for i in left["items"])
    listed = kit.fold(t("start.left.list"), f'<ul class="small stack gap-1">{rows}</ul>')
    button = (f'<form method="post" action="{e(action)}" class="rowf"><input type="hidden" name="list" '
              f'value="{e(left["token"])}"><button type="submit" class="btn line" id="run-left-delete">'
              f'{e(t("start.left.delete"))}</button></form>' if action else "")
    return (f'<div class="rd" id="run-left"><div class="rd-row">{kit.drawn("folder")}<span class="rd-tx">'
            f'<p class="rd-p">{said}</p></span>{button}</div><div class="rd-in">{listed}</div></div>')


def _run(run: dict[str, Any], link: Link, stop_above: bool = False, head: str = "") -> str:
    """The last run, drawn the same way from its start to its end (`live`):
    while it goes, Stop and the run that moves on by itself; once it ended,
    the run as it stood and what the page says of the end. Stop is the
    head's where the head has it (`stop_above`). Where the page's headline
    says the recording stopped short at a launch (`head`) and it failed
    there, the page's own sentence of the end is not said: the headline
    says it ended, the line under it how many were recorded, and the Check
    card what a press does with them. One that was stopped or cut short
    keeps it, which says how."""
    going = run["status"] == "running"
    rows = live(run["rows"])
    if going:
        rows = f'<div id="run-live" class="stack gap-3">{rows}</div>'
        stop = None if stop_above else link("check-stop")
        button = (f'<form method="post" action="{e(stop)}" class="rowf"><button type="submit" class="btn line press"'
                  f'{" disabled" if run["stopping"] else ""}>{e(t("start.run.stop"))}</button></form>' if stop else "")
        poll = link("check-state")
        note = f'<p class="small sub measure" id="run-note">{kit.prose(run["note"])}</p>'
        return ('<div class="stack gap-3" id="run" data-state="running"'
                + (f' data-poll="{e(poll)}"' if poll else "") + f'>{button}{rows}{note}'
                f'<p class="vh" role="status" id="run-said">{e(_plain(run["words"]))}</p></div>')
    parts = [rows]
    said_above = head in ("dash.head.rec_failed_at", "dash.head.not_started") and run["status"] == "failed"
    if head == "dash.head.read_failed" and run["status"] == "failed" and run["text"]:
        # The head says the reading did not finish: the card says only what
        # was kept (#1603).
        parts.append(f'<p class="measure" id="run-end">{kit.prose(run["text"])}</p>')
    elif (run["title"] or run["text"]) and not said_above:
        text = f" {_whole_on_hover(kit.prose(run['text']), run)}" if run["text"] else ""
        parts.append(f'<p class="measure" id="run-end"><b>{e(run["title"])}</b>{text}</p>')
    if run["counts"]:
        parts.append(_counts(run["counts"]))
    parts.append(_compared(run, link))
    if run["said"]:
        parts.append(_said(run["said"], run["todo"]))
    elif run["todo"]:
        parts.append(f'<p class="small sub measure">{kit.prose(run["todo"])}</p>')
    parts.append(_left_behind(run, link))
    return f'<div class="stack gap-3" id="run" data-state="{e(run["status"])}">{"".join(parts)}</div>'


def _whole_on_hover(html: str, run: dict[str, Any]) -> str:
    """A sentence that names a folder of recordings from elsewhere by its
    short path (`check.short_folder`), with the whole one in the name's
    `title` (#1730)."""
    whole, short = run.get("folder"), run.get("folder_short")
    if not whole or not short or whole == short:
        return html
    name = f">{e(short)}</code>"
    at = html.find(name)
    if at < 0:
        return html
    opened = html.rfind("<code", 0, at)
    return html[:opened + 5] + f' title="{e(whole)}"' + html[opened + 5:]


def _after(run: dict[str, Any], link: Link, compared: bool = True) -> str:
    """What a run that left a report says beyond the report: what a
    comparison with the report before found, the recordings that were kept,
    and those of no further use, with Delete. Such a run has no card of its
    own, since the board says its counts and the Launches card its launches:
    the Check card says these (`_check`, #1565), all but the comparison
    where the Before and after card says it (`compared` false, #1462)."""
    return (_compared(run, link) if compared else "") + _left_behind(run, link)


def _compared(run: dict[str, Any], link: Link) -> str:
    """What a comparison with the report before found, with the link to
    the whole of it; nothing where the run compared nothing."""
    if not run["compare"]:
        return ""
    after = link("after-of", scenario=run["compared_of"]) if run.get("compared_of") else link("after")
    more = (f' <a class="lnk" href="{e(after)}">{e(t("start.run.see_changes"))}</a>' if after else
            " " + markup("start.run.whole_comparison"))
    # The comparison's own plain reading, where it carries one: a sentence
    # for a person, its "window" the measurement in English as on the
    # comparison's page (#1635). Without one, the two lines `compare` printed.
    said = (kit.prose(compare_page.measurement(run["compare"])) if run.get("compared") == "reading" else
            markup("start.run.compare_says", said=run["compare"]))
    against = run.get("against") or t("start.run.report_before")
    return (f'<p class="small sub measure" id="run-compare">'
            f'{markup("start.run.compared", against=against, said=Html(said), more=Html(more))}</p>')


def _left_behind(run: dict[str, Any], link: Link) -> str:
    """The recordings a run kept, and those of no further use, with Delete."""
    parts = []
    if run.get("kept"):
        parts.append(_kept(run["kept"], bool(link("look"))))
    if run.get("left"):
        parts.append(_leftovers(run["left"], link("left-delete")))
    return "".join(parts)

def _switch(href: str) -> str:
    """After a macrobenchmark's round that wrote no trace, the other way,
    which builds nothing (#1173), as a row: what it is, More to the drawer
    that says what it does, and the screen that shows what it changes in
    `echolot.yml` before anything is changed."""
    more = kit.drawer("switch", t("start.more.switch"), f'<p>{markup("start.switch.text")}</p>')
    return (f'<div class="rd" id="run-switch"><div class="rd-row">{kit.drawn("phone")}<span class="rd-tx">'
            f'<b>{e(t("start.switch.lead"))}</b><span class="rd-sub">{more}</span></span>'
            f'<a class="btn line" href="{e(href)}" id="run-switch-go">{e(t("start.switch.go"))}</a></div></div>')


def own_count() -> str:
    """On a macrobenchmark's card while the form has the field of the
    number of launches: with script off the field stays beside the button
    whichever card is chosen, and a press of this card does not use it."""
    return t("start.card.own_count")


def _card(c: dict[str, Any], field: bool = False, table: bool = False) -> str:
    """One scenario's card: its name, or what it measures in words with the
    name under that; the mark of the one to start with; and the sentence
    that says what it measures and where it stands. A macrobenchmark's card
    says, while the form has the field of the number (`field`), that a press
    of it does not use that number (`own_count`). The names of the marks
    that cut its stretch stand in a quiet line under the sentence. Beside
    the Scenarios table (`table`), whose Recorded column says when each was
    checked, a scenario that was says what it measures alone."""
    start = f' <span class="opt-start">{e(t("start.card.start_here"))}</span>' if c.get("start") else ""
    named = f'<span class="opt-n"><code>{e(c["name"])}</code></span>' if c.get("title") else ""
    text = c["measures"] if table and c.get("checked") and c.get("measures") else c["text"]
    text = f'{text} {own_count()}' if field and c.get("mode") == "gradle" else text
    marks = f'<span class="opt-m">{kit.prose(c["marks"])}</span>' if c.get("marks") else ""
    return (f'<label class="opt"><input type="radio" name="what" form="check-form" value="{e(c["do"] + ":" + c["name"])}"'
            f'{" checked" if c["chosen"] else ""}><span class="rd"></span>'
            f'<span class="opt-t">{e(c.get("title") or c["name"])}{start}</span>{named}'
            f'<span class="opt-d">{kit.prose(text)}</span>{marks}</label>')


def _choices(offer: dict[str, Any], table: bool = False) -> str:
    """One card per scenario of the config, when it names several. A radio:
    the one the page is about is chosen."""
    field = any(c.get("asks") for c in offer["choices"])
    cards = "".join(_card(c, field, table) for c in offer["choices"])
    return (f'<div class="stack gap-3"><h2 class="h2" id="q-what">{e(t("start.choices"))}</h2>'
            f'<div class="opts" role="radiogroup" aria-labelledby="q-what">{cards}</div></div>')


def _pointed(check: dict[str, Any], lines: Sequence[dict[str, Any]], doctor: bool) -> dict[str, Any]:
    """The button's reading with each reason the page shows elsewhere cut to
    a line that points at it, so the page does not say one thing twice: a
    ready line's (`check.offer`'s `no_record`) at its row of the Readiness
    card, and a self-check that did not pass, while its card is drawn
    (`doctor`), at that card. The page that refuses a press,
    and every other page, still says the reason whole."""
    offer = check["offer"]
    red = next((name for (name, _), line in zip(_ROWS[1:], lines[1:], strict=True) if line["tone"] == "red"), None)
    pointer = t("start.form.why_row", row=t("dash.ready." + red)) if red else None
    choices = [{**c, "why": pointer} if pointer and c.get("why") and c.get("why") == c.get("no_record") else c
               for c in offer.get("choices") or ()]
    why = t("start.form.why_doctor") if doctor else offer.get("why")
    return {**check, "offer": {**offer, "choices": choices, "why": why}}


def _why(offer: dict[str, Any], choice: dict[str, Any] | None) -> str | None:
    """Why a press would start nothing now: for every choice, or for this one."""
    return offer.get("why") or (choice or {}).get("why")


def _form(offer: dict[str, Any], run: dict[str, Any] | None, link: Link, report: str | None,
          go_above: bool = False, noted: bool = False) -> str:
    """The button with the line beside it: what a press does, how long it
    takes, and that the code is not touched; or, disabled, why it cannot run.
    After a run that left a report, See the report comes first.

    The page's one primary button is in its head: where that is this one
    (`go_above`), the form has none of its own and the head's is its
    (`form="check-form"`); else the form's is a plain one. Where the note
    above the form already names the step in the way (`noted`), the line
    does not say why again (#1706)."""
    action = link("check")
    choices = offer["choices"]
    several = len(choices) > 1
    choice = next((c for c in choices if c["chosen"]), choices[0] if choices else None)
    why = _why(offer, choice)
    label = choice["label"] if choice else t("start.form.check")
    # With several scenarios and script off, the button cannot follow the
    # choice: it says what holds for every card. "Check the app" is the label
    # of a press that records, and a card may read instead (#556).
    if several and len({c["label"] for c in choices}) > 1:
        label = t("start.form.start")
    def line(c: dict[str, Any]) -> tuple[Any, dict[str, Any]]:
        # Where the head's button reads, the button beside the line is
        # Record again, and the line says what that takes (#1610).
        if go_above and c["do"] == "read" and c.get("anew_hint"):
            return c["anew_hint"], c.get("anew_hints") or {}
        return c["hint"], c["hints"]

    said = "" if why and noted else why or (line(choice)[0] if choice else "")
    if several and not why and len({line(c)[0] for c in choices}) > 1:
        said = t("start.form.each")
    seen = bool(run and run.get("report") and report)
    # What the script needs to follow the choice and the number of launches:
    # each choice's own number to start at, and whether it takes one at all.
    offers = {f'{c["do"]}:{c["name"]}': {
        "label": c["label"], "hint": line(c)[0], "why": _why(offer, c) or "", "hints": line(c)[1],
        "anew": c["do"] == "read" and not offer.get("why") and not c.get("no_record"), "noted": noted,
        "n": c["launches"], "asks": bool(c.get("asks"))} for c in choices}
    hidden = "" if several or not choice else f'<input type="hidden" name="what" value="{e(choice["do"] + ":" + choice["name"])}">'
    # Recordings that wait can be read, or left: the second button records anew.
    anew = ""
    if choice and not offer.get("why") and any(c["do"] == "read" and not c.get("no_record") for c in choices):
        anew = (f'<button type="submit" name="anew" value="1" class="btn line" id="check-anew"'
                f'{"" if choice["do"] == "read" else " hidden"}>{e(t("start.form.record_again"))}</button>')
    see = f'<a class="btn line" href="{e(report)}">{e(t("start.see_report"))}</a>' if seen else ""
    # The line says what a press does, and while the number beside it is
    # wrong, what is wrong with it: a reader in the field hears it change.
    status = ' role="status"' if why else ' aria-live="polite"'
    go = ("" if go_above else
          f'<button type="submit" class="btn line" id="check-go"{" disabled" if why else ""}>{e(label)}</button>')
    return (f'<form method="post" action="{e(action)}" id="check-form" class="rowf go" data-offers="{e(json.dumps(offers))}">'
            f'{hidden}{see}{_count(offer, choice)}{go}'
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
    script off, a macrobenchmark's card says so (`own_count`)."""
    if choice is None or not any(c.get("asks") for c in offer["choices"]):
        return ""
    # Fewer and More step the field by one, with script on: they are drawn
    # hidden, and `start.js` shows them. The field is typed in either way.
    def step(by: str, key: str, icon: str) -> str:
        return (f'<button type="button" class="step-b" data-step="{by}" aria-controls="launches" '
                f'aria-label="{e(t(key))}" hidden>{kit.drawn(icon)}</button>')

    return (f'<div class="go-n" id="launches-f"><label class="go-l" for="launches">{e(t("start.count.label"))}</label>'
            f'<span class="step">{step("-1", "dash.check.fewer", "minus")}'
            f'<input type="number" id="launches" name="launches" min="1" max="{offer["most"]}" step="1" required '
            f'inputmode="numeric" autocomplete="off" value="{choice["launches"]}" aria-describedby="check-hint">'
            f'{step("1", "dash.check.more", "plus")}</span></div>')


def _check(found: dict[str, Any], step: dict[str, Any], link: Link, far_html: str = "", above: str = "",
           table: bool = False, note: str = "", reported: bool = False, compared: bool = True,
           noted: bool = False, far: bool = False) -> str:
    """The Check card: what comes before the first check (`note`, setup's
    `before` where the state has no card of setup's), the choice of a
    scenario when there are several, the number of launches and how long a
    press takes (`_form`), and at its foot the fold that reads recordings
    from elsewhere (`far_html`). `above` is
    the route of the head's button, whose press the card does not repeat.
    `noted` is a note that names the step in the way, which the line beside
    the button then does not point at again.
    While a run goes there is none: nothing in it could be pressed then, and
    the run's card and the head say what runs.

    Once the run left a report that the page's board shows (`reported`), the
    run has no card: the card says what the run left beyond the report
    (`_after`), and See the report is the board's, not the card's (#1565).
    Its line on the comparison is not said where the Before and after card
    says it (`compared` false, #1462).
    A report of recordings from elsewhere is not the board's, and keeps its
    button here, but where the board is the folder's (`far`, #1677)."""
    offer, run = found["offer"], found["run"]
    if run and run["status"] == "running":
        return ""
    several = len(offer["choices"]) > 1
    parts = [note]
    if several:
        parts.append(_choices(offer, table))
    if step.get("note") and "what" in step:
        parts.append(f'<div class="callout">{kit.icon("yellow")}<p class="small">{kit.prose(step["note"])}</p></div>')
    scenario = (run or {}).get("scenario")
    report = (link("report-of", scenario=scenario) if several and scenario else link("report")) if run else None
    if far:
        # The board beside it opens the folder's report (#1677).
        report = None
    elif run and run.get("do") == "elsewhere":
        # Recordings from a folder made a report of their own (#479).
        report = link("elsewhere-report")
    elif reported:
        report = None
    if reported:
        parts.append(_after(run, link, compared))
    parts.append(_form(offer, run, link, report, go_above=above == "check", noted=bool(note) and noted))
    parts.append(far_html)
    return (f'<section class="stack gap-4" id="check" aria-labelledby="check-h">'
            f'<h2 class="t-title" id="check-h">{e(t("dash.check.title"))}</h2>{"".join(parts)}</section>')


def _run_card(found: dict[str, Any], link: Link, above: str = "", head: str = "") -> str:
    """The card of the run on show, under way or once it ended (`_run`): the
    launches, the stages, a wait for the phone and the steps after them, and
    once it ended what the command that failed printed, what it left and the
    other way to measure (`_switch`). It has no button of its own: Stop and
    Check again are the head's (`above`). `head` is the headline's message.
    Where the config names several scenarios, its title names the one the
    run is of, unless it read a folder from elsewhere.
    None where no run is on show."""
    run = found["run"]
    if not run:
        return ""
    counted = any(r.get("launch") or r.get("round") for r in run["rows"])
    parts = [_run(run, link, stop_above=above == "check-stop", head=head)]
    swap = link("switch") if run.get("switch") else None
    if swap:
        parts.append(_switch(swap))
    key = "dash.run.launches" if counted else "dash.run.steps"
    of = run.get("scenario") if len(found["offer"]["choices"]) > 1 and run.get("do") != "elsewhere" else None
    title = markup(key + "_of", scenario=of) if of else e(t(key))
    return (f'<section class="stack gap-4" id="run-card" aria-labelledby="run-h">'
            f'<h2 class="t-title" id="run-h">{title}</h2>{"".join(parts)}</section>')


def _beside(found: dict[str, Any], layout: dash.Layout, compared: bool) -> dict[str, Any]:
    """The run on show as its card says it beside the rest of the page: with
    the Before and after card drawn, the comparison is that card's, and
    beside an open investigation a run that ended done has no card: the
    investigation says what it found. A recording under way keeps its card,
    on a page of its own state (`dash.RECORDING`)."""
    run = found.get("run")
    if not run or run.get("status") != "done" or not (compared or layout.state == dash.HUNTING):
        return found
    if layout.state == dash.HUNTING:
        return {**found, "run": None}
    return {**found, "run": {**run, "compare": None}}


def _launches(offer: dict[str, Any]) -> tuple[str, str] | None:
    """Where the number beside the button starts, and what a comparison
    needs of it. The field is the form's own, beside the button (#1331)."""
    if not any(c.get("asks") for c in offer["choices"]):
        return None
    return t("start.launches.label"), (
        f'<p>{markup("start.launches.where", most=offer["most"])}</p>'
        f'<p class="small sub">{markup("start.launches.how")}</p>')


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
    said = markup("start.commands.text_for", name=choice["name"]) if several else markup("start.commands.text")
    return t("start.commands.label"), f"<p>{said}</p>{lines}"


def _scenarios(view: dict[str, Any], link: Link, titles: dict[str, str]) -> str:
    """The Scenarios card, where the config names several: a row for the
    last report of each. Its name, the words of a benchmark's test where
    there are some (`titles`) with the scenario's id under them; how the
    report stands against the limit, the verdict's pill; a bar of the time
    to the limit with the time as the head says it, a dash with no limit
    (`_to_limit`); how long ago it was recorded (`ready.latest`'s `at`);
    and Report, which opens it. A report not made yet,
    or a file that does not read, is said in the pill and opens nothing.
    The rows' links are one Tab stop (`rove.js`). A report from before the
    config named several scenarios says, in a row of its own right under
    its scenario's, where it is and where the next one goes
    (`ready.latest`'s `old`, a sentence that names the scenario)."""
    rows = []
    for rep in view["latest"]:
        key = rep["key"] or rep.get("scenario") or ""
        title = titles.get(key)
        name = (f'<span class="sc-nm">{e(title)}</span><span class="sc-id mono">{e(key)}</span>' if title
                else f'<span class="sc-nm mono">{e(key)}</span>')
        verdict = rep.get("verdict")
        reads = rep.get("path") is not None and isinstance(verdict, dict)
        href = (link("report-of", scenario=rep["key"]) if rep["key"] else link("report")) if reads else None
        if reads:
            pill, bar = kit.verdict_pill(verdict.get("level")), _to_limit(rep)
        else:
            said = t("dash.scenarios.unread" if rep.get("unread") else "dash.scenarios.none")
            pill, bar = f'<span class="st grey">{kit.icon("grey")}{e(said)}</span>', ""
        go = (f'<a class="sc-go" href="{e(href)}" aria-label="{e(t("dash.scenarios.report_of", scenario=key))}">'
              f'{e(t("dash.scenarios.report"))}{kit.drawn("chev")}</a>' if href else "")
        rows.append(f'<tr data-scenario="{e(key)}"><th scope="row" class="sc-n">{name}</th><td class="sc-st">{pill}</td>'
                    f'<td class="sc-to">{bar}</td><td class="sc-at">{e(rep.get("at") or "")}</td>'
                    f'<td class="sc-go-c">{go}</td></tr>')
        if rep.get("old"):
            rows.append(f'<tr class="sc-old"><td colspan="5"><p class="small sub measure">{kit.prose(rep["old"])}</p>'
                        '</td></tr>')
    head = "".join(f'<th scope="col"{cls}>{e(t(k)) if k else ""}</th>' for k, cls in (
        ("dash.scenarios.name", ""), ("dash.scenarios.status", ""), ("dash.scenarios.to_limit", ""),
        ("dash.scenarios.when", ""), ("", ' class="sc-go-c"')))
    other = kit.drawer("scenario", t("dash.scenarios.other"), f'<p>{markup("dash.scenarios.other_text")}</p>',
                       label=t("dash.scenarios.other"))
    return (f'<section class="stack gap-3" id="scenarios" aria-labelledby="sc-h"><div class="sc-top"><div class="sc-head">'
            f'<h2 class="t-title" id="sc-h">{e(t("dash.scenarios.title"))}</h2>'
            f'<p class="sc-sub">{e(t("dash.scenarios.sub"))}</p></div>{other}</div>'
            f'<table class="sc"><thead><tr>{head}</tr></thead><tbody data-rove>{"".join(rows)}</tbody></table>'
            '</section>')


def _to_limit(rep: dict[str, Any]) -> str:
    """How far a report's time goes to its limit: a bar, red over the limit,
    and the time as the head says it (`_kpi_values`). Over the limit the bar
    is full, and how many times the limit the time is stands beside it, the
    verdict's ratio to one decimal, as its sentence says it ("3.8 times as
    long"). With no limit, a dash: a time with no limit to go to is no
    distance to one, and of a whole recording it is the recording's length;
    the pill says there is no limit. On a phone's width, where no column
    head stands over it, the row drops the dash (#1789). With a limit and no
    time, nothing."""
    verdict = rep["verdict"]
    budget, ratio, took = verdict.get("budget_ms"), verdict.get("ratio"), rep.get("took_ms")
    has = lambda x: isinstance(x, (int, float)) and not isinstance(x, bool)  # noqa: E731
    if not has(budget) or budget <= 0:
        return '<span class="sc-p sc-none"><span class="sc-v">—</span></span>'
    if not has(took) and has(ratio):
        took = budget * ratio
    if not has(took):
        return ""
    ratio = ratio if has(ratio) else round(took / budget, 3)
    said = e(kit.took_said(took, budget)[0])
    if took > budget:
        times = Html(f'<span class="sc-x">{e(t("dash.scenarios.times", n=Figure(f"{ratio:.1f}")))}</span>')
        said = markup("dash.scenarios.over", took=Html(said), times=times)
    over = " over" if verdict.get("level") == plain.NEEDS_ATTENTION else ""
    return (f'<span class="sc-p"><span class="sc-bar{over}" aria-hidden="true">'
            f'<i style="width:{min(100.0, took / budget * 100):.1f}%"></i></span>'
            f'<span class="sc-v">{said}</span></span>')


# The main thread's states on the Launches card, in the report's order and
# by the report's words for them (`report_page._STATES`), each with its colour.
_STATES = (("on_cpu", "ln-on"), ("sleeping", "ln-sleep"), ("waiting_for_cpu", "ln-wait"), ("in_kernel", "ln-kernel"))


def _head_time(kpis: Sequence[dash.Kpi]) -> str | None:
    """The time the head says, as `plain` says it (`_kpi_values`): against
    its limit where there is one. None where the head says no time."""
    took = next((k.value for k in kpis if k.unit == "took"), None)
    limit = next((k.value for k in kpis if k.unit == "limit"), None)
    if took is None or took <= 0:
        return None
    return kit.in_unit(took, *kit.limits_unit(took, limit))


def _spread_card(rep: dict[str, Any] | None, kpis: Sequence[dash.Kpi]) -> str:
    """The Launches card of the report the page is about: the fastest, the
    median and the slowest launch in cells (`ready.latest`'s `spread`), in
    the unit and with the digits of the head's time (`kit.beside`); where
    the fastest and the slowest take a digit more, the median keeps the
    head's, so it reads as the head does; under them how the main thread spent the
    window, one bar of its states' shares, and their key, its times in the
    head's unit and digits too (`kit.one_unit`). The line under its title says how many launches and
    the limit only where the figures beside it do not (`kpis`): no number
    stands twice in one page's head and cards. Nothing where the report has
    neither cells nor a bar."""
    if rep is None:
        return ""
    head = _head_time(kpis)
    cells = ""
    if rep.get("spread"):
        words, times = zip(*rep["spread"], strict=True)
        said = kit.beside(times, head or kit.page_time(max(times)))
        if head:
            # The median is the head's time: it takes the head's digits
            # where the cells beside it took one more (#1779).
            unit, digits = head.split(" ")[1], len(head.split(" ")[0].partition(".")[2])
            said = [kit.said_ms(kit.in_unit(ms, unit, digits)) if w == "median" else x
                    for w, ms, x in zip(words, times, said, strict=True)]
        cells = "".join(
            f'<li class="ln-c{" ln-md" if w == "median" else ""}"><span>{e(t("report.runs." + w))}</span>'
            f'<b>{e(x)}</b></li>' for w, x in zip(words, said, strict=True))
        cells = f'<ul class="ln-cells" style="--n:{len(times)}">{cells}</ul>'
    budget = rep.get("main_thread") or {}
    window = float(budget.get("window_ms") or 0)
    bar = ""
    if window > 0:
        shown = [(k, cls, float(budget.get(k) or 0)) for k, cls in _STATES if float(budget.get(k) or 0) > 0]
        segs = "".join(f'<i class="{cls}" style="flex:{ms:.2f} 1 0"></i>' for _, cls, ms in shown)
        key = "".join(f'<li><i class="ln-sw {cls}"></i>{e(t("report.state." + k))} <b>{e(x)}</b></li>'
                      for (k, cls, _), x in zip(shown, kit.one_unit([ms for *_, ms in shown], head), strict=True))
        spent = t("report.mt.title", took=kit.said_ms(head or plain.hum(window)))
        bar = (f'<p class="ln-l">{e(t("dash.launches.main"))}</p>'
               f'<div class="ln-bar" role="img" aria-label="{e(spent)}">{segs}</div><ul class="ln-key">{key}</ul>')
    if not (cells or bar):
        return ""
    noun = rep.get("noun") if rep.get("noun") in dash.NOUNS else "run"
    budget_ms = (rep.get("verdict") or {}).get("budget_ms")
    units = {k.unit for k in kpis} | {"runs" for k in kpis if k.key.startswith("dash.kpi.runs.")}
    sub = [t(f"report.head.runs.{noun}", n=rep["runs"]) if rep.get("runs") and "runs" not in units else "",
           t("report.head.limit", limit=kit.said_ms(plain.hum_limit(budget_ms)))
           if isinstance(budget_ms, (int, float)) and budget_ms > 0 and "limit" not in units else ""]
    said = " · ".join(x for x in sub if x)
    return (f'<section class="stack gap-3 ln" id="spread" aria-labelledby="ln-h"><div class="ln-head">'
            f'<h2 class="t-title" id="ln-h">{e(t(f"dash.launches.title.{noun}"))}</h2>'
            + (f'<p class="ln-sub">{e(said)}</p>' if said else "") + f'</div>{cells}{bar}</section>')


# ---------------------------------------------------------------------------
# Before and after: the comparison of the report the page is about (#1462)

# Which way a time moved, and the tone of the confidence pill that says so.
_MOVED = {moves.WORSE: "red", moves.SLOWER: "red", moves.BETTER: "green", moves.FASTER: "green"}
# What differed between the two recordings, where it was one thing that the
# caveat pill says in a few words (`moves._UNLIKE`); more, it counts them.
_UNLIKE = ("config", "defaults", "thresholds", "detectors", "environment", "environment-thermal",
           "environment-load", "environment-cores", "sampling", "compile", "environment-thermal-one-side",
           "recording", "version", "trace-processor")


def _ms(value: Any) -> float | None:
    return float(value) if isinstance(value, (int, float)) and not isinstance(value, bool) and value > 0 else None


def _sure(cmp: dict[str, Any], movement: Any, runs: tuple[int, int], noun: str,
          stepper: tuple[int, int] | None = None) -> str:
    """How sure the comparison is of its verdict, in words after the move:
    the comparison's confidence where a move holds at it ("95% sure"); else
    why it cannot say: two reports that are not of one thing, too few
    launches to call a move (`moves.LEAST_RUNS`) or to hold one at that
    confidence (`stats.cut`), a move past the fifth that the launches
    scatter too much to hold, with how many a side would settle it
    (`_unsettled`), or no move that holds. `stepper` is the Check card's
    field of launches where the page draws it, at its number and its most
    (`_stepper_at`): a number a side it can be set to and is under, the
    words name it to set."""
    nb, na = runs
    if movement == moves.NOT_COMPARED:
        return t("dash.after.not_compared")
    if min(nb, na) < moves.LEAST_RUNS:
        return t(f"dash.after.few_to_tell.{noun}")
    if stats.cut(nb, na) is None:
        return t(f"dash.after.few_to_hold.{noun}")
    if movement in _MOVED:
        confidence = cmp.get("confidence") if isinstance(cmp.get("confidence"), (int, float)) else 0.95
        return t("dash.after.sure", n=f"{confidence * 100:.0f}")
    settle = _unsettled(cmp)
    if settle is not None:
        # Not "no clear change" beside +41%: the move is there, and more
        # launches would settle it, as the comparison's page says (#1704).
        # How many a side, a number the Check card's can be held against:
        # "too few" beside "8 + 8" read as a count under the four it asks.
        if settle and stepper is not None and stepper[0] < settle <= stepper[1]:
            # The Check card's field is where a reader sets it: the card
            # names it, so the 5 there is not left beside the 16 (#1738).
            return t(f"dash.after.settle_set.{noun}", n=settle)
        return (t(f"dash.after.settle.{noun}", n=settle) if settle
                else t(f"dash.after.few_to_hold.{noun}"))
    return t("dash.after.unclear")


def _unsettled(cmp: dict[str, Any]) -> int | None:
    """Where the comparison's window moved past the fifth (`change`) and
    the move does not hold, and more launches a side would settle it
    (`shift.more_runs`, `compare._startup`): about how many a side would
    (`shift.runs_needed`), or 0 where it does not say. None for a move
    that is settled, or that more launches would not settle."""
    window = cmp.get("window") if isinstance(cmp.get("window"), dict) else {}
    shift = window.get("shift") if isinstance(window.get("shift"), dict) else {}
    if (window.get("change") not in ("grew", "shrank") or window.get("holds") is not False
            or not isinstance(shift.get("more_runs"), dict)):
        return None
    needed = shift.get("runs_needed")
    return needed if isinstance(needed, int) and not isinstance(needed, bool) and needed > 0 else 0


def _sure_of(cmp: dict[str, Any] | None) -> str | None:
    """How sure a comparison is of its verdict (`_sure`), from its plain
    reading's window: the launches a side, what they are and the verdict's
    movement. None where the reading has no window."""
    reading = (cmp or {}).get("plain")
    window = reading.get("window") if isinstance(reading, dict) else None
    if not isinstance(window, dict):
        return None
    runs = tuple(int((window.get(k) or {}).get("runs") or 1) for k in ("before", "after"))
    noun = window.get("noun") if window.get("noun") in ("launch", "run") else "run"
    return _sure(cmp or {}, (reading.get("verdict") or {}).get("movement"), runs, noun)


def _stepper_at(check: dict[str, Any] | None) -> tuple[int, int] | None:
    """The Check card's field of launches, where it draws one (`_count`):
    the number it starts at and the most it takes. None where the chosen
    scenario takes no number, or there is no Check card."""
    offer = (check or {}).get("offer") or {}
    choices = offer.get("choices") or ()
    choice = next((c for c in choices if c.get("chosen")), choices[0] if choices else None)
    if not choice or not choice.get("asks") or not isinstance(choice.get("launches"), int):
        return None
    most = offer.get("most")
    return (choice["launches"], most) if isinstance(most, int) else None


def _caveat(reading: dict[str, Any]) -> str:
    """What differed between the two besides the app, as a pill: the one
    thing in a few words, or how many there were (the reading's `unlike`
    note, `moves._notes`). Nothing where they were recorded alike."""
    note = next((n for n in reading.get("notes") or () if isinstance(n, dict) and n.get("id") == "unlike"), None)
    if note is None:
        return ""
    ids = [w for w in note.get("warnings") or () if isinstance(w, str)]
    said = (t(f"dash.after.unlike.{ids[0]}") if len(ids) == 1 and ids[0] in _UNLIKE
            else t("dash.after.unlike", n=max(len(ids), 1)))
    return f'<span class="st yellow" id="ba-caveat">{kit.icon("yellow")}{e(said)}</span>'


def _before_after(cmp: dict[str, Any] | None, href: str | None, kpis: Sequence[dash.Kpi],
                  changed: bool = False, stepper: tuple[int, int] | None = None) -> str:
    """Before and after: the comparison beside the report the page is about,
    in a card. Its two medians as bars on one axis that ends at the limit,
    or past it where a time is over, with the limit's line across both, and
    each median at the end of its row, the one after in the move's colour;
    under them, in words, the move in the head's unit and digits, or in
    whole milliseconds where those digits would say it as under their least
    step (`kit.one_unit`), and how sure the comparison is of it (`_sure`), or,
    where both sides are the same recordings, that there is nothing to
    compare; and what differed between the two recordings as a pill
    (`_caveat`). The line under the title counts the launches of each side,
    and names the investigation's round where that is "Before", the one the
    answer's Check again compared with. More says how a move is called and
    leads to the comparison's page. Nothing where the comparison has no two
    times to set apart. Under a head that says the change (`changed`,
    "Slower by 289 ms", #1690), two times under a second are in its whole
    milliseconds, and the move and how sure the comparison is of it stand in
    the head's line, not at the card's foot (#1711, #1729)."""
    reading = (cmp or {}).get("plain")
    window = reading.get("window") if isinstance(reading, dict) else None
    if not isinstance(window, dict):
        return ""
    sides = [window.get("before") or {}, window.get("after") or {}]
    before, after = (_ms(side.get("ms")) for side in sides)
    if before is None or after is None:
        return ""
    noun = window.get("noun") if window.get("noun") in ("launch", "run") else "run"
    budget = _ms(window.get("budget_ms"))
    headed = _head_time(kpis)
    head = headed or kit.page_time(max(before, after))
    movement = (reading.get("verdict") or {}).get("movement")
    top = budget if budget and budget >= max(before, after) else kit.nice_top(max(before, after))
    tone = _MOVED.get(movement, "")
    said_b, said_a = kit.beside([before, after], head)
    delta = after - before
    sign = "+" if delta > 0 else "−" if delta < 0 else ""
    by = sign + kit.one_unit([abs(delta)], head, whole_ms=True)[0]
    pct = f"{sign}{abs(delta) / before * 100:.0f}"
    mark = (f'<i class="ba-lim" style="left:{budget / top * 100:.2f}%"></i>' if budget and budget < top else "")
    rows = "".join(
        f'<span class="ba-l">{e(label)}</span><span class="ba-bar{cls}"><i style="width:{ms / top * 100:.2f}%"></i>'
        f'{mark}</span><b class="ba-v{cls}">{e(said)}</b>'
        for label, ms, said, cls in ((t("cmp.before"), before, said_b, ""),
                                     (t("cmp.after"), after, said_a, f" ba-{tone}" if tone else "")))
    # The axis: from nought to the limit, where both times are within it;
    # else to a round top, with the limit under its line.
    end, limit_said = kit.one_unit([top, budget or top], head)
    if budget and budget >= max(before, after):
        axis = f'<span>0</span><span>{e(t("report.head.limit", limit=limit_said))}</span>'
    else:
        at = budget / top * 100 if budget else None
        lim = (f'<span class="ba-at" style="left:{min(max(at, 12.0), 88.0):.2f}%">'
               f'{e(t("report.head.limit", limit=limit_said))}</span>' if at is not None else "")
        # A label near either end stands in place of that end's own.
        zero = "<span>0</span>" if at is None or at >= 30 else "<span></span>"
        axis = zero + lim + (f"<span>{e(end)}</span>" if at is None or at < 70 else "")
    figures = f'<span></span><span class="ba-ax">{axis}</span><span></span>'
    shown = t("dash.after.said", before=said_b, after=said_a) + (
        " · " + t("report.head.limit", limit=limit_said) if budget else "")
    bars = f'<div class="ba-bars" role="img" aria-label="{e(shown)}">{rows}{figures}</div>'
    moved = t("dash.after.by", by=by, pct=pct) if delta else t("dash.after.same")
    runs = tuple(int(side.get("runs") or 1) for side in sides)
    caveat = _caveat(reading)
    # The same recordings on both sides: why there is no move to say (#1598).
    same = movement == moves.NOT_COMPARED and (reading.get("verdict") or {}).get("reason") == "same"
    # Under a head that says the change, its line says the move and how sure
    # it is (`_subtitle`, #1711): the card's foot says neither again (#1729).
    said = (f'<span id="ba-same">{e(t("dash.after.same_recordings"))}</span>' if same else "" if changed
            else f'<span id="ba-moved">{e(moved)}</span> · '
                 f'<span id="ba-sure">{e(_sure(cmp or {}, movement, runs, noun, stepper))}</span>')
    notes = (f'<p class="ba-d">{said}</p>' if said else "") + (
        f'<div class="ba-notes">{caveat}</div>' if caveat else "")
    filed = compare_page.filed_round(cmp or {})
    sub = t(f"dash.after.sub.{noun}", before=runs[0], after=runs[1], n=runs[1]) + (
        " · " + t("dash.after.sub.round", round=filed[1], n=filed[0]) if filed else "")
    confidence = cmp.get("confidence") if isinstance((cmp or {}).get("confidence"), (int, float)) else 0.95
    rule = t(f"dash.after.rule.{noun}", share=f"{moves.SHARE:.0%}", sure=f"{confidence * 100:.0f}")
    # The one way to the comparison's page is in More, beside how a move is called.
    go = f'<p><a class="lnk" id="ba-go" href="{e(href)}">{e(t("start.run.see_changes"))}</a></p>' if href else ""
    more = kit.drawer("compare", t("dash.after.more"), f"<p>{e(rule)}</p>{go}")
    return (f'<section class="stack gap-3 ba" id="before-after" aria-labelledby="ba-h"><div class="bd-head">'
            f'<div class="sc-head"><h2 class="t-title" id="ba-h">{e(t("dash.after.title"))}</h2>'
            f'<p class="sc-sub">{e(sub)}</p></div>{more}</div>{bars}{notes}</section>')


# ---------------------------------------------------------------------------
# the Checks board and what is flagged for the agent

# The lanes in the board's order: open, a column each, then folded, a row each.
_OPEN, _FOLDED = ("red", "yellow"), ("green", "grey")
_LEVEL = {"red": plain.NEEDS_ATTENTION, "yellow": plain.WORTH_A_LOOK, "green": plain.FINE, "grey": plain.NOT_CHECKED}
# How many tickets an open lane shows before "N more": one lane alone has the
# card's width, and two or more stand side by side.
_SHOWN_ALONE, _SHOWN = 4, 3
# The form the flags are in, and the line that says nothing is flagged.
BOARD_FORM, AGENT_HINT = "board-form", "fa-hint"


class _Noun:
    """What a report's window is, for the colours' sentences."""
    def __init__(self, noun: str) -> None:
        self.noun = noun


def _ticket_said(c: dict[str, Any]) -> str:
    """The line under a ticket's title: where its first row is, a word of the
    page's as text in every language and a name from the code in mono, or
    why the check did not look where it found nothing. Which of the two the
    place is, the board read off it before the page said it in its language
    (`report_page.board`'s `word`): by here `where` may already be a plain
    string in the page's language (`i18n.localised`)."""
    where = c.get("where")
    if where:
        said = e(i18n.said(where))
        return f'<p class="tk-d">{said if c.get("word") else f"<code>{said}</code>"}</p>'
    return f'<p class="tk-d">{kit.prose(c["said"])}</p>' if c["kind"] == "grey" and c.get("said") else ""


def _seen_said(c: dict[str, Any]) -> str:
    """In how many recordings the first row was found, as the report says it."""
    seen = c.get("seen")
    if not seen:
        return ""
    k, n = seen
    noun = c.get("noun") if c.get("noun") in dash.NOUNS else "recording"
    return t(f"report.in_all.{noun}", n=n) if k == n else t(f"report.in_k_of_n.{noun}", k=k, n=n)


def _figure_said(c: dict[str, Any]) -> str:
    """A ticket's figure in the head's units ("0.4 s", "85 ms"), or nothing
    where it has none: the report gives a check whose rows are moments, not
    stretches, no figure (`anr`, `report_page._figure`)."""
    figure = c.get("figure") or ""
    return kit.said_ms(figure) if figure else ""


def _flag(c: dict[str, Any]) -> str:
    """The flag beside a ticket's title: a box of the board's form that hands
    the check to the agent, by its key, as the report's ticks do
    (`dig.asked`). Flagged from the start where the report suggests starting."""
    on = " checked" if c.get("start") else ""
    return (f'<label class="fl"><input type="checkbox" class="fl-i" form="{BOARD_FORM}" name="pick.{e(c["key"])}" '
            f'value="1" data-key="{e(c["key"])}" aria-label="{e(t("dash.board.flag", title=c["title"]))}"{on}>'
            f'{kit.drawn("flag")}</label>')


def _ticket(c: dict[str, Any], href: str | None, flags: bool) -> str:
    """A check on the board: its title, the button that opens what it found
    in the drawer, with the flag beside it, not in it, where a check that
    found something can be handed to the agent; where its first row is; its
    figure, in the units of the head, and in how many recordings it was
    found. The drawer has its sentences, why it matters, and the way to it
    on the report."""
    body = (f'<p>{kit.prose(c["said"])}</p>' + (f'<p>{kit.prose(c["rest"])}</p>' if c.get("rest") else "")
            + (f'<h3 class="more-k">{e(t("report.why"))}</h3><p>{e(c["why"])}</p>' if c.get("why") else "")
            + (f'<p><a href="{e(href)}#check-{e(c["key"])}">{e(t("dash.board.in_report"))}</a></p>' if href else ""))
    title = kit.drawer(f'check-{c["key"]}', c["title"], body, face=e(c["title"]))
    flag = _flag(c) if flags and c["hot"] else ""
    seen, said = _seen_said(c), _figure_said(c)
    figure = (f'<p class="tk-f"><b>{e(said)}</b>' + (f"<span>{e(seen)}</span>" if seen else "") + "</p>") if said else ""
    return f'<li class="tk" id="tk-{e(c["key"])}"><div class="tk-t">{title}{flag}</div>{_ticket_said(c)}{figure}</li>'


def _lane_word(kind: str, cs: Sequence[dict[str, Any]]) -> str:
    """A lane's level in words. The grey lane holds the checks that did not
    look and the ones that found only a marker to move, and says which of
    the two it holds, as the report's legend does."""
    if kind != "grey":
        return kit.word(_LEVEL[kind])
    markers = {c.get("level") == plain.MOVE_MARKER for c in cs}
    if markers == {True}:
        return kit.word(plain.MOVE_MARKER)
    return t("report.legend.grey_both") if True in markers else kit.word(plain.NOT_CHECKED)


def _lane_head(kind: str, cs: Sequence[dict[str, Any]]) -> str:
    return (f'<i class="dt dt-{kind}" aria-hidden="true"></i><span class="lh-w">{e(_lane_word(kind, cs))}</span>'
            f'<span class="lh-c">{len(cs)}</span>')


def _board(rep: dict[str, Any], link: Link, flags: bool, lost: str | None = None, timed: bool = True,
           old: bool = True) -> str:
    """The Checks board of the report the page is about: a lane for each
    level, the ones that need the reader first. Needs attention and Worth a
    look are open, side by side, each with its first tickets (`_SHOWN`) and
    the rest behind "N more", which opens in place; Fine and Not checked are
    a row each, folded, which names its checks and opens in place too. A
    lane with nothing in it is not drawn. With `flags`, a check that found
    something has a flag that hands it to the agent (`_for_agent`). Each
    lane's titles are one Tab stop (`rove.js`). How the colours are chosen
    is in the drawer of the card's head.

    The card says what the report's own card would, and stands in its place
    (#1516): what the report says of its window, and a `hunt.json` that
    does not load (`lost`, where no card of investigations says it), as a
    row above the lanes; at the foot, where it is when it is from before
    the config named several scenarios, unless the page's Scenarios card
    says that under its row (`old` False), and the way to it. The foot does
    not say again what the head and its figures say, the time against its
    limit and how many launches: only where the head has no time (`timed`
    False, as with no limit) does it say the verdict's sentence, the one
    place the time is said."""
    checks = rep.get("checks") or []
    href = (link("elsewhere-report") if rep.get("far") else link("report-of", scenario=rep["key"]) if rep.get("key")
            else link("report"))
    by = {kind: [c for c in checks if c["kind"] == kind] for kind in _OPEN + _FOLDED}
    open_ = [kind for kind in _OPEN if by[kind]]
    shown = _SHOWN_ALONE if len(open_) == 1 else _SHOWN

    def tickets(cs: Sequence[dict[str, Any]]) -> str:
        return f'<ul class="tks" data-rove="in">{"".join(_ticket(c, href, flags) for c in cs)}</ul>'

    lanes = []
    for kind in open_:
        cs = by[kind]
        rest = (f'<details class="tk-more"><summary>{e(t("dash.board.more", n=len(cs) - shown))}</summary>'
                f'{tickets(cs[shown:])}</details>' if len(cs) > shown else "")
        lanes.append(f'<div class="lane {kind}" data-lane="{kind}"><div class="lh">{_lane_head(kind, cs)}</div>'
                     f'{tickets(cs[:shown])}{rest}</div>')
    board = f'<div class="bd{" alone" if len(open_) == 1 else ""}" style="--n:{len(open_)}">{"".join(lanes)}</div>' if lanes else ""
    folded = []
    for kind in (k for k in _FOLDED if by[k]):
        names = ", ".join(f"<span>{e(c['title'])}</span>" for c in by[kind])
        folded.append(f'<details class="lane row {kind}" data-lane="{kind}"><summary class="lh">'
                      f'{_lane_head(kind, by[kind])}<span class="lh-s">{names}</span>{kit.drawn("chev")}'
                      f'</summary>{tickets(by[kind])}</details>')
    colours = kit.drawer("colours", t("report.rule.title"), report_page.colours(_Noun(rep.get("noun") or "recording")),
                         label=t("dash.board.colours"))
    warned = _warned(rep, "notes-board") + (f'<p class="small measure">{kit.prose(lost)}.</p>' if lost else "")
    warned = f'<div class="bd-warn">{warned}</div>' if warned else ""
    verdict = "" if timed else localised((rep.get("verdict") or {}).get("text"))
    said = (f'<p class="measure">{e(verdict)}</p>' if verdict else "") + (
        f'<p class="small sub measure">{kit.prose(rep["old"])}</p>' if old and rep.get("old") else "")
    go = (f'<a class="bd-go" href="{e(href)}">{e(t("start.see_report"))}{kit.drawn("chev")}</a>' if href else "")
    foot = ('<div class="bd-foot">' + (f'<div class="bd-made">{said}</div>' if said else "") + f"{go}</div>"
            if said or go else "")
    return (f'<section class="stack gap-3 board" id="board" aria-labelledby="bd-h"><div class="bd-head"><div class="sc-head">'
            f'<h2 class="t-title" id="bd-h">{e(t("dash.board.title"))}</h2>'
            f'<p class="sc-sub">{e(t("dash.board.sub", n=len(checks)))}</p></div>{colours}</div>'
            f'{warned}<div class="lanes">{board}{"".join(folded)}</div>{foot}</section>')


def _for_agent(rep: dict[str, Any], action: str) -> str:
    """What is flagged on the board for the agent: a row for each check that
    can be flagged, shown while it is (`board.js`; with script off, the
    flags the page was drawn with), its title over where and how much. The
    head's Dig deeper sends the board's form, which is here, to the screen
    before an agent starts (`action`). With nothing flagged, a line says
    what to do, and Dig deeper waits."""
    hot = [c for c in rep.get("checks") or () if c["hot"]]
    rows = []
    for c in hot:
        bits = [x for x in (c.get("where"), _figure_said(c)) if x]
        hidden = "" if c.get("start") else " hidden"
        rows.append(f'<li class="fa-r" id="fa-{e(c["key"])}" data-key="{e(c["key"])}"{hidden}>{kit.drawn("flag")}'
                    f'<span class="tx"><b>{e(c["title"])}</b><span>{e(" · ".join(bits))}</span></span></li>')
    none = " hidden" if any(c.get("start") for c in hot) else ""
    return (f'<section class="stack gap-3 for-agent" id="for-agent" aria-labelledby="fa-h"><div class="sc-head">'
            f'<h2 class="t-title" id="fa-h">{e(t("dash.agent.title"))}</h2>'
            f'<p class="sc-sub">{e(t("dash.agent.sub"))}</p></div>'
            f'<ul class="rows fa-list">{"".join(rows)}</ul>'
            f'<p class="fa-none" id="{AGENT_HINT}"{none}>{e(t("dash.agent.none"))}</p>'
            f'<form id="{BOARD_FORM}" method="post" action="{e(action)}"></form></section>')


def _warned(rep: dict[str, Any], notes_id: str) -> str:
    """What a report says of its window before its figures, as callouts: a
    window that is not the scenario's, as where its anchor missed (#557),
    and what the CLI says of the window beside its length (#927), one line
    whose More opens the notes. The info line with the info icon, a warning
    with the warning one, as the report page draws them (#1167)."""
    warning = (rep.get("verdict") or {}).get("warning")
    anchors = rep.get("anchor_notes") or [] if warning else []
    # One row of the missed anchor, as the report page's banner (#1554): not
    # again under Notes, and its More adds what the row does not say.
    told = "".join(f'<p class="small">{kit.prose(n)}</p>' for n in dict.fromkeys(rep.get("anchor_more") or []))
    told = told if warning else ""
    more = f" {kit.drawer(f'{notes_id}-anchor', t('start.reports.notes'), told)}" if told else ""
    warned = (f'<div class="callout">{kit.icon("red")}<p class="small">{kit.prose(warning)}{more}</p></div>'
              if warning else "")
    notes = [kit.marked(note) for note in rep.get("notes") or [] if note not in anchors]
    if notes:
        said = "".join(f'<div class="callout">{kit.note_icon(warns)}<p class="small">{kit.prose(note)}</p></div>'
                       for warns, note in notes)
        title = t("start.reports.notes")
        more = kit.drawer(notes_id, title, said)
        warned += (f'<div class="callout">{kit.note_icon(any(warns for warns, _ in notes))}'
                   f'<p class="small">{e(title)} {more}</p></div>')
    return warned


def brief(level: Any, name: str, took: Any, line: Any, href: str, see: str) -> str:
    """One report in the list where the page says its verdict elsewhere: its
    pill, its name and its time, the line of when it was made and from what,
    and a button whose words name the report it opens. Not the verdict's
    paragraph: the board says it, or the head and its line."""
    time = f" · {kit.said_ms(plain.hum(took))}" if isinstance(took, (int, float)) and took > 0 else ""
    return (f'<li class="rep"><div class="rowf">{kit.verdict_pill(level)}'
            f'<span class="small sub">{e(name)}{e(time)}</span></div>'
            f'<p class="small sub measure">{kit.prose(line)}</p>'
            f'<div class="rowf"><a class="btn line" href="{e(href)}">{e(see)}</a></div></li>')


def _reports(view: dict[str, Any], link: Link, far_card: str = "", own: bool = True) -> str:
    """The last report of each scenario, then the report of recordings from
    elsewhere (`far_card`). A report opens; what does not read is said, not
    linked. Not `own` where the Scenarios card has the scenarios' reports
    (`_scenarios`), or the board says what the card would (`_board`): then
    the rest alone, and nothing where there is none. Where the board is the
    one scenario's report and the folder's is listed, the scenario's comes
    first, in brief (`brief`), so the list holds both and the verdict is
    said once."""
    several = len(view["latest"]) > 1
    cards = []
    shown = view["latest"][0] if far_card and not own and not several and view["latest"] else None
    if shown and shown.get("path") is not None and shown.get("verdict") is not None:
        href = link("report-of", scenario=shown["key"]) if shown["key"] else link("report")
        if href:
            cards.append(brief(shown["verdict"].get("level"), shown.get("scenario") or "", shown.get("took_ms"),
                               shown.get("plain_beside") or shown["plain"], href, t("start.see_report")))
    for rep in view["latest"] if own else ():
        href = link("report-of", scenario=rep["key"]) if rep["key"] else link("report")
        verdict = rep.get("verdict")
        if rep.get("path") is None or verdict is None or not href:
            name = f'<b>{e(rep["scenario"])}</b> ' if several and rep.get("scenario") else ""
            cards.append(f'<li class="rep empty"><p class="sub">{name}{kit.prose(rep["plain"])}</p></li>')
            continue
        name = f'<span class="small sub">{e(rep["scenario"])}</span>' if rep.get("scenario") else ""
        cards.append(
            f'<li class="rep"><div class="rowf">{kit.verdict_pill(verdict.get("level"))}{name}</div>'
            f'{_warned(rep, f"notes-{len(cards)}")}'
            f'<p class="measure">{e(localised(verdict.get("text")) or "")}</p>'
            f'<p class="small sub measure">{kit.prose(rep["plain"])}</p>'
            f'<div class="rowf"><a class="btn line" href="{e(href)}">{e(t("start.see_report"))}</a></div></li>')
    if far_card:
        cards.append(far_card)
    if not cards:
        return ""
    return (f'<section class="stack gap-3" aria-labelledby="reps-h"><h2 class="h2" id="reps-h">'
            f'{e(t("start.reports.title"))}</h2><ul class="reps">{"".join(cards)}</ul></section>')


def _investigations(view: dict[str, Any], link: Link, but: Any = None) -> str:
    """Every investigation with the reports it filed, newest first, or that
    the file that lists them does not load; all `but` the one the
    Investigation card says (#1462). Nothing where there is none."""
    past = "".join(_investigation(inv, link) for inv in view["investigations"] if but is None or inv.get("n") != but)
    damaged = view.get("hunt_unreadable")
    if not past and not damaged:
        return ""
    lost = f'<p class="small measure">{kit.prose(damaged)}.</p>' if damaged else ""
    listed = f'<ul class="invs">{past}</ul>' if past else ""
    more = kit.drawer("investigations", t("start.invs.title"), f'<p>{e(t("start.invs.lead"))}</p>')
    return (f'<section class="stack gap-3" aria-labelledby="invs-h"><div class="rowf"><h2 class="h2" id="invs-h">'
            f'{e(t("start.invs.title"))}</h2>{more}</div>{lost}{listed}</section>')


# The rounds the Investigation card lists, the last ones.
_ROUNDS_SHOWN = 4
# How long an investigation ran, in words, by the unit it is said in.
_SPAN_SAID = {"m": "ready.span.m", "h": "ready.span.h", "d": "ready.span.d"}


def _inv_span(seconds: float) -> str:
    """How long an investigation has run or ran, in words, rounded as the
    list of investigations says it (`hunt._ran_for`): "2 hours", "27 days"
    (#1620). Nothing under a minute: "0 minutes" says nothing of it."""
    mins = seconds / 60
    if mins < 1:
        return ""
    n, unit = ((round(mins), "m") if mins < 90 else (round(mins / 60), "h") if mins < 2880
               else (round(mins / 1440), "d"))
    return t(_SPAN_SAID[unit], n=n)


def _inv_card(dug: dict[str, Any] | None, link: Link, foot: bool = True) -> str:
    """The Investigation card: the open investigation, or the one the agent
    answered (`dug`, `ui._dug`): its question, three figures (the rounds it
    filed, the launches they recorded, the causes of its answer, a dash
    while it has none), and its rounds as steps, the last ones, each with
    what its report measured (`answer_page.round_facts`). While an agent the
    page started is at work, the round it is in says what it does now, and
    the card says it is running; the way to the investigation's own page is at
    its foot. Nothing where there is none to read."""
    found = (dug or {}).get("found")
    hunt = (found or {}).get("hunt")
    if not isinstance(hunt, dict):
        return ""
    reports = found.get("reports") or {}
    # The report it is set against is said apart, and is none of its rounds (#1718).
    rounds = answer_page.rounds_of(hunt, reports)
    ref = answer_page.reference_of(hunt, reports)
    before = (f'<p class="inv-before" id="inv-before">{answer_page.before_said(ref)}</p>'
              if ref is not None else "")
    agent = dug.get("agent") or {}
    running = agent.get("status") == "running" and agent.get("hunt") == hunt.get("n")
    is_open = (hunt.get("status") or "open") == "open"
    opened, ended = when_epoch(hunt.get("opened_at")), when_epoch(hunt.get("closed_at")) if not is_open else None
    now = dug.get("now")
    took = (ended if ended is not None else now) - opened if opened is not None and (ended or now) else None
    span = _inv_span(took) if took is not None else ""
    sub = (t("dash.inv.open_for" if is_open else "dash.inv.closed_after", span=span) if span
           else t("dash.inv.open" if is_open else "dash.inv.closed"))
    pill = (f'<span class="st blue" id="inv-going"><span class="inv-pulse" aria-hidden="true"></span>'
            f'{e(t("dash.inv.running"))}</span>' if running else "")
    question = answer_page.asked(hunt)
    asked = f'<p class="inv-q">{e(t("dash.inv.question", question=question.strip()))}</p>' if question.strip() else ""
    recorded = sum(answer_page.runs_of(report) for _, report in rounds if report is not None)
    verdict = hunt.get("verdict")
    causes = answer_page.causes_of(verdict) if isinstance(verdict, dict) else None
    figures = "".join(
        f'<div class="inv-f"><b>{e(said)}</b><span>{e(label)}</span></div>'
        for said, label in ((str(len(rounds)), t("dash.inv.rounds", n=len(rounds))),
                            (str(recorded), t("dash.inv.recorded", n=recorded)),
                            (str(causes), t("dash.inv.causes", n=causes)) if causes is not None
                            else ("—", t("dash.inv.causes_none"))))
    n = hunt.get("n")
    doing = dig_page.phase_words(agent.get("phase")) if running else ""
    steps = [_inv_step(n, rounds, i, link, doing if running and i == len(rounds) - 1 else "")
             for i in range(max(len(rounds) - _ROUNDS_SHOWN, 0), len(rounds))]
    if running and not rounds:
        # Before its first round the agent's work is a step with no round.
        steps.append(f'<li class="inv-s now"><span class="inv-x">{e(t("dash.inv.now"))}<span class="inv-doing">'
                     f'{e(doing)}</span></span><span class="inv-pulse" aria-hidden="true"></span></li>')
    listed = f'<ol class="inv-steps" data-rove="in">{"".join(steps)}</ol>' if steps else ""
    # The earlier rounds are on the investigation's page, where its foot leads.
    href = link("answer-of", n=n) if isinstance(n, int) else None
    # Where the head's press opens the investigation, the card's foot does
    # not say it again (#1698).
    go = (f'<div class="bd-foot"><a class="bd-go" href="{e(href)}">{e(t("dash.inv.go"))}'
          f'{kit.drawn("chev")}</a></div>' if href and foot else "")
    return (f'<section class="stack gap-3 inv-card" id="investigation" aria-labelledby="inv-h"><div class="bd-head">'
            f'<div class="sc-head"><h2 class="t-title" id="inv-h">{e(t("dash.inv.title"))}</h2>'
            f'<p class="sc-sub">{e(sub)}</p></div>{pill}</div>{asked}<div class="inv-fs">{figures}</div>'
            f'{before}{listed}{go}</section>')


def _inv_step(n: Any, rounds: list[tuple[int, Any]], i: int, link: Link, doing: str = "") -> str:
    """One round of the Investigation card: its name, which opens its
    report, and what it changed against the round before it, the time it
    took and by how much it moved, so that the steps read as the
    investigation went; the first, or one after a round with no time, what
    it measured. The round the agent is in (`doing`, what it does now) has
    the pulse in place of the tick: the head counts it as the round it is
    on."""
    k, report = rounds[i]
    href = link("hunt-report", n=n, k=k) if report is not None and isinstance(n, int) else None
    name = (f'<a href="{e(href)}" aria-label="{e(t("start.inv.report_label", n=n, k=k))}">'
            f'{e(t("answer.round", n=k))}</a>' if href else e(t("answer.round", n=k)))
    if report is None:
        line = t("answer.round_unread")
    else:
        facts = answer_page.round_facts(report)
        took = answer_page.round_ms(report)
        prev_k, prev = rounds[i - 1] if i > 0 else (None, None)
        before = answer_page.round_ms(prev) if prev is not None else None
        if took and before:
            # Both times in the unit and digits the larger is said in, and the
            # move between them as they read: none where they read alike.
            number, unit = plain.hum(max(took, before)).split(" ")
            digits = max(len(number.partition(".")[2]), 1 if unit == "s" else 0)
            now_, was = (float(kit.in_unit(ms, unit, digits).split(" ")[0]) for ms in (took, before))
            said = kit.said_ms(kit.in_unit(took, unit, digits))
            step = abs(now_ - was) * (1000 if unit == "s" else 1)
            by = ("+" if now_ > was else "−") + kit.said_ms(kit.in_unit(step, unit, digits))
            facts = [t("dash.inv.moved", took=said, by=by, prev=prev_k) if now_ != was
                     else t("dash.inv.same", took=said, prev=prev_k), facts[-1]]
        line = " · ".join(facts)
        line = line[:1].upper() + line[1:]
    now = f'<span class="inv-doing">{e(doing)}</span>' if doing else ""
    mark = ('<span class="inv-pulse" aria-hidden="true"></span>' if doing
            else kit.drawn("fine") if report is not None else "")
    return (f'<li class="inv-s{" now" if doing else ""}"><span class="inv-x">{name}<span>{e(line)}</span>{now}</span>'
            f'{mark}</li>')


# The causes the Causes card lists; the rest are on the answer's page.
_CAUSES_SHOWN = 5


def _cause_do(c: dict[str, Any]) -> str:
    """A cause's second line on the Causes card: its fix, the first line of
    it, cut to the row's width where it is longer, and how sure the agent
    is. The whole fix is on the answer's page. Only what the cause has, and
    nothing where it has neither."""
    fix = c["fix"].splitlines()[0].strip() if c["fix"] else ""
    sure = c["confidence"]
    if not (fix or sure):
        return ""
    return ('<div class="cz-do">' + (f'<span class="cz-fix">{kit.prose(fix)}</span>' if fix else "")
            + (f'<span class="cz-sure">{e(sure)}</span>' if sure else "") + "</div>")


def _causes_card(dug: dict[str, Any] | None, link: Link) -> str:
    """The Causes card, beside the agent's answer (`dug`, `ui._dug`): a row
    for each cause it names, in its order. On the row's first line stand its
    title, which opens the cause on the answer's page, and its figures: what
    it costs as measured, and what its fix should win back, which is the
    agent's estimate and reads as one. Under it, what to do, on one line,
    and how sure the agent is, a word (#1626); then where it is, each place
    in mono, the file and its lines. Every figure of the card in one unit, as
    exact as the answer's page gives it. Nothing where there is no answer."""
    hunt = (((dug or {}).get("found") or {}).get("hunt")) or {}
    verdict = hunt.get("verdict")
    if not isinstance(verdict, dict):
        return ""
    n = hunt.get("n")
    found = answer_page.causes(verdict)
    shown = found[:_CAUSES_SHOWN]
    spans = [s for c in shown for s in (c["cost"], c["expected"]) if s]
    # The agent's figures as exact as the answer's page gives them: ms under
    # a second, else seconds to two digits; one unit for the card.
    unit, digits = ("s", 2) if spans and max(v for s in spans for v in s) >= 1000 else ("ms", 0)
    page = link("answer-of", n=n) if isinstance(n, int) else None

    def said(span: tuple[float, float]) -> str:
        low, high = (kit.said_ms(kit.in_unit(v, unit, digits)) for v in span)
        return low if low == high else f"{low.rsplit(maxsplit=1)[0]}–{high}"

    rows = []
    for c in shown:
        title = e(c["title"])
        if page:
            # The arrow ends the title's last line, never one of its own (#1625): a no-break space joins it to
            # the last word, and the two keep to one line, since a browser may break before a drawing anyway.
            head, gap, last = c["title"].rpartition(" ")
            title = (f'<a href="{e(page)}#{e(c["key"])}">{e(head)}{gap}'
                     f'<span class="cz-end">{e(last)}\u00a0{kit.drawn("chev")}</span></a>')
        cost = f'<b class="cz-cost">{e(said(c["cost"]))}</b>' if c["cost"] else ""
        back = (f'<span class="st plain cz-est">{e(t("dash.causes.est", figure=said(c["expected"])))}</span>'
                if c["expected"] else "")
        do = _cause_do(c)
        places = c["where"]
        at = "".join(f'<code class="cz-at">{e(p.rpartition("/")[2])}</code>' for p in places[:2])
        more = f'<span class="small sub">{e(t("dash.causes.more_places", n=len(places) - 2))}</span>' if len(places) > 2 else ""
        rows.append(f'<li class="cz-r"><div class="cz-top"><span class="cz-t">{title}</span>'
                    f'<span class="cz-fig">{cost}{back}</span></div>{do}'
                    + (f'<div class="cz-where">{at}{more}</div>' if places else "") + "</li>")
    rest = len(found) - len(shown)
    body = (f'<ol class="cz-list" data-rove="in">{"".join(rows)}</ol>' if rows
            else f'<p class="small sub">{e(t("dash.causes.none"))}</p>')
    later = f'<p class="small sub">{e(t("dash.causes.rest", n=rest))}</p>' if rest > 0 else ""
    return (f'<section class="stack gap-3 cz-card" id="causes-card" aria-labelledby="cz-h"><div class="sc-head">'
            f'<h2 class="t-title" id="cz-h">{e(t("dash.causes.title"))}</h2>'
            f'<p class="sc-sub">{e(t("dash.causes.sub"))}</p></div>{body}{later}</section>')


def _investigation(inv: dict[str, Any], link: Link) -> str:
    n = inv.get("n")
    # The state in the reader's language; one the CLI does not write, as hunt.json has it.
    said = {"open": "start.inv.open", "concluded": "start.inv.concluded", "abandoned": "start.inv.abandoned"}
    state = (t("start.inv.open_now") if inv["current"] and inv["status"] == "open"
             else t(said[inv["status"]]) if inv["status"] in said else inv["status"])
    head = (f'<p class="inv-h"><b>{e("#" + str(n) if n else t("start.inv.earlier"))}</b>'
            f'<span class="small sub">{answer_page.day(inv["opened_at"]) or "—"} · {e(state)}</span></p>')
    question = f'<p>{e(answer_page.asked(inv))}</p>' if inv["question"] else ""
    did = f'<p class="small sub">{kit.prose(inv["plain"])}</p>'
    came = f'<p class="small">{e(inv["conclusion"])}</p>' if inv.get("conclusion") else ""
    opens = []
    # Its own page first: the agent's answer, or the rounds of one without.
    own = link("answer-of", n=n) if n else None
    if own:
        opens.append(f'<a href="{e(own)}" aria-label="{e(t("start.inv.page_label", n=n, page=inv["page"]))}">'
                     f'{e(inv["page"])}</a>')
    for k in inv["reports"] if n else ():
        href = link("hunt-report", n=n, k=k)
        if href:
            opens.append(f'<a href="{e(href)}" aria-label="{e(t("start.inv.report_label", n=n, k=k))}">'
                         f'{e(t("start.inv.report", k=k))}</a>')
    filed = f'<p class="inv-r small">{"".join(opens)}</p>' if opens else ""
    lost = ""
    if inv["unread"]:
        which = ", ".join(str(k) for k in inv["unread"])
        said = t("start.inv.unread_one" if len(inv["unread"]) == 1 else "start.inv.unread_some", which=which)
        lost = f'<p class="small sub">{e(said)}</p>'
    return f'<li class="inv">{head}{question}{did}{came}{filed}{lost}</li>'


def _behind(pairs: Sequence[tuple[str, str]]) -> str:
    """The CLI's own words behind a row: which command says it, and what, as
    the terminal prints it. They are a quote, in English in every language
    and in the terminal's face (#1548): the page says the row in its own
    words above them."""
    return "".join(f'<p class="says"><span class="who">{e(who)}</span> <code class="out">{e(said.replace("`", ""))}</code></p>'
                   for who, said in pairs)


def _repo_read(view: dict[str, Any]) -> str:
    """When `scan` read the repository, where the server keeps that reading
    between pages (#931), as `ready.read` says it."""
    said = view.get("repo_read")
    return f" {kit.prose(said)}" if said else ""


def _settings(view: dict[str, Any], launches: Sequence[tuple[str, str]] = (),
              limit: dict[str, Any] | None = None, ready: str = "", ran: str | None = None) -> str:
    """All settings, a drawer the gear of the top bar opens (`kit.panel`):
    first the Readiness card where the state draws none (`ready`), so that
    what the computer, the phone and the app are is a press away from every
    state; where the number of launches beside the button starts and the commands
    the button runs (`launches`), every setting the page reads, then what
    `echolot` prints behind the sentences the page says in its own words. All
    but the time limit (`limit`, `limit_page.setting`) is read-only. The
    config's sentence names the scenario the page is about: `ran`, that of a
    check that ended done (`_ran`), where the reading has a sentence for it,
    else the one the reading names."""
    rows = list(launches or ())
    for row in [*view["settings"], *view["behind"]]:
        more = "".join(f'<pre class="yaml" tabindex="0">{e(text)}</pre>' if "\n" in text
                       else f"<p>{kit.prose(text)}</p>" for text in row.get("more") or ())
        if limit and row.get("kind") == "limit":
            # The field stands in place of the line to edit; a reason not to
            # change the file stands before it.
            more = limit["html"] + (more if limit.get("keep") else "")
        each = ""
        if row.get("each"):
            items = "".join(
                "<li>" + (f'<b>{e(i18n.detector(th["id"], "title", th["title"]))}</b> ' if th.get("title") else "") + f'<code>{e(th["id"])}</code> '
                + (f'<span>{kit.prose(th["numbers"])}</span> ' if th.get("numbers") else "")
                + f'<span class="sub">{e(th["source"])}</span></li>' for th in row["each"])
            each = kit.fold(t("start.settings.each"), f'<ul class="each">{items}</ul>')
        text = (row.get("ran") or {}).get(ran) or row.get("text")
        said = f'<p>{kit.prose(text)}</p>' if text else ""
        rows.append((row["label"], f'{said}{more}{each}{_behind(row.get("behind") or ())}'))
    intro = markup("start.settings.intro_limit" if limit and not limit.get("keep") else "start.settings.intro")
    intro = f'<p class="small sub measure">{intro}</p>'
    folder = f'<p class="small sub">{markup("start.settings.read_from", project=view["project"])}{_repo_read(view)}</p>'
    # The sound at the end of a run is the browser's, not the project's: it
    # comes first, apart from what the page reads of the project.
    return kit.panel("settings", t("start.settings.title"),
                     f'{kit.sound()}{ready}{intro}{kit.pairs(rows, "props settings")}{folder}')


# ---------------------------------------------------------------------------
# the head and the grid, as `dash.layout` lays them out

# What stands for each card of `dash.layout` until the card is drawn as one
# of its own: the parts of the page as it was. A part stands once, at the
# first card that names it, and one that no card names is not drawn: the
# page shows its state's cards and nothing under them, and what else there
# is to read is a page of the rail, a drawer or All settings away. The run's
# card has the Check card under it, whose form the head's Check again sends,
# and holds a wait for the phone as a row; it says what a comparison found,
# so it stands for the card of before and after too. A run that left the
# report the board shows has no card: the board and the Launches card say
# it, and the Check card what it left beyond them (`_after`). The Check card has the
# next step under it where that step is not the button's: on a page that
# reads only, the command a person types in place of the press.
_PARTS: dict[str, tuple[str, ...]] = {
    "setup": ("setup", "next"), "doctor": ("next",), "ready": ("ready",),
    "check": ("check", "next"), "run": ("run", "check"), "cooling": ("run",), "launches": ("launches", "run"),
    "scenarios": ("scenarios", "reports"), "board": ("board", "reports"), "investigations": ("investigations",),
    "investigation": ("inv", "dig", "investigations"), "for_agent": ("for_agent", "dig"), "causes": ("causes", "dig"), "compare": ("compare", "run"),
}
# The part that holds each form of `_OWN_FORM`.
_FORM_PART = {"check": "check", "setup": "setup", "doctor": "next", "dig-ask": "for_agent"}

# A press of the primary action that is a form's, by its route: the form it
# submits and the id of its button. The check's and setup's forms are drawn
# in their cards with the fields the press sends; the head's button is
# theirs (`form=`) and the card draws none of its own.
_OWN_FORM = {"doctor": ("doctor-form", "doctor-go", "doctor-rows"), "dig-ask": (BOARD_FORM, "board-go", AGENT_HINT),
             "check": ("check-form", "check-go", "check-hint"), "setup": ("setup-form", "setup-go", "setup-hint")}
# A press that sends nothing but itself: a form of its own in the head.
_BARE = ("check-stop", "dig-stop")
_GO = "dash-go"
# The icon before a primary button's label, by its label: a press that
# records or reads plays, one that stops stops. Set it up has none.
_ICONS = {"dash.primary.check": "play", "dash.primary.read": "play", "dash.primary.check_again": "play",
          "dash.primary.stop": "stop", "dash.primary.doctor": "computer", "dash.primary.dig": "dig",
          "start.refresh": "refresh"}


def _headline(lay: dash.Layout, titles: dict[str, str], compared: dict[str, Any] | None = None) -> str:
    """The headline in words. A report's is what it measured and the time
    the verdict judges, said as the figures say it (`kit.took_said`): the
    scenario by its title where the card has one, else by its name, else
    the launch, run or recording. A time the verdict did not judge is the
    launch's, run's or recording's alone, as its figure names it: it is not
    the scenario's (#1540). With no limit, a time under a second is in
    whole milliseconds (#1686). A report worse than the one before it, with no
    limit crossed, heads with the change, as the comparison's page heads
    ("Slower by 289 ms", #1690)."""
    n, key = lay.headline.numbers, lay.headline.key
    if key == "dash.head.worse":
        said = moves.said_verdict((compared or {}).get("plain") or {})[0]
        return str(i18n.said(said)) if said is not None else t("dash.head.worse")
    if key != "dash.head.took":
        return t(key)
    scenario = n.get("scenario") if n.get("judged", True) and not n.get("far") else None
    what = (t("elsewhere.card") if n.get("far") else None) or titles.get(scenario) or scenario \
        or t(f"dash.what.{n['noun']}")
    if n.get("unlimited") and n["took"] < 1000:
        # A time under a second with no limit beside it, in whole
        # milliseconds, as the comparison says one (#1686).
        return t(key, what=str(what), took=kit.said_ms(f"{n['took']:.0f} ms"))
    return t(key, what=str(what), took=kit.took_said(n["took"], n["limit"])[0])


def _subtitle(lay: dash.Layout, view: dict[str, Any], check: dict[str, Any] | None,
              compared: dict[str, Any] | None = None) -> list[str]:
    """The line under the headline, in pieces the page sets apart: the
    headline's numbers in words (the launch of a check, the round of an
    investigation, how a report's time stands to its limit, or that it was
    not checked against it, and how long ago it was recorded, what a press
    records or reads); before the project is set up, what that asks of the
    reader. Never the app and scenario: the
    top bar says them. Never a figure the row under it says: the limit and
    the launches are the figures'. Why the computer, the phone or the app
    is not ready is its cards'."""
    n, key = lay.headline.numbers, lay.headline.key
    if key == "dash.head.recording":
        return [_recording_sub(n)]
    if key == "dash.head.rec_failed_at":
        return [t("dash.sub.rec_failed_at", launch=n["launch"], n=n["recorded"])]
    if key == "dash.head.not_started":
        return [str(i18n.said(n["cause"]))] if n.get("cause") else []
    if key == "dash.head.hunting" and n.get("round"):
        return [t("dash.sub.hunting", round=n["round"])]
    if key == "dash.head.answer" and n.get("rounds"):
        return [t("dash.sub.answer", n=n["rounds"])]
    if key == "dash.head.setup":
        return [t("dash.sub.setup")]
    if key == "dash.head.ready":
        return ([t("dash.sub.to_read", n=n["read"])] if n.get("read")
                else [t("dash.sub.to_record", n=n["record"])] if n.get("record") else [])
    if lay.state not in (dash.REPORT_OK, dash.REGRESS):
        return []
    out = []
    took = moves.said_took((compared or {}).get("plain") or {}) if key == "dash.head.worse" else None
    if took is not None:
        # The two times the change is between, as the comparison's page says
        # them, with no full stop: a piece of the line, as the others are.
        out.append(str(i18n.said(took)).rstrip("."))
        # And how sure the comparison is of it, which the Before and after
        # card leaves to this line (#1711).
        sure = _sure_of(compared)
        if sure:
            out.append(sure)
    elif n.get("ratio") is not None:
        out.append(_against(n["ratio"]))
    elif n.get("unlimited"):
        out.append(t("plain.verdict.word.no_limit"))
    elif n.get("judged") is False:
        # In its figure's words: the time is there, and not checked (#1540).
        out.append(t("dash.sub.not_checked"))
    faster = _faster_than_before(compared) if took is None else None
    if faster:
        # The step the reader just took, where they look first: a check
        # that got faster than the one before, not only in the last card of
        # the column (#1705).
        out.append(t("dash.sub.faster", pct=faster))
    rep = dash.report_of((check or {}).get("offer") or {}, view.get("latest") or ())
    if rep is not None and rep.get("at"):
        out.append(str(rep["at"]))
    return out


def _faster_than_before(compared: dict[str, Any] | None) -> str | None:
    """By how many percent the check got faster than the one before, where
    its comparison holds the move for the better (`moves.BETTER`, or
    `moves.FASTER` under a fifth) and has the launches a side to be sure of
    it (`_sure`): whole, as the Before and after card says it. None where it
    holds none, where the card says the launches are too few, or where the
    two times round to one."""
    reading = (compared or {}).get("plain")
    verdict = reading.get("verdict") if isinstance(reading, dict) else None
    window = reading.get("window") if isinstance(reading, dict) else None
    if (not isinstance(verdict, dict) or verdict.get("movement") not in (moves.BETTER, moves.FASTER)
            or not isinstance(window, dict)):
        return None
    runs = [int((window.get(k) or {}).get("runs") or 1) for k in ("before", "after")]
    if min(runs) < moves.LEAST_RUNS or stats.cut(*runs) is None:
        # Not "33% faster" over a card that says too few to be sure of it.
        return None
    before, after = _ms(verdict.get("before_ms")), _ms(verdict.get("after_ms"))
    if before is None or after is None or after >= before:
        return None
    pct = round((before - after) / before * 100)
    return str(pct) if pct >= 1 else None


def _against(ratio: float) -> str:
    """How a time stands to its limit, which a reader cannot take for the
    limit itself: a share of it ("60% of the limit"), or from a tenth over
    on, how many times as long, to one decimal as the verdict's sentence
    says it ("3.8 times as long as the limit")."""
    if ratio >= 1.1:
        return t("dash.sub.times", n=Figure(f"{ratio:.1f}"))
    return t("dash.sub.share", n=f"{ratio * 100:.0f}")


def _timed(lay: dash.Layout) -> tuple[dash.Kpi, ...]:
    """The figures the page says its times by: the row's, and the time the
    head says where the row leaves it to the head, so the
    limit and the cards say their times in its unit and digits."""
    n = lay.headline.numbers
    if (lay.headline.key != "dash.head.took" or any(k.unit == "took" for k in lay.kpis)
            or not isinstance(n.get("took"), (int, float)) or n.get("limit") is None):
        return lay.kpis
    return (dash.Kpi(f"dash.kpi.took.{n['noun']}", n["took"], "took"), *lay.kpis)


def _kpi_values(kpis: Sequence[dash.Kpi], took: float | None = None) -> list[str]:
    """Each figure as the page says it: a time and its limit in one unit and
    with the same digits (`kit.took_said`), as the head and the cards say them;
    a count as it is. `took` is the head's time, where no figure says it."""
    took = next((k.value for k in kpis if k.unit == "took"), took)
    limit = next((k.value for k in kpis if k.unit == "limit"), None)
    said = {}
    if took is not None:
        said["took"], said["limit"] = kit.took_said(took, limit)
    return [said[k.unit] if k.unit in said else str(k.value) for k in kpis]


def _kpis(kpis: Sequence[dash.Kpi], took: float | None = None) -> str:
    """Up to four figures, each over its label, on the left column's four
    columns; a time with a pill that says where it stands against its
    limit. A limit with no time beside it is said in the unit and digits of
    the head's time (`took`)."""
    if not kpis:
        return ""
    kpis = kpis[:4]

    # The pill says the verdict in the words the report's card says it in.
    items = "".join(f'<div class="dash-kpi"><dt>{e(t(k.key, n=k.value))}</dt>'
                    f'<dd>{e(v)}{kit.verdict_pill(k.against) if k.against else ""}</dd></div>'
                    for k, v in zip(kpis, _kpi_values(kpis, took), strict=True))
    return f'<dl class="dash-kpis" aria-label="{e(t("dash.kpis"))}">{items}</dl>'


def _dig_href(view: dict[str, Any], check: dict[str, Any] | None, link: Link) -> str | None:
    """Where Dig deeper is pressed: on the report the page is about, which
    names the checks to dig into; with no report that reads, on the open
    investigation's own page."""
    rep = dash.report_of((check or {}).get("offer") or {}, view.get("latest") or ())
    if rep is not None:
        return link("report-of", scenario=rep["key"]) if rep.get("key") else link("report")
    open_ = next((inv for inv in view.get("investigations") or () if inv.get("current") and inv.get("n")), None)
    return link("answer-of", n=open_["n"]) if open_ else None


def _primary(lay: dash.Layout, link: Link, href: str | None, forms: set[str],
             choice: dict[str, Any] | None = None, why: str | None = None,
             hunt: str | None = None) -> tuple[str, str | None]:
    """The page's one primary button, its icon before its label, and its id:
    a form's own where its card has the form (`forms`), a form of its own
    where the press sends nothing else, and a link where the press is made
    on another page (`href`). A form's button that is off now stays the
    form's, which its card's script turns on. Where nothing on this page can
    make the press, there is no button: the headline names the step. The id
    is None for a button that is off, or none: nothing to lead the focus
    to.

    A check whose card the state does not draw is a form of its own too: it
    sends the choice the page is about (`choice`), and where that choice
    takes a number of launches, the one it starts at. Off, it says why on
    hover (`why`), since no card under it says that. `hunt` is the page of
    the investigation open, which a press that opens it goes to."""
    p = lay.primary
    label = (kit.drawn(_ICONS[p.key]) if p.key in _ICONS else "") + e(t(p.key))
    off = "" if p.enabled else " disabled"
    if p.target in _OWN_FORM and p.target in forms:
        form, id_, hint = _OWN_FORM[p.target]
        return (f'<button type="submit" form="{form}" class="btn primary" id="{id_}" aria-describedby="{hint}" '
                f'data-dash{off}>{label}</button>', id_ if p.enabled else None)
    if p.target == "check" and choice:
        go = _GO if p.enabled else None
        return _check_press(link, choice, label, "btn primary", _GO, None if p.enabled else why or ""), go
    action = link(p.target) if p.target in _BARE else None
    if action and p.enabled:
        return (f'<form method="post" action="{e(action)}"><button type="submit" class="btn primary" '
                f'id="{_GO}">{label}</button></form>', _GO)
    if p.target == "dig-ask" and href and p.enabled:
        return f'<a class="btn primary" id="{_GO}" href="{e(href)}">{label}</a>', _GO
    if p.target == "hunt-open" and hunt:
        # An investigation from a terminal: its own page (#1698).
        return f'<a class="btn primary" id="{_GO}" href="{e(hunt)}">{label}</a>', _GO
    anew = link("anew") or link("start") if p.target == "refresh" else None
    if anew:
        return (f'<a class="btn primary" id="{_GO}" href="{e(anew)}" title="{e(t("start.refresh_hint"))}">'
                f'{label}</a>', _GO)
    return "", None


def _check_press(link: Link, choice: dict[str, Any], label: str, cls: str, id_: str, why: str | None = None) -> str:
    """A check as a form of its own (`label` already escaped): it sends the
    choice the page is about, and where that choice takes a number of
    launches, the one it starts at. Off (`why` not None), it says why on
    hover."""
    sent = f'<input type="hidden" name="what" value="{e(choice["do"] + ":" + choice["name"])}">'
    if choice.get("asks"):
        sent += f'<input type="hidden" name="launches" value="{e(str(choice["launches"]))}">'
    off = "" if why is None else (f' title="{e(why.replace("`", ""))}"' if why else "") + " disabled"
    return (f'<form method="post" action="{e(link("check"))}">{sent}<button type="submit" class="{cls}" '
            f'id="{id_}"{off}>{label}</button></form>')


def drawn_parts(cards: dash.Cards, parts: dict[str, str]) -> tuple[list[tuple[str, str]], ...]:
    """The cards of the layout that have something to draw, each with the
    part it draws (`_PARTS`): the left column's, the right one's and those
    as wide as both. A part stands once, at the first card that names it."""
    placed: set[str] = set()

    def drawn(ids: Sequence[str]) -> list[tuple[str, str]]:
        out = []
        for card in ids:
            for name in _PARTS.get(card, ()):
                if name not in placed and parts.get(name):
                    placed.add(name)
                    out.append((card, name))
        return out

    return drawn(cards.left), drawn(cards.right), drawn(cards.wide)


def _grid(cards: dash.Cards, parts: dict[str, str], kpis: str) -> str:
    """The cards in their columns, and under them those as wide as both.
    With nothing on the right the left runs under both, and the figures keep
    the left column's width; with nothing on the left the right takes its
    place. Each card says which part it holds (`data-holds`), which the
    page's styles order by where the columns stand one under the other."""
    left, right, wide = ([f'<div class="dash-card" data-card="{e(card)}" data-holds="{e(name)}">{parts[name]}</div>'
                          for card, name in column] for column in drawn_parts(cards, parts))
    if not left:
        left, right = right, []
    # two columns side by side end level where they nearly do (`base.js`)
    grid = '<div class="dash-cols one">' if not right else '<div class="dash-cols" data-level=".dash-col">'
    cols = (f'{grid}<div class="dash-col">{kpis}{"".join(left)}</div>'
            + (f'<div class="dash-col">{"".join(right)}</div>' if right else "") + "</div>")
    return f'<div class="dash-grid">{cols}{"".join(wide)}</div>'


def render(view: dict[str, Any], link: Link, steps: Steps = (), check: dict[str, Any] | None = None,
           setup: dict[str, Any] | None = None, limit: dict[str, Any] | None = None,
           dig_html: str = "", far_html: str = "", far_card: str = "",
           doctor: dict[str, Any] | None = None, layout: dash.Layout | None = None, icon: str | None = None,
           watched: str = "", compared: dict[str, Any] | None = None,
           dug: dict[str, Any] | None = None) -> str:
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

    `doctor` is the card of a computer that did not pass its self-check,
    already drawn (`doctor_page.pc_failed`), with its own styles and script:
    it stands in place of the next step, whose command it runs. Its button is
    the head's.

    `layout` is the state the page is in and its cards (`dash.layout`), from
    the readings the parts above were drawn from. Without it the page lays
    itself out from `view`, `check` and the state of `setup`.

    `icon` is the address of the app's icon on the server (`ui._icon`), or
    None where setup wrote none: the top bar and the app's row of Readiness
    show it beside the app's id, or the first letter of the id
    (`kit.app_mark`).

    `watched` is what moves the page from one state to another without a
    press of its own (`ui._watched`). Where the server says how a run
    stands (`check-state`), the page carries both: `start.js` asks there
    while the page waits, and once the word differs, or the run it shows
    ends, it draws the page anew in place (#1463). With script off the page
    is drawn whole by the server, loaded again while a run goes.

    `dug` is the investigation an open or answered state is about, for its
    card (`_inv_card`, `ui._dug`): its record and filed reports
    (`state.investigation`), the agent the page started, and the time now.

    `compared` is the comparison beside the report the page is about
    (`check.comparison`), where it is of that report: the Before and after
    card, where the state has one (`_before_after`).

    The page opens with a link to its primary action, the first stop of
    Tab, then the headline with a line under it (`_subtitle`), the one
    primary button, and the figures on the left column beside the first card
    on the right. No card repeats the primary button: where the press is a
    form's, the form stays in its card and the button is the head's. The
    head says nothing a card under it says.
    """
    if layout is None:
        setup_state = {"state": setup["state"]} if setup and setup.get("state") else None
        layout = dash.layout(view, check, setup_state, None, view.get("latest") or (), compared)
    said = said_of(view)
    stopped_by = getattr(((check or {}).get("offer") or {}).get("why"), "key", None)
    view, check = localised(view), localised(check)
    name = view.get("name")
    mark = kit.app_mark(name, icon)
    step = view["next"]
    if check is not None:
        on_page = bool(doctor) and "what" not in step and not dig_html and stopped_by == "check.why.doctor"
        check = _pointed(check, view["ready"], on_page)
    target = layout.primary.target
    named = {*layout.cards.left, *layout.cards.right, *layout.cards.wide}
    # Setup's note before the first check, where the state has no card of
    # setup's, is the Check card's.
    first = (setup or {}).get("before") or "" if "setup" not in named and not (setup or {}).get("instead") else ""
    parts: dict[str, str] = {}
    forms: set[str] = set()
    launches: list[tuple[str, str]] = []
    going = False
    focus = _focus(layout, check, view)
    # The figures and the head's time where the row leaves it to the head:
    # what the cards and the limit say their times by.
    timed = _timed(layout)
    after = (link("after-of", scenario=focus["key"]) if focus and focus.get("key") else link("after"))
    parts["compare"] = (_before_after(compared, after, timed, layout.headline.key == "dash.head.worse",
                                      _stepper_at(check if "check" in named else None))
                        if compared else "")
    if check is not None and link("check"):
        going = bool(check["run"]) and check["run"]["status"] == "running"
        launches = [row for row in (_launches(check["offer"]), _commands(check["offer"])) if row]
        # A run that left the report the board shows has said all it had to:
        # the board says its counts, the Launches card its launches (#1565).
        # Recordings from elsewhere make a report the board does not show, and
        # with several scenarios the board may show another scenario's.
        run = check["run"] or {}
        far = bool(layout.headline.numbers.get("far")) and "board" in named
        shown = layout.headline.numbers.get("scenario")
        reported = (run.get("status") == "done" and bool(run.get("report")) and run.get("do") != "elsewhere"
                    and "board" in named and (len(view["latest"]) <= 1 or run.get("scenario") == shown))
        parts["check"] = _check(check, step, link, far_html, above=target or "", table=len(view["latest"]) > 1,
                                note=first, reported=reported,
                                compared=not (parts["compare"] and "compare" in named),
                                noted=layout.state == dash.NO_APP and bool((setup or {}).get("app_step")), far=far)
        # Where the board is the folder's report, the run's card says where
        # the recordings came from and not the board's counts (#1677).
        shown_run = {**check, "run": {**run, "counts": None}} if far else check
        shown_run = _beside(shown_run, layout, bool(parts["compare"]) and "compare" in named)
        parts["run"] = "" if reported else _run_card(shown_run, link, above=target or "", head=layout.headline.key)
        if not going:
            forms.add("check")
        # The button takes the step a person would take by hand, so that
        # step is not said twice. A step that is not the button's (set the
        # project up, write a config) keeps its place, after the button.
        # Over the limit, the step is to dig, and the head's press digs.
        if "what" not in step and not dig_html and layout.primary.target != "dig-ask":
            parts["next"] = (doctor or {}).get("html") or _next(step, red=False)
            if doctor:
                forms.add("doctor")
    elif layout.primary.target != "dig-ask":
        parts["next"] = _next(step)
    css, js = CSS, JS
    if doctor:
        css, js = css + tuple(doctor["css"]), js + tuple(doctor["js"])
    if setup:
        going = going or bool(setup.get("going"))
        if setup.get("instead"):
            # Setting up stands in place of the button and the next step.
            parts.pop("check", None), parts.pop("next", None)
            forms.discard("check")
        parts["setup"] = "" if first and parts.get("check") else setup.get("instead") or setup.get("before") or ""
        if setup.get("state") == "offer":
            forms.add("setup")
        css += tuple(setup.get("css") or ())
        js += tuple(setup.get("js") or ())
    if limit:
        css += tuple(limit.get("css") or ())
        js += tuple(limit.get("js") or ())
    if far_html or far_card:
        css += ("elsewhere.css",)
    parts["dig"] = dig_html
    parts["ready"] = _readiness(view, said, link("anew") or link("start") or "", link("device"), layout.state,
                                doctor=bool(doctor and parts.get("next") == doctor.get("html")), head=layout.headline.key,
                                mark=mark)
    several = len(view["latest"]) > 1
    titles = {c["name"]: c["title"] for c in ((check or {}).get("offer") or {}).get("choices") or () if c.get("title")}
    parts["scenarios"] = _scenarios(view, link, titles) if several else ""
    # The board of the report the page is about, where its layout has one,
    # with flags where the agent's card is there to take them and the
    # server takes the press.
    cards = layout.cards.left + layout.cards.right + layout.cards.wide
    # The investigation the state is about, as a card of its own (#1462): the
    # list under it has the others, and no line on an agent at work stands
    # beside the round it works on.
    parts["inv"] = (_inv_card(dug, link, foot=layout.primary.target != "hunt-open")
                    if layout.state in (dash.HUNTING, dash.ANSWER) else "")
    parts["causes"] = _causes_card(dug, link) if layout.state == dash.ANSWER else ""
    shown = (((dug or {}).get("found") or {}).get("hunt") or {}).get("n") if parts["inv"] else None
    parts["investigations"] = _investigations(view, link, but=shown)
    if parts["inv"] and ((dug or {}).get("agent") or {}).get("status") == "running":
        parts["dig"] = ""
    # A hunt.json that does not load is said where the report is, when the
    # state has no card of investigations to say it in (#580).
    lost = view.get("hunt_unreadable")
    if lost and any(name == "investigations" for column in drawn_parts(layout.cards, parts) for _, name in column):
        lost = None
    if "board" in cards and focus is not None and focus.get("checks"):
        ask = (link("dig-ask-of", scenario=focus["key"]) if focus.get("key") else link("dig-ask"))
        flags = bool(ask) and "for_agent" in cards and any(c["hot"] for c in focus["checks"])
        # A head that says a time, or the change between two, leaves the
        # verdict's sentence out of the board's foot: "nothing to compare it
        # with" under "Slower by 289 ms" says what is not so (#1686).
        # Where the Scenarios card is drawn, it says where a report from
        # before several scenarios is, and the board does not say it again.
        parts["board"] = _board(focus, link, flags, lost,
                                timed=layout.headline.key in ("dash.head.took", "dash.head.worse"),
                                old=not ("scenarios" in cards and parts["scenarios"]))
        if flags:
            parts["for_agent"] = _for_agent(focus, ask)
            forms.add("dig-ask")
    # The board says what the report's card would, in its place (#1516).
    # Where the board is the folder's report, the list does not say it again (#1677).
    parts["reports"] = _reports(view, link, "" if layout.headline.numbers.get("far") else far_card,
                                own=not several and not parts.get("board"))
    parts["launches"] = _spread_card(focus, timed)
    on_page = {name for column in drawn_parts(layout.cards, parts) for _, name in column}
    if lost and "board" not in on_page and "reports" in on_page:
        parts["reports"] += f'<p class="small measure">{kit.prose(view["hunt_unreadable"])}.</p>'
    forms = {form for form in forms if _FORM_PART[form] in on_page}
    choices = ((check or {}).get("offer") or {}).get("choices") or ()
    chosen = next((c for c in choices if c.get("chosen")), choices[0] if choices else None)
    # The scenario a check that ended done put the page on: the top bar and
    # All settings name it.
    ran = _ran(check, chosen)
    why = _why((check or {}).get("offer") or {}, chosen)
    opened = next((i for i in view.get("investigations") or () if i.get("current") and i.get("status") == "open"), {})
    hunt_page = link("answer-of", n=opened["n"]) if isinstance(opened.get("n"), int) else link("answer")
    button, go_id = _primary(layout, link, _dig_href(view, check, link), forms, chosen, why, hunt=hunt_page)
    sub = _subtitle(layout, view, check, compared)
    head = (f'<div class="dash-head"><div class="dash-tt"><h1 class="h1">'
            f'{kit.heading(_headline(layout, titles, compared))}</h1>'
            + (f'<p class="dash-sub">{" · ".join(f"<span>{kit.heading(x)}</span>" for x in sub)}</p>' if sub else "")
            + "</div>" + (f'<div class="dash-act">{button}</div>' if button else "") + "</div>")
    grid = _grid(layout.cards, parts, _kpis(layout.kpis, next((k.value for k in timed if k.unit == "took"), None)))
    # What the page says when it answers a recording the reader watched end.
    ended = dash.chime(dash.RECORDING, layout.state,
                       stopped=((check or {}).get("run") or {}).get("status") == "stopped")
    poll = link("check-state")
    watch = f' data-poll="{e(poll)}" data-mark="{e(watched)}"' if poll and watched else ""
    main = (f'<main><div class="wide dash" data-state="{e(layout.state)}"{watch}'
            f'{kit.chime(ended, dash.chime_said(ended, layout.state))}>'
            f'{head}{grid}'
            f'{_settings(view, launches, limit, "" if "ready" in on_page else parts["ready"], ran)}</div></main>')
    # The first stop of Tab leads to the button, where there is one to press.
    skip = f'<a class="skip" href="#{go_id}">{e(t("dash.skip"))}</a>' if go_id else ""
    # The top line names the scenario of the report the head is about, the
    # one its row lists it under, not the one the config is about: a report
    # with no scenario of its own heads the page under another's name
    # otherwise (#1792).
    crumbs = [name, ran or layout.headline.numbers.get("scenario") or view.get("scenario")]
    page = f'<div class="page no-dock">{skip}{kit.topbar(crumbs, steps, view.get("chip"), mark)}{main}</div>'
    return kit.document("echolot" + (f": {name}" if name else ""), page, css=css, js=js, policy=kit.SERVED,
                        head_html=_REFRESH if going else "")


def _focus(layout: dash.Layout, check: dict[str, Any] | None, view: dict[str, Any]) -> dict[str, Any] | None:
    """The report the page is about: the folder's where its reading just
    ended and the head shows it (#1677), else the chosen scenario's."""
    if layout.headline.numbers.get("far"):
        return (check or {}).get("far")
    return dash.report_of((check or {}).get("offer") or {}, view["latest"])


def _ran(check: dict[str, Any] | None, chosen: dict[str, Any] | None) -> str | None:
    """The scenario of the check on show where it ended done and the page is
    about it (`check.on_run`): the top bar names it. None otherwise."""
    run = (check or {}).get("run") or {}
    if run.get("status") != "done" or run.get("do") == "elsewhere" or not chosen:
        return None
    return run.get("scenario") if run.get("scenario") == chosen["name"] else None


# What keeps a check from starting, said on the overview as the step under
# What to do next (`check._stops_all`), and said on another page as what
# that page can say: the overview has the step, and a link leads there.
_ON_OVERVIEW = {"check.why.init": "again.why.init", "check.why.init_older": "again.why.init_older",
                "check.why.doctor": "again.why.doctor",
                "check.why.setup": "again.why.setup", "check.why.fix_config": "again.why.fix_config"}


def _why_here(why: Any, home: str | None) -> str | None:
    """Why Check again cannot start, as markup for a page that is not the
    overview: a step the overview names is named as the overview's, with a
    link to it; any other reason as it is. None for a reason that is no
    step of the overview's."""
    key = _ON_OVERVIEW.get(getattr(why, "key", None) or "")
    if key is None:
        return None
    overview = t("nav.start")
    there = Html(f'<a href="{e(home)}">{e(overview)}</a>') if home else overview
    return markup(key, overview=there)


def again(choice: dict[str, Any] | None, why: str | None, hint: str, link: Link, hunt: Any,
          running: str | None = None, primary: bool = True) -> str:
    """The button for the comparison's page, in the place that page keeps
    for it: Check again, which records the app once more and sets the new
    report against the one before it, as the start page's button does; with
    `hunt`, against that investigation's first report. `why` is why it
    cannot run now, and `running` what to say while a check runs already.
    Not `primary` where another button on the page is the next step. The
    line that says how long it takes, or why it cannot, stands beside it."""
    return together(*again_apart(choice, why, hint, link, hunt, running, primary))


def together(action: str, note: str) -> str:
    """Check again and its line as one (`again_apart`'s two): the line in
    the button's form, beside it, or before the link while a check runs."""
    if not (action or note):
        return ""
    return action[:-len("</form>")] + note + "</form>" if action.startswith("<form") else note + action


# The line under Check again, where a page holds it apart from the button.
AGAIN_NOTE = "again-note"


def again_apart(choice: dict[str, Any] | None, why: str | None, hint: str, link: Link, hunt: Any,
                running: str | None = None, primary: bool = True) -> tuple[str, str]:
    """Check again and its line, apart: for a page whose head holds the
    button alone, and the line in a card (`AGAIN_NOTE`, which the button
    is described by). The button is a form of its own, or, while a check
    runs, the link to where it runs; nothing where the server takes no
    press, or for no scenario."""
    action, home = link("check"), link("start")
    if not action or choice is None:
        return "", ""
    here = _why_here(why, home)
    why, hint, running = localised(why), localised(hint), localised(running)
    if running:
        where = f'<a class="btn line" href="{e(home)}">{e(t("start.again.how_far"))}</a>' if home else ""
        return where, f'<p class="small sub" id="{AGAIN_NOTE}" role="status">{kit.prose(running)}</p>'
    said = why or hint
    against = f'<input type="hidden" name="hunt" value="{e(hunt)}">' if hunt is not None else ""
    return ((f'<form method="post" action="{e(action)}" class="rowf go">'
             f'<input type="hidden" name="what" value="{e("record:" + choice["name"])}">{against}'
             f'<button type="submit" class="btn {"primary" if primary else "line"}" aria-describedby="{AGAIN_NOTE}"'
             f'{" disabled" if why else ""}>{e(t("start.again.button"))}</button></form>'),
            f'<p class="small sub go-hint" id="{AGAIN_NOTE}">{here or kit.prose(said)}</p>')


def notice(title: str, text: str, back: str | None = None, steps: Steps = ()) -> str:
    """A page that has one thing to say: there is no such page, nothing to
    show on it yet, or a press that started nothing. `text` is prose, with
    names in backticks."""
    way = f'<div class="rowf"><a class="btn line" href="{e(back)}">{e(t("notice.back"))}</a></div>' if back else ""
    main = (f'<main><div class="col"><div class="tile stack gap-5"><div class="stack gap-3"><h1 class="h1">{kit.heading(title)}</h1>'
            f'<p class="lead">{kit.prose(text)}</p></div>{way}</div></div></main>')
    return kit.document(f"echolot: {title}", f'<div class="page no-dock">{kit.topbar([], steps)}{main}</div>',
                        css=CSS, js=JS, policy=kit.SERVED)
