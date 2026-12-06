#!/usr/bin/env python3
"""Where the start page starts.

Its head, in each state `dash.layout` names (#1457): the headline in one
line, the one primary button of the state, which no card repeats, and the
link to that button as the first stop of Tab.

The cards for a benchmark's tests that start the app or compile it in
different ways: each says how in words, with the test's name under that, and
the one closest to what users run is marked as the place to start and chosen
when the page opens.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from echolot import plain, ui  # noqa: E402
from echolot.pages import dash, i18n  # noqa: E402
from tests.support import check  # noqa: E402
from tests.test_ui import HEAD, SEVERAL, Adb, Project, get, site_of  # noqa: E402
from tests.test_agent_layer_routes import _layer  # noqa: E402
from tests.test_ui_check import a_run  # noqa: E402
from tests.test_report_page import entry, make, read  # noqa: E402


@pytest.fixture(autouse=True)
def quiet(monkeypatch):
    monkeypatch.setenv("ECHOLOT_NO_RECORD", "1")


@pytest.fixture
def adb(monkeypatch) -> Adb:
    return Adb(monkeypatch)


@pytest.fixture
def project(tmp_path, monkeypatch, adb) -> Project:
    monkeypatch.chdir(tmp_path)
    return Project(tmp_path)


def _test(name: str, how: str) -> str:
    """A scenario as the draft writes one for a test of a startup benchmark."""
    said = (f"StartupTimingMetric in benchmark/src/main/java/StartupBenchmark.kt, in {name} ({how}): the benchmark "
            "measures the launch, and the runner runs this test alone")
    return (f'  {name}:\n    window: {{name: launch, _source: derived, _evidence: "{said}"}}\n'
            "    runner:\n      gradle_args:\n        - \"-Pandroid.testInstrumentationRunnerArguments.class="
            f'com.example.benchmark.StartupBenchmark#{name}"\n')


RUNNER = 'runner:\n  mode: gradle\n  gradle_task: ":benchmark:connectedBenchmarkAndroidTest"\n'
# Three tests of one class that differ only in how the app is compiled, the
# profile's second in the file, and a scenario of another class.
COMPILED = (HEAD + "scenarios:\n"
            + _test("partialNoProfile", "StartupMode.COLD, CompilationMode.Partial(baselineProfileMode = "
                    "BaselineProfileMode.Disable, warmupIterations = 3)")
            + _test("baselineProfile", "StartupMode.COLD, CompilationMode.Partial(baselineProfileMode = "
                    "BaselineProfileMode.Require)")
            + _test("noCompilation", "StartupMode.COLD, CompilationMode.None()")
            + "  pageLoad:\n    start: {name: bindApplication, _source: default}\n"
              "    end: {name: app.pageLoad, _source: derived}\n\n" + RUNNER)
STARTS = (HEAD + "scenarios:\n" + _test("startupHot", "StartupMode.HOT, CompilationMode.Partial()")
          + _test("startupWarm", "StartupMode.WARM, CompilationMode.Partial()")
          + _test("startupCold", "StartupMode.COLD, CompilationMode.Partial()") + "\n" + RUNNER)


def _page(project: Project, config: str):
    project.app().config(config).agents().doctor()
    reply = get(site_of(project))
    check("the start page is drawn", reply.status == 200, reply.body[:300])
    return read(reply.body)


def _cards(page) -> list[tuple[str, str | None, str, bool]]:
    """Each card: its first line, the name under it, its sentence, and whether it is chosen."""
    return [(c.one("span", "opt-t").text, (c.all("span", "opt-n") or [None])[0] and c.one("span", "opt-n").text,
             c.one("span", "opt-d").text, "checked" in c.one("input").attrs)
            for c in page.one("div", "opts").all("label", "opt")]


def test_tests_that_compile_the_app_differently_read_apart(project):
    page = _page(project, COMPILED)
    cards = _cards(page)
    check("what each measures, its name under it, the one closest to what users run marked and chosen", cards == [
        ("The launch without the baseline profile", "partialNoProfile",
         "The benchmark compiles only what 3 warm-up launches ran and leaves the baseline profile out: set against "
         "the launch with the profile, it shows what the profile saves. Not checked yet.", False),
        ("The launch, as users get it from the Play Store Start here", "baselineProfile",
         "The benchmark compiles the app with its baseline profile before it measures: the closest to what your "
         "users run. Not checked yet.", True),
        ("The launch with nothing compiled ahead of time", "noCompilation",
         "The benchmark clears what the phone compiled ahead of time, so the app's code is compiled only as it "
         "runs: the slowest case, like the first launches after an install with no profile. Not checked yet.",
         False),
        ("pageLoad", None, "The stretch from bindApplication to app.pageLoad. Not checked yet.", False)], cards)
    check("the three lines read differently", len({c[0] for c in cards}) == len(cards), cards)
    check("one mark", len(page.all("span", "opt-start")) == 1)
    runs = [pre.text for pre in page.one("details", id="settings").all("pre", "yaml")]
    check("what a press runs is the chosen one's", runs[0] == "echolot collect -c echolot.yml --scenario baselineProfile"
          and "The button runs these for baselineProfile" in page.one("details", id="settings").text, runs)


def test_an_open_investigation_keeps_the_page_on_its_scenario(project):
    project.hunt(1, "why is it slow without compilation", "open", current=True, scenario="noCompilation")
    cards = _cards(_page(project, COMPILED))
    check("its scenario is chosen, and the mark stays where to start",
          [(c[0], c[3]) for c in cards] == [
              ("The launch without the baseline profile", False),
              ("The launch, as users get it from the Play Store Start here", False),
              ("The launch with nothing compiled ahead of time", True), ("pageLoad", False)], cards)


def test_tests_that_start_the_app_differently(project):
    cards = _cards(_page(project, STARTS))
    check("by how each starts it, the cold one first to check", [(c[0], c[1], c[3]) for c in cards] == [
        ("The hot launch", "startupHot", False), ("The warm launch", "startupWarm", False),
        ("The cold launch Start here", "startupCold", True)], cards)
    check("and what each start is", [c[2] for c in cards] == [
        "Each launch brings back a screen that is still there, and the platform may record no launch for it. "
        "Not checked yet.",
        "Each launch finds the app's process still running and makes its screen again. Not checked yet.",
        "Each launch starts the app's process from nothing. Not checked yet."], cards)


def test_scenarios_that_do_not_read_apart_stay_as_they_were(project):
    alike = (HEAD + "scenarios:\n" + _test("first", "StartupMode.COLD, CompilationMode.Partial()")
             + _test("second", "StartupMode.COLD, CompilationMode.Partial(BaselineProfileMode.Require)")
             + "\n" + RUNNER)
    cards = _cards(_page(project, alike))
    check("their names and one sentence, the first chosen, none marked", cards == [
        ("first", None, "The launch of the app, as the phone records it. Not checked yet.", True),
        ("second", None, "The launch of the app, as the phone records it. Not checked yet.", False)], cards)


def test_a_config_without_tests_is_as_it_was(project):
    cards = _cards(_page(project, SEVERAL))
    check("no mark and no second line", [(c[0], c[1]) for c in cards] == [("coldStart", None), ("feedScroll", None)],
          cards)


# --- the head: one state of `dash.layout` at a time (#1457) ----------------------------------

def _hunted(project: Project, end: str | None, verdict: bool = False) -> ui.Site:
    """An agent the page started, at work (`end` None) or ended, in an
    investigation that has its answer where `verdict` says so."""
    from tests import test_ui_dig as ui_dig
    ui_dig.a_dig(project, end=end)
    if verdict:
        path = project.root / ".echolot" / "hunt.json"
        record = json.loads(path.read_text(encoding="utf-8"))
        path.write_text(json.dumps({**record, "verdict": {"conclusion": "StoreRepository.load waits"}}), encoding="utf-8")
    return ui_dig.serving(project)[0]


def _within(project: Project) -> Project:
    """A report whose launch, 1.2 s, is within its limit of 2 s."""
    return project.ready().traces().report(data=plain.annotate(make([entry("gc_pressure", [])], duration=1200.0,
                                                                    budget=2000.0)))


def _site(project: Project, adb, state: str) -> ui.Site:
    if state == dash.SETUP:
        return site_of(project.app())
    if state == dash.PC_FAILED:
        return site_of(project.ready().doctor(failed=("frame_jank",)))
    if state == dash.NO_PHONE:
        adb.listing = ""
        return site_of(project.ready())
    if state == dash.READY:
        return site_of(project.ready())
    if state == dash.RECORDING:
        a_run(project.ready(), "collect", done=1)
        return site_of(project)
    if state == dash.REC_FAILED:
        a_run(project.ready(), "collect", done=1, end="failed")
        return site_of(project)
    if state == dash.REPORT_OK:
        return site_of(_within(project))
    if state == dash.REGRESS:
        return site_of(project.ready().traces().report())
    if state == dash.HUNTING:
        return _hunted(_dug(project), end=None)
    return _hunted(_dug(project), end="done", verdict=True)


def _dug(project: Project) -> Project:
    """A project an agent can dig in: the layer `init` installs, too."""
    from echolot import dig
    from tests import test_ui_dig as ui_dig
    project.app().config(ui_dig.CONFIG).agents().doctor().traces().report()
    for rel in dig.LAYER:
        (project.root / rel).parent.mkdir(parents=True, exist_ok=True)
        (project.root / rel).write_text("the layer echolot init installs\n", encoding="utf-8")
    return project


# What each state's head says, by its key, and its primary button's.
HEADS = {
    dash.SETUP: ("dash.head.setup", "dash.primary.setup"),
    dash.PC_FAILED: ("dash.head.pc_failed", "dash.primary.doctor"),
    dash.NO_PHONE: ("dash.head.no_phone", "dash.primary.check"),
    dash.READY: ("dash.head.ready", "dash.primary.check"),
    dash.RECORDING: ("dash.head.recording", "dash.primary.stop"),
    dash.REC_FAILED: ("dash.head.rec_failed_at", "dash.primary.check_again"),
    dash.REPORT_OK: ("dash.head.report_ok", "dash.primary.check_again"),
    dash.REGRESS: ("dash.head.regress", "dash.primary.dig"),
    dash.HUNTING: ("dash.head.hunting", "dash.primary.stop"),
    dash.ANSWER: ("dash.head.answer", "dash.primary.check_again"),
}
# What takes the focus at Tab: a link, a control that is not off, or one given a place in the order.
FOCUSABLE = ("a", "button", "input", "select", "textarea", "summary")


def _focusable(node) -> bool:
    if node.attrs.get("tabindex") not in (None, "-1"):
        return True
    if node.tag == "a":
        return "href" in node.attrs
    return node.tag in FOCUSABLE and "disabled" not in node.attrs and node.attrs.get("type") != "hidden"


@pytest.mark.parametrize("state", list(HEADS))
def test_the_head_says_the_state_in_one_line_with_one_primary_button_after_the_skip_link(project, adb, state):
    reply = get(_site(project, adb, state))
    check("the start page is drawn", reply.status == 200, reply.body[:300])
    page = read(reply.body)
    head, said = HEADS[state]
    with i18n.use("en"):
        words, label = i18n.t(head), i18n.t(said)
    check("the page is in the state", page.one("div", "dash").attrs["data-state"] == state,
          page.one("div", "dash").attrs)
    check("the headline is the state's, in one line", page.one("h1").text == words and "\n" not in page.one("h1").text,
          page.one("h1").text)
    primary = [n for n in page.walk() if "primary" in (n.attrs.get("class") or "").split()]
    check("one primary button, in the head, the state's", len(primary) == 1 and primary[0].text == label
          and primary[0] in page.one("div", "dash-head").walk(), [(n.tag, n.text) for n in primary])
    first = next(n for n in page.walk() if _focusable(n))
    check("the first stop of Tab is the link to it", first.attrs.get("class") == "skip"
          and first.attrs["href"] == "#" + primary[0].attrs["id"] and first.text == "To the main action", first.attrs)


def test_a_project_with_older_files_hears_to_bring_them_up_to_date(project):
    """A config and a report, and echolot's files written by an older echolot:
    the head says to bring them up to date, as the step under it does, and
    nothing of a first check (#1485). The press reads the project anew."""
    project.app().config().agents("claude").doctor().traces().report()
    _layer(project.root, "stale")
    page = read(get(site_of(project)).body)
    head = page.one("div", "dash-head")
    with i18n.use("en"):
        words, again = i18n.t("dash.head.update"), i18n.t("start.refresh")
    check("the head names the step", page.one("h1").text == words, page.one("h1").text)
    check("and no first check", "first check" not in head.text, head.text)
    with i18n.use("en"):
        older = i18n.t("check.why.init_older")
    check("the check's card says the files are older, not that echolot is not set up",
          older in page.text and "is not set up" not in page.text, page.text)
    primary = [n for n in page.walk() if "primary" in (n.attrs.get("class") or "").split()]
    check("the press reads the project anew", len(primary) == 1 and primary[0].tag == "a"
          and primary[0].text == again and primary[0].attrs["href"].endswith("/anew"),
          [(n.tag, n.text, n.attrs) for n in primary])


@pytest.mark.parametrize("state", [dash.REPORT_OK, dash.REGRESS])
def test_the_head_s_figures_name_what_was_measured_and_read_as_the_verdict_says_them(project, adb, state):
    """The launch and its limit, beside the card whose verdict says them:
    one number reads the same in both places."""
    page = read(get(_site(project, adb, state)).body)
    figures = page.one("dl", "dash-kpis")
    named = [dt.text for dt in figures.all("dt")][:2]
    said = [dd.text for dd in figures.all("dd")][:2]
    verdict = page.one("li", "rep").all("p", "measure")[0].text
    check("named by what was measured", named == ["launch", "limit"], named)
    check("said as the verdict says them", all(f" {x}" in verdict for x in said), (said, verdict))
