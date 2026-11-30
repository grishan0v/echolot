"""The detectors, parsed once a process while their files say the same (#1118).

`load_detectors` parsed every file on every call: 31.6 ms a time, 738 times
in one `doctor`, and again at every trace `analyze` reads. Held here: a
second call parses nothing; an edited file is parsed again, and only it,
even when the edit keeps the file's time and size; a project's own
directory gets its own detectors; the workers that read a set side by side
parse each file once between them; and what one caller changes in a detector
reaches no other.
"""

from __future__ import annotations

import os
import shutil
import sys
import threading
import time
from dataclasses import fields
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from tests.support import check  # noqa: E402

from echolot import parallel  # noqa: E402
from echolot.analyze import DETECTOR_DIR  # noqa: E402
from echolot.tp import Calibration, Detector, load_detectors  # noqa: E402

OWN = "-- @id: own\n-- @title: {title}\n\nSELECT 1 AS location;\n"


@pytest.fixture
def parses(monkeypatch) -> list[str]:
    """The name of each file parsed, in the order parsed."""
    seen: list[str] = []
    lock = threading.Lock()
    real = Detector.from_text.__func__

    def counted(cls, path: Path, text: str) -> Detector:
        with lock:
            seen.append(path.name)
        return real(cls, path, text)

    monkeypatch.setattr(Detector, "from_text", classmethod(counted))
    return seen


@pytest.fixture
def own(tmp_path: Path) -> Path:
    """The shipped detectors, copied into a directory no other test reads."""
    folder = tmp_path / "detectors"
    folder.mkdir()
    for path in DETECTOR_DIR.glob("*.sql"):
        shutil.copy(path, folder / path.name)
    return folder


def _names(folder: Path) -> list[str]:
    return sorted(p.name for p in folder.glob("*.sql"))


def _fresh(folder: Path) -> list[Detector]:
    """What the files say now, each parsed past the cache."""
    return [Detector.from_file(p) for p in sorted(folder.glob("*.sql"))]


def test_a_second_call_parses_nothing(own: Path, parses: list[str]) -> None:
    first = load_detectors(own)
    check("the first call parses each file once", sorted(parses) == _names(own), parses)
    parses.clear()
    second = load_detectors(own)
    check("the second parses none", parses == [], parses)
    check("and gives what the first gave", second == first)
    check("which is what the files say", first == _fresh(own))


def test_an_edited_file_is_parsed_again_and_only_it(own: Path, parses: list[str]) -> None:
    load_detectors(own)
    parses.clear()
    path = own / "main_thread_block.sql"
    before = path.stat()
    text = path.read_text(encoding="utf-8")
    edited = text.replace("min_slice_ms = 16 ms", "min_slice_ms = 61 ms", 1)
    check("the edit is one of the same length", edited != text and len(edited) == len(text))
    path.write_text(edited, encoding="utf-8")
    # Within the clock's tick, as a test or a quick hunt would edit it.
    os.utime(path, ns=(before.st_atime_ns, before.st_mtime_ns))
    after = path.stat()
    check("the file keeps its time and size",
          (after.st_mtime_ns, after.st_size) == (before.st_mtime_ns, before.st_size))

    got = {d.id: d for d in load_detectors(own)}
    check("only the edited file is parsed again", parses == ["main_thread_block.sql"], parses)
    check("and the detector is what it says now",
          got["main_thread_block"].params["min_slice_ms"] == 61,
          got["main_thread_block"].params)
    check("the rest as they were", list(got.values()) == _fresh(own))


def test_a_file_added_is_read_and_one_removed_is_gone(own: Path, parses: list[str]) -> None:
    load_detectors(own)
    parses.clear()
    (own / "zz_own.sql").write_text(OWN.format(title="Own"), encoding="utf-8")
    ids = [d.id for d in load_detectors(own)]
    check("the added file is read", ids[-1] == "own", ids)
    check("and is the only one parsed", parses == ["zz_own.sql"], parses)
    (own / "zz_own.sql").unlink()
    parses.clear()
    ids = [d.id for d in load_detectors(own)]
    check("a removed one is gone", "own" not in ids and len(ids) == len(_names(own)), ids)
    check("with nothing parsed", parses == [], parses)


def test_a_project_s_own_directory_gets_its_own(own: Path) -> None:
    shipped = load_detectors(DETECTOR_DIR)
    path = own / "main_thread_block.sql"
    path.write_text(path.read_text(encoding="utf-8").replace(
        "-- @title: Where the main thread spent its time", "-- @title: The project's own", 1),
        encoding="utf-8")
    mine = {d.id: d for d in load_detectors(own)}
    check("the file of the same name there is the project's",
          mine["main_thread_block"].title == "The project's own", mine["main_thread_block"].title)
    # The other files there are the shipped ones byte for byte, and are
    # still the project's.
    check("every one read from there", all(d.path.parent == own for d in mine.values()),
          [d.path for d in mine.values()])
    check("and is what it says", list(mine.values()) == _fresh(own))
    again = load_detectors(DETECTOR_DIR)
    check("the shipped ones stay what they say", again == shipped == _fresh(DETECTOR_DIR))
    check("not one of them from the project's directory",
          all(d.path.parent == DETECTOR_DIR for d in again), [d.path for d in again])


def test_a_relative_directory_is_read_where_it_is_now(tmp_path: Path, monkeypatch) -> None:
    """One path, two files: the same `detectors/own.sql`, from two folders."""
    for name, title in (("a", "First"), ("b", "Second")):
        folder = tmp_path / name / "detectors"
        folder.mkdir(parents=True)
        (folder / "own.sql").write_text(OWN.format(title=title), encoding="utf-8")
    monkeypatch.chdir(tmp_path / "a")
    check("from the first", load_detectors(Path("detectors"))[0].title == "First")
    monkeypatch.chdir(tmp_path / "b")
    check("from the second, the same path read again",
          load_detectors(Path("detectors"))[0].title == "Second")


def test_a_broken_file_is_refused_on_every_call(tmp_path: Path) -> None:
    """A refusal is not kept: the file is read, and refused, again; fixed,
    it is the detector it says."""
    path = tmp_path / "own.sql"
    path.write_text("-- @id: own\n-- @title: Own\n-- @param: no_value\n\nSELECT 1 AS location;\n",
                    encoding="utf-8")
    for _ in range(2):
        with pytest.raises(ValueError) as e:
            load_detectors(tmp_path)
        check("refused with its name", "own.sql: @param without '='" in str(e.value), e.value)
    path.write_text(OWN.format(title="Fixed"), encoding="utf-8")
    check("fixed, it is read", load_detectors(tmp_path)[0].title == "Fixed")


def test_the_workers_of_a_set_parse_each_file_once(own: Path, monkeypatch) -> None:
    """Workers that read a set side by side all ask at once (#488)."""
    seen: list[str] = []
    lock = threading.Lock()
    real = Detector.from_text.__func__

    def slow(cls, path: Path, text: str) -> Detector:
        with lock:
            seen.append(path.name)
        # Long enough for every other worker to arrive at the same file.
        time.sleep(0.005)
        return real(cls, path, text)

    monkeypatch.setattr(Detector, "from_text", classmethod(slow))
    workers = 8
    start = threading.Barrier(workers, timeout=30)

    def one(_) -> list[list[Detector]]:
        start.wait()
        return [load_detectors(own) for _ in range(3)]

    got = [r for batch in parallel.in_order(range(workers), one, workers) for r in batch]
    check("each file parsed once between them", sorted(seen) == _names(own), sorted(seen))
    monkeypatch.undo()
    expected = _fresh(own)
    check("every call got what the files say", all(r == expected for r in got))
    check("each call its own detectors",
          len({id(d) for r in got for d in r}) == workers * 3 * len(expected))


def test_what_a_caller_changes_reaches_no_other(own: Path) -> None:
    for d in load_detectors(own):
        d.params["planted"] = 1
        d.calibrations.append(Calibration("planted", "top", 1, "self_ms", 1.0))
        d.units["planted"] = "ms"
        d.meanings["planted"] = "planted"
        d.columns["planted"] = "planted"
        d.title = "planted"
        # As a test plants a `@calibrate` line: a new list for the old one.
        d.calibrations = [Calibration("planted", "top", 10, "self_ms", 1.5)]
    check("the next call gets what the files say", load_detectors(own) == _fresh(own))


def test_every_container_of_a_detector_is_each_call_s_own(own: Path) -> None:
    """Shared, a dict or a list would carry one caller's change to the next;
    what they hold is shared, and must not change in place."""
    first, second = load_detectors(own), load_detectors(own)
    for a, b in zip(first, second, strict=True):
        check("a detector of each call's own", a is not b, a.id)
        for f in fields(Detector):
            value = getattr(a, f.name)
            if isinstance(value, (dict, list, set)):
                check(f"{a.id}.{f.name}: a copy of each call's own",
                      value is not getattr(b, f.name))
            items = value.values() if isinstance(value, dict) else value
            if isinstance(value, (dict, list, set, tuple)):
                check(f"{a.id}.{f.name}: what it holds cannot change in place",
                      all(isinstance(x, (int, float, str)) or type(x) is Calibration
                          for x in items), list(items))
    check("a Calibration is frozen", Calibration.__dataclass_params__.frozen)
