#!/usr/bin/env python3
"""`echolot ui` measures the build on the phone in place of a macrobenchmark
whose build cannot be made here (#1173).

What is pinned here:

  - where the start page offers it: after a macrobenchmark's check that
    ended before the round wrote a trace, and nowhere else;
  - the screen before a press: what leaves `echolot.yml` and what takes its
    place, line for line, what stays, the time limit, where the file as it
    was is kept; a read, which writes nothing;
  - what a press writes: the scenario and the runner Set it up writes for
    echolot's own launches in place of the benchmark's, every other section
    to the byte, the file as it was kept first, and a config that loads;
  - each reason the page leaves the file alone, and a press that changes
    nothing then, or after the file changed, or while a check runs.

Nothing here needs a phone or waits on a timer: adb, `collect` and the
rest are the doubles of `tests/test_ui.py` and `tests/test_ui_check.py`.
"""

from __future__ import annotations

import json
import os
import sys
import time
from pathlib import Path

import pytest
import yaml

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from echolot import own_launch, ui  # noqa: E402
from echolot import project_setup as setup_mod  # noqa: E402
from echolot import scan as scan_mod  # noqa: E402
from echolot.config import LAUNCH as LAUNCH_WINDOW  # noqa: E402
from echolot.config import Config  # noqa: E402
from tests.support import check  # noqa: E402
from tests.test_report_page import read  # noqa: E402
from tests.test_scan_variant_filters import repo as unsigned_repo  # noqa: E402
from tests.test_ui import Adb, Project, get, site_of  # noqa: E402
from tests.test_ui_check import a_run, files, press, serving  # noqa: E402

FAILED = "the scenario command returned 1: FAILURE: Build failed with an exception."


@pytest.fixture(autouse=True)
def quiet(monkeypatch):
    monkeypatch.setenv("ECHOLOT_NO_RECORD", "1")


@pytest.fixture
def adb(monkeypatch):
    return Adb(monkeypatch)


@pytest.fixture
def project(tmp_path, monkeypatch, adb) -> Project:
    monkeypatch.chdir(tmp_path)
    unsigned_repo(tmp_path)
    return Project(tmp_path).agents().doctor()


def benchmark(project: Project, limit: str = "4.5") -> str:
    """The project set up from the page with its macrobenchmark, the way the
    field run's was: the text of the config it wrote."""
    site, _ = serving(project)
    check("set up with the benchmark", press(site, "setup", {"what": "benchmark", "limit": limit}).status == 303)
    return (project.root / "echolot.yml").read_text(encoding="utf-8")


def failed(project: Project) -> ui.Site:
    """A check of the benchmark whose round ended before it wrote a trace:
    its build stopped it on this computer."""
    site, _ = serving(project, fail="collect", says=FAILED, mode="gradle")
    check("the check is started", press(site, fields={}).status == 303)
    return site


def screen(site: ui.Site):
    reply = get(site, "switch")
    check("the screen is drawn", reply.status == 200, reply.body[:300])
    return read(reply.body)


def seen(page) -> str:
    return next(i for i in page.one("form", id="switch-form").all("input") if i.attrs.get("name") == "seen").attrs["value"]


def switch(site: ui.Site, fingerprint: str) -> ui.Reply:
    return press(site, "switch/press", {"seen": fingerprint})


def own_lines(project: Project, limit_ms: int | None) -> str:
    """What Set it up writes for echolot's own launches, with this limit."""
    facts = scan_mod.describe(project.root, devices=False)
    return setup_mod.config_text(setup_mod.draft(facts, own=True), limit_ms)


# --- where it is offered -----------------------------------------------------------------------------

def test_a_macrobenchmark_check_that_wrote_no_trace_offers_the_build_on_the_phone(project):
    benchmark(project)
    site = failed(project)
    page = read(get(site).body)
    offer = page.one("div", id="run-switch")
    more = page.one("div", id="more-switch").text
    check("beside the failure, in plain words, what it does in the drawer its More opens (#1456)",
          "Or measure the build that is on the phone." in offer.text
          and offer.one("a", id="more-switch-at").attrs["href"] == "#more-switch"
          and "nothing is built, signed or installed on this computer" in more
          and "The next screen shows what that changes in echolot.yml before anything does." in more, more)
    go = offer.one("a", id="run-switch-go")
    check("a link to the screen, not a press", go.text == "Measure the build on the phone instead"
          and go.attrs["href"] == f"/{site.token}/switch", go.attrs)
    order = [n.attrs["id"] for n in page.one("main").walk()
             if n.attrs.get("id") in ("run", "run-switch", "check-form")]
    check("after the run's own words, before the button's form", order == ["run", "run-switch", "check-form"], order)
    check("a row of the run's card", "run-switch" in [n.attrs.get("id") for n in page.one("section", id="run-card").walk()])


def test_a_round_that_wrote_traces_offers_nothing(project):
    """Traces written and kept beside the set: the benchmark runs here, and
    what stopped it is not its build."""
    benchmark(project)
    a_run(project, "collect", mode="gradle", launches=None, scenario="startup", end="failed", ago=30)
    kept = project.root / ".echolot" / "traces" / "startup-failed-20261201-101010"
    kept.mkdir(parents=True)
    (kept / "StartupBenchmark_startup_iter000.perfetto-trace").write_bytes(b"x")
    check("no offer", not read(get(site_of(project)).body).all("div", id="run-switch"))
    old = time.time() - 3600
    os.utime(kept, (old, old))
    check("a folder of an earlier round is not this one's", read(get(site_of(project)).body).all("div", id="run-switch"))


def test_a_failed_recording_of_echolot_s_own_launches_offers_nothing(project):
    project.config(own_lines(project, None))
    a_run(project, "collect", end="failed")
    check("nothing to switch to", not read(get(site_of(project)).body).all("div", id="run-switch"))


def test_a_file_the_page_cannot_change_is_not_offered(project):
    benchmark(project)
    site = failed(project)
    (project.root / "local.yml").write_text("runner:\n  mode: gradle\n", encoding="utf-8")
    check("no offer where the page would leave the file alone", not read(get(site).body).all("div", id="run-switch"))


# --- the screen -------------------------------------------------------------------------------------

def test_the_screen_shows_what_leaves_the_file_and_what_comes_and_writes_nothing(project):
    text = benchmark(project)
    site = failed(project)
    before = files(project.root)
    page = screen(site)
    check("what it is", page.one("h1").text == "Measure the build on the phone instead"
          and page.one("p", "lead").text.startswith("echolot opens com.example.app as it is installed on the phone"))
    gone = page.one("pre", id="switch-gone").raw()
    check("the benchmark's scenario and runner leave, as they are in the file", gone.startswith("scenario:\n  name: startup")
          and "\nrunner:\n  mode: gradle\n" in gone and gone.strip("\n") in text, gone)
    comes = page.one("pre", id="switch-comes").raw()
    check("Set it up's lines for echolot's own launches take their place, with the limit", comes.startswith(
        "scenario:\n  name: coldStart\n") and "\n  budget_ms: 4500  # the time limit, 4.5 s" in comes
          and "\nrunner:\n  mode: launch\n" in comes and comes.strip("\n") in own_lines(project, 4500), comes)
    said = page.one("section", aria_labelledby="switch-h").text
    check("what stays, and the limit", "Everything else stays as it is, to the byte: project and instrumentation." in said
          and "The time limit comes along, 4.5 s, in the line the start page changes it in." in said, said)
    check("where the file as it is now is kept, and how to go back", page.one("p", id="switch-kept").text == (
        "The file as it is now is kept first, as .echolot/echolot.macrobenchmark.yml, where git does not see it. To "
        "measure with the macrobenchmark again once its build can be made on this computer, copy that file back over "
        "echolot.yml."))
    form = page.one("form", id="switch-form")
    check("one press, sent to an address of its own, and the way back",
          form.attrs["method"] == "post" and form.attrs["action"] == f"/{site.token}/switch/press"
          and page.one("button", id="switch-go").text == "Measure the build on the phone"
          and "disabled" not in page.one("button", id="switch-go").attrs
          and page.one("a", "btn").attrs["href"] == f"/{site.token}/")
    check("a read writes nothing", files(project.root) == before)


def test_a_read_of_the_press_s_address_is_sent_to_the_screen(project):
    benchmark(project)
    site = failed(project)
    reply = get(site, "switch/press")
    check("sent on, nothing started", reply.status == 303 and dict(reply.headers)["Location"] == f"/{site.token}/switch",
          (reply.status, reply.headers))


# --- a press ----------------------------------------------------------------------------------------

def test_a_press_switches_to_echolot_s_own_launches_and_keeps_the_file_as_it_was(project):
    text = benchmark(project)
    site = failed(project)
    reply = switch(site, seen(screen(site)))
    check("taken, and the browser is sent to the start page", reply.status == 303
          and dict(reply.headers)["Location"] == f"/{site.token}/", (reply.status, reply.body[:300]))
    new = (project.root / "echolot.yml").read_text(encoding="utf-8")
    kept = (project.root / own_launch.BACKUP).read_text(encoding="utf-8")
    check("the file as it was is kept, to the byte", kept == text)
    # `project:` stays as it was, byte for byte: the command that installs
    # the build, which Set it up drafts there, is the person's to add.
    drafted = "".join(line for line in own_lines(project, 4500).splitlines(keepends=True)
                      if not line.startswith("  install: "))
    check("the file is the one Set it up writes for echolot's own launches, with the limit, and its project as it was",
          new == drafted, new)
    cfg = Config.load(project.root / "echolot.yml")
    check("which loads: the launch, opened by echolot, with the limit", cfg.runner.get("mode") == "launch"
          and cfg.scenario_window == LAUNCH_WINDOW and cfg.scenario_budget_ms == 4500 and cfg.scenario_name == "coldStart")
    page = read(get(site).body)
    check("the benchmark's failure is history: it was about a runner that is not there",
          not page.all("div", id="run") and "did not finish" not in page.one("section", id="check").text)
    check("the start page's button is echolot's own launches now", page.one("button", id="check-go").text == "Check the app"
          and "launches" in page.one("p", id="check-hint").text and not page.all("div", id="run-switch"),
          page.one("p", id="check-hint").text)
    note = page.one("div", id="more-first").one("div", "dr-b").text
    check("and before the first check, how the build gets on the phone, signed", note.startswith(
        "Before the first check, com.example.app has to be on the phone") and ":app:installInternalRelease -P" in note,
          note)
    check("the same press again changes nothing, and is answered as the first was", switch(site, seen_of(text)).status == 303
          and (project.root / "echolot.yml").read_text(encoding="utf-8") == new)


def test_a_run_of_a_scenario_the_config_no_longer_measures_so_is_history(project):
    project.config(own_lines(project, None))
    a_run(project, "collect", end="failed")
    check("a run of the scenario as the config measures it is shown", read(get(site_of(project)).body).all("div", id="run"))
    a_run(project, "collect", end="failed", mode="gradle")
    check("one of it in another mode is not", not read(get(site_of(project)).body).all("div", id="run"))
    a_run(project, "collect", end="failed", scenario="startup")
    check("nor one of a scenario the config does not name", not read(get(site_of(project)).body).all("div", id="run"))
    a_run(project, "collect", scenario="startup", mode="gradle")
    check("a run under way is shown whatever it is of", read(get(site_of(project)).body).all("div", id="run"))


def seen_of(text: str) -> str:
    from echolot.files import text_sha256
    return text_sha256(text)


def test_every_other_section_stays_to_the_byte(project):
    """Comments, a section between the two that go, and one after them: only
    the lines that say what to measure and how change."""
    text = benchmark(project, limit="")
    hand = text.replace("\nrunner:\n", "\ndetectors:\n  # a threshold set by hand\n  gc_pressure: {max_events: 15}\n\n"
                                       "# how the benchmark runs\nrunner:\n").replace(
        "instrumentation:\n", "# ours\ninstrumentation:\n") + "\n# the end\n"
    check("the fixture changed", hand != text)
    project.config(hand)
    site = failed(project)
    check("taken", switch(site, seen(screen(site))).status == 303)
    new = (project.root / "echolot.yml").read_text(encoding="utf-8")
    for piece in ("detectors:\n  # a threshold set by hand\n  gc_pressure: {max_events: 15}\n", "# ours\ninstrumentation:\n",
                  "\n# the end\n", text.split("\nscenario:")[0]):
        check(f"kept: {piece[:30]!r}", piece in new, new)
    check("the benchmark's lines and the comment over them are gone", "mode: gradle" not in new
          and "# how the benchmark runs" not in new and "\nrunner:\n  mode: launch\n" in new, new)
    check("no limit was set, and none is", Config.load(project.root / "echolot.yml").scenario_budget_ms is None
          and "\n  # budget_ms: 2000  # a time limit in milliseconds" in new, new)


def test_several_scenarios_go_and_the_checked_one_s_limit_comes_along(project):
    text = benchmark(project, limit="")
    several = text.replace("scenario:\n  name: startup\n", "scenarios:\n  startup:\n").replace(
        "\n  window:", "\n    window:", 1).replace("\n  # budget_ms: 2000", "\n    # budget_ms: 2000", 1)
    several = several.replace("\nrunner:", "  partial:\n    window: launch\n    budget_ms: 3000\n\nrunner:", 1)
    check("the fixture changed", several != text)
    project.config(several)
    check("two scenarios", Config.load(project.root / "echolot.yml").scenarios == ["startup", "partial"],
          Config.load(project.root / "echolot.yml").scenarios)
    site, _ = serving(project, fail="collect", says=FAILED, mode="gradle")
    check("the second is checked", press(site, fields={"what": "record:partial"}).status == 303)
    page = screen(site)
    said = page.one("section", aria_labelledby="switch-h").text
    check("both are named as leaving", "its scenarios startup and partial." in said, said)
    check("the limit of the one checked comes along", "The time limit comes along, 3.0 s" in said, said)
    check("taken", switch(site, seen(page)).status == 303)
    cfg = Config.load(project.root / "echolot.yml")
    check("one scenario now, with that limit", cfg.scenarios == ["coldStart"] and cfg.scenario_budget_ms == 3000)


# --- where the page leaves the file alone -------------------------------------------------------------

def test_a_file_that_changed_after_the_screen_is_left_alone(project):
    benchmark(project)
    site = failed(project)
    fingerprint = seen(screen(site))
    path = project.root / "echolot.yml"
    path.write_text(path.read_text(encoding="utf-8") + "# somebody's line\n", encoding="utf-8")
    before = files(project.root)
    reply = switch(site, fingerprint)
    check("refused in words", reply.status == 409 and "changed after the page showed it" in reply.body
          and "Nothing was changed" in reply.body, (reply.status, reply.body[:300]))
    check("nothing was written", files(project.root) == before and not (project.root / own_launch.BACKUP).exists())


@pytest.mark.parametrize("fields", [{}, {"seen": ""}, {"seen": "x" * 64}, {"seen": "../echolot.yml"}])
def test_a_press_that_names_no_file_it_saw_is_refused(project, fields):
    benchmark(project)
    site = failed(project)
    before = files(project.root)
    reply = press(site, "switch/press", fields)
    check("refused", reply.status == 400 and read(reply.body).one("h1").text == "This press cannot be read", reply.status)
    check("nothing was written", files(project.root) == before)


def test_a_check_under_way_holds_the_press(project):
    benchmark(project)
    site = failed(project)
    fingerprint = seen(screen(site))
    a_run(project, "collect", mode="gradle", launches=None, scenario="startup")
    page = screen(site)
    check("the screen says why, and the button is held", "disabled" in page.one("button", id="switch-go").attrs
          and "Not now: a check is running." in page.one("form", id="switch-form").text)
    before = files(project.root)
    reply = switch(site, fingerprint)
    check("a press that reaches the server is refused", reply.status == 409 and "a check is running" in reply.body
          and files(project.root) == before, reply.status)


def _linked(root: Path) -> None:
    """`echolot.yml` made a link to the file it was."""
    (root / "real.yml").write_text((root / "echolot.yml").read_text(encoding="utf-8"), encoding="utf-8")
    (root / "echolot.yml").unlink()
    (root / "echolot.yml").symlink_to(root / "real.yml")


def _broken(root: Path) -> None:
    """`echolot.yml` with a key no config has: it does not load."""
    path = root / "echolot.yml"
    path.write_text(path.read_text(encoding="utf-8").replace("runner:\n", "runner:\n  iteratons: 3\n", 1),
                    encoding="utf-8")


LEFT = {
    "already echolot's own launches": (lambda p: p.config(own_lines(p, None)), "already has echolot open the app"),
    "local.yml says how to measure": (lambda p: (p.root / "local.yml").write_text(
        "runner:\n  mode: gradle\n", encoding="utf-8"), "local.yml, beside echolot.yml, says what to measure or how"),
    "a section in flow style": (lambda p: p.config(json.dumps(yaml.safe_load((p.root / "echolot.yml").read_text(
        encoding="utf-8")))),
                                "is not written as sections that each start a line"),
    "another app's package": (lambda p: p.config((p.root / "echolot.yml").read_text(encoding="utf-8").replace(
        "  package: com.example.app\n", "  package: com.other.app\n")), "measures com.other.app, and none of the builds"),
    "a link": (lambda p: _linked(p.root), "is a link to another file"),
    "no config": (lambda p: (p.root / "echolot.yml").unlink(), "This project has no echolot.yml"),
    "a config that does not load": (lambda p: _broken(p.root), "does not load, so the page changes nothing in it"),
}


@pytest.mark.parametrize("name", list(LEFT))
def test_where_the_page_leaves_the_file_alone(project, name):
    benchmark(project)
    change, said = LEFT[name]
    change(project)
    site = site_of(project)
    page = screen(site)
    box = page.one("div", id="switch-cannot")
    check("the screen says why, and has no press", said in box.text and not page.all("form", id="switch-form")
          and page.one("a", "btn").attrs["href"] == f"/{site.token}/", box.text)
    before = files(project.root)
    reply = switch(site, "0" * 64)
    check("a press that reaches the server is refused, and changes nothing", reply.status == 409
          and "Nothing was changed" in reply.body and files(project.root) == before, (reply.status, reply.body[:300]))


def test_a_config_under_another_name_is_left_alone(project):
    benchmark(project)
    site = site_of(project)
    (project.root / "other.yml").write_text((project.root / "echolot.yml").read_text(encoding="utf-8"), encoding="utf-8")
    site.config = "other.yml"
    box = screen(site).one("div", id="switch-cannot")
    check("the page changes no file but echolot.yml", "This page reads other.yml, and it changes no file but "
          "echolot.yml." in box.text, box.text)


def test_a_repository_scan_cannot_read_is_left_alone(project):
    from echolot import ready

    def unreadable(root):
        raise OSError("permission denied")
    benchmark(project)
    site = site_of(project, ready.Sources(scan=unreadable, pick_device=lambda serial: "EXAMPLE0001"))
    box = screen(site).one("div", id="switch-cannot")
    check("there is no draft to put in, and the page says why", "echolot could not read this folder" in box.text, box.text)


def test_an_open_investigation_holds_the_press(project):
    benchmark(project)
    site = failed(project)
    fingerprint = seen(screen(site))
    project.hunt(1, "why is it slow", "open", current=True)
    page = screen(site)
    check("held, and said why", "disabled" in page.one("button", id="switch-go").attrs
          and "an investigation is open" in page.one("form", id="switch-form").text)
    before = files(project.root)
    check("a press is refused and changes nothing", switch(site, fingerprint).status == 409
          and files(project.root) == before)


def test_a_file_that_changes_in_the_instant_of_the_press_is_left_alone(project, monkeypatch):
    """Between the last look and the move: the file is replaced while it holds
    what the screen showed, or not at all."""
    benchmark(project)
    site = failed(project)
    fingerprint = seen(screen(site))
    real = own_launch._write_new
    path = project.root / "echolot.yml"

    def meanwhile(target, text, mode_of=None):
        if target == path:
            path.write_text(path.read_text(encoding="utf-8") + "# somebody's line\n", encoding="utf-8")
        return real(target, text, mode_of)
    monkeypatch.setattr(own_launch, "_write_new", meanwhile)
    reply = switch(site, fingerprint)
    check("refused in words", reply.status == 409 and "changed in the instant of the press" in reply.body, reply.status)
    check("the other line stands, and nothing was kept or left beside it",
          path.read_text(encoding="utf-8").endswith("# somebody's line\n") and not (project.root / own_launch.BACKUP).exists()
          and not list(project.root.glob(".echolot.yml.*.tmp")))


def test_a_file_the_system_will_not_write_is_left_as_it_was(project, monkeypatch):
    text = benchmark(project)
    site = failed(project)
    fingerprint = seen(screen(site))
    real = os.replace

    def denied(src, dst):
        if Path(dst).name == "echolot.yml":
            raise PermissionError(13, "Permission denied")
        return real(src, dst)
    monkeypatch.setattr(own_launch.os, "replace", denied)
    reply = switch(site, fingerprint)
    check("said, with the system's reason", reply.status == 500 and "echolot.yml could not be written" in reply.body
          and "Permission denied" in reply.body, (reply.status, reply.body[:300]))
    check("the file is as it was, and no new file is left beside it", (project.root / "echolot.yml").read_text(
        encoding="utf-8") == text and not list(project.root.glob(".echolot.yml.*.tmp")))


def test_sections_the_page_cannot_tell_apart_are_no_rewrite():
    draft = "project:\n  package: a\n\nscenario:\n  name: x\n  window: launch\n\nrunner:\n  mode: launch\n"
    check("a file of flow style", own_launch.rewritten("{project: {package: a}, runner: {mode: gradle}}\n", draft) is None)
    check("a key that does not start its line", own_launch.rewritten(" project: 1\n runner: 2\n", draft) is None)
    check("a file with no section that goes", own_launch.rewritten("project:\n  package: a\n", draft) is None)
    check("an anchor the new lines would leave behind",
          own_launch.rewritten("runner: &r\n  mode: gradle\nother: *r\n", draft) is None)
    check("a file that is no YAML", own_launch.rewritten("project: [\n", draft) is None)
    check("one key twice", own_launch.rewritten("runner:\n  mode: gradle\nrunner:\n  mode: gradle\n", draft) is None)
    one = own_launch.rewritten("runner:\n  mode: gradle\nproject:\n  package: a\n", draft)
    check("the new lines where the first that goes was, the rest after them",
          one == "scenario:\n  name: x\n  window: launch\n\nrunner:\n  mode: launch\n\nproject:\n  package: a\n", one)
