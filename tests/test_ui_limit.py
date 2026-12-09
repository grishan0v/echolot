#!/usr/bin/env python3
"""`echolot ui` sets or changes the time limit (#485), in any `echolot.yml` (#818).

What is pinned here:

  - the field, beside the report's verdict and under "All settings", with
    the limit in force in it: no limit yet, a limit set, the limit taken off;
  - that a press rewrites exactly one line, the `budget_ms` line the page
    wrote, and that every other byte of the file stays, on files with
    comments, blank lines, other keys and odd spacing around that line;
  - that the field is offered by what the file holds, not by who wrote it:
    a config by hand, with its own comment on the line, with no limit
    yet, with several scenarios; and that a press changes that one line,
    or adds it, and keeps every other byte;
  - each reason the page leaves the file alone, said in a sentence, with
    nothing written; a number that is none; a file that changed between the
    page and the press; a press sent twice;
  - that the report is the old one until the recordings are read again, and
    the press that reads them again without the phone;
  - what the server refuses for this request, the same as for the others,
    and that a press writes that one file and nothing else.

Nothing here needs a phone or the network or waits on a timer. A project is
set up from the page itself, as a newcomer's is: its `echolot.yml` is the
page's own file.
"""

from __future__ import annotations

import contextlib
import hashlib
import io
import json
import os
import re
import shutil
import subprocess
import sys
import time
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from echolot import fixture, job, plain, project_setup, recorder, time_limit, ui  # noqa: E402
from echolot import main as main_mod  # noqa: E402
from echolot.config import Config  # noqa: E402
from echolot.pages import i18n, kit, limit_page, report_page, start_page  # noqa: E402
from tests import browser  # noqa: E402
from tests.support import check  # noqa: E402
from tests.test_report_page import REACHING_OUT, _blocks, known, make, read  # noqa: E402
from tests.test_ui import HEAD as HEAD_OF_TESTS  # noqa: E402
from tests.test_ui import LAUNCH, PAGES, SEVERAL, Adb, Project, get, running, setting, site_of  # noqa: E402
from tests.test_ui_check import Echolot, a_run, files, press, send  # noqa: E402
from tests.test_ui_setup import serving as setting_up  # noqa: E402
from tests.test_ui_setup import set_up  # noqa: E402

CONFIG = "echolot.yml"
FORM = f"{limit_page.ID}-form"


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


def written(project: Project, limit: str = "") -> Path:
    """A project set up from the page, with the limit typed there: the config
    is the page's own file."""
    site, _ = setting_up(project.app().agents().doctor())
    check("set up from the page", set_up(site, limit=limit).status == 303)
    return project.root / CONFIG


def served(project: Project) -> tuple[ui.Site, Echolot]:
    """The site, with the commands of a press as doubles (`tests/test_ui_check.py`)."""
    site = site_of(project)
    echolot = Echolot(project.root)
    site.spawn = lambda root, name, plan: job.run(root, name, plan, popen=echolot, signals=False)
    return site, echolot


def page_of(site: ui.Site, path: str = ""):
    reply = get(site, path)
    check(f"the page /{path} is drawn", reply.status == 200, reply.body[:300])
    return read(reply.body)


def the_form(page):
    return page.one("form", id=FORM)


def figure_of(card) -> tuple[str, str]:
    """The big figure of the report's limit card, and what it is."""
    return card.one("span", "n-big").text, card.one("span", "of").text


def sent_by(form) -> dict[str, str]:
    """What the form sends as it stands: its hidden fields and its field."""
    return {n.attrs["name"]: n.attrs.get("value", "") for n in form.all("input") if "name" in n.attrs}


def set_limit(site: ui.Site, typed: str, page=None, **more: str) -> ui.Reply:
    """A press of Set the limit with `typed` in the field, from the page as it was drawn."""
    page = page if page is not None else page_of(site)
    return press(site, "limit", {**sent_by(the_form(page)), "limit": typed, **more})


def blind(site: ui.Site, path: Path, typed: str = "2") -> ui.Reply:
    """A press with the fingerprints of the file as it is now, the way a page
    drawn this instant would send them: what a page that declines would get."""
    data = path.read_bytes()
    digest = hashlib.sha256(data).hexdigest()
    return press(site, "limit", {"limit": typed, "seen": digest, "rest": digest, "back": "start"})


def the_line(text: str) -> str:
    """The one line of the file that names `budget_ms`."""
    found = [line for line in text.splitlines() if "budget_ms" in line]
    check("one line names the limit", len(found) == 1, found)
    return found[0]


def limit_row(site: ui.Site):
    return setting(page_of(site), "Time limit")


# --- the three states -----------------------------------------------------------------------------

def test_no_limit_yet_the_field_sets_one(project):
    path = written(project)
    before = path.read_text(encoding="utf-8")
    site, _ = served(project)
    row = limit_row(site)
    field = row.one("input", name="limit")
    check("All settings: what the row reads, then the field, empty", row.text.startswith("None is set.")
          and "It should take no longer than" in row.text and "value" not in field.attrs, (row.text, field.attrs))
    check("the same sentence and field as on the setup page", field.attrs["inputmode"] == "decimal"
          and field.attrs["type"] == "text" and row.one("button").text == "Set the limit")
    reply = set_limit(site, "2.5")
    check("taken, and the browser is sent back to the limit", reply.status == 303
          and dict(reply.headers)["Location"] == f"/{site.token}/#{limit_page.ID}", reply.headers)
    after = path.read_text(encoding="utf-8")
    check("one line changed, to the page's own line for the limit",
          after == before.replace(project_setup.limit_line(None), project_setup.limit_line(2500), 1)
          and the_line(after) == "  budget_ms: 2500  # the time limit, 2.5 s: change the number to change it", the_line(after))
    check("the config loads and reads it", Config.load(path).scenario_budget_ms == 2500)
    row = limit_row(site)
    check("and the field shows it", row.one("input", name="limit").attrs.get("value") == "2.5"
          and "2.5 s (budget_ms: 2500)" in row.text, row.text)


def test_the_drawers_code_in_parentheses_sits_against_its_brackets(project):
    """#1583: the limit's row in the settings drawer was seen to read
    "( budget_ms: 2000 )", the pill's padding inside the brackets. A name
    alone in brackets takes `in-p` (`i18n.code_open`), which `base.css`
    draws with no padding, and no space stands between it and a bracket."""
    written(project, "2")
    site, _ = served(project)
    for code in ("en", "ru"):
        with i18n.use(code):
            body = get(site, "").body
        drawer = read(body).one("div", id="settings")
        pills = []
        for node in drawer.walk():
            for i, kid in enumerate(node.kids):
                if getattr(kid, "tag", None) == "code":
                    before = node.kids[i - 1] if i and isinstance(node.kids[i - 1], str) else ""
                    after = node.kids[i + 1] if i + 1 < len(node.kids) and isinstance(node.kids[i + 1], str) else ""
                    if before.rstrip().endswith("(") and after.lstrip().startswith(")"):
                        pills.append((before, kid, after))
        check(f"{code}: the limit's row has its key in brackets",
              any(kid.text == "budget_ms: 2000" for _, kid, _ in pills), [kid.text for _, kid, _ in pills])
        loose = [(b[-3:], kid.text, a[:3], kid.attrs.get("class")) for b, kid, a in pills
                 if b.endswith((" ", "\u00a0")) or a.startswith((" ", "\u00a0")) or kid.text != kid.text.strip()
                 or "in-p" not in (kid.attrs.get("class") or "").split()]
        check(f"{code}: each sits against its brackets, with no padding", not loose, loose)
        style = "".join(n.raw() for n in read(body).all("style"))
        check(f"{code}: and the page draws in-p with none", re.search(r"code\.in-p\s*\{[^}]*padding:\s*0", style), style[:200])


def test_a_limit_that_is_set_is_changed(project):
    path = written(project, "2")
    before = path.read_text(encoding="utf-8")
    site, _ = served(project)
    check("the field holds the limit in force", limit_row(site).one("input", name="limit").attrs.get("value") == "2")
    check("taken", set_limit(site, "3,25").status == 303)
    after = path.read_text(encoding="utf-8")
    check("that line, and nothing else", after == before.replace(project_setup.limit_line(2000),
                                                                 project_setup.limit_line(3250), 1), the_line(after))
    check("read as 3.25 s", Config.load(path).scenario_budget_ms == 3250)


@pytest.mark.parametrize("typed, ms, said", [("0,25", 250, "0.25 s"), ("0.15", 150, "0.15 s"), ("2.25", 2250, "2.25 s")])
def test_a_limit_is_said_as_it_was_typed(project, typed, ms, said):
    """0.25 s was written and shown as "0.2 s" (#868)."""
    path = written(project)
    site, _ = served(project)
    check("taken", set_limit(site, typed).status == 303)
    check("the comment in the file says it as typed", the_line(path.read_text(encoding="utf-8"))
          == f"  budget_ms: {ms}  # the time limit, {said}: change the number to change it")
    row = limit_row(site)
    check("and All settings", f"{said} (budget_ms: {ms})" in row.text, row.text)
    check("and the page can change that line again", set_limit(site, "1").status == 303
          and the_line(path.read_text(encoding="utf-8")) == project_setup.limit_line(1000))


def test_an_empty_field_takes_the_limit_off_and_the_file_is_as_the_page_first_wrote_it(project):
    path = written(project)
    first = path.read_bytes()
    site, _ = served(project)
    check("set", set_limit(site, "2").status == 303 and Config.load(path).scenario_budget_ms == 2000)
    check("taken off", set_limit(site, "").status == 303 and Config.load(path).scenario_budget_ms is None)
    check("the line is the commented form again, and the file is byte for byte the first one", path.read_bytes() == first
          and the_line(path.read_text(encoding="utf-8")).startswith("  # budget_ms: 2000  # "))
    row = limit_row(site)
    check("the field is empty again", "value" not in row.one("input", name="limit").attrs
          and row.text.startswith("None is set."), row.text)


# --- one line, and every other byte as it was -------------------------------------------------------

def _around(text: str, old: str, new: str) -> str:
    return text.replace(old, new, 1)


EDITS = {
    "a comment above the line and one below": lambda t, line: _around(t, line, f"  # set after the first report\n{line}\n  # ↑ ours"),
    "blank lines around it": lambda t, line: _around(t, line, f"\n\n{line}\n\n"),
    "other keys after it, and odd spacing": lambda t, line: _around(t, line, f"{line}\n  runner:  {{iterations:   3}}")
    + "detectors:\n    gc_pressure:   {max_total_ms:  200}\n",
    "the line first in its block": lambda t, line: _around(_around(t, f"{line}\n", ""), "scenario:\n", f"scenario:\n{line}\n"),
    "a comment on the scenario's own line": lambda t, line: _around(t, "scenario:\n", "scenario:    # the launch\n"),
    "other sections edited by hand": lambda t, line: t.replace("  iterations: 5", "  iterations:    7   # mine")
    + "\n# the end\nloop:\n  max_rounds: 3\n",
    "lines that end the Windows way": lambda t, line: t.replace("\n", "\r\n"),
    "no end to the last line": lambda t, line: t.rstrip("\n"),
    "the number changed by hand, as its comment says": lambda t, line: _around(t, line, line.replace("2000", "4500")),
    "the first # taken off, as its comment says": lambda t, line: _around(t, line, line.replace("  # budget_ms", "  budget_ms", 1)),
    "words in another script elsewhere": lambda t, line: t + "# заметка: 起動時間\n",
}


@pytest.mark.parametrize("edit", list(EDITS))
def test_a_press_rewrites_that_one_line_and_every_other_byte_stays(project, edit):
    path = written(project)
    line = project_setup.limit_line(None)
    path.write_bytes(EDITS[edit](path.read_text(encoding="utf-8"), line).encode("utf-8"))
    before = path.read_bytes()
    site, _ = served(project)
    page = page_of(site)
    held = re.search(r"  (?:# )?budget_ms: [0-9]+  # [^\r\n]*", before.decode("utf-8")).group(0)
    check(f"{edit}: the page offers the field", page.all("form", id=FORM), setting(page, "Time limit").text)
    check(f"{edit}: taken", set_limit(site, "1.5", page).status == 303)
    after = path.read_bytes()
    wanted = before.replace(held.encode(), project_setup.limit_line(1500).encode(), 1)
    check(f"{edit}: the line's words replaced, every other byte as it was", after == wanted,
          (before[-400:], after[-400:]))
    check(f"{edit}: the config loads, with the limit and everything else as it read before",
          Config.load(path).scenario_budget_ms == 1500)


# --- the field by what the file holds, not by who wrote it (#818) -----------------------------------

def _replaced(old: str, new: str):
    def edit(project: Project, path: Path) -> None:
        text = path.read_text(encoding="utf-8")
        check("the edit applies", old in text, old)
        path.write_text(text.replace(old, new, 1), encoding="utf-8")
    return edit


def _whole(text: str):
    def edit(project: Project, path: Path) -> None:
        path.write_text(text, encoding="utf-8")
    return edit


def _header_gone(project: Project, path: Path) -> None:
    path.write_text(path.read_text(encoding="utf-8").replace(project_setup.HEADER, "", 1), encoding="utf-8")


def _by_hand(project: Project, path: Path) -> None:
    path.write_text(LAUNCH, encoding="utf-8")


def _several(project: Project, path: Path) -> None:
    path.write_text(project_setup.HEADER + SEVERAL.replace("scenarios:\n", "scenarios:\n  # budget_ms: 2000\n", 1),
                    encoding="utf-8")


def _local(project: Project, path: Path) -> None:
    (project.root / "local.yml").write_text("scenario:\n  budget_ms: 900\n", encoding="utf-8")


def _link(project: Project, path: Path) -> None:
    other = project.root / "shared.yml"
    other.write_bytes(path.read_bytes())
    path.unlink()
    path.symlink_to(other)


def _hard_link(project: Project, path: Path) -> None:
    os.link(path, project.root / "shared.yml")


def _bom(project: Project, path: Path) -> None:
    path.write_bytes(b"\xef\xbb\xbf" + path.read_bytes())


def _in_a_string(project: Project, path: Path) -> None:
    """The page's line as part of a quoted value, with a limit of the same number set by hand below it:
    YAML reads that limit, and rewriting the line in the string would change the note instead."""
    text = path.read_text(encoding="utf-8")
    path.write_text(text.replace(LINE, f'  _note: "set by hand,\n{LINE}\n  "\n  budget_ms:    2000', 1), encoding="utf-8")
    check("a config that loads", Config.load(path).scenario_budget_ms == 2000)


def _moved(project: Project, path: Path) -> None:
    text = path.read_text(encoding="utf-8")
    line = project_setup.limit_line(2000)
    text = text.replace(line + "\n", "", 1).replace("  mode: launch\n", f"  mode: launch\n{line}\n", 1)
    path.write_text(text, encoding="utf-8")


def _moved_off(project: Project, path: Path) -> None:
    """The page's line with no limit in it, a comment, moved under `runner:`. Taking its `#` off would
    give `runner:` a key it does not have, so it is not the limit's line: one is added under `scenario:`."""
    text = path.read_text(encoding="utf-8")
    line, off = project_setup.limit_line(2000), project_setup.limit_line(None)
    text = text.replace(line + "\n", "", 1).replace("  mode: launch\n", f"  mode: launch\n{off}\n", 1)
    path.write_text(text, encoding="utf-8")


def _gone(project: Project, path: Path) -> None:
    text = path.read_text(encoding="utf-8")
    path.write_text(text.replace(project_setup.limit_line(2000) + "\n", "", 1), encoding="utf-8")


def _copied(project: Project, path: Path) -> None:
    line = project_setup.limit_line(2000)
    path.write_text(path.read_text(encoding="utf-8").replace(line, f"{line}\n{line}", 1), encoding="utf-8")


def _twice(project: Project, path: Path) -> None:
    # The page's line turned off, as its comment says, and a limit of one's
    # own below it. The same key written twice does not load at all (#582).
    line = project_setup.limit_line(2000)
    off = project_setup.limit_line(None)
    path.write_text(path.read_text(encoding="utf-8").replace(line, f"{off}\n  budget_ms: 3000", 1), encoding="utf-8")


def _broken(project: Project, path: Path) -> None:
    path.write_text(path.read_text(encoding="utf-8") + "runner: [\n", encoding="utf-8")


LINE = project_setup.limit_line(2000)
BY_HAND = HEAD_OF_TESTS + "scenario:\n  name: coldStart   # the launch\n  window: launch\n\n# the phone\nrunner:\n  mode: launch\n"

# What the file holds, and the line a press of 1.5 s leaves in it: changed in place, or added (`+`).
BY_CONTENT = {
    "the page's first lines removed": (_header_gone, project_setup.limit_line(1500)),
    "a mark an editor put before the first line": (_bom, project_setup.limit_line(1500)),
    "a word added to the page's line": (_replaced(LINE, LINE + " (ours)"),
                                        LINE.replace("2000", "1500") + " (ours)"),
    "a comment of one's own on it": (_replaced(LINE, "  budget_ms: 2000  # mine"), "  budget_ms: 1500  # mine"),
    "its spacing changed": (_replaced(LINE, LINE.replace("budget_ms: ", "budget_ms:  ")),
                            LINE.replace("budget_ms: 2000", "budget_ms:  1500")),
    "a space after it": (_replaced(LINE, LINE + " "), LINE.replace("2000", "1500") + " "),
    "a number that is no whole one": (_replaced(LINE, "  budget_ms: 2000.5"), "  budget_ms: 1500"),
    "a number with a leading zero, which YAML reads another way": (_replaced(LINE, "  budget_ms: 02000"),
                                                                   "  budget_ms: 1500"),
    "the page's line inside a quoted value, a limit set below it": (_in_a_string, "  budget_ms:    1500"),
    "another line turned off, a limit of one's own below it": (_twice, "  budget_ms: 1500"),
    "a config written by hand": (_by_hand, "  budget_ms: 1500"),
    "several scenarios, the limit of the first": (_several, "    budget_ms: 1500"),
    "a limit taken off by hand, as a comment": (_replaced(LINE, "  #budget_ms: 500   # mine"), "  budget_ms: 1500   # mine"),
    "the line removed": (_gone, "+" + project_setup.limit_line(1500)),
    "the line with no limit moved to another block": (_moved_off, "+" + project_setup.limit_line(1500)),
    "a config written by hand with no limit": (_whole(BY_HAND), "+" + project_setup.limit_line(1500)),
    "keys indented by four": (_whole(BY_HAND.replace("\n  ", "\n    ")),
                              "+    " + project_setup.limit_line(1500).lstrip(" ")),
    "no limit, and lines that end the Windows way": (_whole(BY_HAND.replace("\n", "\r\n")),
                                                     "+" + project_setup.limit_line(1500)),
}


def _one_line(before: str, after: str) -> list[tuple[str, str]]:
    """What changed from one text to the other, line by line: a line changed
    is `(old, new)`, a line added `("", new)`, with its ending."""
    a, b = before.splitlines(keepends=True), after.splitlines(keepends=True)
    if len(b) == len(a) + 1:
        at = next((i for i, (x, y) in enumerate(zip(a, b, strict=False)) if x != y), len(a))
        return [("", b[at])] if a == b[:at] + b[at + 1:] else [("?", "?")]
    return [(x, y) for x, y in zip(a, b, strict=True) if x != y] if len(a) == len(b) else [("?", "?")]


@pytest.mark.parametrize("name", list(BY_CONTENT))
def test_the_field_is_offered_by_what_the_file_holds_and_a_press_changes_that_one_line(project, name):
    edit, wanted = BY_CONTENT[name]
    path = written(project, "2")
    project.traces().report(data=known())
    edit(project, path)
    if name.startswith("several"):
        project.report(".echolot/out/coldStart", data=known())
    before = path.read_bytes()
    site, _ = served(project)
    page = page_of(site)
    check(f"{name}: the field on the start page", page.all("form", id=FORM), setting(page, "Time limit").text)
    hint = the_form(page).one("p", id=f"{limit_page.ID}-h").text
    check(f"{name}: it names the line a press writes", re.search(r"A press (changes line|adds one line to echolot\.yml"
                                                                 r", budget_ms under scenarios?[.\w]*: as line) [0-9]+",
                                                                 hint), hint)
    report = page_of(site, "report")
    check(f"{name}: and beside the verdict", report.all("form", id=FORM))
    check(f"{name}: taken", set_limit(site, "1.5", page).status == 303)
    after = path.read_bytes()
    changed = _one_line(before.decode("utf-8"), after.decode("utf-8"))
    eol = "\r\n" if b"\r\n" in before else "\n"
    expected = ("", wanted[1:] + eol) if wanted.startswith("+") else None
    check(f"{name}: one line changed or added, every other byte as it was", len(changed) == 1
          and (changed[0] == expected if expected else changed[0][1].rstrip("\r\n") == wanted), changed)
    check(f"{name}: the config loads, with the limit and everything else as it read before",
          Config.load(path).scenario_budget_ms == 1500)
    check(f"{name}: the same press again writes nothing", set_limit(site, "1.5", page).status == 303
          and path.read_bytes() == after)


def test_a_limit_of_ones_own_is_taken_off_as_a_comment_and_put_back(project):
    path = written(project)
    path.write_text(LAUNCH.replace("  budget_ms: 500", "  budget_ms: 500    # agreed with the team"), encoding="utf-8")
    site, _ = served(project)
    check("the field holds it", limit_row(site).one("input", name="limit").attrs.get("value") == "0.5")
    check("taken off", set_limit(site, "").status == 303 and Config.load(path).scenario_budget_ms is None)
    check("the line is a comment, with its number and its words",
          the_line(path.read_text(encoding="utf-8")) == "  # budget_ms: 500    # agreed with the team")
    check("set again", set_limit(site, "0.8").status == 303 and Config.load(path).scenario_budget_ms == 800)
    check("the `#` is gone and the words stay",
          path.read_text(encoding="utf-8") == LAUNCH.replace("  budget_ms: 500", "  budget_ms: 800    # agreed with the team"))


def test_a_limit_beside_other_keys_on_one_line_is_changed_and_not_taken_off(project):
    path = written(project)
    path.write_text(HEAD_OF_TESTS + "scenario: {name: coldStart, window: launch, budget_ms: 500}\n", encoding="utf-8")
    site, _ = served(project)
    hint = the_form(page_of(site)).one("p", id=f"{limit_page.ID}-h").text
    check("the field, and no word of an empty one", "or empty" not in hint and "changes line 5" in hint, hint)
    check("taken", set_limit(site, "2").status == 303)
    check("the number and nothing else", path.read_text(encoding="utf-8")
          == HEAD_OF_TESTS + "scenario: {name: coldStart, window: launch, budget_ms: 2000}\n")
    before = files(project.root)
    reply = set_limit(site, "")
    check("taking it off is refused in words", reply.status == 409 and "delete budget_ms there"
          in read(reply.body).text.replace("`", ""), reply.body[:400])
    check("and nothing was written", files(project.root) == before)


def test_several_scenarios_the_report_of_another_sets_its_own(project):
    path = written(project)
    path.write_text(SEVERAL, encoding="utf-8")
    project.report(".echolot/out/coldStart", data=known())
    project.report(".echolot/out/feedScroll", data=known())
    site, _ = served(project)
    report = page_of(site, "report/feedScroll")
    form = the_form(report)
    check("the form names its scenario", sent_by(form).get("scenario") == "feedScroll", sent_by(form))
    check("and the line it adds", "budget_ms under scenarios.feedScroll: as line" in form.text, form.text)
    reply = set_limit(site, "3", report)
    check("taken, and the browser is sent back to that scenario's report", reply.status == 303
          and dict(reply.headers)["Location"] == f"/{site.token}/report/feedScroll#{limit_page.ID}", reply.headers)
    check("its limit is set", Config.load(path, scenario="feedScroll").scenario_budget_ms == 3000)
    check("and the other's is as it was", Config.load(path, scenario="coldStart").scenario_budget_ms == 500)
    check("one line added, under its name", path.read_text(encoding="utf-8") == SEVERAL.replace(
        "  feedScroll:\n", "  feedScroll:\n    " + project_setup.limit_line(3000).lstrip(" ") + "\n", 1))
    before = files(project.root)
    reply = set_limit(site, "3", report, scenario="nowhere")
    check("a scenario the config does not name is refused", reply.status == 409
          and "names no scenario nowhere" in read(reply.body).text.replace("`", "") and files(project.root) == before)


# --- where the page declines -------------------------------------------------------------------------

DECLINES = {
    # The same key twice in one block: the config does not load (#582).
    "the line twice": (_copied, "broken", "does not load"),
    "the line moved to another block": (_moved, "broken", "does not load"),
    "a limit in local.yml": (_local, "local", "local.yml, beside echolot.yml, sets the limit too"),
    "a link to another file": (_link, "link", "is a link to another file"),
    "a second name for the file": (_hard_link, "link", "has another name as well"),
    "a file that does not load": (_broken, "broken", "does not load"),
    "the scenario on one line, in braces, with no limit": (
        _whole(HEAD_OF_TESTS + "scenario: {name: coldStart, window: launch}\n"), "shape", "not written as a block of keys"),
    "the limit on the line below its key": (_replaced(LINE, "  budget_ms:\n    2000"), "shape",
                                            "not written as a block of keys"),
    "the limit from an anchor": (_whole(HEAD_OF_TESTS + "runner:\n  mode: launch\n  duration_ms: &d 20000\n\n"
                                        "scenario:\n  name: coldStart\n  window: launch\n  budget_ms: *d\n"),
                                 "shape", "not written as a block of keys"),
}


@pytest.mark.parametrize("name", list(DECLINES))
def test_where_the_page_declines_it_says_why_and_writes_nothing(project, name):
    edit, reason, words = DECLINES[name]
    path = written(project, "2")
    project.traces().report(data=known())
    edit(project, path)
    found = time_limit.reading(project.root, str(path))
    check(f"{name}: declined, for its reason", found is not None and not found["can"] and found["reason"] == reason, found)
    site, _ = served(project)
    before = files(project.root)
    if reason != "broken":
        page = page_of(site)
        check(f"{name}: no field on the start page", not page.all("form", id=FORM))
        row = setting(page, "Time limit")
        check(f"{name}: the row says why, then the line to edit as before", words in row.one("p", id=f"{limit_page.ID}-no").text
              and re.search(r"(edit that line|A line) under scenarios?[.\w]*: in echolot\.yml", row.text), row.text)
        if reason == "shape":
            check(f"{name}: and which line it is", f"It is line {found['line']} of echolot.yml" in row.text, row.text)
        report = page_of(site, "report")
        quiet = report.one("p", id=f"{limit_page.ID}-no")
        check(f"{name}: beside the verdict, one quiet sentence with the line to edit", words in quiet.text
              and not report.all("form", id=FORM) and ("budget_ms" in quiet.text or "local.yml" in quiet.text), quiet.text)
    reply = blind(site, path)
    check(f"{name}: a press is refused in words", reply.status == 409 and "Nothing was written" in reply.body
          and read(reply.body).one("h1").text == "The limit was not changed", reply.body[:400])
    check(f"{name}: nothing was written", files(project.root) == before)


def test_a_config_named_by_hand_is_not_the_one_the_page_wrote(project):
    path = written(project, "2")
    other = project.root / "other.yml"
    other.write_bytes(path.read_bytes())
    site = ui.Site(project=project.root, config=str(other), src=site_of(project).src, token="t", port=4321)
    found = time_limit.reading(project.root, str(other))
    check("a server started with -c reads another file, and the page changes none", not found["can"]
          and found["reason"] == "other" and "This page reads other.yml" in found["why"].replace("`", ""), found)
    before = files(project.root)
    check("refused", blind(site, other).status == 409 and files(project.root) == before)


@pytest.mark.parametrize("typed", ["fast", "0", "0.05", "61", "100", "-1", "+2", "1e3", "2.5s", "1.2345", "1 000",
                                    "2.5.1", "0x10", "٣", ".5", "5.", "2\nscenario: x"])
def test_a_limit_that_is_no_number_or_out_of_range_writes_nothing(project, typed):
    written(project, "2")
    site, _ = served(project)
    before = files(project.root)
    reply = set_limit(site, typed)
    check("refused, on a page that says what a limit is", reply.status == 400
          and "a number of seconds from 0.1 to 60, like 2 or 2.5" in read(reply.body).one("p", "lead").text, reply.body[:300])
    check("nothing was written", files(project.root) == before)


@pytest.mark.parametrize("fields", [{"seen": "", "rest": ""}, {"seen": "x" * 64}, {"rest": "../echolot.yml"},
                                    {"seen": "A" * 64}, {"seen": "0" * 63}])
def test_a_press_that_does_not_say_which_file_it_saw_writes_nothing(project, fields):
    written(project)
    site, _ = served(project)
    before = files(project.root)
    reply = set_limit(site, "2", **fields)
    check("refused", reply.status == 400 and read(reply.body).one("h1").text == "This press cannot be read", reply.status)
    check("nothing was written", files(project.root) == before)


# --- between the page and the press ----------------------------------------------------------------

def test_a_file_that_changed_between_the_page_and_the_press_is_left_as_it_is(project):
    path = written(project)
    site, _ = served(project)
    page = page_of(site)
    path.write_text(path.read_text(encoding="utf-8") + "# a note somebody wrote meanwhile\n", encoding="utf-8")
    before = files(project.root)
    reply = set_limit(site, "2", page)
    check("refused in words", reply.status == 409 and "changed after this page was drawn" in reply.body
          and "Nothing was written" in reply.body, reply.body[:400])
    check("the file is as the person left it", files(project.root) == before)
    check("a page drawn now takes the press", set_limit(site, "2").status == 303
          and Config.load(path).scenario_budget_ms == 2000)


def test_a_limit_changed_from_another_tab_meanwhile_is_not_written_over(project):
    path = written(project)
    site, _ = served(project)
    first, second = page_of(site), page_of(site)
    check("the first tab sets 2 s", set_limit(site, "2", first).status == 303)
    after = files(project.root)
    reply = set_limit(site, "3", second)
    check("the second, drawn before, is refused", reply.status == 409 and "changed after this page was drawn" in reply.body)
    check("and 2 s stays", files(project.root) == after and Config.load(path).scenario_budget_ms == 2000)


def test_the_same_press_sent_twice_is_one_press(project):
    """A double click where no script guards it: the second finds the file the first wrote."""
    path = written(project)
    site, _ = served(project)
    page = page_of(site)
    check("taken", set_limit(site, "2", page).status == 303)
    after = files(project.root)
    reply = set_limit(site, "2", page)
    check("the second is answered as the first was, and writes nothing", reply.status == 303 and files(project.root) == after)
    check("the same number pressed again from a page drawn now writes nothing either",
          set_limit(site, "2").status == 303 and files(project.root) == after)
    check("the limit is the one asked for", Config.load(path).scenario_budget_ms == 2000)


def test_a_file_that_changes_in_the_instant_of_the_press_is_left_as_it_is(project, monkeypatch):
    path = written(project)
    site, _ = served(project)
    real = Config.load

    def meanwhile(where, *args, **kwargs):
        loaded = real(where, *args, **kwargs)
        if Path(where).name.endswith(".tmp"):
            path.write_text(path.read_text(encoding="utf-8") + "# meanwhile\n", encoding="utf-8")
        return loaded
    page = page_of(site)
    monkeypatch.setattr(time_limit.Config, "load", meanwhile)
    reply = set_limit(site, "2", page)
    check("refused", reply.status == 409 and "in the instant of the press" in reply.body, reply.body[:300])
    check("the file holds what was written meanwhile, and no half of anything",
          path.read_text(encoding="utf-8").endswith("# meanwhile\n") and the_line(path.read_text(encoding="utf-8"))
          == project_setup.limit_line(None))
    check("and nothing is left beside it", not list(project.root.glob(".echolot.yml.*")))


def test_a_file_that_cannot_be_written(project, monkeypatch):
    path = written(project)
    site, _ = served(project)
    before = path.read_bytes()

    def refuses(src, dst):
        raise PermissionError(13, "Permission denied")
    monkeypatch.setattr(time_limit.os, "replace", refuses)
    reply = set_limit(site, "2")
    check("said, and nothing changed", reply.status == 500 and "Permission denied" in reply.body
          and path.read_bytes() == before and not list(project.root.glob(".echolot.yml.*")), reply.body[:300])


# --- the request itself ------------------------------------------------------------------------------

def test_a_press_writes_that_one_file_and_nothing_else(project):
    written(project)
    project.traces().report(data=known())
    site, _ = served(project)
    before = files(project.root)
    check("taken", set_limit(site, "2").status == 303)
    after = files(project.root)
    check("echolot.yml changed, and no other file is new, gone or changed",
          {n for n in set(before) | set(after) if before.get(n) != after.get(n)} == {CONFIG}, sorted(set(after) ^ set(before)))


def test_nothing_from_the_form_is_a_path_or_a_piece_of_yaml(project):
    path = written(project)
    site, _ = served(project)
    before = files(project.root)
    for name in ("x: 1", "../../etc/passwd", "coldStart\nbudget_ms: 1"):
        reply = set_limit(site, "2", scenario=name)
        check(f"a scenario {name!r} the config does not name is refused, and nothing is written",
              reply.status in (400, 409) and files(project.root) == before, reply.status)
    reply = set_limit(site, "2", back="../../elsewhere", config="/tmp/x.yml", path="other.yml", budget_ms="9999")
    check("taken, and a page name it does not know sends the browser to the start",
          reply.status == 303 and dict(reply.headers)["Location"] == f"/{site.token}/#{limit_page.ID}")
    check("one file changed, by one number", Config.load(path).scenario_budget_ms == 2000
          and not (project.root / "other.yml").exists() and "9999" not in path.read_text(encoding="utf-8"))


def test_the_request_is_refused_as_every_other_press_is(project):
    path = written(project)
    with running(project) as server:
        site = server.site
        before = files(project.root)
        body = ("limit=2&seen=" + "0" * 64 + "&rest=" + "0" * 64).encode()
        own = {"Origin": site.origin}
        for name, where, how, expected in (
                ("no token", "/limit", own, 403),
                ("a wrong token", "/nope/limit", own, 403),
                ("no origin", f"/{site.token}/limit", {}, 403),
                ("another origin", f"/{site.token}/limit", {"Origin": "https://evil.example"}, 403),
                ("the origin `null`", f"/{site.token}/limit", {"Origin": "null"}, 403),
                ("its own origin, sent from another site", f"/{site.token}/limit", {**own, "Sec_Fetch_Site": "cross-site"}, 403),
                ("another name for this machine", f"/{site.token}/limit", {**own, "host": f"localhost:{site.port}"}, 403)):
            how = dict(how)
            host = how.pop("host", "")
            status, _, said = send(server, where, body, host=host, **how)
            check(f"{name}: {expected}", status == expected, (status, said[:120]))
            check(f"{name}: told nothing", "<" not in said and site.token not in said and "echolot.yml" not in said, said)
        check("nothing written", files(project.root) == before)
        status, _, said = send(server, f"/{site.token}/limit", b"limit=2&pad=" + b"x" * ui.BODY_CAP, **own)
        check("a body over the cap is refused unread", status == 413 and files(project.root) == before)
        status, _, _ = send(server, f"/{site.token}/limit", b"limit=\xff", **own)
        check("bytes that are no text", status == 400 and files(project.root) == before)
        page = read(get(site).body)
        fields = sent_by(the_form(page))
        status, headers, _ = send(server, f"/{site.token}/limit",
                                  "&".join(f"{k}={v}" for k, v in {**fields, "limit": "2"}.items()).encode(),
                                  **own, Sec_Fetch_Site="same-origin")
        check("and the server's own page is taken", status == 303 and headers["Location"] == f"/{site.token}/#{limit_page.ID}"
              and Config.load(path).scenario_budget_ms == 2000, (status, headers))
    site = site_of(project)
    before = files(project.root)
    reply = get(site, "limit")
    check("a read of its address changes nothing, and sends the browser to the start page", reply.status == 303
          and dict(reply.headers)["Location"] == f"/{site.token}/" and files(project.root) == before)


# --- the report is the old one until the recordings are read again -----------------------------------

def no_limit_report() -> dict:
    return plain.annotate(make([], duration=1920.0, budget=None))


def test_after_a_change_the_report_says_it_is_the_old_one_and_reads_the_recordings_again(project, adb):
    adb.listing = ""        # no phone at all
    written(project)
    project.traces(n=3).report(data=no_limit_report())
    site, echolot = served(project)
    page = page_of(site, "report")
    check("beside the verdict: the field, and no word of an old report yet", the_form(page)
          and not page.all("div", id=f"{limit_page.ID}-was") and "No time limit is set" in page.one("h1").text
          + page.one("article", "launch").one("details", "foot").text)
    reply = set_limit(site, "1.5", page)
    check("taken, and the browser is sent back to the report", reply.status == 303
          and dict(reply.headers)["Location"] == f"/{site.token}/report#{limit_page.ID}")
    page = page_of(site, "report")
    was = page.one("div", id=f"{limit_page.ID}-was")
    check("the verdict is the report's, as it was: nothing is worked out in the page",
          "No time limit is set" in page.one("article", "launch").one("details", "foot").text,
          page.one("article", "launch").one("details", "foot").text)
    card = page.one("article", "lim-tile")
    check("the card names the limit the press set, and draws nothing against it yet",
          figure_of(card) == ("1.5 s", "set") and not card.all("div", "lim-draw"), figure_of(card))
    said = was.all("p")[0].text
    check("one sentence says why", said == "This report was made with no time limit. echolot reads the limit "
          "when it reads the recordings, so the report changes once they are read again.", said)
    go = was.one("form")
    check("and the press that reads them again goes to the button's own address", go.attrs["action"] == f"/{site.token}/check"
          and sent_by(go) == {"what": "read:coldStart", "again": "1"} and go.one("button").text == "Read the recordings again"
          and "disabled" not in go.one("button").attrs)
    check("with what it does, and that the phone is not needed", go.one("p").text
          == "The 3 recordings that are here are read again: about 10 seconds. The phone is not needed.", go.one("p").text)
    check("the start page says the same under All settings", setting(page_of(site), "Time limit").all(
        "div", id=f"{limit_page.ID}-was"))
    check("pressed", press(site, "check", sent_by(go)).status == 303)
    check("analyze alone, over the recordings that are here, with no comparison: they are the same recordings",
          [r[0] for r in echolot.ran] == ["analyze"] and len([a for a in echolot.ran[0] if a.endswith(".perfetto-trace")]) == 3
          and not (project.root / ".echolot" / "out" / "before.json").exists(), echolot.ran)
    check("the phone was asked for nothing but its list", all(a[:2] == ["adb", "devices"] for a in adb.asked))


def test_a_report_made_with_the_limit_in_force_says_nothing_more(project):
    written(project, "0.5")
    project.traces().report(data=known())       # made against 0.5 s
    page = page_of(served(project)[0], "report")
    check("the field, with the limit, and no callout", the_form(page)
          and the_form(page).one("input", name="limit").attrs["value"] == "0.5"
          and not page.all("div", id=f"{limit_page.ID}-was"))
    card = page.one("article", "lim-tile")
    check("the card has the limit, allowed, with the launch drawn against it",
          figure_of(card) == ("0.50 s", "allowed") and card.all("div", "lim-draw"), figure_of(card))


def test_what_sets_the_limit_is_a_fold_of_the_card_closed_unless_the_report_is_behind(project, adb):
    adb.listing = ""
    written(project, "0.5")
    project.traces().report(data=known())
    site, _ = served(project)
    card = page_of(site, "report").one("article", "lim-tile")
    fold = card.one("details", "lim-f")
    check("the field is in a fold of the card, closed, named for what it does",
          "open" not in fold.attrs and fold.one("summary").text == "Change the limit" and fold.all("form", id=FORM), fold.attrs)
    check("a press comes back to the limit's address, which opens the fold (limit.js)",
          "location.hash" in kit.asset("limit.js"))
    check("changed", set_limit(site, "1.5", page_of(site, "report")).status == 303)
    fold = page_of(site, "report").one("article", "lim-tile").one("details", "lim-f")
    check("a report made with another limit keeps it open: the note that says so is in it",
          "open" in fold.attrs and fold.all("div", id=f"{limit_page.ID}-was"), fold.attrs)
    check("taken off", set_limit(site, "", page_of(site, "report")).status == 303)
    project.report(data=no_limit_report())
    fold = page_of(site, "report").one("article", "lim-tile").one("details", "lim-f")
    check("with none set, the fold sets one", fold.one("summary").text == "Set a limit", fold.one("summary").text)


@pytest.mark.skipif(browser.find() is None, reason="no Chrome here to open the page in")
def test_the_limits_card_is_about_as_tall_as_the_launchs_beside_it(project, adb, tmp_path):
    written(project, "0.5")
    project.traces().report(data=known())
    page = tmp_path / "report.html"
    page.write_text(get(served(project)[0], "report").body, encoding="utf-8")
    chrome = browser.Chrome(browser.find())
    try:
        tab = chrome.page(1440, 900, reduce=True)
        tab.goto(page.as_uri())
        tall = tab.eval("[...document.querySelectorAll('article.launch, article.lim-tile')]"
                        ".map(n => [n.className.split(' ')[1], n.getBoundingClientRect().height, n.getBoundingClientRect().top])")
        (_, launch, at), (_, limit, beside) = sorted(tall, key=lambda r: r[0] != "launch")
        check("the two stand side by side, the limit's card within a gap of the launch's height, its field folded",
              abs(at - beside) < 1 and abs(limit - launch) <= 24, tall)
    finally:
        chrome.close()


@pytest.mark.parametrize("typed, said", [("2", ("2.0 s", "set")), ("", None)])
def test_a_limit_changed_since_the_report_is_the_one_the_card_names(project, typed, said):
    written(project, "0.5")
    project.traces().report(data=known())       # made against 0.5 s
    site, _ = served(project)
    check("changed", set_limit(site, typed).status == 303)
    page = page_of(site, "report")
    card = page.one("article", "lim-tile")
    check("the card names what is set now, not what the report was made with: none, in a sentence",
          (figure_of(card) == said if said else card.one("p", "lim-none").text == "No limit is set.")
          and not card.all("div", "lim-draw"), card.text)
    check("and the note under the field says which the report was made with",
          "This report was made with a limit of 0.5 s." in page.one("div", id=f"{limit_page.ID}-was").text)


def test_with_no_recordings_here_the_next_check_holds_the_launch_against_the_limit(project):
    written(project, "2")
    project.report(data=no_limit_report())
    page = page_of(served(project)[0], "report")
    was = page.one("div", id=f"{limit_page.ID}-was")
    check("said, with no button", "the next check holds the launch against the limit" in was.text and not was.all("form"),
          was.text)


def test_while_a_check_runs_the_recordings_are_not_read_again(project):
    written(project, "2")
    project.traces().report(data=no_limit_report())
    a_run(project)
    page = page_of(served(project)[0], "report")
    button = page.one("div", id=f"{limit_page.ID}-was").one("button")
    check("the button is there, disabled, and says why", "disabled" in button.attrs
          and "a check is running" in page.one("div", id=f"{limit_page.ID}-was").one("p", "lim-hint").text)


# A Russian page says the card in Russian: no word of three Latin letters
# outside a name in code, and none of the English the engine writes (#1651).
LATIN = re.compile(r"[A-Za-z]{3,}")


def _russian(site: ui.Site):
    return read(get(site, "report", Cookie="echolot-lang=ru").body).one("div", id=f"{limit_page.ID}-was")


def test_a_russian_page_says_what_reading_again_does_in_russian(project, adb):
    """#1651: the line under «Прочитать записи заново» was the engine's
    English; it is said from the catalogs, as the start page says the same
    button's cost."""
    adb.listing = ""
    written(project)
    project.traces(n=5).report(data=no_limit_report())
    site, _ = served(project)
    check("set", set_limit(site, "1.5", page_of(site, "report")).status == 303)
    was = _russian(site)
    check("the button", was.one("button").text == "Прочитать записи заново", was.one("button").text)
    hint = was.one("p", "lim-hint").text.replace("\u00a0", " ")
    check("the line under it, in Russian", hint == "5 записей уже здесь. Чтение займёт около 10 секунд. Телефон не нужен.",
          hint)
    check("and no English left in the card", not LATIN.search(was.text.replace("echolot", "")), was.text)
    check("the English page says it as before", page_of(site, "report").one("div", id=f"{limit_page.ID}-was").one(
        "p", "lim-hint").text == "The 5 recordings that are here are read again: about 10 seconds. The phone is not "
                                "needed.")


def test_a_russian_page_says_why_it_cannot_read_again_now(project):
    written(project, "2")
    project.traces().report(data=no_limit_report())
    a_run(project)
    hint = _russian(served(project)[0]).one("p", "lim-hint").text
    check("in Russian", hint == "Не сейчас: идёт проверка. На стартовой странице видно, как далеко она продвинулась.", hint)


@pytest.mark.parametrize("n, unread, said", [
    (1, True, "1 запись ждёт чтения, она новее отчёта. Чтение займёт около 5 секунд. Телефон не нужен."),
    (3, True, "3 записи ждут чтения, они новее отчёта. Чтение займёт около 10 секунд. Телефон не нужен."),
    (1, False, "1 запись уже здесь. Чтение займёт около 5 секунд. Телефон не нужен.")])
def test_every_form_of_the_line_is_said_in_russian(n, unread, said):
    from echolot import check as check_mod
    got = str(i18n.said(check_mod.read_again(n, unread), "ru")).replace("\u00a0", " ")
    check("said", got == said, got)


@pytest.mark.parametrize("code, shown", [("en", "1.5"), ("ru", "1,5")])
def test_the_field_writes_the_limit_as_the_pages_language_writes_a_number(project, code, shown):
    """#1655: «1,5» on a Russian page, as every other number on it; «1.5» in English."""
    written(project, "1.5")
    project.traces().report(data=known())
    page = read(get(served(project)[0], "report", Cookie=f"echolot-lang={code}").body)
    value = the_form(page).one("input", name="limit").attrs["value"]
    check("the field's value", value == shown, value)


@pytest.mark.parametrize("typed", ["1,5", "1.5"])
def test_a_comma_or_a_point_sets_the_same_limit(project, typed):
    path = written(project, "0.5")
    project.traces().report(data=known())
    site, _ = served(project)
    reply = set_limit(site, typed, read(get(site, "report", Cookie="echolot-lang=ru").body))
    check("taken", reply.status == 303 and Config.load(path).scenario_budget_ms == 1500, reply.status)


@pytest.mark.skipif(browser.find() is None, reason="no Chrome here to open the page in")
def test_in_chrome_a_russian_page_takes_the_limit_typed_with_a_comma_or_a_point(project, adb):
    """#1655: the field says «1,5» on a Russian page; typed with either sign
    and sent from the browser, the limit is 1.5 s both times."""
    adb.listing = ""
    path = written(project, "0.5")
    project.traces().report(data=known())
    chrome = browser.Chrome(browser.find())
    try:
        with running(project) as server:
            site = server.site
            tab = chrome.page(1280, 900, reduce=True)
            tab.send("Network.setCookie", {"name": "echolot-lang", "value": "ru", "url": site.origin})
            for typed in ("1,5", "1.5"):
                tab.goto(f"{site.origin}/{site.token}/report")
                field = f"document.getElementById('{limit_page.ID}-in')"
                check("the field says 0,5", tab.eval(f"{field}.value") == "0,5", tab.eval(f"{field}.value"))
                tab.eval(f"{field}.value = {typed!r}; {field}.form.requestSubmit()")
                end = time.monotonic() + 10
                while time.monotonic() < end and Config.load(path).scenario_budget_ms != 1500:
                    time.sleep(0.05)
                check(f"typed {typed}: the limit is 1.5 s", Config.load(path).scenario_budget_ms == 1500)
                tab.goto(f"{site.origin}/{site.token}/report")
                check("and the page it comes back to says it with a comma",
                      tab.eval(f"{field}.value") == "1,5", tab.eval(f"{field}.value"))
                path.write_text(path.read_text(encoding="utf-8").replace("budget_ms: 1500", "budget_ms: 500"),
                                encoding="utf-8")
                check("put back", Config.load(path).scenario_budget_ms == 500)
    finally:
        chrome.close()


def test_reading_again_where_nothing_is_here_is_refused(project):
    written(project, "2")
    project.report(data=no_limit_report())
    site, echolot = served(project)
    reply = press(site, "check", {"what": "read:coldStart", "again": "1"})
    check("refused, and nothing ran", reply.status == 409 and "wait to be read" in reply.body and not echolot.ran,
          reply.body[:300])


def test_the_new_limit_is_the_one_analyze_reads_in_a_terminal(project, tmp_path):
    """`echolot analyze` on the config as the press left it: the report holds the launch against the new limit."""
    path = written(project)
    site, _ = served(project)
    check("taken", set_limit(site, "1.5").status == 303)
    trace = project.root / ".echolot" / "traces" / "coldStart_iter000.perfetto-trace"
    trace.parent.mkdir(parents=True, exist_ok=True)
    trace.write_bytes(fixture.build(fully_drawn="app"))
    said = io.StringIO()
    with recorder.isolated(), contextlib.redirect_stdout(said), contextlib.redirect_stderr(said):
        code = main_mod.main(["analyze", str(trace), "-c", str(path), "-o", str(tmp_path / "out")])
    check("analyze: exit 0", code == 0, said.getvalue()[-800:])
    report = json.loads((tmp_path / "out" / "report.json").read_text(encoding="utf-8"))
    check("the report carries the limit, and its verdict is the launch against it",
          report["budget_ms"] == 1500 and report["verdict"]["budget_ms"] == 1500
          and "You allowed 1.5 s" in report["verdict"]["text"], report.get("verdict"))


# --- the page itself ---------------------------------------------------------------------------------

def test_a_report_written_to_disk_has_no_field(project):
    html = report_page.render(known())
    check("no field, no form, no word of the limit's part", limit_page.ID not in html and "<form" not in html
          and kit.asset("limit.css") not in html)


def test_with_script_off_the_field_is_a_form(project):
    written(project)
    project.traces().report(data=no_limit_report())
    site, _ = served(project)
    for where in ("", "report"):
        form = the_form(page_of(site, where))
        check(f"/{where}: a form of the browser's own", form.attrs["method"] == "post"
              and form.attrs["action"] == f"/{site.token}/limit" and form.one("button").attrs["type"] == "submit"
              and form.one("input", name="limit").attrs["type"] == "text")
        needs = [n for n in form.walk() if "needs-js" in (n.attrs.get("class") or "").split()]
        check(f"/{where}: nothing in it needs script", not needs)


def test_all_settings_says_the_limit_is_the_one_thing_it_changes(project):
    written(project)
    page = page_of(served(project)[0])
    # The sound at the end of a run comes first: this browser's setting, not the project's (#1470).
    sound = page.one("section", id="sound").all("p", "small")
    intro = [p for p in page.one("div", id="settings").all("p", "small") if p not in sound][0].text
    check("the fold's first sentence names the limit and its line: the number of launches is beside the button (#1331)",
          "Nothing here is changed from the page but the time limit, in the one line of echolot.yml that holds it"
          in intro and "launches" not in intro, intro)


def test_each_state_is_one_page_with_ids_of_its_own(project):
    written(project)
    project.traces().report(data=no_limit_report())
    site, _ = served(project)
    check("set", set_limit(site, "2").status == 303)
    for where in ("", "report"):
        body = get(site, where).body
        page = read(body)
        ids = [n.attrs["id"] for n in page.walk() if "id" in n.attrs]
        check(f"/{where}: no id twice", len(ids) == len(set(ids)), sorted(i for i in set(ids) if ids.count(i) > 1))
        mine = page.one(None, id=limit_page.ID)
        primary = [n for n in page.walk() if "primary" in (n.attrs.get("class") or "").split() and "disabled" not in n.attrs]
        ours = [n for n in mine.walk() if "primary" in (n.attrs.get("class") or "").split() and "disabled" not in n.attrs]
        if where:
            check("/report: reading again is the one next step that can be taken", len(primary) == 1 and ours == primary,
                  [n.text for n in primary])
        else:
            check("/: the start page keeps its own next step: the limit's part adds none", not ours, [n.text for n in ours])
        check(f"/{where}: its own styles and script are written in, once", body.count(kit.asset("limit.css")) == 1
              and body.count(kit.asset("limit.js")) == 1)


def test_reading_writes_nothing_in_any_state_of_the_limit(project, tmp_path_factory):
    for name, build in {"no limit": lambda p: written(p), "a limit": lambda p: written(p, "2"),
                        "declined": lambda p: _local(p, written(p, "2")),
                        "by hand": lambda p: _by_hand(p, written(p, "2")),
                        "behind": lambda p: (written(p, "2"), p.traces().report(data=no_limit_report()))}.items():
        root = tmp_path_factory.mktemp("state")
        os.chdir(root)
        build(Project(root))
        site = site_of(Project(root))
        before = files(root)
        for path in ("", "report"):
            get(site, path)
        check(f"{name}: every file is as it was, and none is new", files(root) == before)


def test_without_the_address_of_the_limit_the_pages_are_as_they_were(project, monkeypatch):
    written(project)
    project.traces().report(data=no_limit_report())
    monkeypatch.setattr(ui, "ROUTES", [r for r in ui.ROUTES if r.name != "limit"])
    site, _ = served(project)
    page = page_of(site)
    check("no field, and the row says which line to edit", not page.all("form", id=FORM)
          and "A line under scenario: in echolot.yml sets one" in setting(page, "Time limit").text)
    check("nothing beside the verdict", not page_of(site, "report").all("section", id=limit_page.ID))
    check("and the fold's sentence is as it was", "and the time limit" not in page.one("div", id="settings").text)


def test_the_limits_own_styles_keep_to_the_tokens():
    css = kit.asset("limit.css")
    literal = re.compile(r"#[0-9a-fA-F]{3,8}\b|\brgba?\(|\bhsla?\(")
    check("no colour of its own", not literal.search(css), literal.findall(css))
    check("nothing is fetched by it", not any(word in css for word in ("url(", "@import", "@font-face")))
    check("the tokens are the shared ones", not _blocks(css, ":root {"))
    mine = set(re.findall(r"^\.([a-z][a-z0-9-]*)", re.sub(r"/\*.*?\*/", "", css, flags=re.S), flags=re.M))
    shared = "".join(kit.asset(n) for n in ("base.css", "start.css", "tiles.css", "picks.css", "report.css", "answer.css",
                                             "setup.css", "compare.css"))
    theirs = set(re.findall(r"\.([a-z][a-z0-9-]*)", re.sub(r"/\*.*?\*/", "", shared, flags=re.S)))
    check("a class it names by itself is no other sheet's", not mine & theirs, sorted(mine & theirs))
    check("and its files are inside the package", all((PAGES / n).is_file() for n in limit_page.CSS + limit_page.JS))
    check("the start page's own sheets are untouched by it", all(n not in start_page.CSS for n in limit_page.CSS))


@pytest.mark.skipif(shutil.which("node") is None, reason="node is not here to parse the script")
def test_the_script_parses():
    done = subprocess.run(["node", "--check", str(PAGES / "limit.js")], capture_output=True, text=True)
    check("limit.js is JavaScript", done.returncode == 0, done.stderr)


def test_the_script_asks_no_server_anything_and_opens_the_fold_alone():
    script = kit.asset("limit.js")
    check("nothing is fetched, sent or loaded", not [word for word in REACHING_OUT if word in script])
    check("it reads the address and opens a fold, nothing more", "location.hash" in script and ".open = true" in script
          and "submit" not in script)
