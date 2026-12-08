"""What a recording that failed or was stopped left behind, and its removal.

A round of `collect` that ends badly leaves things in the project and on the
phone, and nothing ever offered to take them away: half a set under the
set's own names, a trace still waiting in the folder of the set's first
look, the macrobenchmark's own copies of the traces echolot kept, the
recording on the phone that was never pulled, the library composable names
pushed there. They piled up, and the person could not tell which of them
mattered.

The list is exact. The round says what it writes as it writes it, into its
progress file (`runner.Wrote`: `wrote`, `phone`, `built`); when it ends
badly, `collect` files that record here, in `LEDGER`, with how it ended. A
round killed before it could do so — its process gone, the progress file
never finished — is read from the progress file itself. Nothing is found by
a pattern over a folder: a path is offered only where a round recorded it,
where it is still there, and where it is what echolot writes there.

What is offered and what is not:

- offered at once: a set a round that failed or was cut short wrote part
  of, the folder of a first look that was never swept, the
  macrobenchmark's copies of traces a failed round kept, and on the phone
  the recordings and the library the round put there that are still on it;
- held: the traces a round kept to explain its failure, its `-failed-`
  folder and the recordings it set aside as not cold, which are read to
  find out what went wrong; and the part of a set a round that was stopped
  wrote, which the start page says is kept and offers to read. They are
  offered only once a later round of the same scenario passed (`passed`),
  or when the person asks for everything;
- never: anything a report or an investigation names, a set some later round
  set aside, and any path outside the project's `.echolot/`, the gradle
  project's `build/` folders and the phone paths echolot writes, whatever
  its name looks like.
"""

from __future__ import annotations

import contextlib
import hashlib
import json
import re
import shutil
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Iterable

LEDGER = Path(".echolot") / "log" / "leftovers.json"
SCHEMA = 1
# How many rounds the ledger remembers: a round whose leftovers are all gone
# is dropped when they go, and this bounds a project that never cleans.
KEEP_ROUNDS = 50

# What an item is, as the lists name it.
SET, SCRATCH, BUILD, PHONE, KEPT, ASIDE = "set", "scratch", "build", "phone", "kept", "aside"
# The kinds held until a later round of the scenario passes; a stopped
# round's part of a set is held too (`_held`).
HELD = (KEPT, ASIDE)
ENDED_BADLY = ("failed", "stopped", "cut")

# The phone paths echolot writes: the recording of launch and command modes
# (`runner.DEVICE_TRACE`), the macrobenchmark's traces in its media folder
# (`runner.PHONE_TRACES`), the library composable names pushes there
# (`composenames.LIBRARY`), and the app's own traces Tracing 2.0 flushes to it
# (`composenames.Names.take`), under the path the app answers with.
_PHONE = re.compile(r"^(?:/data/misc/perfetto-traces/echolot\.pftrace"
                    r"|/sdcard/Android/media/[A-Za-z0-9_.]+/additional_test_output/[^/]+\.(?:perfetto-trace|pftrace)"
                    r"|/sdcard/Android/media/[A-Za-z0-9_.]+/libtracing_perfetto\.so"
                    r"|/(?:sdcard|storage/emulated/0)/Android/media/[A-Za-z0-9_.]+/perfetto_traces/"
                    r"perfetto-[0-9-]+\.perfetto-trace)$")


@dataclass(frozen=True)
class Item:
    """One thing a round left: a file or a folder in the project, or a file
    on the phone `serial`. `size` is in bytes; `files` is how many files a
    folder holds of what echolot wrote there."""
    kind: str
    path: str
    size: int
    scenario: str
    serial: str | None = None
    files: int = 1

    @property
    def key(self) -> str:
        return f"{self.serial}:{self.path}" if self.serial else self.path


@dataclass
class Found:
    """What the recorded rounds left: `offered`, what may go now; `held`,
    what explains a failure or a stopped round's recordings that are there
    to be read, waiting for a round of its scenario to pass; `unchecked`,
    phone paths on a phone adb could not reach, by serial."""
    offered: list[Item] = field(default_factory=list)
    held: list[Item] = field(default_factory=list)
    unchecked: dict[str, int] = field(default_factory=dict)
    # The phone paths a phone answered for and does not hold, as `Item.key`
    # spells them: gone already, for `tidy`.
    absent: set[str] = field(default_factory=set)

    @property
    def files(self) -> int:
        return sum(i.files for i in self.offered)

    @property
    def size(self) -> int:
        return sum(i.size for i in self.offered)

    def fingerprint(self) -> str:
        """What tells this list from any other: the page's Delete carries it,
        and removes nothing when the list has changed since it was drawn."""
        return fingerprint(self.offered)


def fingerprint(items: Iterable[Item]) -> str:
    return hashlib.sha256("\n".join(sorted(i.key for i in items)).encode("utf-8")).hexdigest()[:16]


# ---------------------------------------------------------------------------
# the ledger


def _read_ledger(project: Path) -> dict[str, Any]:
    try:
        data = json.loads((project / LEDGER).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {"schema": SCHEMA, "rounds": [], "passed": {}}
    if not isinstance(data, dict):
        return {"schema": SCHEMA, "rounds": [], "passed": {}}
    rounds = [r for r in data.get("rounds") or [] if isinstance(r, dict) and isinstance(r.get("scenario"), str)]
    passed = {k: v for k, v in (data.get("passed") or {}).items()
              if isinstance(k, str) and isinstance(v, (int, float)) and not isinstance(v, bool)}
    return {"schema": SCHEMA, "rounds": rounds, "passed": passed}


def _write_ledger(project: Path, data: dict[str, Any]) -> None:
    from . import atomic
    data["rounds"] = data["rounds"][-KEEP_ROUNDS:]
    with contextlib.suppress(OSError):
        (project / LEDGER).parent.mkdir(parents=True, exist_ok=True)
        atomic.write_text(project / LEDGER, json.dumps(data, ensure_ascii=False, indent=1) + "\n")


def _strings(value: Any) -> list[str]:
    return [v for v in value if isinstance(v, str)] if isinstance(value, list) else []


def _record(state: dict[str, Any], how: str, out: Path | None = None, root: str | None = None) -> dict[str, Any]:
    """A round's entry, from its progress file as it stood at its end. A
    round cut short is taken to have ended when it began: any round of its
    scenario that passed after that passed after it."""
    out = state.get("out") if isinstance(state.get("out"), str) else out
    root = state.get("root") if isinstance(state.get("root"), str) else root
    entry: dict[str, Any] = {
        "scenario": str(state.get("scenario") or ""), "started": state.get("started"),
        "ended": time.time() if how != "cut" else state.get("started"), "how": how,
        "out": str(out) if out else None, "wrote": _strings(state.get("wrote")),
        "phone": [p for p in state.get("phone") or [] if isinstance(p, dict)
                  and isinstance(p.get("serial"), str) and isinstance(p.get("path"), str)],
        "built": [b for b in state.get("built") or [] if isinstance(b, dict) and isinstance(b.get("path"), str)],
    }
    if isinstance(state.get("kept"), str):
        entry["kept"] = state["kept"]
    if root:
        entry["root"] = str(root)
    return entry


def ended(project: Path, state: dict[str, Any], how: str, out: Path | None = None,
          root: str | None = None) -> None:
    """A round that `how` ("failed", "stopped") filed with what it recorded
    of what it wrote, from its progress file `state`. A round that wrote
    nothing is not filed."""
    entry = _record(state, how, out, root)
    if not (entry["wrote"] or entry["phone"] or entry["built"] or entry.get("kept")):
        return
    data = _read_ledger(project)
    data["rounds"] = [r for r in data["rounds"] if r.get("started") != entry["started"]] + [entry]
    _write_ledger(project, data)


def passed(project: Path, scenario: str, at: float | None = None) -> None:
    """A round of `scenario` passed: the traces its failed rounds before it
    kept to explain their failure are offered from now on. Written only
    where the ledger holds a round of that scenario."""
    data = _read_ledger(project)
    if not any(r.get("scenario") == scenario for r in data["rounds"]):
        return
    data["passed"][scenario] = time.time() if at is None else at
    _write_ledger(project, data)


def _cut(project: Path, data: dict[str, Any]) -> dict[str, Any] | None:
    """The last collect, where it was cut short — its process gone, its
    progress file never finished — and the ledger does not have it: it
    could not file itself."""
    from . import state as state_mod
    last = state_mod.collect_state(project)
    if (not last or last.get("status") != "interrupted"
            or any(r.get("started") == last.get("started") for r in data["rounds"])):
        return None
    entry = _record(last, "cut", project / ".echolot" / "traces")
    # It ended with the last thing it wrote: its progress file.
    from .runner import PROGRESS_FILE
    with contextlib.suppress(OSError):
        entry["ended"] = (project / PROGRESS_FILE).stat().st_mtime
    return entry if entry["wrote"] or entry["phone"] else None


def adopt(project: Path) -> None:
    """The last collect filed, where it was cut short: called by the next
    `collect` before it writes its own progress file over that record."""
    data = _read_ledger(project)
    entry = _cut(project, data)
    if entry is not None:
        data["rounds"].append(entry)
        _write_ledger(project, data)


def rounds(project: Path) -> tuple[list[dict[str, Any]], dict[str, float]]:
    """The rounds that ended badly, as the ledger has them, with the last
    collect's when it was cut short and never filed itself; and when each
    scenario last passed."""
    data = _read_ledger(project)
    found = [r for r in data["rounds"] if r.get("how") in ENDED_BADLY]
    entry = _cut(project, data)
    if entry is not None:
        found.append(entry)
    return found, data["passed"]


# ---------------------------------------------------------------------------
# what is still there, and whose


def _under(path: Path, folder: Path) -> bool:
    try:
        return path.resolve().is_relative_to(folder.resolve())
    except (OSError, ValueError):
        return False


class Named:
    """What the reports and the investigations under `.echolot/` name
    (`referred`): each trace a report was read from, by the folder it is in
    and its name, with when the last such report was written; and each
    folder of traces an investigation filed.

    A trace is named by the folder and the name, not by the whole path: a
    report keeps the path as it was typed, from wherever `analyze` ran. And
    with when: a set that was reported on is set aside by the next round,
    which writes its own traces under the same names; a report written
    before a trace was is not of that trace."""

    def __init__(self) -> None:
        self.traces: dict[tuple[str, str], float] = {}
        self.folders: list[Path] = []

    def holds(self, path: Path) -> bool:
        try:
            resolved = path.resolve()
        except OSError:
            return True
        if any(resolved == f or resolved.is_relative_to(f) or f.is_relative_to(resolved) for f in self.folders):
            return True
        inside = _trace_files(path) if path.is_dir() else [path]
        for f in inside:
            at = self.traces.get((f.parent.name, f.name))
            if at is None:
                continue
            try:
                if f.stat().st_mtime <= at + 1:
                    return True
            except OSError:
                return True
        return False


def _when(said: Any) -> float:
    """A report's `generated_at` as a time; one that does not read is taken
    as later than any file, so its traces stay named."""
    from datetime import datetime
    try:
        return datetime.fromisoformat(str(said)).timestamp()
    except (TypeError, ValueError):
        return float("inf")


def referred(project: Path) -> Named:
    """What every record under `.echolot/` names in its `traces` — the
    latest reports, the reports filed with an investigation, the
    investigations themselves (`Named`). Never offered, whatever round
    wrote it."""
    from . import recording
    named = Named()
    home = project / ".echolot"
    skip = (home / "traces", home / "log")
    for record in home.rglob("*.json") if home.is_dir() else ():
        if record.name.endswith(recording.SIDECAR_SUFFIX) or any(record.is_relative_to(f) for f in skip):
            continue
        with contextlib.suppress(OSError, ValueError):
            data = json.loads(record.read_text(encoding="utf-8"))
            if not isinstance(data, dict) or not isinstance(data.get("traces"), list):
                continue
            at = _when(data.get("generated_at")) if "generated_at" in data else float("inf")
            for t in data["traces"]:
                if not isinstance(t, str) or not t:
                    continue
                p = Path(t)
                full = (p if p.is_absolute() else project / p)
                if full.is_dir():
                    named.folders.append(full.resolve())
                else:
                    key = (p.parent.name, p.name)
                    named.traces[key] = max(named.traces.get(key, at), at)
    return named


def _trace_files(folder: Path) -> list[Path]:
    """The files echolot writes into a folder of traces: the traces and the
    account beside each."""
    from . import recording, runner
    try:
        return sorted(f for f in folder.iterdir() if f.is_file() and
                      (f.name.endswith(runner.TRACE_SUFFIXES) or f.name.endswith(recording.SIDECAR_SUFFIX)))
    except OSError:
        return []


def _size(path: Path) -> int:
    with contextlib.suppress(OSError):
        return path.stat().st_size
    return 0


def _with_sidecar(path: Path) -> tuple[int, int]:
    """A trace's size and file count with the account `collect` kept beside it."""
    from . import recording
    side = recording.sidecar(path)
    return _size(path) + (_size(side) if side.is_file() else 0), 1 + side.is_file()


def _project_items(project: Path, r: dict[str, Any]) -> list[Item]:
    """What a round wrote into the project that is still there, each as what
    it is. A path is taken only where it is inside `.echolot/` and named as
    `collect` names what it writes; anything else the record holds is no
    leftover of echolot's."""
    from . import runner
    scenario = r["scenario"]
    home = project / ".echolot"
    out = Path(r["out"]) if isinstance(r.get("out"), str) else home / "traces"
    items: list[Item] = []
    seen: set[str] = set()

    def its_own(f: Path) -> bool:
        """Written while the round ran: the next round of the scenario
        writes its own traces under the same names, and those are no
        leftover of this one."""
        try:
            when = f.stat().st_mtime
        except OSError:
            return False
        began, ended = float(r.get("started") or 0), float(r.get("ended") or 0)
        return began - 2 <= when <= ended + 2

    for written in r.get("wrote") or []:
        p = Path(written)
        if written in seen or not p.is_absolute() or not _under(p, home):
            continue
        seen.add(written)
        if p.name == f".{scenario}-first" and p.is_dir() and _under(p, out):
            inside = _trace_files(p)
            if not all(its_own(f) for f in inside):
                continue
            items.append(Item(SCRATCH, written, sum(_size(f) for f in inside), scenario, files=max(1, len(inside))))
            continue
        if not p.is_file() or p.parent.resolve() != out.resolve():
            continue
        if runner.recorded_as(p) != scenario or not its_own(p):
            continue
        size, n = _with_sidecar(p)
        if runner._ITERATION.match(p.name):
            items.append(Item(SET, written, size, scenario, files=n))
        elif runner._ASIDE.match(p.name):
            items.append(Item(ASIDE, written, size, scenario, files=n))
    kept = r.get("kept")
    if isinstance(kept, str):
        k = Path(kept) if Path(kept).is_absolute() else project / kept
        if (k.is_dir() and _under(k, home) and re.fullmatch(rf"{re.escape(scenario)}-failed-\d{{8}}-\d{{6}}(?:-\d+)?", k.name)):
            inside = _trace_files(k)
            if inside:
                items.append(Item(KEPT, str(k), sum(_size(f) for f in inside), scenario, files=len(inside)))
    root = r.get("root")
    for b in r.get("built") or []:
        p = Path(str(b.get("path")))
        if (not root or not p.is_absolute() or not _under(p, Path(root)) or "build" not in p.parts
                or not p.name.endswith(runner.TRACE_SUFFIXES) or not p.is_file()):
            continue
        # The same file the round copied: the next run of the task empties
        # the folder and writes new ones under the same names.
        try:
            st = p.stat()
        except OSError:
            continue
        if st.st_size != b.get("size") or abs(st.st_mtime - float(b.get("mtime") or 0)) > 0.001:
            continue
        items.append(Item(BUILD, str(p), st.st_size, scenario))
    return items


Look = Callable[[str, list[str]], "dict[str, int] | None"]


def phone_sizes(serial: str, paths: list[str]) -> dict[str, int] | None:
    """Which of `paths` are on the phone `serial`, with their sizes; None
    where adb did not answer for it."""
    import shlex

    from . import runner
    try:
        out = runner._run(["adb", "-s", serial, "shell",
                           f"stat -c '%s %n' {' '.join(shlex.quote(p) for p in paths)} 2>/dev/null; true"],
                          timeout=10)
    except runner.RunnerError:
        return None
    found = {}
    for line in out.splitlines():
        size, _, path = line.strip().partition(" ")
        if size.isdigit() and path in paths:
            found[path] = int(size)
    return found


def _held(item: Item, r: dict[str, Any]) -> bool:
    """Whether `item` of the round `r` waits for a later round of its
    scenario to pass: what explains a failure, and the part of a set a
    round that was stopped wrote, which is there to be read."""
    return item.kind in HELD or (item.kind == SET and r.get("how") == "stopped")


def find(project: Path, everything: bool = False, look: Look | None = None) -> Found:
    """What the rounds that ended badly left that is still there: offered,
    held, and the phone paths no phone answered for. `everything` offers
    the held ones too, as a person who asks for everything means. `look`
    says which phone paths are there (`phone_sizes`)."""
    look = look or phone_sizes
    found = Found()
    bad, passed_at = rounds(project)
    if not bad:
        return found
    named = referred(project)
    on_phone: dict[str, list[tuple[str, str]]] = {}
    seen: set[str] = set()
    for r in bad:
        later = passed_at.get(r["scenario"], 0) > float(r.get("ended") or 0)
        for item in _project_items(project, r):
            if item.key in seen or named.holds(Path(item.path)):
                continue
            seen.add(item.key)
            (found.held if _held(item, r) and not (later or everything) else found.offered).append(item)
        for p in r.get("phone") or []:
            if _PHONE.match(p["path"]):
                on_phone.setdefault(p["serial"], [])
                if (p["path"], r["scenario"]) not in on_phone[p["serial"]]:
                    on_phone[p["serial"]].append((p["path"], r["scenario"]))
    for serial, wanted in on_phone.items():
        paths = list(dict.fromkeys(p for p, _ in wanted))
        there = look(serial, paths)
        if there is None:
            found.unchecked[serial] = len(paths)
            continue
        for path in paths:
            if path not in there:
                found.absent.add(f"{serial}:{path}")
            else:
                scenario = next(s for p, s in wanted if p == path)
                found.offered.append(Item(PHONE, path, there[path], scenario, serial=serial))
    return found


# ---------------------------------------------------------------------------
# removal


def _rm_phone(serial: str, paths: list[str]) -> str | None:
    """`paths` removed from the phone `serial`: None, or why not."""
    import shlex

    from . import runner
    try:
        runner._run(["adb", "-s", serial, "shell", f"rm -f {' '.join(shlex.quote(p) for p in paths)}"], timeout=30)
    except runner.RunnerError as e:
        return e.gist or str(e)
    return None


def remove(project: Path, items: list[Item],
           rm_phone: Callable[[str, list[str]], str | None] | None = None,
           absent: Iterable[str] = ()) -> list[tuple[Item, str]]:
    """`items` removed, and only they: a trace with the account beside it,
    a kept folder's traces and accounts and then the folder when nothing
    else is in it, the folder of a first look, a build's copy, a phone's
    file. Returned: what was not removed, with why. The ledger then forgets
    the rounds nothing of which is left (`tidy`); `absent` is the phone
    paths found gone already (`Found.absent`)."""
    from . import recording
    rm_phone = rm_phone or _rm_phone
    failed: list[tuple[Item, str]] = []
    phones: dict[str, list[Item]] = {}
    for item in items:
        if item.kind == PHONE and item.serial:
            phones.setdefault(item.serial, []).append(item)
            continue
        p = Path(item.path)
        try:
            if item.kind == KEPT:
                for f in _trace_files(p):
                    f.unlink(missing_ok=True)
                with contextlib.suppress(OSError):
                    p.rmdir()
            elif item.kind == SCRATCH:
                shutil.rmtree(p)
            else:
                p.unlink(missing_ok=True)
                if item.kind in (SET, ASIDE):
                    recording.sidecar(p).unlink(missing_ok=True)
        except OSError as e:
            failed.append((item, e.strerror or str(e)))
    for serial, group in phones.items():
        why = rm_phone(serial, [i.path for i in group])
        if why:
            failed.extend((i, why) for i in group)
    tidy(project, {i.key for i in items} - {i.key for i, _ in failed} | set(absent))
    return failed


def tidy(project: Path, gone: Iterable[str] = ()) -> None:
    """The ledger without the rounds that have nothing left: nothing of
    theirs in the project is still there, and every path they wrote on a
    phone is in `gone`, removed or found missing."""
    gone = set(gone)
    data = _read_ledger(project)
    keep = [r for r in data["rounds"]
            if _project_items(project, r)
            or any(f"{p.get('serial')}:{p.get('path')}" not in gone
                   for p in r.get("phone") or [] if _PHONE.match(str(p.get("path"))))]
    if len(keep) != len(data["rounds"]):
        data["rounds"] = keep
        _write_ledger(project, data)


# ---------------------------------------------------------------------------
# in words, for the terminal


def size_text(n: int) -> str:
    """A size as a person reads it: 640 KB, 23 MB, 1.4 GB; a page says it in
    its language (`elsewhere._size`)."""
    from .elsewhere import _size as said
    return said(n)


def shown(item: Item, project: Path) -> str:
    """Where an item is, as a person in the project names it."""
    if item.serial:
        return f"{item.path} on {item.serial}"
    try:
        return Path(item.path).resolve().relative_to(project.resolve()).as_posix() + ("/" if item.kind in (KEPT, SCRATCH) else "")
    except ValueError:
        return item.path


WHAT = {SET: "part of a set that never got all its repeats",
        SCRATCH: "a trace waiting for its first look, never swept",
        BUILD: "the macrobenchmark's copy of a trace echolot kept",
        PHONE: "on the phone, never pulled or not removed",
        KEPT: "kept to explain a failure",
        ASIDE: "set aside as not cold"}


def lines(found: Found, project: Path, command: str | None = "echolot clean") -> list[str]:
    """What the terminal says of what was left: the list, headed by how many
    entries it has, and the command that removes it; then what is held and
    until when; then the phones that did not answer. Nothing when nothing
    is left. `command` None leaves the command out, for `clean` itself,
    which asks next."""
    from .words import counted
    out: list[str] = []
    if found.offered:
        out.append(f"Left by recordings that failed or were stopped, of no further use: "
                   f"{counted(len(found.offered), 'item')} ({size_text(found.size)})")
        for i in found.offered:
            out.append(f"  {shown(i, project)}  {size_text(i.size)}  — {WHAT[i.kind]}")
        if command:
            out.append(f"`{command}` deletes them; it asks first.")
    explain = [i for i in found.held if i.kind != SET]
    if explain:
        scenarios = sorted({i.scenario for i in explain})
        n, size = sum(i.files for i in explain), sum(i.size for i in explain)
        out.append(f"Kept to explain a failure, until a round of {', '.join(scenarios)} passes: "
                   f"{_files(n)} ({size_text(size)}) in "
                   + ", ".join(shown(i, project) for i in explain)
                   + f". `{command or 'echolot clean'} --all` deletes them now.")
    read = [i for i in found.held if i.kind == SET]
    if read:
        scenarios = sorted({i.scenario for i in read})
        out.append(f"Recorded before a round of {', '.join(scenarios)} was stopped, and kept to be read until a "
                   f"round of it passes: {counted(len(read), 'recording')} ({size_text(sum(i.size for i in read))}): "
                   + ", ".join(shown(i, project) for i in read)
                   + f". `{command or 'echolot clean'} --all` deletes them now.")
    for serial, n in found.unchecked.items():
        out.append(f"{_files(n)} a round wrote on {serial} not looked at: the phone did not answer. "
                   f"Connect it, and `{command or 'echolot clean'}` looks again.")
    return out


def _files(n: int) -> str:
    return f"{n} file{'s' if n != 1 else ''}"
