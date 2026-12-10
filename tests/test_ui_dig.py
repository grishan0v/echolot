#!/usr/bin/env python3
"""Dig deeper in `echolot ui`: the screen before an agent starts, the agent at
work on its investigation's page, Stop, and what is left after it.

What is pinned here, a test per state:

  - no client the page can start: no Start, and the request to copy;
  - the screen before it starts: under whose account, how long, what it
    costs, what it does, the exact list it may run and that the rest is
    refused, what changes, what Stop does, and the way out;
  - a press: the investigation opened with the question, then the client
    started as a job with the command line the server built;
  - the agent at work: each phase, from what runs under it, and nothing
    moved for about ten minutes, with Stop beside it;
  - after it: stopped with markers left and with none, failed, cut short,
    ended with no verdict, ended with one, a question nobody answered; the
    markers taken out and the investigation closed at a press;
  - one thing at a time: a check running, an agent running, a second press;
  - what the server refuses of the new requests.

A fake client (`tests/fake_claude.py`) stands in for Claude Code: it takes
the same command line, writes rounds and a verdict into the investigation as
an agent would, and is run by the real job in this process. echolot's own
commands (`hunt`, `mark --remove`) are the real ones, run here. adb is the
double of `tests/test_ui.py`. Nothing starts the real client, needs a phone or
the network, or waits on a timer.
"""

from __future__ import annotations

import contextlib
import copy
import io
import html
import json
import os
import re
import shlex
import shutil
import subprocess
from html.parser import HTMLParser
import sys
import time
from pathlib import Path
from urllib.parse import urlencode

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from echolot import dig, job, plain, ready, recorder, state, ui  # noqa: E402
from echolot.config import Config  # noqa: E402
from echolot import hunt as hunt_mod  # noqa: E402
from echolot import main as main_mod  # noqa: E402
from echolot.pages import dig_page  # noqa: E402
from tests import browser, fake_claude  # noqa: E402
from tests.support import check  # noqa: E402
from tests.test_report_page import copied_in_node, known, put_together, read  # noqa: E402
from tests.test_ui import LAUNCH, SEVERAL, Adb, Project, get, running, site_of  # noqa: E402
from tests.test_ui_check import a_run  # noqa: E402

CONFIG = LAUNCH + 'instrumentation:\n  allowed: ["app/src/main"]\n  temp_prefix: AGENTTMP_\nloop:\n  max_rounds: 3\n'
PROGRAM = "/opt/example/bin/claude"
SIGNED_IN = dig.Client(program=PROGRAM, version="2.1.300", account="you@example.com")
MARKED = "app/src/main/java/com/example/app/Store.kt"


@pytest.fixture(autouse=True)
def quiet(monkeypatch):
    monkeypatch.setenv("ECHOLOT_NO_RECORD", "1")


@pytest.fixture
def adb(monkeypatch):
    return Adb(monkeypatch)


@pytest.fixture
def project(tmp_path, monkeypatch, adb) -> Project:
    monkeypatch.chdir(tmp_path)
    p = Project(tmp_path).app().config(CONFIG).agents().doctor().traces().report()
    for rel in dig.LAYER:
        (tmp_path / rel).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / rel).write_text("the layer echolot init installs\n", encoding="utf-8")
    return p


class Echolot:
    """echolot's own commands as the page runs them and waits for them: the
    real ones, in this process."""

    def __init__(self):
        self.ran: list[list[str]] = []
        self.printed: list[str] = []

    def __call__(self, argv, **kw):
        check("the echolot that serves the page, by its module", argv[:3] == [sys.executable, "-m", "echolot"], argv)
        check("run without an agent session's names: its line is the page's (#1132)",
              kw.get("env") is not None and not set(job.agents()) & set(kw["env"]), sorted(kw.get("env") or ()))
        self.ran.append(list(argv[3:]))
        out, err = io.StringIO(), io.StringIO()
        here = Path.cwd()
        os.chdir(kw["cwd"])
        try:
            with recorder.isolated(), contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
                code = main_mod.main(list(argv[3:]))
        finally:
            os.chdir(here)
        self.printed.append(out.getvalue())
        return subprocess.CompletedProcess(argv, code, out.getvalue(), err.getvalue())


class Table:
    """The processes of this computer, as a test names them; signals are
    recorded and nothing is sent to any real process."""

    def __init__(self, rows=()):
        self.rows = list(rows)
        self.sent: list[tuple[int, int]] = []

    def __call__(self):
        return list(self.rows)

    def kill(self, pid, signum):
        self.sent.append((pid, signum))


def serving(project: Project, plan: dict | None = None, client: dig.Client = SIGNED_IN, on_wait=None,
            table: Table | None = None):
    """The site, with the fake client in place of Claude Code, run to its end
    by the real job before the press is answered."""
    site = site_of(project)
    site.agent = lambda: client
    echolot = Echolot()
    site.run = echolot
    claude = fake_claude.Claude(PROGRAM, plan or {"do": "verdict"}, on_wait=on_wait)
    table = table or Table()
    site.procs = table
    site.spawn = lambda root, name, plan_: job.run(root, name, plan_, popen=claude, signals=False,
                                                   procs=table, kill=table.kill)
    return site, claude, echolot


def press(site: ui.Site, path: str, fields: dict | None = None, **headers: str) -> ui.Reply:
    sent = {"Host": site.host, "Origin": site.origin, "Sec-Fetch-Site": "same-origin", "Content-Type": ui.FORM, **headers}
    return ui.answer(site, "POST", f"/{site.token}/{path}", sent, urlencode(fields or {}).encode())


def ticked(*keys: str) -> dict:
    return {f"pick.{key}": "1" for key in keys}


def page(reply: ui.Reply):
    check("a page", reply.status == 200, (reply.status, reply.body[:400]))
    return read(reply.body)


def panel(site: ui.Site, n: int = 1):
    return page(get(site, f"hunt/{n}/answer")).one("section", id="dig")


# --- the way to it, on the report -----------------------------------------------------------------

def test_no_client_the_page_can_start_leaves_the_request_to_copy(project):
    site = site_of(project)             # the conftest's computer: no Claude Code on it
    report = page(get(site, "report"))
    dialog = report.one("dialog", "ask")
    check("the dialog has no Start", not report.all("button", id="ask-start"))
    check("it says where to paste and why the page cannot start one",
          "Paste the request into Claude Code, Codex or Cursor opened on the project. The page cannot start one "
          "itself: Claude Code is not installed on this computer" in dialog.text, dialog.text)
    check("Copy the request is its one next step", dialog.one("button", id="ask-copy").attrs["class"] == "btn primary")
    consent = page(press(site, "dig/ask", ticked("main_thread_waits")))
    check("the screen before it has no Start either", not consent.all("button", id="dig-start"))
    check("and says why, with the way out", "Claude Code is not installed on this computer" in consent.one(
        "div", id="dig-why").text and "copy it into an agent of your own" in consent.one("div", id="dig-why").text)
    check("the request to copy is there, as the report puts it together", consent.one("pre", id="dig-request").text
          .startswith("/echolot-hunt `coldStart` takes 1,920 ms"))
    check("copying it is the one next step, and nothing is said to start", consent.one("button", id="dig-copy").attrs[
        "class"] == "btn primary needs-js" and "Exactly what starts" not in consent.text)
    site.agent = lambda: dig.Client(program=PROGRAM, version="2.1.300", why="Claude Code is installed and not "
                                    "signed in. Sign in once in a terminal (`claude auth login`), then come back.")
    report = page(get(site, "report"))
    check("signed out: no Start, and the sentence", not report.all("button", id="ask-start")
          and "not signed in" in report.one("dialog", "ask").text)


def test_a_report_leads_to_the_screen_before_it_starts(project):
    site, _, _ = serving(project)
    report = page(get(site, "report"))
    form = report.one("form", id="ask-start-form")
    check("the dialog's Start goes to that screen, and starts nothing", form.attrs["action"] ==
          f"/{site.token}/dig/ask" and report.one("button", id="ask-start").text == "Start it from here")
    check("Copy the request is the second choice beside it", report.one("button", id="ask-copy").attrs["class"]
          == "btn line")
    noscript = [n for n in report.walk() if n.tag == "noscript" and "Dig deeper" in n.text]
    check("with script off the same is a form of boxes", noscript, [n.text[:80] for n in report.all("noscript")])


def test_the_report_s_form_where_script_is_off(project):
    """The boxes of the `<noscript>` form, read as a browser with script off
    reads them, send what the screen before the agent takes."""
    site, _, _ = serving(project)
    body = get(site, "report").body
    start = body.index('<noscript><section class="stack gap-3 dig-no-js"')
    form = read(body[start:body.index("</noscript>", start)].replace("<noscript>", ""))
    names = [i.attrs["name"] for i in form.all("input")]
    check("a box per check that found something, by its key", names == [
        "pick.main_thread_waits", "pick.uninstrumented_cpu", "pick.binder_txn"], names)
    check("sent to the screen before it starts", form.one("form").attrs["action"] == f"/{site.token}/dig/ask")


# --- the screen before it starts ---------------------------------------------------------------------

# A project of many modules: `scan` names each one's source folder in `instrumentation.allowed`.
MODULES = ["app/src/main", "feature/feed/src/main", "feature/search/src/main", "core/data/src/main",
           "core/ui/src/main"]


def many_modules(project: Project) -> Project:
    return project.config(CONFIG.replace('allowed: ["app/src/main"]',
                                         "allowed: [" + ", ".join(f'"{m}"' for m in MODULES) + "]"))


def test_many_folders_it_may_edit_are_a_count_in_its_sentences_and_a_list_once(project):
    """A project of eighty-five modules spelt every folder out in "What it
    does" and again in "What it may do without asking", two walls of text
    before Start. Past three, the sentences count them and one fold lists
    them; three or fewer are named where they are."""
    site, _, _ = serving(many_modules(project))
    consent = page(press(site, "dig/ask", ticked("main_thread_waits")))
    blocks = {b.one("h2").text: b for b in consent.all("section", "dig-block")}
    check("what it does counts them", "temporary markers into files under the app's 5 source folders, rebuilds the "
          "app" in blocks["What it does"].text, blocks["What it does"].text)
    may = [li.text for li in consent.one("ul", "dig-may").all("li")]
    check("and so does what it may edit", "edit files under the app's 5 source folders, and write "
          ".echolot/verdict.json, its answer" in may, may)
    fold = blocks["What it may do without asking"].one("details")
    check("one fold lists them, closed, under what it may do", fold.one("summary").text == "The 5 folders"
          and "open" not in fold.attrs and [li.text for li in fold.all("li")] == MODULES,
          [li.text for li in fold.all("li")])
    terms = consent.one("div", "dig-terms").text
    check("each folder is in what it agrees to once (the exact command, in its own fold, names them as it runs)",
          all(terms.count(m) == 1 for m in MODULES), {m: terms.count(m) for m in MODULES})
    project.config(CONFIG.replace('allowed: ["app/src/main"]', 'allowed: ["app/src/main", "core/src/main", "ui/src/main"]'))
    consent = page(press(site, "dig/ask", ticked("main_thread_waits")))
    check("three are named in the sentences, with no fold", "temporary markers into files under app/src/main, "
          "core/src/main and ui/src/main" in consent.text and not consent.one("div", "dig-terms").all("details"),
          consent.one("div", "dig-terms").text[:300])

def test_the_screen_before_it_starts_says_what_a_person_agrees_to(project, monkeypatch):
    monkeypatch.setattr(dig, "changed_files", lambda root: 2)
    site, _, _ = serving(project)
    consent = page(press(site, "dig/ask", ticked("main_thread_waits")))
    check("the question it gets", consent.one("p", "lead").text.startswith("The question it gets: “coldStart takes "
          "1.9 s, the median of 3 launches, against a time limit of 0.5 s."))
    check("the ticked checks", [li.text for li in consent.one("ul", "dig-list").all("li")]
          == ["The screen waits for background work"])
    blocks = {b.one("h2").text: b.text for b in consent.all("section", "dig-block")}
    check("the blocks, in order", list(blocks) == ["Who does it", "How long", "What it does",
                                                   "What it may do without asking", "What changes", "Stop"], list(blocks))
    check("which client and whose account", "Claude Code 2.1.300, the one installed on this computer, under your "
          "own account, signed in as you@example.com." in blocks["Who does it"], blocks["Who does it"])
    check("what it costs, with the cap's number in that very sentence", "It costs what any session of yours costs, on "
          "your Claude plan or your API key, and it stops by itself once it has spent about $10, by its own estimate;"
          in blocks["Who does it"], blocks["Who does it"])
    check("how long, and that closing the page's server stops it", "Tens of minutes" in blocks["How long"]
          and "closing echolot ui stops the agent too" in blocks["How long"])
    check("what it does: markers under the allowed folder, rebuilds, the phone by name, rounds, cleanup",
          "temporary markers into files under app/src/main, rebuilds the app, puts it on your phone (Pixel_8) and "
          "records it again, for up to 3 rounds. At the end it takes the markers out" in blocks["What it does"],
          blocks["What it does"])
    may = [li.text for li in consent.one("ul", "dig-may").all("li")]
    check("the exact list it may run without asking", may == [
        "echolot any echolot command", "./gradlew any Gradle task of the project", "adb any command on the phone",
        "edit files under app/src/main, and write .echolot/verdict.json, its answer",
        "read the project's files, and run commands that only read, such as ls or grep"], may)
    check("everything else refused, not asked", "Everything else is refused without asking anyone: git, downloads, "
          "any other program, any other file. A question it wants to ask you is refused the same way"
          in blocks["What it may do without asking"])
    check("the working tree changes, is not committed, and what is changed already is named",
          "nothing is committed" in blocks["What changes"] and "2 files are already changed and not committed"
          in blocks["What changes"])
    check("the phone ends with a marker build", "Your phone ends with a build that has the markers in it"
          in blocks["What changes"])
    check("what Stop does", "It ends Claude Code and everything it started" in blocks["Stop"]
          and "takes them out at a press" in blocks["Stop"])
    start = consent.one("form", id="dig-start-form")
    check("Start, with the ticks again, to the server's own address", start.attrs["action"] == f"/{site.token}/dig/start"
          and [(i.attrs["name"], i.attrs["value"]) for i in start.all("input")] == [("pick.main_thread_waits", "1")])
    check("and the way out", consent.one("button", id="dig-copy").text == "Copy the request"
          and consent.one("a", "btn").text == "Back to the report")
    commands = [pre.text for pre in consent.all("pre", "dig-cmd")]
    check("exactly what starts: the investigation, then the client with its grant", commands == [
        shlex.join(["echolot", "hunt", dig.hunt_question(known()), "--since", "unknown"]),
        dig.shown(dig.rules(["app/src/main"]))], commands)
    check("nothing started and nothing opened", job.read(project.root, dig.JOB) is None
          and hunt_mod.load(project.root) is None)
    check("the policy lets it send its form here", "form-action 'self'" in consent.one(
        "meta", http_equiv="Content-Security-Policy").attrs["content"])


def test_more_than_three_ticked_is_said_to_be_too_much_for_one_question(project):
    data = known()
    for key in ("gc_pressure", "monitor_contention"):
        det = next(d for d in data["detectors"] if d["id"] == key)
        det["rows"] = [{"location": "Sync Worker", "runs": "3/3", "count": 1, "total_ms": 40.0, "detail": "background"}]
        del det["plain"], det["attention"]
    del data["verdict"]
    project.report(data=data)
    site, _, _ = serving(project)
    consent = page(press(site, "dig/ask", ticked("main_thread_waits", "uninstrumented_cpu", "binder_txn",
                                                  "gc_pressure")))
    note = [c for c in consent.all("div", "callout") if "One investigation looks at one question" in c.text]
    check("one investigation looks at one question, and fewer is suggested", note and "With 4 checks flagged"
          in note[0].text and "Flag fewer" in note[0].text, [c.text for c in consent.all("div", "callout")])
    check("Start is still there: the person decides", consent.all("button", id="dig-start"))


def test_where_the_agent_may_not_edit_is_said_and_nothing_starts(project):
    project.config(LAUNCH)
    site, _, _ = serving(project)
    consent = page(press(site, "dig/ask", ticked("main_thread_waits")))
    check("no Start", not consent.all("button", id="dig-start"))
    check("and the line to add", "instrumentation.allowed in echolot.yml names no folder"
          in consent.one("div", id="dig-why").text, consent.one("div", id="dig-why").text)
    reply = press(site, "dig/start", ticked("main_thread_waits"))
    check("a press is refused the same", reply.status == 409 and "names no folder" in reply.body)


# --- a press ------------------------------------------------------------------------------------

def test_a_press_opens_the_investigation_then_starts_the_client_in_it(project, monkeypatch):
    monkeypatch.setenv("CLAUDECODE", "1")
    site, claude, echolot = serving(project, {"do": "verdict"})
    reply = press(site, "dig/start", ticked("main_thread_waits"))
    check("sent to the investigation's page", reply.status == 303 and dict(reply.headers)["Location"]
          == f"/{site.token}/hunt/1/answer", (reply.status, reply.body[:300]))
    question = dig.hunt_question(known())
    check("the investigation was opened first, as a person opens one", echolot.ran[0] == [
        "hunt", question, "--since", "unknown", "-c", str(project.root / "echolot.yml")], echolot.ran)
    record = hunt_mod.find(project.root, "1")
    check("with the question", record["question"] == question)
    aside = [d.name for d in (project.root / ".echolot" / "traces").iterdir() if d.is_dir()]
    check("the recordings behind the report were set aside for it", len(aside) == 1 and aside[0].startswith("coldStart-"))
    argv = claude.argv
    check("then the client, with the command line the server built", argv[0] == PROGRAM and argv[1] == "-p"
          and argv[3:] == dig.command(PROGRAM, "", dig.rules(["app/src/main"]))[3:], argv[3:])
    request = argv[2]
    check("the request: the report's question and rows, then what nobody there means", request.startswith(
        "/echolot-hunt `coldStart` takes 1,920 ms") and "- worker_pool_# · main_thread_waits" in request
        and "- The investigation is open: #1, opened for this question by the page." in request
        and f"into `.echolot/traces/{aside[0]}/`" in request, request)
    check("without the name that makes a nested session", "CLAUDECODE" not in claude.env and claude.env["PYTHONUNBUFFERED"] == "1")
    state = job.read(project.root, dig.JOB)
    check("its job says which investigation and which checks", state["what"]["hunt"] == 1
          and state["what"]["picks"] == ["main_thread_waits"] and state["steps"][0]["tree"] is True)
    check("#704: the page's own echolot first in its PATH", claude.env["PATH"].split(os.pathsep)[0]
          == str(dig.own_bin()) and state["steps"][0]["path"] == [str(dig.own_bin())], claude.env["PATH"])


def test_the_question_the_press_asked_is_said_in_the_page_s_language_and_unit(project):
    """The record keeps the question in the CLI's English, "1,920 ms against
    a time limit of 500 ms"; a page says it from the facts kept beside it, in
    its own language, unit and figures (#1601)."""
    site, _, _ = serving(project, {"do": "nothing"})
    press(site, "dig/start", ticked("main_thread_waits"))
    record = hunt_mod.find(project.root, "1")
    check("the facts are kept beside the question", record["asked"] == {
        "key": "dig.question.over", "question": record["question"], "scenario": "coldStart",
        "took_ms": 1920, "budget_ms": 500}, record.get("asked"))
    for headers, said in (({}, "What makes coldStart take 1.9 s against a time limit of 0.5 s?"),
                          ({"Cookie": "echolot-lang=ru"}, "Почему coldStart длится 1,9 с при лимите 0,5 с?")):
        answer = page(get(site, "hunt/1/answer", **headers))
        head = answer.one("h1").text
        check("the head says it", head == said, head)
        check("and so does the title", said in answer.one("title").text, answer.one("title").text)
        about = [d.one("dd").text for d in answer.one("dl", "props").all("div")]
        check("as does the About row", said in about, about)
        card = page(get(site, "", **headers)).one("section", id="investigation").one("p", "inv-q").text
        check("and the start page's Investigation card", said in card and "1,920" not in card, card)


@pytest.mark.parametrize("code", ["en", "ru"])
def test_an_agent_started_from_a_page_in_russian_is_asked_to_answer_in_russian(project, code):
    """The request is in English, and the answer is read on the page that was
    pressed: one pressed in Russian asks for the prose of the answer in
    Russian, with the code and the values echolot checks left as they are.
    One pressed in English asks nothing of the kind (#1723)."""
    site, claude, _ = serving(project, {"do": "nothing"})
    press(site, "dig/start", ticked("main_thread_waits"), Cookie=f"echolot-lang={code}")
    handed = claude.argv[2]
    check("the request itself stays in English", handed.startswith("/echolot-hunt `coldStart` takes 1,920 ms")
          and "This run was started from echolot ui, and nobody is at the keyboard." in handed, handed)
    lines = handed.split("\n")
    asked = [line for line in lines if line.startswith("- Answer in ")]
    if code == "en":
        check("an English page asks for no language", not asked, asked)
        return
    check("a Russian page asks for its language, by its name and code", asked == [dig.answer_in("ru")]
          and asked[0].startswith("- Answer in Русский (`ru`), the language of the page that started you"), asked)
    check("for the prose of the answer, the parts its page shows named",
          all(part in asked[0] for part in ("the summary", "each cause's title", "mechanism", "`cost_of`", "fix")),
          asked[0])
    check("with the code and what echolot checks as they are", "Code, commands, flags, paths" in asked[0]
          and "every `location` and `detector`, `confidence`, `cleanup`" in asked[0], asked[0])
    check("among the facts, before what it may do", lines.index(asked[0]) < next(
        i for i, line in enumerate(lines) if line.startswith("- You may run")), lines)


def test_a_limit_set_at_520_ms_is_said_as_it_was_set():
    """One unit for both times, to the digits the limit needs: "0.5 s" is a
    limit nobody set (#1601)."""
    from echolot.pages import answer_page, i18n
    english = "What makes coldStart take 1,920 ms against a time limit of 520 ms?"
    hunt = {"question": english, "asked": {"key": "dig.question.over", "question": english,
                                           "scenario": "coldStart", "took_ms": 1920, "budget_ms": 520}}
    for code, said in (("en", "What makes coldStart take 1.92 s against a time limit of 0.52 s?"),
                       ("ru", "Почему coldStart длится 1,92 с при лимите 0,52 с?")):
        with i18n.use(code):
            check(code, answer_page.asked(hunt).replace("\u00a0", " ") == said, answer_page.asked(hunt))
    round_one = {"question": english, "asked": {**hunt["asked"], "budget_ms": 500}}
    with i18n.use("ru"):
        check("a round limit keeps a tenth", answer_page.asked(round_one).replace("\u00a0", " ")
              == "Почему coldStart длится 1,9 с при лимите 0,5 с?", answer_page.asked(round_one))


def test_a_question_typed_in_is_said_as_it_was_typed(project):
    from echolot.pages import answer_page
    typed = {"question": "Why is coldStart 1,920 ms?", "asked": {"key": "dig.question.over",
             "question": "What makes coldStart take 1,920 ms against a time limit of 500 ms?",
             "scenario": "coldStart", "took_ms": 1920, "budget_ms": 500}}
    check("facts made for another question are not used", answer_page.asked(typed) == typed["question"])
    check("nor are none", answer_page.asked({"question": "why"}) == "why")


def test_a_refusal_with_ways_past_it_is_laid_out_and_the_others_are_sentences():
    """#1272: one way is a line with no bullet; beside a reason of another
    client, each reason is a block of its own and each command's id its
    own; reasons with no ways are the sentences they were."""
    one = dig.Ways("Not yet: x. Add `a b` at the end of `~/.zprofile`. Then come back.", "Not yet: x.",
                   [dig.Way("Add this line at the end of `~/.zprofile`", "a b", "Its shell reads that file.")],
                   "Then come back.")
    callout = read(dig_page._why_callout(one)).one("div", id="dig-why")
    check("a way alone is no list of one", callout.one("ul").attrs["class"] == "dig-ways one"
          and callout.one("code", id="dig-way-0-0").text == "a b"
          and [x.text for x in callout.all("p")] == [
              "Not yet: x.", "Add this line at the end of ~/.zprofile:", "Its shell reads that file.",
              "Then come back.", "The request is below: copy it into an agent of your own."], callout.raw())
    both = read(dig_page._why_callout([one, "Not yet for Codex: `y`.", one])).one("div", id="dig-why")
    check("beside another reason, a block each, and ids apart",
          [d.all("p")[0].text for d in both.all("div", "dig-why1")] == ["Not yet: x.", "Not yet for Codex: y.",
                                                                       "Not yet: x."]
          and [c.attrs["id"] for c in both.all("code") if c.attrs.get("id")] == ["dig-way-0-0", "dig-way-2-0"],
          both.raw())
    plain = read(dig_page._why_callout(["Not yet: `a`.", "Not yet: b."])).one("div", id="dig-why")
    check("reasons with no ways, the sentences they were", [s.text for s in plain.all("span", "dig-why1")]
          == ["Not yet: a.", "Not yet: b."] and not plain.all("ul"), plain.raw())


def test_an_agent_whose_shell_runs_another_echolot_is_not_started(project, monkeypatch):
    """#704: the screen before the start asks the agent's shell which
    `echolot` it runs, says so where it is another, and offers no Start; a
    press is refused the same, before any investigation is opened."""
    site, claude, echolot = serving(project, {"do": "verdict"})
    asked = []
    # The other one an old pipx install, behind its link in ~/.local/bin, in
    # a home of the test's own (#1121).
    home = project.root / "home"
    other = home / ".local" / "pipx" / "venvs" / "echolot" / "bin" / "echolot"
    other.parent.mkdir(parents=True)
    other.write_text("#!/bin/sh\n", encoding="utf-8")
    (home / ".local" / "bin").mkdir()
    (home / ".local" / "bin" / "echolot").symlink_to(other)
    monkeypatch.setattr(dig.Path, "home", classmethod(lambda cls: home))
    monkeypatch.setenv("SHELL", "/bin/zsh")

    def shell(argv, cwd, env):
        asked.append(list(argv))
        said = "echolot 0.14.1\n" if argv[1:] == ["--version"] else f"{dig._AT}{home}/.local/bin/echolot\n"
        return subprocess.CompletedProcess(argv, 0, stdout=said, stderr="")
    monkeypatch.setattr(dig, "_shell", shell)
    report = page(get(site, "report"))
    check("the report's dialog asks no shell, as it asks no phone", report.all("button", id="ask-start")
          and asked == [], asked)
    consent = page(press(site, "dig/ask", ticked("main_thread_waits")))
    why = consent.one("div", id="dig-why").text
    check("the screen before the start names both echolots", "Not with this echolot: Claude Code runs commands in "
          "your login shell, and there echolot is ~/.local/bin/echolot, echolot 0.14.1, installed with pipx, while "
          f"this page is echolot {dig.__version__}" in why, why)
    # #1272: the ways past it a line each, the step that fixes it first, each
    # command on a line of its own with Copy beside it, as on the start page.
    ways = consent.one("div", id="dig-why").one("ul", "dig-ways").all("li")
    commands = [li.one("div", "command").one("code").text for li in ways]
    upgrade = f"pipx install --force echolot=={dig.__version__}"
    check("and the ways past it, a line each, the step that fixes it first", [
        li.all("p")[0].text for li in ways] == ["Upgrade it to this page's version:", "Remove it:",
                                             "Keep it, and add this line at the end of ~/.zprofile:"]
        if dig._RELEASE.fullmatch(dig.__version__) else len(ways) == 2, [li.text for li in ways])
    check("each command alone, to copy", commands[-2:] == ["pipx uninstall echolot",
                                                         f'export PATH="{dig._at_home(dig.own_bin())}:$PATH"']
          and (commands[0] == upgrade if len(commands) == 3 else True)
          and all(li.one("button").attrs["data-copy"] == li.one("div", "command").one("code").attrs["id"] for li in ways), commands)
    check("a command's words each kept whole where they fit",
          [w.text for w in ways[0].all("span", "w")] == commands[0].split(" "), ways[0].raw())
    check("and offers no Start, the request to copy", not consent.all("button", id="dig-start")
          and consent.one("button", id="dig-copy").attrs["class"] == "btn primary needs-js")
    reply = press(site, "dig/start", ticked("main_thread_waits"))
    check("a press is refused the same", reply.status == 409 and "Not with this echolot" in reply.body,
          reply.status)
    check("and opens no investigation, and starts nothing", echolot.ran == [] and claude.argv is None
          and job.read(project.root, dig.JOB) is None)


STAMP = "2026-11-24T10:00:00+00:00"
NEW_LINE = "- new in 5 of 5 runs: Thread.sleep in an initializer · main_thread_waits · 558 ms"


def comparison_beside(project: Project, of: str = STAMP) -> None:
    """A comparison of the report written at `of` against one before it, with
    a row new in every run."""
    out = project.root / ".echolot" / "out"
    (out / "comparison.json").write_text(json.dumps({
        "schema": 2, "kind": "comparison", "comparable": True, "warnings": [],
        "before": {"path": str(out / "earlier.json"), "runs": 5},
        "after": {"path": str(out / "report.json"), "runs": 5, "generated_at": of},
        "rows": [{"location": "Thread.sleep in an initializer", "detector": "main_thread_waits", "metric": "self_ms",
                  "change": "appeared", "before": None, "after": {"self_ms": 558.0, "runs": "5/5"},
                  "delta_ms": 558.0, "holds": None, "shift": None}]}), encoding="utf-8")


def copied_from_the_report(site: ui.Site, *keys: str) -> str:
    """What Copy the request copies on the served report, with `keys` ticked:
    put together by the page's own script where node is here to run it."""
    report = page(get(site, "report"))
    ticks = [report.one("input", id=f"pick-{key}") for key in keys]
    ask = report.one("dialog", "ask").attrs
    return copied_in_node(ask, ticks) if shutil.which("node") else put_together(ask, ticks)


@pytest.mark.parametrize("beside", ["this report's", "another report's", "none"])
def test_the_request_to_copy_is_the_one_the_agent_is_handed_without_what_nobody_there_means(project, beside):
    """#933, #1124: a comparison of this very report beside it puts its new and
    grown rows, before the report's rows, into the request the report's
    dialog copies, the one the screen before the start copies, and the one
    the agent is handed. Those are one request: the agent's is the copied
    one and then what a run with nobody there has to know (`dig.unattended`)."""
    project.report(data={**known(), "generated_at": STAMP})
    if beside != "none":
        comparison_beside(project, STAMP if beside == "this report's" else "2026-11-23T09:00:00+00:00")
    site, claude, _ = serving(project, {"do": "verdict"})
    copied = copied_from_the_report(site, "main_thread_waits")
    consent = page(press(site, "dig/ask", ticked("main_thread_waits"))).one("pre", id="dig-request").text
    check("the report's dialog copies what the screen before the start copies", " ".join(copied.split()) == consent,
          (copied, consent))
    rows = copied.index("The rows of the report it stands on:")
    if beside == "this report's":
        check("which carries what got worse, before the report's rows", NEW_LINE in copied
              and copied.index(NEW_LINE) < rows, copied)
    else:
        check("which carries nothing of a comparison that is not of this report", "echolot compare" not in copied,
              copied)
    press(site, "dig/start", ticked("main_thread_waits"))
    handed = claude.argv[2]
    check("the agent is handed the same, and then what nobody there means and nothing else",
          handed.startswith(copied + "\n\n") and handed[len(copied) + 2:].startswith(
              "This run was started from echolot ui, and nobody is at the keyboard."), handed)
    folder = next(d for d in (project.root / ".echolot" / "traces").iterdir() if d.is_dir())
    aside = (folder.relative_to(project.root).as_posix(),
             sum(1 for f in folder.iterdir() if f.suffix in (".perfetto-trace", ".pftrace")))
    build = dig.build_of(Config.load(project.root / "echolot.yml"), known())
    check("that part is all it adds", handed == copied + "\n\n" + dig.unattended(1, aside, ["app/src/main"], None, build),
          handed)


def test_with_several_scenarios_the_investigation_is_about_the_report_s(project):
    project.config(SEVERAL.replace("scenarios:", 'instrumentation:\n  allowed: ["app/src/main"]\nscenarios:', 1))
    project.report(".echolot/out/coldStart").report(".echolot/out/feedScroll", data={**known(), "scenario": "feedScroll"})
    project.traces("feedScroll")
    site, _, echolot = serving(project, {"do": "rounds", "rounds": 0})
    report = page(get(site, "report/feedScroll"))
    check("the report of a scenario named leads to its own screen", report.one("form", id="ask-start-form").attrs[
        "action"] == f"/{site.token}/dig/ask/feedScroll")
    consent = page(press(site, "dig/ask/feedScroll", ticked("main_thread_waits")))
    check("whose Start is about it too", consent.one("form", id="dig-start-form").attrs["action"]
          == f"/{site.token}/dig/start/feedScroll")
    reply = press(site, "dig/start/feedScroll", ticked("main_thread_waits"))
    check("started", reply.status == 303, reply.body[:300])
    check("the investigation is opened about that scenario", echolot.ran[0][-2:] == ["--scenario", "feedScroll"],
          echolot.ran[0])
    check("a scenario the config does not name is no page", press(site, "dig/ask/nowhere", ticked("x")).status == 404)


# --- the agent at work ----------------------------------------------------------------------------

def a_dig(project: Project, n: int = 1, ago: float = 120.0, pid: int | None = None, end: str | None = None,
          code: int | None = None, rounds: int = 1, log: str = "") -> None:
    """The files of an agent the page started, as the job leaves them, and
    the investigation it works in: still running under this process unless
    `end` says how it ended or `pid` names a process that is gone."""
    root, now = project.root, time.time()
    project.hunt(n, dig.hunt_question(known()), "open", reports=rounds, current=True)
    status = {"done": "done", "failed": "failed", "stopped": "stopped"}.get(end or "", "running")
    step = {"id": dig.STEP, "argv": [PROGRAM, "-p", "the request"], "shown": "claude -p '<the request>'",
            "status": status, "started": now - ago, "log": ".echolot/log/dig.agent.log", "pid": 4900, "tree": True}
    if end in ("done", "failed", "stopped"):
        step.update(finished=now - 1, exit=code if code is not None else (0 if end == "done" else 1))
    state = {"job": dig.JOB, "pid": pid or os.getpid(), "started": now - ago,
             "finished": (now - 1) if end in ("done", "failed", "stopped") else None,
             "what": {"client": "claude", "hunt": n, "question": dig.hunt_question(known()), "scenario": "coldStart",
                      "picks": ["main_thread_waits"], "report": ".echolot/out/report.json", "budget_usd": 10},
             "steps": [step]}
    if end in ("done", "failed", "stopped"):
        state["end"] = end
    folder = root / ".echolot" / "log"
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "dig.json").write_text(json.dumps(state), encoding="utf-8")
    (folder / "dig.agent.log").write_text(log, encoding="utf-8")
    for path in (root / ".echolot" / "hunt.json", folder / "dig.agent.log",
                 *(root / ".echolot" / "hunts" / str(n) / "reports").glob("*")):
        os.utime(path, (now - ago, now - ago))


def under(*args: str, age: float = 60.0) -> Table:
    """The agent (4900) and the processes under it, one a level below the last."""
    rows = [{"pid": 4900, "ppid": 1, "age": 900.0, "args": f"{PROGRAM} -p the request"}]
    for i, line in enumerate(args):
        rows.append({"pid": 5001 + i, "ppid": 4900 + (i and 100 + i), "age": age, "args": line})
    for i in range(1, len(rows) - 1):
        rows[i + 1]["ppid"] = rows[i]["pid"]
    return Table(rows)


@pytest.mark.parametrize("args, said", [
    ((), "Reading the report and the code, and deciding what to do next."),
    (("/bin/zsh -c ./gradlew :app:assembleDebug",), "Building the app for a minute."),
    (("/bin/zsh -c ./gradlew :app:installDebug", "java org.gradle.wrapper.GradleWrapperMain :app:installDebug"),
     "Building the app and putting it on the phone for a minute."),
    (("/bin/zsh -c echolot collect -c echolot.yml", "/usr/bin/python3 /bin/echolot collect -c echolot.yml",
      "adb shell perfetto -c -"), "Recording the app on the phone for a minute."),
    (("/usr/bin/python3 -m echolot analyze .echolot/traces/coldStart_iter000.perfetto-trace",),
     "Reading the recordings for a minute."),
    (("adb install -r app-debug.apk",), "Putting the app on the phone for a minute."),
    (("echolot mark --apply",), "Putting markers into the code for a minute."),
    (("echolot hunt --done --verdict .echolot/verdict.json",), "Writing down the answer for a minute."),
])
def test_each_phase_is_said_from_what_runs_under_the_agent(project, args, said):
    a_dig(project)
    site, _, _ = serving(project, table=under(*args))
    seen = panel(site)
    check("running, with what it does now", seen.attrs["data-state"] == "running"
          and seen.one("b", id="dig-phase").text == said, seen.one("b", id="dig-phase").text)
    check("how long it has run and its rounds so far", seen.one("p", id="dig-ran").text.startswith(
        "Claude Code has been at it for 2 minutes, with 1 round so far."))
    check("Stop, beside what it does", seen.one("form").attrs["action"] == f"/{site.token}/dig/stop"
          and seen.one("button").text == "Stop" and "disabled" not in seen.one("button").attrs)
    check("nothing has stood still for long: no watchdog", "hidden" in seen.one("div", id="dig-quiet").attrs)
    fragment = read(get(site, "dig/state").body).one("div", id="dig-now")
    check("the question once a second says the same, read from files and processes", fragment.attrs["data-state"]
          == "running" and fragment.attrs["data-said"] == said)


@pytest.mark.parametrize("args, said", [
    ((), "Чтение отчёта и кода и выбор следующего шага"),
    (("/bin/zsh -c echolot collect -c echolot.yml", "adb shell perfetto -c -"), "Запись приложения на телефоне"),
    (("/bin/zsh -c ./gradlew :app:installDebug",), "Сборка приложения и установка на телефон"),
    (("/bin/zsh -c ./gradlew :app:assembleDebug",), "Сборка приложения"),
    (("adb install -r app-debug.apk",), "Установка приложения на телефон"),
    (("echolot analyze .echolot/traces/coldStart_iter000.perfetto-trace",), "Чтение записей"),
    (("echolot compare before.json report.json",), "Сравнение с прошлым раундом"),
    (("echolot mark --remove",), "Удаление меток из кода"),
    (("echolot mark --apply",), "Расстановка меток в коде"),
    (("echolot hunt --done --verdict .echolot/verdict.json",), "Оформление ответа"),
    (("echolot hunt --status",), "Просмотр расследования"),
    (("adb shell ls",), "Работа с телефоном"),
    (("echolot doctor",), "Запуск echolot"),
])
def test_a_russian_page_says_each_phase_in_russian(project, args, said):
    """The dig page and the start page say what the agent is doing from the
    catalogs; the CLI's English words stay its own (#1600)."""
    a_dig(project)
    site, _, _ = serving(project, table=under(*args))
    english = dig.phase(4900, under(*args).rows)["words"]
    ru = {"Cookie": "echolot-lang=ru"}
    phase = page(get(site, "hunt/1/answer", **ru)).one("section", id="dig").one("b", id="dig-phase").text
    # On the start page the Investigation card says it, in the round the agent is in (#1462).
    on = page(get(site, "", **ru)).one("section", id="investigation").one("li", "now").one("span", "inv-doing").text
    check("the dig page says it in Russian", phase.startswith(said) and english not in phase, phase)
    check("and how long it has gone on, as a sentence", not args or phase == f"{said} идёт уже минуту.", phase)
    check("so does the start page", on == said, on)


def test_how_long_it_has_worked_keeps_up_between_rounds(project):
    """The page is drawn anew when a round comes in; between two rounds the
    question once a second says how long it has worked, so that at minute five
    the line does not still say a minute."""
    a_dig(project, ago=70)
    site, _, _ = serving(project, table=under())
    check("drawn at the first minute", panel(site).one("p", id="dig-ran").text
          == "Claude Code has been at it for a minute, with 1 round so far.")
    a_dig(project, ago=310)
    fragment = read(get(site, "dig/state").body).one("div", id="dig-now")
    check("asked at the fifth, the answer says the fifth", fragment.attrs["data-ran"]
          == "Claude Code has been at it for 5 minutes, with 1 round so far.", fragment.attrs)
    check("and the page's script puts it in place", "ran.textContent = long" in get(site, "hunt/1/answer").body)
    a_dig(project, end="stopped")
    check("an agent that ended has no such line to keep up",
          read(get(site, "dig/state").body).one("div", id="dig-now").attrs["data-ran"] == "")


def test_the_page_of_a_running_agent_keeps_up_with_script_on_and_off(project):
    a_dig(project)
    site, _, _ = serving(project, table=under())
    body = get(site, "hunt/1/answer").body
    check("with script off it loads itself again", '<noscript><meta http-equiv="refresh" content="5"></noscript>' in body)
    check("with script on it asks how far it is", f'data-poll="/{site.token}/dig/state"' in body
          and "fetch(url" in body)
    check("the rounds so far are the answer page's own", "The rounds so far" in body and "Round 1" in body)


def test_nothing_moved_for_about_ten_minutes_is_said_beside_stop(project):
    a_dig(project, ago=dig.QUIET_S + 120)
    site, _, _ = serving(project, table=under())
    seen = panel(site)
    quiet = seen.one("div", id="dig-quiet")
    check("said plainly", "hidden" not in quiet.attrs and quiet.text.startswith("Nothing has moved for 12 minutes: "
          "no round, no build, no recording.") and "Stop ends it" in quiet.text, quiet.text)
    check("with Stop beside it", seen.one("button").text == "Stop")
    a_dig(project, ago=dig.QUIET_S + 120)
    site, _, _ = serving(project, table=under("./gradlew assembleDebug", age=dig.QUIET_S + 60))
    check("a build that has run as long is named, not called stuck", panel(site).one("div", id="dig-quiet").text
          .startswith("Nothing has changed for 11 minutes: building the app is still going on."))
    a_dig(project, ago=dig.QUIET_S + 120)
    site, _, _ = serving(project, table=under("./gradlew assembleDebug", age=30))
    check("one that just started is movement", "hidden" in panel(site).one("div", id="dig-quiet").attrs)


def test_stopping_is_said_and_stop_cannot_be_pressed_twice(project):
    a_dig(project)
    site, _, _ = serving(project, table=under())
    reply = press(site, "dig/stop")
    check("back to its page", reply.status == 303 and dict(reply.headers)["Location"] == f"/{site.token}/hunt/1/answer")
    check("the request is in the job's file", job.stop_path(project.root, dig.JOB).read_text() == str(os.getpid()))
    seen = panel(site)
    check("the page says it is being stopped", seen.one("b", id="dig-phase").text.startswith("Stopping:")
          and "disabled" in seen.one("button").attrs)


# --- after it ------------------------------------------------------------------------------------

def test_stopped_with_markers_left_says_what_hunt_counts_and_takes_them_out(project):
    def press_stop(process):
        check("it works in its investigation while it runs", dig.view(project.root, None)["status"] == job.RUNNING)
        dig.stop(project.root)
    site, claude, echolot = serving(project, {"do": "hang", "rounds": 2, "markers": MARKED}, on_wait=press_stop)
    check("started", press(site, "dig/start", ticked("main_thread_waits")).status == 303)
    state = job.read(project.root, dig.JOB)
    check("it was stopped, the way Ctrl-C ends it", state["status"] == job.STOPPED)
    seen = panel(site)
    text = seen.text
    check("the page's words", "Stopped. Claude Code and everything it had started were ended." in text, text)
    check("the markers still in the code, what --remove takes out", "1 temporary marker is still in the code, in 1 "
          "file. echolot mark --remove takes out 1 of them." in text and MARKED in text, text)
    check("the phone keeps a marker build", "The app on your phone may still be a build with markers in it" in text)
    check("the investigation stays open, and can be closed", "The investigation stays open with the rounds it has"
          in text and [b.text for b in seen.all("button")] == ["Take the markers out", "Close the investigation"])
    check("stopped, it printed nothing at the end, and no empty block says so", not seen.all("pre", "dig-said"))
    check("the investigation's own line says no agent works in it now", "no agent works in it now"
          in page(get(site, "hunt/1/answer")).one("p", "lead").text)
    start = page(get(site, ""))
    check("the start page says the agent ended and its investigation is open", "The agent the page started has "
          "ended, and its investigation is still open." in start.one("div", id="dig-on").text)
    check("and there is no check to press while it is open: the page is the investigation's (#1504)",
          not start.all("section", id="check") and start.one("div", "dash").attrs["data-state"] == "hunting")

    reply = press(site, "dig/unmark")
    check("the removal is a press of its own", reply.status == 303 and echolot.ran[-1][:2] == ["mark", "--remove"],
          echolot.ran[-1])
    check("and the markers are out", "AGENTTMP_" not in (project.root / MARKED).read_text())
    seen = panel(site)
    check("the page counts again", "No temporary markers are left in the code." in seen.text
          and [b.text for b in seen.all("button")] == ["Close the investigation"])

    reply = press(site, "dig/close")
    check("closing is a press of its own", reply.status == 303 and echolot.ran[-1][:2] == ["hunt", "--done"])
    record = hunt_mod.find(project.root, "1")
    check("closed with what came of it", record["status"] == "concluded" and record["conclusion"]
          == "Stopped from echolot ui, after 2 rounds, with no answer. Closed from echolot ui.", record)
    check("then the start page is the report's again, no longer the investigation's",
          page(get(site, "")).one("div", "dash").attrs["data-state"] == "regress")
    check("and there is nothing more to close", press(site, "dig/close").status == 409)


def test_a_tagged_line_the_press_leaves_is_named_and_the_code_is_never_called_clean(project):
    """An agent's own marker: the begin on a line of its own, the end folded
    onto the call it wraps. The press takes the begin out and leaves the
    wrap; the page said no markers were left (#703)."""
    def by_hand(process):
        path = project.root / MARKED
        text = path.read_text()
        check("the fake's block ends the function", text.endswith("\n}\n"), text)
        path.write_text(text[:-len("}\n")] + '    android.os.Trace.beginSection("AGENTTMP_parse") // echolot:mark\n'
                        "    try { parse() } finally { android.os.Trace.endSection() } // echolot:mark\n}\n")
        dig.stop(project.root)
    site, _, echolot = serving(project, {"do": "hang", "rounds": 1, "markers": MARKED}, on_wait=by_hand)
    press(site, "dig/start", ticked("main_thread_waits"))
    seen = panel(site)
    text = seen.text
    check("both begins are markers the press takes out", "2 temporary markers are still in the code, in 1 file. "
          "echolot mark --remove takes out 2 of them." in text, text)
    check("and the wrap is said apart, as one that goes by hand", "1 line tagged // echolot:mark is still in the "
          "code, with more on it than the marker, so echolot mark --remove leaves it. Take the marker out of it by "
          "hand and keep the app's own code." in text, text)
    check("by its file and line", f"{MARKED}:9" in [li.text for li in seen.all("li")], text)
    check("and the press is there for the rest", [b.text for b in seen.all("button")]
          == ["Take the markers out", "Close the investigation"])

    press(site, "dig/unmark")
    check("the press left the wrap, and said so", f"! {MARKED}:5: try {{ parse() }}" in echolot.printed[-1],
          echolot.printed[-1])
    seen = panel(site)
    text = seen.text
    check("the page never says the code is clean while it is there", "No temporary markers are left" not in text, text)
    check("it says what is left and how it goes", "1 line tagged // echolot:mark is still in the code, with more "
          "on it than the marker, so echolot mark --remove leaves it." in text, text)
    check("at the place the press named", [li.text for li in seen.all("li")] == [f"{MARKED}:5"], text)
    check("the phone still has a build with markers in it", "build with markers in it" in text, text)
    check("and no press takes it out", [b.text for b in seen.all("button")] == ["Close the investigation"])


def test_stopped_with_no_markers_left(project):
    site, _, _ = serving(project, {"do": "hang", "rounds": 1}, on_wait=lambda p: dig.stop(project.root))
    press(site, "dig/start", ticked("main_thread_waits"))
    seen = panel(site)
    check("no markers, and no press to take them out", "No temporary markers are left in the code." in seen.text
          and [b.text for b in seen.all("button")] == ["Close the investigation"], seen.text)
    check("nor the warning about the phone", "build with markers" not in seen.text)


def test_failed_says_so_with_the_client_s_words_and_its_log(project):
    site, _, _ = serving(project, {"do": "fail"})
    press(site, "dig/start", ticked("main_thread_waits"))
    seen = panel(site)
    check("in the page's words", seen.attrs["data-state"] == "failed" and "Claude Code stopped with an error. It ended "
          "before it had an answer." in seen.text, seen.text)
    check("then its own", seen.one("pre", "dig-said").text
          == "Failed to authenticate: OAuth session expired and could not be refreshed")
    check("and where all it printed is", "Everything it printed is in .echolot/log/dig.agent.log." in seen.text)
    check("what it spent is said where it says it", "reports $0.00 of usage" in seen.text)


@pytest.mark.parametrize("code", [1, 0])
def test_a_run_that_reached_the_spending_cap_says_so(project, code):
    site, _, echolot = serving(project, {"do": "budget", "rounds": 2, "code": code})
    press(site, "dig/start", ticked("main_thread_waits"))
    seen = panel(site)
    check(f"exit {code}: the cap is the reason, said plainly", seen.text.startswith(
        "It reached the spending cap of $10. Claude Code stopped by itself when its own estimate of what it had spent "
        "reached the cap the page sets, before it had an answer."), seen.text)
    check("what it spent, which its estimate can put past the cap", "reports $10.42 of usage, by its own estimate"
          in seen.text)
    check("its own words, which an error lists in place of a last message",
          seen.one("pre", "dig-said").text == "Reached the maximum budget ($10.00)")
    check("the investigation can be closed", [b.text for b in seen.all("button")] == ["Close the investigation"])
    press(site, "dig/close")
    check("closed saying it was the cap", hunt_mod.find(project.root, "1")["conclusion"]
          == "Claude Code stopped at its spending cap of $10, after 2 rounds, with no answer. Closed from echolot ui.")


def test_cut_short_says_the_process_is_gone(project):
    a_dig(project, pid=2 ** 22 + 1)                  # a process that is gone
    site, _, _ = serving(project)
    seen = panel(site)
    check("cut short, and why it may be", seen.attrs["data-state"] == "interrupted" and "This run was cut short. The "
          "process that ran Claude Code is gone: echolot ui was stopped, the terminal was closed, or the computer "
          "went to sleep." in seen.text, seen.text)
    check("the investigation can be closed", [b.text for b in seen.all("button")] == ["Close the investigation"])
    check("and it is not said to have run until now: its end is not on record", "It ran for" not in seen.text)


def test_ended_without_a_verdict(project):
    site, _, _ = serving(project, {"do": "rounds", "rounds": 2})
    press(site, "dig/start", ticked("main_thread_waits"))
    seen = panel(site)
    check("it says so", "Claude Code finished, and wrote down no answer. Its last words are below." in seen.text,
          seen.text)
    check("with its last words", seen.one("pre", "dig-said").text
          == "I looked at the report and the code, and have nothing to add.")
    check("the rounds are the investigation's page", "Round 2" in get(site, "hunt/1/answer").body)


def test_a_question_nobody_answered_is_refused_and_said(project):
    site, _, _ = serving(project, {"do": "ask", "rounds": 1})
    press(site, "dig/start", ticked("main_thread_waits"))
    seen = panel(site)
    check("it went on and said what it would have asked", "I would have asked which build to measure"
          in seen.one("pre", "dig-said").text)
    fold = seen.one("details")
    check("and what it was refused is listed", fold.one("summary").text == "What it was refused (2)"
          and [li.text for li in fold.all("li")] == ["AskUserQuestion", "Bash: git stash"], fold.text)
    check("and that one of them may be why it has no answer (#821)",
          "A step it needed may be among them, and so be why it has no answer." in fold.text, fold.text)


def test_ended_with_a_verdict_lands_on_the_answer(project):
    site, _, _ = serving(project, {"do": "verdict"})
    reply = press(site, "dig/start", ticked("main_thread_waits"))
    answer = page(get(site, dict(reply.headers)["Location"][len(f"/{site.token}/"):]))
    check("the answer is the page", answer.one("h1").text == "The launch waits for the store to be read")
    seen = answer.one("section", id="dig")
    check("the agent's part is one quiet line", seen.attrs["data-state"] == "done" and seen.text.startswith(
        "Claude Code finished. Its answer is on this page.") and "reports $1.23 of usage" in seen.text, seen.text)
    check("nothing to close or clear", not seen.all("button"))
    check("and the start page has nothing to say of it", not page(get(site, "")).all("div", id="dig-on"))


def test_the_finished_agent_card_is_said_in_the_pages_language(project):
    """#1653: on a Russian answer page the card of the agent's run said
    "Claude Code finished. Its answer is on this page." in English, and its
    cost "$1.23" with a decimal point. Both are said from the catalogs, the
    cost in the page's number form."""
    site, _, _ = serving(project, {"do": "verdict"})
    reply = press(site, "dig/start", ticked("main_thread_waits"))
    where = dict(reply.headers)["Location"][len(f"/{site.token}/"):]
    said = {code: page(get(site, where, Cookie=f"echolot-lang={code}")).one("section", id="dig").text
            for code in ("en", "ru")}
    check("in English as it was", said["en"].startswith("Claude Code finished. Its answer is on this page.")
          and "reports $1.23 of usage" in said["en"], said["en"])
    check("in Russian, the sentence from the catalog", said["ru"].startswith(
        "Claude Code закончил работу. Его ответ — на этой странице."), said["ru"])
    check("and the cost in the Russian form", "1,23 $" in said["ru"] and "$1.23" not in said["ru"]
          and "finished" not in said["ru"], said["ru"])


# Each way an agent's run ends with no answer, the plan the fake client follows to it, and how the card starts in
# English and in Russian (#1657).
ENDS = {
    "failed": ({"do": "fail"}, "Claude Code stopped with an error. It ended before it had an answer.",
               "Claude Code остановился с ошибкой. Он завершился, не дойдя до ответа."),
    "capped": ({"do": "budget", "rounds": 2}, "It reached the spending cap of $10. Claude Code stopped by itself",
               "Достигнут предел расходов в 10 $. Claude Code остановился сам"),
    "no answer": ({"do": "rounds", "rounds": 2}, "Claude Code finished, and wrote down no answer. Its last words are "
                  "below.", "Claude Code закончил работу и не записал ответа. Его последние слова — ниже."),
    "a few words": ({"do": "text"}, "Claude Code finished. It closed the investigation with a few words",
                    "Claude Code закончил работу. Он закрыл расследование несколькими словами"),
    "stopped": ({"do": "hang", "rounds": 1}, "Stopped. Claude Code and everything it had started were ended.",
                "Остановлено. Claude Code и всё, что он запустил, остановлены."),
}


@pytest.mark.parametrize("end", list(ENDS))
def test_each_end_of_an_agents_run_is_said_in_the_pages_language(project, end):
    """#1657: the card of a run that failed, reached its cap, ended with no
    answer or a few words, or was stopped spoke English on a Russian page.
    Each end's sentence is the catalog's; the English page reads as it did."""
    plan, english, russian = ENDS[end]
    stop = (lambda p: dig.stop(project.root)) if end == "stopped" else None
    site, _, _ = serving(project, plan, **({"on_wait": stop} if stop else {}))
    press(site, "dig/start", ticked("main_thread_waits"))
    said = {code: " ".join(page(get(site, "hunt/1/answer", Cookie=f"echolot-lang={code}")).one("section", id="dig")
                           .all("p", "measure")[0].text.split()) for code in ("en", "ru")}
    check(f"in English as it was ({end})", said["en"].startswith(english), said["en"])
    check(f"in Russian, from the catalog ({end})", said["ru"].startswith(russian), said["ru"])


@pytest.mark.parametrize("end", ["capped", "no answer"])
def test_an_open_investigation_is_said_open_once_on_the_card(project, end):
    """#1660: the card of a run that reached its cap or ended with no answer
    said at its start that the investigation was still open, and its last
    paragraph says so again. Only the last paragraph says it, in English as
    in Russian."""
    plan = ENDS[end][0]
    site, _, _ = serving(project, plan)
    press(site, "dig/start", ticked("main_thread_waits"))
    for code, said in (("en", "stays open"), ("ru", "остаётся открытым")):
        card = page(get(site, "hunt/1/answer", Cookie=f"echolot-lang={code}")).one("section", id="dig")
        start = card.all("p", "measure")[0].text
        check(f"the start says nothing of it ({code})", "open" not in start and "открыт" not in start, start)
        check(f"the last paragraph says it once ({code})", " ".join(card.text.split()).count(said) == 1, card.text)

def test_a_run_cut_short_is_said_in_the_pages_language(project):
    """#1657: the card of a run whose process is gone, in Russian."""
    a_dig(project, pid=2 ** 22 + 1)
    site, _, _ = serving(project)
    said = " ".join(page(get(site, "hunt/1/answer", Cookie="echolot-lang=ru")).one("section", id="dig")
                    .all("p", "measure")[0].text.split())
    check("in Russian, from the catalog", said == "Этот запуск прервался. Процесса, в котором работал Claude Code, "
          "больше нет: echolot ui остановили, терминал закрыли или компьютер ушёл в сон.", said)

def test_a_run_stopped_for_standing_still_is_said_in_the_pages_language(project):
    """#1657: the card of a run the page ended because nothing had moved for
    as long as its client allows, in English and in Russian. Its files are
    written as long apart as it stood still and a minute more, as the job
    leaves them: it said it ran for a minute (#1662)."""
    a_dig(project, end="stopped", ago=dig.QUIET_S + 61)
    path = project.root / ".echolot" / "log" / "dig.json"
    path.write_text(json.dumps({**json.loads(path.read_text(encoding="utf-8")), "why": job.IDLE}), encoding="utf-8")
    site, _, _ = serving(project)
    said = {code: " ".join(page(get(site, "hunt/1/answer", Cookie=f"echolot-lang={code}")).one("section", id="dig")
                           .all("p", "measure")[0].text.split()) for code in ("en", "ru")}
    check("in English as it was", said["en"].startswith("Stopped: nothing had moved for 10 minutes. Claude Code had "
                                                         "run nothing"), said["en"])
    check("in Russian, the minutes too", said["ru"].startswith("Остановлен: ничего не менялось 10 минут. Claude Code "
                                                               "ничего не запускал"), said["ru"])
    ran = {code: page(get(site, "hunt/1/answer", Cookie=f"echolot-lang={code}")).one("section", id="dig").text
           for code in ("en", "ru")}
    check("and a run time no shorter than the time it stood still (#1662)", "It ran for 11 minutes" in ran["en"]
          and "Он работал 11 минут" in ran["ru"], ran)

def test_a_refused_heredoc_is_one_line_and_said_not_to_matter(project):
    """The fold held the whole verdict an agent tried to write with `cat`, a
    large refused block that did not matter (#821)."""
    heredoc = "cat > .echolot/verdict.json <<'EOF'\n" + json.dumps({"summary": "x" * 300}) + "\nEOF"
    site, _, _ = serving(project, {"do": "verdict", "denied": [
        {"tool_name": "Bash", "tool_use_id": "t1", "tool_input": {"command": heredoc}},
        {"tool_name": "Bash", "tool_use_id": "t2", "tool_input": {"command": "x" * 200}}]})
    press(site, "dig/start", ticked("main_thread_waits"))
    fold = panel(site).one("details")
    items = [li.text for li in fold.all("li")]
    check("each refused command is its first line, a long one cut", items == [
        "Bash: cat > .echolot/verdict.json <<'EOF' …", "Bash: " + "x" * 114 + " …"], items)
    check("and the page says it did not keep it from its answer",
          "None of it kept it from an answer: each refusal cost it a turn, and it went on." in fold.text, fold.text)


def test_an_answer_from_the_recordings_it_was_handed_is_no_round_of_its_own(project):
    """It filed the recordings behind the report as round 1, recorded
    nothing, and answered: the page said "1 round" (#823)."""
    site, _, _ = serving(project, {"do": "verdict", "rounds": 1, "handed": 1})
    reply = press(site, "dig/start", ticked("main_thread_waits"))
    answer = page(get(site, dict(reply.headers)["Location"][len(f"/{site.token}/"):]))
    beside = answer.one("p", "pg-sub").all("span")[1].text
    check("beside the state, no new recording, not a round", beside.startswith("no new recording")
          and "round" not in beside, beside)
    check("and its rounds say what they read", "Nothing was recorded in this investigation: its round read "
          "recordings made before it opened, or outside it." in answer.text)
    site, _, _ = serving(project, {"do": "verdict", "rounds": 2, "handed": 1})
    reply = press(site, "dig/start", ticked("main_thread_waits"))
    answer = page(get(site, dict(reply.headers)["Location"][len(f"/{site.token}/"):]))
    check("one that recorded a round of its own counts them as before",
          answer.one("p", "pg-sub").all("span")[1].text.startswith("2 rounds"))


def test_an_investigation_closed_with_words_and_no_verdict(project):
    site, _, _ = serving(project, {"do": "text", "rounds": 1})
    press(site, "dig/start", ticked("main_thread_waits"))
    seen = panel(site)
    check("finished, with a few words", "Claude Code finished. It closed the investigation with a few words and no "
          "table of causes" in seen.text and not seen.all("button"), seen.text)


def test_an_investigation_the_page_closed_is_not_said_to_be_the_agent_s(project):
    """The panel took every closed investigation for the agent's: under the
    headline "Closed from echolot ui." it said the agent had closed it, and
    of a run that failed first, that it failed after the close (#864)."""
    site, _, _ = serving(project, {"do": "rounds", "rounds": 1})
    press(site, "dig/start", ticked("main_thread_waits"))
    press(site, "dig/close")
    answer = page(get(site, "hunt/1/answer"))
    seen = answer.one("section", id="dig")
    check("the headline is the page's close", answer.one("h1").text.startswith("Claude Code finished and wrote down "
          "nothing") and "Closed from echolot ui." in answer.text, answer.one("h1").text)
    check("and the panel agrees: the agent wrote nothing down, the page closed it", "Claude Code finished, and wrote "
          "down no answer. It left the investigation open, and it was closed from this page after that. Its last words "
          "are below." in seen.text and "It closed the investigation" not in seen.text, seen.text)
    check("nothing is left to close", "Close the investigation" not in [b.text for b in seen.all("button")])

    site, _, _ = serving(project, {"do": "fail"})
    press(site, "dig/start", ticked("main_thread_waits"))
    press(site, "dig/close")
    seen = panel(site, 2)
    check("a run that failed, then was closed: in that order", "Claude Code stopped with an error. It ended before it "
          "had an answer, and the investigation was closed from this page after that." in seen.text
          and "after the investigation was closed" not in seen.text, seen.text)

    site, _, _ = serving(project, {"do": "budget", "rounds": 1})
    press(site, "dig/start", ticked("main_thread_waits"))
    press(site, "dig/close")
    seen = panel(site, 3)
    check("one stopped at the cap, then closed", "before it had an answer. The investigation was closed from this page "
          "after that." in seen.text and "It closed the investigation before that" not in seen.text, seen.text)


def test_an_investigation_closed_by_hand_after_the_agent_ended_is_not_said_to_be_its(project):
    a_dig(project, end="done")
    hunt_mod.conclude(project.root, "Store.fill is slow; closed by hand.")
    site, _, _ = serving(project)
    seen = panel(site)
    check("closed after it ended, by whoever, and not by the agent", "It left the investigation open, and it was "
          "closed after that." in seen.text
          and "from this page" not in seen.text and "It closed the investigation" not in seen.text, seen.text)


# --- one thing at a time -------------------------------------------------------------------------

def test_a_check_running_keeps_the_agent_from_starting(project):
    a_run(project)                                  # a check, recording its first launch
    site, _, echolot = serving(project)
    report = page(get(site, "report"))
    check("the dialog says which one runs", "a check is running on the phone" in report.one("dialog", "ask").text
          and not report.all("button", id="ask-start"))
    consent = page(press(site, "dig/ask", ticked("main_thread_waits")))
    check("so does the screen before it, with no Start", "a check is running" in consent.one("div", id="dig-why").text
          and not consent.all("button", id="dig-start"))
    reply = press(site, "dig/start", ticked("main_thread_waits"))
    check("a press is refused, and nothing is opened", reply.status == 409 and "a check is running" in reply.body
          and not echolot.ran and hunt_mod.load(project.root) is None)


def test_an_agent_running_keeps_a_check_from_starting_and_the_start_page_says_which(project):
    a_dig(project)
    site, _, _ = serving(project, table=under("./gradlew assembleDebug"))
    start = page(get(site, ""))
    # The Investigation card says it (#1462): that it runs, the round it is on, the way to its page.
    card = start.one("section", id="investigation")
    now = card.one("li", "now")
    check("the round it is in is one step, with what it does now and no tick", now.one("a").text == "Round 1"
          and not now.all("svg") and len(card.all("li")) == 1, card.text)
    check("the start page says an agent is at work, and what it does", card.one("span", id="inv-going").text == "agent at work"
          and "Building the app" in now.text and card.one("a", "bd-go").attrs["href"] == f"/{site.token}/hunt/1/answer"
          and not start.all("div", id="dig-on"), card.text)
    check("there is no check to press: the page is the agent's, and its button is Stop (#1504)",
          not start.all("section", id="check") and start.one("div", "dash-head").one("button").text == "Stop")
    reply = press(site, "check", {"what": "record:coldStart"})
    check("and a press of it is refused", reply.status == 409 and "an agent is digging" in reply.body)



# --- the Investigation card (#1462) -------------------------------------------------------------

def test_the_investigation_card_says_the_question_three_figures_and_the_last_rounds(project):
    """An investigation left open: its question, the rounds it filed, the
    launches they recorded and no causes yet, then its last rounds as steps,
    each opening its report, and the earlier ones counted."""
    project.ready().traces().report().hunt(1, "why is the launch <slow>", "open", reports=6, current=True)
    for k, ms in enumerate((2100.0, 2000.0, 1900.0, 1800.0, 1800.0, 2000.0), start=1):
        path = project.root / f".echolot/hunts/1/reports/{k:03d}.json"
        report = json.loads(path.read_text(encoding="utf-8"))
        report.setdefault("window", {})["duration_ms"] = ms
        path.write_text(json.dumps(report), encoding="utf-8")
    site, _, _ = serving(project)
    start = page(get(site, ""))
    card = start.one("section", id="investigation")
    check("its head says how long it is open, and no agent runs", card.one("p", "sc-sub").text.startswith("Open for ")
          and not card.all("span", id="inv-going"), card.one("p", "sc-sub").text)
    check("the question, as text", card.one("p", "inv-q").text == "“why is the launch <slow>”" and not start.all("slow"))
    figures = [(f.one("b").text, f.one("span").text) for f in card.all("div", "inv-f")]
    check("three figures: rounds, recordings, and a dash for the causes it has not found",
          figures == [("6", "rounds"), ("18", "recordings"), ("—", "causes")], figures)
    steps = card.one("ol", "inv-steps")
    rounds = [li.one("a") for li in steps.all("li")]
    check("the last four rounds, one Tab stop", [a.text for a in rounds] == ["Round 3", "Round 4", "Round 5", "Round 6"]
          and steps.attrs["data-rove"] == "in", [a.text for a in rounds])
    check("each opens its report, and says which",
          [a.attrs["href"] for a in rounds] == [f"/{site.token}/hunt/1/report/{k}" for k in range(3, 7)]
          and rounds[0].attrs["aria-label"] == "Investigation 1, report 3", rounds[0].attrs)
    moved = [li.one("span", "inv-x").all("span")[0].text.split(" · ")[0] for li in steps.all("li")]
    check("each says what it changed against the round before, so the steps read as progress", moved == [
        "1.9 s, −0.1 s since round 2", "1.8 s, −0.1 s since round 3", "1.8 s, as in round 4",
        "2.0 s, +0.2 s since round 5"], moved)
    check("and how much it recorded", all("recorded" in li.text for li in steps.all("li")), steps.text)
    check("each round's number once, in its name", steps.all("li")[0].text.startswith("Round 3")
          and not steps.all("span", "inv-k"), steps.text)
    # Opened from a terminal, the head's press is its page (#1698).
    go = start.one("a", id="dash-go")
    check("and its page, with the earlier rounds, is the head's press", not card.all("a", "bd-go")
          and go.text.strip() == "Open the investigation" and go.attrs["href"] == f"/{site.token}/hunt/1/answer")
    check("the list of investigations does not say it again", not start.all("ul", "invs"))


def test_the_investigation_card_beside_the_answer_counts_its_causes(project):
    site, _, _ = serving(project, {"do": "verdict"})
    press(site, "dig/start", ticked("main_thread_waits"))
    card = page(get(site, "")).one("section", id="investigation")
    causes = len(hunt_mod.load(project.root)["verdict"]["causes"])
    figures = [(f.one("b").text, f.one("span").text) for f in card.all("div", "inv-f")]
    check("closed, with the causes of its answer", card.one("p", "sc-sub").text.startswith("Closed")
          and figures[2] == (str(causes), "cause" if causes == 1 else "causes"), (card.one("p", "sc-sub").text, figures))
    check("and its page is at the foot", card.one("a", "bd-go").attrs["href"] == f"/{site.token}/hunt/1/answer")

def test_a_closed_investigation_says_how_long_it_ran(project):
    """Closed, the card says how long the investigation ran, as the list of
    investigations does and as an open one says how long it has gone on
    (#1620)."""
    site, _, _ = serving(project, {"do": "verdict"})
    press(site, "dig/start", ticked("main_thread_waits"))
    path = project.root / ".echolot" / "hunt.json"
    record = json.loads(path.read_text(encoding="utf-8"))
    record.update(opened_at="2026-11-11T09:00:00+00:00", closed_at="2026-11-11T11:00:00+00:00")
    path.write_text(json.dumps(record), encoding="utf-8")
    said = {code: page(get(site, "", Cookie=f"echolot-lang={code}")).one("section", id="investigation")
            .one("p", "sc-sub").text for code in ("en", "ru")}
    check("in every language", said == {"en": "Closed after 2 hours", "ru": "Закрыто, шло 2 часа"}, said)

# --- the Causes card (#1462) -----------------------------------------------------------------

def test_the_causes_card_lists_each_cause_with_its_figures_and_places(project):
    """Beside the agent's answer, a row for each cause, in its order: the
    title, which opens the cause on the answer's page, what it costs as
    measured and what its fix should win back on the first line, as exact as
    the answer gives them and in one unit, and where it is in mono under it."""
    from tests import answer_fixture as fx
    site, _, _ = serving(project, {"do": "verdict"})
    press(site, "dig/start", ticked("main_thread_waits"))
    path = project.root / ".echolot" / "hunt.json"
    path.write_text(json.dumps({**json.loads(path.read_text(encoding="utf-8")), "verdict": fx.VERDICT}), encoding="utf-8")
    start = page(get(site, ""))
    card = start.one("section", id="causes-card")
    check("its title, beside the investigation", card.one("h2").text == "Causes" and start.all("section", id="investigation"))
    rows = card.one("ol", "cz-list").all("li")
    links = [r.one("a") for r in rows]
    check("a row for each cause, in its order, one Tab stop", [a.text for a in links] == [
        c["title"] for c in fx.VERDICT["causes"]] and card.one("ol", "cz-list").attrs["data-rove"] == "in",
        [a.text for a in links])
    check("each opens its cause on the answer's page", [a.attrs["href"] for a in links]
          == [f"/{site.token}/hunt/1/answer#cause-{k}" for k in (1, 2, 3)], [a.attrs["href"] for a in links])
    answer = page(get(site, "hunt/1/answer"))
    check("where the answer's page has it", all(answer.all("article", id=f"cause-{k}") for k in (1, 2, 3)))
    figures = [[x.text for x in r.one("span", "cz-fig").all("b") + r.one("span", "cz-fig").all("span")] for r in rows]
    check("the figures on the first line: measured, then the estimate", figures == [
        ["223 ms", "est. 120–160 ms back"], ["62–66 ms", "est. 60 ms back"], []], figures)
    places = [[c.text for c in r.all("code", "cz-at")] for r in rows]
    check("and where, in mono", places == [["CollectionAdapter.kt:41-58"], ["StoreRepository.kt:30", "StoreRepository.kt:61"],
                                         ["ItemCard.kt:22"]], places)
    said = [[[x.text for x in r.all("span", "cz-fix")], [x.text for x in r.all("span", "cz-sure")]] for r in rows]
    check("under the title, the fix on one line and how sure the agent is; a cause with neither, its places alone", said == [
        [[fx.VERDICT["causes"][0]["fix"]], ["confident"]], [["Read the items from a snapshot, so that find takes no lock."],
                                                             ["likely"]], [[], []]] and not rows[2].all("div", "cz-do"), said)
    russian = page(get(site, "", Cookie="echolot-lang=ru")).one("section", id="causes-card")
    check("in Russian, how sure in its words", [x.text for x in russian.all("span", "cz-sure")] == ["уверенно", "вероятно"],
          [x.text for x in russian.all("span", "cz-sure")])
    first = russian.all("li")[0].one("span", "cz-fig")
    said = [x.text for x in first.all("b") + first.all("span")]
    check("in Russian, with its decimal comma and units", russian.one("h2").text == "Причины"
          and said == ["223 мс", "вернёт ≈ 120–160 мс"], said)

def an_answer(project: Project) -> ui.Site:
    """The site of a project whose investigation has the fixture's answer."""
    from tests import answer_fixture as fx
    site, _, _ = serving(project, {"do": "verdict"})
    press(site, "dig/start", ticked("main_thread_waits"))
    path = project.root / ".echolot" / "hunt.json"
    path.write_text(json.dumps({**json.loads(path.read_text(encoding="utf-8")), "verdict": fx.VERDICT}), encoding="utf-8")
    return site


class Arrows(HTMLParser):
    """The text of each Causes row's link up to its arrow."""

    def __init__(self) -> None:
        super().__init__()
        self.said: list[str] | None = None
        self.before: list[str] = []

    def handle_starttag(self, tag, attrs):
        if tag == "a" and "#cause-" in (dict(attrs).get("href") or ""):
            self.said = []
        elif tag == "svg" and self.said is not None:
            self.before.append("".join(self.said))
            self.said = None

    def handle_data(self, data):
        if self.said is not None:
            self.said.append(data)


def test_a_causes_arrow_keeps_to_its_titles_last_word(project):
    """#1625: at 390 px the "›" after "The main thread waits for a lock the
    store holds" stood on a line of its own. A no-break space joins it to
    the title's last word, so it ends the title's last line."""
    from tests import answer_fixture as fx
    site = an_answer(project)
    for code in ("en", "ru"):
        arrows = Arrows()
        arrows.feed(get(site, "", Cookie=f"echolot-lang={code}").body)
        check(f"each title's last word, a no-break space, then the arrow ({code})",
              arrows.before == [c["title"] + "\u00a0" for c in fx.VERDICT["causes"]], arrows.before)


def test_a_causes_confidence_is_one_word_on_the_card_and_the_answer_page(project):
    """#1632: the Causes card and the answer's page say how sure the agent
    is of a cause in the same word, at each level, in English and Russian;
    the page starts its sentence with it."""
    from tests import answer_fixture as fx
    site, _, _ = serving(project, {"do": "verdict"})
    press(site, "dig/start", ticked("main_thread_waits"))
    verdict = {**fx.VERDICT, "causes": [{**fx.VERDICT["causes"][0], "title": f"A cause sure as {level}",
                                         "confidence": level} for level in ("high", "medium", "low")]}
    path = project.root / ".echolot" / "hunt.json"
    path.write_text(json.dumps({**json.loads(path.read_text(encoding="utf-8")), "verdict": verdict}), encoding="utf-8")
    for code, words in (("en", ["confident", "likely", "a guess"]), ("ru", ["уверенно", "вероятно", "предположительно"])):
        cookie = f"echolot-lang={code}"
        card = [x.text for x in page(get(site, "", Cookie=cookie)).one("section", id="causes-card").all("span", "cz-sure")]
        answer = page(get(site, "hunt/1/answer", Cookie=cookie))
        said = [answer.one("article", id=f"cause-{k}").one("details").all("b")[0].text for k in (1, 2, 3)]
        check(f"the card's words ({code})", card == words, card)
        check(f"the same words on the answer's page, each a sentence's start ({code})",
              said == [w[:1].upper() + w[1:] + "." for w in words], said)
        why = answer.one("article", id="cause-1").one("details").all("b")[0].parent.text
        check(f"and the reason after it a sentence of its own, from a capital to a full stop ({code})",
              why == f"{said[0]} Five launches in each of two rounds, within 10% of each other.", why)
        details = answer.one("article", id="cause-1").one("details").text
        check(f"an estimate is said once, in its row, not again under Details ({code})",
              "Expected back" not in details and "Выигрыш" not in details, details)


def test_the_answer_page_says_its_times_in_the_pages_units(project):
    """#1638: the Russian answer page wrote «от 62 до 66 ms» and «2 h». Its
    times take their unit and decimal sign from the catalogs: «от 62 до 66
    мс» in Russian, "62 to 66 ms" in English, and no English unit is left on
    the Russian page but in the agent's own words."""
    from tests import answer_fixture as fx
    site = an_answer(project)
    path = project.root / ".echolot" / "hunt.json"
    path.write_text(json.dumps({**json.loads(path.read_text(encoding="utf-8")), "opened_at": "2026-11-11T09:00:00+00:00",
                                "closed_at": "2026-11-11T11:05:00+00:00"}), encoding="utf-8")
    pages = {code: html.unescape(re.sub(r"<[^>]+>", " ", re.sub(r"<(script|style).*?</\1>", "", get(
        site, "hunt/1/answer", Cookie=f"echolot-lang={code}").body, flags=re.S))).replace("\u00a0", " ")
             for code in ("en", "ru")}
    check("in English, as the agent gave them", all(f in pages["en"] for f in (
        "62 to 66 ms", "223 ms", "120 to 160 ms", "about 60 ms")), pages["en"][:400])
    check("in Russian, in its units", all(f in pages["ru"] for f in (
        "от 62 до 66 мс", "223 мс", "от 120 до 160 мс", "около 60 мс")), pages["ru"][:400])
    check("and how long the investigation ran, in each language", "· 2 h 5 min" in pages["en"]
          and "· 2 ч 5 мин" in pages["ru"], re.findall(r"· \d[^·]{0,12}", pages["ru"]))
    theirs = json.dumps(fx.VERDICT, ensure_ascii=False)
    left = [m for m in re.findall(r"[^\s]*\s?\d\s(?:ms|s|min|h|days?)\b", pages["ru"]) if m not in theirs]
    check("no English unit on the Russian page but the agent's own", not left, left)

def test_a_second_press_starts_nothing(project):
    a_dig(project)
    site, claude, echolot = serving(project)
    reply = press(site, "dig/start", ticked("main_thread_waits"))
    check("refused while one runs", reply.status == 409 and "an agent is already digging" in reply.body)
    check("nothing opened, nothing started", not echolot.ran and claude.argv is None)


def test_an_investigation_open_elsewhere_is_not_taken_over(project):
    project.hunt(1, "the list stutters", "open", current=True)
    site, _, echolot = serving(project)
    reply = press(site, "dig/start", ticked("main_thread_waits"))
    check("refused, naming it", reply.status == 409 and "an investigation is open" in reply.body
          and "the list stutters" in reply.body and not echolot.ran)


def test_the_markers_are_not_taken_out_while_it_works(project):
    a_dig(project)
    site, _, echolot = serving(project)
    reply = press(site, "dig/unmark")
    check("refused", reply.status == 409 and not echolot.ran)
    check("nor is its investigation closed", press(site, "dig/close").status == 409 and not echolot.ran)


def test_a_press_against_a_report_that_changed(project):
    site, _, echolot = serving(project)
    reply = press(site, "dig/start", ticked("gc_pressure"))
    check("a check that finds nothing in the report now is refused", reply.status == 409
          and "The report changed" in reply.body and not echolot.ran)


# --- what the server refuses --------------------------------------------------------------------------

def test_a_reload_of_the_screen_before_it_starts_goes_back_to_the_report(project):
    """The screen before an agent starts is drawn from a press: the checks
    ticked on the report. Its address read again, by a reload or from the
    history, carries none of them, and answered with a bare 405 it left the
    person nowhere (#811). It sends the browser to the report instead, where
    Dig deeper is pressed again, and starts nothing."""
    site, _, echolot = serving(project)
    consent = page(press(site, "dig/ask", ticked("main_thread_waits")))
    check("the screen, drawn from the press", consent.all("button", id="dig-start"))
    for path, home in (("dig/ask", "report"), ("dig/with/codex/ask", "report"), ("dig/ask/coldStart", "report/coldStart"),
                       ("dig/with/codex/ask/coldStart", "report/coldStart"), ("dig/start", "report"),
                       ("dig/start/coldStart", "report/coldStart"), ("dig/with/codex/start", "report")):
        for method in ("GET", "HEAD"):
            reply = get(site, path, method=method)
            check(f"{method} {path}: sent to the report it came from", reply.status == 303
                  and dict(reply.headers)["Location"] == f"/{site.token}/{home}", (reply.status, reply.headers))
    report = page(get(site, "report"))
    check("where Dig deeper is pressed again", report.all("form", id="ask-start-form"))
    check("nothing ran, and no agent was started", not echolot.ran and job.read(project.root, dig.JOB) is None)


def test_with_no_phone_the_screen_before_it_starts_says_what_to_do(project, adb):
    """The phone's sentence on a page that does not draw the start page's
    ready lines: what is wrong and what to do, and no word of a red line
    that is not there (#867)."""
    adb.listing = ""
    site, _, echolot = serving(project)
    consent = page(press(site, "dig/ask", ticked("main_thread_waits")))
    why = consent.one("div", id="dig-why").text
    check("what is wrong and what to do, on this page", "The phone is not ready: adb sees no devices at all. Plug in "
          "a phone or start an emulator." in why, why)
    check("no word of a line marked red", "marked red" not in consent.text, why)
    check("no Start", not consent.all("button", id="dig-start"))
    reply = press(site, "dig/start", ticked("main_thread_waits"))
    check("a press all the same is refused in the same words", reply.status == 409 and "Plug in a phone or start an "
          "emulator." in read(reply.body).text and "marked red" not in reply.body, reply.body[:400])
    check("nothing ran", not echolot.ran)


@pytest.mark.parametrize("path", ["dig/ask", "dig/start", "dig/stop", "dig/unmark", "dig/close"])
def test_the_new_requests_pass_the_checks_that_are_there(project, path):
    a_dig(project, end="stopped")
    site, _, echolot = serving(project)
    fields = ticked("main_thread_waits")
    for name, headers in (("another origin", {"Origin": "http://evil.example"}),
                          ("cross-site", {"Sec-Fetch-Site": "cross-site"}),
                          ("a null origin", {"Origin": "null"})):
        reply = press(site, path, fields, **headers)
        check(f"{path}, {name}: refused", reply.status == 403, (reply.status, reply.body))
    reply = ui.answer(site, "POST", f"/{site.token}/{path}", {"Host": "evil.example:4321", "Origin": site.origin,
                                                                "Content-Type": ui.FORM}, b"")
    check(f"{path}: another Host is refused", reply.status == 403)
    reply = ui.answer(site, "POST", f"/not-the-token/{path}", {"Host": site.host, "Origin": site.origin}, b"")
    check(f"{path}: no token, no answer", reply.status == 403)
    reply = ui.answer(site, "POST", f"/{site.token}/{path}", {"Host": site.host, "Origin": site.origin,
                                                                "Content-Type": ui.FORM}, None)
    check(f"{path}: a body over the cap is not read", reply.status == 413)
    reply = get(site, path)
    # A reload of what a press drew sends the browser where that press is
    # made, and starts nothing (#811).
    home = f"/{site.token}/report" if path in ("dig/ask", "dig/start") else f"/{site.token}/hunt/1/answer"
    check(f"{path}: a read of it is no request for it, and sends the browser where the press is made",
          reply.status == 303 and dict(reply.headers)["Location"] == home, (reply.status, reply.headers))
    check(f"{path}: nothing ran", not echolot.ran, echolot.ran)


@pytest.mark.parametrize("fields, status", [({}, 400), ({"pick.a/b": "1"}, 400), ({"pick.main_thread_waits": "x"}, 400),
                                            ({"pick.nowhere": "1"}, 409)])
def test_nothing_from_a_form_is_a_path_or_a_command(project, fields, status):
    site, _, echolot = serving(project)
    for path in ("dig/ask", "dig/start"):
        reply = press(site, path, fields)
        check(f"{path} {fields}: refused with a sentence", reply.status == status and "<h1" in reply.body,
              (reply.status, reply.body[:200]))
    check("and nothing ran", not echolot.ran)


def test_the_page_of_a_running_agent_reaches_this_server_and_nothing_else(project):
    from tests.test_report_page import outside
    a_dig(project)
    site, _, _ = serving(project, table=under())
    own = f"/{site.token}/"
    for path in ("hunt/1/answer", "report"):
        body = get(site, path).body
        strangers = [f for f in outside(body) if not re.fullmatch(rf"<(a href|form action)='{re.escape(own)}[^']*'>", f)
                     and f not in ("<form>", "<meta http-equiv=refresh>")]
        reaching = {"script: fetch(", "script: location.replace"} if path.startswith("hunt") else set()
        check(f"{path}: nothing loads, and only this server is asked", set(strangers) <= reaching, strangers)


def test_the_server_writes_nothing_while_it_shows_an_agent(project, monkeypatch):
    from tests.test_ui import snapshot
    a_dig(project, end="stopped")
    monkeypatch.setattr(dig, "changed_files", lambda root: None)
    site, _, _ = serving(project)
    before = snapshot(project.root)
    for path in ("", "report", "hunt/1/answer", "dig/state"):
        get(site, path)
    page(press(site, "dig/ask", ticked("main_thread_waits")))
    check("every file is as it was", snapshot(project.root) == before)


def test_a_client_that_did_not_start_leaves_no_investigation_open(project):
    site, _, echolot = serving(project)

    def cannot(root, name, plan):
        raise job.Refused("the process that runs it could not be started: no such file")
    site.spawn = cannot
    reply = press(site, "dig/start", ticked("main_thread_waits"))
    check("the press says so, in a sentence", reply.status == 500 and "echolot could not start it" in reply.body
          and "closed again" in reply.body, reply.body[:400])
    record = hunt_mod.find(project.root, "1")
    check("the investigation it was to work in was closed, saying why", record["status"] == "concluded"
          and record["conclusion"].startswith("Not started: echolot ui could not start Claude Code"), record)
    check("so the start page is not held back by it: it is the report's again", page(get(site, "")).one(
        "div", "dash").attrs["data-state"] == "regress")


@pytest.mark.skipif(shutil.which("node") is None, reason="node is not here to parse the scripts")
@pytest.mark.parametrize("name", dig_page.JS)
def test_the_scripts_parse(name):
    done = subprocess.run(["node", "--check", str(Path(dig_page.__file__).parent / name)], capture_output=True, text=True)
    check(f"{name} is JavaScript", done.returncode == 0, done.stderr)


def test_the_styles_and_scripts_ship_with_the_package():
    folder = Path(dig_page.__file__).parent
    check("each is inside the package", all((folder / n).is_file() for n in dig_page.CSS + dig_page.JS))
    check("the form's script reaches out to nothing; the one that asks how far is the answer page's alone",
          "fetch(" not in (folder / "dig.js").read_text() and "fetch(" in (folder / "dig_poll.js").read_text()
          and dig_page.FORM_JS == ("dig.js",) and dig_page.POLL_JS == ("dig_poll.js",))


def test_the_served_report_has_the_time_limit_and_dig_deeper(tmp_path, monkeypatch, adb):
    """#485 puts the time limit beside the verdict of the same page: both are
    there, the limit where #485 put it and Dig deeper where this puts it."""
    from echolot.pages import limit_page
    from tests.test_ui_limit import written
    monkeypatch.chdir(tmp_path)
    made = Project(tmp_path)
    # The app's own code, which `scan` names in `instrumentation.allowed` of
    # the file the page writes: with no folder there, no agent starts (#813).
    (tmp_path / MARKED).parent.mkdir(parents=True)
    (tmp_path / MARKED).write_text("package com.example.app\n\nclass Store\n", encoding="utf-8")
    written(made)
    check("the page's own file names the folder", Config.load(tmp_path / "echolot.yml").allowed == ["app/src/main"])
    made.traces().report()
    for rel in dig.LAYER:
        (tmp_path / rel).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / rel).write_text("the layer echolot init installs\n", encoding="utf-8")
    site, _, _ = serving(made)
    body = get(site, "report").body
    shown = page(get(site, "report"))
    check("the time limit beside the verdict", shown.all("section", id=limit_page.ID)
          and body.index(f'id="{limit_page.ID}"') < body.index('class="checks"'))
    check("the way to the agent in the request dialog", shown.one("form", id="ask-start-form").attrs["action"]
          == f"/{site.token}/dig/ask")
    check("and the same as boxes where script is off", 'class="stack gap-3 dig-no-js"' in body)
    check("each brings its own styles", "/* Dig deeper from the page" in body and "lim" in body)


def test_the_agent_installs_on_the_device_named_and_the_screen_before_it_says_so(project, monkeypatch):
    """#1442: Gradle's install task installs on every connected device unless
    ANDROID_SERIAL names one. With `runner.device` set, the agent's run has it
    in its environment, its request says so, and the screen before Start too.
    A command with it in front would match no rule of the grant, so the
    request tells the agent to run the commands as they are."""
    monkeypatch.delenv("ANDROID_SERIAL", raising=False)
    (project.root / "local.yml").write_text("runner:\n  device: EXAMPLE0001\n", encoding="utf-8")
    site, claude, _ = serving(project, {"do": "verdict"})
    consent = page(press(site, "dig/ask", ticked("main_thread_waits"))).text
    check("the screen before Start names the device", "It runs with ANDROID_SERIAL=EXAMPLE0001, so the build goes "
          "on that device alone" in consent, consent)
    press(site, "dig/start", ticked("main_thread_waits"))
    check("the agent's run has it", claude.env.get("ANDROID_SERIAL") == "EXAMPLE0001", claude.env)
    check("and its request says so", "This run has `ANDROID_SERIAL=EXAMPLE0001` in its environment, so `./gradlew` "
          "installs on that device alone" in claude.argv[2], claude.argv[2])
    check("the job keeps it on its step", job.read(project.root, dig.JOB)["steps"][0]["env"]
          == {"ANDROID_SERIAL": "EXAMPLE0001"})


def test_with_no_device_named_the_agent_s_run_sets_none(project, monkeypatch):
    monkeypatch.delenv("ANDROID_SERIAL", raising=False)
    site, claude, _ = serving(project, {"do": "verdict"})
    consent = page(press(site, "dig/ask", ticked("main_thread_waits"))).text
    check("the screen says nothing of it", "ANDROID_SERIAL" not in consent, consent)
    press(site, "dig/start", ticked("main_thread_waits"))
    check("nor the run or the request", "ANDROID_SERIAL" not in claude.env and "ANDROID_SERIAL" not in claude.argv[2])
    check("nor the job", "env" not in job.read(project.root, dig.JOB)["steps"][0])


# --- the Checks board on the start page, and what is flagged for the agent (#1461) --------------------

# The checks of the synthetic trace (`echolot/fixture.py`), held to a limit it is far over: three need
# attention, ten are worth a look, one is fine, one could not look, and one found only a marker to move.
RED = ["frame_jank", "main_thread_block", "anr"]


@pytest.fixture
def boarded(project, marker_report) -> Project:
    report = copy.deepcopy(marker_report)
    report["budget_ms"] = 300
    for det in report["detectors"]:
        if det["id"] == "io_wait":
            det.update(rows=[], checked=False, reason="These recordings do not carry the phone's state.")
        if det["id"] == "repeated_work":     # its near miss alone: a marker to move, no finding
            det["rows"] = [row for row in det["rows"] if str(row.get("detail", "")).startswith("near miss")]
    summary = report["summary"]
    summary["fired_ids"] = [d for d in summary["fired_ids"] if d != "io_wait"]
    summary["detectors_fired"] = len(summary["fired_ids"])
    return project.report(data=plain.annotate(report))


def board_of(site: ui.Site):
    home = page(get(site))
    check("the start page is the report's over its limit", home.one("div", "dash").attrs["data-state"] == "regress")
    return home, home.one("section", id="board")


def lane(board, kind: str):
    return next(n for n in board.walk() if n.attrs.get("data-lane") == kind)


def test_the_board_has_a_lane_for_each_level_with_the_ones_that_need_you_first(boarded):
    _, board = board_of(site_of(boarded))
    check("its title, and how many checks", board.one("h2").text == "Checks"
          and board.one("p", "sc-sub").text == "16 checks · what needs attention first", board.one("p", "sc-sub").text)
    lanes = [n.attrs["data-lane"] for n in board.walk() if "data-lane" in n.attrs]
    check("a lane for each level, red first", lanes == ["red", "yellow", "green", "grey"], lanes)
    heads = [(lane(board, k).one(None, "lh-w").text, lane(board, k).one(None, "lh-c").text) for k in lanes]
    check("each lane's head is its level and how many", heads == [
        ("Needs attention", "3"), ("Worth a look", "10"), ("Fine", "1"), ("Not checked, or a marker to move", "2")],
          heads)
    check("needs attention and worth a look are open, side by side",
          [lane(board, k).tag for k in ("red", "yellow")] == ["div", "div"]
          and board.one("div", "bd").attrs["style"] == "--n:2")
    red = lane(board, "red")
    check("three that need attention, every one of them, and nothing more",
          [li.attrs["id"] for li in red.all("li", "tk")] == [f"tk-{k}" for k in RED] and not red.all("details"))
    how = board.one("a", id="more-colours-at")
    check("how the colours are chosen is in the drawer of the card's head, a link named by its words",
          how.text == "What the colours mean" and how.attrs["aria-haspopup"] == "dialog" and "aria-label" not in how.attrs)


def test_the_board_s_lanes_add_up_to_what_the_report_s_card_says_was_found(boarded):
    """One check found only a marker to move: it fired, as the report's
    summary says, and is no finding, as the rule of the colours says. What
    the page says of the report counts what the board's open lanes hold, and
    the marker is in the grey lane, not among what found something. The
    board's foot, which says the report's lines, does not say it again
    (#1516)."""
    home, board = board_of(site_of(boarded))
    check("the report's summary has the marker's check among the ones that fired",
          "repeated_work" in read_report(boarded)["summary"]["fired_ids"])
    counts = {k: int(lane(board, k).one(None, "lh-c").text) for k in ("red", "yellow", "green", "grey")}
    card = board.one("div", "bd-foot").text
    check("the board's foot leaves the count to its lanes and how it was made to the head", "checks found" not in card
          and "Made " not in card and "See the report" in card and not home.all("ul", "reps"), card)
    st = state.project_state(boarded.root, str(boarded.root / "echolot.yml"))
    said = ready.latest(st)[0]["plain"]
    found = re.search(r"(\d+) of the (\d+) checks found something", said)
    check("what the page says of the report has how many of how many found something", found, said)
    check("as many as the board's open lanes hold, of as many as its lanes hold together",
          (int(found[1]), int(found[2])) == (counts["red"] + counts["yellow"], sum(counts.values()))
          and board.one("p", "sc-sub").text.startswith(f"{found[2]} checks"), (found.groups(), counts))


def test_a_lane_with_more_shows_three_and_the_rest_behind_n_more(boarded):
    _, board = board_of(site_of(boarded))
    yellow = lane(board, "yellow")
    shown = [n for n in yellow.kids if getattr(n, "tag", None) == "ul"][0].all("li", "tk")
    more = yellow.one("details", "tk-more")
    check("three tickets, then how many more", len(shown) == 3 and more.one("summary").text == "7 more",
          (len(shown), more.one("summary").text))
    check("which open in place, the rest of the lane", len(more.all("li", "tk")) == 7 and "open" not in more.attrs)
    check("the lane's titles are one Tab stop", all(ul.attrs["data-rove"] == "in" for ul in board.all("ul", "tks")))
    ticket = shown[0]
    title = ticket.one("div", "tk-t")
    link = title.one("a")
    check("a ticket's title is the button that opens it in the drawer", link.attrs["aria-haspopup"] == "dialog"
          and link.attrs["href"] == "#more-check-uninstrumented_cpu" and "aria-label" not in link.attrs)
    flag = title.one("label", "fl")
    check("the flag sits beside the title, not inside it", flag.parent is title and not link.all("label"))
    check("where it was found, then how much, in the head's units",
          ticket.one("p", "tk-d").text == "DefaultDispatcher-worker-#" and ticket.one("p", "tk-f").one("b").text == "400 ms",
          ticket.text)


def test_fine_and_not_checked_are_a_folded_row_each_that_opens_in_place(boarded):
    _, board = board_of(site_of(boarded))
    for kind, word, n in (("green", "Fine", 1), ("grey", "Not checked, or a marker to move", 2)):
        row = lane(board, kind)
        check(f"{word}: a row, folded", row.tag == "details" and "row" in row.attrs["class"] and "open" not in row.attrs)
        check(f"{word}: its head names its checks", row.one("summary").one(None, "lh-w").text == word
              and row.one("span", "lh-s").text, row.one("summary").text)
        check(f"{word}: and holds their tickets, with no flag: nothing found to hand over",
              len(row.all("li", "tk")) == n and not row.all("label", "fl"))
    said = [p.text for p in lane(board, "grey").all("p", "tk-d")]
    check("one that could not look says why, and one with a marker to move where it is",
          any("phone's state" in s for s in said) and "AGENTTMP_insert_preset" in said, said)


def test_flagging_a_ticket_adds_it_to_the_list_for_the_agent(boarded):
    site, _, _ = serving(boarded)
    home, board = board_of(site)
    flagged = [i.attrs["data-key"] for i in board.all("input", "fl-i") if "checked" in i.attrs]
    check("the ones that need attention are flagged from the start", flagged == RED, flagged)
    agent = home.one("section", id="for-agent")
    rows = agent.all("li", "fa-r")
    check("the card for the agent has a row for every check that found something",
          len(rows) == len(board.all("input", "fl-i")) == 13, len(rows))
    check("and shows the flagged ones", [r.attrs["data-key"] for r in rows if "hidden" not in r.attrs] == RED)
    check("with nothing to say while some are", "hidden" in agent.one("p", id="fa-hint").attrs)
    go = home.one("button", id="board-go")
    check("the head's Dig deeper sends the board", go.text == "Dig deeper" and go.attrs["form"] == "board-form"
          and go.attrs["aria-describedby"] == "fa-hint")
    form = agent.one("form", id="board-form")
    fields = {i.attrs["name"]: i.attrs["value"] for i in board.all("input", "fl-i") if "checked" in i.attrs}
    fields["pick.uninstrumented_cpu"] = "1"         # a flag more, as a press of it adds
    consent = page(press(site, form.attrs["action"].removeprefix(f"/{site.token}/"), fields))
    said = consent.text
    check("what is flagged is what the agent is handed",
          all(c["title"] in said for c in dig.picked(read_report(boarded), [*RED, "uninstrumented_cpu"])))


def read_report(project: Project) -> dict:
    return json.loads((project.root / ".echolot" / "out" / "report.json").read_text(encoding="utf-8"))


CHROME = browser.find()


@pytest.mark.skipif(CHROME is None, reason="no Chrome here to run the page")
def test_a_flag_pressed_in_the_browser_shows_in_the_list_and_none_keeps_dig_deeper_waiting(boarded):
    shown = "[...document.querySelectorAll('#for-agent li.fa-r')].filter(r => !r.hidden).map(r => r.dataset.key)"
    chrome = browser.Chrome(CHROME)
    try:
        with running(boarded) as server:
            tab = chrome.page(1440, 900, reduce=True)
            tab.goto(f"http://{ui.HOST}:{server.site.port}/{server.site.token}/")
            check("drawn with the red ones", tab.eval(shown) == RED, tab.eval(shown))
            tab.eval("document.querySelector('input.fl-i[data-key=uninstrumented_cpu]').click()")
            check("a flag pressed adds its check to the list", tab.eval(shown) == [*RED, "uninstrumented_cpu"],
                  tab.eval(shown))
            tab.eval("document.querySelectorAll('input.fl-i:checked').forEach(i => i.click())")
            check("with none flagged the list says what to do, and Dig deeper waits",
                  tab.eval(shown) == [] and tab.eval("document.getElementById('fa-hint').hidden") is False
                  and tab.eval("document.getElementById('board-go').disabled") is True)
            tab.close()
    finally:
        chrome.close()


@pytest.mark.skipif(CHROME is None, reason="no Chrome here to run the page")
def test_on_a_phone_the_checks_flagged_for_the_agent_follow_the_board(boarded):
    """At 390 the columns stand one under the other: the board, then the
    checks flagged on it for the agent, then the rest; no report's card,
    which the board stands in place of (#1516).
    At 1280 the agent's card stands beside the board, at the top of its
    column, as before."""
    order = ("[...document.querySelectorAll('.dash-card')].filter(c => c.offsetParent)"
             ".sort((a, b) => a.getBoundingClientRect().top - b.getBoundingClientRect().top)"
             ".map(c => c.dataset.holds)")
    beside = ("(() => { const b = document.querySelector('[data-holds=board]').getBoundingClientRect(),"
              " a = document.querySelector('[data-holds=for_agent]').getBoundingClientRect();"
              " return [Math.round(b.top), Math.round(a.top), a.left >= b.right]; })()")
    chrome = browser.Chrome(CHROME)
    try:
        with running(boarded) as server:
            url = f"http://{ui.HOST}:{server.site.port}/{server.site.token}/"
            tab = chrome.page(390, 844, reduce=True)
            tab.goto(url)
            parts = tab.eval(order)
            check("on a phone: the board, the agent's card, then the rest, and no report's card",
                  parts[:2] == ["board", "for_agent"] and "reports" not in parts and len(parts) == len(set(parts)),
                  parts)
            tab.close()
            tab = chrome.page(1280, 900, reduce=True)
            tab.goto(url)
            board_top, agent_top, right = tab.eval(beside)
            check("on a wide screen the agent's card stands beside the board, at the head of its column",
                  right and agent_top < board_top, (board_top, agent_top, right))
            tab.close()
    finally:
        chrome.close()


@pytest.mark.skipif(CHROME is None, reason="no Chrome here to run the page")
def test_the_report_flags_a_check_with_the_board_s_flag(boarded):
    """The report's button that flags a check draws the flag the start
    page's board draws, outlined while the check is not flagged and filled
    once it is, and dark once flagged as the board's flagged flag; the words
    stay (#1525)."""
    board_flag = page(get(site_of(boarded))).all("label", "fl")[0].one("svg")
    report = page(get(site_of(boarded), "report"))
    marks = [label.one("span", "tick-b").one("svg") for label in report.all("label", "tick")]
    check("every check that found something has its flag", len(marks) == 13, len(marks))
    check("the report's mark is the board's flag, the same drawing",
          all(m.attrs == board_flag.attrs and m.one("path").attrs == board_flag.one("path").attrs for m in marks),
          (marks[0].attrs, marks[0].one("path").attrs, board_flag.one("path").attrs))
    first = report.all("label", "tick")[0]
    check("and the words stay", first.one("span", "off").text == "Flag" and first.one("span", "on").text == "Flagged")
    filled = ("[...document.querySelectorAll('label.tick')].slice(0, 2).map(l => "
              "[l.querySelector('input').checked, getComputedStyle(l.querySelector('.tick-b svg')).fillOpacity])")
    chrome = browser.Chrome(CHROME)
    try:
        with running(boarded) as server:
            tab = chrome.page(1440, 900, reduce=True)
            tab.goto(f"http://{ui.HOST}:{server.site.port}/{server.site.token}/")
            tab.eval("document.querySelector('label.fl input').checked = true")
            board_on = tab.eval("(s => [s.backgroundColor, s.color])(getComputedStyle(document.querySelector('label.fl')))")
            tab.goto(f"http://{ui.HOST}:{server.site.port}/{server.site.token}/report")
            tab.eval("[...document.querySelectorAll('input.pick:checked')].forEach(i => i.click())")
            tab.eval("document.querySelector('label.tick input').click()")
            check("filled once flagged, outlined while not", tab.eval(filled) == [[True, "1"], [False, "0"]],
                  tab.eval(filled))
            dark = ("[...document.querySelectorAll('label.tick')].slice(0, 2).map(l => "
                    "(s => [s.backgroundColor, s.color])(getComputedStyle(l)))")
            on, off = tab.eval(dark)
            check("a flagged check's button is dark as the board's flagged flag, the one beside it is not",
                  on == board_on and off != board_on, (on, off, board_on))
            tab.close()
    finally:
        chrome.close()


# The report's checks once the page's script has measured them, read in a
# frame where that has happened: whether the grid is `level`, how far apart
# the side column's own end and the tiles' are, where each ends, and for the
# cards that stood stretched (#1531) how tall each is beside what it holds.
SIDE = """(async () => {
  for (let i = 0; i < 3; i++) await new Promise(r => requestAnimationFrame(r));
  const grid = document.querySelector('section.checks');
  const cols = [grid.querySelector(':scope > .c-side'), grid.querySelector(':scope > .grid')];
  const level = grid.classList.contains('level');
  grid.classList.remove('level');
  const own = cols.map(c => c.getBoundingClientRect().height);
  grid.classList.toggle('level', level);
  const shown = el => [...el.children].filter(c => c.getClientRects().length);
  const card = sel => { const el = document.querySelector(sel), s = getComputedStyle(el), kids = shown(el);
    const top = Math.min(...kids.map(c => c.getBoundingClientRect().top)),
          end = Math.max(...kids.map(c => c.getBoundingClientRect().bottom));
    return [Math.round(el.getBoundingClientRect().height),
            Math.round(end - top + parseFloat(s.paddingTop) + parseFloat(s.paddingBottom)
                       + parseFloat(s.borderTopWidth) + parseFloat(s.borderBottomWidth))]; };
  return {level, gap: Math.round(Math.abs(own[0] - own[1])),
          ends: cols.map(c => Math.round(shown(c).at(-1).getBoundingClientRect().bottom)),
          cards: {summary: card('.c-side > .tile.sum'), launch: card('.hero > .tile.launch')}};
})()"""

# The side column made to end `px` above the tiles' end: its last card
# shown grows by what it takes.
NEARER = """(px => {
  const grid = document.querySelector('section.checks');
  grid.classList.remove('level');
  const side = grid.querySelector(':scope > .c-side'), tiles = grid.querySelector(':scope > .grid');
  const last = [...side.children].filter(c => c.getClientRects().length).at(-1);
  const grow = tiles.getBoundingClientRect().height - side.getBoundingClientRect().height - px;
  last.style.minHeight = (last.getBoundingClientRect().height + grow) + 'px';
})"""

# A second policy beside the page's own: a browser enforces both, so the
# page's script does not run, as with script off, while DevTools still reads it
NO_SCRIPT = '<meta http-equiv="Content-Security-Policy" content="script-src \'none\'">\n'


def _report_file(project, tmp_path, *, script: bool = True) -> Path:
    """The report page as a file, with its script, or with a policy that
    keeps it from running."""
    body = get(site_of(project), "report").body
    if not script:
        assert '<meta charset="utf-8">\n' in body, body[:300]
        body = body.replace('<meta charset="utf-8">\n', '<meta charset="utf-8">\n' + NO_SCRIPT, 1)
    page = tmp_path / "report.html"
    page.write_text(body, encoding="utf-8")
    return page


def _ends_level(side: dict) -> bool:
    return abs(side["ends"][0] - side["ends"][1]) <= 1


@pytest.mark.skipif(CHROME is None, reason="no Chrome here to run the page")
@pytest.mark.parametrize("script", [True, False], ids=["script", "no script"])
def test_the_report_s_cards_far_shorter_than_their_neighbours_keep_their_own_height(boarded, tmp_path, script):
    """At 1440 the report's tiles end far below the column that sums the
    checks up: the summary card is as tall as what it holds, and so is the
    launch's card at the top beside the open time limit; stretched, each
    would be mostly empty (#1531)."""
    chrome = browser.Chrome(CHROME)
    try:
        tab = chrome.page(1440, 900, reduce=True)
        tab.goto(_report_file(boarded, tmp_path, script=script).as_uri())
        side = tab.eval(SIDE)
        check("the side column's own end is far above the tiles', and the grid is not level",
              side["gap"] > 300 and not side["level"] and not _ends_level(side), side)
        check("the summary card and the launch's card are no taller than what they hold",
              all(h <= holds + 1 for h, holds in side["cards"].values()), side)
    finally:
        chrome.close()


@pytest.mark.skipif(CHROME is None, reason="no Chrome here to run the page")
@pytest.mark.parametrize("script", [True, False], ids=["script", "no script"])
def test_the_report_s_side_column_ends_level_with_the_tiles_where_they_nearly_do(boarded, tmp_path, script):
    """At 1440, where the side column ends 40 px above the tiles, its cards
    grow and the two end level; at 64 px too, as on the start page. With
    script off nothing measures them, and each keeps its own height (#1531)."""
    chrome = browser.Chrome(CHROME)
    try:
        tab = chrome.page(1440, 900, reduce=True)
        tab.goto(_report_file(boarded, tmp_path, script=script).as_uri())
        for px in (40, 64):
            tab.eval(f"{NEARER}({px})")
            side = tab.eval(SIDE)
            check(f"{px} px apart", abs(side["gap"] - px) <= 1, side)
            check("with script the two end level; without it each keeps its own height",
                  side["level"] == script and _ends_level(side) == script, side)
    finally:
        chrome.close()


# For each Causes row: its title, how many lines its link takes, and whether its arrow stands on the line of the
# title's last word, after it.
ARROWS = """[...document.querySelectorAll('#causes-card .cz-t a')].map(a => {
  const v = a.querySelector('svg'), t = v.previousSibling, s = t.textContent.trimEnd(), r = document.createRange();
  r.setStart(t, s.lastIndexOf(' ') + 1); r.setEnd(t, s.length);
  const w = [...r.getClientRects()].pop(), box = v.getBoundingClientRect(), mid = (box.top + box.bottom) / 2;
  return [a.textContent.trim(), new Set([...a.getClientRects()].map(x => Math.round(x.top))).size,
          mid > w.top && mid < w.bottom && box.left >= w.right - 0.5]; })"""


@pytest.mark.skipif(CHROME is None, reason="no Chrome here to run the page")
def test_on_a_phone_a_causes_arrow_ends_its_titles_last_line(project):
    """#1625: at 390 px the arrow wrapped onto a line of its own under a
    long cause's title; it stands on the line of the title's last word."""
    from echolot.pages import i18n
    an_answer(project)
    chrome = browser.Chrome(CHROME)
    try:
        with running(project) as server:
            for code in ("en", "ru"):
                tab = chrome.page(390, 844, reduce=True)
                url = f"http://{ui.HOST}:{server.site.port}/{server.site.token}/"
                tab.send("Network.setCookie", {"name": i18n.COOKIE, "value": code, "url": url})
                tab.goto(url)
                rows = tab.eval(ARROWS)
                check("a title that takes two lines at this width", any(lines > 1 for _, lines, _ in rows), rows)
                check("every arrow on its title's last word's line, after it", rows and all(ok for *_, ok in rows), rows)
                tab.close()
    finally:
        chrome.close()


# For each Causes row's fix, once the page has settled at its width: its text, and whether it fits its row.
# The page cuts its fixes in the frame after the one in which their rows changed size: three frames on, it has.
FIXES = """new Promise(done => { const later = n => requestAnimationFrame(() => n ? later(n - 1) : done(
  [...document.querySelectorAll('#causes-card .cz-fix')].map(f => [f.textContent, f.scrollWidth <= f.clientWidth])));
  later(3); })"""


@pytest.mark.skipif(CHROME is None, reason="no Chrome here to run the page")
def test_a_causes_fix_cut_to_its_row_ends_on_a_word_and_its_ellipsis(project):
    """#1626: a fix longer than its row is cut after the last whole word
    that fits, and the comma or space before the cut goes too: "…from a
    snapshot…", not "…from a snapshot, …". Cut again from the whole fix as
    the row changes its width; a fix that fits is whole."""
    from echolot.pages import i18n
    from tests import answer_fixture as fx
    an_answer(project)
    wholes = [c["fix"].replace("`", "") for c in fx.VERDICT["causes"] if c.get("fix")]
    chrome = browser.Chrome(CHROME)
    try:
        with running(project) as server:
            for code, widths in (("en", range(340, 641, 10)), ("ru", (390,))):
                tab = chrome.page(390, 844, reduce=True)
                url = f"http://{ui.HOST}:{server.site.port}/{server.site.token}/"
                tab.send("Network.setCookie", {"name": i18n.COOKIE, "value": code, "url": url})
                tab.goto(url)
                ends = set()
                for width in (*widths, 1280):
                    tab.send("Emulation.setDeviceMetricsOverride", {"width": width, "height": 844, "deviceScaleFactor": 1,
                                                                    "mobile": width < 700})
                    fixes = tab.eval(FIXES)
                    check(f"every fix fits its row ({code}, {width})", len(fixes) == len(wholes)
                          and all(fits for _, fits in fixes), fixes)
                    for (said, _), whole in zip(fixes, wholes, strict=True):
                        kept = said.removesuffix("\u2026")
                        check(f"a fix whole, or cut after a word of it, then the ellipsis ({code}, {width})",
                              said == whole or (said.endswith("\u2026") and whole.startswith(kept)
                                                and kept[-1:].isalnum() and not whole[len(kept)].isalnum()),
                              (said, whole))
                        ends.add(said)
                    if width == 390:
                        check(f"at 390 the long fixes are cut ({code})", [s for s, _ in fixes] != wholes, fixes)
                check(f"at 1280 every fix is whole ({code})", [s for s, _ in fixes] == wholes, fixes)
                if code == "en":
                    check("where the cut falls after a comma, the comma goes too",
                          "Read the items from a snapshot\u2026" in ends, sorted(ends))
                tab.close()
    finally:
        chrome.close()


def test_the_screen_before_the_start_is_russian_on_a_russian_page(project, monkeypatch):
    """#1713: on a Russian page the screen before an agent starts said in
    English what the agent may run, and the whole of why it could not start
    with another echolot in the shell, the block a reader has to act on
    first; and called the stop button one name while the head's button had
    another. Now its sentences are the catalog's, and the commands, paths and
    versions stay as they are; the question is said in the page's language,
    and the request the agent gets keeps it in English."""
    ru = {"Cookie": "echolot-lang=ru"}
    site, _, _ = serving(project, {"do": "verdict"})
    consent = page(press(site, "dig/ask", ticked("main_thread_waits"), **ru))
    may = [li.text for li in consent.one("ul", "dig-may").all("li")]
    check("what it may run, in Russian", may[:3] == ["echolot любую команду echolot",
                                                    "./gradlew любую задачу Gradle в проекте",
                                                    "adb любую команду на телефоне"], may)
    lead = consent.one("p", "lead").text.replace("\u00a0", " ")
    check("the question in Russian too, its times in the page's units (#1713)", lead.startswith(
        "Вопрос, который он получит: «Сценарий coldStart длится 1,9 с (медиана по 3 запускам) при лимите "
        "0,5 с. Найдите, что делает его медленнее лимита") and "Find what" not in lead, lead)
    check("the stop button has the name the head's button has", "Кнопка «Остановить»" in consent.text
          and read_ru("dash.primary.stop") == "Остановить")
    check("and the tab and the way back say the button's words", consent.one("title").text == "echolot: копать глубже"
          and "Копнуть" not in consent.text and read_ru("kit.dig") == read_ru("dash.primary.dig") == "Копать глубже",
          consent.one("title").text)

    home = project.root / "home"
    other = home / ".local" / "pipx" / "venvs" / "echolot" / "bin" / "echolot"
    other.parent.mkdir(parents=True)
    other.write_text("#!/bin/sh\n", encoding="utf-8")
    (home / ".local" / "bin").mkdir()
    (home / ".local" / "bin" / "echolot").symlink_to(other)
    monkeypatch.setattr(dig.Path, "home", classmethod(lambda cls: home))
    monkeypatch.setenv("SHELL", "/bin/zsh")

    def shell(argv, cwd, env):
        said = "echolot 0.14.1\n" if argv[1:] == ["--version"] else f"{dig._AT}{home}/.local/bin/echolot\n"
        return subprocess.CompletedProcess(argv, 0, stdout=said, stderr="")
    monkeypatch.setattr(dig, "_shell", shell)
    why = page(press(site, "dig/ask", ticked("main_thread_waits"), **ru)).one("div", id="dig-why")
    text = why.text
    check("why it cannot start, in Russian, with its paths and versions as they are",
          text.startswith("Не с этим echolot: Claude Code запускает команды в вашей оболочке входа, а там echolot — "
                          "это ~/.local/bin/echolot, echolot 0.14.1, установлен через pipx, а эта страница — "
                          f"echolot {dig.__version__}") and "Потом возвращайтесь сюда." in text, text)
    ways = [li.all("p")[0].text for li in why.one("ul", "dig-ways").all("li")]
    check("and the ways past it", ways[-2:] == ["Удалите его:", "Оставьте его и добавьте эту строку в конец "
                                                "~/.zprofile:"], ways)
    check("no English sentence is left in it", not any(w in text for w in (
        "Not with this echolot", "Upgrade it", "Remove it", "Keep it", "Then come back", "shell reads")), text)


def read_ru(key: str) -> str:
    from echolot.pages import i18n
    with i18n.use("ru"):
        return i18n.t(key)


def test_the_russian_screen_s_question_follows_the_unit_rules_and_its_paths_are_code(project, monkeypatch):
    """#1751: on a Russian page the screen before an agent starts said the
    question's times as a bar writes a row's, "1 920 мс … 500 мс", where the
    answer's page says the same question in one unit, "1,9 с … 0,5 с"; put
    the dollar before the cap's number, "около $10"; ran the question on
    after its colon with a capital, "получит: Сценарий …"; and drew the paths
    of another echolot in the shell as plain mono on the callout's ground.
    Now the times follow the unit rules, the cap is "10 $", the question is
    quoted, and the paths are pills. The English screen says it the same way
    in its own words, and the request the agent gets stays as it was."""
    ru = {"Cookie": "echolot-lang=ru"}
    site, _, _ = serving(project, {"do": "verdict"})
    consent = page(press(site, "dig/ask", ticked("main_thread_waits"), **ru))
    lead = consent.one("p", "lead").text.replace("\u00a0", " ")
    check("the question in one unit, to the digits the limit needs, as the answer's page says it, and quoted",
          lead.startswith("Вопрос, который он получит: «Сценарий coldStart длится 1,9 с (медиана по 3 запускам) "
                          "при лимите 0,5 с. Найдите, что делает его медленнее лимита") and lead.endswith("в коде.»")
          and "мс" not in lead, lead)
    blocks = {b.one("h2").text: b.text for b in consent.all("section", "dig-block")}
    who = next(text for head, text in blocks.items() if "около" in text)
    check("the cap after its number, as the page says money", "около 10 $" in who and "$10" not in who, who)

    en = page(press(site, "dig/ask", ticked("main_thread_waits")))
    check("the English screen: the same question in one unit, quoted", en.one("p", "lead").text ==
          "The question it gets: “coldStart takes 1.9 s, the median of 3 launches, against a time limit of 0.5 s. Find "
          "what makes it slower than the limit, and where that is in the code.”", en.one("p", "lead").text)
    check("its cap before the number", "it has spent about $10, by its own estimate" in en.text)
    check("and the request the agent gets keeps its own words", en.one("pre", id="dig-request").text.startswith(
        "/echolot-hunt `coldStart` takes 1,920 ms, the median of 3 launches, against a time limit of 500 ms."))

    home = project.root / "home"
    other = home / ".local" / "pipx" / "venvs" / "echolot" / "bin" / "echolot"
    other.parent.mkdir(parents=True)
    other.write_text("#!/bin/sh\n", encoding="utf-8")
    (home / ".local" / "bin").mkdir()
    (home / ".local" / "bin" / "echolot").symlink_to(other)
    (home / ".zprofile").write_text("# the login shell's own\n", encoding="utf-8")
    (home / ".zshrc").write_text('export PATH="$HOME/.local/bin:$PATH"\n', encoding="utf-8")
    monkeypatch.setattr(dig.Path, "home", classmethod(lambda cls: home))
    monkeypatch.setenv("SHELL", "/bin/zsh")

    def shell(argv, cwd, env):
        said = "echolot 0.14.1\n" if argv[1:] == ["--version"] else f"{dig._AT}{home}/.local/bin/echolot\n"
        return subprocess.CompletedProcess(argv, 0, stdout=said, stderr="")
    monkeypatch.setattr(dig, "_shell", shell)
    reply = press(site, "dig/ask", ticked("main_thread_waits"), **ru)
    older = page(reply)
    check("the question is set off after its colon there too", older.one("p", "lead").text.replace("\u00a0", " ")
          .startswith("Вопрос, который он получит: «Сценарий coldStart длится 1,9 с"), older.one("p", "lead").text)
    why = older.one("div", id="dig-why")
    named = {c.text for p in why.all("p") for c in p.all("code")}
    check("every path of the warning is code", {"~/.local/bin/echolot", "~/.zprofile", "~/.zshrc", "~/.local/bin"}
          <= named and not bare_paths(why), (named, bare_paths(why)))
    pills = re.search(r"#dig-why p code \{([^}]*)\}", reply.body)
    check("and a pill on the callout's ground, which takes the others' away", pills is not None
          and "background: var(--hi)" in pills.group(1), pills and pills.group(1))


def bare_paths(node) -> list[str]:
    """The paths a node writes outside <code> and <pre>."""
    out = []
    for n in [node, *node.walk()]:
        if n.tag in ("code", "pre") or n.inside("code") or n.inside("pre"):
            continue
        out += [p for kid in n.kids if isinstance(kid, str) for p in re.findall(r"(?<![\w.])[~/][\w.~/-]*\w", kid)]
    return out
