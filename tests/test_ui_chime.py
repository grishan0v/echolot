"""The end of a run the reader started and watched (#1470): which of ready,
failed, waiting or nothing a page says (`dash.chime`), and how the page that
answers says it: a sound unless the reader switched it off, a mark in the
tab's title while the tab is in the background, and the same words to a
screen reader. The browser half lays the start page out in a headless Chrome
where one is found (`tests/browser.py`).
"""

from __future__ import annotations

import re
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from echolot.pages import dash, kit  # noqa: E402
from tests import browser  # noqa: E402
from tests.support import check  # noqa: E402
from tests.test_ui import adb, get, project, read, site_of  # noqa: E402,F401


@pytest.mark.parametrize("now", [dash.REPORT_OK, dash.REGRESS])
def test_a_recording_the_reader_started_that_ends_in_a_report_is_ready(now) -> None:
    check("ready", dash.chime(dash.RECORDING, now) == dash.DONE)
    check("and named a report", dash.chime_said(dash.DONE, now) == "chime.report")


@pytest.mark.parametrize("now", dash.STATES)
def test_a_page_opened_straight_into_its_state_says_nothing(now) -> None:
    check(now, dash.chime(None, now) == dash.NONE)


def test_a_run_that_broke_failed_and_one_the_reader_stopped_is_no_news() -> None:
    for now in (dash.REC_FAILED, dash.NO_PHONE, dash.PC_FAILED):
        check(f"a recording into {now}", dash.chime(dash.RECORDING, now) == dash.FAIL)
    check("an agent that broke, its investigation still open", dash.chime(dash.HUNTING, dash.HUNTING, broke=True) == dash.FAIL)
    check("stopped", dash.chime(dash.RECORDING, dash.REC_FAILED, stopped=True) == dash.NONE)
    check("failed is said as failed", dash.chime_said(dash.FAIL, dash.REC_FAILED) == "chime.fail")


def test_an_agent_with_an_answer_is_ready_and_one_without_waits_for_the_reader() -> None:
    check("an answer", dash.chime(dash.HUNTING, dash.ANSWER) == dash.DONE
          and dash.chime_said(dash.DONE, dash.ANSWER) == "chime.answer")
    check("the investigation left open", dash.chime(dash.HUNTING, dash.HUNTING) == dash.WAITING
          and dash.chime_said(dash.WAITING, dash.HUNTING) == "chime.waiting")
    check("a recording still under way is not an end", dash.chime(dash.RECORDING, dash.RECORDING) == dash.NONE)


def test_the_page_carries_what_it_says_and_nothing_where_there_is_nothing() -> None:
    check("nothing", kit.chime(dash.NONE, "") == "" and kit.chime(dash.DONE, "") == "")
    check("an event and its words", kit.chime(dash.DONE, "chime.report")
          == ' data-chime="done" data-chime-said="Report ready"', kit.chime(dash.DONE, "chime.report"))


def test_the_watching_scripts_mark_the_end_before_the_page_is_drawn_anew() -> None:
    """The investigation's page is loaded again and says the end as it loads;
    the start page draws itself anew in place and says it once it has, or,
    where it cannot, marks it and is loaded again (#1463)."""
    pages = Path(kit.__file__).parent
    check("dig_poll.js", "E.ended(); location.replace(location.pathname)" in (pages / "dig_poll.js").read_text(encoding="utf-8"))
    text = (pages / "start.js").read_text(encoding="utf-8")
    check("start.js", "E.chime.say(document.querySelector('.dash[data-chime]'))" in text
          and "E.ended(); } location.replace(location.pathname)" in text)


def test_the_start_page_of_a_report_says_ready_and_has_the_sound_in_all_settings(project) -> None:  # noqa: F811
    project.ready().traces().report()
    page = read(get(site_of(project)).body)
    dash_box = next(n for n in page.walk() if n.tag == "div" and "dash" in (n.attrs.get("class") or "").split())
    check("the report it was drawn for", dash_box.attrs.get("data-chime") == "done"
          and dash_box.attrs.get("data-chime-said") == "Report ready", dash_box.attrs)
    sound = page.one("section", id="sound")
    check("the sound needs script and is hidden without it", "needs-js" in sound.attrs["class"].split())
    check("on until switched off", "checked" in sound.one("input", id="sound-on").attrs)
    check("a button to hear each sound, each with its mark", [b.attrs["data-chime-play"] for b in sound.all("button")]
          == ["done", "fail", "waiting"] and all(b.all("svg") for b in sound.all("button")))
    body = get(site_of(project)).body
    body = body if isinstance(body, str) else body.decode()
    check("first in All settings, before what the page reads of the project",
          re.search(r'<div class="dr-b"><section class="snd needs-js" id="sound"', body) is not None)


CHROME = browser.find()


@pytest.fixture(scope="module")
def chrome():
    if CHROME is None:
        pytest.skip("no Chrome here to run the page")
    one = browser.Chrome(CHROME)
    try:
        yield one
    finally:
        one.close()


# The tab in the background until `__show()`, which brings it to the front as a browser does.
HIDDEN = """(() => { let hidden = true;
  Object.defineProperty(document, 'hidden', {get: () => hidden, configurable: true});
  Object.defineProperty(document, 'visibilityState', {get: () => hidden ? 'hidden' : 'visible', configurable: true});
  window.__show = () => { hidden = false; document.dispatchEvent(new Event('visibilitychange')); }; })();"""
# The page that watched the run marked its end, for this same address.
ENDED = "sessionStorage.setItem('echolot-ended', location.pathname);"
# The sounds played, counted in place of Web Audio's.
TONES = """window.__tones = []; window.AudioContext = function () {
  this.state = 'running'; this.currentTime = 0; this.destination = {};
  this.createOscillator = function () { var o = {frequency: {}, connect: function () {}, stop: function () {},
    start: function () { window.__tones.push(o.frequency.value); }}; return o; };
  this.createGain = function () { var p = function () {}; return {gain: {setValueAtTime: p, linearRampToValueAtTime: p,
    exponentialRampToValueAtTime: p}, connect: function () {}}; }; };"""
SEEN = """(() => { const said = document.getElementById('chime-said');
  return {title: document.title, chimed: document.documentElement.dataset.chimed || null, tones: window.__tones,
          said: said && said.textContent, role: said && said.getAttribute('role')}; })()"""


def _page(chrome, path: Path, *before: str):
    tab = chrome.page(1280, 900, reduce=True)
    for source in before:
        tab.send("Page.addScriptToEvaluateOnNewDocument", {"source": source})
    tab.goto(path.as_uri())
    return tab


@pytest.fixture
def report_page(project, tmp_path) -> Path:  # noqa: F811
    project.ready().traces().report()
    path = tmp_path / "start.html"
    body = get(site_of(project)).body
    path.write_text(body if isinstance(body, str) else body.decode(), encoding="utf-8")
    return path


def test_the_page_that_answers_a_run_says_it_ended_in_the_title_until_the_tab_is_shown(chrome, report_page) -> None:
    tab = _page(chrome, report_page, TONES, HIDDEN, ENDED)
    try:
        tab.eval("new Promise(r => setTimeout(r, 400))")
        got = tab.eval(SEEN)
        tab.eval("window.__show()")
        back = tab.eval("document.title")
    finally:
        tab.close()
    check("ready, by two tones up", got["chimed"] == "done" and got["tones"] == [660, 880], got)
    check("the tab's title marked", got["title"].startswith("● Report ready — echolot"), got)
    check("and a screen reader told", got["said"] == "Report ready" and got["role"] == "status", got)
    check("the mark is gone once the tab is shown", back == got["title"].split(" — ", 1)[1], back)


def test_a_page_opened_into_its_report_says_nothing_and_the_switch_keeps_the_sound_off(chrome, report_page) -> None:
    tab = _page(chrome, report_page, TONES, HIDDEN)
    try:
        opened = tab.eval(SEEN)
        tab.eval("document.getElementById('sound-on').click()")
        kept = tab.eval("localStorage.getItem('echolot-sound')")
        tab.eval(ENDED)
        tab.send("Page.reload")
        tab.eval("new Promise(r => setTimeout(r, 600))")
        quiet = tab.eval(SEEN)
        tab.eval("localStorage.removeItem('echolot-sound')")
    finally:
        tab.close()
    check("opened: nothing said", opened["chimed"] is None and opened["said"] is None
          and not opened["title"].startswith("●") and opened["tones"] == [], opened)
    check("switched off, and remembered", kept == "off", kept)
    check("then a run that ends is said without a sound", quiet["chimed"] == "done" and quiet["tones"] == []
          and quiet["title"].startswith("●"), quiet)
