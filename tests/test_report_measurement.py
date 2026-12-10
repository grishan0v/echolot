"""The pages say "measurement" where a report says "window" (#1801).

A report keeps its English, and the CLI says it: "after the first frame the
window closes on", "before the window by 12.0 ms". The pages call that
stretch a measurement, «измерение» (#1635, #1788), and the report's own
sentences still said "window" on the English pages: `en.json` held each to
the letter, as a page reads a report back by that English. `en.json` says
the pages' words now and keeps the report's English of each under `@was`
(`i18n.was`): a page reads a report back by it, the ones written before
included, and says the message, in English too.
"""

from __future__ import annotations

import copy
import html
import json
import re
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from echolot import needs, plain  # noqa: E402
from echolot.pages import i18n, report_page  # noqa: E402
from echolot.words import Said, joined  # noqa: E402
from tests.support import check  # noqa: E402
from tests.test_ui_language import _without_markdown  # noqa: E402

AFTER_SOME = ("In {some} of the {n} {noun} the app went on working after the first frame the window closes on: "
              "if the screen was not ready at that frame, the wait was longer.")
RU_AFTER_SOME = ("В {some} из {n} {noun} приложение продолжало работать после первого кадра, на котором "
                 "заканчивается измерение: если к этому кадру экран не был готов, ждать пришлось дольше.")


def _went_on(key: str, some: int, n: int, noun: str) -> Said:
    return Said(key, AFTER_SOME.format(some=some, n=n, noun=noun), some=some, n=n,
                drew=Said("plain.verdict.went_on", "went on working"))


# Each sentence the pages word otherwise, as a report says it, how a page
# reads it back, and what the page says in Russian and in English. A text a
# page reads back by its words names the function; a sentence a page reads
# from the report's figures (`plain.said_plain`, `said_verdict`, `timeline`)
# is the `Said` the engine makes, whose English the report keeps.
CASES: dict[str, tuple[str | Said, str, str, str]] = {
    "plain.verdict.after_some.launch": (
        AFTER_SOME.format(some=3, n=5, noun="launches"), "engine",
        RU_AFTER_SOME.format(some=3, n=5, noun="запусков"),
        "In 3 of the 5 launches the app went on working after the first frame the measurement ends on: if the "
        "screen was not ready at that frame, the wait was longer."),
    "plain.verdict.after_some.run": (
        _went_on("plain.verdict.after_some.run", 1, 4, "runs"), "said",
        RU_AFTER_SOME.format(some=1, n=4, noun="прогонов"),
        "In 1 of the 4 runs the app went on working after the first frame the measurement ends on: if the screen "
        "was not ready at that frame, the wait was longer."),
    "plain.verdict.after_some.recording": (
        AFTER_SOME.format(some=2, n=3, noun="recordings"), "engine",
        RU_AFTER_SOME.format(some=2, n=3, noun="записей"),
        "In 2 of the 3 recordings the app went on working after the first frame the measurement ends on: if the "
        "screen was not ready at that frame, the wait was longer."),
    "plain.window.before_start": (
        Said("plain.window.before_start", "The marker where this scenario ends (`end`) comes only before the one "
             "where it starts, so nothing closed the window: the numbers below run to the end of the recording, "
             "not to the end of the scenario. Are the two swapped?", glob="`end`"), "said",
        "Метка, где сценарий заканчивается (`end`), встречается только раньше метки, где он начинается, поэтому "
        "измерение ничто не закончило: числа ниже идут до конца записи, а не до конца сценария. Может быть, метки "
        "перепутаны местами?",
        "The marker where this scenario ends (`end`) comes only before the one where it starts, so nothing ended "
        "the measurement: the numbers below run to the end of the recording, not to the end of the scenario. Are "
        "the two swapped?"),
    "plain.found.unjudged.checked": (
        Said("plain.found.unjudged.checked", "This checked the 24 frames of the app's windows.", n=24), "said",
        "Проверены 24 кадра приложения.", "This checked the app's 24 frames."),
    "needs.process_start": (
        needs.NO_PROCESS_START[:-1] + " (2 of the 5 recordings).", "reason",
        "За время измерения не было старта процесса приложения (`bindApplication`): то, что измеряет эта "
        "проверка, идёт только при старте процесса, на холодном старте, так что ей нечего было читать (2 из 5 "
        "записей).",
        "The measurement holds no start of the app's process (`bindApplication`): what this check measures runs "
        "only as the process starts, on a cold start, so there was nothing for it to read (2 of the 5 "
        "recordings)."),
    "timeline.moment.window": (
        Said("timeline.moment.window", "the scenario window"), "said",
        "измерение сценария", "the scenario's measurement"),
    "cmp.verdict.window_changed": (
        Said("cmp.verdict.window_changed", "The window changed"), "said",
        "Измерение изменилось", "The measurement changed"),
    "cmp.verdict.window_changed_text": (
        Said("cmp.verdict.window_changed_text",
             "The window is not the same on the two sides, so no move here is called a change."), "said",
        "Измерение на двух сторонах не одно и то же, поэтому ни один сдвиг здесь не назван изменением.",
        "The measurement is not the same on the two sides, so no move here is called a change."),
    "cmp.said.unlike_piece.anchors": (
        "Besides the app, one thing differed between the two: the config changed the window's end anchor "
        "`Choreographer#doFrame*` → `traversal`.", "engine",
        "Кроме приложения, между ними отличалось одно: в конфиге изменилась метка конца измерения "
        "(`Choreographer#doFrame*` → `traversal`).",
        "Besides the app, one thing differed between the two: the config changed the measurement's end anchor "
        "`Choreographer#doFrame*` → `traversal`."),
    "caption.anr.before": (
        "before the window by 12.0 ms · 0a1b", "caption", "за 12 мс до измерения · 0a1b",
        "before the measurement by 12.0 ms · 0a1b"),
    "caption.anr.after": (
        "after the window by 195.0 ms", "caption", "через 195 мс после измерения",
        "after the measurement by 195.0 ms"),
    "caption.anr.inside": (
        "inside the window at +40.5 ms · 0a1b", "caption", "внутри измерения, на +41 мс · 0a1b",
        "inside the measurement at +40.5 ms · 0a1b"),
}
READ = {"engine": i18n.engine, "reason": i18n.reason, "caption": lambda text, code: i18n.caption(text, "anr", code),
        "said": i18n.said}


def test_each_sentence_the_pages_word_otherwise_has_a_case():
    check("a case for each key of @was, and no other", set(CASES) == set(i18n.was()), set(CASES) ^ set(i18n.was()))


@pytest.mark.parametrize("key", sorted(CASES))
def test_a_reports_old_english_reads_back_as_its_key(key):
    report, how, ru, en = CASES[key]
    old = i18n.was()[key]
    check("the report's English is @was's", "window" in json.dumps(old) and (
        i18n.english(report) == str(report) if isinstance(report, Said) else True), (old, report))
    check("and en.json's message is the page's, with no window", "window" not in json.dumps(i18n.catalog("en")[key]),
          i18n.catalog("en")[key])
    check("read back and said in Russian", READ[how](report, "ru") == ru, READ[how](report, "ru"))
    said = READ[how](report, "en")
    check("and said in English as the page's message", said == en and "window" not in said, said)


def test_a_sentence_the_pages_word_alike_is_the_engines_own_in_english():
    """The page in English gets the engine's own string where the pages say
    it as the report does, and a sentence with a reworded one in it gets the
    engine's words around the new ones."""
    alike = Said("plain.verdict.went_on", "went on working")
    with i18n.use("en"):
        check("untouched", i18n.said(alike) is alike and i18n.localised([alike])[0] is alike)
        unjudged = CASES["plain.found.unjudged.checked"][0]
        both = joined([unjudged, "The app drew 60 more."])
        check("a joined sentence", i18n.said(both) == "This checked the app's 24 frames. The app drew 60 more.",
              i18n.said(both))
        verdict = Said("cmp.verdict.text", "It went from 1 s to 2 s. The window changed: end anchor a → b.",
                       said=CASES["cmp.verdict.window_changed"][0])
        check("a sentence with its own English keeps it, in the pages' word",
              i18n.said(verdict) == "It went from 1 s to 2 s. The measurement changed: end anchor a → b.",
              i18n.said(verdict))
        check("through a page's view", i18n.localised({"it": [unjudged]}) == {"it": ["This checked the app's 24 "
                                                                                       "frames."]})
        check("a text no sentence of @was is in stays as it is", i18n.engine("The window of time.") ==
              "The window of time." and i18n.reason(needs.NO_PROCESS_START + " Nothing else.") ==
              "The measurement holds no start of the app's process (`bindApplication`): what this check measures "
              "runs only as the process starts, on a cold start, so there was nothing for it to read. Nothing "
              "else.")


def _shown(page: str) -> str:
    """What a reader sees of a report page, but for the report's Markdown and
    the CLI's notes, which stay English on purpose, and code."""
    body = re.sub(r"<(script|style|code)\b.*?</\1>", " ", _without_markdown(page), flags=re.S)
    return " ".join(html.unescape(re.sub(r"<[^>]+>", " ", body)).split())


def test_a_report_written_with_the_window_reads_back_on_both_pages(marker_report):
    """A report from its file, its sentences in the report's English: the
    verdict's stretch after the first frame, a check that could not run
    for want of a process start, and the ANR captions around the window.
    The English page says "measurement", and the Russian «измерение»."""
    report = copy.deepcopy(marker_report)
    report["window"]["after"] = {"frames": 0, "ms": 120.0, "until": "quiet", "material": True, "runs": "2/3"}
    app_init = next(d for d in report["detectors"] if d["id"] == "app_init")
    app_init.update(rows=[], checked=False, reason=needs.NO_PROCESS_START)
    anr = next(d for d in report["detectors"] if d["id"] == "anr")
    anr["rows"] += [{**anr["rows"][0], "location": f"Broadcast of Intent {i} (fixture)", "detail": detail}
                    for i, detail in enumerate(("before the window by 12.0 ms · 0a1b",
                                                "inside the window at +40.5 ms · 0a1b"))]
    report = json.loads(json.dumps(plain.annotate(report)))
    written = json.dumps(report)
    for english in ("after the first frame the window closes on", "The window holds no start",
                    "before the window by", "after the window by", "inside the window at"):
        check(f"the report keeps {english!r}", english in written)
    shown = {code: _shown(report_page.render(report)) for code in ("en",)}
    with i18n.use("ru"):
        shown["ru"] = _shown(report_page.render(report))
    left = [m.group(0) for m in re.finditer(r".{60}\bwindows?\b.{30}", shown["en"], re.I)]
    check("no window on the English page", not left, left)
    for said in ("the app went on working after the first frame the measurement ends on",
                 "The measurement holds no start of the app's process", "before the measurement by",
                 "after the measurement by", "inside the measurement at"):
        check(f"it says {said!r}", said in shown["en"], shown["en"])
    check("nor on the Russian page", not re.search(r"window|окн", shown["ru"], re.I),
          re.findall(r".{60}(?:window|окн).{30}", shown["ru"], re.I))
    for said in ("на котором заканчивается измерение", "За время измерения не было старта процесса приложения",
                 "до измерения", "после измерения", "внутри измерения"):
        check(f"it says {said!r}", said in shown["ru"], shown["ru"])
