#!/usr/bin/env python3
"""The agent's answer on the dashboard's cards (#1467), in the light theme and
the dark one, in a headless Chrome where one is found (`tests/browser.py`):

  - the page is drawn whole in each theme, wide and on a phone, a picture of
    it taken; with `ECHOLOT_SHOTS` set to a folder, the pictures are written
    there, for a person to look at;
  - every card is the card's glass, and what explains it waits closed under
    its Details, there to be opened; the causes stand two to a row where
    there is the room, and one to a row on a phone;
  - what a card shows reads right with its Details closed: a figure says what
    it is of, an estimate is called one beside its chip, and "No reference"
    says in a line that the causes are not shown to be what changed;
  - the bars a cause cites are one Tab stop, and the arrow keys move along
    them;
  - the line over a round's meter, in every catalog, stays one line beside
    its figure on a phone;
  - no two rings of a chart run together, at either width, and a part of
    the share bar is as wide as its share;
  - every gap, margin and padding of `answer.css` is a step of the scale.
"""

from __future__ import annotations

import os
import re
import struct
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from echolot.pages import answer_page, i18n, kit, tokens  # noqa: E402
from tests import answer_fixture as fx  # noqa: E402
from tests import browser  # noqa: E402
from tests.support import check  # noqa: E402
from tests.test_report_cards import SCALE, THEMES, same  # noqa: E402

CHROME = browser.find()
SERVED = '<button type="button" class="btn primary">Check again</button>'


@pytest.fixture(scope="module")
def chrome():
    if CHROME is None:
        pytest.skip("no Chrome here to run the page")
    one = browser.Chrome(CHROME)
    try:
        yield one
    finally:
        one.close()


@pytest.fixture(scope="module")
def states(demo_report):
    return fx.states(demo_report)


def served(states) -> str:
    """The answer with every cause and a change tied to none, as a server hands it out."""
    hunt, reports = states["many"]
    return answer_page.render(hunt, reports, again=fx.AGAIN, steps=fx.STEPS, action_html=SERVED)


def visible(tab, selector: str) -> list[str]:
    """The text of each element the selector finds that is shown on the page."""
    return tab.eval(f"[...document.querySelectorAll({selector!r})].filter(n => n.checkVisibility()).map(n => n.innerText)")


@pytest.mark.parametrize("width", [1280, 390])
@pytest.mark.parametrize("dark", THEMES, ids=["light", "dark"])
def test_the_answer_is_drawn_on_cards_in_each_theme(chrome, states, tmp_path, dark, width):
    theme = "dark" if dark else "light"
    page = tmp_path / "answer.html"
    page.write_text(served(states), encoding="utf-8")
    tab = chrome.page(width, 900, reduce=True, dark=dark)
    try:
        tab.goto(page.as_uri())
        colours = tokens.colours(theme)
        cards = tab.eval("[...document.querySelectorAll('main .tile')].map(t => getComputedStyle(t).backgroundColor)")
        check(f"{theme}: every card is the card's glass", cards and all(same(c, colours["--card"]) for c in cards),
              set(cards))
        folds = tab.eval("[...document.querySelectorAll('main details')].map(d => d.open)")
        check(f"{theme}: every fold is closed", folds and not any(folds), folds)
        heads = tab.eval("[...document.querySelectorAll('.causes > .tile')].map(t => Math.round(t.getBoundingClientRect().top))")
        rows = len(set(heads))
        check(f"{theme} at {width}: the causes two to a row where there is the room, one to a row on a phone",
              rows == (len(heads) + 1) // 2 if width > 899 else rows == len(heads), heads)
        shot = tab.screenshot()
        wide, tall = struct.unpack(">II", shot[16:24])
        check(f"{theme}: a picture of the whole page", shot[:8] == b"\x89PNG\r\n\x1a\n" and wide == width and tall > 900,
              (shot[:8], wide, tall))
        where = os.environ.get("ECHOLOT_SHOTS")
        if where:
            Path(where).mkdir(parents=True, exist_ok=True)
            (Path(where) / f"answer-{width}-{theme}.png").write_bytes(shot)
    finally:
        tab.close()


def test_what_a_card_shows_reads_right_with_its_details_closed(chrome, states, tmp_path):
    page = tmp_path / "answer.html"
    page.write_text(served(states), encoding="utf-8")
    tab = chrome.page(1280, 900, reduce=True)
    try:
        tab.goto(page.as_uri())
        check("No reference says in a line what it means for the causes",
              visible(tab, ".ans-h p.measure") == ["No reference. The causes are where it spends its time; "
                                                   "none is shown to be what changed."], visible(tab, ".ans-h p.measure"))
        check("each figure says it was measured, and of what",
              all(o.startswith("measured: ") for o in visible(tab, ".cause .num-row .of"))
              and len(visible(tab, ".cause .num-row .of")) == 2, visible(tab, ".cause .num-row .of"))
        check("each estimate is called one beside its chip",
              visible(tab, ".cause .do .est + .sub") == ["estimate"] * 3, visible(tab, ".cause .do .est + .sub"))
        check("how a cause happens is out of sight", visible(tab, ".cause .c-said") == [])
        tab.eval("document.querySelector('#cause-1 details.more > summary').click()")
        said = visible(tab, "#cause-1 .more-txt")
        check("opened, its Details say how it happens and how sure the agent is, and not again that a figure is "
              "an estimate (#1632)", len(said) == 1 and "How sure" in said[0] and "Expected back" not in said[0], said)
        check("and the opened card takes the row",
              tab.eval("Math.round(document.querySelector('#cause-1').getBoundingClientRect().width)")
              == tab.eval("Math.round(document.querySelector('.causes').getBoundingClientRect().width)"))
        tab.eval("document.querySelector('#cause-3 details.more > summary').click()")
        widths = tab.eval("[...document.querySelectorAll('#cause-3 .more-b, #cause-3 .more-m')]"
                          ".map(n => Math.round(n.getBoundingClientRect().width))")
        check("a cause with nothing to say of itself gives its bars the whole of its Details",
              len(widths) == 2 and widths[0] == widths[1], widths)
        tab.eval("document.querySelector('#check-again details.foot > summary').click()")
        check("Check again's Details say what the command does",
              visible(tab, "#check-again details.foot p") == ["Check the app again: this records it once more and shows "
                                                              "what moved since the first round."])
    finally:
        tab.close()


def test_the_bars_a_cause_cites_are_one_tab_stop(chrome, states, tmp_path):
    page = tmp_path / "answer.html"
    page.write_text(served(states), encoding="utf-8")
    tab = chrome.page(1280, 900, reduce=True)
    try:
        tab.goto(page.as_uri())
        tab.eval("document.querySelector('#cause-1 details.more > summary').click()")
        bars = "[...document.querySelectorAll('#cause-1 .chart[data-rove] > [data-tip]')]"
        stops = tab.eval(f"{bars}.map(b => b.tabIndex)")
        check("one bar takes Tab, the first", len(stops) > 1 and stops[0] == 0 and set(stops[1:]) == {-1}, stops)
        tab.eval(f"{bars}[0].focus()")
        for kind in ("keyDown", "keyUp"):
            tab.send("Input.dispatchKeyEvent", {"type": kind, "key": "ArrowDown", "code": "ArrowDown",
                                                "windowsVirtualKeyCode": 40})
        check("down goes to the next bar, and Tab comes back to it",
              tab.eval(f"{bars}.indexOf(document.activeElement)") == 1 and tab.eval("document.activeElement.tabIndex") == 0)
    finally:
        tab.close()


def test_the_meter_of_a_round_is_one_line_on_a_phone_in_every_language(chrome, states, tmp_path):
    page = tmp_path / "open.html"
    hunt, reports = states["open"]
    page.write_text(answer_page.render(hunt, reports), encoding="utf-8")
    tab = chrome.page(390, 900, reduce=True)
    try:
        tab.goto(page.as_uri())
        for code in i18n.languages():
            words = i18n.catalog(code)["answer.meter"]
            fits = tab.eval("(() => { const h = document.querySelector('.meter-h'), s = h.querySelector('.sub'),"
                            f" b = h.querySelector('b'); s.textContent = {words!r}; b.textContent = '100%';"
                            " return s.getClientRects().length === 1 && Math.abs(s.getBoundingClientRect().top"
                            " - b.getBoundingClientRect().top) < 8 && s.getBoundingClientRect().height < 30; })()")
            check(f"{code}: {words!r} and its figure stand on one line at 390 px", fits is True, fits)
    finally:
        tab.close()


# Every drawn ring of every chart, its Details open: the rings of one chart
# that a 10 px ring and a 1 px gap would not keep apart, centre to centre.
_TOUCHING = """(() => { document.querySelectorAll('details').forEach(d => d.open = true);
  const out = [];
  for (const p of document.querySelectorAll('.cr-p')) {
    const at = [...p.querySelectorAll('.dot')].map(d => d.getBoundingClientRect()).filter(r => r.width > 0).map(r => [r.x + r.width / 2, r.y + r.height / 2]);
    for (let i = 0; i < at.length; i++) for (let j = i + 1; j < at.length; j++)
      if (Math.hypot(at[i][0] - at[j][0], at[i][1] - at[j][1]) < 10.5) out.push([p.offsetWidth, at[i], at[j]]);
  }
  return out; })()"""


@pytest.mark.parametrize("width", [1280, 390])
def test_no_two_rings_of_a_chart_run_together(chrome, states, tmp_path, width):
    page = tmp_path / "answer.html"
    page.write_text(served(states), encoding="utf-8")
    tab = chrome.page(width, 900, reduce=True)
    try:
        tab.goto(page.as_uri())
        touching = tab.eval(_TOUCHING)
        check(f"at {width} px each launch near another steps up or down from it, so no two rings read as one shape",
              touching == [], touching)
    finally:
        tab.close()


@pytest.mark.parametrize("width", [1280, 390])
def test_a_part_of_the_share_bar_is_as_wide_as_its_share(chrome, tmp_path, width):
    bar = kit.split([{"value": 97.0, "figure": "1.0 s", "name_html": "a"}, {"value": 3.0, "figure": "30 ms", "name_html": "b"}])
    page = tmp_path / "split.html"
    page.write_text(kit.document("split", f'<main><div class="tile">{bar}</div></main>', css=answer_page.CSS, js=()),
                    encoding="utf-8")
    tab = chrome.page(width, 600, reduce=True)
    try:
        tab.goto(page.as_uri())
        got = tab.eval("(() => { const s = document.querySelector('.split'), w = s.getBoundingClientRect().width;"
                       " return [...s.children].map(i => [i.getBoundingClientRect().width, parseFloat(i.style.width) / 100 * w]); })()")
        check(f"at {width} px each part is within 2 px of its share of the bar, and at least 2 px",
              len(got) == 2 and all(abs(drawn - share) <= 2 for drawn, share in got) and got[1][0] >= 2, got)
    finally:
        tab.close()


def test_every_gap_of_the_answer_is_a_step_of_the_scale():
    css = kit.asset("answer.css")
    off = []
    for prop, value in re.findall(r"((?:gap|margin|padding)[a-z-]*)\s*:\s*([^;}]+)", css):
        for px in re.findall(r"(-?\d+(?:\.\d+)?)px", value):
            if abs(float(px)) not in SCALE:
                off.append(f"{prop}: {value.strip()}")
    check("every gap, margin and padding is a step of the scale or a token", not off, off)
