#!/usr/bin/env python3
"""`.echolot/out/history.jsonl`, the journal of runs and answers.

What is pinned here: `analyze` appends one line when it writes a scenario's
latest report and none for a look; `hunt --done` appends one with the answer;
the lines come back in the order they were written, keys in a fixed order;
and the reader skips a line it cannot read, says which, and reads the rest.
The `analyze` line against the fixture's report is also a check of
`echolot/selftest.py`, which `doctor` runs.
"""

from __future__ import annotations

import contextlib
import io
import json
import sys
from pathlib import Path

import pytest
import yaml

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from echolot import __version__, fixture, journal, recorder, selftest  # noqa: E402
from echolot.main import main  # noqa: E402
from tests.support import check  # noqa: E402


def run(*argv: str) -> tuple[int, str]:
    said = io.StringIO()
    with recorder.isolated(), contextlib.redirect_stdout(said), contextlib.redirect_stderr(said):
        code = main(list(argv))
    return code, said.getvalue()


@pytest.fixture
def project(tmp_path, monkeypatch):
    """The fixture's config and trace, in a project of their own."""
    (tmp_path / "echolot.yml").write_text(yaml.safe_dump(selftest.FIXTURE_CONFIG),
                                          encoding="utf-8")
    (tmp_path / "fixture.perfetto-trace").write_bytes(fixture.build())
    monkeypatch.chdir(tmp_path)
    return tmp_path


def analyze(*extra: str) -> None:
    code, said = run("analyze", "fixture.perfetto-trace", "-c", "echolot.yml", *extra)
    assert code == 0, said[-600:]


def answer(question: str, conclusion: str) -> None:
    code, said = run("hunt", question)
    assert code == 0, said[-600:]
    code, said = run("hunt", "--done", conclusion)
    assert code == 0, said[-600:]


def test_two_runs_and_two_answers_read_back_in_order(project):
    analyze()
    answer("why is the first screen slow", "StoreRepository.load holds the lock")
    analyze()
    answer("why do frames come late", "the list inflates every row again")
    analyze("--defaults")

    got = journal.read(journal.path(project))
    check("nothing was skipped", got.skipped == [], got.skipped)
    check("four lines, in the order they were written: a look writes none",
          [line["kind"] for line in got.lines] == ["analyze", "hunt", "analyze", "hunt"],
          got.lines)

    first, hunt_one, second, hunt_two = got.lines
    report = json.loads((project / ".echolot/out/report.json").read_text(encoding="utf-8"))
    check("an analyze line holds its keys in one order",
          list(first) == ["kind", "at", "scenario", "version", "runs", "medians"], list(first))
    check("the scenario, the version and the time of the report",
          first["scenario"] == "fixture" and first["version"] == __version__
          and second["at"] == report["generated_at"] and first["runs"] == 1, first)
    check("the headline medians, in one order",
          list(first["medians"]) == ["window_ms", "startup_ms", "frames", "late_frames"]
          and first["medians"]["window_ms"] == report["window"]["duration_ms"] == 1005.0,
          first["medians"])
    check("two runs of one trace measure alike", first["medians"] == second["medians"])

    check("a hunt line holds its keys in one order",
          list(hunt_one) == ["kind", "at", "hunt", "question", "answer"], list(hunt_one))
    check("the investigations' numbers, questions and answers",
          [(h["hunt"], h["question"], h["answer"]) for h in (hunt_one, hunt_two)]
          == [(1, "why is the first screen slow", "StoreRepository.load holds the lock"),
              (2, "why do frames come late", "the list inflates every row again")],
          (hunt_one, hunt_two))
    check("each closed at a time it says", all(h["at"] for h in (hunt_one, hunt_two)))


def test_a_bad_line_is_skipped_and_named_and_the_rest_read(tmp_path):
    file = tmp_path / "history.jsonl"
    check("no journal reads as an empty one", journal.read(file) == ([], []))
    file.write_text("\n".join([
        json.dumps({"kind": "hunt", "hunt": 1}),
        '{"kind": "analyze", "at": "2026-12-',
        "",
        "[1, 2]",
        json.dumps({"kind": "deploy"}),
        json.dumps({"kind": "analyze", "scenario": "coldStart"}),
    ]) + "\n", encoding="utf-8")
    got = journal.read(file)
    check("the lines that read, in order",
          [line.get("hunt") or line.get("scenario") for line in got.lines] == [1, "coldStart"],
          got.lines)
    check("each skipped line is named by its number and why, a blank one not at all",
          [s.split(": skipped: ")[0] for s in got.skipped]
          == ["history.jsonl:2", "history.jsonl:4", "history.jsonl:5"]
          and "not JSON" in got.skipped[0] and "a JSON list" in got.skipped[1]
          and "'deploy'" in got.skipped[2], got.skipped)


def test_a_journal_that_cannot_be_written_is_said_and_the_command_stands(project):
    (project / journal.FILE).mkdir(parents=True)
    code, said = run("analyze", "fixture.perfetto-trace", "-c", "echolot.yml")
    check("analyze still succeeds", code == 0, said[-600:])
    check("and says the journal was not written",
          "[!] " in said and "history.jsonl: not written" in said, said[-600:])
    check("its report is written all the same",
          (project / ".echolot/out/report.json").is_file())
