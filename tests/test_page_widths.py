#!/usr/bin/env python3
"""What a report page fits, at a phone's width and a laptop's, in a headless
Chrome where one is found (`tests/browser.py`):

  - the page does not scroll sideways: the main thread's well keeps to its
    tile whatever its bar's labels hold, and a long package name in a note
    about the recordings left out breaks inside the note;
  - the two labels of the limit's bar never print over each other, however
    close the launch is to the limit, and neither runs past the bar's ends.

Field run of 0.20.0 (#1178): at 375 px the report was 473 px wide, and the
limit card read "launch 4.4slimit 4.5 s".
"""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from echolot import plain  # noqa: E402
from echolot.pages import report_page  # noqa: E402
from tests import browser  # noqa: E402
from tests.support import check  # noqa: E402
from tests.test_report_page import make  # noqa: E402

CHROME = browser.find()
pytestmark = pytest.mark.skipif(CHROME is None, reason="no Chrome here to run the page")

WIDTHS = [(375, 812), (1024, 800)]
# A name with no place to break, longer than a phone's line.
LONG = "com.example.app.internal.benchmark.debug"


def a_launch(window_ms: float, budget_ms: float | None) -> dict:
    """A launch as the field run's: the main thread's four states, a name
    inside each segment it fits whole, and one recording left out because
    `project.process` took another build's process."""
    rep = make([], duration=window_ms, budget=budget_ms, runs=20)
    # Twenty launches that a tenth of a second tells apart: the page says
    # its times to the limit's digits, "working · 0.9 s".
    rep["window"] |= {"duration_ms_min": window_ms * 0.9, "duration_ms_max": window_ms * 1.25}
    rep["window"]["main_thread"] = {"on_cpu": 2131.0, "sleeping": 1132.0, "waiting_for_cpu": 227.0,
                                    "in_kernel": 999.0, "window_ms": window_ms}
    rep["no_window"] = [{"trace": "coldStart_iter000.perfetto-trace", "said": (
        f"no launch of com.example.app in trace coldStart_iter000.perfetto-trace: `project.process` took {LONG} "
        "in it, which is not the app's own process; the app's, com.example.app, is in the trace too.")}]
    return plain.annotate(rep)


@pytest.fixture(scope="module")
def chrome():
    one = browser.Chrome(CHROME)
    try:
        yield one
    finally:
        one.close()


def opened(chrome: browser.Chrome, tmp_path: Path, report: dict, width: int, height: int, dark: bool = False):
    path = tmp_path / f"report-{width}.html"
    path.write_text(report_page.render(report), encoding="utf-8")
    tab = chrome.page(width, height, reduce=True, dark=dark)
    tab.goto(path.as_uri())
    return tab


# Every box whose right edge passes its tile's, or the page's: what a reader would have to scroll sideways to see.
PAST = """(() => { const vw = document.documentElement.clientWidth;
  return [...document.querySelectorAll('main *')].filter(el => !el.closest('details:not([open]), .tbl-wrap, pre'))
    .map(el => { const r = el.getBoundingClientRect(), tile = el.closest('.tile'), t = tile && tile.getBoundingClientRect();
      return r.width && (r.right > vw + 0.5 || (t && r.right > t.right + 0.5))
        ? `${el.tagName.toLowerCase()}.${[...el.classList].join('.')} ${Math.round(r.right)}` : null; })
    .filter(Boolean); })()"""
# The right edge of the text of the note about the recordings left out, line by line, against its paragraph's.
NOTE = """(() => { const p = document.querySelector('#window-notes p'); const range = document.createRange();
  range.selectNodeContents(p); return [Math.max(...[...range.getClientRects()].map(r => r.right)),
  p.getBoundingClientRect().right]; })()"""


@pytest.mark.parametrize("width, height", WIDTHS)
def test_the_report_keeps_to_the_width_of_the_screen(chrome, tmp_path, width, height):
    tab = opened(chrome, tmp_path, a_launch(4529.0, 4500.0), width, height)
    try:
        check("the page is as wide as the screen and no wider",
              tab.eval("document.documentElement.scrollWidth") == width, tab.eval("document.documentElement.scrollWidth"))
        check("nothing runs past its tile", tab.eval(PAST) == [], tab.eval(PAST))
        text, box = tab.eval(NOTE)
        check("the long package name breaks inside the note", text <= box + 0.5, (text, box))
        well, tile = tab.eval("[document.querySelector('.mt').getBoundingClientRect().right, "
                              "document.querySelector('.tile.launch').getBoundingClientRect().right]")
        check("the main thread's well is inside its tile", well < tile, (well, tile))
    finally:
        tab.close()


def test_at_a_phones_width_the_states_are_named_by_the_key_alone(chrome, tmp_path):
    tab = opened(chrome, tmp_path, a_launch(4529.0, 4500.0), 375, 812)
    try:
        widths = tab.eval("[...document.querySelectorAll('.seg i')].map(i => [i.scrollWidth, i.clientWidth])")
        check("no name is cut inside the bar", all(inner <= shown for inner, shown in widths), widths)
        key = tab.eval("[...document.querySelectorAll('.seg-k li')].map(li => li.textContent.replace(/\\s+/g, ' ').trim())")
        # To the head's digits, two where 4.53 s would read as its limit of 4.5 s (`kit.one_unit`).
        check("the key under it has all four, whole", key == [
            "working 2.13 s 47%", "asleep or idle 1.13 s 25%", "waiting for a free core 0.23 s 5%",
            "held up in the system 1.00 s 22%"], key)
    finally:
        tab.close()


@pytest.mark.parametrize("width", [700, 1024, 1440])
def test_where_the_bar_names_its_states_no_name_is_cut(chrome, tmp_path, width):
    """#1167: a name went inside any segment of 14% or more, and "asleep or
    idle · 1.1 s" was cut to "asleep or i" where the segment was narrower
    than it. From 700 px, the narrowest width that shows names inside the
    bar, each name written there is whole."""
    rep = a_launch(4529.0, 4500.0)
    rep["window"]["main_thread"] |= {"on_cpu": 1400.0, "sleeping": 1500.0, "in_kernel": 1402.0}
    tab = opened(chrome, tmp_path, rep, width, 900)
    try:
        widths = tab.eval("[...document.querySelectorAll('.seg i')].filter(i => i.textContent)"
                          ".map(i => [i.textContent, i.scrollWidth, i.clientWidth])")
        check("a name is inside the bar", widths, widths)
        check("and none is cut", all(inner <= shown for _, inner, shown in widths), widths)
    finally:
        tab.close()


# Each segment of the main thread's bar: its state, whether a word is drawn inside it, the word's width and the
# segment's, and the ratio of the word's colour to the segment's, as WCAG counts it. Read once the fonts are in
# and base.js has measured each label against its segment, a frame after: read before that, a label is where
# the server's estimate put it, in the face the browser fell back to.
SEGMENTS = """(async () => {
  await document.fonts.ready;
  await new Promise(r => requestAnimationFrame(() => requestAnimationFrame(r)));
  const rgb = c => { const m = c.match(/^rgba?\\(([^)]*)\\)/), s = c.match(/^color\\(srgb ([^)]*)\\)/);
    return m ? m[1].split(/[ ,]+/).slice(0, 3).map(Number) : s[1].split(' ').slice(0, 3).map(x => Number(x) * 255); };
  const lum = c => { const [r, g, b] = rgb(c).map(v => { v /= 255; return v <= 0.03928 ? v / 12.92 : ((v + 0.055) / 1.055) ** 2.4; });
    return 0.2126 * r + 0.7152 * g + 0.0722 * b; };
  const ratio = (a, b) => { const [x, y] = [lum(a), lum(b)].sort((p, q) => q - p); return (x + 0.05) / (y + 0.05); };
  return [...document.querySelectorAll('.seg i')].map(i => { const st = getComputedStyle(i);
    return [i.className.split(' ')[0], Boolean(i.textContent) && parseFloat(st.fontSize) > 0, i.scrollWidth, i.clientWidth,
            ratio(st.color, st.backgroundColor)]; });
})()"""


@pytest.mark.parametrize("width", [700, 1280])
@pytest.mark.parametrize("theme", ["light", "dark", "dark by the switch"])
def test_a_segment_writes_its_label_only_where_it_fits_and_reads(chrome, tmp_path, width, theme):
    """#1555: a state's label went inside its segment by a rule of its own
    state's, and "waiting for a free core" got none in either theme. One rule
    for every segment now: the label is inside where it fits there whole and
    reads at 4.5:1 in the theme the page is in; elsewhere the key and the
    tip name it. Over a launch of all four states: two wide enough for their
    labels, one too narrow for its own, and one very narrow."""
    rep = a_launch(5000.0, 4500.0)
    rep["window"]["main_thread"] = {"on_cpu": 900.0, "sleeping": 1700.0, "waiting_for_cpu": 2300.0,
                                    "in_kernel": 100.0, "window_ms": 5000.0}
    tab = opened(chrome, tmp_path, rep, width, 900, dark=theme == "dark")
    try:
        if theme == "dark by the switch":
            tab.eval("document.documentElement.dataset.theme = 'dark'")
        segs = tab.eval(SEGMENTS)
        check("the bar draws the four states", [s[0] for s in segs] == ["s-on", "s-sleep", "s-wait", "s-kernel"], segs)
        drawn = [s for s in segs if s[1]]
        check("every label drawn inside fits its segment", all(inner <= shown for _, _, inner, shown, _ in drawn), drawn)
        check("and reads at 4.5:1 or more on it", all(r >= 4.5 for *_, r in drawn), drawn)
        check("the narrow segment has none", not segs[3][1], segs[3])
        check("the wide ones have theirs, the wait step's in the dark too (#1573), and the working one's, which the "
              "browser finds room for though the server's guess left it out (#1572)",
              [s[0] for s in drawn] == ["s-on", "s-sleep", "s-wait"], segs)
    finally:
        tab.close()


# Each segment of the bar: its state, whether its label is drawn, whether the label overflows it, whether the
# segment has room for its label as the label's own face sets it, and its contrast there.
ROOM = """(async () => {
  await document.fonts.ready;
  await new Promise(r => requestAnimationFrame(() => requestAnimationFrame(r)));
  const pen = document.createElement('canvas').getContext('2d');
  const rgb = c => { const m = c.match(/^rgba?\\(([^)]*)\\)/), s = c.match(/^color\\(srgb ([^)]*)\\)/);
    return m ? m[1].split(/[ ,]+/).slice(0, 3).map(Number) : s[1].split(' ').slice(0, 3).map(x => Number(x) * 255); };
  const lum = c => { const [r, g, b] = rgb(c).map(v => { v /= 255; return v <= 0.03928 ? v / 12.92 : ((v + 0.055) / 1.055) ** 2.4; });
    return 0.2126 * r + 0.7152 * g + 0.0722 * b; };
  const ratio = (a, b) => { const [x, y] = [lum(a), lum(b)].sort((p, q) => q - p); return (x + 0.05) / (y + 0.05); };
  const face = getComputedStyle(document.querySelector('.seg-k li'));
  return [...document.querySelectorAll('.seg i')].map(i => { const st = getComputedStyle(i);
    pen.font = `500 14px ${face.fontFamily}`;
    const need = pen.measureText(i.textContent || i.dataset.tip.split('\\n')[0]).width + 24;
    return [i.className.split(' ')[0], Boolean(i.textContent) && parseFloat(st.fontSize) > 0, i.scrollWidth > i.clientWidth,
            i.getBoundingClientRect().width >= need + 2, ratio(st.color, st.backgroundColor)]; });
})()"""


@pytest.mark.parametrize("width", [1280, 390])
@pytest.mark.parametrize("lang", ["en", "ru"])
def test_the_browser_draws_a_label_wherever_it_fits(chrome, tmp_path, width, lang):
    """#1572: whether a label fits was guessed on the server for the
    narrowest bar, so at 1280 px "working · 0.9 s" was left out of a segment
    with room for it. The browser measures each segment at the width it has:
    at 1280 px every segment with room for its label, and a word that reads
    there, has it; at 390 px no label runs past its segment."""
    from echolot.pages import i18n
    rep = a_launch(5000.0, 4500.0)
    rep["window"]["main_thread"] = {"on_cpu": 900.0, "sleeping": 1700.0, "waiting_for_cpu": 2300.0,
                                    "in_kernel": 100.0, "window_ms": 5000.0}
    with i18n.use(lang):
        tab = opened(chrome, tmp_path, rep, width, 900)
    try:
        segs = tab.eval(ROOM)
        check("no label runs past its segment", not [s for s in segs if s[1] and s[2]], segs)
        if width > 700:
            missing = [s for s in segs if s[3] and s[4] >= 4.5 and not s[1]]
            check("every segment with room for its label, where it reads, has it", not missing, segs)
            check("the working one's among them, which the server's guess left out",
                  next(s for s in segs if s[0] == "s-on")[1], segs)
    finally:
        tab.close()


@pytest.mark.parametrize("lang", ["en", "ru"])
def test_a_short_command_keeps_to_one_line_in_its_pill(chrome, tmp_path, lang):
    """#1571: at 390 px the missed-end banner's More broke `echolot probe`
    inside its pill, across two lines, where it read as two words. A pill of
    up to 30 characters keeps to one line; a longer one may wrap, and
    nothing runs past the screen."""
    from echolot.pages import i18n
    rep = make([], duration=4529.0, budget=4500.0, runs=3)
    rep["window"]["start_anchor"] = {"glob": "bindApplication", "matches": 1}
    rep["window"]["end_anchor"] = {"glob": "com.example.app.feature.checkout.ui.StoreRepository#onFirstFrameDrawn",
                                   "matches": 0, "missed": "3/3"}
    rep = plain.annotate(rep)
    with i18n.use(lang):
        tab = opened(chrome, tmp_path, rep, 390, 812)
    try:
        tab.eval("document.querySelector('#window-warning details').open = true")
        pills = tab.eval("[...document.querySelectorAll('#window-warning code')]"
                         ".map(c => [c.textContent, c.getClientRects().length])")
        probe = [lines for said, lines in pills if said == "echolot probe"]
        check("the banner names `echolot probe`", probe, pills)
        check("on one line", probe == [1], pills)
        check("the long name may wrap, and does at this width",
              any(lines > 1 for said, lines in pills if len(said) > 30), pills)
        check("the page is as wide as the screen and no wider",
              tab.eval("document.documentElement.scrollWidth") == 390, tab.eval("document.documentElement.scrollWidth"))
        check("nothing runs past its tile", tab.eval(PAST) == [], tab.eval(PAST))
    finally:
        tab.close()


# For each pill a mark follows, its right edge, where the mark starts, and its right padding.
MARKED = """[...document.querySelectorAll('main code.in-r')].map(c => { const t = c.nextSibling;
  if (!t || t.nodeType !== 3) return null; const r = document.createRange(); r.setStart(t, 0); r.setEnd(t, 1);
  return [c.textContent, t.textContent[0], r.getBoundingClientRect().left - c.getBoundingClientRect().right,
          getComputedStyle(c).paddingRight]; }).filter(Boolean)"""


@pytest.mark.parametrize("lang", ["en", "ru"])
@pytest.mark.parametrize("dark", [False, True], ids=["light", "dark"])
def test_a_pill_sits_against_the_mark_after_it(chrome, tmp_path, lang, dark):
    """#1617: the heaviest piece's sentence read "`waitWhileAllocatingLocked` :
    180 мс", the pill's right padding a gap before the colon."""
    from echolot.pages import i18n
    from tests.test_report_page import entry, row
    rep = plain.annotate(make([entry("main_thread_block", [row("waitWhileAllocatingLocked", 180.0, self_ms=180.0),
                                                           row("inflate", 120.0, self_ms=120.0)])]))
    with i18n.use(lang):
        tab = opened(chrome, tmp_path, rep, 1024, 800, dark=dark)
    try:
        pills = tab.eval(MARKED)
        check("the sentence's name has a colon after it", any(name == "waitWhileAllocatingLocked" and mark == ":"
                                                              for name, mark, *_ in pills), pills)
        check("each sits against its mark, with no right padding",
              all(gap < 0.5 and pad == "0px" for *_, gap, pad in pills), pills)
    finally:
        tab.close()


@pytest.mark.parametrize("lang", ["en", "ru"])
def test_at_a_phones_width_the_flag_stays_inside_its_tile(chrome, tmp_path, lang):
    """#1580: at 390 px a check's Flag button is its flag alone, and its two
    words, hidden there, still had boxes as wide as "Отметить" that reached
    past the tile, in Russian past the screen. Hidden words take no box: the
    flag and everything of it stays inside its tile."""
    from echolot.pages import i18n
    from tests.test_report_page import known
    with i18n.use(lang):
        tab = opened(chrome, tmp_path, plain.annotate(known()), 390, 812)
    try:
        ticks = tab.eval("[...document.querySelectorAll('.tick')].map(t => { const r = t.getBoundingClientRect(), "
                         "tile = t.closest('.tile').getBoundingClientRect(); return [r.right, tile.right]; })")
        check("the report has check tiles with a flag", ticks, ticks)
        check("each flag inside its tile", all(right <= edge for right, edge in ticks), ticks)
        past = [p for p in tab.eval(PAST) if p.startswith(("label.tick", "span.off", "span.on", "span.tick"))]
        check("nothing of a flag runs past its tile", not past, past)
        check("the page is as wide as the screen and no wider",
              tab.eval("document.documentElement.scrollWidth") == 390, tab.eval("document.documentElement.scrollWidth"))
        check("the flag's name is still its box's", all(tab.eval(
            "[...document.querySelectorAll('.tick input')].map(i => Boolean(i.getAttribute('aria-label')))")))
    finally:
        tab.close()


# The two labels of the limit's bar, and the bar: where each starts and ends on the screen.
LABELS = """[...document.querySelectorAll('.lim-k span')].map(s => { const r = s.getBoundingClientRect();
  return [s.textContent, r.left, r.right, r.top, r.bottom]; }).concat([(b => [b.left, b.right])(
  document.querySelector('.lim-bar').getBoundingClientRect())])"""


@pytest.mark.parametrize("width, height", WIDTHS)
@pytest.mark.parametrize("window_ms, budget_ms", [(4425.0, 4500.0), (4529.0, 4500.0), (1200.0, 4500.0),
                                                  (4500.0, 900.0)])
def test_the_limits_labels_never_meet_and_stay_by_the_bar(chrome, tmp_path, width, height, window_ms, budget_ms):
    tab = opened(chrome, tmp_path, a_launch(window_ms, budget_ms), width, height)
    try:
        (first, *one), (second, *two), (left, right) = tab.eval(LABELS)
        check("the limit's label, then the launch's", first.startswith("limit ") and second.startswith("launch "),
              (first, second))
        check("on lines of their own: one above the other", one[3] <= two[2], (one, two))
        check("and neither runs past the bar's ends", all(left - 0.5 <= x <= right + 0.5 for x in one[:2] + two[:2]),
              (one, two, left, right))
    finally:
        tab.close()
