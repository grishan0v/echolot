"""Recordings made elsewhere, read from `echolot ui` (#479).

The button records on the phone, or reads the recordings `collect` left under
`.echolot/traces/`. Recordings made somewhere else had no way in from the
page: a CI artefact someone downloaded, the output folder of a macrobenchmark
(#154), a recording a colleague sent. **Trace files from elsewhere** on the start
page takes them in three steps:

1. A person types the folder. A page in a browser cannot hand a path to the
   server through a file field, only the bytes, and recordings are tens of
   megabytes each: the field is text.
2. The page says what it found there (`look`), before anything is read: how
   many recordings, of which scenario or test where their names say, how
   large and when they were made, and whether the names repeat, which is
   several sittings in one folder.
3. A press of Read them (`start`) runs `analyze` over the recordings chosen,
   as the button runs it, so the report is the one the terminal gives. A
   macrobenchmark's test goes as its folder and `--test`, which `analyze`
   reads as the test's latest sitting (sets.py, #1090).

Four things decided here:

- **What a named folder can give.** The folder is the first path a request
  to the server names. The server lists it, one level deep, and takes in
  only files whose names end in `.perfetto-trace`, `.pftrace` or `.trace`:
  their names, sizes and times, and the head of each, where the tracing
  service writes the wall clock it began at (`made`): no more of a file is
  read, and nothing of it is served. The files of the
  recordings chosen go to `analyze` by their paths, and the report is
  written under the project's `.echolot/`, never in the folder named. A
  folder inside is only counted, so that a folder of sets can say which set
  to name. A path is text of at most `PATH_CAP` characters with no control
  character in it, absolute, from the home folder (`~`), or from the
  project's folder.
- **When a recording was made.** By its own clock: the date a
  macrobenchmark writes into its names, else the wall clock at the trace's
  head. A file's time is when it came to this computer, and a set copied or
  downloaded this morning read as made minutes ago when it was six weeks
  old (#1111): the files' time dates a group only where none of its
  recordings says, and the page then says so.
- **Whose report it is.** Someone else's recordings read as the report of
  this project's scenario would stand beside this phone's runs in the next
  comparison. They become a report of their own, in `.echolot/out/elsewhere`
  (`OUT`): the scenarios' reports, and what Check again compares with, stay
  as they were. The next folder read takes its place. The config's scenario
  gives the window they are read with, and nothing else.
- **One thing at a time.** A read is a run of the button's job
  (`check.JOB`): one runs at a time, Stop stops it, and the start page shows
  it and how it ended the way it shows a check.
"""

from __future__ import annotations

import os
import re
import shlex
import sys
import time
from dataclasses import dataclass, field
from datetime import datetime
from itertools import islice
from pathlib import Path
from typing import Any, Callable

from . import check, job, project_setup, ready, sets, state, tp, when
from . import plain as plain_mod
from .config import ConfigError
from .words import Figure, Said, joined
from .words import counted_in_words as _counted

SUFFIXES = (".perfetto-trace", ".pftrace", ".trace")
SAID_SUFFIXES = "`.perfetto-trace`, `.pftrace` or `.trace`"
# Where the report of recordings from elsewhere goes, from the project's folder.
OUT = Path(".echolot") / "out" / "elsewhere"
# The longest path a form may name, in characters: one in another script,
# encoded in a form, still fits in what a request may carry (`ui.BODY_CAP`).
PATH_CAP = 512
# The most entries of one folder looked at, and the most folders inside it
# counted: a home folder named by mistake is answered at once.
LISTED = 5000
INSIDE = 40
# The most recordings one look opens, to read when each was made from its
# head (`made`): a folder of thousands is dated by the first of them.
OPENED = 200

# The names `collect` gives (`coldStart_iter002.perfetto-trace`): what is
# before `_iter` names the scenario. A macrobenchmark's
# (`StartupBenchmark_startup_iter002_2026-09-09-12-29-00.perfetto-trace`) are
# read with `sets.MACRO_NAME`, the pattern `analyze` reads a directory with: a
# copy of it here knew a date form no release writes, `2026-11-20-140212`, and
# a real output folder read as names that say no scenario (#1090).
_NAME = re.compile(r"^(?P<name>.+?)_iter(?P<i>\d+)\.(?:perfetto-trace|pftrace|trace)$")
_CONTROL = re.compile(r"[\x00-\x1f\x7f]")


def _size(n: int) -> Said:
    """A size as a person reads it: 640 KB, 23 MB, 1.4 GB. A page says it
    in its language, with its decimal sign: "1,4 ГБ" (#1575)."""
    if n >= 1024 ** 3:
        gb = Figure(f"{n / 1024 ** 3:.1f}")
        return Said("unit.gb", f"{gb} GB", n=gb)
    if n >= 1024 ** 2:
        mb = round(n / 1024 ** 2)
        return Said("unit.mb", f"{mb} MB", n=mb)
    kb = max(1, round(n / 1024))
    return Said("unit.kb", f"{kb} KB", n=kb)


def is_recording(name: str) -> bool:
    return name.endswith(SUFFIXES) and not name.startswith(".")


# ---------------------------------------------------------------------------
# the folder a form names


def asked(project: Path, form: dict[str, str]) -> Path | None:
    """The folder a form names, as a path; None when it names none. Quotes a
    terminal would need around it are taken off, `~` is the home folder, and
    a relative path is taken from the project's folder. Raises
    `check.Refusal` for text that is no path: too long, or with a control
    character in it."""
    text = (form.get("folder") or "").strip()
    if len(text) >= 2 and text[0] == text[-1] and text[0] in "'\"":
        text = text[1:-1].strip()
    if not text:
        return None
    if len(text) > PATH_CAP:
        raise check.Refusal("That is not a folder", f"A folder's path is {PATH_CAP} characters at most. Go back "
                            "and name the folder the recordings are in.", 400)
    if _CONTROL.search(text):
        raise check.Refusal("That is not a folder", "A path has no line breaks or control characters in it. Go "
                            "back and name the folder the recordings are in.", 400)
    path = Path(os.path.expanduser(text))
    return Path(os.path.abspath(project / path))


def shown(project: Path, path: Path) -> str:
    """A path as the page says it: from the project's folder when it is inside
    it, from the home folder when it is there, else whole."""
    for base, lead in ((project, ""), (Path.home(), "~/")):
        try:
            rel = path.relative_to(base)
        except ValueError:
            continue
        return (lead + rel.as_posix()) if rel.parts else (lead.rstrip("/") or ".")
    return str(path)


@dataclass
class Group:
    """Recordings of one folder whose names say the same scenario or test:
    `name` is what comes before `_iter`, None for names that say none.
    `test` is a macrobenchmark's (its names carry a date), and `repeats`
    the iteration numbers that are there more than once. `newest` is when the
    newest of them was made, by the recordings' own clock (`made`), and
    `by_files` says it is by the files' time, where none of them says."""
    name: str | None
    test: bool = False
    files: list[Path] = field(default_factory=list)
    size: int = 0
    newest: float = 0.0
    by_files: bool = True
    repeats: list[int] = field(default_factory=list)

    @property
    def key(self) -> str:
        return self.name or ""


@dataclass
class Found:
    """What a folder holds, as the page says it: `state` is `found`,
    `missing`, `file` (a file that is no recording), `empty` or `closed`
    (one that cannot be opened, `why` says how)."""
    path: Path
    shown: str
    state: str
    groups: list[Group] = field(default_factory=list)
    inside: list[tuple[str, Path, int]] = field(default_factory=list)
    why: str = ""
    cut: bool = False

    @property
    def count(self) -> int:
        return sum(len(g.files) for g in self.groups)


def named_at(name: str) -> float | None:
    """When a macrobenchmark's file name says its recording was made, in
    epoch seconds: the date it writes there is the phone's own, read here as
    this computer's local time. None for a name that says no date."""
    m = sets.MACRO_NAME.match(name)
    if not m:
        return None
    try:
        return datetime.strptime(m["when"], "%Y-%m-%d-%H-%M-%S").timestamp()
    except (ValueError, OverflowError, OSError):
        return None


def made(path: Path, opened: list[int]) -> float | None:
    """When a recording was made by its own clock: the date in a
    macrobenchmark's name, else the wall clock the tracing service wrote at
    the trace's head (`tp.wall_start`). None where neither says, or once
    `OPENED` heads have been read in this look (`opened` counts them)."""
    at = named_at(path.name)
    if at is not None or opened[0] >= OPENED:
        return at
    opened[0] += 1
    return tp.wall_start(path)


def _groups(files: list[tuple[Path, int, float]]) -> list[Group]:
    """The recordings by what their names say, the newest group first. A
    group is dated by its recordings' own clock where any of them says one,
    and by the files' time only where none does: a file's time is when it
    was copied or downloaded here, which says nothing of when it was made
    (#1111)."""
    by: dict[str, Group] = {}
    seen: dict[str, list[int]] = {}
    file_times: dict[str, float] = {}
    opened = [0]
    for path, size, mtime in sorted(files, key=lambda f: f[0].name):
        test = sets.MACRO_NAME.match(path.name)
        m = _NAME.match(path.name)
        name, i = ((test["test"], int(test["iter"])) if test
                   else (m["name"], int(m["i"])) if m else (None, None))
        group = by.setdefault(name or "", Group(name=name, test=bool(test)))
        group.test = group.test or bool(test)
        group.files.append(path)
        group.size += size
        own = made(path, opened)
        if own is not None:
            group.newest = max(group.newest, own)
            group.by_files = False
        file_times[name or ""] = max(file_times.get(name or "", 0.0), mtime)
        if i is not None:
            seen.setdefault(name or "", []).append(i)
    for key, group in by.items():
        if group.by_files:
            group.newest = file_times[key]
    for key, numbers in seen.items():
        by[key].repeats = sorted({i for i in numbers if numbers.count(i) > 1})
    # Named ones before the ones whose names say nothing, the newest first.
    return sorted(by.values(), key=lambda g: (g.name is None, -g.newest))


def _recordings_in(folder: Path) -> tuple[list[tuple[Path, int, float]], list[Path], bool]:
    """The recordings in one folder, with their sizes and times; the folders
    in it; whether there was more than `LISTED` to look at. Raises OSError."""
    found, dirs = [], []
    with os.scandir(folder) as entries:
        listed = list(islice(entries, LISTED + 1))
    for entry in listed[:LISTED]:
        try:
            if entry.is_dir():
                if not entry.name.startswith("."):
                    dirs.append(Path(entry.path))
            elif entry.is_file() and is_recording(entry.name):
                st = entry.stat()
                found.append((Path(entry.path), st.st_size, st.st_mtime))
        except OSError:
            continue
    return found, sorted(dirs), len(listed) > LISTED


def look(project: Path, path: Path) -> Found:
    """What a folder holds, one level deep, by the names, sizes and times of
    its files, and when each was made, from its name or the head of the
    file (`made`): nothing more is read. A recording named by itself is a folder of
    one. Where the folder holds none, the folders in it that do are counted,
    so that the page can offer them."""
    out = Found(path=path, shown=shown(project, path), state="found")
    try:
        if path.is_file():
            if not is_recording(path.name):
                out.state = "file"
                return out
            st = path.stat()
            out.groups = _groups([(path, st.st_size, st.st_mtime)])
            return out
        files, dirs, out.cut = _recordings_in(path)
    except FileNotFoundError:
        out.state = "missing"
        return out
    except NotADirectoryError:
        out.state = "missing"
        return out
    except OSError as e:
        out.state, out.why = "closed", e.strerror or str(e)
        return out
    out.groups = _groups(files)
    if not out.groups:
        out.state = "empty"
        for sub in dirs[:INSIDE]:
            try:
                inner, _, _ = _recordings_in(sub)
            except OSError:
                continue
            if inner:
                out.inside.append((sub.name, sub, len(inner)))
    return out


# ---------------------------------------------------------------------------
# what the page says of it


def group_title(group: Group) -> str:
    if group.name is None:
        return Said("elsewhere.group.unnamed_title", "Names that say no scenario")
    return group.name


def group_text(group: Group, scenarios: list[str], each_s: float | None = None,
               read: list[str] | None = None) -> Said:
    """What one group is, in a sentence or two; with how long reading it
    takes where `each_s` says what one recording takes. `read` is what a
    press reads of a macrobenchmark's test (`sitting`), where that is not
    every file of it. A page says it in its language (#1575)."""
    n = len(group.files)
    ago = ready._ago(min(group.newest, time.time()))
    if ago and group.by_files:
        ago = Said("elsewhere.group.by_files", f"{ago} by the files' time", ago=ago)
    count = _counted(n, "recording", "recordings")
    count = count[0].upper() + count[1:]
    size = _size(group.size)
    if ago:
        parts = [Said("elsewhere.group.head_ago", f"{count}, {size}, the newest made {ago}.", n=n, size=size, ago=ago)]
    else:
        parts = [Said("elsewhere.group.head", f"{count}, {size}.", n=n, size=size)]
    name = group.name
    if name is None:
        parts.append(Said("elsewhere.group.unnamed", "Their names do not say which scenario they are."))
    elif group.test:
        parts.append(Said("elsewhere.group.test", f"A macrobenchmark's: the test `{name}`.", name=name))
    elif name in scenarios:
        parts.append(Said("elsewhere.group.collected",
                          f"Named by `echolot collect` after the scenario `{name}` of your config.", name=name))
    else:
        parts.append(Said("elsewhere.group.other",
                          f"Named after the scenario `{name}`, which your config does not name.", name=name))
    if read is not None and len(read) < n:
        k = len(read)
        parts.append(Said("elsewhere.group.sitting",
                          f"These are recordings of more than one sitting, and the latest, "
                          f"{_counted(k, 'recording', 'recordings')}, is the one read, as `analyze` reads a "
                          "macrobenchmark's folder.", n=k))
        n = k
    elif group.repeats and read is None:
        first = group.repeats[0]
        parts.append(Said("elsewhere.group.repeats",
                          f"The names repeat (iteration {first} is there more than once): these are recordings of "
                          "more than one sitting, and one report of them all mixes the sittings into one median. A "
                          "folder that holds one sitting reads as one.", first=first))
    if each_s is not None:
        took = check.about(n * each_s)
        parts.append(Said("elsewhere.group.reading", f"Reading {'it' if n == 1 else 'them'} takes {took}.",
                          n=n, took=took))
    return joined(parts)


def summary(found: Found) -> str:
    """The page's first sentence about a folder, said by a page in its
    language (#1584)."""
    where = f"`{found.shown}`"
    if found.state == "missing":
        return Said("elsewhere.summary.missing", f"There is no folder {where}. Check the path, and look again.",
                    where=where)
    if found.state == "file":
        return Said("elsewhere.summary.file", f"{where} is a file, and no recording: echolot reads files whose "
                    f"names end in {SAID_SUFFIXES}.", where=where)
    if found.state == "closed":
        return Said("elsewhere.summary.closed", f"echolot cannot open {where}: {found.why}.", where=where,
                    why=found.why)
    if found.state == "empty":
        parts = [Said("elsewhere.summary.empty", f"echolot found no recordings in {where}. It reads the files whose "
                      f"names end in {SAID_SUFFIXES}, in the folder itself and not in the folders inside it.",
                      where=where)]
        if found.inside:
            parts.append(Said("elsewhere.summary.inside", "Folders inside it hold some: name the one to read."))
        return joined(parts)
    n, groups = found.count, found.groups
    count = _counted(n, "recording", "recordings")
    if len(groups) == 1 and groups[0].test:
        parts = [Said("elsewhere.summary.test", f"echolot found {count} of the test `{groups[0].name}` in {where}.",
                      n=n, name=groups[0].name, where=where)]
    elif len(groups) == 1 and groups[0].name is not None:
        parts = [Said("elsewhere.summary.scenario", f"echolot found {count} of the scenario `{groups[0].name}` in "
                      f"{where}.", n=n, name=groups[0].name, where=where)]
    elif len(groups) == 1:
        parts = [Said("elsewhere.summary.found", f"echolot found {count} in {where}.", n=n, where=where)]
    else:
        k = len(groups)
        kinds = _KINDS.get(k) or Said("elsewhere.kinds.n", f"{k} kinds", n=k)
        parts = [Said("elsewhere.summary.kinds", f"echolot found {n} recordings of {kinds} by their names in {where}. "
                      "A report is of one kind: choose which to read.", n=n, where=where, kinds=kinds)]
    if found.cut:
        parts.append(Said("elsewhere.summary.cut", f"The folder holds more than {LISTED} entries, and only the first "
                          f"{LISTED} were looked at.", listed=LISTED))
    return joined(parts)


# How many kinds a folder's recordings are of, in words up to five: a
# language says "двух видов", not "2 видов" (#1593).
_KINDS = {2: Said("elsewhere.kinds.two", "two kinds"), 3: Said("elsewhere.kinds.three", "three kinds"),
          4: Said("elsewhere.kinds.four", "four kinds"), 5: Said("elsewhere.kinds.five", "five kinds")}


def chosen_group(found: Found, scenarios: list[str], key: str | None = None) -> Group | None:
    """The group a press is about: the one named, else the one named after a
    scenario of the config, else the first."""
    if key is not None:
        return next((g for g in found.groups if g.key == key), None)
    return next((g for g in found.groups if g.name in scenarios), found.groups[0] if found.groups else None)


def chosen_scenario(scenarios: list[str], focus: str | None, group: Group | None) -> str | None:
    """The scenario whose window a group is read with: the one it is named
    after, else the one the page is about."""
    if group is not None and group.name in scenarios:
        return group.name
    return focus if focus in scenarios else (scenarios[0] if scenarios else None)


def scenarios_of(st: dict[str, Any]) -> tuple[list[str], str | None]:
    """The config's scenarios by name, and the one the page is about."""
    known = st.get("config") or {}
    if not known or known.get("error"):
        return [], None
    names = [sc["name"] for sc in st.get("scenarios") or []] or ([known["scenario"]] if known.get("scenario") else [])
    return names, known.get("scenario")


def _typed(text: str) -> str:
    """A path as a shell takes it: quoted where it needs to be, with a
    leading `~/` left outside the quotes, where the shell still expands it."""
    if text.startswith("~/") and len(text) > 2:
        return "~/" + shlex.quote(text[2:])
    return shlex.quote(text)


def sitting(found: Found, group: Group) -> list[str] | None:
    """The traces `analyze <folder> --test <test>` reads of a macrobenchmark's
    test: its latest sitting, as sets.py picks it, which a press hands
    `analyze` as the folder and the test, so that it says what it left out.
    The test's files named one by one were every sitting in one median
    (#1090). None where the folder is not read so: a recording named by
    itself, a folder `collect`'s names make a set of scenarios, a name
    another test's also starts with."""
    if not group.test or group.name is None or not found.path.is_dir():
        return None
    try:
        folder = sets.read(str(found.path))
        if folder is None or folder.shape != sets.MACRO or group.name not in folder.groups:
            return None
        return sets.pick_test(folder, group.name, [], None).traces
    except (ConfigError, OSError):
        return None


def command(project: Path, config: str, found: Found, group: Group, scenario: str | None,
            several: bool) -> dict[str, Any]:
    """The one command a press runs, as the job runs it and as a person would
    type it in the project's folder."""
    named = ["--scenario", scenario] if several and scenario else []
    out = project / OUT
    given = [str(p) for p in group.files]
    if sitting(found, group) is not None:
        given = [str(found.path), "--test", str(group.name)]
        files = [found.shown, "--test", str(group.name)]
    elif group.name is not None and len(group.files) > 1:
        suffixes = {next(s for s in SUFFIXES if p.name.endswith(s)) for p in group.files}
        tail = suffixes.pop() if len(suffixes) == 1 else "*"
        files = [f"{found.shown.rstrip('/')}/{group.name}_iter*{tail}"]
    elif len(group.files) <= 3:
        files = [shown(project, p) for p in group.files]
    else:
        files = [shown(project, p) for p in group.files[:2]] + [f"… ({len(group.files)} files)"]
    argv = [sys.executable, "-m", "echolot", "analyze", *given, "-c", config, *named, "--html", "-o", str(out)]
    said = " ".join(["echolot", "analyze", *[f if "*" in f or "…" in f else _typed(f) for f in files],
                     shlex.join(["-c", Path(config).name, *named, "--html", "-o", OUT.as_posix()])])
    return {"id": "analyze", "argv": argv, "shown": said}




# ---------------------------------------------------------------------------
# a press of Read them


def picked(form: dict[str, str]) -> tuple[str, str | None]:
    """The group and the scenario a press asks for, as the form sent them."""
    group = form.get("group")
    if group is None or len(group) > PATH_CAP or _CONTROL.search(group):
        raise check.Refusal("This press cannot be read", "The page sent something echolot does not know. Go back "
                            "to the start page and look in the folder again.", 400)
    scenario = (form.get("scenario") or "").strip() or None
    return group, scenario


def start(project: Path, config: str, st: dict[str, Any], form: dict[str, str], *,
          spawn: Callable[[Path, str, dict[str, Any]], Any] = job._spawn) -> dict[str, Any]:
    """Read the recordings a press chose, or raise `check.Refusal` with the
    reason. Held against the folder and the project as they are now: the
    folder is looked in again, and the group has to be there still."""
    if project_setup.busy(project):
        raise check.Refusal("Setting up is still under way", "echolot is checking this computer, which takes about "
                            "a minute. Read the recordings once it is done.", 409)
    run = job.read(project, check.JOB)
    if run is not None and run["status"] == job.RUNNING:
        raise check.Refusal(Said("check.refused.running", "A check is already running"), joined([
            check.running_words(run, state.collect_state(project)),
            Said("elsewhere.refused.one_at_a_time", "This press started nothing: one runs at a time. The start page "
                 "shows how far it is.")]))
    why = check._stops_all(st, run)
    if why:
        raise check.Refusal("The recordings cannot be read now", why)
    path = asked(project, form)
    if path is None:
        raise check.Refusal("No folder named", "Name the folder the recordings are in, and look in it first.", 400)
    key, scenario = picked(form)
    found = look(project, path)
    if found.state != "found":
        raise check.Refusal("Nothing to read there", summary(found), 409)
    scenarios, focus = scenarios_of(st)
    group = chosen_group(found, scenarios, key)
    if group is None:
        raise check.Refusal("Nothing to read there", f"`{found.shown}` holds no recordings named so any more. Look "
                            "in it again: the page says what is there now.", 409)
    if scenario is None:
        scenario = chosen_scenario(scenarios, focus, group)
    if scenario not in scenarios:
        raise check.Refusal("No such scenario", "The config names no scenario by that name. Look in the folder "
                            "again and press Read them there.", 400)
    step = command(project, str((st.get("config") or {}).get("path") or config), found, group, scenario,
                   len(scenarios) > 1)
    read = sitting(found, group)
    what = {"do": "elsewhere", "scenario": scenario, "mode": None, "folder": found.shown,
            "count": len(group.files) if read is None else len(read),
            "report": str(project / OUT / "report.json"), "before": None}
    try:
        return job.start(project, check.JOB, [step], what, spawn=spawn)
    except job.Refused as e:
        raise check.Refusal("The recordings were not read", f"echolot could not start it: {e}.", 500) from None


# ---------------------------------------------------------------------------
# the report of its own


def report_path(project: Path) -> Path:
    return project / OUT / "report.json"


def entry(project: Path, st: dict[str, Any]) -> dict[str, Any] | None:
    """The report of recordings from elsewhere as `ready.latest` gives a
    scenario's, for the start page to show it once a reading of a folder
    ended (#1677): `far` marks it. None where there is none that reads."""
    path = report_path(project)
    if not path.is_file():
        return None
    known = st.get("config")
    rep = state._report(path)
    if rep is None or rep.get("error"):
        return None
    found = ready.entry_of(project, known if known and not known.get("error") else None, None, rep)
    return {**found, "far": True} if found.get("path") is not None else None


# What the folder's report is to the scenarios' own, said after when it was made.
OWN = Said("elsewhere.latest.own", "A report of its own: your scenarios' reports stay as they were.")


def _made_from(project: Path, report: dict[str, Any], made: str) -> Said:
    """When the folder's report was made, from how many recordings, in which
    folder where they all are in one, and with which scenario's window."""
    traces = [str(t) for t in report.get("traces") or [] if isinstance(t, str)]
    n = len(traces) or 1
    runs = (Said("elsewhere.latest.one_recording", "one recording") if n == 1 else
            Said("elsewhere.latest.recordings", f"{n} recordings", n=n))
    window = report.get("scenario") or Said("elsewhere.latest.the_scenario", "the scenario")
    folders = {str(Path(t).parent) for t in traces}
    if len(folders) == 1:
        folder = shown(project, Path(folders.pop()))
        return Said("elsewhere.latest.made_in", f"Made {made} from {runs} in `{folder}`, with the measurement "
                    f"`{window}`.", made=made, runs=runs, folder=folder, window=window)
    return Said("elsewhere.latest.made", f"Made {made} from {runs}, with the measurement `{window}`.", made=made,
                runs=runs, window=window)


def latest(project: Path) -> dict[str, Any] | None:
    """The report of recordings from elsewhere, for the start page's list:
    its verdict, how long its window took (`took_ms`, the median over its
    repeats), where the recordings came from, and when it was made, said
    (`plain`) as a `Said` a page says in its language. None when there is
    none."""
    path = report_path(project)
    if not path.is_file():
        return None
    report = ready._report(path)
    if report is None:
        return {"path": path, "verdict": None, "plain": Said(
            "elsewhere.latest.unread", "A report of recordings from elsewhere is there and does not read. Read the "
            "folder again to write it anew.")}
    made = ready._ago(when.iso_epoch(report.get("generated_at"))) or ready._ago(path.stat().st_mtime)
    plain = joined([_made_from(project, report, made), OWN]) if made else OWN
    return {"path": path, "verdict": plain_mod.said_verdict(report), "plain": plain,
            "took_ms": plain_mod._Ctx(report).window_ms}
