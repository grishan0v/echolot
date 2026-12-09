#!/usr/bin/env python3
"""The dashboard's state and cards (`dash.layout`), one test per state, each
with few and with many of the things its cards are about. The input is
plain dicts of the shapes `ready.read`, `check.view`, `project_setup.view`,
`dig.view` and `ready.latest` give.
"""

from __future__ import annotations

import sys
from pathlib import Path
from typing import Any

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from echolot.pages import dash  # noqa: E402
from echolot.pages.dash import Cards, Kpi  # noqa: E402

FEW, MANY = False, True
AMOUNTS = pytest.mark.parametrize("many", [FEW, MANY], ids=["few", "many"])


def view(many: bool = False, phone: str = "green", step: str = "collect",
         investigations: list[dict[str, Any]] | None = None) -> dict[str, Any]:
    """`ready.read`'s reading: the three ready lines, the next step and the
    investigations. Many is three devices to pick from and two
    investigations."""
    line: dict[str, Any] = {"kind": "phone", "tone": phone}
    if many:
        line["choice"] = {"devices": [{"serial": "EXAMPLE0001"}, {"serial": "emulator-5554"}],
                          "others": [{"serial": "EXAMPLE0002", "state": "unauthorized"}], "current": None}
    if investigations is None:
        investigations = ([{"n": 1, "current": False, "status": "concluded"},
                           {"n": 2, "current": False, "status": "concluded"}] if many else [])
    return {"name": "com.example.app", "ready": [{"tone": "green"}, line, {"tone": "green"}],
            "next": {"kind": step}, "investigations": investigations}


def offer(many: bool = False, do: str = "record", why: str | None = None) -> dict[str, Any]:
    """`check.offer`: one scenario, or three."""
    names = ["coldStart", "openFeed", "openCart"] if many else ["coldStart"]
    return {"why": why, "choices": [{"name": n, "chosen": i == 0, "do": do, "why": None} for i, n in enumerate(names)]}


def check(many: bool = False, run: dict[str, Any] | None = None, **kw: Any) -> dict[str, Any]:
    return {"offer": offer(many, **kw), "run": run}


def reports(many: bool = False, level: str = "fine") -> list[dict[str, Any]]:
    """`ready.latest`: the chosen scenario's report, read, and the others'
    where there are several."""
    first = {"key": "coldStart", "scenario": "coldStart", "path": Path("report.json"),
             "verdict": {"level": level, "budget_ms": 2000, "ratio": 0.605}, "noun": "launch", "took_ms": 1209.6,
             "runs": 5, "attention": 0}
    rest = [{"key": n, "scenario": n, "path": None, "verdict": None} for n in ("openFeed", "openCart")]
    return [first, *rest] if many else [first]


def launches(states: list[str], **under: Any) -> list[dict[str, Any]]:
    """`check.rows` of a run that records launches echolot counts."""
    rows = [{"launch": i, "state": s, "name": f"Launch {i}", "note": ""} for i, s in enumerate(states, 1)]
    for row in rows:
        if row["state"] == "now":
            row.update(under)
    return rows + [{"step": "analyze", "state": "wait", "name": "Analyse", "note": ""}]


def cards(left: tuple[str, ...], right: tuple[str, ...] = (), wide: tuple[str, ...] = ()) -> Cards:
    return Cards(left, right, wide)


@AMOUNTS
def test_setup(many):
    out = dash.layout(view(many, step="setup"), None, {"state": "offer"}, None, [])
    assert out.state == dash.SETUP
    assert (out.primary.key, out.primary.target, out.primary.enabled) == ("dash.primary.setup", "setup", True)
    assert out.cards == cards(("setup",), ("ready",))
    assert (dash.DEVICES in out.many) is many
    # Setting up runs already: its button, off.
    out = dash.layout(view(many, step="init"), None, {"state": "running"}, None, [])
    assert out.state == dash.SETUP and out.headline.key == "dash.head.setup"
    assert (out.primary.key, out.primary.target, out.primary.enabled) == ("dash.primary.setup", None, False)
    # A step to set the project up with nothing on the page to press: a
    # command to copy, and the page read anew after it.
    out = dash.layout(view(many, step="init"), None, None, None, [])
    assert out.state == dash.SETUP and out.headline.key == "dash.head.setup"
    assert (out.primary.key, out.primary.target, out.primary.enabled) == ("start.refresh", "refresh", True)


@pytest.mark.parametrize("step, older, head", [
    ("upgrade", False, "dash.head.upgrade"),
    ("init", True, "dash.head.update"),
    ("fix-config", False, "dash.head.fix_config"),
])
def test_a_project_set_up_before_hears_the_step_that_is_due(step, older, head):
    """A config and a report, and a step to set the project up: the head says
    that step, not the setting up of a project before its first check
    (#1485). Set it up is not there to press."""
    seen = view(step=step)
    seen["next"]["older"] = older
    out = dash.layout(seen, check(), None, None, reports())
    assert out.state == dash.SETUP and out.headline.key == head
    assert (out.primary.key, out.primary.target, out.primary.enabled) == ("start.refresh", "refresh", True)
    # Where the page offers to set it up, which writes the config and
    # echolot's files at once, it is the project to set up.
    out = dash.layout(seen, check(), {"state": "offer"}, None, [])
    assert out.headline.key == "dash.head.setup" and out.primary.target == "setup"


@AMOUNTS
def test_pc_failed(many):
    out = dash.layout(view(many, step="doctor"), check(many), None, None, reports(many))
    assert out.state == dash.PC_FAILED
    assert (out.primary.key, out.primary.target, out.primary.enabled) == ("dash.primary.doctor", "doctor", True)
    assert out.cards == cards(("doctor",), ("ready",))


@AMOUNTS
def test_no_phone(many):
    out = dash.layout(view(many, phone="red"), check(many, why="the phone is not ready"), None, None, [])
    assert out.state == dash.NO_PHONE
    # Devices connected and none in force ask for a pick; none connected, for a phone (#1458).
    assert out.headline.key == ("dash.head.pick_phone" if many else "dash.head.no_phone")
    assert (out.primary.key, out.primary.target, out.primary.enabled) == ("dash.primary.check", "check", False)
    assert out.cards == cards(("check",), ("ready",))
    assert out.kpis == ()


@AMOUNTS
def test_ready(many):
    out = dash.layout(view(many), check(many), None, None, [])
    assert out.state == dash.READY
    assert (out.primary.key, out.primary.target, out.primary.enabled) == ("dash.primary.check", "check", True)
    assert out.cards == cards(("check", "scenarios") if many else ("check",), ("ready",))
    assert out.headline == dash.Headline("dash.head.ready", {})
    # What a press makes: the launches it records, or the recordings it reads.
    counted = check(many)
    counted["offer"]["choices"][0].update(counted=True, launches=5)
    assert dash.layout(view(many), counted, None, None, []).headline.numbers == {"record": 5}
    counted["offer"]["choices"][0].update(do="read", there=3)
    assert dash.layout(view(many), counted, None, None, []).headline.numbers == {"read": 3}
    # Recordings that wait to be read: the press reads them.
    out = dash.layout(view(many), check(many, do="read"), None, None, [])
    assert out.state == dash.READY and out.primary.key == "dash.primary.read"


@AMOUNTS
def test_recording(many):
    run = {"status": "running", "stopping": False,
           "rows": launches(["done", "done", "now", "wait", "wait"], elapsed=12, cool={"c": 38.0, "target_c": 35.0})}
    out = dash.layout(view(many), check(many, run=run), None, None, reports(many))
    assert out.state == dash.RECORDING
    assert (out.primary.key, out.primary.target, out.primary.enabled) == ("dash.primary.stop", "check-stop", True)
    assert out.cards == cards(("run", "cooling"), ("ready",) if many else (), ("scenarios",) if many else ())
    assert out.headline.key == "dash.head.recording"
    assert out.headline.numbers == {"launch": 3, "n": 5}
    # The line under the headline says the launch, and the run's card each
    # one: no figures to say it a third time.
    assert out.kpis == ()


def test_recording_a_round():
    """A macrobenchmark's round counts the launches the phone wrote; a press
    of Stop while one stops already does nothing."""
    run = {"status": "running", "stopping": True,
           "rows": [{"round": True, "state": "now", "cells": {"of": 10, "done": 4}, "name": "", "note": ""}]}
    out = dash.layout(view(), check(run=run), None, None, [])
    assert out.state == dash.RECORDING and not out.primary.enabled
    assert out.headline.numbers == {"done": 4, "n": 10}
    assert out.cards == cards(("run",))
    # Recordings read from a folder: no launches to count.
    run = {"status": "running", "rows": [{"step": "analyze", "state": "now", "name": "", "note": ""}]}
    out = dash.layout(view(), check(run=run), None, None, [])
    assert out.headline == dash.Headline("dash.head.running", {}) and out.kpis == ()


@AMOUNTS
def test_rec_failed(many):
    run = {"status": "failed", "rows": launches(["done", "done", "failed", "wait", "wait"])}
    out = dash.layout(view(many), check(many, run=run), None, None, reports(many))
    assert out.state == dash.REC_FAILED
    assert (out.primary.key, out.primary.target, out.primary.enabled) == ("dash.primary.check_again", "check", True)
    assert out.cards == cards(("run",), ("ready",) if many else ())
    assert out.headline == dash.Headline("dash.head.rec_failed_at", {"launch": 3, "recorded": 2})
    out = dash.layout(view(many), check(many, run={"status": "stopped", "rows": []}), None, None, [])
    assert out.state == dash.REC_FAILED and out.headline.key == "dash.head.rec_failed"
    # It failed before its first launch began: the check did not start, and why (#1670).
    rows = [{"launch": 1, "state": "wait", "unstarted": True}, *launches(["wait"] * 4)[1:]]
    out = dash.layout(view(many), check(many, run={"status": "failed", "rows": rows, "cause": "No phone."}),
                      None, None, reports(many))
    assert out.state == dash.REC_FAILED and out.headline == dash.Headline("dash.head.not_started", {"cause": "No phone."})
    # Every launch recorded and the reading ended short: the reading did not finish (#1603).
    rows = launches(["done"] * 5)
    rows[-1]["state"] = "failed"
    out = dash.layout(view(many), check(many, run={"status": "failed", "rows": rows}), None, None, reports(many))
    assert out.state == dash.REC_FAILED and out.headline == dash.Headline("dash.head.read_failed", {})


@AMOUNTS
def test_report_ok(many):
    run = {"status": "done", "report": True, "rows": [], "counts": [("green", 12, "are fine"), ("grey", 1, "")]}
    out = dash.layout(view(many), check(many, run=run), None, None, reports(many))
    assert out.state == dash.REPORT_OK
    assert (out.primary.key, out.primary.target, out.primary.enabled) == ("dash.primary.check_again", "check", True)
    if many:
        assert out.cards == cards(("scenarios",), ("launches", "investigations"), ("board", "check"))
    else:
        assert out.cards == cards(("board",), ("launches",), ("check",))
    # The conclusion with its number: the median the verdict judges, its
    # limit and how it stands to it, the verdict's ratio.
    assert out.headline == dash.Headline("dash.head.took", {"scenario": "coldStart", "noun": "launch",
                                                            "took": 1209.6, "limit": 2000, "ratio": 0.605})
    # Four figures: the time and where it stands, the limit, the checks that
    # need attention (none: the run counted no red) and the launches.
    assert out.kpis == (Kpi("dash.kpi.took.launch", 1209.6, "took", "fine"), Kpi("dash.kpi.limit", 2000, "limit"),
                        Kpi("dash.kpi.attention", 0), Kpi("dash.kpi.runs.launch", 5))


@pytest.mark.parametrize("lang, said", [("en", "checks need attention"), ("ru", "требуют внимания")])
def test_no_check_that_needs_attention_is_not_said_as_nothing_to_do(lang, said):
    """#1687: two checks worth a look and none that need attention, and the
    figure said "0 checks wait for you" over a Checks card that led with the
    two. It counts the checks that need attention, and now says so, as the
    Checks card names its row, in the page's language."""
    from echolot.pages import i18n

    run = {"status": "done", "report": True, "rows": [], "counts": [("red", 0, ""), ("yellow", 2, "")]}
    out = dash.layout(view(), check(run=run), None, None, reports(level="worth_a_look"))
    figure = next(k for k in out.kpis if k.key == "dash.kpi.attention")
    assert figure.value == 0
    with i18n.use(lang):
        words = i18n.t(figure.key, n=figure.value)
    assert words == said and "wait" not in words and "ждут" not in words, words


def test_a_report_that_names_no_window_is_a_run_of_its_verdict():
    """An entry without what its window is or how long it took: the time is
    the verdict's ratio of its limit, and the window a run."""
    rep = {**reports()[0]}
    del rep["noun"], rep["took_ms"], rep["runs"], rep["attention"]
    out = dash.layout(view(), check(run={"status": "done", "report": True, "rows": []}), None, None, [rep])
    assert out.kpis == (Kpi("dash.kpi.took.run", 1210.0, "took", "fine"), Kpi("dash.kpi.limit", 2000, "limit"))
    # No time to say: the headline says where the report stands, in words.
    del rep["verdict"]["ratio"]
    out = dash.layout(view(), check(run={"status": "done", "report": True, "rows": []}), None, None, [rep])
    assert out.headline.key == "plain.verdict.word.fine" and out.kpis == ()
    # Over it: the word its pill says.
    rep["verdict"]["level"] = "needs_attention"
    out = dash.layout(view(), check(run={"status": "done", "report": True, "rows": []}), None, None, [rep])
    assert out.headline.key == "plain.verdict.word.needs_attention" and out.state == dash.REGRESS


@AMOUNTS
def test_regress(many):
    run = {"status": "done", "report": True, "rows": [], "counts": [("red", 2, "need attention")]}
    out = dash.layout(view(many), check(many, run=run), None, None, reports(many, level="needs_attention"))
    assert out.state == dash.REGRESS
    assert (out.primary.key, out.primary.target, out.primary.enabled) == ("dash.primary.dig", "dig-ask", True)
    # One press in the head, Dig deeper; Check again is the Check card's.
    assert out.cards == cards(("board",), ("for_agent", "launches", "compare"), ("check",))
    assert out.headline.key == "dash.head.took" and out.headline.numbers["took"] == 1209.6
    # The run counted two checks that need attention: that, over the report's own count.
    assert out.kpis == (Kpi("dash.kpi.limit", 2000, "limit"), Kpi("dash.kpi.attention", 2),
                        Kpi("dash.kpi.runs.launch", 5))


def timed(level: str = "needs_attention") -> dict[str, Any]:
    """`ready.latest`'s entry of a cold start of 712 ms against a 0.5 s
    limit, its launches close enough that the head's tenths read two of
    them alike."""
    return {**reports(level=level)[0], "took_ms": 712.0, "attention": 2, "plain": "Over its limit.",
            "verdict": {"level": level, "budget_ms": 500, "ratio": 1.424},
            "spread": [("fastest", 688.0), ("median", 712.0), ("slowest", 741.0)]}


def drawn(rep: dict[str, Any], lang: str, compared: dict[str, Any] | None = None) -> tuple[dash.Layout, str]:
    """The layout of `rep` and the start page drawn from it, in `lang`."""
    from echolot.pages import i18n, start_page

    page_view = view()
    page_view["ready"] = [{**line, "text": "Ready.", "state": "Ready", "lead": "Ready"} for line in page_view["ready"]]
    page_view.update(latest=[rep], settings=[], behind=[], project="/work/app", scenario="coldStart")
    ran = check(run={"status": "done", "report": True, "rows": [], "counts": [("red", 2, "")]})
    lay = dash.layout(page_view, ran, None, None, [rep], compared)
    with i18n.use(lang):
        return lay, start_page.render(page_view, lambda name, **kw: None, check=ran, layout=lay, compared=compared)


@pytest.mark.parametrize("lang", ["en", "ru"])
def test_the_head_of_a_timed_report_says_its_time_once(lang):
    """Over its limit, the head says the time and how it stands to the
    limit, and the figures under it said both again, "0.7 s launch · Over
    the limit · 0.5 s limit", beside a Launches card whose median read
    "0.71 s". The figures leave the time to the head and keep what it does
    not say, the limit among them; the median reads as the head does."""
    import re

    lay, page = drawn(timed(), lang)
    assert lay.state == dash.REGRESS and lay.headline.key == "dash.head.took"
    assert not any(k.key.startswith("dash.kpi.took.") for k in lay.kpis), lay.kpis
    assert lay.kpis == (Kpi("dash.kpi.limit", 500, "limit"), Kpi("dash.kpi.attention", 2),
                        Kpi("dash.kpi.runs.launch", 5))
    head = re.search(r'<h1 class="h1">[^<]* — ([^<]*)</h1>', page)
    median = re.search(r'<li class="ln-c ln-md"><span>[^<]*</span><b>([^<]*)</b></li>', page)
    assert head and median and head.group(1) == median.group(1), (head, median)
    # The launches stay apart, one precision through the page: the limit in
    # the head's digits too.
    cells = re.findall(r'<li class="ln-c[^"]*"><span>[^<]*</span><b>([^<]*)</b></li>', page)
    assert len(set(cells)) == 3, cells
    figures = re.search(r'<dl class="dash-kpis".*?</dl>', page).group(0)
    assert head.group(1) not in figures and ("0.50" if lang == "en" else "0,50") in figures, figures
    assert figures.count('class="dash-kpi"') == 3, figures


def test_a_head_that_does_not_say_the_time_leaves_it_to_the_figures():
    """Under a head on the change between two reports, which says no time of
    its own, the figures keep the time and where it stands to its limit."""
    out = dash.layout(view(), check(), None, None, reports(level="fine"), comparison("worse"))
    assert out.state == dash.REGRESS and out.headline.key == "dash.head.worse"
    assert out.kpis[0] == Kpi("dash.kpi.took.launch", 1209.6, "took", "fine"), out.kpis
    # With no time to say, the head is the verdict's word: no figure to leave out.
    rep = {**reports()[0], "verdict": {"level": "fine", "budget_ms": 2000}}
    del rep["took_ms"]
    out = dash.layout(view(), check(), None, None, [rep])
    assert out.headline.key == "plain.verdict.word.fine" and out.kpis[0].key == "dash.kpi.attention", out.kpis


def comparison(movement: str, before: float = 423.0, after: float = 712.0) -> dict[str, Any]:
    """`check.comparison`: the plain reading of a comparison, its verdict's
    movement and two times."""
    return {"plain": {"verdict": {"movement": movement, "before_ms": before, "after_ms": after},
                      "window": {"noun": "launch"}}}


@AMOUNTS
@pytest.mark.parametrize("level", ["no_limit", "fine"])
def test_a_held_slowdown_lays_out_the_regression_with_or_without_a_limit(many, level):
    """A report under no limit, as every project starts, or within its
    limit, beside a comparison that holds a change for the worse: the
    regression, with Dig deeper and the compare card, and a head on the
    change with its two times (#1690)."""
    latest = reports(many, level=level)
    if level == "no_limit":
        latest[0]["verdict"] = {"level": "no_limit"}
    run = {"status": "done", "report": True, "rows": []}
    for kw in ({"run": run}, {}):
        out = dash.layout(view(many), check(many, **kw), None, None, latest, comparison("worse"))
        assert out.state == dash.REGRESS
        assert (out.primary.key, out.primary.target) == ("dash.primary.dig", "dig-ask")
        assert out.cards == cards(("board",), ("for_agent", "launches", "compare"), ("check",))
        assert out.headline.key == "dash.head.worse"
        assert (out.headline.numbers["before"], out.headline.numbers["after"]) == (423.0, 712.0)
    # No change, one short of a change, one for the better, or none: the report as it is.
    for cmp in (comparison("no_change"), comparison("slower"), comparison("better", 712.0, 423.0), None, {}):
        out = dash.layout(view(many), check(many, run=run), None, None, latest, cmp)
        assert out.state == dash.REPORT_OK, cmp
        assert out.primary.key == "dash.primary.check_again"


def test_a_report_with_no_limit_heads_with_its_time():
    """#1686: with no limit, as every report has right after Set it up,
    the head was the word "No time limit". It is the time, as the report
    page heads it, the word its line (`unlimited`); no figure repeats it."""
    rep = {**reports()[0], "verdict": {"level": "no_limit"}, "took_ms": 423.0}
    out = dash.layout(view(), check(), None, None, [rep])
    assert out.state == dash.REPORT_OK
    assert out.headline == dash.Headline("dash.head.took", {"scenario": "coldStart", "noun": "launch", "took": 423.0,
                                                            "limit": None, "ratio": None, "unlimited": True})
    assert out.kpis == (Kpi("dash.kpi.attention", 0), Kpi("dash.kpi.runs.launch", 5))
    # No time to say: the word, as before.
    del rep["took_ms"]
    assert dash.layout(view(), check(), None, None, [rep]).headline.key == "plain.verdict.word.no_limit"


def test_a_report_over_its_limit_keeps_its_time_in_the_head_beside_a_slowdown():
    """Over the limit and worse than before: the time against the limit
    heads, as it did before a comparison could lay the page out."""
    out = dash.layout(view(), check(), None, None, reports(level="needs_attention"), comparison("worse"))
    assert out.state == dash.REGRESS and out.headline.key == "dash.head.took"
    assert "before" not in out.headline.numbers


@AMOUNTS
def test_hunting(many):
    dig = {"status": "running", "hunt": 3, "rounds": 3 if many else 1, "verdict": False, "stopping": False}
    out = dash.layout(view(many), check(many), None, dig, reports(many))
    assert out.state == dash.HUNTING
    assert (out.primary.key, out.primary.target, out.primary.enabled) == ("dash.primary.stop", "dig-stop", True)
    assert out.cards == cards(("investigation",), ("for_agent", "compare"))
    assert out.kpis == ()
    # An investigation the page started, left open with its agent gone: an
    # agent carries it on.
    open_ = [{"n": 3, "current": True, "status": "open"}]
    left = {**dig, "status": "done", "verdict": False}
    out = dash.layout(view(many, investigations=open_), check(many), None, left, reports(many))
    assert out.state == dash.HUNTING and out.primary.target == "dig-ask" and out.kpis == ()
    # One opened from a terminal, with an agent of its own: the press opens
    # it, not a second agent on its question (#1698).
    out = dash.layout(view(many, investigations=open_), check(many), None, None, reports(many))
    assert out.state == dash.HUNTING and (out.primary.key, out.primary.target) == (
        "dash.primary.open_hunt", "hunt-open") and out.kpis == ()


@AMOUNTS
def test_an_investigation_from_a_terminal_lays_out_the_hunt_over_the_check_before_it(many):
    """#1698: an investigation opened from a terminal (`echolot hunt`) on a
    project whose last check, from the page, is over its limit kept the
    regression's head, Dig deeper and no investigation card: the check's
    report came first. A check cannot start while an investigation is open,
    so that report is from before it: the hunt lays out."""
    open_ = [{"n": 3, "current": True, "status": "open", "reports": [1, 2]}]
    run = {"status": "done", "do": "record", "report": "report.json"}
    out = dash.layout(view(many, investigations=open_), check(many, run=run), None, None,
                      reports(many, level="needs_attention"))
    assert (out.state, out.headline.key) == (dash.HUNTING, "dash.head.hunting"), out
    # Its rounds are the reports it filed: no agent of the page's counts them.
    assert out.headline.numbers == {"round": 2}, out.headline
    # And its press opens it: an agent of its own works in it.
    assert (out.primary.key, out.primary.target) == ("dash.primary.open_hunt", "hunt-open"), out.primary
    # An agent the page ran in an earlier investigation is not this one's.
    earlier = {"status": "done", "hunt": 2, "rounds": 4, "verdict": False}
    out = dash.layout(view(many, investigations=open_), check(many, run=run), None, earlier,
                      reports(many, level="needs_attention"))
    assert (out.primary.target, out.headline.numbers) == ("hunt-open", {"round": 2}), out
    assert out.cards == cards(("investigation",), ("for_agent", "compare")) and out.kpis == ()
    # A run that broke before it is no news over it either.
    for cut in ("failed", "stopped"):
        out = dash.layout(view(many, investigations=open_), check(many, run={"status": cut, "do": "record"}),
                          None, None, reports(many, level="needs_attention"))
        assert out.state == dash.HUNTING, (cut, out)
    # Closed, the check's report is the page's again; and the agent's
    # answer is no open hunt.
    shut = [{"n": 3, "current": True, "status": "concluded"}]
    out = dash.layout(view(many, investigations=shut), check(many, run=run), None, None,
                      reports(many, level="needs_attention"))
    assert out.state == dash.REGRESS, out
    dig = {"status": "done", "hunt": 3, "rounds": 2, "verdict": True}
    out = dash.layout(view(many, investigations=open_), check(many), None, dig,
                      reports(many, level="needs_attention"))
    assert out.state == dash.ANSWER, out


@AMOUNTS
def test_answer(many):
    dig = {"status": "done", "hunt": 3, "rounds": 3 if many else 1, "verdict": True}
    out = dash.layout(view(many), check(many), None, dig, reports(many, level="needs_attention"))
    assert out.state == dash.ANSWER
    assert (out.primary.key, out.primary.target, out.primary.enabled) == ("dash.primary.check_again", "check", True)
    assert out.cards == cards(("causes",), ("investigation",), ("compare",) if many else ())
    # No phone to check again with: the answer is the page's news, and the
    # head carries no Check again at all, not one that is off.
    out = dash.layout(view(many, phone="red"), check(many, why="the phone is not ready"), None, dig,
                      reports(many, level="needs_attention"))
    assert out.state == dash.ANSWER
    assert (out.primary.target, out.primary.enabled) == (None, False)


def test_every_state_is_named_once():
    assert len(set(dash.STATES)) == len(dash.STATES) == 11


def test_a_new_report_comes_before_an_old_answer():
    """Check again after an answer: the run's report is the news."""
    run = {"status": "done", "report": True, "rows": []}
    out = dash.layout(view(), check(run=run), None, {"status": "done", "verdict": True, "rounds": 2}, reports())
    assert out.state == dash.REPORT_OK


def test_the_same_input_lays_out_the_same():
    args = (view(MANY), check(MANY), None, None, reports(MANY))
    assert dash.layout(*args) == dash.layout(*args)


@AMOUNTS
def test_a_red_app_turns_the_head_away_from_ready(many):
    """#1668: a red App row under a green phone left the head at Ready to
    check the app while the button was off. Its head is its own now, and the
    press stays off, as a red phone's does."""
    seen = view(many)
    seen["ready"][2] = {"kind": "app", "tone": "red"}
    out = dash.layout(seen, check(many, why="the app cannot be measured yet"), None, None, [])
    assert out.state == dash.NO_APP
    assert out.headline == dash.Headline("dash.head.no_app", {})
    assert (out.primary.key, out.primary.target, out.primary.enabled) == ("dash.primary.check", "check", False)
    assert out.cards == cards(("check",), ("ready",))
    # A red phone comes first: without one, nothing is installed or recorded.
    seen["ready"][1] = {"kind": "phone", "tone": "red"}
    assert dash.layout(seen, check(many), None, None, []).state == dash.NO_PHONE
    # Recordings that wait to be read need no app on the phone either.
    seen["ready"][1] = {"kind": "phone", "tone": "green"}
    assert dash.layout(seen, check(many, do="read"), None, None, []).state == dash.READY


def test_recordings_to_read_need_no_phone():
    """With the phone gone and recordings waiting, the press reads them: the
    page is ready, and its button reads, after a run as before one."""
    out = dash.layout(view(phone="red"), check(do="read"), None, None, [])
    assert out.state == dash.READY
    assert (out.primary.key, out.primary.enabled) == ("dash.primary.read", True)
    run = {"status": "stopped", "rows": launches(["done", "done", "stopped", "wait", "wait"])}
    out = dash.layout(view(), check(run=run, do="read"), None, None, [])
    assert out.state == dash.REC_FAILED and out.primary.key == "dash.primary.read"
