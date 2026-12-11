"""The tokens every page of `echolot ui` is drawn with (#1454): the colours
of the light and the dark theme, the type, the radii, the motion, and the
face, Outfit, written into the page.

What holds without a browser: the colour tokens are the ones the design
chose, every word reads at 4.5:1 or more on its ground in both themes, and
the pages' sheets take every type size, radius and drop of a shadow from
the tokens. What holds in one: the pages a project serves are set in Outfit
in both themes, on the theme's ground, and ask nothing of any host but the
server they came from.
"""

from __future__ import annotations

import re
import sys
from pathlib import Path
from urllib.parse import urlsplit

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import echolot  # noqa: E402
from echolot import ui  # noqa: E402
from echolot.pages import kit, tokens  # noqa: E402
from tests import browser  # noqa: E402
from tests.support import check  # noqa: E402
from tests.test_page_motion import WELCOME, declarations, rules  # noqa: E402
from tests.test_ui import Project, adb, project, quiet, running  # noqa: E402, F401

PAGES = Path(echolot.__file__).resolve().parent / "pages"
SHEETS = sorted(p.name for p in PAGES.glob("*.css"))
CHROME = browser.find()

# The colours as the design chose them: light, then dark.
CHOSEN = {
    "--stage": ("#a9a8a7", "#0d0d0d"), "--app": ("#ebe8e6", "#1b1a19"), "--app2": ("#e5e2e0", "#171615"),
    "--card": ("rgba(255, 255, 255, .40)", "rgba(255, 255, 255, .045)"),
    "--cardb": ("rgba(255, 255, 255, .75)", "rgba(255, 255, 255, .07)"),
    "--cell": ("rgba(255, 255, 255, .62)", "rgba(255, 255, 255, .06)"), "--hi": ("#ffffff", "#4a4744"),
    "--ink": ("#1a1a1a", "#f1efed"), "--ink2": ("#5a5653", "#b0aca8"),
    "--line": ("rgba(0, 0, 0, .07)", "rgba(255, 255, 255, .08)"),
    "--btn": ("#0e0e0e", "#f1efed"), "--btnt": ("#ffffff", "#111111"),
    "--track": ("#dcd9d6", "#4a4744"), "--fill": ("#2a2a2a", "#e8e6e3"),
    "--red-b": ("#f4dada", "#3d2323"), "--red": ("#a33333", "#f59a9a"),
    "--amber-b": ("#fcefc7", "#3d3112"), "--amber": ("#855400", "#f5c542"),
    "--green-b": ("#d5ebe5", "#1d3230"), "--green": ("#0b6a5c", "#7fd6c4"),
    "--grey-b": ("#e3e0dd", "#2c2a29"), "--grey": ("#57534f", "#b3aea9"),
    "--blue-b": ("#dfe5f8", "#252b40"), "--blue": ("#3d52ad", "#a9b9f7"),
    "--wash": ("rgba(0, 0, 0, .05)", "rgba(255, 255, 255, .06)"),
    "--red-f": ("#f59a9a", "#f59a9a"), "--amber-f": ("#f5c542", "#f5c542"), "--green-f": ("#7fd6c4", "#7fd6c4"),
    "--amber-i": ("#f5b000", "#f5b000"), "--amber-on": ("#2b2000", "#2b2000"),
    "--sheen": ("rgba(255, 255, 255, .43)", "rgba(255, 255, 255, .02)"),
    "--glow-a": ("rgba(240, 190, 120, .34)", "rgba(235, 201, 130, .04)"),
    "--glow-b": ("rgba(150, 175, 235, .26)", "rgba(169, 185, 247, .04)"),
    "--glow-c": ("rgba(127, 214, 196, .20)", "rgba(127, 214, 196, .04)"),
}
# The depth every theme sets for itself (#1820): the glass's sheen and the frame's light, how much of a level's pale
# ground tints its tile and how much of its fill its edge and its shadow take, and every shadow.
DEPTH = ("--sheen", "--glow-a", "--glow-b", "--glow-c", "--tint-top", "--tint-foot", "--tint-edge", "--tint-glow", "--hl",
         "--sh-near", "--sh-far", "--sh-float", "--sh-frame", "--raise", "--raise-btn", "--sunk", "--sh-sq")
# What a card's glass is made of, in every sheet that draws one.
CARDS = (("base.css", ".tile"), ("base.css", ".rail .grp"), ("base.css", ".sheet > * + *"), ("start.css", ".dash-card"),
         ("dig.css", ".dig"))
# What a tile, a tile of a level, a panel of a sheet and the rail's group give up on paper.
GLASS = ":is(.tile, .tile:is(.lv-red, .lv-yellow, .lv-green), .sheet > * + *, .rail .grp)"


# A radius: a pill's, a control's, a card's, round; a group's, its control's and the gap around it; a circle, a
# parent's, none, or the hairline end of a tick.
RADIUS = r"var\(--r-[smlo]\)|calc\(var\(--r-m\) \+ var\(--s1\)\)|50%|inherit|0|[23]px"


def _rgb(value: str) -> tuple[float, float, float, float]:
    if value.startswith("#"):
        return (int(value[1:3], 16), int(value[3:5], 16), int(value[5:7], 16), 1.0)
    r, g, b, a = re.findall(r"[\d.]+", value)
    return (float(r), float(g), float(b), float(a))


@pytest.mark.parametrize("theme", tokens.THEMES)
def test_the_colours_are_the_ones_chosen(theme):
    got = tokens.colours(theme)
    at = tokens.THEMES.index(theme)
    wrong = {name: (got.get(name), want[at]) for name, want in CHOSEN.items() if got.get(name) != _rgb(want[at])}
    check(f"every colour of the {theme} theme is the one chosen", not wrong, wrong)


@pytest.mark.parametrize("theme", tokens.THEMES)
def test_every_word_reads_on_its_ground(theme):
    measured = tokens.pairs(theme)
    check("ink and ink2 on every ground, a level's word on its ground, the button's word on the button",
          {(w, g) for w, g, _ in measured} >= {("--ink", "--card over --app"), ("--ink2", "--card over --app"),
                                               ("--red", "--red-b"), ("--amber", "--amber-b"), ("--green", "--green-b"),
                                               ("--grey", "--grey-b"), ("--blue", "--blue-b"), ("--btnt", "--btn"),
                                               ("--amber-on", "--amber-i"), ("--btnt", "--st-on"), ("--btnt", "--st-sleep"), ("--ink", "--st-kernel")},
          measured)
    low = [(w, g, round(r, 2)) for w, g, r in measured if r < tokens.MINIMUM and not g.startswith("--st-")]
    check(f"each at 4.5:1 or more in the {theme} theme", not low, low)
    unread = sorted(g for w, g, r in measured if g.startswith("--st-") and r < tokens.MINIMUM)
    check("a state's word that does not read on its segment is one the page draws in no segment of it (#1555)",
          unread == sorted(f"--st-{s}" for s, ok in tokens.reads(theme).items() if not ok), unread)


@pytest.mark.parametrize("theme", tokens.THEMES)
def test_the_main_threads_states_are_one_neutral_scale(theme):
    """The four states of the main thread (#1542): the bar's fill, two
    mixes of it into the track and the track, darkest to lightest in the
    light theme and lightest to darkest in the dark; no level's colour."""
    tok, scale = tokens.colours(theme), tokens.states(theme)
    check("on, sleep, wait and kernel", list(scale) == ["on", "sleep", "wait", "kernel"], scale)
    check("the scale runs from the fill to the track", scale["on"] == tok["--fill"] and scale["kernel"] == tok["--track"],
          scale)
    lum = [sum(scale[k][:3]) for k in ("on", "sleep", "wait", "kernel")]
    check("in steps one way", lum == sorted(lum) or lum == sorted(lum, reverse=True), lum)
    check("every state has a word, and it reads on its step (#1555, #1573)", set(tokens.state_words()) == set(scale)
          and all(tokens.reads(theme).values()), tokens.reads(theme))


def test_the_dark_wait_step_carries_a_readable_word():
    """#1573: in the dark theme no word reached 4.5:1 on the wait step, the
    fill mixed into the track at 32%, so its segment never had a label. The
    dark theme mixes less, a step nearer the track, and keeps the order of
    the four shades, lightest to darkest."""
    tok, scale = tokens.colours("dark"), tokens.states("dark")
    best = max(tokens.contrast(tok[word], scale["wait"]) for word in ("--ink", "--ink2", "--btnt"))
    check("a word reads on it at 4.5:1 or more", best >= tokens.MINIMUM, round(best, 2))
    lum = [sum(scale[k][:3]) for k in ("on", "sleep", "wait", "kernel")]
    check("the four shades run from the lightest to the darkest", lum == sorted(lum, reverse=True)
          and len(set(lum)) == 4, lum)
    light = tokens.colours("light")
    check("the light theme's wait step is as it was", [round(x, 6) for x in tokens.states("light")["wait"][:3]]
          == [round(0.32 * f + 0.68 * t, 6) for f, t in zip(light["--fill"][:3], light["--track"][:3], strict=True)])


def test_a_checks_square_is_filled_with_its_levels_pastel_in_both_themes():
    """#1817: the report's overview filled a red, amber or green square with
    the level's word colour, so in the light theme a card of fine checks was
    a dark wall and an amber square was brown. A square takes its level's
    fill, the dark theme's word colour in both themes. The words keep their
    own colours, a grey square its pale ground and ring, and the dark theme
    draws every square as it did."""
    light, dark = tokens.colours("light"), tokens.colours("dark")
    for level in ("red", "amber", "green"):
        fill = f"--{level}-f"
        check(f"{fill} is one colour in both themes, the dark theme's word colour",
              light[fill] == dark[fill] == dark[f"--{level}"], (light[fill], dark[fill], dark[f"--{level}"]))
        check(f"the light theme's word --{level} is its own, not the fill", light[f"--{level}"] != light[fill])
    base = {selector: dict(declarations(body)) for _, selector, body in rules(kit.asset("base.css"))}
    for tint, level in (("lv-red", "red"), ("lv-yellow", "amber"), ("lv-green", "green")):
        check(f".{tint} carries its level's fill", base[f".{tint}"].get("--tint-fill") == f"var(--{level}-f)", base[f".{tint}"])
    check(".lv-grey has no fill: a grey square is not filled", "--tint-fill" not in base[".lv-grey"], base[".lv-grey"])
    report = {selector: dict(declarations(body)) for _, selector, body in rules(kit.asset("report.css"))}
    filled = report[".dots a.lv-red, .dots a.lv-yellow, .dots a.lv-green"]
    check("a red, amber or green square is its level's fill, with no ring: a light edge on top and a short shadow (#1820)",
          filled == {"background": "var(--tint-fill)", "box-shadow": "var(--sh-sq)"}, filled)
    check("and the ring it sends as it lands is the fill too",
          report[".dots a:is(.lv-red, .lv-yellow, .lv-green)::after"].get("box-shadow") == "0 0 0 1.5px var(--tint-fill)")
    square = report[".dots a"]
    check("any other square is its level's pale ground with a ring of its word colour",
          square.get("background") == "var(--tint-soft)" and square.get("box-shadow") == "inset 0 0 0 1.5px var(--tint)",
          square)


def _rules(sheet: str, at: str = "") -> dict[str, dict[str, str]]:
    """A sheet's rules outside any at-rule, or inside the one that opens with
    `at`, by selector, a later rule of a selector over an earlier one; each
    value on one line."""
    out: dict[str, dict[str, str]] = {}
    for around, selector, body in rules(kit.asset(sheet)):
        if any(a.startswith(at) for a in around) if at else not around:
            out.setdefault(selector, {}).update((name, " ".join(value.split())) for name, value in declarations(body))
    return out


def test_a_card_is_glass_that_stands_off_the_frame():
    """#1820: the pages were flat, a card white glass with nothing behind it.
    The frame has pools of light over its first screen, a card lets them
    through under a sheen and casts a shadow; a tile of a level is tinted with
    the level's pale ground and casts its shadow in the fill; a filled button
    stands off its card, a well sits into it, and what floats casts the
    longest shadow. Every depth is a token of each theme. Nothing blurs what
    is behind a card: a blur under every card, and the light tiled down the
    whole page, cost a moving page its frames. The glass is the look, and
    stays where the system asks for less transparency; on paper the light and
    the shadows are gone."""
    base = kit.asset("base.css")
    blocks = re.findall(r":root(?::not\(\[data-theme=\"light\"\]\)|\[data-theme=\"dark\"\])? \{([^}]*color-scheme[^}]*)\}", base)
    check("three theme blocks: the light one and the dark one twice", len(blocks) == 3, len(blocks))
    for block in blocks:
        names = set(re.findall(r"(--[a-z0-9-]+):", block))
        check("each sets every depth of its own", names >= set(DEPTH), sorted(set(DEPTH) - names))
    said = [dict(re.findall(r"(--[a-z0-9-]+):\s*([^;]+);", block)) for block in blocks]
    check("the two dark blocks set the same depth", all(said[1][n] == said[2][n] for n in DEPTH),
          {n: (said[1][n], said[2][n]) for n in DEPTH if said[1][n] != said[2][n]})
    shared = _rules("base.css")
    depth = next(d for sel, d in shared.items() if sel == ":root" and "--glow" in d)
    check("the frame's light is its three pools", all(f"var(--glow-{x})" in depth["--glow"] for x in "abc")
          and depth["--glow"].count("radial-gradient(") == 3, depth["--glow"])
    check("a card's glass is a sheen fading from its top", depth["--glass"] == "linear-gradient(180deg, var(--sheen), transparent)")
    check("its shadow a hairline of light over the shadow it casts, a near one and a far one",
          depth["--sh-card"] == "var(--hl), var(--sh-out)" and depth["--sh-out"] == "var(--sh-near), var(--sh-far)", depth)
    check("which reaches past its sides and below it as far as what moves a card leaves room for",
          depth["--sh-side"] == "8px" and depth["--sh-foot"] == "16px", depth)
    blurred = [f"{sheet}: {sel}" for sheet in SHEETS for sel, d in _rules(sheet).items()
               if d.get("backdrop-filter", "none") != "none" or d.get("-webkit-backdrop-filter", "none") != "none"]
    check("nothing blurs what is behind a card", not blurred and "--blur" not in base, blurred)
    frame = shared[".page"]
    check("the frame is its gradient and casts a shadow on the stage",
          frame["background"] == "linear-gradient(180deg, var(--app), var(--app2))" and frame["box-shadow"] == "var(--sh-frame)"
          and frame["position"] == "relative" and frame["isolation"] == "isolate", frame)
    light = shared[".page::before"]
    check("its light is a layer of its own over its first screen, under what the frame holds",
          light.get("background") == "var(--glow)" and light.get("height") == "100vh" and light.get("z-index") == "-1"
          and light.get("will-change") == "transform" and light.get("position") == "absolute", light)
    for sheet, selector in CARDS:
        card = _rules(sheet)[selector]
        check(f"{sheet}: {selector} is glass that stands off the frame",
              card.get("background") == "var(--glass) var(--card)" and card.get("box-shadow") == "var(--sh-card)", card)
    level = shared[".tile:is(.lv-red, .lv-yellow, .lv-green)"]
    tint = ("linear-gradient(180deg, color-mix(in srgb, var(--tint-soft) var(--tint-top), transparent), "
            "color-mix(in srgb, var(--tint-soft) var(--tint-foot), transparent)), var(--glass) var(--card)")
    check("a tile of a level is its glass under its pale ground, more at the top than at the foot",
          level["background"] == tint and level["border-color"] == "var(--lv-edge)"
          and level["--lv-edge"] == "color-mix(in srgb, var(--tint-fill) var(--tint-edge), var(--cardb))", level)
    check("and casts its far shadow in its fill",
          level["box-shadow"] == "var(--hl), var(--sh-out)" and level["--sh-out"] == "var(--sh-near), var(--sh-lv) var(--lv-glow)"
          and level["--lv-glow"] == "color-mix(in srgb, var(--tint-fill) var(--tint-glow), transparent)", level)
    check("a closing box's stand-in is placed behind its content, and the script gives it the box's look",
          shared[".m-skirt"] == {"position": "absolute", "z-index": "-1", "pointer-events": "none"}, shared[".m-skirt"])
    group, lv = shared["::view-transition-group(*.m-tile)"], shared["::view-transition-group(*.m-lv)"]
    check("a morph's group draws the glass, the hairline edge and the shadow of the tile it clips, a level's in its colours",
          group.get("background") == "var(--glass) var(--card)" and group.get("box-shadow") == "inset 0 0 0 1px var(--cardb), var(--sh-card)"
          and lv.get("background") == tint
          and lv.get("box-shadow") == "inset 0 0 0 1px var(--lv-edge), var(--hl), var(--sh-near), var(--sh-lv) var(--lv-glow)"
          and [shared[f"::view-transition-group(*.m-{c})"] for c in ("red", "yellow", "green")]
          == [{"--tint-fill": f"var(--{lv}-f)", "--tint-soft": f"var(--{lv}-b)"} for lv in ("red", "amber", "green")]
          and shared["::view-transition-group(*.m-float)"].get("box-shadow") == "inset 0 0 0 1px var(--cardb), var(--sh-float)", group)
    check("the box that opens changes its content over early, and a neighbour that travels is its new picture from the start",
          shared["::view-transition-old(*.m-box)"]["animation-duration"] == "calc(var(--d) * .4)"
          and shared["::view-transition-new(*.m-box)"]["animation-delay"] == "calc(var(--d) * .25)"
          and shared["::view-transition-old(*.m-peer)"] == {"animation": "none", "opacity": "0"}
          and shared["::view-transition-new(*.m-peer)"] == {"animation": "none", "opacity": "1"})
    check("a filled button stands off its card, the black one further, and a quiet one lies flat",
          shared[".btn:not(.quiet)"] == {"box-shadow": "var(--raise)"}
          and shared[".btn.primary"].get("box-shadow") == "var(--raise-btn)" and "box-shadow" not in shared[".btn.quiet"]
          and shared[".btn:hover"]["box-shadow"].startswith("var(--raise), "))
    sunk = [("base.css", ".well"), ("report.css", ".lim-bar"), ("report.css", ".mb-t")]
    check("a well and a bar's track sit into the card",
          all(_rules(s)[sel].get("box-shadow") == "var(--sunk)" for s, sel in sunk), sunk)
    floating = [("base.css", ".dr-p"), ("base.css", "#tip"), ("picks.css", ".pill"), ("picks.css", "dialog.ask"),
                ("picks.css", ".m-fly")]
    check("what floats over the page casts the longest shadow",
          all(_rules(s)[sel].get("box-shadow") == "var(--sh-float)" for s, sel in floating), floating)
    kept = [sheet for sheet in SHEETS if "prefers-reduced-transparency" in kit.asset(sheet)]
    check("the glass stays where the system asks for less transparency: no sheet takes it away", not kept, kept)
    paper = _rules("base.css", "@media print")
    check("on paper: no light and no shadow",
          paper[".page"].get("background") == "none" and paper[".page"].get("box-shadow") == "none"
          and paper[".page::before"] == {"content": "none"} and paper[GLASS] == {"box-shadow": "none"}, paper)
    for sheet, selector in CARDS[3:]:
        check(f"{sheet}: {selector} gives up the same on paper, in its own sheet",
              _rules(sheet, "@media print")[selector] == {"box-shadow": "none"})


def test_the_ratio_is_wcag_s():
    black, white, grey = (0, 0, 0, 1.0), (255, 255, 255, 1.0), (118, 118, 118, 1.0)
    check("black on white is 21:1, and either way round", round(tokens.contrast(black, white), 2) == 21.0
          and tokens.contrast(white, black) == tokens.contrast(black, white))
    check("a colour on itself is 1:1", tokens.contrast(grey, grey) == 1.0)
    check("#767676 on white is the lightest grey that passes", 4.5 <= tokens.contrast(grey, white) < 4.6)
    check("glass is laid over what is under it", tokens.ground("light", ("--app", "--card"))[:3]
          == tuple(0.4 * 255 + 0.6 * v for v in _rgb(CHOSEN["--app"][0])[:3]))


def test_the_sheets_take_type_radii_and_motion_from_the_tokens():
    sizes, radii, shadows, moving = [], [], [], []
    for sheet in SHEETS:
        for around, selector, body in rules(kit.asset(sheet)):
            for name, value in declarations(body):
                where = f"{sheet}: {selector} {{ {name}: {value} }}"
                if name == "font-size" and not re.fullmatch(r"var\(--t-(xs|sm|md|xl|2xl)\)|[\d.]+em|0|inherit", value):
                    sizes.append(where)
                if name == "border-radius" and not (re.fullmatch(RADIUS, value)
                                                     or all(re.fullmatch(RADIUS, v) for v in value.split())):
                    radii.append(where)
                if name == "box-shadow" and any(not re.match(r"(inset |0 0 0 [\d.]+px |none$|(var\(--[a-z0-9-]+\)\s*)+$)",
                                                             part.strip())
                                                for part in re.split(r",(?![^(]*\))", value)):
                    shadows.append(where)
                if name == "transition" and value != "none" and WELCOME not in around:
                    moving.append(where)
    check("every type size is one of 12, 14, 16, 24 and 30", not sizes, sizes)
    check("every radius is a pill's, a control's, a card's or round", not radii, radii)
    check("a sheet drops no shadow of its own: a ring or a wash inside the box, or the depth's tokens (#1820)",
          not shadows, shadows)
    check("and nothing changes over time where the reader asked for less motion", not moving, moving)
    base = kit.asset("base.css")
    check("one curve, 150 ms for a press and 250 ms for a thing coming in or going out",
          "--d-fast: 150ms;" in base and "--d: 250ms;" in base and "--ease: cubic-bezier(.2, .8, .2, 1);" in base)
    check("focus is a ring of ink",
          ":focus-visible { outline: 2px solid var(--ink); outline-offset: 2px; }" in base)


@pytest.mark.skipif(CHROME is None, reason="no Chrome here to open the pages in")
@pytest.mark.parametrize("dark", [False, True], ids=["light", "dark"])
def test_the_served_pages_are_set_in_outfit_and_ask_no_other_host(project, dark):  # noqa: F811 - the fixture of test_ui
    project.ready().report().hunt(1, "What holds the first screen back?", current=True)
    theme = tokens.colours("dark" if dark else "light")
    stage = "rgb({}, {}, {})".format(*(int(v) for v in theme["--stage"][:3]))
    frame = "linear-gradient(rgb({}, {}, {}), rgb({}, {}, {}))".format(*(int(v) for v in theme["--app"][:3] + theme["--app2"][:3]))
    ink = "rgb({}, {}, {})".format(*(int(v) for v in theme["--ink"][:3]))
    chrome = browser.Chrome(CHROME)
    try:
        with running(project) as server:
            for path in ("", "report", "answer"):
                tab = chrome.page(1280, 900, reduce=True, dark=dark, watch=True)
                tab.goto(f"http://{ui.HOST}:{server.site.port}/{server.site.token}/{path}")
                tab.eval("document.fonts.ready.then(() => true)")
                name = path or "start"
                check(f"{name}: the body is set in Outfit",
                      tab.eval("getComputedStyle(document.body).fontFamily").startswith("Outfit,"))
                check(f"{name}: and Outfit is there, both weights, from the page itself",
                      tab.eval("document.fonts.check('400 14px Outfit') && document.fonts.check('500 14px Outfit')")
                      and tab.eval("[...document.fonts].filter(f => f.family.replace(/\"/g, '') === 'Outfit'"
                                   " && f.status === 'loaded').length") >= 1)
                drawn = (tab.eval("getComputedStyle(document.documentElement).backgroundColor"),
                         tab.eval("getComputedStyle(document.querySelector('.page')).backgroundImage"),
                         tab.eval("getComputedStyle(document.body).color"),
                         tab.eval("getComputedStyle(document.querySelector('.page'), '::before').backgroundImage"))
                check(f"{name}: in the theme's frame, its three pools of light over it (#1820), on its stage, in its ink",
                      (drawn[0], drawn[1], drawn[2], drawn[3].count("radial-gradient(")) == (stage, frame, ink, 3), drawn)
                asked = tab.requests()
                elsewhere = [u for u in asked if urlsplit(u).scheme != "data" and urlsplit(u).hostname != ui.HOST]
                check(f"{name}: no request leaves the server it came from", asked and not elsewhere, elsewhere)
                tab.close()
    finally:
        chrome.close()


@pytest.mark.skipif(CHROME is None, reason="no Chrome here to open the pages in")
def test_the_picked_scenarios_lines_are_in_the_first_ink_on_its_surface(project, tmp_path):  # noqa: F811 - the fixture of test_ui
    from tests.test_ui import SEVERAL, get, site_of
    project.app().config(SEVERAL).agents().doctor()
    page = tmp_path / "start.html"
    page.write_text(get(site_of(project), "").body, encoding="utf-8")
    theme = tokens.colours("dark")
    ink = "rgb({}, {}, {})".format(*(int(v) for v in theme["--ink"][:3]))
    check("--ink2 on --hi is under 4.5 in the dark, and --ink is not",
          tokens.contrast(theme["--ink2"], tokens.ground("dark", ("--hi",))) < 4.5
          <= tokens.contrast(theme["--ink"], tokens.ground("dark", ("--hi",))))
    chrome = browser.Chrome(CHROME)
    try:
        tab = chrome.page(1440, 900, reduce=True, dark=True)
        tab.goto(page.as_uri())
        tab.eval("document.querySelector('.opt input[value$=\":feedScroll\"]').click(); true")
        got = tab.eval("[...document.querySelectorAll('.opt:has(input:checked) :is(.opt-d, .opt-m, .opt-m code)')]"
                       ".map(n => getComputedStyle(n).color)")
        check("the picked card's sentence, its marks and their names are in --ink", len(got) >= 3 and set(got) == {ink}, got)
        rest = tab.eval("getComputedStyle(document.querySelector('.opt:not(:has(input:checked)) .opt-d')).color")
        check("a card not picked keeps --ink2", rest != ink, rest)
    finally:
        chrome.close()


@pytest.mark.skipif(CHROME is None, reason="no Chrome here to open the pages in")
@pytest.mark.parametrize("dark", [False, True], ids=["light", "dark"])
def test_a_main_thread_state_is_one_colour_on_the_start_page_and_the_report(project, tmp_path, dark):  # noqa: F811 - the fixture of test_ui
    """#1542: the report's bar drew "waiting for a free core" blue, where the
    start page's Launches card drew it on the neutral scale. Both now take
    the four states from `--st-*`: each state's segment and swatch is one
    colour on both pages, in both themes."""
    from echolot import plain
    from tests.test_report_page import make
    from tests.test_ui import get, site_of
    rep = make([], duration=1920.0, budget=500.0)
    rep["window"] |= {"duration_ms_min": 1900.0, "duration_ms_max": 1980.0, "main_thread": {
        "on_cpu": 900.0, "sleeping": 500.0, "waiting_for_cpu": 300.0, "in_kernel": 220.0, "window_ms": 1920.0}}
    project.ready().report(".echolot/out", plain.annotate(rep))
    site = site_of(project)
    colours = """(sel) => Object.fromEntries([...document.querySelectorAll(sel)].map(n => [
      [...n.classList].find(c => /^(ln|s)-(on|sleep|wait|kernel)$/.test(c)).replace(/^(ln|s)-/, ''),
      getComputedStyle(n).backgroundColor]))"""
    chrome = browser.Chrome(CHROME)
    try:
        got = {}
        for name, path, bar, key in (("start", "", ".ln-bar i", ".ln-key .ln-sw"), ("report", "report", ".seg i", ".seg-k .sw")):
            page = tmp_path / f"{name}.html"
            page.write_text(get(site, path).body, encoding="utf-8")
            tab = chrome.page(1440, 900, reduce=True, dark=dark)
            tab.goto(page.as_uri())
            got[name] = tab.eval(f"({colours})('{bar}')"), tab.eval(f"({colours})('{key}')")
            tab.close()
    finally:
        chrome.close()
    (start_bar, start_key), (report_bar, report_key) = got["start"], got["report"]
    check("both bars draw the four states", set(start_bar) == set(report_bar) == {"on", "sleep", "wait", "kernel"}, got)
    check("each state is one colour on both pages, in its bar and in its key",
          start_bar == report_bar == start_key == report_key, got)
    check("four colours, none of them a level's", len(set(start_bar.values())) == 4, start_bar)
