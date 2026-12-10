#!/usr/bin/env python3
"""The engine's sentences on the start page, in the reader's language (#1415).

`ready.py`, `check.py` and `project_setup.py` compose the sentences the start
page shows: the ready lines, the next step, the button and the line beside it,
how a run ended, what Set it up offers. Each is a `words.Said`: the English
text it always was, for the CLI, a report and JSON, with the message a page
says it with (`key`, `args`). What is pinned here:

  - every key these modules can name has a message in every catalog, or is
    listed below as English on purpose, and is written out in the source, so
    that it can be found;
  - `en.json` says each sentence as the engine does, to the letter, for every
    sentence the engine composed while the start page was drawn in each of
    its states and while the button's line was worked out for its cases: the
    catalog's English is the engine's;
  - in English a page gets the engine's own string, untouched: the page in
    English reads as it did before the engine named its messages;
  - in Russian the sentences a newcomer meets read in Russian, with commands,
    paths and names as they are.

That nothing reaches a page drawn in another language past the catalog,
engine sentences included, is `test_ui_language.py`'s.
"""

from __future__ import annotations

import ast
import copy
import html
import json
import pickle
import re
import sys
import time
from pathlib import Path
from typing import Any

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from echolot import check as check_mod  # noqa: E402
from echolot import ready, when  # noqa: E402
from echolot.pages import i18n  # noqa: E402
from echolot.words import Said, joined  # noqa: E402
from tests.support import check  # noqa: E402
from tests.test_ui import Adb, Project, get, site_of  # noqa: E402
from tests.test_ui_check import a_run  # noqa: E402
from tests.test_ui_language import START_STATES  # noqa: E402
from tests.test_ui_setup import STATES as SETUP_STATES  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
MODULES = {name: ROOT / "echolot" / f"{name}.py"
           for name in ("ready", "check", "project_setup", "plain", "scan", "elsewhere", "timeline")}
KEY = re.compile(r"(?:ready|check|project_setup|plain|scan|elsewhere|timeline)\.[a-z_]+(?:\.[a-z_]+)*")
# The modules that draw the pages, and their scripts, whose own messages may
# share a prefix with an engine module's sentences: `elsewhere.card` is the
# page's, `timeline.opened` its script's.
PAGES = [ROOT / "echolot" / "ui.py", *sorted((ROOT / "echolot" / "pages").glob("*.py"))]
SCRIPTS = sorted((ROOT / "echolot" / "pages").glob("*.js"))

# Keys whose sentence stays English in every language, each with why. None:
# every sentence of these modules has its message.
ENGLISH_ON_PURPOSE: dict[str, str] = {}


def named() -> dict[str, set[str]]:
    """Every key each module names, as a string written out in its source."""
    out = {}
    for name, path in MODULES.items():
        tree = ast.parse(path.read_text(encoding="utf-8"))
        out[name] = {n.value for n in ast.walk(tree) if isinstance(n, ast.Constant) and isinstance(n.value, str)
                     and KEY.fullmatch(n.value) and n.value.startswith(f"{name}.")}
    return out


def pages_named() -> set[str]:
    """Every key a page names, as a string written out in its source, and
    every key its scripts ask for."""
    scripts = set(i18n.script_keys(path.read_text(encoding="utf-8") for path in SCRIPTS))
    return scripts | {n.value for path in PAGES for n in ast.walk(ast.parse(path.read_text(encoding="utf-8")))
                      if isinstance(n, ast.Constant) and isinstance(n.value, str) and KEY.fullmatch(n.value)}


def every(found: Any) -> list[Said]:
    """Each `Said` in a value, and each one inside it."""
    out: list[Said] = []
    if isinstance(found, Said):
        out.append(found)
        found = [*found.args.values(), *found.parts]
    if isinstance(found, dict):
        found = list(found.values())
    if isinstance(found, (list, tuple)):
        for v in found:
            out += every(v)
    return out


@pytest.fixture
def made(monkeypatch):
    """Every `Said` made while the test runs."""
    seen: list[Said] = []

    def note(self, *args, **kwargs):
        seen.append(self)

    monkeypatch.setattr(Said, "__init__", note)
    return seen


@pytest.fixture
def adb(monkeypatch):
    return Adb(monkeypatch)


@pytest.fixture
def project(tmp_path, monkeypatch, adb) -> Project:
    monkeypatch.chdir(tmp_path)
    return Project(tmp_path)


# --- the keys ------------------------------------------------------------------------------

def test_every_key_the_engine_names_has_a_message_in_every_language_or_is_english_on_purpose():
    keys = set().union(*named().values())
    check("the three modules name their sentences", all(named().values()) and len(keys) > 200, len(keys))
    for code in i18n.languages():
        held = i18n.catalog(code)
        missing = sorted(k for k in keys if k not in held and k not in ENGLISH_ON_PURPOSE)
        check(f"{code} has a message for each", not missing, missing)
    stray = sorted(k for k in ENGLISH_ON_PURPOSE if k not in keys or k in i18n.catalog("en"))
    check("what is English on purpose is a key the engine names, and no catalog's", not stray, stray)
    pages = pages_named()
    gone = sorted(k for k in i18n.catalog("en") if k.split(".")[0] in MODULES and k not in keys and k not in pages)
    check("and no catalog keeps a message the engine no longer names", not gone, gone)


def test_a_key_is_written_out_where_it_is_named():
    """A key put together as it is used (`f"ready.span.{unit}"`) is one no
    search finds, and the check above could not hold it to the catalogs."""
    built = []
    for name, path in MODULES.items():
        for n in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            if isinstance(n, ast.JoinedStr) and n.values and isinstance(n.values[0], ast.Constant) \
                    and re.match(r"(?:ready|check|project_setup|plain|elsewhere|timeline)\.",str(n.values[0].value)):
                built.append(f"{name}.py:{n.lineno}")
    check("no key is built from pieces", not built, built)


# --- the catalog's English is the engine's ------------------------------------------------------

def test_a_sentence_written_out_whole_is_en_jsons_to_the_letter():
    """Every `Said(key, "text")` whose text has nothing to fill in, held to
    `en.json` from the source: the ones no page state below happens to draw.
    A sentence the pages word otherwise is held to its report's English
    there (`i18n.was`)."""
    en, held = {**i18n.catalog("en"), **i18n.was()}, []
    for path in MODULES.values():
        for n in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            if (isinstance(n, ast.Call) and isinstance(n.func, ast.Name) and n.func.id == "Said"
                    and len(n.args) == 2 and all(isinstance(a, ast.Constant) for a in n.args)):
                held.append((n.args[0].value, n.args[1].value))
    check("there are such sentences", len(held) > 80, len(held))
    other = [(k, text, en.get(k)) for k, text in held if en.get(k) != text]
    check("each is en.json's message", not other, other[:5])


# The comparison's verdict, which the Before and after card says (#1462), is
# `moves.said_verdict`'s: its facts say less than its English on purpose, and
# `test_moves.py` holds them. Its notes, which the reading makes beside it, are
# `moves.said_notes`'s, and `test_compare_page.py` holds them (#1589).
NOT_THE_ENGINES = ("cmp.verdict.", "cmp.note.")


def _held_to_english(seen: list[Said]) -> None:
    keys = set().union(*named().values())
    each = {id(s): s for s in seen if not (s.key or "").startswith(NOT_THE_ENGINES)}
    unknown = sorted({s.key for s in each.values() if s.key is not None and s.key not in keys})
    check("every sentence names a key its module writes out", not unknown, unknown)
    other = [(s.key, str(s), i18n.english(s)) for s in each.values()
             if (s.key is None or s.key in i18n.catalog("en")) and i18n.english(s) != str(s)]
    check("en.json says it as the engine does, to the letter", not other, other[:5])


@pytest.mark.parametrize("state", list(START_STATES))
def test_the_start_page_says_in_english_what_the_engine_says(project, made, state):
    START_STATES[state](project)
    get(site_of(project))
    check("the engine said something", made)
    _held_to_english(made)


@pytest.mark.parametrize("state", list(SETUP_STATES))
def test_setting_up_says_in_english_what_the_engine_says(project, made, state):
    SETUP_STATES[state](project)
    get(site_of(project))
    _held_to_english(made)


@pytest.mark.parametrize("end", ["stopped", "failed", "done"])
@pytest.mark.parametrize("at", ["collect", "analyze"])
def test_a_run_that_ended_says_in_english_what_the_engine_says(project, made, at, end):
    a_run(project.ready(), at, done=2, end=end)
    get(site_of(project))
    _held_to_english(made)


COOL = {"cooldown": {"max_c": 36, "timeout_s": 120}}


def test_the_line_beside_the_button_says_in_english_what_the_engine_says(made):
    for seconds in range(0, 900, 7):
        check_mod.about(seconds), check_mod.about(seconds, bare=True)
    for seconds in (30, 60, 90, 120, 600):
        check_mod._span(seconds)
    for package in ("com.example.app", None):
        for installed in (True, False, None):
            for keeps in (True, False):
                check_mod.phone_words(package, installed, keeps)
    for mode in ("launch", "command"):
        for n in (None, 1, 3, 12):
            for before in (None, 1, 5):
                for section, cooled in (({}, None), (COOL, None), (COOL, 0.0), (COOL, 25.0)):
                    check_mod.hint(check_mod.RECORD, mode, n, section, before=before, cooled=cooled)
    for unread in (1, 4):
        check_mod.hint(check_mod.READ, "launch", None, {}, unread=unread, before=3)
    for took, gathered in ((None, 0), (200.0, 0), (200.0, 5)):
        for section in ({}, COOL):
            check_mod.hint(check_mod.RECORD, "gradle", None, section, took=took, gathered=gathered,
                           package="com.example.app", installed=True)
    _held_to_english(made)


def test_time_and_investigations_say_in_english_what_the_engine_says(made, monkeypatch):
    now = time.time()
    for ago in (3, 40, 61, 600, 4000, 8000, 90000, 9e6):
        ready._ago(now - ago)
    for n in range(0, 6):
        ready._times(n)
    for h in ({"collects": 0, "reports": 0, "status": "open"},
              {"collects": 1, "reports": 1, "status": "closed", "closed_at": "2026-12-01T10:00:00Z"},
              {"collects": 2, "reports": 3, "status": "concluded"},
              {"collects": 5, "reports": 0, "status": "abandoned", "closed_at": "2026-12-01T10:00:00Z"}):
        for ran in (None, "20m", "1h", "3d"):
            monkeypatch.setattr(ready.hunt_mod, "_ran_for", lambda _h, ran=ran: ran)
            ready.hunt_words(h)
    for looked in ([""], ["app", "lib"], [".", "a", "b", "c", "d"]):
        ready.looked_words(looked)
    _held_to_english(made)


# --- the page in English and in Russian --------------------------------------------------------

def test_in_english_a_page_gets_the_engines_own_string():
    said = Said("check.label.read", "Read the recordings")
    with i18n.use("en"):
        check("said", i18n.said(said) is said)
        view = {"a": [said, ("x", said)]}
        check("localised", i18n.localised(view) is view)


def test_a_sentence_and_what_fills_it_are_said_in_russian():
    about = check_mod.about(3 * 2.5)
    text = check_mod.hint(check_mod.READ, "launch", None, {}, unread=3, each_s=2.5, before=3)
    with i18n.use("ru"):
        said = i18n.said(text)
        check("the count takes its form, the time and the comparison are Russian", said ==
              "3 записи уже здесь. Чтение займёт около 10 секунд, затем сравнение с предыдущим отчётом. "
              "Телефон не нужен.", said)
        check("a part of a joined sentence too",
              i18n.said(joined([Said("check.end.stopped", "Stopped."), "`x`"])) == "Остановлено. `x`")
        check("a key no catalog has reads in English", i18n.said(Said("check.nowhere", "As it was.")) == "As it was.")
        check("plain text stays as it is", i18n.said("plain") == "plain" and i18n.said(5) == 5)
    check("the engine's English is untouched", str(about) == "about 10 seconds")


def test_the_russian_start_page_says_the_engines_sentences_in_russian(project):
    """What the test drive found in English on a Russian page (#1415): the
    ready lines, the button, the line beside it, the stop line. The ready
    lines are on the page of a project ready to check: a run that stopped
    has no card of them (#1504)."""
    project.ready().traces(n=2)
    ready = get(site_of(project), Cookie="echolot-lang=ru").body
    check("the ready lines", "готов." in ready and "is ready." not in ready)
    a_run(project, "collect", done=2, end="stopped")
    page = get(site_of(project), Cookie="echolot-lang=ru").body
    # The line beside Record again says what recording again takes (#1610).
    for said in ("Прочитать записи", "Остановлено.", "Сохранены 2 записи, ничего не проанализировано.",
                 "Нужен телефон."):
        check(f"{said!r} is on the page", said in page, said)
    for said in ("Read the recordings", "recordings are already here", "is ready.", "and nothing was analysed",
                 "Needs the phone."):
        check(f"{said!r} is not", said not in page, said)


def _far_entry(project: Project, code: str) -> str:
    """The text of the Reports card's entry for the folder's report, on the
    start page in the language `code`."""
    page = get(site_of(project), Cookie=f"echolot-lang={code}").body
    title = i18n.catalog(code)["elsewhere.card"]
    entry = next((li for li in re.findall(r'<li class="rep[^"]*">.*?</li>', page, re.S) if title in li), "")
    check("the folder's report is in the list", entry, page[-3000:])
    return html.unescape(re.sub(r"<[^>]+>", "", entry))


def test_the_folders_report_on_the_russian_start_page_says_when_and_from_what_in_russian(project):
    """The line under the folder's report in the Reports card, beside the
    scenario's report: when it was made, from how many recordings, in which
    folder and with which scenario's window, said in Russian with the
    folder and the scenario as they are."""
    START_STATES["a report beside one of recordings from elsewhere"](project)
    report = project.root / ".echolot" / "out" / "elsewhere" / "report.json"
    data = json.loads(report.read_text(encoding="utf-8"))
    data["generated_at"] = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(time.time() - 600))
    data["traces"] = [f"/tmp/far/run-{i}.perfetto-trace" for i in range(5)]
    report.write_text(json.dumps(data), encoding="utf-8")
    scenario = data.get("scenario") or "сценария"
    said = _far_entry(project, "ru")
    check("the Russian sentence", f"Сделан 10 минут назад из 5 записей в /tmp/far, с измерением {scenario}. Отдельный "
          "отчёт: отчёты ваших сценариев остались прежними." in said, said)
    for english in ("Made", "from 5 recordings", "A report of its own", "minutes ago"):
        check(f"{english!r} is not said", english not in said, said)
    english = _far_entry(project, "en")
    check("the English page says it as the engine does", f"Made 10 minutes ago from 5 recordings in /tmp/far, with "
          f"the measurement {data.get('scenario') or 'the scenario'}. A report of its own: your scenarios' reports stay "
          "as they were." in english, english)
    data["traces"] = ["/tmp/far/run-0.perfetto-trace", "/tmp/near/run-1.perfetto-trace"]
    report.write_text(json.dumps(data), encoding="utf-8")
    check("recordings of two folders: no folder named", "Сделан 10 минут назад из 2 записей, с измерением "
          in _far_entry(project, "ru"))
    report.write_text("{", encoding="utf-8")
    said = _far_entry(project, "ru")
    check("a report that does not read says so in Russian", "Отчёт по записям из другой папки на месте, но не "
          "читается." in said and "does not read" not in said, said)


def test_the_russian_setup_offers_its_scenario_in_russian(project):
    SETUP_STATES["the question"](project)
    page = get(site_of(project), Cookie="echolot-lang=ru").body
    for said in ("Как открывается приложение", "От нажатия на иконку до появления первого экрана",
                 "Что-то другое, один экран или одно действие?"):
        check(f"{said!r} is on the page", said in page, said)
    check("and none of it in English", "How the app opens" not in page and "Something else" not in page)


def test_the_cli_and_json_keep_the_engines_english():
    said = joined([Said("check.end.stopped", "Stopped."), Said("check.end.kept", "2 recordings are kept", n=2)])
    check("json writes the text", json.loads(json.dumps({"t": said})) == {"t": "Stopped. 2 recordings are kept"})
    check("and a string is a string", isinstance(said, str) and said + "!" == "Stopped. 2 recordings are kept!")


def test_a_copy_of_a_sentence_keeps_its_message():
    """`copy` and `pickle` make a `Said` anew from what `__getnewargs__`
    gives: its key and its text, so that a copy is still said in the
    reader's language."""
    said = joined([Said("check.end.stopped", "Stopped."),
                   Said("check.end.kept", "2 recordings are kept", n=2)])
    for made in (copy.copy(said), copy.deepcopy(said), pickle.loads(pickle.dumps(said))):
        check("the text", made == said and type(made) is Said, made)
        check("and what a page says it with", [(p.key, p.args) for p in made.parts]
              == [("check.end.stopped", {}), ("check.end.kept", {"n": 2})], made.parts)
        with i18n.use("ru"):
            check("so a copy reads in Russian too", i18n.said(made) == i18n.said(said), i18n.said(made))


def test_a_time_ahead_of_this_clock_reads_as_the_cli_says_it(monkeypatch):
    """A report stamped ahead of this computer's clock (the clock was set
    back since) is said as `when.ago` says it, in no message of its own."""
    monkeypatch.setattr(when.time, "time", lambda: 1_000_000.0)
    said = ready._ago(1_000_600.0)
    check("the CLI's words, as they are", said == "-600s ago" and not isinstance(said, Said), said)
