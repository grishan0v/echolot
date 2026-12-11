"""Check the app: what one press of the button in `echolot ui` runs, and how a
run is read back from the files it leaves.

A press runs what a person would run by hand, as the commands they are:

    echolot collect -c echolot.yml -n 3
    echolot analyze .echolot/traces/<scenario>_iter*.perfetto-trace -c echolot.yml --html
    echolot compare .echolot/out/before.json --html (once a report was there before)

so the report is the one the terminal gives. They run as a job
(`echolot/job.py`), a process beside the server, and nothing about a run is
kept in the server: this module reads it from the job's file and from
`.echolot/log/collect.json`, the file `collect` writes as it goes and
`echolot` reads its `collect` line from. That file says how many launches
there are and how many are done, once per launch, which is all a page needs to
tick them off; `collect` gained no output of its own for this.

Three things are decided here and nowhere else:

- what the button is on this visit (`offer`): record and read, or read the
  recordings that are already there, for each scenario of the config; how long
  that takes, from the config; and why it cannot run, from the ready lines and
  the next step the start page already has;
- what a press starts (`start`): the commands, and the copy of the report
  before it that `compare` is given;
- what a run looks like now (`reading`): a row per launch and per step, and,
  once it ended, what was kept and what the command that failed said.

Nothing is written to `echolot.yml`, or to `local.yml`: the scenario and the
number of launches go to the commands as arguments. The field of that number
starts where the page's last check of the same scenario left it, read back
from the job's own file (`last_launches`), else at `runner.iterations`; a
press that sends none, the answer's and the comparison's Check again, records
that same number.
"""

from __future__ import annotations

import contextlib
import glob as glob_mod
import math
import re
import shlex
import shutil
import statistics
import sys
import threading
import time
from pathlib import Path
from typing import Any, Callable, NamedTuple

from . import compare as compare_mod
from . import files as files_mod
from . import project as project_mod
from . import benchmodes, job, ready, recorder, runner, stabilize, state, stats, when
from .config import LAUNCH, NO_ANCHOR, PACKAGE, Config, ConfigError
from .runner import DURATION_MS, GRADLE_LOG, ITERATIONS, MODE
from .stabilize import COOLDOWN
from .pages import compare_page, i18n, report_page
from .words import Said, joined
from .words import counted as _counted
from .words import lasted
from .words import is_ms as _ms

JOB = "check"
RECORD, READ = "record", "read"
# A run of the same job that reads recordings from a folder elsewhere
# (`echolot/elsewhere.py`, #479): one thing at a time, Stop and the run's
# list are the button's.
ELSEWHERE = "elsewhere"

# How many launches one press records where the config's `runner.iterations`
# is not a whole number to start from. Otherwise the field starts at that
# number, the one `echolot collect` takes in a terminal: a field that started
# at three said "four a side" beside it (#825).
LAUNCHES = 3
MOST = 20

# What a launch takes beside its recording (the app stopped, the recorder
# started, the file pulled off the phone), and what reading one recording
# takes when the project has never read one: 2.3 s each over 10 MB recordings
# on a laptop, measured on one, three and five of them. A project that has
# read recordings has its own number in the run log (`read_s`): five cold
# starts of 22–25 MB took 6.8 s each on the same laptop, five 40 s scrolls of
# 66–71 MB 6.1 s each, so neither this number nor the files' size says it.
AROUND_S = 4.0
READ_S = 2.5
# How long a run that ended stays on the start page as the last thing that
# happened. After a day it is no news: the page shows the project as it stands.
NEWS_S = 24 * 3600.0

# Every sentence here a page shows names its message in the pages' catalogs
# too (`Said`, #1415): a page in another language says it in that one.
LABEL = {"first": Said("check.label.first", "Check the app"), "again": Said("check.label.again", "Check again"),
         READ: Said("check.label.read", "Read the recordings")}

# How many of the last lines a command printed the page shows when it failed:
# `collect`'s error, Gradle's whole "What went wrong" block and its advice
# among them, and where the rest is.
SAID_LINES = 20


class Refusal(Exception):
    """A press that starts nothing: the page's title, a sentence, a status."""

    def __init__(self, title: str, text: str, status: int = 409):
        super().__init__(text)
        self.title, self.text, self.status = title, text, status


# ---------------------------------------------------------------------------
# how long it takes, in words


# `about`'s words, and the same as a bound, "at most …", without the "about".
_ABOUT = {"seconds": "check.about.seconds", "minutes": "check.about.minutes", "minute": "check.about.minute",
          "minute_half": "check.about.minute_half", "minutes_half": "check.about.minutes_half"}
_AT_MOST = {"seconds": "check.at_most.seconds", "minutes": "check.at_most.minutes", "minute": "check.at_most.minute",
            "minute_half": "check.at_most.minute_half", "minutes_half": "check.at_most.minutes_half"}


def about(seconds: float, bare: bool = False) -> str:
    """A stretch of time the way a person says it: to five seconds under a
    minute, to half a minute after. `bare` leaves the "about" off, for a
    bound: "at most 3 minutes"."""
    if seconds < 55:
        n, how, text = max(5, int(round(seconds / 5.0)) * 5), "seconds", "{n} seconds"
    elif seconds >= 285:
        n, how, text = int(round(seconds / 60.0)), "minutes", "{n} minutes"
    else:
        whole, half = divmod(int(round(seconds / 30.0)), 2)
        if whole == 1:
            n, how, text = 1, *(("minute_half", "a minute and a half") if half else ("minute", "a minute"))
        else:
            n, how, text = whole, *(("minutes_half", "{n} and a half minutes") if half else ("minutes", "{n} minutes"))
    text = text.format(n=n)
    return Said(_AT_MOST[how], text, n=n) if bare else Said(_ABOUT[how], f"about {text}", n=n)


# Why a press that reads the recordings again waits: a check is at work.
CHECK_RUNNING = Said("check.why.check_running", "Not now: a check is running. The start page shows how far it is.")


def read_again(n: int, unread: bool) -> Said:
    """What a press that reads the `n` recordings here does, beside it on the
    time limit's card: those newer than the report, `unread`, or all of them
    read again, how long that takes, and that the phone is not needed. A
    message, so that a page says it in its language (#1651)."""
    took = about(n * READ_S)
    if unread:
        return Said("check.hint.unread", f"{_counted(n, 'recording waits', 'recordings wait')} to be read, newer "
                    f"than the report. Reading {'it' if n == 1 else 'them'} takes {took}. The phone is not needed.",
                    n=n, about=took)
    return Said("check.hint.reread", f"The {_counted(n, 'recording', 'recordings')} that {'is' if n == 1 else 'are'} "
                f"here {'is' if n == 1 else 'are'} read again: {took}. The phone is not needed.", n=n, about=took)


def _whole(value: Any) -> int | None:
    """A number of launches: a whole number, one or more. None for anything
    else. `runner.iterations: five` is a config that loads, and `collect`
    writes "five" into its progress file before it stops and says so."""
    return value if isinstance(value, int) and not isinstance(value, bool) and value >= 1 else None


def _noun(mode: str) -> tuple[str, str]:
    """What one repeat is called: the app is launched by echolot itself, or a
    command of the project runs the scenario."""
    return ("launch", "launches") if mode == "launch" else ("run", "runs")


def _record_s(section: dict[str, Any], n: int) -> float:
    try:
        each = float(DURATION_MS.read(section)) / 1000.0
    except (TypeError, ValueError):
        each = 12.0
    return n * (each + AROUND_S)


# How many of the last `analyze`s the time to read one recording is taken
# from (`read_s`).
READS_KEPT = 5


def read_s(project: Path, scenario: str | None = None) -> float:
    """What reading one recording takes on this machine, for this app: of the
    last `READS_KEPT` `analyze`s of the run log that read recordings and
    ended well, the median time a trace took, each run standing for as many
    traces as it read; those of the same scenario when there are any, else
    those that name none. `READ_S` when the log has none (#556).

    Not the last run alone. A run that read the build's R8 mapping for the
    first time took 29 s for one trace where the five-trace runs after it,
    reading the mapping from its cache, took 1–2 s a trace; as the last
    `analyze` before a check, that one cold trace stood for five warm ones,
    and the start page said "about 4 minutes" for a check that took 90 s
    (#1131). Counted trace by trace, one cold read is one trace among the
    warm ones the next run reads."""
    same: list[tuple[float, int]] = []
    other: list[tuple[float, int]] = []
    for run in recorder.read(project / recorder.LOG_FILE):
        if not isinstance(run, dict) or run.get("cmd") != "analyze" or run.get("exit") != 0:
            continue
        facts, ms = run.get("facts"), run.get("ms")
        traces = facts.get("traces") if isinstance(facts, dict) else None
        if (isinstance(traces, bool) or not isinstance(traces, int) or traces < 1
                or isinstance(ms, bool) or not isinstance(ms, (int, float)) or ms <= 0):
            continue
        argv = run.get("argv") if isinstance(run.get("argv"), list) else []
        named = [argv[i + 1] for i, a in enumerate(argv[:-1]) if a == "--scenario"]
        # One of the same scenario over one that names none; one of another
        # scenario says nothing of this.
        each = (ms / 1000.0 / traces, traces)
        if scenario and scenario in named:
            same.append(each)
        elif scenario is None or not named:
            other.append(each)
    runs = (same or other)[-READS_KEPT:]
    if not runs:
        return READ_S
    return statistics.median(t for t, n in runs for _ in range(n))


def round_s(project: Path, scenario: str | None = None) -> float | None:
    """What the last recording of this scenario that ended well took here,
    in seconds: the last such `collect` of the run log, of this scenario or of
    one that names none. None when the log has none. A macrobenchmark's round
    is a build, an install and its own launches, and the project's last one
    says more of the next than any number written here."""
    took = None
    for run in recorder.read(project / recorder.LOG_FILE):
        if not isinstance(run, dict) or run.get("cmd") != "collect" or run.get("exit") != 0:
            continue
        facts, ms = run.get("facts"), run.get("ms")
        named = facts.get("scenario") if isinstance(facts, dict) else None
        if not _ms(ms) or ms <= 0 or (scenario and named and named != scenario):
            continue
        took = ms / 1000.0
    return took


# The exit a `collect` stopped by Ctrl-C, or by Stop on the start page, leaves in the run log.
STOPPED_EXIT = 130


def cool_s(project: Path, scenario: str | None = None) -> float | None:
    """What a launch of this scenario waited for the phone to cool, most
    often, in seconds: the median over every kept launch of the last
    `READS_KEPT` `collect`s of the run log that ended well or were stopped
    (`STOPPED_EXIT`) and waited where the config asked (`cooled_s`), of this
    scenario or of one that names none. 0 where none of them needed to wait;
    None where the log has no such run."""
    waits: list[list[float]] = []
    for run in recorder.read(project / recorder.LOG_FILE):
        if not isinstance(run, dict) or run.get("cmd") != "collect" or run.get("exit") not in (0, STOPPED_EXIT):
            continue
        facts = run.get("facts") if isinstance(run.get("facts"), dict) else {}
        named, cooled = facts.get("scenario"), facts.get("cooled_s")
        if (scenario and named and named != scenario) or not isinstance(cooled, list):
            continue
        each = [float(w) for w in cooled if _ms(w) and not isinstance(w, bool) and w >= 0]
        if each:
            waits.append(each)
    every = [w for run in waits[-READS_KEPT:] for w in run]
    return statistics.median(every) if every else None


def _span(seconds: int) -> str:
    """A limit in seconds as a person says it: "3 minutes", "90 seconds"."""
    if seconds % 60 == 0:
        return Said("check.span.minutes", f"{seconds // 60} minute{'' if seconds == 60 else 's'}", n=seconds // 60)
    return Said("check.span.seconds", f"{seconds} seconds", n=seconds)


def phone_words(package: str | None, installed: bool | None, keeps: bool) -> str:
    """What a macrobenchmark's round does to the app on the phone, said
    before the press. Its connected test task installs its own build of the
    app, taking the one that is there off the phone, the app's data with it,
    and removes its own when it ends unless the round's gradle_args keep it
    (`runner.keeps_installed`). `installed` is whether the phone has the app
    now, None where that was not asked."""
    app = f"`{package}`" if package else Said("check.phone.the_app", "the app")
    after = "which stays installed after it" if keeps else "and removes that build too when it ends"
    if installed:
        text = f"It takes {app} off this phone, and the app's data with it, to put its own build there, {after}."
        return Said("check.phone.there_keeps" if keeps else "check.phone.there", text, app=app)
    if installed is False:
        text = (f"It puts its own build of {app} on the phone"
                + (", which stays installed after it." if keeps else " and removes it when it ends."))
        return Said("check.phone.absent_keeps" if keeps else "check.phone.absent", text, app=app)
    text = (f"It puts its own build of {app} on the phone in place of any that is there, and the app's data "
            f"there goes with it; " + ("its own build stays installed after it." if keeps else
                                       "it removes its own build too when it ends."))
    return Said("check.phone.unknown_keeps" if keeps else "check.phone.unknown", text, app=app)


# The line beside the button, by what one repeat is called (`_noun`).
_HINT = {
    "launch": {"as_many": "check.hint.as_many_launches", "counted": "check.hint.launches",
               "cooled": "check.hint.cooled_launch", "cool_none": "check.hint.cool_none_launch",
               "cool_may": "check.hint.cool_may_launch"},
    "run": {"as_many": "check.hint.as_many_runs", "counted": "check.hint.runs", "cooled": "check.hint.cooled_run",
            "cool_none": "check.hint.cool_none_run", "cool_may": "check.hint.cool_may_run"},
}


def hint(do: str, mode: str, n: int | None, section: dict[str, Any], *, unread: int = 0,
         before: int | None = None, each_s: float = READ_S, package: str | None = None,
         installed: bool | None = None, took: float | None = None, gathered: int = 0,
         cooled: float | None = None) -> str:
    """The line beside the button: how many launches, about how long, and that
    the code is not touched. `before` is how many launches the report before
    it was made from, when a comparison follows. `each_s` is what reading one
    recording takes (`read_s`). A macrobenchmark's says what its round does
    to `package` on the phone (`phone_words`); `installed` is whether the
    phone has it now. How long it takes is the last round's time (`took`,
    `round_s`) with the reading of the `gathered` recordings it left, where
    the project has one.

    With `runner.cooldown`, the phone may wait to cool before each launch (a
    macrobenchmark's round, once before its task, where `max_c` is set), up
    to its `timeout_s` each, and less once the reading stops falling.
    `cooled` is what a launch most often waited the last times (`cool_s`):
    counted in the time and said, else the most the waits can add, said as
    the bound it is."""
    then = Said("check.hint.then", ", then a comparison with the report before it") if before else ""
    try:
        cooldown = stabilize.cooldown_of(section) if COOLDOWN.read(section) else None
    except runner.RunnerError:
        # A cooldown that does not read stops `collect` before anything is
        # touched, and says why: there is no wait to count.
        cooldown = None
    if do == READ:
        took = about(unread * each_s)
        return Said("check.hint.read", f"{_counted(unread, 'recording is', 'recordings are')} already here. Reading "
                    f"{'it' if unread == 1 else 'them'} takes {took}{then}. The phone is not needed.",
                    n=unread, about=took, then=then)
    if mode == "gradle":
        if took and gathered:
            spent = about(took + gathered * each_s)
            long = Said("check.hint.round_gathered", f"{gathered} the last time, {spent}", n=gathered, about=spent)
        elif took:
            spent = about(took)
            long = Said("check.hint.round_took", f"{spent} the last time", about=spent)
        else:
            long = Said("check.hint.round_often", "often a few minutes")
        first = ""
        if cooldown is not None and cooldown.max_c is not None:
            span = _span(cooldown.timeout_s)
            first = Said("check.hint.round_cool", f" The phone may first wait up to {span} to cool down.", span=span)
        phone = phone_words(package, installed, runner.keeps_installed(section))
        return Said("check.hint.round", f"This runs the project's macrobenchmark, which decides how many launches it "
                    f"takes: {long}{then}. {phone} Nothing in your code changes.{first}",
                    long=long, then=then, phone=phone, first=first)
    one, many = _noun(mode)
    keys = _HINT[one]
    if not n:
        # No number to count with: the config's own does not read as one,
        # and `collect` says so the moment it is started.
        return Said(keys["as_many"], f"As many {many} as `runner.iterations` in the config says{then}. Nothing in "
                    "your code changes.", then=then)
    waits = n * cooled if cooldown is not None and cooled else 0.0
    took = about(_record_s(section, n) + n * each_s + waits)
    text = Said(keys["counted"], f"{_counted(n, one, many)}, {took}{then}. Nothing in your code changes.",
                n=n, about=took, then=then)
    if cooldown is not None:
        limit = _span(cooldown.timeout_s)
        if cooled:
            each = about(cooled)
            text = joined([text, Said(keys["cooled"], f"That counts the phone cooling down before each {one}: "
                                      f"{each} each the last times, and a wait can take up to {limit}.",
                                      about=each, limit=limit)])
        elif cooled == 0:
            text = joined([text, Said(keys["cool_none"], f"The phone may wait to cool down before each {one}, up to "
                                      f"{limit}; the last times it did not need to.", limit=limit)])
        else:
            most = about(n * cooldown.timeout_s, bare=True)
            text = joined([text, Said(keys["cool_may"], f"The phone may also wait to cool down before each {one}: "
                                      f"at most {limit} each, or less once it stops cooling, so at most {most} "
                                      "more.", limit=limit, most=most)])
    if before and stats.cut(before, n) is None:
        # `compare`'s own rule: too few a side to be sure of any move.
        text = joined([text, Said("check.hint.four_a_side", "To tell a change from chance it takes four launches "
                                  "a side: All settings has the number.")])
    return text


# ---------------------------------------------------------------------------
# what the button is on this visit


def _files(project: Path, shown: list[str] | None) -> list[Path]:
    return [project / name for name in shown or ()]


def _newest(paths: list[Path]) -> float:
    stamps = []
    for path in paths:
        with contextlib.suppress(OSError):
            stamps.append(path.stat().st_mtime)
    return max(stamps, default=0.0)


def _reads(report: dict[str, Any] | None) -> bool:
    return bool(report) and not report.get("error")


def _unread(project: Path, files: list[str] | None, report: dict[str, Any] | None) -> int:
    """How many recordings of a scenario wait to be read: the ones that are
    there when no report is, or when they are newer than the report."""
    paths = _files(project, files)
    if not paths:
        return 0
    if not _reads(report):
        return len(paths)
    return len(paths) if _newest(paths) > _newest([report["path"]]) else 0


def _measures(cfg: Config) -> str:
    """What a scenario measures, in one sentence for its card, in words: the
    names of its marks are `_marks`', under it."""
    try:
        if cfg.scenario_window == LAUNCH:
            return Said("check.card.launch", "The launch of the app, as the phone records it.")
        first, last = cfg.scenario_start, cfg.scenario_end
    except ConfigError:
        return Said("check.card.unread", "What it measures does not read from the config.")
    if first == NO_ANCHOR and last == NO_ANCHOR:
        return Said("check.card.whole", "The whole recording.")
    if first == NO_ANCHOR:
        return Said("check.card.to_mark", "From the start of the recording to a mark in the app's code.")
    if last == NO_ANCHOR:
        return Said("check.card.from_mark", "From a mark in the app's code to the end of the recording.")
    return Said("check.card.marked", "A stretch the app's code marks at both ends.")


def _marks(cfg: Config) -> str | None:
    """The marks in the code that cut a scenario's stretch, by their names,
    for the line under what it measures; None for a scenario no mark cuts."""
    try:
        if cfg.scenario_window == LAUNCH:
            return None
        names = [f"`{a}`" for a in (cfg.scenario_start, cfg.scenario_end) if a != NO_ANCHOR]
    except ConfigError:
        return None
    return Said("check.card.marks", f"In the code: {' → '.join(names)}", marks=" → ".join(names)) if names else None


def _stands(unread: int, report: dict[str, Any] | None) -> str:
    """Where a scenario stands, for its card."""
    if unread:
        return Said("check.card.waits", f"{_counted(unread, 'recording waits', 'recordings wait')} to be read.",
                    n=unread)
    if _reads(report):
        made = ready._ago(when.iso_epoch(report.get("generated_at")))
        return (Said("check.card.checked", f"Last checked {made}.", made=made) if made
                else Said("check.card.has_report", "It has a report."))
    return Said("check.card.unchecked", "Not checked yet.")


def _stops_all(st: dict[str, Any], run: dict[str, Any] | None = None) -> str | None:
    """What keeps any press from starting, in a sentence: the step the start
    page names under "What to do next" has to come first, or something is
    at work on the recordings already."""
    kind = state.next_kind(st)
    if kind == "upgrade":
        return Said("check.why.upgrade", "Not yet: this project's files were written by a newer echolot. Upgrade "
                    "it first.")
    if kind == "init" and st.get("layer_verdict") == "stale":
        return Said("check.why.init_older", "Not yet: echolot's files in this project are from an older version. "
                    "The step under What to do next comes first.")
    if kind == "init":
        return Said("check.why.init", "Not yet: echolot is not set up in this project. The step under What to do "
                    "next comes first.")
    if kind == "doctor":
        return Said("check.why.doctor", "Not yet: this computer's last self-check did not pass, so no report made "
                    "here could be trusted. The step under What to do next comes first.")
    if kind == "setup":
        return Said("check.why.setup", "Not yet: echolot does not know this app. It needs an `echolot.yml`, and the "
                    "step under What to do next writes one.")
    if kind == "fix-config":
        return Said("check.why.fix_config", "Not yet: `echolot.yml` does not load. What to do next names the line "
                    "to fix.")
    # An agent the page started (`echolot/dig.py`): one thing at a time,
    # whether its investigation is still open or it is finishing after it.
    from . import dig
    digging = job.read(st["project"], dig.JOB) if st.get("project") else None
    if digging is not None and digging["status"] == job.RUNNING:
        return Said("check.why.digging", "Not now: an agent is digging into this app, and a check from here would "
                    "get in its way. Its page, the agent's answer, shows how far it is.")
    hunt = st.get("hunt") or {}
    if hunt and (hunt.get("status") or "open") == "open":
        asked = f" (\"{hunt['question']}\")" if hunt.get("question") else ""
        if digging is not None and (digging.get("what") or {}).get("hunt") == hunt.get("n"):
            return Said("check.why.hunt_left", f"Not now: the investigation the page started is still open{asked}, "
                        "and no agent works in it any more. A check from here would be filed as one of its rounds: "
                        "close it on its page first.", asked=asked)
        return Said("check.why.hunt_open", f"Not now: an investigation is open{asked}, and an agent works with this "
                    "app's recordings. A check from here would be mixed into its rounds. Its answer comes first.",
                    asked=asked)
    collect = st.get("collect") or {}
    if collect.get("status") == "running":
        of = (Said("check.why.of", f" of `{collect['scenario']}`", scenario=collect["scenario"])
              if collect.get("scenario") else "")
        far = (Said("check.why.far", f"{collect.get('done') or 0} of {collect['iterations']} recorded so far",
                    done=collect.get("done") or 0, n=collect["iterations"]) if collect.get("iterations")
               else Said("check.why.far_round", "a macrobenchmark is at work"))
        if run is not None and _own(run, collect):
            return Said("check.why.cut_running", f"Not now: the recording{of} of a check that was cut short is still "
                        f"running, {far}. It ends by itself. Then press Refresh.", of=of, far=far)
        return Said("check.why.running", f"Not now: a recording{of} is already running, started from a terminal or "
                    f"by an agent: {far}. Wait for it to end, then press Refresh.", of=of, far=far)
    return None


def _stops_recording(lines: list[dict[str, Any]]) -> str | None:
    """What keeps a recording from starting, and only a recording: the phone,
    or an app that a recording would not show. The ready line whole, what to
    do included: it is read beside a button that cannot be pressed, on the
    start page under that line, and also where the line is not drawn at all,
    on the screen before an agent starts, beside the answer's Check again and
    on the page that refuses a press. Pointing at "the line marked red" there
    pointed at nothing (#867)."""
    for line in lines[1:]:
        if line["tone"] == ready.RED:
            return joined([line["lead"], line["text"]])
    return None


def _on_phone(lines: list[dict[str, Any]], package: str | None) -> bool | None:
    """Whether the app is installed on the phone the ready line names, by
    `pm path`, a read and nothing more; None where there is no phone to ask,
    no package, or adb did not answer."""
    serial = next((line.get("serial") for line in lines if line.get("serial")), None)
    if not serial or not package:
        return None
    try:
        return runner.installed(serial, package)
    except runner.RunnerError:
        return None


def offer(project: Path, st: dict[str, Any], lines: list[dict[str, Any]],
          run: dict[str, Any] | None = None) -> dict[str, Any]:
    """What the button is now: one choice per scenario of the config, each
    with what a press does (`do`), its label, the line beside it for every
    number of launches, and why it cannot run, when it cannot.

    For a macrobenchmark, whose round replaces the app on the phone, the
    phone is asked whether the app is there now: once, and only while
    nothing stops a press. A recording under way is never asked into."""
    out: dict[str, Any] = {"why": _stops_all(st, run), "choices": [], "launches": LAUNCHES, "most": MOST}
    known = st.get("config")
    if not known or known.get("error"):
        return out
    several = bool(st.get("scenarios")) and len(st["scenarios"]) > 1
    each = ([(sc["name"], sc["files"], state.report_of(st, sc), bool(sc["focus"])) for sc in st["scenarios"]]
            if st.get("scenarios")
            else [(known["scenario"], (st.get("traces") or {}).get("files"), st.get("report"), True)])
    no_phone = _stops_recording(lines)
    tests: dict[str, benchmodes.Mode] = {}
    asked: dict[str, bool | None] = {}
    # A check of this page's own that runs is not asked into either, though
    # nothing above stops a press for it: its button is not drawn meanwhile.
    quiet = not (out["why"] or no_phone or (run is not None and run.get("status") == job.RUNNING))
    for name, files, report, focus in each:
        try:
            cfg = Config.load(known["path"], scenario=name)
            section = dict(cfg.runner)
            mode = str(MODE.read(section))
            package = str(cfg.value(PACKAGE) or "") or None
        except ConfigError:
            # The config loaded a moment ago, every scenario with it: it was
            # changed since, and the next reading says how it stands.
            continue
        test = benchmodes.of_config(cfg)
        if test is not None:
            tests[name] = test
        if mode == "gradle" and package and package not in asked:
            asked[package] = _on_phone(lines, package) if quiet else None
        unread = _unread(project, files, report)
        do = READ if unread else RECORD
        before = int(report.get("runs") or 1) if _reads(report) else None
        counted = do == RECORD and mode != "gradle"
        iterations = None if mode == "gradle" else _whole(ITERATIONS.read(section))
        n = (None if mode == "gradle" else last_launches(run, name)) or iterations or LAUNCHES
        each_s = read_s(project, name)
        cooled = cool_s(project, name) if do == RECORD else None
        hints = ({str(n): hint(do, mode, n, section, before=before, each_s=each_s, cooled=cooled)
                  for n in range(1, MOST + 1)}
                 if counted else {})
        anew_hints, anew_hint = _anew(project, name, do, mode, n, section, no_phone, before=before, each_s=each_s,
                                      package=package, installed=asked.get(package or ""), gathered=len(files or ()))
        report_dir = project / cfg.report_dir
        choice = {"name": name, "mode": mode}
        runs = steps(project, str(known["path"]), choice, do, n if counted else None,
                     report_dir / "before.json" if before else None, several)
        out["choices"].append({
            "name": name, "chosen": focus, "do": do, "mode": mode, "unread": unread, "counted": counted,
            "runs": [step["shown"] for step in runs],
            "section": section, "iterations": iterations, "launches": n,
            # Whether a press of this choice records launches echolot counts:
            # the field beside the button is for it (#1331).
            "asks": mode != "gradle" and (do == RECORD or not no_phone),
            "label": LABEL[READ] if do == READ else LABEL["again" if before else "first"],
            # Its card: the first line, what it measures in words where the
            # scenario's name alone does not tell its siblings apart (`title`,
            # the name then below it), and the sentence under that.
            "title": None, "start": False, "stands": _stands(unread, report),
            "text": joined([_measures(cfg), _stands(unread, report)]), "marks": _marks(cfg),
            # What it measures alone, for a card beside the Scenarios table,
            # whose Recorded column says when it was last checked.
            "measures": _measures(cfg), "checked": not unread and _reads(report),
            "hints": hints,
            # Where a press reads, what Record again beside it takes (#1610).
            "anew_hints": anew_hints, "anew_hint": anew_hint,
            "hint": hints.get(str(n)) or hint(do, mode, None, section, unread=unread, before=before,
                                                     each_s=each_s, package=package,
                                                     installed=asked.get(package or ""),
                                                     took=round_s(project, name) if mode == "gradle" and do == RECORD
                                                     else None,
                                                     gathered=len(files or ())),
            # What keeps this choice from being pressed, and what keeps it
            # from being recorded anew where a press reads.
            "why": no_phone if do == RECORD else None, "no_record": no_phone,
            "report": report["path"] if _reads(report) else None,
            "report_dir": report_dir,
            # The recordings that are here, read or not: what a press that
            # reads them again reads (`again`, after the time limit changed).
            "there": len(files or ()),
        })
    if several:
        _tell_apart(out["choices"], tests, st)
    picked = chosen(out)
    if picked is not None:
        out["launches"] = picked["launches"]
    return out


def last_launches(run: dict[str, Any] | None, scenario: str) -> int | None:
    """How many launches the page's last check of `scenario` recorded, as its
    job file says: where the field beside the button starts, so that Check
    again after ten launches sets ten against ten (#1331). Nothing else keeps
    the number, so a terminal's `echolot collect` still records
    `runner.iterations`. None where that check read, ran a macrobenchmark,
    was of another scenario, or asked for no number the field takes."""
    what = (run or {}).get("what") or {}
    if what.get("do") != RECORD or what.get("scenario") != scenario or what.get("mode") == "gradle":
        return None
    n = _whole(what.get("launches"))
    return n if n is not None and n <= MOST else None


def _tell_apart(choices: list[dict[str, Any]], tests: dict[str, benchmodes.Mode], st: dict[str, Any]) -> None:
    """The cards of a benchmark's tests that start the app or compile it in
    different ways, put in words a person new to this can choose by: each
    says how its test prepares the app, and the one closest to what users run
    is marked as the place to start. That one is chosen when the page opens,
    unless an open investigation is about another: the page is about the
    investigation's then. Cards whose tests do not read apart stay as their
    names and sentences have them."""
    first = benchmodes.start_here(tests)
    if first is None:
        return
    starts, kinds = benchmodes.apart(tests)
    for c in choices:
        test = tests.get(c["name"])
        if test is not None:
            c["title"] = benchmodes.title(test, starts, kinds)
            c["text"] = joined([p for p in (benchmodes.said(test, starts, kinds), c["stands"]) if p])
        c["start"] = c["name"] == first
    if _hunted(st, choices) is None:
        for c in choices:
            c["chosen"] = c["start"]


def _hunted(st: dict[str, Any], choices: list[dict[str, Any]]) -> str | None:
    """The scenario an open investigation is about, where it is one of the
    choices: the page is about that one. None otherwise."""
    hunt = st.get("hunt") or {}
    theirs = hunt.get("scenario") if hunt.get("status", "open") == "open" else None
    return theirs if any(c["name"] == theirs for c in choices) else None


def on_run(found: dict[str, Any], st: dict[str, Any]) -> dict[str, Any]:
    """The start page's button and last run (`view`), about the scenario of
    the check on show where it ended done: that scenario's choice is the
    chosen one, and the field beside the button starts at its number, so
    the page lays itself out on its report. As `view` gives it where no
    check that ended done is on show, where it read a folder from
    elsewhere, where the config no longer names its scenario, and where an
    open investigation is about a scenario of the config, which the page is
    about then."""
    run, offered = found.get("run") or {}, found["offer"]
    name, choices = run.get("scenario"), offered["choices"]
    if (run.get("status") != job.DONE or run.get("do") == ELSEWHERE or not any(c["name"] == name for c in choices)
            or _hunted(st, choices) is not None):
        return found
    choices = [{**c, "chosen": c["name"] == name} for c in choices]
    picked = next(c for c in choices if c["chosen"])
    return {**found, "offer": {**offered, "choices": choices, "launches": picked["launches"]}}


def chosen(found: dict[str, Any], name: str | None = None) -> dict[str, Any] | None:
    """The choice a press is about: the one named, else the one the page is about."""
    choices = found.get("choices") or []
    if name is not None:
        return next((c for c in choices if c["name"] == name), None)
    return next((c for c in choices if c["chosen"]), choices[0] if choices else None)


# ---------------------------------------------------------------------------
# a press


def asked(form: dict[str, str]) -> dict[str, Any]:
    """What a press asks for, from the form it sent: `what` is `record:<scenario>`
    or `read:<scenario>`, `anew` asks to record where the page offered to
    read, `launches` the number of launches as it was typed, `hunt` the
    investigation whose first report the new one is set against. Each may be
    left out. The number is not read here: only `start` knows whether the
    press records launches echolot counts, and so whether it takes one
    (`typed_launches`)."""
    do, _, scenario = (form.get("what") or "").partition(":")
    if do not in ("", RECORD, READ):
        raise Refusal("This press cannot be read", "The page sent something echolot does not know. "
                      "Go back to the start page and press the button there.", 400)
    launches = (form.get("launches") or "").strip() or None
    hunt = (form.get("hunt") or "").strip()
    if hunt and not re.fullmatch(r"[0-9]{1,9}", hunt):
        raise Refusal("This press cannot be read", "The page named an investigation echolot cannot find. "
                      "Go back to the start page and press the button there.", 400)
    if form.get("anew") or hunt:
        do = RECORD
    # Read the recordings that are here again, though they were read: the
    # time limit changed since (`echolot/time_limit.py`).
    again = do == READ and form.get("again") == "1"
    return {"do": do or None, "scenario": scenario or None, "launches": launches, "hunt": hunt or None,
            "again": again}


def typed_launches(text: str | None) -> int | None:
    """The number of launches a press typed: a whole number from 1 to `MOST`,
    or None where it sent none. Anything else is refused. Read only for a
    press that records launches echolot counts: one that reads recordings,
    or runs a macrobenchmark whose test decides its launches, takes no
    number, so whatever its form held stops nothing."""
    if text is None:
        return None
    if not re.fullmatch(r"[0-9]{1,3}", text) or not 1 <= int(text) <= MOST:
        raise Refusal("That is not a number of launches",
                      f"The number of launches has to be a whole number from 1 to {MOST}. "
                      "Go back, put it right in the field beside the button and press the button again.", 400)
    return int(text)


def _shown(project: Path, path: Path) -> str:
    try:
        return str(path.resolve().relative_to(project.resolve()))
    except (OSError, ValueError):
        return str(path)


def _lent(project: Path, config: Path) -> bool:
    """`config` is the main checkout's, which `project`, a linked worktree
    with no config of its own, reads in its place (`project.resolve`)."""
    if project_mod.nearest(project) is not None:
        return False
    worktree = project_mod.linked(project)
    return worktree is not None and config.resolve() == (worktree[1] / project_mod.CONFIG).resolve()


def steps(project: Path, config: str, choice: dict[str, Any], do: str, launches: int | None,
          before: Path | None, several: bool) -> list[dict[str, Any]]:
    """The commands of one press, each as the job runs it (`argv`) and as a
    person would type it in the project's folder (`shown`)."""
    echolot = [sys.executable, "-m", "echolot"]
    named = ["--scenario", choice["name"]] if several else []
    # A step runs in the project's folder. A worktree that reads the main
    # checkout's config finds it there by itself, and names the worktree as
    # the run's project; -c with that config would name the main checkout
    # instead, and the traces would go where analyze does not look (#1838).
    lent = _lent(project, Path(config))
    given = [] if lent else ["-c", config]
    shown_c = [] if lent else ["-c", Path(config).name]
    out = []
    if do == RECORD:
        n = ["-n", str(launches)] if launches and choice["mode"] != "gradle" else []
        out.append({"id": "collect", "argv": [*echolot, "collect", *given, *n, *named],
                    "shown": shlex.join(["echolot", "collect", *shown_c, *n, *named])})
    # Each recording by name, as a shell would put them there for this
    # pattern: the files `collect` names after the scenario, and no other
    # scenario's.
    traces = project / ".echolot" / "traces"
    pattern = f"{choice['name']}_iter*.perfetto-trace"
    files = str(Path(glob_mod.escape(str(traces))) / (glob_mod.escape(choice["name"]) + "_iter*.perfetto-trace"))
    out.append({"id": "analyze", "argv": [*echolot, "analyze", {"glob": files}, *given, *named, "--html"],
                "shown": " ".join(["echolot", "analyze", f".echolot/traces/{pattern}",
                                   shlex.join([*shown_c, *named, "--html"])])})
    if before is not None:
        out.append({"id": "compare", "argv": [*echolot, "compare", str(before), *given, *named, "--html"],
                    "shown": shlex.join(["echolot", "compare", _shown(project, before), *shown_c, *named, "--html"])})
    return out


def start(project: Path, config: str, found: dict[str, Any], run: dict[str, Any] | None, press: dict[str, Any], *,
          spawn: Callable[[Path, str, dict[str, Any]], Any] = job._spawn) -> dict[str, Any]:
    """Start what a press asks for, or raise `Refusal` with the reason.

    `found` is `offer` as it is now and `run` the last run as `job.read`
    gives it: the press is held against the project as it stands at this
    moment, not as the page that sent it saw it.
    """
    if run is not None and run["status"] == job.RUNNING:
        raise Refusal(Said("check.refused.running", "A check is already running"), joined([
            running_words(run, state.collect_state(project)),
            Said("check.refused.one_at_a_time", "This press started nothing: one check runs at a time. The start "
                 "page shows how far it is.")]))
    if found.get("why"):
        raise Refusal("The check cannot start", found["why"])
    choice = chosen(found, press["scenario"])
    if choice is None:
        raise Refusal("No such scenario", "The config names no scenario by that name. Go back to the start "
                      "page and press the button there.", 400)
    do = press["do"] or choice["do"]
    # Read again: the recordings that are here, though none is newer than the
    # report, and no comparison after it, since the recordings are the same.
    again = do == READ and bool(press.get("again")) and not choice.get("unread") and bool(choice.get("there"))
    if do == READ and not choice.get("unread") and not again:
        raise Refusal("There is nothing to read", f"No recordings of `{choice['name']}` wait to be read. "
                      "Go back to the start page: its button says what a press does now.")
    if do == RECORD and (choice.get("why") or choice.get("no_record")):
        raise Refusal("The check cannot start", choice.get("why") or choice["no_record"])
    several = len(found["choices"]) > 1
    # A press that sends no number, the answer's and the comparison's Check
    # again, records the one the start page's field starts at.
    launches = None
    if do == RECORD and choice["mode"] != "gradle":
        launches = typed_launches(press["launches"]) or choice.get("launches") or LAUNCHES

    before: Path | None = None
    round_of: dict[str, int] | None = None
    if press["hunt"]:
        # Against the app as it was before anyone touched it: the first
        # report the investigation filed, where it stands.
        found = state.investigation(project, press["hunt"])
        hunt, home, filed = (found["hunt"], found["home"], found["reports"]) if found else ({}, None, {})
        first = min((n for n, rep in filed.items() if rep is not None), default=None)
        if home is None or first is None:
            raise Refusal("No such investigation", "It filed no report to compare the new one with. "
                          "Go back to the start page and press the button there.", 400)
        before = home / "reports" / f"{first:03d}.json"
        # Said wherever the comparison is named: it is not the report before
        # this one, which the start page lists last (#866).
        round_of = {"hunt": hunt.get("n") if _whole(hunt.get("n")) else int(press["hunt"]), "round": first}
    elif choice.get("report") and not again:
        # `analyze` writes the new report over the last one, so the last one
        # is copied beside it first: that copy is what `compare` is given.
        before = choice["report_dir"] / "before.json"
        try:
            # A scenario's folder is not there yet while its report is the
            # one a single-scenario config left one level up (#1311).
            before.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(choice["report"], before)
        except OSError as e:
            raise Refusal("The check did not start", "The report before it could not be kept for the comparison: "
                          f"{e.strerror or e}.", 500) from None
    plan = steps(project, config, choice, do, launches, before, several)
    what = {"do": do, "scenario": choice["name"], "mode": choice["mode"],
            "launches": (launches or choice.get("iterations")) if do == RECORD else None,
            "report": str(choice["report_dir"] / "report.json"), "before": str(before) if before else None}
    if do == RECORD and choice["mode"] == "gradle" and choice.get("there"):
        # The launches a macrobenchmark's round is counted against while it
        # runs: as many as the recordings the round before it left.
        what["expect"] = choice["there"]
    if round_of:
        what["against"] = round_of
    try:
        return job.start(project, JOB, plan, what, spawn=spawn)
    except job.Refused as e:
        raise Refusal("The check did not start", f"echolot could not start it: {e}.", 500) from None


def stop(project: Path) -> bool:
    """Ask the running check to stop. False when none is running."""
    return job.stop(project, JOB)


# ---------------------------------------------------------------------------
# a run, read back from its files


def _step(run: dict[str, Any], ident: str) -> dict[str, Any] | None:
    return next((s for s in run.get("steps") or [] if s.get("id") == ident), None)


def _own(run: dict[str, Any], collect: dict[str, Any] | None) -> dict[str, Any]:
    """`collect.json` when it is of this run's recording: written after the
    recording's command started and, once that ended, not after it. An older
    file is the run before; this run's `collect` has not written its own yet."""
    step = _step(run, "collect")
    if not step or not collect or not step.get("started"):
        return {}
    began = collect.get("started") or 0
    if not when.since(began, step["started"]) or (step.get("finished") and when.after(began, step["finished"])):
        return {}
    return collect


def _recorded(run: dict[str, Any], collect: dict[str, Any] | None) -> tuple[int, int | None]:
    """How many launches of this run are recorded, and out of how many (None
    where a macrobenchmark decides, and where the number is no number)."""
    step = _step(run, "collect")
    if not step:
        return 0, None
    own = _own(run, collect)
    total = _whole(own.get("iterations")) or _whole((run.get("what") or {}).get("launches"))
    if (run.get("what") or {}).get("mode") == "gradle":
        total = None
    done = int(own.get("done") or 0)
    if step.get("status") == job.DONE and total:
        done = total
    return done, total


def _state(run: dict[str, Any], step: dict[str, Any]) -> str:
    """A step as a row shows it: `wait`, `now`, `done`, `failed`, `stopped`,
    or `cut` for one that was running when the run's process went away."""
    status = step.get("status")
    if status == job.RUNNING:
        return "now" if run["status"] == job.RUNNING else "cut"
    return {job.DONE: "done", job.FAILED: "failed", job.STOPPED: "stopped"}.get(status, "wait")


_ENDED = {"failed": "did not finish", "stopped": "stopped", "cut": "cut short"}


def against(run: dict[str, Any]) -> str:
    """What a run's new report is compared with, in words. From the start
    page, the report before it. From an investigation's page, the round of
    that investigation `compare` is given: its first, the app as it was
    before anyone touched it, and not the report before this one, which
    the row and the start page named all the same (#866)."""
    of = against_of(run)
    if of:
        return Said("check.against.round", f"round {of['round']} of investigation #{of['hunt']}", round=of["round"],
                    hunt=of["hunt"])
    return Said("check.against.before", "the report before it")


def against_of(run: dict[str, Any]) -> dict[str, int] | None:
    """The round and the investigation a run is compared with, as numbers,
    for a page that says it in the reader's language (#1391); None for the
    report before it."""
    of = (run.get("what") or {}).get("against")
    if isinstance(of, dict) and _whole(of.get("hunt")) and _whole(of.get("round")):
        return {"hunt": of["hunt"], "round": of["round"]}
    return None


def _macrobenchmark(own: dict[str, Any], expect: int | None) -> str:
    """Where a macrobenchmark's round is, from what its `collect` wrote: the
    phone cooling down before it, else its build or the phone
    (`runner.round_words`), the launch under way counted against `expect`, the
    recordings the round before left. A `collect` that wrote none of it, as
    one older than this, is running."""
    if own.get("cooling"):
        return "waiting for the phone to cool down…"
    return (runner.round_words(own, expect) or "running") + "…"


# ---------------------------------------------------------------------------
# where a launch is: its stages, from `runner.Stages`

# A stage as the page says it: its name in the list of stages, and the words
# after "Launch 2 of 5".
STAGE_WORDS = {
    runner.STOP: ("Closing the app", "closing the app"),
    runner.COOL: ("Cooling down", "waiting for the phone to cool down"),
    runner.TRACE: ("Starting the trace", "starting the trace"),
    runner.OPEN: ("Opening the app", "opening the app"),
    runner.RUN: ("Running the scenario", "running the scenario"),
    runner.RECORD: ("Recording", "recording"),
    runner.SAVE: ("Saving the trace", "saving the trace"),
    runner.BUILDING: ("Building the app", "building the app"),
    runner.ON_PHONE: ("Getting the app ready on the phone", "getting the app ready on the phone"),
    runner.LAUNCHES: ("Launching", "launching"),
    runner.COLLECTING: ("Collecting the traces", "collecting the traces"),
}
# What a stage weighs in its launch's share before any launch of the run went
# through it, in seconds; then what it took in the launches kept so far. A wait
# for the phone weighs nothing: no recording moves while it waits, and the page
# says how the wait goes on its own. A round's stages weigh a share each.
STAGE_S = {runner.STOP: 2.0, runner.COOL: 0.0, runner.TRACE: 2.0, runner.OPEN: 2.0, runner.RUN: 5.0,
           runner.RECORD: 10.0, runner.SAVE: 3.0}
ROUND_WEIGHT = {runner.COOL: 0.0, runner.BUILDING: 3.0, runner.ON_PHONE: 1.0, runner.LAUNCHES: 5.5,
                runner.COLLECTING: 0.5}
# What a round's stage most often takes, in seconds, for its share alone.
ROUND_S = {runner.BUILDING: 120.0, runner.ON_PHONE: 30.0, runner.COLLECTING: 5.0}
# The share of a stage under way, never its end: one that runs by a clock of
# its own (the trace's window) goes to TRACE_CAP of it, any other towards CAP,
# the closer the longer it runs against what it takes, and never past it.
CAP, TRACE_CAP = 0.9, 0.97
# A stage is slow past twice what it took in the launches before, and at least
# SLOW_S past it.
SLOW_S = 6.0


def _secs(value: Any) -> float | None:
    return float(value) if _ms(value) and not isinstance(value, bool) and value >= 0 else None


def _taken(took: Any) -> list[dict[str, float]]:
    """What each kept launch's stages took, from `took`: the seconds of each
    stage that reads as a number."""
    out = []
    for entry in took if isinstance(took, list) else []:
        spent = entry.get("s") if isinstance(entry, dict) else None
        if isinstance(spent, dict):
            out.append({k: v for k, v in ((k, _secs(v)) for k, v in spent.items()) if v is not None})
    return out


def _eased(x: float) -> float:
    """The share of a stage `x` times as long as it takes: towards CAP, never past it."""
    return CAP * (1.0 - math.exp(-1.5 * max(0.0, x)))


def _cool(own: dict[str, Any], now: float) -> dict[str, Any] | None:
    """A wait for the phone to cool, in numbers (#1300): None where none is
    under way, or where the file says only the words of an older one."""
    c, target, since = own.get("cooling_c"), own.get("cooling_target_c"), own.get("cooling_since")
    if not (_ms(c) and _ms(target) and _ms(since)):
        return None
    limit = own.get("cooling_limit_s")
    return {"sensor": own.get("cooling_sensor") or "", "c": float(c), "target_c": float(target),
            "rest_c": float(own["cooling_rest_c"]) if _ms(own.get("cooling_rest_c")) else None,
            "since": float(since), "waited": int(max(0.0, now - since)),
            "limit_s": limit if _whole(limit) else None}


def stages_of(own: dict[str, Any], now: float, *, gradle: bool = False, expect: int | None = None
              ) -> dict[str, Any] | None:
    """Where the launch under way is, from `collect.json`: each stage of the
    round with its state (`done`, `now`, `wait`) and what it took or has
    taken (`elapsed`), the stage under way (`stage`), its share of the launch
    (`part`, 0 to 1, never past the end of the stage under way), and what the
    page says beside it: the trace's own window (`window`), a wait for the
    phone (`cool`), a stage slower than the launches before (`slow`). None
    for a file that names no stages, as an older `collect`'s, which reads as
    it did before."""
    ids = own.get("stages")
    if not isinstance(ids, list) or not ids or not all(isinstance(s, str) and s in STAGE_WORDS for s in ids):
        return None
    cool = _cool(own, now)
    written = own.get("written") if _whole(own.get("written")) else 0
    if not gradle:
        current = own.get("stage")
    elif cool:
        current = runner.COOL
    elif own.get("phase") == runner.ON_PHONE and written:
        current = runner.LAUNCHES
    else:
        # Before its first phase is told, a round is at its first stage.
        current = own.get("phase") or ids[0]
    if current not in ids:
        return None
    at = _secs(own.get("stage_at"))
    spent = own.get("spent") if isinstance(own.get("spent"), dict) else {}
    taken = [] if gradle else _taken(own.get("took"))
    trace_s, traced = _secs(own.get("trace_s")), _secs(own.get("traced_at"))
    out: list[dict[str, Any]] = []
    weights, got = [], 0.0
    here = ids.index(current)
    elapsed = max(0.0, now - at) if at is not None else None
    for i, ident in enumerate(ids):
        name, words = STAGE_WORDS[ident]
        state = "done" if i < here else "now" if i == here else "wait"
        before = [t[ident] for t in taken if ident in t]
        if gradle:
            weight, expect_s = ROUND_WEIGHT.get(ident, 1.0), ROUND_S.get(ident, 60.0)
        else:
            expect_s = statistics.mean(before) if before else (trace_s if ident == runner.RECORD and trace_s
                                                               else STAGE_S.get(ident, 2.0))
            weight = 0.0 if ident == runner.COOL else expect_s
        row: dict[str, Any] = {"id": ident, "name": name, "words": words, "state": state}
        took = _secs(spent.get(ident))
        if state == "done" and took is not None:
            row["elapsed"] = int(round(took))
        part = 1.0 if state == "done" else 0.0
        if state == "now":
            if elapsed is not None:
                row["elapsed"] = int(elapsed)
            if ident == runner.COOL:
                part = 0.0
            elif ident == runner.LAUNCHES and expect:
                part = min(written / expect, 1.0)
            elif ident == runner.RECORD and traced is not None and trace_s:
                part = min((now - traced) / trace_s, TRACE_CAP)
            elif elapsed is not None:
                part = _eased(elapsed / max(expect_s, 0.5))
            if (before and elapsed is not None and ident not in (runner.COOL, runner.RECORD)
                    and elapsed > max(2 * expect_s, expect_s + SLOW_S)):
                row["slow"] = (f"Longer than {'launch 1' if len(taken) == 1 else 'the launches before'} "
                               f"took for this ({lasted(int(round(expect_s)))}).")
                row["slow_of"] = {"after": len(taken), "s": int(round(expect_s))}
        weights.append(weight)
        got += weight * part
        out.append(row)
    total = sum(weights)
    found: dict[str, Any] = {"stages": out, "stage": current, "part": round(got / total, 4) if total else 0.0}
    if cool and current == runner.COOL:
        found["cool"] = cool
    if (not gradle and traced is not None and trace_s and current in (runner.OPEN, runner.RUN, runner.RECORD)):
        found["window"] = {"at": round(max(0.0, now - traced), 1), "of": trace_s}
    return found


def ended_in(own: dict[str, Any], how: str, end: float | None, *, gradle: bool = False,
             expect: int | None = None) -> dict[str, Any] | None:
    """Where a launch or a round that did not finish stood when it ended
    (`how`: `failed`, `stopped`, `cut`): its stages as `stages_of` reads them
    at `end`, the one it was in carrying `how` for its state, and what that
    one took where `end` is known. No share, no wait for the phone and no
    window: nothing is under way. None where `stages_of` reads none."""
    where = stages_of(own, end if end is not None else _secs(own.get("stage_at")) or 0.0, gradle=gradle,
                      expect=expect)
    if where is None:
        return None
    for stage in where["stages"]:
        if stage["state"] == "now":
            stage["state"] = how
            stage.pop("slow", None)
            if end is None:
                stage.pop("elapsed", None)
    return {"stages": where["stages"], "stage": where["stage"]}


def _end_of(own: dict[str, Any], step: dict[str, Any]) -> float | None:
    """When a recording that did not finish ended: its own file's word, else
    its step's; None for one cut short, which said nothing."""
    return _secs(own.get("finished")) or _secs(step.get("finished"))


def _cooled(took: Any, i: int) -> dict[str, Any] | None:
    """How kept launch `i`'s wait for the phone ended, where it waited."""
    entries = took if isinstance(took, list) else []
    entry = entries[i] if i < len(entries) and isinstance(entries[i], dict) else {}
    cooled = entry.get("cooled")
    if (isinstance(cooled, dict) and _secs(cooled.get("s")) is not None and _ms(cooled.get("c"))
            and cooled.get("end") in ("target", "level", "limit")):
        return cooled
    return None


# The readings of a wait for the phone the server was given, by project: the
# progress file holds the last one alone (#1300), and the page draws them all.
# A wait is told apart by when it began; a server started in the middle of one
# has its readings from then on. At most SEEN_KEPT of them, one a POLL_S.
SEEN_KEPT = 120
_seen: dict[str, tuple[float, list[tuple[float, float]]]] = {}
_seen_lock = threading.Lock()


def remember(project: Path, rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """`rows` with the readings of the wait under way so far (`cool.seen`:
    seconds into the wait and °C), from what this server was given before:
    a reading is kept when it changed, or when a new reading of the same
    value is due."""
    for row in rows:
        cool = row.get("cool")
        if not cool:
            continue
        with _seen_lock:
            since, seen = _seen.get(str(project), (None, []))
            if since != cool["since"]:
                seen = []
            point = (float(cool["waited"]), cool["c"])
            if not seen or seen[-1][1] != point[1] or point[0] - seen[-1][0] >= stabilize.POLL_S - 0.5:
                seen = [*seen, point][-SEEN_KEPT:]
            _seen[str(project)] = (cool["since"], seen)
            cool["seen"] = list(seen)
    return rows


def share(rows: list[dict[str, Any]]) -> float:
    """How far a run is, 0 to 1: every row one step, each done one whole, the
    one under way by its own share, which never reaches its end before it
    ends (`stages_of`)."""
    if not rows:
        return 0.0
    got = sum(1.0 if r["state"] == "done" else float(r.get("part") or 0.0) if r["state"] == "now" else 0.0
              for r in rows)
    return round(min(got / len(rows), 1.0), 4)


def _row(how: str, name: str, note: str, step: dict[str, Any], now: float) -> dict[str, Any]:
    """A row that stands for a whole step. While it runs it says for how long,
    in whole seconds (`elapsed`), from the moment the step began: the first
    step's is the time since the press."""
    row: dict[str, Any] = {"state": how, "name": name, "note": note}
    started = step.get("started")
    if how == "now" and _ms(started):
        row["elapsed"] = int(max(0.0, now - started))
    return row


def rows(run: dict[str, Any], collect: dict[str, Any] | None, now: float | None = None) -> list[dict[str, Any]]:
    """The run as a list, every row there from the start: one per launch, one
    for reading the recordings, one for the comparison when there is one.
    `now` is the moment it is read at, the clock's by default."""
    what = run.get("what") or {}
    now = time.time() if now is None else now
    out: list[dict[str, Any]] = []
    step = _step(run, "collect")
    if step:
        how = _state(run, step)
        done, total = _recorded(run, collect)
        own = _own(run, collect)
        if total is None:
            got = own.get("traces")
            gradle = what.get("mode") == "gradle"
            expect = _whole(what.get("expect"))
            note = {"now": _macrobenchmark(own, expect) if gradle else "running…",
                    "done": f"{_counted(got, 'recording', 'recordings')} gathered" if got else "done"}
            name = "The macrobenchmark" if gradle else "The recording"
            row = _row(how, name, note.get(how) or _ENDED.get(how, ""), step, now)
            # What a page in another language says in place of `note` (#1391).
            row["doing"] = "cool" if own.get("cooling") else "run"
            if how == "done" and _whole(got):
                row["gathered"] = got
            if gradle:
                row["round"] = True
            else:
                row["step"] = "collect"
                if own.get("emulator") is True:
                    # On an emulator, which the benchmark runs on only with
                    # its refusal suppressed (#1390): said beside the round.
                    row["emulator"] = "suppressed" if own.get("suppressed") else "kept"
            where = None
            if gradle and how == "now":
                where = stages_of(own, now, gradle=True, expect=expect)
            elif gradle and how in _ENDED:
                where = ended_in(own, how, _end_of(own, step), gradle=True, expect=expect)
            if where:
                written = own.get("written") if _whole(own.get("written")) else 0
                row.update(where, cells={"of": expect, "done": written})
            out.append(row)
        else:
            one = _noun(str(what.get("mode") or "launch"))[0].capitalize()
            cooling = own.get("cooling")
            took = own.get("took")
            for i in range(1, total + 1):
                name = f"{one} {i} of {total}"
                if i <= done:
                    row = {"state": "done", "name": name, "note": "recorded", "launch": i}
                    spent = _taken(took)
                    if i <= len(spent) and spent[i - 1]:
                        row["took"] = int(round(sum(spent[i - 1].values())))
                    cooled = _cooled(took, i - 1)
                    if cooled:
                        row["cooled"] = cooled
                    out.append(row)
                elif i == done + 1 and how == "failed" and not done and not own.get("stage"):
                    # The recording failed before its first launch began, as
                    # for an app that is not installed: no launch ended short,
                    # and its cell waits like the others (#1670).
                    out.append({"state": "wait", "name": name, "note": "", "launch": i, "unstarted": True})
                elif i == done + 1 and how != "wait":
                    where = stages_of(own, now) if how == "now" else None
                    ended = ended_in(own, how, _end_of(own, step)) if how in _ENDED else None
                    if ended:
                        row = {"state": how, "name": name, "note": _ENDED[how], "launch": i, **ended}
                    elif where:
                        words = STAGE_WORDS[where["stage"]][1]
                        row = {"state": how, "name": name, "note": f"{words}…", "launch": i, **where}
                        now_stage = where["stages"][[s["id"] for s in where["stages"]].index(where["stage"])]
                        if "elapsed" in now_stage:
                            row["elapsed"] = now_stage["elapsed"]
                    else:
                        note = "waiting for the phone to cool down…" if cooling else "recording…"
                        row = {"state": how, "name": name, "note": note if how == "now" else _ENDED.get(how, ""),
                               "launch": i, "doing": "cool" if cooling else "record"}
                    out.append(row)
                else:
                    out.append({"state": "wait", "name": name, "note": "", "launch": i})
    for ident, name, going in (("analyze", "Reading the recordings", "reading…"),
                               ("compare", f"Comparing with {against(run)}", "comparing…")):
        step = _step(run, ident)
        if step:
            how = _state(run, step)
            row = _row(how, name, {"now": going, "done": "done", "wait": ""}.get(how) or _ENDED.get(how, ""),
                       step, now)
            # Which step it is, and what it is compared with: a page in
            # another language names it in its own words (#1391).
            row["step"] = ident
            if ident == "compare" and against_of(run):
                row["of"] = against_of(run)
            out.append(row)
    return out


# What a launch, or a round, is doing, as `running_words` says it after its
# name, by the stage it is at (`STAGE_WORDS`' words).
_DOING = {runner.STOP: "check.doing.stop", runner.COOL: "check.doing.cool", runner.TRACE: "check.doing.trace",
          runner.OPEN: "check.doing.open", runner.RUN: "check.doing.run", runner.RECORD: "check.doing.record",
          runner.SAVE: "check.doing.save", runner.BUILDING: "check.doing.build", runner.ON_PHONE: "check.doing.phone",
          runner.LAUNCHES: "check.doing.launches", runner.COLLECTING: "check.doing.collect"}


def running_words(run: dict[str, Any], collect: dict[str, Any] | None) -> Said:
    """What is running, in a sentence: for a second press that is refused,
    and for a screen reader while the list moves. A page says it in its
    language: the scenario as it is, the step under way and what it is
    doing in the page's words (`_step_said`, `_doing_said`)."""
    what = run.get("what") or {}
    if what.get("do") == ELSEWHERE:
        # Recordings from a folder (`echolot/elsewhere.py`): no check of a
        # scenario, and nothing but the reading.
        folder = what.get("folder") or "a folder"
        return Said("check.running.folder", f"The recordings from `{folder}` are being read.", folder=folder)
    scenario = what.get("scenario")
    about_what = f" of `{scenario}`" if scenario else ""
    listed = rows(run, collect)
    now = next((r for r in listed if r["state"] == "now"), None)
    if now is None:
        text = f"A check{about_what} is running."
        return Said("check.running.of", text, scenario=scenario) if scenario else Said("check.running.any", text)
    step = _step_said(run, now, sum(1 for r in listed if r.get("launch")))
    doing = _doing_said(run, collect, now)
    text = f"A check{about_what} is running: {step}, {doing}."
    if scenario:
        return Said("check.running.of_at", text, scenario=scenario, step=step, doing=doing)
    return Said("check.running.at", text, step=step, doing=doing)


def _step_said(run: dict[str, Any], row: dict[str, Any], launches: int) -> Said | str:
    """The name of the row under way, as a sentence goes on after "A check
    is running:": its name with a small first letter. A row of no step
    this knows keeps its name as it is."""
    name = row["name"][:1].lower() + row["name"][1:]
    if row.get("launch"):
        if _noun(str((run.get("what") or {}).get("mode") or "launch"))[0] == "launch":
            return Said("check.step.launch", name, i=row["launch"], n=launches)
        return Said("check.step.run", name, i=row["launch"], n=launches)
    if row.get("round"):
        return Said("check.step.round", name)
    step = row.get("step")
    if step == "compare":
        of = against_of(run)
        return (Said("check.step.compare_round", name, round=of["round"], hunt=of["hunt"]) if of
                else Said("check.step.compare", name))
    keys = {"collect": "check.step.collect", "analyze": "check.step.analyze"}
    return Said(keys[step], name) if step in keys else name


def _doing_said(run: dict[str, Any], collect: dict[str, Any] | None, row: dict[str, Any]) -> Said | str:
    """What the row under way is doing, its note without the ellipsis: a
    launch by its stage, a round by where its `collect` says it is
    (`_round_said`), a step by its own word."""
    text = row["note"].rstrip("…")
    if row.get("launch"):
        stage = row.get("stage") or (runner.COOL if row.get("doing") == "cool" else runner.RECORD)
        return Said(_DOING[stage], text) if stage in _DOING else text
    if row.get("round"):
        return _round_said(_own(run, collect), _whole((run.get("what") or {}).get("expect")), text)
    keys = {"collect": "check.doing.running", "analyze": "check.doing.reading", "compare": "check.doing.comparing"}
    return Said(keys[row["step"]], text) if row.get("step") in keys else text


def _round_said(own: dict[str, Any], expect: int | None, text: str) -> Said:
    """Where a macrobenchmark's round is, `text` as `_macrobenchmark` says it
    (`runner.round_words`), with the message a page says it with."""
    phase = own.get("phase")
    if own.get("cooling"):
        return Said(_DOING[runner.COOL], text)
    if phase in (runner.BUILDING, runner.COLLECTING):
        return Said(_DOING[phase], text)
    if phase != runner.ON_PHONE:
        return Said("check.doing.running", text)
    written = _whole(own.get("written")) or 0
    if not written:
        return Said("check.doing.phone_ready", text)
    if expect and written < expect:
        return Said("check.doing.phone_launch", text, i=written + 1, n=expect)
    return Said("check.doing.phone_recorded", text, n=written)


def _kept(done: int) -> str:
    if not done:
        return "No recording was finished"
    return f"{_counted(done, 'recording is', 'recordings are')} kept"


def _still_there(own: dict[str, Any], done: int) -> int:
    """How many of the `done` recordings of a run's round are still on
    disk: the traces of the set its round recorded it wrote
    (`runner.Wrote`) that are there, and never more than `done`. A round
    that recorded nothing of what it wrote is taken at its word."""
    wrote = own.get("wrote")
    if not isinstance(wrote, list):
        return done
    there = sum(1 for p in wrote if isinstance(p, str) and runner._ITERATION.match(Path(p).name)
                and Path(p).is_file())
    return min(done, there)


def compare_says(report_dir: Path, since: float) -> str | None:
    """What `compare` itself said of the comparison it wrote there, in its
    own words: the line with the scenario's time before and after, and the
    line that counts what moved. None when no comparison was written since."""
    path = report_dir / "comparison.md"
    try:
        if not when.since(path.stat().st_mtime, since):
            return None
        text = path.read_text(encoding="utf-8")
    except OSError:
        return None
    kept = [" ".join(line.replace("**", "").split()) for line in text.splitlines()
            if line.startswith(("Scenario window:", "Moved "))]
    return "; ".join(kept) or None


class Compared(NamedTuple):
    """A comparison beside a scenario's latest report, and `again`, that
    report where it is the comparison's newer side read again since: the
    same recordings with the same config, or with one that differs in the
    time limit alone (`compare.side_of`). None where it is that side itself.
    `new_limit` says it is the second: the comparison measured what the
    report did, and was made before the limit changed."""
    comparison: dict[str, Any]
    again: dict[str, Any] | None
    new_limit: bool = False


def compared(report_dir: Path) -> Compared | None:
    """The comparison `compare` wrote there, when a page can be drawn from it
    and it is of the report beside it. None for no file, for one that does
    not read, for one written without its plain reading (`compare` with no
    `--html` and no `--plain`), and for one whose newer side is another
    report: one `analyze` wrote from other recordings since, or `compare`
    run on two other files, or on an investigation's rounds, which writes
    here all the same. Which report that side was is told by when it was
    written, a stamp each report carries and the comparison keeps, and by
    when each of its recordings began: the latest report read again from
    them with the same config is still the one compared, an investigation's
    reading included, and so is one read again with a config that differs
    in the time limit alone, which changes the verdict and not what was
    measured. A comparison older than the report whose side keeps
    no such times is of the one before, as the file's time tells."""
    path = report_dir / "comparison.json"
    found = files_mod.read_comparison(path)
    if isinstance(found, files_mod.Refusal) or not compare_page.has_reading(found):
        return None
    try:
        made = path.stat().st_mtime
    except OSError:
        return None
    older = not when.since(made, _newest([report_dir / "report.json"]))
    if older and not found["after"].get("recorded_at"):
        return None
    beside = files_mod.read_report(report_dir / "report.json")
    if isinstance(beside, files_mod.Refusal):
        return None
    how = compare_mod.side_of(found["after"], beside)
    if how in (compare_mod.AGAIN, compare_mod.NEW_LIMIT):
        return Compared(found, beside, how == compare_mod.NEW_LIMIT)
    return Compared(found, None) if how == compare_mod.SAME and not older else None


def comparison(report_dir: Path) -> dict[str, Any] | None:
    """The comparison there, as `compared` finds it, or None."""
    found = compared(report_dir)
    return found.comparison if found else None


def worse_since(cmp: dict[str, Any]) -> str:
    """What a check the comparison found worse is worse than, as the report
    marks it: the last check, or the round of an investigation that the
    answer's Check again compared with (`against`), in the page's language."""
    filed = compare_page.filed_round(cmp)
    return (i18n.t("report.worse_than_round", round=filed[1], n=filed[0]) if filed
            else i18n.t("report.worse_since"))


def compare_reads(report_dir: Path, since: float) -> tuple[str, str] | None:
    """What the comparison written there since says, and whose words they
    are: `reading` for the verdict of its plain reading, `table` for the two
    lines of `compare`'s own where the comparison carries no reading. None
    when no comparison was written since."""
    try:
        fresh = when.since((report_dir / "comparison.json").stat().st_mtime, since)
    except OSError:
        fresh = False
    found = comparison(report_dir) if fresh else None
    if found is not None:
        # Its headline and sentence as one line, said by a page in its
        # language from the verdict's facts (#1574, #1590).
        from . import moves
        # In seconds, as the start page says its other times (#1643).
        line = moves.said_line(found["plain"], seconds=True)
        if line is not None:
            return line, "reading"
    said = compare_says(report_dir, since)
    return (said, "table") if said else None


def comparison_fault(report_dir: Path) -> str | None:
    """Why the comparison there does not read, in words (`files.read_comparison`,
    #733, #870). None where there is none, or where it reads: one that reads
    and is no page to draw (written without its plain reading, or of another
    report) is no comparison yet, and the page says so."""
    found = files_mod.read_comparison(report_dir / "comparison.json")
    return found.why if isinstance(found, files_mod.Refusal) and not found.absent else None


def _tally(report_path: Path) -> list[tuple[str, int, str]] | None:
    """How many checks stand at each level in a report, as the report page
    counts them. None for a file that is no report."""
    report = ready._report(report_path)
    if report is None:
        return None
    found = [c["kind"] for c in report_page._checks(report)]
    words = (("red", "needs attention", "need attention", "check.tally.red"),
             ("yellow", "worth a look", "worth a look", "check.tally.yellow"),
             ("green", "is fine", "are fine", "check.tally.green"),
             ("grey", "not checked", "not checked", "check.tally.grey"))
    return [(kind, found.count(kind), Said(key, one if found.count(kind) == 1 else many, n=found.count(kind)))
            for kind, one, many, key in words if found.count(kind)]


def _report_of(run: dict[str, Any]) -> Path | None:
    """The report a run was to write, where its file names one."""
    named = (run.get("what") or {}).get("report")
    return Path(named) if isinstance(named, str) and named else None


def _newer(run: dict[str, Any], st: dict[str, Any], now: float) -> bool:
    """Whether what this run says is history: something happened in the
    project after it (a recording started elsewhere, a report written since),
    or it ended more than a day ago. A run's last word is shown while it is
    the latest, and while it is news."""
    collect = st.get("collect")
    if collect and not _own(run, collect) and (collect.get("started") or 0) > run.get("started", 0):
        return True
    if run.get("finished"):
        mark = run["finished"]
    else:
        going = next((s for s in run.get("steps") or [] if s.get("status") == job.RUNNING), None)
        mark = (going or {}).get("started") or run.get("started", 0)
    if now - mark > NEWS_S:
        return True
    report = _report_of(run)
    return report is not None and when.after(_newest([report]), mark)


def reading(project: Path, st: dict[str, Any], run: dict[str, Any] | None,
            now: float | None = None) -> dict[str, Any] | None:
    """The last run as the start page shows it, or None when there is none to
    show: none was started here, or what it would say is history.

    While it runs: the rows, and whether it was asked to stop. Once it ended:
    the rows as they stood, a sentence of the page's own on how it ended and
    which of its recordings are still kept, as the disk has them now, the
    words of the command that failed, and the counts of the new report when
    there is one.
    """
    if run is None:
        return None
    collect = st.get("collect")
    status = run["status"]
    if status != job.RUNNING and _newer(run, st, time.time() if now is None else now):
        return None
    what = run.get("what") or {}
    view: dict[str, Any] = {"status": status, "scenario": what.get("scenario"), "do": what.get("do"),
                            "rows": remember(project, rows(run, collect)) if status == job.RUNNING else rows(run, collect), "words": "", "title": "", "text": "", "said": None,
                            "todo": "", "counts": None, "report": False, "compare": None, "stopping": False,
                            "note": "", "switch": False, "kept": None, "left": None}
    if status == job.RUNNING:
        view["words"] = running_words(run, collect)
        with contextlib.suppress(OSError):
            view["stopping"] = job.stop_path(project, JOB).read_text(encoding="utf-8").strip() == str(run.get("pid"))
        if view["stopping"]:
            view["note"] = Said("check.note.stopping", "Stopping: the launch in progress is being ended.")
        elif _state(run, _step(run, "collect") or {}) == "now" and what.get("mode") != "gradle":
            view["note"] = Said("check.note.watch", "You can watch the phone: the app opens and closes by itself.")
        return view

    done, _ = _recorded(run, collect)
    here = _still_there(_own(run, collect), done)
    ended = next((s for s in run.get("steps") or [] if s.get("status") in (job.RUNNING, job.FAILED, job.STOPPED)), None)
    where = (ended or {}).get("id")
    # What rounds that failed or were stopped left, of no further use:
    # this run's own recording when it ended so, else earlier ones.
    view["left"] = left_over(project, here=where == "collect" and status != job.DONE)
    report_path = _report_of(run)
    compared = _step(run, "compare")
    read_step = _step(run, "analyze")
    if read_step and read_step.get("status") == job.DONE and report_path is not None:
        view["counts"] = _tally(report_path)
        view["report"] = view["counts"] is not None
    if compared and compared.get("status") == job.DONE and report_path is not None:
        said = compare_reads(report_path.parent, compared.get("started") or 0)
        view["compare"], view["compared"] = said if said else (None, None)
        view["against"] = against(run)
        # Whose comparison it is, where the config names several scenarios:
        # a page links to that one's, as it does for the report.
        view["compared_of"] = what.get("scenario") if len(st.get("scenarios") or []) > 1 else None

    if what.get("do") == ELSEWHERE:
        view["folder"] = what.get("folder")
        view["folder_short"] = short_folder(what.get("folder"))
    if status == job.DONE:
        view["title"] = (Said("check.end.done_short", "Done. The short version:") if view["report"]
                         else Said("check.end.done", "Done."))
        if what.get("do") == ELSEWHERE and view["report"]:
            n = _whole(what.get("count"))
            folder = view["folder_short"]
            many = _counted(n, "recording", "recordings") if n else "The recordings"
            text = (f"{many[0].upper() + many[1:]} from `{folder}`, read as a report of their own: your scenarios' "
                    "reports stay as they were.")
            view["text"] = (Said("check.end.elsewhere_n", text, n=n, folder=folder) if n
                            else Said("check.end.elsewhere", text, folder=folder))
        return view
    if status in (job.STOPPED, job.INTERRUPTED):
        view["title"] = (Said("check.end.stopped", "Stopped.") if status == job.STOPPED
                         else Said("check.end.cut", "This check was cut short."))
        if where == "analyze":
            kept = _ANALYZE_KEPT
        elif where == "compare":
            kept = Said("check.end.compare_kept", "The new report is ready, and no comparison was made.")
        elif where == "collect" or (where is None and _step(run, "collect")):
            # A recording deleted since is no longer said to be kept.
            if here:
                kept = Said("check.end.kept", f"{_kept(here)}, and nothing was analysed.", n=here)
            elif not done:
                kept = Said("check.end.none_finished", f"{_kept(here)}, and nothing was analysed.")
            else:
                kept = _NOT_ANALYSED
        else:
            kept = Said("check.end.nothing_read", "Nothing was read.")
        view["text"] = kept if status == job.STOPPED else joined([_GONE, kept])
        return view

    # It failed: the page's own sentence, then the command's words as it said them.
    if where == "collect":
        view["title"] = Said("check.fail.collect", "The recording did not finish.")
        view["text"] = (Said("check.fail.collect_kept", f"{_counted(here, 'recording was', 'recordings were')} "
                             f"finished before that and {'is' if here == 1 else 'are'} kept. Nothing was analysed.",
                             n=here) if here else _NOT_ANALYSED)
        view["todo"] = _TODO
        view["kept"] = kept_round(project, run, collect, what.get("scenario"), (ended or {}).get("started") or 0)
        # A macrobenchmark's round that ended before it wrote one trace:
        # its build, its signing or its install stopped it on this
        # computer. echolot's own launches build nothing, and the page
        # offers them in its place (`own_launch`, #1173).
        view["switch"] = what.get("mode") == "gradle" and not done and view["kept"] is None
    elif where == "analyze":
        view["title"] = Said("check.fail.analyze", "Reading the recordings did not finish.")
        view["text"] = _ANALYZE_KEPT
        view["todo"] = _TODO
    elif where == "compare":
        view["title"] = Said("check.fail.compare", "The new report is ready. The comparison was not made.")
        with_ = against(run)
        view["text"] = Said("check.fail.compare_text", f"The report stands as it is; only the comparison with "
                            f"{with_} is missing.", against=with_)
    else:
        view["title"] = Said("check.fail.other", "The check did not finish.")
    if ended is not None:
        view["said"] = {"who": ended.get("shown") or where or "",
                        "lines": job.said(project, JOB, str(where), lines=SAID_LINES),
                        "log": ended.get("log") or "", "gradle": _gradle_log(project, run, ended)}
        if where == "collect" and any(r.get("unstarted") for r in view["rows"]):
            # What stopped it before the first launch, in a sentence for the
            # line under the head (#1670).
            view["cause"] = first_cause(view["said"]["lines"])
        if not any(line.strip() for line in view["said"]["lines"]):
            # A command that printed nothing left no reason above to put
            # right (#1603).
            view["todo"] = ""
        elif view["todo"] and any(line.lstrip().startswith("→") for line in view["said"]["lines"]):
            # A failure echolot knows comes with what to do about it, and that
            # is not always to put something right: a cold start that found
            # the app running is most often a one-off.
            view["todo"] = Said("check.todo.arrow", "What the command says above is the reason, and its line that "
                                "starts with → says what to do about it. Then press the button again.")
    return view


_COLLECTION_ERROR = "collection error:"
_NOT_INSTALLED = re.compile(r"(?P<package>[\w.]+) is not installed on (?P<device>[^\s.]+)\.")
_SENTENCE = re.compile(r".+?[.!?](?=\s|$)|.+$")


def short_folder(folder: Any) -> Any:
    """A folder of recordings from elsewhere as a card says it in a
    sentence (#1730): one in your home as `~/…/<name>`, or as it is where it
    is no deeper than two folders there; any other by its last two folders,
    after `…/`. The whole path is the page's to give beside it (`title`)."""
    if not isinstance(folder, str) or not folder:
        return folder
    path = Path(folder)
    with contextlib.suppress(ValueError, RuntimeError):
        inside = path.relative_to(Path.home())
        return "~/" + str(inside) if len(inside.parts) <= 2 else f"~/…/{path.name}"
    parts = [p for p in path.parts if p != path.anchor]
    return folder if len(parts) <= 2 else "…/" + "/".join(parts[-2:])


def first_cause(lines: list[str]) -> Any:
    """The first sentence of what stopped a recording before its first launch,
    from the lines its command printed: the one that says `collection error:`,
    else the last; without that prefix. In the page's language where echolot
    knows it, as an app that is not installed on the phone, with the step
    that puts it right (#1707); else the command's own words, and no step.
    None where it printed nothing."""
    said = [line.strip() for line in lines if line.strip()]
    line = next((x for x in said if x.startswith(_COLLECTION_ERROR)), said[-1] if said else "")
    line = line.removeprefix(_COLLECTION_ERROR).strip()
    if not line:
        return None
    missing = _NOT_INSTALLED.match(line)
    if missing:
        return joined([Said("check.cause.not_installed",
                            f"{missing['package']} is not installed on {missing['device']}.",
                            package=missing["package"], device=missing["device"]),
                       Said("check.cause.not_installed_step", "Install the build you want to measure and check again.")])
    return _SENTENCE.match(line).group(0)


# What a run that ended says, where more than one ending says it.
_ANALYZE_KEPT = Said("check.end.analyze_kept", "The recordings are kept, and no report was written from them.")
_NOT_ANALYSED = Said("check.end.not_analysed", "Nothing was analysed.")
_GONE = Said("check.end.gone", "The process that ran it is gone: `echolot ui` was stopped, the terminal was closed, "
             "or the computer went to sleep.")
def _anew(project: Path, name: str, do: str, mode: str, n: int, section: dict[str, Any], no_phone: Any, *,
          before: int | None, each_s: float, package: str | None, installed: bool | None,
          gathered: int) -> tuple[dict[str, Any], Any]:
    """What recording anew takes, where a press of this choice reads the
    recordings that are here and Record again beside it records them anew:
    the line for each number of launches, and the line for this one. It
    says the phone is needed, which the reading's line says it is not
    (#1610). Nothing where a press records, or nothing can be recorded."""
    if do != READ or no_phone:
        return {}, ""
    cooled = cool_s(project, name)
    if mode == "gradle":
        # A macrobenchmark's round says what it does on the phone itself.
        return {}, hint(RECORD, mode, None, section, before=before, each_s=each_s, package=package,
                        installed=installed, took=round_s(project, name), gathered=gathered)
    lines = {str(k): joined([hint(RECORD, mode, k, section, before=before, each_s=each_s, cooled=cooled), _PHONE])
             for k in range(1, MOST + 1)}
    return lines, lines.get(str(n)) or ""


_PHONE = Said("check.hint.phone_needed", "Needs the phone.")
_TODO = Said("check.todo.fix", "What the command says above is the reason. Put that right, then press the button "
             "again.")


def left_over(project: Path, here: bool, look: Callable[[str, list[str]], dict[str, int] | None] | None = None,
              ) -> dict[str, Any] | None:
    """What recordings that failed or were stopped left that is of no
    further use (`leftovers.find`), for the quiet line under the run with
    its Delete: how many entries the list has, how large they are, each
    with where it is, its size and what it is, and the list's fingerprint,
    which the press carries. `here` says the run's own recording ended so;
    else it is earlier ones'. None where nothing is left."""
    from . import leftovers
    try:
        found = leftovers.find(project, look=look)
    except OSError:
        return None
    if not found.offered:
        return None
    return {"entries": len(found.offered), "size": leftovers.size_text(found.size), "token": found.fingerprint(),
            "this": here, "items": [{"path": leftovers.shown(i, project), "size": leftovers.size_text(i.size),
                                     "kind": i.kind} for i in found.offered]}


def kept_round(project: Path, run: dict[str, Any], collect: dict[str, Any] | None, scenario: Any,
               since: float) -> dict[str, Any] | None:
    """Where a macrobenchmark's round of this run kept the traces it wrote
    before it failed (`runner.keep_failed`), and how many are in it: a path
    from the project's folder where it is inside it, as Trace files from elsewhere
    takes one. None where the round kept none: then its build, its signing
    or its install stopped it before the benchmark wrote a trace.

    The folder collect.json names (`kept`), where it is this run's; else the
    newest folder of the scenario's failed rounds made since the recording
    began, `since`, as a collect.json that names none leaves it: one an
    echolot wrote before it named the folder. With the folder collect.json
    names come the lines it keeps of what each failed test's traces say of
    the scenario's end (`reached`)."""
    folder = None
    reached: list[dict[str, str]] = []
    if (collect and collect.get("status") == "failed" and isinstance(collect.get("kept"), str)
            and when.since(collect.get("started") or 0, run.get("started") or 0)):
        folder = Path(collect["kept"])
        reached = collect.get("reached") or []
    elif isinstance(scenario, str) and scenario:
        made = []
        for found in (project / ".echolot" / "traces").glob(f"{glob_mod.escape(scenario)}-failed-*"):
            with contextlib.suppress(OSError):
                if found.is_dir() and when.since(found.stat().st_mtime, since):
                    made.append((found.stat().st_mtime, found))
        folder = max(made)[1] if made else None
    if folder is None:
        return None
    try:
        n = sum(1 for f in folder.iterdir() if f.name.endswith(runner.TRACE_SUFFIXES))
        shown = folder.resolve().relative_to(project.resolve()).as_posix()
    except ValueError:
        shown = folder.as_posix()
    except OSError:
        return None
    return {"folder": shown, "n": n, "reached": reached} if n else None


def _gradle_log(project: Path, run: dict[str, Any], step: dict[str, Any]) -> str | None:
    """Where everything a macrobenchmark's task printed is (`GRADLE_LOG`),
    when this run's recording wrote it: its own log holds `collect`'s words,
    which quote the lines that matter of thousands."""
    if (run.get("what") or {}).get("mode") != "gradle" or step.get("id") != "collect":
        return None
    try:
        if not when.since((project / GRADLE_LOG).stat().st_mtime, step.get("started") or 0):
            return None
    except OSError:
        return None
    return GRADLE_LOG.as_posix()


def _measured_otherwise(shown: dict[str, Any], run: dict[str, Any], found: dict[str, Any]) -> bool:
    """Whether a run that ended is of a scenario the config no longer measures
    the way the run did: the scenario is gone from it, or it records in
    another mode now, as after the switch from a macrobenchmark to echolot's
    own launches (`own_launch`). What such a run says is history: its words
    were about a runner that is not there. Not said where the config gives
    no scenario to hold it against, as when it does not load."""
    what = run.get("what") or {}
    if (shown["status"] == job.RUNNING or what.get("do") == ELSEWHERE or not found["choices"]
            or not what.get("scenario") or not what.get("mode")):
        return False
    return not any(c["name"] == what.get("scenario") and c["mode"] == what.get("mode") for c in found["choices"])


def view(project: Path, st: dict[str, Any], lines: list[dict[str, Any]],
         run: dict[str, Any] | None = None) -> dict[str, Any]:
    """Everything the start page shows of the button: what it offers now, and
    the last run. `run` is the job's state when the caller has just read it."""
    run = run if run is not None else job.read(project, JOB)
    found = offer(project, st, lines, run)
    shown = reading(project, st, run)
    if shown is not None and run is not None and _measured_otherwise(shown, run, found):
        shown = None
    return {"offer": found, "run": shown, "job": run}


def progress(project: Path) -> dict[str, Any] | None:
    """The run alone, for a page that is already drawn and asks how far it is:
    read from the two files and from nothing else."""
    run = job.read(project, JOB)
    if run is None:
        return None
    return {"status": run["status"], "rows": remember(project, rows(run, state.collect_state(project))),
            "words": running_words(run, state.collect_state(project)) if run["status"] == job.RUNNING else ""}

