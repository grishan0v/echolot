"""The pieces a page is arranged from. Nothing here knows which page it is in.

Every function returns HTML as a string and escapes what it is given, unless
its argument is named `html` or its docstring says the text is already markup.
The classes are the ones `base.css`, `tiles.css` and `picks.css` style, and the
ids are the ones `base.js` and `picks.js` look for.

A page is tiles on a soft ground (`tile_head`, `icon_tile`, `figure`), in
Outfit, which `document` writes into the page from `fonts/`. A tile opens
in place (`more`) or is one fold (`closed_tile`): `<details>`, which need no
script. What explains a part at length waits in a drawer (`drawer`), opened
from a More link where the explanation was.
"""

from __future__ import annotations

import base64
import contextlib
import contextvars
import functools
import html
import math
import re
from pathlib import Path
from typing import Any, Callable, Iterable, Iterator, Sequence

from .. import plain, words
from ..plain import FINE, MOVE_MARKER, NEEDS_ATTENTION, NO_LIMIT, NOT_CHECKED, WORTH_A_LOOK
from . import i18n
from .i18n import Html, markup, t

HERE = Path(__file__).parent


def e(text: Any) -> str:
    """Text for an element or for a quoted attribute."""
    return html.escape("" if text is None else str(text), quote=True)


# A dotted name: a package, an activity, a class, `echolot.yml`. Each part
# starts with a letter, so a number such as `1.2 s` is not one.
_DOTTED = re.compile(r"\b[A-Za-z_]\w*(?:\.[A-Za-z_]\w*)+")


def heading(text: Any) -> str:
    """Text for a heading: escaped, a dotted name in it free to break after
    each of its dots and nowhere else. A heading's `overflow-wrap: anywhere`
    breaks a word only where the line has no other place to, and a package
    name is one word to it: "Let's see how fast com.example.mobile.androi /
    d is" at 800 px, "com.example.longpacka / gename" at 375 (#1131). A
    `<wbr>` after each dot gives it the places a reader expects; `anywhere`
    is left for a part too long for the line by itself."""
    return _DOTTED.sub(lambda m: m.group(0).replace(".", ".<wbr>"), e(text))


@functools.lru_cache(maxsize=None)
def asset(name: str) -> str:
    """A stylesheet or a script of the package, as text."""
    return (HERE / name).read_text(encoding="utf-8").strip("\n")


def lasted(seconds: float) -> str:
    """How long something took or has run, as `words.lasted` says it, in the
    reader's language (#1391): `35 s`, `18 min 35 s`, `2 h 5 min`, `3 days`;
    `35 с`, `18 мин 35 с` in Russian."""
    s = int(round(seconds))
    if s < 60:
        return i18n.t("unit.s", n=s)
    if s < 3600:
        return i18n.t("unit.min_s", m=s // 60, s=s % 60) if s % 60 else i18n.t("unit.min", n=s // 60)
    if s < 172800:
        h, m = s // 3600, s % 3600 // 60
        return i18n.t("unit.h_min", h=h, m=m) if m else i18n.t("unit.h", n=h)
    return i18n.t("unit.days", n=round(s / 86400))


_CODE = re.compile(r"`([^`]+)`")


def prose(text: Any) -> str:
    """A sentence of the report as markup: a name written in backticks, the
    way `plain` writes one, becomes <code> (`i18n.code_open`)."""
    parts = _CODE.split("" if text is None else str(text))
    return "".join(f"{i18n.code_open(parts, i)}{e(p)}</code>" if i % 2 else e(p) for i, p in enumerate(parts))


def command(cid: str, text: str, said: str) -> str:
    """A command to copy, on a line of its own, with Copy beside it and a
    line `said` that tells a screen reader it was copied (`base.css`). A
    word of the command stays whole where it fits: a line never ends inside
    `--scenario`, or `--force`. The text itself is the command, to the
    letter."""
    words = " ".join(f'<span class="w">{e(word)}</span>' for word in text.split(" "))
    return (f'<div class="command"><code id="{e(cid)}" tabindex="0">{words}</code>'
            f'<button type="button" class="btn line needs-js" data-copy="{e(cid)}">{e(t("kit.copy"))}</button>'
            f'<span class="vh" role="status" id="{e(said)}"></span></div>')


# ---------------------------------------------------------------------------
# the document

# Nothing is fetched, and the browser is told to hold the page to that: with
# this policy an address that got into the page by any road is not loaded. The
# one font a page reads is written into it (`data:`), from the package.
_POLICY = ("default-src 'none'; style-src 'unsafe-inline'; script-src 'unsafe-inline'; "
           "font-src data:; base-uri 'none'; form-action 'none'")
# A page that `echolot ui` serves may do three things more, all with the
# server it came from and with no other: send it a form (a button that starts
# a check is one), ask it again how far a run is, and show the app's icon it
# serves (`app_mark`). A page written to disk has no server, and keeps the
# policy above.
SERVED = ("default-src 'none'; style-src 'unsafe-inline'; script-src 'unsafe-inline'; "
          "font-src data:; img-src 'self'; base-uri 'none'; form-action 'self'; connect-src 'self'")

# The face of every page: Outfit, its two weights the pages use, as the
# Outfit project publishes them for the web (`fonts/webfonts/` of its
# repository), unmodified. It sets Latin; a word in another script takes the
# system's face (`base.css`, `--sans`). Both files go into the page whole, so
# the same input still gives the same bytes. `fonts/OFL.txt` is the licence
# they ship under. The notice names no address: a page names none (the
# licence that ships beside the files does, and so does the font's own
# metadata).
FONT_NOTICE = ("/* Outfit. Copyright 2021 The Outfit Project Authors. "
               "Licensed under the SIL Open Font License, Version 1.1, which ships with echolot as "
               "echolot/pages/fonts/OFL.txt. */")
FACES = (("Outfit-Regular.woff2", 400), ("Outfit-Medium.woff2", 500))


@functools.lru_cache(maxsize=1)
def fonts() -> str:
    """The @font-face rules of the page's face, each file written in as data."""
    rules = [FONT_NOTICE]
    for name, weight in FACES:
        data = base64.b64encode((HERE / "fonts" / name).read_bytes()).decode("ascii")
        rules.append(f'@font-face {{ font-family: "Outfit"; src: url(data:font/woff2;base64,{data}) format("woff2"); '
                     f"font-weight: {weight}; font-style: normal; font-display: swap; }}")
    return "\n".join(rules)


# The one script of a page's head, right after its styles and before anything
# is drawn. The root carries `js` from here on (`no-js` until then, so a style
# can tell a reader with script switched off). A theme the reader picked on an
# earlier page of this tab is put back before the first frame (`base.js` keeps
# it). The face starts being read now, while the rest of the page still is:
# left to the first layout, it would swap in later and lay the whole page out
# again in the middle of its arrival. Then the page's motion (`base.css`,
# "Motion"): `mo` where the reader has not asked for less of it; `arrive`
# where the page is being looked at, so it plays its arrival; and `drawn` once
# its first frame is drawn and its face is ready, at most 300 ms later, so a
# slow machine sees the arrival from its first step. Where no frame is drawn
# for two seconds (a window that draws nothing), it goes all the same, so the
# page is never held at its first step. No clock and no chance: the same page
# plays the same way every time.
#
# A page reached from another (a link, a form's answer) comes in under the
# View Transition `@view-transition` asks for, which is the page's already
# while its head is read. Where its first frame is not drawn in time, as in a
# window out of sight, the browser gives the transition up and rejects its
# `ready`, a promise nothing else holds: held here, before anything is drawn,
# and on `pagereveal` where a browser hands it over only then, so that a press
# leaves nothing in the console. The page comes in all the same, at once.
HEAD_SCRIPT = """<script>
(function (r) {
  r.className = 'js';
  try { var t = sessionStorage.getItem('echolot-theme'); if (t === 'dark' || t === 'light') r.dataset.theme = t; } catch (err) { /* no storage */ }
  var hold = function (vt) { if (vt) [vt.updateCallbackDone, vt.ready, vt.finished].forEach(function (p) { if (p) p.then(null, function () { /* given up */ }); }); };
  hold(document.activeViewTransition);
  window.addEventListener('pagereveal', function (ev) { hold(ev.viewTransition); });
  if (document.fonts) { document.fonts.load('400 14px "Outfit"'); document.fonts.load('500 14px "Outfit"'); }
  if (!window.matchMedia || matchMedia('(prefers-reduced-motion: reduce)').matches) return;
  r.classList.add('mo');
  if (document.visibilityState !== 'visible' || !window.requestAnimationFrame) return;
  r.classList.add('arrive');
  var go = function () { r.classList.add('drawn'); };
  requestAnimationFrame(function () { requestAnimationFrame(function () {
    if (document.fonts && document.fonts.status !== 'loaded') { document.fonts.ready.then(go); setTimeout(go, 300); } else go();
  }); });
  setTimeout(go, 2000);
})(document.documentElement);
</script>
"""


# A number and the unit or sign after it, in a page's text, in either language: "1.2 s", "280 ms", "64 MB", «57 мс»,
# «1,2 с», «2 КБ», «−3 %». The CLI's words and the catalogs join them with a plain space (`plain.hum`), which is right
# for a terminal; on a page the line may break between them and leave "1.2" at a line's end and "s" at the next one's
# start (#1167, #1793). Russian «с» after a number is also the preposition of «3 с каждой стороны» and «2 с половиной
# минуты», which the catalog says, and those are left as they are.
_UNIT = re.compile(r"(?<=\d) (?=(?:(?:ns|µs|ms|s|min|h|KB|kB|KiB|MB|MiB|GB|GiB|Hz|fps|нс|мкс|мс|мин|ч|КБ|МБ|ГБ|Гц)(?!\w)"
                   r"|с(?!\w)(?! (?:каждой|половиной)\b)|%))")
# A tag, a comment, or what an element holds that is not a reader's text: a script's, a style's, or code a reader may
# copy, where a no-break space would go along into a terminal.
_RAW = re.compile(r"<(script|style|textarea|pre|code)\b[^>]*>.*?</\1\s*>|<!--.*?-->|<[^>]*>", re.S | re.I)


def keep_units(html: str) -> str:
    """The page's text with each number and its unit or «%» joined by a
    no-break space, so that a line never breaks between them: the one place
    a page sets it (#1793). Tags, attributes, scripts, styles and code are
    left as they are."""
    out, at = [], 0
    for m in _RAW.finditer(html):
        out.append(_UNIT.sub("&nbsp;", html[at:m.start()]))
        out.append(m.group(0))
        at = m.end()
    out.append(_UNIT.sub("&nbsp;", html[at:]))
    return "".join(out)


def document(title: str, body_html: str, *, css: Iterable[str], js: Iterable[str],
             policy: str | None = None, head_html: str = "") -> str:
    """One self-contained file: the page's face, then the named stylesheets
    and scripts of the package, written into it in the order given.

    The head ends with `HEAD_SCRIPT`: the root's `js`, the theme the reader
    picked, the face read early, and whether the page moves. A reader with
    script switched off keeps `no-js` (`.needs-js` is hidden for them) and a
    page that stands still.

    `policy` is the content policy the page carries, the strict one unless a
    served page names `SERVED`. `head_html` is markup for the head, for the
    one page that needs it: a run in progress that refreshes itself where
    script is off.

    The page is in the language being drawn (`i18n.active`). Where its
    scripts ask for words (`W('key')`), `i18n.js` goes first among them,
    with the messages they ask for written into it from the catalog: a
    script holds no sentence of its own.

    Every drawer the body holds (`drawer`) is taken out of the place it was
    drawn in and set after the body's own markup, outside the page: a page
    under an open drawer is made inert as a whole, and the drawer is no part
    of it.
    """
    body = keep_units(body_html)
    drawers = _DRAWN.findall(body)
    body = _DRAWN.sub("", body) + "".join(f"\n{d}" for d in drawers)
    style = "\n".join([fonts(), *(asset(name) for name in css)])
    sources = [asset(name) for name in js]
    keys = i18n.script_keys(sources)
    if keys:
        sources.insert(0, asset("i18n.js").replace("/* words */{}", i18n.for_scripts(keys)))
    script = "\n".join(sources)
    return (
        f'<!doctype html>\n<html lang="{e(i18n.active())}" class="no-js">\n<head>\n<meta charset="utf-8">\n'
        '<meta name="viewport" content="width=device-width, initial-scale=1, viewport-fit=cover">\n'
        f'<meta http-equiv="Content-Security-Policy" content="{policy or _POLICY}">\n'
        '<meta name="color-scheme" content="light dark">\n'
        f"<title>{e(title)}</title>\n{head_html}"
        f"<style>\n{style}\n</style>\n{HEAD_SCRIPT}</head>\n<body>\n{body}\n"
        f"<script>\n{script}\n</script>\n</body>\n</html>\n")


# The mark: an echo going out from a point, in the ink of the page. The point
# and each arc are a stroke of their own, so the arcs can light up one after
# another: once as the page arrives, and slowly over and over while the page
# waits for the phone.
MARK = ('<span class="mark"><svg viewBox="0 0 20 20" aria-hidden="true"><path d="M4 10h.01"/>'
        '<path d="M7.2 6.6a4.8 4.8 0 0 1 0 6.8"/><path d="M10.2 4a8.6 8.6 0 0 1 0 12"/>'
        '<path d="M13.3 2.2a11.4 11.4 0 0 1 0 15.6"/></svg></span>')
# The switch between the light and the dark theme: a sun in the light one, a
# moon in the dark one. The system's theme until the reader picks one; the new
# theme spreads from the switch. It needs script, as every switch does.
_THEME = ('<button type="button" class="theme needs-js" id="theme" aria-label="{said}">'
         '<svg class="i sun" viewBox="0 0 20 20" aria-hidden="true"><path d="M10 13.4a3.4 3.4 0 1 0 0-6.8 3.4 3.4 0 0 0 0 6.8Z'
         'M10 2.4v1.6M10 16v1.6M2.4 10H4M16 10h1.6M4.6 4.6l1.1 1.1M14.3 14.3l1.1 1.1M4.6 15.4l1.1-1.1M14.3 5.7l1.1-1.1"/></svg>'
         '<svg class="i moon" viewBox="0 0 20 20" aria-hidden="true"><path d="M16.2 12.6A6.6 6.6 0 0 1 7.4 3.8a6.6 6.6 0 1 0 '
         '8.8 8.8Z"/></svg></button>')


def theme() -> str:
    return _THEME.replace("{said}", e(t("top.theme")))


def languages() -> str:
    """The switch between the languages, on a page `echolot ui` serves and
    where there is more than one catalog: one press, which shows the code of
    the language it switches to ("RU" on an English page), the next catalog
    in turn where there are more than two. It is the button of a form to
    the server, which remembers the choice and brings the reader back to the
    page the form was sent from (`ui.py`, "lang"): the page itself does not
    write its address, so two addresses of one page draw the same bytes. A
    form works with script switched off, and with script on, what the reader
    did on the page goes along (`base.js`). Nothing for a page written to
    disk."""
    form = i18n.switch()
    have = i18n.languages()
    if not form or len(have) < 2:
        return ""
    now = i18n.active()
    to = have[(have.index(now) + 1) % len(have)] if now in have else have[0]
    return (f'<form method="post" action="{e(form["action"])}" class="lang" id="lang">'
            f'<button type="submit" class="ib" name="lang" value="{e(to)}" lang="{e(to)}"'
            f' aria-label="{e(t("top.language", name=i18n.name(to)))}">{e(to.split("-")[0].upper())}</button></form>')


def arrive(i: int) -> str:
    """The attributes of a tile that comes back as the page arrives, `i`-th in
    reading order (`base.css`, "Motion"): only what can be on the first screen."""
    return f' data-arrive style="--i:{i}"'


# A page a reader can go to from every other: `(route, label, href,
# is_this_page)`. One with no `href` has nothing to show yet.
Step = tuple[str, str, "str | None", bool]
Steps = Sequence[Step]

# The face of each page in the rail, by its route.
RAIL_ICON = {"start": "overview", "report": "doc", "answer": "answer", "after": "compare"}


def rail(steps: Steps) -> str:
    """The pages, as a column of icons at the left of the page and a bar at
    the bottom of a narrow one (`base.css`). An icon's label is its name for
    a screen reader, and shows beside it on hover and on focus. The page on
    show has the light surface and the ring (`aria-current`). A page with
    nothing to show yet stays in its place, said as off (`aria-disabled`)
    and still a stop of Tab, so its label can be read; it leads nowhere.

    The bar at the bottom of a narrow screen writes a page's short name,
    `nav.short.<route>`, on one line under its icon, and the full one stays
    its name for a screen reader (`base.css`)."""
    items = []
    for key, label, href, here in steps:
        try:
            short = t(f"nav.short.{key}")
        except KeyError:
            short = label
        face = f'{drawn(RAIL_ICON.get(key, key))}<span class="lb" data-short="{e(short)}">{e(label)}</span>'
        if href is None:
            items.append(f'<a class="rl" role="link" aria-disabled="true" tabindex="0">{face}</a>')
        else:
            items.append(f'<a class="rl" href="{e(href)}"' + (' aria-current="page"' if here else "") + f">{face}</a>")
    return f'<nav class="rail" aria-label="{e(t("top.rail"))}"><div class="grp">{"".join(items)}</div></nav>'


# The phone of the request a served page is drawn for, read only when a top
# bar asks (`phone_from`): a page written to disk has none.
_PHONE: contextvars.ContextVar[Callable[[], "dict[str, Any] | None"] | None] = contextvars.ContextVar(
    "phone", default=None)


@contextlib.contextmanager
def phone_from(read: Callable[[], "dict[str, Any] | None"]) -> Iterator[None]:
    """Draw with `read` as the way to the phone for the top bar's chip."""
    token = _PHONE.set(read)
    try:
        yield
    finally:
        _PHONE.reset(token)


def phone_chip(phone: dict[str, Any] | None) -> str:
    """The phone a check records on, as the top bar says it: a square with
    the phone, green when it is ready and red when it is not, and beside it
    two lines, the model and the Android version where adb gives them. With
    no phone ready, it says so, and to connect one where adb lists none. On
    a narrow screen the square stays and the lines are said to a screen
    reader (`base.css`)."""
    if not phone:
        return ""
    if phone.get("ready"):
        model = phone.get("model") or t("top.phone.unnamed")
        android = phone.get("android")
        lines = f'<b>{e(model)}</b>' + (f'<small>{e(t("top.phone.android", version=android))}</small>' if android else "")
        kind = "ok"
    else:
        lines = (f'<b>{e(t("top.phone.none"))}</b><small>{e(t("top.phone.connect"))}</small>' if not phone.get("attached")
                 else f'<b>{e(t("top.phone.not_ready"))}</b>')
        kind = "off"
    return (f'<span class="phone {kind}"><span class="ph-i">{drawn("phone")}</span>'
            f'<span class="ph-t"><span class="vh">{e(t("top.phone"))} </span>{lines}</span></span>')


def app_mark(name: str | None, href: str | None) -> str:
    """The app beside its id: its icon at 20 px from the server that drew
    the page (`href`), or, where there is none, the first letter of its name
    on a surface. Nothing for a page that names no app. Either is drawn for
    the eye alone: the id beside it says which app it is.

    echolot reads no `android:label`, so the letter is that of the id's last
    part, the one that names the app: `com.example.notes` is N."""
    if not name:
        return ""
    if href:
        return f'<img class="appi" src="{e(href)}" alt="" width="20" height="20">'
    part = name.rsplit(".", 1)[-1] or name
    letter = next((c for c in part if c.isalnum()), part[:1])
    return f'<span class="appi ltr" aria-hidden="true">{e(letter.upper())}</span>'


def topbar(crumbs: Sequence[str | None], steps: Steps = (), phone: dict[str, Any] | None = None, icon: str = "") -> str:
    """The bar at the top: the mark, where this page is about (the app's id,
    then the scenario, both in mono, then words of the page's own), the phone
    a check records on (`phone_chip`: `phone`, or on a served page the one
    `phone_from` reads), and at the right the language, the theme and All
    settings; under it, on a page `echolot ui` serves, the rail of the other
    pages (`rail`). All settings is a drawer of the start page (`panel`),
    which the gear opens there and from every other page. `icon` is the app's mark (`app_mark`), drawn
    before its id."""
    # A space either side of the slash: the line breaks there, between two
    # names, and never inside one ("col / dStart", #825). A long package
    # breaks after one of its dots, never inside a part (#1131).
    app, scenario, *words = [*crumbs, None, None][:max(len(crumbs), 2)]
    named = ([f'<b class="mono">{heading(app)}</b>'] if app else []) + ([f'<span class="mono">{e(scenario)}</span>'] if scenario else []) \
        + [e(w) for w in words if w]
    crumb = ' <i aria-hidden="true"></i> '.join(named)
    if crumb and icon:
        crumb = f'{icon}<span class="cr-t">{crumb}</span>'
    if phone is None and (read := _PHONE.get()) is not None:
        phone = read()
    start = next((href for key, _, href, _ in steps if key == "start" and href is not None), None)
    settings = (f'<a class="ib" href="{e(start)}#settings" id="settings-at" aria-label="{e(t("top.settings"))}">'
                f'{drawn("settings")}</a>'
                if start is not None else "")
    return (f'<header class="top"><span class="brand">{MARK}<span>echolot</span></span>'
            + (f'<span class="crumb">{crumb}</span>' if crumb else "")
            + f'<span class="top-r">{phone_chip(phone)}{languages()}{theme()}{settings}</span></header>'
            + (rail(steps) if steps else ""))


# ---------------------------------------------------------------------------
# a level of attention: an icon with its own shape, a word, a tint

TONE = {NEEDS_ATTENTION: "red", WORTH_A_LOOK: "yellow", FINE: "green", NOT_CHECKED: "grey",
        MOVE_MARKER: "grey", NO_LIMIT: "grey"}
# A level's word, by its key in the catalog.
WORD = {NEEDS_ATTENTION: "level.needs_attention", WORTH_A_LOOK: "level.worth_a_look",
        FINE: "level.fine", NOT_CHECKED: "level.not_checked", MOVE_MARKER: "level.move_marker",
        NO_LIMIT: "level.no_limit"}

_SHAPE = {
    "red": ('<circle cx="8" cy="8" r="7" fill="var(--red)"/>'
            '<path d="M8 4.3v4.4" stroke="var(--app)" stroke-width="1.8" stroke-linecap="round"/>'
            '<circle cx="8" cy="11.4" r="1.05" fill="var(--app)"/>'),
    "yellow": ('<path d="M8 1.7 15 14H1L8 1.7Z" fill="var(--amber-i)" stroke="var(--amber-i)" stroke-width="1.2" stroke-linejoin="round"/>'
               '<path d="M8 6.1v3.6" stroke="var(--amber-on)" stroke-width="1.6" stroke-linecap="round"/>'
               '<circle cx="8" cy="11.9" r=".95" fill="var(--amber-on)"/>'),
    "green": ('<circle cx="8" cy="8" r="7" fill="var(--green)"/>'
              '<path d="m4.7 8.3 2.2 2.2 4.4-4.8" stroke="var(--app)" stroke-width="1.8" fill="none" stroke-linecap="round" stroke-linejoin="round"/>'),
    "grey": ('<circle cx="8" cy="8" r="6.2" fill="none" stroke="var(--grey)" stroke-width="1.6"/>'
             '<path d="M5.2 8h5.6" stroke="var(--grey)" stroke-width="1.6" stroke-linecap="round"/>'),
}
TONES = tuple(_SHAPE)

TW = '<svg class="tw" viewBox="0 0 16 16" aria-hidden="true"><path d="M6 3.8 11 8l-5 4.2Z" fill="currentColor"/></svg>'


def tone(level: Any) -> str:
    """The colour family of a level. A level this version does not know is
    grey: it is not claimed to be fine, nor to need anything."""
    return TONE.get(level, "grey")


def word(level: Any) -> str:
    """A level's word, in the page's language; one this version does not
    know, as the report spells it."""
    return t(WORD[level]) if level in WORD else str(level or "unknown").replace("_", " ").capitalize()


def icon(kind: str) -> str:
    return f'<svg class="ico" viewBox="0 0 16 16" aria-hidden="true">{_SHAPE[kind]}</svg>'


# What only says, as an icon of a level's size: a ring with an "i", in the grey of what asks for nothing.
_INFO = ('<circle cx="8" cy="8" r="6.2" fill="none" stroke="var(--grey)" stroke-width="1.6"/>'
         '<path d="M8 7.3v4" stroke="var(--grey)" stroke-width="1.6" stroke-linecap="round"/>'
         '<circle cx="8" cy="4.9" r=".95" fill="var(--grey)"/>')
# The mark the CLI's text puts before a line that warns (`render.left_out_lines`), and leaves off one that only says
# what was read ("Read from `…`: the 5 traces of …").
WARN_MARK = "⚠️"


def marked(line: str) -> tuple[bool, str]:
    """A note in the CLI's words as (whether it warns, its words without the
    mark): a page draws the one with the warning icon and the other with
    the info icon (#1167)."""
    warns = line.startswith(WARN_MARK)
    return warns, line[len(WARN_MARK):].lstrip() if warns else line


def note_icon(warns: bool) -> str:
    """The icon a note opens with: the warning triangle, or the info ring."""
    return icon("yellow") if warns else f'<svg class="ico" viewBox="0 0 16 16" aria-hidden="true">{_INFO}</svg>'


def pill(level: Any, large: bool = False) -> str:
    """A level as it is always shown: the icon, the word and the tint together."""
    kind = tone(level)
    return f'<span class="st {kind}{" lg" if large else ""}">{icon(kind)}{e(word(level))}</span>'


def verdict_word(level: Any) -> str:
    """What the verdict's level says, in words of the time limit
    (`plain.verdict_word`), in the page's language (#1513)."""
    return str(i18n.said(plain.verdict_word(level)))


def verdict_pill(level: Any, large: bool = False) -> str:
    """The report's verdict as a pill: a check's colour, and words of the
    time limit it judges (`plain.verdict_word`, #824)."""
    kind = tone(level)
    return (f'<span class="st {kind}{" lg" if large else ""}">{icon(kind)}'
            f'{e(verdict_word(level))}</span>')


def sprites() -> str:
    """One icon of each level, hidden, for a script to copy from."""
    return '<div hidden>' + "".join(f'<span data-icon="{k}">{icon(k)}</span>' for k in TONES) + "</div>"


# ---------------------------------------------------------------------------
# a tile: an icon in a tinted square, a title and a line under it, a figure

# Drawn icons, one stroke and one weight on a 20 x 20 grid: what a page is
# about, and one for each check, so that a check is known again by its face.
# A check this version has no icon for gets a dot.
_PATHS = {
    "launch": "M10 17.6a6.6 6.6 0 1 0 0-13.2 6.6 6.6 0 0 0 0 13.2ZM10 7.6v3.6l2.2 1.6M8 2.4h4",
    "limit": "M5 17.5v-15M5 3.5h9.5l-2.2 3.6 2.2 3.6H5",
    "checks": "M4 5.6l1.5 1.5L8.2 4.4M10.6 6H16M4 11.6l1.5 1.5 2.7-2.7M10.6 12H16M10.6 16H16",
    "agent": "M8.6 14.2a5.6 5.6 0 1 0 0-11.2 5.6 5.6 0 0 0 0 11.2ZM12.7 12.7 17 17M7.2 7l-1.5 1.6 1.5 1.6M10 7l1.5 1.6L10 10.2",
    "doc": "M5 2.6h7l3 3v11.8H5zM12 2.6v3h3M7.6 9h4.8M7.6 12h4.8M7.6 15h2.8",
    "info": "M10 17.2a7.2 7.2 0 1 0 0-14.4 7.2 7.2 0 0 0 0 14.4ZM10 9.2v4.6M10 6.6v.1",
    "warn": "M10 2.8 17.8 16.6H2.2L10 2.8ZM10 8v3.8M10 14.1v.1",
    "fine": "M5 10.2l3.2 3.2L15 6.6",
    "not_checked": "M10 17.2a7.2 7.2 0 1 0 0-14.4 7.2 7.2 0 0 0 0 14.4ZM6.8 10h6.4",
    "chev": "M5 7.6l5 5 5-5",
    "arrow": "M3.6 10h12.2M11.4 5.6 15.8 10l-4.4 4.4",
    "close": "M5.5 5.5l9 9M14.5 5.5l-9 9",
    "out": "M11 4h5v5M16 4l-7 7M14 12.2V16H4V6h3.8",
    "copy": "M7.2 7.2h9v9h-9zM3.8 12.8V3.8h9",
    "refresh": "M16.7 9.2a6.7 6.7 0 1 0-1.9 4.7M16.7 3.3v5.9h-5.9",
    "dot": "M10 12a2 2 0 1 0 0-4 2 2 0 0 0 0 4Z",
    # a check flagged on the start page's board, to hand to the agent
    "flag": "M4.5 17.5V3.5M4.5 3.5h9.5l-1.8 3.4 1.8 3.4H4.5",
    # the pages of the rail, and the top bar's phone and settings
    "overview": "M3.5 3.5h5v5h-5zM11.5 3.5h5v5h-5zM3.5 11.5h5v5h-5zM11.5 11.5h5v5h-5z",
    "answer": "M3.3 4.2h13.4v9.2H7.5l-4.2 3.3zM7.5 8.8l1.7 1.7 3.3-3.3",
    "compare": "M3.3 16.7h13.4M5 9.2h3.3v7.5H5zM11.7 4.2h3.3v12.5h-3.3z",
    "phone": "M7.4 2.5h5.2a1.6 1.6 0 0 1 1.6 1.6v11.8a1.6 1.6 0 0 1-1.6 1.6H7.4a1.6 1.6 0 0 1-1.6-1.6V4.1a1.6 1.6 0 0 1 1.6-1.6ZM9.2 14.8h1.6",
    "settings": ("M12.5 10a2.5 2.5 0 1 1-5 0 2.5 2.5 0 0 1 5 0ZM16.17 12.5a1.42 1.42 0 0 0 .25 1.5l.08.08a1.67 1.67 0 1 1-2.33 "
                 "2.33l-.08-.08a1.42 1.42 0 0 0-1.5-.25 1.42 1.42 0 0 0-.83 1.25V17.5a1.67 1.67 0 1 1-3.33 0v-.08a1.42 1.42 0 0 0-.92"
                 "-1.25 1.42 1.42 0 0 0-1.5.25l-.08.08a1.67 1.67 0 1 1-2.33-2.33l.08-.08a1.42 1.42 0 0 0 .25-1.5 1.42 1.42 0 0 0-1.25"
                 "-.83H2.5a1.67 1.67 0 1 1 0-3.33h.08a1.42 1.42 0 0 0 1.25-.92 1.42 1.42 0 0 0-.25-1.5l-.08-.08a1.67 1.67 0 1 1 2.33"
                 "-2.33l.08.08a1.42 1.42 0 0 0 1.5.25H7.5a1.42 1.42 0 0 0 .83-1.25V2.5a1.67 1.67 0 1 1 3.33 0v.08a1.42 1.42 0 0 0 .83"
                 " 1.25 1.42 1.42 0 0 0 1.5-.25l.08-.08a1.67 1.67 0 1 1 2.33 2.33l-.08.08a1.42 1.42 0 0 0-.25 1.5V7.5a1.42 1.42 0 0 0"
                 " 1.25.83H17.5a1.67 1.67 0 1 1 0 3.33h-.08a1.42 1.42 0 0 0-1.25.83Z"),
    # the rows of the start page's Readiness card besides the phone: a screen on its stand, a box
    "computer": "M3.3 4.2h13.4v9.2H3.3zM7.5 16.7h5M10 13.4v3.3",
    "app": "M10 2.9 16.4 6.4v7.2L10 17.1 3.6 13.6V6.4L10 2.9ZM3.6 6.4 10 9.9l6.4-3.5M10 9.9v7.2",
    # the start page's run: fewer and more launches, the phone cooling down, what a run left, what a command printed
    "minus": "M5 10h10",
    "plus": "M10 5v10M5 10h10",
    # the start page's primary button: check, stop, dig deeper
    "play": "M7 4.6v10.8l8.6-5.4L7 4.6Z",
    "stop": "M6.6 5h6.8A1.6 1.6 0 0 1 15 6.6v6.8a1.6 1.6 0 0 1-1.6 1.6H6.6A1.6 1.6 0 0 1 5 13.4V6.6A1.6 1.6 0 0 1 6.6 5Z",
    "dig": "M9.2 14.2a5 5 0 1 0 0-10 5 5 0 0 0 0 10ZM16.6 16.6l-3.9-3.9",
    "thermo": "M8.4 11.6V4.4a1.6 1.6 0 0 1 3.2 0v7.2a3.2 3.2 0 1 1-3.2 0ZM10 8.2v5.4",
    "folder": "M2.9 5.4a1.2 1.2 0 0 1 1.2-1.2h3.6l1.7 1.9h6.5a1.2 1.2 0 0 1 1.2 1.2v8.3a1.2 1.2 0 0 1-1.2 1.2H4.1a1.2 1.2 0 0 1-1.2-1.2z",
    "printed": "M3.3 4.2h13.4v11.6H3.3zM6.2 8l2.4 2-2.4 2M10.4 12.4h3.4",
    # the checks
    "main_thread_waits": "M6 3h8M6 17h8M7 3c0 3.6 6 4.4 6 7s-6 3.4-6 7M13 3c0 3.6-6 4.4-6 7s6 3.4 6 7",
    "uninstrumented_cpu": "M10 17.2a7.2 7.2 0 1 0 0-14.4 7.2 7.2 0 0 0 0 14.4ZM7.9 8a2.1 2.1 0 1 1 2.9 1.9c-.5.3-.8.7-.8 1.3v.4M10 14v.1",
    "main_thread_outlier": "M2.5 14h3l1.7-2 1.8 2 2.2-9.5 2.1 9.5 1.7-2h2.5",
    "main_thread_block": "M5.5 8.5h9l1.8 8.5H3.7l1.8-8.5ZM7.8 8.5V6.7a2.2 2.2 0 0 1 4.4 0v1.8",
    "binder_txn": "M4 7h11.5M12.5 4l3 3-3 3M16 13H4.5M7.5 10l-3 3 3 3",
    "monitor_contention": "M5 9.2h10V17H5zM7.2 9.2V6.8a2.8 2.8 0 0 1 5.6 0v2.4M10 12.4v1.6",
    "anr": "M10 2.5v15M3.5 6.2l13 7.6M3.5 13.8l13-7.6M8.2 4 10 5.6 11.8 4M8.2 16 10 14.4l1.8 1.6",
    "anr_risk": "M10 17.2a7.2 7.2 0 1 0 0-14.4 7.2 7.2 0 0 0 0 14.4ZM8.4 7.4v5.2M11.6 7.4v5.2",
    "app_init": "M6.5 4.2 15.5 10l-9 5.8V4.2Z",
    "composables": "M10 3 2.8 6.8 10 10.6l7.2-3.8L10 3ZM2.8 10.2 10 14l7.2-3.8M2.8 13.6 10 17.4l7.2-3.8",
    "frame_jank": "M3 5h4v10H3zM8.5 5h4v10h-4zM14 5h3v10h-3",
    "gc_pressure": ("M4.2 9.6a6 6 0 0 1 10.3-3.9l1.2 1.2M15.7 3.8v3.1h-3.1M15.8 10.4a6 6 0 0 1-10.3 3.9l-1.2-1.2"
                    "M4.3 16.2v-3.1h3.1"),
    "io_wait": "M4 5c0-1.1 2.7-2 6-2s6 .9 6 2-2.7 2-6 2-6-.9-6-2ZM4 5v10c0 1.1 2.7 2 6 2s6-.9 6-2V5M4 10c0 1.1 2.7 2 6 2s6-.9 6-2",
    "main_thread_kernel_waits": ("M10 12.6a2.6 2.6 0 1 0 0-5.2 2.6 2.6 0 0 0 0 5.2ZM10 2.6v2.2M10 15.2v2.2M2.6 10h2.2"
                                 "M15.2 10h2.2M4.8 4.8l1.5 1.5M13.7 13.7l1.5 1.5M4.8 15.2l1.5-1.5M13.7 6.3l1.5-1.5"),
    "repeated_work": "M7.2 7.2h9v9h-9zM3.8 12.8V3.8h9",
    "runnable_starvation": "M6 6h8v8H6zM8.2 3v3M11.8 3v3M8.2 14v3M11.8 14v3M3 8.2h3M3 11.8h3M14 8.2h3M14 11.8h3",
}


def drawn(name: str) -> str:
    """A drawn icon by its name, or a dot for one this version does not draw."""
    return f'<svg class="i" viewBox="0 0 20 20" aria-hidden="true"><path d="{_PATHS.get(name) or _PATHS["dot"]}"/></svg>'


def icon_tile(name: str) -> str:
    """A drawn icon in the tinted square a tile opens with."""
    return f'<span class="ic">{drawn(name)}</span>'


# A level's tint for a whole tile: its icon, its chip, its drawings.
TINT = {"red": "lv-red", "yellow": "lv-yellow", "green": "lv-green", "grey": "lv-grey"}


def tile_head(icon_name: str, title_html: str, sub: str = "", *, right_html: str = "", tag: str = "h2",
              title_id: str = "") -> str:
    """A tile's first line: its icon, its title (already markup) and a line
    under it, and what stands at its right (a link, a tick)."""
    ident = f' id="{e(title_id)}"' if title_id else ""
    return (f'<div class="t-head">{icon_tile(icon_name)}<div><{tag} class="t-title"{ident}>{title_html}</{tag}>'
            + (f'<p class="t-sub">{e(sub)}</p>' if sub else "") + f"</div>{right_html}</div>")


def page_head(title_html: str, sub: Sequence[str] = (), action_html: str = "", *, title_id: str = "",
              sub_html: str = "") -> str:
    """The head a page opens with, in the start page's shape: the conclusion
    with its number as the h1 (already markup), the line of its numbers
    under it, each piece set apart, and the page's one primary action at its
    right, or under it on a phone; `sub_html`, markup that ends the line."""
    ident = f' id="{e(title_id)}"' if title_id else ""
    pieces = " · ".join(f"<span>{e(x)}</span>" for x in sub if x)
    line = f'<p class="pg-sub">{pieces}{sub_html}</p>' if pieces or sub_html else ""
    act = f'<div class="pg-act">{action_html}</div>' if action_html else ""
    return f'<header class="pg-head"><div class="pg-tt"><h1 class="pg-h"{ident}>{title_html}</h1>{line}</div>{act}</header>'


def figure(value: str, of_html: str = "", chip_html: str = "") -> str:
    """A tile's big figure, what it is of (already markup), and a chip. No
    figure where there is no `value`: what it is of and the chip stand alone."""
    return ('<div class="num-row">' + (f'<span class="n-big">{e(i18n.figure(value))}</span>' if value else "")
            + (f'<span class="of">{of_html}</span>' if of_html else "") + chip_html + "</div>")



# ---------------------------------------------------------------------------
# a page's times: one unit and one precision (#1506, #1530)


def limits_unit(took: float, limit: float | None) -> tuple[str, int]:
    """The unit and the digits a page says a report's times in: the limit's,
    as it was set (`plain.hum_limit`): seconds from a 100 ms limit, to a
    tenth or to as many digits as the limit has, whole milliseconds under
    it; so the time and its limit are never "620 ms" and "0.5 s", nor
    "1.21 s" and "2.0 s". Where both are under a second, whole milliseconds,
    "710 ms" and "500 ms" (#1787). One digit more, up to whole milliseconds, only
    where the time would read as its limit and is not it. Without a limit,
    whole milliseconds under a second, as `plain.hum_pair` says two times
    there ("423 ms", not "0.4 s" beside a median of "0.42 s"), and from a
    second the unit `plain.hum` says the time in, to a tenth of a second."""
    if not limit or limit <= 0:
        if 1 <= took < 1000:
            return "ms", 0
        number, unit = plain.hum(took).split(" ")
        return unit, len(number.split(".")[1]) if "." in number else 0
    if took < 1000 and limit < 1000:
        # Both under a second: whole milliseconds, as a page says such a
        # time (#1787), "710 ms" against "500 ms", not "0.7 s" and "0.5 s".
        digits = len(f"{limit:g}".partition(".")[2]) if limit < 100 else 0
        while digits < 1 and in_unit(took, "ms", digits) == in_unit(limit, "ms", digits) and took != limit:
            digits += 1
        return "ms", digits
    number, unit = plain.hum_limit(limit).split(" ")
    digits = len(number.split(".")[1]) if "." in number else 0
    if unit == "s":
        digits = max(digits, 1)
    most = 3 if unit == "s" else max(digits, 1)
    while digits < most and in_unit(took, unit, digits) == in_unit(limit, unit, digits) and took != limit:
        digits += 1
    return unit, digits


def page_time(ms: float) -> str:
    """A time with no limit beside it as a page's head says one, as `plain`
    writes it: whole milliseconds under a second ("690 ms"), from a second
    in seconds to a tenth (`limits_unit`). The unit a card follows where the
    head says no time of its own (#1787)."""
    return in_unit(ms, *limits_unit(ms, None))


def in_unit(ms: float, unit: str, digits: int) -> str:
    return f"{ms / 1000 if unit == 's' else ms:.{digits}f} {unit}"


def took_said(took: float, limit: float | None) -> tuple[str, str]:
    """A report's time and its limit as the page says them, in the limit's
    unit and digits (`limits_unit`), in the page's language."""
    unit, digits = limits_unit(took, limit)
    return said_ms(in_unit(took, unit, digits)), said_ms(in_unit(limit, unit, digits)) if limit else ""


def said_ms(said: str) -> str:
    """A time `plain` said ("1.9 s", "480 ms") in the page's language, its
    unit and its decimal sign ("1,9 с", `i18n.figure`)."""
    return str(i18n.figure(said))


def beside(times: Sequence[float], head: str) -> list[str]:
    """Times in the unit, and with the digits, the head says its time in
    (`head`, as `plain` says it: "1.2 s", "480 ms"), so one precision runs
    through the page (#1482 wrote one median in two precisions on the
    comparison). Where two of them would read alike and are not, all take
    one digit more (#1522): "1.21 · 1.24 · 1.31 s", not "1.2 · 1.2 · 1.3 s",
    whose spread is gone."""
    number, unit = head.split(" ")
    digits = len(number.split(".")[1]) if "." in number else 0
    said = [in_unit(ms, unit, digits) for ms in times]
    if len(set(said)) < len(said) and len(set(times)) > len(set(said)):
        said = [in_unit(ms, unit, digits + 1) for ms in times]
    return [said_ms(x) for x in said]


def one_unit(times: Sequence[float], head: str | None = None, *, whole_ms: bool = False) -> list[str]:
    """Times in the unit, and to the digits, the head says its time in
    (`head`, as `plain` says it), or `plain.hum` says the largest in: one
    precision on the page, "0.9 s" beside "1.2 s". A time above zero that
    would read as none at those digits is under their least step ("under
    0.1 s"), or, with `whole_ms`, in whole milliseconds ("20 ms"): a move,
    which takes a sign, and whose figure is what it says."""
    number, unit = (head or plain.hum(max(times))).split(" ")
    digits = max(len(number.partition(".")[2]), 1 if unit == "s" else 0)
    least = said_ms(in_unit(10 ** (3 if unit == "s" else 0) * 10 ** -digits, unit, digits))
    under = (lambda ms: said_ms(in_unit(ms, "ms", 0))) if whole_ms else (lambda _: t("dash.launches.under", least=least))
    return [under(ms) if 0 < ms and float(in_unit(ms, unit, digits).split(" ")[0]) == 0
            else said_ms(in_unit(ms, unit, digits)) for ms in times]


# ---------------------------------------------------------------------------
# a fold, a list


def fold(summary: str, body_html: str, cls: str = "", opened: bool = False) -> str:
    """<details>: a triangle and a name, no box. `big` is a large fold;
    `opened`, one drawn open."""
    return (f'<details class="tg{" " + cls if cls else ""}"{" open" if opened else ""}><summary>{TW}'
            f'<span>{e(summary)}</span></summary><div class="tg-b">{body_html}</div></details>')


def more(body_html: str, chip_html: str = "") -> str:
    """The fold at the foot of a tile: a chip, then Details, which opens the
    tile to the full width, in place. A `<details>`: it opens with script
    switched off as well."""
    return (f'<details class="more"><summary>{chip_html}<span class="more-w"><span class="o">{e(t("kit.details"))}</span>'
            f'<span class="l">{e(t("kit.less"))}</span>{drawn("chev")}</span></summary><div class="more-b">{body_html}</div>'
            '</details>')


# A drawer as `drawer` marks it, for `document` to take out of its place.
_DRAWN = re.compile(r"<!--drawer-->(.*?)<!--/drawer-->", re.S)


def drawer(ident: str, title: str, body_html: str, *, label: str | None = None, face: str | None = None) -> str:
    """A More link, and the drawer it opens: a panel at the right of the
    page with its title, Close, and what explains a part at length
    (`body_html`, markup). Both are drawn where the explanation was, and
    `document` sets the drawer outside the page. `face` is a link that is
    the name of what it explains, escaped: a ticket's title on the start
    page's board, which the link takes as its own name and draws with no
    chevron.

    With script switched off the link is an address in the page: the drawer
    shows while the address names it (`:target`), and Close, or a press
    beside the panel, goes back to the link. With script on, `base.js` opens
    it over the page as a modal: the page under it is inert, Escape closes
    it, and focus goes back to the link that opened it.

    `label` is the link's text where it says more than More, "Other
    scenario", and then names the drawer itself."""
    did = f"more-{ident}"
    at = e(did)
    opens = f'id="{at}-at" href="#{at}" aria-haspopup="dialog" aria-controls="{at}"'
    link = (f'<a class="dr-o dr-face" {opens}>{face}</a>' if face is not None else
            f'<a class="dr-o" {opens}>{e(label)}{drawn("chev")}</a>' if label else
            f'<a class="dr-o" {opens} aria-label="{e(t("kit.more_about", what=title))}">'
            f'{e(t("kit.more"))}{drawn("chev")}</a>')
    return link + panel(did, title, body_html)


def panel(did: str, title: str, body_html: str) -> str:
    """The drawer alone, with the id `did`, for a link elsewhere to open:
    an address that names it opens it (`base.js`), and focus goes back to
    the element whose id is `did` with `-at` after it, where Close leads
    with script switched off. `drawer` draws one with its More link."""
    did = e(did)
    back = f'href="#{did}-at" data-close'
    return (f'<!--drawer--><div class="drawer" id="{did}" role="dialog" aria-labelledby="{did}-h">'
            f'<a class="dr-sh" {back} tabindex="-1" aria-hidden="true"></a><div class="dr-p">'
            f'<div class="dr-h"><h2 class="dr-t" id="{did}-h">{e(title)}</h2><a class="ib dr-x" {back} '
            f'aria-label="{e(t("kit.close"))}">{drawn("close")}</a></div><div class="dr-b">{body_html}</div></div>'
            '</div><!--/drawer-->')


# The sounds a page plays when a run the reader started from it ends
# (`dash.chime`), in the order the settings offer them to hear.
_CHIMES = ("done", "fail", "waiting")


def chime(event: str, said: str) -> str:
    """The attributes of the part of a page a run ended into: what it says
    of the run (`dash.chime`) and the message that names it (`said`, a key).
    `base.js` says it only on the page that answers a run the reader watched
    end, by the sound, the tab's title while the tab is in the background,
    and a screen reader. Nothing where there is nothing to say."""
    if event not in _CHIMES or not said:
        return ""
    return f' data-chime="{e(event)}" data-chime-said="{e(t(said))}"'


def sound() -> str:
    """The Sound part of All settings, first in it: the one setting the
    reader keeps for themselves, a switch for the sound a page plays when a
    run the reader started ends, and a button to hear each one. It is
    on until the reader switches it off, and `base.js` remembers the choice
    in this browser. A sound needs script, and so does the part."""
    hear = "".join(f'<button type="button" class="btn snd-p" data-chime-play="{c}">{drawn("play")}'
                   f'{e(t("chime.play." + c))}</button>' for c in _CHIMES)
    return (f'<section class="snd needs-js" id="sound" aria-labelledby="snd-h"><h3 class="snd-h" id="snd-h">{e(t("chime.sound"))}</h3>'
            f'<label class="snd-on"><input type="checkbox" id="sound-on" checked> {e(t("chime.sound_on"))}</label>'
            f'<div class="snd-hear" role="group" aria-label="{e(t("chime.hear"))}">'
            f'<span class="small sub">{e(t("chime.hear"))}</span><span class="snd-bs">{hear}</span></div>'
            f'<p class="small sub">{e(t("chime.title_note"))}</p></section>')


def closed_tile(icon_name: str, title: str, body_html: str, sub: str = "", ident: str = "") -> str:
    """A tile that is one fold, closed until it is opened: its icon, its
    title and the line under it, and what it holds."""
    at = f' id="{e(ident)}"' if ident else ""
    return (f'<article class="tile tech"{at}><details><summary>{icon_tile(icon_name)}<div>'
            f'<h2 class="t-title">{e(title)}</h2>' + (f'<p class="t-sub">{e(sub)}</p>' if sub else "")
            + f'</div>{drawn("chev")}</summary><div class="tech-b">{body_html}</div></details></article>')


def quiet_list(items: Iterable[tuple[str, str, str]]) -> str:
    """Rows of an icon, a name and a sentence: `(tone, name, sentence)`."""
    return '<ul class="quiet-list">' + "".join(
        f"<li>{icon(k)}<div><b>{e(name)}</b><p>{e(said)}</p></div></li>" for k, name, said in items) + "</ul>"


# ---------------------------------------------------------------------------
# figures and charts


def _local(text: str) -> str:
    """A figure written with thousands apart by commas and a decimal point,
    "1,919.25", as the page's language writes it: as it is in English,
    "1 919,25" in Russian (`i18n.decimal`)."""
    if i18n.decimal("0.5") == "0.5":
        return text
    return i18n.decimal(text.replace(",", "\u00a0"))


def ms(v: float) -> str:
    """Milliseconds as a figure: 1,919 · 61.6 · 0.44, in the page's language."""
    return _local(words.ms_figure(v))


def exact(v: float) -> str:
    """The same number as the report holds it, for a tooltip, in the page's
    language."""
    return _local(f"{v:,.2f}")


_STEPS = (1, 1.2, 1.6, 2, 2.4, 3, 4, 5, 6, 8, 10)


def nice_top(v: float) -> float:
    """A round maximum for an axis: the first of 1, 1.2, 1.6, 2, 2.4, 3, 4, 5,
    6, 8 times a power of ten that holds `v`. Each quarters into round ticks."""
    if not v or v <= 0 or not math.isfinite(v):
        return 1.0
    power = 10.0 ** math.floor(math.log10(v))
    for step in _STEPS:
        if step * power >= v * (1 - 1e-9):
            return round(step * power, 6)
    return round(10 * power, 6)


def _pct(v: float, top: float) -> str:
    return f"{max(0.0, min(v, top)) / top * 100:.2f}%"


# How close two of a row's dots may stand, as a share of the axis, before
# they are drawn as one: on the widest axis a page draws, about 540 px, 1% is
# 5 px, two 10 px rings on one spot.
DOT_ROOM = 0.01
# How close two drawn dots may be, as a share of the axis, and still touch on
# the narrowest axis a page draws, about 100 px: a ring and a gap, 14 px.
# Dots this near each other carry their distances, and the stylesheet steps
# them up and down the page where the axis it draws is too short to hold
# them side by side (`.dot`, `--gp`, `--gn`, `--s`).
DOT_NEAR = 0.15


def apart(values: Sequence[float], top: float) -> list[float]:
    """A row's dots that are drawn: one for each launch, but one for launches
    that land within `DOT_ROOM` of the axis of each other, on one spot. The
    tooltip keeps every value."""
    out: list[float] = []
    for v in sorted(values):
        if not out or (v - out[-1]) / (top or 1) >= DOT_ROOM:
            out.append(v)
    return out


# Which way a dot steps from its neighbour, by the lane it is in, for the
# first, third... dot of a run of near ones and for the second, fourth...:
# on a lane of its own one up and the next down; in the lane before, above
# the lane after, the second steps up, away from it; in the lane after, down.
_STEP = {"": (-1, 1), "b": (0, -1), "a": (0, 1)}


def dots(values: Sequence[float], top: float, lane: str = "") -> str:
    """A row's launches as rings on its axis (`apart`), each that stands
    within `DOT_NEAR` of another stepped up or down from it (`_STEP`), so
    that two launches a few pixels apart on a narrow axis are two rings and
    never one shape, "oo". A ring that the step would still put on the ring
    two before it, at the same height, is not drawn: `--g2` is its distance
    to that one. The stylesheet does both, and only at a width where the
    rings would touch; the tooltip keeps every value."""
    drawn = apart(values, top)
    share = [(b - a) / (top or 1) for a, b in zip(drawn, drawn[1:], strict=False)]
    out, run = [], 0
    for i, v in enumerate(drawn):
        gp = share[i - 1] if i and share[i - 1] < DOT_NEAR else None
        gn = share[i] if i < len(share) and share[i] < DOT_NEAR else None
        run = run + 1 if gp is not None else 0
        side = _STEP[lane][run % 2]
        near = [("s", side), ("gp", gp), ("gn", gn)] if side and (gp is not None or gn is not None) else []
        if run >= 2:
            near.append(("g2", share[i - 2] + share[i - 1]))
        style = "".join(f";--{k}:{g:.4f}" if isinstance(g, float) else f";--{k}:{g}" for k, g in near if g is not None)
        out.append(f'<i class="dot{" " + lane if lane else ""}" style="left:{_pct(v, top)}{style}"></i>')
    return "".join(out)


def spans(cards: Sequence[int | None]) -> list[bool]:
    """Which cards of a grid of two columns take its whole width, so that the
    grid closes up with no half of a row left empty.

    A card is None for a check's card, or the number of rows of a group's. A
    group of more than one row spans the grid; a check's card and a group of
    one row take a column. When those are odd, the first check's card spans,
    or the one-row group where there is no check's card. The page puts its
    groups of one row before the longer ones, so that the cards of a column
    stand together and pair up in order."""
    wide = [n is not None and n > 1 for n in cards]
    halves = [i for i, w in enumerate(wide) if not w]
    if len(halves) % 2:
        checks = [i for i in halves if cards[i] is None]
        wide[(checks or halves)[0]] = True
    return wide


def areas(cards: Sequence[int | None], cols: int = 3, held: int = 2) -> list[tuple[int, int, int]]:
    """Where each card of a grid of `cols` columns stands, as `(row, column,
    width)`, with a card that sums them up at its natural height in the first
    column's top `held` rows, so the cards flow beside it and then under it.

    A card is as in `spans`: None or a group of one row is a column wide, a
    group of more rows two. Each takes the first place it fits in, the way a
    dense grid places it; then a place left empty in a row is taken by the
    card to its left, or the one to its right, so that every row up to the
    last card's is full."""
    taken = {(r, 1) for r in range(1, held + 1)}
    placed: list[list[int]] = []
    for n in cards:
        want = 2 if n is not None and n > 1 else 1
        row = 1
        while True:
            col = next((c for c in range(1, cols - want + 2)
                        if all((row, c + i) not in taken for i in range(want))), None)
            if col is not None:
                break
            row += 1
        taken.update((row, col + i) for i in range(want))
        placed.append([row, col, want])
    last = max((p[0] for p in placed), default=0)
    for row in range(1, last + 1):
        for col in range(1, cols + 1):
            if (row, col) in taken:
                continue
            left = next((p for p in placed if p[0] == row and p[1] + p[2] == col), None)
            right = next((p for p in placed if p[0] == row and p[1] == col + 1), None)
            if left:
                left[2] += 1
            elif right:
                right[1], right[2] = col, right[2] + 1
            else:
                continue
            taken.add((row, col))
    return [(r, c, w) for r, c, w in placed]


def _tick(v: float) -> str:
    """A figure of a chart's axis: thousands apart, a fraction to two places
    at most, in the page's language ("1,500.5", "1 500,5" in Russian)."""
    return _local(f"{v:,.2f}".rstrip("0").rstrip(".") or "0")


def chart(rows: Sequence[dict[str, Any]], top: float, *, mark: float | None = None,
          unit: str = "ms, median", title: str = "", rove: bool = False, per: float = 1.0, past: str = "") -> str:
    """One form for every chart: a row per thing measured, its name and its
    figures on one line, under them a bar on a track from a common baseline
    and a dot per run.

    A row is a dict: `name`, and `mono` when the name is an identifier; `subs`,
    the lines under the name; `value`, where the bar ends; `dots`, one per run;
    `figure`, the bold text at the right, and `notes`, the lines under it;
    `tip`, the exact figures for the tooltip (a row with one can take focus).
    `mark` is where the check fires on the same axis, or None; a row with
    `unmarked` is one the mark is not for, and goes without its line.

    A row with `quiet` is drawn in the soft blue of time: it stands beside
    the others to make up the whole and is no measure of what they measure.
    The colour is set on that bar alone and not by a class, because the
    stylesheet is written into every page: a page with no such row keeps the
    bytes it had.

    With `rove` the rows that take focus are one Tab stop, moved along with
    the arrow keys (`rove.js`), for a page that loads it.

    Every value is in milliseconds; the axis's ticks are divided by `per`,
    1000 for an axis said in seconds, whose `unit` says so.

    `past` says a mark beyond the axis's end, "limit 5 s →", at its right
    above the last tick; a page that draws one styles it (`compare.css`).
    """
    out = [f'<p class="chart-h">{e(title)}</p>' if title else "",
           f'<div class="cr ax{" past" if past else ""}" aria-hidden="true"><span></span><div class="ticks">'
           + "".join(f'<span style="left:{i * 25}%">{_tick(top * i / 4 / per)}</span>' for i in range(5))
           + f'</div><span class="ax-u">{e(unit)}</span>'
           + (f'<span class="ax-past">{e(past)}</span>' if past else "") + '</div>']
    line = f'<i class="thr" style="left:{_pct(mark, top)}"></i>' if mark and mark <= top else ""
    for r in rows:
        name = f'<span class="mono">{e(r["name"])}</span>' if r.get("mono", True) else f'<span>{e(r["name"])}</span>'
        subs = "".join(f'<span class="cr-s">{e(s)}</span>' for s in r.get("subs") or () if s)
        rings = dots(r.get("dots") or (), top)
        notes = "".join(f"<span>{e(n)}</span>" for n in r.get("notes") or () if n)
        tip = r.get("tip")
        focus = f' tabindex="0" data-tip="{e(chr(10).join(tip))}"' if tip else ""
        fill = ";background:var(--track)" if r.get("quiet") else ""
        out.append(f'<div class="cr"{focus}><div class="cr-n">{name}{subs}</div><div class="cr-v"><b>{e(i18n.figure(r["figure"]))}</b>{notes}</div>'
                   f'<div class="cr-p">{"" if r.get("unmarked") else line}<i class="bar" '
                   f'style="width:{_pct(r["value"], top)}{fill}"></i>{rings}</div></div>')
    return f'<div class="chart"{" data-rove" if rove else ""}>{"".join(out)}</div>'


def chart_key(bar: str = "median", dot: str | None = None, mark: str | None = None) -> str:
    """What the marks of a chart are, under it: the bar, the dot, the threshold."""
    return (f'<p class="key"><span><i class="k-bar"></i>{e(bar)}</span>'
            + (f'<span><i class="k-dot"></i>{e(dot)}</span>' if dot else "")
            + (f'<span><i class="k-thr"></i>{e(mark)}</span>' if mark else "") + "</p>")


# ---------------------------------------------------------------------------
# ticking rows, and the request for an agent


def tick_box(ident: str, kind: str, title: str, request: str, weight: float | None = None) -> str:
    """The flag of a check, at the right of its tile's first line: the
    start page board's flag (`drawn("flag")`), outlined, filled once the
    check is flagged, and the word, 44 px to hit. `request` is what goes to
    the agent when it is flagged, one line per row. `weight` is how large
    the largest thing the check found is, for the button that flags where
    to start."""
    heavy = f'data-weight="{weight:.3f}" ' if weight is not None else ""
    # The two words take one place as wide as the longer one, so a tick
    # never wraps the title beside it anew. The box's own name says what it
    # is; the words are for the eye.
    return (f'<label class="tick needs-js"><input type="checkbox" class="pick" id="pick-{e(ident)}" data-id="{e(ident)}" '
            f'data-level="{e(kind)}" {heavy}data-title="{e(title)}" data-req="{e(request)}" '
            f'aria-label="{e(t("kit.tick.label", title=title))}">'
            f'<span class="tick-b">{drawn("flag")}</span><span class="tick-w" aria-hidden="true"><span class="off">'
            f'{e(t("kit.tick.off"))}</span><span class="on">{e(t("kit.tick.on"))}</span></span></label>')


def agent(total: int, start: str, which: str, at: str = "") -> str:
    """The tile that leads to the agent, beside the checks from the start: how
    many are ticked as its figure, with Clear beside it, what they are, why
    Dig deeper waits while nothing is, and the button that ticks
    where to start; under Details, what the agent does with a tick and the
    tip on where to start. `total` is how many checks can be ticked, `start` the
    words of that button and `which` the ones it ticks, said in the tip
    (`picks.js` picks them: those that need attention, the `FOCUS` largest of
    them when there are more, or the two largest).

    A tick changes nothing of the tile's size, so nothing below it moves: the
    ticked checks have a place of their own three rows high, where the line on
    why Dig deeper waits stands while nothing is ticked; Clear and the button
    that ticks where to start keep their places while they have nothing to do
    (`picks.css`). `at` is its place in the page's arrival (`arrive`). Dig
    deeper itself, `id="agent-go"`, is the page's one primary action, in its
    head (`report_page._head`): the tile draws no second one."""
    dig = t("kit.dig")
    return (f'<article class="tile agent lv-act needs-js" id="agent" aria-labelledby="agent-h"{at}>'
            + tile_head("agent", e(dig), t("kit.agent.sub"), tag="h3", title_id="agent-h")
            + f'<div class="num-row"><span class="n-big" id="agent-n">0</span><span class="of">{e(t("kit.agent.ticked"))}</span>'
            f'<button type="button" class="btn quiet clear" id="agent-clear" hidden>{e(t("kit.clear"))}</button></div>'
            f'<div class="agent-slot"><ul class="agent-list" id="agent-list"></ul>'
            f'<p class="small sub" id="agent-why" role="status">{e(t("kit.agent.why", dig=dig))}</p></div>'
            f'<div class="rowf"><button type="button" class="btn" id="agent-start" data-n="{total}">{e(start)}</button></div>'
            + fold(t("kit.details"), f'<p class="agent-say">{e(t("kit.agent.say"))}</p><p class="tip"><b>{e(t("kit.agent.tip_lead"))}</b> '
                   f'{markup("kit.agent.tip", which=which, dig=Html(f"<b>{e(dig)}</b>"))}</p>', "foot")
            + '</article>')


def follow() -> str:
    """The pill that follows the reader once something is ticked and the tile
    that leads to the agent is out of view: how many, Clear, Dig deeper. The
    count is a piece of its own, so it can roll."""
    return ('<div class="pill needs-js" id="pill" hidden><span class="pill-t" id="pill-t"><span class="pill-n" id="pill-n">0'
            f'</span><span class="pill-w" id="pill-w">{e(t("kit.pill.ticked", n=0))}</span></span>'
            f'<button type="button" class="btn quiet" id="pill-clear">{e(t("kit.clear"))}</button>'
            f'<button type="button" class="btn primary" id="pill-go">{e(t("kit.dig"))}</button></div>')


# The request for an agent, block by block: the question, what the report
# warns, what the last comparison found worse where a served page has it, the
# rows it stands on, the report and the traces. Every block but the rows is
# put together once, by `report_page.request_text`'s own parts, and the dialog
# holds them so; the page's script adds the rows of what is ticked
# (`picks.js`), and nothing else, so what a person copies cannot drift from
# what a served page hands an agent (#1124). The request is written for the
# agent and stays in English whatever the page speaks: the server hands its own
# agent the same text (`dig.py`), and an agent reads the report in English.
WARN_HEAD = "The report warns, and these come first:"
ROWS_HEAD = "The rows of the report it stands on:"
# The most checks one question holds. More than this ticked, and the dialog
# says it is too much for one question (`many_note`). The report's advice
# on where to start ticks no more than this: it said "Tick the 4 that need
# attention" and the dialog, with those 4 ticked, "Tick fewer" (#932). Both
# take the number from here, and so do the screen before an agent starts
# and `picks.js`, from the dialog's `data-focus`.
FOCUS = 3


def many_note() -> str:
    """What the dialog says with more than `FOCUS` ticked, with `{n}` left
    in it for how many: the page's script and the screen before an agent
    starts put the number in."""
    return t("kit.ask.many", n="{n}", focus=FOCUS)


def ask(head: str, tail: str, *, start_html: str = "", starts: bool = False) -> str:
    """The request for an agent, to copy. The text is put together in the
    page from the rows of what is ticked: every block before them (`head`),
    the rows under their heading, and the last line (`tail`), as
    `report_page.request_text` does it.

    `start_html` is what a served page adds in place of the line on where
    to paste: the way to have the agent started from the page, which
    `starts` says it holds (Copy the request is then the second choice), or
    why the page cannot start one."""
    copy_look = "line" if starts else "primary"
    return (
        f'<dialog class="ask" id="ask" aria-labelledby="ask-h" data-head="{e(head)}" data-rows-head="{e(ROWS_HEAD)}" '
        f'data-tail="{e(tail)}" data-focus="{FOCUS}" data-many-note="{e(many_note())}"><div class="ask-in">'
        f'<div class="ask-h lv-act">{icon_tile("agent")}<h2 class="h2" id="ask-h">{e(t("kit.ask.title"))}</h2>'
        f'<button type="button" class="x" id="ask-close" aria-label="{e(t("kit.close"))}">{drawn("close")}</button></div>'
        f'<p>{e(t("kit.ask.lead"))}</p>'
        '<p class="tip" id="ask-many" hidden></p>'
        '<ul class="ask-list" id="ask-list"></ul>'
        + (start_html or f'<p class="small sub">{e(t("kit.ask.paste"))}</p>')
        + f'<div class="rowf"><button type="button" class="btn {copy_look}" id="ask-copy"{"" if starts else " autofocus"}>'
        f'{drawn("copy")}<span>{e(t("kit.ask.copy"))}</span></button></div>'
        f'<details class="tg"><summary>{TW}<span>{e(t("kit.ask.text"))}</span></summary>'
        '<div class="tg-b"><pre class="req" id="ask-text" tabindex="0"></pre></div></details>'
        '<p class="vh" id="ask-said" role="status"></p></div></dialog>')


# ---------------------------------------------------------------------------
# what the pages after the report add: a state that is no level, a whole cut
# in parts, label and value, a place in the code


_STATE = {
    "found": ('<circle cx="8" cy="8" r="7" fill="var(--ink)"/>'
              '<circle cx="8" cy="8" r="3.9" fill="none" stroke="var(--app)" stroke-width="1.5"/>'
              '<circle cx="8" cy="8" r="1.4" fill="var(--app)"/>'),
    "open": ('<circle cx="8" cy="8" r="6.2" fill="none" stroke="var(--ink2)" stroke-width="1.6"/>'
             '<circle cx="8" cy="8" r="2.2" fill="var(--ink2)"/>'),
    "left": ('<circle cx="8" cy="8" r="6.2" fill="none" stroke="var(--ink2)" stroke-width="1.6"/>'
             '<path d="M5.2 8h5.6" stroke="var(--ink2)" stroke-width="1.6" stroke-linecap="round"/>'),
}
STATES = tuple(_STATE)


def state(text: str, kind: str = "found", large: bool = False) -> str:
    """A state said the way a level is, an icon and a word on a ground, in ink
    and in no status colour: it is no level. `found` is something that came to
    an end, `open` something still going, `left` something given up."""
    return (f'<span class="st plain{" lg" if large else ""}">'
            f'<svg class="ico" viewBox="0 0 16 16" aria-hidden="true">{_STATE[kind]}</svg>{e(text)}</span>')


def split(parts: Sequence[dict[str, Any]], note: str = "") -> str:
    """One bar cut in parts that make up a whole: the piece that was found
    against the rest. The first part is drawn in the colour of measured time,
    the others in its soft neutral. The bar is a thin line, and a part is as
    wide as its share of it and no wider: a figure printed inside would
    widen a small one, and a part as tall as it is wide reads larger than it
    is, so every figure is in the key under the bar.

    A part is a dict: `value`, its share of the bar; `figure`, what the key
    says it is; `name_html`, what it is in the key, already markup; `tip`,
    the exact figures for the tooltip. `note` is one more thing the key
    says, where the bar was measured.
    """
    total = sum(max(float(p["value"]), 0.0) for p in parts) or 1.0
    bar, key = [], []
    for i, p in enumerate(parts):
        share = max(float(p["value"]), 0.0) / total
        look = "s-a" if i == 0 else "s-b"
        tip = p.get("tip")
        focus = f' tabindex="0" data-tip="{e(chr(10).join(tip))}"' if tip else ""
        bar.append(f'<i class="{look}" style="width:{share * 100:.2f}%"{focus}></i>')
        key.append(f'<span><i class="sw {look}"></i><span>{p["name_html"]}, {e(i18n.figure(p["figure"]))}, {e(t("unit.pct", n=f"{share * 100:.0f}"))}</span></span>')
    if note:
        key.append(f"<span>{e(note)}</span>")
    return f'<div><div class="split">{"".join(bar)}</div><p class="split-k">{"".join(key)}</p></div>'


def pairs(rows: Sequence[tuple[str, str]], cls: str = "props") -> str:
    """Rows of a label and its value between hairlines: `(label, value)`, the
    value already markup. `props` is a list of facts; `do` is the "Where /
    What to do" block, with a narrow label and text of the size of a
    sentence. In a narrow box the label stands above its value."""
    return f'<dl class="{cls}">' + "".join(
        f"<div><dt>{e(label)}</dt><dd>{value}</dd></div>" for label, value in rows) + "</dl>"


def place(text: Any) -> str:
    """A place in the code, read file first: its last part, the file with its
    lines, in ink, and the folders that file is in after it on a line of
    their own, quieter and smaller. A path is long and the eye looks for the
    file. Nothing is cut: the two parts are the whole place. The folders may
    break after a slash, and a part longer than its box breaks where it must.
    A place with no slash in it is one line."""
    whole = "" if text is None else str(text)
    folders, slash, name = whole.rpartition("/")
    if not slash or not name:
        return f'<code class="at">{e(whole).replace("/", "/<wbr>")}</code>'
    return (f'<span class="at-p"><code class="at">{e(name)}</code><span class="vh"> {e(t("kit.place.in"))} </span>'
            f'<span class="at-in">{e(folders + slash).replace("/", "/<wbr>")}</span></span>')


# ---------------------------------------------------------------------------
# what the comparison adds: which way something moved, said the way a level
# is said; notes under a verdict; a chart with a lane before and a lane after.
# The pills take their tints from `base.css`; the notes and the two lanes are
# styled by `compare.css`, so a page without them keeps the bytes it had.

# A movement's colour family and its icon. Green is a move for the better and
# red one for the worse; grey is no move called, and a verdict's slower or
# faster is grey with the arrow of its direction. On a report the same three colours
# say how much attention a check needs, so a page that shows movements says
# in words which of the two it means.
MOVE_TONE = {"better": "green", "gone": "green", "worse": "red", "new": "red", "no_change": "grey",
             "fine_both": "green", "not_checked": "grey", "not_compared": "grey",
             "slower": "grey", "faster": "grey"}
# A movement's word, by its key in the catalog.
MOVE_WORD = {m: f"move.{m}" for m in ("better", "gone", "worse", "new", "no_change", "fine_both", "not_checked",
                                      "not_compared", "slower", "faster")}
_ARROW = 'stroke="var(--app)" stroke-width="1.7" fill="none" stroke-linecap="round" stroke-linejoin="round"'
_MOVE = {
    # an arrow down: less time
    "better": f'<circle cx="8" cy="8" r="7" fill="var(--green)"/><path d="M8 4.4v6.6M5.2 8.4 8 11.2l2.8-2.8" {_ARROW}/>',
    # an arrow up: more time
    "worse": f'<circle cx="8" cy="8" r="7" fill="var(--red)"/><path d="M8 11.6V5M5.2 7.6 8 4.8l2.8 2.8" {_ARROW}/>',
    # an equals sign: no move
    "no_change": ('<circle cx="8" cy="8" r="6.2" fill="none" stroke="var(--grey)" stroke-width="1.6"/>'
                  '<path d="M5.4 6.6h5.2M5.4 9.4h5.2" stroke="var(--grey)" stroke-width="1.5" stroke-linecap="round"/>'),
    # a verdict's move that holds and is not called a change (#1076): the
    # arrow of its direction in grey, the ring of no change around it
    "faster": ('<circle cx="8" cy="8" r="6.2" fill="none" stroke="var(--grey)" stroke-width="1.6"/>'
               '<path d="M8 4.8v6M5.6 8.6 8 11l2.4-2.4" stroke="var(--grey)" stroke-width="1.5" fill="none" '
               'stroke-linecap="round" stroke-linejoin="round"/>'),
    "slower": ('<circle cx="8" cy="8" r="6.2" fill="none" stroke="var(--grey)" stroke-width="1.6"/>'
               '<path d="M8 11.2v-6M5.6 7.4 8 5l2.4 2.4" stroke="var(--grey)" stroke-width="1.5" fill="none" '
               'stroke-linecap="round" stroke-linejoin="round"/>'),
    # the rest are the shapes a level has: gone and fine are a tick, new is an
    # exclamation mark, what could not be looked at is a dash
    "gone": _SHAPE["green"], "fine_both": _SHAPE["green"], "new": _SHAPE["red"],
    "not_checked": _SHAPE["grey"], "not_compared": _SHAPE["grey"],
}
MOVES = tuple(_MOVE)


def move_icon(movement: Any) -> str:
    """The icon of a movement. One this version does not know is a dash."""
    return f'<svg class="ico" viewBox="0 0 16 16" aria-hidden="true">{_MOVE.get(movement, _SHAPE["grey"])}</svg>'


def move_pill(movement: Any, large: bool = False) -> str:
    """Which way something moved, as a level is shown: the icon, the word and
    the tint together. A movement this version does not know is grey."""
    kind = MOVE_TONE.get(movement, "grey")
    said = t(MOVE_WORD[movement]) if movement in MOVE_WORD else str(movement or "unknown").replace("_", " ").capitalize()
    return f'<span class="st {kind}{" lg" if large else ""}">{move_icon(movement)}{e(said)}</span>'


def notes(items: Iterable[tuple[str, ...]]) -> str:
    """What follows a verdict in its own block: `(tone, title, sentence)`,
    each an icon and a sentence whose first words are bold, and where a
    fourth part is given, a fold under the sentence (already markup). Names
    written in backticks become <code>. Nothing for no notes."""
    rows = "".join(f"<li>{icon(k if k in _SHAPE else 'grey')}<div class=\"stack gap-2\"><p><b>{e(title)}</b> "
                   f"{prose(said)}</p>{more[0]}</div></li>" if more else
                   f"<li>{icon(k if k in _SHAPE else 'grey')}<p><b>{e(title)}</b> {prose(said)}</p></li>"
                   for k, title, said, *more in items)
    return f'<ul class="notes">{rows}</ul>' if rows else ""


def chart2(rows: Sequence[dict[str, Any]], top: float, *, unit: str = "ms, median", title: str = "",
           per: float = 1.0) -> str:
    """Before and after in one row: two lanes on one axis, before above in the
    soft blue of time, after below in its full blue.

    A row is a dict as for `chart`, with a side in place of `value` and `dots`:
    `before` and `after`, each `{"value": …, "dots": […]}` or None for a side
    that has nothing. The side with nothing has no bar: its lane stays empty.
    Every value is in milliseconds; the axis's ticks are divided by `per`,
    1000 for an axis in seconds, as in `chart`.
    """
    out = [f'<p class="chart-h">{e(title)}</p>' if title else "",
           '<div class="cr ax" aria-hidden="true"><span></span><div class="ticks">'
           + "".join(f'<span style="left:{i * 25}%">{_tick(top * i / 4 / per)}</span>' for i in range(5))
           + f'</div><span class="ax-u">{e(unit)}</span></div>']
    for r in rows:
        name = f'<span class="mono">{e(r["name"])}</span>' if r.get("mono", True) else f'<span>{e(r["name"])}</span>'
        subs = "".join(f'<span class="cr-s">{e(s)}</span>' for s in r.get("subs") or () if s)
        lanes = ""
        for side, lane in (("before", "b"), ("after", "a")):
            got = r.get(side)
            if not got:
                continue
            lanes += f'<i class="bar {lane}" style="width:{_pct(got["value"], top)}"></i>' + dots(got.get("dots") or (), top, lane)
        said = "".join(f"<span>{e(n)}</span>" for n in r.get("notes") or () if n)
        tip = r.get("tip")
        focus = f' tabindex="0" data-tip="{e(chr(10).join(tip))}"' if tip else ""
        out.append(f'<div class="cr"{focus}><div class="cr-n">{name}{subs}</div><div class="cr-v"><b>{e(i18n.figure(r["figure"]))}</b>{said}</div>'
                   f'<div class="cr-p two">{lanes}</div></div>')
    return f'<div class="chart">{"".join(out)}</div>'


def chart2_key(dot: str | None = None, before: str | None = None, after: str | None = None) -> str:
    """What the marks of a two-lane chart are, under it."""
    before, after = before or t("cmp.side.before"), after or t("cmp.side.after")
    return (f'<p class="key"><span><i class="k-bar b"></i>{e(before)}</span><span><i class="k-bar"></i>{e(after)}</span>'
            + (f'<span><i class="k-dot"></i>{e(dot)}</span>' if dot else "") + "</p>")
