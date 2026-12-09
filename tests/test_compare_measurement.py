"""The compare page says "measurement" where the report says "window" (#1635).

A report keeps its English as it is: the files it wrote before are read by
that text, "The window changed: …" over a verdict whose anchors changed, and
"The app drew no frames in the window, …" for a side with no frames. The page
says both through its catalogs: in English "The measurement changed: …" and
"… drew no frames during the measurement …", in Russian «Отрезок изменился».
"""

from __future__ import annotations

import html
import json
import re
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from echolot import moves, plain  # noqa: E402
from echolot import report as report_mod  # noqa: E402
from echolot.pages import compare_page, i18n, start_page  # noqa: E402
from tests.support import check  # noqa: E402
from tests.test_compare_page import comparison  # noqa: E402
from tests.test_moves import entry  # noqa: E402
from tests.test_moves_frames import drag  # noqa: E402
from tests.test_report_page import read  # noqa: E402
from tests.test_moves_anchor import LONG, SHORT, _side  # noqa: E402
from tests.test_moves_none_drawn import _drawn_and_none  # noqa: E402


def _anchors() -> dict:
    """A launch whose end anchor changed in the config, and moved with it."""
    return comparison(_side(SHORT, "Choreographer#doFrame*", "aaaa"), _side(LONG, "traversal", "bbbb"))


def _none() -> dict:
    """A journey to the end of the recording whose after side drew none of
    the app's frames."""
    return comparison(*_drawn_and_none())


def _pages(code: str, served: bool) -> str:
    """Both comparisons' pages in `code`, as a reader sees them, one after
    the other: drawn from the comparison, or served from its file."""
    out = []
    for cmp in (_anchors(), _none()):
        data = json.loads(report_mod.to_json(cmp)) if served else cmp
        with i18n.use(code):
            out.append(_shown(compare_page.render(data)))
    return "\n".join(out)


def _shown(page: str) -> str:
    """What a reader sees of the page: its text, without the full technical
    comparison, which is `compare`'s own table and says it in its words."""
    page = re.sub(r"<(script|style)[^>]*>.*?</\1>", "", page, flags=re.S)
    page = re.sub(r'<div class="md">.*?</div>\s*</details>', "", page, flags=re.S)
    return html.unescape(re.sub(r"<[^>]+>", " ", page))


def test_the_report_keeps_its_english() -> None:
    check("the headline", _anchors()["plain"]["verdict"]["headline"].startswith("The window changed: "),
          _anchors()["plain"]["verdict"])
    texts = [c["text"] for c in _none()["plain"]["checks"]]
    check("the check's sentence", any(plain.NONE_DRAWN[1:] in text for text in texts), texts)


@pytest.mark.parametrize("served", [False, True], ids=["drawn", "served"])
def test_the_english_page_names_no_window(served: bool) -> None:
    shown = _pages("en", served)
    check("no window on the English page", "window" not in shown.lower(),
          [line for line in shown.split("\n") if "window" in line.lower()])
    check("the headline names no anchor: the sentence and the note do", "The measurement changed The launch" in
          " ".join(shown.split()), shown)
    for said in ("The measurement changed",
                 "The measurement is not the same on the two sides",
                 "the config changed the measurement's end anchor",
                 "After, the app drew no frames during the measurement, so there was nothing to judge."):
        check(f"it says {said!r}", said in " ".join(shown.split()), shown)


@pytest.mark.parametrize("served", [False, True], ids=["drawn", "served"])
def test_the_russian_page_says_the_old_english_in_russian(served: bool) -> None:
    shown = " ".join(_pages("ru", served).split())
    check("no window, in either language, and one word for it", "window" not in shown.lower()
          and "окн" not in shown and "трез" not in shown, shown)
    for said in ("Измерение изменилось", "Измерение на двух сторонах не одно и то же",
                 "в конфиге изменилась метка конца измерения ( Choreographer#doFrame* → traversal )",
                 "После приложение не нарисовало ни одного кадра, так что судить было не о чем."):
        check(f"it says {said!r}", said in shown, shown)


def test_a_text_the_page_does_not_know_stays_the_reports() -> None:
    with i18n.use("en"):
        check("English, word for word", compare_page.measurement("The window of time.") == "The window of time.")
        check("said", compare_page.measurement("The window changed: x") == "The measurement changed: x")
        check("not a text", compare_page.measurement(None) is None)
    with i18n.use("ru"):
        check("another language says it through its catalog", compare_page.measurement(
            "The window changed: x") == "The window changed: x")


def _late() -> dict:
    """A journey to the end of the recording judged by its late frames."""
    jank = entry("frame_jank")
    sides = [drag((640, 650, 660), late) for late in ((2, 3, 2), (60, 70, 65))]
    for rep in sides:
        rep["detectors"] = [jank]
    return comparison(*(plain.annotate(rep) for rep in sides))


@pytest.mark.parametrize("make, said", [
    (_none, "Измерение идёт до конца записи, поэтому его длина может быть длиной записи, а не приложения."),
    (_late, "Измерение идёт до конца записи, поэтому его длина — это длина записи, а не приложения.")],
    ids=["none drawn", "late frames"])
def test_the_russian_verdict_says_its_length_is_the_recordings_as_the_english_does(make, said: str) -> None:
    cmp = make()
    check("the English says it", "runs to the end of the recording" in cmp["plain"]["verdict"]["text"],
          cmp["plain"]["verdict"])
    for data in (cmp, json.loads(report_mod.to_json(cmp))):
        with i18n.use("ru"):
            text = read(compare_page.render(data)).one("article", "cmp-h").all("p")[0].text
        check("the Russian says it once, before how many were measured",
              text.count(said) == 1 and text.index(said) < text.index("Замеры"), text)


def test_a_verdict_to_its_anchor_says_no_such_thing() -> None:
    with i18n.use("ru"):
        text = read(compare_page.render(_anchors())).one("article", "cmp-h").all("p")[0].text
    check("nothing of the recording's length", "до конца записи" not in text, text)


CARD = {"en": "It was compared with the report before it. The measurement changed, so no move here is called a "
                "change. Measured on 5 launches before and 5 after.",
         "ru": "Этот отчёт сравнили с предыдущим. Измерение изменилось, поэтому ни один сдвиг здесь не назван "
               "изменением. Замеры: 5 до и 5 после."}


def _card(code: str) -> str:
    """The start page's Check card's line of a comparison whose anchors
    changed (`moves.said_line`), as a reader sees it in `code`."""
    line = moves.said_line(_anchors()["plain"], seconds=True)
    with i18n.use(code):
        run = {"compare": i18n.localised(line), "compared": "reading", "compared_of": None, "against": None}
        shown = html.unescape(re.sub(r"<[^>]+>", "", start_page._compared(run, lambda *a, **k: "/t/after")))
    return " ".join(shown.replace("\u00a0", " ").split())


@pytest.mark.parametrize("code", ["en", "ru"])
def test_the_check_card_says_the_changed_measurement_once(code: str) -> None:
    """#1635, #1642: the card says the measurement changed once, and what
    follows from it, the same in both languages; the anchors, the sentence
    and the advice are the comparison's page's."""
    shown = _card(code)
    check("the same line in both languages", shown.startswith(CARD[code]), shown)
    check("the change said once, and no window",
          shown.lower().count("measurement") + shown.lower().count("измерение") == 1
          and "window" not in shown.lower() and "окн" not in shown, shown)
    check("no anchor", "traversal" not in shown and "doFrame" not in shown, shown)


@pytest.mark.parametrize("served", [False, True], ids=["drawn", "served"])
def test_the_english_page_names_the_anchors_once_in_the_note(served: bool) -> None:
    """#1642: the note under the verdict names the anchors that changed; the
    headline and the sentence do not."""
    cmp = _anchors()
    data = json.loads(report_mod.to_json(cmp)) if served else cmp
    with i18n.use("en"):
        shown = " ".join(_shown(compare_page.render(data)).split())
    check("once", shown.count("Choreographer#doFrame*") == 1, shown)
    check("in the note", "the config changed the measurement's end anchor Choreographer#doFrame* → traversal"
          in shown, shown)
    check("and the sentence keeps the rest", "The measurement is not the same on the two sides, so the two reports "
          "measure different stretches" in shown and "with the new anchor on both sides" in shown, shown)
