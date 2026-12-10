#!/usr/bin/env python3
"""The pages in the reader's language (#1368).

What is pinned here:

  - the catalogs: every one has every key of `en.json` and no other, the
    same placeholders in each message, the plural forms its rule names, and
    a rule that reads; every word a script asks for is in `en.json`;
  - the lookup: placeholders, escaping, a name in backticks, plural forms in
    English and in Russian;
  - the language of a request: the switch's cookie, then `ECHOLOT_LANG`,
    then `Accept-Language`, then English; and of a page written to disk;
  - the switch: on every page the server draws, a form that sets the cookie
    and goes back to the page it was sent from, and to no other address;
  - that nothing a page writes reaches the reader past the catalog. Each
    page this covers is drawn in a pseudo-language whose every message is
    marked, and whatever text is left unmarked must be the data the page
    was given. Every page `echolot ui` serves is covered, and the
    server's own notices and refusals.
"""

from __future__ import annotations

import html
import json
import re
import shutil
import sys
from html.parser import HTMLParser
from pathlib import Path
from typing import Any, Iterable
from urllib.parse import urlencode

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from echolot import needs, plain, selftest, ui  # noqa: E402
from echolot.tp import load_detectors  # noqa: E402
from echolot import render as render_mod  # noqa: E402
from echolot import timeline as timeline_mod  # noqa: E402
from echolot.pages import elsewhere_page, i18n, kit, limit_page, md, report_page, setup_page, start_page  # noqa: E402
from echolot.pages import answer_page, compare_page, dig_page, doctor_page, switch_page, timeline_page  # noqa: E402
from echolot.main import NOT_RUN  # noqa: E402
from echolot import dig as dig_mod  # noqa: E402
from echolot import verdict as verdict_mod  # noqa: E402
from echolot.words import Said  # noqa: E402
from tests import answer_fixture as fx  # noqa: E402
from tests.test_compare_page import comparison  # noqa: E402
from tests import test_ui_dig as ui_dig  # noqa: E402
from tests.test_moves import known as moves_known  # noqa: E402
from tests.test_report_page import known as report_known  # noqa: E402
from tests.support import check  # noqa: E402
from tests.test_report_page import entry, known, make, read, row  # noqa: E402
from tests.test_ui import EMULATOR, ONE, Adb, Project, _Shown, get, site_of, ways  # noqa: E402
from tests.test_ui_check import a_run  # noqa: E402
from tests.test_ui_setup import STATES as SETUP_STATES  # noqa: E402
from tests import test_ui_start_here as start_here  # noqa: E402

PAGES = Path(i18n.__file__).resolve().parent
ROOT = PAGES.parent.parent


@pytest.fixture
def adb(monkeypatch):
    return Adb(monkeypatch)


@pytest.fixture
def project(tmp_path, monkeypatch, adb) -> Project:
    monkeypatch.chdir(tmp_path)
    return Project(tmp_path)


def press(site: ui.Site, path: str, fields: dict, **headers: str) -> ui.Reply:
    sent = {"Host": site.host, "Origin": site.origin, "Sec-Fetch-Site": "same-origin", "Content-Type": ui.FORM, **headers}
    return ui.answer(site, "POST", f"/{site.token}/{path}", sent, urlencode(fields).encode())


def header(reply: ui.Reply, name: str) -> str | None:
    return next((v for k, v in reply.headers if k == name), None)


# --- the catalogs ----------------------------------------------------------------------------

def test_every_catalog_has_every_key_of_english_with_its_placeholders_and_plural_forms():
    check("there are two at least, English first", i18n.languages()[:1] == ["en"] and "ru" in i18n.languages(),
          i18n.languages())
    check("and the self-check holds them to it", not selftest.catalog_faults(), selftest.catalog_faults())


def test_the_self_check_names_what_a_catalog_gets_wrong(tmp_path, monkeypatch):
    shutil.copy(PAGES / "locales" / "en.json", tmp_path / "en.json")
    ru = json.loads((PAGES / "locales" / "ru.json").read_text(encoding="utf-8"))
    ru.pop("start.refresh")
    ru["start.extra"] = "лишний"
    ru["start.cell.launch"] = "Запуск {n}: {said}"
    ru["start.head.recorded"] = {"one": "из {n} запуска записано", "other": "из {n} запусков записано"}
    (tmp_path / "ru.json").write_text(json.dumps(ru, ensure_ascii=False), encoding="utf-8")
    (tmp_path / "xx.json").write_text(json.dumps({"@name": "X", "@plural": [["one", "n is 1"], ["other", ""]]}),
                                      encoding="utf-8")
    monkeypatch.setattr(i18n, "LOCALES", tmp_path)
    i18n.catalog.cache_clear(), i18n.rules.cache_clear()
    try:
        faults = "\n".join(selftest.catalog_faults())
    finally:
        i18n.catalog.cache_clear(), i18n.rules.cache_clear()
    for said in ("ru: no start.refresh", "ru: start.extra is no key of en", "ru: start.cell.launch has {n}, {said}",
                 "ru: start.head.recorded has the forms one, other", "xx: the plural rule does not read"):
        check(f"it says {said!r}", said in faults, faults)


def test_every_word_a_script_asks_for_is_in_english():
    scripts = {p.name: p.read_text(encoding="utf-8") for p in PAGES.glob("*.js")}
    asked = i18n.script_keys(scripts.values())
    check("the scripts ask for words", "kit.copied" in asked and "top.theme_dark" in asked, asked)
    check("each of them is in en.json", all(k in i18n.catalog("en") for k in asked),
          [k for k in asked if k not in i18n.catalog("en")])
    loose = [f"{name}: {k}" for name, text in scripts.items() if name != "i18n.js"
             for k in re.findall(r"\bW\(\s*([^'\")\s][^,)]*)", text)]
    check("and by its name written out, so that it can be found", not loose, loose)


# What a script writes that no reader sees: an API's name, a key's, an event's, what it says to Perfetto UI.
NOT_WORDS = {"use strict", "IntersectionObserver", "Escape", "Home", "End", "DOMContentLoaded", "DETAILS", "PONG", "PING"}
STRING = re.compile(r"'((?:[^'\\]|\\.)*)'" + r'|"((?:[^"\\]|\\.)*)"')


def sentences(text: str) -> list[str]:
    """The string literals of a script that read as a word or a sentence: a
    capital and a small letter, or two words. A selector and a piece of code
    (`.tile`, `[data-n]`, `translateY(10px)`) do not, nor a key `W` is asked
    for."""
    text = re.sub(r"//[^\n]*|/\*.*?\*/", "", text, flags=re.S)
    out = []
    for m in STRING.finditer(text):
        word = m.group(1) if m.group(1) is not None else m.group(2)
        if word in NOT_WORDS or text[max(0, m.start() - 2):m.start()] == "W(":
            continue
        if re.match(r"[.#\[:]", word) or re.search(r"[\[\]=>{}()]", word):
            continue
        if re.search(r"[A-Z][a-z]", word) or re.search(r"[A-Za-z]{2,} [A-Za-z]{2,}", word):
            out.append(word)
    return out


# The scripts of the pages that later parts of #1368 translate: each leaves this list with its page.
NOT_YET: set[str] = set()


def test_no_script_writes_a_sentence_of_its_own():
    """A script's words come from the page (`W`) or from the markup it was
    given: a string literal that reads as a word or a sentence is one the
    catalog does not have."""
    found = {p.name: sentences(p.read_text(encoding="utf-8")) for p in sorted(PAGES.glob("*.js")) if p.name != "i18n.js"}
    check("the check sees one", sentences("say('Copied'); go.textContent = 'Setting up…'; x('.tile'); W('kit.copied')")
          == ["Copied", "Setting up…"])
    left = {name: said for name, said in found.items() if said and name not in NOT_YET}
    check("no script of a translated page writes a sentence", not left, left)
    check("and each script not translated yet still has one, or leaves the list", all(found[n] for n in NOT_YET),
          {n: found[n] for n in NOT_YET})


# --- the lookup -------------------------------------------------------------------------------

def test_a_message_fills_its_placeholders_and_escapes_what_it_is_given():
    with i18n.use("en"):
        check("text, filled", i18n.t("start.inv.report", k=3) == "Report 3")
        check("markup: the words escaped, the value too", i18n.markup("dash.run.printed_by", who="<b>x</b>")
              == 'Printed by <code class="nw">&lt;b&gt;x&lt;/b&gt;</code>', i18n.markup("dash.run.printed_by", who="<b>x</b>"))
        built = i18n.Html('<a href="#x">here</a>')
        check("a piece the page built goes in as it is", i18n.markup("start.kept.far", n=2, link=built)
              == '<a href="#x">here</a>, below, reads them: the folder is filled in.')
        check("an apostrophe of the words stays one", "Agent's" in i18n.markup("nav.answer"))


@pytest.mark.parametrize("n, en, ru", [
    (1, "one", "one"), (2, "other", "few"), (4, "other", "few"), (5, "other", "many"), (11, "other", "many"),
    (12, "other", "many"), (21, "other", "one"), (22, "other", "few"), (25, "other", "many"), (111, "other", "many"),
    (0, "other", "many"), (1.5, "other", "many")])
def test_the_plural_form_is_the_languages_own(n, en, ru):
    check(f"{n} in English", i18n.category("en", n) == en, i18n.category("en", n))
    check(f"{n} in Russian", i18n.category("ru", n) == ru, i18n.category("ru", n))


def test_russian_counts_launches_in_its_own_forms():
    with i18n.use("ru"):
        said = [i18n.t("start.head.recorded", n=n) for n in (1, 3, 5, 21)]
    check("из 1 запуска, из 3 запусков, из 5 запусков, из 21 запуска", said == [
        "из 1 запуска записано", "из 3 запусков записано", "из 5 запусков записано", "из 21 запуска записано"], said)


def test_a_key_another_language_lacks_reads_in_english(monkeypatch):
    held = dict(i18n.catalog("ru"))
    del held["start.refresh"], held["start.head.recorded"]
    monkeypatch.setattr(i18n, "catalog", lambda code: held if code == "ru" else _real_catalog(code))
    with i18n.use("ru"):
        check("a word, in English", i18n.t("start.refresh") == "Refresh")
        check("a count, in English with English forms", i18n.t("start.head.recorded", n=3) == "of 3 launches recorded")


_real_catalog = i18n.catalog


# --- the language of a request -----------------------------------------------------------------

@pytest.mark.parametrize("cookie, env, accept, lang", [
    (None, None, None, "en"),
    (None, None, "ru-RU,ru;q=0.9,en-US;q=0.8,en;q=0.7", "ru"),
    (None, None, "de-DE,de;q=0.9,ru;q=0.5", "ru"),
    (None, None, "de-DE,fr;q=0.9", "en"),
    (None, None, "ru;q=0, en", "en"),
    (None, None, "en;q=0.5, ru;q=0.8", "ru"),
    (None, "ru", "en", "ru"),
    (None, "xx", "en", "en"),
    ("echolot-lang=en", "ru", "ru", "en"),
    ("theme=dark; echolot-lang=ru", None, "en", "ru"),
    ("echolot-lang=../../etc", None, "ru", "ru"),
])
def test_the_language_is_the_choice_then_the_setting_then_the_browser(monkeypatch, cookie, env, accept, lang):
    if env:
        monkeypatch.setenv(i18n.ENV, env)
    check(f"{cookie} / {env} / {accept}", i18n.chosen(cookie, accept) == lang, i18n.chosen(cookie, accept))


def test_a_page_written_to_disk_is_in_the_setting_and_has_no_switch(monkeypatch):
    page = start_page.notice("Nothing here", "Nothing to show.")
    check("English, with no switch", '<html lang="en"' in page and 'class="lang"' not in page)
    monkeypatch.setenv(i18n.ENV, "ru")
    page = start_page.notice("Nothing here", "Nothing to show.")
    check("ECHOLOT_LANG's language, with no switch", '<html lang="ru"' in page and "На стартовую страницу" not in page
          and 'class="lang"' not in page)


# --- the switch ----------------------------------------------------------------------------------

def test_every_page_the_server_draws_has_the_switch_in_its_language(project):
    site = site_of(project.ready().traces().report())
    for path in ("", "report", "nowhere"):
        for accept, lang, back in (("en", "en", "Back to the start"), ("ru", "ru", "На стартовую страницу")):
            reply = get(site, path, **{"Accept-Language": accept})
            page = read(reply.body)
            form = page.one("form", "lang")
            check(f"/{path} in {lang}: the page says so", f'<html lang="{lang}"' in reply.body)
            check(f"/{path} in {lang}: a form to the server", form.attrs["action"] == f"/{site.token}/lang"
                  and form.attrs["method"] == "post")
            other, name, said = ("ru", "Русский", "Switch to Русский") if lang == "en" else \
                ("en", "English", "Переключить на English")
            choices = [(b.attrs["value"], b.attrs["lang"], b.text, b.attrs["aria-label"]) for b in form.all("button")]
            check(f"/{path} in {lang}: one press, which shows the other language", choices == [
                (other, other, other.upper(), said)], choices)
            if path == "nowhere":
                check("and the page of no address speaks it", back in page.text, page.text)


def test_every_detectors_texts_are_in_every_catalog():
    """#1528: a check's name, why it matters and what a clean result says
    come from its detector's header, in English. Each is a message of every
    catalog, `detector.<id>.<field>`, the English one the header's words to
    the letter."""
    shipped = plain.shipped_texts()
    check("the package ships detectors", shipped)
    for code in i18n.languages():
        held = i18n.catalog(code)
        missing = [f"detector.{did}.{field}" for did in shipped for field in i18n.DETECTOR_FIELDS
                   if not isinstance(held.get(f"detector.{did}.{field}"), str) or not held[f"detector.{did}.{field}"]]
        check(f"{code}: a message for each detector's every text", not missing, missing)
    en = i18n.catalog("en")
    differ = [did for did, texts in shipped.items()
              if tuple(en[f"detector.{did}.{field}"] for field in i18n.DETECTOR_FIELDS) != texts]
    check("en.json says each as the header does", not differ, differ)


def test_every_technical_title_and_reason_is_in_every_catalog():
    """#1541: a check's technical line named it by its header's `@title`,
    and why it could not run was said in the engine's English. Each is a
    message of every catalog, the English one the engine's to the letter."""
    titles = {d.id: d.title for d in load_detectors(plain.DETECTOR_DIR)}
    en = i18n.catalog("en")
    check("en.json says each title as the header does",
          all(en.get(f"detector.{did}.technical") == title for did, title in titles.items()))
    check("and each sentence of a reason as `needs` does",
          all(en.get(key) == text for key, text in needs.SENTENCES.items()))
    check("for every kind of record a check reads", {k.rsplit(".", 1)[1] for k in needs.SENTENCES
                                                      if k.startswith("needs.not_asked.")} == set(needs.CATEGORIES))
    for code in i18n.languages():
        held = i18n.catalog(code)
        missing = [k for k in [*(f"detector.{did}.technical" for did in titles), *needs.SENTENCES, "needs.some"]
                   if not held.get(k)]
        check(f"{code}: a message for each", not missing, missing)


def _without_markdown(page: str) -> str:
    """A report page without what stays English on purpose: the report's
    Markdown, which the technical tile quotes whole as the CLI writes it,
    and the CLI's notes on the window above the checks."""
    for opening in ('<div class="md">', '<div class="tile warn'):
        while (start := page.find(opening)) >= 0:
            depth, at = 0, len(page)
            for tag in re.finditer(r"<(/?)div\b[^>]*>", page[start:]):
                depth += -1 if tag.group(1) else 1
                if depth == 0:
                    at = start + tag.end()
                    break
            page = page[:start] + page[at:]
    return page


def _shown(page: str) -> str:
    """The text a page shows: no script, no style, and no attribute, where
    the request to the agent is, in English for the agent."""
    shown = _Shown()
    shown.feed(page)
    return "".join(shown.pieces)


def test_the_russian_report_says_its_technical_lines_reasons_and_no_section_in_russian(marker_report):
    """#1541: after #1533 three things on the Russian report were still
    English: a check's technical line, why a check could not run, and the
    row a detector names "(no section)"."""
    report = json.loads(json.dumps(plain.annotate(json.loads(json.dumps(marker_report)))))
    by_id = {d["id"]: d for d in report["detectors"]}
    lacking = f"{needs.NO_FRAME_TIMELINE} {needs.SENTENCES['needs.not_asked.am']}"
    by_id["frame_jank"].update(rows=[], checked=False, reason=lacking)
    by_id["gc_pressure"].update(checked=False, reason=f"{needs.NO_PLATFORM_STATE.rstrip('.')} (1 of the 3 recordings).")
    report = json.loads(json.dumps(plain.annotate(report)))
    check("the fixture has a stretch no section names",
          any(r.get("location") == "(no section)" for r in by_id["app_init"]["rows"]))
    with i18n.use("ru"):
        page = _without_markdown(report_page.render(report))
    shown = _shown(page)
    # A technical line is the check's id, its title and its thresholds. The
    # report's Markdown, quoted whole under the technical tile, is the CLI's.
    lines = [html.unescape(line) for line in re.findall(r"</code> ([^<]*)<br>", page)]
    titles = [d.title for d in load_detectors(plain.DETECTOR_DIR)]
    english = [t for t in titles if t in lines]
    check("no technical line names its check in English", lines and not english, english)
    check("which it names in Russian", "На что главный поток тратил время" in lines, lines)
    left = [s for s in (needs.NO_FRAME_TIMELINE, needs.NO_PLATFORM_STATE.rstrip(".")) if s in shown]
    check("why a check could not run, in Russian", not left and "В записи нет таймлайна кадров" in shown
          and "(1 из 3 записей)" in shown, left)
    check("and a stretch no section names", "(no section)" not in shown and "(без секции)" in shown)
    check("as a word of the page, not a name in mono", "<code>(без секции)</code>" not in page)
    english_page = report_page.render(report)
    english_shown = _shown(english_page)
    check("in English, the report's words as they are", needs.NO_FRAME_TIMELINE in english_shown
          and "(no section)" in english_shown
          and "Where the main thread spent its time" in re.findall(r"</code> ([^<]*)<br>", english_page))


def test_the_russian_reports_details_say_their_captions_and_unit_in_russian(marker_report):
    """#1558: after #1541, an opened Details on the Russian report still had
    the captions under its bars in English, "blocked in …", and its unit
    too: "ms" over the axis and in "срабатывает с 20 ms"."""
    report = json.loads(json.dumps(plain.annotate(json.loads(json.dumps(marker_report)))))
    with i18n.use("ru"):
        page = read(report_page.render(report))
    english_page = read(report_page.render(report))
    # A check's tile or row: its bars are in what its Details opens.
    panels = {n.attrs["id"][len("check-"):]: n for n in page.walk()
              if n.attrs.get("id", "").startswith("check-") and "data-group" in n.attrs}
    worded, left, unsaid, kept = 0, [], [], []
    for det in report["detectors"]:
        did = det["id"]
        shown = [s.text for s in panels[did].all("span", "cr-s")] if did in panels else []
        english = [s.text for s in english_page.all("span", "cr-s")]
        for r in det.get("rows") or []:
            detail = render_mod.shown(r).get("detail")
            if not detail:
                continue
            ru = render_mod.clip_evidence(detail, report_page.PANEL_DETAIL, lambda part, did=did: i18n.caption(part, did, "ru"))
            was = render_mod.clip_evidence(detail, report_page.PANEL_DETAIL)
            if ru == was:
                continue
            worded += 1
            left += [was] if was in shown else []
            unsaid += [] if " ".join(ru.split()) in shown else [ru]  # `text` makes a no-break space a space
            kept += [] if was in english else [was]
    check("the fixture's rows have captions of words", worded >= 15, worded)
    check("no caption under a bar is the English one", not left, left)
    check("each is said in Russian", not unsaid, unsaid)
    check("the English page keeps them as the report writes them", not kept, kept)
    units = [n.text for did in panels for n in panels[did].walk()
             if n.tag in ("span", "p", "b") and re.search(r"(?<![\w])ms\b", n.text)]
    check("no unit in Details is ms", not units, units)
    check("the axis is in мс", {n.text for n in page.all("span", "ax-u")} <= {"мс", "мс, медиана"}
          and page.all("span", "ax-u"), [n.text for n in page.all("span", "ax-u")])
    check("in English it is ms", {n.text for n in english_page.all("span", "ax-u")} <= {"ms", "ms, median"})


@pytest.mark.parametrize("code", ["ru", "en"])
def test_a_tiles_sentence_gives_its_time_as_its_headline_does(marker_report, code):
    """#1612: after #1611 the "Heavy work" tile said "180 мс" in its headline
    and on its bar, and "0,2 с собственной работы" in its sentence; the late
    frames "вместе 0,2 с" beside 220 мс."""
    report = json.loads(json.dumps(plain.annotate(json.loads(json.dumps(marker_report)))))
    with i18n.use(code):
        page = read(report_page.render(report))
    unit = r"(?:мс|с)" if code == "ru" else r"(?:ms|s)"
    said = {}
    for tile in page.all("article"):
        if tile.attrs.get("id", "").startswith("check-") and tile.all("span", "n-big") and tile.all("p", "c-said"):
            big = " ".join(tile.one("span", "n-big").raw().split())
            times = [" ".join(m.group(0).split()) for m in
                     re.finditer(rf"\d[\d\u00a0]*(?:[.,]\d+)?[ \u00a0]{unit}(?!\w)", tile.one("p", "c-said").raw())]
            said[tile.attrs["id"]] = (big, times)
    check("the fixture's tiles have headlines and sentences with times",
          sum(1 for _, times in said.values() if times) >= 10, said)
    apart = {k: v for k, v in said.items() if v[1] and v[0] not in v[1]}
    check(f"{code}: a sentence says the headline's time as the headline does", not apart, apart)
    heavy = said["check-main_thread_block"]
    check(f"{code}: the heavy work's in ms", heavy == (("180 мс", ["180 мс"]) if code == "ru" else ("180 ms", ["180 ms"])),
          heavy)
    check("the report's own sentence keeps the engine's English",
          "0.2 s of its own work" in next(d for d in report["detectors"] if d["id"] == "main_thread_block")["plain"]["found"])


def test_a_russian_tiles_headline_gives_its_time_as_its_bars_do_and_every_percent_its_space(marker_report):
    """#1597: after #1587 the Russian report's "Heavy work" tile said
    "0,2 с" over a bar of "180 мс", the late frames' "0,2 с" over "220 мс",
    and the colour key "не меньше 15% запуска"."""
    report = json.loads(json.dumps(plain.annotate(json.loads(json.dumps(marker_report)))))
    with i18n.use("ru"):
        page = read(report_page.render(report))
    tiles = [a for a in page.all("article") if a.attrs.get("id", "").startswith("check-") and a.all("span", "n-big")]
    pairs = {a.attrs["id"]: (a.one("span", "n-big").raw(), (a.all("span", "mb-v") or a.all("b"))[0].raw()) for a in tiles}
    check("the fixture's tiles have headlines and bars", len(pairs) >= 10, pairs)

    def ms(said: str) -> float:
        number, unit = said.replace("\u00a0", " ").rsplit(" ", 1)
        return float(number.replace(" ", "").replace(",", ".")) * (1000 if unit == "с" else 1)

    two = {k: (big, bar) for k, (big, bar) in pairs.items() if big != bar and abs(ms(big) - ms(bar)) < 50}
    check("a headline writes its first bar's time as the bar does", not two, two)
    check("the heavy work's is 180 мс", pairs["check-main_thread_block"] == ("180\u00a0мс", "180\u00a0мс"), pairs)
    russian = [kid for n in page.walk() if n.tag not in ("style", "script") and not n.inside("style") and not n.inside("script")
               for kid in [*n.kids, *(v for a, v in n.attrs.items() if a in ("title", "data-tip", "aria-label"))]
               if isinstance(kid, str) and re.search(r"[а-яё]", kid, re.I)]
    bare = sorted({m.group(0) for text in russian for m in re.finditer(r"\S*\d%", text)})
    check("every Russian percent has its space", not bare, bare)
    check("the colour key's too", any("не меньше 15\u00a0% запуска" in text for text in russian))


def test_the_russian_details_write_one_value_one_way_and_a_percent_with_its_space(marker_report):
    """#1581: in an opened Details of the Russian report one time was written
    two ways, "9,0 мс" on the tile's bar and "9 мс" on the Details' one, and
    "56,0 мс" in a caption beside a bar of "56 мс"; a percent had no space,
    "39%", where the head writes "77 %"."""
    report = json.loads(json.dumps(plain.annotate(json.loads(json.dumps(marker_report)))))
    with i18n.use("ru"):
        page = read(report_page.render(report))
    panels = [n for n in page.walk() if n.attrs.get("id", "").startswith("check-") and "data-group" in n.attrs]
    # `raw`, not `text`: that one makes a no-break space a space.
    texts = [n.raw() for p in panels for n in p.walk() if n.tag in ("span", "b", "p")]
    written: dict[float, set[str]] = {}
    for text in texts:
        for m in re.finditer(r"(?<![\d,])(\d[\d\u00a0]*(?:,\d+)?)[ \u00a0]?мс\b", text):
            written.setdefault(float(m.group(1).replace("\u00a0", "").replace(",", ".")), set()).add(m.group(1))
    check("the details write times", len(written) >= 10, written)
    twice = {v: said for v, said in written.items() if len(said) > 1}
    check("each time is written one way", not twice, twice)
    bare = sorted({m.group(0) for text in texts for m in re.finditer(r"\S*\d%", text)})
    check("a percent keeps its space", not bare, bare)
    spaced = [text for text in texts if re.search(r"\d\u00a0%", text)]
    check("the fixture's details have percents", len(spaced) >= 5, spaced)
    with_zero = sorted({m.group(0) for text in texts for m in re.finditer(r"\d,0(?!\d)\S*", text)})
    check("no figure keeps a trailing zero", not with_zero, with_zero)


def _perfetto_links(page: str) -> list[str]:
    """What a served report page says of each moment it opens in Perfetto
    UI: a link's text, the run card's link's tooltip and the rest of its
    name for a screen reader. Not report.md's own links, which the
    technical tile quotes as the CLI writes them."""
    def quoted(n: Any) -> bool:
        while n is not None and "md" not in (n.attrs.get("class") or "").split():
            n = n.parent
        return n is not None
    links = [n for n in read(page).all("a") if n.attrs.get("href", "").startswith("/t/timeline/") and not quoted(n)]
    return [s for n in links for s in (n.text, html.unescape(n.attrs.get("title", ""))) if s]


def test_the_russian_report_says_where_its_perfetto_links_open_in_russian(marker_report):
    """#1681: every card's "Открыть в Perfetto UI:" link said its moment as
    the engine does, "the longest of `binder transaction`, 11.9 ms, in
    coldStart_iter001", and the run card's link was named ": the scenario
    window, 415.2 ms, in coldStart_iter000"."""
    report = json.loads(json.dumps(plain.annotate(json.loads(json.dumps(marker_report)))))
    found = timeline_mod.moments(report)
    check("the fixture has the window and rows to open", timeline_mod.window_of(found)
          and any(m.detector for m in found), found)
    with i18n.use("ru"):
        page = report_page.render(report, timeline=lambda i: f"/t/timeline/{i}")
        opened = timeline_page.render(found[-1], "/t/timeline/1/trace")
    said = _perfetto_links(page)
    check("every moment has its words", len([s for s in said if re.search(r"\d(\s|\u00a0)(мс|с),", s)]) >= len(found), said)
    # A time over a second is in seconds, under one in whole milliseconds (#1787).
    window = [s.replace("\u00a0", " ") for s in said if "измерение сценария" in s]
    check("the window of 1005 ms is 1,01 с, not 1 005 мс", window and all("1,01 с" in s for s in window), window)
    check("no time under a second keeps a tenth", not any(re.search(r"\d,\d+(\s|\u00a0)мс", s) for s in said), said)
    body = re.sub(r"<(script|style)\b.*?</\1>", "", _without_markdown(page), flags=re.S)
    shown = " ".join([*said, html.unescape(re.sub(r"<[^>]+>", " ", body))])
    for english in ("the longest of", "the scenario window", ", in ", " ms"):
        check(f"{english!r} is not said", english not in shown, [s for s in said if english in s][:3])
    check("the window and the longest occurrence in Russian", any(s.startswith("измерение сценария, ") for s in said)
          and any(s.startswith("самый долгий ") for s in said), said)
    times = [m.group(0) for s in said for m in re.finditer(r"\d[\d .,]*[  ]мс", s)]
    check("a time with a decimal comma or in whole ms", times and all(re.fullmatch(r"\d[\d ]*(?:,\d)?[  ]мс", t)
                                                                      and not t.endswith(",0 мс") for t in times), times)
    bar = read(opened).one("div", "tl-bar").text
    check("the timeline page says its moment in Russian", "самый долгий" in bar and "the longest of" not in bar
          and " в " in bar and not re.search(r"\d\.\d", bar), bar)
    english = _perfetto_links(report_page.render(report, timeline=lambda i: f"/t/timeline/{i}"))
    words = [md.inline(timeline_mod.label(m)) for m in found]
    # In English the page says a time as it does in Russian (#1787); report.md
    # keeps the engine's words.
    check("in English, a second or more in seconds", any("the scenario window, 1.01 s, in " in s for s in english), english)
    check("and none under a second keeps a tenth", not any(re.search(r"\d\.\d ms", s) for s in english), english)
    check("report.md keeps the engine's words", any("1005.0 ms" in w for w in words), words)


def _no_english_title(page: str) -> list[str]:
    """The detectors' English titles a page still names a check by: the
    whole text of an element, a tile's title or a ticket's. A sentence of
    what a check found is the engine's and not one of these."""
    return [title for title, *_ in plain.shipped_texts().values()
            if re.search(rf">\s*{re.escape(html.escape(title, quote=False))}\s*<", page)]


def test_the_russian_report_and_board_name_the_checks_in_russian(marker_report, project):
    """#1528: the Russian report, and the start page's board over the same
    report, named every check in English."""
    report = plain.annotate(json.loads(json.dumps(marker_report)))
    with i18n.use("ru"):
        page = report_page.render(report)
    check("the report", not _no_english_title(page), _no_english_title(page))
    check("which names them in Russian", "Зависания, которые записала система" in page)
    site = site_of(project.ready().traces().report(data=report))
    board = get(site, Cookie="echolot-lang=ru").body
    check("the page is about it, with its board", 'data-card="board"' in board, board[:300])
    check("the board", not _no_english_title(board), _no_english_title(board))
    settings = board.split('class="drawer" id="settings"', 1)[1]
    check("and the thresholds of All settings, by the checks' names", "<b>Зависания, которые записала система</b>" in settings)
    english = get(site).body
    check("and in English, the header's words as they were",
          "Freezes the system recorded" in english and "Зависания" not in english)


def test_the_board_says_the_main_thread_as_text_and_a_trace_name_in_mono(marker_report, project):
    """The line under a ticket on the start page's board names where its
    first row is: the main thread, a word of the page's, as text in every
    language; a name from the trace in mono."""
    report = plain.annotate(json.loads(json.dumps(marker_report)))
    by = {c["id"]: c for c in report_page.board(report)}
    check("the binder check's first row is the main thread", plain.is_word(by["binder_txn"]["where"]), by["binder_txn"])
    named = next(c for c in by.values() if c["where"] and not plain.is_word(c["where"]))
    site = site_of(project.ready().traces().report(data=report))
    for cookie, main in (("echolot-lang=ru", "главный поток"), ("echolot-lang=en", "the main thread")):
        page = read(get(site, Cookie=cookie).body)
        lines = {t.attrs.get("id"): t.one("p", "tk-d") for t in page.one("section", id="board").all("li", "tk")
                 if t.all("p", "tk-d")}
        said = lines[f'tk-{by["binder_txn"]["key"]}']
        check(f"{cookie}: the main thread as text", said.text == main and not said.all("code"), str(said))
        name = lines[f'tk-{named["key"]}']
        check(f"{cookie}: a name from the trace in mono", name.one("code").text == str(named["where"]), str(name))
        check(f"{cookie}: no word of the page's in mono", f"<code>{main}</code>" not in get(site, Cookie=cookie).body)


def test_a_report_made_this_minute_is_said_to_be_just_now(project):
    """#1534: right after a run the line under the start page's head said
    "0 seconds ago", "0 секунд назад"."""
    from datetime import datetime, timedelta, timezone
    data = known(budget=2500.0)
    data["generated_at"] = (datetime.now(timezone.utc) - timedelta(seconds=20)).isoformat(timespec="seconds")
    site = site_of(project.ready().traces().report(data=data))
    en = read(get(site).body).one("p", "dash-sub").text
    ru = read(get(site, Cookie="echolot-lang=ru").body).one("p", "dash-sub").text
    check("in English", "just now" in en and "seconds ago" not in en, en)
    check("and in Russian", "только что" in ru and "секунд" not in ru, ru)


def test_the_russian_report_says_what_each_check_found_in_russian(marker_report, project):
    """#1533: the Russian report read from its file said what each check
    found in English, under the Russian title, and named the main thread's
    bar in English. Names from the trace stay as they are."""
    report = json.loads(json.dumps(plain.annotate(json.loads(json.dumps(marker_report)))))
    found = {d["id"]: d["plain"]["found"] for d in report["detectors"] if d["plain"].get("found")}
    check("the file holds what the checks found, in English", len(found) > 10 and all(
        type(f) is str for f in found.values()), found)
    with i18n.use("ru"):
        page = report_page.render(report)
    english = {did: [bit.strip() for bit in re.split(r"`[^`]*`", f) if len(bit.strip()) > 12 and bit.strip() in page]
               for did, f in found.items()}
    check("no check's sentence is left in English", not any(english.values()), english)
    check("they read in Russian", "Главный поток ждал" in page and "вместе занимает" in page)
    check("with the trace's names as they are", "<code>fill_presets</code>" in page)
    check("the main thread's bar in the page's language", ">главный поток<" in page and ">the main thread<" not in page)
    site = site_of(project.ready().traces().report(data=report))
    board = get(site, Cookie="echolot-lang=ru").body
    check("and the board says it so too", "вместе занимает" in board)
    check("in English, the engine's words as the file has them", found["repeated_work"].split("`")[2].split(".")[0].strip()
          in html.unescape(get(site).body).replace("\xa0", " "))


@pytest.mark.parametrize("lacking, ru_end", [(3, "нечего было читать."), (2, "нечего было читать (2 из 3 записей).")])
def test_the_russian_boards_tile_says_the_recordings_carry_no_phone_state_in_russian(marker_report, project,
                                                                                    lacking, ru_end):
    """#1715: a check whose recordings carry no phone state says so on its
    tile of the start page's board, in the page's language: the reason the
    engine writes for a set of three (`needs.merged`), in all of them or in
    some."""
    report = json.loads(json.dumps(plain.annotate(json.loads(json.dumps(marker_report)))))
    held = needs.verdict(("platform_state",), {"platform_state": needs.NO_PLATFORM_STATE})
    reason = needs.merged([held] * lacking + [{"checked": True}] * (3 - lacking))["reason"]
    io_wait = next(d for d in report["detectors"] if d["id"] == "io_wait")
    io_wait.update(rows=[], checked=False, reason=reason)
    report["summary"]["fired_ids"] = [d for d in report["summary"]["fired_ids"] if d != "io_wait"]
    site = site_of(project.ready().traces().report(data=json.loads(json.dumps(plain.annotate(report)))))

    def tile(**headers: str) -> str:
        board = read(get(site, **headers).body).one("section", id="board")
        return " ".join(board.one("li", id="tk-io_wait").one("p", "tk-d").text.split())

    ru = tile(**RU)
    check("the tile says it in Russian", ru.startswith("В записи нет состояния самого телефона") and ru.endswith(ru_end)
          and "phone" not in ru, ru)
    check("in English, the engine's words as they are", tile() == reason, (tile(), reason))


def test_the_start_page_in_russian(project):
    site = site_of(project.ready().traces().report(within=True))
    page = read(get(site, **{"Cookie": "echolot-lang=ru"}).body)
    steps = [a.text for a in ways(page)]
    check("the rail", steps == ["Обзор", "Отчёт"], steps)
    check("the headline", page.one("h1").text == "coldStart — 1,9 с", page.one("h1").text)
    check("the report, at the board's foot (#1516)", page.one("section", id="board").one("div", "bd-foot")
          .one("a", "bd-go").text == "Открыть отчёт", page.one("section", id="board").text)
    check("the part that checks the app", page.one("h2", id="check-h").text == "Проверка")


RU = {"Cookie": "echolot-lang=ru"}
RUNNING_RU = "Идёт проверка сценария coldStart: запуск 2 из 3, записываем."
RUNNING_EN = "A check of coldStart is running: launch 2 of 3, recording."


def test_the_russian_start_page_says_what_is_running_in_russian(project):
    """The sentence a screen reader hears while a check records, on the page
    and in the run the page asks for every second, is the catalog's, with
    the scenario as it is and the launch and the stage in Russian."""
    START_STATES["a run under way"](project)
    site = site_of(project)
    body = get(site, **RU).body
    for english in ("A check of", "is running:", "recording."):
        check(f"{english!r} is not on the page", english not in body, english)
    said = read(body).one("p", id="run-said").text
    check("the status sentence", said == RUNNING_RU, said)
    now = read(get(site, "check/state", **RU).body).one("div", id="run-now").attrs["data-said"]
    check("and the run the page asks for", now == RUNNING_RU, now)
    check("the English page says it as the engine does",
          read(get(site).body).one("p", id="run-said").text == RUNNING_EN)


def test_a_second_press_is_refused_in_russian(project):
    """A press while a check runs is refused in the page's language: what is
    running, and that this press started nothing."""
    START_STATES["a run under way"](project)
    site = site_of(project)
    page = read(press(site, "check", {"what": "record:coldStart"}, **RU).body)
    lead = page.one("p", "lead").text
    check("the title", page.one("h1").text == "Проверка уже идёт", page.one("h1").text)
    check("what is running, and that nothing started", lead.startswith(RUNNING_RU + " Это нажатие ничего не "
          "запустило") and "running" not in lead and "press" not in lead, lead)
    folder = project.root.parent / "ci"
    folder.mkdir()
    (folder / "coldStart_iter000.perfetto-trace").write_bytes(b"x")
    form = {"folder": str(folder), "group": "coldStart", "scenario": "coldStart"}
    page = read(press(site, "elsewhere/read", form, **RU).body)
    lead = page.one("p", "lead").text
    check("reading a folder is refused so too", page.one("h1").text == "Проверка уже идёт"
          and lead.startswith(RUNNING_RU + " Это нажатие ничего не запустило") and "press" not in lead, lead)
    hint = read(press(site, "elsewhere/look", {"folder": str(folder)}, **RU).body).one("p", "go-hint").text
    check("and the look says why it waits", hint == f"{RUNNING_RU} Одновременно выполняется что-то одно.", hint)
    en = read(press(site, "check", {"what": "record:coldStart"}).body)
    check("the English refusal is the engine's", en.one("h1").text == "A check is already running"
          and en.one("p", "lead").text.startswith(RUNNING_EN + " This press started nothing"), en.one("p", "lead").text)


def test_a_choice_is_kept_in_a_cookie_and_the_reader_goes_back_to_the_page(project):
    site = site_of(project.ready().traces().report())
    reply = press(site, "lang", {"lang": "ru"}, Referer=f"{site.origin}/{site.token}/report?x=1")
    cookie = header(reply, "Set-Cookie") or ""
    check("back to the page it was chosen on", reply.status == 303 and header(reply, "Location") == f"/{site.token}/report?x=1",
          (reply.status, reply.headers))
    check("the language, for a year, for this host's pages and for no script", cookie.startswith("echolot-lang=ru;")
          and "Path=/" in cookie and "Max-Age=31536000" in cookie and "HttpOnly" in cookie and "SameSite=Strict" in cookie,
          cookie)
    check("and the next page is drawn in it", '<html lang="ru"' in get(site, "report", Cookie="echolot-lang=ru").body)


@pytest.mark.parametrize("referrer", [
    "", "http://elsewhere.example/the-token-of-a-test/report", "http://127.0.0.1:4321/another-token/report",
    "http://127.0.0.1:4321/the-token-of-a-test//elsewhere.example", "http://127.0.0.1:4321/the-token-of-a-test/a\\b"])
def test_the_switch_goes_back_to_this_servers_pages_only(project, referrer):
    site = site_of(project.ready())
    reply = press(site, "lang", {"lang": "ru"}, Referer=referrer)
    check("to the start page", reply.status == 303 and header(reply, "Location") == f"/{site.token}/", reply.headers)


def test_a_language_there_is_no_catalog_for_sets_nothing(project):
    site = site_of(project.ready())
    reply = press(site, "lang", {"lang": "../en"}, Referer=f"{site.origin}/{site.token}/")
    check("back, with no cookie", reply.status == 303 and header(reply, "Set-Cookie") is None, reply.headers)


def test_the_switch_is_a_form_of_the_servers_own_pages(project):
    site = site_of(project.ready())
    reply = press(site, "lang", {"lang": "ru"}, Origin="http://elsewhere.example")
    check("from another page, refused", reply.status == 403 and header(reply, "Set-Cookie") is None)
    check("read, it is no page", get(site, "lang").status == 303)


# --- nothing past the catalog ---------------------------------------------------------------------

OPEN, CLOSE = "⟦", "⟧"
# Elements whose text no reader reads as the page's words: code is a name to the letter, and scripts and styles are
# not text. `title` is the tab's name.
NOT_TEXT = {"script", "style", "code", "pre", "svg", "textarea"}
# The brand and the products a page names, in every language.
NAMES = ["echolot", "Perfetto UI", "Claude Code", "Codex", "Cursor"]
# The model of the phone the tests' adb lists, which the top bar's chip names as adb gives it, on every served page.
NAMES += ["Pixel_8"]
# Attributes a reader reads: a screen reader's name, a tooltip's.
READ_ATTRS = {"aria-label", "title", "placeholder", "alt", "data-tip"}
# What is not a sentence: a figure, its unit, a moment as a file says it (in UTC).
FIGURES = re.compile(r"[\s\d.,:;·()\[\]+−\-–—/%°×→!?…#'\"]*(?:\d+(?:[.,]\d+)?\s*(?:ns|µs|ms|s|min|h|KB|MB|GB|°C|C|%|UTC)?"
                     r"[\s\d.,:;·()\[\]+−\-–—/%°×→!?…#'\"]*)*")


# A moment as a page says it, in this machine's zone or in UTC: `2026-03-02 10:00 CET`.
MOMENT = re.compile(r"\d{4}-\d{2}-\d{2} \d{2}:\d{2}(?::\d{2})?(?: [A-Z]{2,5}| [+-]\d{2}:?\d{2})?")


class _Text(HTMLParser):
    """The text of a page as a reader meets it: a piece per text node and per
    attribute a reader reads, with the code and the scripts left out."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.pieces: list[str] = []
        self.skip = 0

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        self.pieces += [v for k, v in attrs if k in READ_ATTRS and v]
        if tag in NOT_TEXT:
            self.skip += 1

    def handle_endtag(self, tag: str) -> None:
        if tag in NOT_TEXT and self.skip:
            self.skip -= 1

    def handle_data(self, data: str) -> None:
        if not self.skip:
            self.pieces.append(data)


def _unmarked(pieces: Iterable[str]) -> list[str]:
    """What is left of the pieces outside the marks. A message may hold
    another (a placeholder filled with a message), and a mark may open in
    one text node and close in another: the depth goes across them. An
    attribute is a piece of its own and starts at no depth."""
    out, depth = [], 0
    for piece in pieces:
        kept = []
        for ch in piece:
            if ch == OPEN:
                depth += 1
            elif ch == CLOSE:
                depth = max(0, depth - 1)
            elif depth == 0:
                kept.append(ch)
        out.append("".join(kept))
    return out


def _strings(value: Any) -> Iterable[str]:
    """Every string in what a page was given, and the text of any markup in it.
    A sentence of the engine's that names its message (`words.Said`, #1415)
    is no data: the page says it from the catalog, so only what fills it is.
    A string may start a sentence of the page's, with a capital (#1632)."""
    if isinstance(value, Said):
        yield from _strings([*value.args.values(), *value.parts])
    elif isinstance(value, str):
        yield value
        if value[:1].islower():
            yield value[:1].upper() + value[1:]
        if "<" in value:
            parser = _Text()
            parser.feed(value)
            yield from parser.pieces
    elif isinstance(value, dict):
        for k, v in value.items():
            yield from _strings(k)
            yield from _strings(v)
    elif isinstance(value, (list, tuple, set)):
        for v in value:
            yield from _strings(v)


def past_the_catalog(page: str, given: Iterable[str]) -> list[str]:
    """The text of a page drawn in the marked language that is neither a
    message nor something the page was given."""
    parser = _Text()
    parser.feed(page)
    title = re.search(r"<title>(.*?)</title>", page, re.S)
    pieces = [p for p in parser.pieces if not (title and p == html.unescape(title.group(1)))]
    data = [html.unescape(s).replace("\xa0", " ") for s in given] + [i18n.name(c) for c in i18n.languages()]
    data += [s.replace("`", "") for s in data if "`" in s]
    data += [c.split("-")[0].upper() for c in i18n.languages()] + NAMES
    out = []
    for left in _unmarked(pieces):
        for part in re.split(r"\s{2,}|\n", left.replace("\xa0", " ")):
            part = part.strip(" \t.,:;·")
            if not re.search(r"[^\W\d_]{2,}", part) or FIGURES.fullmatch(part) or MOMENT.fullmatch(part):
                continue
            if any(part in s for s in data):
                continue
            # Names and figures joined by the page, `min_txn_ms 10 · max_total_ms 50`: each name is the data's.
            names = [re.sub(r"[\d.,%]+", "", bit).strip() for bit in part.split("·")]
            if all(not re.search(r"[^\W\d_]{2,}", n) or any(n in s for s in data) for n in names):
                continue
            out.append(part)
    return out


@pytest.fixture
def marked(tmp_path, monkeypatch):
    """A language `qps` whose every message is English between marks, with
    English's plural rule: a page drawn in it shows what came from the
    catalog."""
    en = json.loads((PAGES / "locales" / "en.json").read_text(encoding="utf-8"))
    def mark(v: Any) -> Any:
        return {k: mark(x) for k, x in v.items()} if isinstance(v, dict) else f"{OPEN}{v}{CLOSE}"
    qps = {k: (v if k.startswith("@") else mark(v)) for k, v in en.items()}
    qps["@name"] = "Marked"
    for code in i18n.languages():
        shutil.copy(PAGES / "locales" / f"{code}.json", tmp_path / f"{code}.json")
    (tmp_path / "qps.json").write_text(json.dumps(qps, ensure_ascii=False), encoding="utf-8")
    monkeypatch.setattr(i18n, "LOCALES", tmp_path)
    i18n.catalog.cache_clear(), i18n.rules.cache_clear()
    yield "qps"
    i18n.catalog.cache_clear(), i18n.rules.cache_clear()


class Given:
    """What a page function was given, recorded as it is called, and what
    a function of the engine the page calls returned: the engine's words
    (`plain.verdict_word`), which are not the page's to translate yet.

    A page that is drawn into another is given to it as markup: what the
    start page is handed of setting up, of the time limit, of recordings
    from elsewhere and of Dig deeper, and what the report and the answer are
    handed of Dig deeper, is not recorded (`LEFT`), and what those parts
    were given is, so their own words are held to the catalog as the page's
    are."""

    LEFT = ("setup", "limit", "far_html", "far_card", "dig_html", "dig", "agent")
    # The engine's words a page computes as it is drawn, from the numbers and names it was given: a row's name as a
    # reader is shown it, a duration, a limit, a moment of the timeline, the CLI's lines on the window, a row's
    # evidence clipped, and report.md itself, which the report's last tile holds as HTML.
    ENGINE = ((plain, "where_said"), (plain, "hum"), (plain, "hum_limit"), (plain, "hum_apart"),
              (timeline_mod, "label"), (render_mod, "clip_evidence"), (report_page, "window_notes"), (md, "to_html"),
              (md, "inline"))

    def __init__(self, monkeypatch, module=None, *names: str) -> None:
        self.seen: list[str] = []
        for name in names:
            real = getattr(module, name)
            monkeypatch.setattr(module, name, self._spy(real))
        for part, name in ((setup_page, "parts"), (limit_page, "setting"), (limit_page, "beside"),
                           (elsewhere_page, "on_start"), (elsewhere_page, "card"), (dig_page, "report_parts"),
                           (dig_page, "on_start"), (dig_page, "consent"), (dig_page, "answer_parts"),
                           (dig_page, "progress")):
            monkeypatch.setattr(part, name, self._spy(getattr(part, name)))
        monkeypatch.setattr(kit, "verdict_word", self._said(kit.verdict_word))
        for part, name in self.ENGINE:
            monkeypatch.setattr(part, name, self._said(getattr(part, name)))

    def _spy(self, real):
        def spy(*args, **kwargs):
            self.seen += list(_strings([args, {k: v for k, v in kwargs.items() if k not in self.LEFT}]))
            return real(*args, **kwargs)
        return spy

    def _said(self, real):
        def said(*args, **kwargs):
            out = real(*args, **kwargs)
            self.seen += list(_strings(out))
            return out
        return said


def _drawn(site: ui.Site, path: str = "") -> str:
    reply = get(site, path, Cookie="echolot-lang=qps")
    check(f"/{path} is drawn", reply.status in (200, 404), reply.body[:300])
    return reply.body


def test_the_marked_language_is_seen_as_such(marked):
    """The check below sees a sentence a page writes past the catalog: a
    page with one is caught."""
    with i18n.use(marked):
        page = kit.document("t", kit.topbar(["com.example.app"]) + "<main><p>Not in the catalog.</p>"
                            f"<p>{i18n.markup('start.run.compared', against=i18n.t('start.run.report_before'), said='', more='')}"
                            "</p></main>", css=(), js=())
    check("the sentence is found, and the message holding a message is not",
          past_the_catalog(page, ["com.example.app"]) == ["Not in the catalog"], past_the_catalog(page, ["com.example.app"]))


START_STATES = {
    "nothing set up": lambda p: p,
    "ready, no report": lambda p: p.ready(),
    "a config that does not load": lambda p: p.ready().config("project: [\n"),
    "a report": lambda p: p.ready().traces().report(),
    "a run under way": lambda p: a_run(p.ready(), "collect", done=1) and p,
    "a run that failed": lambda p: a_run(p.ready(), "analyze", done=3, end="failed") and p,
    "a run that is done": lambda p: a_run(p.ready().traces().report(), "analyze", done=3, end="done") and p,
    "a report with no checks to lay out": lambda p: p.ready().traces().report(data=_no_checks()),
    "a report beside one of recordings from elsewhere": lambda p: _beside_far(p),
    "a regression compared with the check before (#1462)": lambda p: _compared(p),
    "a slowdown compared with the check before, with no limit (#1690)": lambda p: _slower_no_limit(p),
    # The one state whose figures say the launch's time: the head says the change (#1807).
    "a slowdown compared with the check before, within its limit": lambda p: _slower_no_limit(p, budget=5000.0),
    "an investigation under way, with one before it (#1462)": lambda p: p.ready().traces().report()
    .hunt(1, "why is it slow", reports=1, conclusion="the lock is held over a read")
    .hunt(2, "the list stutters", "open", reports=5, current=True),
}


def _compared(project):
    """A report slower than the one before it, compared, with each pill of
    the Before and after card: how sure, and what differed."""
    from tests.test_ui_after import compared, patched
    patched(compared(project.ready(), worse=True), runs=5, unlike=["environment-thermal"])
    return project


def _slower_no_limit(project, budget=None):
    """A report under no limit, or within `budget`, a launch of 712 ms,
    compared with one of 423 ms before it: the regression, headed by the
    change."""
    import json as json_
    from tests.test_ui_after import run
    before, after = (report_known(budget=budget, duration=ms) for ms in (423.0, 712.0))
    project.ready().report(data=after)
    folder = project.root / ".echolot" / "out"
    (folder / "before.json").write_text(json_.dumps(before), encoding="utf-8")
    code, _, err = run("compare", str(folder / "before.json"), str(folder / "report.json"), "-o", str(folder), "--html")
    check("the comparison was made", code == 0, err)
    return project


def _beside_far(project):
    """The scenario's report on the board, and one of recordings from a
    folder elsewhere: the list of reports holds both, in brief."""
    import json as json_
    project.ready().traces().report()
    folder = project.root / ".echolot" / "out" / "elsewhere"
    folder.mkdir(parents=True)
    (folder / "report.json").write_text(json_.dumps(report_known()), encoding="utf-8")
    return project


def _no_checks() -> dict:
    """A report read off its summary alone: no board to lay its checks out,
    and so the report's own card on the start page (#1516)."""
    data = report_known()
    data["detectors"], data["summary"] = [], {"detectors_run": 6, "detectors_fired": 6}
    return data


@pytest.mark.parametrize("state", list(START_STATES))
def test_the_start_page_writes_nothing_past_the_catalog(project, monkeypatch, marked, state):
    START_STATES[state](project)
    given = Given(monkeypatch, start_page, "render")
    page = _drawn(site_of(project))
    left = past_the_catalog(page, given.seen)
    check("every word is a message, or the project's and the engine's", not left, left)


def test_check_computer_writes_nothing_past_the_catalog(project, monkeypatch, marked):
    """The card of a computer that did not pass, as the run log draws it,
    and the rows a press brings back: a check that failed, a self-check that
    did not run, and all passed. A check's name and what it said are the
    engine's."""
    project.app().config().agents().doctor(failed=("the launch window",))
    given = Given(monkeypatch, start_page, "render")
    left = past_the_catalog(_drawn(site_of(project)), given.seen + ["the launch window"])
    check("the card: every word is a message, or the log's", not left, left)
    said = ["the launch window", "expected 3, got 4", "no trace_processor"]
    with i18n.use(marked):
        drawn = [doctor_page.rows(results, "/t/anew") for results in (
            [("a stand-in", None), ("the launch window", "expected 3, got 4")], [(NOT_RUN, "no trace_processor")],
            [("a stand-in", None)])]
    for html_ in drawn:
        left = past_the_catalog(html_, said)
        check("the rows: every word is a message, or the checks'", not left, left)


@pytest.mark.parametrize("state", list(start_here.HEADS))
def test_the_head_of_each_state_writes_nothing_past_the_catalog(project, adb, monkeypatch, marked, state):
    """The headline, the line under it, the figures and the primary button of
    each state `dash.layout` names (#1457)."""
    site = start_here._site(project, adb, state)
    given = Given(monkeypatch, start_page, "render")
    page = _drawn(site)
    check("the page is in the state", f'data-state="{state}"' in page, state)
    left = past_the_catalog(page, given.seen + ["Claude Code"])
    check("every word is a message, or the project's and the engine's", not left, left)


def test_the_causes_card_writes_nothing_past_the_catalog(marked):
    """The Causes card's rows: a cause with its cost and estimate, one with
    more places than its row names, one with neither, and more causes than
    the card shows (#1462). A place is said by its file and its lines."""
    import copy
    verdict = copy.deepcopy(fx.VERDICT)
    verdict["causes"][1]["where"] += ["feature/collection/src/main/java/com/example/app/data/ItemCache.kt:9"]
    verdict["causes"] += [{"title": f"Another cause {i}"} for i in range(4)]
    with i18n.use(marked):
        drawn = [start_page._causes_card({"found": {"hunt": {"n": 1, "verdict": verdict}}}, _link),
                 start_page._causes_card({"found": {"hunt": {"n": 1, "verdict": {"causes": []}}}}, _link)]
    places = [p.rpartition("/")[2] for c in verdict["causes"] for p in c.get("where") or ()]
    for html_ in drawn:
        left = past_the_catalog(html_, list(_strings(verdict)) + places)
        check("every word is a message, or the answer's", not left, left)


@pytest.mark.parametrize("state", list(SETUP_STATES))
def test_setting_a_project_up_writes_nothing_past_the_catalog(project, monkeypatch, marked, state):
    SETUP_STATES[state](project)
    given = Given(monkeypatch, start_page, "render")
    left = past_the_catalog(_drawn(site_of(project)), given.seen)
    check("every word is a message, or the project's and the engine's", not left, left)


def _link(name: str, **params: Any) -> str:
    return f"/t/{name}"


LIMITS = {
    "a field": {"can": True, "range": (0.1, 60.0), "seconds": "4.5", "scenario": "coldStart", "off": True, "seen": "a",
                "rest": "b", "line": 8, "under": "scenario", "kind": "change"},
    "a line to add": {"can": True, "range": (0.1, 60.0), "seen": "a", "rest": "b", "line": 9, "under": "scenario",
                      "kind": "insert", "off": False},
    "made with another limit": {"can": True, "range": (0.1, 60.0), "seen": "a", "rest": "b", "line": 8, "under": "scenario",
                                "behind": {"was": 500.0, "n": 3, "what": "read:coldStart", "hint": "3 launches to read."}},
    "nothing to read again": {"can": True, "range": (0.1, 60.0), "seen": "a", "rest": "b", "line": 8, "under": "scenario",
                              "behind": {"was": None, "n": 0}},
    "in local.yml": {"can": False, "why": "The limit is set in `local.yml`, which is yours.", "reason": "local"},
    "a line of its own": {"can": False, "why": "The line holds more than the limit.", "line": 8, "under": "scenario"},
    "no line": {"can": False, "why": "The file names no scenario.", "under": "scenario"},
}


@pytest.mark.parametrize("name", list(LIMITS))
def test_the_time_limit_writes_nothing_past_the_catalog(marked, name):
    found = LIMITS[name]
    with i18n.use(marked):
        drawn = [limit_page.beside(found, _link)["html"], limit_page.setting(found, _link)["html"]]
    for html_ in drawn:
        left = past_the_catalog(html_, _strings(found))
        check("every word is a message, or the reading's", not left, left)


@pytest.mark.parametrize("name", ["a field", "a line to add"])
def test_the_russian_limit_hint_writes_its_bounds_with_a_comma(name):
    """#1561: the hint under the limit's field read "От 0.1 до 60" on a
    Russian page, where every other figure takes a comma since #1532."""
    found = LIMITS[name]
    for code, low in (("ru", "0,1"), ("en", "0.1")):
        with i18n.use(code):
            hint = read(limit_page.setting(found, _link)["html"]).one("p", id=f"{limit_page.ID}-h").text
        check(f"{code}: the hint's bounds as the language writes them", hint.split(" ")[1] == low
              and ("0.1" in hint) == (code == "en"), hint)


SWITCHES = {
    "one scenario": {"can": True, "package": "com.example.app", "scenarios": ["startup"], "stays": ["project", "budget"],
                     "seen": "f", "gone": "scenario: startup", "comes": "scenario: launch", "backup": ".echolot/echolot.yml.kept",
                     "budget_ms": 4500},
    "several, and busy": {"can": True, "package": "com.example.app", "scenarios": ["startup", "scroll"], "stays": [],
                          "seen": "f", "gone": "...", "comes": "...", "backup": ".echolot/kept.yml",
                          "busy": "A check is running."},
    "cannot": {"can": False, "why": "The runner is set in `local.yml`.", "says": [("echolot scan", "it reads no module")]},
}


@pytest.mark.parametrize("name", list(SWITCHES))
def test_the_switch_to_the_build_on_the_phone_writes_nothing_past_the_catalog(marked, name):
    with i18n.use(marked):
        drawn = switch_page.render(SWITCHES[name], _link)
    left = past_the_catalog(drawn, _strings(SWITCHES[name]))
    check("every word is a message, or the reading's", not left, left)


LOOKS = {
    "several kinds": {"summary": "echolot found 5 recordings in /tmp/r.", "path": "/tmp/r", "action": "/t/far",
                      "look": "/t/look", "typed": "/tmp/r", "hint": "5 recordings, about a minute.", "command": "echolot analyze",
                      "whose": "The report is of the recordings.", "scenario": "coldStart", "scenarios": ["coldStart", "scroll"],
                      "group": "a", "groups": [{"key": "a", "title": "Startup", "text": "A macrobenchmark's."},
                                                {"key": "b", "title": "Other", "text": "Names that say nothing."}]},
    "one kind, held": {"summary": "echolot found 3 recordings.", "path": "/tmp/r", "action": "/t/far", "why": "A check runs.",
                       "hint": "", "whose": "Yours.", "scenarios": ["coldStart"], "groups": [{"key": "a", "text": "Three."}]},
    "folders inside": {"summary": "echolot found no recordings.", "look": "/t/look", "typed": "",
                       "inside": [("2026-11-20", "/tmp/r/2026-11-20", "5 recordings")]},
}


@pytest.mark.parametrize("name", list(LOOKS))
def test_recordings_in_a_folder_write_nothing_past_the_catalog(marked, name):
    with i18n.use(marked):
        drawn = [elsewhere_page.look(LOOKS[name], _link), elsewhere_page.on_start("/t/look", folder="/tmp/r"),
                 elsewhere_page.card({"plain": "Made from 3 launches.", "verdict": {"level": "fine", "text": "Fast."},
                                      "took_ms": 1920.0},
                                     _link),
                 elsewhere_page.card({"plain": "It does not read."}, _link)]
    for html_ in drawn:
        left = past_the_catalog(html_, list(_strings(LOOKS[name])) + ["Made from 3 launches.", "Fast.", "It does not read.",
                                                                       kit.verdict_word("fine")])
        check("every word is a message, or the reading's", not left, left)


def _report_states() -> dict[str, dict[str, Any]]:
    four = plain.annotate(make([entry(d, [row("main", 300.0 + 50 * i)]) for i, d in
                                enumerate(("main_thread_block", "main_thread_waits", "monitor_contention",
                                           "uninstrumented_cpu"))], budget=900.0))
    one = plain.annotate(make([entry("gc_pressure", []), entry("binder_txn", [row("Sync Worker", 41.0)])], runs=1))
    # The main thread's states, a process that came late, and an emulator's recordings.
    drawn = known()
    drawn["window"]["main_thread"] = {"on_cpu": 900.0, "sleeping": 600.0, "waiting_for_cpu": 120.0, "in_kernel": 100.0,
                                      "before_process_ms": 200.0, "window_ms": 1920.0}
    drawn["environment"] = {"emulator": True}
    return {"one red, two yellow, fine, not checked": known(), "four that need attention": four,
            "one recording, no limit": one, "nothing ran": plain.annotate(make([])),
            "the main thread, on an emulator": drawn}


@pytest.mark.parametrize("name", list(_report_states()))
def test_the_report_writes_nothing_past_the_catalog(monkeypatch, marked, name):
    """The report as a page on disk draws it: every tile, the dialog, the pill."""
    report = _report_states()[name]
    given = Given(monkeypatch)
    with i18n.use(marked):
        drawn = report_page.render(report)
    left = past_the_catalog(drawn, list(_strings(report)) + given.seen)
    check("every word is a message, or the report's", not left, left)


def test_the_report_the_server_shows_writes_nothing_past_the_catalog(project, monkeypatch, marked):
    """Served: its steps, the time limit beside the verdict, the links to Perfetto UI."""
    project.ready().traces().report()
    given = Given(monkeypatch, report_page, "render")
    left = past_the_catalog(_drawn(site_of(project), "report"), given.seen)
    check("every word is a message, or the report's", not left, left)


@pytest.fixture
def keyed(tmp_path, monkeypatch):
    """A language `qpk` whose every message opens with its own key between
    marks, `⟦report.why⟧Why it matters`: a page drawn in it names every
    message it holds, folded or not."""
    en = json.loads((PAGES / "locales" / "en.json").read_text(encoding="utf-8"))

    def mark(key: str, v: Any) -> Any:
        return {k: mark(key, x) for k, x in v.items()} if isinstance(v, dict) else f"⟦{key}⟧{v}"
    qpk = {k: (v if k.startswith("@") else mark(k, v)) for k, v in en.items()}
    qpk["@name"] = "Keyed"
    for code in i18n.languages():
        shutil.copy(PAGES / "locales" / f"{code}.json", tmp_path / f"{code}.json")
    (tmp_path / "qpk.json").write_text(json.dumps(qpk, ensure_ascii=False), encoding="utf-8")
    monkeypatch.setattr(i18n, "LOCALES", tmp_path)
    i18n.catalog.cache_clear(), i18n.rules.cache_clear()
    yield "qpk"
    i18n.catalog.cache_clear(), i18n.rules.cache_clear()


def _keys(page: str) -> set[str]:
    return set(re.findall(r"⟦([^⟧]+)⟧", page))


# Every message the report page held before its tiles became the dashboard's cards (#1465), in the states of
# `_report_states` on disk and served: a shorter page folds them under More and Details, and deletes none.
REPORT_KEYS = frozenset({
    "dig.cannot", "dig.noscript.cannot", "kit.agent.more_after", "kit.agent.more_before", "kit.agent.say",
    "kit.agent.sub", "kit.agent.ticked", "kit.agent.tip", "kit.agent.tip_lead", "kit.agent.why", "kit.ask.copy",
    "kit.ask.lead", "kit.ask.many", "kit.ask.paste", "kit.ask.text", "kit.ask.title", "kit.clear", "kit.close",
    "kit.copied", "kit.details", "kit.dig", "kit.less", "kit.pill.ticked", "kit.selected", "kit.selected_copy",
    "kit.tick.label", "kit.tick.off", "kit.tick.on", "level.fine", "level.move_marker", "level.need_attention_many",
    "level.needs_attention", "level.not_checked", "level.worth_a_look", "limit.before", "limit.does.change",
    "limit.label", "limit.range_off", "limit.seconds", "limit.set", "nav.after", "nav.answer", "nav.report",
    "nav.start", "report.budget.in_kernel", "report.budget.on_cpu", "report.budget.sleeping",
    "report.budget.waiting_for_cpu", "report.built_in", "report.checked", "report.checks_n", "report.checks_said",
    "report.checks_sub", "report.doc_title_of", "report.dots_label", "report.emulator", "report.fires.total",
    "report.group.fine", "report.group.grey_all", "report.hero_label", "report.in_all.launch",
    "report.k_of_n.launch", "report.key.each.launch", "report.key.fires", "report.key.median",
    "report.key.this.launch", "report.limit.allowed", "report.limit.k", "report.limit.label.launch",
    "report.limit.took.launch", "report.limit.none_set", "report.limit.sub.launch", "report.limit.with",
    "report.measured_one.launch", "report.measured_range.launch", "report.mt.sub", "report.mt.title",
    "report.no_threshold", "report.none", "report.norows.failed", "report.norows.fine", "report.noscript.file",
    "report.noscript.lead", "report.noscript.served", "report.one.launch", "report.rule.fine", "report.rule.marker",
    "report.rule.not_checked", "report.rule.red.launch", "report.rule.title", "report.rule.yellow.launch",
    "report.runs.fastest", "report.runs.median", "report.runs.slowest",
    "report.start.red_many", "report.start.red_many_go", "report.start.red_one", "report.start.red_one_go",
    "report.start.yellow_one", "report.start.yellow_one_go", "report.state.in_kernel", "report.state.on_cpu",
    "report.state.sleeping", "report.state.waiting_for_cpu", "report.tech.before_process",
    "report.tech.before_process_sub", "report.tech.every_row", "report.tech.of_window", "report.tech.sub",
    "report.tech.title", "report.tech.where", "report.tip.count", "report.tip.each.launch",
    "report.tip.found_in.launch", "report.tip.in_trace", "report.tip.longest_any.launch", "report.tip.median",
    "report.tip.share", "report.tip.share_of", "report.unit.median", "report.why", "top.language", "top.rail",
    "top.settings", "top.theme", "top.theme_dark", "top.theme_light"})


def test_every_message_the_report_held_is_still_on_it(project, keyed):
    """Folded or not, each is in the page: `<details>` holds its body in the
    markup, and a reader opens it."""
    with i18n.use(keyed):
        shown = set().union(*(_keys(report_page.render(r)) for r in _report_states().values()))
        # No limit, beside the field that sets one.
        shown |= _keys(report_page.render(_report_states()["one recording, no limit"], limit={"html": "<p></p>"}))
    project.ready().traces().report()
    shown |= _keys(get(site_of(project), "report", Cookie="echolot-lang=qpk").body)
    check("every message the report held is on it", REPORT_KEYS <= shown, sorted(REPORT_KEYS - shown))


def _compare_pages() -> list[str]:
    """The comparison drawn on disk in the states its cards differ in: checks
    that moved every way, read again since, with what a served page offers
    next; every movement there is; both rounds an emulator's; and work only
    one side has, in a note with its names folded."""
    from tests.test_compare_page import every_movement
    from tests.test_one_sided_names import JIT, side
    emulated = [json.loads(json.dumps(r)) for r in every_movement()]
    for r in emulated:
        r["environment"] = {"emulator": True}
    return [compare_page.render(comparison(*moves_known()), again={"at": "2026-03-02T10:00:00+00:00", "hunt": 3},
                                ahead={"report": "/t/report", "check": "",
                                       "dig": {"action": "/t/dig", "fields": "", "titles": ["A check"]}}),
            compare_page.render(comparison(*every_movement())),
            compare_page.render(comparison(*emulated)),
            compare_page.render(comparison(side([{"common": 30.0}] * 3), side([{"common": 30.0, JIT: 6.0}] * 3)))]


# Every message the comparison held before its tiles became the dashboard's cards (#1466), in the states of
# `_compare_pages` and served: a shorter page folds them under Details, and deletes none.
COMPARE_KEYS = frozenset({
    "answer.again.lead", "check.about.minute_half", "check.hint.launches", "cmp.after", "cmp.again.at",
    "cmp.again.holds_made", "cmp.again.read", "cmp.again.who_hunt", "cmp.ahead.agent", "cmp.ahead.check",
    "cmp.ahead.report", "cmp.ahead.report_said", "cmp.ahead.title", "cmp.ahead.worse", "cmp.became.gone",
    "cmp.became.larger", "cmp.became.new", "cmp.became.same", "cmp.became.smaller", "cmp.before",
    "cmp.colours_noted", "cmp.dig_worse", "cmp.doc_title", "cmp.doc_title_of", "cmp.emulator", "cmp.fig.came",
    "cmp.fig.gone", "cmp.fig.nothing", "cmp.key.limit", "cmp.name", "cmp.names", "cmp.norows.none",
    "cmp.norows.unchecked", "cmp.ov.better", "cmp.ov.label", "cmp.ov.same", "cmp.ov.worse", "cmp.quiet.fine",
    "cmp.quiet.unchecked", "cmp.rows.all", "cmp.rows.title", "cmp.rule.better.launch", "cmp.rule.better.run",
    "cmp.rule.better_k", "cmp.rule.gone", "cmp.rule.gone_k", "cmp.rule.same.launch", "cmp.rule.same.run",
    "cmp.rule.tail.launch", "cmp.rule.tail.run", "cmp.rule.title", "cmp.rule.unchecked", "cmp.rule.uncompared",
    "cmp.runs.launch", "cmp.runs.run", "cmp.section.said", "cmp.section.title", "cmp.side.after",
    "cmp.side.after_only", "cmp.side.before", "cmp.side.each_one.run", "cmp.side.fine", "cmp.side.kinds",
    "cmp.side.level", "cmp.side.ran", "cmp.tech.title", "cmp.tip.not_found", "cmp.tip.value", "cmp.vh.after",
    "cmp.vh.before", "cmp.win.title.launch", "cmp.win.title.run", "kit.details", "kit.less", "level.fine",
    "level.needs_attention", "level.not_checked", "level.worth_a_look", "move.better", "move.fine_both",
    "move.gone", "move.new", "move.no_change", "move.not_checked", "move.not_compared", "move.worse", "nav.after",
    "nav.answer", "nav.report", "nav.start", "report.checks_n", "report.key.each.launch", "report.key.each.run",
    "report.key.median", "report.rule.fine", "report.tip.each.launch", "report.tip.each.run", "report.tip.median",
    "report.unit.median", "report.why", "start.again.button", "start.see_report", "top.language", "top.rail",
    "top.theme", "top.theme_dark", "top.theme_light"})


def test_every_message_the_comparison_held_is_still_on_it(project, keyed):
    """Folded or not, each is in the page: `<details>` holds its body in the
    markup, and a reader opens it."""
    from tests.test_ui_after import compared
    with i18n.use(keyed):
        shown = set().union(*(_keys(p) for p in _compare_pages()))
    compared(project.ready())
    shown |= _keys(get(site_of(project), "after", Cookie="echolot-lang=qpk").body)
    check("every message the comparison held is on it", COMPARE_KEYS <= shown, sorted(COMPARE_KEYS - shown))


# Every message the answer page held before its tiles became the dashboard's cards (#1467), in every state of
# `answer_fixture.states`, on disk with a command to copy and without one, and as a served page draws it: a shorter
# page folds them under Details, and deletes none.
ANSWER_KEYS = frozenset({
    "answer.about", "answer.about.asked", "answer.about.closed", "answer.about.closed_after", "answer.about.files",
    "answer.about.files_k", "answer.about.files_n", "answer.about.gone", "answer.about.in_all",
    "answer.about.opened", "answer.about.rounds", "answer.about.scenario", "answer.about.since",
    "answer.about.title", "answer.about.touched", "answer.after", "answer.again.command", "answer.again.file",
    "answer.again.lead", "answer.against.none", "answer.against.none_title", "answer.behind",
    "answer.claim.none_added", "answer.claim.removed", "dash.causes.sure.high", "dash.causes.sure.medium",
    "answer.count.recording", "answer.count.report", "answer.count.round", "answer.count.row", "answer.do.back",
    "answer.do.what", "answer.do.where", "answer.doc_title_of", "answer.fact.fired",
    "answer.fact.markers", "answer.fact.no_markers", "answer.fact.recorded.launch", "answer.fact.takes.launch",
    "answer.folds.rounds", "answer.folds.ruled_out", "answer.found.free_one", "answer.found.legend",
    "answer.found.many", "answer.found.one", "answer.found.title", "answer.free.no_measure", "answer.free.said",
    "answer.free.title", "answer.gone_at", "answer.head.open_lead", "answer.how_sure", "answer.left.abandoned",
    "answer.lists.also", "answer.lists.ruled_out", "answer.loop.empty", "answer.loop.fills", "answer.loop.one",
    "answer.measured", "answer.meter", "answer.mk.clean_claim", "answer.mk.clean_title", "answer.nothing.text",
    "answer.nothing.title", "answer.piece.else.launch", "answer.piece.median.launch", "answer.piece.note",
    "answer.piece.rest.launch", "answer.piece.round", "answer.piece.share.launch", "answer.range", "answer.round",
    "answer.round_cites", "answer.round_source", "answer.rounds.none", "answer.rounds.so_far",
    "answer.rounds_so_far", "answer.rounds_went", "answer.source.check", "answer.source.temporary",
    "answer.state.finished", "answer.state.left", "answer.state.open", "answer.text_only", "answer.tip.own",
    "answer.trust.changed", "answer.trust.costs", "answer.trust.looked", "answer.trust.looked_k",
    "answer.trust.lost", "answer.trust.lost_then", "answer.trust.lost_title", "answer.trust.not_measured",
    "answer.trust.nothing_against", "answer.trust.points", "answer.trust.there", "answer.trust.there_title",
    "answer.trust.title", "answer.trust.unsaid", "kit.copied", "kit.copy", "kit.details", "kit.less",
    "kit.place.in", "kit.selected_copy", "nav.short.after", "nav.short.answer", "nav.short.report",
    "nav.short.start", "report.k_of_n.launch", "report.key.each.launch", "report.key.median", "report.tip.count",
    "report.tip.each.launch", "report.tip.found_in.launch", "report.tip.longest_any.launch", "report.tip.median",
    "report.tip.share_of", "report.unit.median", "top.rail", "top.settings", "top.theme", "top.theme_dark",
    "top.theme_light"})


def test_every_message_the_answer_held_is_still_on_it(keyed, demo_report):
    """Folded or not, each is in the page: `<details>` holds its body in the
    markup, and a reader opens it. The two short lines the cards say in its
    place are on it too."""
    with i18n.use(keyed):
        shown: set[str] = set()
        for hunt, reports in fx.states(demo_report).values():
            for again in (fx.AGAIN, None):
                shown |= _keys(answer_page.render(hunt, reports, again=again))
            shown |= _keys(answer_page.render(hunt, reports, again=fx.AGAIN, steps=fx.STEPS, local_time=True,
                                              action_html='<button type="button" class="btn primary">x</button>'))
    check("every message the answer held is on it", ANSWER_KEYS <= shown, sorted(ANSWER_KEYS - shown))
    check("and the lines that say in short what its Details say at length",
          {"answer.against.none_short", "answer.do.estimate_k"} <= shown)


def _start_keys(tmp_path: Path, monkeypatch) -> set[str]:
    """Every message the start page holds in the states of `START_STATES`
    and of `start_here.HEADS`, with several devices to pick from, after a
    check within its limit, and in
    the offer of the build on the phone after a macrobenchmark's round that
    wrote no trace: drawn in a language that names its keys."""
    shown: set[str] = set()
    pages = [*((f"start {s}", lambda p, adb, s=s: site_of(START_STATES[s](p))) for s in START_STATES),
             *((f"head {s}", lambda p, adb, s=s: start_here._site(p, adb, s)) for s in start_here.HEADS)]

    def several(p: Project, adb: Adb) -> ui.Site:
        adb.listing = ONE + EMULATOR
        return site_of(p.ready())

    def within(p: Project, adb: Adb) -> ui.Site:
        adb.listing = ONE
        a_run(p.ready().traces().report(within=True), "analyze", done=3, end="done")
        return site_of(p)
    for name, site in [*pages, ("several devices", several), ("a check within its limit", within)]:
        root = tmp_path / re.sub(r"\W+", "-", name)
        root.mkdir()
        monkeypatch.chdir(root)
        shown |= _keys(get(site(Project(root), Adb(monkeypatch)), Cookie="echolot-lang=qpk").body)
    with i18n.use("qpk"):
        shown |= _keys(kit.document("t", start_page._switch("/t/switch"), css=(), js=()))
    return shown


# Every message the start page held before its long explanations went into the drawers More opens (#1456), in the
# states of `_start_keys`: what explains a part at length moved, and none is deleted. The run's card (#1459) says
# no launch count and no sentence of a failed recording's end of its own: the line under the head says them. While a
# check runs there is no Check card, so no line that its fold for a folder waits. A state draws only the cards its
# layout names (#1504): the Check card's own button and the reasons it gives only where the head's button is another
# one (the label, a self-check that failed, a project not set up, an agent digging), the step that resumes an
# investigation and the empty Reports card are in no state; the head's button says them. Nor is why Check again
# waits for an open investigation: the answer's head leaves out a press it cannot make (#1506). A run that left the
# report the board shows has no card (#1565): the board says its counts, so the short version and its steps are in
# no state; the answer to how far a run is (`/check/state`) still says them. The run that failed in these states
# printed nothing, so its row says so in one line, with no Output to unfold (#1593, #1603); the command that printed
# a line, with its file and what to do about what it printed, is `test_ui_check.py`'s. Its launches were all recorded
# and its reading failed, so its head says the reading did not finish and its card only what was kept (#1603); a
# recording that stopped short is `test_ui_dash.py`'s.
# The open investigation is the Investigation card's (#1462), and the list has the others: that one of them is
# open, what its link was called, and the line of an agent at work with the way to its page, are in no state;
# the card says them.
START_KEYS = frozenset({
    "check.about.minute", "check.about.minute_half", "check.end.analyze_kept",
    "check.hint.four_a_side",
    "check.hint.launches", "check.hint.then", "check.note.watch",
    "dash.<wbr>sub.<wbr>answer",
    "dash.<wbr>sub.<wbr>hunting", "dash.<wbr>sub.<wbr>rec_failed_at", "dash.<wbr>sub.<wbr>recording",
    "dash.<wbr>sub.<wbr>setup", "dash.<wbr>head.<wbr>answer", "dash.<wbr>head.<wbr>hunting", "dash.<wbr>head.<wbr>no_phone", "dash.<wbr>head.<wbr>pc_failed",
    "dash.<wbr>head.<wbr>pick_phone", "dash.<wbr>head.<wbr>ready", "dash.<wbr>head.<wbr>rec_failed_at",
    "dash.<wbr>head.<wbr>read_failed",
    "dash.<wbr>head.<wbr>recording", "dash.<wbr>head.<wbr>took", "dash.<wbr>head.<wbr>setup", "dash.kpi.attention",
    "dash.kpi.limit", "dash.kpi.took.launch", "dash.kpis", "dash.primary.check", "dash.primary.check_again",
    "dash.primary.dig", "dash.primary.doctor", "dash.primary.setup", "dash.primary.stop", "dash.ready.app",
    "dash.ready.app_not_ready", "dash.ready.computer",
    "dash.ready.more", "dash.ready.not_checked", "dash.ready.phone", "dash.ready.phone_not_ready", "dash.ready.phones",
    "dash.ready.title", "dash.skip", "doctor.failed_of", "doctor.press", "doctor.running", "doctor.sub",
    "doctor.title", "elsewhere.folder_label", "elsewhere.lead", "elsewhere.look", "elsewhere.placeholder",
    "elsewhere.title", "kit.copied", "kit.copy", "kit.selected", "kit.selected_copy", "limit.again",
    "limit.before", "limit.behind.lead", "limit.behind.text", "limit.does.change", "limit.range_off", "limit.seconds",
    "limit.set", "limit.was.some", "nav.after", "nav.answer", "nav.report", "nav.short.after", "nav.short.answer",
    "nav.short.report", "nav.short.start", "nav.start", "project_setup.answer.launch",
    "project_setup.answer.launch_text", "project_setup.cannot.no_app", "project_setup.first.install",
    "project_setup.hint.init", "project_setup.install.or_task_once", "project_setup.other.init",
    "project_setup.other.init_how", "project_setup.writes.agent", "project_setup.writes.config",
    "project_setup.writes.notes", "ready.ago.just_now", "ready.app.none", "ready.app.ok", "ready.computer.ok",
    "ready.computer.unchecked", "ready.hunt.kept_one", "ready.hunt.recorded",
    "ready.inv.answer", "ready.lead.app", "ready.lead.computer",
    "ready.lead.phone", "ready.next.no_app", "ready.phone.connected", "ready.phone.not_ready",
    "ready.phone.several", "ready.repo_read", "ready.report.made",
    "ready.runs.launch", "ready.state.green", "ready.state.grey", "ready.state.red", "ready.state_said.green",
    "ready.state_said.grey", "ready.state_said.red", "ready.times.once", "setup.app.found_in_variant",
    "setup.app.lead", "setup.cannot.lead", "setup.cannot.title", "setup.going", "setup.limit.hint", "setup.says",
    "setup.writes.new", "setup.writes.same_init", "setup.writes.text", "setup.writes.title",
    "start.cell.done", "start.cell.failed", "start.cell.launch", "start.cell.now", "start.cell.wait",
    "start.cells_label", "start.choices", "start.commands.label", "start.commands.text", "start.count.label",
    "start.count.wrong", "start.device.emulator_note", "start.device.found_pick", "start.device.label",
    "start.device.label_emulator", "start.device.writes", "start.ended.failed", "start.form.why_row", "start.inv.page_label", "start.inv.report",
    "start.inv.report_label", "start.invs.lead",
    "start.invs.title", "start.launch.recording", "start.launches.how", "start.launches.label", "start.launches.where",
    "start.next", "start.ready_label", "start.refresh", "start.refresh_hint", "start.reports.title",
    "start.see_report", "start.settings.each", "start.settings.intro",
    "start.settings.intro_limit", "start.settings.read_from", "start.settings.title", "start.step.analyze",
    "start.switch.go", "start.switch.lead", "start.switch.text", "start.then_label", "top.language",
    "top.phone", "top.rail", "top.settings", "top.theme", "top.theme_dark", "top.theme_light", "unit.s",
    "dash.check.title", "dash.check.fewer", "dash.check.more", "dash.run.launches", "dash.run.silent"})


def test_every_message_the_start_page_held_is_still_on_it(tmp_path, monkeypatch, keyed):
    """Each is in the page's markup: a drawer that is closed holds its body
    there, and More opens it."""
    shown = _start_keys(tmp_path, monkeypatch)
    check("every message the start page held is on it", START_KEYS <= shown, sorted(START_KEYS - shown))


def test_a_build_verdict_sets_its_path_in_code_and_reads_whole_in_russian(project):
    """#1708: in All settings › Build to measure, the file a verdict names,
    `app/src/main/AndroidManifest.xml`, is in code as every name on the page
    is, in English and in Russian; and the Russian debug verdict has one
    colon, not two in a row."""
    START_STATES["ready, no report"](project)
    project.doctor()
    for code in ("ru", "en"):
        page = get(site_of(project), "", Cookie=f"echolot-lang={code}").body
        drawer = re.search(r'<div class="drawer" id="settings".*?(?=<div class="drawer"|<script>)', page, re.S).group(0)
        row = re.search(r"<dt>(?:Сборка для замеров|Build to measure)</dt><dd>(.*?)</dd>", drawer, re.S).group(1)
        check(f"the manifest's path in code ({code})", re.search(r"<code[^>]*>app/src/main/AndroidManifest.xml</code>", row)
              is not None, row)
        if code == "ru":
            check("one colon in the debug verdict", "нет — отладочная, в ней среда выполнения работает медленнее и "
                  "иначе" in html.unescape(re.sub(r"<[^>]+>", "", row)), row)

def test_the_russian_page_names_dig_deeper_one_way(project):
    """#1728: the Russian page named one action two ways, «Копать глубже»
    on the head's button and «Копнуть глубже» on the agent's tile and its
    quote. Every message that names it says «Копать глубже»."""
    named = {k: v for k, v in i18n.catalog("ru").items() if isinstance(v, str) and "Копнуть" in v}
    check("no message names it «Копнуть глубже»", not named, named)
    START_STATES["a report"](project)
    start = html.unescape(get(site_of(project), "", Cookie="echolot-lang=ru").body)
    report = html.unescape(get(site_of(project), "report", Cookie="echolot-lang=ru").body)
    check("the start page's button says «Копать глубже»", "Копнуть" not in start and "Копать глубже" in start)
    check("and the report's button and the agent's tile", "Копнуть" not in report
          and "Копать глубже с агентом" in report and report.count("Копать глубже") >= 2,
          report.count("Копать глубже"))

def test_a_moment_in_perfetto_ui_writes_nothing_past_the_catalog(monkeypatch, marked):
    given = Given(monkeypatch)
    moment = timeline_mod.Moment("the longest occurrence", "main_thread_waits", "worker_pool_#", 0,
                                 "t0.perfetto-trace", 1_000_000, 2_000_000, tid=7, thread="main")
    with i18n.use(marked):
        drawn = timeline_page.render(moment, "/t/trace")
    left = past_the_catalog(drawn, given.seen + [moment.detector or ""])
    check("every word is a message, or the moment's", not left, left)


@pytest.mark.parametrize("state", ["many", "one", "nothing", "long", "text", "open", "open-empty", "left", "gone"])
def test_the_agents_answer_writes_nothing_past_the_catalog(monkeypatch, marked, demo_report, state):
    """The answer in each state a page can be in: its causes, the trust, the
    rounds, what was ruled out, a text, an open or an abandoned one."""
    hunt, reports = fx.states(demo_report)[state]
    given = Given(monkeypatch)
    monkeypatch.setattr(verdict_mod, "unresolved_text", given._said(verdict_mod.unresolved_text))
    monkeypatch.setattr(verdict_mod, "places", given._said(verdict_mod.places))
    with i18n.use(marked):
        drawn = answer_page.render(hunt, reports, again=fx.AGAIN)
    left = past_the_catalog(drawn, list(_strings([hunt, reports])) + given.seen)
    check("every word is a message, or the investigation's", not left, left)


@pytest.mark.parametrize("limit", [False, True], ids=["read again", "read again with a new limit"])
def test_the_comparison_writes_nothing_past_the_catalog(monkeypatch, marked, limit):
    """The comparison of two reports where checks moved every way, its
    "After" read again since, with the same config or a new time limit."""
    cmp = comparison(*moves_known())
    given = Given(monkeypatch)
    with i18n.use(marked):
        drawn = compare_page.render(cmp, again={"at": "2026-03-02T10:00:00+00:00", "hunt": 3, "limit": limit},
                                    ahead={"report": "/t/report", "check": "",
                                           "dig": {"action": "/t/dig", "fields": "", "titles": ["A check"]}})
    left = past_the_catalog(drawn, list(_strings(cmp)) + given.seen + ["A check"])
    check("every word is a message, or the comparison's", not left, left)


@pytest.fixture
def digging(tmp_path, monkeypatch, adb):
    """A project an agent can be started in from the page (`test_ui_dig`)."""
    monkeypatch.chdir(tmp_path)
    project = Project(tmp_path).app().config(ui_dig.CONFIG).agents().doctor().traces().report()
    for rel in dig_mod.LAYER:
        (tmp_path / rel).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / rel).write_text("the layer echolot init installs\n", encoding="utf-8")
    return project


def _served(reply: ui.Reply) -> str:
    check("a page", reply.status in (200, 404), (reply.status, reply.body[:300]))
    return reply.body


@pytest.mark.parametrize("install", [None, "./gradlew :app:installRelease", "scripts/install.sh"])
def test_dig_deeper_from_the_report_writes_nothing_past_the_catalog(digging, monkeypatch, marked, install):
    """The way to it on the report, the screen before it starts, and the
    same for Codex beside Claude Code: with no command that installs the
    build, with one, and with one the agent may not run."""
    monkeypatch.setattr(dig_mod, "changed_files", lambda root: 2)
    if install:
        digging.config(ui_dig.CONFIG.replace("\n\nscenario:", f"\n  install: {install}\n\nscenario:", 1))
    site, _, _ = ui_dig.serving(digging)
    given = Given(monkeypatch, report_page, "render")
    lang = {"Cookie": "echolot-lang=qps"}
    for drawn in (_served(get(site, "report", **lang)),
                  _served(ui_dig.press(site, "dig/ask", ui_dig.ticked("main_thread_waits"), **lang))):
        left = past_the_catalog(drawn, given.seen + ["Claude Code", "you@example.com", "2.1.300",
                                                     *([install] if install else [])])
        check("every word is a message, or the run's", not left, left)


@pytest.mark.parametrize("end", [None, "stopped", "failed", "done"])
def test_an_agent_at_work_and_how_it_ended_writes_nothing_past_the_catalog(digging, monkeypatch, marked, end):
    """The agent on its investigation's page, while it runs and once it
    ended, and what the start page says of it."""
    ui_dig.a_dig(digging, end=end, log="the agent's last words\n")
    site, _, _ = ui_dig.serving(digging)
    given = Given(monkeypatch, answer_page, "render")
    monkeypatch.setattr(start_page, "render", given._spy(start_page.render))
    lang = {"Cookie": "echolot-lang=qps"}
    for path in ("hunt/1/answer", "", "dig/state"):
        left = past_the_catalog(_served(get(site, path, **lang)), given.seen + ["Claude Code"])
        check(f"/{path}: every word is a message, or the run's", not left, left)


def test_what_an_agent_left_writes_nothing_past_the_catalog(marked):
    """What it left in the code and outside the folders it may edit, what it
    was refused and what it spent, in each form the panel has."""
    seen = {"status": "stopped", "title": "Stopped.", "text": "It was ended.", "ran": 600, "cost": "$1.20",
            "client": "codex", "cached": "40%", "who": "Codex", "can_unmark": True, "can_close": True,
            "denied": ["git push", "curl https://example.com\nmore"], "answered": False,
            "said": {"who": "Codex", "lines": ["done"], "log": ".echolot/log/dig.agent.log"},
            "left": {"markers": 3, "removable": 2, "files": ["a.kt", "b.kt"], "lines": 0, "kept": ["c.kt:4"]},
            "outside": {"checked": True, "allowed": ["app/src/main"],
                        "files": [{"path": "build.gradle", "how": "changed"}, {"path": "x.kt", "how": "new"}]}}
    lines = {**seen, "left": {"markers": 0, "removable": 0, "files": [], "lines": 2, "kept": []},
             "outside": {"checked": True, "allowed": [], "files": []}, "client": "claude", "answered": True}
    running = {"status": "running", "phase": {"key": "build", "words": "Building the app", "for": 130},
               "stuck": True, "quiet": 700, "rounds": 2, "ran": 900, "who": "Codex", "ends_idle": 1800, "hunt": 1}
    with i18n.use(marked):
        drawn = [dig_page.panel(seen, _link), dig_page.panel(lines, _link), dig_page.panel(running, _link),
                 dig_page.progress(running), dig_page.on_start(running, _link),
                 dig_page.on_start({**seen, "hunt": 1}, _link), dig_page.panel({**running, "stopping": True,
                                                                                 "idle": True}, _link)]
    for html_ in drawn:
        # The phase's words are the CLI's: the page says them from the catalog (#1600).
        left = past_the_catalog(html_, list(_strings([seen, lines, {**running, "phase": {}}])))
        check("every word is a message, or the run's", not left, left)


@pytest.mark.parametrize("path", ["nowhere", "answer", "after", "hunt/7/answer", "report/nowhere", "timeline/9",
                                  "hunt/1/report/1", "elsewhere"])
def test_the_servers_own_notices_write_nothing_past_the_catalog(project, monkeypatch, marked, path):
    """A page of no address, and each page with nothing to show yet: what
    the server says is its own words, from the catalog."""
    given = Given(monkeypatch)
    left = past_the_catalog(_drawn(site_of(project.ready()), path), given.seen)
    check("every word is a message", not left, left)


def test_a_press_with_nothing_to_go_on_is_answered_in_the_language_of_the_request(project):
    """A look with no folder named, and an agent no page starts."""
    site = site_of(project.ready().traces().report())
    look = press(site, "elsewhere/look", {"folder": ""}, Cookie="echolot-lang=ru")
    check("a folder to name, in Russian", look.status == 400 and "Укажите папку с записями" in look.body)
    agent = press(site, "dig/with/nobody/ask", {"pick.main_thread_waits": "1"}, Cookie="echolot-lang=ru")
    check("no such agent, in Russian", "Такого агента нет" in agent.body, agent.body[-400:])


@pytest.mark.parametrize("why, sent", [
    ("another name", {"Host": "elsewhere.example"}),
    ("no token", None),
    ("another page", {"Origin": "http://elsewhere.example"}),
])
def test_a_refusal_is_in_the_language_of_the_request(project, why, sent):
    site = site_of(project.ready())
    headers = {"Host": site.host, "Accept-Language": "ru", **(sent or {})}
    method = "POST" if why == "another page" else "GET"
    target = "/wrong-token/" if sent is None else f"/{site.token}/check"
    reply = ui.answer(site, method, target, headers, b"")
    check(f"{why}: refused, in Russian", reply.status == 403 and reply.body.startswith("echolot ui: отказано."), reply.body)


def _launch(i: int, state: str, **more: Any) -> dict[str, Any]:
    return {"launch": i, "state": state, "name": f"Launch {i}", "note": "", **more}


def test_a_launch_under_way_writes_nothing_past_the_catalog(marked):
    """The run as `start.js` puts it in place: the launches, the stages of the
    one under way, a wait for the phone in numbers."""
    stages = [{"id": "cool", "name": "Cool down", "state": "now", "elapsed": 40},
              {"id": "record", "name": "Record", "state": "wait"}]
    cool = {"c": 41.2, "target_c": 38.0, "rest_c": 36.0, "waited": 120, "limit_s": 300, "sensor": "battery",
            "seen": [(0, 42.0), (60, 41.5), (120, 41.2)]}
    rows = [_launch(1, "done", cooled={"end": "limit", "c": 39.5, "s": 300, "target_c": 38.0}),
            _launch(2, "now", stages=stages, cool=cool, elapsed=40, note="waiting for the phone to cool down…"),
            _launch(3, "wait"), {"name": "Reading the recordings", "note": "", "state": "wait"}]
    recording = [_launch(1, "done"), _launch(2, "now", elapsed=12, note="recording…", window={"at": 3.0, "of": 10.0},
                                              stages=[{"id": "record", "name": "Record", "state": "now", "elapsed": 3}])]
    with i18n.use(marked):
        for drawn in (start_page.live(rows), start_page.live(recording)):
            left = past_the_catalog(drawn, _strings([rows, recording]))
            check("every word is a message, or the run's", not left, left)


# --- a run on the start page, in another language (#1391) ------------------------------------------------------------

def _runs_on_the_start_page() -> str:
    """The start page's run block at the moments that say the most: a round building, on the phone with launches
    written, gathered and read, and one that failed; a run of launches with every stage drawn and one that is slow;
    a comparison with an investigation's round; and recordings read from a folder."""
    from echolot import check as check_mod
    from echolot.pages import start_page
    t0 = 1_796_200_000.0
    stages = ["cool", "build", "phone", "launches", "collect"]

    def a_run(mode: str, collect: str = "running", analyze: str = "waiting", against: dict | None = None) -> dict:
        steps = [{"id": "collect", "status": collect, "started": t0},
                 {"id": "analyze", "status": analyze, **({"started": t0 + 200} if analyze != "waiting" else {})},
                 {"id": "compare", "status": "waiting"}]
        what = {"do": "record", "scenario": "startup", "mode": mode, "launches": None if mode == "gradle" else 3,
                "expect": 5, **({"against": against} if against else {})}
        return {"job": "check", "status": "running" if "failed" not in (collect, analyze) else "failed", "started": t0,
                "what": what, "steps": steps}

    base = {"scenario": "startup", "mode": "gradle", "started": t0 + 1, "pid": 1, "iterations": None, "done": 0,
            "stages": stages}
    took = {"s": {"stop": 1.0, "cool": 0.0, "trace": 1.5, "open": 2.0, "record": 10.0, "save": 4.0}}
    pieces = [
        check_mod.rows(a_run("gradle"), {**base, "phase": "build", "stage_at": t0 + 20}, now=t0 + 95),
        check_mod.rows(a_run("gradle", against={"hunt": 4, "round": 1}),
                       {**base, "phase": "phone", "stage_at": t0 + 160, "written": 2}, now=t0 + 4000),
        check_mod.rows(a_run("gradle", collect="done", analyze="running"),
                       {**base, "phase": "collect", "finished": t0 + 190, "exit": 0, "traces": 5, "written": 5},
                       now=t0 + 230),
        check_mod.rows(a_run("gradle", collect="failed"), {**base, "phase": "phone", "stage_at": t0 + 160, "written": 2,
                                                           "finished": t0 + 170}, now=t0 + 230),
        check_mod.rows(a_run("launch"), {"scenario": "startup", "mode": "launch", "started": t0 + 1, "pid": 1,
                                         "iterations": 3, "done": 1, "took": [took], "spent": {"stop": 1.0, "cool": 0.0},
                                         "stages": ["stop", "cool", "trace", "open", "run", "record", "save"],
                                         "stage": "trace", "stage_at": t0 + 20}, now=t0 + 40),
    ]
    folder = {"job": "check", "status": "running", "started": t0, "what": {"do": "elsewhere", "folder": "/tmp/x"},
              "steps": [{"id": "analyze", "status": "running", "started": t0}]}
    pieces.append(check_mod.rows(folder, None, now=t0 + 7))
    counted = a_run("launch")
    counted["what"]["launches"] = None
    pieces.append(check_mod.rows(counted, {"scenario": "startup", "mode": "launch", "started": t0 + 1, "pid": 1,
                                           "iterations": None, "done": 0}, now=t0 + 9))
    return "".join(start_page.live(rows) for rows in pieces)


def _shown(markup: str) -> str:
    text = html.unescape(re.sub(r"<[^>]+>", " ", re.sub(r'\sdata-[a-z-]+="[^"]*"', "", markup)))
    return re.sub(r"[ \t\n]+", " ", text)


def test_a_run_on_the_start_page_names_its_stages_steps_and_times_in_the_readers_language():
    """The block of a run on the start page said its stages, its steps and its times in English on a Russian page:
    "Launching", "Reading the recordings", "уже 2 min 48 s" (#1391). Every one of them is a message of the catalogs
    now, and a Russian page shows none of the English."""
    from echolot import check as check_mod
    english = [name for name, _ in check_mod.STAGE_WORDS.values()] + [
        "Reading the recordings", "Comparing with", "The recording", "recordings gathered", "did not finish",
        "so far", "reading…", "running…", "Longer than"]
    with i18n.use("en"):
        en = _shown(_runs_on_the_start_page())
    check("in English the block says what it said", all(word in en for word in (
        "Launching", "Building the app", "Reading the recordings", "Comparing with round 1 of investigation #4",
        "5 recordings gathered", "1 min 35 s so far", "Did not finish", "The recording running…")), en)
    for code in i18n.languages():
        if code == "en":
            continue
        with i18n.use(code):
            shown = _shown(_runs_on_the_start_page())
        check(f"{code}: no stage, step or state in English", not [w for w in english if w in shown],
              [w for w in english if w in shown])
        check(f"{code}: no time in English units", not re.search(r"\d\s(s|min|h|days?)\b", shown),
              re.findall(r"\d\s(?:s|min|h|days?)\b[^.]{0,20}", shown))
    with i18n.use("ru"):
        ru = _shown(_runs_on_the_start_page())
    check("ru: the stages, the steps and the times in Russian", all(word in ru for word in (
        "Запускаем", "Собираем приложение", "Чтение записей", "Сравнение с раундом 1 расследования #4",
        "Собрано 5 записей", "уже 1\u00a0мин 35\u00a0с", "Не завершено", "Запись идёт…")), ru)


def _texts(value: Any) -> Iterable[str]:
    """A message's text: the string, or each plural form of it."""
    if isinstance(value, dict):
        for form in value.values():
            yield from _texts(form)
    elif isinstance(value, str):
        yield value


def test_marking_a_check_for_the_agent_has_one_verb_on_every_page():
    """The report's checks and the start page's board mark a check for an
    agent with the same verb, the one of the board's flag (#1514): no
    English message of `echolot ui` says "tick" for it, and in every
    catalog the report's word for the flag is the one the board asks for."""
    catalogs = {path.stem: json.loads(path.read_text(encoding="utf-8"))
                for path in sorted((PAGES / "locales").glob("*.json"))}
    ticks = [(key, text) for key, value in catalogs["en"].items() if not key.startswith("@")
             for text in _texts(value) if re.search(r"\btick(s|ed|ing)?\b", text, re.I)]
    check("no English message says tick for marking a check", ticks == [], ticks)
    check("the report's word is Flag", catalogs["en"]["kit.tick.off"] == "Flag"
          and catalogs["en"]["kit.tick.on"] == "Flagged")
    for code, words in catalogs.items():
        verb = words["kit.tick.off"].strip().lower()
        check(f"{code}: the board asks for the report's verb", verb[:5] in words["dash.agent.none"].lower(),
              (verb, words["dash.agent.none"]))


# What All settings wrote in English on a page in Russian (#1548): the names of its rows, its sentences, and the
# words around `echolot`'s own lines.
SETTINGS_ENGLISH = ("Config", "Build to measure", "How it runs on the phone", "What is measured", "Runs",
                    "Each run records for", "Time limit", "Thresholds", "Toolchain", "The next step",
                    "Recordings and reports", "Investigations", "All 17 checks run on their built-in thresholds",
                    "the default", "The report's first line holds", "built-in", "no threshold", "ago, passed",
                    "newest", "none open", "Measure on it", "once per run")


def _visible_outside_code(markup: str) -> str:
    """The text of a piece of a page as a reader sees it, without what is
    in code: a command, a key, a path or a line the terminal prints."""
    markup = re.sub(r"<(code|pre)\b[^>]*>.*?</\1>", " ", markup, flags=re.S)
    markup = re.sub(r'<span class="who">.*?</span>', " ", markup, flags=re.S)
    return " ".join(html.unescape(re.sub(r"<[^>]+>", " ", markup)).split())


def test_fix_the_config_quotes_the_parsers_words_apart_from_the_pages_sentence(project):
    """#1676: the step of a config that does not parse ran the parser's
    English on at the end of the page's sentence, "… затем нажмите
    «Обновить»: echolot.yml: does not parse (line 2, …)". The sentence ends
    on its own, in the page's language; echolot's line is quoted under it,
    in code, as the terminal prints it."""
    project.app().config("project: [\n").agents().doctor()
    for code, ends in (("ru", "затем нажмите «Обновить»."), ("en", "then press Refresh.")):
        page = get(site_of(project), "", Cookie=f"echolot-lang={code}").body
        step = re.search(r'<section[^>]*aria-labelledby="next-h".*?</section>', page, re.S).group(0)
        sentence = _visible_outside_code(re.search(r'<p class="measure">.*?</p>', step, re.S).group(0))
        check(f"the sentence ends on its own ({code})", sentence.endswith(ends) and "parse" not in sentence, sentence)
        quoted = re.search(r'<p class="says"><span class="who">echolot</span> <code class="out">(.*?)</code></p>', step, re.S)
        check(f"and the parser's words are quoted in code under it ({code})",
              quoted is not None and "echolot.yml: does not parse (line 2, column 1)" in html.unescape(quoted.group(1)),
              step[:600])
        check(f"nothing of the parser's past the code ({code})", "does not parse" not in _visible_outside_code(step), step)

@pytest.mark.parametrize("state", ["ready, no report", "a report"])
def test_all_settings_is_said_in_the_pages_language(project, state):
    """The drawer of a page in Russian says its rows, its sentences and the
    words of each threshold in Russian; `echolot`'s own lines under a row,
    and every command, key, path and version, stay as they are, in code."""
    START_STATES[state](project)
    project.doctor()
    page = get(site_of(project), "", Cookie="echolot-lang=ru").body
    drawer = re.search(r'<div class="drawer" id="settings".*?(?=<div class="drawer"|<script>)', page, re.S).group(0)
    shown = _visible_outside_code(drawer)
    left = [said for said in SETTINGS_ENGLISH if re.search(rf"\b{re.escape(said)}\b", shown)]
    check("no English past the code", not left, (left, shown[:600]))
    check("the rows' names in Russian", all(name in shown for name in ("Пороги", "Инструменты", "Лимит времени")),
          shown[:600])
    check("and the terminal's lines as it prints them", re.search(r'<code class="out">(config|traces|report): ', drawer)
          is not None, drawer[:400])


def test_all_settings_says_scans_verdict_on_each_build_in_the_pages_language(project):
    """#1671: the drawer's Build to measure put `echolot scan`'s verdict on
    each build into a Russian sentence in English, "yes — release-like",
    "no — debuggable: …". The page says each verdict in its own words; scan's
    English stays only in its quoted lines, in code. The English page says
    them as scan does."""
    START_STATES["ready, no report"](project)
    project.doctor()
    shown = {}
    for code in ("ru", "en"):
        page = get(site_of(project), "", Cookie=f"echolot-lang={code}").body
        drawer = re.search(r'<div class="drawer" id="settings".*?(?=<div class="drawer"|<script>)', page, re.S).group(0)
        shown[code] = _visible_outside_code(drawer)
    left = [said for said in ("yes —", "no —", "release-like", "debuggable", "profileable by") if said in shown["ru"]]
    check("no verdict of scan's in English past the code", not left, (left, shown["ru"][:600]))
    check("each said in Russian", "Замерять на ней: да — как релизная, и profileable." in shown["ru"]
          and "нет — отладочная, в ней среда выполнения работает медленнее и иначе" in shown["ru"], shown["ru"][:600])
    check("and in English as scan says them", "Measure on it: yes — release-like and profileable." in shown["en"]
          and "no — debuggable: the runtime runs slower and differently;" in shown["en"], shown["en"][:600])


# The English of the report's own sentences, which the catalog holds to the
# letter so that a page can read a report back, the ones written before
# included (`i18n.engine`, `_caption_phrases`, `test_engine_words`): the report
# keeps its word for the stretch it measured, and the page in English says
# "measurement" over it where it says the sentence itself (#1635).
REPORTS_WINDOW = frozenset({
    "plain.verdict.after_some.launch", "plain.verdict.after_some.run", "plain.verdict.after_some.recording",
    "plain.window.before_start", "plain.found.unjudged.checked", "needs.process_start", "timeline.moment.window",
    "cmp.verdict.window_changed", "cmp.verdict.window_changed_text", "cmp.said.unlike_piece.anchors",
    "caption.anr.before", "caption.anr.after", "caption.anr.inside"})


def _page_words(code: str) -> Iterable[tuple[str, str]]:
    """Each message of a catalog, every plural form apart, without its code
    spans (`window: launch`), which name the config's keys as they are."""
    for key, held in json.loads((PAGES / "locales" / f"{code}.json").read_text(encoding="utf-8")).items():
        for text in (held.values() if isinstance(held, dict) else held if isinstance(held, list) else [held]):
            if isinstance(text, str):
                yield key, re.sub(r"`[^`]*`", "", text)


def test_the_pages_call_what_they_measured_a_measurement_not_a_window():
    """#1788: «с окном `coldStart`» on the start page's line of the folder's
    report (#1774) and «окно сценария» (#1777) brought back the word the pages
    had left for «измерение» / "measurement". No Russian message says «окн»;
    no English one says "window" but in code, and the report's own sentences
    the page reads back (`REPORTS_WINDOW`)."""
    russian = sorted({key for key, text in _page_words("ru") if re.search("окн", text, re.I)})
    check("no Russian message says «окно»", not russian, russian)
    english = sorted({key for key, text in _page_words("en")
                      if re.search(r"\bwindows?\b", text, re.I) and key not in REPORTS_WINDOW})
    check("no English message the page says itself says \"window\"", not english, english)
    check("and each one let through still says it", all(any(
        re.search(r"\bwindows?\b", text, re.I) for k, text in _page_words("en") if k == key) for key in REPORTS_WINDOW))
    with i18n.use("ru"):
        line = i18n.said(Said("elsewhere.latest.made", "Made x from y, with the measurement `coldStart`.", made="x",
                              runs="y", window="coldStart"))
    check("the folder's report on the start page, in Russian", line.endswith("с измерением `coldStart`."), line)
    asked = str(report_page.question({"window": {}}))
    check("and in English, the question of a report with no measured time", asked.startswith(
        "The recording has no measurement. Find what is behind the rows below"), asked)


# How long a scenario takes, in each message that says it.
LASTS = ("answer.fact.takes.launch", "answer.fact.takes.run", "dig.question.over", "report.ask.takes",
         "report.ask.takes_n.launch", "report.ask.takes_n.run", "report.ask.takes_n.recording",
         "plain.verdict.takes.launch", "plain.verdict.takes_within.launch", "report.ask.whole",
         "setup.limit.hint", "ready.set.limit.none", "report.limit.sub.launch")


def test_how_long_a_scenario_takes_is_said_with_one_verb_in_russian():
    """#1791: the investigation's round said «Запуск занимает …» and the
    report «Запуск длится …»: one idea in two verbs. Every message that says
    how long a scenario takes says «длится», and none says a scenario's time,
    `{took}`, with «занимает»."""
    ru = list(_page_words("ru"))
    held = {key for key, text in ru if key in LASTS and re.search(r"\bдли(тся|ться)\b", text)}
    check("each says «длится»", held == set(LASTS), sorted(set(LASTS) - held))
    took = sorted({key for key, text in ru if re.search(r"занима\w*\s+\{took\}", text)
                   or (key in LASTS and "занима" in text)})
    check("none says a scenario's time with «занимает»", not took, took)
    with i18n.use("ru"):
        check("the round's fact and the report's verdict in one verb",
              i18n.t("answer.fact.takes.launch", took="1,9 с").split()[1] == "длится"
              and i18n.t("plain.verdict.takes.launch", took="1,9 с").split()[1] == "длится")
