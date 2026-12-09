#!/usr/bin/env python3
"""The number of launches of the start page's button, in a headless Chrome
where one is found (`tests/browser.py`), served by the real server (#1331):

  - it stands in the card that checks the app, under the head that holds the
    button, at a phone's width and a laptop's, and the page does not scroll
    sideways;
  - with script, the line beside the button and the command a press runs
    follow the number typed, and a number that is none is said in that line
    and marked on the field;
  - the browser holds back a press with a number that is none, with script
    or without, so it never reaches the server;
  - with several scenarios, choosing another puts its own number in the
    field, unless one was typed.
"""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from echolot import ui  # noqa: E402
from tests import browser  # noqa: E402
from tests.support import check  # noqa: E402
from tests.test_ui import SEVERAL, Adb, Project, running  # noqa: E402
from tests.test_ui_check import a_run  # noqa: E402

CHROME = browser.find()
pytestmark = pytest.mark.skipif(CHROME is None, reason="no Chrome here to run the page")


@pytest.fixture(autouse=True)
def quiet(monkeypatch):
    monkeypatch.setenv("ECHOLOT_NO_RECORD", "1")


@pytest.fixture
def adb(monkeypatch):
    return Adb(monkeypatch)


@pytest.fixture
def project(tmp_path, monkeypatch, adb) -> Project:
    monkeypatch.chdir(tmp_path)
    return Project(tmp_path)


@pytest.fixture(scope="module")
def chrome():
    one = browser.Chrome(CHROME)
    try:
        yield one
    finally:
        one.close()


def url(server) -> str:
    return f"http://{ui.HOST}:{server.site.port}/{server.site.token}/"


# Types into the field as a person does: the value, then the input event.
TYPE = ("(() => { const f = document.getElementById('launches'); f.value = %r; "
        "f.dispatchEvent(new Event('input', {bubbles: true})); })()")
HINT = "document.getElementById('check-hint').textContent"
RUNS = "document.querySelector('pre[data-n]').textContent"


@pytest.mark.parametrize("width, height", [(375, 812), (1280, 800)])
def test_the_field_stands_under_the_button(chrome, project, width, height):
    with running(project.ready()) as server:
        tab = chrome.page(width, height, reduce=True)
        try:
            tab.goto(url(server))
            check("the page is as wide as the screen and no wider",
                  tab.eval("document.documentElement.scrollWidth") == width,
                  tab.eval("document.documentElement.scrollWidth"))
            field, go = tab.eval("[document.getElementById('launches-f'), document.getElementById('check-go')]"
                                 ".map(el => { const r = el.getBoundingClientRect(); "
                                 "return [r.left, r.top, r.right, r.bottom, r.width]; })")
            check("the field is shown", field[4] > 0, field)
            check("the button is the head's, above the card with the field", go[3] <= field[1], (field, go))
        finally:
            tab.close()


def test_with_script_the_line_beside_the_button_follows_the_number(chrome, project):
    with running(project.ready()) as server:
        tab = chrome.page(1280, 800, reduce=True)
        try:
            tab.goto(url(server))
            check("it starts at the config's number", tab.eval(HINT).startswith("5 launches,"), tab.eval(HINT))
            tab.eval(TYPE % "12")
            check("twelve, and how long twelve take", tab.eval(HINT).startswith("12 launches, about "), tab.eval(HINT))
            check("what a press runs says twelve", tab.eval(RUNS).endswith("-n 12"), tab.eval(RUNS))
            for wrong in ("0", "21", ""):
                tab.eval(TYPE % wrong)
                check(f"{wrong!r} is said to be no number of launches in the line",
                      tab.eval(HINT) == "The number of launches has to be a whole number from 1 to 20.", tab.eval(HINT))
                check("and marked on the field", tab.eval("document.getElementById('launches')"
                                                         ".getAttribute('aria-invalid')") == "true")
                check("so the browser holds the press back",
                      tab.eval("document.getElementById('check-form').checkValidity()") is False)
            tab.eval(TYPE % "1")
            check("one is a number again", tab.eval(HINT).startswith("1 launch, about ")
                  and tab.eval("document.getElementById('launches').hasAttribute('aria-invalid')") is False,
                  tab.eval(HINT))
        finally:
            tab.close()


def test_without_script_the_browser_still_holds_back_a_number_that_is_none(chrome, project):
    with running(project.ready()) as server:
        tab = chrome.page(375, 812, script=False)
        try:
            tab.goto(url(server))
            check("script is off", tab.eval("document.documentElement.className") == "no-js")
            check("the field is shown, with the number", tab.eval(
                "[document.getElementById('launches').value, document.getElementById('launches-f').offsetWidth > 0]")
                  == ["5", True])
            tab.eval("document.getElementById('launches').value = '0'")
            check("0 is held back", tab.eval("document.getElementById('check-form').checkValidity()") is False)
            tab.eval("document.getElementById('launches').value = '7'")
            check("7 is sent", tab.eval("document.getElementById('check-form').checkValidity()") is True)
        finally:
            tab.close()


def test_another_scenario_brings_its_own_number_unless_one_was_typed(chrome, project):
    project.app().config(SEVERAL + "\nrunner:\n  iterations: 4\n").agents().doctor()
    # The page's last check recorded twelve launches of coldStart.
    a_run(project, "analyze", launches=12, end="done", done=12)
    with running(project) as server:
        tab = chrome.page(1280, 800, reduce=True)
        try:
            tab.goto(url(server))
            value = "document.getElementById('launches').value"
            radios = "document.querySelectorAll('input[name=\"what\"]')"
            check("coldStart is chosen, at the number its last check recorded",
                  tab.eval(f"{radios}[0].checked") is True and tab.eval(value) == "12", tab.eval(value))
            tab.eval(f"{radios}[1].click()")
            check("feedScroll brings the config's", tab.eval(value) == "4" and tab.eval(HINT).startswith("4 launches,"),
                  (tab.eval(value), tab.eval(HINT)))
            tab.eval(f"{radios}[0].click()")
            check("and coldStart its own again", tab.eval(value) == "12")
            tab.eval(TYPE % "9")
            tab.eval(f"{radios}[1].click()")
            check("a number typed stays, whichever is chosen", tab.eval(value) == "9"
                  and tab.eval(HINT).startswith("9 launches,"), (tab.eval(value), tab.eval(HINT)))
        finally:
            tab.close()


def test_a_number_typed_under_the_app_rows_step_keeps_the_line_quiet(chrome, project):
    """#1706: the note above the field names the App row's step, so the line
    beside it says nothing of why a press cannot run, and typing a number
    does not bring it back; the button stays off."""
    with running(project.app(profileable=False).config().agents().doctor()) as server:
        tab = chrome.page(1280, 800, reduce=True)
        try:
            tab.goto(url(server))
            check("the line is quiet as drawn", tab.eval(HINT) == "", tab.eval(HINT))
            tab.eval(TYPE % "7")
            check("and stays quiet after a number is typed", tab.eval(HINT) == "", tab.eval(HINT))
            check("the button stays off", tab.eval("document.getElementById('check-go').disabled") is True)
        finally:
            tab.close()
