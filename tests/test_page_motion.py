#!/usr/bin/env python3
"""The motion of the pages (#1141): what it may move, and what it leaves.

`base.css` ("Motion") and `base.js` (`echolot.motion`) move the pages: the
arrival, a tick that sends a token into Dig deeper, Details that opens a tile
to the full width, the theme that spreads from its switch, the pages that wait.
What is pinned here:

  - without script nothing moves, and where the reader asked for less motion
    nothing travels: every animation hangs on a class only the page's script
    sets, inside the media query that says motion is welcome, and what changes
    for that reader is colour and opacity;
  - no clock and no chance: the scripts read no time and draw no number;
  - the tiles of the first screen come back in reading order, and the squares
    of the overview in theirs;

and, in a headless Chrome where one is found (`tests/browser.py`):

  - at rest, a page that moved is the page that did not: the arrival leaves no
    class behind, and every element's opacity, transform and clip is what it
    is where motion is reduced;
  - with script off, nothing outside what needs script is hidden or moved;
  - a tick moves no tile and changes no tile's size, at the widths of a phone,
    a tablet and a laptop;
  - the start page under a recording puts each answer of its question in
    place, the launch's cells, its stages and a wait for the phone, and ends
    as the server drew the last of them, at a phone's width and a laptop's,
    with and without motion.

What it looks like is looked at in a browser, as the demo of #1141 was: frame
by frame, and in DevTools for its frame rate.
"""

from __future__ import annotations

import json
import re
import sys
from pathlib import Path
from typing import Any

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import echolot  # noqa: E402
from echolot import check as check_mod  # noqa: E402
from echolot.pages import kit, report_page, start_page  # noqa: E402
from tests import browser  # noqa: E402
from tests.support import check  # noqa: E402
from tests.test_report_page import read  # noqa: E402

PAGES = Path(echolot.__file__).resolve().parent / "pages"
SHEETS = sorted(p.name for p in PAGES.glob("*.css"))
SCRIPTS = sorted(p.name for p in PAGES.glob("*.js"))
# The classes only a script puts on the page: the root's `mo`, `arrive` and
# `vt-…`, and the pieces of a moment (`m-…`); the loops' `ping` and `beating`
# sit under `mo` as well.
SCRIPT_CLASS = re.compile(r"\.(mo|arrive|drawn|vt-[a-z]+|m-[a-z-]+)\b")
WELCOME = "@media (prefers-reduced-motion: no-preference)"


def rules(css: str) -> list[tuple[tuple[str, ...], str, str]]:
    """Every style rule of a sheet: the at-rules around it, its selector, its
    declarations. Keyframes are left out: they say how, not what moves."""
    css = re.sub(r"/\*.*?\*/", "", css, flags=re.S)
    out, around, i, start = [], [], 0, 0
    while i < len(css):
        ch = css[i]
        if ch == "{":
            head = css[start:i].strip()
            if head.startswith("@keyframes"):
                depth, j = 1, i + 1
                while depth:
                    depth += {"{": 1, "}": -1}.get(css[j], 0)
                    j += 1
                i = start = j
                continue
            if head.startswith(("@media", "@supports", "@container")):
                around.append(" ".join(head.split()))
                i = start = i + 1
                continue
            end = css.index("}", i)
            out.append((tuple(around), " ".join(head.split()), css[i + 1:end]))
            i = start = end + 1
            continue
        if ch == "}":
            around.pop()
            start = i + 1
        i += 1
    return out


def declarations(body: str) -> list[tuple[str, str]]:
    return [(name.strip(), value.strip()) for name, _, value in
            (d.partition(":") for d in body.split(";")) if value.strip()]


# --- what may move, and when ------------------------------------------------------------------

def test_without_script_nothing_moves_and_a_reader_who_asked_for_less_sees_nothing_travel():
    for sheet in SHEETS:
        for around, selector, body in rules(kit.asset(sheet)):
            for name, value in declarations(body):
                if name in ("animation", "animation-name") and value != "none":
                    where = f"{sheet}: {selector} {{ {name}: {value} }}"
                    transition = "::view-transition" in selector
                    check(f"{where}: an animation hangs on what only script sets",
                          transition or SCRIPT_CLASS.search(selector), where)
                    check(f"{where}: and is played only where motion is welcome",
                          WELCOME in around or (transition and ".vt-" in selector), where)
                if name == "transition" and WELCOME not in around:
                    check(f"{sheet}: {selector}: what changes for every reader changes colour or opacity, and travels not",
                          "transform" not in value and "translate" not in value, value)


def test_the_arrival_holds_only_what_it_moves_until_the_page_is_drawn():
    gate = [(around, selector) for around, selector, body in rules(kit.asset("base.css"))
            if "animation-play-state" in body]
    check("two rules hold the arrival back, outside any media query",
          [s for _, s in gate] == [".arrive:not(.drawn) :is([data-arrive], [data-arrive] *, .mark path)",
                                   ".arrive:not(.drawn) [data-arrive] *::after"] and all(not a for a, _ in gate), gate)
    check("the head script lets it go once the first frame is drawn, or after two seconds whatever happens",
          "r.classList.add('drawn')" in kit.HEAD_SCRIPT and "setTimeout(go, 2000)" in kit.HEAD_SCRIPT, kit.HEAD_SCRIPT)


def test_no_clock_and_no_chance_in_the_scripts():
    for name in SCRIPTS:
        text = kit.asset(name)
        for word in ("Math.random", "Date.now", "new Date", "performance.now", "crypto."):
            check(f"{name} has no {word}", word not in text)
    check("nor has the head script", not any(w in kit.HEAD_SCRIPT for w in ("Math.random", "Date", "performance.")))


def test_the_first_screen_comes_back_in_reading_order(demo_report):
    page = read(report_page.render(demo_report))
    arriving = [(n.tag, (n.attrs.get("class") or "").split()[:2], n.attrs["style"])
                for n in page.walk() if "data-arrive" in n.attrs]
    check("the launch, the limit (none here), the heading, the overview, the first four checks and Dig deeper",
          [(tag, style) for tag, _, style in arriving] == [
              ("article", "--i:0"), ("div", "--i:2"), ("article", "--i:3"), ("article", "--i:7"),
              ("article", "--i:4"), ("article", "--i:5"), ("article", "--i:6"), ("article", "--i:7")], arriving)
    check("Dig deeper comes back with the fourth check", [c for _, c, s in arriving if s == "--i:7"]
          == [["tile", "agent"], ["tile", "chk"]], arriving)
    squares = [a.attrs["style"] for a in page.one("div", "dots").all("a")]
    check("each square of the overview has its place in the order they land in",
          squares == [f"--n:{n}" for n in range(len(squares))], squares)
    check("the mark is a point and three arcs, so the arcs can light up one after another",
          len(page.one("span", "mark").all("path")) == 4)


# --- in a browser --------------------------------------------------------------------------------

CHROME = browser.find()
needs_chrome = pytest.mark.skipif(CHROME is None, reason="no Chrome here to run the page")

# Waits until nothing of a moment is left: the arrival's classes, a View
# Transition, an animation that runs, a token, a copy that fades. True if it
# got there, and else what was still busy: the root's classes, each animation
# that runs or waits to (its name, what it moves, where it is and where it
# ends), the pieces of a moment. A page once failed to come to rest on a busy
# machine with no word of why, and could not be made to again: at load 570
# the longest wait was 18 of the 160 looks (#1249). What a page shows only
# where script is off (<noscript>) is not looked at.
REST = """new Promise(done => { let n = 0; (function wait() {
  const root = document.documentElement.className;
  const anims = document.getAnimations().filter(a => a.playState === 'running' || a.playState === 'pending');
  const marks = [...document.querySelectorAll('.m-fly, .m-ghost, .m-skirt, .m-ring')];
  const busy = /\\b(arrive|vt-[a-z]+)\\b/.test(root) || anims.length || marks.length;
  if (busy && n++ < 160) return setTimeout(wait, 50);
  done(!busy || {looks: n, root, marks: marks.map(m => m.className).slice(0, 5),
    animations: anims.slice(0, 8).map(a => {
      const t = a.effect && a.effect.target;
      return [a.playState, a.animationName || a.transitionProperty || a.constructor.name,
              t ? t.tagName + (t.id ? '#' + t.id : '') + (t.className && t.className.baseVal === undefined
                  ? '.' + t.className.split(' ').join('.') : '') : null,
              a.currentTime, a.effect && a.effect.getComputedTiming().endTime]; })}); })(); })"""
# What the eye gets of each element: how opaque, how moved, how cut, whether shown.
LOOK = """(within => [...document.querySelectorAll(within)].filter(el => el.id !== 'tip' && !el.closest('#tip, noscript')
  && !(%s && el.closest('.needs-js'))).map(el => { const cs = getComputedStyle(el);
  return [el.tagName, el.id, cs.opacity, cs.transform, cs.clipPath, cs.visibility, cs.display]; }))(%s)"""
# Where every tile is and how large, at the top of the page.
TILES = """(() => { document.documentElement.style.scrollBehavior = 'auto'; scrollTo(0, 0);
  return [...document.querySelectorAll('main .tile, main .sec-h')].map(t => { const r = t.getBoundingClientRect();
    return [t.id || t.className, Math.round(r.top + scrollY), Math.round(r.left), Math.round(r.width), Math.round(r.height)]; }); })()"""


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
def report_file(tmp_path_factory, demo_report) -> str:
    path = tmp_path_factory.mktemp("motion") / "report.html"
    path.write_text(report_page.render(demo_report), encoding="utf-8")
    return path.as_uri()


def opened(chrome: browser.Chrome, url: str, width: int, height: int, **how: Any) -> browser.Tab:
    tab = chrome.page(width, height, **how)
    tab.goto(url)
    return tab


@needs_chrome
@pytest.mark.parametrize("width, height", [(1440, 900), (390, 844)])
def test_at_rest_a_page_that_moved_is_the_page_that_did_not(chrome, report_file, width, height):
    moved = opened(chrome, report_file, width, height)
    try:
        check("the page moved", "mo" in moved.eval("document.documentElement.className").split())
        rest = moved.eval(REST)
        check("and came to rest", rest is True, rest)
        check("the arrival leaves no class behind", moved.eval("document.documentElement.className") == "js mo")
        after = moved.eval(LOOK % ("false", "'body *'"))
    finally:
        moved.close()
    still = opened(chrome, report_file, width, height, reduce=True)
    try:
        check("where motion is reduced it does not move", still.eval("document.documentElement.className") == "js")
        before = still.eval(LOOK % ("false", "'body *'"))
    finally:
        still.close()
    differ = [(a, b) for a, b in zip(after, before, strict=False) if a != b]
    check("every element is as opaque, as moved and as cut as where motion is reduced, and shown the same",
          len(after) == len(before) and not differ, differ[:5] or (len(after), len(before)))


@needs_chrome
def test_with_script_off_nothing_but_what_needs_script_is_hidden_or_moved(chrome, report_file):
    off = opened(chrome, report_file, 1440, 900, script=False)
    try:
        check("the root says script is off", off.eval("document.documentElement.className") == "no-js")
        without = off.eval(LOOK % ("true", "'main *'"))
    finally:
        off.close()
    still = opened(chrome, report_file, 1440, 900, reduce=True)
    try:
        rest = still.eval(REST)
        check("the page with script came to rest", rest is True, rest)
        with_script = still.eval(LOOK % ("true", "'main *'"))
    finally:
        still.close()
    differ = [(a, b) for a, b in zip(without, with_script, strict=False) if a != b]
    check("everything else is shown, whole and in place, as with script", without and len(without) == len(with_script)
          and not differ, differ[:5] or (len(without), len(with_script)))


# Ticking through the five checks of the demo that can be ticked: the fourth
# and the fifth do not fit the three rows Dig deeper keeps for them.
ACTIONS = [
    ("tick the first", "document.querySelectorAll('.chk .pick')[0].click()"),
    ("tick the second", "document.querySelectorAll('.chk .pick')[1].click()"),
    ("tick the third", "document.querySelectorAll('.chk .pick')[2].click()"),
    ("tick a fourth, which does not fit", "document.querySelectorAll('.chk .pick')[3].click()"),
    ("tick a fifth", "document.querySelectorAll('.chk .pick')[4].click()"),
    ("untick the fourth", "document.querySelectorAll('.chk .pick')[3].click()"),
    ("Clear", "document.getElementById('agent-clear').click()"),
    ("the button that ticks where to start", "document.getElementById('agent-start').click()"),
    ("untick everything", "document.querySelectorAll('.pick').forEach(c => { if (c.checked) c.click(); })"),
]


@needs_chrome
@pytest.mark.parametrize("width, height, reduce", [
    (1440, 900, True), (1100, 900, True), (782, 864, False), (414, 896, True), (390, 844, True)])
def test_a_tick_moves_no_tile_and_changes_no_tiles_size(chrome, report_file, width, height, reduce):
    """At the middle width the overview and Dig deeper stand side by side
    above the checks, where a tick once pushed the whole grid down: there it
    moves as it does for a reader, token and all, and every action waits for
    its motion to end."""
    tab = opened(chrome, report_file, width, height, reduce=reduce)
    try:
        rest = tab.eval(REST)
        check("the page came to rest", rest is True, rest)
        before = tab.eval(TILES)
        check("there are tiles to watch", len(before) > 8, before)
        for said, action in ACTIONS:
            tab.eval(action)
            rest = tab.eval(REST)
            check(f"{said}: its motion ends", rest is True, rest)
            now = tab.eval(TILES)
            moved = [(a, b) for a, b in zip(before, now, strict=False) if a != b]
            check(f"{said}: no tile moved or changed its size", len(now) == len(before) and not moved, moved)
            before = now
        check("nothing went wrong in the page", not [e for e in tab.chrome.events
                                                     if e.get("method") == "Runtime.exceptionThrown"])
    finally:
        tab.close()


@needs_chrome
def test_more_ticked_than_the_tile_has_rows_for_is_said_in_its_third_row(chrome, report_file):
    tab = opened(chrome, report_file, 1440, 900)
    try:
        tab.eval(REST)
        for k in range(5):
            tab.eval(f"document.querySelectorAll('.chk .pick')[{k}].click()")
        rest = tab.eval(REST)
        check("the motion ends", rest is True, rest)
        shown = tab.eval("""[...document.querySelectorAll('#agent-list > li')].filter(li => li.getClientRects().length)
          .map(li => li.textContent)""")
        check("two rows, then how many more", len(shown) == 3 and shown[2] == "and 3 more", shown)
        check("and the count says five", tab.eval("document.getElementById('agent-n').textContent") == "5")
        check("Dig deeper woke", tab.eval("document.getElementById('agent-go').disabled") is False)
    finally:
        tab.close()


@needs_chrome
def test_the_theme_switch_changes_the_theme_and_says_which_it_leads_to(chrome, report_file):
    tab = opened(chrome, report_file, 1440, 900)
    try:
        tab.eval(REST)
        check("in the light theme it offers the dark one",
              tab.eval("document.getElementById('theme').getAttribute('aria-label')") == "Switch to the dark theme")
        tab.eval("document.getElementById('theme').click()")
        tab.eval(REST)
        check("pressed, the page is dark", tab.eval("document.documentElement.dataset.theme") == "dark"
              and tab.eval("getComputedStyle(document.documentElement).backgroundColor") == "rgb(13, 13, 13)")
        check("and it offers the light one",
              tab.eval("document.getElementById('theme').getAttribute('aria-label')") == "Switch to the light theme")
        check("the choice holds for this tab", tab.eval("sessionStorage.getItem('echolot-theme')") == "dark")
    finally:
        tab.close()


def test_the_scripts_parse_where_node_is_here():
    """`base.js` holds the motion now; the other page scripts lean on it."""
    import shutil
    import subprocess
    if shutil.which("node") is None:
        pytest.skip("node is not here to parse the scripts")
    for name in ("base.js", "picks.js", "start.js", "dig_poll.js"):
        done = subprocess.run(["node", "--check", str(PAGES / name)], capture_output=True, text=True)
        check(f"{name} is JavaScript", done.returncode == 0, done.stderr)
    check("and the head script too", json.dumps(kit.HEAD_SCRIPT) and "<script>" in kit.HEAD_SCRIPT)


# What the head script touches, with the transition a page comes in under given up: its `ready` rejected
# the way Chrome rejects it when the page was not drawn in time. Node ends a run on a rejection nothing holds.
_GIVEN_UP = r"""
const heard = {};
const givenUp = () => ({ updateCallbackDone: Promise.resolve(), finished: Promise.resolve(),
  ready: Promise.reject(new Error('Transition was aborted because of invalid state. Page already revealed')) });
globalThis.window = globalThis;
globalThis.addEventListener = (type, fn) => { heard[type] = fn; };
globalThis.sessionStorage = { getItem: () => null };
globalThis.document = { documentElement: { className: 'no-js', dataset: {}, classList: { add() {} } },
                        activeViewTransition: givenUp(), visibilityState: 'visible' };
eval(SCRIPT);
const reveal = heard.pagereveal || (() => {});
reveal({ viewTransition: givenUp() });
reveal({ viewTransition: null });
setTimeout(() => console.log(Object.keys(heard).join(' ') + ' held: ' + document.documentElement.className), 20);
"""


def test_a_page_that_came_in_under_a_transition_given_up_says_nothing_in_the_console():
    """A link or a form's answer brings the next page in under the View Transition `base.css` asks for
    (`@view-transition`). In a window that draws nothing, Chrome gives it up and rejects its `ready`,
    which logged "Uncaught (in promise) InvalidStateError" after every press. The head script holds it:
    the one the page is under while its head is read, and the one `pagereveal` hands over."""
    import shutil
    import subprocess
    if shutil.which("node") is None:
        pytest.skip("node is not here to run the head script")
    check("the pages ask for the transition", "@view-transition { navigation: auto; }" in kit.asset("base.css"))
    script = kit.HEAD_SCRIPT.removeprefix("<script>").strip().removesuffix("</script>")
    done = subprocess.run(["node", "-e", f"const SCRIPT = {json.dumps(script)};\n{_GIVEN_UP}"],
                          capture_output=True, text=True, timeout=60)
    check("both given-up transitions are held, and the script goes on", done.returncode == 0
          and done.stdout.strip() == "pagereveal held: js" and done.stderr == "",
          (done.returncode, done.stdout, done.stderr))


# --- the start page while a recording runs ------------------------------------------------------

T0 = 1_796_200_000.0
STAGES = ["stop", "cool", "trace", "open", "record", "save"]
TOOK = {"s": {"stop": 1.0, "cool": 40.0, "trace": 1.5, "open": 1.2, "record": 10.8, "save": 4.5},
        "cooled": {"s": 40.0, "c": 33.9, "target_c": 34.0, "end": "target"}}
RUN = {"job": "check", "status": "running", "started": T0,
       "what": {"do": "record", "scenario": "coldStart", "mode": "launch", "launches": 3},
       "steps": [{"id": "collect", "status": "running", "started": T0}, {"id": "analyze", "status": "waiting"}]}
# What collect.json says at five moments of the run, and when the page asks: a launch opening the app, then
# recording, then saving; the next launch waiting for the phone, a reading later, and then starting its trace.
MOMENTS = [
    (T0 + 30, {"done": 1, "took": [TOOK], "stage": "open", "stage_at": T0 + 29, "traced_at": T0 + 29, "trace_s": 12.0,
               "spent": {"stop": 1.0, "cool": 0.0, "trace": 1.6}}),
    (T0 + 35, {"done": 1, "took": [TOOK], "stage": "record", "stage_at": T0 + 31, "traced_at": T0 + 29, "trace_s": 12.0,
               "spent": {"stop": 1.0, "cool": 0.0, "trace": 1.6, "open": 1.9}}),
    (T0 + 43, {"done": 1, "took": [TOOK], "stage": "save", "stage_at": T0 + 42,
               "spent": {"stop": 1.0, "cool": 0.0, "trace": 1.6, "open": 1.9, "record": 11.0}}),
    (T0 + 60, {"done": 2, "took": [TOOK, TOOK], "stage": "cool", "stage_at": T0 + 48, "spent": {"stop": 1.0},
               "cooling_sensor": "cpu", "cooling_c": 36.4, "cooling_target_c": 34.0, "cooling_rest_c": 32.0,
               "cooling_since": T0 + 48, "cooling_limit_s": 180}),
    (T0 + 70, {"done": 2, "took": [TOOK, TOOK], "stage": "cool", "stage_at": T0 + 48, "spent": {"stop": 1.0},
               "cooling_sensor": "cpu", "cooling_c": 35.9, "cooling_target_c": 34.0, "cooling_rest_c": 32.0,
               "cooling_since": T0 + 48, "cooling_limit_s": 180}),
    (T0 + 75, {"done": 2, "took": [TOOK, TOOK], "stage": "trace", "stage_at": T0 + 74,
               "spent": {"stop": 1.0, "cool": 26.0}}),
]


def _found(now: float, fields: dict) -> dict:
    collect = {"scenario": "coldStart", "mode": "launch", "started": T0 + 1, "pid": 1, "iterations": 3,
               "stages": STAGES, **fields}
    return {"status": "running", "rows": check_mod.rows(RUN, collect, now=now),
            "words": check_mod.running_words(RUN, collect)}


@pytest.fixture(scope="module")
def running_page(tmp_path_factory) -> tuple[str, list[str]]:
    """A start page drawn at the first moment, as a file, and what the server answers its question with at each
    moment after it."""
    first = _found(*MOMENTS[0])
    view = {**first, "stopping": False, "note": "You can watch the phone: the app opens and closes by itself."}
    links = {"check-state": "/the-token/check/state", "check-stop": "/the-token/check/stop"}
    body = (f'<div class="page no-dock"><main><div class="wide"><div class="dash-head"><p class="dash-sub">'
            f'<span>Launch 2 of 3</span></p></div><section id="check">'
            f'{start_page._run(view, lambda name, **kw: links.get(name))}</section></div></main></div>')
    page = kit.document("echolot: a recording", body, css=start_page.CSS, js=start_page.JS, policy=kit.SERVED)
    path = tmp_path_factory.mktemp("running") / "start.html"
    path.write_text(page, encoding="utf-8")
    return path.as_uri(), [start_page.progress(_found(now, fields)) for now, fields in MOMENTS[1:]]


# A fetch in place of the server's: each question is answered with the next of the answers, the last one again
# and again, and the page counts the questions.
FAKE_FETCH = """window.__answers = %s; window.__asked = 0;
window.fetch = function () { var a = window.__answers, text = a.length > 1 ? a.shift() : a[0]; window.__asked++;
  return Promise.resolve({ ok: true, text: function () { return Promise.resolve(text); } }); };"""
# How the run on show reads, and how the last answer does, drawn the same: the cells, the stages and the words.
SHOWN = """(() => { const look = el => el ? [...el.querySelectorAll('.lx-cells li, .ladder li')].map(li => li.className)
  .concat([el.textContent.replace(/\\s+/g, ' ').trim()]) : null;
  const last = new DOMParser().parseFromString(window.__answers[0], 'text/html').getElementById('run-now');
  return [look(document.getElementById('run-live')), look(last)]; })()"""


@needs_chrome
@pytest.mark.parametrize("width, height, reduce", [(1280, 900, False), (1280, 900, True), (375, 812, False),
                                                   (375, 812, True)])
def test_a_recording_under_way_is_put_in_place_answer_by_answer(chrome, running_page, width, height, reduce):
    """The page asks once a second and puts each answer in place piece by piece, in the page's motion: a
    stage that ends lands its mark, a launch recorded rings once, the line under the headline that names the
    launch changes over, a reading's dot glides. Once the answers stop changing, the run on show is the
    server's last drawing of it, to the word, and nothing went wrong on the way."""
    url, answers = running_page
    tab = chrome.page(width, height, reduce=reduce)
    try:
        tab.send("Page.addScriptToEvaluateOnNewDocument", {"source": FAKE_FETCH % json.dumps(answers)})
        tab.goto(url)
        check("the page that moves moves, and the one asked for less does not",
              ("mo" in tab.eval("document.documentElement.className").split()) is not reduce)
        asked = tab.eval("""new Promise(done => { let n = 0; (function wait() {
          if (window.__asked > %d || n++ > 200) return setTimeout(() => done(window.__asked), 1200);
          setTimeout(wait, 100); })(); })""" % len(answers))
        check("every answer was asked for, a second apart", asked > len(answers), asked)
        shown, last = tab.eval(SHOWN)
        check("the run on show is the last answer: its cells, its stages and its words", shown == last, (shown, last))
        check("the launch under way is the third, in its cell and under the headline", tab.eval(
            "[...document.querySelectorAll('.lx-cells li')].map(li => li.className).join() + ' / '"
            " + document.querySelector('.dash-sub > span').textContent") == "done,done,now / Launch 3 of 3")
        check("the sentence for a reader who does not see it says the same",
              tab.eval("document.getElementById('run-said').textContent")
              == "A check of coldStart is running: launch 3 of 3, starting the trace.")
        check("nothing went wrong in the page", not [e for e in tab.chrome.events
                                                     if e.get("method") == "Runtime.exceptionThrown"])
    finally:
        tab.close()


# --- a macrobenchmark's round on the start page (#1391) ------------------------------------------------------------

ROUND_RUN = {"job": "check", "status": "running", "started": T0,
             "what": {"do": "record", "scenario": "startup", "mode": "gradle", "launches": None, "expect": 5},
             "steps": [{"id": "collect", "status": "running", "started": T0}, {"id": "analyze", "status": "waiting"}]}
ROUND_FILE = {"scenario": "startup", "mode": "gradle", "started": T0 + 1, "pid": 1, "iterations": None, "done": 0,
              "stages": ["build", "phone", "launches", "collect"]}
# Names as long as a translation makes them: the line of stages holds them as it holds the English.
LONG = {"build": "Сборка приложения", "phone": "Подготовка приложения на телефоне", "launches": "Запуски",
        "collect": "Сбор трейсов с телефона"}


def _round(fields: dict, names: dict | None = None, run: dict | None = None) -> dict:
    run = run or ROUND_RUN
    collect = {**ROUND_FILE, **fields}
    rows = check_mod.rows(run, collect, now=T0 + 183)
    for stage in rows[0].get("stages") or ():
        stage["name"] = (names or {}).get(stage["id"], stage["name"])
    return {"status": "running", "rows": rows, "words": check_mod.running_words(run, collect)}


def _round_page(folder: Path, name: str, found: dict, poll: bool = False) -> str:
    view = {**found, "stopping": False, "note": ""}
    links = {"check-stop": "/the-token/check/stop", **({"check-state": "/the-token/check/state"} if poll else {})}
    body = (f'<div class="page no-dock"><main><div class="wide"><div class="stack gap-6"><section id="check" '
            f'class="stack gap-5">{start_page._run(view, lambda link, **kw: links.get(link))}</section>'
            f'<section id="below" style="height:120px"></section></div></div></main></div>')
    path = folder / f"{name}.html"
    path.write_text(kit.document("echolot: a round", body, css=start_page.CSS, js=start_page.JS, policy=kit.SERVED),
                    encoding="utf-8")
    return path.as_uri()


@pytest.fixture(scope="module")
def round_pages(tmp_path_factory) -> dict[str, str]:
    folder = tmp_path_factory.mktemp("round")
    phone = {"phase": "phone", "stage_at": T0 + 126}
    launches = {"phase": "phone", "stage_at": T0 + 170, "written": 2}
    return {f"{state}-{lang}": _round_page(folder, f"{state}-{lang}", _round(fields, names))
            for state, fields in (("phone", phone), ("launches", launches))
            for lang, names in (("en", None), ("long", LONG))}


# Where each stage's pieces are on the page: the centres of its mark, its name and its column, the column's width,
# and the top and bottom of its name and the top of its time.
STAGES_AT = """[...document.querySelectorAll('.ladder li')].filter(li => getComputedStyle(li).display !== 'none').map(li => {
  const at = el => el ? el.getBoundingClientRect() : null, i = at(li.querySelector('.ld-i')), n = at(li.querySelector('.ld-n')),
    t = at(li.querySelector('.ld-t')), c = at(li);
  return {id: li.className, ix: i.left + i.width / 2, nx: n.left + n.width / 2, cx: c.left + c.width / 2, w: c.width,
          it: i.top, nt: n.top, nb: n.bottom, nh: n.height, tt: t ? t.top : null}; })"""


@needs_chrome
@pytest.mark.parametrize("lang", ["en", "long"])
def test_the_stages_of_a_round_stand_in_columns_their_names_on_one_line_their_times_under_them(chrome, round_pages, lang):
    """Where the stages stand in a row, each is a column as wide as the others, its mark and its name centred in it;
    every name starts on one top line, and a time sits on a line of its own under every name. A stage that comes to be
    under way is no taller than it was. Where they are a list, a name and its time share their mark's line."""
    wide = {}
    for state in ("phone", "launches"):
        tab = opened(chrome, round_pages[f"{state}-{lang}"], 1280, 900)
        try:
            at = tab.eval(STAGES_AT)
        finally:
            tab.close()
        check("four columns", len(at) == 4, at)
        check("as wide as each other", max(s["w"] for s in at) - min(s["w"] for s in at) < 1, at)
        check("each mark and name centred in its column",
              all(abs(s["ix"] - s["cx"]) < 1 and abs(s["nx"] - s["cx"]) < 1 for s in at), at)
        check("every name from one top line", max(s["nt"] for s in at) - min(s["nt"] for s in at) < .5, at)
        check("a time under every name", all(s["tt"] is None or s["tt"] >= max(x["nb"] for x in at) - .5 for s in at), at)
        wide[state] = at
    check("the stage that came to be under way is no taller, nor any other",
          [s["nh"] for s in wide["phone"]] == [s["nh"] for s in wide["launches"]], wide)
    tab = opened(chrome, round_pages[f"launches-{lang}"], 375, 812)
    try:
        at = tab.eval(STAGES_AT)
    finally:
        tab.close()
    check("on a phone, the stage under way and the next", len(at) == 2, at)
    check("a name and its time on their mark's line",
          all(abs(s["nt"] - s["it"]) < .5 and (s["tt"] is None or abs(s["tt"] - s["it"]) < .5) for s in at), at)


PRESSED = "sessionStorage.setItem('echolot-press', JSON.stringify({h: 220, run: false, ended: false}));"
# The animations under way on the page: all of them, the ones on the part that checks the app, the lines between the
# stages; whether the page plays its arrival, and whether the press was taken.
PLAYING = """(() => { const box = document.getElementById('check'), all = document.getAnimations();
  const on = all.filter(a => a.effect && a.effect.target && box.contains(a.effect.target));
  return {all: all.filter(a => a.effect && a.effect.getComputedTiming().endTime !== Infinity).length, on: on.length,
          lines: on.filter(a => a.effect.pseudoElement === '::after').length,
          arrive: document.documentElement.classList.contains('arrive'), left: sessionStorage.getItem('echolot-press')}; })()"""


@needs_chrome
@pytest.mark.parametrize("reduce", [False, True])
def test_a_round_that_starts_comes_in_and_draws_its_stages_and_nothing_moves_where_less_motion_is_asked(
        chrome, round_pages, reduce):
    """The page that answers the press carries on from where the press left it: the part that checks the app grows,
    the round comes in piece by piece and its stages draw, the line to a stage before its mark; the page does not
    come back tile by tile. Where the reader asked for less motion, all of it is simply there."""
    tab = chrome.page(1280, 900, reduce=reduce)
    try:
        tab.send("Page.addScriptToEvaluateOnNewDocument", {"source": PRESSED})
        tab.goto(round_pages["phone-en"])
        got = tab.eval(PLAYING)
    finally:
        tab.close()
    check("the press is taken once", got["left"] is None, got)
    if reduce:
        check("nothing moves", got["all"] == 0, got)
    else:
        check("the round comes in, its stages draw", got["on"] > 6 and got["lines"] == 1, got)
        check("and the page does not arrive anew", not got["arrive"], got)


@needs_chrome
@pytest.mark.parametrize("reduce", [False, True])
def test_a_round_is_put_in_place_answer_by_answer_until_its_stages_leave(chrome, tmp_path, reduce):
    """A round goes from building the app to launching, and its recordings are gathered while the run reads them: the
    stages and the cells leave, and the run on show is the server's last drawing of it, to the word."""
    run = {**ROUND_RUN, "steps": [{"id": "collect", "status": "running", "started": T0},
                                  {"id": "analyze", "status": "waiting"}]}
    gathered = {**ROUND_RUN, "steps": [{"id": "collect", "status": "done", "started": T0, "finished": T0 + 180},
                                       {"id": "analyze", "status": "running", "started": T0 + 180}]}
    first = _round({"phase": "build", "stage_at": T0 + 60})
    answers = [start_page.progress(_round(fields, run=how)) for fields, how in (
        ({"phase": "phone", "stage_at": T0 + 126}, run), ({"phase": "phone", "stage_at": T0 + 160, "written": 3}, run),
        ({"phase": "collect", "stage_at": T0 + 178, "written": 5, "finished": T0 + 180, "exit": 0, "traces": 5}, gathered))]
    url = _round_page(tmp_path, "round", first, poll=True)
    tab = chrome.page(1280, 900, reduce=reduce)
    try:
        tab.send("Page.addScriptToEvaluateOnNewDocument", {"source": FAKE_FETCH % json.dumps(answers)})
        tab.goto(url)
        tab.eval("""new Promise(done => { let n = 0; (function wait() {
          if (window.__asked > %d || n++ > 200) return setTimeout(done, 1500); setTimeout(wait, 100); })(); })""" % len(answers))
        shown, last = tab.eval(SHOWN)
        check("the run on show is the last answer", shown == last, (shown, last))
        check("its stages and cells left", tab.eval("document.querySelectorAll('#run-live .ladder, #run-live .lx-cells').length")
              == 0)
        check("nothing went wrong in the page", not [e for e in tab.chrome.events
                                                     if e.get("method") == "Runtime.exceptionThrown"])
    finally:
        tab.close()
