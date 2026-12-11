#!/usr/bin/env python3
"""Where the start page starts.

Its head, in each state `dash.layout` names (#1457): the headline in one
line, a report's time in it (#1506), the line under it, which never says the
app and scenario again, the one primary button of the state, which no card
repeats, and the link to that button as the first stop of Tab where it can
be pressed.

The cards for a benchmark's tests that start the app or compile it in
different ways: each says how in words, with the test's name under that, and
the one closest to what users run is marked as the place to start and chosen
when the page opens.
"""

from __future__ import annotations

import json
import re
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from echolot import plain, ui  # noqa: E402
from echolot.pages import dash, i18n, kit  # noqa: E402
from tests.support import check  # noqa: E402
from tests.test_ui import HEAD, SEVERAL, WITHIN, Adb, Project, get, site_of  # noqa: E402
from tests.test_agent_layer_routes import _layer  # noqa: E402
from tests.test_ui_after import compared  # noqa: E402
from tests.test_ui_check import a_run, press, serving  # noqa: E402
from tests.test_report_page import entry, known, make, read  # noqa: E402
from tests import browser  # noqa: E402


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
        ("pageLoad", None, "A stretch the app's code marks at both ends. Not checked yet.", False)], cards)
    check("the three lines read differently", len({c[0] for c in cards}) == len(cards), cards)
    check("one mark", len(page.all("span", "opt-start")) == 1)
    runs = [pre.text for pre in page.one("div", id="settings").all("pre", "yaml")]
    check("what a press runs is the chosen one's", runs[0] == "echolot collect -c echolot.yml --scenario baselineProfile"
          and "The button runs these for baselineProfile" in page.one("div", id="settings").text, runs)


def test_an_open_investigation_keeps_the_page_on_its_scenario(project):
    """The page of an open investigation has no Check card to choose in
    (#1504): its top bar names the scenario, and the line under its head
    does not say it again (#1506)."""
    project.hunt(1, "why is it slow without compilation", "open", current=True, scenario="noCompilation")
    page = _page(project, COMPILED)
    check("the page is the investigation's", page.one("div", "dash").attrs["data-state"] == "hunting")
    sub = page.all("p", "dash-sub")
    check("and it is about its scenario", page.one("span", "crumb").all("span", "mono")[-1].text == "noCompilation"
          and not any("noCompilation" in p.text for p in sub), [p.text for p in sub])


def _two_reported(project: Project, ran: str | None, end: str = "done", hunt: bool = False, **headers: str):
    """Two scenarios with a report each, coldStart's of 1.2 s and
    feedScroll's of 0.9 s, and a check of `ran` that ended as `end` and
    read the recordings into that scenario's report."""
    project.app().config(SEVERAL).agents().doctor()
    project.report(".echolot/out/coldStart", data=known(budget=WITHIN, duration=1200.0))
    project.report(".echolot/out/feedScroll",
                   data={**known(budget=WITHIN, duration=900.0, runs=4), "scenario": "feedScroll"})
    if hunt:
        project.hunt(1, "why is the launch slow", "open", current=True)
    if ran is not None:
        run = a_run(project, "analyze", do="read", scenario=ran, end=end)
        run["what"]["report"] = str(project.root / ".echolot" / "out" / ran / "report.json")
        (project.root / ".echolot" / "log" / "check.json").write_text(json.dumps(run), encoding="utf-8")
    reply = get(site_of(project), **headers)
    check("the start page is drawn", reply.status == 200, reply.body[:300])
    return read(reply.body)


def _about(page) -> tuple[str, str, list[str], set[str], str]:
    """What the page is about: the top bar's scenario, the head, the chosen
    card, where the board leads and the Launches card's span."""
    chosen = [i.attrs["value"] for i in page.one("div", "opts").all("input") if "checked" in i.attrs]
    return (page.one("span", "crumb").all("span", "mono")[-1].text, page.one("h1").text, chosen,
            {a.attrs["href"].split("/")[-1].split("#")[0] for a in page.one("section", id="board").all("a")
             if "/report/" in (a.attrs.get("href") or "")},
            page.one("section", id="spread").text)


@pytest.mark.parametrize("ran", [None, "coldStart", "feedScroll"])
def test_a_check_that_ended_done_keeps_the_page_on_its_scenario(project, ran):
    """Right after a check of a scenario ends, the page is about that
    scenario: the top bar, the head, the chosen card, the board and the
    Launches card are its own, and its report's board says the run's
    counts. With no such check on show, the page is about the first."""
    page = _two_reported(project, ran)
    crumb, head, chosen, board, spread = _about(page)
    shown = ran or "coldStart"
    check("the top bar and the head name the scenario", crumb == shown and head.startswith(shown), (crumb, head))
    check("its card is the chosen one", chosen == [f"record:{shown}"], chosen)
    check("the board is its report's", board == {shown}, board)
    median = {"coldStart": "median1.2 s", "feedScroll": "median0.9 s"}[shown]
    check("and so is the Launches card", median in spread, spread)
    check("no run has a card of its own: the board says what it found", not page.all("section", id="run-card"))


_ABOUT = {
    "en": ("Config", {
        None: "`echolot.yml` names 2 scenarios. This page is about `coldStart`: the open investigation's, else "
              "the first. The others: `feedScroll`.",
        "feedScroll": "`echolot.yml` names 2 scenarios. This page is about `feedScroll`: the check that just "
                      "ended. The others: `coldStart`."}),
    "ru": ("Конфиг", {
        None: "`echolot.yml` называет 2 сценария. Эта страница — о `coldStart`: это сценарий открытого "
              "расследования, а если его нет, первый. Остальные: `feedScroll`.",
        "feedScroll": "`echolot.yml` называет 2 сценария. Эта страница — о `feedScroll`: это сценарий проверки, "
                      "которая только что закончилась. Остальные: `coldStart`."}),
}


@pytest.mark.parametrize("lang", ["en", "ru"])
@pytest.mark.parametrize("ran", [None, "feedScroll"])
def test_all_settings_names_the_scenario_the_page_is_about(project, ran, lang):
    """The config's sentence under All settings names the scenario the page
    lays itself out on, and why: a check that ended done, else the open
    investigation's, else the first."""
    from tests.test_ui import setting
    page = _two_reported(project, ran, Cookie=f"echolot-lang={lang}")
    label, said = _ABOUT[lang]
    config = setting(page, label)
    words = re.sub(r"\s+", " ", config.all("p")[0].text).strip()
    expected = re.sub(r"`([^`]*)`", r"\1", said[ran])
    check("the sentence names the page's scenario, and why", words == expected, words)
    check("the top bar names the same one", page.one("span", "crumb").all("span", "mono")[-1].text
          == (ran or "coldStart"))


def test_an_open_investigation_keeps_the_page_off_a_finished_check_of_another_scenario(project):
    page = _two_reported(project, "feedScroll", hunt=True)
    check("the investigation's scenario", page.one("span", "crumb").all("span", "mono")[-1].text == "coldStart")
    from tests.test_ui import setting
    words = setting(page, "Config").text
    check("and All settings says so", "This page is about coldStart: the open investigation's" in words, words)


@pytest.mark.parametrize("lang", ["en", "ru"])
def test_the_card_of_a_run_names_its_scenario_among_several(project, lang):
    """A run that did not end done leaves the page where it was, and its
    card says which scenario it ran."""
    page = _two_reported(project, "feedScroll", end="stopped", Cookie=f"echolot-lang={lang}")
    title = page.one("section", id="run-card").one("h2")
    check("the page stays on the first", page.one("span", "crumb").all("span", "mono")[-1].text == "coldStart")
    check("the run's card names its scenario", title.one("code").text == "feedScroll"
          and title.text == {"en": "Steps of feedScroll", "ru": "Шаги сценария feedScroll"}[lang], title.text)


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


def _slower_within(project: Project) -> ui.Site:
    """A check whose launch, 400 ms, is within its limit of 5 s and slower
    than the report before it, 170 ms: the head says the change, and the
    figures the time with its pill."""
    project.ready().traces().report(data=known(budget=5000.0, duration=170.0))
    site, _ = serving(project, window=400.0, budget=5000.0)
    press(site, fields={"what": "record:coldStart"})
    return site


def _site(project: Project, adb, state: str) -> ui.Site:
    if state == dash.SETUP:
        return site_of(project.app())
    if state == dash.PC_FAILED:
        return site_of(project.ready().doctor(failed=("frame_jank",)))
    if state == dash.NO_PHONE:
        adb.listing = ""
        return site_of(project.ready())
    if state == dash.NO_APP:
        return site_of(project.app(profileable=False).config().agents().doctor())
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
    dash.NO_APP: ("dash.head.no_app", "dash.primary.check"),
    dash.READY: ("dash.head.ready", "dash.primary.check"),
    dash.RECORDING: ("dash.head.recording", "dash.primary.stop"),
    dash.REC_FAILED: ("dash.head.rec_failed_at", "dash.primary.check_again"),
    dash.REPORT_OK: ("dash.head.took", "dash.primary.check_again"),
    dash.REGRESS: ("dash.head.took", "dash.primary.dig"),
    dash.HUNTING: ("dash.head.hunting", "dash.primary.stop"),
    # The agent's answer of a project with no phone: nothing to check again,
    # so no button in the head at all, not one that is off.
    dash.ANSWER: ("dash.head.answer", None),
}
# The press that sets echolot up is a word alone; every other has its icon.
NO_ICON = {"dash.primary.setup"}
# What takes the focus at Tab: a link, a control that is not off, or one given a place in the order.
FOCUSABLE = ("a", "button", "input", "select", "textarea", "summary")


def _focusable(node) -> bool:
    if node.attrs.get("tabindex") not in (None, "-1"):
        return True
    if node.tag == "a":
        return "href" in node.attrs
    return node.tag in FOCUSABLE and "disabled" not in node.attrs and node.attrs.get("type") != "hidden"


def _figure(dd) -> str:
    """A figure as it reads, without the pill beside it."""
    pill = dd.all("span", "st")
    return dd.text.removesuffix(pill[0].text) if pill else dd.text


@pytest.mark.parametrize("state", list(HEADS))
def test_the_head_says_the_state_in_one_line_with_one_primary_button_after_the_skip_link(project, adb, state):
    site = _site(project, adb, state)
    reply = get(site)
    check("the start page is drawn", reply.status == 200, reply.body[:300])
    page = read(reply.body)
    head, said = HEADS[state]
    with i18n.use("en"):
        label = i18n.t(said) if said else None
        if head == "dash.head.took":
            # The time as the report's own head says it: over the limit no
            # figure says it.
            took = read(get(site, "report").body).one("h1").one("span", "pg-num").text
            words = i18n.t(head, what="coldStart", took=took)
        else:
            words = i18n.t(head)
    check("the page is in the state", page.one("div", "dash").attrs["data-state"] == state,
          page.one("div", "dash").attrs)
    check("the headline is the state's, in one line", page.one("h1").text == words and "\n" not in page.one("h1").text,
          page.one("h1").text)
    if head == "dash.head.took":
        check("the headline holds the report's time, in its unit", took.split(" ")[-1] in ("s", "ms")
              and took in page.one("h1").text, (took, page.one("h1").text))
    if head == "dash.head.took":
        # The head's time, the figures and the Launches card's key: one
        # unit, the limit's, and one precision ("1.2 s" beside "2.0 s",
        # "under 0.1 s"). Its cells too, or one digit more where two would
        # read alike (#1522), the median still the head's (#1779):
        # "1.18 · 1.2 · 1.26 s".
        def form(x: str) -> tuple[str, int]:
            return x.split(" ")[-1], len(x.split(" ")[-2].partition(".")[2])

        times = [page.one("h1").text.rsplit(" — ", 1)[-1]] + [
            x for x in (_figure(dd) for dd in page.one("dl", "dash-kpis").all("dd")[:2]) if " " in x] + [
            b.text for ul in page.all("ul", "ln-key") for b in ul.all("b")]
        cells = [b.text for ul in page.all("ul", "ln-cells") for b in ul.all("b")]
        forms = {form(x) for x in times}
        check("every time on the page in one unit and to one precision", len(forms) == 1, times)
        unit, digits = forms.pop()
        edges = {form(x) for x in cells[::2]}
        check("the cells in that unit: the median to its digits, the fastest and the slowest to them or one more "
              "where two would read alike",
              form(cells[1]) == (unit, digits) and edges <= {(unit, digits), (unit, digits + 1)} and len(edges) <= 1
              and (edges == {(unit, digits)} or len(set(cells)) == len(cells)), (times, cells))
    crumb = [n.text for n in page.one("span", "crumb").all("span", "mono") + page.one("span", "crumb").all("b")]
    sub = page.all("p", "dash-sub")
    check("the line under the headline does not say the crumb again",
          not sub or not any(c and c in sub[0].text for c in crumb), (crumb, sub and sub[0].text))
    figures = [_figure(dd) for dl in page.all("dl", "dash-kpis") for dd in dl.all("dd")]
    # The line under the headline and the line under each card's title.
    metas = sub + [p for card in page.all("div", "dash-card") for p in card.all("p")
                   if any(c.endswith("-sub") for c in (p.attrs.get("class") or "").split())]
    check("nor does it, or a card's line under its title, say a figure the row says", not [
        (f, p.text) for p in metas for f in figures[1:] if re.search(rf"(?<![\d.]){re.escape(f)}(?![\d.%])", p.text)],
        (figures, [p.text for p in metas]))
    primary = [n for n in page.walk() if "primary" in (n.attrs.get("class") or "").split()]
    skips = [n for n in page.walk() if n.attrs.get("class") == "skip"]
    if said is None:
        check("no button in the head, and no link to one", primary == [] and skips == []
              and not page.one("div", "dash-head").all("button"), [(n.tag, n.text) for n in primary + skips])
        return
    actions = [n for n in page.one("div", "dash-head").walk() if n.tag == "button" or "btn" in (
        n.attrs.get("class") or "").split()]
    check("one press in the head, no second one beside it", len(actions) == 1, [(n.tag, n.text) for n in actions])
    check("one primary button, in the head, the state's", len(primary) == 1 and primary[0].text == label
          and primary[0] in page.one("div", "dash-head").walk(), [(n.tag, n.text) for n in primary])
    kids = [k for k in primary[0].kids if not isinstance(k, str) or k.strip()]
    icon = bool(kids) and getattr(kids[0], "tag", None) == "svg"
    check("with its icon before its label, or none on the press that sets echolot up", icon != (said in NO_ICON), kids)
    if "disabled" in primary[0].attrs:
        check("no link leads to a button that is off", skips == [], [n.attrs for n in skips])
        return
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
    check("there is no Check card to press (#1504), and nothing says echolot is not set up",
          not page.all("section", id="check") and "is not set up" not in page.text, page.text)
    primary = [n for n in page.walk() if "primary" in (n.attrs.get("class") or "").split()]
    check("the press reads the project anew", len(primary) == 1 and primary[0].tag == "a"
          and primary[0].text == again and primary[0].attrs["href"].endswith("/anew"),
          [(n.tag, n.text, n.attrs) for n in primary])


@pytest.mark.parametrize("state", [dash.REPORT_OK, dash.REGRESS])
def test_the_head_s_figures_name_what_was_measured_and_read_as_the_verdict_says_them(project, adb, state):
    """The launch and its limit, over the board, read as the report's
    verdict says them: one number reads the same in both places. Within the
    limit and over it the head says the time and how it stands to the
    limit, and the limit leads the figures: none says the time again
    (#1807). The board's foot leaves the sentence to the head (#1516)."""
    site = _site(project, adb, state)
    page = read(get(site).body)
    figures = page.one("dl", "dash-kpis")
    named = [dt.text for dt in figures.all("dt")]
    said = [_figure(dd) for dd in figures.all("dd")]
    verdict = read(get(site, "report").body).one("main").text
    check("the board's foot does not say the sentence again",
          not page.one("section", id="board").all("div", "bd-made"), page.one("section", id="board").text)
    took = page.one("h1").text.rpartition(" — ")[2]
    check("the limit leads the figures, and none says the launch's time", named[0] == "limit"
          and "launch" not in named and took not in said, (named, said, took))
    said = [took, said[0]]
    check("said as the verdict says them", all(f" {x}" in verdict for x in said[:2]), (said, verdict))


@pytest.mark.parametrize("lang, head, limit", [("en", "412 ms", "500 ms"), ("ru", "412 мс", "500 мс")])
def test_within_its_limit_the_launch_s_time_is_said_once(project, lang, head, limit):
    """#1807: within the limit, the head said "coldStart — 0,4 с" and the
    figures under it "0,4 с запуск · В пределах лимита" again. The head says
    the time in every state it says it in, and the figures keep the limit,
    the checks and the launches."""
    project.ready().traces().report(data=plain.annotate(make([entry("gc_pressure", [])], duration=412.0,
                                                             budget=500.0)))
    page = read(get(site_of(project), Cookie=f"echolot-lang={lang}").body)
    check("the page is report_ok", page.one("div", "dash").attrs["data-state"] == dash.REPORT_OK)
    said = page.one("h1").text.replace("\u00a0", " ")
    check("the head says the time", said.endswith(f" — {head}"), said)
    figures = page.one("dl", "dash-kpis")
    text = figures.text.replace("\u00a0", " ")
    check("the figures do not say it again, nor its pill", head not in text and not figures.all("span", "st")
          and len(figures.all("div", "dash-kpi")) == 3, text)
    check("and keep the limit", _figure(figures.all("dd")[0]).replace("\u00a0", " ") == limit, text)


def _launched(project: Project, low: float, mid: float, high: float, level_budget: float = 2000.0) -> ui.Site:
    """A report of three launches, the fastest, the median and the slowest,
    with how the main thread spent the median launch."""
    rep = make([entry("gc_pressure", [])], duration=mid, budget=level_budget)
    rep["window"] |= {"duration_ms_min": low, "duration_ms_max": high,
                      "main_thread": {"on_cpu": 920.0, "sleeping": 190.0, "waiting_for_cpu": 11.0, "window_ms": mid}}
    return site_of(project.ready().traces().report(data=plain.annotate(rep)))


def _seconds(said: str) -> tuple[float, str, int]:
    """A time as a cell says it: its value in ms, its unit and its digits."""
    number, unit = said.split(" ")
    digits = len(number.split(".")[1]) if "." in number else 0
    return float(number) * (1000 if unit == "s" else 1), unit, digits


@pytest.mark.parametrize("low, mid, high", [(1020.0, 1210.0, 1480.0), (1020.0, 1210.0, 1250.0)],
                         ids=["apart", "two that read alike"])
def test_report_ok_has_the_launches_card_in_the_head_s_unit(project, low, mid, high):
    """The Launches card beside the checks (#1505): the report's fastest,
    median and slowest launch in three cells, in the unit and with the
    digits of the head's time, so the one median reads one way on the page;
    where two would then read alike, the fastest and the slowest to one
    digit more, so the spread stays (#1522), and the median as the head
    says it (#1779); and how the main thread spent the window, with
    its key in the head's unit and digits (#1506)."""
    page = read(get(_launched(project, low, mid, high)).body)
    check("the page is report_ok", page.one("div", "dash").attrs["data-state"] == dash.REPORT_OK)
    card = page.one("section", id="spread")
    check("the card stands in the right column, as Launches, with no line the figures say (#1506)",
          card.one("h2").text == "Launches" and not card.all("p", "ln-sub"), card.text)
    cells = card.all("li", "ln-c")
    words = [c.one("span").text for c in cells]
    said = [c.one("b").text for c in cells]
    check("three cells, the median marked", words == ["fastest", "median", "slowest"]
          and "ln-md" in cells[1].attrs["class"], (words, [c.attrs for c in cells]))
    head = page.one("h1").text.rpartition(" — ")[2]
    got = [_seconds(x) for x in said]
    _, unit, digits = _seconds(head)
    scale = 1000 if unit == "s" else 1
    check("the median in the card is the head's, as written (#1779)", said[1] == head, (said, head))
    if len({f"{v / scale:.{digits}f}" for v in (low, mid, high)}) < 3:
        check("two would read alike at the head's digits: the fastest and the slowest to one more, all apart",
              len(set(said)) == 3, (said, head))
        edges = digits + 1
    else:
        edges = digits
    places = (edges, digits, edges)
    check("the figures are the report's min, median and max",
          all(abs(v - want) <= 0.5 * 10 ** -d * scale + 1e-9
              for (v, _, _), want, d in zip(got, (low, mid, high), places, strict=True)), (said, head))
    check("written in the head's unit, each to its precision",
          [(u, d) for _, u, d in got] == [(unit, d) for d in places], (said, head))
    key = [li.text for li in card.one("ul", "ln-key").all("li")]
    check("the main thread's bar, with its key in the head's unit and digits",
          card.one("div", "ln-bar").attrs["role"] == "img" and len(card.one("div", "ln-bar").all("i")) == 3
          and key == ["working 0.9 s", "asleep or idle 0.2 s", "waiting for a free core under 0.1 s"], key)
    check("and the stepper stays in the Check card", page.one("form", id="check-form").one("input", id="launches")
          is not None)


@pytest.mark.parametrize("low, mid, high, limit", [(690.0, 712.0, 740.0, 500.0), (1415.0, 1421.0, 1438.0, 2000.0)],
                         ids=["under a second", "seconds"])
def test_the_launches_card_says_the_median_as_the_head_does(project, low, mid, high, limit):
    """#1779: the head's time is the median launch, and the card's median
    cell says it with the head's digits, though the fastest and the slowest
    beside it take one more to stay apart (#1522)."""
    page = read(get(_launched(project, low, mid, high, limit)).body)
    head = page.one("h1").text.rpartition(" — ")[2]
    said = [b.text for b in page.one("section", id="spread").one("ul", "ln-cells").all("b")]
    check("the median cell is the head's time, as written", said[1] == head, (said, head))
    check("the three cells read apart", len(set(said)) == 3, said)


def test_regress_has_the_launches_card_too(project):
    page = read(get(site_of(project.ready().traces().report())).body)
    check("the page is regress", page.one("div", "dash").attrs["data-state"] == dash.REGRESS)
    card = [c for c in page.all("div", "dash-card") if c.attrs.get("data-card") == "launches"]
    check("with the Launches card", len(card) == 1 and card[0].one("section", id="spread") is not None,
          [c.attrs for c in page.all("div", "dash-card")])


def test_a_report_of_one_launch_without_its_main_thread_has_no_launches_card(project):
    """Nothing to set side by side and no bar to draw: the card is left out."""
    rep = plain.annotate(make([entry("gc_pressure", [])], duration=1200.0, budget=2000.0, runs=1))
    page = read(get(site_of(project.ready().traces().report(data=rep))).body)
    check("the page is report_ok", page.one("div", "dash").attrs["data-state"] == dash.REPORT_OK)
    check("and has no Launches card", not [c for c in page.all("div", "dash-card")
                                           if c.attrs.get("data-card") == "launches"])


def test_the_key_s_times_read_as_the_head_s():
    """The key of the main thread says its times in the head's unit and to
    its digits, one precision on the page; without a head's time, in the
    unit `plain` says the largest in, seconds to a tenth. A time above zero
    that would read as none is under the least step (#1506)."""
    with i18n.use("en"):
        check("ms", kit.one_unit([60.0, 8.0, 0.4]) == ["60 ms", "8 ms", "under 1 ms"])
        check("s", kit.one_unit([920.0, 190.0, 11.0]) == ["0.9 s", "0.2 s", "under 0.1 s"])
        check("as the head", kit.one_unit([920.0, 3.0], "1.21 s") == ["0.92 s", "under 0.01 s"])
        check("as the head, in ms", kit.one_unit([420.0, 0.2], "480 ms") == ["420 ms", "under 1 ms"])
    with i18n.use("ru"):
        check("in the page's language", kit.one_unit([920.0, 11.0], "1.2 s") == ["0,9\xa0с", "меньше 0,1\xa0с"])


@pytest.mark.parametrize("dark", [False, True], ids=["light", "dark"])
@pytest.mark.parametrize("high", [1480.0, 9000.0], ids=["three states", "four states"])
def test_the_launches_card_ends_level_with_the_column_beside_it_and_its_states_step_from_dark_to_light(
        project, tmp_path, dark, high):
    """At 1440 the Launches card and the card beside it end together where
    the columns' own ends are at most 64 px apart, the shorter card growing
    (#1505), and each keeps its own height where they are further apart
    (#1520); the main thread's states are one neutral scale, darkest first
    in the bar and in its key alike, and none is the blue of a run under
    way."""
    chrome_at = browser.find()
    if chrome_at is None:
        pytest.skip("no Chrome here to run the page")
    page = tmp_path / "start.html"
    site = _launched(project, 1020.0, 1210.0, high)
    if high > 5000:
        rep = make([entry("gc_pressure", [])], duration=1210.0, budget=2000.0)
        rep["window"] |= {"duration_ms_min": 1020.0, "duration_ms_max": high, "main_thread": {
            "on_cpu": 400.0, "sleeping": 300.0, "waiting_for_cpu": 200.0, "in_kernel": 100.0, "window_ms": 1210.0}}
        project.report(data=plain.annotate(rep))
    page.write_text(get(site).body, encoding="utf-8")
    chrome = browser.Chrome(chrome_at)
    try:
        tab = chrome.page(1440, 900, reduce=True, dark=dark)
        tab.goto(page.as_uri())
        cols = _columns(tab)
        check("the columns end level where their own ends are near, and apart where they are not",
              cols["level"] == (cols["gap"] <= NEAR) and _level(cols) == cols["level"], cols)
        # A mixed colour is computed as `color(srgb r g b)`, each of 0 to 1.
        lum = ("c => { const bg = getComputedStyle(c).backgroundColor, k = bg.startsWith('color(') ? 255 : 1;"
               " const [r, g, b] = bg.replace(/^color\\(srgb/, '').match(/[\\d.]+/g).map(x => Number(x) * k);"
               " return Math.round(0.2126 * r + 0.7152 * g + 0.0722 * b); }")
        bar = tab.eval(f"[...document.querySelectorAll('.ln-bar i')].map({lum})")
        key = tab.eval(f"[...document.querySelectorAll('.ln-key .ln-sw')].map({lum})")
        blue = tab.eval("getComputedStyle(document.documentElement).getPropertyValue('--blue').trim()")
        colours = tab.eval("[...document.querySelectorAll('.ln-bar i, .ln-key .ln-sw')]"
                           ".map(c => getComputedStyle(c).backgroundColor)")
        steps = bar if dark else [-x for x in bar]
        check("the bar's states step from the strongest ink to the track", len(bar) >= 3
              and all(a > b + 10 for a, b in zip(steps, steps[1:], strict=False)), bar)
        check("in the same order in the key", key == bar, (key, bar))
        check("and none of them is blue", blue and all(c.replace(" ", "") != blue for c in colours), (colours, blue))
    finally:
        chrome.close()


# How far apart the two columns' own ends may be and still end level (#1520).
NEAR = 64

# The columns of the start page once the page's script has measured them
# (a resize is measured in the frame after it, so three frames on):
# whether the grid is `level`, how far apart the columns' own ends are (the
# cards at their own heights), where each column's last card ends, and how
# tall the Launches card is against what it holds.
COLUMNS = """(async () => {
  for (let i = 0; i < 3; i++) await new Promise(r => requestAnimationFrame(r));
  const grid = document.querySelector('.dash-cols'), cols = [...grid.querySelectorAll(':scope > .dash-col')];
  const level = grid.classList.contains('level');
  grid.classList.remove('level');
  const own = cols.map(c => c.getBoundingClientRect().height);
  grid.classList.toggle('level', level);
  const card = document.querySelector('[data-card=launches]'), s = getComputedStyle(card);
  return {level, gap: Math.round(Math.abs(own[0] - own[1])),
          ends: cols.map(c => Math.round(c.lastElementChild.getBoundingClientRect().bottom)),
          card: Math.round(card.getBoundingClientRect().height),
          holds: Math.round(card.firstElementChild.getBoundingClientRect().height
                            + parseFloat(s.paddingTop) + parseFloat(s.paddingBottom)
                            + parseFloat(s.borderTopWidth) + parseFloat(s.borderBottomWidth))};
})()"""

# The other column made to end `px` below the Launches column, as a longer
# report, a warning or the board makes it: the last card of whichever
# column ends short of that grows.
TALLER = """(px => {
  const cols = [...document.querySelectorAll('.dash-cols > .dash-col')];
  const ln = cols.find(c => c.querySelector('[data-card=launches]')), other = cols.find(c => c !== ln);
  document.querySelector('.dash-cols').classList.remove('level');
  const short = other.getBoundingClientRect().height - ln.getBoundingClientRect().height - px;
  const last = (short < 0 ? other : ln).lastElementChild;
  last.style.minHeight = (last.getBoundingClientRect().height + Math.abs(short)) + 'px';
})"""


def _columns(tab) -> dict:
    return tab.eval(COLUMNS)


def _level(cols: dict) -> bool:
    """Whether the two columns' last cards end within a pixel of each other."""
    return len(cols["ends"]) == 2 and abs(cols["ends"][0] - cols["ends"][1]) <= 1


# A second policy beside the page's own: a browser enforces both, so the
# page's script does not run, as with script off, while DevTools still reads it
NO_SCRIPT = '<meta http-equiv="Content-Security-Policy" content="script-src \'none\'">\n'


def _start_page(project, tmp_path, *, script: bool = True):
    """The start page of a report of three launches as a file, with its
    script, or with a policy that keeps it from running."""
    body = get(_launched(project, 1020.0, 1210.0, 1480.0)).body
    if not script:
        assert '<meta charset="utf-8">\n' in body, body[:300]
        body = body.replace('<meta charset="utf-8">\n', '<meta charset="utf-8">\n' + NO_SCRIPT, 1)
    page = tmp_path / "start.html"
    page.write_text(body, encoding="utf-8")
    return page


@pytest.mark.parametrize("script", [True, False], ids=["script", "no script"])
def test_a_side_card_far_shorter_than_the_column_beside_it_keeps_its_own_height(project, tmp_path, script):
    """At 1280, where the main column ends far below the Launches card, as
    the board makes it, the card is as tall as what it holds and its column
    ends there: stretched, it would be mostly empty (#1520)."""
    chrome_at = browser.find()
    if chrome_at is None:
        pytest.skip("no Chrome here to run the page")
    chrome = browser.Chrome(chrome_at)
    try:
        tab = chrome.page(1280, 900, reduce=True)
        tab.goto(_start_page(project, tmp_path, script=script).as_uri())
        tab.eval(f"{TALLER}(400)")
        cols = _columns(tab)
        check("the columns' own ends are far apart, and the grid is not level", cols["gap"] >= 390
              and not cols["level"] and not _level(cols), cols)
        check("the Launches card is no taller than what it holds", cols["card"] <= cols["holds"] + 1, cols)
    finally:
        chrome.close()


@pytest.mark.parametrize("script", [True, False], ids=["script", "no script"])
def test_columns_whose_ends_are_near_end_level(project, tmp_path, script):
    """At 1280, where the columns' own ends are 40 px apart, the shorter
    column's last card grows and the two end level; at 64 px apart too.
    With script off nothing measures them, and each card keeps its own
    height (#1520)."""
    chrome_at = browser.find()
    if chrome_at is None:
        pytest.skip("no Chrome here to run the page")
    chrome = browser.Chrome(chrome_at)
    try:
        tab = chrome.page(1280, 900, reduce=True)
        tab.goto(_start_page(project, tmp_path, script=script).as_uri())
        for px in (40, NEAR):
            tab.eval(f"{TALLER}({px})")
            cols = _columns(tab)
            check(f"{px} px apart", abs(cols["gap"] - px) <= 1, cols)
            check("with script the two end level; without it each keeps its own height",
                  cols["level"] == script and _level(cols) == script, cols)
    finally:
        chrome.close()


@pytest.mark.parametrize("dark", [False, True], ids=["light", "dark"])
def test_the_launches_cells_keep_their_own_height_beside_a_taller_card(project, tmp_path, dark):
    """At 1280, where the card beside it is the taller by as much as still
    ends level, the Launches card grows to end level with it, and its cells
    do not: each is as tall as its label and its figure need, the figure
    right under the label (#1518)."""
    chrome_at = browser.find()
    if chrome_at is None:
        pytest.skip("no Chrome here to run the page")
    chrome = browser.Chrome(chrome_at)
    try:
        tab = chrome.page(1280, 900, reduce=True, dark=dark)
        tab.goto(_start_page(project, tmp_path).as_uri())
        tab.eval(f"{TALLER}({NEAR})")
        cols = _columns(tab)
        check("the columns still end level", cols["level"] and _level(cols), cols)
        cells = tab.eval("[...document.querySelectorAll('.ln-c')].map(c => { const s = getComputedStyle(c),"
                         " a = c.querySelector('span').getBoundingClientRect(),"
                         " b = c.querySelector('b').getBoundingClientRect();"
                         " const need = a.height + b.height + parseFloat(s.paddingTop) + parseFloat(s.paddingBottom);"
                         " return [Math.round(c.getBoundingClientRect().height),"
                         " Math.round(Math.max(need + 8, parseFloat(s.minHeight))), Math.round(b.top - a.bottom)]; })")
        check("three cells", len(cells) == 3, cells)
        check("each no taller than its label and figure need", all(h <= need + 1 for h, need, _ in cells), cells)
        check("and the figure right under its label", all(gap <= 12 for *_, gap in cells), cells)
    finally:
        chrome.close()


@pytest.mark.parametrize("width", [390, 1440])
def test_a_figures_pill_never_runs_into_the_figure_beside_it(project, tmp_path, width):
    """The pill beside the report's time says the verdict's words, which in
    Russian ("В пределах лимита") are longer than the cell of a figure at
    390: it goes under the time rather than over the limit (#1506). The
    time has a figure where the head says the change, not the time."""
    chrome_at = browser.find()
    if chrome_at is None:
        pytest.skip("no Chrome here to run the page")
    page = tmp_path / "start.html"
    page.write_text(get(_slower_within(project), Cookie="echolot-lang=ru").body, encoding="utf-8")
    chrome = browser.Chrome(chrome_at)
    try:
        tab = chrome.page(width, 900, reduce=True)
        tab.goto(page.as_uri())
        boxes = tab.eval("[...document.querySelectorAll('.dash-kpi')].map(k => [k.querySelector('dd > .st'), k]"
                         ".map(n => n && n.getBoundingClientRect()).map(r => r && [r.left, r.top, r.right, r.bottom]))")
        pill = next(p for p, _ in boxes if p)
        cell = next(c for p, c in boxes if p)
        others = [c for p, c in boxes if not p]
        check("the pill stays in its own figure's cell", cell[0] - 1 <= pill[0] and pill[2] <= cell[2] + 1, (pill, cell))
        check("and runs into no other figure", not [c for c in others if pill[0] < c[2] and c[0] < pill[2]
                                                     and pill[1] < c[3] and c[1] < pill[3]], (pill, others))
    finally:
        chrome.close()


def test_a_warning_s_code_sits_tight_in_its_parentheses(project, tmp_path):
    """The board's warning of a missed end anchor names the marker in code:
    on the callout's ground the code's chip would read as spaces, "ends (
    app_marker ) in", so it is the mono alone, tight to "(" and ")"."""
    from tests.test_report_page import missed_report
    chrome_at = browser.find()
    if chrome_at is None:
        pytest.skip("no Chrome here to run the page")
    page = tmp_path / "start.html"
    page.write_text(get(site_of(project.ready().traces().report(data=missed_report()))).body, encoding="utf-8")
    chrome = browser.Chrome(chrome_at)
    try:
        tab = chrome.page(1280, 900, reduce=True)
        tab.goto(page.as_uri())
        code = tab.eval("(c => { const s = getComputedStyle(c); return [c.textContent, c.previousSibling.textContent.slice(-1),"
                        " c.nextSibling.textContent[0], s.paddingLeft, s.paddingRight, s.backgroundColor]; })"
                        "(document.querySelector('.bd-warn .callout code'))")
        check("the marker, between its parentheses", code[:3] == ["app_marker", "(", ")"], code)
        check("with no chip's padding or ground to read as spaces", code[3:] == ["0px", "0px", "rgba(0, 0, 0, 0)"], code)
    finally:
        chrome.close()


# Each figure of the head's row: its time's pill (on lines of its own, as
# many as the browser drew), where its label's line ends, where its figure
# starts, and how far below the figure the pill stands.
KPIS = """[...document.querySelectorAll('.dash-kpi')].map(k => {
  const dd = k.querySelector('dd'), dt = k.querySelector('dt'), st = dd.querySelector('.st');
  const lines = el => { const tops = new Set(), walk = document.createTreeWalker(el, NodeFilter.SHOW_TEXT);
    for (let n = walk.nextNode(); n; n = walk.nextNode()) { const r = document.createRange(); r.selectNodeContents(n);
      for (const x of r.getClientRects()) if (x.width > 0) tops.add(Math.round(x.top)); }
    return tops.size; };
  const fig = document.createRange(); fig.selectNodeContents(dd.firstChild);
  const f = fig.getBoundingClientRect(), r = dt.getBoundingClientRect();
  return {label: dt.textContent, label_lines: lines(dt), base: Math.round(r.bottom), top: Math.round(f.top),
          pill: st ? st.textContent : null, pill_lines: st ? lines(st) : 0,
          under: st ? st.getBoundingClientRect().top >= f.bottom - 1 : null};
})"""


@pytest.mark.parametrize("lang", ["en", "ru"])
@pytest.mark.parametrize("width", [1280, 390])
def test_the_figures_keep_their_lines_whatever_the_pill_says(project, tmp_path, lang, width):
    """Under a head on the change, within the limit, in English and in
    Russian, the time's pill stands on a line of its own under the time, in
    one line; there, and within the limit and over it, where the head says
    the time and no figure has a pill, the figures of a row share their top
    line and their labels one baseline: "В пределах лимита" beside "1,9 с"
    wrapped under it and pushed "запуск" down (#1543)."""
    chrome_at = browser.find()
    if chrome_at is None:
        pytest.skip("no Chrome here to run the page")
    chrome = browser.Chrome(chrome_at)
    try:
        for state, made in (("slower", _slower_within), ("within", lambda p: site_of(_within(p))),
                            ("over", lambda p: site_of(p.ready().traces().report()))):
            root = tmp_path / state
            root.mkdir()
            page = root / "start.html"
            page.write_text(get(made(Project(root)), Cookie=f"echolot-lang={lang}").body, encoding="utf-8")
            tab = chrome.page(width, 900, reduce=True)
            tab.goto(page.as_uri())
            kpis = tab.eval(KPIS)
            tab.close()
            rows = [kpis[i:i + (4 if width > 760 else 2)] for i in range(0, len(kpis), 4 if width > 760 else 2)]
            pills = [k for k in kpis if k["pill"]]
            if state == "slower":
                check(f"{state}: the pill under its time, in one line",
                      len(pills) == 1 and pills[0]["under"] and pills[0]["pill_lines"] == 1, pills)
            else:
                check(f"{state}: no figure says the time the head says, nor its pill", not pills, kpis)
            check(f"{state}: no label wraps", all(k["label_lines"] == 1 for k in kpis), kpis)
            check(f"{state}: the figures of a row share their top line, their labels one baseline",
                  all(len({k["top"] for k in row}) == 1 and len({k["base"] for k in row}) == 1 for row in rows), rows)
    finally:
        chrome.close()


@pytest.mark.parametrize("lang", ["en", "ru"])
def test_a_missed_end_anchor_s_head_sets_no_time_against_the_limit(project, lang):
    """Where echolot did not find where the scenario ends, the time is the
    recording's and the verdict did not judge it: the head names the
    recording, as its figure does, and says it was not checked against the
    limit, with no ratio to it. The report's head is the same, with no line
    under it that says again what its callouts say; where a page says the
    verdict's sentence, it says it with no "window" (#1540)."""
    from tests.test_report_page import missed_report
    site = site_of(project.ready().traces().report(data=missed_report()))
    page = read(get(site, Cookie=f"echolot-lang={lang}").body)
    head = page.one("div", "dash-head").text
    words = {"en": ("The recording — 1.9 s", "Not checked against the limit", ("times as long", "of the limit")),
             "ru": ("Запись — 1,9 с", "С лимитом не сравнивалось", ("раза дольше", "% лимита"))}[lang]
    check("the head names the recording and its time", head.startswith(words[0]), head)
    check("and says it was not checked against the limit, with no ratio to it",
          words[1] in head and not any(ratio in head for ratio in words[2]), head)
    sentence = {"en": "echolot could not find where the scenario ends, so it did not judge the time against the "
                      "limit of 0.5 s.",
                "ru": "echolot не нашёл, где заканчивается сценарий, поэтому не сравнивал время с лимитом 0,5 с."}[lang]
    report = read(get(site, "report", Cookie=f"echolot-lang={lang}").body)
    check("the report's head is the same short head, and nothing under its line says the sentence",
          report.one("h1").text == words[0] and sentence[:40] not in report.one("header", "pg-head").text,
          report.one("header", "pg-head").text)
    said = [p.text for p in [*page.one("div", "dash-grid").all("p"), *report.one("main").all("p")]
            if p.text.startswith(sentence[:40])]
    check("where a page says the sentence, it is the verdict's, with no window",
          all(text.startswith(sentence) and not any(w in text.lower() for w in ("window", "окн")) for text in said), said)


@pytest.mark.parametrize("lang, said, never", [
    ("en", "1 check · what needs attention first", "needs you"),
    ("ru", "1 проверка · сначала то, что требует внимания", "ждёт вас"),
])
def test_the_checks_card_says_needs_attention_as_the_figure_above_it_does(project, adb, lang, said, never):
    """#1752: the Checks card's line said "what needs you first" / «сначала
    то, что ждёт вас», under a figure that counts the checks that «требуют
    внимания» (#1687). It says the same words."""
    page = read(get(_site(project, adb, dash.REPORT_OK), Cookie=f"{i18n.COOKIE}={lang}").body)
    line = page.one("section", id="board").one("p", "sc-sub").text
    check("the card's line says needs attention, in the page's language", line == said and never not in line, line)


# --- the Scenarios table ----------------------------------------------------------------------

UNLIMITED = HEAD + """scenarios:
  coldStart:
    window: launch
  feedScroll:
    window: whole
"""


def _made(name: str, duration: float, budget: float | None, minutes: int, whole: bool = False) -> dict:
    """A report of three launches of `name` as `analyze` writes it: when it
    was written and when each recording began, one a minute before the next."""
    data = make([entry("gc_pressure", [])], duration=duration, budget=budget, startup=not whole)
    if whole:
        data["window"]["defined_by"] = "whole"
    now = datetime.now(timezone.utc)
    began = [(now - timedelta(minutes=minutes + 3 - i)).strftime("%Y-%m-%dT%H:%M:%S.000Z") for i in range(3)]
    return {**plain.annotate(data), "scenario": name,
            "generated_at": (now - timedelta(minutes=minutes)).isoformat(timespec="seconds"), "recorded_at": began}


def test_with_no_limit_the_scenarios_table_says_no_time_to_a_limit(project):
    """Two scenarios with a report each and no `budget_ms`, the second
    `window: whole`: no time stands under To the limit, the whole
    recording's length least of all, and each row says when it was
    recorded, as the reports' own words do."""
    project.app().config(UNLIMITED).agents().doctor()
    project.report(".echolot/out/coldStart", _made("coldStart", 700.0, None, 3))
    project.report(".echolot/out/feedScroll", _made("feedScroll", 20000.0, None, 5, whole=True))
    card = read(get(site_of(project)).body).one("section", id="scenarios")
    rows = card.one("table", "sc").one("tbody").all("tr")
    check("both rows, with no time limit", [r.one("span", "st").text for r in rows] == ["No time limit"] * 2,
          [r.text for r in rows])
    heads = [th.text for th in card.one("thead").all("th")]
    cells = [r.one("td", "sc-to").text for r in rows]
    check("no time stands under To the limit", cells == ["—", "—"] and "To the limit" in heads, (heads, cells))
    check("the whole recording's length is not said", "20.0 s" not in card.text and "20 s" not in card.text, card.text)
    check("each row says when it was recorded",
          [r.one("td", "sc-at").text for r in rows] == ["4 minutes ago", "6 minutes ago"], [r.text for r in rows])


def test_with_a_limit_the_scenarios_table_still_says_the_time_to_it(project):
    """The column keeps its bar and the time where a limit is set, beside a
    row with none, which says no time."""
    project.app().config(SEVERAL).agents().doctor()
    project.report(".echolot/out/coldStart", _made("coldStart", 300.0, 500.0, 3))
    project.report(".echolot/out/feedScroll", _made("feedScroll", 900.0, None, 5))
    rows = read(get(site_of(project)).body).one("section", id="scenarios").one("table", "sc").one("tbody").all("tr")
    check("the bar and the time to the limit", "width:60.0%" in rows[0].one("i").attrs["style"]
          and rows[0].one("span", "sc-v").text == "300 ms", rows[0].raw())
    check("and a dash where there is no limit", rows[1].one("td", "sc-to").text == "—"
          and not rows[1].all("span", "sc-bar"), rows[1].raw())


# --- a report from before the config named several scenarios ---------------------------------

def _served(site: ui.Site, page) -> list[tuple[str, int]]:
    """Each link of a page to a report or a comparison of the server, and
    what the server answers it."""
    mine = f"/{site.token}/"
    hrefs = {a.attrs["href"].split("#")[0] for a in page.all("a") if a.attrs.get("href", "").startswith(mine)}
    return [(h, get(site, h[len(mine):]).status) for h in sorted(hrefs)
            if h[len(mine):].split("/")[0] in ("report", "after")]


def test_a_report_from_before_several_scenarios_opens_from_every_link_to_it(project):
    """The config named coldStart alone, and its report and comparison are
    at `.echolot/out/`; a second scenario made it `scenarios:`. The start
    page shows that report as coldStart's, and every address that names it
    opens it: the scenario's report and comparison, and those of the
    scenario the page is about."""
    folder = compared(project.ready().traces())
    project.config(SEVERAL)
    site = site_of(project)
    links = _served(site, read(get(site).body))
    check("the start page links to the report and to its comparison",
          {h.split("/", 2)[2] for h, _ in links} >= {"report/coldStart", "after/coldStart"}, links)
    check("and every one of those links opens", all(status == 200 for _, status in links), links)
    for path in ("report/coldStart", "report"):
        reply = get(site, path)
        check(f"/{path} is that report", reply.status == 200
              and read(reply.body).one("h1").text == "The launch takes 1.42 s", reply.body[:300])
    for path in ("after/coldStart", "after"):
        reply = get(site, path)
        check(f"/{path} is its comparison", reply.status == 200
              and read(reply.body).one("h1").text == "Faster by 0.7 s", reply.body[:300])
    check("the other scenario still has none", get(site, "report/feedScroll").status == 404)
    check("and nothing was moved", (folder / "report.json").is_file() and not (folder / "coldStart").exists())


def test_a_scenario_s_own_report_is_read_before_the_one_from_before(project):
    project.ready().traces().report(data=plain.annotate(make([entry("gc_pressure", [])], duration=1200.0,
                                                             budget=2000.0)))
    project.config(SEVERAL)
    check("the one from before is the scenario's while it has none",
          read(get(site_of(project), "report/coldStart").body).one("h1").text == "The launch takes 1.2 s")
    project.report(".echolot/out/coldStart")
    site = site_of(project)
    for path in ("report/coldStart", "report"):
        reply = get(site, path)
        check(f"/{path} is the scenario's own report", reply.status == 200
              and read(reply.body).one("h1").text == "The launch takes 1.9 s", reply.body[:300])
    links = _served(site, read(get(site).body))
    check("and every link of the start page to it opens", links and all(status == 200 for _, status in links), links)


_STILL = {"en": "coldStart's report is still at `.echolot/out/report.json`",
          "ru": "Отчёт coldStart всё ещё лежит в `.echolot/out/report.json`"}


def _old_note(project: Project, lang: str, within: bool):
    """coldStart's report at `.echolot/out/`, from when the config named it
    alone, and the config now `scenarios:` with feedScroll too: the start
    page in `lang`, and the note on that report as its text reads."""
    project.report(within=within)
    project.config(SEVERAL)
    body = get(site_of(project), Cookie=f"echolot-lang={lang}").body
    with i18n.use(lang):
        words = i18n.t("ready.latest.old", path=".echolot/out/report.json", scenario="coldStart")
    check("the note is a sentence that names the scenario", words.startswith(_STILL[lang]), words)
    said = kit.prose(words)
    check("the page says it once", body.count(said) == 1, body.count(said))
    check("with no name in bold glued before it", "<b>coldStart</b>" not in body)
    return read(body), words.replace("`", "")


@pytest.mark.parametrize("lang", ["en", "ru"])
def test_a_report_from_before_several_scenarios_is_said_once_under_its_row(project, lang):
    """Within its limit the page has the Scenarios card and the board: the
    note is in the card, right under coldStart's row, and not again at the
    foot of the board."""
    page, said = _old_note(project, lang, within=True)
    rows = page.one("table", "sc").all("tr")
    at = [i for i, row in enumerate(rows) if row.attrs.get("data-scenario") == "coldStart"]
    check("right under coldStart's row", at and rows[at[0] + 1].text == said, [r.text for r in rows])
    check("and the board's foot does not say it again", said not in page.one("section", "board").text)


def test_a_report_from_before_several_scenarios_stays_on_the_board_with_no_scenarios_card(project):
    """Over its limit the page has the board and no Scenarios card: the
    board's foot says where the report is."""
    page, said = _old_note(project, "en", within=False)
    check("no Scenarios card", not page.all("section", id="scenarios"))
    check("the board's foot says it", said in page.one("div", "bd-foot").text)


# --- the rail's Report and Comparison with several scenarios ------------------------------------

def _rail(site: ui.Site, path: str = "") -> dict[str, tuple[str | None, bool]]:
    """Report and Comparison on the rail of a page: where each leads, under
    the token, and whether it is the page on show. None for one that is off,
    which says so and has no address."""
    reply = get(site, path)
    check(f"/{path} is drawn", reply.status == 200, reply.body[:300])
    mine = f"/{site.token}/"
    found = {}
    for a in read(reply.body).one("nav", "rail").all("a", "rl"):
        name = a.one("span", "lb").text
        href = a.attrs.get("href")
        check(f"{name} is a link or off, never both", (href is None) == (a.attrs.get("aria-disabled") == "true"),
              a.attrs)
        found[name] = (href[len(mine):] if href is not None else None, "aria-current" in a.attrs)
    return {name: found[name] for name in ("Report", "Comparison")}


def test_with_several_scenarios_the_rail_leads_to_the_report_and_comparison_of_the_page_s_scenario(project):
    """coldStart has a report and its comparison, feedScroll a report alone.
    The rail of every page about coldStart leads to its report and its
    comparison, and that of feedScroll's report to that report, with
    Comparison off."""
    compared(project.ready().traces(), where=".echolot/out/coldStart")
    project.report(".echolot/out/feedScroll")
    project.config(SEVERAL)
    site = site_of(project)
    cold = {"Report": ("report/coldStart", False), "Comparison": ("after/coldStart", False)}
    check("the start page's rail is coldStart's", _rail(site) == cold, _rail(site))
    check("so is the rail of its report, on show", _rail(site, "report/coldStart")
          == {**cold, "Report": ("report/coldStart", True)}, _rail(site, "report/coldStart"))
    check("and of its comparison, on show", _rail(site, "after/coldStart")
          == {**cold, "Comparison": ("after/coldStart", True)}, _rail(site, "after/coldStart"))
    check("feedScroll's report has no comparison beside it", _rail(site, "report/feedScroll")
          == {"Report": ("report/feedScroll", True), "Comparison": (None, False)}, _rail(site, "report/feedScroll"))
    check("and every link of the rail opens", all(get(site, href).status == 200 for href, _ in cold.values()))


def test_the_rail_of_the_start_page_is_the_scenario_s_picked_under_check(project):
    """The cold launch is picked under Check, last of three: its report and
    comparison are on the rail, though the first scenario has none."""
    compared(project.ready().traces(), where=".echolot/out/startupCold")
    project.config(STARTS)
    site = site_of(project)
    check("the cold launch is the one picked", [c[1] for c in _cards(read(get(site).body)) if c[3]] == ["startupCold"])
    check("the rail leads to its report and comparison", _rail(site) == {
        "Report": ("report/startupCold", False), "Comparison": ("after/startupCold", False)}, _rail(site))


def test_with_one_scenario_the_rail_leads_to_report_and_after(project):
    compared(project.ready().traces())
    site = site_of(project)
    for path in ("", "report", "after"):
        check(f"/{path}: the rail as it always was", _rail(site, path) == {
            "Report": ("report", path == "report"), "Comparison": ("after", path == "after")}, _rail(site, path))


@pytest.mark.parametrize("lang", ["en", "ru"])
@pytest.mark.parametrize("loads", [False, True])
def test_readiness_is_not_all_ready_while_the_config_does_not_load(project, lang, loads):
    """Computer, phone and app all pass. With an `echolot.yml` that does not
    parse, the head says to fix the config and the Readiness card beside it
    says the config is in the way, over the same ticks; with one that loads,
    the card is All ready."""
    project.ready()
    if not loads:
        project.config("project: [\n")
    page = read(get(site_of(project), Cookie=f"{i18n.COOKIE}={lang}").body)
    with i18n.use(lang):
        head = i18n.t("dash.head.ready" if loads else "dash.head.fix_config", what="coldStart")
        title = i18n.t("dash.ready.all" if loads else "dash.ready.config")
        everything = i18n.t("dash.ready.all")
    check("the head is the state's", page.one("h1").text.startswith(head), page.one("h1").text)
    ticks = [(li.attrs["data-row"], li.attrs["data-tone"]) for li in page.one("ul", "ready").all("li")]
    check("three ticks, every line green", ticks == [("computer", "green"), ("phone", "green"), ("app", "green")]
          and len(page.one("ul", "ready").all("span", "rd-ok")) == 3, ticks)
    said = page.one("h2", id="ready-h").text
    check("the card's title is the config in the way, or All ready where it loads", said == title, said)
    check("never All ready over a config that does not load", loads or said != everything, said)
