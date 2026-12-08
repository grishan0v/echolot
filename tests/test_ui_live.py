"""The start page changes state without a reload (#1463).

A run's files, written as its job writes them, move the page from ready to
a recording and on to its report; the page in Chrome follows them in place:
no navigation, the cards that stay the same elements, the new ones there,
and they come in only where motion is on.
"""
from __future__ import annotations

import time

import pytest

from echolot import ui
from echolot.pages import dash
from tests import browser
from tests.support import check
from tests.test_ui import Adb, Project, running  # noqa: F401
from tests.test_ui import project  # noqa: F401
from tests.test_ui_check import a_run


@pytest.fixture(autouse=True)
def quiet(monkeypatch):
    monkeypatch.setenv("ECHOLOT_NO_RECORD", "1")


@pytest.fixture
def adb(monkeypatch):
    return Adb(monkeypatch)


@pytest.fixture(scope="module")
def chrome():
    found = browser.find()
    if found is None:
        pytest.skip("no Chrome here to run the page")
    one = browser.Chrome(found)
    try:
        yield one
    finally:
        one.close()


# Each card's part as it comes in: what `start.js` animates, logged before the page's own scripts run.
CAME = """window.__came = [];
const animate = Element.prototype.animate;
Element.prototype.animate = function (frames, o) {
  if (this.classList && this.classList.contains('dash-card')) window.__came.push(this.getAttribute('data-holds'));
  return animate.call(this, frames, o);
};"""
# The page as the test leaves it: the state, the parts of its cards, and whether it is still the page first opened.
LOOK = """(() => ({state: document.querySelector('.dash').dataset.state,
  holds: [...document.querySelectorAll('.dash-card')].map(c => c.dataset.holds),
  here: window.__here === 1, loads: performance.getEntriesByType('navigation').length,
  had: Object.keys(window.__cards || {}),
  kept: Object.keys(window.__cards || {}).filter(k => document.querySelector(`.dash-card[data-holds="${k}"]`) === window.__cards[k]),
  head: document.querySelector('.dash-head') === window.__head,
  settings: document.getElementById('settings') === window.__settings,
  came: window.__came}))()"""
TAG = """window.__here = 1; window.__cards = {}; window.__came = [];
window.__head = document.querySelector('.dash-head'); window.__settings = document.getElementById('settings');
document.querySelectorAll('.dash-card').forEach(c => { window.__cards[c.dataset.holds] = c; });"""


# The page in place against the page the server draws now: each element of the main area and the drawers, by its
# tag, id and part, and the words of it. An age such as "4s ago" counts a second on between the two, so its number
# is not compared.
SAME = """(async () => {
  const doc = new DOMParser().parseFromString(await (await fetch(location.pathname)).text(), 'text/html');
  const walk = root => [...root.querySelectorAll('main .dash *, body > .drawer *')].map(el =>
    el.tagName + '#' + el.id + '@' + (el.dataset.holds || '') + ':' + (el.children.length ? '' : el.textContent.trim().replace(/\\b\\d+(s|m|h|d) ago\\b/g, 'N$1 ago')));
  const a = walk(document), b = walk(doc);
  return a.join('|') === b.join('|'); })()"""


def _stayed(look: dict) -> bool:
    """Every card the page had that it still has is the same element, and so are the head and All settings."""
    return set(look["kept"]) == set(look["had"]) & set(look["holds"]) and look["head"] and look["settings"]


def _until(tab: browser.Tab, state: str, seconds: float = 15.0) -> dict:
    """The page once its state is `state`, and its animations have played."""
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        if tab.eval("document.querySelector('.dash').dataset.state") == state:
            time.sleep(.6)
            return tab.eval(LOOK)
        time.sleep(.2)
    return tab.eval(LOOK)


@pytest.mark.parametrize("reduce", [False, True], ids=["motion", "reduced"])
def test_the_start_page_goes_from_ready_to_a_recording_to_its_report_in_place(chrome, project, reduce):  # noqa: F811
    """Ready, then a recording that starts elsewhere (its job's files), then
    the run ending with its report: the page draws each state in place.
    The head, All settings and each card that stays are the same elements;
    the report's board, its agent's card and its launches come new; nothing
    navigated. The new
    cards come in where motion is on, and nothing moves where less of it is
    asked."""
    project.ready().traces()
    with running(project) as server:
        tab = chrome.page(1280, 900, reduce=reduce)
        try:
            tab.send("Page.addScriptToEvaluateOnNewDocument", {"source": CAME})
            tab.goto(f"http://{ui.HOST}:{server.site.port}/{server.site.token}/")
            ready = tab.eval(LOOK)
            check("ready to check, its check card on the page", ready["state"] == dash.READY and "check" in ready["holds"],
                  ready)
            field = tab.eval("document.getElementById('launches').value")
            tab.eval(TAG)
            # The job as a press with the field as it stands writes it: as many launches as it says.
            a_run(project, at="collect", done=1, launches=int(field))
            recording = _until(tab, dash.RECORDING)
            check("a recording that started elsewhere is drawn in place",
                  recording["state"] == dash.RECORDING and recording["here"] and recording["loads"] == 1, recording)
            check("the head and All settings stayed the same elements; the check's card made way for the run's",
                  _stayed(recording) and recording["holds"][:1] == ["run"], recording)
            check("the run moves on in place", tab.eval("!!document.getElementById('run-live')"), recording)
            check("and counts the launches the field said", tab.eval("document.querySelector('.dash-sub').textContent")
                  == f"Launch 2 of {field}", (field, tab.eval("document.querySelector('.dash-sub').textContent")))
            tab.eval(TAG)
            project.report()
            a_run(project, at="analyze", done=int(field), launches=int(field), end="done")
            report = _until(tab, dash.REGRESS)
            check("the run that ended with its report is drawn in place",
                  report["state"] == dash.REGRESS and report["here"] and report["loads"] == 1, report)
            check("the report's cards are there", {"board", "for_agent", "launches"} <= set(report["holds"]), report)
            check("the head and All settings are the same elements, and the run's card went: the board and the "
                  "Launches card say the run that left the report (#1565)", _stayed(report) and "run" not in report["holds"],
                  report)
            if reduce:
                check("nothing comes in where less motion is asked", report["came"] == [], report)
            else:
                check("the new cards come in, and only they", sorted(report["came"]) == sorted(
                    set(report["holds"]) - set(report["kept"])), report)
            check("what is in place is what a page loaded now has, element for element and word for word",
                  tab.eval(SAME), tab.eval(SAME.replace("return a.join('|') === b.join('|')", "return a.map((x, i) => x === b[i] ? null : [x, b[i]]).filter(Boolean)")))
            check("the report's flags work: one ticked shows in the agent's card", tab.eval(
                "(() => { const f = document.querySelector('input.fl-i:not(:checked)'); if (!f) return true; f.click();"
                " return !document.getElementById('fa-' + f.dataset.key).hidden; })()"))
            # Checked again, and stopped: the run's card stays from the one state to the other.
            tab.eval(TAG)
            a_run(project, at="collect", done=1, launches=int(field))
            again = _until(tab, dash.RECORDING)
            check("checked again from elsewhere: the recording, in place", again["here"] and again["loads"] == 1, again)
            tab.eval(TAG)
            a_run(project, at="collect", done=2, launches=int(field), end="stopped")
            stopped = _until(tab, dash.REC_FAILED)
            check("stopped: the run's card is the same element, said anew in place", stopped["here"]
                  and stopped["loads"] == 1 and "run" in stopped["kept"] and _stayed(stopped)
                  and "run" not in stopped["came"], stopped)
            check("and that too is what a page loaded now has", tab.eval(SAME))
            check("nothing went wrong in the page", not [e for e in tab.chrome.events
                                                         if e.get("method") == "Runtime.exceptionThrown"])
        finally:
            tab.close()
