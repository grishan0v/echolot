"""The words of the pages, in the reader's language (#1368).

Every sentence a page writes is a message of a catalog, one file per
language in `locales/`: `en.json` is the source, and the fallback of every
other. A catalog is one flat object of dotted keys, a message being a string
or, for a sentence that counts something, its plural forms:

    "@name":   the language's name, in itself, for the switch
    "@plural": its plural rule, an ordered list of [category, condition], the
               last with no condition: CLDR's syntax for whole numbers
               (`n`, `%`, `=`, `!=`, `a..b`, lists, `and`, `or`)
    "@decimal": the sign between a number's whole part and its fraction,
               "," in Russian; a point where the catalog names none
    "@was":    in `en.json` alone, for a key whose message the pages word
               otherwise than a report's sentence does, that sentence's
               English: the old text a page reads the report back by (`was`)
    "start.reports.title": "Reports"
    "start.recorded": {"one": "{n} launch recorded", "other": "{n} launches recorded"}

A message names its placeholders, `{n}`, `{app}`; a name in backticks is
code, as `kit.prose` writes it. Which plural form is read is the language's
business: a call passes `n`, and the rule picks the form.

The language a page is drawn in is a `ContextVar`: `echolot ui` sets it for
the one request it answers (`use`), and a page written to disk is drawn in
the default (`default`). The scripts of a page take no copy of the words:
`kit.document` writes the messages they ask for into the page (`for_scripts`),
and `i18n.js` reads them there.

A new language is a new file in `locales/`, and nothing else: it is found,
offered by the switch, and checked against `en.json` by the self-check.
"""

from __future__ import annotations

import contextlib
import functools
import html
import json
import os
import re
from contextvars import ContextVar
from pathlib import Path
from typing import Any, Callable, Iterable, Iterator, Mapping

from ..words import Figure, Said, Time, ms_figure, time_figure, times_figures

LOCALES = Path(__file__).parent / "locales"
SOURCE = "en"
# The setting that names the language where the reader has chosen none: for
# `echolot ui` before the switch is pressed, and for a page written to disk.
ENV = "ECHOLOT_LANG"
# The one cookie of `echolot ui`: the language chosen with the switch. It is
# no secret, and is read only as the name of a catalog there is.
COOKIE = "echolot-lang"
# What a catalog's file may be called: `ru`, `pt-BR`.
_CODE = re.compile(r"[a-z]{2,3}(?:-[A-Z]{2})?")
_PLACE = re.compile(r"\{(\w+)\}")
_TICKS = re.compile(r"`([^`]+)`")
# A time as the engine and the pages write it, "1.9 s", "480 ms", "1 919 ms".
_TIME = re.compile(r"([+-]?\d[\d\u00a0]*(?:[.,]\d+)?) (s|ms)")
_POINT = re.compile(r"(?<=\d)\.(?=\d)")


class Html(str):
    """A value of a placeholder that is markup already, built by the page: a
    link, a bold name, a `<time>`. Everything else is escaped."""


# ---------------------------------------------------------------------------
# the catalogs


def languages() -> list[str]:
    """The languages there is a catalog for, the source first."""
    found = sorted(p.stem for p in LOCALES.glob("*.json") if _CODE.fullmatch(p.stem))
    return [SOURCE] + [code for code in found if code != SOURCE]


@functools.lru_cache(maxsize=None)
def catalog(code: str) -> dict[str, Any]:
    """A language's catalog as its file holds it."""
    if not _CODE.fullmatch(code):
        raise KeyError(code)
    return json.loads((LOCALES / f"{code}.json").read_text(encoding="utf-8"))


def was() -> dict[str, Any]:
    """The report's English of each sentence the pages word otherwise
    (#1801), by its key: the message as the report says it, a string or its
    plural forms. A report keeps its words, the ones written before
    included, and the CLI says them; a page reads the report back by them
    and says the key's message, in English too."""
    held = catalog(SOURCE).get("@was")
    return held if isinstance(held, dict) else {}


def _englishes() -> Iterator[tuple[str, Any]]:
    """Each message of `en.json` by its key, and then each English a report
    says one of them in besides (`was`): every text a page reads a report's
    sentence back by."""
    yield from ((key, held) for key, held in catalog(SOURCE).items() if not key.startswith("@"))
    yield from was().items()


def name(code: str) -> str:
    """The language's name, in itself."""
    return str(catalog(code).get("@name") or code)


def known(code: Any) -> str | None:
    """`code` when there is a catalog for it, else None."""
    return code if isinstance(code, str) and code in languages() else None


# ---------------------------------------------------------------------------
# a plural rule: data in the catalog, the same evaluator here and in `i18n.js`


def parse_rule(condition: str) -> list[list[list[Any]]]:
    """A condition as the scripts get it too: a list of alternatives (`or`),
    each a list of relations (`and`), each `[mod, negated, [[lo, hi], ...]]`.
    An empty condition is an empty list: it always holds. Raises ValueError
    on what is not the syntax."""
    if not condition.strip():
        return []
    out = []
    for alternative in re.split(r"\s+or\s+", condition.strip()):
        relations = []
        for relation in re.split(r"\s+and\s+", alternative):
            m = re.fullmatch(r"\s*n\s*(?:%\s*(\d+)\s*)?(!=|=)\s*([0-9.,\s]+?)\s*", relation)
            if m is None:
                raise ValueError(f"not a plural condition: {relation!r}")
            ranges = []
            for part in m.group(3).split(","):
                lo, dots, hi = part.strip().partition("..")
                if not lo.isdigit() or (dots and not hi.isdigit()):
                    raise ValueError(f"not a range: {part!r}")
                ranges.append([int(lo), int(hi) if dots else int(lo)])
            relations.append([int(m.group(1)) if m.group(1) else 0, m.group(2) == "!=", ranges])
        out.append(relations)
    return out


@functools.lru_cache(maxsize=None)
def rules(code: str) -> list[tuple[str, list]]:
    """A language's plural rule, parsed: `[(category, condition)]`, in order."""
    return [(str(cat), parse_rule(str(cond))) for cat, cond in catalog(code).get("@plural") or [["other", ""]]]


def _holds(condition: list, n: int) -> bool:
    if not condition:
        return True
    for relations in condition:
        if all((any(lo <= (n % mod if mod else n) <= hi for lo, hi in ranges)) != negated
               for mod, negated, ranges in relations):
            return True
    return False


def category(code: str, n: Any) -> str:
    """The plural category of `n` in a language. A number that is not whole
    takes the last category."""
    parsed = rules(code)
    try:
        whole = float(n).is_integer()
    except (TypeError, ValueError):
        whole = False
    if whole:
        for cat, condition in parsed:
            if _holds(condition, abs(int(float(n)))):
                return cat
    return parsed[-1][0]


# ---------------------------------------------------------------------------
# the language of this page

_active: ContextVar[str | None] = ContextVar("echolot_language", default=None)
# Where the switch sends its form, for a page `echolot ui` serves. None for
# a page written to disk, which has no switch.
_serving: ContextVar[dict[str, str] | None] = ContextVar("echolot_language_switch", default=None)


def default() -> str:
    """The language where the reader has chosen none: `ECHOLOT_LANG`, where
    it names a catalog there is, else English."""
    return known(os.environ.get(ENV, "").strip()) or SOURCE


def active() -> str:
    return _active.get() or default()


def switch() -> dict[str, str] | None:
    """The switch's form for the page being drawn, or None."""
    return _serving.get()


@contextlib.contextmanager
def use(code: str | None, serving: dict[str, str] | None = None) -> Iterator[None]:
    """Draw in `code` (the default for None), and, for a served page, with
    the switch's form: `{"action": …}`."""
    a, s = _active.set(known(code)), _serving.set(serving)
    try:
        yield
    finally:
        _active.reset(a)
        _serving.reset(s)


def chosen(cookie: str | None, accept: str | None) -> str:
    """The language of a request: the switch's cookie, else `ECHOLOT_LANG`,
    else the browser's `Accept-Language` by weight, else English."""
    for part in (cookie or "").split(";"):
        key, _, value = part.strip().partition("=")
        if key == COOKIE and known(value.strip()):
            return value.strip()
    if known(os.environ.get(ENV, "").strip()):
        return default()
    return accepted(accept) or SOURCE


def accepted(accept: str | None) -> str | None:
    """The first language of `Accept-Language` there is a catalog for."""
    weighed = []
    for i, item in enumerate((accept or "").split(",")):
        tag, *params = [p.strip() for p in item.split(";")]
        q = 1.0
        for p in params:
            if p.startswith("q="):
                try:
                    q = float(p[2:])
                except ValueError:
                    q = 0.0
        if tag and tag != "*" and q > 0:
            weighed.append((-q, i, tag))
    have = languages()
    for _, _, tag in sorted(weighed):
        lang, _, region = tag.partition("-")
        for code in (f"{lang.lower()}-{region.upper()}" if region else None, lang.lower()):
            if code and code in have:
                return code
    return None


# ---------------------------------------------------------------------------
# a message


def decimal(text: Any, code: str | None = None) -> str:
    """A figure written with the language's decimal sign: "1,9" in Russian,
    "1.9" in English (#1517)."""
    code = code or active()
    sign = str((catalog(code) if known(code) else {}).get("@decimal") or ".")
    return str(text) if sign == "." else _POINT.sub(sign, str(text))


def figure(value: Any, code: str | None = None) -> Any:
    """A value as a page in `code` writes it: a time, "1.9 s", with its unit
    and decimal sign in the language ("1,9 с"); a `words.Figure` with its
    decimal sign; anything else as it is. In English, the value itself.
    Every placeholder is filled through this, so that one figure reads the
    same in the head, the cards and the sentences (#1517)."""
    code = code or active()
    if isinstance(value, Time):
        return _ms(value.ms, code)
    if code == SOURCE:
        return value
    if isinstance(value, Figure):
        return decimal(value, code)
    if type(value) is str and (m := _TIME.fullmatch(value)):
        key = "unit.s" if m.group(2) == "s" else "dash.unit.ms"
        held = catalog(code).get(key) if known(code) else None
        number = decimal(m.group(1), code).replace("-", "\u2212", 1)
        return str(held or catalog(SOURCE)[key]).replace("{n}", number)
    return value


def _ms(ms: float, code: str) -> str:
    """Milliseconds as a page's bars write them (`words.time_figure`): "180 ms",
    "57 мс", "1,01 с" in Russian."""
    said = time_figure(ms)
    if code == SOURCE:
        return said
    number, unit = said.split(" ")
    held = catalog(code).get("unit.s" if unit == "s" else "dash.unit.ms") if known(code) else None
    return str(held or catalog(SOURCE)["unit.s" if unit == "s" else "dash.unit.ms"]).replace("{n}", decimal(number, code))


def message(key: str, code: str | None = None) -> tuple[Any, str]:
    """A message as its catalog holds it, and the language it was found in:
    the active one, else the source. A key the source lacks is a fault of
    the page, and raises KeyError."""
    code = code or active()
    for lang in (code, SOURCE):
        held = catalog(lang).get(key) if lang == SOURCE or known(lang) else None
        if held is not None:
            return held, lang
    raise KeyError(key)


def _text(key: str, params: Mapping[str, Any]) -> str:
    held, lang = message(key)
    if isinstance(held, dict):
        cat = category(active(), params.get("n"))
        if cat not in held:
            cat = category(lang, params.get("n"))
        held = held.get(cat) or next(iter(held.values()))
    return str(held)


def t(key: str, **params: Any) -> str:
    """A message as text, its placeholders filled: for an attribute, a title,
    anything `kit.e` escapes after."""
    def fill(m: re.Match[str]) -> str:
        return str(figure(params[m.group(1)]))
    return _PLACE.sub(fill, _text(key, params))


# The longest name a pill keeps to one line: a short command, `echolot probe`,
# split in two reads as two words; a longer one, a path or a class's whole
# name, may still wrap, so that nothing runs past a phone's screen. Only a
# name a line could break inside, at a space, a hyphen or a slash, needs it.
SHORT_CODE = 30
_BREAKS = re.compile(r"[\s/-]")
# The marks that sit against the word before them, which a pill's right
# padding would part from it (`code_open`): a closing bracket among them,
# where the pill shares its brackets with more, "(`a` → `b`)" (#1635).
_MARKS = (":", ".", ",", ";", ")")


def code_open(parts: list[str], i: int, said: str | None = None) -> str:
    """The opening tag of the code of `parts[i]`, a name between the pieces
    of text around it, whose own text is `said` where it is not `parts[i]`
    as it stands (a message's placeholder, filled): `in-p` where it stands
    alone in brackets, "(app_marker)", or takes an "'s", "SplashActivity's
    frame", where the pill's padding would read as a space; `in-r` where a
    colon, a full stop, a comma or a semicolon follows it, "`inflate`: 180
    ms", where its right padding would (#1617); `in-l` where it opens
    brackets it shares with more, "(`a` → `b`)", where its left padding
    would (#1635); and `nw` where
    it is short enough to keep to one line and holds a place a line could
    break (`SHORT_CODE`, `base.css`). Every page writes a name in backticks
    with it."""
    after = parts[i + 1] if i + 1 < len(parts) else ""
    alone = (parts[i - 1].endswith("(") and after.startswith(")")) or after.startswith(("'s", "\u2019s"))
    marked = not alone and after.startswith(_MARKS)
    opens = not alone and i > 0 and parts[i - 1].endswith("(")
    name = parts[i] if said is None else said
    short = len(name) <= SHORT_CODE and bool(_BREAKS.search(name))
    classes = " ".join(c for c, on in (("in-p", alone), ("in-l", opens), ("in-r", marked), ("nw", short)) if on)
    return f'<code class="{classes}">' if classes else "<code>"


def markup(key: str, **params: Any) -> str:
    """A message as markup, for an element's text and never an attribute's:
    its words escaped, a name in backticks as <code>, a value that is `Html`
    as it is and any other escaped."""
    def piece(part: str, code: bool) -> str:
        out = []
        for i, bit in enumerate(_PLACE.split(part)):
            if i % 2 == 0:
                out.append(html.escape(bit, quote=False))
            else:
                value = figure(params[bit])
                out.append(str(value) if isinstance(value, Html) and not code else html.escape(str(value), quote=False))
        return "".join(out)
    parts = _TICKS.split(_text(key, params))
    return "".join(f"{code_open(parts, i, html.unescape(piece(p, True)))}{piece(p, True)}</code>" if i % 2
                   else piece(p, False) for i, p in enumerate(parts))


# ---------------------------------------------------------------------------
# the engine's sentences (#1415)


def said(text: Any, code: str | None = None, times: bool | Callable[[float], str] = False) -> Any:
    """A sentence of the engine's (`words.Said`) in the page's language: its
    message from that language's catalog, its placeholders filled, each one
    that is a `Said` said in the same language. In English, and for a key the
    language has no message for, the engine's own English, as it is: the
    page in English reads exactly what it read before the engine named its
    messages; but a sentence the pages word otherwise than the report
    (`was`) is said as its message in English too, "measurement" where the
    report says "window" (#1801). Anything that is not a `Said` comes back
    as it is. With
    `times`, a `words.Time` in it is written as a page's bars write a row's
    time, "180 ms", in English too (#1612); else as the engine says it. A
    `times` that is a function writes each from its milliseconds, in English,
    as a compare card's head writes its figures (#1627)."""
    if not isinstance(text, Said):
        return text
    code = code or active()
    if code == SOURCE:
        if times and _timed(text):
            return _said(text, code, times)
        return _in_page_words(text) if _reworded(text) else text
    return _said(text, code, times)


def _reworded(value: Any) -> bool:
    """Whether a value holds a sentence the pages word otherwise than the
    report (`was`): through the sentences it is made of, and through dicts,
    lists and tuples."""
    if isinstance(value, Said):
        return value.key in was() or any(_reworded(v) for v in (*value.parts, *value.args.values()))
    if isinstance(value, dict):
        return any(_reworded(v) for v in value.values())
    if isinstance(value, (list, tuple)):
        return any(_reworded(v) for v in value)
    return False


def _in_page_words(text: Said) -> Any:
    """A sentence in English as a page says it: the engine's own words, but
    each sentence of it that the pages word otherwise (`was`) said as its
    message. A sentence whose own English is not its message's, as a
    comparison's verdict is not (`moves.said_verdict`), keeps it, and only
    what of it is such a sentence's report English is said anew."""
    if not _reworded(text):
        return text
    if text.key in was():
        return _said(text, SOURCE, False)
    if text.key is None:
        return text.sep.join(str(_in_page_words(p)) if isinstance(p, Said) else str(p) for p in text.parts)
    said = _page_english(str(text), ("",))
    return text if said == str(text) else said


def _timed(text: Any) -> bool:
    """Whether a sentence says a `words.Time`, which a page writes otherwise
    than the engine's English does."""
    if isinstance(text, Time):
        return True
    return isinstance(text, Said) and (any(_timed(p) for p in text.parts) or any(_timed(v) for v in text.args.values()))


def _time(value: Time, code: str, times: bool | Callable[[float], str]) -> Any:
    """A `words.Time` as `said` writes it with `times`."""
    return figure(times(value.ms), code) if callable(times) else figure(value, code)


def _times_in(text: Any) -> Iterator[float]:
    """The milliseconds of every `words.Time` a sentence says, in the
    sentences it is made of too."""
    if isinstance(text, Time):
        yield text.ms
    elif isinstance(text, Said):
        for part in (*text.parts, *text.args.values()):
            yield from _times_in(part)


def _said(text: Said, code: str, times: bool | Callable[[float], str], report: bool = False) -> str:
    """`text` from `code`'s catalog; with `report`, in English, each sentence
    the pages word otherwise by its report's English (`was`)."""
    if text.key is None:
        return text.sep.join(str(_said(p, code, times, report) if isinstance(p, Said) else _time(p, code, times)
                                 if times and isinstance(p, Time) else str(p)) for p in text.parts)
    held = (was().get(text.key) if report else None) or (
        catalog(code).get(text.key) if code == SOURCE or known(code) else None)
    if held is None:
        return str(text)
    if isinstance(held, dict):
        cat = category(code, text.args.get("n"))
        held = held.get(cat) or next(iter(held.values()))
    # The times of one sentence in one unit and at one precision: seconds for
    # all where one is a second or more, "1,9 с при лимите 0,5 с", not
    # "… 500 мс" (#1787, `words.times_figures`).
    held_ms = list(dict.fromkeys(_times_in(text)))
    if times is True and len(held_ms) > 1 and max(held_ms) >= 1000:
        said_as = dict(zip(held_ms, times_figures(held_ms), strict=True))
        times = said_as.__getitem__
    params = {k: _said(v, code, times, report) if isinstance(v, Said) else (_time(v, code, times) if times
              else figure(str(v), code)) if isinstance(v, Time) else figure(v, code) for k, v in text.args.items()}
    return _PLACE.sub(lambda m: str(params[m.group(1)]), str(held))


def english(text: Said) -> str:
    """A `Said` as `en.json` says it in a report: a sentence the pages word
    otherwise by its report's English (`was`). For the check that the
    catalog's English is the engine's to the letter."""
    return _said(text, SOURCE, times=False, report=True)


@functools.lru_cache(maxsize=None)
def _was_phrases(prefixes: tuple[str, ...]) -> tuple[tuple[str, re.Pattern[str]], ...]:
    """The report's English of each sentence the pages word otherwise
    (`was`) whose key opens with one of `prefixes`, the longest first, as
    the pattern it matches inside a text: a number as a number, and a name
    or a phrase never past the end of a sentence."""
    out = []
    for key, english in was().items():
        if not key.startswith(prefixes):
            continue
        for sample in sorted({english} if isinstance(english, str) else set(english.values())):
            rx = ""
            for i, bit in enumerate(_PLACE.split(sample)):
                if i % 2 == 0:
                    rx += re.escape(bit)
                elif _NUMBER.fullmatch(bit):
                    rx += rf"(?P<{bit}><1|-?\d+(?:\.\d+)?)"
                else:
                    rx += rf"(?P<{bit}>(?:(?!\. ).)+?)"
            out.append((key, re.compile(r"(?<!\w)" + rx, re.S), len(_PLACE.sub("", sample))))
    return tuple((key, rx) for key, rx, _ in sorted(out, key=lambda o: (-o[2], o[0])))


def _page_english(text: str, prefixes: tuple[str, ...]) -> str:
    """A report's English text as a page in English says it: its own words,
    but each sentence of it that the pages word otherwise (`was`) said as
    its message (#1801), with its names and numbers as the report has them."""
    for key, rx in _was_phrases(prefixes):
        def say(m: re.Match[str], key: str = key) -> str:
            held, _ = message(key, SOURCE)
            if isinstance(held, dict):
                held = held.get(category(SOURCE, m.groupdict().get("n"))) or next(iter(held.values()))
            return _PLACE.sub(lambda p: m.group(p.group(1)), str(held))
        text = rx.sub(say, text)
    return text


# A reason a check did not run, as the report keeps it: sentences of
# `needs.SENTENCES` or of `plain`, joined, and where only some recordings
# lacked what it reads, how many, after the last (`needs.merged`).
_SOME = re.compile(r"(.+) \((\d+) of the (\d+) recordings\)\.", re.S)
_REASONS = ("needs.", "plain.reason.")


def reason(text: Any, code: str | None = None) -> Any:
    """Why a check did not run, in the page's language (#1541): each
    sentence of it that is a message's English said as that message, and
    how many of the recordings it was. In English, and for a reason with a
    sentence no catalog holds, the report's words as they are, but for a
    sentence the pages word otherwise (`was`), said as its message."""
    code = code or active()
    if not isinstance(text, str) or not text:
        return text
    some = _SOME.fullmatch(text)
    if code == SOURCE:
        if not some:
            return _page_english(text, _REASONS)
        return _page_english(some.group(1) + ".", _REASONS)[:-1] + text[some.end(1):]
    said = _sentences(some.group(1) + "." if some else text, code)
    if said is None:
        return text
    if not some:
        return said
    k, n = int(some.group(2)), int(some.group(3))
    held = catalog(code).get("needs.some") if known(code) else None
    if isinstance(held, dict):
        held = held.get(category(code, n)) or next(iter(held.values()))
    return str(held or "{reason} ({k} of the {n} recordings).").format(reason=said.rstrip("."), k=k, n=n)


def _sentences(text: str, code: str) -> str | None:
    """`text` as the messages whose English it is made of, one after another,
    each said in `code`; None where a piece of it is no such message."""
    english = {v: k for k, v in _englishes() if k.startswith(_REASONS) and k != "needs.some" and isinstance(v, str)}
    held = catalog(code) if known(code) else {}
    out, rest = [], text
    while rest:
        match = max((v for v in english if rest.startswith(v)), key=len, default=None)
        if match is None:
            return None
        said = held.get(english[match])
        out.append(said if isinstance(said, str) and said else match)
        rest = rest[len(match):].lstrip(" ")
    return " ".join(out)


# A row's caption under its bar, as a detector's SQL writes it: pieces joined
# by " · ", each a phrase of the detector's with names and numbers in it.
# `caption.<id>.<name>` holds a phrase of one detector, `caption.any.<name>`
# one several share; a placeholder named as a number (`_NUMBER`) is one,
# `{list}` is a list of more phrases, and any other is a name from the trace.
_CAPTION = " · "
_NUMBER = re.compile(r"(?:n|k|ms|mb|pct|x)\d*")


@functools.lru_cache(maxsize=None)
def _caption_phrases(det_id: str) -> tuple[tuple[str, re.Pattern[str]], ...]:
    """The phrases a caption of `det_id` can hold, the longest first, each
    as the pattern its English matches: a pattern for each plural form."""
    out = []
    for key, english in _englishes():
        if not key.startswith((f"caption.{det_id}.", "caption.any.")):
            continue
        for sample in sorted({english} if isinstance(english, str) else set(english.values())):
            out.append((key, *_pattern(sample)))
    return tuple((key, rx) for key, rx, _ in sorted(out, key=lambda o: (-o[2], o[0])))


def _pattern(sample: str) -> tuple[re.Pattern[str], int]:
    """The pattern an English phrase matches, and how long its words are."""
    rx = ""
    for i, bit in enumerate(_PLACE.split(sample)):
        if i % 2 == 0:
            rx += re.escape(bit)
        elif _NUMBER.fullmatch(bit):
            rx += rf"(?P<{bit}><1|-?\d+(?:\.\d+)?)"
        else:
            rx += rf"(?P<{bit}>.+?)"
    return re.compile(rx, re.S), len(_PLACE.sub("", sample))


def caption(text: Any, det_id: str, code: str | None = None) -> Any:
    """A row's caption in the page's language (#1558): each piece of it
    that is a phrase of its detector's said as that phrase's message, its
    numbers with the language's decimal sign. A name from the trace, and a
    piece no catalog holds, stay as they are; in English, the caption
    itself, but for a phrase the pages word otherwise (`was`), said as its
    message."""
    code = code or active()
    if not isinstance(text, str) or not text:
        return text
    if code == SOURCE:
        return _page_english(text, (f"caption.{det_id}.", "caption.any."))
    phrases = _caption_phrases(det_id)
    return _CAPTION.join(_phrase(piece, phrases, code) for piece in text.split(_CAPTION))


def _items(text: str) -> list[str]:
    """A list's items and the commas between them, in turn: a comma inside
    brackets is an item's own."""
    out, depth, start = [], 0, 0
    for at, ch in enumerate(text):
        depth += (ch in "([") - (ch in ")]")
        if ch == "," and depth == 0:
            gap = 2 if text[at + 1:at + 2] == " " else 1
            out += [text[start:at], text[at:at + gap]]
            start = at + gap
    return out + [text[start:]]


def _number(name: str, value: str, code: str) -> str:
    """A caption's number as the page writes it (#1581): a time in the
    precision of the bar beside it (`words.ms_figure`, "56" for the SQL's
    "56.0"), any other without a trailing ".0", and all with the language's
    decimal sign."""
    if value == "<1":
        return value
    if name.startswith("ms"):
        return decimal(ms_figure(float(value)).replace(",", "\u00a0"), code)
    return decimal(value.rstrip("0").rstrip(".") if "." in value else value, code)


def _phrase(piece: str, phrases: tuple[tuple[str, re.Pattern[str]], ...], code: str) -> str:
    for key, rx in phrases:
        if (m := rx.fullmatch(piece)) is None:
            continue
        values = {name: _number(name, v, code) if _NUMBER.fullmatch(name)
                  else "".join(_phrase(bit, phrases, code) if i % 2 == 0 else bit
                               for i, bit in enumerate(_items(v))) if name == "list"
                  else v
                  for name, v in m.groupdict().items()}
        held, _ = message(key, code)
        if isinstance(held, dict):
            n = m.groupdict().get("n")
            held = held.get(category(code, n)) or next(iter(held.values()))
        return _PLACE.sub(lambda p, said=values: said[p.group(1)], str(held))
    return piece


# A comparison's sentences as `comparison.json` keeps them, in English
# (`moves`): each a message of `cmp.said.`, a sentence of a report's verdict
# that a note repeats (`plain.verdict.`), or a reason a check did not run
# (`_REASONS`). A placeholder named `code…` is a name from the
# trace, kept as it is; `names` is a list of names, `list` one of `; `.
_ENGINE = ("cmp.said.", "cmp.note.", "plain.verdict.", *_REASONS)
_SAID_WORD = "cmp.said.word."
# The pieces of a sentence, each read back only where it stands in one
# (`_engine_value`): a threshold that changed, `{params}`, and a finding
# that moved for sure, `{clauses}`, and an anchor that changed, `{anchors}`,
# each with how its items are joined. A check's sentence for a side that
# drew no frames is said whole, by the page (`compare_page`).
_PIECES = {"params": ("cmp.said.param.", "; ", None), "clauses": ("cmp.said.clause.", "; ", None),
           "anchors": ("cmp.said.anchor.", " and ", "cmp.said.join.and")}
# An item of the list of what differed that is a phrase, not one word.
_UNLIKE_PIECE = "cmp.said.unlike_piece."
_NOT_SENTENCES = (_SAID_WORD, *(prefix for prefix, _, _ in _PIECES.values()), _UNLIKE_PIECE,
                  "cmp.said.drew_none.", "cmp.said.join.")


@functools.lru_cache(maxsize=None)
def _engine_phrases(prefix: str | None = None) -> tuple[tuple[str, re.Pattern[str]], ...]:
    """Every sentence of `_ENGINE`, the longest first, each as the pattern its
    English matches up to the end of a sentence: one for each plural form.
    With `prefix`, the pieces of one kind (`_PIECES`) instead, each to its end."""
    # An amount is a time with its unit or one in words, never a stretch of the sentence.
    amount = "|".join([r"[<+-]?\d[\d,]*(?:\.\d+)? m?s", *(re.escape(w) for w in _amount_words())])
    out = []
    for key, english in _englishes():
        if prefix is None and (not key.startswith(_ENGINE) or key.startswith(_NOT_SENTENCES)
                               or key == "needs.some"):
            continue
        if prefix is not None and not key.startswith(prefix):
            continue
        for sample in sorted({english} if isinstance(english, str) else set(english.values())):
            rx, size = _pattern(sample)
            if size:  # a message of its placeholders alone says nothing to read back
                body = re.sub(r"\(\?P<(was|now|amount|low|high)>\.\+\?\)",
                              lambda m: rf"(?P<{m.group(1)}>{amount})", rx.pattern)
                out.append((key, re.compile(body + (r"(?=\s|\Z)" if prefix is None else r"\Z"), re.S), size))
    return tuple((key, rx) for key, rx, _ in sorted(out, key=lambda o: (-o[2], o[0])))


def _amount_words() -> list[str]:
    """The amounts a comparison says in words, "next to nothing", the longest first."""
    return sorted((v for k, v in catalog(SOURCE).items() if k.startswith(_SAID_WORD) and isinstance(v, str)),
                  key=len, reverse=True)


def engine(text: Any, code: str | None = None) -> Any:
    """A sentence or several of a comparison's reading in the page's language
    (#1606): each read back as the message whose English it is, its times in
    the language's units and its numbers with its decimal sign, a name from
    the trace as it is. All or nothing: a text with a piece no catalog holds,
    a report's own words among them, stays in English, as does every text in
    English, but for a sentence the pages word otherwise (`was`), said as
    its message."""
    code = code or active()
    if not isinstance(text, str) or not text:
        return text
    if code == SOURCE:
        return _page_english(text, (*_ENGINE, _UNLIKE_PIECE))
    if not known(code):
        return text
    said = _read_back(text, code)
    return text if said is None else said


def _read_back(text: str, code: str, prefix: str | None = None) -> str | None:
    """`text` as the sentences of `_ENGINE` it is, one after another, or as
    one piece of the kind `prefix` names; None where it is not."""
    out, rest = [], text
    while rest:
        for key, rx in _engine_phrases(prefix):
            m = rx.match(rest)
            if m is None:
                continue
            values = {name: _engine_value(name, v, code) for name, v in m.groupdict().items()}
            if any(v is None for v in values.values()):
                continue
            held, _ = message(key, code)
            if isinstance(held, dict):
                held = held.get(category(code, m.groupdict().get("n"))) or next(iter(held.values()))
            out.append(_PLACE.sub(lambda p, said=values: str(said[p.group(1)]), str(held)))
            rest = rest[m.end():].lstrip()
            break
        else:
            return None
    return " ".join(out)


def _engine_value(name: str, value: str, code: str) -> str | None:
    """A placeholder's value in `code`, or None where it cannot be said."""
    if _NUMBER.fullmatch(name):
        return _number(name, value, code)
    if name.startswith("code"):
        return value
    if name.startswith("value"):
        # A config's value: a number in the language's form, `nothing` in
        # its words, any other as it is.
        if re.fullmatch(r"-?\d+(?:\.\d+)?", value):
            return decimal(value, code)
        word = _engine_word(value, code)
        return value if word is None else word
    if name == "list":
        said = [_engine_word(item, code) or _read_back(item, code, _UNLIKE_PIECE) for item in value.split("; ")]
        return None if None in said else "; ".join(str(s) for s in said)
    if name in _PIECES:
        # A piece of its kind, or how many more there are ("and 2 more").
        prefix, sep, joiner = _PIECES[name]
        said = [_read_back(item, code, prefix) or _read_back(item, code) for item in value.split(sep)]
        return None if None in said else (str(message(joiner, code)[0]) if joiner else sep).join(map(str, said))
    if name == "names":
        bits = _items(value)
        said = [_read_back(bit, code) if i % 2 == 0 else bit for i, bit in enumerate(bits)]
        return None if None in said else "".join(str(s) for s in said)
    if _TIME.fullmatch(value):
        return str(figure(value, code))
    if re.fullmatch(r"-?\d+(?:\.\d+)?", value):
        return decimal(value, code)
    word = _engine_word(value, code)
    return word if word is not None else _read_back(value, code)


def _engine_word(value: str, code: str) -> str | None:
    """A word or phrase of a comparison's sentence, `cmp.said.word.…` or an
    item of the list of what differed, `cmp.said.unlike.…`, in `code`."""
    for key, english in _englishes():
        if key.startswith((_SAID_WORD, "cmp.said.unlike.")) and english == value:
            held, _ = message(key, code)
            return str(held)
    return None


# The three texts of a detector's header (`@plain_title`, `@plain_why`,
# `@plain_clean`), each a message `detector.<id>.<field>` of the catalogs.
DETECTOR_FIELDS = ("title", "why", "clean")


def detector(det_id: str, field: str, english: str, code: str | None = None) -> str:
    """A detector's text (`DETECTOR_FIELDS`) in the page's language (#1528):
    its message from that language's catalog, where `english`, the text a
    report holds, is the header's words that `en.json` has for it. Any other
    text, a report's from a version whose header said otherwise or one the
    reading made of its own, and a language with no such message, stay as
    they are; in English, `english` itself."""
    code = code or active()
    key = f"detector.{det_id}.{field}"
    if code == SOURCE or not english or catalog(SOURCE).get(key) != english:
        return english
    held = catalog(code).get(key) if known(code) else None
    return held if isinstance(held, str) and held else english


def localised(value: Any) -> Any:
    """What the engine handed a page, with every `Said` in it said in the
    page's language: through dicts, lists and tuples, anything else as it
    is. In English, the value itself, unless it holds a sentence the pages
    word otherwise (`was`)."""
    if active() == SOURCE and not _reworded(value):
        return value
    if isinstance(value, Said):
        return said(value)
    if isinstance(value, dict):
        return {k: localised(v) for k, v in value.items()}
    if isinstance(value, list):
        return [localised(v) for v in value]
    if isinstance(value, tuple):
        items = [localised(v) for v in value]
        return type(value)(*items) if hasattr(value, "_fields") else tuple(items)
    return value


# ---------------------------------------------------------------------------
# what a page's scripts get

# A message a script asks for: `W('key'` or `W("key"`, the key written out.
SCRIPT_CALL = re.compile(r"""\bW\(\s*(['"])([\w.]+)\1""")


def script_keys(sources: Iterable[str]) -> list[str]:
    """The keys the scripts ask for, in the order they first do."""
    seen: dict[str, None] = {}
    for text in sources:
        for m in SCRIPT_CALL.finditer(text):
            seen.setdefault(m.group(2), None)
    return list(seen)


def for_scripts(keys: Iterable[str]) -> str:
    """The words a page's scripts use, as the object `kit.document` writes
    into `i18n.js`: the language, its plural rule and the source's (for a
    message that fell back to it), and each message. JSON, which is a
    literal of JS too, and safe inside <script>: no `<` is left in it."""
    code = active()
    data = {"lang": code, "plural": rules(code), "fallback": rules(SOURCE),
            "messages": {key: message(key, code)[0] for key in keys}}
    return json.dumps(data, ensure_ascii=False, sort_keys=True, separators=(",", ":")).replace("<", "\\u003c")
