#!/usr/bin/env python3
"""The start page's cards for a benchmark's tests that start the app or
compile it in different ways: each says how in words, with the test's name
under that, and the one closest to what users run is marked as the place to
start and chosen when the page opens.
"""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from tests.support import check  # noqa: E402
from tests.test_ui import HEAD, SEVERAL, Adb, Project, get, site_of  # noqa: E402
from tests.test_report_page import read  # noqa: E402


@pytest.fixture(autouse=True)
def quiet(monkeypatch):
    monkeypatch.setenv("ECHOLOT_NO_RECORD", "1")


@pytest.fixture
def project(tmp_path, monkeypatch) -> Project:
    Adb(monkeypatch)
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
