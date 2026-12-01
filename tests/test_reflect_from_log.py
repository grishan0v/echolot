#!/usr/bin/env python3
"""`echolot reflect` with no agent transcript — the recorder log on its own.

`init` points five clients at this tool and `reflect` read one of them. What
makes the fallback worth having is not that it produces a report; it is that
the report says what it could not look at. A check that returns "clean" over
evidence it never had is worse than one that does not run, and
`trace_opened_directly` — the one rule of the whole design — is exactly that
shape: no evidence found, so everything is fine.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from echolot import recorder  # noqa: E402
from echolot.reflect import from_log  # noqa: E402
from echolot.reflect.model import TOOLS  # noqa: E402
from tests.support import check  # noqa: E402

CONFIG = """\
project:
  package: com.example.app
  process: com.example.app
scenario:
  name: fixture
  start: {name: AppStart}
  end: {name: Screen.firstFrame}
"""


def line(ts: str, cmd: str, argv: list[str], exit_code: int = 0,
         ms: int = 1000, **extra) -> dict:
    return {"ts": ts, "cmd": cmd, "argv": argv, "exit": exit_code,
            "ms": ms, "version": "0.4.0", **extra}


def write_log(project: Path, rows: list[dict]) -> None:
    """The project's run log, each line run in the project, as the recorder
    writes it: `reflect` reads the logs of the directories a line names."""
    log = project / recorder.LOG_FILE
    log.parent.mkdir(parents=True, exist_ok=True)
    log.write_text("".join(json.dumps({"cwd": str(project), **r}) + "\n" for r in rows),
                   encoding="utf-8")


# --- sittings ---------------------------------------------------------------

def test_a_gap_cuts_one_sitting_from_the_next():
    """The log is a stream. What stands in for a session id is the gap."""
    rows = [line("2026-08-19T10:00:00+00:00", "doctor", ["doctor"]),
            line("2026-08-19T10:02:00+00:00", "analyze", ["analyze", "a"]),
            # four hours later: another day's work, not this one
            line("2026-08-19T14:00:00+00:00", "analyze", ["analyze", "b"])]
    got = from_log.sittings(rows)
    check("two sittings out of three runs", len(got) == 2, [len(x) for x in got])
    check("the pair that belongs together stayed together",
          len(got[0]) == 2 and len(got[1]) == 1, [len(x) for x in got])


def test_a_run_that_took_a_while_does_not_start_a_new_sitting():
    """The gap is measured from the end of the last run, not its start.

    `collect -n 5` on a real device is minutes. Measuring from the start would
    cut a sitting in half every time the tool did its slowest job.
    """
    rows = [line("2026-08-19T10:00:00+00:00", "collect", ["collect"],
                 ms=25 * 60 * 1000),
            line("2026-08-19T10:35:00+00:00", "analyze", ["analyze", "a"])]
    check("one sitting", len(from_log.sittings(rows)) == 1)


def test_runs_arrive_in_time_order_however_the_log_was_written():
    rows = [line("2026-08-19T10:05:00+00:00", "analyze", ["analyze"]),
            line("2026-08-19T10:00:00+00:00", "doctor", ["doctor"])]
    got = from_log.sittings(rows)[0]
    check("sorted by time", [r["cmd"] for r in got] == ["doctor", "analyze"],
          [r["cmd"] for r in got])


def test_the_id_is_stable_and_does_not_collide_within_a_day(tmp_path):
    write_log(tmp_path, [
        line("2026-08-19T10:00:00+00:00", "doctor", ["doctor"]),
        line("2026-08-19T18:00:00+00:00", "doctor", ["doctor"]),
    ])
    first = [r.id for r in from_log.list_sessions(tmp_path)]
    second = [r.id for r in from_log.list_sessions(tmp_path)]
    check("stable across reads", first == second, (first, second))
    check("two sittings, two ids", len(set(first)) == 2, first)
    check("and short enough for a filename stem",
          all(len(i) == 12 for i in first), first)


# --- sessions the lines name (#543) ------------------------------------------

A = "aaaa1111-0000-4000-8000-000000000001"
B = "bbbb2222-0000-4000-8000-000000000002"


def _named_rows() -> list[dict]:
    """Two agent sessions in the same minute, one of them back after lunch,
    and a person at a shell between them."""
    return [
        line("2026-08-19T10:00:00+00:00", "doctor", ["doctor"], session=A, agent="claude-code"),
        line("2026-08-19T10:00:05+00:00", "analyze", ["analyze", "a"], session=B, agent="codex"),
        line("2026-08-19T10:00:10+00:00", "status", ["status"]),
        line("2026-08-19T10:00:20+00:00", "analyze", ["analyze", "a"], session=A,
             agent="claude-code"),
        line("2026-08-19T12:30:00+00:00", "analyze", ["analyze", "b"], session=A,
             agent="claude-code"),
        line("2026-08-19T13:30:00+00:00", "status", ["status"]),
    ]


def test_two_sessions_in_the_same_minute_are_two_sessions():
    """Cut by gaps, the minute above was one sitting with the runs of both
    sessions and the person in it. Grouped by the id the lines carry, a
    session that came back after lunch is still one; a line without an id
    is cut by gaps as before."""
    got = from_log.sittings(_named_rows())
    shape = [(g[0].get("session"), [r["cmd"] for r in g]) for g in got]
    check("A whole, B alone, and the two lines without an id by their gap",
          shape == [(A, ["doctor", "analyze", "analyze"]), (B, ["analyze"]),
                    (None, ["status"]), (None, ["status"])], shape)


def test_a_session_is_named_by_its_own_id_and_found_by_it(tmp_path):
    """`--session` takes the id from the transcript, and the listing says
    these rows are sessions."""
    (tmp_path / "echolot.yml").write_text(CONFIG, encoding="utf-8")
    write_log(tmp_path, _named_rows())
    refs = {r.id: r for r in from_log.list_sessions(tmp_path)}
    check("named by the ids the lines carry", {A, B} <= set(refs)
          and refs[A].named and refs[B].named, list(refs))
    session = from_log.read_session(refs[A])
    check("the session's runs, and a note on how they were grouped",
          len(session.calls) == 3 and any("claude-code session" in n for n in session.notes),
          session.notes)
    env = dict(os.environ, ECHOLOT_NO_RECORD="1")
    done = subprocess.run(
        [sys.executable, "-m", "echolot.main", "reflect", "--session", A[:8],
         "--from-log", "--project", str(tmp_path), "-o", str(tmp_path / "out")],
        capture_output=True, text=True, cwd=tmp_path, env=env)
    check("found by the transcript's id", done.returncode == 0, done.stderr[-400:])
    listed = subprocess.run(
        [sys.executable, "-m", "echolot.main", "reflect", "--list", "--all",
         "--from-log", "--project", str(tmp_path)],
        capture_output=True, text=True, cwd=tmp_path, env=env)
    header = listed.stdout.splitlines()[0] if listed.stdout else ""
    check("the listing's rows are sessions", header.startswith("session"), listed.stdout)


# --- the session it produces ------------------------------------------------

def test_the_session_carries_echolot_calls_and_says_it_carries_nothing_else(tmp_path):
    write_log(tmp_path, [
        line("2026-08-19T10:00:00+00:00", "doctor", ["doctor", "-q"]),
        line("2026-08-19T10:01:00+00:00", "analyze",
             ["analyze", "t.perfetto-trace", "-c", "echolot.yml"], ms=4200),
    ])
    ref = from_log.list_sessions(tmp_path)[0]
    session = from_log.read_session(ref)

    check("both runs became calls", len(session.calls) == 2, session.calls)
    check("as shell commands the fact extraction already reads",
          session.calls[0].command == "echolot doctor -q",
          session.calls[0].command)
    check("with the duration the recorder measured",
          session.calls[1].duration_s == 4.2, session.calls[1].duration_s)
    check("this source does not carry the agent's own tools",
          not session.shows(TOOLS), session.carries)
    check("and says so in as many words", session.notes, session.notes)


def test_a_non_zero_exit_survives_into_the_session(tmp_path):
    """The reason the recorder exists: a transcript loses this behind `| tail`."""
    write_log(tmp_path, [line("2026-08-19T10:00:00+00:00", "analyze",
                              ["analyze", "gone.perfetto-trace"], exit_code=2)])
    session = from_log.read_session(from_log.list_sessions(tmp_path)[0])
    check("the call is marked failed", session.calls[0].is_error, session.calls[0])
    check("with the exit code where the fact extraction looks for it",
          "Exit code 2" in session.calls[0].output_head,
          session.calls[0].output_head)


def test_a_sitting_of_nothing_but_reflect_is_not_worth_a_report(tmp_path):
    write_log(tmp_path, [line("2026-08-19T10:00:00+00:00", "reflect", ["reflect"])])
    session = from_log.read_session(from_log.list_sessions(tmp_path)[0])
    check("skipped", not from_log.involves_echolot(session))


# --- the part that matters: what it refuses to claim -------------------------

@pytest.fixture
def report_without_a_transcript(tmp_path):
    """A real `reflect` run in a project that has a log and no transcript."""
    (tmp_path / "echolot.yml").write_text(CONFIG, encoding="utf-8")
    write_log(tmp_path, [
        line("2026-08-19T10:00:00+00:00", "doctor", ["doctor", "-q"]),
        line("2026-08-19T10:01:00+00:00", "analyze",
             ["analyze", "a", "-c", "echolot.yml"]),
        line("2026-08-19T10:02:00+00:00", "analyze",
             ["analyze", "b", "-c", "echolot.yml"], exit_code=1),
    ])
    # --full: a pipe gets the summary, and these cases read the report (#492).
    done = subprocess.run(
        [sys.executable, "-m", "echolot.main", "reflect", "--last", "--full",
         "--project", str(tmp_path)],
        capture_output=True, text=True, cwd=tmp_path,
        env=dict(os.environ, ECHOLOT_NO_RECORD="1"))
    check("reflect exits 0 with no transcript anywhere",
          done.returncode == 0, done.stderr[-400:])
    check("and says which source it fell back to",
          "runs.jsonl" in done.stderr, done.stderr[-200:])
    written = list((tmp_path / ".echolot" / "reflect").glob("*.json"))
    check("one report", len(written) == 1, written)
    return json.loads(written[0].read_text(encoding="utf-8")), done.stdout


def test_the_one_rule_is_unchecked_not_kept(report_without_a_transcript):
    """The failure this whole mechanism exists to prevent.

    `trace_opened_directly` returns "the trace was never opened directly" when
    it finds no evidence. On a source that cannot hold that evidence, that is a
    green tick over a question nobody asked — about the one rule the design
    rests on.
    """
    report, text = report_without_a_transcript
    skipped = report["summary"]["skipped_ids"]
    check("it is listed as not checked", "trace_opened_directly" in skipped, skipped)

    passed = [x["id"] for x in report["signals"] if x["severity"] == "ok"]
    check("and never as a check that passed",
          "trace_opened_directly" not in passed, passed)
    check("the markdown says the same",
          "## Not checked" in text and "`trace_opened_directly`" in text,
          text[:400])


def test_the_checks_that_need_only_echolot_calls_still_run(report_without_a_transcript):
    report, _ = report_without_a_transcript
    ran = {x["id"] for x in report["signals"] if x["severity"] != "skip"}
    check("doctor before analyze was checked", "doctor_first" in ran, ran)
    check("and the failed run was found",
          "echolot_failures" in report["summary"]["warn_ids"],
          report["summary"])


def test_the_report_leads_with_what_it_could_not_see(report_without_a_transcript):
    """Read the other way round, a short report looks like a clean one."""
    _, text = report_without_a_transcript
    check("the caveat is above the findings",
          text.index("no agent transcript was used") < text.index("## Signals"),
          text[:600])


def test_from_log_can_be_asked_for_where_a_transcript_exists(tmp_path):
    """`--from-log` is how the two reports get compared against each other.

    So it has to win over a transcript that is there. A Claude Code session
    for the project is planted under a home of the test's own; without the
    flag the report is read from it, and with the flag from the run log
    (#277).
    """
    from tests.test_reflect import build

    project = tmp_path.resolve() / "proj"
    project.mkdir()
    (project / "echolot.yml").write_text(CONFIG, encoding="utf-8")
    write_log(project, [
        line("2026-08-19T10:00:00+00:00", "analyze", ["analyze", "a"])])
    home = tmp_path / "home"
    build(home / ".claude" / "projects", project)
    env = dict(os.environ, HOME=str(home), CODEX_HOME=str(home / ".codex"),
               ECHOLOT_NO_RECORD="1")
    note = "no agent transcript was used"

    def reflect(*flags):
        return subprocess.run(
            [sys.executable, "-m", "echolot.main", "reflect", "--last", "--full", *flags,
             "--project", str(project)],
            capture_output=True, text=True, cwd=project, env=env)

    plain = reflect()
    check("without the flag the transcript is read",
          plain.returncode == 0 and note not in plain.stdout,
          plain.stdout[-400:] + plain.stderr[-300:])
    done = reflect("--from-log")
    check("exits 0", done.returncode == 0, done.stderr[-300:])
    check("and the report comes from the run log", note in done.stdout,
          done.stdout[-400:])
    check("and does not announce a fallback it was asked for",
          "no agent transcript for this project" not in done.stderr, done.stderr)


def test_a_project_with_neither_source_says_so(tmp_path):
    done = subprocess.run(
        [sys.executable, "-m", "echolot.main", "reflect", "--last",
         "--project", str(tmp_path)],
        capture_output=True, text=True, cwd=tmp_path,
        env=dict(os.environ, ECHOLOT_NO_RECORD="1"))
    check("refused", done.returncode == 2, f"exit {done.returncode}")
    named_both = ("no Claude Code transcripts" in done.stderr
                  and "no run log" in done.stderr)
    check("naming both places it looked", named_both, done.stderr[-300:])


def test_a_session_id_against_the_log_is_told_why_it_cannot_match(tmp_path):
    """The failure the first live run of `reflect` walked into.

    `reflect --session 98b32f6a --from-log` answered "no session starting with
    '98b32f6a'". True, and it sends the reader to check the id they copied
    correctly. The actual answer is that the log holds no session ids at all —
    it is cut into sittings by the gaps between runs, each named by a hash of
    its own — so no spelling of an agent's id could ever have matched.
    """
    (tmp_path / "echolot.yml").write_text(CONFIG, encoding="utf-8")
    write_log(tmp_path, [
        line("2026-08-19T10:00:00+00:00", "analyze", ["analyze", "a"])])
    done = subprocess.run(
        [sys.executable, "-m", "echolot.main", "reflect", "--session",
         "98b32f6a", "--from-log", "--project", str(tmp_path)],
        capture_output=True, text=True, cwd=tmp_path,
        env=dict(os.environ, ECHOLOT_NO_RECORD="1"))

    check("still refused", done.returncode == 2, f"exit {done.returncode}")
    check("it names the unit the log actually has",
          "sitting" in done.stderr, done.stderr)
    check("says why an id from elsewhere cannot match",
          "None of its lines carries a session id" in done.stderr, done.stderr)
    check("and hands over the command that lists them",
          "--from-log --list" in done.stderr, done.stderr)


def test_the_listing_names_its_rows_by_what_they_are(tmp_path):
    """Where the message above sends the reader.

    Telling somebody an id did not name a sitting and then heading the
    listing `session` is how the misunderstanding survives being corrected.
    """
    (tmp_path / "echolot.yml").write_text(CONFIG, encoding="utf-8")
    write_log(tmp_path, [
        line("2026-08-19T10:00:00+00:00", "analyze", ["analyze", "a"])])
    done = subprocess.run(
        [sys.executable, "-m", "echolot.main", "reflect", "--list",
         "--from-log", "--project", str(tmp_path)],
        capture_output=True, text=True, cwd=tmp_path,
        env=dict(os.environ, ECHOLOT_NO_RECORD="1"))

    header = done.stdout.splitlines()[0] if done.stdout else ""
    check("the log's rows are sittings", header.startswith("sitting"), header)


# --- a session that was building the tool, not using it ----------------------

ECHOLOT_PYPROJECT = """\
[project]
name = "echolot"
version = "0.6.0"
"""


def _reflect(project: Path) -> dict:
    """The report as JSON, from whatever this project has."""
    subprocess.run(
        [sys.executable, "-m", "echolot.main", "reflect", "--last", "--from-log",
         "--project", str(project), "--out", str(project / "out")],
        capture_output=True, text=True, cwd=project,
        env=dict(os.environ, ECHOLOT_NO_RECORD="1"))
    written = sorted((project / "out").glob("*.json"))
    return json.loads(written[-1].read_text(encoding="utf-8"))


def test_the_report_says_when_the_session_was_building_the_tool(tmp_path):
    """The condition, on its own. What it then holds back is checked against a
    transcript in test_reflect.py — from a log every protocol signal is
    already skipped for want of a source, so this file cannot tell the two
    reasons apart."""
    (tmp_path / "pyproject.toml").write_text(ECHOLOT_PYPROJECT, encoding="utf-8")
    write_log(tmp_path, [
        line("2026-08-19T10:00:00+00:00", "doctor", ["doctor"]),
        line("2026-08-19T10:01:00+00:00", "explain", ["explain", "io_wait"])])

    got = _reflect(tmp_path)["context"]["building"]
    check("the session is named as a build", got, got)
    check("with what it actually ran", got["subcommands"] == ["doctor", "explain"],
          got)


def test_friction_still_counts_while_building(tmp_path):
    """Held back is not switched off. A tool that fails under its own author
    is exactly as broken as one that fails under a user, and those signals are
    the reason to read the report at all."""
    (tmp_path / "pyproject.toml").write_text(ECHOLOT_PYPROJECT, encoding="utf-8")
    write_log(tmp_path, [
        line("2026-08-19T10:00:00+00:00", "analyze", ["analyze", "t"], exit_code=2),
        line("2026-08-19T10:00:10+00:00", "analyze", ["analyze", "t"], exit_code=0)])

    report = _reflect(tmp_path)
    fired = {s["id"] for s in report["signals"] if s["severity"] != "skip"}
    check("a failing call is still reported", "echolot_failures" in fired, fired)
    check("and so is the retry after it", "retries" in fired, fired)


def test_a_real_hunt_inside_the_checkout_gets_the_ordinary_report(tmp_path):
    """Somebody dogfooding a hunt from inside the source tree is using the
    tool, whatever directory they are standing in — so the protocol applies
    and the checks come back."""
    (tmp_path / "pyproject.toml").write_text(ECHOLOT_PYPROJECT, encoding="utf-8")
    write_log(tmp_path, [
        line("2026-08-19T10:00:00+00:00", "collect", ["collect"]),
        line("2026-08-19T10:01:00+00:00", "analyze", ["analyze", "t"])])

    report = _reflect(tmp_path)
    check("not called a build", not report["context"]["building"],
          report["context"])


def test_somebody_elses_project_is_never_mistaken_for_the_checkout(tmp_path):
    """The condition is the tool's own package name in its own build file, so
    a project that merely has a pyproject.toml is not it."""
    (tmp_path / "pyproject.toml").write_text(
        '[project]\nname = "their-app"\n', encoding="utf-8")
    write_log(tmp_path, [
        line("2026-08-19T10:00:00+00:00", "doctor", ["doctor"])])

    check("their project is their project",
          not _reflect(tmp_path)["context"]["building"])


def test_a_report_that_was_not_the_scenario_is_seen_from_the_log_alone(tmp_path):
    """`report_not_the_scenario` reads echolot's own lines and nothing else,
    and does not claim to know what reached the agent (#545)."""
    from echolot.reflect import facts as facts_mod
    from echolot.reflect import signals as signals_mod
    write_log(tmp_path, [line("2026-08-19T10:00:00+00:00", "analyze", ["analyze", "a"],
                              facts={"end_anchor_matches": 0, "drawn": 210})])
    runs = recorder.read(tmp_path / recorder.LOG_FILE)
    session = from_log.read_session(from_log.list_sessions(tmp_path)[0])
    sigs = {s.id: s for s in signals_mod.run(session, facts_mod.gather(session, None, runs), None)}
    x = sigs.get("report_not_the_scenario")
    check("checked, and raised", x is not None and x.severity == "warn", x)
    check("what the agent saw is not in this source",
          x is not None and x.rows[0]["seen"] == "not in this source", x and x.rows)
