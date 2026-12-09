#!/usr/bin/env python3
"""Dig deeper from a report a comparison found worse: set against the report
before it.

Where the scenario's last comparison is of this very report (its newer
side) and found checks worse in it, the investigation Dig deeper opens is
a regression hunt, from the report's page as from the comparison's:

  - the question names the change, by how much slower the window got where
    the comparison calls it slower;
  - `echolot hunt` is given that change with `--since`, and the
    comparison's older side, the report on disk, is filed in the
    investigation as its first report, the reference;
  - the request names that report as the reference and says how a verdict
    names it, and the answer set against it says so.

A report with no comparison beside it, or one whose comparison found
nothing worse, opens as before: `--since unknown`, the report's own
question, `Reference: none`.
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
from echolot import hunt as hunt_mod  # noqa: E402
from echolot.main import main  # noqa: E402
from tests.support import check  # noqa: E402
from tests.test_compare_page import every_movement  # noqa: E402
from tests.test_moves import report  # noqa: E402
from tests.test_ui import Adb, Project, get  # noqa: E402
from tests.test_ui_after_next import fields  # noqa: E402
from tests.test_ui_dig import CONFIG, page, press, serving, ticked  # noqa: E402

SLOWER = "What made coldStart 0.5 s slower than the report before it?"
WORSE = "What got worse in coldStart since the report before it?"
CHANGE = "what changed since the report before it, written "


@pytest.fixture(autouse=True)
def quiet(monkeypatch):
    monkeypatch.setenv("ECHOLOT_NO_RECORD", "1")


@pytest.fixture
def project(tmp_path, monkeypatch) -> Project:
    Adb(monkeypatch)
    monkeypatch.chdir(tmp_path)
    p = Project(tmp_path).app().config(CONFIG).agents().doctor().traces().report()
    for rel in dig.LAYER:
        (tmp_path / rel).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / rel).write_text("the layer echolot init installs\n", encoding="utf-8")
    return p


def checked_again(project: Project, how: str = "slower") -> Path:
    """The project's report compared with the one before it, as Check again
    leaves them, `before.json` beside it: `slower`, the launch 0.5 s slower
    with two checks worse; `faster`, the launch faster with two checks worse
    all the same; `same`, nothing moved at all."""
    before, after = every_movement()
    if how == "slower":
        before = report(before["detectors"], launches=(1418.0, 1421.0, 1477.0), budget=1150.0)
        after = report(after["detectors"], launches=(1918.0, 1921.0, 1977.0), budget=1150.0)
    elif how == "same":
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


def _filed(project: Project, n: int = 1) -> dict:
    return hunt_mod.archived_reports(project.root, hunt_mod.find(project.root, str(n)))


@pytest.mark.parametrize("about", [None, dig.CHANGE], ids=["from the report", "from the comparison"])
def test_a_report_a_comparison_found_worse_is_set_against_the_report_before_it(project, about):
    folder = checked_again(project)
    site, claude, echolot = serving(project, {"do": "verdict", "rounds": 1, "handed": 1, "against": 1})
    sent = {**ticked("main_thread_block"), **({"about": about} if about else {})}
    consent = page(press(site, "dig/ask", sent))
    opening = consent.all("pre", "dig-cmd")[0].text
    check("the screen before the start opens it about the change, since the report before it",
          opening.startswith(f"echolot hunt '{SLOWER}' --since '{CHANGE}") and "unknown" not in opening, opening)
    check("and says the report before it is filed in it as the reference",
          ".echolot/out/before.json, the report before it, is filed in it as the reference" in " ".join(
              consent.text.split()), consent.text[-3000:])
    copied = consent.one("pre", id="dig-request").text
    check("the request to copy says after which change", f"After which change: {CHANGE}" in copied.splitlines()[-1],
          copied[-200:])
    check("Start sends what was pressed", fields(consent.one("form", id="dig-start-form")) == sent)

    reply = press(site, "dig/start", sent)
    check("started", reply.status == 303, (reply.status, reply.body[:300]))
    ran = echolot.ran[0]
    check("the investigation asks what made the launch slower, after the change since the report before it",
          ran[:3] == ["hunt", SLOWER, "--since"] and ran[3].startswith(CHANGE), ran)
    record = hunt_mod.find(project.root, "1")
    check("its record keeps that change", record["since"] == ran[3] and record["question"] == SLOWER, record)
    reports = project.root / ".echolot" / "hunts" / "1" / "reports"
    check("its first report is the comparison's older side, as it is on disk, and the agent's round comes after it",
          sorted(p.name for p in reports.glob("*.json")) == ["001.json", "002.json"]
          and (reports / "001.json").read_bytes() == (folder / "before.json").read_bytes(),
          sorted(p.name for p in reports.iterdir()))
    request = claude.argv[2]
    check("the request names the reference, and how the verdict names it",
          "Reference: report 1 of this investigation, filed by the page when it opened: the report before it, "
          "`.echolot/out/before.json`, which `echolot compare` found this one worse than." in request
          and '"against": {"report": 1, "what": "the report before it, written ' in request
          and "Reference: none" not in request, request)
    check("the build measured is the round after it", "- Round 2's evidence is the "
          in request, request)
    check("and its question's last line says after which change", f"After which change: {CHANGE}" in request
          and "After which change: unknown." not in request, request)

    answer = get(site, "hunt/1/answer")
    check("the answer is set against the report before it", answer.status == 200
          and "Set against the report before it, report 1" in answer.body and "No reference" not in answer.body,
          answer.body[:300])
    check("and says after which change, in the page's words (#1744)",
          "what changed since the report before it, from " in answer.body, answer.body)


@pytest.mark.parametrize("about", [None, dig.CHANGE], ids=["from the report", "from the comparison"])
def test_the_screen_the_request_and_the_investigation_ask_one_question(project, about):
    """#1717: a report over its limit that the comparison found slower. The
    screen before the start and the agent's request asked what makes it
    slower than the limit, and the investigation opened asked what made it
    slower than the report before it. All three ask the change now."""
    checked_again(project)
    site, claude, echolot = serving(project)
    sent = {**ticked("main_thread_block"), **({"about": about} if about else {})}
    consent = page(press(site, "dig/ask", sent))
    asked = " ".join(consent.one("p", "lead").text.split())
    change = "`coldStart` got worse since the report before it"
    check("the screen's question is the change", change.replace("`", "") in asked.replace("`", "")
          and "time limit" not in asked, asked)
    copied = consent.one("pre", id="dig-request").text
    check("and so is the request it hands to copy", change in copied and "slower than the limit" not in copied,
          copied[:400])
    check("Start", press(site, "dig/start", sent).status == 303)
    request = claude.argv[2]
    check("the agent is asked the change, not the limit", change in request
          and "slower than the limit" not in request, request[:400])
    record = hunt_mod.find(project.root, "1")
    check("the investigation it works in asks the same change, in a line",
          record["question"] == SLOWER == echolot.ran[0][1], record["question"])


@pytest.mark.parametrize("lang, said", [
    ("en", "coldStart got worse since the report before it, in the checks below, as echolot compare found them."),
    ("ru", "В coldStart стало хуже с предыдущего отчёта — в проверках ниже, как их нашёл echolot compare."),
])
def test_the_screen_says_the_change_in_the_page_s_language_and_the_agent_gets_it_in_english(project, lang, said):
    """#1717: the question about the change showed in English on a Russian
    screen. The screen says it from the catalog; the request the agent gets
    keeps the English, the same words as the English screen."""
    checked_again(project)
    site, _, _ = serving(project)
    consent = page(press(site, "dig/ask", ticked("main_thread_block"), Cookie=f"echolot-lang={lang}"))
    asked = " ".join(consent.one("p", "lead").text.split())
    check("the screen says the change in its language", said in asked, asked)
    copied = consent.one("pre", id="dig-request").text
    check("and the request it hands to copy keeps the English question",
          "`coldStart` got worse since the report before it, in the checks below, as `echolot compare` found "
          "them. Find what made them worse, and where that is in the code." in copied, copied[:400])


def test_the_english_change_question_is_the_request_s_own():
    from echolot.pages import i18n, report_page
    with i18n.use("en"):
        said = dig.change_said({"scenario": "coldStart"})
    check("the screen's English is the request's question, word for word",
          said == report_page.question({"scenario": "coldStart"}, change=True), said)


@pytest.mark.parametrize("lang, before, round_1", [
    # The reference carries the number it is filed under, so Round 2 reads as the next (#1743).
    ("en", "Before: report 1 of 15 October", "Round 1"),
    ("ru", "До: отчёт 1 от 15 октября", "Раунд 1"),
])
def test_the_report_before_it_is_said_apart_and_is_no_round(project, lang, before, round_1):
    """#1718: the report before the regression, filed as the reference,
    was drawn as the investigation's Round 1 and counted with its rounds and
    its recordings. It is said as what it is, apart, and only the rounds
    after it count."""
    checked_again(project)
    site, _, _ = serving(project, {"do": "verdict", "rounds": 1, "handed": 1, "against": 1})
    check("started", press(site, "dig/start", ticked("main_thread_block")).status == 303)
    record = hunt_mod.find(project.root, "1")
    check("the record keeps which report is the reference", record.get("reference") == 1, record)
    cookie = {"Cookie": f"echolot-lang={lang}"}
    card = page(get(site, **cookie)).one("section", id="investigation")
    said = card.one("p", id="inv-before").text
    check("the start page's card says the report before it, its time and when", said.startswith(before)
          and said.endswith((", 1.4 s", ", 1,4 с")), said)
    stamp = card.one("p", id="inv-before").one("time").attrs
    check("its day as the answer's line says it, the moment itself on hover (#1736)",
          stamp.get("title", "").startswith("2026-10-15T") and stamp.get("datetime") == stamp.get("title"), stamp)
    steps = [li.text for li in card.all("li")]
    check("and none of its rounds is that report", steps and not any(round_1 in s for s in steps), steps)
    figures = [f.one("b").text for f in card.all("div", "inv-f")]
    check("the rounds it counts are its own, and the recordings theirs", figures[:2] == ["1", "3"], figures)
    answer = page(get(site, "hunt/1/answer", **cookie))
    said = answer.one("p", id="ans-before").text
    check("the investigation's page says it apart too, above the rounds", said.startswith(before), said)
    rounds = [b.text for li in answer.all("li") for b in li.all("b")]
    check("and draws no Round 1", round_1 not in rounds and any(r.endswith(" 2") for r in rounds), rounds)
    check("nor says the reference is gone from disk", "no longer on disk" not in answer.text
          and "уже нет на диске" not in answer.text)


def test_a_comparison_that_found_checks_worse_and_the_launch_no_slower_asks_what_got_worse(project):
    checked_again(project, "faster")
    site, claude, echolot = serving(project)
    reply = press(site, "dig/start", ticked("main_thread_block"))
    check("started", reply.status == 303, (reply.status, reply.body[:300]))
    check("asked what got worse, set against the report before it",
          echolot.ran[0][:3] == ["hunt", WORSE, "--since"] and echolot.ran[0][3].startswith(CHANGE), echolot.ran)
    check("which is filed as its first report", _filed(project)[1]["generated_at"] == "2026-10-15T12:23:02+00:00")
    check("and named in the request", "Reference: report 1 of this investigation" in claude.argv[2])


@pytest.mark.parametrize("how", [None, "same"], ids=["no comparison", "nothing worse"])
def test_with_nothing_found_worse_beside_it_the_investigation_opens_with_no_reference(project, how):
    if how:
        checked_again(project, how)
    data = json.loads((project.root / ".echolot" / "out" / "report.json").read_text(encoding="utf-8"))
    pick = "main_thread_block" if how else "main_thread_waits"
    site, claude, echolot = serving(project, {"do": "verdict", "rounds": 1, "handed": 1})
    consent = page(press(site, "dig/ask", ticked(pick)))
    check("the screen before the start opens it with no change named",
          consent.all("pre", "dig-cmd")[0].text.startswith(f"echolot hunt '{dig.hunt_question(data)}' --since "
                                                           "unknown")
          and "filed in it as the reference" not in consent.text, consent.all("pre", "dig-cmd")[0].text)
    reply = press(site, "dig/start", ticked(pick))
    check("started", reply.status == 303, (reply.status, reply.body[:300]))
    check("the report's own question, after no change named", echolot.ran[0][:4]
          == ["hunt", dig.hunt_question(data), "--since", "unknown"], echolot.ran)
    check("the question is the report's", "slower than the report before it" not in echolot.ran[0][1]
          and "since the report before it" not in echolot.ran[0][1], echolot.ran[0][1])
    check("nothing is filed in it but the agent's own round", sorted(_filed(project)) == [1])
    request = claude.argv[2]
    check("the request says there is no reference", "Reference: none" in request
          and "- Round 1's evidence is" in request and "After which change: unknown." in request, request)
    answer = get(site, "hunt/1/answer")
    check("and the answer says so", "No reference" in answer.body and "Set against" not in answer.body)


def test_a_reference_that_cannot_be_filed_starts_nothing_and_closes_the_investigation(project, monkeypatch):
    checked_again(project)
    site, claude, echolot = serving(project)
    monkeypatch.setattr(hunt_mod, "file_report", lambda *a, **k: None)
    reply = press(site, "dig/start", ticked("main_thread_block"))
    check("refused, saying why", reply.status == 500 and "could not be filed in it" in reply.body, reply.body[:600])
    check("no agent started", claude.argv is None)
    check("and the investigation it opened was closed again",
          echolot.ran[-1][:2] == ["hunt", "--done"] and hunt_mod.find(project.root, "1")["status"] != "open",
          echolot.ran)


def test_the_report_dialog_says_after_which_change(project):
    checked_again(project)
    site, _, _ = serving(project)
    tail = page(get(site, "report")).one("dialog", "ask").attrs["data-tail"]
    check("the request a person copies names the change, as the agent's does", tail.startswith(
        "Traces: the 3 behind .echolot/out/report.json (the last report). After which change: " + CHANGE), tail)


def test_a_report_before_it_no_longer_on_disk_is_no_reference(project):
    folder = checked_again(project)
    (folder / "before.json").unlink()
    data = json.loads((folder / "report.json").read_text(encoding="utf-8"))
    site, claude, echolot = serving(project)
    reply = press(site, "dig/start", ticked("main_thread_block"))
    check("started", reply.status == 303, (reply.status, reply.body[:300]))
    check("one build's investigation: nothing to set it against", echolot.ran[0][:4]
          == ["hunt", dig.hunt_question(data), "--since", "unknown"] and "Reference: none" in claude.argv[2],
          echolot.ran)
