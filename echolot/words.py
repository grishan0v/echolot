"""Small helpers for how a value reads: number checks, counts in words, and a
stored value of the wrong kind (#994).

Each of these was written again in the modules that needed it, and a copy
that got a fix left the others as they were. One copy lives here; a module
imports it, often under the private name its own lines already use.
`test_no_copied_helpers` fails when a top-level function is written out
twice again.
"""

from __future__ import annotations

import decimal
import math
from typing import Any, Sequence


def is_number(value: Any) -> bool:
    """An int or a float. True and false are no number here, though Python
    takes a bool for an int."""
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def is_ms(value: Any) -> bool:
    """A number that can be a duration: finite and not below zero."""
    return is_number(value) and math.isfinite(value) and value >= 0


def figure(value: float) -> str:
    """A number in its shortest form: `12` for 12.0, `0.5` for 0.5."""
    return f"{value:g}"


def ms_figure(v: float) -> str:
    """Milliseconds in the precision a page writes them, in English: whole
    from 1 up, rounded half up (57 for 56.5, 1,919), two digits below (0.44).
    A tenth of a millisecond is no figure a reader of a launch weighs (#1787)."""
    if v >= 1:
        return f"{math.floor(v + 0.5):,}"
    text = f"{v:.2f}"
    return text.rstrip("0").rstrip(".") if "." in text else text


def time_figure(v: float) -> str:
    """A time of `v` milliseconds as a page writes one, in English, with its
    unit: in milliseconds under a second (`ms_figure`, "57 ms"), in seconds
    from one, to the hundredth at most ("1.01 s", "1.2 s", "2.0 s"), never
    "1,005 ms" (#1787). Every time a page says alone, in a sentence, a
    tile's figure, a bar or a link, is said here; several said together, by
    `times_figures`."""
    return f"{ms_figure(v)} ms" if v < 1000 else seconds_figure(v)


def seconds_in(v: float, digits: int) -> str:
    """`v` milliseconds in seconds to `digits` decimals, rounded half up."""
    step = decimal.Decimal(1).scaleb(-digits)
    return f"{(decimal.Decimal(repr(float(v))) / 1000).quantize(step, decimal.ROUND_HALF_UP):f} s"


def seconds_figure(v: float) -> str:
    """A time of `v` milliseconds in seconds, to the hundredth at most and as
    few digits as it has ("1.01 s" for 1005 ms, "0.5 s", "2.0 s")."""
    number = seconds_in(v, 2).split(" ")[0].rstrip("0")
    return f"{number}0 s" if number.endswith(".") else f"{number} s"


def times_figures(values: Sequence[float]) -> list[str]:
    """Times said together, in one sentence or one tile, as a page writes
    them (#1787): in milliseconds where all are under a second, else all in
    seconds ("1.9 s against a limit of 0.5 s"), at one precision: the fewest
    digits one of them takes (`seconds_figure`), one more up to the hundredth
    where two different times would read alike, and the thousandth only for
    two under 10 ms apart that read alike at the hundredth."""
    if not values or max(values) < 1000:
        return [time_figure(v) for v in values]
    digits = min(len(seconds_figure(v).split(" ")[0].partition(".")[2]) for v in values)

    def alike(d: int) -> list[tuple[float, float]]:
        return [(a, b) for i, a in enumerate(values) for b in values[i + 1:]
                if a != b and seconds_in(a, d) == seconds_in(b, d)]

    while digits < 2 and alike(digits):
        digits += 1
    if digits == 2 and alike(2) and all(abs(a - b) < 10 for a, b in alike(2)):
        digits = 3
    return [seconds_in(v, digits) for v in values]


def counted(n: int, one: str, many: str | None = None) -> str:
    """`1 run`, `3 runs`. `many` defaults to `one` with an `s`."""
    return f"{n} {one if n == 1 else (many or one + 's')}"


def counted_in_words(n: int, one: str, many: str) -> str:
    """`one run`, `3 runs`: as `counted`, with one spelled out."""
    return f"one {one}" if n == 1 else f"{n} {many}"


def lasted(seconds: float) -> str:
    """How long something took or has run, to the second under an hour:
    `35 s`, `18 min 35 s`, `2 h 5 min`, `3 days`."""
    s = int(round(seconds))
    if s < 60:
        return f"{s} s"
    if s < 3600:
        return f"{s // 60} min" + (f" {s % 60} s" if s % 60 else "")
    if s < 172800:
        return f"{s // 3600} h" + (f" {s % 3600 // 60} min" if s % 3600 // 60 else "")
    return f"{s / 86400:.0f} days"


def as_list(value: Any) -> list[Any]:
    """The list, or an empty one for a value of another kind."""
    return value if isinstance(value, list) else []


def as_dict(value: Any) -> dict[str, Any]:
    """The object, or an empty one for a value of another kind."""
    return value if isinstance(value, dict) else {}


class Figure(str):
    """A number as the engine writes it, "3.8", in a sentence a page says in
    its language: the page writes it with its language's decimal sign,
    "3,8" in Russian (#1517). It is the string itself everywhere else."""


class Time(str):
    """A time a sentence of the engine's says, as `plain.hum` says it, "0.2 s",
    which also holds its milliseconds (`ms`): a page writes it as the bars
    beside the sentence write a row's time, "180 ms" (`pages.i18n.figure`,
    #1612). Everywhere else it is the text."""

    ms: float

    def __new__(cls, text: str, ms: float) -> Time:
        out = super().__new__(cls, text)
        out.ms = float(ms)
        return out

    def __getnewargs__(self) -> tuple[Any, ...]:
        return (str(self), self.ms)


class Said(str):
    """A sentence of the engine's, in English, that also names the message a
    page says it with in the reader's language (#1415): `key`, a message of
    the pages' catalogs, and `args`, its placeholders. It is the English text
    everywhere a string is read: the CLI, a report, JSON, a test. Only a page
    asks for `key` (`pages.i18n.said`), and falls back to the text where its
    language has no such message.

    A value of `args` may be a `Said` too, said in the same language. A
    sentence made of several is `joined`: no key of its own, its `parts`
    said one by one with `sep` between them. Any other operation on a
    `Said` gives a plain string, the English one: a sentence that is built
    on after it is made is built with `joined`."""

    key: str | None
    args: dict[str, Any]
    parts: tuple[Any, ...]
    sep: str

    def __new__(cls, key: str | None, text: str, /, **args: Any) -> Said:
        out = super().__new__(cls, text)
        out.key, out.args, out.parts, out.sep = key, args, (), ""
        return out

    def __getnewargs__(self) -> tuple[Any, ...]:
        return (self.key, str(self))


def said_data(value: Any) -> Any:
    """A `Said` as JSON keeps it, so that a page drawn from a file says it in
    its language too: a sentence's `key`, its English `text` and its `args`;
    a `joined` one's `parts` and `sep`; a `Figure` as `{"figure": …}`; a
    `Time` as `{"time": …, "ms": …}`, so that a page drawn from the file
    writes it as one drawn as it is built does (#1627). Anything else as it
    is."""
    if isinstance(value, Said):
        if value.key is None:
            return {"parts": [said_data(p) for p in value.parts], "sep": value.sep}
        return {"key": value.key, "text": str(value), "args": {k: said_data(v) for k, v in value.args.items()}}
    if isinstance(value, Figure):
        return {"figure": str(value)}
    if isinstance(value, Time):
        return {"time": str(value), "ms": value.ms}
    return value


def said_from(data: Any, english: Any) -> Said | None:
    """The `Said` that `said_data` kept, where its English is `english`, the
    text the file holds beside it; None for anything else: no such data, a
    shape it does not write, or a sentence that is no longer that text."""
    try:
        said = _said_from(data)
    except (TypeError, ValueError, KeyError):
        return None
    return said if isinstance(said, Said) and str(said) == english else None


def _said_from(data: Any) -> Any:
    if isinstance(data, (str, int, float, bool)) or data is None:
        return data
    if not isinstance(data, dict):
        raise TypeError(data)
    if set(data) == {"figure"} and isinstance(data["figure"], str):
        return Figure(data["figure"])
    if set(data) == {"time", "ms"} and isinstance(data["time"], str) and is_number(data["ms"]):
        return Time(data["time"], data["ms"])
    if set(data) == {"parts", "sep"} and isinstance(data["parts"], list) and isinstance(data["sep"], str):
        return joined([_said_from(p) for p in data["parts"]], data["sep"])
    if set(data) == {"key", "text", "args"} and isinstance(data["key"], str) and isinstance(data["text"], str) \
            and isinstance(data["args"], dict):
        return Said(data["key"], data["text"], **{str(k): _said_from(v) for k, v in data["args"].items()})
    raise ValueError(data)


def joined(parts: Any, sep: str = " ") -> Said:
    """Several sentences, or pieces of one, as one: the English is the parts
    joined by `sep`, and a page says each part in its own language."""
    parts = tuple(parts)
    out = Said(None, sep.join(str(p) for p in parts))
    out.parts, out.sep = parts, sep
    return out
