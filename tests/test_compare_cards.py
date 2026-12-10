#!/usr/bin/env python3
"""The comparison on the dashboard's cards (#1466), in the light theme and the
dark one, in a headless Chrome where one is found (`tests/browser.py`):

  - the page is drawn whole in each theme, a picture of it taken; with
    `ECHOLOT_SHOTS` set to a folder, the pictures are written there, for a
    person to look at;
  - every card is the card's glass, and what explains it waits closed under
    its Details, there to be opened; a check's card is its figures, its
    sentence under Details; a wide card of the checks fine both times fills
    its row;
  - a count of none is the second ink, at full strength: off is never
    opacity;
  - the counts of the movements are one Tab stop, and the arrow keys move
    along them;
  - every gap, margin and padding of `compare.css` is a step of the scale.
"""

from __future__ import annotations

import json
import os
import re
import struct
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from echolot.pages import compare_page, i18n, kit, tokens  # noqa: E402
from tests import browser  # noqa: E402
from tests.support import check  # noqa: E402
from tests.test_compare_page import comparison, every_movement  # noqa: E402
from tests.test_report_cards import SCALE, closes_up, same  # noqa: E402
from tests.test_report_page import entry, row  # noqa: E402
from tests.test_moves import report  # noqa: E402

CHROME = browser.find()
THEMES = [False, True]
# What a served page offers once it is read: its Check again is the start page's, drawn here by hand.
AHEAD = {"report": "/t/report", "check": '<form class="rowf go"><button type="button" class="btn line">Check again</button></form>',
         "dig": {"action": "/t/dig", "fields": "", "titles": ["Heavy work on the main thread"]}}


def a_page() -> str:
    """Checks that moved every way, read again since, served: the three folds of the cards."""
    return compare_page.render(comparison(*every_movement()), again={"at": "2026-03-02T10:00:00+00:00", "hunt": 3},
                               ahead=AHEAD)


@pytest.fixture(scope="module")
def chrome():
    if CHROME is None:
        pytest.skip("no Chrome here to run the page")
    one = browser.Chrome(CHROME)
    try:
        yield one
    finally:
        one.close()


@pytest.mark.parametrize("dark", THEMES, ids=["light", "dark"])
def test_the_comparison_is_drawn_on_cards_in_each_theme(chrome, tmp_path, dark):
    theme = "dark" if dark else "light"
    page = tmp_path / "comparison.html"
    page.write_text(a_page(), encoding="utf-8")
    tab = chrome.page(1280, 900, reduce=True, dark=dark)
    try:
        tab.goto(page.as_uri())
        colours = tokens.colours(theme)
        cards = tab.eval("[...document.querySelectorAll('main .tile')].map(t => getComputedStyle(t).backgroundColor)")
        check(f"{theme}: every card is the card's glass", cards and all(same(c, colours["--card"]) for c in cards),
              set(cards))
        folds = tab.eval("[...document.querySelectorAll('main details.foot')].map(d => [d.open, d.closest('.tile').id"
                         " || d.closest('.tile').className])")
        check(f"{theme}: the verdict, the overview and what next fold what explains them, closed",
              len(folds) == 3 and not any(opened for opened, _ in folds), folds)
        said = tab.eval("[...document.querySelectorAll('.chk .c-said')].map(p => p.checkVisibility())")
        check(f"{theme}: a check's card is its figures, its sentence waits under Details", said and not any(said), said)
        rows = tab.eval("[...document.querySelectorAll('.flow > .grp')].map(g => [g.querySelector('.grp-list'),"
                        " g.querySelector('.grp-r')].map(n => Math.round(n.getBoundingClientRect().width)))")
        check(f"{theme}: a group's one row is as wide as its card", rows and all(a == b for a, b in rows), rows)
        shot = tab.screenshot()
        width, height = struct.unpack(">II", shot[16:24])
        check(f"{theme}: a picture of the whole page", shot[:8] == b"\x89PNG\r\n\x1a\n" and width == 1280 and height > 900,
              (shot[:8], width, height))
        where = os.environ.get("ECHOLOT_SHOTS")
        if where:
            Path(where).mkdir(parents=True, exist_ok=True)
            (Path(where) / f"compare-1280-{theme}.png").write_bytes(shot)
    finally:
        tab.close()


@pytest.mark.parametrize("dark", THEMES, ids=["light", "dark"])
def test_a_movement_no_check_made_is_off_and_never_faded(chrome, tmp_path, dark):
    theme = "dark" if dark else "light"
    page = tmp_path / "same.html"
    launches = (2000.0, 2010.0, 2020.0)
    before = report([entry("gc_pressure", []), entry("binder_txn", [row("main", 40.0)])], launches=launches)
    after = report([entry("gc_pressure", []), entry("binder_txn", [row("main", 41.0)])], launches=launches)
    page.write_text(compare_page.render(comparison(before, after)), encoding="utf-8")
    tab = chrome.page(1280, 900, reduce=True, dark=dark)
    try:
        tab.goto(page.as_uri())
        zero = tab.eval("[...document.querySelectorAll('.legend .zero')].map(z => { const s = getComputedStyle(z);"
                        " return [s.opacity, s.color, s.backgroundColor]; })")
        ink2 = tokens.colours(theme)["--ink2"]
        check(f"{theme}: the second ink, at full strength, on no surface of its own", zero
              and all(o == "1" and same(c, ink2) and bg == "rgba(0, 0, 0, 0)" for o, c, bg in zero), zero)
    finally:
        tab.close()


def test_a_fold_opens_to_what_it_holds(chrome, tmp_path):
    page = tmp_path / "comparison.html"
    page.write_text(a_page(), encoding="utf-8")
    tab = chrome.page(1280, 900, reduce=True)
    try:
        tab.goto(page.as_uri())
        body = ".cmp-h details.foot .tg-b"
        shut = tab.eval(f"document.querySelector('{body}').checkVisibility()")
        tab.eval("document.querySelector('.cmp-h details.foot > summary').click()")
        said = tab.eval(f"document.querySelector('{body}').innerText")
        check("closed, it is not shown; opened, it says what Dig deeper ticks, that the After was read again and what "
              "a colour means", shut is False and "What got worse: Heavy work on the main thread" in said
              and "Read again on" in said and "A colour on this page says which way something moved" in said,
              (shut, said))
        tab.eval("document.querySelector('#next details.foot > summary').click()")
        said = tab.eval("document.querySelector('#next details.foot .tg-b').innerText")
        check("what next says what each of its buttons does, and repeats no primary of the page",
              "What got worse" not in said and "The report." in said and "Changed the code? Check the app again." in said
              and not tab.eval("document.querySelector('#next .btn.primary')"), said)
    finally:
        tab.close()


def test_the_counts_are_one_tab_stop_moved_with_the_arrows(chrome, tmp_path):
    page = tmp_path / "comparison.html"
    page.write_text(a_page(), encoding="utf-8")
    tab = chrome.page(1280, 900, reduce=True)
    try:
        tab.goto(page.as_uri())
        counts = "[...document.querySelectorAll('.legend a')]"
        stops = tab.eval(f"{counts}.map(a => a.tabIndex)")
        check("one count takes Tab, the first", len(stops) > 2 and stops[0] == 0 and set(stops[1:]) == {-1}, stops)

        def key(name: str, code: int) -> None:
            for kind in ("keyDown", "keyUp"):
                tab.send("Input.dispatchKeyEvent", {"type": kind, "key": name, "code": name,
                                                    "windowsVirtualKeyCode": code})
        at = f"{counts}.indexOf(document.activeElement)"
        tab.eval("document.querySelector('.legend a').focus()")
        key("ArrowDown", 40)
        check("down goes to the next count, one under the other, and Tab comes back to it", tab.eval(at) == 1
              and tab.eval("document.activeElement.tabIndex") == 0, tab.eval(at))
        key("End", 35)
        check("End goes to the last", tab.eval(at) == len(stops) - 1, tab.eval(at))
        key("Home", 36)
        check("Home to the first", tab.eval(at) == 0, tab.eval(at))
    finally:
        tab.close()


def test_why_a_move_is_not_counted_stays_in_sight_in_one_line_on_a_phone(chrome, tmp_path):
    """The line under the figures of a card whose pill seems to say
    otherwise: outside the fold, and one line at 390 px with any message of
    any catalog in it, the longest of them included."""
    page = tmp_path / "comparison.html"
    page.write_text(a_page(), encoding="utf-8")
    said = sorted({str(v) for code in i18n.languages() for k, v in i18n.catalog(code).items()
                   if k.startswith("cmp.held.")}, key=len)
    tab = chrome.page(390, 900, reduce=True)
    try:
        tab.goto(page.as_uri())
        check("in sight, with the card's Details closed",
              tab.eval("document.querySelector('#check-mv-binder_txn .c-held').checkVisibility()") is True
              and tab.eval("document.querySelector('#check-mv-binder_txn > .c-held').innerText")
              == "Launches overlap, so not counted.")
        lines = tab.eval(f"""(() => {{ const p = document.querySelector('#check-mv-binder_txn .c-held');
            const one = parseFloat(getComputedStyle(p).lineHeight);
            return {json.dumps(said)}.map(s => {{ p.textContent = s.replace(/\\{{\\w+\\}}/g, '850 ms');
              return [s, Math.round(p.getBoundingClientRect().height / one)]; }}); }})()""")
        check("one line, whatever the language says", all(n == 1 for _, n in lines), [s for s, n in lines if n != 1])
    finally:
        tab.close()


def test_every_gap_of_the_comparison_is_a_step_of_the_scale():
    """The lengths that are no step place the two lanes of a bar, which are
    no gap, margin or padding."""
    css = kit.asset("compare.css")
    off = [f"{prop}: {value.strip()}"
           for prop, value in re.findall(r"((?:gap|margin|padding)[a-z-]*)\s*:\s*([^;}]+)", css)
           for px in re.findall(r"(-?\d+(?:\.\d+)?)px", value) if abs(float(px)) not in SCALE]
    check("every gap, margin and padding is a step of the scale or a token", not off, off)


def test_the_comparison_closes_up_with_no_gap_or_hole(chrome, tmp_path):
    """The verdict, the checks, what next and the folds 24 apart; the cards
    of the checks pair up, the first spanning its row where they are odd;
    the overview ends with the grid."""
    page = tmp_path / "comparison.html"
    page.write_text(a_page(), encoding="utf-8")
    tab = chrome.page(1440, 900, reduce=True)
    try:
        tab.goto(page.as_uri())
        closes_up(tab, "comparison")
    finally:
        tab.close()
