#!/usr/bin/env python3
"""`collect` against an adb that answers from a script.

The runner is the one part of echolot that talks to the outside world, and
the part no test had driven: there is no phone in CI, so every call to adb
went unexercised, and so did the order they come in. An audit run with a
fake adb found five things the runner said and did not do — a typo in
`reset_policy` announced as force-stop and run warm, a `TotalTime: 0` that
crashed `collect` after the traces were pulled, the previous set moved out
of the way by a collect that then failed on no device, a device chosen with
`--device` that never reached the scenario command, and a Linux `no
permissions` read as a device in state `no`.

`runner._run` is the single door to adb, so a fake in its place sees every
question in order. Command and gradle modes run real shell commands — the
scenario and the wrapper are processes either way — and gradle mode never
asks adb anything, which the fake holds it to.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from echolot import recorder, runner, scan  # noqa: E402
from echolot.main import main  # noqa: E402
from tests.support import check  # noqa: E402

SERIAL = "R58M123ABC"
PACKAGE = "com.example.app"
ACTIVITY = f"{PACKAGE}/.MainActivity"

ONE_DEVICE = f"List of devices attached\n{SERIAL}\tdevice\n\n"
TWO_DEVICES = f"List of devices attached\n{SERIAL}\tdevice\nemulator-5554\tdevice\n\n"
NO_DEVICES = "List of devices attached\n\n"
UNAUTHORIZED = f"List of devices attached\n{SERIAL}\tunauthorized\n\n"
OFFLINE = f"List of devices attached\n{SERIAL}\toffline\n\n"
NO_PERMISSIONS = (
    f"List of devices attached\n{SERIAL}\tno permissions (missing udev rules? "
    f"user is in the plugdev group); see "
    f"[http://developer.android.com/tools/device.html]\n\n")
# What adb prints on Windows, and on any host once the daemon had to start.
CRLF = ("* daemon not running; starting now at tcp:5037\r\n"
        "* daemon started successfully\r\n"
        f"List of devices attached\r\n{SERIAL}\tdevice\r\n\r\n")

RESOLVED = ("priority=0 preferredOrder=0 match=0x108000 specificIndex=-1 "
            f"isDefault=true\n{ACTIVITY}\n")
AM_START = ("Starting: Intent {{ cmp={activity} }}\nStatus: ok\n"
            "LaunchState: COLD\nActivity: {activity}\nTotalTime: {total}\n"
            "WaitTime: {wait}\nComplete\n")
# `pm path` for an installed app: a line per APK. For one that is not there it
# prints nothing, and exits 1, which the runner's `|| true` turns into 0.
INSTALLED = f"package:/data/app/~~kQ1==/{PACKAGE}-x9A==/base.apk\n"
# What `am start -W` prints for an app or an activity that is not there, and
# exits 0 with (an SM-A515F, Android 13).
AM_START_MISSING = (f"Starting: Intent {{ cmp={ACTIVITY} }}\nError type 3\n"
                    f"Error: Activity class {{{ACTIVITY}}} does not exist.\n")
# What an SM-A515F (Android 13) answered behind its lock screen: no TotalTime.
AM_START_UNMEASURED = (f"Starting: Intent {{ cmp={ACTIVITY} }}\nStatus: ok\n"
                       f"LaunchState: UNKNOWN (0)\nActivity: {ACTIVITY}\nComplete\n")

# `dumpsys power; dumpsys window policy` and the battery's status, cut to
# the lines screen.py reads:
# a phone on its desk, charging, the screen on and unlocked.
SCREEN_ON = ("  mWakefulness=Awake\n  mIsPowered=true\n  mStayOn=true\n"
             "    mShowingDream=false mDreamingLockscreen=false\n"
             "    isKeyguardShowing=false\nbattery_status=  status: 2\n")
# What the device's settings read answers (#612, #616) on a phone as it
# comes: every animation scale at 1, and ActivityManager's dump with no line
# for "Don't keep activities", which it prints only while the option is on.
SETTINGS_AS_SHIPPED = ("window_animation_scale=1.0\ntransition_animation_scale=1.0\n"
                       "animator_duration_scale=1.0\nalways_finish_activities=0\n"
                       "ACTIVITY MANAGER RUNNING PROCESSES (dumpsys activity processes)\n")


def kind(args: list[str]) -> str:
    """What one adb call was for, in a word.

    The build read (#393) is first: its script lists the APKs with `pm path`.
    """
    text = " ".join(args)
    for name, needle in (("build", "unzip -p"), ("settings", "animator_duration_scale"),
                         ("devices", "adb devices"), ("resolve", "resolve-activity"),
                         ("force-stop", "am force-stop"), ("rm", "rm -f"),
                         ("perfetto", "perfetto -c"), ("start", "am start -W"),
                         ("at-start", "ResumedActivity"),
                         ("wait", "pidof perfetto"), ("look", "shell pidof "),
                         ("pull", " pull "),
                         ("screen", "dumpsys power"), ("wake", "KEYCODE_WAKEUP"),
                         ("dismiss", "dismiss-keyguard"), ("installed", "pm path")):
        if needle in text:
            return name
    return text


class FakeAdb:
    """Answers `runner._run` from a script, and keeps every question in order.

    `fail` names a kind of call that fails the way adb does, with an error
    of its own; the pull writes a small file where the trace would land.
    `script` gives a kind of call its answers in order, the last one kept
    for every call after it: the screen as it changes, a launch the system
    measured no start for.
    """

    def __init__(self, listing: str = ONE_DEVICE, totals=(523,), fail: str | None = None,
                 script: dict[str, list[str]] | None = None):
        self.listing = listing
        self.totals = list(totals)
        self.fail = fail
        self.script = {k: list(v) for k, v in (script or {}).items()}
        self.calls: list[list[str]] = []
        self.stdin: list[str | None] = []

    def __call__(self, args, stdin=None, timeout=120) -> str:
        args = list(args)
        self.calls.append(args)
        self.stdin.append(stdin)
        what = kind(args)
        if what == self.fail:
            raise runner.RunnerError(f"{' '.join(args)}\nerror: {what} refused")
        answers = self.script.get(what)
        if answers:
            return answers.pop(0) if len(answers) > 1 else answers[0]
        if what == "screen":
            return SCREEN_ON
        if what == "settings":
            return SETTINGS_AS_SHIPPED
        if what == "installed":
            return INSTALLED
        if what == "devices":
            return self.listing
        if what == "resolve":
            return RESOLVED
        if what == "start":
            total = self.totals.pop(0) if len(self.totals) > 1 else self.totals[0]
            return AM_START.format(activity=ACTIVITY, total=total, wait=total + 20)
        if what == "pull":
            Path(args[-1]).write_bytes(b"not a real trace, but not empty either")
            return "1 file pulled"
        return ""

    def kinds(self) -> list[str]:
        return [kind(c) for c in self.calls]


@pytest.fixture
def adb(monkeypatch) -> FakeAdb:
    fake = FakeAdb()
    monkeypatch.setattr(runner, "_run", fake)
    monkeypatch.delenv("ANDROID_SERIAL", raising=False)
    return fake


def old_set(out: Path, name: str = "startup", n: int = 3) -> list[str]:
    out.mkdir(parents=True, exist_ok=True)
    names = [f"{name}_iter{i:03d}.perfetto-trace" for i in range(n)]
    for f in names:
        (out / f).write_bytes(b"the baseline")
    return names


# --- launch mode: the calls, in order -----------------------------------------

def test_launch_mode_asks_once_then_runs_nine_steps_per_iteration(tmp_path, adb):
    said: list[str] = []
    results = runner.collect(PACKAGE, tmp_path / "traces", 3, section={},
                             name="startup", log=said.append)
    kinds = adb.kinds()
    check("the device, the app on it, the activity, the screen and the device's "
          "settings, once each and first",
          kinds[:5] == ["devices", "installed", "resolve", "screen", "settings"], kinds)
    check("then per iteration: stop, the screen, a last look, clear, record, launch, "
          "wait, pull, and the phone's copy removed (#1134)",
          kinds[5:] == ["force-stop", "screen", "look", "rm", "perfetto", "start", "wait",
                        "pull", "rm"] * 3, kinds)
    check("a screen on and unlocked says nothing",
          not any("screen" in line for line in said), said)
    check("every call after `adb devices` names the device it picked",
          all(c[:3] == ["adb", "-s", SERIAL] for c in adb.calls[1:]), adb.calls)
    recording = adb.stdin[kinds.index("perfetto")] or ""
    check("perfetto is handed the config on stdin, with the package in it",
          f'atrace_apps: "{PACKAGE}"' in recording, recording[:200])
    check("three traces, named by iteration",
          sorted(p.name for p in (tmp_path / "traces").glob("*.perfetto-trace"))
          == [f"startup_iter{i:03d}.perfetto-trace" for i in range(3)])
    check("each with what collect knows of how it was recorded beside it",
          sorted(p.name for p in (tmp_path / "traces").glob("*.recording.json"))
          == [f"startup_iter{i:03d}.perfetto-trace.recording.json" for i in range(3)])
    check("am start -W read per iteration",
          [r["total_time_ms"] for r in results] == [523] * 3, results)
    check("the log names the device and the activity",
          any(SERIAL in line and ACTIVITY in line for line in said), said)


# --- reset_policy: what is announced is what runs -----------------------------

ABSENT = object()


@pytest.mark.parametrize("value, stops, warned", [
    (ABSENT, 3, False),
    ("force-stop", 3, False),
    ("none", 0, False),
    ("force_stop", 3, True),    # the typo that used to run warm under a cold name
    (None, 3, True),            # `reset_policy:` with nothing after it
    ("pm clear", 3, True),      # deliberately unsupported
], ids=["default", "force-stop", "none", "typo", "empty", "pm-clear"])
def test_reset_policy_runs_what_it_announces(tmp_path, adb, value, stops, warned):
    section = {} if value is ABSENT else {"reset_policy": value}
    said: list[str] = []
    runner.collect(PACKAGE, tmp_path / "traces", 3, section=section,
                   name="startup", log=said.append)
    check(f"{stops} force-stops for {value!r}",
          adb.kinds().count("force-stop") == stops, adb.kinds())
    notes = [line for line in said if "is not supported" in line]
    check("warned exactly when the value was not one of the two", bool(notes) == warned, said)
    if warned:
        check("and the warning says what runs", "Using force-stop" in notes[0], notes)
    homes = [c for c in adb.calls if "KEYCODE_HOME" in " ".join(c)]
    check("HOME pressed with each force-stop, and never without one",
          len(homes) == stops, adb.calls)


# --- a force-stop that holds: HOME first, then the process gone (#404) --------

def am_start(state: str = "COLD", total: int = 523) -> str:
    """What `am start -W` prints for a launch it found in `state`."""
    return AM_START.replace("LaunchState: COLD", f"LaunchState: {state}").format(
        activity=ACTIVITY, total=total, wait=total + 20)


def test_the_stop_sends_the_app_home_and_waits_for_its_process_to_be_gone(tmp_path, adb):
    """With an activity of the app on screen, Android started its process again
    right after `am force-stop`, for that activity, and every repeat after the
    first launched warm under a cold start's name (an A51, Android 13)."""
    runner.collect(PACKAGE, tmp_path / "traces", 2, section={}, name="startup",
                   log=lambda m: None)
    stops = [" ".join(c[3:]) for c in adb.calls if kind(c) == "force-stop"]
    check("one adb shell call per repeat", len(stops) == 2
          and all(c[:4] == ["adb", "-s", SERIAL, "shell"] and len(c) == 5
                  for c in adb.calls if kind(c) == "force-stop"), adb.calls)
    script = stops[0]
    check("HOME first, then the force-stop",
          script.index("input keyevent KEYCODE_HOME") < script.index(f"am force-stop {PACKAGE}"),
          script)
    check("then a wait on the app's process, bounded",
          script.index(f"am force-stop {PACKAGE}") < script.index(f"while pidof {PACKAGE}")
          and f"[ $i -lt {runner.STOP_POLLS} ]" in script, script)
    # The old process was gone at the first look and the new one there a
    # moment later: a look straight after the wait missed it now and then.
    check("and a moment for the system to start it again, if it does",
          script.index("done; ") < script.index(f"sleep {runner.STOP_SETTLE_S};"), script)
    check("ending in what is left of it, and never in a failure when nothing is",
          script.endswith(f"pidof {PACKAGE} || true"), script)


@pytest.mark.parametrize("left, state, said, word", [
    ("", "COLD", None, None),
    ("23628\n", "WARM", "was running again before the recording began (pid 23628)", "warm"),
    ("", "WARM", "was gone after the force-stop and running again by the launch", "warm"),
    ("", "HOT", "was gone after the force-stop and running again by the launch", "hot"),
    ("23628 23630\n", "", "(pid 23628 23630)", "not-cold"),
    ("23628\n", "COLD", None, None),
], ids=["cold", "back-warm", "came-back-later", "hot", "no-launch-state", "died-before-launch"])
def test_a_repeat_that_was_stopped_and_did_not_start_cold_says_so(
        tmp_path, adb, left, state, said, word):
    """`am start -W` says how it found the process; the pid left after the
    stop says it where `am start` says nothing of the kind. Such a recording
    is set aside under a name of its own, and the repeat recorded again
    (#523): here the second recording starts cold."""
    adb.script["force-stop"] = [left, ""]
    adb.script["start"] = [am_start(state) if state
                           else am_start().replace("LaunchState: COLD\n", ""),
                           am_start("COLD", 610)]
    lines: list[str] = []
    results = runner.collect(PACKAGE, tmp_path / "traces", 1, section={},
                             name="startup", log=lines.append)
    warned = [line for line in lines if "not a cold start" in line]
    if said is None:
        check("a cold launch says nothing, and is recorded once",
              not warned and len(results) == 1 and not results[0].get("not_cold"),
              (lines, results))
        return
    check("a line under the repeat's own", len(warned) == 1
          and lines.index(warned[0]) == next(
              i for i, line in enumerate(lines) if "[1/1]" in line) + 1, lines)
    check(f"that says {said!r}", said in warned[0] and PACKAGE in warned[0], warned)
    check("and what the trace lacks", "neither its process start nor bindApplication"
          in warned[0], warned)
    check("the recording carries it, and is set aside",
          results[0].get("not_cold") is True and results[0].get("aside") is True, results)
    check(f"under a name of its own, `-{word}`, that no repeat's glob takes",
          results[0]["path"].name == f"startup_iter000-{word}.perfetto-trace"
          and not runner._ITERATION.match(results[0]["path"].name), results)
    check("then the repeat is recorded again, cold, under the set's name",
          len(results) == 2 and results[1]["path"].name == "startup_iter000.perfetto-trace"
          and not results[1].get("aside") and results[1]["total_time_ms"] == 610, results)
    check("and the line says so, with what is left of the set's re-recordings",
          any("set aside, out of the set: repeat 1 is recorded again (1 of the 1 "
              "re-recordings the set is given)" in s for s in lines), lines)


def test_without_a_stop_a_warm_launch_is_not_called_a_failed_cold_start(tmp_path, adb):
    """`reset_policy: none` promises no cold start: its second repeat finding
    the app in front is not a cold start gone wrong. It is a repeat that
    started nothing, and says that instead (#593)."""
    adb.script["start"] = [am_start("COLD"), am_start("HOT", 0)]
    lines: list[str] = []
    results = runner.collect(PACKAGE, tmp_path / "traces", 2,
                             section={"reset_policy": "none"}, name="startup",
                             log=lines.append)
    check("no stop, no HOME, no look for the process", "force-stop" not in adb.kinds()
          and "look" not in adb.kinds()
          and not any("KEYCODE_HOME" in " ".join(c) for c in adb.calls), adb.calls)
    check("and nothing said of a cold start", not [s for s in lines if "not a cold start" in s]
          and not any(r.get("not_cold") for r in results), (lines, results))
    check("the second repeat started nothing, and says so",
          [r.get("no_launch", False) for r in results] == [False, True]
          and any("this trace holds no launch" in s for s in lines), (lines, results))


# What an SM-A515F printed with the app already in front (#593).
AM_START_IN_FRONT = (f"Starting: Intent {{ cmp={ACTIVITY} }}\nStatus: ok\n"
                     f"LaunchState: UNKNOWN (0)\nActivity: {ACTIVITY}\nTotalTime: 0\n"
                     f"WaitTime: 12\nComplete\n")


def test_launch_without_a_reset_flags_every_repeat_that_started_nothing(
        tmp_path, monkeypatch, capsys):
    """Five repeats of `UNKNOWN (0)`, no `[!]` anywhere, and one unmarked line at
    the end: a set that looked recorded and held no launch (#593)."""
    fake = FakeAdb(script={"start": [am_start("COLD"), AM_START_IN_FRONT]})
    monkeypatch.setattr(runner, "_run", fake)
    (tmp_path / "echolot.yml").write_text(CONFIG + "  reset_policy: none\n", encoding="utf-8")
    monkeypatch.chdir(tmp_path)
    with recorder.isolated():
        code = main(["collect"])
    out, err = capsys.readouterr()
    check("exit 0: the traces are there", code == 0, err[-600:])
    check("said before recording that only the first can measure a launch",
          "only the first of these 3 can record a launch" in err
          and err.find("only the first") < err.find("[1/3]"), err)
    check("each repeat that started nothing is marked",
          err.count("[!] am start -W measured no start: the app was still in front") == 2, err)
    check("and the end line is marked and names those traces",
          "[!] 2 of 3 repeats started nothing" in err
          and "(startup_iter001.perfetto-trace, startup_iter002.perfetto-trace)" in err, err)
    check("the TotalTime line does not repeat it", "launches report TotalTime: 0" not in err, err)
    check("the three paths are still printed",
          len([ln for ln in out.splitlines() if ln.endswith(".perfetto-trace")]) == 3, out)


def test_one_repeat_without_a_reset_is_not_warned(tmp_path, adb):
    lines: list[str] = []
    runner.collect(PACKAGE, tmp_path / "traces", 1, section={"reset_policy": "none"},
                   name="startup", log=lines.append)
    check("one repeat can measure its launch", not [s for s in lines if "[!]" in s], lines)


def test_an_unmeasured_launch_is_said_once_and_as_unmeasured(tmp_path, adb):
    """`UNKNOWN` on a screen that is on: the line that says no start was
    measured is the one, whatever the stop left."""
    adb.script["force-stop"] = ["23628\n"]
    adb.script["start"] = [AM_START_UNMEASURED]
    lines: list[str] = []
    results = runner.collect(PACKAGE, tmp_path / "traces", 1, section={},
                             name="startup", log=lines.append)
    check("the unmeasured line", any("measured no start" in s for s in lines), lines)
    check("and not the other", not [s for s in lines if "not a cold start" in s]
          and not results[0].get("not_cold"), (lines, results))


def test_a_scenario_command_that_began_with_the_process_up_says_so(tmp_path, adb):
    """Command mode stops the app the same way, and `am start` is not ours
    to read there: the pid left after the stop is what says it."""
    adb.script["force-stop"] = ["", "4242\n", ""]
    lines: list[str] = []
    results = runner.collect(PACKAGE, tmp_path / "traces", 2,
                             section={"mode": "command", "command": "true"},
                             name="scroll", log=lines.append)
    check("HOME and the stop before each recording",
          [kind(c) for c in adb.calls].count("force-stop") == 3
          and all("KEYCODE_HOME" in " ".join(c) for c in adb.calls
                  if kind(c) == "force-stop"), adb.calls)
    warned = [s for s in lines if "not a cold start" in s]
    check("the second repeat's line says so", len(warned) == 1 and "(pid 4242)" in warned[0]
          and lines.index(warned[0]) - 1 == next(
              i for i, s in enumerate(lines) if "[2/2]" in s), lines)
    check("and only its recording carries it",
          [r.get("not_cold", False) for r in results] == [False, True, False], results)
    check("set aside with no launch state to name it by, and recorded again",
          [r["path"].name for r in results] == [
              "scroll_iter000.perfetto-trace", "scroll_iter001-not-cold.perfetto-trace",
              "scroll_iter001.perfetto-trace"], results)


# --- the last look before the recording (#611) -----------------------------------

def test_an_app_running_again_by_the_recording_is_stopped_again_and_said(tmp_path, adb):
    """Something on the device started the app between its stop and the
    recording — a job it had scheduled, on a real project. The look right
    before the recording finds it, and it is stopped again."""
    adb.script["look"] = ["", "4242\n"]
    lines: list[str] = []
    results = runner.collect(PACKAGE, tmp_path / "traces", 2, section={},
                             name="startup", log=lines.append)
    kinds = adb.kinds()
    second = kinds[kinds.index("pull") + 1:]
    check("the first repeat: one stop, the look found nothing",
          kinds[:kinds.index("pull")].count("force-stop") == 1, kinds)
    check("the second: stopped, looked, found, stopped again, then recorded",
          second[:6] == ["rm", "force-stop", "screen", "look", "force-stop", "rm"], second)
    check("the second stop is the whole stop, HOME first",
          sum("KEYCODE_HOME" in " ".join(c) for c in adb.calls) == 3, adb.calls)
    said = [s for s in lines if "was running again" in s]
    check("one line, under the second repeat's own",
          len(said) == 1 and lines.index(said[0]) - 1 == next(
              i for i, s in enumerate(lines) if "[2/2]" in s), lines)
    check("with the pid, and what was done about it",
          f"{PACKAGE} was running again after the stop (pid 4242), and was stopped "
          f"again before the recording" in said[0], said)
    check("a cold start after it is a cold start",
          not [s for s in lines if "not a cold start" in s]
          and not any(r.get("not_cold") for r in results), (lines, results))
    check("without a cooldown, no line about one",
          not any("stopped before each wait" in s for s in lines), lines)


def test_a_process_back_after_the_second_stop_is_stopped_once_more(tmp_path, adb):
    """The look found the app, and the stop it made left the process there:
    a recording begun now is known not to be cold before it starts (#523).
    One more stop, and the repeat says it was stopped twice."""
    adb.script["force-stop"] = ["", "4243\n", ""]
    adb.script["look"] = ["4242\n"]
    lines: list[str] = []
    results = runner.collect(PACKAGE, tmp_path / "traces", 1, section={},
                             name="startup", log=lines.append)
    kinds = adb.kinds()
    check("the stop, the look, two stops more, then the recording",
          kinds[kinds.index("force-stop"):kinds.index("rm")]
          == ["force-stop", "screen", "look", "force-stop", "force-stop"], kinds)
    under = lines[next(i for i, s in enumerate(lines) if "[1/1]" in s) + 1:]
    check("one line under the repeat, that says twice",
          under == [f"      {PACKAGE} was running again after the stop (pid 4242), and was "
                    f"stopped again, twice, before the recording"], lines)
    check("and the repeat is cold, recorded once",
          len(results) == 1 and not results[0].get("not_cold"), results)


def test_what_the_stops_leave_is_what_the_repeat_is_judged_by(tmp_path, adb):
    """A process the stops after the look could not keep down is the one the
    launch found: the line under the repeat says both, and the recording is
    set aside. No more than two stops after the look."""
    adb.script["force-stop"] = ["", "4243\n", "4243\n", ""]
    adb.script["look"] = ["4242\n", ""]
    adb.script["start"] = [am_start("WARM", 295), am_start("COLD", 610)]
    lines: list[str] = []
    results = runner.collect(PACKAGE, tmp_path / "traces", 1, section={},
                             name="startup", log=lines.append)
    kinds = adb.kinds()
    first = kinds[:kinds.index("pull")]
    check("the stop, the look, and two stops more: no third",
          first.count("force-stop") == 3, first)
    under = lines[next(i for i, s in enumerate(lines) if "[1/1]" in s) + 1:]
    check("stopped twice, then not cold with the pid left after the last stop",
          "(pid 4242), and was stopped again, twice," in under[0]
          and "running again before the recording began (pid 4243)" in under[1], lines)
    check("the recording carries it, set aside, and the repeat recorded again",
          results[0].get("not_cold") is True and results[0].get("aside") is True
          and not results[1].get("not_cold"), results)


def test_collect_sets_the_warm_repeats_aside_records_them_again_and_lists_the_cold(
        tmp_path, monkeypatch, capsys):
    """295 and 281 ms against 622: a 121% spread, and the line under it used to
    say the device was under load. The spread was between two kinds of start,
    and both warm traces went into the set, the `next` line, and the medians
    (#523). Now each is set aside and its repeat recorded again."""
    fake = FakeAdb(script={"force-stop": ["", "23628\n", "", "23779\n", ""],
                           "start": [am_start("COLD", 622), am_start("WARM", 295),
                                     am_start("COLD", 640), am_start("WARM", 281),
                                     am_start("COLD", 655)]})
    monkeypatch.setattr(runner, "_run", fake)
    (tmp_path / "echolot.yml").write_text(CONFIG, encoding="utf-8")
    monkeypatch.chdir(tmp_path)
    with recorder.isolated():
        code = main(["collect"])
    out, err = capsys.readouterr()
    printed = [s for s in out.splitlines() if s.endswith(".perfetto-trace")]
    check("exit 0, the three cold traces printed, and only those", code == 0
          and [Path(s).name for s in printed]
          == [f"startup_iter{i:03d}.perfetto-trace" for i in range(3)], (out, err[-800:]))
    check("five recordings in all", fake.kinds().count("pull") == 5, fake.kinds())
    check("each warm recording says so", err.count("not a cold start") == 2, err)
    check("the end counts them, names them, and says the set is whole",
          "[!] 2 recordings did not start cold" in err
          and "startup_iter001-warm.perfetto-trace, startup_iter002-warm.perfetto-trace" in err
          and "Each was recorded again, and the set holds 3 cold starts." in err, err)
    check("and says where to look, on the phone it recorded on (#915)",
          f"`adb -s {SERIAL} logcat -b events -d | grep am_proc_start`" in err, err)
    check("the spread is over the cold starts alone",
          "from 622 to 655 ms (spread 5%)" in err and "device is under load" not in err, err)
    traces = tmp_path / ".echolot" / "traces"
    check("the warm ones are kept beside the set",
          sorted(p.name for p in traces.glob("*-warm.perfetto-trace"))
          == ["startup_iter001-warm.perfetto-trace", "startup_iter002-warm.perfetto-trace"])
    check("collect.json counts the set's traces, not every recording",
          json.loads((tmp_path / runner.PROGRESS_FILE).read_text())["traces"] == 3)


def test_the_re_recordings_run_out_and_the_set_ends_short(tmp_path, monkeypatch, capsys):
    """A device that starts the app again after every stop would be recorded
    forever: the set gets as many recordings more as it has repeats, and
    ends with the cold starts it has."""
    fake = FakeAdb(script={"start": [am_start("COLD", 622), am_start("WARM", 295)]})
    monkeypatch.setattr(runner, "_run", fake)
    (tmp_path / "echolot.yml").write_text(CONFIG, encoding="utf-8")
    monkeypatch.chdir(tmp_path)
    with recorder.isolated():
        code = main(["collect", "-n", "2"])
    out, err = capsys.readouterr()
    check("four recordings: two asked for, two more", fake.kinds().count("pull") == 4,
          fake.kinds())
    check("exit 0 with the one cold start printed", code == 0
          and [Path(s).name for s in out.splitlines()] == ["startup_iter000.perfetto-trace"],
          (out, err[-800:]))
    check("each re-recording counted as it is spent",
          "recorded again (1 of the 2 re-recordings the set is given)" in err
          and "recorded again (2 of the 2 re-recordings the set is given)" in err, err)
    check("and the recording past them says the set ends short",
          "the 2 re-recordings the set is given are spent, so it ends one cold start "
          "short" in err, err)
    check("the end says how many of how many",
          "The set holds 1 cold start of the 2 asked for: the 2 re-recordings it is "
          "given were spent." in err, err)
    check("the warm ones numbered apart",
          sorted(p.name for p in (tmp_path / ".echolot" / "traces").glob("*-warm*.perfetto-trace"))
          == ["startup_iter001-warm-2.perfetto-trace", "startup_iter001-warm-3.perfetto-trace",
              "startup_iter001-warm.perfetto-trace"])


def test_a_set_with_no_cold_start_fails_and_says_where_the_recordings_are(
        tmp_path, monkeypatch, capsys):
    fake = FakeAdb(script={"start": [am_start("WARM", 295)]})
    monkeypatch.setattr(runner, "_run", fake)
    (tmp_path / "echolot.yml").write_text(CONFIG, encoding="utf-8")
    monkeypatch.chdir(tmp_path)
    with recorder.isolated():
        code = main(["collect", "-n", "1"])
    out, err = capsys.readouterr()
    check("exit 2, and no trace printed as the set", code == 2 and not out.strip(), (out, err))
    check("the error names the recordings and what to do",
          "none of the 2 recordings started cold" in err
          and "startup_iter000-warm.perfetto-trace, startup_iter000-warm-2.perfetto-trace" in err
          and f"`adb -s {SERIAL} logcat -b events -d | grep am_proc_start`" in err, err)
    progress = json.loads((tmp_path / runner.PROGRESS_FILE).read_text())
    check("collect.json says it failed, and why", progress["exit"] == 2
          and "none of the 2 recordings started cold" in progress["error"], progress)


def test_each_recording_keeps_how_it_started_beside_it(tmp_path, adb):
    """What `collect` says under a repeat lived in its output alone, and an
    agent that had cut it with `tail` recorded the round again to read it
    back (#619). It is kept beside each trace, the set's and those set
    aside, with the lines said under it."""
    adb.script["look"] = ["", "4242\n", ""]
    adb.script["force-stop"] = ["", "", "", "4243\n", ""]
    adb.script["start"] = [am_start("COLD", 622), am_start("WARM", 295),
                           am_start("COLD", 640)]
    lines: list[str] = []
    results = runner.collect(PACKAGE, tmp_path / "traces", 2, section={},
                             name="startup", log=lines.append)
    kept = {r["path"].name: runner.launch_record(r["path"]) for r in results}
    check("one record per recording", list(kept) == [
        "startup_iter000.perfetto-trace", "startup_iter001-warm.perfetto-trace",
        "startup_iter001.perfetto-trace"], kept)
    first, warm, again = kept.values()
    started = f"{PACKAGE}/{PACKAGE}.MainActivity"
    check("a cold start: its state, its time, cold, where it ended, nothing said",
          first == {"repeat": 1, "attempt": 1, "state": "COLD", "total_time_ms": 622,
                    "cold": True, "activity": started, "asked": started, "notes": []},
          first)
    check("the warm one: the repeat it was for, not cold, and both lines said under it",
          warm["repeat"] == 2 and warm["attempt"] == 1 and warm["state"] == "WARM"
          and warm["total_time_ms"] == 295 and warm["cold"] is False
          and [n.strip() for n in lines if "pid 424" in n]
          == [n for n in warm["notes"] if "pid 424" in n] and len(warm["notes"]) == 2, warm)
    check("the repeat recorded again says so",
          again["repeat"] == 2 and again["attempt"] == 2 and again["cold"] is True, again)


def test_without_a_stop_nothing_is_judged_cold_or_not(tmp_path, adb):
    adb.script["start"] = [am_start("COLD"), AM_START_IN_FRONT]
    results = runner.collect(PACKAGE, tmp_path / "traces", 2,
                             section={"reset_policy": "none"}, name="startup",
                             log=lambda m: None)
    records = [runner.launch_record(r["path"]) for r in results]
    check("the state as am start gave it, and no verdict on it",
          [(r["state"], r["cold"]) for r in records]
          == [("COLD", None), ("UNKNOWN (0)", None)], records)
    check("the repeat that started nothing keeps its line",
          "this trace holds no launch" in records[1]["notes"][0], records)


# --- sampling: sent to the device, and said ------------------------------------

@pytest.mark.parametrize("value, hz", [(ABSENT, None), (False, None),
                                       (True, 100), (150, 150)],
                         ids=["default", "false", "true", "rate"])
def test_sampling_reaches_the_device_and_is_said(tmp_path, adb, value, hz):
    """`runner.sampling` is the one knob that makes the app slower on purpose.

    So it is said when the recording starts, as well as sent to the device —
    the set it records compares only with another sampled one.
    """
    section = {} if value is ABSENT else {"sampling": value}
    said: list[str] = []
    runner.collect(PACKAGE, tmp_path / "traces", 1, section=section,
                   name="startup", log=said.append)
    recording = adb.stdin[adb.kinds().index("perfetto")] or ""
    if hz is None:
        check("no sampler unless asked for", "linux.perf" not in recording, recording)
        check("and nothing said about one", not [s for s in said if "sampling" in s], said)
        return
    check("the sampler is in the device's config, at the rate asked",
          "linux.perf" in recording and f"frequency: {hz} " in recording, recording)
    check("the log says it samples, and at what rate",
          any(f"sampling callstacks at {hz} Hz" in line for line in said), said)


# --- the previous set moves when a new trace takes its place, not before ------

@pytest.mark.parametrize("listing, section, fail", [
    (NO_DEVICES, {}, None),
    (TWO_DEVICES, {}, None),
    (UNAUTHORIZED, {}, None),
    (ONE_DEVICE, {"mode": "lanuch"}, None),
    (ONE_DEVICE, {"mode": "command"}, None),
    (ONE_DEVICE, {"duration_ms": "12s"}, None),
    (ONE_DEVICE, {"sampling": "fast"}, None),
    (ONE_DEVICE, {}, "perfetto"),
    (ONE_DEVICE, {}, "wait"),
], ids=["no-device", "several", "unauthorized", "mode-typo", "no-command",
        "duration-unit", "sampling-word", "perfetto-refused", "wait-failed"])
def test_a_collect_that_fails_before_its_first_trace_leaves_the_set_alone(
        tmp_path, adb, listing, section, fail):
    """The baseline is the first thing a re-record loses, and it was lost for nothing.

    `set_aside` ran first thing, so a collect that stopped at once — no phone
    attached, a typo in the mode — still emptied .echolot/traces of the set
    the next report was to be compared against.
    """
    adb.listing, adb.fail = listing, fail
    out = tmp_path / "traces"
    before = old_set(out)
    moved: list[Path] = []
    with pytest.raises(runner.RunnerError):
        runner.collect(PACKAGE, out, 3, section=section, name="startup",
                       log=lambda m: None, on_set_aside=moved.append)
    check("the set is where it was",
          sorted(p.name for p in out.glob("*.perfetto-trace")) == before)
    check("with nothing set aside", not moved and not [p for p in out.iterdir() if p.is_dir()],
          list(out.iterdir()))


def test_the_set_moves_after_the_device_check_and_before_the_first_pull(tmp_path, adb):
    out = tmp_path / "traces"
    before = old_set(out)
    moved: list[Path] = []

    def aside(d: Path) -> None:
        moved.append(d)
        adb.calls.append(["<set aside>"])

    runner.collect(PACKAGE, out, 2, section={}, name="startup",
                   log=lambda m: None, on_set_aside=aside)
    kinds = adb.kinds()
    check("once", kinds.count("<set aside>") == 1 and len(moved) == 1, kinds)
    where = kinds.index("<set aside>")
    check("after the device check and the first recording, right before its pull",
          kinds[:where] == ["devices", "installed", "resolve", "screen", "settings",
                            "force-stop", "screen", "look", "rm", "perfetto", "start",
                            "wait"]
          and kinds[where + 1] == "pull", kinds)
    check("the old set is in the directory it went to",
          sorted(p.name for p in moved[0].iterdir()) == before)


def test_a_scenario_whose_name_begins_with_this_ones_is_left_alone(tmp_path, adb):
    """`startup_*` used to take `startup_warm_*` along with it."""
    out = tmp_path / "traces"
    old_set(out)
    warm = old_set(out, "startup_warm", 2)
    (out / "startup_probe_2026-09-05.perfetto-trace").write_bytes(b"probe")
    moved: list[Path] = []
    runner.collect(PACKAGE, out, 1, section={}, name="startup",
                   log=lambda m: None, on_set_aside=moved.append)
    check("the warm set stayed",
          sorted(p.name for p in out.glob("startup_warm_*")) == warm)
    check("this scenario's probe went with its set",
          (moved[0] / "startup_probe_2026-09-05.perfetto-trace").exists(),
          list(moved[0].iterdir()))


# --- an app that is not there (#385) -------------------------------------------

def test_an_app_that_is_not_installed_stops_collect_before_anything_is_recorded(
        tmp_path, adb):
    """`runner.activity` named, so nothing else asks the device: `am start`
    of the missing app printed an error, exited 0, and five traces of the
    device and no app went to an agent's loop."""
    out = tmp_path / "traces"
    before = old_set(out)
    adb.script["installed"] = [""]
    with pytest.raises(runner.RunnerError) as e:
        runner.collect(PACKAGE, out, 3, section={"activity": ACTIVITY},
                       name="startup", log=lambda m: None)
    check("said, with the device", f"{PACKAGE} is not installed on {SERIAL}" in str(e.value),
          str(e.value))
    kinds = adb.kinds()
    check("nothing stopped, recorded or launched",
          not {"force-stop", "perfetto", "start"} & set(kinds), kinds)
    check("and the set from before is where it was",
          sorted(p.name for p in out.iterdir()) == before, list(out.iterdir()))


def test_am_starts_error_stops_the_set_at_that_repeat(tmp_path, adb):
    """An activity that is not there, in an app that is: the package check
    passes, and `am start` says so and exits 0."""
    out = tmp_path / "traces"
    adb.script["start"] = [AM_START_MISSING]
    with pytest.raises(runner.RunnerError) as e:
        runner.collect(PACKAGE, out, 3, section={"activity": ACTIVITY},
                       name="startup", log=lambda m: None)
    said = str(e.value)
    check("at the first repeat, with am start's own line",
          said.startswith("repeat 1 of 3: ") and "does not exist." in said
          and "runner.activity" in said, said)
    kinds = adb.kinds()
    check("the recording waited out and removed, and never pulled",
          kinds[-2:] == ["wait", "rm"] and "pull" not in kinds, kinds)
    check("no trace took a name", not out.exists() or not list(out.iterdir()),
          list(out.iterdir()) if out.exists() else None)


# --- command mode: the scenario runs against the device being recorded -------

def test_the_scenario_command_gets_the_device_as_android_serial(tmp_path, adb):
    """`adb shell …` inside the scenario, with two devices attached.

    It used to inherit no serial, so with a second device plugged in it
    failed with "more than one device" — `--device` or not.
    """
    adb.listing = TWO_DEVICES
    seen = tmp_path / "serials.txt"
    runner.collect(PACKAGE, tmp_path / "traces", 2, device="emulator-5554",
                   section={"mode": "command", "reset_policy": "none",
                            "command": f'echo "$ANDROID_SERIAL" >> "{seen}"'},
                   name="scroll", log=lambda m: None)
    check("each iteration's scenario saw the device it was recorded on",
          seen.read_text(encoding="utf-8").split() == ["emulator-5554"] * 2,
          seen.read_text(encoding="utf-8"))
    kinds = adb.kinds()
    check("and nothing but the screen, the device's settings, the app as each "
          "repeat finds it (#1133), record, wait, pull and the phone's copy removed "
          "around it",
          kinds[1:] == ["screen", "settings"]
          + ["screen", "at-start", "rm", "perfetto", "wait", "pull", "rm"] * 2,
          kinds)


def test_without_device_the_one_attached_is_the_serial(tmp_path, adb):
    seen = tmp_path / "serial.txt"
    runner.collect(PACKAGE, tmp_path / "traces", 1,
                   section={"mode": "command", "command": f'echo "$ANDROID_SERIAL" > "{seen}"'},
                   name="scroll", log=lambda m: None)
    check("the one device", seen.read_text(encoding="utf-8").strip() == SERIAL,
          seen.read_text(encoding="utf-8"))


# --- the devices table --------------------------------------------------------

@pytest.mark.parametrize("listing, wanted", [
    (TWO_DEVICES, ["several devices connected", "--device", "runner.device"]),
    (UNAUTHORIZED, ["Allow USB debugging"]),
    (OFFLINE, ["offline", "adb kill-server"]),
    (NO_PERMISSIONS, ["may not open this device", "plugdev", "udev rules"]),
    (NO_DEVICES, ["no devices at all"]),
], ids=["several", "unauthorized", "offline", "no-permissions", "none"])
def test_what_adb_lists_is_the_sentence_collect_says(adb, listing, wanted):
    adb.listing = listing
    with pytest.raises(runner.RunnerError) as e:
        runner.pick_device()
    for words in wanted:
        check(f"says {words!r}", words in str(e.value), str(e.value))
    check("never a state called `no`", "state is no," not in str(e.value), str(e.value))


def test_a_named_device_in_a_bad_state_says_which_state(adb):
    adb.listing = NO_PERMISSIONS
    with pytest.raises(runner.RunnerError) as e:
        runner.pick_device(SERIAL)
    check("the udev hint for the device named", "udev rules" in str(e.value), str(e.value))
    adb.listing = ONE_DEVICE
    with pytest.raises(runner.RunnerError) as e:
        runner.pick_device("emulator-5556")
    check("a serial that is not there lists what is",
          "not among the connected ones" in str(e.value) and SERIAL in str(e.value),
          str(e.value))


def test_crlf_and_the_daemon_notice_are_not_devices(adb):
    adb.listing = CRLF
    check("the one device, without a carriage return", runner.pick_device() == SERIAL,
          runner.parse_devices(CRLF))
    check("found by name as well", runner.pick_device(SERIAL) == SERIAL, "")
    check("and nothing else was read as one", runner.devices() == [(SERIAL, "device")],
          runner.devices())


def test_scan_reads_the_same_states(monkeypatch):
    listing = (
        "List of devices attached\r\n"
        f"{SERIAL}               no permissions (missing udev rules? user is in the "
        "plugdev group); see [http://developer.android.com/tools/device.html] "
        "usb:1-4 transport_id:2\r\n"
        "emulator-5554          device product:sdk_gphone64 model:sdk_gphone64 "
        "device:emu64a transport_id:1\r\n\r\n")
    monkeypatch.setattr(runner, "_run", lambda args, stdin=None, timeout=120: listing)
    found = {d["serial"]: d for d in scan.devices_attached()}
    check("both devices", set(found) == {SERIAL, "emulator-5554"}, found)
    check("the Linux state whole", found[SERIAL]["state"] == "no permissions", found[SERIAL])
    check("the emulator's model", found["emulator-5554"]["model"] == "sdk_gphone64"
          and found["emulator-5554"]["emulator"], found["emulator-5554"])


@pytest.mark.parametrize("failure, note", [
    (runner.AdbNotFound("adb not found"), "adb is not on PATH"),
    (runner.RunnerError("no answer within 30s from: adb devices -l"),
     "did not list the devices: no answer within 30s"),
], ids=["missing", "timeout"])
def test_scan_says_why_no_device_was_listed(tmp_path, monkeypatch, failure, note):
    """Every failure of adb's used to read "adb is not on PATH"."""
    def fail(args, stdin=None, timeout=120):
        raise failure
    monkeypatch.setattr(runner, "_run", fail)
    facts = scan.describe(tmp_path, devices=True)
    check("no devices", facts.devices is None, facts.devices)
    check(f"and the note says {note!r}", any(note in n for n in facts.notes), facts.notes)


# --- the CLI: TotalTime 0, and gradle mode from another directory -------------

CONFIG = f"""\
project:
  package: {PACKAGE}
scenario:
  name: startup
runner:
  iterations: 3
"""


def test_a_launch_nobody_timed_is_a_note_not_a_crash(tmp_path, monkeypatch, capsys):
    """`TotalTime: 0` went into the spread as a divisor, after the pull.

    The ZeroDivisionError came out of `collect` with three traces on disk
    and none of their paths printed.
    """
    fake = FakeAdb(totals=(0, 480, 0))
    monkeypatch.setattr(runner, "_run", fake)
    (tmp_path / "echolot.yml").write_text(CONFIG, encoding="utf-8")
    monkeypatch.chdir(tmp_path)
    with recorder.isolated():
        code = main(["collect"])
    out, err = capsys.readouterr()
    check("exit 0", code == 0, err[-600:])
    printed = [line for line in out.splitlines() if line.endswith(".perfetto-trace")]
    check("the three paths are printed", len(printed) == 3, out)
    check("the untimed launches are named", "2 of 3 launches report TotalTime: 0" in err, err)
    check("and no spread is made of one number", "spread" not in err, err)


def wrapper(app: Path, body: str) -> None:
    app.mkdir(parents=True, exist_ok=True)
    script = app / "fake-gradlew"
    script.write_text("#!/bin/sh\n" + body, encoding="utf-8")
    script.chmod(0o755)


GRADLE_CONFIG = f"""\
project:
  package: {PACKAGE}
scenario:
  name: startup
runner:
  mode: gradle
  gradle: ./fake-gradlew
  gradle_task: ":benchmark:connectedBenchmarkAndroidTest"
  project_root: app
  device: {SERIAL}
"""

WRITES_TWO = """\
printf %s "$ANDROID_SERIAL" > serial.txt
d="benchmark/build/outputs/connected_android_test_additional_output/benchmark/connected/Pixel"
mkdir -p "$d"
printf one > "$d/StartupBenchmark_startup_iter000_2026-09-28.perfetto-trace"
printf two > "$d/StartupBenchmark_startup_iter001_2026-09-28.perfetto-trace"
"""


@pytest.fixture
def no_adb(monkeypatch) -> FakeAdb:
    """Gradle mode picks its device through gradle, and drives nothing on it.
    It asks the phone it names only around the task, and only to read: the
    app's install before and after it, and its power before (#524)."""
    fake = FakeAdb()
    monkeypatch.setattr(runner, "_run", fake)
    monkeypatch.delenv("ANDROID_SERIAL", raising=False)
    yield fake
    asked = [k for k in fake.kinds() if k != "devices"]
    check("gradle mode asked adb only to read around the task",
          asked in ([], ["installed", "screen", "installed"]), fake.kinds())


def test_gradle_mode_follows_the_config_not_the_shell(tmp_path, monkeypatch, capsys, no_adb):
    """`-c` into another directory: project_root, -o and the device all follow it.

    `runner.project_root` resolved against wherever `echolot` was started,
    while -o and the investigation followed the config — so the same config
    ran gradle in two different places depending on the shell. `runner.device`
    never reached gradle at all, and `-n` was dropped without a word.
    """
    project = tmp_path / "project"
    wrapper(project / "app", WRITES_TWO)
    (project / "echolot.yml").write_text(GRADLE_CONFIG, encoding="utf-8")
    baseline = old_set(project / ".echolot" / "traces")
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    monkeypatch.chdir(elsewhere)

    with recorder.isolated():
        code = main(["collect", "-c", str(project / "echolot.yml"), "-n", "1"])
    out, err = capsys.readouterr()
    check("exit 0", code == 0, err[-800:])
    traces = project / ".echolot" / "traces"
    check("both traces landed beside the config",
          sorted(p.name for p in traces.glob("*.perfetto-trace"))
          == ["startup_iter000.perfetto-trace", "startup_iter001.perfetto-trace"],
          list(traces.iterdir()))
    check("and the set before them was set aside, whole",
          [sorted(p.name for p in d.iterdir()) for d in traces.iterdir() if d.is_dir()]
          == [baseline], list(traces.iterdir()))
    check("nothing landed where echolot was started", list(elsewhere.iterdir()) == [],
          list(elsewhere.iterdir()))
    check("gradle ran in project_root, taken from the config's directory",
          f"in {(project / 'app').resolve()}" in err, err)
    check("with the device as ANDROID_SERIAL",
          (project / "app" / "serial.txt").read_text(encoding="utf-8") == SERIAL)
    check("and -n said not to reach the benchmark",
          "-n does not reach the macrobenchmark" in err, err)
    check("the paths are printed", out.count(".perfetto-trace") == 2, out)


# A macrobenchmark that could not set up the SDK half of its tracing, as
# gradle prints it: the exception on stdout, the frame around it on stderr.
SDK_FAILURE = """\
echo "> Task :benchmark:connectedBenchmarkAndroidTest"
echo "Starting 1 tests on Pixel 6 - 14"
echo "com.example.benchmark.StartupBenchmark > startup[Pixel 6 - 14] FAILED"
echo "        java.lang.IllegalStateException: Issue while enabling Perfetto SDK tracing in com.example.app: binary verification error"
echo "        at androidx.benchmark.perfetto.PerfettoCapture.enableAndroidxTracingPerfetto(PerfettoCapture.kt:118)"
echo "Tests on Pixel 6 - 14 failed: There was 1 failure(s)."
echo "FAILURE: Build failed with an exception." >&2
echo "* What went wrong:" >&2
echo "Execution failed for task ':benchmark:connectedBenchmarkAndroidTest'." >&2
echo "> There were failing tests. See the report at: file:///work/app/benchmark/build/reports/androidTests/connected/benchmark/index.html" >&2
exit 1
"""

# The arguments a real config carries, which make the command line long.
GRADLE_ARGS = """\
  gradle_args:
    - -Pandroid.testInstrumentationRunnerArguments.class=com.example.benchmark.StartupBenchmark
    - -Pandroid.testInstrumentationRunnerArguments.androidx.benchmark.suppressErrors=EMULATOR,LOW-BATTERY,UNLOCKED
    - -Pandroid.testInstrumentationRunnerArguments.androidx.benchmark.fullTracing.enable=true
"""


def test_a_failed_gradle_run_keeps_its_cause_and_its_hint(tmp_path, monkeypatch, capsys, no_adb):
    """What `echolot` and the run log say after gradle fails.

    The progress file kept the first line of the error — "the scenario
    command returned 1:", after every gradle failure — so the `collect` line
    of `echolot` named no cause. The run log cut the whole message at 800
    characters, which on a failure like this one fell before the hint.
    """
    monkeypatch.delenv("ECHOLOT_NO_RECORD", raising=False)
    project = tmp_path / "project"
    wrapper(project / "app", SDK_FAILURE)
    (project / "echolot.yml").write_text(GRADLE_CONFIG + GRADLE_ARGS, encoding="utf-8")
    baseline = old_set(project / ".echolot" / "traces")
    monkeypatch.chdir(tmp_path)

    with recorder.isolated():
        code = main(["collect", "-c", str(project / "echolot.yml")])
    _, err = capsys.readouterr()
    check("exit 2", code == 2, err[-600:])
    printed = err[err.find("collection error:"):]
    check("the case is the real one: the hint comes later than the log's 800",
          printed.find("perfettoSdkTracing.enable=false") > 800, printed)
    check("the set before it is where it was",
          sorted(p.name for p in (project / ".echolot" / "traces").iterdir()) == baseline)

    progress = json.loads((project / runner.PROGRESS_FILE).read_text(encoding="utf-8"))
    check("the progress file names the cause",
          "binary verification error" in progress["error"], progress)
    check("and the hint", "perfettoSdkTracing.enable=false" in progress["error"], progress)
    check("not the line that says nothing",
          not progress["error"].startswith("the scenario command returned"), progress)

    runs = recorder.read(project / recorder.LOG_FILE)
    logged = runs[-1].get("error") or ""
    check("the run log leads with the cause", logged.startswith(
        "collection error: java.lang.IllegalStateException"), logged[:200])
    check("and keeps the hint inside what it keeps",
          "perfettoSdkTracing.enable=false" in logged, logged)
