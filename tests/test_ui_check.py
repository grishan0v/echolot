#!/usr/bin/env python3
"""The button in `echolot ui`: Check the app, a run in progress, Stop, Check again.

What is pinned here:

  - what a press runs: `collect`, then `analyze --html`, then `compare` once a
    report was there before, each as a person would type it, with the scenario
    and the number of launches as arguments and nothing written to the config;
  - every state of the start page: before a run, each reason the button is
    disabled, a run at each step, stopped, failed at each step, interrupted,
    done, done with a comparison, several scenarios, recordings that wait;
  - that a run is read from files: `collect`'s own progress file says when
    each launch ends, and the page of a server that was never told shows it;
  - one run at a time, and what a second press is told;
  - what the server refuses: a press without the token, from another origin,
    under another name, with a body over the cap.

Nothing here records, needs a phone or the network, or waits on a timer. adb is
the double of `tests/test_ui.py`; the commands a press starts are doubles that
do each command's work at once (`Echolot`), run by the real job in this
process; `compare`, which only reads two reports, is the real one.
"""

from __future__ import annotations

import contextlib
import http.client
import io
import json
import os
import re
import socket
import sys
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import urlencode

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from echolot import check as check_mod  # noqa: E402
from echolot import job, recorder, selftest, state, ui  # noqa: E402
from echolot import main as main_mod  # noqa: E402
from echolot.pages import kit, start_page  # noqa: E402
from tests import answer_fixture as fx  # noqa: E402
from tests import browser  # noqa: E402
from tests import support  # noqa: E402
from tests.support import check  # noqa: E402
from tests.test_report_page import known, read  # noqa: E402
from tests.test_ui import (  # noqa: E402
    ANCHORS, APP, BENCHMARK, DEBUG_ONLY, EMULATOR, HEAD, LAUNCH, LOCKED, ONE, SEVERAL, Adb, Project, get, lines,
    WITHIN, running, setting, site_of, ways,
)

SLOW = LAUNCH + "\nrunner:\n  mode: launch\n  iterations: 5\n  duration_ms: 20000\n"
COOLING = LAUNCH + "\nrunner:\n  cooldown: {max_c: 38}\n"


# The project, the phone and the quiet run log of `tests/test_ui.py`.

@pytest.fixture(autouse=True)
def quiet(monkeypatch):
    monkeypatch.setenv("ECHOLOT_NO_RECORD", "1")


@pytest.fixture
def adb(monkeypatch):
    return Adb(monkeypatch)


@pytest.fixture
def project(tmp_path, monkeypatch, adb) -> Project:
    monkeypatch.chdir(tmp_path)
    return Project(tmp_path)


# --- the commands a press starts, as doubles ---------------------------------------------------

# Where the doubles' pids start: past every pid a process can have (#1116).
NO_PROCESS = support.NO_PROCESS

class Ran:
    """A command that did its work the moment it was started."""

    def __init__(self, code: int, pid: int, waits: int = 0, on_wait=None):
        self.returncode, self.pid, self.code, self.waits, self.on_wait = None, pid, code, waits, on_wait
        self.signals: list[int] = []

    def wait(self, timeout=None):
        import subprocess
        if self.waits > 0 and not self.signals:
            self.waits -= 1
            if self.on_wait:
                self.on_wait()
            raise subprocess.TimeoutExpired("echolot", timeout)
        self.returncode = -2 if self.signals else self.code
        return self.returncode

    def send_signal(self, signum):
        self.signals.append(signum)

    terminate = kill = lambda self: None


class Echolot:
    """`python -m echolot <command>` as the job starts it. `collect` writes
    the recordings and its progress file the way the real one does, `analyze`
    writes a report, and `compare` is the real command, run here.

    `fail` names a command that ends badly with `says`; `fail_at` is the
    launch `collect` stops at; `stop_at` is the launch after which `collect`
    is still running when the job looks, and `pressed` is called then.
    The report `analyze` writes holds a launch of 1.9 s against 0.5 s, of
    `window` with no verdict; or, with a `budget`, a launch of 1.9 s or of
    `window` against it; or, with `no_limit`, a launch of `window` under no
    limit, as a project has right after it is set up.
    """

    def __init__(self, root: Path, *, fail: str | None = None, says: str = "", fail_at: int = 0,
                 stop_at: int | None = None, pressed=None, window: float | None = None, mode: str = "launch",
                 budget: float | None = None, no_limit: bool = False):
        self.root, self.fail, self.says, self.fail_at, self.no_limit = root, fail, says, fail_at, no_limit
        self.stop_at, self.pressed, self.window, self.mode, self.budget = stop_at, pressed, window, mode, budget
        self.ran: list[list[str]] = []

    def __call__(self, argv, **kw):
        check("the same echolot that serves the page, by its module", argv[:3] == [sys.executable, "-m", "echolot"], argv)
        check("in the project's folder", Path(kw["cwd"]) == self.root, kw["cwd"])
        command, args = argv[3], [str(a) for a in argv[4:]]
        self.ran.append([command, *args])
        pid = NO_PROCESS + 5000 + len(self.ran)
        return getattr(self, command)(args, kw["stdout"], pid)

    @staticmethod
    def _named(args: list[str], flag: str) -> str | None:
        return args[args.index(flag) + 1] if flag in args else None

    def collect(self, args, out, pid) -> Ran:
        scenario = self._named(args, "--scenario") or "coldStart"
        n = int(self._named(args, "-n") or 5)
        traces = self.root / ".echolot" / "traces"
        traces.mkdir(parents=True, exist_ok=True)
        progress = self.root / ".echolot" / "log" / "collect.json"
        said = {"scenario": scenario, "mode": self.mode, "started": time.time(), "pid": pid,
                "iterations": None if self.mode == "gradle" else n, "done": 0}

        def tell(**fields) -> None:
            said.update(fields)
            progress.write_text(json.dumps(said), encoding="utf-8")
        tell()
        for i in range(n):
            if self.fail == "collect" and i == self.fail_at:
                out.write(f"device EXAMPLE0001\ncollection error: {self.says}\n".encode())
                tell(finished=time.time(), exit=2, error=self.says)
                return Ran(2, pid)
            if self.stop_at == i:
                # Still recording this launch when the job looks: Stop finds it so.
                return Ran(0, pid, waits=1, on_wait=self.pressed)
            if i == 0:
                for old in traces.glob(f"{scenario}_iter*.perfetto-trace"):
                    old.unlink()
            (traces / f"{scenario}_iter{i:03d}.perfetto-trace").write_bytes(b"x")
            out.write(f"  [{i + 1}/{n}] {scenario}_iter{i:03d}.perfetto-trace\n".encode())
            if self.mode != "gradle":
                tell(done=i + 1)
        tell(finished=time.time(), exit=0, traces=n)
        return Ran(0, pid)

    def analyze(self, args, out, pid) -> Ran:
        if self.fail == "analyze":
            out.write(f"error: {self.says}\n".encode())
            return Ran(2, pid)
        scenario = self._named(args, "--scenario")
        folder = self.root / ".echolot" / "out" / (scenario or "")
        folder.mkdir(parents=True, exist_ok=True)
        data = (known(budget=None, duration=self.window or 1920.0) if self.no_limit else
                known() if self.budget is None else known(budget=self.budget, duration=self.window or 1920.0))
        if scenario:
            data["scenario"] = scenario
        if self.window and self.budget is None and not self.no_limit:
            data["window"]["duration_ms"] = self.window
            del data["verdict"]
        (folder / "report.json").write_text(json.dumps(data), encoding="utf-8")
        out.write(f"→ {folder / 'report.json'}\n".encode())
        return Ran(0, pid)

    def compare(self, args, out, pid) -> Ran:
        if self.fail == "compare":
            out.write(f"error: {self.says}\n".encode())
            return Ran(2, pid)
        said = io.StringIO()
        with recorder.isolated(), contextlib.redirect_stdout(said), contextlib.redirect_stderr(said):
            code = main_mod.main(["compare", *args])
        out.write(said.getvalue().encode())
        return Ran(code, pid)


def serving(project: Project, **how):
    """The site, with the commands of a press as doubles: a press runs them
    to their end before it is answered."""
    site = site_of(project)
    echolot = Echolot(project.root, **how)
    site.spawn = lambda root, name, plan: job.run(root, name, plan, popen=echolot, signals=False)
    return site, echolot


def press(site: ui.Site, path: str = "check", fields: dict | None = None, **headers: str) -> ui.Reply:
    """A form of the server's own page, sent as a browser sends it."""
    sent = {"Host": site.host, "Origin": site.origin, "Sec-Fetch-Site": "same-origin", "Content-Type": ui.FORM, **headers}
    return ui.answer(site, "POST", f"/{site.token}/{path}", sent, urlencode(fields or {}).encode())


def page_of(site: ui.Site):
    reply = get(site)
    check("the start page is drawn", reply.status == 200, reply.body[:300])
    return read(reply.body)


def ran(site: ui.Site) -> list[tuple[str, str, str]]:
    """The rows of the last run as the answer to how far it is says them:
    a run that left the report the board shows has no card on the start page
    (#1565), and that answer keeps its rows."""
    return rows(read(get(site, "check/state").body))


def rows(page) -> list[tuple[str, str, str]]:
    """A run as a list: each step's state, its name and what is said after
    it. The launches are cells, each saying what it is to a reader who does
    not see it; a launch under way whose `collect` names no stages says what
    it is doing over the cells (a macrobenchmark's, beside its name), and
    each is read back here as the row it stands for. The steps after them
    are the list itself."""
    run = (page.all("div", id="run") or [page.one("div", id="run-now")])[0]
    out = []
    head = run.all("p", "lx-now")
    label = head[0].one("span").text if head else ""
    going = run.attrs["data-state"] == "running"
    note = label[:1].lower() + label[1:] + ("…" if going else "") if label else ""
    if run.all("span", "lx-t"):
        how = "now" if going else head[0].attrs["class"].split()[-1]
        out.append((how, run.one("span", "lx-t").text, note))
    else:
        for cells in run.all("ol", "lx-cells"):
            launches = cells.all("li")
            for i, li in enumerate(launches, 1):
                how = li.attrs["class"]
                said = {"done": "recorded", "wait": ""}.get(how)
                if said is None:
                    said = note if how == "now" and note else li.one("span", "vh").text.split(": ", 1)[1]
                out.append((how, f"Launch {i} of {len(launches)}", said))
    for ol in run.all("ol", "run"):
        out += [(li.attrs["class"], li.one("b").text, li.all("span")[-1].text) for li in ol.all("li")]
    return out


def button(page):
    return page.one("button", id="check-go")


def hint(page) -> str:
    return page.one("p", id="check-hint").text


def files(root: Path) -> dict[str, bytes]:
    return {str(p.relative_to(root)): p.read_bytes() for p in sorted(root.rglob("*")) if p.is_file()}


# --- a run written by hand: the page is drawn from files, whoever wrote them ----------------------

def a_run(project: Project, at: str = "collect", *, done: int = 0, launches: int | None = 3, do: str = "record",
          mode: str = "launch", scenario: str = "coldStart", compare: bool = False, pid: int | None = None,
          own: bool = True, end: str | None = None, cooling: str | None = None, ago: float = 30.0) -> dict:
    """The files of a check that got as far as `at`, as the job and `collect`
    leave them: still running under this process's pid unless `end` says how
    it ended or `pid` names a process that is gone."""
    root, now = project.root, time.time()
    names = (["collect"] if do == "record" else []) + ["analyze"] + (["compare"] if compare else [])
    steps = []
    for name in names:
        before = names.index(name) < names.index(at)
        status = "done" if before else "waiting"
        if name == at:
            status = {"failed": "failed", "stopped": "stopped", "done": "done"}.get(end or "", "running")
        step = {"id": name, "argv": ["echolot", name], "shown": f"echolot {name} -c echolot.yml", "status": status}
        if status != "waiting":
            step.update(started=now - ago, log=f".echolot/log/check.{name}.log", pid=NO_PROCESS + 7000 + len(steps))
        if status in ("done", "failed", "stopped"):
            step.update(finished=now - 1, exit=0 if status == "done" else 2)
        steps.append(step)
    out = root / ".echolot" / "out"
    run = {"job": "check", "pid": pid or os.getpid(), "started": now - ago, "finished": (now - 1) if end else None,
           "what": {"do": do, "scenario": scenario, "mode": mode, "launches": launches if do == "record" else None,
                    "report": str(out / "report.json"), "before": str(out / "before.json") if compare else None},
           "steps": steps}
    if end:
        run["end"] = end
    log = root / ".echolot" / "log"
    log.mkdir(parents=True, exist_ok=True)
    (log / "check.json").write_text(json.dumps(run), encoding="utf-8")
    if do == "record" and own:
        said = {"scenario": scenario, "mode": mode, "started": now - ago + 1, "pid": NO_PROCESS + 7000,
                "iterations": None if mode == "gradle" else launches, "done": done}
        if cooling:
            said["cooling"] = cooling
        if at != "collect" or end == "done":
            said.update(finished=now - 2, exit=0, traces=done)
        (log / "collect.json").write_text(json.dumps(said), encoding="utf-8")
    return run


@pytest.fixture
def gone(monkeypatch):
    """Every process but this one is gone: a run under another pid was cut short."""
    monkeypatch.setattr(state, "_alive", lambda pid: pid == os.getpid())


# --- before a run -------------------------------------------------------------------------------

def test_before_a_run_the_button_says_what_a_press_does(project):
    site, echolot = serving(project.ready())
    page = page_of(site)
    go = button(page)
    check("Check the app, the page's one primary button, in its head and the form's own, ready to press",
          go.text == "Check the app" and "disabled" not in go.attrs and go.attrs["class"] == "btn primary"
          and go.attrs["form"] == "check-form" and go in page.one("div", "dash-head").all("button"), go.attrs)
    check("how many launches, about how long, and that the code is not touched",
          hint(page) == "5 launches, about a minute and a half. Nothing in your code changes.", hint(page))
    check("no run is shown, and nothing was started", not page.all("ol", "run") and not echolot.ran)
    check("the step is the button's, so no command is offered to copy", not page.all("code", id="next-cmd")
          and "What to do next" not in page.text)
    runs = [pre.text for pre in setting(page, "What a press runs").all("pre")]
    check("what a press runs is said under All settings, as a person would type it", runs == [
        "echolot collect -c echolot.yml -n 5",
        "echolot analyze .echolot/traces/coldStart_iter*.perfetto-trace -c echolot.yml --html"], runs)


def test_how_long_it_takes_comes_from_the_config(project):
    project.app().config(SLOW).agents().doctor()
    check("the runs times the recording's length, plus the reading: 5 × (20 + 4) + 5 × 2.5 s",
          hint(page_of(site_of(project))) == "5 launches, about 2 minutes. Nothing in your code changes.")
    project.config(ANCHORS)
    check("a command of the project runs it: runs, and its own length",
          hint(page_of(site_of(project))) == "3 runs, about 45 seconds. Nothing in your code changes.")
    project.config(COOLING)
    check("a phone that is held cool may wait before each launch, and the line says for how long at most",
          hint(page_of(site_of(project))) == (
              "5 launches, about a minute and a half. Nothing in your code changes. The phone may also wait to cool "
              "down before each launch: at most 3 minutes each, or less once it stops cooling, so at most 15 minutes "
              "more."), hint(page_of(site_of(project))))


def _collected(cooled_s, scenario="coldStart", exit_=0):
    return {"cmd": "collect", "argv": ["collect"], "exit": exit_, "ms": 60000,
            "facts": {"scenario": scenario, "cooled_s": cooled_s}}


def test_a_typical_wait_for_the_phone_is_what_the_last_sets_waited(project):
    project.ready().config(COOLING)
    _log(project, _collected([0, 60.0, 50.0]), _collected([40.0, 45.0, 0, 30.0, 42.0]),
         _collected([600.0, 600.0], exit_=2), _collected([900.0], scenario="warmStart"))
    check("the median of every launch of the sets that ended well, of this scenario",
          check_mod.cool_s(project.root, "coldStart") == 41.0, check_mod.cool_s(project.root, "coldStart"))
    check("counted in the time, and said with the most a wait can take", hint(page_of(site_of(project))) == (
        "5 launches, about 5 minutes. Nothing in your code changes. That counts the phone cooling down before each "
        "launch: about 40 seconds each the last times, and a wait can take up to 3 minutes."),
          hint(page_of(site_of(project))))


def test_a_set_that_was_stopped_counts_the_waits_it_made(project):
    project.ready().config(COOLING)
    _log(project, _collected([60.0, 50.0], exit_=check_mod.STOPPED_EXIT), _collected([900.0], exit_=2))
    check("the launches a stopped set kept count, a failed set's do not", check_mod.cool_s(project.root, "coldStart")
          == 55.0, check_mod.cool_s(project.root, "coldStart"))


def test_a_phone_that_never_had_to_wait_says_so(project):
    project.ready().config(COOLING)
    _log(project, _collected([0, 0, 0]))
    check("nothing counted, and the line says the last times needed no wait", hint(page_of(site_of(project))).endswith(
        "The phone may wait to cool down before each launch, up to 3 minutes; the last times it did not need to."),
          hint(page_of(site_of(project))))


def test_a_macrobenchmark_may_wait_once_before_its_task_where_max_c_is_set():
    gradle = {"mode": "gradle", "cooldown": {"max_c": 36, "timeout_s": 120}}
    check("once, before the task", check_mod.hint("record", "gradle", None, gradle).endswith(
        "The phone may first wait up to 2 minutes to cool down."))
    check("without max_c it does not wait at all", "cool" not in check_mod.hint(
        "record", "gradle", None, {**gradle, "cooldown": True}))
    check("a cooldown that does not read counts no wait: collect stops on it and says why", "cool" not in check_mod.hint(
        "record", "launch", 3, {"cooldown": {"max_c": "hot"}}))


@pytest.mark.parametrize("seconds, said", [
    (2, "about 5 seconds"), (12, "about 10 seconds"), (47, "about 45 seconds"), (54, "about 55 seconds"),
    (55, "about a minute"), (74, "about a minute"), (80, "about a minute and a half"), (115, "about 2 minutes"),
    (150, "about 2 and a half minutes"), (240, "about 4 minutes"), (290, "about 5 minutes"), (1000, "about 17 minutes")])
def test_a_stretch_of_time_as_a_person_says_it(seconds, said):
    check(f"{seconds} s", check_mod.about(seconds) == said, check_mod.about(seconds))


def test_the_number_of_launches_is_beside_the_button(project):
    """A person sets the number where they press, and the browser holds back
    a press with no number in it, script or not (#1331)."""
    site, echolot = serving(project.ready())
    page = page_of(site)
    form = page.one("form", id="check-form")
    field = form.one("input", id="launches")
    check("the field is the form's own, and its button is the head's", [n.attrs.get("id") for n in form.walk()
          if n.tag in ("input", "button") and n.attrs.get("type") not in ("hidden", "button")] == ["launches"]
          and button(page).attrs["form"] == "check-form", [n.tag for n in form.walk()])
    steps = form.one("span", "step").all("button")
    check("Fewer and More either side of it, for script to show and nothing to send", [
        (b.attrs["aria-label"], b.attrs["data-step"], "hidden" in b.attrs, b.attrs.get("name")) for b in steps]
          == [("Fewer launches", "-1", True, None), ("More launches", "1", True, None)], steps)
    check("it is named by a label a reader sees", form.one("label", **{"for": "launches"}).text == "Launches")
    check("a whole number from 1 to 20, the browser's to check before a press is sent",
          {k: field.attrs.get(k) for k in ("type", "name", "min", "max", "step", "inputmode", "value")} == {
              "type": "number", "name": "launches", "min": "1", "max": "20", "step": "1", "inputmode": "numeric",
              "value": "5"} and "required" in field.attrs and "disabled" not in field.attrs, field.attrs)
    check("what a press of it records and how long it takes is said with it",
          "check-hint" in field.attrs["aria-describedby"].split(), field.attrs)
    check("All settings has no field of its own for it",
          not page.one("div", id="settings").all("input", id="launches"))
    row = setting(page, "Launches in one check")
    check("All settings says where the number starts and what a comparison needs",
          "Set beside the button, from 1 to 20." in row.text
          and "the last check of the same scenario started here" in row.text
          and "runner.iterations in the config, the number echolot collect takes in a terminal" in row.text
          and "a comparison needs four a side, or three against five" in row.text, row.text)
    check("and that the number is not written anywhere",
          "Nothing writes it to echolot.yml or local.yml" in row.text, row.text)
    offers = json.loads(form.attrs["data-offers"])
    hints = offers["record:coldStart"]["hints"]
    check("the line beside the button is there for every number, for the script to show",
          sorted(hints, key=int) == [str(n) for n in range(1, check_mod.MOST + 1)]
          and hints["1"] == "1 launch, about 20 seconds. Nothing in your code changes."
          and hints["10"] == "10 launches, about 3 minutes. Nothing in your code changes.", (hints["1"], hints["10"]))
    check("with the number the field starts at for this choice, and that it takes one",
          offers["record:coldStart"]["n"] == 5 and offers["record:coldStart"]["asks"] is True, offers)
    before = (project.root / "echolot.yml").read_bytes()
    reply = press(site, fields={"what": "record:coldStart", "launches": "7"})
    check("the press is taken", reply.status == 303, reply.body)
    check("it goes to the command as an argument", echolot.ran[0] == [
        "collect", "-c", str(project.root / "echolot.yml"), "-n", "7"], echolot.ran[0])
    check("and the config is as it was, with no local.yml beside it",
          (project.root / "echolot.yml").read_bytes() == before and not (project.root / "local.yml").exists())
    check("seven launches, seven rows", len([r for r in ran(site) if r[1].startswith("Launch")]) == 7)


@pytest.mark.parametrize("launches", ["1", "20"])
def test_the_fewest_and_the_most_launches_are_taken(project, launches):
    site, echolot = serving(project.ready())
    reply = press(site, fields={"what": "record:coldStart", "launches": launches})
    check("the press is taken", reply.status == 303, reply.body)
    check("and recorded as many", echolot.ran[0][-2:] == ["-n", launches], echolot.ran[0])
    check("a row per launch", len([r for r in ran(site) if r[1].startswith("Launch")]) == int(launches))


def test_the_number_of_the_last_check_of_a_scenario_is_where_the_field_starts(project):
    """Check again after ten launches records ten, so the comparison sets ten
    against ten. Kept in the job's own file, nowhere else (#1331)."""
    site, echolot = serving(project.ready(), budget=WITHIN)
    before = (project.root / "echolot.yml").read_bytes()
    check("ten launches are pressed", press(site, fields={"what": "record:coldStart", "launches": "10"}).status == 303)
    page = page_of(site)
    check("the field starts at ten", page.one("input", id="launches").attrs["value"] == "10")
    check("the line beside the button counts ten", hint(page).startswith("10 launches,"), hint(page))
    check("so does what a press runs",
          setting(page, "What a press runs").all("pre")[0].text == "echolot collect -c echolot.yml -n 10")
    check("a press with no number records ten too",
          press(site, fields={"what": "record:coldStart"}).status == 303 and echolot.ran[-3][-2:] == ["-n", "10"],
          echolot.ran)
    check("nothing was written to the config, and no local.yml was made",
          (project.root / "echolot.yml").read_bytes() == before and not (project.root / "local.yml").exists())


@pytest.mark.parametrize("how", ["read", "gradle", "elsewhere", "other", "too many"])
def test_a_last_run_that_chose_no_number_for_the_scenario_leaves_the_configs(project, how):
    project.ready()
    if how == "read":
        a_run(project, "analyze", do="read", end="done")
    elif how == "gradle":
        a_run(project, "collect", mode="gradle", launches=None, end="done", done=3)
    elif how == "elsewhere":
        a_run(project, "analyze", do="elsewhere", end="done")
    elif how == "other":
        a_run(project, "collect", launches=9, scenario="feedScroll", end="done", done=9)
    else:
        a_run(project, "collect", launches=40, end="done", done=40)
    page = page_of(site_of(project))
    check("the field starts at runner.iterations", page.one("input", id="launches").attrs["value"] == "5",
          page.one("input", id="launches").attrs)


def test_a_macrobenchmark_has_no_field_for_the_number(project):
    page = page_of(site_of(project.app().config(BENCHMARK).agents().doctor()))
    check("its test decides how many launches it takes", not page.all("input", id="launches"))
    check("and All settings does not offer one", "Launches in one check" not in page.one("div", id="settings").text)


# A scenario of echolot's own launches beside a macrobenchmark's test.
MIXED = HEAD + """scenarios:
  coldStart:
    window: launch
    budget_ms: 500
  startup:
    start: {name: bindApplication}
    end: {name: first_screen}
    runner:
      mode: gradle
      gradle_task: ":benchmark:connectedBenchmarkAndroidTest"
"""


def test_beside_a_macrobenchmark_its_card_says_the_number_is_not_its_own(project):
    """With script off the field stays beside the button whichever card is
    chosen: the macrobenchmark's card says its test decides the count, and a
    press of it takes no number, whatever the field held."""
    site, echolot = serving(project.app().config(MIXED).agents().doctor(), mode="gradle")
    page = page_of(site)
    check("the field is there for the other card", page.one("form", id="check-form").all("input", id="launches"))
    cards = {c.one("span", "opt-t").text: c.one("span", "opt-d").text for c in page.one("div", "opts").all("label", "opt")}
    check("the macrobenchmark's card says its test decides how many launches it takes",
          cards["startup"].endswith(" " + start_page.own_count()), cards)
    check("the other card does not", start_page.own_count() not in cards["coldStart"], cards)
    offers = json.loads(page.one("form", id="check-form").attrs["data-offers"])
    check("with script, the field is hidden for it", {k: v["asks"] for k, v in offers.items()}
          == {"record:coldStart": True, "record:startup": False}, offers)
    reply = press(site, fields={"what": "record:startup", "launches": "7"})
    check("a press of it is taken", reply.status == 303, reply.body[:300])
    check("and its collect is given no number", echolot.ran[0][0] == "collect" and "-n" not in echolot.ran[0],
          echolot.ran[0])


def test_scenarios_with_no_macrobenchmark_say_nothing_of_one(project):
    site, _ = serving(several(project))
    cards = page_of(site).one("div", "opts").all("label", "opt")
    check("no card says the number is not its own", not any(start_page.own_count() in c.text for c in cards))


def test_with_several_scenarios_each_says_its_own_number(project):
    several(project)
    with open(project.root / "echolot.yml", "a", encoding="utf-8") as f:
        f.write("\nrunner:\n  iterations: 4\n")
    site, echolot = serving(project, budget=WITHIN)
    press(site, fields={"what": "record:coldStart", "launches": "12"})
    page = page_of(site)
    offers = json.loads(page.one("form", id="check-form").attrs["data-offers"])
    check("the scenario checked last starts at its own number, the other at the config's",
          {k: (v["n"], v["asks"]) for k, v in offers.items()} == {"record:coldStart": (12, True),
                                                                  "read:feedScroll": (4, True)}, offers)


def test_the_number_of_launches_starts_at_the_configs_own(project):
    """The button recorded three, the page advised four a side, and the
    answer's Check again recorded `runner.iterations` (#825)."""
    site, echolot = serving(project.app().config(LAUNCH + "\nrunner:\n  iterations: 7\n").agents().doctor())
    page = page_of(site)
    check("the field says the config's number", page.one("input", id="launches").attrs["value"] == "7")
    check("so does what a press runs, marked for the script to follow the field",
          [(pre.text, "data-n" in pre.attrs) for pre in setting(page, "What a press runs").all("pre")][0]
          == ("echolot collect -c echolot.yml -n 7", True))
    check("and the line beside the button", hint(page).startswith("7 launches,"), hint(page))
    check("a press with no number records as many", press(site, fields={"what": "record:coldStart"}).status == 303
          and echolot.ran[0][-2:] == ["-n", "7"], echolot.ran)


@pytest.mark.parametrize("launches", ["0", "21", "-1", "3.5", "three", "999", " 1 2 "])
def test_a_number_of_launches_that_is_none_starts_nothing(project, launches):
    site, echolot = serving(project.ready())
    reply = press(site, fields={"what": "record:coldStart", "launches": launches})
    check("refused, on a page that says what a number is", reply.status == 400 and not echolot.ran
          and "whole number from 1 to 20" in reply.body, (reply.status, reply.body[:200]))
    check("and where to put it right", "put it right in the field beside the button" in reply.body, reply.body[:400])
    check("with the way back", read(reply.body).one("a", "btn").attrs["href"] == f"/{site.token}/")
    check("and no run was left behind", job.read(project.root, "check") is None)


@pytest.mark.parametrize("what", ["read:coldStart", "", "record:startup"])
def test_a_press_that_records_no_launches_of_echolots_is_not_held_to_a_number(project, adb, what):
    """Only a press that records launches echolot counts takes the number:
    one that reads the recordings there, named or left to the page, and a
    macrobenchmark's, whose test decides its launches, start whatever the
    form held beside them."""
    if what == "record:startup":
        site, echolot = serving(project.app().config(BENCHMARK).agents().doctor(), mode="gradle")
    else:
        adb.listing = ""        # no phone: the page reads
        site, echolot = serving(project.ready().traces(n=4))
    reply = press(site, fields={"what": what, "launches": "0"} if what else {"launches": "three"})
    check("the press is taken", reply.status == 303, (reply.status, reply.body[:300]))
    check("and runs what it does without a number", echolot.ran and all("-n" not in argv for argv in echolot.ran)
          and echolot.ran[0][0] == ("collect" if what == "record:startup" else "analyze"), echolot.ran)


# --- the reasons it is disabled -----------------------------------------------------------------

@pytest.fixture
def no_setup(monkeypatch):
    """The server without the addresses that set a project up: where there is
    no config its page keeps the button, disabled, beside the reason."""
    monkeypatch.setattr(ui, "ROUTES", [r for r in ui.ROUTES if not r.name.startswith("setup")])


def blocked(project: Project, site: ui.Site | None = None, echolot: Echolot | None = None) -> str:
    """The reason a press is refused, and a press all the same starts
    nothing. Beside the disabled button the page says it whole, or, where
    the page shows it elsewhere already, a line that points there (#1458):
    a ready line's at its row of the Readiness card, a self-check that did
    not pass at its card. Under a note on the Check card that names the App
    row's step, the line says nothing of it (#1706). A state whose layout has no Check card (setting
    up, a self-check that did not pass, an investigation open) has no check
    to press: its head's
    button takes the step that comes first (#1504)."""
    if site is None:
        site, echolot = serving(project)
    page = page_of(site)
    beside = None
    if page.all("form", id="check-form"):
        check("the button is there, and disabled", "disabled" in button(page).attrs, button(page).attrs)
        beside = hint(page)
        check("the reason is beside it for every reader, not in a tooltip",
              page.one("p", id="check-hint").attrs.get("role") == "status" and "title" not in button(page).attrs)
    else:
        check("no Check card and no check to press: the head's button is the state's own",
              not page.all("button", id="check-go") and not page.all("section", id="check"), page.one("div", "dash").attrs)
    before = files(project.root)
    reply = press(site, fields={"what": "record:coldStart"})
    why = read(reply.body).one("p", "lead").text if reply.status == 409 else ""
    pointers = {f"Not yet: the {row} row under Readiness says what is in the way." for row in ("Phone", "App")}
    pointers.add("Not yet: the self-check comes first.")
    noted = beside == "" and page.one("div", "dash").attrs["data-state"] == "no_app" and page.all("aside", id="setup-first")
    check("a press that reaches the server all the same is refused with the reason whole, which the page says "
          "or points at", reply.status == 409 and (beside is None or beside == why or beside in pointers or noted),
          (reply.status, beside, why))
    check("nothing started, nothing written", not echolot.ran and files(project.root) == before)
    return why


def test_no_phone(project, adb):
    adb.listing = ""
    why = blocked(project.ready())
    check("in the words collect stops with, what to do included", why == (
        "The phone is not ready: adb sees no devices at all. Plug in a phone or start an emulator."), why)


def test_several_phones(project, adb):
    adb.listing = ONE + EMULATOR
    why = blocked(project.ready())
    check("both named", why.startswith("The phone is not ready: several devices connected: EXAMPLE0001, emulator-5554."), why)


def test_a_phone_that_has_not_allowed_debugging(project, adb):
    adb.listing = LOCKED
    check("said", "debugging not authorised" in blocked(project.ready()))


def test_no_adb_on_this_computer(project, adb):
    adb.listing = None
    check("said", blocked(project.ready()).startswith("The phone is not ready: adb not found."))


def test_an_app_that_cannot_be_measured(project):
    why = blocked(project.app(profileable=False).config().agents().doctor())
    check("a recording would show nothing of it", why == (
        f"{APP} cannot be measured yet: a release-like build of it shows nothing of the app in a recording. "
        "Add <profileable android:shell=\"true\" /> inside <application> in "
        "app/src/main/AndroidManifest.xml, then build and install it again."), why)


def test_an_app_with_debug_builds_only(project):
    check("said", "has only debuggable builds" in blocked(project.app(gradle=DEBUG_ONLY).config().agents().doctor()))


def test_no_config(project, no_setup):
    why = blocked(project.app().agents().doctor())
    check("the app is not known yet, and what comes first", why == (
        "Not yet: echolot does not know this app. It needs an echolot.yml, and the step under What to do next "
        "writes one."), why)
    page = page_of(site_of(project))
    check("that step keeps its place, with its command", page.one("code", id="next-cmd").text == "echolot guide setup")
    check("with no scenario there is no number of launches to set", not page.all("input", name="launches"))


def test_a_config_that_does_not_load(project):
    why = blocked(project.app().config(LAUNCH + "  end: {name: x}\n").agents().doctor())
    check("said", why == "Not yet: echolot.yml does not load. What to do next names the line to fix.", why)


def test_a_project_not_set_up(project, no_setup):
    why = blocked(project.app())
    check("said", why.startswith("Not yet: echolot is not set up in this project."), why)
    check("and the step is init", page_of(site_of(project)).one("code", id="next-cmd").text == "echolot init")


def test_a_self_check_that_did_not_pass(project):
    why = blocked(project.app().config().agents().doctor(failed=("the launch window",)))
    check("no report made here could be trusted", "last self-check did not pass" in why, why)


# --- Check computer: doctor's checks from the page (#1469) ---------------------------------------

def gets_one_wrong(ran: list):
    """The self-check over a trace_processor double that reads one number
    wrong: one check fails, one passes, one this machine does not let run."""
    def run(tp_binary=None):
        ran.append(tp_binary)
        return [("frames are counted", None), ("the launch window", "expected 312 ms, got 298 ms"),
                ("a check this machine skips", selftest.SKIPPED + "not here")]
    return run


def test_check_computer_runs_doctors_checks_and_redraws_the_red_row(project, monkeypatch):
    """The card of a computer that did not pass names the check that failed
    by the run log, and its button posts to the route; the route runs
    `doctor`'s checks over the pinned trace_processor, answers with the red
    row and what the check said behind More, and leaves `doctor`'s line in
    the log, which the page reads from then on."""
    project.app().config().agents().doctor(failed=("the launch window",))
    site = site_of(project)
    page = page_of(site)
    card = page.one("article", id="doctor")
    check("the card is dash's state", card.attrs["data-state"] == "pc_failed", card.attrs)
    check("the red row, from the log", [b.text for b in card.all("b")] == ["the launch window"])
    form = card.one("form", id="doctor-form")
    check("the form posts to the route", (form.attrs["method"], form.attrs["action"]) == ("post", site.url("doctor")))
    go = page.one("button", id="doctor-go")
    check("the head's button sends it", go.attrs.get("form") == "doctor-form" and "disabled" not in go.attrs
          and "primary" in go.attrs["class"] and not form.all("button"), go.attrs)
    check("in place of the command to copy", not page.all("code", id="next-cmd"))

    ran: list = []
    monkeypatch.setattr(selftest, "run", gets_one_wrong(ran))
    monkeypatch.delenv("ECHOLOT_NO_RECORD")
    reply = press(site, "doctor", {"rows": "1"})
    check("the rows", reply.status == 200, reply.body[:300])
    rows_ = read(reply.body)
    red = rows_.all("li")
    check("one red row", len(red) == 1 and red[0].one("b").text == "the launch window", reply.body)
    check("its fix line behind More", red[0].one("summary").text.strip() == "More"
          and red[0].one("pre").text == "expected 312 ms, got 298 ms", reply.body)
    check("how many of how many", "1 check of 3 did not pass." in reply.body, reply.body)
    check("over the pinned trace_processor", ran == [None], ran)
    last = recorder.read(project.root / recorder.LOG_FILE)[-1]
    check("doctor's line in the log", (last["cmd"], last["exit"], last["facts"]["failed"], last["facts"]["via"])
          == ("doctor", 1, ["the launch window"], "ui"), last)
    check("the page reads it", [b.text for b in page_of(site).one("article", id="doctor").all("b")]
          == ["the launch window"])


def test_check_computer_that_passes_and_one_that_cannot_run(project, monkeypatch):
    """A press with script off runs the checks and comes back to the start
    page, where the computer is ready and the card gone; a self-check that
    could not run is a red row with the reason, and the log says so."""
    project.app().config().agents().doctor(failed=("the launch window",))
    site = site_of(project)
    monkeypatch.delenv("ECHOLOT_NO_RECORD")
    reply = press(site, "doctor")
    check("back to the start page", reply.status == 303 and dict(reply.headers)["Location"] == site.url("start"))
    page = page_of(site)
    check("the computer is ready", lines(page)["This computer"][0] == "green", lines(page))
    check("and the card is gone", not page.all("article", id="doctor"))
    reply = press(site, "doctor", {"rows": "1"})
    check("all passed, and Refresh", "<li>" not in reply.body and "1 check passed." in reply.body
          and site.url("anew") in reply.body, reply.body)

    def breaks(tp_binary=None):
        raise RuntimeError("trace_processor did not start")
    monkeypatch.setattr(selftest, "run", breaks)
    reply = press(site, "doctor", {"rows": "1"})
    red = read(reply.body).all("li")
    check("one red row with the reason", len(red) == 1 and red[0].one("b").text == "The self-check did not run"
          and red[0].one("pre").text == "trace_processor did not start", reply.body)
    last = recorder.read(project.root / recorder.LOG_FILE)[-1]
    check("recorded as a self-check that did not run", last["facts"]["failed"] == [main_mod.NOT_RUN]
          and last["exit"] == 1 and "trace_processor did not start" in last["error"], last)

    # A Python told to skip asserts would pass every check unseen: refused.
    monkeypatch.setattr(main_mod, "sys", type("Py", (), {"flags": type("Flags", (), {"optimize": 1})}))
    red = read(press(site, "doctor", {"rows": "1"}).body).all("li")
    check("refused, and why", len(red) == 1 and red[0].one("pre").text == main_mod.ASSERTS_SKIPPED, red)


# --- the Readiness card: a row for the computer, the phone and the app (#1458) ------------------

# Three devices adb lists: two phones and an emulator.
THREE = ONE + "EXAMPLE0002          device product:husky model:Pixel_8_Pro device:husky transport_id:3\n" + EMULATOR


def readiness(page) -> list[tuple[str, str, str, str]]:
    """The card's lines, the rows it opens ahead of the ticks (#1490): what
    each is about, its tone, the words under its name, and how it ends: a
    check, More that unfolds its sentence, or More that goes to another
    card. A tick has no words under its name and ends in its check."""
    out = []
    for li in page.one("ul", "ready").all("li"):
        sub = li.all("span", "rd-sub")
        end = "check" if li.all("span", "rd-ok") else "fold" if li.all("details") else "link"
        out.append((li.attrs["data-row"], li.attrs["data-tone"], sub[0].text if sub else "", end))
    return out


def card_of(page, name: str):
    """The card of the grid that holds a part of the page, by its id."""
    return page.one("div", "dash-card", data_card=name)


COMPUTER, PHONE, APP_ROW = (("computer", "green", "", "check"), ("phone", "green", "", "check"),
                           ("app", "green", "", "check"))


@pytest.mark.parametrize("listing, lines, head", [
    ("", [("phone", "red", "Not ready", "fold"), COMPUTER, APP_ROW], "A phone is needed"),
    (ONE, [COMPUTER, PHONE, APP_ROW], "Ready to check the app"),
    (THREE, [("phone", "red", "3 devices", "fold"), COMPUTER, APP_ROW], "Pick a phone to record on"),
], ids=["no device", "one", "three, none picked"])
def test_the_readiness_card_ticks_what_passes_and_opens_a_row_for_what_does_not(project, adb, listing, lines, head):
    adb.listing = listing
    site, _ = serving(project.ready())
    page = page_of(site)
    check("the head: a phone where none is connected, a pick where several are and none is in force",
          page.one("h1").text == head, page.one("h1").text)
    card = card_of(page, "ready")
    check("the card stands where dash.layout puts it: on the right, beside the check",
          card in page.all("div", "dash-col")[1].kids and card_of(page, "check") in page.all("div", "dash-col")[0].kids)
    compact = listing == ONE
    check("titled All ready where all is green, Readiness where a row is open, with Refresh at its head, "
          "an icon named for a screen reader", card.one("h2").text == ("All ready" if compact else "Readiness")
          and card.one("a", "rd-again").attrs["href"] == site.url("anew")
          and card.one("a", "rd-again").attrs["aria-label"] == "Refresh", card.one("h2").text)
    check("a row for what does not pass, ahead of a tick for each that does", readiness(page) == lines, readiness(page))
    names = {"computer": "Computer", "phone": "Phone", "app": "App"}
    check("a tick is its name beside a check, nothing under it",
          [li.one("span", "rd-name").text for li in card.all("li", "rd-tick")]
          == [names[x[0]] for x in lines if x[1] == "green"] and not card.all("li", "rd-tick")[0].all("span", "rd-sub"))
    row = next(li for li in card.all("li") if li.attrs["data-row"] == "phone")
    if not compact:
        check("a phone that is not ready is a red row whose More unfolds why",
              row.one("summary").one("span", "rd-go").text == "More"
              and row.one("p", "rd-says").text.startswith("in the way: The phone is not ready: "), row.text)
        check("the row says nothing the head says", row.one("summary").text.split("in the way:")[-1].strip()
              not in head and "needed" not in row.one("summary").text, row.one("summary").text)
        check("the check's card does not say it again: its line points at the row",
              hint(page) == "Not yet: the Phone row under Readiness says what is in the way."
              and "EXAMPLE000" not in card_of(page, "check").text, hint(page))
    else:
        check("compact: no row, a tick for each, its sentence for a screen reader", not card.all("div", "rd-row")
              and not card.all("details") and len(card.all("li", "rd-tick")) == 3
              and
              row.one("p", "rd-says").attrs["class"] == "vh rd-says"
              and row.one("p", "rd-says").text == "ready: The phone is connected: Pixel_8.", row.text)


def test_with_three_devices_the_list_is_one_tab_stop_and_the_one_recorded_on_is_selected(project, adb):
    adb.listing = THREE
    project.ready()
    (project.root / "local.yml").write_text("runner:\n  device: EXAMPLE0002\n", encoding="utf-8")
    site, _ = serving(project)
    reply = get(site)
    page = read(reply.body)
    check("green: the device local.yml names, a tick, the devices under the ticks",
          readiness(page)[1] == ("phone", "green", "", "check")
          and card_of(page, "ready").one("h2").text == "All ready", readiness(page))
    devs = card_of(page, "ready").one("div", "devs")
    check("one list the arrow keys move along, with the script that moves them",
          "data-rove" in devs.attrs and "[data-rove]" in reply.body)
    buttons = devs.all("button")
    check("each device by its model alone", [b.text for b in buttons] == ["Pixel_8", "Pixel_8_Pro", "sdk_gphone64"],
          [b.text for b in buttons])
    check("the one recorded on, and only it, is selected",
          [b.attrs["aria-pressed"] for b in buttons] == ["false", "true", "false"], [b.attrs for b in buttons])
    check("no device is a Tab stop of its own before the script makes one of the list",
          all("tabindex" not in b.attrs for b in buttons))


@pytest.fixture(scope="module")
def chrome():
    found = browser.find()
    if found is None:
        pytest.skip("no Chrome here to run the page")
    one = browser.Chrome(found)
    try:
        yield one
    finally:
        one.close()


@pytest.mark.parametrize("dark", [False, True], ids=["light", "dark"])
def test_in_a_browser_tab_comes_to_the_selected_device_and_the_arrows_move_on(chrome, project, adb, dark):
    adb.listing = THREE
    project.ready()
    (project.root / "local.yml").write_text("runner:\n  device: EXAMPLE0002\n", encoding="utf-8")
    with running(project) as server:
        tab = chrome.page(1440, 900, reduce=True, dark=dark)
        try:
            tab.goto(f"http://{ui.HOST}:{server.site.port}/{server.site.token}/")
            devs = "[...document.querySelectorAll('.devs button')]"
            check("one Tab stop: the selected device", tab.eval(f"{devs}.map(b => b.tabIndex)") == [-1, 0, -1])
            tab.eval(f"{devs}[1].focus()")
            for kind in ("keyDown", "keyUp"):
                tab.send("Input.dispatchKeyEvent", {"type": kind, "key": "ArrowDown", "code": "ArrowDown",
                                                    "windowsVirtualKeyCode": 40})
            check("down goes to the next device, which takes Tab from then on",
                  tab.eval(f"{devs}.indexOf(document.activeElement)") == 2
                  and tab.eval(f"{devs}.map(b => b.tabIndex)") == [-1, -1, 0])
            look = tab.eval(f"(() => {{ const s = getComputedStyle({devs}[1]), o = getComputedStyle({devs}[0]);"
                            " return [s.backgroundColor, s.outlineStyle, s.outlineWidth, o.backgroundColor]; })()")
            hi = tab.eval("getComputedStyle(document.documentElement).getPropertyValue('--hi').trim()")
            check("the selected device has the selected surface and a 1 px ring; the others no surface",
                  look[1:3] == ["solid", "1px"] and look[3] == "rgba(0, 0, 0, 0)" and look[0] != look[3] and hi, (look, hi))
            check("each device that can be picked shows a radio's ring, so it reads as one to pick",
                  tab.eval(f"{devs}.map(b => !!b.querySelector('.dv-pick') && b.querySelector('.dv-pick')"
                           ".getBoundingClientRect().width > 0)") == [True, True, True])
            tab.eval(f"{devs}[0].click()")
            pressed = None
            for _ in range(100):
                try:
                    pressed = tab.eval(f"document.readyState === 'complete' && {devs}.map(b => b.ariaPressed)")
                except RuntimeError:
                    pressed = None  # the page is being replaced
                if pressed == ["true", "false", "false"]:
                    break
                time.sleep(0.05)
            check("a click picks it: the page comes back with it in force, and local.yml names it",
                  pressed == ["true", "false", "false"] and "device: EXAMPLE0001" in
                  (project.root / "local.yml").read_text(encoding="utf-8"), pressed)
        finally:
            tab.close()


# Where an element stands in the card's grid: its icon's left edge and its
# text's, from the left edge of the box it sits in, and the card's height.
_GRID = """(() => {
  const card = document.querySelector('.start-ready').closest('.dash-card') || document.querySelector('.start-ready');
  const at = (box, el) => Math.round(el.getBoundingClientRect().left - box.getBoundingClientRect().left);
  const row = document.querySelector('.ready .rd-row');
  const devs = document.querySelector('.devs');
  const dv = devs && devs.querySelector('.dv:not(.dv-off)');
  return {height: Math.round(card.getBoundingClientRect().height),
          row: row && [at(row, row.querySelector('svg')), Math.round(row.querySelector('svg').getBoundingClientRect().width),
                       at(row, row.querySelector('.rd-tx'))],
          dev: dv && [at(devs, dv.querySelector('svg')), at(devs, dv.querySelector('.dv-name')),
                      Math.round(dv.getBoundingClientRect().height)],
          again: (() => { const r = document.querySelector('.rd-again').getBoundingClientRect(); return [r.width, r.height]; })()};
})()"""


@pytest.mark.parametrize("listing, picked", [(ONE, None), ("", None), (THREE, "EXAMPLE0002")],
                         ids=["all green", "no phone", "three devices"])
def test_in_a_browser_the_readiness_card_is_compact_and_its_rows_stand_on_the_12_40_grid(chrome, project, adb, listing,
                                                                                         picked):
    """The prototype's card (#1490): about 100 px high with everything
    green, a row's 16 px icon at 12 and its words at 40, a device's the
    same in the list, and Refresh a 32 px square."""
    adb.listing = listing
    project.ready()
    if picked:
        (project.root / "local.yml").write_text(f"runner:\n  device: {picked}\n", encoding="utf-8")
    with running(project) as server:
        tab = chrome.page(1440, 900, reduce=True)
        try:
            tab.goto(f"http://{ui.HOST}:{server.site.port}/{server.site.token}/")
            got = tab.eval(_GRID)
        finally:
            tab.close()
    check("Refresh is a 32 px square", got["again"] == [32, 32], got)
    if listing == ONE:
        check("compact: no row, and the card about the prototype's 100 px high", got["row"] is None
              and got["height"] <= 120, got)
    elif listing == "":
        check("the phone's row: a 16 px icon at 12, its words at 40", got["row"] == [12, 16, 40], got)
    else:
        check("a device: its icon at 12, its name at 40, the row 32 px high", got["dev"] == [12, 40, 32], got)


def test_a_computer_that_did_not_pass_goes_to_its_self_check(project):
    """On a page whose head says the self-check did not pass, the computer's
    row says what is wrong, as a red App or Phone row does (#1673), and its
    More goes to the card whose button runs the check: the sentence behind
    it would send the reader to a terminal."""
    site, _ = serving(project.app().config().agents().doctor(failed=("the launch window",)))
    page = page_of(site)
    check("the head says it", page.one("h1").text == "This computer did not pass its self-check")
    check("the row is red, says what is wrong, and goes to the card",
          readiness(page)[0] == ("computer", "red", "Self-check did not pass", "link")
          and page.one("ul", "ready").one("a", "rd-go").attrs["href"] == "#doctor"
          and page.all("article", id="doctor"), readiness(page))
    check("Check computer is the head's button still", page.one("button", id="doctor-go").attrs.get("form") == "doctor-form")
    check("and the Check card is not drawn: the state's layout has none (#1504)", not page.all("section", id="check"))
    ru = read(get(site, Cookie="echolot-lang=ru").body)
    check("in Russian too", readiness(ru)[0] == ("computer", "red", "Самопроверка не прошла", "link"), readiness(ru))


def test_in_a_browser_a_check_computer_that_passes_brings_the_whole_page_to_the_new_verdict(chrome, project,
                                                                                           monkeypatch):
    """With script on, a press whose checks all pass does not stop at the
    card: the head and Readiness said the computer failed, and the page
    goes to Refresh, which reads the new verdict, so none of it says so any
    more (#1672)."""
    project.app().config().agents().doctor(failed=("the launch window",))
    monkeypatch.setattr(selftest, "run", lambda tp_binary=None: [("frames are counted", None)])
    monkeypatch.delenv("ECHOLOT_NO_RECORD")
    with running(project) as server:
        tab = chrome.page(1280, 900, reduce=True)
        try:
            tab.goto(f"http://{ui.HOST}:{server.site.port}/{server.site.token}/")
            check("the head says it failed", tab.eval("document.querySelector('h1').textContent")
                  == "This computer did not pass its self-check")
            tab.eval("document.getElementById('doctor-go').click()")
            got = None
            for _ in range(200):
                try:
                    got = tab.eval("document.readyState === 'complete' && [document.querySelector('h1').textContent,"
                                   " !!document.getElementById('doctor'),"
                                   " !!document.querySelector('.ready li[data-row=computer][data-tone=red]')]")
                except RuntimeError:
                    got = None  # the page is being replaced
                if got and got[1:] == [False, False]:
                    break
                time.sleep(0.05)
        finally:
            tab.close()
    check("the whole page reads the new verdict: no failed head, no card, no red Computer row",
          got and got[0] != "This computer did not pass its self-check" and got[1:] == [False, False], got)


def test_a_row_that_is_not_checked_or_says_more_than_it_shows_keeps_its_sentence_behind_more(project):
    site, _ = serving(project.app().config().agents())
    page = page_of(site)
    check("a computer never checked: not checked, and what checks it behind More",
          readiness(page)[0] == ("computer", "grey", "Not checked yet", "fold")
          and "echolot doctor" in page.one("ul", "ready").all("li")[0].one("p", "rd-says").text, readiness(page))


def test_an_open_investigation(project):
    project.ready().traces().report().hunt(1, "why is it slow", "open", current=True)
    why = blocked(project)
    check("an agent is at work, and a check would be mixed into its rounds", why.startswith(
        'Not now: an investigation is open ("why is it slow"), and an agent works with this app\'s recordings.'), why)


def test_a_recording_started_elsewhere(project):
    project.ready()
    log = project.root / ".echolot" / "log"
    (log / "collect.json").write_text(json.dumps({
        "scenario": "coldStart", "mode": "launch", "started": time.time() - 20, "pid": os.getpid(),
        "iterations": 5, "done": 1}), encoding="utf-8")
    why = blocked(project)
    check("what is running, how far, and that it was not this page", why == (
        "Not now: a recording of coldStart is already running, started from a terminal or by an agent: "
        "1 of 5 recorded so far. Wait for it to end, then press Refresh."), why)
    check("no Stop: it is not the page's to stop", not [b for b in page_of(site_of(project)).all("button") if b.text == "Stop"])


def test_a_profileable_build_on_the_phone_is_checked_though_no_source_manifest_has_the_tag(project, adb):
    """A plugin puts `<profileable>` into the merged manifest of the build
    type it makes, and no source manifest has it (#1281). The page measures
    what is installed, and asks the phone about it."""
    adb.builds[APP] = selftest._binary_manifest(profileable=True)
    site, echolot = serving(project.app(profileable=False).config().agents().doctor())
    page = page_of(site)
    check("the button is ready", "disabled" not in button(page).attrs, hint(page))
    tone, text = lines(page)["The app"]
    check("the app's line is green", tone == "green" and "can be measured" in text, text)
    check("the phone was asked about the build of the config's package",
          any("echolot-apk" in a[-1] and f"pm path {APP}" in a[-1] for a in adb.asked), adb.asked)
    check("and a press is taken", press(site, fields={"what": "record:coldStart"}).status == 303 and echolot.ran)


def test_a_debuggable_build_on_the_phone_can_be_traced_too(project, adb):
    adb.builds[APP] = selftest._binary_manifest(debuggable=True)
    site, _ = serving(project.app(profileable=False).config().agents().doctor())
    check("the button is ready", "disabled" not in button(page_of(site)).attrs)


def test_a_build_on_the_phone_that_cannot_be_traced_is_named(project, adb):
    """Neither profileable nor debuggable, and the source manifest without the
    tag: red, and it says what to add where."""
    adb.builds[APP] = selftest._binary_manifest()
    why = blocked(project.app(profileable=False).config().agents().doctor())
    check("it names the build on the phone, and what to add where", why == (
        f"{APP} cannot be measured yet: the build of it installed on the phone is neither profileable nor "
        "debuggable, and a recording of it shows nothing of the app. Add <profileable android:shell=\"true\" /> "
        "inside <application> in app/src/main/AndroidManifest.xml, then build and install it again."), why)


def test_a_build_on_the_phone_older_than_the_tag_in_the_source_asks_for_the_install_alone(project, adb):
    """The tag is in the source manifest, the build on the phone predates it
    (#1306): the line is red, as the build installed is what a recording
    shows, and asks to build and install, not for the edit already made."""
    adb.builds[APP] = selftest._binary_manifest()
    why = blocked(project.app(profileable=True).config().agents().doctor())
    check("the source has the tag, the build on the phone is older: build and install", why == (
        f"{APP} cannot be measured yet: the build of it installed on the phone is neither profileable nor "
        "debuggable, and a recording of it shows nothing of the app. app/src/main/AndroidManifest.xml already "
        "has <profileable android:shell=\"true\" />, and the build on the phone was made before it: build the "
        "app and install it again."), why)
    check("no edit is asked for", "Add " not in why and "inside <application>" not in why, why)


def test_before_setup_the_app_line_reads_the_build_on_the_phone_too(project, adb):
    """No `echolot.yml` yet: the package is the one the build script installs,
    and the phone is asked about it as it is after **Set it up**, so one
    state reads the same before and after it (#1306)."""
    adb.builds[APP] = selftest._binary_manifest()
    page = page_of(site_of(project.app(profileable=True)))
    tone, text = lines(page)["The app"]
    check("red before setup, though the source has the tag", tone == "red" and (
        f"{APP} cannot be measured yet: the build of it installed on the phone is neither profileable nor "
        "debuggable") in text, text)
    check("and it asks for the build and the install alone", "was made before it: build the app and install "
          "it again" in text and "inside <application>" not in text, text)
    check("the phone was asked about the package scan read",
          any("echolot-apk" in a[-1] and f"pm path {APP}" in a[-1] for a in adb.asked), adb.asked)
    page = page_of(site_of(project.config().agents().doctor()))
    check("after setup the line says the same", lines(page)["The app"] == (tone, text), (lines(page), text))


def test_before_setup_a_build_on_the_phone_without_the_tag_anywhere_is_red(project, adb):
    adb.builds[APP] = selftest._binary_manifest()
    tone, text = lines(page_of(site_of(project.app(profileable=False))))["The app"]
    check("red, naming the build on the phone and the edit", tone == "red" and "installed on the phone is "
          "neither profileable nor debuggable" in text and "inside <application>" in text, text)


def test_before_setup_a_profileable_build_on_the_phone_is_green_before_and_after(project, adb):
    adb.builds[APP] = selftest._binary_manifest(profileable=True)
    before = lines(page_of(site_of(project.app(profileable=False))))["The app"]
    check("green before setup", before[0] == "green" and "can be measured" in before[1], before)
    after = lines(page_of(site_of(project.config().agents().doctor())))["The app"]
    check("and after it", after[0] == "green" and "can be measured" in after[1], after)


def test_before_setup_with_no_build_on_the_phone_the_sources_decide(project, adb):
    tone, text = lines(page_of(site_of(project.app(profileable=True))))["The app"]
    check("the source manifest's tag: green", tone == "green", text)
    check("the phone was asked, and had none", any("echolot-apk" in a[-1] for a in adb.asked), adb.asked)
    adb.listing = ""
    adb.asked.clear()
    tone, text = lines(page_of(site_of(project.app(profileable=False))))["The app"]
    check("no phone: the sources', red without the tag", tone == "red" and "release-like build" in text, text)
    check("and nothing but the list of devices was asked", all(a[:2] == ["adb", "devices"] for a in adb.asked),
          adb.asked)


def test_with_no_build_on_the_phone_the_sources_decide(project, adb):
    why = blocked(project.app(profileable=False).config().agents().doctor())
    check("as before: the source manifest lacks the tag", why.startswith(
        f"{APP} cannot be measured yet: a release-like build of it shows nothing of the app in a recording."), why)
    check("the phone was asked, and had none", any("echolot-apk" in a[-1] for a in adb.asked), adb.asked)
    site, _ = serving(project.app(profileable=True))
    check("and a source manifest with the tag is ready", "disabled" not in button(page_of(site)).attrs)


def test_with_no_phone_the_phone_is_not_asked_about_the_build(project, adb):
    adb.listing = ""
    adb.builds[APP] = selftest._binary_manifest()
    page = page_of(serving(project.app(profileable=True).config().agents().doctor())[0])
    check("the app's line is the sources'", lines(page)["The app"][0] == "green", lines(page))
    check("nothing but the list of devices was asked", all(a[:2] == ["adb", "devices"] for a in adb.asked), adb.asked)


def test_while_a_recording_runs_the_phone_is_not_asked_about_the_build(project, adb):
    """A read of the APK on the phone would run beside the launches it measures."""
    a_run(project.ready(), "collect", done=1)
    page_of(site_of(project))
    check("only the list of devices", adb.asked and all(a[:2] == ["adb", "devices"] for a in adb.asked), adb.asked)


def test_a_grey_line_stops_nothing(project):
    """A config whose code is elsewhere: the app is not known, which is grey."""
    site, echolot = serving(project.config().agents().doctor())
    check("the button is ready", "disabled" not in button(page_of(site)).attrs)
    check("and a press is taken", press(site, fields={"what": "record:coldStart"}).status == 303 and echolot.ran)


# --- a press, to its end ------------------------------------------------------------------------

def test_a_press_records_reads_and_shows_the_short_version(project):
    site, echolot = serving(project.ready(), budget=WITHIN)
    reply = press(site, fields={"what": "record:coldStart"})
    check("the browser is sent to the start page, where the run is", reply.status == 303 and reply.body == ""
          and dict(reply.headers)["Location"] == f"/{site.token}/", (reply.status, reply.headers))
    config = str(project.root / "echolot.yml")
    traces = [str(project.root / ".echolot" / "traces" / f"coldStart_iter00{i}.perfetto-trace") for i in range(5)]
    check("collect with runner.iterations launches, then analyze over each recording by name, as a page too",
          echolot.ran == [["collect", "-c", config, "-n", "5"], ["analyze", *traces, "-c", config, "--html"]], echolot.ran)
    check("every launch recorded, the recordings read", ran(site) == [
        *[("done", f"Launch {i} of 5", "recorded") for i in range(1, 6)], ("done", "Reading the recordings", "done")],
        ran(site))
    page = page_of(site)
    check("done: the report is on show, and the run has no card of its own beside it (#1565)",
          not page.all("div", id="run") and not page.all("section", id="run-card") and page.all("section", id="board"))
    check("no comparison: there was no report before", not page.all("p", id="run-compare"))
    see = [a for a in page.all("a") if a.text.startswith("See the report")]
    check("See the report is said once, at the board's foot, not beside the form too (#1565)", len(see) == 1
          and "bd-go" in see[0].attrs["class"] and see[0].attrs["href"] == f"/{site.token}/report"
          and get(site, "report").status == 200, [a.attrs for a in see])
    check("and Check again is the head's button, the form's: within its limit there is no Dig deeper",
          button(page).text == "Check again" and button(page).attrs["class"] == "btn primary"
          and button(page).attrs["form"] == "check-form" and not page.all("a", id="dash-go"), button(page).attrs)
    check("a page that shows a run that ended does not load itself again", "http-equiv" not in get(site).body.split("</head>")[0]
          .replace('http-equiv="Content-Security-Policy"', ""))


@pytest.mark.parametrize("over", [True, False])
def test_a_run_that_left_its_report_leaves_no_second_launches_card(project, over):
    """Right after a check ends, the page is the report's: the board says the
    counts and, at its foot, See the report. The run had a card of its own
    under the Launches card, with the same title, the board's counts again
    and a second See the report beside Check again (#1565)."""
    project.ready().traces().report(within=not over)
    a_run(project, "analyze", done=3, end="done")
    page = page_of(site_of(project))
    check("the report's state", page.one("div", "dash").attrs["data-state"] == ("regress" if over else "report_ok"))
    check("no card of the run", not page.all("div", id="run") and not page.all("section", id="run-card"))
    titles = [h.text for card in page.all("div", "dash-card") for h in card.all("h2")]
    check("no two cards share a title", len(titles) == len(set(titles)) and "Launches" in titles, titles)
    see = [a for a in page.all("a") if a.text.startswith("See the report")]
    check("See the report once, at the board's foot", len(see) == 1 and "bd-go" in see[0].attrs["class"],
          [a.attrs for a in see])
    a_run(project, "analyze", done=3, end="stopped")
    page = page_of(site_of(project))
    check("a run that ended without its report keeps its card", page.all("div", id="run"))


def test_check_again_compares_with_the_report_before_it(project):
    project.ready().traces().report(within=True)
    earlier = (project.root / ".echolot" / "out" / "report.json").read_bytes()
    site, echolot = serving(project, window=1500.0, budget=WITHIN)
    page = page_of(site)
    check("once a report exists the head's button is Check again, the form's",
          button(page).text == "Check again" and "primary" in button(page).attrs["class"]
          and button(page).attrs["form"] == "check-form")
    check("and the line says a comparison follows: five against three is enough to tell a change (#825)", hint(page) == (
        "5 launches, about a minute and a half, then a comparison with the report before it. Nothing in your code "
        "changes."), hint(page))
    three = json.loads(page.one("form", id="check-form").attrs["data-offers"])["record:coldStart"]["hints"]["3"]
    check("and what three against three can say, where three is typed", three == (
        "3 launches, about a minute, then a comparison with the report before it. Nothing in your code changes. "
        "To tell a change from chance it takes four launches a side: All settings has the number."), three)
    check("what a press runs ends with compare", setting(page, "What a press runs").all("pre")[-1].text
          == "echolot compare .echolot/out/before.json -c echolot.yml --html")
    check("pressed", press(site, fields={"what": "record:coldStart"}).status == 303)
    before = project.root / ".echolot" / "out" / "before.json"
    check("the report before it was kept beside the new one", before.read_bytes() == earlier)
    check("and compare was given it, after the two others", [r[0] for r in echolot.ran] == ["collect", "analyze", "compare"]
          and echolot.ran[2] == ["compare", str(before), "-c", str(project.root / "echolot.yml"), "--html"], echolot.ran[2])
    written = json.loads((project.root / ".echolot" / "out" / "comparison.json").read_text())
    check("what compare writes is kept where it writes it",
          (project.root / ".echolot" / "out" / "comparison.md").is_file() and written["kind"] == "comparison")
    check("with its plain reading and the page of it", "plain" in written
          and (project.root / ".echolot" / "out" / "comparison.html").is_file())
    check("the comparison is a row of the run", ran(site)[-1] == ("done", "Comparing with the report before it", "done"))
    page = page_of(site)
    check("and the Check card says what it found, the run having no card (#1565)",
          page.one("section", id="check").all("p", id="run-compare") and not page.all("div", id="run"))
    said = page.one("p", id="run-compare").text
    verdict = written["plain"]["verdict"]
    check("one sentence says a comparison was made, in the words of its plain reading", said
          == f"It was compared with the report before it. {verdict['headline']}. {verdict['text']} See what changed"
          and verdict["headline"] == "Faster by 0.4 s", said)
    check("the new report is the one on show, in the head (#1516)", "1.5 s" in page.one("h1").text, page.one("h1").text)
    link = page.one("p", id="run-compare").one("a")
    check("and a link leads to the page of the comparison", link.attrs["href"] == f"/{site.token}/after")
    after = read(get(site, "after").body)
    check("which says the same, as a page", after.one("h1").text == "Faster by 0.4 s"
          and [a.text for a in ways(after)] == ["Overview", "Report", "Comparison"]
          and after.one("nav", "rail").one("a", aria_current="page").text == "Comparison")


# A verdict a Russian page says holds none of the reading's English (#1574): no
# word of three Latin letters, no "ms", no figure with a decimal point.
NOT_RUSSIAN = re.compile(r"[A-Za-z]{3,}|\bms\b|\d\.\d")


@pytest.mark.parametrize("window, headline", [(1500.0, "Быстрее на 0,4 с:"), (1950.0, "Явного изменения нет."),
                                              (None, "С обеих сторон одни и те же записи.")])
def test_a_russian_check_card_says_the_comparison_in_russian(project, window, headline):
    """#1574, #1590: the verdict from the comparison's facts, its direction
    said once, a move's two times after a colon; what was compared named."""
    # Within the limit, where the Check card says the comparison: over it, the
    # Before and after card says it in the Check card's place (#1462).
    project.ready().traces().report()
    site, _ = serving(project, window=window, budget=5000.0)
    press(site, fields={"what": "record:coldStart"})
    english = read(get(site).body).one("p", id="run-compare").text
    said = read(get(site, Cookie="echolot-lang=ru").body).one("p", id="run-compare").text.replace("\u00a0", " ")
    check("it says what was compared", said.startswith("Этот отчёт сравнили с предыдущим. ")
          and "Его сравнили" not in said, said)
    verdict = said[said.index(".") + 1:said.rindex("Посмотреть")].strip()
    check("the verdict, from the comparison's facts", verdict.startswith(headline + " "), verdict)
    check("its direction said once", len(re.findall(r"(?i)быстрее|медленнее", verdict)) <= 1, verdict)
    check("and none of the reading's English", not NOT_RUSSIAN.search(verdict), verdict)
    check("the English page says the reading's words", "It was compared with the report before it. " in english
          and "Measured on" in english or window is None, english)


@pytest.mark.parametrize("code, sub, said", [
    ("en", "It went from 170 ms to 400 ms, 135% more", "went from 170 ms to 400 ms, 135% more."),
    ("ru", "Было 170 мс, стало 400 мс (+135 %)", "было 170 мс, стало 400 мс (+135 %).")])
def test_a_comparison_under_a_second_says_its_times_in_whole_ms(project, code, sub, said):
    """#1643: a move from 170 to 400 ms read «Было 0,2 с, стало 0,4 с
    (+136 %)», a share the two figures do not give. The comparison's head
    and its chart say whole milliseconds; so does the start page, whose
    head the held slowdown is within the limit too (#1690)."""
    project.ready().traces().report(data=known(budget=5000.0, duration=170.0))
    site, _ = serving(project, window=400.0, budget=5000.0)
    press(site, fields={"what": "record:coldStart"})
    lang = {"Cookie": f"echolot-lang={code}"}
    start = read(get(site, **lang).body)
    line = start.one("p", "dash-sub").text.replace("\u00a0", " ")
    check("the start page's head says both in whole milliseconds", sub in line
          and start.one("h1").text.replace("\u00a0", " ").endswith("230 " + ("ms" if code == "en" else "мс"))
          and not start.all("p", id="run-compare"), line)
    after = read(get(site, "after", **lang).body)
    lead = after.one("p", "lead").text.replace("\u00a0", " ")
    head = after.one("h1").text.replace("\u00a0", " ")
    check("the comparison's head says them in whole milliseconds", said.lower() in lead.lower()
          and head.endswith("230 " + ("ms" if code == "en" else "мс")), (head, lead))
    figure = after.one("div", "cmp-fig")
    bars = [r.one("div", "cr-v").one("b").text.replace("\u00a0", " ") for r in figure.all("div", "cr")[1:]]
    unit = "ms" if code == "en" else "мс"
    check("and its bars", bars == [f"170 {unit}", f"400 {unit}"], bars)
    axis = figure.text.replace("\u00a0", " ")
    check("on an axis in milliseconds", unit in axis and not re.search(r"\d[.,]\d+ (s|с)\b", axis), axis)


@pytest.mark.parametrize("code, said, kept", [
    ("en", "Within the limit. The launch takes 400 ms; you allowed 5 s.", "You allowed 5.0 s."),
    ("ru", "В пределах лимита. Запуск длится 400 мс, вы задали 5 с.", "Вы задали 5,0 с.")])
def test_the_limit_s_note_under_a_head_in_ms_says_ms(project, code, said, kept):
    """#1647: under «Медленнее на 230 мс», the note of the limit said
    «Запуск длится 0,4 с. Вы задали 5,0 с». On the comparison's page it
    takes the head's unit, and the limit as it was set; the report's page
    keeps its seconds. Under a bold «В пределах лимита.» neither page says
    so again."""
    project.ready().traces().report(data=known(budget=5000.0, duration=170.0))
    site, _ = serving(project, window=400.0, budget=5000.0)
    press(site, fields={"what": "record:coldStart"})
    lang = {"Cookie": f"echolot-lang={code}"}
    notes = read(get(site, "after", **lang).body).one("ul", "notes").text.replace("\u00a0", " ")
    check("the comparison's note says it in whole milliseconds", said in notes, notes)
    report = read(get(site, "report", **lang).body).text.replace("\u00a0", " ")
    check("the report's page keeps its seconds", kept in report and said not in report)
    check("and neither says it is within the limit twice", "so it is within" not in notes + report
          and "так что это в пределах" not in notes + report)


@pytest.mark.parametrize("code", ["en", "ru"])
def test_a_held_slowdown_with_no_limit_lays_out_the_regression(project, code):
    """#1690: with no time limit, as every project has right after it is
    set up, a press that records a launch 68% slower than the report before
    left the page on "No time limit" with Check again, the change said only
    in grey under the Check card. The page heads with the change, as the
    comparison's page does, the two times under it, Dig deeper the one
    press, and the Before and after card beside the board."""
    project.ready().traces().report(data=known(budget=None, duration=423.0))
    site, _ = serving(project, window=712.0, no_limit=True)
    press(site, fields={"what": "record:coldStart"})
    lang = {"Cookie": f"echolot-lang={code}"}
    page = read(get(site, **lang).body)
    head, sub = (page.one(*tag).text.replace("\u00a0", " ") for tag in (("h1",), ("p", "dash-sub")))
    after = read(get(site, "after", **lang).body).one("h1").text.replace("\u00a0", " ")
    check("the head is the change, as the comparison's page heads",
          head == after == {"en": "Slower by 289 ms", "ru": "Медленнее на 289 мс"}[code], (head, after))
    check("its line the two times", ("423 ms" if code == "en" else "423 мс") in sub
          and ("712 ms" if code == "en" else "712 мс") in sub, sub)
    check("Dig deeper is the head's press", page.one("div", "dash-act").one("button").text.strip()
          == {"en": "Dig deeper", "ru": "Копать глубже"}[code], page.one("div", "dash-act").text)
    check("the Before and after card, and no grey line about it under the Check card",
          page.all("section", id="before-after") and not page.all("p", id="run-compare"))
    card = page.one("section", id="before-after")
    bars = [b.text.replace("\u00a0", " ") for b in card.all("b")]
    unit = "ms" if code == "en" else "мс"
    check("in the head's unit, whole milliseconds", bars == [f"423 {unit}", f"712 {unit}"], bars)
    # The move and how sure the comparison is, the head's line says, and the
    # card's foot not (#1711, #1729).
    few = {"en": "too few launches to be sure", "ru": "мало запусков для уверенности"}[code]
    check("how sure, in the head's line", sub.endswith(" · " + few), sub)
    check("and the card's foot says neither the move nor how sure", not card.all("p", "ba-d")
          and f"+289 {unit}" not in card.text.replace("\u00a0", " ") and few not in card.text, card.text)


@pytest.mark.parametrize("code, moved", [("en", "+289 ms (+68%)"), ("ru", "+289 мс (+68 %)")])
def test_a_slowdown_over_the_limit_keeps_the_move_at_the_card_s_foot(project, code, moved):
    """#1729: a report over its limit heads with its time, not the change,
    so the Before and after card's foot says the move and how sure, as
    before."""
    project.ready().traces().report(data=known(budget=500.0, duration=423.0))
    site, _ = serving(project, window=712.0, budget=500.0)
    press(site, fields={"what": "record:coldStart"})
    card = read(get(site, **{"Cookie": f"echolot-lang={code}"}).body).one("section", id="before-after")
    foot = card.one("p", "ba-d")
    check("the move and how sure at the card's foot", foot.one("span", id="ba-moved").text.replace("\u00a0", " ")
          == moved and foot.all("span", id="ba-sure"), foot.text)


@pytest.mark.parametrize("code, moved", [("en", "−20 ms (−3%)"), ("ru", "−20 мс (−3 %)")])
def test_a_move_under_the_heads_least_step_is_said_in_whole_milliseconds(project, code, moved):
    """#1701: a launch 20 ms faster than the report before, 0.71 s and then
    0.69 s, both over the limit, put "−under 0.1 s" at the foot of the
    Before and after card: a minus before "under", and a figure the page
    has hidden. A move the head's digits would say only as under their
    least step is said in whole milliseconds."""
    project.ready().traces().report(data=known(budget=500.0, duration=710.0))
    site, _ = serving(project, window=690.0, budget=500.0)
    press(site, fields={"what": "record:coldStart"})
    card = read(get(site, **{"Cookie": f"echolot-lang={code}"}).body).one("section", id="before-after")
    said = card.one("p", "ba-d").one("span", id="ba-moved").text.replace("\u00a0", " ")
    check("the move in whole milliseconds, with its sign", said == moved, said)
    check("and nothing is under a step", "under" not in card.text and "меньше" not in card.text, card.text)


@pytest.mark.parametrize("code, head, sub", [("en", "coldStart — 423 ms", "No time limit"),
                                              ("ru", "coldStart — 423 мс", "Без лимита времени")])
def test_a_report_with_no_limit_heads_with_its_time_on_the_start_page(project, code, head, sub):
    """#1686: the first report after Set it up headed with "No time limit"
    alone, its time only in a card; and under a head that compares, the
    board's foot said there was nothing to compare it with. The head is the
    time, in whole milliseconds under a second, "No time limit" its line;
    the foot says neither again, nor under the head of a slowdown."""
    project.ready().traces().report(data=known(budget=None, duration=423.0))
    lang = {"Cookie": f"echolot-lang={code}"}
    site, _ = serving(project, window=712.0, no_limit=True)
    page = read(get(site, **lang).body)
    check("the head is the time, and its line that no limit is set",
          (page.one("h1").text.replace("\u00a0", " "), page.one("p", "dash-sub").text) == (head, sub),
          (page.one("h1").text, page.one("p", "dash-sub").text))
    nothing = {"en": "nothing to compare it with", "ru": "сравнивать не с чем"}[code]
    check("the board's foot does not say it again", nothing not in page.text)
    press(site, fields={"what": "record:coldStart"})
    page = read(get(site, **lang).body)
    check("nor under the head of a slowdown", page.one("h1").text.replace("\u00a0", " ").endswith(
        "289 " + ("ms" if code == "en" else "мс")) and nothing not in page.text, page.one("h1").text)


def test_the_link_to_the_comparison_appears_with_its_page(project, monkeypatch):
    project.ready().traces().report()
    site, _ = serving(project, window=1500.0)
    press(site, fields={"what": "record:coldStart"})
    # Over the limit, the Before and after card says the comparison, and its foot leads to it (#1462).
    link = page_of(site).one("a", id="ba-go")
    check("a route named `after` is all it takes", link.attrs["href"] == f"/{site.token}/after" and link.text == "See what changed")
    monkeypatch.setattr(ui, "ROUTES", [r for r in ui.ROUTES if r.name != "after"])
    page = page_of(site)
    check("without the route the card has no link to it", page.all("section", id="before-after")
          and not page.all("a", id="ba-go"))


def test_a_run_that_ended_is_history_once_something_newer_happened(project):
    """A run that left the report the board shows has no card of its own
    (#1565): whether it is still the last word is what `check.reading`
    says, and the page follows the report."""
    site, _ = serving(project.ready())
    press(site, fields={"what": "record:coldStart"})
    run = job.read(project.root, "check")

    def news() -> bool:
        st = state.project_state(project.root, str(project.root / "echolot.yml"))
        return check_mod.reading(project.root, st, run, now=run["finished"] + 1) is not None
    check("news while it is the last word", news())
    report = project.root / ".echolot" / "out" / "report.json"
    later = time.time() + 60
    os.utime(report, (later, later))        # `analyze` by hand, a minute on
    page = page_of(site)
    check("a report written since: the run is not the state of things", not news() and not page.all("ol", "run")
          and page.one("button", id="board-go").text == "Dig deeper" and page.one("h1").text == "coldStart — 1.9 s")
    os.utime(report, (later - 3600, later - 3600))
    kept = (project.root / ".echolot" / "log" / "collect.json").read_bytes()
    (project.root / ".echolot" / "log" / "collect.json").write_text(json.dumps({
        "scenario": "coldStart", "started": later, "pid": 1, "iterations": 5, "done": 5, "finished": later + 9,
        "exit": 0}), encoding="utf-8")
    check("a recording made elsewhere since: the same", not news() and not page_of(site).all("ol", "run"))
    (project.root / ".echolot" / "log" / "collect.json").write_bytes(kept)
    st = state.project_state(project.root, str(project.root / "echolot.yml"))
    check("with nothing newer it is news for a day", check_mod.reading(project.root, st, run, now=run["finished"] + 3600)
          and check_mod.reading(project.root, st, run, now=run["finished"] + check_mod.NEWS_S + 1) is None)


# --- a run in progress --------------------------------------------------------------------------

@pytest.mark.parametrize("done, expected, note", [
    (0, [("now", "Launch 1 of 3", "recording…"), ("wait", "Launch 2 of 3", ""), ("wait", "Launch 3 of 3", ""),
         ("wait", "Reading the recordings", "")], "You can watch the phone"),
    (1, [("done", "Launch 1 of 3", "recorded"), ("now", "Launch 2 of 3", "recording…"), ("wait", "Launch 3 of 3", ""),
         ("wait", "Reading the recordings", "")], "You can watch the phone"),
    (2, [("done", "Launch 1 of 3", "recorded"), ("done", "Launch 2 of 3", "recorded"), ("now", "Launch 3 of 3", "recording…"),
         ("wait", "Reading the recordings", "")], "You can watch the phone"),
])
def test_a_run_ticks_its_launches_off_from_collects_own_file(project, done, expected, note):
    a_run(project.ready(), "collect", done=done)
    site = site_of(project)
    page = page_of(site)
    check("every row is there from the start, and the launches are ticked off as collect counts them",
          rows(page) == expected, rows(page))
    cells = page.one("ol", "lx-cells").all("li")
    check("a launch recorded has its tick, the one under way and those to come have none, and each says so to a reader",
          [bool(li.all("svg")) for li in cells] == [state == "done" for state, _, _ in expected[:3]]
          and [li.one("span", "vh").text for li in cells][done] == f"Launch {done + 1}: under way", cells)
    check("which launch is under way, in the line under the headline and nowhere else, and the steps after the "
          "launches wait, as rings", page.one("p", "dash-sub").text == f"Launch {done + 1} of 3"
          and not page.all("p", "lx-fig") and f"Launch {done + 1} of 3" not in page.one("div", id="run").text
          and all(li.all("i", "ring") for li in page.one("ol", "run").all("li")))
    check("the phone may be watched", note in page.one("p", id="run-note").text)
    stop = [f for f in page.all("form") if f.attrs["action"] == f"/{site.token}/check/stop"]
    check("the button gave way to Stop", len(stop) == 1 and stop[0].one("button").text == "Stop"
          and not page.all("button", id="check-go") and not page.all("form", id="check-form"))
    check("the number of launches is not offered under a run", not page.all("input", id="launches"))
    check("a reader who does not see the list is told", page.one("p", id="run-said").attrs["role"] == "status"
          and page.one("p", id="run-said").text == f"A check of coldStart is running: launch {done + 1} of 3, recording.")


def test_before_collect_has_written_its_file_the_first_launch_is_in_progress(project):
    project.ready()
    (project.root / ".echolot" / "log" / "collect.json").write_text(json.dumps({
        "scenario": "coldStart", "started": time.time() - 3600, "pid": 1, "iterations": 5, "done": 5,
        "finished": time.time() - 3500, "exit": 0, "traces": 5}), encoding="utf-8")
    a_run(project, "collect", own=False)
    check("the file of the run before is not this run's: three launches, none done", rows(page_of(site_of(project))) == [
        ("now", "Launch 1 of 3", "recording…"), ("wait", "Launch 2 of 3", ""), ("wait", "Launch 3 of 3", ""),
        ("wait", "Reading the recordings", "")])


def test_a_phone_that_cools_down_between_launches(project):
    a_run(project.ready(), "collect", done=1, cooling="battery 41.2 °C, waiting for 38")
    check("a wait is said as a wait, not as a recording", rows(page_of(site_of(project)))[1] == (
        "now", "Launch 2 of 3", "waiting for the phone to cool down…"))


def test_reading_the_recordings_and_comparing(project):
    a_run(project.ready(), "analyze", done=3)
    site = site_of(project)
    page = page_of(site)
    check("the launches are done, the reading turns", rows(page) == [
        ("done", "Launch 1 of 3", "recorded"), ("done", "Launch 2 of 3", "recorded"), ("done", "Launch 3 of 3", "recorded"),
        ("now", "Reading the recordings", "reading…")], rows(page))
    check("nothing to watch on the phone now", page.one("p", id="run-note").text == "")
    a_run(project, "compare", done=3, compare=True)
    check("the comparison has a row of its own", rows(page_of(site))[-2:] == [
        ("done", "Reading the recordings", "done"), ("now", "Comparing with the report before it", "comparing…")])


def test_a_macrobenchmark_under_way_is_never_asked_into(project, adb):
    """Whether the app is on the phone is asked for the line beside the
    button, which is not drawn while a round runs: a `pm path` on the phone
    then would run beside the launches it measures."""
    a_run(project.app().config(BENCHMARK).agents().doctor(), "collect", mode="gradle", launches=None, scenario="startup")
    adb.apps.add(APP)
    page_of(site_of(project))
    check("the phone is asked for its list alone", adb.asked and all(args[:2] == ["adb", "devices"] for args in adb.asked),
          adb.asked)


def test_a_macrobenchmark_is_one_row(project):
    a_run(project.app().config(BENCHMARK).agents().doctor(), "collect", mode="gradle", launches=None, scenario="startup")
    page = page_of(site_of(project))
    check("the benchmark decides its launches: one row for it", rows(page) == [
        ("now", "The macrobenchmark", "running…"), ("wait", "Reading the recordings", "")], rows(page))
    check("and nothing is said of an app opening by itself", page.one("p", id="run-note").text == "")


def test_a_run_is_read_from_files_whoever_asks(project):
    """A page loaded again, a second tab and a server started again are all a
    site that reads the project: none was told of the run."""
    a_run(project.ready(), "collect", done=1)
    first, second = site_of(project), site_of(project)
    second.token, second.port = "another-server", 5555
    check("the same run, to the row", rows(page_of(first)) == rows(page_of(second))
          and rows(page_of(first))[1] == ("now", "Launch 2 of 3", "recording…"))


def test_with_script_off_the_page_of_a_run_loads_itself_again(project):
    a_run(project.ready(), "collect", done=1)
    site = site_of(project)
    body = get(site).body
    head = body.split("</head>")[0]
    check("in the head, for a browser with script off only",
          '<noscript><meta http-equiv="refresh" content="3"></noscript>' in head, head[-300:])
    check("Stop is a form, as the button is: the head's",
          read(body).one("div", "dash-head").one("form").attrs["method"] == "post"
          and read(body).one("button", id="dash-go").text == "Stop" and not read(body).one("div", id="run").all("form"))
    check("with script on the list is asked for instead", read(body).one("div", id="run").attrs["data-poll"]
          == f"/{site.token}/check/state")


def test_what_the_page_of_a_run_asks_for_while_it_runs(project):
    a_run(project.ready(), "collect", done=1)
    site = site_of(project)
    reply = get(site, "check/state")
    piece = read(reply.body).one("div", id="run-now")
    check("the run as it stands, and that it runs", reply.status == 200 and piece.attrs["data-state"] == "running"
          and [li.attrs["class"] for li in piece.one("ol", "lx-cells").all("li")] == ["done", "now", "wait"]
          and piece.attrs["data-sub"] == "Launch 2 of 3" and not piece.all("p", "lx-fig"), reply.body[:300])
    check("with the sentence for a reader who does not see it", piece.attrs["data-said"]
          == "A check of coldStart is running: launch 2 of 3, recording.")
    check("the same run the page was drawn with", piece.raw() == page_of(site).one("div", id="run-live").raw())
    a_run(project, "analyze", done=3, end="done")
    check("once it ended it says so, and the page draws itself anew",
          read(get(site, "check/state").body).one("div", id="run-now").attrs["data-state"] == "done")
    (project.root / ".echolot" / "log" / "check.json").unlink()
    check("no run at all is said too", read(get(site, "check/state").body).one("div", id="run-now").attrs["data-state"] == "none")


# --- one at a time ------------------------------------------------------------------------------

def test_a_second_press_is_refused_with_what_is_running(project):
    a_run(project.ready(), "collect", done=1)
    site, echolot = serving(project)
    before = files(project.root)
    reply = press(site, fields={"what": "record:coldStart"})
    page = read(reply.body)
    check("refused", reply.status == 409 and page.one("h1").text == "A check is already running", reply.status)
    check("with what is running, and that this press started nothing", page.one("p", "lead").text == (
        "A check of coldStart is running: launch 2 of 3, recording. This press started nothing: one check runs at a "
        "time. The start page shows how far it is."), page.one("p", "lead").text)
    check("nothing started and nothing written", not echolot.ran and files(project.root) == before)
    other = site_of(project)
    other.token, other.spawn = "another-tab-s-server", site.spawn
    check("from another tab, or another server on the project, the same",
          press(other, fields={"what": "record:coldStart"}).status == 409 and not echolot.ran)


def test_two_presses_are_answered_one_after_the_other(project):
    """A press is answered under the lock every page is drawn under, so the
    second finds what the first started."""
    site, echolot = serving(project.ready())
    seen = []

    def slow(root, name, plan):
        seen.append(site.drawing.locked())
        a_run(project, "collect")
    site.spawn = slow
    check("the first is taken", press(site, fields={"what": "record:coldStart"}).status == 303 and seen == [True])
    check("the second finds it running", press(site, fields={"what": "record:coldStart"}).status == 409 and len(seen) == 1)


# --- stop ---------------------------------------------------------------------------------------

def test_stop_asks_the_run_to_end_and_the_page_says_it_is_stopping(project):
    a_run(project.ready(), "collect", done=1)
    site = site_of(project)
    reply = press(site, "check/stop")
    check("the browser goes back to the start page", reply.status == 303 and dict(reply.headers)["Location"] == f"/{site.token}/")
    check("the request is left for the run's own process", job.stop_path(project.root, "check").read_text() == str(os.getpid()))
    page = page_of(site)
    check("until it has ended the page says it is stopping, and the head has no Stop to press again",
          "Stopping: the launch in progress is being ended." in page.one("p", id="run-note").text
          and not page.one("div", "dash-head").all("button"))
    check("a second Stop changes nothing", press(site, "check/stop").status == 303)


def test_stopped_the_recordings_already_finished_are_kept_and_nothing_is_analysed(project):
    site, echolot = serving(project.ready())
    echolot.stop_at, echolot.pressed = 2, lambda: check_mod.stop(project.root)
    check("pressed", press(site, fields={"what": "record:coldStart"}).status == 303)
    check("collect was asked to end, and analyze never started", [r[0] for r in echolot.ran] == ["collect"])
    page = page_of(site)
    check("the rows as they stood", rows(page) == [
        ("done", "Launch 1 of 5", "recorded"), ("done", "Launch 2 of 5", "recorded"), ("stopped", "Launch 3 of 5", "stopped"),
        ("wait", "Launch 4 of 5", ""), ("wait", "Launch 5 of 5", ""), ("wait", "Reading the recordings", "")], rows(page))
    check("and what was kept, in a sentence", page.one("p", id="run-end").text
          == "Stopped. 2 recordings are kept, and nothing was analysed.", page.one("p", id="run-end").text)
    check("the two recordings are there", sorted(p.name for p in (project.root / ".echolot" / "traces").iterdir())
          == ["coldStart_iter000.perfetto-trace", "coldStart_iter001.perfetto-trace"])
    check("no report was written", not (project.root / ".echolot" / "out").exists())
    check("what is kept can be read, or recorded anew", button(page).text == "Read the recordings"
          and page.one("button", id="check-anew").text == "Record again")


def test_stopped_before_the_first_launch_ended(project):
    site, echolot = serving(project.ready())
    echolot.stop_at, echolot.pressed = 0, lambda: check_mod.stop(project.root)
    press(site, fields={"what": "record:coldStart"})
    page = page_of(site)
    check("nothing was finished, and it says so", page.one("p", id="run-end").text
          == "Stopped. No recording was finished, and nothing was analysed.")
    check("the button checks again", button(page).text == "Check again" and "disabled" not in button(page).attrs)


def test_stopped_while_reading_or_before_it(project):
    a_run(project.ready().traces(), "analyze", done=3, end="stopped")
    os.utime(project.root / ".echolot" / "log" / "check.json")
    check("while reading", page_of(site_of(project)).one("p", id="run-end").text
          == "Stopped. The recordings are kept, and no report was written from them.")
    run = a_run(project, "collect", done=3, end="done")
    run.update(end="stopped")
    (project.root / ".echolot" / "log" / "check.json").write_text(json.dumps(run), encoding="utf-8")
    check("between the recording and the reading", page_of(site_of(project)).one("p", id="run-end").text
          == "Stopped. 3 recordings are kept, and nothing was analysed.")
    a_run(project, "compare", done=3, compare=True, end="stopped")
    check("before the comparison", page_of(site_of(project)).one("p", id="run-end").text
          == "Stopped. The new report is ready, and no comparison was made.")



def test_a_step_stopped_while_reading_is_named_by_a_noun_in_russian(project):
    """#1790: a check stopped while it read the recordings said «Читаем
    записи остановлено», a verb in the present tense that the state after
    it does not agree with. Each step is named by a noun, «Чтение
    записей», and its state reads after it."""
    a_run(project.ready().traces(), "analyze", done=3, end="stopped")
    os.utime(project.root / ".echolot" / "log" / "check.json")
    page = read(get(site_of(project), Cookie="echolot-lang=ru").body)
    steps = [" ".join(li.text.split()) for li in page.one("ol", id="run-rows").all("li")]
    check("the reading stopped, said with a noun", "Чтение записей остановлено" in steps, steps)
    from echolot.pages import i18n
    names = {k: v for k, v in i18n.catalog("ru").items() if k.startswith("start.step.") and not k.endswith(("_now", "done"))}
    present = {k: v for k, v in names.items() if re.match(r"\w+(ем|им|ют|ут|ет|ит)\b", v)}
    check("no step is named by a verb in the present tense", not present, present)

# --- a run that failed --------------------------------------------------------------------------

def test_a_recording_that_fails_shows_what_collect_said(project):
    said = "com.example.app is not installed on EXAMPLE0001. Install the build you mean to measure, and collect again."
    site, echolot = serving(project.ready(), fail="collect", says=said)
    press(site, fields={"what": "record:coldStart"})
    page = page_of(site)
    check("it failed before its first launch: the head says the check did not start, its line why, and the run's "
          "card does not say it again (#1670)", page.one("h1").text == "The check did not start"
          and page.one("p", "dash-sub").text == "com.example.app is not installed on EXAMPLE0001. Install the build you "
          "want to measure and check again."
          and not page.all("p", id="run-end"), page.one("section", id="run-card").text)
    check("then the command, as a person would type it", page.one("div", id="run").all("code")[0].text
          == "echolot collect -c echolot.yml -n 5")
    check("and what it said, in its own words, as text", page.one("pre", "printed").raw()
          == f"device EXAMPLE0001\ncollection error: {said}", page.one("pre", "printed").raw())
    check("with where everything it printed is", ".echolot/log/check.collect.log" in page.one("div", id="run").text
          and (project.root / ".echolot" / "log" / "check.collect.log").is_file())
    check("and what to do", "Put that right, then press the button again." in page.one("div", id="run").text)
    check("no launch is marked as one that did not finish: none began", rows(page)[0] == ("wait", "Launch 1 of 5", "")
          and "failed" not in [r[0] for r in rows(page)] and rows(page)[-1] == ("wait", "Reading the recordings", ""))
    check("the button is there to press again", button(page).text == "Check again" and "disabled" not in button(page).attrs)


def test_a_check_that_did_not_start_says_why_in_the_pages_language(project):
    """#1670: the head of a check that failed before its first launch, and the
    line under it, on a Russian page; a cause echolot has no words for is the
    first sentence of the command's own."""
    said = "com.example.app is not installed on EXAMPLE0001. Install the build you mean to measure, and collect again."
    site, _ = serving(project.ready(), fail="collect", says=said)
    press(site, fields={"what": "record:coldStart"})
    page = read(get(site, Cookie="echolot-lang=ru").body)
    check("the head, and the cause in Russian", page.one("h1").text == "Проверка не началась"
          and page.one("p", "dash-sub").text == "Приложения com.example.app нет на телефоне EXAMPLE0001. Поставьте "
          "сборку, которую нужно измерить, и проверьте снова.",
          (page.one("h1").text, page.one("p", "dash-sub").text))
    site, _ = serving(project, fail="collect", says="the phone went to sleep. Wake it and press again.")
    press(site, fields={"what": "record:coldStart"})
    check("an unknown cause: its first sentence, as the command said it",
          page_of(site).one("p", "dash-sub").text == "the phone went to sleep.")


def test_a_launch_that_failed_once_begun_is_still_the_one_that_did_not_finish(project):
    a_run(project.ready(), "collect", done=0, end="failed")
    said = project.root / ".echolot" / "log" / "collect.json"
    stood = json.loads(said.read_text())
    said.write_text(json.dumps({**stood, "stages": ["stop", "trace", "open", "record", "save"], "stage": "open",
                                "stage_at": stood["started"] + 3, "finished": stood["started"] + 5, "exit": 2}),
                    encoding="utf-8")
    page = page_of(site_of(project))
    check("launch 1 began and ended short: the head says where", page.one("h1").text == "The recording stopped short"
          and page.one("p", "dash-sub").text == "At launch 1, after 0 launches recorded" and rows(page)[0][0] == "failed")


@pytest.mark.parametrize("code", ["en", "ru"])
@pytest.mark.parametrize("dark", [False, True], ids=["light", "dark"])
def test_in_a_browser_at_390_the_cause_of_a_check_that_did_not_start_is_whole(chrome, project, adb, code, dark):
    a_run(project.ready(), "collect", done=0, launches=5, end="failed")
    (project.root / ".echolot" / "log" / "check.collect.log").write_text(
        "device EXAMPLE0001\ncollection error: com.example.longer.application is not installed on EXAMPLE0001. "
        "Install the build you mean to measure, and collect again.\n", encoding="utf-8")
    with running(project) as server:
        tab = chrome.page(390, 900, reduce=True, dark=dark)
        try:
            tab.send("Network.setCookie", {"name": "echolot-lang", "value": code,
                                           "url": f"http://{ui.HOST}:{server.site.port}/"})
            tab.goto(f"http://{ui.HOST}:{server.site.port}/{server.site.token}/")
            box = tab.eval("(() => { const p = document.querySelector('.dash-sub'), s = p.firstElementChild,"
                           " r = s.getBoundingClientRect(), c = getComputedStyle(s);"
                           " return {text: s.textContent, right: r.right, width: innerWidth,"
                           " clipped: s.scrollWidth > s.clientWidth || s.scrollHeight > s.clientHeight + 1"
                           " || c.textOverflow === 'ellipsis' || getComputedStyle(p).webkitLineClamp !== 'none'}; })()")
            whole = {"en": "com.example.longer.application is not installed on EXAMPLE0001. Install the build you "
                           "want to measure and check again.",
                     "ru": "Приложения com.example.longer.application нет на телефоне EXAMPLE0001. Поставьте сборку, "
                           "которую нужно измерить, и проверьте снова."}[code]
            check("the first sentence of the cause and the step after it (#1707), whole and inside the screen",
                  box["text"] == whole and box["right"] <= box["width"] and not box["clipped"], box)
        finally:
            tab.close()


def test_a_run_that_ended_is_drawn_as_it_was_while_it_went(project):
    a_run(project.ready(), "collect", done=1, end="failed")
    said = project.root / ".echolot" / "log" / "collect.json"
    stood = json.loads(said.read_text())
    started = stood["started"]
    said.write_text(json.dumps({**stood, "stages": ["stop", "trace", "open", "record", "save"], "stage": "open",
                                "stage_at": started + 10, "spent": {"stop": 1.0, "trace": 2.0},
                                "finished": started + 13, "exit": 2}), encoding="utf-8")
    page = page_of(site_of(project))
    check("the cells, the launch that did not finish marked", [li.attrs["class"] for li in
                                                               page.one("ol", "lx-cells").all("li")]
          == ["done", "failed", "wait"] and page.one("p", "dash-sub").text == "At launch 2, after 1 launch recorded")
    stages = page.one("ol", "ladder").all("li")
    check("and its stages as they stood, with what the one it ended in took", [li.attrs["class"] for li in stages]
          == ["done", "done", "failed", "wait", "wait"] and stages[2].one("time").text == "3 s", page.one("ol", "ladder").raw())
    check("and no sentence of the end under them: the head says it", not page.all("p", id="run-end"),
          page.one("div", id="run").text)
    check("a run that ended asks for nothing", "data-poll" not in page.one("div", id="run").attrs
          and not page.all("div", id="run-live"))


_STAGES = ["stop", "cool", "trace", "open", "record", "save"]
_TOOK = {"s": {"stop": 1.0, "cool": 0.0, "trace": 1.5, "open": 2.0, "record": 12.0, "save": 4.0}}


def _staged(project: Project, **fields) -> None:
    """The run's `collect.json` with the stages of a launch, as a `collect`
    that names them writes it, and two launches already recorded."""
    said = project.root / ".echolot" / "log" / "collect.json"
    said.write_text(json.dumps({**json.loads(said.read_text()), "stages": _STAGES, "took": [_TOOK, _TOOK], **fields}),
                    encoding="utf-8")


def _no_button_of_its_own(card) -> bool:
    """The head holds the page's one primary button: the run's card has none,
    and no button that starts a check."""
    return not card.all("button", "primary") and not card.all("a", "primary") and not card.all(id="check-go")


def test_the_run_card_while_recording_fills_the_launch_under_way_and_outlines_the_rest(project):
    a_run(project.ready(), "collect", done=2, launches=5, ago=60)
    now = time.time()
    _staged(project, stage="record", stage_at=now - 3, traced_at=now - 5, trace_s=12.0,
            spent={"stop": 1.0, "cool": 0.0, "trace": 1.6, "open": 1.9})
    page = page_of(site_of(project))
    card = page.one("section", id="run-card")
    cells = card.one("ol", "lx-cells").all("li")
    check("five cells: two recorded, the one under way, two to come",
          [li.attrs["class"] for li in cells] == ["done", "done", "now", "wait", "wait"], card.raw())
    check("a recorded cell has its tick, one to come is empty",
          cells[0].all("svg") and not cells[3].all("svg") and "scaleY(0.0000)" in cells[3].one("i").attrs["style"])
    check("the one under way fills by what is left of the trace, and says it",
          cells[2].attrs["title"] == "7 s left of 12 s"
          and "scaleY(0.0000)" not in cells[2].one("i").attrs["style"], cells[2].raw())
    check("the stages of the launch under way are under the cells",
          [li.attrs["class"] for li in card.one("ol", "ladder").all("li")] == ["done", "done", "done", "done", "now",
                                                                              "wait"])
    check("the head counts the launch, the card does not count it again",
          page.one("p", "dash-sub").text == "Launch 3 of 5" and "Launch 3 of 5" not in card.text, card.text)
    check("the card has no button of its own: the head's Stop is the one", _no_button_of_its_own(card)
          and page.one("div", "dash-head").all("button"), card.raw())


def test_the_run_card_while_the_phone_cools_says_it_in_a_row_of_its_own(project):
    config = project.ready().root / "echolot.yml"
    config.write_text(config.read_text() + "\nrunner:\n  cooldown: {max_c: 38}\n", encoding="utf-8")
    a_run(project, "collect", done=2, launches=5, ago=90)
    now = time.time()
    _staged(project, stage="cool", stage_at=now - 40, spent={"stop": 1.0}, cooling_sensor="cpu", cooling_c=38.4,
            cooling_target_c=36.0, cooling_rest_c=34.0, cooling_since=now - 40, cooling_limit_s=180)
    card = page_of(site_of(project)).one("section", id="run-card")
    cool = card.one("div", "cool")
    check("the row says the temperature now and the one it waits for",
          cool.one("span", "cool-c").text == "38.4 °C" and "36.0 °C" in cool.one("span", "cool-to").text, cool.raw())
    check("and the ladder does not say it again under its stage",
          "°C" not in card.one("ol", "ladder").text, card.one("ol", "ladder").raw())
    check("the cells still show the launch it waits before", [li.attrs["class"] for li in
                                                             card.one("ol", "lx-cells").all("li")][2] == "now")
    check("and no button of its own", _no_button_of_its_own(card))


def test_the_run_card_after_a_launch_failed_marks_it_and_folds_what_the_command_printed(project):
    from tests.test_leftovers import _half_a_set, _wrote

    a_run(project.ready(), "collect", end="failed", done=2, launches=5, ago=60)
    now = time.time()
    _staged(project, stage="open", stage_at=now - 6, finished=now - 4, exit=2,
            spent={"stop": 1.0, "cool": 0.0, "trace": 1.6})
    log = job.log_path(project.root, "check", "collect")
    log.parent.mkdir(parents=True, exist_ok=True)
    log.write_text("echolot collect: launch 3 of 5\nadb: Error type 3\n"
                   "Error: Activity class {com.example.app/.MainActivity} does not exist.\n", encoding="utf-8")
    _wrote(project.root, _half_a_set(project.root, "failed", scenario="coldStart", n=2))
    page = page_of(site_of(project))
    card = page.one("section", id="run-card")
    cells = card.one("ol", "lx-cells").all("li")
    check("the launch that failed is marked, the ones after it are outlined",
          [li.attrs["class"] for li in cells] == ["done", "done", "failed", "wait", "wait"]
          and cells[2].one("b").text == "!", card.one("ol", "lx-cells").raw())
    printed = card.one("details", id="run-printed")
    check("the last line the command printed is the row, all of it is in the fold",
          printed.one("b", "rd-last").text == "Error: Activity class {com.example.app/.MainActivity} does not exist."
          and printed.one("pre", "printed").raw().startswith("echolot collect: launch 3 of 5"), printed.raw())
    check("with the command that printed it", printed.one("span", "rd-sub").one("code").text
          == "echolot collect -c echolot.yml", printed.raw())
    check("what the attempt left is a row with its Delete", card.one("div", id="run-left").all(id="run-left-delete"))
    check("the head says where it stopped short, the card does not", not card.all("p", id="run-end")
          and page.one("p", "dash-sub").text == "At launch 3, after 2 launches recorded", card.text)
    check("and no button of its own: the head holds it", _no_button_of_its_own(card)
          and page.one("div", "dash-head").all("button", "primary"), card.raw())


def test_a_macrobenchmark_whose_apk_did_not_install_shows_the_reason_and_the_fix_whole(project, tmp_path, monkeypatch):
    """The hint names four arguments and a path: longer than the 400
    characters the page used to cut a line at, mid-word."""
    from echolot import runner
    from tests.test_install_failed import PRINTED, REFUSED

    monkeypatch.setenv("ANDROID_USER_HOME", str(tmp_path / "android-home"))
    said = str(runner.nothing_written(project.root, runner.Ran(56.0, PRINTED, "")))
    site, _ = serving(project.app().config(BENCHMARK).agents().doctor(), fail="collect", says=said, mode="gradle")
    press(site, fields={"what": "record:startup"})
    printed = page_of(site).one("pre", "printed").raw().splitlines()
    check("what the phone said", printed[-2].endswith(f"The phone said: {REFUSED}"), printed)
    check("and the fix, to its last word", printed[-1] == said.splitlines()[-1] and len(printed[-1]) > 400
          and printed[-1].endswith("Or give gradle the keys the build script signs with"), printed)


def test_a_macrobenchmark_whose_build_failed_shows_the_reason_and_where_all_of_it_is(project):
    """Gradle's reason is several lines under "What went wrong", and the
    error that quotes it is longer than the twelve lines the page showed."""
    from echolot import runner
    from tests.test_gradle_reason import ERR, OUT

    a_run(project.app().config(BENCHMARK).agents().doctor(), "collect", mode="gradle", launches=None,
          scenario="startup", end="failed")
    log = project.root / ".echolot" / "log"
    command = "./gradlew :benchmark:connectedBenchmarkAndroidTest"
    said = runner.failure_message(command, 1, OUT, ERR) + f"\neverything gradle printed is in {runner.GRADLE_LOG}"
    (log / "check.collect.log").write_text(f"gradle: {command}\n  in {project.root}\ncollection error: {said}\n",
                                           encoding="utf-8")
    (project.root / runner.GRADLE_LOG).write_text(f"# {command}\n{OUT}{ERR}", encoding="utf-8")
    page = page_of(site_of(project))
    printed = page.one("pre", "printed").raw().splitlines()
    check("collect's error from its first line to its last", len(printed) > 12
          and "collection error: the scenario command returned 1:" in printed
          and printed[-1] == "everything gradle printed is in .echolot/log/gradle.log", printed)
    check("the reason in it, to its innermost cause", "      > Dependency requires at least JVM runtime version 21. "
          "This build uses a Java 20 JVM." in [ln[2:] for ln in printed], printed)
    where = page.one("div", id="run").all("p")[-2].text
    check("and the page names both files", where == "Everything it printed is in .echolot/log/check.collect.log, "
          "and everything gradle printed in .echolot/log/gradle.log.", where)
    old = time.time() - 3600
    os.utime(project.root / runner.GRADLE_LOG, (old, old))
    check("a file from before this run is not named", "gradle printed in" not in page_of(site_of(project)).one(
        "div", id="run").text)


def test_a_macrobenchmark_round_that_failed_offers_what_it_recorded_to_analyse_trace_files(project):
    """A round that failed keeps the traces it wrote beside the set, and
    `collect` said how to read them as a command to type. The page says
    where they are, and fills the folder into Trace files from elsewhere."""
    from echolot import runner

    a_run(project.app().config(BENCHMARK).agents().doctor(), "collect", mode="gradle", launches=None,
          scenario="startup", end="failed")
    log = project.root / ".echolot" / "log"
    kept = project.root / ".echolot" / "traces" / "startup-failed-20261130-234219"
    kept.mkdir(parents=True)
    for i in range(2):
        (kept / f"StartupBenchmark_startup_iter{i:03d}.perfetto-trace").write_bytes(b"x")
        (kept / f"StartupBenchmark_startup_iter{i:03d}.perfetto-trace.recording.json").write_text("{}")
    thrown = "java.lang.IllegalStateException: Package com.example.app must not be running prior to cold start!"
    (log / "check.collect.log").write_text(
        f"collection error: the scenario command returned 1:\n  StartupBenchmark.startup failed: {thrown}\n"
        f"→ {runner.hints(thrown)[0]}\nnot collected: the 2 traces the round wrote are kept beside the set\n",
        encoding="utf-8")
    now = time.time()
    collect = {"scenario": "startup", "mode": "gradle", "started": now - 29, "pid": 7000, "iterations": None,
               "done": 0, "finished": now - 2, "exit": 2, "error": thrown, "kept": str(kept)}
    (log / "collect.json").write_text(json.dumps(collect), encoding="utf-8")
    page = page_of(site_of(project))
    check("what to do points at collect's own line for it", "and its line that starts with → says what to do "
          "about it. Then press the button again." in page.one("div", id="run").text, page.one("div", id="run").text)
    said = page.one("p", id="run-kept")
    check("where the recordings are, and that Trace files from elsewhere reads them", said.text
          == "The 2 recordings the round made before it failed are kept in "
          ".echolot/traces/startup-failed-20261130-234219. Trace files from elsewhere, below, reads them: the folder is "
          "filled in.", said.text)
    check("the link leads to it", said.one("a").attrs["href"] == "#elsewhere")
    fold, field = page.one("div", id="elsewhere").one("details"), page.one("input", name="folder")
    check("which is open, with the folder in its field, to press", "open" in fold.attrs
          and field.attrs["value"] == ".echolot/traces/startup-failed-20261130-234219" and "disabled" not in field.attrs,
          field.attrs)
    (log / "collect.json").write_text(json.dumps({**collect, "started": now - 3600}), encoding="utf-8")
    os.utime(kept, (now - 3600, now - 3600))
    page = page_of(site_of(project))
    check("a folder an older round kept is not offered", not page.all("p", id="run-kept")
          and "open" not in page.one("div", id="elsewhere").one("details").attrs
          and page.one("input", name="folder").attrs["value"] == "")
    os.utime(kept, (now, now))
    (log / "collect.json").write_text(json.dumps({k: v for k, v in collect.items() if k != "kept"}), encoding="utf-8")
    check("a collect.json that names no folder, as one written before it did: the round's own folder, by its time",
          page_of(site_of(project)).one("p", id="run-kept").text.startswith("The 2 recordings the round made"))


def test_a_failed_test_whose_app_reached_the_end_is_said_beside_its_recordings(project):
    """`collect` read the recordings of the test that failed for the
    scenario's end, and collect.json keeps the line it printed: the page says
    it under where they are kept, by test where the round kept several."""
    a_run(project.app().config(BENCHMARK).agents().doctor(), "collect", mode="gradle", launches=None,
          scenario="startup", end="failed")
    log = project.root / ".echolot" / "log"
    kept = project.root / ".echolot" / "traces" / "startup-failed-20261202-101500"
    kept.mkdir(parents=True)
    (kept / "StartupBenchmark_startup_iter000.perfetto-trace").write_bytes(b"x")
    (log / "check.collect.log").write_text("collection error: the scenario command returned 1:\n", encoding="utf-8")
    said = ("the app reached `menu_loaded` 8.6 s after `bindApplication` in 1 of 1 kept traces, and the test "
            "failed after that: its own wait or selector is the likely cause")
    now = time.time()
    collect = {"scenario": "startup", "mode": "gradle", "started": now - 29, "pid": 7000, "iterations": None,
               "done": 0, "finished": now - 2, "exit": 2, "error": "x", "kept": str(kept),
               "reached": [{"test": "StartupBenchmark_startup", "said": said}]}
    (log / "collect.json").write_text(json.dumps(collect), encoding="utf-8")
    text = page_of(site_of(project)).one("p", id="run-kept").text
    plain = said.replace("`", "")
    check("the line, after where the recordings are", text.startswith("The recording the round made")
          and f"startup-failed-20261202-101500. T{plain[1:]}. " in text, text)
    other = {"test": "StartupBenchmark_scroll", "said": "the app did not reach `feed_shown` in 2 of 2 kept "
                                                        "traces: the app, not the test, is the suspect"}
    (log / "collect.json").write_text(json.dumps({**collect, "reached": [collect["reached"][0], other]}),
                                      encoding="utf-8")
    text = page_of(site_of(project)).one("p", id="run-kept").text
    check("by test where there are two", f"StartupBenchmark_startup: {plain}." in text
          and "StartupBenchmark_scroll: the app did not reach feed_shown in 2 of 2" in text, text)


def test_a_recording_of_the_launch_names_no_gradle_log(project):
    a_run(project.ready(), "collect", end="failed")
    (project.root / ".echolot" / "log" / "check.collect.log").write_text("collection error: no phone\n",
                                                                       encoding="utf-8")
    (project.root / ".echolot" / "log" / "gradle.log").write_text("# a macrobenchmark's round\n", encoding="utf-8")
    check("its own log alone", "gradle printed" not in page_of(site_of(project)).one("div", id="run").text)


def test_a_recording_that_fails_midway_keeps_what_it_recorded(project):
    site, _ = serving(project.ready(), fail="collect", fail_at=2, says="repeat 3 of 3: the screen went dark.")
    press(site, fields={"what": "record:coldStart"})
    page = page_of(site)
    check("two were finished, and the head says so", page.one("p", "dash-sub").text
          == "At launch 3, after 2 launches recorded" and not page.all("p", id="run-end"))
    check("the third is the one that failed", [r[0] for r in rows(page)] == ["done", "done", "failed", "wait", "wait", "wait"])


def test_what_a_command_said_is_shown_as_text(project):
    site, _ = serving(project.ready(), fail="collect", says='<script>alert(1)</script> & "quotes" `ticks`')
    press(site, fields={"what": "record:coldStart"})
    page = page_of(site)
    check("to the letter, and as no markup", page.one("pre", "printed").raw().endswith(
        'collection error: <script>alert(1)</script> & "quotes" `ticks`') and len(page.all("script")) == 2)


def test_reading_that_fails_keeps_the_recordings(project):
    site, _ = serving(project.ready(), fail="analyze", says="no process matches com.example.app in coldStart_iter000")
    press(site, fields={"what": "record:coldStart"})
    page = page_of(site)
    check("the head says the reading did not finish, and the card what is kept (#1603)",
          page.one("h1").text == "The reading did not finish" and page.one("p", id="run-end").text
          == "The recordings are kept, and no report was written from them.", page.one("p", id="run-end").text)
    check("analyze's own words", page.one("pre", "printed").raw() == "error: no process matches com.example.app in coldStart_iter000"
          and page.one("div", id="run").all("code")[0].text.startswith("echolot analyze .echolot/traces/coldStart_iter*"))
    check("the launches stay recorded, the reading is what failed", [r[0] for r in rows(page)] == ["done"] * 5 + ["failed"])
    check("and the recordings are the button's to read", button(page).text == "Read the recordings")


def test_a_comparison_that_fails_leaves_the_report(project):
    project.ready().traces().report()
    site, _ = serving(project, fail="compare", says="these reports measured two scenarios")
    press(site, fields={"what": "record:coldStart"})
    page = page_of(site)
    check("the report is ready all the same", page.one("p", id="run-end").text == (
        "The new report is ready. The comparison was not made. The report stands as it is; only the comparison with "
        "the report before it is missing."))
    check("compare's own words", page.one("pre", "printed").raw() == "error: these reports measured two scenarios")
    check("the report is offered", page.one("form", id="check-form").one("a", "btn").text == "See the report"
          and page.one("ul", "counts").all("li"))


def test_a_command_that_printed_nothing(project):
    site, _ = serving(project.ready(), fail="analyze", says="")
    (project.root / ".echolot" / "log").mkdir(parents=True, exist_ok=True)
    press(site, fields={"what": "record:coldStart"})
    (project.root / ".echolot" / "log" / "check.analyze.log").write_text("", encoding="utf-8")
    row = page_of(site).one(id="run-printed")
    check("it says it printed nothing first, the command under that, and no block of nothing (#1593, #1603)",
          row.one("b").text == "The command printed nothing:"
          and row.one("code", "rd-cmd").text.startswith("echolot analyze ")
          and row.one("code", "rd-cmd").text.endswith("--html")
          and not row.all("pre") and not row.all("span", "rd-sub"), row.text)
    said = read(get(site, Cookie="echolot-lang=ru").body).one(id="run-printed")
    check("in Russian too, never «ничего не вывел» under «Это напечатала»", said.one("b").text == "Команда ничего не вывела:"
          and said.one("code", "rd-cmd").text.startswith("echolot analyze ")
          and "Это напечатала" not in said.text and "ничего не вывел)" not in said.text, said.text)


@pytest.mark.parametrize("lang, head, recording", [("en", "The reading did not finish", "The recording stopped"),
                                                   ("ru", "Чтение не завершилось", "Запись прервалась")])
def test_a_reading_that_failed_after_every_launch_was_recorded(project, lang, head, recording):
    """The recording finished and the reading did not: the head says so, and
    a command that printed nothing offers no Output to unfold (#1603)."""
    site, _ = serving(project.ready(), fail="analyze", says="")
    (project.root / ".echolot" / "log").mkdir(parents=True, exist_ok=True)
    press(site, fields={"what": "record:coldStart"})
    (project.root / ".echolot" / "log" / "check.analyze.log").write_text("", encoding="utf-8")
    page = read(get(site, Cookie=f"echolot-lang={lang}").body)
    check("every launch was recorded", ["done"] * 5 == [r[0] for r in ran(site)][:5], ran(site))
    check("the head says the reading did not finish, not the recording", page.one("h1").text == head
          and recording not in page.one("h1").text, page.one("h1").text)
    row = page.one(id="run-printed")
    check("nothing to unfold: no Output, no fold", not row.all("span", "rd-go") and not row.all("summary")
          and row.tag == "div" and "Output" not in row.text and "Вывод" not in row.text, row.text)
    check("and nothing under it points at output there is none of", not row.all("p"), row.text)
    end = page.one("p", id="run-end").text
    check("the card says what was kept, not again that the reading did not finish", end == {
        "en": "The recordings are kept, and no report was written from them.",
        "ru": "Записи сохранены, отчёт по ним не записан."}[lang], end)


# --- a run cut short from outside ---------------------------------------------------------------

@pytest.mark.parametrize("at, done, said", [
    ("collect", 0, "No recording was finished, and nothing was analysed."),
    ("collect", 2, "2 recordings are kept, and nothing was analysed."),
    ("analyze", 3, "The recordings are kept, and no report was written from them."),
    ("compare", 3, "The new report is ready, and no comparison was made."),
])
def test_a_run_whose_process_is_gone_reads_as_cut_short_never_as_running(project, gone, at, done, said):
    a_run(project.ready(), at, done=done, pid=424242, compare=at == "compare")
    site = site_of(project)
    page = page_of(site)
    check("it is not shown as running: no Stop, no page that loads itself, the button back",
          not [b for b in page.all("button") if b.text == "Stop"] and "http-equiv=\"refresh\"" not in get(site).body
          and page.all("button", id="check-go"))
    check("it says that it was cut short, why that happens, and what was kept", page.one("p", id="run-end").text == (
        "This check was cut short. The process that ran it is gone: echolot ui was stopped, the terminal was closed, "
        f"or the computer went to sleep. {said}"), page.one("p", id="run-end").text)
    check("the row it was at says so", ("cut", "cut short") in [(r[0], r[2]) for r in rows(page)], rows(page))
    check("and the page that asks how far it is hears that it ended",
          read(get(site, "check/state").body).one("div", id="run-now").attrs["data-state"] == "interrupted")


def test_a_recording_that_outlived_its_check_keeps_the_button_waiting(project, monkeypatch):
    run = a_run(project.ready(), "collect", done=1, pid=424242)
    collect = json.loads((project.root / ".echolot" / "log" / "collect.json").read_text())
    monkeypatch.setattr(state, "_alive", lambda pid: pid == collect["pid"])
    page = page_of(site_of(project))
    check("the check reads as cut short", run["pid"] == 424242 and "This check was cut short." in page.one("p", id="run-end").text)
    check("and the button waits for the recording it left, which ends by itself", "disabled" in button(page).attrs and hint(page) == (
        "Not now: the recording of coldStart of a check that was cut short is still running, 1 of 3 recorded so far. "
        "It ends by itself. Then press Refresh."), hint(page))


# --- recordings that are already there ----------------------------------------------------------

def _log(project, *runs):
    path = project.root / ".echolot" / "log" / "runs.jsonl"
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as f:
        for run in runs:
            f.write((run if isinstance(run, str) else json.dumps(run)) + "\n")


def _analyzed(ms, traces, *argv, exit_=0):
    return {"cmd": "analyze", "argv": ["analyze", *argv], "exit": exit_, "ms": ms, "facts": {"traces": traces}}


def test_reading_takes_what_the_projects_last_analyze_took(project, adb):
    adb.listing = ""
    project.ready().traces(n=4)
    _log(project, _analyzed(2000, 2), _analyzed(33950, 5),
         _analyzed(900000, 5, exit_=1), _analyzed(100, 5, "--scenario", "feedScroll"))
    page = page_of(serving(project)[0])
    check("6.8 s a recording, from the log: four take about 25 seconds", hint(page)
          == "4 recordings are already here. Reading them takes about 25 seconds. The phone is not needed.", hint(page))


def test_the_estimate_prefers_the_same_scenario_and_falls_back_to_the_default(tmp_path):
    check("nothing in the log: the default", check_mod.read_s(tmp_path) == check_mod.READ_S)
    project = type("P", (), {"root": tmp_path})()
    _log(project, _analyzed(10000, 2, "--scenario", "coldStart"), "[1, 2]", _analyzed(3000, 3))
    check("one of the same scenario wins over a later one that names none", check_mod.read_s(tmp_path, "coldStart") == 5.0)
    check("another scenario reads the one that names none", check_mod.read_s(tmp_path, "feedScroll") == 1.0)
    check("a config of one scenario reads the last", check_mod.read_s(tmp_path) == 1.0)


def test_one_cold_read_does_not_stand_for_the_warm_ones_after_it(tmp_path):
    """#1131: a one-trace `analyze` made while setting up read the build's
    185 MB R8 mapping for the first time, 29 s; the five-trace check after it
    read from the cache, 1.05 s a trace. The estimate is the warm one's."""
    project = type("P", (), {"root": tmp_path})()
    _log(project, _analyzed(29000, 1, "--scenario", "coldStart"))
    check("before the first check, the one read there is", check_mod.read_s(tmp_path, "coldStart") == 29.0)
    _log(project, _analyzed(5250, 5, "--scenario", "coldStart"))
    check("after it, the fast one's time", check_mod.read_s(tmp_path, "coldStart") == 1.05,
          check_mod.read_s(tmp_path, "coldStart"))
    _log(project, *[_analyzed(30000 + k, 1, "--scenario", "coldStart") for k in range(check_mod.READS_KEPT)])
    check("only the last few runs count", check_mod.read_s(tmp_path, "coldStart") >= 30.0,
          check_mod.read_s(tmp_path, "coldStart"))


def test_recordings_that_are_there_are_read_without_the_phone(project, adb):
    adb.listing = ""        # no phone at all
    site, echolot = serving(project.ready().traces(n=4))
    page = page_of(site)
    check("the button reads them", button(page).text == "Read the recordings" and "disabled" not in button(page).attrs)
    check("and says that the phone is not needed", hint(page)
          == "4 recordings are already here. Reading them takes about 10 seconds. The phone is not needed.", hint(page))
    check("the hidden field says so too", page.one("form", id="check-form").one("input", type="hidden").attrs["value"] == "read:coldStart")
    check("no number of launches: none is recorded", not page.all("input", name="launches"))
    check("recording anew is not offered while the phone is in the way", not page.all("button", id="check-anew"))
    check("pressed", press(site, fields={"what": "read:coldStart"}).status == 303)
    check("analyze alone, over the recordings that were there", [r[0] for r in echolot.ran] == ["analyze"]
          and len([a for a in echolot.ran[0] if a.endswith(".perfetto-trace")]) == 4, echolot.ran)
    check("one row", ran(site) == [("done", "Reading the recordings", "done")], ran(site))
    check("and the report on show", page_of(site).all("section", id="board"))
    check("the phone was asked for nothing but its list", all(a[:2] == ["adb", "devices"] for a in adb.asked))


@pytest.mark.parametrize("lang, said, reading", [
    ("en", ("5 launches, ", " Needs the phone."), ("Reading", "already here", "not needed")),
    ("ru", ("5 запусков, ", " Нужен телефон."), ("Чтение", "уже здесь", "не нужен"))])
def test_after_a_failed_reading_the_line_under_record_again_says_what_recording_takes(project, lang, said, reading):
    """The head's button reads the recordings again; the one beside the
    line records anew, and the line says what that takes: the launches,
    about how long, and that the phone is needed (#1610)."""
    site, _ = serving(project.ready(), fail="analyze", says="no process matches com.example.app")
    press(site, fields={"what": "record:coldStart"})
    page = read(get(site, Cookie=f"echolot-lang={lang}").body)
    check("the head's button reads", button(page).text == {"en": "Read the recordings", "ru": "Прочитать записи"}[lang])
    check("beside the line, Record again", "hidden" not in page.one("button", id="check-anew").attrs)
    line = hint(page)
    check("the line says what recording again takes", line.startswith(said[0]) and line.endswith(said[1]), line)
    check("and nothing of the reading", not any(word in line for word in reading), line)


def test_recordings_newer_than_the_report_wait_to_be_read_and_can_be_left(project):
    project.ready().report(within=True).traces(n=3)
    hour = time.time() - 3600
    os.utime(project.root / ".echolot" / "out" / "report.json", (hour, hour))
    site, echolot = serving(project)
    page = page_of(site)
    check("they are read, and compared with the report before them", button(page).text == "Read the recordings")
    check("the line under Record again says what recording again takes (#1610)", hint(page) == (
        "5 launches, about a minute and a half, then a comparison with the report before it. Nothing in your code "
        "changes. Needs the phone."), hint(page))
    anew = page.one("button", id="check-anew")
    check("or left: Record again is the second choice", anew.text == "Record again" and "line" in anew.attrs["class"]
          and anew.attrs["name"] == "anew" and "hidden" not in anew.attrs)
    check("pressed", press(site, fields={"what": "read:coldStart"}).status == 303)
    check("reading reads, then compares with the report that was there", [r[0] for r in echolot.ran] == ["analyze", "compare"]
          and (project.root / ".echolot" / "out" / "before.json").is_file(), echolot.ran)
    echolot.ran.clear()
    check("pressed again, to record anew", press(site, fields={"what": "read:coldStart", "anew": "1"}).status == 303)
    check("recording anew records, three launches, then reads and compares",
          [r[0] for r in echolot.ran] == ["collect", "analyze", "compare"] and "-n" in echolot.ran[0])


def test_reading_where_there_is_nothing_to_read_is_refused(project):
    site, echolot = serving(project.ready())
    reply = press(site, fields={"what": "read:coldStart"})
    check("refused, with what to do", reply.status == 409 and "No recordings of <code>coldStart</code> wait to be read" in reply.body
          and not echolot.ran, reply.body[:300])


# --- several scenarios --------------------------------------------------------------------------

def several(project: Project) -> Project:
    """Two scenarios: coldStart's report, within its limit, so the page has
    its Check card (#1504), and feedScroll's recordings waiting."""
    project.app().config(SEVERAL).agents().doctor()
    project.traces("feedScroll", n=2)
    made = (datetime.now(timezone.utc) - timedelta(hours=2)).isoformat(timespec="seconds")
    return project.report(".echolot/out/coldStart", data={**known(budget=WITHIN), "generated_at": made})


def test_several_scenarios_are_choice_cards(project):
    site, _ = serving(several(project))
    page = page_of(site)
    check("the question is asked", page.one("h2", id="q-what").text == "What do you want to check?"
          and page.one("div", "opts").attrs == {"class": "opts", "role": "radiogroup", "aria-labelledby": "q-what"})
    cards = page.one("div", "opts").all("label", "opt")
    check("a card per scenario: its name, what it measures and where it stands", [
        (c.one("span", "opt-t").text, c.one("span", "opt-d").text) for c in cards] == [
        ("coldStart", "The launch of the app, as the phone records it."),
        ("feedScroll", "A stretch the app's code marks at both ends. 2 recordings wait to be read.")],
        [c.text for c in cards])
    check("the marks that cut a stretch are named under it, in a quiet line, and the launch has none",
          [[m.text for m in c.all("span", "opt-m")] for c in cards]
          == [[], ["In the code: feed_scroll_start → feed_scroll_end"]]
          and [m.text for m in cards[1].one("span", "opt-m").all("code")] == ["feed_scroll_start", "feed_scroll_end"])
    radios = [c.one("input") for c in cards]
    check("each is a radio of the button's form; the one the page is about is chosen",
          [(r.attrs["type"], r.attrs["name"], r.attrs["form"], r.attrs["value"], "checked" in r.attrs) for r in radios] == [
              ("radio", "what", "check-form", "record:coldStart", True), ("radio", "what", "check-form", "read:feedScroll", False)])
    check("the cards carry the choice, so the form has no hidden one",
          not page.one("form", id="check-form").all("input", type="hidden"))
    check("the head's button is the form's, Check again for the report the page is about",
          button(page).attrs["form"] == "check-form" and button(page).text == "Check again")
    check("and the line says where to look", hint(page) == "Each choice says where it stands. Nothing in your code changes.")
    offers = json.loads(page.one("form", id="check-form").attrs["data-offers"])
    check("the script has each choice's own button and line", {k: (v["label"], v["anew"]) for k, v in offers.items()} == {
        "record:coldStart": ("Check again", False), "read:feedScroll": ("Read the recordings", True)}
        and offers["read:feedScroll"]["hint"].startswith("5 launches, ")
        and offers["read:feedScroll"]["hint"].endswith(" Needs the phone."), offers)


def test_the_scenario_chosen_goes_to_the_commands_as_an_argument(project):
    site, echolot = serving(several(project))
    config = str(project.root / "echolot.yml")
    before = (project.root / "echolot.yml").read_bytes()
    check("the other one, pressed", press(site, fields={"what": "read:feedScroll"}).status == 303)
    check("its recordings are read, by its name", echolot.ran == [["analyze", *[
        str(project.root / ".echolot" / "traces" / f"feedScroll_iter00{i}.perfetto-trace") for i in range(2)],
        "-c", config, "--scenario", "feedScroll", "--html"]], echolot.ran)
    check("its report is its own", (project.root / ".echolot" / "out" / "feedScroll" / "report.json").is_file())
    page = page_of(site)
    check("the report on offer after the run is that scenario's: the page is about it, so the board is its report's "
          "and says what the run found, and the run has no card (#1565)",
          page.one("a", "bd-go").attrs["href"] == f"/{site.token}/report/feedScroll"
          and not page.one("form", id="check-form").all("a", "btn") and not page.all("div", id="run"))
    echolot.ran.clear()
    check("the first one, checked again", press(site, fields={"what": "record:coldStart", "launches": "4"}).status == 303)
    check("named in every command, and compared with its own report before", echolot.ran[0] == [
        "collect", "-c", config, "-n", "4", "--scenario", "coldStart"] and echolot.ran[2] == [
        "compare", str(project.root / ".echolot" / "out" / "coldStart" / "before.json"), "-c", config, "--scenario", "coldStart",
        "--html"],
        echolot.ran)
    check("and nothing was written to the config", (project.root / "echolot.yml").read_bytes() == before)


def test_a_report_from_before_the_config_named_several_is_its_scenarios(project):
    """The page wrote `scenario: coldStart` and made a report; a second journey
    turned the config into `scenarios:`. That report is coldStart's (#1311)."""
    project.app().config(LAUNCH).agents().doctor().traces("coldStart", n=3)
    made = (datetime.now(timezone.utc) - timedelta(minutes=6)).isoformat(timespec="seconds")
    project.report(data={**known(budget=WITHIN), "generated_at": made}).config(SEVERAL).traces("feedScroll", n=2)
    earlier = (project.root / ".echolot" / "out" / "report.json").read_bytes()
    site, echolot = serving(project, budget=WITHIN)
    page = page_of(site)
    cards = {c.one("span", "opt-t").text: c.one("span", "opt-d").text for c in page.one("div", "opts").all("label", "opt")}
    check("its card says what it measures and no more: the Scenarios table says when it was checked",
          cards["coldStart"] == "The launch of the app, as the phone records it."
          and "6 minutes ago" in page.one("section", id="scenarios").one("tr", data_scenario="coldStart").text, cards)
    card = page.one("section", id="scenarios")
    row = card.one("tr", data_scenario="coldStart")
    check("the report is listed under its scenario, with where it is and where the next one goes",
          row.one("span", "st").text == "Within the limit" and row.one("a", "sc-go").attrs["href"].endswith("/report/coldStart")
          and ".echolot/out/report.json" in card.text and "writes its report to .echolot/out/coldStart/" in card.text,
          card.text)
    offers = json.loads(page.one("form", id="check-form").attrs["data-offers"])
    check("its button is Check again", offers["record:coldStart"]["label"] == "Check again", offers["record:coldStart"])
    check("pressed", press(site, fields={"what": "record:coldStart", "launches": "3"}).status == 303)
    before = project.root / ".echolot" / "out" / "coldStart" / "before.json"
    check("compared with that report, kept where its scenario's go", echolot.ran[2][:2] == ["compare", str(before)]
          and before.read_bytes() == earlier, echolot.ran)
    check("the new report is the scenario's own", (project.root / ".echolot" / "out" / "coldStart" / "report.json").is_file())
    check("and nothing was moved", (project.root / ".echolot" / "out" / "report.json").read_bytes() == earlier)
    check("the comparison ran to its end", ran(site)[-1] == ("done", "Comparing with the report before it", "done"),
          ran(site))
    page = page_of(site)
    card = page.one("section", id="scenarios").text
    check("the page now lists the new one, and says no more of the old place", "writes its report to" not in card, card)


def test_a_report_of_a_scenario_the_config_no_longer_names_is_no_ones(project):
    project.app().config(SEVERAL).agents().doctor().traces("coldStart", n=3)
    project.report(data={**known(), "scenario": "launchOld"})
    page = page_of(site_of(project))
    cards = {c.one("span", "opt-t").text: c.one("span", "opt-d").text for c in page.one("div", "opts").all("label", "opt")}
    check("not adopted", cards["coldStart"].endswith("3 recordings wait to be read."), cards)


def test_a_scenario_changed_since_the_state_was_read_says_so_on_its_card(project):
    """The project's state refuses a config any scenario of which cannot be
    read, so a card meets one only when the file changed after the state
    was read: here another scenario's anchor lost its `name` in between.
    Its card says it cannot tell what that scenario measures."""
    project.app().config(SEVERAL).agents().doctor()
    st = state.project_state(project.root)
    project.config(SEVERAL.replace("start: {name: feed_scroll_start}", "start: {_source: guess}"))
    cards = {c["name"]: str(c["text"]) for c in check_mod.offer(project.root, st, [])["choices"]}
    check("the card says so", cards["feedScroll"].startswith("What it measures does not read from the config."), cards)
    check("and the other card is as ever", cards["coldStart"].startswith("The launch of the app"), cards)


def test_a_scenario_the_config_does_not_name_is_refused(project):
    site, echolot = serving(several(project))
    reply = press(site, fields={"what": "record:../../etc"})
    check("no such scenario", reply.status == 400 and "No such scenario" in reply.body and not echolot.ran)
    reply = press(site, fields={"what": "erase:coldStart"})
    check("and a press that asks for something else is no press", reply.status == 400 and not echolot.ran)


def test_no_choice_is_offered_while_a_run_is_on(project):
    a_run(several(project), "analyze", do="read", scenario="feedScroll")
    page = page_of(site_of(project))
    check("no choice can be made under a run: the Check card waits for it to end",
          not page.all("section", id="check") and not page.all("div", "opts") and not page.all("input", name="what"))


def test_the_press_with_no_fields_is_the_page_s_own_scenario(project):
    site, echolot = serving(project.ready())
    check("taken", press(site).status == 303 and echolot.ran[0][0] == "collect" and "-n" in echolot.ran[0])


# --- the answer's page --------------------------------------------------------------------------

def answered(project: Project, demo_report) -> Project:
    hunt, reports = fx.states(demo_report)["many"]
    return project.ready().traces().report().investigation(hunt, reports)


def test_the_answers_page_has_the_button_in_its_place(project, demo_report):
    site, echolot = serving(answered(project, demo_report))
    page = read(get(site, "answer").body)
    place = page.one("div", id="check-again-action")
    form = place.one("form")
    check("Check again, a form of the server's", form.attrs["action"] == f"/{site.token}/check" and form.attrs["method"] == "post"
          and form.one("button").text == "Check again" and "primary" in form.one("button").attrs["class"])
    check("about the investigation's scenario, against the investigation's first report",
          {i.attrs["name"]: i.attrs["value"] for i in form.all("input")} == {"what": "record:coldStart", "hunt": str(fx.N)})
    note = page.one("div", id="check-again").one("p", id="again-note")
    check("the line that says how long, with the config's own number of launches, is the card of the command's,"
          " and describes the button", note.text == "5 launches, about a minute and a half. Nothing in your code changes."
          and form.one("button").attrs["aria-describedby"] == "again-note" and not form.all("p"), note.text)
    check("the page may send it", "form-action 'self'" in page.one("meta", http_equiv="Content-Security-Policy").attrs["content"])
    check("pressed", press(site, fields={"what": "record:coldStart", "hunt": str(fx.N)}).status == 303)
    first = project.root / ".echolot" / "hunts" / str(fx.N) / "reports" / "001.json"
    config = str(project.root / "echolot.yml")
    check("the line the page gives to copy, started from the page: collect with the number the start page's field "
          "starts at", echolot.ran[0] == ["collect", "-c", config, "-n", "5"], echolot.ran[0])
    check("and compare against the first report the investigation filed", echolot.ran[2] == ["compare", str(first), "-c", config, "--html"])
    check("no copy of a report was needed", not (project.root / ".echolot" / "out" / "before.json").exists())


def test_check_again_from_the_answer_records_the_number_the_start_page_starts_at(project, demo_report):
    """After a check of ten from the start page, the answer's Check again
    records ten too, and says so beside it: the two pages offer one number
    for one scenario, and the comparison sets ten against ten."""
    site, echolot = serving(answered(project, demo_report), budget=WITHIN)
    check("ten launches pressed on the start page",
          press(site, fields={"what": "record:coldStart", "launches": "10"}).status == 303)
    note = read(get(site, "answer").body).one("p", id="again-note")
    check("the answer's line under Check again counts ten", note.text.startswith("10 launches,"), note.text)
    echolot.ran.clear()
    check("pressed", press(site, fields={"what": "record:coldStart", "hunt": str(fx.N)}).status == 303)
    check("its collect records ten", echolot.ran[0][-2:] == ["-n", "10"], echolot.ran[0])
    check("the job's file says ten", job.read(project.root, "check")["what"]["launches"] == 10)
    page = page_of(site)
    check("and the start page still starts at ten", page.one("input", id="launches").attrs["value"] == "10")
    reply = press(site, fields={"what": "record:coldStart", "hunt": str(fx.N), "launches": "0"})
    check("a number that is none is refused there too, since it records", reply.status == 400
          and "whole number from 1 to 20" in reply.body, reply.body[:300])


def test_check_again_from_a_comparison_records_the_same_number(project):
    """The comparison's Check again sends no number either: it records the
    one the start page's field starts at."""
    site, echolot = serving(project.ready().report())
    check("ten launches pressed on the start page",
          press(site, fields={"what": "record:coldStart", "launches": "10"}).status == 303)
    form = read(get(site, "after").body).one("form", action=f"/{site.token}/check")
    check("the comparison's Check again sends no number", not form.all("input", name="launches"))
    check("and its line counts ten", form.one("p").text.startswith("10 launches,"), form.one("p").text)
    echolot.ran.clear()
    check("pressed", press(site, fields={"what": "record:coldStart"}).status == 303)
    check("its collect records ten", echolot.ran[0][-2:] == ["-n", "10"], echolot.ran[0])


def test_check_again_from_the_answer_says_it_compared_with_that_investigation_s_first_round(project, demo_report):
    """The answer's Check again compares the new report with the
    investigation's first round, as its page promises. The row and the
    start page said "the report before it", which is the last report on
    the start page and was not what `compare` was given (#866)."""
    site, echolot = serving(answered(project, demo_report), window=1500.0)
    check("pressed", press(site, fields={"what": "record:coldStart", "hunt": str(fx.N)}).status == 303)
    first = project.root / ".echolot" / "hunts" / str(fx.N) / "reports" / "001.json"
    check("compare was given the investigation's first round", echolot.ran[2][:2] == ["compare", str(first)])
    page = page_of(site)
    check("the row names it", ran(site)[-1] == ("done", f"Comparing with round 1 of investigation #{fx.N}", "done"),
          ran(site))
    said = page.one("section", id="before-after").one("p", "sc-sub").text
    check("and so does the Before and after card, which says the comparison in the Check card's place (#1462)",
          said.endswith(f" · before: round 1 of investigation #{fx.N}") and not page.all("p", id="run-compare"), said)
    progress = get(site, "check/state").body
    check("the rows a page asks for while it runs say the same",
          f"Comparing with round 1 of investigation #{fx.N}" in progress, progress[:600])
    first.unlink()
    check("pressed again, with round 1 gone", press(site, fields={"what": "record:coldStart", "hunt": str(fx.N)}).status
          == 303)
    check("the round it is compared with is the one compare was given", ran(site)[-1][1]
          == f"Comparing with round 2 of investigation #{fx.N}" and echolot.ran[-1][1].endswith("002.json"),
          echolot.ran[-1])
    check("a press from the start page still compares with the report before it",
          press(site, fields={"what": "record:coldStart"}).status == 303
          and ran(site)[-1][1] == "Comparing with the report before it")
    site, _ = serving(project, fail="compare", says="these reports measured two scenarios")
    press(site, fields={"what": "record:coldStart", "hunt": str(fx.N)})
    check("a comparison that failed names the one it did not make", page_of(site).one("p", id="run-end").text.endswith(
        f"only the comparison with round 2 of investigation #{fx.N} is missing."))


def test_the_answers_button_while_a_check_runs_and_when_it_cannot(project, demo_report, adb):
    answered(project, demo_report)
    a_run(project, "collect", done=1)
    site = site_of(project)
    answer = read(get(site, "answer").body)
    place = answer.one("div", id="check-again-action")
    check("under a run it says what runs and where to see it", not place.all("button") and answer.one("p", id="again-note").text
          == "A check of coldStart is running: launch 2 of 3, recording." and place.one("a").attrs["href"] == f"/{site.token}/"
          and place.one("a").text == "See how far it is")
    (project.root / ".echolot" / "log" / "check.json").unlink()
    (project.root / ".echolot" / "log" / "collect.json").unlink()
    adb.listing = ""
    answer = read(get(site, "answer").body)
    place = answer.one("div", id="check-again-action")
    # The answer's page draws no ready lines: the sentence says what to do
    # itself, and names no red line (#867).
    check("with no phone it is disabled, with the reason and what to do", "disabled" in place.one("button").attrs
          and answer.one("p", id="again-note").text == "The phone is not ready: adb sees no devices at all. Plug in a "
          "phone or start an emulator.", answer.one("p", id="again-note").text)
    check("and no word of a line marked red on the page", "marked red" not in answer.text)


def test_an_investigation_that_filed_nothing_has_nothing_to_compare_with(project, demo_report):
    site, echolot = serving(answered(project, demo_report))
    reply = press(site, fields={"what": "record:coldStart", "hunt": "9"})
    check("refused", reply.status == 400 and "No such investigation" in reply.body and not echolot.ran)
    reply = press(site, fields={"what": "record:coldStart", "hunt": "../1"})
    check("and an investigation is a number", reply.status == 400 and not echolot.ran)


def test_a_file_on_disk_has_no_button(project, demo_report):
    hunt, reports = fx.states(demo_report)["many"]
    from echolot.pages import answer_page
    text = answer_page.render(hunt, reports, again=fx.AGAIN)
    page = read(text)
    check("the place is empty, and the page may send no form", not page.one("div", id="check-again-action").kids
          and "form-action 'none'" in page.one("meta", http_equiv="Content-Security-Policy").attrs["content"]
          and kit.SERVED not in text)


# --- a press that did not start -----------------------------------------------------------------

def test_a_process_that_does_not_start_is_said_and_nothing_is_left_running(project):
    site = site_of(project.ready())

    def broken(root, name, plan):
        raise job.Refused("the process that runs it could not be started: Permission denied")
    site.spawn = broken
    reply = press(site, fields={"what": "record:coldStart"})
    check("said on a page", reply.status == 500 and "The check did not start" in reply.body
          and "Permission denied" in reply.body, reply.body[:300])
    check("and the start page has its button", button(page_of(site)).text == "Check the app")


def test_a_press_that_falls_over_says_so_and_points_at_the_start_page(project, capsys):
    site = site_of(project.ready())

    def falls_over(root, name, plan):
        raise RuntimeError("the disk is <full>")
    site.spawn = falls_over
    reply = press(site, fields={"what": "record:coldStart"})
    page = read(reply.body)
    check("a page of its own, not one about a page that could not be drawn", reply.status == 500
          and page.one("h1").text == "That did not work", page.one("h1").text)
    check("with the error as text, and where to see whether anything started", page.one("p", "lead").text == (
        "echolot ran into an error: RuntimeError: the disk is <full>. The start page shows whether a check is running.")
        and page.one("a", "btn").attrs["href"] == f"/{site.token}/")
    err = capsys.readouterr().err
    check("the terminal hears of it in one line, without the address", err.strip()
          == "echolot ui: could not answer `check`: RuntimeError: the disk is <full>" and site.token not in err, err)
    check("and the server goes on", page_of(site).all("button", id="check-go"))


# --- what the server refuses --------------------------------------------------------------------

def noting(started: list):
    """A press that is taken starts this: it notes the plan, and leaves a run that ended at once."""
    def spawn(root, name, plan):
        started.append(plan)
        job.run(root, name, {"steps": [], "what": plan["what"]}, signals=False)
    return spawn


def send(server, path: str, body: bytes = b"what=record%3AcoldStart", host: str | None = "", length: str | None = None,
         **headers: str):
    """A POST as a browser sends a form, with whatever is changed for the test."""
    conn = http.client.HTTPConnection(ui.HOST, server.site.port, timeout=10)
    try:
        conn.putrequest("POST", path, skip_host=True, skip_accept_encoding=True)
        if host is not None:
            conn.putheader("Host", host or server.site.host)
        sent = {"Content-Type": ui.FORM, "Content-Length": str(len(body)) if length is None else length, **headers}
        for name, value in sent.items():
            if value != "":
                conn.putheader(name.replace("_", "-"), value)
        conn.endheaders()
        conn.send(body)
        reply = conn.getresponse()
        return reply.status, dict(reply.getheaders()), reply.read().decode("utf-8")
    finally:
        conn.close()


def test_a_press_is_refused_without_the_token_from_another_origin_or_under_another_name(project):
    project.ready()
    started = []
    with running(project) as server:
        site = server.site
        site.spawn = noting(started)
        before = files(project.root)
        own = {"Origin": site.origin}
        for name, path, how, expected in (
                ("no token", "/check", own, 403),
                ("a wrong token", "/nope/check", own, 403),
                ("the token in the body and not in the address", "/check", own, 403),
                ("no origin", f"/{site.token}/check", {}, 403),
                ("another origin", f"/{site.token}/check", {"Origin": "https://evil.example"}, 403),
                ("the origin `null`", f"/{site.token}/check", {"Origin": "null"}, 403),
                ("its own origin, sent from another site", f"/{site.token}/check", {**own, "Sec_Fetch_Site": "cross-site"}, 403),
                ("another name for this machine", f"/{site.token}/check", {**own, "host": f"localhost:{site.port}"}, 403),
                ("no name at all", f"/{site.token}/check", {**own, "host": None}, 403),
                ("the same for Stop", f"/{site.token}/check/stop", {"Origin": "https://evil.example"}, 403)):
            how = dict(how)
            host = how.pop("host", "")
            status, _, body = send(server, path, b"what=record%3AcoldStart&token=" + site.token.encode(), host=host, **how)
            check(f"{name}: {expected}", status == expected, (status, body[:120]))
            check(f"{name}: told nothing", "<" not in body and site.token not in body and "coldStart" not in body, body)
        check("nothing started, nothing written", not started and files(project.root) == before, started)
        status, headers, _ = send(server, f"/{site.token}/check", **own, Sec_Fetch_Site="same-origin")
        check("and the server's own page is taken", status == 303 and headers["Location"] == f"/{site.token}/" and len(started) == 1)


def test_a_body_over_the_cap_is_refused_unread(project):
    project.ready()
    started = []
    with running(project) as server:
        site = server.site
        site.spawn = noting(started)
        own = {"Origin": site.origin}
        big = b"what=record%3AcoldStart&pad=" + b"x" * ui.BODY_CAP
        status, _, body = send(server, f"/{site.token}/check", big, **own)
        check("over the cap: refused, in a sentence", status == 413 and "bytes at most" in body and "<" not in body, (status, body))
        status, _, _ = send(server, f"/{site.token}/check", b"", length=str(10 ** 9), **own)
        check("a length that is only claimed is refused before a byte is read", status == 413)
        status, _, _ = send(server, f"/{site.token}/check", b"what=x", length="many", **own)
        check("a length that is no number", status == 413)
        status, _, _ = send(server, f"/{site.token}/check", b"what=x", length="-1", **own)
        check("or less than none", status == 413)
        status, _, _ = send(server, f"/{site.token}/check", b"0\r\n\r\n", length="", Transfer_Encoding="chunked", **own)
        check("a body of no stated length", status == 413)
        status, _, _ = send(server, f"/{site.token}/check", big, Origin="https://evil.example")
        check("a stranger hears the same as with any body", status == 403)
        with socket.create_connection((ui.HOST, site.port), timeout=10) as raw:
            # Half a form: it says 40 bytes and ends after 22. "launches=12" cut to "launches=1" would be a form too.
            raw.sendall((f"POST /{site.token}/check HTTP/1.0\r\nHost: {site.host}\r\nOrigin: {site.origin}\r\n"
                         f"Content-Type: {ui.FORM}\r\nContent-Length: 40\r\n\r\nwhat=record%3AcoldStart").encode())
            raw.shutdown(socket.SHUT_WR)
            answered = raw.makefile("rb").read().decode()
        check("a body that ends before the length it stated is no body", answered.startswith("HTTP/1.0 413")
              and "and carry them" in answered and not started, answered[:200])
        exact = b"what=record%3AcoldStart&pad=" + b"x" * (ui.BODY_CAP - 28)
        status, _, _ = send(server, f"/{site.token}/check", exact, **own)
        check("at the cap it is read", len(exact) == ui.BODY_CAP and status == 303 and len(started) == 1, status)
        check("nothing else started", len(started) == 1)


def test_a_body_that_is_no_form(project):
    site, echolot = serving(project.ready())
    many = urlencode([("f", str(i)) for i in range(ui.FIELDS + 1)]).encode()
    sent = {"Host": site.host, "Origin": site.origin, "Content-Type": ui.FORM}
    check("more fields than a press has", ui.answer(site, "POST", f"/{site.token}/check", sent, many).status == 400)
    check("bytes that are no text", ui.answer(site, "POST", f"/{site.token}/check", sent, b"what=\xff\xfe").status == 400)
    check("nothing started", not echolot.ran)
    reply = ui.answer(site, "POST", f"/{site.token}/check", {**sent, "Content-Type": "application/json"}, b'{"what": "read:x"}')
    check("a body of another kind has no fields: the page's own scenario is checked", reply.status == 303
          and echolot.ran[0][0] == "collect")


def test_the_addresses_of_a_press_take_no_read_and_the_others_no_press(project):
    site, echolot = serving(project.ready())
    for path in ("check", "check/stop"):
        reply = get(site, path)
        check(f"{path}: a read of it starts nothing, and sends the browser to the start page", reply.status == 303
              and dict(reply.headers)["Location"] == f"/{site.token}/", (reply.status, reply.headers))
    check("how far a run is can only be read", press(site, "check/state").status == 405)
    check("nothing started", not echolot.ran and job.read(project.root, "check") is None)


def test_reading_writes_nothing_with_a_run_on_show(project):
    a_run(project.ready().traces().report(), "collect", done=1)
    site = site_of(project)
    before = files(project.root)
    for path in ("", "check/state", "report", "answer", "nowhere"):
        get(site, path)
    check("every file is as it was", files(project.root) == before)


def test_without_the_addresses_of_a_press_the_page_reads_only(project, monkeypatch):
    project.ready()
    monkeypatch.setattr(ui, "ROUTES", [r for r in ui.ROUTES if not r.name.startswith(("check", "limit"))])
    page = page_of(site_of(project))
    main = page.one("main")
    check("no button, no form, no field", not main.all("form") and not main.all("button", id="check-go") and not main.all("input"))
    check("the step is a command to copy again", page.one("code", id="next-cmd").text == "echolot collect -c echolot.yml -n 5")


# --- the edges ----------------------------------------------------------------------------------

def test_files_written_by_a_newer_echolot(project, monkeypatch):
    project.ready()
    monkeypatch.setattr(state, "next_kind", lambda st: "upgrade")
    check("the button waits for the upgrade", blocked(project)
          == "Not yet: this project's files were written by a newer echolot. Upgrade it first.")


def test_a_recording_length_that_is_no_number_still_draws_the_page(project):
    project.app().config(LAUNCH + "\nrunner:\n  duration_ms: soon\n").agents().doctor()
    check("the line counts with the usual length; collect will say what is wrong with the number",
          hint(page_of(site_of(project))) == "5 launches, about a minute and a half. Nothing in your code changes.")


def test_a_report_that_cannot_be_kept_starts_nothing(project):
    project.ready().traces().report()
    (project.root / ".echolot" / "out" / "before.json").mkdir()
    site, echolot = serving(project)
    reply = press(site, fields={"what": "record:coldStart"})
    check("said, and nothing recorded over a report that has no copy", reply.status == 500
          and "could not be kept for the comparison" in reply.body and not echolot.ran, reply.body[:300])


def test_between_two_commands_a_run_is_still_a_run(project):
    run = a_run(project.ready(), "analyze", done=3)
    run["steps"][1].update(status="waiting")
    (project.root / ".echolot" / "log" / "check.json").write_text(json.dumps(run), encoding="utf-8")
    site = site_of(project)
    page = page_of(site)
    check("running, with nothing in progress to name", page.one("p", id="run-said").text == "A check of coldStart is running."
          and rows(page)[-1] == ("wait", "Reading the recordings", ""), page.one("p", id="run-said").text)


def test_a_comparison_that_left_nothing_to_quote_is_not_quoted(project):
    project.ready().traces().report()
    a_run(project, "compare", done=3, compare=True, end="done")
    page = page_of(site_of(project))
    check("done, and no sentence of compare's is made up", page.all("section", id="board")
          and not page.all("p", id="run-compare"))
    (project.root / ".echolot" / "out" / "comparison.md").write_text("# Comparison\n\nMoved **1** · steady 5\n", encoding="utf-8")
    old = time.time() - 3600
    os.utime(project.root / ".echolot" / "out" / "comparison.md", (old, old))
    check("nor is one that an earlier comparison left there", not page_of(site_of(project)).all("p", id="run-compare"))


def test_a_reading_stopped_before_it_began_and_an_end_nobody_explains(project):
    run = a_run(project.ready().traces(), "analyze", do="read", end="stopped")
    run["steps"][0] = {**run["steps"][0], "status": "waiting"}
    path = project.root / ".echolot" / "log" / "check.json"
    path.write_text(json.dumps(run), encoding="utf-8")
    check("stopped before anything", page_of(site_of(project)).one("p", id="run-end").text == "Stopped. Nothing was read.")
    run.update(end="failed")
    path.write_text(json.dumps(run), encoding="utf-8")
    check("a failure with no command to blame is still said", page_of(site_of(project)).one("p", id="run-end").text
          == "The check did not finish.")


def test_the_answers_page_without_a_button(project, demo_report, monkeypatch):
    hunt, reports = fx.states(demo_report)["many"]
    project.ready().traces().report().investigation({**hunt, "scenario": "another"}, reports)
    site = site_of(project)
    check("an investigation of a scenario the config no longer names gets no button",
          not read(get(site, "answer").body).one("div", id="check-again-action").kids)
    project.investigation(hunt, reports)
    monkeypatch.setattr(ui, "ROUTES", [r for r in ui.ROUTES if not r.name.startswith("check")])
    check("nor does any, on a server that takes no press", not read(get(site, "answer").body).one("div", id="check-again-action").kids)
    check("an address that needs a name is none without it", site.url("report-of") is None)


# --- a file with a field of the wrong type -----------------------------------------------------

def test_a_number_of_launches_in_the_config_that_is_no_number(project, demo_report):
    """`runner.iterations: five` loads. The start page's button names its own
    number, and so does the answer's; a `collect` run with the config's
    number, as a terminal runs it, writes "five" into its progress file
    before it stops and says so."""
    hunt, reports = fx.states(demo_report)["many"]
    project.app().config(LAUNCH + "\nrunner:\n  iterations: five\n").agents().doctor().traces().report(within=True)
    project.investigation(hunt, reports)
    site = site_of(project)
    check("the start page counts with its own three", hint(page_of(site)).startswith("3 launches, about a minute"))
    reply = get(site, "answer")
    check("the answer's page is drawn, and its button's line counts the same three", reply.status == 200
          and read(reply.body).one("p", id="again-note").text.startswith("3 launches, about a minute"), reply.body[:200])
    run = a_run(project, "collect", launches=None, end="failed")
    log = project.root / ".echolot" / "log"
    (log / "collect.json").write_text(json.dumps({
        "scenario": "coldStart", "mode": "launch", "started": run["steps"][0]["started"] + 1, "pid": 7000,
        "iterations": "five", "done": 0, "finished": time.time() - 2, "exit": 2,
        "error": "-n / runner.iterations: 'five' is not a number of repeats."}), encoding="utf-8")
    (log / "check.collect.log").write_text(
        "collection error: -n / runner.iterations: 'five' is not a number of repeats. One or more, in digits.\n", encoding="utf-8")
    page = page_of(site)
    check("the run that collect stopped is shown: one row for the recording, no launches made up", rows(page) == [
        ("failed", "The recording", "did not finish"), ("wait", "Reading the recordings", "")], rows(page))
    check("with what collect said of the number", "'five' is not a number of repeats" in page.one("pre", "printed").raw())
    check("and the page that asks how far a run is answers too", get(site, "check/state").status == 200)


@pytest.mark.parametrize("change", [{"started": "yesterday"}, {"done": "one"}, {"pid": 0}, {"iterations": "five"}, None],
                         ids=["a time that is text", "a count that is text", "a pid that is none", "launches that are text",
                              "no object"])
def test_a_progress_file_that_is_none_ticks_nothing_off(project, change):
    a_run(project.ready(), "collect", done=1)
    path = project.root / ".echolot" / "log" / "collect.json"
    good = json.loads(path.read_text(encoding="utf-8"))
    path.write_text(json.dumps({**good, **change}) if change is not None else "[1, 2]", encoding="utf-8")
    site = site_of(project)
    page = page_of(site)
    told = change == {"iterations": "five"}
    check("the run is drawn all the same, three launches as the press asked", [r[1] for r in rows(page)][:3] == [
        "Launch 1 of 3", "Launch 2 of 3", "Launch 3 of 3"], rows(page))
    check("a file that says nothing of a collect ticks nothing off", rows(page)[0][0] == ("done" if told else "now"), rows(page))
    check("and the page that asks how far a run is answers", get(site, "check/state").status == 200)


@pytest.mark.parametrize("change", [{"steps": [5]}, {"started": "now"}, {"pid": 0}, {"what": []},
                                    {"finished": 1.0, "end": "done", "what": {"report": 5}}],
                         ids=["a step that is none", "a time that is text", "a pid that is none", "no object in what",
                              "a report that is a number"])
def test_a_run_file_that_is_none_is_no_run(project, change):
    run = a_run(project.ready(), "collect", done=1)
    if "finished" in change:
        change = {**change, "finished": time.time()}        # it ended a moment ago: it is still news
    (project.root / ".echolot" / "log" / "check.json").write_text(json.dumps({**run, **change}), encoding="utf-8")
    (project.root / ".echolot" / "log" / "collect.json").unlink()
    site, echolot = serving(project)
    page = page_of(site)
    check("the page is drawn, with its button", button(page).text == "Check the app", get(site).status)
    check("nothing reads as a run that goes on for ever", not [b for b in page.all("button") if b.text == "Stop"])
    check("and a press starts a check over it", press(site, fields={"what": "record:coldStart"}).status == 303 and echolot.ran)


@pytest.mark.parametrize("code", ["en", "ru"])
def test_while_the_agent_works_the_last_runs_card_does_not_say_the_comparison_again(project, code):
    """#1719: with an investigation at work after a check that found the
    launch slower, the start page kept the run's card under Before and after,
    and it said the comparison again, in other figures, and the board's counts
    with no board on the page. The Before and after card says the comparison,
    and the run that ended has no card beside the investigation (#1753)."""
    from tests import test_ui_dig as ui_dig
    project.ready().traces().report(data=known(budget=None, duration=423.0))
    site, _ = serving(project, window=712.0, no_limit=True)
    press(site, fields={"what": "record:coldStart"})
    ui_dig.a_dig(project, end=None)
    page = read(get(site, Cookie=f"echolot-lang={code}").body)
    check("the agent is at work", page.one("div", "dash").attrs["data-state"] == "hunting")
    check("the Before and after card says the comparison", page.all("section", id="before-after"))
    check("and no card of the run says it again", not page.all("section", id="run-card")
          and not page.all("p", id="run-compare"), [s.attrs.get("id") for s in page.all("section")])


@pytest.mark.parametrize("code", ["en", "ru"])
def test_beside_an_open_investigation_the_finished_checks_card_is_gone(project, code):
    """#1753: an investigation open, and the check before it done: the start
    page drew the check's Launches card, ending at "Done.", beside the
    investigation, which says what it found. It is not drawn. A recording
    that runs has its card."""
    site, _ = serving(project.ready(), budget=500.0)
    press(site, fields={"what": "record:coldStart"})
    check("the check ended", page_of(site).one("div", "dash").attrs["data-state"] == "regress")
    project.hunt(1, "why is the launch slow", "open", current=True)
    page = read(get(site, Cookie=f"echolot-lang={code}").body)
    check("the investigation heads the page", page.one("div", "dash").attrs["data-state"] == "hunting"
          and page.all("section", id="investigation"))
    check("and no card of the check before it", not page.all("section", id="run-card")
          and not page.all("p", id="run-end"), [s.attrs.get("id") for s in page.all("section")])
    a_run(project, "collect", done=1)
    page = read(get(site, Cookie=f"echolot-lang={code}").body)
    card = page.one("section", id="run-card")
    check("a recording that runs has its Launches card", page.one("div", "dash").attrs["data-state"] == "recording"
          and card.one("h2").text == {"en": "Launches", "ru": "Запуски"}[code], card.text)


@pytest.mark.parametrize("code, head", [("en", "Looking for the cause"), ("ru", "Ищем причину")])
def test_an_investigation_opened_from_a_terminal_heads_the_page_over_the_check_before_it(project, code, head):
    """#1698: a check from the page over its limit, then an investigation
    opened from a terminal (`echolot hunt`, as an agent opens one): the page
    kept the check's regression, its head offering to dig deeper with a
    second agent, and said the hunt only at the foot of the Check card. The
    hunt heads the page, with its card, as one the page started does."""
    site, _ = serving(project.ready(), budget=500.0)
    press(site, fields={"what": "record:coldStart"})
    check("the check ended over its limit", page_of(site).one("main").one("div", "dash").attrs["data-state"]
          == "regress")
    project.hunt(1, "why is the launch slow", "open", current=True)
    page = read(get(site, **{"Cookie": f"echolot-lang={code}"}).body)
    check("the hunt heads the page", page.one("h1").text == head
          and page.one("main").one("div", "dash").attrs["data-state"] == "hunting", page.one("h1").text)
    sub = page.one("p", "dash-sub").text
    check("its round under it, the reports it filed", sub == {"en": "Round 1", "ru": "Раунд 1"}[code], sub)
    go = page.one("div", "dash-act").one("a", id="dash-go")
    check("the head's press opens the investigation, not a second agent",
          go.text.strip() == {"en": "Open the investigation", "ru": "Открыть расследование"}[code]
          and go.attrs["href"].endswith("/hunt/1/answer"), (go.text, go.attrs))
    card = page.one("section", id="investigation")
    check("and the card's foot does not say it again", not card.all("a", "bd-go"), card.text)
    check("with the investigation's card, and no regression's board", page.all("section", id="investigation")
          and not page.all("section", id="board"), [s.attrs.get("id") for s in page.all("section")])


@pytest.mark.parametrize("code, head, cells, sides, moved", [
    ("en", "coldStart — 690 ms", ["670 ms", "690 ms", "750 ms"], ["710 ms", "690 ms"], "−20 ms"),
    ("ru", "coldStart — 690 мс", ["670 мс", "690 мс", "750 мс"], ["710 мс", "690 мс"], "−20 мс")])
def test_times_under_a_second_are_whole_milliseconds_on_every_card_of_the_start_page(project, code, head, cells,
                                                                                     sides, moved):
    """#1787: a launch of 0.71 s and then 0.69 s against a limit of 0.5 s.
    The head said «0,7 с», the Launches card «0,67 с», Before and after
    «0,71 с / 0,69 с» beside a move of «−20 мс»: three precisions and two
    units for times of one scale. A time under a second is whole
    milliseconds, on the head and on every card, its limit too."""
    project.ready().traces().report(data=known(budget=500.0, duration=710.0))
    site, _ = serving(project, window=690.0, budget=500.0)
    press(site, fields={"what": "record:coldStart"})
    page = read(get(site, Cookie=f"echolot-lang={code}").body)
    plain_ = lambda node: node.text.replace(" ", " ")  # noqa: E731
    check("the head in whole milliseconds", plain_(page.one("h1")) == head, plain_(page.one("h1")))
    limit = plain_(page.one("dl", "dash-kpis"))
    check("and its limit beside it", ("500 ms" if code == "en" else "500 мс") in limit, limit)
    spread = [plain_(b) for b in page.one("section", id="spread").all("b")][:3]
    check("the Launches card in whole milliseconds", spread == cells, spread)
    card = page.one("section", id="before-after")
    said = plain_(card)
    check("Before and after in whole milliseconds, both sides and the move",
          all(x in said for x in sides) and moved in said and (" с" not in said and " s " not in said), said)
