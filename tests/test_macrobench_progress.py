#!/usr/bin/env python3
"""How far a macrobenchmark's round is while it runs (#1172).

A gradle round is minutes of one command: a build, an install, the
benchmark's own compilation of the app, its launches, and the pull of the
traces at the very end. The start page showed one line for all of it, "The
macrobenchmark running…", for anything from fifty seconds to eight and a half
minutes in the field, and `collect.json` said `done: 0` throughout.

What is pinned here:

  - `run_command` with a watch hands on each line the moment it is printed,
    ticks while it waits, and keeps both streams whole; a timeout and an
    interrupt still end the command and keep what it printed;
  - `GradleWatch`: the build until the first line of the connected test task,
    the phone from then on, and there the launches, counted from the traces
    the macrobenchmark writes on the phone after the first look, which is at
    most once every `PHONE_EVERY_S`;
  - a real `collect` against a gradle wrapper and a phone that are doubles,
    read the way the start page reads it while it runs: building the app, on
    the phone, launch 2 of 20, each with the time since the press;
  - the line beside the button once a round has been recorded: its count and
    its time;
  - `echolot`'s own line for such a round, which an agent reads.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import threading
import time
import types
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from echolot import check as check_mod  # noqa: E402
from echolot import recorder, runner, state  # noqa: E402
from echolot.main import main  # noqa: E402
from echolot.pages import start_page  # noqa: E402
from tests.support import check  # noqa: E402
from tests.test_collect_fake_adb import FakeAdb  # noqa: E402
from tests.test_report_page import read  # noqa: E402
from tests.test_ui import HEAD, Project, get, site_of  # noqa: E402

SERIAL = "R58M123ABC"
TASK = ":benchmark:connectedBenchmarkAndroidTest"
# What a field round printed before its connected test task, as Gradle's plain
# console prints it into a pipe: none of it is the phone.
BUILD = [
    "Configuration on demand is an incubating feature.",
    f"Calculating task graph as no cached configuration is available for tasks: {TASK}",
    "> Task :buildSrc:compileKotlin UP-TO-DATE",
    "> Task :app:compileReleaseKotlin",
    "> Task :app:packageRelease UP-TO-DATE",
    "> Task :benchmark:packageRelease UP-TO-DATE",
    "> Task :app:createReleaseApkListingFileRedirect UP-TO-DATE",
    "",
]
ON_DEVICE = f"> Task {TASK}"
# A trace an earlier round left in the phone's folder, and this round's, by
# the macrobenchmark's own names.
EARLIER = "StartupBenchmark_startup_iter019_2026-11-30-23-17-49.perfetto-trace"


def launch(i: int) -> str:
    return f"StartupBenchmark_startup_iter{i:03d}_2026-12-01-10-{i // 60:02d}-{i % 60:02d}.perfetto-trace"


def until(ok, what: str, alive) -> None:
    """Wait for `ok()`, a little at a time, for as long as what it waits on
    runs (`alive()`); fail with `what` once that ended without it.

    No number of seconds: it was 15, and a gradle wrapper written a moment
    before took seconds to start on a busy machine before it did anything
    (#1249). What is waited on ends by itself, on the limit the code under
    test sets: `run_command`'s timeout, the round's `runner.timeout_s`."""
    while not ok():
        if not alive():
            if ok():
                return
            raise AssertionError(f"ended while waiting: {what}")
        time.sleep(0.01)


@pytest.fixture
def quick(monkeypatch):
    """A watched command is asked how far it is every 20 ms, and the phone
    every 50 ms, where a round asks once a second and every ten."""
    monkeypatch.setattr(runner, "TICK_S", 0.02)
    monkeypatch.setattr(runner, "PHONE_EVERY_S", 0.05)


class Heard:
    """A watch that keeps what it was told."""

    def __init__(self, on_tick=None):
        self.lines: list[str] = []
        self.ticks = 0
        self.on_tick = on_tick

    def heard(self, line: str) -> None:
        self.lines.append(line)

    def tick(self) -> None:
        self.ticks += 1
        if self.on_tick:
            self.on_tick()


def in_thread(fn) -> tuple[threading.Thread, dict]:
    got: dict = {}

    def go():
        try:
            got["value"] = fn()
        except BaseException as e:   # noqa: BLE001 - handed to the test as it was raised
            got["raised"] = e
    thread = threading.Thread(target=go, daemon=True)
    thread.start()
    return thread, got


# --- the command, read as it prints -------------------------------------------------------

def test_a_watched_command_is_heard_a_line_at_a_time_while_it_runs(tmp_path, quick):
    watch = Heard()
    command = "echo '> Task :app:compileReleaseKotlin'; while [ ! -f go ]; do sleep 0.01; done; echo done; echo said >&2"
    thread, got = in_thread(lambda: runner.run_command(command, timeout=30, cwd=tmp_path, watch=watch))
    until(lambda: watch.lines, "the first line, before the command ends", thread.is_alive)
    check("heard while the command still runs", thread.is_alive()
          and watch.lines == ["> Task :app:compileReleaseKotlin"], watch.lines)
    until(lambda: watch.ticks >= 2, "ticked while it waits", thread.is_alive)
    (tmp_path / "go").write_text("", encoding="utf-8")
    thread.join(15)
    ran = got.get("value")
    check("both streams whole once it ended", isinstance(ran, runner.Ran)
          and ran.out == "> Task :app:compileReleaseKotlin\ndone\n" and ran.err == "said\n", got)
    check("every line of stdout heard, and none of stderr", watch.lines == ["> Task :app:compileReleaseKotlin", "done"],
          watch.lines)


def test_a_watched_command_that_fails_says_why_from_both_streams(tmp_path, quick):
    script = tmp_path / "fails"
    script.write_text("#!/bin/sh\n"
                      f"echo '{ON_DEVICE}'\n"
                      "echo 'com.example.benchmark.StartupBenchmark > startup[SM-A515F - 13] FAILED'\n"
                      "echo '        java.lang.IllegalStateException: Package com.example.app must not be running "
                      "prior to cold start!'\n"
                      "echo 'FAILURE: Build failed with an exception.' >&2\n"
                      "exit 1\n", encoding="utf-8")
    script.chmod(0o755)
    # Started once before, with no limit: the first start of a file written a
    # moment before is the system looking at it, 3 to 4 s on a busy Mac where
    # a second start is 10 ms, and the limit below is about the command
    # (#1249).
    subprocess.run([str(script)], cwd=tmp_path, capture_output=True)
    keep = tmp_path / "gradle.log"
    with pytest.raises(runner.RunnerError) as failed:
        runner.run_command(str(script), timeout=30, cwd=tmp_path, keep=keep, watch=Heard())
    check("the exception the test failed with", "must not be running prior to cold start" in str(failed.value),
          str(failed.value))
    check("what it printed, both streams, kept for the error", failed.value.printed[0].startswith(ON_DEVICE)
          and "FAILURE" in failed.value.printed[1], failed.value.printed)
    check("and in the file of everything it printed", "exit code 1" in keep.read_text(encoding="utf-8")
          and "FAILURE: Build failed" in keep.read_text(encoding="utf-8"))


def test_a_watched_command_that_runs_too_long_is_stopped(tmp_path, quick):
    """Stopped at its timeout, not waited out: the command never reaches its
    last line, which it writes once its sleep is over."""
    keep = tmp_path / "gradle.log"
    with pytest.raises(runner.RunnerError) as late:
        runner.run_command("echo building; sleep 30; echo > ended", timeout=0.5, cwd=tmp_path, keep=keep,
                           watch=Heard())
    check("said as the timeout it is", "still running after 0.5s" in str(late.value), str(late.value))
    check("and not waited out", not (tmp_path / "ended").exists())
    check("what it printed is kept", "stopped after 0.5 s, still running" in keep.read_text(encoding="utf-8")
          and "building" in keep.read_text(encoding="utf-8"))


def test_a_watched_command_ends_with_its_tree_when_echolot_is_stopped(tmp_path, quick):
    """Stop on the page asks `collect` to end the way Ctrl-C does: the
    command and what it started go, and the file says it was stopped."""
    def stop():
        raise KeyboardInterrupt
    keep = tmp_path / "gradle.log"
    with pytest.raises(KeyboardInterrupt):
        # `pid` is there only once its whole line is: the stop comes on the
        # first tick that finds it, and a redirection creates the file before
        # anything is written to it.
        runner.run_command("echo $$ > pid.part; mv pid.part pid; echo started; sleep 30", timeout=60,
                           cwd=tmp_path, keep=keep,
                           watch=Heard(on_tick=lambda: (tmp_path / "pid").exists() and stop()))
    pid = int((tmp_path / "pid").read_text(encoding="utf-8"))
    gone = False
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        gone = True
    check("the command is gone", gone, pid)
    check("and the file says how it ended", "stopped before it ended" in keep.read_text(encoding="utf-8")
          and "started" in keep.read_text(encoding="utf-8"))


def test_a_byte_that_is_not_text_does_not_stop_the_reading(tmp_path, quick):
    watch = Heard()
    ran = runner.run_command("printf 'a\\377b\\n'; echo after", timeout=30, cwd=tmp_path, watch=watch)
    check("the line after it is heard and kept", watch.lines == ["a�b", "after"] and ran.out.endswith("after\n"),
          (watch.lines, ran.out))


def test_without_a_watch_the_output_is_read_when_the_command_ends(tmp_path):
    ran = runner.run_command("echo one; echo two >&2", timeout=30, cwd=tmp_path)
    check("as it always was", ran.out == "one\n" and ran.err == "two\n", ran)


# --- the build, the phone, and the launches there ------------------------------------------

class Phone:
    """The traces in the macrobenchmark's folders on the phone, as
    `traces_on_phone` reads them, and how often it was asked."""

    def __init__(self, *names: str):
        self.names = set(names)
        self.asked = 0
        self.answers = True

    def __call__(self, serial: str) -> set[str] | None:
        check("the phone the round runs on", serial == SERIAL, serial)
        self.asked += 1
        return set(self.names) if self.answers else None


class Clock:
    def __init__(self):
        self.now = 100.0

    def __call__(self) -> float:
        return self.now


def watching(phone=None, task: str = TASK, serial: str | None = SERIAL):
    said: list[dict] = []
    clock = Clock()
    watch = runner.GradleWatch(task, serial, lambda **kw: said.append(kw), look=phone or Phone(), clock=clock,
                               every=10)
    return watch, said, clock


def test_the_build_is_everything_before_the_connected_test_task():
    watch, said, _ = watching()
    for line in BUILD:
        watch.heard(line)
        watch.tick()
    check("no line of the build is the phone, the one that names the task included", said == [] and not watch.on_phone,
          said)
    watch.heard(ON_DEVICE)
    watch.tick()
    watch.tick()
    check("the task's own line is: told once", said == [{"phase": "phone"}], said)


@pytest.mark.parametrize("task, line", [
    (TASK, ON_DEVICE),
    (":benchmark:measure", "> Task :benchmark:measure"),
    (":benchmark:measure", "> Task :macrobenchmark:connectedReleaseAndroidTest"),
    (":benchmark:measure", "Running tests on devices: SM-A515F - 13"),
    (":benchmark:measure", "Starting 1 tests on Pixel 6 - 14"),
])
def test_the_lines_that_say_the_task_is_on_the_device(task, line):
    """The task the config names, any connected test task, and the test
    engine's first line, as newer and older plugins print it."""
    watch, said, _ = watching(task=task)
    watch.heard(line)
    watch.tick()
    check("the phone", said[:1] == [{"phase": "phone"}], said)


@pytest.mark.parametrize("line", [
    "> Task :app:compileReleaseKotlin",
    "> Task :benchmark:connectedBenchmarkAndroidTestApk",
    "Starting a Gradle Daemon (subsequent builds will be faster)",
    "",
])
def test_lines_that_are_not_the_device(line):
    watch, said, _ = watching()
    watch.heard(line)
    watch.tick()
    check("still the build", said == [] and not watch.on_phone, said)


def test_the_launches_are_the_traces_written_on_the_phone_after_the_first_look():
    phone = Phone(EARLIER)
    watch, said, clock = watching(phone)
    watch.heard(ON_DEVICE)
    watch.tick()
    check("the first look is right away, and finds only what an earlier round left", said == [{"phase": "phone"}]
          and phone.asked == 1, (said, phone.asked))
    phone.names.add(launch(0))
    clock.now += 5
    watch.tick()
    check("the phone is not asked again within ten seconds", phone.asked == 1 and len(said) == 1, said)
    clock.now += 5
    watch.tick()
    check("the first launch of this round", said[-1] == {"written": 1}, said)
    clock.now += 10
    watch.tick()
    check("told only when the count moves", phone.asked == 3 and said[-1] == {"written": 1} and len(said) == 2, said)
    phone.names |= {launch(1), launch(2)}
    clock.now += 10
    watch.tick()
    check("two more", said[-1] == {"written": 3}, said)


def test_a_phone_that_does_not_answer_leaves_the_count_where_it_was():
    phone = Phone(EARLIER)
    phone.answers = False
    watch, said, clock = watching(phone)
    watch.heard(ON_DEVICE)
    watch.tick()
    check("no count from no answer", said == [{"phase": "phone"}] and watch.before is None, said)
    phone.answers = True
    clock.now += 10
    watch.tick()
    check("the first answer is the first look", watch.before == {EARLIER} and said == [{"phase": "phone"}], said)


def test_a_round_whose_phone_is_not_known_says_only_where_it_is():
    phone = Phone()
    watch, said, _ = watching(phone, serial=None)
    watch.heard(ON_DEVICE)
    watch.tick()
    check("on the phone, and no phone asked", said == [{"phase": "phone"}] and phone.asked == 0, said)


def test_the_phones_folders_are_listed_and_only_their_traces_kept():
    asked: list[list[str]] = []
    mine = "/sdcard/Android/media/com.example.app.benchmark/additional_test_output"
    listing = (f"{mine}/{launch(0)}\n"
               f"{mine}/additionaltestoutput.benchmark.message_com.example.benchmark.StartupBenchmark.startup.txt\n"
               f"{mine}/com.example.benchmark-benchmarkData.json\n"
               "/sdcard/Android/media/com.example.other/additional_test_output/an-earlier-run.pftrace\n")

    def run(args, stdin=None, timeout=120):
        asked.append(list(args))
        return listing
    names = runner.traces_on_phone(SERIAL, run)
    check("a read of every package's folder, with nothing to list being no failure",
          asked == [["adb", "-s", SERIAL, "shell",
                     "ls -d /sdcard/Android/media/*/additional_test_output/* 2>/dev/null; true"]],
          asked)
    check("the traces, by path: what a round stopped halfway leaves is removed by path (#1392)",
          names == {f"{mine}/{launch(0)}",
                    "/sdcard/Android/media/com.example.other/additional_test_output/an-earlier-run.pftrace"}, names)

    def fails(args, stdin=None, timeout=120):
        raise runner.RunnerError("adb: device offline")
    check("an adb that fails is no answer", runner.traces_on_phone(SERIAL, fails) is None)


@pytest.mark.parametrize("progress, expect, said", [
    ({}, 20, None),
    ({"phase": "build"}, 20, "building the app"),
    ({"phase": "phone"}, 20, "on the phone, getting the app ready"),
    ({"phase": "phone", "written": 0}, None, "on the phone, getting the app ready"),
    ({"phase": "phone", "written": 1}, 20, "on the phone, launch 2 of 20"),
    ({"phase": "phone", "written": 19}, 20, "on the phone, launch 20 of 20"),
    ({"phase": "phone", "written": 20}, 20, "on the phone, 20 launches recorded"),
    ({"phase": "phone", "written": 23}, 20, "on the phone, 23 launches recorded"),
    ({"phase": "phone", "written": 1}, None, "on the phone, 1 launch recorded"),
    ({"phase": "phone", "written": 7}, None, "on the phone, 7 launches recorded"),
    ({"phase": "phone", "written": True}, 20, "on the phone, getting the app ready"),
])
def test_where_a_round_is_in_words(progress, expect, said):
    check("in words", runner.round_words(progress, expect) == said, runner.round_words(progress, expect))


# --- a real collect, as the start page reads it --------------------------------------------

CONFIG = HEAD + f"""scenario:
  name: startup
  window: launch

runner:
  mode: gradle
  gradle: ./fake-gradlew
  gradle_task: "{TASK}"
  device: {SERIAL}
"""


class PhoneAdb(FakeAdb):
    """adb for the page and for `collect` at once: the phone's list, the app
    on it, its power, and its folders of traces, which are a folder here."""

    def __init__(self, folder: Path):
        super().__init__()
        self.folder = folder
        self.looks = 0

    def __call__(self, args, stdin=None, timeout=120) -> str:
        if "additional_test_output" in " ".join(args):
            self.calls.append(list(args))
            self.looks += 1
            return "".join(f"{p.name}\n" for p in sorted(self.folder.iterdir()))
        return super().__call__(args, stdin, timeout)


def wrapper(project: Path, phone: Path, go: Path) -> None:
    """A gradle that builds, waits to be let onto the phone, waits there
    while the test writes the launches' traces into the phone's folder, and
    at the end pulls this round's, as the plugin does."""
    lines = "\n".join(f"echo '{line}'" for line in BUILD)
    pulled = "benchmark/build/outputs/connected_android_test_additional_output/benchmark/connected/SM-A515F - 13"
    script = project / "fake-gradlew"
    script.write_text(f"""#!/bin/sh
touch "{go}/began"
{lines}
while [ ! -f "{go}/phone" ]; do sleep 0.01; done
echo '{ON_DEVICE}'
echo 'Running tests on devices: SM-A515F - 13'
while [ ! -f "{go}/end" ]; do sleep 0.01; done
mkdir -p "{pulled}"
find "{phone}" -name '*.perfetto-trace' -newer "{go}/began" -exec cp {{}} "{pulled}/" \\;
echo 'BUILD SUCCESSFUL in 7m 23s'
""", encoding="utf-8")
    script.chmod(0o755)


def a_check(project: Path, since_s: float) -> float:
    """The job of a press `since_s` ago whose recording is the collect this
    test runs: the page reads it from these files, whoever wrote them. The
    moment it is written at is returned, for the page to read its clock at."""
    now = time.time()
    log = project / ".echolot" / "log"
    log.mkdir(parents=True, exist_ok=True)
    run = {"job": "check", "pid": os.getpid(), "started": now - since_s, "finished": None,
           "what": {"do": "record", "scenario": "startup", "mode": "gradle", "launches": None,
                    "report": str(project / ".echolot" / "out" / "report.json"), "before": None, "expect": 20},
           "steps": [{"id": "collect", "argv": ["echolot", "collect"], "shown": "echolot collect -c echolot.yml",
                      "status": "running", "started": now - since_s, "log": ".echolot/log/check.collect.log",
                      "pid": os.getpid()},
                     {"id": "analyze", "argv": ["echolot", "analyze"], "shown": "echolot analyze", "status": "waiting"}]}
    (log / "check.json").write_text(json.dumps(run), encoding="utf-8")
    return now


def progress_of(project: Path) -> dict:
    return json.loads((project / runner.PROGRESS_FILE).read_text(encoding="utf-8"))


def the_row(site) -> tuple[str, str, str, str, str | None]:
    """The macrobenchmark's block as the page's question once a second gets
    it: its state, its name, the stage under way as the line of stages names
    it, what is said under that stage, and the time since the press. The
    stages alone say where the round is (#1391); the head keeps the time."""
    now = read(get(site, "check/state").body).one("div", id="run-now")
    head, stage = now.one("div", "lx-h"), now.one("ol", "ladder").one("li", aria_current="step")
    times = head.all("time")
    said = stage.all("span", "ld-s")
    return ("now", head.one("span", "lx-t").text, stage.one("span", "ld-n").all("span")[0].text,
            said[0].text if said else "", times[0].text if times else None)


def test_the_start_page_follows_a_macrobenchmark_round_as_it_goes(tmp_path, monkeypatch, quick):
    """The check from the issue: a gradle round that prints the build's task
    lines, then the connected test task, while traces appear in the phone's
    folder. The running step reads "building the app", then "on the phone,
    launch 2 of 20", with the time since the press."""
    root, phone, go = tmp_path / "project", tmp_path / "phone", tmp_path / "go"
    root.mkdir()
    phone.mkdir()
    go.mkdir()
    (phone / EARLIER).write_bytes(b"an earlier round's")
    Project(root).app().config(CONFIG).agents().doctor()
    wrapper(root, phone, go)
    adb = PhoneAdb(phone)
    monkeypatch.setattr(runner, "_run", adb)
    monkeypatch.delenv("ANDROID_SERIAL", raising=False)
    monkeypatch.chdir(tmp_path)
    # The page says the time since the press off the clock, and a busy
    # machine took more than ten seconds from here to the first look: "4 min
    # 21 s" for a press 4 min 10 s ago (#1249). The page reads the moment
    # the press was written at, as #1116 holds the start page and `status`.
    now = a_check(root, since_s=250)
    monkeypatch.setattr(check_mod, "time", types.SimpleNamespace(time=lambda: now))
    site = site_of(Project(root))

    def collect():
        with recorder.isolated():
            return main(["collect", "-c", str(root / "echolot.yml")])
    thread, got = in_thread(collect)
    try:
        until(lambda: (go / "began").exists() and progress_of(root).get("phase") == "build", "the build", thread.is_alive)
        row = the_row(site)
        check("building the app, from the press 4 min 10 s ago", row == ("now", "The macrobenchmark",
                                                                          "Building the app", "", "4 min 10 s"), row)
        page = read(get(site).body)
        when = page.one("div", "lx-h").all("time")
        check("the start page draws the same, the time as a duration", len(when) == 1
              and when[0].attrs["datetime"] == "PT250S" and when[0].attrs["class"] == "lx-for", when)
        check("and names the stage once, in the line of stages, not again beside the time",
              not page.all("p", "lx-now") and page.one("p", "lx-all").text == "4 min 10 s so far",
              page.one("div", "lx-h").raw())

        (go / "phone").write_text("", encoding="utf-8")
        until(lambda: progress_of(root).get("phase") == "phone" and adb.looks >= 1, "the phone, and the first look", thread.is_alive)
        check("on the phone, before a launch is recorded", the_row(site)[2:4] == ("Getting the app ready on the phone", ""),
              the_row(site))
        check("what an earlier round left there is no launch", progress_of(root).get("written") in (None, 0),
              progress_of(root))

        (phone / launch(0)).write_bytes(b"launch 1")
        until(lambda: progress_of(root).get("written") == 1, "the first launch recorded", thread.is_alive)
        row = the_row(site)
        check("launching, 1 of 20 written, as many as the round before gathered",
              row[2:] == ("Launching", "1 of 20 written on the phone", "4 min 10 s"), row)
        check("said to a screen reader without the time",
              read(get(site, "check/state").body).one("div", id="run-now").attrs["data-said"]
              == "A check of startup is running: the macrobenchmark, on the phone, launch 2 of 20.")

        (phone / launch(1)).write_bytes(b"launch 2")
        (phone / launch(2)).write_bytes(b"launch 3")
        until(lambda: progress_of(root).get("written") == 3, "three launches recorded", thread.is_alive)
        check("3 of 20 written", the_row(site)[3] == "3 of 20 written on the phone", the_row(site))
        check("and `echolot` says where the round is, for an agent that waits on it",
              "running: startup, the macrobenchmark, on the phone, 3 launches recorded, started"
              in (state.collect_line({"collect": state.collect_state(root)}) or ""),
              state.collect_line({"collect": state.collect_state(root)}))
    finally:
        (go / "phone").touch()
        (go / "end").touch()
        thread.join(30)
    check("collect ended well", got.get("value") == 0, got)
    ended = progress_of(root)
    check("with the three traces of this round, the counts it went by, and its last phase: the traces copied",
          ended.get("exit") == 0 and ended.get("traces") == 3 and ended.get("phase") == "collect"
          and ended.get("written") == 3, ended)
    check("the phone was asked to read, and nothing else", all(
        c[:2] == ["adb", "devices"] or c[3:4] == ["shell"] and any(k in c[4] for k in ("pm path", "dumpsys", "ls "))
        for c in adb.calls), adb.calls)


# --- before the press, after a first round -----------------------------------------------

def _log(root: Path, *runs: dict) -> None:
    path = root / ".echolot" / "log" / "runs.jsonl"
    with path.open("a", encoding="utf-8") as f:
        for run in runs:
            f.write(json.dumps(run) + "\n")


def _collected(ms, scenario: str | None = "startup", exit_: int = 0) -> dict:
    return {"cmd": "collect", "argv": ["collect"], "exit": exit_, "ms": ms,
            "facts": {"scenario": scenario} if scenario else {}}


def _hint(root: Path, monkeypatch) -> str:
    monkeypatch.setattr(runner, "_run", FakeAdb())
    return read(get(site_of(Project(root))).body).one("p", id="check-hint").text


def a_project(tmp_path: Path, traces: int = 0) -> Path:
    root = tmp_path / "project"
    root.mkdir()
    Project(root).app().config(CONFIG).agents().doctor().traces("startup", traces)
    return root


def test_before_any_round_a_macrobenchmark_takes_often_a_few_minutes(tmp_path, monkeypatch):
    root = a_project(tmp_path)
    check("as before", "decides how many launches it takes: often a few minutes." in _hint(root, monkeypatch),
          _hint(root, monkeypatch))


def test_after_a_round_the_line_says_its_count_and_its_time(tmp_path, monkeypatch):
    root = a_project(tmp_path, traces=20)
    # Read already: the button records again, and reading the recordings
    # after it takes what the default says, 2.5 s each. Within its limit, the
    # page has the Check card beside the report (#1504).
    Project(root).report(within=True)
    _log(root, _collected(380_000), _collected(900_000, exit_=2), _collected(5_000, scenario="scroll"))
    said = _hint(root, monkeypatch)
    check("20 the last time, 380 s and 20 readings of 2.5 s: about 7 minutes", "which decides how many launches it "
          "takes: 20 the last time, about 7 minutes, then a comparison with the report before it." in said, said)


def test_a_round_that_left_no_recordings_gives_its_time_alone(tmp_path, monkeypatch):
    root = a_project(tmp_path)
    _log(root, _collected(463_000, scenario=None))
    said = _hint(root, monkeypatch)
    check("its time, which the reading comes after", "launches it takes: about 8 minutes the last time." in said, said)


def test_a_press_counts_the_round_against_the_recordings_the_round_before_left(tmp_path, monkeypatch):
    from tests.test_ui_check import press, serving
    root = a_project(tmp_path, traces=20)
    Project(root).report()
    monkeypatch.setattr(runner, "_run", FakeAdb())
    site, echolot = serving(Project(root), mode="gradle")
    check("pressed", press(site).status == 303)
    what = json.loads((root / ".echolot" / "log" / "check.json").read_text(encoding="utf-8"))["what"]
    check("20, the recordings there when it was pressed", what.get("expect") == 20 and what["mode"] == "gradle", what)
    check("and the round was recorded, read and compared", [r[0] for r in echolot.ran] == ["collect", "analyze", "compare"],
          echolot.ran)


def test_the_round_time_is_the_last_that_ended_well_of_the_scenario(tmp_path):
    check("none: no estimate", check_mod.round_s(tmp_path) is None)
    root = tmp_path
    (root / ".echolot" / "log").mkdir(parents=True)
    _log(root, _collected(437_000), _collected(474_000, scenario="scroll"), _collected(1, exit_=2),
         _collected(0), {"cmd": "analyze", "exit": 0, "ms": 40_000}, _collected(463_000))
    check("the last of the scenario's that ended well", check_mod.round_s(root, "startup") == 463.0,
          check_mod.round_s(root, "startup"))
    check("another scenario's is its own", check_mod.round_s(root, "scroll") == 474.0)


# --- the rows, and how the page draws them ------------------------------------------------

def _run(mode: str, at: str, ago: float, expect: int | None = None) -> dict:
    now = time.time()
    steps = [{"id": "collect", "status": "running" if at == "collect" else "done", "started": now - ago}]
    if at == "analyze":
        steps.append({"id": "analyze", "status": "running", "started": now - 12})
    else:
        steps.append({"id": "analyze", "status": "waiting"})
    what = {"mode": mode, "scenario": "startup", "launches": 3 if mode == "launch" else None}
    if expect:
        what["expect"] = expect
    return {"status": "running", "started": now - ago, "what": what, "steps": steps}


def test_a_step_under_way_says_how_long_it_has_run_and_a_step_that_waits_does_not():
    run = _run("gradle", "collect", 250, expect=20)
    collect = {"started": run["started"] + 1, "phase": "phone", "written": 6}
    rows = check_mod.rows(run, collect, now=run["started"] + 250)
    check("the macrobenchmark, under way for 250 s", rows[0] == {
        "state": "now", "name": "The macrobenchmark", "note": "on the phone, launch 7 of 20…", "elapsed": 250,
        "doing": "run", "round": True}, rows)
    check("reading waits, with no time", rows[1] == {"state": "wait", "name": "Reading the recordings", "note": "",
                                                     "step": "analyze"}, rows)
    # Read at the moment the run was written: a second passed between the two
    # on a busy machine, and 12 s read as 13 (#1249).
    analysing = _run("gradle", "analyze", 300)
    reading = check_mod.rows(analysing, {"started": 1.0, "finished": 2.0, "exit": 0, "traces": 20},
                             now=analysing["started"] + 300)
    check("reading under way has its own time, from when it began", reading[1]["elapsed"] == 12
          and "elapsed" not in reading[0], reading)


def test_a_launch_counted_by_echolot_has_no_time_of_its_own():
    """Launch mode ticks its launches off one row at a time: the rows are the
    progress, and none stands for the whole step."""
    rows = check_mod.rows(_run("launch", "collect", 40), {"started": time.time() - 39, "iterations": 3, "done": 1})
    check("no row with a time", all("elapsed" not in r for r in rows), rows)


def test_a_round_cooling_down_first_says_so():
    run = _run("gradle", "collect", 30)
    check("the phone cools before the task", check_mod.rows(run, {"started": run["started"], "phase": "build",
                                                                  "cooling": "battery 39.0 °C, waiting for 38"})[0]["note"]
          == "waiting for the phone to cool down…")


def test_a_collect_that_wrote_no_phase_is_running():
    run = _run("gradle", "collect", 30)
    check("an older collect's file", check_mod.rows(run, {"started": run["started"], "done": 0})[0]["note"]
          == "running…")


@pytest.mark.parametrize("elapsed, shown, iso", [(0, "0 s", "PT0S"), (59, "59 s", "PT59S"), (250, "4 min 10 s", "PT250S"),
                                                 (3720, "1 h 2 min", "PT3720S")])
def test_the_time_is_a_duration_a_person_reads(elapsed, shown, iso):
    html = start_page.run_rows([{"state": "now", "name": "The macrobenchmark", "note": "building the app…",
                                 "elapsed": elapsed}])
    li = read(html).one("li")
    check("words, and the duration for a machine", li.one("time").text == shown and li.one("time").attrs["datetime"] == iso,
          html)
    check("after what is said, which stays the row's last words", li.all("span")[-1].text == "building the app…", html)


def test_echolots_line_for_a_round_that_says_where_it_is():
    started = time.time() - 120
    line = state.collect_line({"collect": {"status": "running", "scenario": "startup", "started": started,
                                           "phase": "build", "iterations": None, "done": 0}})
    check("the build", line == "running: startup, the macrobenchmark, building the app, started 2m ago", line)
    older = state.collect_line({"collect": {"status": "running", "scenario": "startup", "started": started,
                                            "iterations": None, "done": 0}})
    check("an older collect's, as it was", older == "running: startup, the macrobenchmark drives the iterations, "
                                                    "started 2m ago", older)


def test_the_progress_file_keeps_the_rounds_fields_and_refuses_others(tmp_path):
    path = tmp_path / "collect.json"
    path.write_text(json.dumps({"started": 1.0, "phase": "phone", "written": 3}), encoding="utf-8")
    check("read", dict(runner.files.read_collect(path)).get("written") == 3)
    path.write_text(json.dumps({"started": 1.0, "phase": "phone", "written": "three"}), encoding="utf-8")
    check("a count that is no number is no file", isinstance(runner.files.read_collect(path), runner.files.Refusal))
