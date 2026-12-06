#!/usr/bin/env python3
"""The report on the dashboard's cards (#1465), in the light theme and the
dark one, in a headless Chrome where one is found (`tests/browser.py`):

  - the page is drawn whole in each theme, a picture of it taken; with
    `ECHOLOT_SHOTS` set to a folder, the pictures are written there, for a
    person to look at;
  - every card is the card's glass, and what explains it waits closed under
    its Details, there to be opened; a wide card of the checks that are fine
    fills its row, its rows' names short as they are;
  - a count of none is the second ink, at full strength: off is never
    opacity;
  - the squares of the checks are one Tab stop, and the arrow keys move along
    them;
  - every gap, margin and padding of `report.css` is a step of the scale.
"""

from __future__ import annotations

import os
import re
import struct
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from echolot import plain  # noqa: E402
from echolot.pages import kit, report_page, tokens  # noqa: E402
from tests import browser  # noqa: E402
from tests.support import check  # noqa: E402
from tests.test_report_page import entry, known, make  # noqa: E402

CHROME = browser.find()
THEMES = [False, True]
SCALE = {0, 4, 8, 12, 16, 24, 32}


def a_report() -> dict:
    """A launch over its limit with the main thread's states drawn: one check
    that needs attention, two worth a look, two fine and one that could not
    look, a level each of the overview's legend but the marker's."""
    rep = known()
    rep["window"]["main_thread"] = {"on_cpu": 900.0, "sleeping": 600.0, "waiting_for_cpu": 120.0, "in_kernel": 100.0,
                                    "window_ms": 1920.0}
    return rep


def same(drawn: str, colour: tuple[float, float, float, float]) -> bool:
    """Whether a colour as `getComputedStyle` writes it is the token's: the
    browser keeps an alpha in 8 bits, so .045 comes back as .043."""
    parts = [float(v) for v in re.findall(r"[\d.]+", drawn)]
    r, g, b, a = colour
    return parts[:3] == [r, g, b] and abs((parts[3] if len(parts) > 3 else 1.0) - a) < 0.005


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
def test_the_report_is_drawn_on_cards_in_each_theme(chrome, tmp_path, dark):
    theme = "dark" if dark else "light"
    page = tmp_path / "report.html"
    page.write_text(report_page.render(a_report()), encoding="utf-8")
    tab = chrome.page(1280, 900, reduce=True, dark=dark)
    try:
        tab.goto(page.as_uri())
        colours = tokens.colours(theme)
        cards = tab.eval("[...document.querySelectorAll('main .tile')].map(t => getComputedStyle(t).backgroundColor)")
        check(f"{theme}: every card is the card's glass", cards and all(same(c, colours["--card"]) for c in cards),
              set(cards))
        folds = tab.eval("[...document.querySelectorAll('main details.foot')].map(d => [d.open, d.closest('.tile').id"
                         " || d.closest('.tile').className])")
        check(f"{theme}: the launch, the overview and the agent fold what explains them, closed",
              len(folds) == 3 and not any(opened for opened, _ in folds), folds)
        wide = tab.eval("[...document.querySelectorAll('.grid > .wide')].map(t => Math.round(t.getBoundingClientRect().width))"
                        " .concat(Math.round(document.querySelector('.grid').getBoundingClientRect().width))")
        check(f"{theme}: a group of names alone still fills the grid's row", len(set(wide)) == 1, wide)
        shot = tab.screenshot()
        width, height = struct.unpack(">II", shot[16:24])
        check(f"{theme}: a picture of the whole page", shot[:8] == b"\x89PNG\r\n\x1a\n" and width == 1280 and height > 900,
              (shot[:8], width, height))
        where = os.environ.get("ECHOLOT_SHOTS")
        if where:
            Path(where).mkdir(parents=True, exist_ok=True)
            (Path(where) / f"report-1280-{theme}.png").write_bytes(shot)
    finally:
        tab.close()


@pytest.mark.parametrize("dark", THEMES, ids=["light", "dark"])
def test_a_level_no_check_has_is_off_and_never_faded(chrome, tmp_path, dark):
    theme = "dark" if dark else "light"
    page = tmp_path / "fine.html"
    page.write_text(report_page.render(plain.annotate(make([entry("gc_pressure", [])], budget=4000.0))), encoding="utf-8")
    tab = chrome.page(1280, 900, reduce=True, dark=dark)
    try:
        tab.goto(page.as_uri())
        zero = tab.eval("[...document.querySelectorAll('.legend .zero')].map(z => { const s = getComputedStyle(z);"
                        " return [s.opacity, s.color, s.backgroundColor]; })")
        ink2 = tokens.colours(theme)["--ink2"]
        check(f"{theme}: the second ink, at full strength, on no surface of its own", len(zero) == 3
              and all(o == "1" and same(c, ink2) and bg == "rgba(0, 0, 0, 0)" for o, c, bg in zero), zero)
    finally:
        tab.close()


def test_a_fold_opens_to_what_it_holds(chrome, tmp_path):
    page = tmp_path / "report.html"
    page.write_text(report_page.render(a_report()), encoding="utf-8")
    tab = chrome.page(1280, 900, reduce=True)
    try:
        tab.goto(page.as_uri())
        shut = tab.eval("document.querySelector('.launch details.foot .tg-b').checkVisibility()")
        tab.eval("document.querySelector('.launch details.foot > summary').click()")
        said = tab.eval("document.querySelector('.launch details.foot .tg-b').innerText")
        check("closed, it is not shown; opened, it says how the window was measured and what the main thread is",
              shut is False and "Measured on 3 launches" in said and "The main thread draws the screen" in said, (shut, said))
    finally:
        tab.close()


def test_the_squares_are_one_tab_stop_moved_with_the_arrows(chrome, tmp_path):
    page = tmp_path / "report.html"
    page.write_text(report_page.render(a_report()), encoding="utf-8")
    tab = chrome.page(1280, 900, reduce=True)
    try:
        tab.goto(page.as_uri())
        stops = tab.eval("[...document.querySelectorAll('.dots a')].map(a => a.tabIndex)")
        check("one square takes Tab, the first", stops[0] == 0 and set(stops[1:]) == {-1}, stops)

        def key(name: str, code: int) -> None:
            for kind in ("keyDown", "keyUp"):
                tab.send("Input.dispatchKeyEvent", {"type": kind, "key": name, "code": name,
                                                    "windowsVirtualKeyCode": code})
        at = "[...document.querySelectorAll('.dots a')].indexOf(document.activeElement)"
        tab.eval("document.querySelector('.dots a').focus()")
        key("ArrowRight", 39)
        check("right goes to the next square, and Tab comes back to it", tab.eval(at) == 1
              and tab.eval("document.activeElement.tabIndex") == 0, tab.eval(at))
        key("End", 35)
        last = len(stops) - 1
        check("End goes to the last", tab.eval(at) == last, tab.eval(at))
        key("ArrowLeft", 37)
        key("Home", 36)
        check("Home to the first", tab.eval(at) == 0, tab.eval(at))
        row = tab.eval("(() => { const a = [...document.querySelectorAll('.dots a')];"
                       " return a.filter(x => x.offsetTop === a[0].offsetTop).length; })()")
        key("ArrowDown", 40)
        check("down goes a row", tab.eval(at) == min(row, last), (tab.eval(at), row))
        key("ArrowUp", 38)
        check("and up comes back", tab.eval(at) == 0, tab.eval(at))
        key("a", 65)
        check("another key moves nothing", tab.eval(at) == 0, tab.eval(at))
    finally:
        tab.close()


def test_every_gap_of_the_report_is_a_step_of_the_scale():
    """A length that is no step is the bar mark's half width, which centres
    it on its point, or a tile's icon, which a line under a heading clears."""
    css = kit.asset("report.css")
    off = []
    for prop, value in re.findall(r"((?:gap|margin|padding)[a-z-]*)\s*:\s*([^;}]+)", css):
        for px in re.findall(r"(-?\d+(?:\.\d+)?)px", value):
            if abs(float(px)) not in SCALE and value.strip() not in ("-1px", "calc(38px + var(--s3))"):
                off.append(f"{prop}: {value.strip()}")
    check("every gap, margin and padding is a step of the scale or a token", not off, off)


# What a page's cards measure at 1440: the space between the cards of `main`
# (and of the comparison's stack), every card the checks' grid holds, and the
# two columns of the checks' section with where each ends.
CLOSES_UP = r"""
(() => {
  const r = e => e.getBoundingClientRect();
  const gaps = [];
  for (const box of document.querySelectorAll('main, main > .cmp, .folds')) {
    const kids = [...box.children].filter(k => k.checkVisibility() && r(k).height > 0);
    // the page's head stands 32 above the grid, and is no card
    for (let i = 1; i < kids.length; i++) if (![kids[i], kids[i - 1]].some(k => k.matches('.pg-head')))
      gaps.push(Math.round(r(kids[i]).top - r(kids[i - 1]).bottom));
  }
  // the report's grid beside its column, or the comparison's one grid, the counts in it
  const grid = document.querySelector('.grid, .flow'), gr = r(grid);
  const sideNode = document.querySelector('.c-side, .flow > .ov'), side = r(sideNode);
  const boxes = [...grid.children].map(r);
  // a row is full where the cards that cross its top line, the counts' among them, fill the width
  const full = [...new Set(boxes.map(b => Math.round(b.top)))].map(t => {
    const crossing = new Map(boxes.filter(b => b.top <= t + 1 && b.bottom >= t + 1).map(b => [Math.round(b.left), b.width]));
    return [t, [...crossing.values()].reduce((w, x) => w + x, 0) + 24 * (crossing.size - 1)];
  });
  const beside = boxes.filter(b => b.top < side.bottom && b.left > side.right);
  // how far below its last line a card reaches: what it grew past its content
  const grown = [...document.querySelectorAll('.flow > .tile')].map(t =>
    Math.round(r(t).bottom - r(t.lastElementChild).bottom - 16));
  const rows = [...document.querySelectorAll('.grid > .grp, .flow > .grp')].map(g => {
    const list = r(g.querySelector('.grp-list')), row = r(g.querySelector('.grp-r'));
    return [Math.round(list.width), Math.round(row.width)];
  });
  return {gaps, full, width: Math.round(gr.width), grown, rows,
          ends: [Math.round(side.bottom), Math.round(Math.max(...beside.map(b => b.bottom)))]};
})()
"""


def closes_up(tab: "browser.Tab", where: str) -> None:
    """Every card 24 from the next, no half of a row of the grid empty, the
    column of the counts ending with the cards beside it, no card of the
    comparison's grid stretched past what it holds, and a group's row as
    wide as its list."""
    got = tab.eval(CLOSES_UP)
    check(f"{where}: 24 between the blocks of the page", got["gaps"] and set(got["gaps"]) <= {24}, got["gaps"])
    check(f"{where}: every row of the grid is full", all(w >= got["width"] - 2 for _, w in got["full"]),
          (got["full"], got["width"]))
    check(f"{where}: the counts' column ends with the cards beside it", abs(got["ends"][0] - got["ends"][1]) <= 64,
          got["ends"])
    check(f"{where}: no card grows more than 64 past what it holds", all(g <= 64 for g in got["grown"]), got["grown"])
    check(f"{where}: a group's rows fill its width", all(row >= list_w - 2 for list_w, row in got["rows"]
                                                         if list_w < 2 * row), got["rows"])


def test_the_report_closes_up_with_no_gap_or_hole(chrome, tmp_path):
    """Its caveat 24 above the first row and its technical report 24 under
    the checks; an odd card of the checks spans its row; a group of one row
    takes a column beside it; the overview and the agent end with the grid."""
    rep = a_report()
    rep["environment"] = {"emulator": True}
    page = tmp_path / "report.html"
    page.write_text(report_page.render(rep), encoding="utf-8")
    tab = chrome.page(1440, 900, reduce=True)
    try:
        tab.goto(page.as_uri())
        closes_up(tab, "report")
        check("the not-checked group of one row sits beside the last check", tab.eval(
            "document.querySelector('.grid > .grp:not(.wide)')?.previousElementSibling.classList.contains('chk')"))
    finally:
        tab.close()
