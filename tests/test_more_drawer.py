#!/usr/bin/env python3
"""The start page's More and the drawer it opens (#1456), served by the real
server, in a headless Chrome where one is found (`tests/browser.py`):

  - with script off, a press of More opens the drawer by its address, and
    Close takes the reader back to More with the drawer shut;
  - with script on, the drawer is a modal: the page under it is inert,
    Escape and a press beside the panel close it, and focus comes back to
    the More that opened it; an address that names the drawer opens it the
    same way;
  - at a laptop's width and a phone's, in the light theme and the dark one,
    the drawer stands inside the screen, its title whole, and the page does
    not scroll sideways. With `ECHOLOT_SHOTS` set to a folder, a picture of
    the screen with the drawer shut and open is written there, for a person
    to look at.

The page is the one of a computer that did not pass its self-check, whose
card's drawer says what the self-check does and why it matters.
"""

from __future__ import annotations

import base64
import os
import sys
import time
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from echolot import ui  # noqa: E402
from tests import browser  # noqa: E402
from tests.support import check  # noqa: E402
from tests.test_ui import Adb, Project, running  # noqa: E402

CHROME = browser.find()
pytestmark = pytest.mark.skipif(CHROME is None, reason="no Chrome here to run the page")

MORE, DRAWER = "more-doctor-at", "more-doctor"
SHOWN = f"getComputedStyle(document.getElementById('{DRAWER}')).display !== 'none'"
FOCUSED = "document.activeElement && document.activeElement.id"


@pytest.fixture(autouse=True)
def quiet(monkeypatch):
    monkeypatch.setenv("ECHOLOT_NO_RECORD", "1")


@pytest.fixture
def project(tmp_path, monkeypatch) -> Project:
    monkeypatch.chdir(tmp_path)
    Adb(monkeypatch)
    project = Project(tmp_path)
    project.app().config().agents().doctor(failed=("the launch window",))
    return project


@pytest.fixture(scope="module")
def chrome():
    one = browser.Chrome(CHROME)
    try:
        yield one
    finally:
        one.close()


def url(server) -> str:
    return f"http://{ui.HOST}:{server.site.port}/{server.site.token}/"


def until(tab: browser.Tab, expression: str) -> object:
    """The expression's value once it is true, or the last one after five seconds."""
    end = time.monotonic() + 5
    while True:
        got = tab.eval(expression)
        if got or time.monotonic() > end:
            return got
        time.sleep(0.05)


def press(tab: browser.Tab, selector: str, at: tuple[float, float] | None = None) -> None:
    """A press of the mouse in the middle of what the selector names, brought
    into view first, or at a point of the screen."""
    if at is None:
        at = tab.eval(f"(() => {{ const el = document.querySelector({selector!r}); el.scrollIntoView({{block: 'center'}});"
                      " const r = el.getBoundingClientRect(); return [r.left + r.width / 2, r.top + r.height / 2]; })()")
    for kind in ("mousePressed", "mouseReleased"):
        tab.send("Input.dispatchMouseEvent", {"type": kind, "x": at[0], "y": at[1], "button": "left", "clickCount": 1})


def key(tab: browser.Tab, name: str, code: int) -> None:
    for kind in ("keyDown", "keyUp"):
        tab.send("Input.dispatchKeyEvent", {"type": kind, "key": name, "code": name, "windowsVirtualKeyCode": code})


def test_without_script_more_opens_the_drawer_by_its_address(chrome, project):
    with running(project) as server:
        tab = chrome.page(1280, 800, script=False)
        try:
            tab.goto(url(server))
            check("script is off", tab.eval("document.documentElement.className") == "no-js")
            check("the drawer is shut", tab.eval(SHOWN) is False)
            press(tab, f"#{MORE}")
            check("More leads to the drawer's address", until(tab, f"location.hash === '#{DRAWER}'"),
                  tab.eval("location.hash"))
            check("and the drawer is there, with what it explains", tab.eval(SHOWN) is True
                  and "no report made on this computer can be trusted" in tab.eval(f"document.getElementById('{DRAWER}').innerText"))
            press(tab, f"#{DRAWER} .dr-x")
            check("Close leads back to More", until(tab, f"location.hash === '#{MORE}'"), tab.eval("location.hash"))
            check("and the drawer is shut again", tab.eval(SHOWN) is False)
        finally:
            tab.close()


def test_with_script_the_drawer_is_a_modal_and_focus_comes_back(chrome, project):
    with running(project) as server:
        tab = chrome.page(1280, 800, reduce=True)
        try:
            tab.goto(url(server))
            press(tab, f"#{MORE}")
            check("More opens the drawer", until(tab, SHOWN) is True)
            check("as a modal, at its own address no more than the page's",
                  tab.eval(f"[document.getElementById('{DRAWER}').getAttribute('aria-modal'), location.hash]")
                  == ["true", ""])
            check("the page under it is inert", tab.eval("document.querySelector('.page').hasAttribute('inert')"))
            check("and the drawer is not", tab.eval(f"document.getElementById('{DRAWER}').closest('[inert]')") is None)
            check("focus is on Close", tab.eval("document.activeElement.classList.contains('dr-x')"))
            key(tab, "Escape", 27)
            check("Escape closes it", until(tab, f"!({SHOWN})") is True)
            check("the page is alive again", tab.eval("document.querySelector('[inert]')") is None)
            check("and focus is back on More", tab.eval(FOCUSED) == MORE, tab.eval(FOCUSED))

            press(tab, f"#{MORE}")
            until(tab, SHOWN)
            press(tab, "", at=(40, 400))
            check("a press beside the panel closes it", until(tab, f"!({SHOWN})") is True)
            check("focus back on More again", tab.eval(FOCUSED) == MORE, tab.eval(FOCUSED))
        finally:
            tab.close()
        tab = chrome.page(1280, 800, reduce=True)
        try:
            tab.goto(url(server) + f"#{DRAWER}")
            check("an address that names the drawer opens it as a modal", until(tab, SHOWN) is True
                  and tab.eval("document.querySelector('.page').inert") is True)
            press(tab, f"#{DRAWER} .dr-x")
            check("Close shuts it, the address of the page alone left",
                  until(tab, f"!({SHOWN})") is True and tab.eval("location.hash") == "", tab.eval("location.hash"))
            check("focus on its More", tab.eval(FOCUSED) == MORE, tab.eval(FOCUSED))
        finally:
            tab.close()


def shot(tab: browser.Tab, name: str) -> None:
    """The screen as it is, written to `ECHOLOT_SHOTS` where that is set."""
    folder = os.environ.get("ECHOLOT_SHOTS")
    if folder:
        png = base64.b64decode(tab.send("Page.captureScreenshot", {"format": "png"})["data"])
        Path(folder, name).write_bytes(png)


@pytest.mark.parametrize("dark", [False, True], ids=["light", "dark"])
@pytest.mark.parametrize("width, height", [(1440, 900), (390, 844)], ids=["1440", "390"])
def test_the_drawer_stands_inside_the_screen(chrome, project, width, height, dark):
    theme = "dark" if dark else "light"
    with running(project) as server:
        tab = chrome.page(width, height, reduce=True, dark=dark)
        try:
            tab.goto(url(server))
            tab.eval(f"document.getElementById('{MORE}').scrollIntoView({{block: 'center'}})")
            shot(tab, f"start-{width}-{theme}-closed.png")
            press(tab, f"#{MORE}")
            until(tab, SHOWN)
            panel = tab.eval(f"(() => {{ const r = document.querySelector('#{DRAWER} .dr-p').getBoundingClientRect();"
                             " return [r.left, r.top, r.right, r.bottom]; })()")
            check(f"{width} {theme}: the panel is inside the screen",
                  panel[0] >= 0 and panel[1] >= 0 and panel[2] <= width and panel[3] <= height, panel)
            title = tab.eval(f"(() => {{ const t = document.querySelector('#{DRAWER} .dr-t');"
                             " return t.scrollWidth <= t.clientWidth; })()")
            check(f"{width} {theme}: its title is whole", title is True)
            check(f"{width} {theme}: the page does not scroll sideways",
                  tab.eval("document.documentElement.scrollWidth") == width)
            shot(tab, f"start-{width}-{theme}-open.png")
        finally:
            tab.close()
