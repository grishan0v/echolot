#!/usr/bin/env python3
"""The comparison as a page of `echolot ui`, its step **Comparison**.

The server draws the page `compare --html` writes, from `comparison.json` as
it is at that moment. What is pinned here is when there is such a page:

  - once the last report has been compared, with the plain reading kept;
  - not for a comparison written as a table alone, nor for one older than
    the report it stands beside, nor for a file that is no comparison;
  - for each scenario its own.
"""

from __future__ import annotations

import contextlib
import io
import json
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from echolot import recorder  # noqa: E402
from echolot.main import main  # noqa: E402
from echolot.pages import kit  # noqa: E402
from tests.support import check  # noqa: E402
from tests.test_compare_page import every_movement  # noqa: E402
from tests.test_report_page import read  # noqa: E402
from tests.test_ui import SEVERAL, Adb, Project, get, site_of  # noqa: E402


def run(*argv):
    out, err = io.StringIO(), io.StringIO()
    with recorder.isolated(), contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        code = main(list(argv))
    return code, out.getvalue(), err.getvalue()


@pytest.fixture(autouse=True)
def quiet(monkeypatch):
    monkeypatch.setenv("ECHOLOT_NO_RECORD", "1")


@pytest.fixture
def project(tmp_path, monkeypatch):
    Adb(monkeypatch)
    monkeypatch.chdir(tmp_path)
    return Project(tmp_path)


def compared(project, flags=("--html",), where=".echolot/out", worse=False):
    """A project whose last report has been compared with the one before it;
    `worse` swaps the two, so the comparison finds a regression."""
    before, after = every_movement()
    if worse:
        before, after = after, before
    before["generated_at"], after["generated_at"] = "2026-10-15T12:23:02+00:00", "2026-10-15T15:41:27+00:00"
    project.report(where, data=after)
    folder = project.root / where
    (folder / "before.json").write_text(json.dumps(before), encoding="utf-8")
    code, _, err = run("compare", str(folder / "before.json"), str(folder / "report.json"), "-o", str(folder), *flags)
    check("the comparison was made", code == 0, err)
    return folder


def test_the_after_page_is_the_page_compare_writes(project):
    folder = compared(project.ready())
    site = site_of(project)
    reply = get(site, "after")
    page = read(reply.body)
    check("it is drawn", reply.status == 200 and page.one("h1").text == "Faster by 0.7 s")
    check("as a step of the path, the one the reader is on",
          [a.text for a in page.one("nav", "steps").all("a")] == ["Start", "Report", "Comparison"]
          and page.one("nav", "steps").one("a", aria_current="page").text == "Comparison")
    check("under the server's policy", page.one("meta", http_equiv="Content-Security-Policy").attrs["content"] == kit.SERVED)
    on_disk = read((folder / "comparison.html").read_text(encoding="utf-8"))
    checks = lambda p: [n.text for n in p.walk() if "data-id" in n.attrs]  # noqa: E731
    check("the same page as the file, check for check", checks(page) == checks(on_disk) and checks(page)
          and page.one("p", "lead").text == on_disk.one("p", "lead").text)
    ids = {n.attrs["id"] for n in page.walk() if "id" in n.attrs}
    away = [a for a in page.all("a") if not a.attrs["href"].startswith("#")]
    check("every link that leaves it leads to a page of the server, and every other to a check on it",
          all(get(site, a.attrs["href"].split(f"/{site.token}/", 1)[1]).status == 200 for a in away)
          and all(a.attrs["href"][1:] in ids for a in page.all("a") if a.attrs["href"].startswith("#")))
    start = read(get(site).body)
    check("and the start page has the step", "Comparison" in [a.text for a in start.one("nav", "steps").all("a")])


def test_a_regression_is_a_comparison_not_a_fix(project):
    """The step was "After the fix" whatever the comparison found, and the
    start page's "See what changed" opens it after Check again on a build
    with a regression planted on purpose, before any fix (#1131)."""
    compared(project.ready(), worse=True)
    page = read(get(site_of(project), "after").body)
    steps = [a.text for a in page.one("nav", "steps").all("a")]
    check("the comparison found it slower", page.one("h1").text.startswith("Slower"), page.one("h1").text)
    check("and the step is named for what it is", steps == ["Start", "Report", "Comparison"]
          and "After the fix" not in steps, steps)


def test_it_is_drawn_from_the_file_as_it_is_now(project):
    folder = compared(project.ready())
    (folder / "comparison.html").unlink()
    check("with no page on disk it is drawn all the same", get(site_of(project), "after").status == 200)


def test_no_comparison_no_step_and_a_page_that_says_so(project):
    project.ready().report()
    site = site_of(project)
    reply = get(site, "after")
    check("there is nothing to show yet", reply.status == 404 and "No comparison yet" in reply.body)
    steps = [a.text for a in read(get(site).body).one("nav", "steps").all("a")]
    check("and no step leads there", steps == ["Start", "Report"], steps)


def leads_after(site) -> bool:
    """Whether the start page's path leads to Comparison. With nothing to
    show the step is still there, said quietly with no address."""
    steps = read(get(site).body).one("nav", "steps")
    later = [s.text for s in steps.all("span", "later")]
    check("a step with nothing to show is said, with no address", "Comparison" in later
          or "Comparison" in [a.text for a in steps.all("a")], later)
    return "Comparison" in [a.text for a in steps.all("a")]

def test_a_comparison_written_without_its_reading_is_not_a_page(project):
    compared(project.ready(), flags=())
    site = site_of(project)
    check("the table alone is for a terminal", get(site, "after").status == 404
          and "echolot compare --html" in read(get(site, "after").body).text)
    check("so no step leads there", not leads_after(site))


def test_a_comparison_older_than_the_report_is_of_the_one_before(project):
    folder = compared(project.ready())
    site = site_of(project)
    check("it is there", get(site, "after").status == 200)
    late = time.time() + 60
    os.utime(folder / "report.json", (late, late))
    check("a report written since is not what was compared", get(site, "after").status == 404
          and not leads_after(site))


def test_a_comparison_of_two_other_reports_is_not_this_ones(project):
    folder = compared(project.ready())
    found = json.loads((folder / "comparison.json").read_text(encoding="utf-8"))
    report = json.loads((folder / "report.json").read_text(encoding="utf-8"))
    site = site_of(project)
    check("its newer side is the report beside it, so it is drawn",
          found["after"]["generated_at"] == report["generated_at"] and get(site, "after").status == 200)
    found["after"] = {**found["after"], "path": ".echolot/hunts/3/reports/003.json",
                      "generated_at": "2026-10-15T12:23:02+00:00"}
    (folder / "comparison.json").write_text(json.dumps(found), encoding="utf-8")
    reply = get(site, "after")
    check("a comparison of other reports written here is not what changed in this one",
          reply.status == 404 and "No comparison yet" in reply.body, reply.status)
    check("and no step leads there", "Comparison" not in [a.text for a in read(get(site).body).one("nav", "steps").all("a")])
    for broken in (None, "abc"):
        found["after"] = broken
        (folder / "comparison.json").write_text(json.dumps(found), encoding="utf-8")
        check(f"nor one whose newer side is {broken!r}", get(site, "after").status == 404)


def test_two_other_reports_compared_by_the_command_are_not_this_ones(project):
    folder = compared(project.ready())
    site = site_of(project)
    (folder / "again.json").write_text((folder / "before.json").read_text(encoding="utf-8"), encoding="utf-8")
    code, _, err = run("compare", str(folder / "before.json"), str(folder / "again.json"), "-o", str(folder), "--html")
    check("the other comparison was made, over the one before", code == 0, err)
    check("so the page says there is none of the last report", get(site, "after").status == 404
          and not leads_after(site))


@pytest.mark.parametrize("text", ["", "{", "[]", '{"kind": "report"}', '{"kind": "comparison", "plain": []}'])
def test_a_file_that_is_no_comparison_is_no_page(project, text):
    folder = compared(project.ready())
    (folder / "comparison.json").write_text(text, encoding="utf-8")
    site = site_of(project)
    check("it is not drawn, and the server goes on", get(site, "after").status == 404 and get(site).status == 200)


def _all_strings(node):
    """Every field of a check but its `id`, as text."""
    return {k: (v if k == "id" else "zz") for k, v in node.items()}


@pytest.mark.parametrize("change, said", [
    (lambda p: p.update(notes="abc"), "`plain.notes` is text, not a list"),
    (lambda p: p.update(checks=["x"]), "`plain.checks[0]` is text, not an object"),
    (lambda p: p["checks"].__setitem__(0, _all_strings(p["checks"][0])), "`plain.checks[0].before` is text, not an object"),
    (lambda p: p["window"].update(before="zz", after="zz"), "`plain.window.before` is text, not an object"),
])
def test_a_comparison_with_a_field_of_the_wrong_kind_says_it_does_not_read(project, change, said):
    folder = compared(project.ready())
    found = json.loads((folder / "comparison.json").read_text(encoding="utf-8"))
    change(found["plain"])
    (folder / "comparison.json").write_text(json.dumps(found), encoding="utf-8")
    site = site_of(project)
    reply = get(site, "after")
    text = read(reply.body).text
    check("it is no error, and the page says the comparison does not read and how to write it anew",
          reply.status == 404 and "The comparison does not read" in text and "echolot compare --html" in text, reply.status)
    check("naming what is wrong", said.replace("`", "") in text.replace("`", ""), text)
    check("the start page still draws, with no step that leads there",
          get(site).status == 200 and not leads_after(site))


@pytest.mark.parametrize("side", ["before", "after"])
@pytest.mark.parametrize("value", [7, True, -1.5, "zz"])
def test_a_row_of_the_wrong_kind_says_it_does_not_read(project, side, value):
    """A row's `values` that is no list ended the page in a 500: the shape
    check looked at the plain reading alone (#870)."""
    folder = compared(project.ready())
    found = json.loads((folder / "comparison.json").read_text(encoding="utf-8"))
    i = next(i for i, r in enumerate(found["rows"]) if isinstance(r.get(side), dict))
    found["rows"][i][side]["values"] = value
    (folder / "comparison.json").write_text(json.dumps(found), encoding="utf-8")
    site = site_of(project)
    reply = get(site, "after")
    text = read(reply.body).text
    check("no 500: the page says the comparison does not read, where, and how to write it anew",
          reply.status == 404 and "The comparison does not read" in text and f"rows[{i}].{side}.values is" in text
          and "echolot compare --html" in text, (reply.status, text[:300]))
    check("the start page still draws", get(site).status == 200)


LAUNCHED = ["2026-10-15T15:30:01.000Z", "2026-10-15T15:30:21.000Z", "2026-10-15T15:30:41.000Z"]
CONFIG = {"path": "/p/echolot.yml", "sha": "c0ffee000001", "local": None, "defaults": False, "set": None}


def compared_recordings(project):
    """`compared`, with the reports saying which recordings they read and
    with which config, as `analyze` writes them."""
    before, after = every_movement()
    before["generated_at"], after["generated_at"] = "2026-10-15T12:23:02+00:00", "2026-10-15T15:41:27+00:00"
    after["recorded_at"], after["config"] = list(LAUNCHED), dict(CONFIG)
    after["traces"] = [f"/p/.echolot/traces/coldStart_iter{i:03d}.perfetto-trace" for i in range(3)]
    project.report(data=after)
    folder = project.root / ".echolot/out"
    (folder / "before.json").write_text(json.dumps(before), encoding="utf-8")
    code, _, err = run("compare", str(folder / "before.json"), str(folder / "report.json"), "-o", str(folder), "--html")
    check("the comparison was made", code == 0, err)
    return folder, after


def read_again(folder, report, **change):
    """The latest report written anew, later, from the same recordings, as
    an investigation's `analyze` writes it: another stamp, the files where
    the investigation set them aside, the times in its own order."""
    again = {**report, "generated_at": "2026-10-15T15:47:33+00:00", "recorded_at": list(reversed(LAUNCHED)),
             "traces": [f".echolot/traces/coldStart-20261015-153000/coldStart_iter{i:03d}.perfetto-trace"
                        for i in range(3)], **change}
    (folder / "report.json").write_text(json.dumps(again), encoding="utf-8")
    late = time.time() + 60
    os.utime(folder / "report.json", (late, late))
    return again


def test_the_comparison_keeps_when_its_recordings_began(project):
    folder, _ = compared_recordings(project.ready())
    found = json.loads((folder / "comparison.json").read_text(encoding="utf-8"))
    check("its newer side, in order, from the report", found["after"]["recorded_at"] == LAUNCHED, found["after"])
    check("a side whose recordings do not say keeps none", found["before"]["recorded_at"] is None, found["before"])


def test_the_same_recordings_read_again_are_still_what_was_compared(project):
    folder, after = compared_recordings(project.ready())
    site = site_of(project)
    first = read(get(site, "after").body)
    read_again(folder, after)
    reply = get(site, "after")
    page = read(reply.body)
    check("the comparison is still drawn, the same one", reply.status == 200
          and page.one("h1").text == first.one("h1").text == "Faster by 0.7 s", reply.status)
    said = page.one("p", id="cmp-again").text
    check("and the page says the latest report is its After read again, and that it holds",
          said.startswith("Read again at 2026-10-15 ") and 'The recordings of "After" were read again with the '
          "same config, and the latest report comes from that reading." in said and "still holds." in said, said)
    check("the step still leads there, from every page", leads_after(site))
    check("a comparison of the report itself says nothing of the kind",
          not first.all("p", id="cmp-again"))


def test_an_investigations_reading_of_the_same_recordings_names_it(project):
    folder, after = compared_recordings(project.ready())
    again = read_again(folder, after)
    later = {**again, "generated_at": "2026-10-15T15:52:10+00:00", "config": {**CONFIG, "defaults": True}}
    record = {"n": 3, "question": "What makes coldStart take 1,421 ms?", "status": "concluded",
              "scenario": "coldStart", "opened_at": "2026-10-15T15:45:00+00:00", "reports": 2}
    project.investigation(record, {1: again, 2: later})
    said = read(get(site_of(project), "after").body).one("p", id="cmp-again").text
    check("the agent that read them is named, through a look it filed after that reading",
          "The agent of investigation #3 read the recordings of \"After\" again with the same config" in said, said)


def test_a_reading_again_no_investigation_filed_names_none(project):
    """The last investigation filed only reports written before it: the
    recordings were read again by someone else, `analyze` in a terminal."""
    folder, after = compared_recordings(project.ready())
    read_again(folder, after)
    record = {"n": 2, "question": "What makes coldStart take 1,421 ms?", "status": "concluded",
              "scenario": "coldStart", "opened_at": "2026-10-15T10:00:00+00:00", "reports": 2}
    project.investigation(record, {1: {**after, "generated_at": "2026-10-15T10:05:00+00:00"},
                                   2: {**after, "generated_at": "2026-10-15T10:20:00+00:00"}})
    said = read(get(site_of(project), "after").body).one("p", id="cmp-again").text
    check("no investigation is named", 'The recordings of "After" were read again' in said
          and "investigation" not in said, said)


@pytest.mark.parametrize("why, change", [
    ("other recordings", {"recorded_at": [*LAUNCHED[:2], "2026-10-15T15:40:00.000Z"]}),
    ("one recording more", {"recorded_at": [*LAUNCHED, "2026-10-15T15:40:00.000Z"]}),
    ("a recording that does not say when it began", {"recorded_at": [*LAUNCHED[:2], None]}),
    ("another config", {"config": {**CONFIG, "sha": "c0ffee000002"}}),
    ("the built-in thresholds", {"config": {**CONFIG, "defaults": True}}),
    ("thresholds set on the command line", {"config": {**CONFIG, "set": {"io_wait": {"min_ms": 5}}}}),
])
def test_a_report_written_since_from_other_recordings_or_another_config_is_another(project, why, change):
    folder, after = compared_recordings(project.ready())
    read_again(folder, after, **change)
    site = site_of(project)
    reply = get(site, "after")
    check(f"{why}: not what was compared", reply.status == 404 and "No comparison yet" in reply.body, reply.status)
    check("and no step leads there", not leads_after(site))


def test_a_comparison_that_keeps_no_recording_times_goes_by_the_file_s_time(project):
    """One `compare` wrote before its sides kept when their recordings began."""
    folder, after = compared_recordings(project.ready())
    found = json.loads((folder / "comparison.json").read_text(encoding="utf-8"))
    del found["after"]["recorded_at"]
    (folder / "comparison.json").write_text(json.dumps(found), encoding="utf-8")
    site = site_of(project)
    check("it is there", get(site, "after").status == 200)
    read_again(folder, after)
    check("a report written since is not what was compared", get(site, "after").status == 404 and not leads_after(site))


def test_an_investigation_reading_the_compared_recordings_again_leaves_the_comparison(project):
    """Check again, then Dig deeper, as the commands they run: `analyze` and
    `compare --html` of a set, an investigation opened on it, which sets the
    recordings aside, and the agent's first step, `analyze --hunt 1` of them
    where they now are. The comparison that sent it there is still the
    page's, and says who read them again."""
    from echolot import fixture
    from tests.test_compare import FIXTURE_CONFIG

    project.app().config(FIXTURE_CONFIG).agents().doctor()
    traces = project.root / ".echolot" / "traces"
    (traces / "earlier").mkdir(parents=True)
    start = 1_786_945_409_000_000_000
    for i in range(3):
        (traces / "earlier" / f"build1_{i:03d}.perfetto-trace").write_bytes(
            fixture.build(realtime_ns=start + i * 60_000_000_000))
        (traces / f"fixture_iter{i:03d}.perfetto-trace").write_bytes(
            fixture.build(realtime_ns=start + (10 + i) * 60_000_000_000, crowded=True))

    def echolot(*argv: str) -> None:
        done = subprocess.run([sys.executable, "-m", "echolot", *argv], cwd=project.root, capture_output=True,
                              text=True)
        check(f"`echolot {argv[0]}` runs", done.returncode == 0, done.stderr[-600:])

    echolot("analyze", *sorted(str(p) for p in (traces / "earlier").iterdir()), "-c", "echolot.yml", "-o", ".echolot/b")
    shutil.copyfile(project.root / ".echolot/b/report.json", project.root / ".echolot/out-before.json")
    echolot("analyze", *sorted(str(p) for p in traces.glob("fixture_iter*")), "-c", "echolot.yml", "--html")
    echolot("compare", ".echolot/out-before.json", "-c", "echolot.yml", "--html")
    site = site_of(project)
    check("the check's comparison is the page's", get(site, "after").status == 200)
    echolot("hunt", "What makes fixture take its time?", "--since", "unknown", "-c", "echolot.yml")
    aside = [p for p in traces.iterdir() if p.is_dir() and p.name.startswith("fixture-")]
    check("the investigation set the recordings aside", len(aside) == 1, list(traces.iterdir()))
    echolot("analyze", "--hunt", "1", "-c", "echolot.yml", *sorted(str(p) for p in aside[0].glob("*.perfetto-trace")))
    reply = get(site, "after")
    check("after the agent's reading the comparison is still drawn", reply.status == 200, reply.status)
    said = read(reply.body).one("p", id="cmp-again").text
    check("and it says the agent of investigation #1 read them again",
          'The agent of investigation #1 read the recordings of "After" again with the same config' in said, said)
    check("the step leads there", leads_after(site))


def test_each_scenario_has_its_own(project):
    project.app().config(SEVERAL).agents().doctor()
    project.report(".echolot/out/coldStart")
    compared(project, where=".echolot/out/feedScroll")
    site = site_of(project)
    check("the one that was compared", get(site, "after/feedScroll").status == 200)
    check("not the one that was not", get(site, "after/coldStart").status == 404)
    check("and no scenario the config does not name", get(site, "after/nope").status == 404
          and "No such scenario" in get(site, "after/nope").body)
