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
import re
import shutil
import subprocess
import sys
import time
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from echolot import plain, recorder  # noqa: E402
from echolot.main import main  # noqa: E402
from echolot.pages import kit  # noqa: E402
from tests.support import check  # noqa: E402
from tests.test_compare_page import every_movement  # noqa: E402
from tests.test_report_page import read  # noqa: E402
from tests.test_ui import SEVERAL, Adb, Project, get, off, site_of, ways  # noqa: E402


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
          [a.text for a in ways(page)] == ["Overview", "Report", "Comparison"]
          and page.one("nav", "rail").one("a", aria_current="page").text == "Comparison")
    check("under the server's policy", page.one("meta", http_equiv="Content-Security-Policy").attrs["content"] == kit.SERVED)
    on_disk = read((folder / "comparison.html").read_text(encoding="utf-8"))
    checks = lambda p: [n.text for n in p.walk() if "data-id" in n.attrs]  # noqa: E731
    check("the same page as the file, check for check", checks(page) == checks(on_disk) and checks(page)
          and page.one("p", "lead").text == on_disk.one("p", "lead").text)
    ids = {n.attrs["id"] for n in page.walk() if "id" in n.attrs}
    links = [a.attrs["href"] for a in page.all("a") if "href" in a.attrs]
    away = [h.split("#")[0] for h in links if not h.startswith("#")]
    check("every link that leaves it leads to a page of the server, and every other to a check on it",
          all(get(site, h.split(f"/{site.token}/", 1)[1]).status == 200 for h in away)
          and all(h[1:] in ids for h in links if h.startswith("#")))
    start = read(get(site).body)
    check("and the start page has the step", "Comparison" in [a.text for a in ways(start)])


def test_a_regression_is_a_comparison_not_a_fix(project):
    """The step was "After the fix" whatever the comparison found, and the
    start page's "See what changed" opens it after Check again on a build
    with a regression planted on purpose, before any fix (#1131)."""
    compared(project.ready(), worse=True)
    page = read(get(site_of(project), "after").body)
    steps = [a.text for a in ways(page)]
    check("the comparison found it slower", page.one("h1").text.startswith("Slower"), page.one("h1").text)
    check("and the step is named for what it is", steps == ["Overview", "Report", "Comparison"]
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
    steps = [a.text for a in ways(read(get(site).body))]
    check("and no step leads there", steps == ["Overview", "Report"], steps)


def leads_after(site) -> bool:
    """Whether the start page's rail leads to Comparison. With nothing to
    show the page is still there, off and with no address."""
    page = read(get(site).body)
    later = [a.text for a in off(page)]
    check("a step with nothing to show is said, with no address", "Comparison" in later
          or "Comparison" in [a.text for a in ways(page)], later)
    return "Comparison" in [a.text for a in ways(page)]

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
    check("and no step leads there", "Comparison" not in [a.text for a in ways(read(get(site).body))])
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
CONFIG = {"path": "/p/echolot.yml", "sha": "c0ffee000001", "measure_sha": "5ca1e0000001", "local": None,
          "defaults": False, "set": None}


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
          said.startswith("Read again on 15 October") and 'The recordings of "After" were read again with the '
          "same config, and the latest report comes from that reading." in said and "still holds." in said, said)
    check("the step still leads there, from every page", leads_after(site))
    check("a comparison of the report itself says nothing of the kind",
          not first.all("p", id="cmp-again"))


@pytest.mark.parametrize("lang, today, day", [("en", "Read again today, ", "Read again on 15 October"),
                                              ("ru", "Прочитано заново сегодня, ", "Прочитано заново 15 октября")])
def test_a_reading_again_is_dated_as_people_say_it(project, lang, today, day):
    """#1794: the comparison said "Read again at 2026-12-10 09:34 CET" while
    the pages say a day as people do (#1736). It says "today, 09:34" or "15
    October, 17:47", in local time with no zone, and the moment itself in
    the `<time>`'s title."""
    from datetime import datetime, timezone

    folder, after = compared_recordings(project.ready())
    site = site_of(project)

    def said():
        return read(get(site, "after", **{"Accept-Language": lang}).body).one("p", id="cmp-again")

    read_again(folder, after)
    line = said()
    check("another day: its day and month, the local clock, no zone", line.one("b").text.startswith(day)
          and not re.search(r"\d{4}-\d\d-\d\d|CES?T|UTC", line.one("b").text), line.text)
    stamp = line.one("b").one("time").attrs
    check("the moment itself on hover", stamp.get("title") == "2026-10-15T15:47:33+00:00" == stamp.get("datetime"),
          stamp)
    now = datetime.now(timezone.utc).replace(microsecond=0)
    read_again(folder, after, generated_at=now.isoformat())
    clock = now.astimezone().strftime("%H:%M")
    check("today: says so", said().one("b").text == f"{today}{clock}.", said().text)


@pytest.mark.parametrize("lang, same_day, other_day", [
    ("en", "This comparison, made at {clock}, still holds.", "This comparison, made on 12 October, {clock}, still holds."),
    ("ru", "Это сравнение, сделанное в {clock}, по-прежнему в силе.",
     "Это сравнение, сделанное 12 октября, {clock}, по-прежнему в силе.")])
def test_when_the_comparison_was_made_is_dated_as_the_reading_again_is(project, lang, same_day, other_day):
    """#1794: after "Read again today, 09:34." the same line said the
    comparison was "made at 2026-12-10 09:05 CET". It says that moment as
    the pages say a day too: on the day of the reading, its clock alone;
    on another, the day and the clock; the moment itself on hover."""
    from datetime import datetime

    folder, after = compared_recordings(project.ready())
    site = site_of(project)
    read_again(folder, after)
    cmp_path = folder / "comparison.json"
    for made, want in (("2026-10-15T15:44:00+00:00", same_day), ("2026-10-12T15:44:00+00:00", other_day)):
        found = json.loads(cmp_path.read_text(encoding="utf-8"))
        cmp_path.write_text(json.dumps({**found, "generated_at": made}), encoding="utf-8")
        line = read(get(site, "after", **{"Accept-Language": lang}).body).one("p", id="cmp-again")
        clock = datetime.fromisoformat(made).astimezone().strftime("%H:%M")
        year = "" if datetime.now().year == 2026 else " 2026"
        check(f"made {made[:10]}: said as a day is said", line.text.endswith(want.format(clock=clock).replace(
            "12 October", f"12 October{year}").replace("12 октября", f"12 октября{year}")), line.text)
        stamp = line.all("time")[-1].attrs
        check("the moment itself on hover", stamp.get("title") == made == stamp.get("datetime"), stamp)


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
    ("another config", {"config": {**CONFIG, "sha": "c0ffee000002", "measure_sha": "5ca1e0000002"}}),
    ("another config, read by a report that keeps no hash without the limit",
     {"config": {**CONFIG, "sha": "c0ffee000002", "measure_sha": None}}),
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


def test_the_same_recordings_read_with_another_time_limit_are_still_what_was_compared(project):
    """A config that differs in the time limit alone: another `sha`, the
    same `measure_sha`. The comparison is still drawn, and says it was made
    before the limit changed, never that it still holds as it is."""
    folder, after = compared_recordings(project.ready())
    read_again(folder, after, config={**CONFIG, "sha": "c0ffee000002"})
    site = site_of(project)
    reply = get(site, "after")
    check("the comparison is still drawn", reply.status == 200 and "No comparison yet" not in reply.body, reply.status)
    said = read(reply.body).one("p", id="cmp-again").text
    check("it says the reading had a new limit, and the comparison was made before it",
          'The recordings of "After" were read again with a new time limit, and the latest report comes from that '
          "reading." in said and "before the limit changed" in said and "still holds" not in said, said)
    check("the step leads there", leads_after(site))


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


def stamp_of(report: Path) -> float:
    """When a report was written, by the stamp it carries, to the second."""
    from datetime import datetime
    return datetime.fromisoformat(json.loads(report.read_text(encoding="utf-8"))["generated_at"]).timestamp()


def until_stamped_after(stamp: float) -> None:
    """Until a report written now carries a stamp after `stamp`. A report is
    stamped to the second, and a reading again is told from the one compared
    by its stamp (`compare.side_of`): one in the same second is that report
    itself, and the page says nothing of a reading again (#1804). The wait
    is for the next second the stamp can say, at most one."""
    deadline = time.monotonic() + 5
    while time.time() < stamp + 1:
        check("the clock reaches the next second", time.monotonic() < deadline, stamp)
        time.sleep(0.01)


def test_a_new_time_limit_keeps_the_comparison_of_the_two_checks(project):
    """Two checks compared, then a time limit set as the page's form sets it
    and the same recordings read again: the limit changes the verdict, not
    what was measured, so the comparison is still the page's, and it says it
    was made before the limit changed."""
    from echolot import fixture, time_limit
    from tests.test_compare import FIXTURE_CONFIG

    project.app().config(FIXTURE_CONFIG + "  budget_ms: 500\n").agents().doctor()
    traces = project.root / ".echolot" / "traces"
    (traces / "earlier").mkdir(parents=True)
    start = 1_786_945_409_000_000_000
    for i in range(3):
        (traces / "earlier" / f"build1_{i:03d}.perfetto-trace").write_bytes(
            fixture.build(realtime_ns=start + i * 60_000_000_000))
        (traces / f"fixture_iter{i:03d}.perfetto-trace").write_bytes(
            fixture.build(realtime_ns=start + (10 + i) * 60_000_000_000, crowded=True))
    newer = sorted(str(p) for p in traces.glob("fixture_iter*"))

    def echolot(*argv: str) -> None:
        code, _, err = run(*argv)
        check(f"`echolot {argv[0]}` runs", code == 0, err[-600:])

    echolot("analyze", *sorted(str(p) for p in (traces / "earlier").iterdir()), "-c", "echolot.yml", "-o", ".echolot/b")
    shutil.copyfile(project.root / ".echolot/b/report.json", project.root / ".echolot/out-before.json")
    echolot("analyze", *newer, "-c", "echolot.yml", "--html")
    echolot("compare", ".echolot/out-before.json", "-c", "echolot.yml", "--html")
    site = site_of(project)
    first = read(get(site, "after").body)
    found = time_limit.reading(project.root, "echolot.yml")
    check("the page can set the limit", found is not None and found["can"], found)
    time_limit.write(project.root, "echolot.yml", {"limit_ms": 2000, "scenario": None, "seen": found["seen"],
                                                   "rest": found["rest"], "back": "start"})
    compared_at = stamp_of(project.root / ".echolot/out/report.json")
    until_stamped_after(compared_at)
    echolot("analyze", *newer, "-c", "echolot.yml", "--html")
    check("the reading again is a report of its own, stamped after the one compared (#1804)",
          stamp_of(project.root / ".echolot/out/report.json") > compared_at)
    reply = get(site, "after")
    check("the comparison of the two checks is still drawn", reply.status == 200
          and read(reply.body).one("h1").text == first.one("h1").text, (reply.status, reply.body[:400]))
    check("never the words for an app checked once", "checked a second time" not in reply.body)
    said = read(reply.body).one("p", id="cmp-again").text
    check("it says the recordings were read again with a new time limit, after the comparison was made",
          'The recordings of "After" were read again with a new time limit' in said
          and "before the limit changed" in said, said)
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


# ---------------------------------------------------------------------------
# Before and after, a card of the start page (#1462)


def patched(folder, runs=None, unlike=(), budget=None, before=None):
    """The comparison in `folder` with what a test sets: the launches a
    side, what differed between the two (the reading's `unlike` note), the
    limit, the path of its "Before"."""
    path = folder / "comparison.json"
    cmp = json.loads(path.read_text(encoding="utf-8"))
    if runs:
        for side in ("before", "after"):
            cmp[side]["runs"] = cmp["plain"]["window"][side]["runs"] = runs
        cmp["plain"]["notes"] = [n for n in cmp["plain"]["notes"] if n["id"] != "few_runs"]
    if unlike:
        cmp["plain"]["notes"] = [n for n in cmp["plain"]["notes"] if n["id"] != "unlike"]
        cmp["plain"]["notes"].append({"id": "unlike", "attention": "worth_a_look", "title": "Not recorded alike.",
                                      "text": "Besides the app, things differed.", "warnings": list(unlike)})
    if budget:
        cmp["plain"]["window"]["budget_ms"] = budget
    if before:
        cmp["before"]["path"] = before
    path.write_text(json.dumps(cmp), encoding="utf-8")


def card(site, lang="en"):
    """The Before and after card of the start page, or None."""
    page = read(get(site, "", **{"Accept-Language": lang}).body)
    found = page.all("section", id="before-after")
    return found[0] if found else None


def launched(value, runs):
    """`value`, a report or a piece of one, with every row found in all its
    launches found in all of `runs`: "3/3" is "8/8", so the board counts the
    launches the figures do (#1738). A row found in fewer keeps its share."""
    if isinstance(value, dict):
        out = {k: launched(v, runs) for k, v in value.items()}
        seen = plain.found_in(value) if isinstance(value.get("runs"), str) else None
        if seen is not None:
            k, n = seen
            out["runs"] = f"{round(k * runs / n)}/{runs}"
        return out
    if isinstance(value, list):
        return [launched(v, runs) for v in value]
    if isinstance(value, str):
        # The sentence a check found its finding in, as the report keeps it.
        return re.sub(r"\bin all \d+ launches\b", f"in all {runs} launches", value)
    return value


def unsettled(folder, more_runs, runs=8):
    """The comparison in `folder` as one whose launches scatter too much to
    hold a move past the fifth: `runs` a side, the report it was of too, no
    change called, the move anywhere from −167 to +370 ms, sixteen launches
    a side to settle it, and how many more on each side that is
    (`more_runs`, None where more would not settle it)."""
    patched(folder, runs=runs)
    report = folder / "report.json"
    traces = [f"/p/.echolot/traces/coldStart_iter{i:03d}.perfetto-trace" for i in range(runs)]
    data = json.loads(report.read_text(encoding="utf-8")) | {"runs": runs, "traces": traces}
    report.write_text(json.dumps(launched(data, runs)), encoding="utf-8")
    path = folder / "comparison.json"
    cmp = json.loads(path.read_text(encoding="utf-8"))
    cmp["plain"]["verdict"]["movement"] = "no_change"
    cmp["window"] |= {"change": "grew", "holds": False,
                      "shift": {"low_ms": -167.0, "high_ms": 370.0, "runs_needed": 16, "more_runs": more_runs}}
    path.write_text(json.dumps(cmp), encoding="utf-8")


FOUR_A_SIDE = {"en": "it takes four launches a side", "ru": "нужно по четыре запуска с каждой стороны"}
KPI_LAUNCHES = {"en": "launches", "ru": "запусков"}


@pytest.mark.parametrize("lang, said, field", [
    ("en", "16 launches a side to be sure: set 16 in Launches", "Launches"),
    ("ru", "16 запусков с каждой стороны для уверенности: задайте 16 в «Запусках»", "Запуски")])
def test_a_move_that_needs_more_launches_names_the_field_to_set(project, lang, said, field):
    """#1738: "16 launches a side to be sure" sat above the Check card's
    Launches field at 5, with nothing tying the two. The card's line names
    the field and the number to set in it; and the page's counts agree: the
    figure of launches is the number the board finds its checks in."""
    folder = compared(project.ready(), worse=True)
    unsettled(folder, {"before": 8, "after": 8})
    page = read(get(site_of(project), "", **{"Accept-Language": lang}).body)
    line = page.one("section", id="before-after").one("span", id="ba-sure").text.replace("\u00a0", " ")
    check("the card names the field and the number", line == said, line)
    stepper = page.one("input", id="launches")
    check("the field it names, under it, below the number", page.one("label", **{"for": "launches"}).text == field
          and int(stepper.attrs["value"]) < 16 <= int(stepper.attrs["max"]), stepper.attrs)
    counts = {int(n) for n in re.findall(r"(?:all|всех) (\d+) (?:launches|запусках)", page.text)}
    figures = {k.one("dt").text: k.one("dd").text for k in page.one("dl", "dash-kpis").all("div", "dash-kpi")}
    check("the figure of launches says the report's eight", figures.get(KPI_LAUNCHES[lang]) == "8", figures)
    check("and the board finds its checks in as many", counts == {8}, counts)


@pytest.mark.parametrize("lang, settle, unclear", [
    ("en", "16 launches a side to be sure", "no clear change"),
    ("ru", "16 запусков с каждой стороны для уверенности", "явного сдвига нет")])
def test_a_move_more_launches_would_settle_is_not_said_as_no_clear_change(project, lang, settle, unclear):
    """#1704: +41% with launches that scatter too much to hold it read
    "+0.3 s (+41%) · no clear change", as if nothing had moved, where the
    comparison's page says more launches a side would settle it. The card
    says how many a side would; "no clear change" stays for a move more
    launches would not settle. The Check card's count agrees with it: eight
    a side is past the four it asks of a check, so it asks nothing."""
    folder = compared(project.ready(), worse=True)
    unsettled(folder, {"before": 8, "after": 8})
    site = site_of(project)
    page = read(get(site, "", **{"Accept-Language": lang}).body)
    said = page.one("section", id="before-after").one("span", id="ba-sure").text.replace("\u00a0", " ")
    # Then the field to set it in, which the page draws (#1738).
    check("how many a side would settle it, not no clear change", said.startswith(settle + ":"), said)
    hint = page.one("p", id="check-hint").text.replace("\u00a0", " ")
    check("and the Check card asks for no fewer", FOUR_A_SIDE[lang] not in hint, hint)
    unsettled(folder, None)
    said = card(site, lang).one("span", id="ba-sure").text
    check("where more launches would not settle it, no clear change", said == unclear, said)


@pytest.mark.parametrize("lang, few", [("en", "too few launches to tell"), ("ru", "мало запусков, чтобы судить")])
def test_the_card_and_the_check_card_count_launches_alike(project, lang, few):
    """#1735: the card's caveat and the Check card's count are held
    together. Two a side are too few for either: the card says so, and the
    Check card asks for four a side."""
    folder = compared(project.ready(), worse=True)
    unsettled(folder, {"before": 14, "after": 14}, runs=2)
    page = read(get(site_of(project), "", **{"Accept-Language": lang}).body)
    said = page.one("section", id="before-after").one("span", id="ba-sure").text
    check("too few on the card", said == few, said)
    hint = page.one("p", id="check-hint").text.replace("\u00a0", " ")
    check("and four a side on the Check card", FOUR_A_SIDE[lang] in hint, hint)


@pytest.mark.parametrize("lang, faster", [("en", "33% faster than the report before"),
                                           ("ru", "на 33 % быстрее, чем в прошлом отчёте")])
def test_a_check_that_got_faster_says_so_under_the_headline(project, lang, faster):
    """#1705: a check 33% faster than the one before, still over the limit,
    kept the head it had before the regression was recorded, word for word;
    the win was said only in the last card of the column. The line under
    the headline says it, after how the time stands to the limit."""
    patched(compared(project.ready()), runs=8)
    page = read(get(site_of(project), "", **{"Accept-Language": lang}).body)
    pieces = [s.text.replace("\u00a0", " ") for s in page.one("p", "dash-sub").all("span")] or [
        page.one("p", "dash-sub").text.replace("\u00a0", " ")]
    line = " · ".join(pieces)
    check("the win, after the limit's piece", faster in line
          and line.index(faster) > line.index("2,7" if lang == "ru" else "2.7"), line)


def test_a_check_that_did_not_get_faster_says_nothing_of_it(project):
    """A regression does not say a win; nor does a win the Before and after
    card says the launches are too few to be sure of."""
    folder = compared(project.ready(), worse=True)
    patched(folder, runs=8)
    line = read(get(site_of(project), "").body).one("p", "dash-sub").text
    check("no win in a regression's line", "faster than" not in line, line)
    compared(project.ready())
    page = read(get(site_of(project), "").body)
    line = page.one("p", "dash-sub").text
    check("nor where three a side are too few to be sure of it", "faster than" not in line
          and page.one("span", id="ba-sure").text == "too few launches to be sure", line)


def test_a_regression_has_its_before_and_after_card(project):
    compared(project.ready(), worse=True)
    site = site_of(project)
    page = read(get(site, "").body)
    ba = page.one("section", id="before-after")
    check("in the card the layout names, beside the board", ba.parent.attrs.get("data-card") == "compare"
          and page.one("main").one("div", "dash").attrs["data-state"] == "regress")
    check("its title, and the launches of each side", ba.one("h2").text == "Before and after"
          and ba.one("p", "sc-sub").text == "Median, 3 + 3 launches", ba.text)
    bars = ba.all("span", "ba-bar")
    widths = [b.all("i")[0].attrs["style"] for b in bars]
    check("two bars on one axis to a round top past the limit, after in red",
          widths == ["width:59.21%", "width:88.25%"] and "ba-red" in bars[1].attrs["class"], widths)
    check("the limit's line across both", [b.one("i", "ba-lim").attrs["style"] for b in bars] == ["left:21.67%"] * 2)
    figures = [b.text for b in ba.all("b", "ba-v")]
    check("each row ends in its median, in the head's unit and digits", figures == ["1.42 s", "2.12 s"], figures)
    axis = [s.text for s in ba.one("span", "ba-ax").all("span")]
    check("the axis: the limit under its line, the top at the end, in the head's unit and digits",
          axis == ["", "limit 0.52 s", "2.40 s"], axis)
    said = ba.one("p", "ba-d").text
    check("under the bars, in words: the move, and that three launches a side are too few to be sure",
          said == "+0.70 s (+49%) · too few launches to be sure" and not ba.all("span", "st"), said)
    check("and nothing differed besides the app", not ba.all("span", id="ba-caveat"))
    rule = page.one("div", id="more-compare")
    check("how a move is called, behind More", "A move is called a change from 20% on" in rule.text
          and "95% sure" in rule.text, rule.text)
    check("and there, the one way to the comparison", rule.one("a", id="ba-go").attrs["href"].endswith("/after")
          and not ba.all("a", "bd-go"))
    check("the drawn bars say their figures to a screen reader", ba.one("div", "ba-bars").attrs["aria-label"]
          == "Before 1.42 s, after 2.12 s · limit 0.52 s", ba.one("div", "ba-bars").attrs["aria-label"])


def test_five_a_side_say_how_sure_and_what_differed(project):
    folder = compared(project.ready(), worse=True)
    patched(folder, runs=5, unlike=["environment-thermal"])
    ba = card(site_of(project))
    sure, caveat = ba.one("span", id="ba-sure"), ba.one("span", id="ba-caveat")
    check("a move that holds at the comparison's confidence, in words",
          ba.one("p", "ba-d").text == "+0.70 s (+49%) · 95% sure" and sure.text == "95% sure", sure.text)
    check("and the one thing that differed, whole, as a caveat",
          caveat.text == "The phone ran hot in one recording" and "yellow" in caveat.attrs["class"], caveat.text)
    check("five a side, in the line under the title", ba.one("p", "sc-sub").text == "Median, 5 + 5 launches")
    patched(folder, unlike=["environment-thermal", "config"])
    check("more than one thing is counted", card(site_of(project)).one("span", id="ba-caveat").text
          == "2 things differed")


def test_the_same_recordings_on_both_sides_say_why_there_is_no_move(project):
    """Both sides read one set of recordings: the card says that, not a
    bare "not compared" (#1598)."""
    _, after = every_movement()
    after = {**after, "generated_at": "2026-10-15T15:41:27+00:00", "recorded_at": list(LAUNCHED),
             "config": dict(CONFIG), "traces": [f"/p/.echolot/traces/coldStart_iter{i:03d}.perfetto-trace"
                                                for i in range(3)]}
    project.ready().report(data=after)
    folder = project.root / ".echolot/out"
    (folder / "before.json").write_text(json.dumps({**after, "generated_at": "2026-10-15T12:23:02+00:00"}),
                                        encoding="utf-8")
    code, _, err = run("compare", str(folder / "before.json"), str(folder / "report.json"), "-o", str(folder), "--html")
    check("the comparison was made, of the same recordings", code == 0 and json.loads(
        (folder / "comparison.json").read_text(encoding="utf-8"))["plain"]["verdict"]["reason"] == "same", err)
    site = site_of(project)
    for lang, said in (("en", "The same recordings on both sides: nothing to compare"),
                       ("ru", "С обеих сторон те же записи — сравнивать нечего")):
        line = card(site, lang).one("p", "ba-d")
        check(f"{lang}: why there is nothing to compare, in place of the move", line.text == said
              and not line.all("span", id="ba-moved") and not line.all("span", id="ba-sure"), line.text)


def test_within_the_limit_the_axis_ends_at_it(project):
    folder = compared(project.ready(), worse=True)
    patched(folder, budget=2500.0)
    ba = card(site_of(project))
    widths = [b.all("i")[0].attrs["style"] for b in ba.all("span", "ba-bar")]
    check("the bars run to the limit, at the axis's end, with no line of it",
          widths == ["width:56.84%", "width:84.72%"] and not ba.all("i", "ba-lim"), widths)
    check("which the axis names there", [s.text for s in ba.one("span", "ba-ax").all("span")]
          == ["0", "limit 2.50 s"])


def test_against_an_investigation_s_round_it_says_which(project):
    folder = compared(project.ready(), worse=True)
    patched(folder, before=str(project.root / ".echolot" / "hunts" / "3" / "reports" / "2.json"))
    check("Before is that round", card(site_of(project)).one("p", "sc-sub").text
          == "Median, 3 + 3 launches · before: round 2 of investigation #3")


def test_the_card_in_russian(project):
    folder = compared(project.ready(), worse=True)
    patched(folder, runs=5, unlike=["environment-thermal"])
    ba = card(site_of(project), "ru")
    check("every word from the catalog, the figures with a decimal comma",
          ba.one("h2").text == "До и после" and [b.text for b in ba.all("b", "ba-v")] == ["1,42 с", "2,12 с"]
          and ba.one("p", "sc-sub").text == "Медиана, 5 + 5 запусков"
          and ba.one("p", "ba-d").text == "+0,70 с (+49 %) · уверенность 95 %"
          and ba.one("span", id="ba-caveat").text == "Телефон грелся в одной записи", ba.text)


def test_no_comparison_no_card(project):
    project.ready().report(".echolot/out")
    check("a report with none before it has no such card", card(site_of(project)) is None)


def test_the_check_card_leaves_the_comparison_to_the_before_and_after_card(project):
    """A check that ended slower than the report before: the Before and
    after card says the comparison, so the Check card, which says what the
    run left beyond the report (#1565), does not say it again (#1462)."""
    from tests.test_ui_check import page_of, press, serving
    site, _ = serving(project.ready().traces().report(), window=2500.0)
    check("pressed", press(site, fields={"what": "record:coldStart"}).status == 303)
    page = page_of(site)
    check("the Before and after card is drawn", page.all("section", id="before-after"))
    check("and the Check card has no line on the comparison",
          page.all("section", id="check") and not page.all("p", id="run-compare"))


@pytest.mark.parametrize("lang", ["en", "ru"])
@pytest.mark.parametrize("width", [390, 1280])
def test_the_scale_s_labels_never_run_into_each_other(project, tmp_path, lang, width):
    """#1812: at 390, a limit close to the scale's end set its label, «лимит
    1,6 с», over the end's, «2,4 с». The limit's label stands on a line of its
    own under the scale's, so no two labels of the axis touch."""
    from tests import browser
    chrome_at = browser.find()
    if chrome_at is None:
        pytest.skip("no Chrome here to run the page")
    folder = compared(project.ready(), worse=True)
    chrome = browser.Chrome(chrome_at)
    try:
        for budget in (1200.0, 1500.0, 1600.0, 1680.0):
            patched(folder, budget=budget)
            page = tmp_path / f"start-{budget:.0f}.html"
            page.write_text(get(site_of(project), "", Cookie=f"echolot-lang={lang}").body, encoding="utf-8")
            tab = chrome.page(width, 900, reduce=True)
            tab.goto(page.as_uri())
            labels = tab.eval("[...document.querySelectorAll('#before-after .ba-ax > span')]"
                              ".filter(s => s.textContent).map(s => { const r = s.getBoundingClientRect();"
                              " return [s.textContent, r.left, r.top, r.right, r.bottom]; })")
            tab.close()
            check(f"{budget}: the limit's label and the scale's end are both there",
                  len(labels) >= 2 and any(s[0].startswith(("limit", "лимит")) for s in labels), labels)
            touching = [(a[0], b[0]) for i, a in enumerate(labels) for b in labels[i + 1:]
                        if a[1] < b[3] and b[1] < a[3] and a[2] < b[4] and b[2] < a[4]]
            check(f"{budget}: no two labels of the scale touch", not touching, labels)
    finally:
        chrome.close()
