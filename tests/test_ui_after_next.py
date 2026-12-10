#!/usr/bin/env python3
"""Comparison, read to its end: what to do next.

The comparison's page says what moved; served by `echolot ui` it also offers
the next step:

  - Dig deeper into what got worse, with the checks that got worse ticked,
    under the verdict and at the end, leading to the screen before an agent
    starts, where the question is about the change;
  - the report the comparison's "After" is;
  - Check again, the start page's press for the scenario.

On that report, the checks the comparison found worse carry a mark that
says so and leads back to it. A page on disk offers none of these.
"""

from __future__ import annotations

import contextlib
import io
import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from echolot import dig, recorder  # noqa: E402
from echolot.main import main  # noqa: E402
from tests.support import check  # noqa: E402
from tests.test_compare_page import every_movement  # noqa: E402
from tests.test_report_page import read  # noqa: E402
from tests.test_ui import Adb, Project, get, site_of  # noqa: E402
from tests.test_ui_dig import CONFIG, page, press, serving, ticked  # noqa: E402

WORSE = ("main_thread_block", "repeated_work")
QUESTION = "What got worse in coldStart since the report before it?"


@pytest.fixture(autouse=True)
def quiet(monkeypatch):
    monkeypatch.setenv("ECHOLOT_NO_RECORD", "1")


@pytest.fixture
def project(tmp_path, monkeypatch) -> Project:
    """A project an agent can be started in, with a report: the one the dig
    tests use."""
    Adb(monkeypatch)
    monkeypatch.chdir(tmp_path)
    p = Project(tmp_path).app().config(CONFIG).agents().doctor().traces().report()
    for rel in dig.LAYER:
        (tmp_path / rel).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / rel).write_text("the layer echolot init installs\n", encoding="utf-8")
    return p


def compared(project, same: bool = False) -> Path:
    """The project's last report compared with the one before it, as a check
    leaves them: two checks worse, or, with `same`, nothing moved at all."""
    before, after = every_movement()
    if same:
        after = json.loads(json.dumps(before))
    before["generated_at"], after["generated_at"] = "2026-10-15T12:23:02+00:00", "2026-10-15T15:41:27+00:00"
    project.report(data=after)
    folder = project.root / ".echolot" / "out"
    (folder / "before.json").write_text(json.dumps(before), encoding="utf-8")
    out, err = io.StringIO(), io.StringIO()
    with recorder.isolated(), contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        code = main(["compare", str(folder / "before.json"), str(folder / "report.json"), "-o", str(folder), "--html"])
    check("the comparison was made", code == 0, err.getvalue())
    return folder


def fields(form) -> dict[str, str]:
    return {i.attrs["name"]: i.attrs["value"] for i in form.all("input") if i.attrs.get("type") == "hidden"}


def test_the_page_ends_with_what_to_do_next(project):
    compared(project)
    site, _, _ = serving(project)
    after = page(get(site, "after"))
    nxt = after.one("section", id="next")
    want = {**ticked(*WORSE), "about": dig.CHANGE}
    form = after.one("form", id="go-dig")
    check("Dig deeper into what got worse sends the checks that got worse, ticked, to the screen before an "
          "agent starts", form.attrs["action"] == f"/{site.token}/dig/ask" and fields(form) == want
          and form.one("button").text == "Dig deeper into what got worse"
          and form.one("button").attrs["class"] == "btn primary", fields(form))
    verdict = after.one("article", "cmp-h")
    check("under the verdict alone: the page's primary, which no card repeats", verdict.all("form", id="go-dig")
          and not any("primary" in b.attrs.get("class", "") for b in nxt.all("button")))
    check("the verdict's Details names what it ticks", nxt.one("h2").text == "What next" and "What got worse: Heavy "
          "work on the main thread; The same work done twice." in verdict.text and "What got worse" not in nxt.text,
          nxt.text)
    report = next(a for a in nxt.all("a") if a.text == "See the report")
    check("the report the comparison's After is", report.attrs["href"] == f"/{site.token}/report"
          and get(site, "report").status == 200)
    again = next(f for f in nxt.all("form") if f.attrs["action"] == f"/{site.token}/check")
    check("and Check again, the start page's press, with the report before it to compare against",
          fields(again) == {"what": "record:coldStart"} and again.one("button").text == "Check again"
          and "Nothing in your code changes." in again.text, fields(again))
    check("Dig deeper is the next step: Check again is no second primary button",
          again.one("button").attrs["class"] == "btn line")


def test_nothing_worse_no_dig_deeper(project):
    compared(project, same=True)
    site, _, _ = serving(project)
    after = page(get(site, "after"))
    nxt = after.one("section", id="next")
    check("no Dig deeper, under the verdict or at the end", not after.all("form", id="go-dig")
          and "What got worse:" not in after.text, nxt.text)
    again = next(f for f in nxt.all("form") if f.attrs["action"] == f"/{site.token}/check")
    check("the report and Check again, the primary step", any(a.text == "See the report" for a in nxt.all("a"))
          and again.one("button").attrs["class"] == "btn primary")


def test_a_page_on_disk_offers_nothing_to_press(project):
    folder = compared(project)
    on_disk = read((folder / "comparison.html").read_text(encoding="utf-8"))
    check("no forms and no next steps: a file cannot start anything", not on_disk.all("form")
          and not on_disk.all("section", id="next"))


def test_a_check_that_got_worse_but_cannot_be_ticked_is_left_out(project):
    folder = compared(project)
    report = json.loads((folder / "report.json").read_text(encoding="utf-8"))
    for det in report["detectors"]:
        if det["id"] == "repeated_work":
            det["rows"] = []
    (folder / "report.json").write_text(json.dumps(report), encoding="utf-8")
    site, _, _ = serving(project)
    form = page(get(site, "after")).one("form", id="go-dig")
    check("only what the report on disk can tick", fields(form) == {**ticked("main_thread_block"), "about": dig.CHANGE},
          fields(form))


def test_dig_deeper_into_what_got_worse_asks_about_the_change(project):
    compared(project)
    site, claude, echolot = serving(project)
    sent = {**ticked(*WORSE), "about": dig.CHANGE}
    consent = page(press(site, "dig/ask", sent))
    check("the question is the change", consent.one("p", "lead").text == "The question it gets: “coldStart got worse "
          "since the report before it, in the checks below, as echolot compare found them. Find what made them "
          "worse, and where that is in the code.”", consent.one("p", "lead").text)
    check("from the checks that got worse", "From the checks that got worse since the report before it:"
          in consent.text and [li.text for li in consent.one("ul", "dig-list").all("li")]
          == ["Heavy work on the main thread", "The same work done twice"])
    check("Start sends the same", fields(consent.one("form", id="dig-start-form")) == sent)
    copied = consent.one("pre", id="dig-request").text
    check("the request asks it, and carries what the comparison found worse", copied.startswith(
        "/echolot-hunt `coldStart` got worse since the report before it, in the checks below")
          and "What got worse since the report before it" in copied, copied[:300])
    check("the command that opens the investigation", QUESTION in consent.text)
    reply = press(site, "dig/start", sent)
    check("started", reply.status == 303, (reply.status, reply.body[:300]))
    check("the investigation asks what got worse", echolot.ran[0][:2] == ["hunt", QUESTION], echolot.ran)
    check("and the agent is handed that request", claude.argv[2].startswith(
        "/echolot-hunt `coldStart` got worse since the report before it"), claude.argv[2][:200])


def test_a_question_about_the_change_needs_a_comparison_that_finds_it(project):
    site, _, _ = serving(project)
    consent = page(press(site, "dig/ask", {**ticked("main_thread_waits"), "about": dig.CHANGE}))
    check("no comparison beside the report: the report's own question, and nothing sent on",
          consent.one("p", "lead").text.startswith("The question it gets: “coldStart takes")
          and "about" not in fields(consent.one("form", id="dig-start-form")), consent.one("p", "lead").text)
    reply = press(site, "dig/ask", {**ticked("main_thread_waits"), "about": "elsewhere"})
    check("and a value echolot does not know is no press", reply.status == 400
          and "This press cannot be read" in reply.body, reply.status)


def test_the_report_marks_what_the_comparison_found_worse(project):
    folder = compared(project)
    site = site_of(project)

    def marks() -> dict[str, tuple[str, str]]:
        report = page(get(site, "report"))
        return {node.attrs["id"]: (a.text, a.attrs["href"]) for node in report.walk() if node.attrs.get("id", "").
                startswith("check-") for a in node.all("a", "since")}
    check("the two that got worse, and only they, lead back to the comparison", marks() == {
        f"check-{did}": ("Worse since the last check", f"/{site.token}/after") for did in WORSE}, marks())
    found = json.loads((folder / "comparison.json").read_text(encoding="utf-8"))
    found["before"]["path"] = str(project.root / ".echolot" / "hunts" / "3" / "reports" / "001.json")
    (folder / "comparison.json").write_text(json.dumps(found), encoding="utf-8")
    check("against an investigation's round, the answer's Check again: named as the start page names it",
          {said for said, _ in marks().values()} == {"Worse than round 1 of investigation #3"}, marks())
    (folder / "comparison.json").unlink()
    check("with no comparison, no mark", marks() == {})
