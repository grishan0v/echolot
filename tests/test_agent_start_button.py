#!/usr/bin/env python3
"""The Dig deeper tile's button that flags where to start, in a headless
Chrome where one is found (`tests/browser.py`): it is drawn as a button,
filled apart from the tile it stands on, in light and dark, at a laptop's
width and a phone's (#1680). Drawn quiet, with no fill and no border, it
read as one more line of the tile's text."""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from echolot import plain  # noqa: E402
from echolot.pages import report_page  # noqa: E402
from tests import browser  # noqa: E402
from tests.support import check  # noqa: E402
from tests.test_report_page import entry, make, row  # noqa: E402

CHROME = browser.find()
pytestmark = pytest.mark.skipif(CHROME is None, reason="no Chrome here to run the page")

# The button's fill and ring, and the fill of the tile under it.
LOOK = """(() => { const b = document.getElementById('agent-start'), s = getComputedStyle(b),
  t = getComputedStyle(document.getElementById('agent'));
  return [b.textContent, s.backgroundColor, s.borderStyle, s.boxShadow, t.backgroundColor]; })()"""
CLEAR = ("transparent", "rgba(0, 0, 0, 0)")


@pytest.fixture(scope="module")
def chrome():
    one = browser.Chrome(CHROME)
    try:
        yield one
    finally:
        one.close()


@pytest.fixture(scope="module")
def two_worth_a_look(tmp_path_factory) -> str:
    """A report with checks worth a look and none that need attention: the
    button flags the two largest."""
    rep = plain.annotate(make([entry("binder_txn", [row("Sync", 41.0)]), entry("gc_pressure", [row("gc", 90.0)]),
                               entry("io_wait", [row("main", 60.0)])], startup=False))
    path = tmp_path_factory.mktemp("start") / "report.html"
    path.write_text(report_page.render(rep), encoding="utf-8")
    return path.as_uri()


@pytest.mark.parametrize("dark", [False, True], ids=["light", "dark"])
@pytest.mark.parametrize("width, height", [(1280, 800), (390, 844)])
def test_flag_the_two_largest_is_drawn_as_a_button(chrome, two_worth_a_look, width, height, dark):
    tab = chrome.page(width, height, reduce=True, dark=dark)
    try:
        tab.goto(two_worth_a_look)
        text, fill, border, ring, tile = tab.eval(LOOK)
        check("it is the button that flags the two largest", text == "Flag the two largest", text)
        check("it is filled, or ringed, as a button is (#1680)",
              fill not in CLEAR or border not in ("none", "hidden") or ring != "none", (fill, border, ring))
        check("and its fill stands apart from the tile under it", fill != tile, (fill, tile))
    finally:
        tab.close()
