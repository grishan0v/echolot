"""The pages say what was measured in plain words, not "window" (#1546, #1560).

`report.md` says the window: the stretch of a recording echolot measures. The
pages avoid the word. Where a page shows what the file notes of the window, it
says these notes in its own words, from its catalogs, in English and in
Russian: the recordings that gave nothing to measure, repeats several-fold
apart, a start or end mark that matched only before the start, missed in some
repeats, was not found, never ended or closed on a trampoline, a scenario
with no marks, a main thread already blocked when the measurement began, ends
the recording lost, boot receivers, repeats that ended two ways, launches
that ended elsewhere or had not ended, first launches since an install and
repeats that started apart. The file keeps its words.
"""

from __future__ import annotations

import re
import sys
from html.parser import HTMLParser
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from echolot import launch as launch_mod  # noqa: E402
from echolot import plain  # noqa: E402
from echolot import report as report_mod  # noqa: E402
from echolot.pages import i18n, kit, report_page, start_page  # noqa: E402
from tests.support import check  # noqa: E402
from tests.test_report_page import make  # noqa: E402
from tests.test_ui import Adb, Project, get, site_of  # noqa: E402

WINDOW = re.compile(r"\bwindows?\b|окн[оаеуы]", re.I)
MARKS = {"start_anchor": {"glob": "feedOpen", "matches": 5}, "end_anchor": {"glob": "feedShown", "matches": 5}}


def _anchored(**window) -> dict:
    return {**MARKS, **window}


TRACES = {"traces": ["t0", "t1", "t2", "t3", "t4"]}
LOST = {"slices": 2, "names": ["Choreographer#doFrame"], "states": 1, "runs": "2/5"}

# Each note the pages say in their own words, by the window and the report's
# keys that make the file write it.
CASES = {
    "left out": ({}, {"no_window": [{"trace": "t3.perfetto-trace", "said":
                                     "no launch of com.example.app in trace t3.perfetto-trace"}],
                      "traces": ["t0", "t1", "t2", "t3"]}),
    "apart, launches": ({"defined_by": launch_mod.LAUNCH, "duration_ms_min": 900.0, "duration_ms_max": 3800.0}, {}),
    "apart, marks": (_anchored(duration_ms_min=900.0, duration_ms_max=3800.0), {}),
    "end mark only before the start": (_anchored(end_anchor={"glob": "feedShown", "matches": 0, "before_start": 2}), {}),
    "end mark missed in some": (_anchored(end_anchor={"glob": "feedShown", "matches": 3, "missed": "2/5"}), {}),
    "start mark not found": (_anchored(start_anchor={"glob": "feedOpen", "matches": 0, "near": ["feedOpened"]}), {}),
    "end mark never ended": (_anchored(end_anchor={"glob": "feedShown", "matches": 5, "unfinished": True}), {}),
    "blocked, launch": ({"defined_by": launch_mod.LAUNCH, "opened_inside": {
        "material": True, "state": "S", "total_ms": 412.0, "before_ms": 300.0}}, {}),
    "blocked, marks": (_anchored(opened_inside={"material": True, "state": "D", "total_ms": 412.0, "before_ms": 300.0}), {}),
    "drawn in some": ({"defined_by": "launch and launch+reportFullyDrawn",
                       "defined_by_runs": {launch_mod.LAUNCH: "2/5", launch_mod.FULLY_DRAWN: "3/5"}}, {}),
    "ended two ways": ({"defined_by": f"{launch_mod.HANDOVER} and {launch_mod.LAUNCH}",
                       "defined_by_runs": {launch_mod.HANDOVER: "1/5", launch_mod.LAUNCH: "4/5"}}, {}),
    "no marks": ({"start_anchor": None, "end_anchor": None}, {}),
    "no start mark": ({"start_anchor": None, "end_anchor": MARKS["end_anchor"]}, {}),
    "no end mark": ({"start_anchor": MARKS["start_anchor"], "end_anchor": None}, {}),
    "end mark on a trampoline": (_anchored(end_anchor={"glob": "feedShown", "matches": 5, "trampoline": {
        "from": "SplashActivity", "to": "MainActivity", "frame_ms": 412.0, "next_ms": 1310.0, "runs": 5}}), {}),
    "lost ends": ({"lost_ends": LOST}, {}),
    "a thread died": ({"lost_ends": {"died": 1, "died_names": ["Choreographer#doFrame"], "died_with": "process",
                                     "runs": "5/5"}}, {}),
    "boot receiver": ({"boot_receivers": [{"name": "com.example.app.BootReceiver", "ms": 84.0, "ms_min": 61.0,
                                           "ms_max": 102.0, "runs": "3/5"}]}, {}),
    "ended elsewhere": ({}, TRACES | {"ended_elsewhere": [
        {"trace": "t3.perfetto-trace", "repeat": 3, "activity": "LoginActivity", "others": "MainActivity"}]}),
    "unfinished": ({}, TRACES | {"unfinished": [{"trace": "t3.perfetto-trace"}, {"trace": "t4.perfetto-trace"}]}),
    "first since install": ({}, TRACES | {"first_since_install": [
        {"trace": "t0.perfetto-trace", "repeat": 1, "installed_at": "10:02:11", "window_ms": 2100.0}]}),
    "started apart": ({}, TRACES | {"app_at_start": {
        "apart": [{"trace": "t3.perfetto-trace", "repeat": 3, "state": "resumed", "activity": ".MainActivity",
                   "window_ms": 640.0}],
        "most": {"repeats": 4, "state": "stopped"}}}),
}
UNMARKED = re.compile(r"^(no marks|no (start|end) mark|lost ends|a thread died|first since install)$")


def _report(window: dict, top: dict) -> dict:
    rep = make([], duration=1300.0, runs=5)
    rep["window"] |= window
    rep |= top
    return plain.annotate(rep)


class _Shown(HTMLParser):
    """The words a reader sees: no script or style, no code, and not the
    embedded `report.md`, which is the file in its own words."""

    def __init__(self) -> None:
        super().__init__()
        self.skip: list[str] = []
        self.words: list[str] = []

    def handle_starttag(self, tag: str, attrs: list) -> None:
        cls = dict(attrs).get("class") or ""
        if self.skip or tag in ("script", "style", "code") or (tag == "div" and "md" in cls.split()):
            self.skip.append(tag)

    def handle_endtag(self, tag: str) -> None:
        if self.skip and self.skip[-1] == tag:
            self.skip.pop()

    def handle_data(self, data: str) -> None:
        if not self.skip and data.strip():
            self.words.append(data.strip())


def _plain(text: str) -> str:
    """A note without its backticked names, keys and commands, its spaces one."""
    return re.sub(r"\s+", " ", re.sub(r"`[^`]*`", "", text))


def _shown(html: str) -> list[str]:
    reader = _Shown()
    reader.feed(html)
    return reader.words


@pytest.mark.parametrize("code", ["en", "ru"])
@pytest.mark.parametrize("case", list(CASES))
def test_a_note_on_what_was_measured_is_said_without_the_window(case, code):
    window, top = CASES[case]
    rep = _report(window, top)
    written = report_mod.to_markdown(rep)
    check("report.md says it with its window, as it did", WINDOW.search(written), written[:600])
    plain_ = report_page.window_notes(_report({}, {}))
    with i18n.use(code):
        notes = report_page.window_notes(rep)
        page = report_page.render(rep)
        card = start_page._warned({"notes": notes, "verdict": {}}, "notes-0")
    new = [n for n in notes if n not in plain_]
    warning = not UNMARKED.match(case)
    check("the page has the note, a warning where the file warns",
          len(new) == 1 and new[0].startswith("⚠️") == warning, notes)
    check("in no note the window, but in a backticked key", not [n for n in notes if WINDOW.search(_plain(n))], notes)
    if code == "ru":
        check("and in Russian", re.search(r"[а-яё]{4}", new[0]), new[0])
        english = report_page.window_notes(rep)
        check("not the English line", not set(notes) & set(english) - set(plain_), (notes, english))
    tiles = "".join(re.findall(r'<div class="tile warn lv-(?:yellow|grey)" id="window-(?:notes|said)".*?</div></div>',
                               page, re.S))
    # Where the red banner says the anchor missed, it stands for the note, and its More adds to it (#1554).
    more = "".join(re.findall(r'id="window-warning".*?<div class="tg-b">(.*?)</div></details>', page, re.S))
    said = _plain(new[0].removeprefix("⚠️ "))[:24].strip(" ,:(")
    for name, html in (("the report's notes", tiles + more), ("the start page's drawer", card)):
        words = _plain(" ".join(_shown(html)))
        check(f"{name} carry it", said.replace(" ", "") in words.replace(" ", "")
              or (name == "the report's notes" and _shown(more)), (said, words))
        check(f"{name} say no window", not WINDOW.search(words), words)


ONE = {"traces": ["t0", "t1", "t2"], "runs": 3}
ALONE = {"trace": "t0.perfetto-trace", "repeat": 1}
IN_UNIT = [  # a note's times as the page says them, under a head of 1.3 s (#1566)
    ({}, ONE | {"first_since_install": [ALONE | {"installed_at": "10:02:11", "window_ms": 2100.0}]},
     "Its time is 2.1 s against the set's median of 1.3 s.", "Его время 2,1 с при медиане 1,3 с."),
    ({"start_anchor": {"glob": "feedOpen", "matches": 1}, "end_anchor": {
        "glob": "feedShown", "matches": 1, "trampoline": {"from": "SplashActivity", "to": "MainActivity",
                                                          "frame_ms": 412.0, "next_ms": 1310.0}}}, {},
     "at 412 ms, and the app went on by itself to `MainActivity` at 1.3 s",
     "в 412 мс, а приложение само перешло к `MainActivity` в 1,3 с"),
    ({"boot_receivers": [{"name": "com.example.app.BootReceiver", "ms": 84.0, "ms_min": 80.0, "ms_max": 96.0,
                          "runs": "1/1"}]}, {},
     "`com.example.app.BootReceiver` 84 ms (80–96 ms).", "`com.example.app.BootReceiver` 84 мс (80–96 мс)."),
    ({"lost_ends": {"slices": 2, "states": 1, "died": 1, "died_with": "process", "runs": "1/1"}}, {},
     "In the recording, the process died with 1 slice still open. echolot takes it to have ended where its thread "
     "died, not to have run on to the end of the measurement, and `main_thread_outlier` does not count it.",
     "В записи процесс умер, пока не кончилось 1 событие. echolot считает, что оно кончилось там, где умер его поток, "
     "а не шло до конца измерения, и `main_thread_outlier` его не учитывает."),
    ({}, ONE | {"unfinished": [ALONE]}, "Its launch had not drawn its first frame when the recording stopped",
     "в ней запуск ещё не нарисовал первый кадр, когда запись остановилась"),
    ({}, ONE | {"ended_elsewhere": [ALONE | {"activity": "LoginActivity", "others": "MainActivity"}]},
     "(the screen it was left on last time, a login, an onboarding)",
     "(экран, на котором его оставили в прошлый раз, вход, онбординг)"),
]


@pytest.mark.parametrize("window, top, en, ru", IN_UNIT)
def test_a_note_says_its_times_in_the_pages_unit_and_one_recording_as_the_recording(window, top, en, ru):
    """Under a head of 1.3 s a note says "2.1 s against the set's median of
    1.3 s", not "2,100 ms", and a time under a second as the checks' cards
    do, "84 ms", not "0.1 s"; with one recording, "in the recording", not
    "in each of the 1 recording"."""
    report = {"window": {"duration_ms": 1300.0, **window}, **top}
    for code, words in (("en", en), ("ru", ru)):
        with i18n.use(code):
            said = " ".join(report_page.window_notes(report)).replace("\u00a0", " ")
        check(f"{code} says it so", words in said, said)
        check(f"{code} says no thousands of ms", not re.search(r"\d[ ,]\d{3} (ms|мс)", said), said)
        check(f"{code} says no part of a second", not re.search(r"\b0[.,]\d+ (s|с)\b", said), said)
        check(f"{code} counts no single recording", not re.search(r"\b1 (recording|repeat)\b|1 (записи|повтора)", said), said)


def test_a_name_before_its_s_or_alone_in_brackets_has_no_pill():
    """"`SplashActivity`'s frame" and "(`t3.perfetto-trace`)": a pill's
    padding there reads as a space, so the name is `in-p` (#1566)."""
    said = kit.prose("on `SplashActivity`'s frame, repeat 3 (`t3.perfetto-trace`), `a` and `b`")
    check("before 's", '<code class="in-p">SplashActivity</code>\'s' in said.replace("&#x27;", "'"), said)
    check("alone in brackets", re.search(r'\(<code class="in-p[^"]*">t3\.perfetto-trace</code>\)', said), said)
    check("and a pill elsewhere", "<code>a</code> and <code>b</code>" in said, said)


def test_a_name_before_a_colon_full_stop_comma_or_semicolon_has_no_right_padding():
    """#1617: "`waitWhileAllocatingLocked` : 180 мс" and "…timed out
    (fixture) .": a pill's right padding before a mark reads as a space, so
    the name before one is `in-r`, which `base.css` draws without it."""
    said = kit.prose("`a`: one, `b`. Two `c`, three `d`; four (`e`). `f` and `g`")
    for name in "abcd":
        check(f"{name} before its mark", re.search(rf'<code class="in-r[^"]*">{name}</code>[:.,;]', said), said)
    check("alone in brackets it stays in-p", '(<code class="in-p">e</code>).' in said, said)
    check("and a pill elsewhere", "<code>f</code> and <code>g</code>" in said, said)
    css = (Path(kit.__file__).parent / "base.css").read_text(encoding="utf-8")
    check("the page draws in-r without its right padding", re.search(r"code\.in-r\s*\{\s*padding-right:\s*0", css), css[:0])


MEASURED = re.compile(r"^(report\.note\.|report\.tech\.|report\.the_window$|elsewhere\.window|cmp\.rule\.tail\.)")


@pytest.mark.parametrize("code", ["en", "ru"])
def test_the_catalogs_say_what_was_measured_without_the_window(code):
    """The messages of the notes, the tiles' titles, the far-off report's
    scenario and compare's rule name no window outside a backticked key."""
    said = {k: _plain(str(v)) for k, v in i18n.catalog(code).items() if MEASURED.match(k)}
    check("there are such messages", len(said) > 40, sorted(said))
    check("none names the window", not [k for k, v in said.items() if WINDOW.search(v)],
          [k for k, v in said.items() if WINDOW.search(v)])
    check("and none says the measuring", not [k for k, v in said.items() if "measuring" in v],
          [k for k, v in said.items() if "measuring" in v])


@pytest.mark.parametrize("code", ["en", "ru"])
def test_the_fixtures_pages_say_no_window_outside_the_config_key(tmp_path, monkeypatch, code):
    monkeypatch.chdir(tmp_path)
    Adb(monkeypatch)
    site = site_of(Project(tmp_path).ready().traces().report())
    for name, path in (("start", ""), ("report", "report")):
        words = [w for w in _shown(get(site, path, **{"Accept-Language": code}).body) if WINDOW.search(w)]
        check(f"{name}: no window in what the page says, but in the config's key and the file", not words, words)
