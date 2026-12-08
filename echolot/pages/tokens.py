"""The colour tokens of `base.css`, read back from the sheet, and how far apart
a word and the ground it is set on are, in WCAG's contrast ratio.

A theme's tokens are its block on `:root` in `base.css`: the first one for
the light theme, the one on `:root[data-theme="dark"]` for the dark one. A
ground that is glass (`--card`, `--cell`) is laid over what is under it, as
the browser lays it, before a word is measured on it.
"""

from __future__ import annotations

import re
from typing import Sequence

from . import kit

THEMES = ("light", "dark")
# Where a word stands: the app's ground at its top and at its foot, a card on
# either, a cell on a card, and the selected surface. Each is a stack of
# tokens, the lowest first.
GROUNDS: tuple[tuple[str, ...], ...] = (
    ("--app",), ("--app2",), ("--app", "--card"), ("--app2", "--card"),
    ("--app", "--card", "--cell"), ("--app2", "--card", "--cell"), ("--hi",))
LEVELS = ("red", "amber", "green", "grey", "blue")
MINIMUM = 4.5

_OPENERS = {"light": ":root {", "dark": ':root[data-theme="dark"] {'}
_HEX = re.compile(r"#([0-9a-fA-F]{6})\b")
_RGBA = re.compile(r"rgba\(\s*(\d+),\s*(\d+),\s*(\d+),\s*([\d.]+)\s*\)")

Colour = tuple[float, float, float, float]
# The main thread's states (`--st-*`): a bar's fill, its track, or the one
# mixed into the other by a share; and the word a segment of each is set in.
_STATE = re.compile(r"--st-([a-z]+):\s*(?:var\(--(fill|track)\)|color-mix\(in srgb, var\(--fill\) (\d+)%, var\(--track\)\))\s*;")
# The block that sets the states for every theme.
_SHARED = re.compile(r":root \{([^}]*--st-on:[^}]*)\}")
_STATE_WORD = re.compile(r"--st-([a-z]+)-t:\s*var\((--[a-z0-9-]+)\)\s*;")


def _block(theme: str) -> str:
    """What `base.css` sets for a theme alone, between its braces."""
    css = kit.asset("base.css")
    start = css.index("{", css.index(_OPENERS[theme])) + 1
    return css[start:css.index("}", start)]


def colours(theme: str) -> dict[str, Colour]:
    """The colour tokens of a theme: each name and its red, green, blue (0 to
    255) and alpha (0 to 1)."""
    out = {}
    for name, value in re.findall(r"(--[a-z0-9-]+):\s*([^;]+);", _block(theme)):
        if m := _HEX.fullmatch(value.strip()):
            h = m.group(1)
            out[name] = (int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16), 1.0)
        elif m := _RGBA.fullmatch(value.strip()):
            out[name] = (float(m.group(1)), float(m.group(2)), float(m.group(3)), float(m.group(4)))
    return out


def states(theme: str) -> dict[str, Colour]:
    """The colours of the main thread's states in a theme, by state: each
    the bar's fill, its track, or the fill mixed into the track by its
    share, as `color-mix` mixes them. A theme may set a state of its own:
    the dark one, its wait step (#1573)."""
    tok = colours(theme)
    shared = _SHARED.search(kit.asset("base.css")).group(1)
    found = {name: (whole, share) for name, whole, share in _STATE.findall(shared)}
    found |= {name: (whole, share) for name, whole, share in _STATE.findall(_block(theme))}
    out = {}
    # In the order the states' words are set in: on, sleep, wait, kernel.
    for name, (whole, share) in sorted(found.items(), key=lambda kv: list(state_words()).index(kv[0])):
        part = 1.0 if whole == "fill" else 0.0 if whole == "track" else int(share) / 100
        fill, track = tok["--fill"], tok["--track"]
        out[name] = (*(part * f + (1 - part) * t for f, t in zip(fill[:3], track[:3], strict=True)), 1.0)
    return out


def state_words() -> dict[str, str]:
    """The word each state's segment is set in, by state; a state with none
    carries no word."""
    return dict(_STATE_WORD.findall(kit.asset("base.css")))


def reads(theme: str) -> dict[str, bool]:
    """Whether each state's word reads on its segment at 4.5:1 or more in a
    theme, by state: where it does not, the page draws none inside it."""
    tok, scale, words = colours(theme), states(theme), state_words()
    return {state: state in words and contrast(tok[words[state]], scale[state]) >= MINIMUM for state in scale}


def ground(theme: str, stack: Sequence[str]) -> Colour:
    """What the browser draws where the tokens of `stack` lie one over the
    other, the lowest first: one opaque colour."""
    tok = colours(theme)
    r, g, b, _ = tok[stack[0]]
    for name in stack[1:]:
        fr, fg, fb, a = tok[name]
        r, g, b = fr * a + r * (1 - a), fg * a + g * (1 - a), fb * a + b * (1 - a)
    return (r, g, b, 1.0)


def _luminance(c: Colour) -> float:
    def lin(v: float) -> float:
        v /= 255
        return v / 12.92 if v <= 0.03928 else ((v + 0.055) / 1.055) ** 2.4
    return 0.2126 * lin(c[0]) + 0.7152 * lin(c[1]) + 0.0722 * lin(c[2])


def contrast(word: Colour, on: Colour) -> float:
    """WCAG's contrast ratio of two opaque colours, 1 to 21."""
    a, b = sorted((_luminance(word), _luminance(on)), reverse=True)
    return (a + 0.05) / (b + 0.05)


def pairs(theme: str) -> list[tuple[str, str, float]]:
    """Every word a page sets on a ground, as (word, ground, ratio): ink and
    ink2 on each ground of `GROUNDS` (ink alone on the selected surface,
    where the second line takes the first colour), each level's word on its
    own pale ground, the button's word on the button, a word on a bar's fill
    and on its track, and a state's word on its segment (`states`)."""
    tok = colours(theme)
    out = []
    for stack in GROUNDS:
        under = ground(theme, stack)
        for word in ("--ink",) if stack == ("--hi",) else ("--ink", "--ink2"):
            out.append((word, " over ".join(reversed(stack)), contrast(tok[word], under)))
    for word, on in [*((f"--{x}", f"--{x}-b") for x in LEVELS),
                     ("--btnt", "--btn"), ("--btnt", "--fill"), ("--ink", "--track")]:
        out.append((word, on, contrast(tok[word], tok[on])))
    scale = states(theme)
    for state, word in state_words().items():
        out.append((word, f"--st-{state}", contrast(tok[word], scale[state])))
    return out
