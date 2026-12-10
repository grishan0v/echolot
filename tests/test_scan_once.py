#!/usr/bin/env python3
"""`scan.describe` reads a repository once (#1339).

The budget here is counted, not timed: in one reading each root is walked
once and each build's code read once, whatever the machine. And the reading
says what `describe` says when every walk reads the disk anew.
"""

from __future__ import annotations

import sys
from dataclasses import asdict
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from echolot import domains, scan, selftest  # noqa: E402
from tests.support import check  # noqa: E402


def _counting(monkeypatch, module, name: str) -> list:
    """Each call of `module.name`, by its arguments."""
    calls: list = []
    real = getattr(module, name)

    def counted(*args):
        calls.append(args)
        return real(*args)

    monkeypatch.setattr(module, name, counted)
    return calls


def _repo(tmp_path: Path) -> Path:
    selftest._build_logic_repo(tmp_path)
    return tmp_path


def test_describe_walks_each_root_once_and_reads_each_builds_code_once(tmp_path, monkeypatch) -> None:
    root = _repo(tmp_path)
    walks = _counting(monkeypatch, domains, "_listing")
    reads = _counting(monkeypatch, scan, "_read_build_code")
    scan.describe(root, devices=False)
    check("a walk of each root, once", walks and len(walks) == len(set(walks)), walks)
    check("the build code of each build, once", reads and len(reads) == len(set(reads)), reads)


def test_the_reading_once_says_what_every_walk_anew_said(tmp_path) -> None:
    root = _repo(tmp_path)
    anew = scan._describe(root)          # outside a reading: every walk reads the disk
    once = scan.describe(root, devices=False)
    check("the same facts", asdict(anew) == asdict(once))
    check("the same skeleton", scan.skeleton(anew) == scan.skeleton(once))


def test_outside_a_reading_a_walk_sees_a_file_that_came(tmp_path) -> None:
    (tmp_path / "a").mkdir()
    (tmp_path / "a" / "build.gradle").write_text("")
    check("one script", len(domains.files_named(tmp_path, "build.gradle")) == 1)
    (tmp_path / "b").mkdir()
    (tmp_path / "b" / "build.gradle").write_text("")
    check("two after the second came", len(domains.files_named(tmp_path, "build.gradle")) == 2)


def test_inside_a_reading_the_walk_is_the_first_ones(tmp_path) -> None:
    (tmp_path / "a" / "src").mkdir(parents=True)
    (tmp_path / "a" / "src" / "A.kt").write_text("")
    (tmp_path / "a" / "build.gradle").write_text("")
    with domains.once():
        first = domains.files_named(tmp_path, "build.gradle")
        (tmp_path / "b").mkdir()
        (tmp_path / "b" / "build.gradle").write_text("")
        with domains.once():   # an inner reading is the outer one's
            again = domains.files_named(tmp_path, "build.gradle")
        check("the walk taken once", first == again == [tmp_path / "a" / "build.gradle"], again)
        check("under src, from the same walk",
              domains.source_files(tmp_path, under_src=True) == [tmp_path / "a" / "src" / "A.kt"])
    check("a new reading walks again", len(domains.files_named(tmp_path, "build.gradle")) == 2)


def test_kept_makes_once_in_a_reading_and_every_time_outside() -> None:
    made: list[int] = []

    def make() -> int:
        made.append(1)
        return len(made)

    check("outside: made each time", (domains.kept("k", make), domains.kept("k", make)) == (1, 2))
    with domains.once():
        check("inside: made once", (domains.kept("k", make), domains.kept("k", make)) == (3, 3))


def test_applied_is_kept_by_its_text_and_handed_out_as_a_copy() -> None:
    code = scan.BuildCode(catalog={"libs.plugins.app.flavors": "com.example.flavors"})
    text = "plugins { alias(libs.plugins.app.flavors) }"
    first = scan._applied(text, code)
    first.append("changed by its caller")
    check("the same ids again", scan._applied(text, code) == ["com.example.flavors"], code.applied)
    check("without build code, read anew", scan._applied('plugins { id("com.example.x") }', None)
          == ["com.example.x"])
