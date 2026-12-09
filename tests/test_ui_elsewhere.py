#!/usr/bin/env python3
"""Trace files from elsewhere: `echolot ui` reads recordings from a folder elsewhere (#479).

What is pinned here:

  - the start page asks for a folder under the button, where the button is;
  - a look says what the folder holds before anything is read: the
    recordings by what their names say (`collect`'s, a macrobenchmark's,
    names that say nothing), how many, and names that repeat; and each state
    where there is nothing to read: nothing typed, no such folder, a file
    that is no recording, a folder with none in it but some in the folders
    inside it;
  - a named folder is listed, never opened, and what a form names is held
    to a path: no control character, not too long, `~` and the project's
    folder as a person means them;
  - Read them runs `analyze` alone over the recordings chosen, with the
    window of the scenario chosen, into a report of its own: the scenario's
    report stays as it was, and the start page shows the run and the report;
  - what is refused: a press while a check runs, while an investigation is
    open, of recordings that went, of a scenario the config does not name;
    and the address of a press, read, starts nothing.

adb is the double of `tests/test_ui.py`; `analyze` is a double that writes a
report where `-o` says, run by the real job in this process.
"""

from __future__ import annotations

import json
import os
import re
import sys
import time
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from echolot import check as check_mod  # noqa: E402
from echolot import elsewhere, job, ui  # noqa: E402
from tests.support import check  # noqa: E402
from tests.test_report_page import known, read  # noqa: E402
from tests.test_ui import SEVERAL, Adb, Project, get, site_of  # noqa: E402
from tests.test_ui_check import Echolot, Ran, a_run, page_of, press  # noqa: E402


@pytest.fixture(autouse=True)
def quiet(monkeypatch):
    monkeypatch.setenv("ECHOLOT_NO_RECORD", "1")


@pytest.fixture
def adb(monkeypatch):
    return Adb(monkeypatch)


@pytest.fixture
def project(tmp_path, monkeypatch, adb) -> Project:
    monkeypatch.chdir(tmp_path)
    root = tmp_path / "app-project"
    root.mkdir()
    return Project(root)


class Reads(Echolot):
    """`analyze` as the job starts it: a report where `-o` says, and the
    command kept for the test to look at."""

    def analyze(self, args, out, pid) -> Ran:
        if self.fail == "analyze":
            out.write(f"error: {self.says}\n".encode())
            return Ran(2, pid)
        folder = Path(self._named(args, "-o"))
        folder.mkdir(parents=True, exist_ok=True)
        data = known()
        data["traces"] = [a for a in args if a.endswith(elsewhere.SUFFIXES)]
        data["scenario"] = self._named(args, "--scenario") or "coldStart"
        (folder / "report.json").write_text(json.dumps(data), encoding="utf-8")
        out.write(f"→ {folder / 'report.json'}\n".encode())
        return Ran(0, pid)


def serving(project: Project, **how):
    site = site_of(project)
    echolot = Reads(project.root, **how)
    site.spawn = lambda root, name, plan: job.run(root, name, plan, popen=echolot, signals=False)
    return site, echolot


def recordings(folder: Path, *names: str, size: int = 1) -> Path:
    folder.mkdir(parents=True, exist_ok=True)
    for name in names:
        (folder / name).write_bytes(b"x" * size)
    return folder


def look(site, folder) -> tuple[int, object]:
    reply = press(site, "elsewhere/look", {"folder": str(folder)})
    return reply.status, read(reply.body) if reply.body else None


def lead(page) -> str:
    return page.one("p", "lead").text


# --- the start page ---------------------------------------------------------------------------

def test_the_start_page_asks_for_a_folder_under_the_button(project):
    site = site_of(project.ready())
    page = page_of(site)
    fold = page.one("div", id="elsewhere")
    check("a fold under the button", fold.one("summary").text == "Trace files from elsewhere", fold.text)
    form = fold.one("form")
    check("a form of the server's own that looks in the folder typed",
          form.attrs["action"] == f"/{site.token}/elsewhere/look" and form.attrs["method"] == "post"
          and form.one("input", name="folder").attrs["type"] == "text", form.attrs)
    check("which says nothing is read by looking", "before anything is read" in fold.text, fold.text)


def test_no_folder_is_asked_for_where_there_is_no_button(project):
    page = page_of(site_of(project.app().agents().doctor()))
    check("a project with no config has no way to read recordings yet", not page.all("div", id="elsewhere"))


def test_while_a_check_runs_the_folder_waits_off_the_page(project):
    """Nothing in the Check card can be pressed while a check runs, so the
    card is not drawn, and the fold for a folder with it."""
    project.ready()
    a_run(project, "collect", done=1)
    page = page_of(site_of(project))
    check("no Check card, no field for a folder", not page.all("section", id="check")
          and not page.all("input", name="folder"))
    project.root.joinpath(".echolot", "log", "check.json").unlink()
    page = page_of(site_of(project))
    check("with no check running, the field is there to fill",
          "disabled" not in page.one("input", name="folder").attrs)


# --- a look ---------------------------------------------------------------------------------------

def test_recordings_named_by_collect_are_one_scenario(project):
    site = site_of(project.ready())
    folder = recordings(project.root.parent / "ci-artefact", *[f"coldStart_iter{i:03d}.perfetto-trace" for i in range(3)],
                        "notes.txt")
    status, page = look(site, folder)
    check("a page of its own", status == 200, status)
    check("it says how many, and of which scenario",
          lead(page) == f"echolot found 3 recordings of the scenario coldStart in {folder}.", lead(page))
    check("and what they are, and how long reading them takes", "3 recordings, 1 KB, the newest made" in page.text
          and "Named by echolot collect after the scenario coldStart of your config. Reading them takes about"
          in page.text, page.text)
    form = page.one("form", id="far-read")
    check("Read them sends the folder and the recordings chosen",
          form.attrs["action"] == f"/{site.token}/elsewhere/read"
          and form.one("input", name="folder").attrs["value"] == str(folder)
          and form.one("input", name="group").attrs["value"] == "coldStart"
          and form.one("input", name="scenario").attrs["value"] == "coldStart", form.attrs)
    button = form.one("button")
    check("the press can be made", button.text == "Read them" and "disabled" not in button.attrs)
    check("and says what it does not do", "nothing in the folder is written" in form.text, form.text)
    check("whose report it is", "They become a report of their own, in .echolot/out/elsewhere" in form.text)
    pre = page.one("pre", "yaml").text
    check("the command, as a person would type it",
          pre == f"echolot analyze {folder}/coldStart_iter*.perfetto-trace -c echolot.yml --html "
                 "-o .echolot/out/elsewhere", pre)


def test_a_russian_page_says_the_recordings_of_a_folder_and_their_sizes_in_russian(project):
    """#1575: what each kind is, its size with the page's unit and decimal
    sign, in the page's language; the English page as it was."""
    site = site_of(project.ready())
    folder = recordings(project.root.parent / "ci-artefact", *[f"coldStart_iter{i:03d}.perfetto-trace" for i in range(3)],
                        size=2048)
    with (folder / "sent.perfetto-trace").open("wb") as f:
        f.truncate(3 * 1024 ** 3 // 2)
    reply = press(site, "elsewhere/look", {"folder": str(folder)}, Cookie="echolot-lang=ru")
    kinds = read(reply.body).one("div", "opts").text.replace("\u00a0", " ")
    for said in ("3 записи, 6 КБ", "Названы командой echolot collect по сценарию coldStart",
                 "Имена без сценария", "1 запись, 1,5 ГБ", "Чтение займёт около"):
        check(f"{said!r} is said", said in kinds, kinds)
    check("no English unit, no decimal point, no English sentence",
          not re.search(r"\b[KMG]B\b|\d\.\d|recording|Named", kinds), kinds)
    _, page = look(site, folder)
    check("the English page as it was", "One recording, 1.5 GB, the newest made" in page.text.replace("\u00a0", " ")
          and "Names that say no scenario" in page.text, page.text)


def _words_of(body: str) -> str:
    """What a reader reads on a page: no code, no command, no script, no tag."""
    body = re.sub(r"<(script|style|code|pre|title)\b.*?</\1>", " ", body, flags=re.S)
    return re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", body))


@pytest.mark.parametrize("named", ["several kinds", "one scenario", "folders inside", "no such folder"])
def test_the_russian_page_for_a_folder_says_every_line_in_russian(project, named):
    """#1584: the lead, the note on whose report it becomes, the kinds and
    the press, in Russian; the button's name as the head says it."""
    site = site_of(project.ready())
    base = project.root.parent / "ci-artefact"
    if named == "several kinds":
        folder = recordings(base, "coldStart_iter000.perfetto-trace", "sent.perfetto-trace")
    elif named == "one scenario":
        folder = recordings(base, *[f"coldStart_iter{i:03d}.perfetto-trace" for i in range(2)])
    elif named == "folders inside":
        folder = base
        recordings(base / "2026-11-20", "coldStart_iter000.perfetto-trace")
    else:
        folder = base / "nowhere"
    reply = press(site, "elsewhere/look", {"folder": str(folder)}, Cookie="echolot-lang=ru")
    said = _words_of(reply.body)
    # Two Latin words in a row are English; one is a name: a scenario's, the phone's.
    check("no English sentence", not re.search(r"\b[A-Za-z]{2,}\s+[A-Za-z]{2,}\b", said), said)
    check("and the button named as the head names it", "Check again" not in reply.body, said)
    if named in ("several kinds", "one scenario"):
        check("«Проверить снова», as in the head", "«Проверить снова»" in said, said)
    if named == "several kinds":
        lead = read(reply.body).one("p", "lead").text
        check("the lead is a sentence, its counts in their forms (#1593)", "по именам — видов" not in said
              and lead == f"echolot нашёл в папке {folder} 2 записи двух видов по именам. Отчёт строится по одному "
                          "виду: выберите, какой читать.", lead)


# As Macrobenchmark names them: `<Class>_<method>_iterNNN_<yyyy-MM-dd-HH-mm-ss>`.
# Its own date form, which this page's names once read in another (#1090).
STARTUP = ["StartupBenchmark_startup_iter000_2026-11-08-09-30-01.perfetto-trace",
           "StartupBenchmark_startup_iter000_2026-11-20-14-02-12.perfetto-trace",
           "StartupBenchmark_startup_iter001_2026-11-20-14-02-30.perfetto-trace"]


def test_a_macrobenchmarks_folder_is_one_kind_per_test_and_its_latest_sitting_is_said(project):
    site = site_of(project.ready())
    folder = recordings(project.root.parent / "macro", *STARTUP,
                        "ScrollBenchmark_scroll_iter000_2026-11-20-14-10-00.trace",
                        "trace-from-a-colleague.pftrace")
    status, page = look(site, folder)
    check("several kinds: choose one", lead(page) == (
        f"echolot found 5 recordings of three kinds by their names in {folder}. A report is of one kind: choose "
        "which to read."), lead(page))
    titles = [opt.one("span", "opt-t").text for opt in page.all("label", "opt")]
    check("a card each, the ones whose names say nothing last",
          set(titles) == {"StartupBenchmark_startup", "ScrollBenchmark_scroll", "Names that say no scenario"}
          and titles[-1] == "Names that say no scenario", titles)
    startup = next(o for o in page.all("label", "opt") if "StartupBenchmark_startup" in o.text)
    check("a test is said to be a macrobenchmark's", "A macrobenchmark's: the test StartupBenchmark_startup." in startup.text)
    check("and of several sittings, the latest is the one read",
          "more than one sitting, and the latest, 2 recordings, is the one read" in startup.text, startup.text)
    checked = [o.one("input").attrs["value"] for o in page.all("label", "opt") if "checked" in o.one("input").attrs]
    check("one is chosen", len(checked) == 1, checked)


def test_read_them_hands_analyze_the_folder_and_the_test(project):
    """The test's files named one by one were every sitting in one median;
    the folder and `--test` are read as its latest sitting (#1090)."""
    site, echolot = serving(project.ready())
    folder = recordings(project.root.parent / "macro", *STARTUP,
                        "ScrollBenchmark_scroll_iter000_2026-11-20-14-10-00.perfetto-trace")
    reply = press(site, "elsewhere/read", {"folder": str(folder), "group": "StartupBenchmark_startup",
                                           "scenario": "coldStart"})
    check("started", reply.status == 303, (reply.status, reply.body[:400]))
    check("the folder and the test", echolot.ran == [[
        "analyze", str(folder), "--test", "StartupBenchmark_startup", "-c", str(project.root / "echolot.yml"),
        "--html", "-o", str(project.root / ".echolot" / "out" / "elsewhere")]], echolot.ran)
    run = job.read(project.root, "check")
    check("counted as the sitting it reads", run is not None and run["what"]["count"] == 2, run)


def test_the_command_shown_is_one_a_shell_takes(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))
    folder = recordings(tmp_path / "ci runs" / "out", *STARTUP)
    found = elsewhere.look(tmp_path / "app", folder)
    step = elsewhere.command(tmp_path / "app", "echolot.yml", found, found.groups[0], None, False)
    check("the home folder outside the quotes, the space inside them", step["shown"].startswith(
        "echolot analyze ~/'ci runs/out' --test StartupBenchmark_startup -c echolot.yml"), step["shown"])


def test_a_recording_named_by_itself_is_a_folder_of_one(project):
    site = site_of(project.ready())
    folder = recordings(project.root.parent / "sent", "from-a-colleague.perfetto-trace")
    status, page = look(site, folder / "from-a-colleague.perfetto-trace")
    check("one recording", lead(page) == f"echolot found one recording in {folder}/from-a-colleague.perfetto-trace.",
          lead(page))
    check("said as a sentence says it", "One recording, 1 KB" in page.text, page.text)
    check("whose name says no scenario", "Their names do not say which scenario they are." in page.text)
    check("and the config's scenario gives its window", page.one("input", name="scenario").attrs["value"] == "coldStart")


@pytest.mark.parametrize("named, says, status", [
    ("", "Name the folder the recordings are in", 400),
    ("missing", "There is no folder", 200),
    ("notes.txt", "is a file, and no recording: echolot reads files whose names end in .perfetto-trace, .pftrace or "
                  ".trace.", 200),
])
def test_where_there_is_nothing_to_read_the_page_says_why_and_offers_the_field_again(project, named, says, status):
    site = site_of(project.ready())
    base = recordings(project.root.parent / "here", "notes.txt")
    reply = press(site, "elsewhere/look", {"folder": str(base / named) if named else "  "})
    page = read(reply.body)
    check("the status", reply.status == status, reply.status)
    check("the sentence", says in lead(page), lead(page))
    check("no press that reads", not page.all("form", id="far-read"))
    check("and the field again, with what was typed", page.one("input", name="folder").attrs.get("value", "")
          == (str(base / named) if named else ""), page.one("input", name="folder").attrs)


def test_a_folder_with_sets_inside_offers_each(project):
    site = site_of(project.ready())
    top = project.root.parent / "traces"
    recordings(top / "coldStart-20261120-1402", *[f"coldStart_iter{i:03d}.perfetto-trace" for i in range(5)])
    recordings(top / "coldStart-20261121-0911", "coldStart_iter000.perfetto-trace")
    (top / "empty").mkdir()
    status, page = look(site, top)
    check("none at the top", lead(page).startswith(f"echolot found no recordings in {top}.")
          and lead(page).endswith("Folders inside it hold some: name the one to read."), lead(page))
    inside = page.one("ul", "far-inside")
    offered = [(li.one("button").text, li.one("input").attrs["value"], li.one("span").text) for li in inside.all("li")]
    check("each that holds recordings, as a press that looks in it", offered == [
        ("coldStart-20261120-1402", str(top / "coldStart-20261120-1402"), "5 recordings"),
        ("coldStart-20261121-0911", str(top / "coldStart-20261121-0911"), "1 recording")], offered)


def test_a_folder_is_listed_and_nothing_in_it_is_opened(project):
    if os.geteuid() == 0:
        pytest.skip("root reads a file whatever its mode")
    site = site_of(project.ready())
    folder = recordings(project.root.parent / "locked", "coldStart_iter000.perfetto-trace")
    locked = folder / "coldStart_iter000.perfetto-trace"
    locked.chmod(0)
    try:
        status, page = look(site, folder)
    finally:
        locked.chmod(0o644)
    check("a recording no one may read is listed all the same: its name and size, never its bytes",
          status == 200 and "found one recording of the scenario coldStart" in lead(page), lead(page))


def test_a_path_is_taken_as_a_person_means_it(project, monkeypatch):
    project.ready()
    home = project.root.parent / "home"
    monkeypatch.setenv("HOME", str(home))
    recordings(home / "Downloads" / "ci", "coldStart_iter000.perfetto-trace")
    recordings(project.root / "build-output", "coldStart_iter000.perfetto-trace")
    check("from the home folder", elsewhere.asked(project.root, {"folder": "~/Downloads/ci"}) == home / "Downloads" / "ci")
    check("in quotes a terminal would need", elsewhere.asked(project.root, {"folder": "'~/Downloads/ci'"})
          == home / "Downloads" / "ci")
    check("from the project's folder", elsewhere.asked(project.root, {"folder": "build-output"})
          == project.root / "build-output")
    check("said from the home folder", elsewhere.shown(project.root, home / "Downloads" / "ci") == "~/Downloads/ci")
    check("and from the project's", elsewhere.shown(project.root, project.root / "build-output") == "build-output")


@pytest.mark.parametrize("text", ["/tmp/a\nb", "/tmp/\x00x", "/" + "a" * elsewhere.PATH_CAP])
def test_what_is_no_path_is_refused(project, text):
    site = site_of(project.ready())
    reply = press(site, "elsewhere/look", {"folder": text})
    check("refused, and nothing is looked at", reply.status == 400 and "That is not a folder" in reply.body,
          (reply.status, reply.body[:300]))


def test_a_look_from_another_site_is_refused(project):
    site = site_of(project.ready())
    reply = press(site, "elsewhere/look", {"folder": "/"}, Origin="http://example.com")
    check("as any press is", reply.status == 403, reply.status)


@pytest.mark.parametrize("path", ["elsewhere/look", "elsewhere/read"])
def test_the_address_of_a_press_read_starts_nothing(project, path):
    site = site_of(project.ready())
    reply = get(site, path)
    check("it sends the browser to the start page", reply.status == 303
          and dict(reply.headers)["Location"] == f"/{site.token}/", (reply.status, reply.headers))


# --- Read them ------------------------------------------------------------------------------------

def test_read_them_makes_a_report_of_their_own_and_the_scenarios_stays(project):
    project.ready().report(within=True)
    mine = (project.root / ".echolot" / "out" / "report.json").read_bytes()
    site, echolot = serving(project)
    folder = recordings(project.root.parent / "ci", *[f"coldStart_iter{i:03d}.perfetto-trace" for i in range(4)])
    reply = press(site, "elsewhere/read", {"folder": str(folder), "group": "coldStart", "scenario": "coldStart"})
    check("started, the browser goes to the start page", reply.status == 303, (reply.status, reply.body[:400]))
    check("analyze alone, over the four, into a report of its own", echolot.ran == [[
        "analyze", *[str(folder / f"coldStart_iter{i:03d}.perfetto-trace") for i in range(4)],
        "-c", str(project.root / "echolot.yml"), "--html", "-o", str(project.root / ".echolot" / "out" / "elsewhere")]],
        echolot.ran)
    check("the scenario's own report is as it was",
          (project.root / ".echolot" / "out" / "report.json").read_bytes() == mine)
    page = page_of(site)
    end = page.one("p", id="run-end").text
    short = f"…/{folder.parent.name}/{folder.name}"
    check("the start page says what came of it, the folder by its short path (#1730)", end == (
        f"Done. The short version: 4 recordings from {short}, read as a report of their own: your scenarios' "
        "reports stay as they were."), end)
    see = page.one("section", id="board").one("a", "bd-go")
    check("See the report opens the report they made, the one the page shows (#1677)",
          see.attrs["href"] == f"/{site.token}/elsewhere", see.attrs)
    check("and the list of reports does not say it again", not [
        li for ul in page.all("ul", "reps") for li in ul.all("li") if "Recordings from elsewhere" in li.text])
    report = get(site, "elsewhere")
    check("its page is drawn", report.status == 200 and "recordings from elsewhere" in read(report.body).one(
        "span", "crumb").text, report.status)


@pytest.mark.parametrize("scenarios_own", [False, True], ids=["alone", "beside-the-scenarios"])
def test_a_finished_reading_shows_its_report_on_the_start_page(project, scenarios_own):
    """#1677: once a reading of a folder ends, the start page shows the report
    it made the way it shows a check's, with its time in the head, marked as
    recordings from elsewhere; not Ready to check, nor the scenario's report."""
    project.ready()
    if scenarios_own:
        project.report(within=True)
    site, _ = serving(project)
    folder = recordings(project.root.parent / "ci", *[f"coldStart_iter{i:03d}.perfetto-trace" for i in range(5)])
    press(site, "elsewhere/read", {"folder": str(folder), "group": "coldStart", "scenario": "coldStart"})
    page = page_of(site)
    head = page.one("h1").text
    check("the head is the folder's report, its time named", head == "Recordings from elsewhere — 1.92 s", head)
    check("the line under it says how it stands to the limit, not what a press records",
          page.one("p", "dash-sub").text == "3.8 times as long as the limit", page.one("p", "dash-sub").text)
    see = page.one("section", id="board").one("a", "bd-go")
    check("its checks, whose See the report opens the folder's", see.attrs["href"] == f"/{site.token}/elsewhere",
          see.attrs)
    check("the run's card says where the recordings came from", page.one("p", id="run-end").text.startswith(
        f"Done. The short version: 5 recordings from …/{folder.parent.name}/{folder.name}"))
    check("a check of the app stays the press", button_of(page) == "Check the app", button_of(page))
    check("nothing is said twice: the run's card has no counts the board has, and the Check card no See the report",
          not page.one("section", id="run-card").all("ul", "counts") and not [
              a for a in page.one("section", id="check").all("a") if a.text == "See the report"])
    ru = read(get(site, Cookie="echolot-lang=ru").body)
    check("in Russian", ru.one("h1").text == "Записи из другой папки — 1,92 с", ru.one("h1").text)


def button_of(page) -> str:
    return " ".join(b.text for b in page.one("div", "dash-head").all("button"))


def beside_a_folders_report(project: Project) -> Project:
    """A report of the scenario and, read earlier, one of recordings from a
    folder elsewhere, both of the same launch with no time limit."""
    project.ready().report(data=known(budget=None))
    out = project.root / ".echolot" / "out" / "elsewhere"
    out.mkdir(parents=True)
    data = known(budget=None)
    data["traces"] = [str(project.root.parent / "ci" / f"coldStart_iter00{i}.perfetto-trace") for i in range(2)]
    (out / "report.json").write_text(json.dumps(data), encoding="utf-8")
    return project


@pytest.mark.parametrize("ran", [False, True], ids=["as-it-is", "after-a-check"])
def test_the_reports_card_lists_the_scenarios_report_and_the_folders(project, ran):
    """With the scenario's report on the board and a folder's report from
    before, the Reports card lists both, the scenario's first; each entry
    says its own line, not the verdict's paragraph, and no two links of the
    same words lead to two reports."""
    beside_a_folders_report(project)
    if ran:
        a_run(project, "analyze", end="done")
    site = site_of(project)
    page = read(get(site).body)
    entries = [li for ul in page.all("ul", "reps") for li in ul.all("li")]
    check("both, the scenario's first, the folder's under its own name", [
        li.one("span", "sub").text.split(" · ")[0] for li in entries] == ["coldStart", "Recordings from elsewhere"],
        [li.text for li in entries])
    check("each with its time", all(li.one("span", "sub").text.endswith(" · 1.9 s") for li in entries),
          [li.text for li in entries])
    check("and its own line: when, and from what", entries[0].one("p").text.startswith("Made ")
          and entries[1].one("p").text.startswith("Made just now from 2 recordings"), [li.text for li in entries])
    verdict = "The launch takes 1.9 s. No time limit is set, so there is nothing to compare it with."
    said = [p for p in page.all("p") if p.text == verdict]
    check("the verdict's paragraph is not said again by an entry", len(said) <= 1
          and not [p for li in entries for p in li.all("p") if p.text == verdict], len(said))
    where: dict[str, set[str]] = {}
    for a in page.all("a"):
        if a.text and a.attrs.get("href", "").startswith("/"):
            where.setdefault(a.text, set()).add(a.attrs["href"].split("#")[0])
    check("no two links of the same words lead to two pages", all(len(h) == 1 for h in where.values()), where)
    check("the folder's button says whose report it opens", entries[1].one("a").text == "See the folder's report"
          and entries[1].one("a").attrs["href"] == f"/{site.token}/elsewhere", entries[1].one("a").attrs)
    check("the scenario's opens the board's report", entries[0].one("a").attrs["href"]
          == page.one("section", id="board").one("a", "bd-go").attrs["href"] == f"/{site.token}/report")
    ru = read(get(site, Cookie="echolot-lang=ru").body)
    check("in Russian", [a.text for li in ru.all("li", "rep") for a in li.all("a")]
          == ["Открыть отчёт", "Открыть отчёт по папке"], [a.text for a in ru.all("a", "btn")])


def test_one_report_alone_keeps_the_page_it_had(project):
    """Only a report of the scenario: the board stands for it, with its See
    the report, and no list of reports. Only the folder's, with no report of
    the scenario's: the page is ready to check, and offers no report."""
    project.ready().report(data=known(budget=None))
    site = site_of(project)
    page = read(get(site).body)
    see = [a.attrs["href"] for a in page.all("a") if a.text == "See the report"]
    check("the scenario's alone: the board's See the report, and no list of reports",
          see == [f"/{site.token}/report"] and not page.all("ul", "reps"), see)
    (project.root / ".echolot" / "out" / "report.json").unlink()
    out = project.root / ".echolot" / "out" / "elsewhere"
    out.mkdir(parents=True)
    (out / "report.json").write_text(json.dumps(known(budget=None)), encoding="utf-8")
    page = read(get(site_of(project)).body)
    check("the folder's alone: ready to check, as before", page.one("h1").text == "Ready to check the app"
          and not page.all("ul", "reps") and not [a for a in page.all("a") if a.text.startswith("See the")],
          page.one("h1").text)


def test_several_scenarios_name_the_window_they_are_read_with(project):
    project.app().config(SEVERAL).agents().doctor()
    site, echolot = serving(project)
    folder = recordings(project.root.parent / "ci", "feedScroll_iter000.perfetto-trace")
    status, page = look(site, folder)
    chosen = [o.one("input").attrs["value"] for o in page.all("label", "opt") if "checked" in o.one("input").attrs]
    check("the scenario the names say is chosen", chosen == ["feedScroll"], chosen)
    reply = press(site, "elsewhere/read", {"folder": str(folder), "group": "feedScroll", "scenario": "feedScroll"})
    check("started", reply.status == 303, reply.body[:300])
    check("with --scenario, the one chosen", echolot.ran[0][-5:-3] == ["--scenario", "feedScroll"], echolot.ran)


def test_read_them_is_held_against_the_folder_as_it_is_now(project):
    site, echolot = serving(project.ready())
    folder = recordings(project.root.parent / "ci", "coldStart_iter000.perfetto-trace")
    (folder / "coldStart_iter000.perfetto-trace").unlink()
    reply = press(site, "elsewhere/read", {"folder": str(folder), "group": "coldStart", "scenario": "coldStart"})
    check("recordings that went are not read", reply.status == 409 and "no recordings in" in reply.body,
          (reply.status, reply.body[:300]))
    recordings(folder, "other_iter000.perfetto-trace")
    reply = press(site, "elsewhere/read", {"folder": str(folder), "group": "coldStart", "scenario": "coldStart"})
    check("nor ones named otherwise in their place", reply.status == 409 and "no recordings named so" in reply.body,
          (reply.status, reply.body[:300]))
    reply = press(site, "elsewhere/read", {"folder": str(folder), "group": "other", "scenario": "feedScroll"})
    check("a scenario the config does not name", reply.status == 400 and "No such scenario" in reply.body,
          (reply.status, reply.body[:300]))
    check("and nothing ran", echolot.ran == [], echolot.ran)


def test_one_thing_runs_at_a_time(project):
    project.ready()
    a_run(project, "collect", done=1)
    site, echolot = serving(project)
    folder = recordings(project.root.parent / "ci", "coldStart_iter000.perfetto-trace")
    status, page = look(site, folder)
    button = page.one("form", id="far-read").one("button")
    check("the look says why it waits", "disabled" in button.attrs
          and "is running" in page.one("p", "go-hint").text, page.one("p", "go-hint").text)
    reply = press(site, "elsewhere/read", {"folder": str(folder), "group": "coldStart", "scenario": "coldStart"})
    check("and a press is refused", reply.status == 409 and "A check is already running" in reply.body,
          (reply.status, reply.body[:300]))
    check("nothing ran", echolot.ran == [])


def test_an_open_investigation_keeps_recordings_from_being_read(project):
    project.ready().hunt(3, "why is it slow", "open", current=True)
    site, echolot = serving(project)
    folder = recordings(project.root.parent / "ci", "coldStart_iter000.perfetto-trace")
    reply = press(site, "elsewhere/read", {"folder": str(folder), "group": "coldStart", "scenario": "coldStart"})
    check("the button's own reason", reply.status == 409 and "an investigation is open" in reply.body,
          (reply.status, reply.body[:300]))
    check("nothing ran", echolot.ran == [])


def test_a_read_that_fails_says_what_analyze_said(project):
    site, echolot = serving(project.ready(), fail="analyze", says="no trace in it reads")
    folder = recordings(project.root.parent / "ci", "coldStart_iter000.perfetto-trace")
    press(site, "elsewhere/read", {"folder": str(folder), "group": "coldStart", "scenario": "coldStart"})
    page = page_of(site)
    check("the head says the reading did not finish, and the card what is kept (#1603)",
          page.one("h1").text == "The reading did not finish" and page.one("p", id="run-end").text
          == "The recordings are kept, and no report was written from them.", page.one("p", id="run-end").text)
    check("and the command's words", "no trace in it reads" in page.one("pre", "printed").text)


def test_running_words_name_the_folder(project):
    project.ready()
    run = {"status": job.RUNNING, "what": {"do": "elsewhere", "folder": "~/ci"}, "steps": [{"id": "analyze"}]}

    check("what is running, in a sentence", check_mod.running_words(run, None)
          == "The recordings from `~/ci` are being read.")


def test_the_report_of_its_own_says_where_it_came_from(project):
    project.ready()
    out = project.root / ".echolot" / "out" / "elsewhere"
    out.mkdir(parents=True)
    data = known()
    data["traces"] = [str(project.root.parent / "ci" / f"x_iter00{i}.perfetto-trace") for i in range(2)]
    data["generated_at"] = time.strftime("%Y-%m-%dT%H:%M:%S+00:00", time.gmtime(time.time() - 120))
    (out / "report.json").write_text(json.dumps(data), encoding="utf-8")
    said = elsewhere.latest(project.root)
    check("when, from how many, from where", said["plain"].startswith(
        f"Made 2 minutes ago from 2 recordings in `{project.root.parent / 'ci'}`"), said["plain"])
    (out / "report.json").write_text("{", encoding="utf-8")
    check("one that does not read is said", elsewhere.latest(project.root)["verdict"] is None)
    reply = get(site_of(project), "elsewhere")
    check("and its page says so", reply.status == 404 and "does not read" in reply.body, reply.status)


def test_no_report_of_its_own_yet(project):
    reply = get(site_of(project.ready()), "elsewhere")
    check("a page that says how one comes", reply.status == 404 and "Trace files from elsewhere" in reply.body, reply.status)
    check("the server is the one routes table", ui.find("GET", "elsewhere")[0].name == "elsewhere-report")



@pytest.mark.parametrize("code", ["en", "ru"])
def test_the_steps_card_names_the_folder_by_a_short_path_with_the_whole_on_hover(project, code):
    """#1730: the Steps card said the whole absolute path of the folder it
    read, long, and with the local user's name in it. It says the last two
    folders now, the whole path in the name's `title`."""
    project.ready()
    site, _ = serving(project)
    folder = recordings(project.root.parent / "builds" / "ci", "coldStart_iter000.perfetto-trace")
    press(site, "elsewhere/read", {"folder": str(folder), "group": "coldStart", "scenario": "coldStart"})
    end = read(get(site, Cookie=f"echolot-lang={code}").body).one("p", id="run-end")
    name = next(c for c in end.all("code") if c.text.endswith("/ci"))
    check("the short path in the sentence", name.text == "…/builds/ci"
          and str(folder) not in end.text and (code == "en") == ("recording from" in end.text), end.text)
    check("the whole one on hover", name.attrs.get("title") == str(folder), name.attrs)


def test_a_short_folder_is_its_last_two_or_under_home(monkeypatch, tmp_path):
    """`check.short_folder`: in your home `~/…/<name>`, or as it is two
    folders deep; elsewhere the last two after `…/`; a short one as it is."""
    monkeypatch.setattr(check_mod.Path, "home", classmethod(lambda cls: tmp_path))
    check("deep in your home", check_mod.short_folder(str(tmp_path / "a" / "b" / "ci")) == "~/…/ci")
    check("near the top of it", check_mod.short_folder(str(tmp_path / "builds" / "ci")) == "~/builds/ci")
    check("elsewhere, the last two", check_mod.short_folder("/srv/runs/2026/ci") == "…/2026/ci")
    check("a short one as it is", check_mod.short_folder("/srv/ci") == "/srv/ci")
    check("nothing is nothing", check_mod.short_folder(None) is None and check_mod.short_folder("") == "")


def test_a_report_from_elsewhere_that_does_not_read_is_no_entry(project):
    """`elsewhere.entry`: a report.json that is there and does not read
    shows no report on the start page."""
    out = project.ready().root / ".echolot" / "out" / "elsewhere"
    out.mkdir(parents=True)
    (out / "report.json").write_text("{not json", encoding="utf-8")
    check("no entry", elsewhere.entry(project.root, {}) is None)
