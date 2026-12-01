"""`echolot hook`, run the way Claude Code runs it (#1064).

The self-check (`selftest.py`, the `hook:` checks) holds what the hook
decides, in process. These run the command itself: a fresh interpreter, the
event on stdin, the answer on stdout. That is the part Claude Code sees, and
the part that must never turn into a refusal of every call: a hook that
cannot read its input, an echolot that does not know the command, a run log
written on every tool call.
"""

from __future__ import annotations

import json
import os
import stat
import subprocess
import sys
import time
from pathlib import Path

import pytest

from echolot import fixture, hook
from tests.support import check

ROOT = Path(__file__).resolve().parent.parent


def _run(args: list[str], stdin: str, cwd: Path, env: dict | None = None
         ) -> subprocess.CompletedProcess:
    return subprocess.run([sys.executable, "-m", "echolot", *args], input=stdin,
                          capture_output=True, text=True, cwd=cwd, timeout=60,
                          env={**os.environ, "PYTHONPATH": str(ROOT), **(env or {})})


@pytest.fixture()
def project(tmp_path: Path) -> Path:
    subprocess.run(["git", "init", "-q", str(tmp_path)], check=True)
    return fixture.hook_project(tmp_path)


def test_the_command_denies_in_claude_codes_format_and_exits_zero(project):
    event = fixture.hook_call(project, "Bash", command="jq .window .echolot/out/report.json")
    run = _run(["hook", "PreToolUse"], json.dumps(event), project)
    check("exit 0", run.returncode == 0, run.stderr)
    out = json.loads(run.stdout)["hookSpecificOutput"]
    check("a PreToolUse answer", out["hookEventName"] == "PreToolUse", out)
    check("that denies", out["permissionDecision"] == "deny", out)
    check("with the view that answers the same",
          "echolot report --window --json" in out["permissionDecisionReason"], out)


def test_a_stop_is_blocked_with_a_top_level_decision(project):
    event = fixture.hook_event(project, "SubagentStop")
    subprocess.run([sys.executable, "-m", "echolot", "hunt", "the launch got slower",
                    "--since", "unknown"], cwd=project, capture_output=True, check=True,
                   env={**os.environ, "PYTHONPATH": str(ROOT)})
    run = _run(["hook", "SubagentStop"], json.dumps(event), project)
    answer = json.loads(run.stdout)
    check("block, with the reason the subagent reads next",
          answer.get("decision") == "block" and "verdict.json" in answer.get("reason", ""),
          answer)


@pytest.mark.parametrize("stdin", ["", "{", "[1]", '{"hook_event_name": "PreToolUse"}'])
def test_input_it_cannot_read_is_let_through_silently(project, stdin):
    run = _run(["hook", "PreToolUse"], stdin, project)
    check("exit 0, nothing printed", run.returncode == 0 and run.stdout == "",
          (run.returncode, run.stdout, run.stderr))


def test_words_argparse_would_refuse_never_exit_2(project):
    """argparse exits 2 on a word it does not know, and exit 2 from a
    PreToolUse hook is a refusal of the call."""
    run = _run(["hook", "NoSuchEvent", "--unknown-flag"], "{}", project)
    check("exit 0", run.returncode == 0, (run.returncode, run.stderr))


def test_the_hook_writes_no_line_of_the_run_log(project):
    """It runs on every tool call of the session; a line each would bury the
    runs `reflect` reads."""
    for tool, data in (("Bash", {"command": "ls"}),
                       ("Edit", {"file_path": "lib/src/main/java/Cache.kt"})):
        _run(["hook", "PreToolUse"], json.dumps(fixture.hook_call(project, tool, **data)),
             project)
    check("no runs.jsonl", not (project / ".echolot/log/runs.jsonl").exists(),
          sorted(p.name for p in (project / ".echolot/log").iterdir()))
    refused = (project / ".echolot/log/hooks.jsonl").read_text(encoding="utf-8").splitlines()
    check("the refusal is in the hook's own log", len(refused) == 1
          and json.loads(refused[0])["rule"] == "edits_outside_allowed", refused)


def test_help_is_the_parsers():
    run = _run(["hook", "--help"], "", ROOT)
    check("exit 0 with the events listed",
          run.returncode == 0 and "PreToolUse" in run.stdout and "SubagentStop" in run.stdout,
          run.stdout + run.stderr)


@pytest.mark.skipif(os.name == "nt", reason="the wired command is run by sh here")
def test_a_call_outside_the_hunt_pays_milliseconds(project):
    """Every Edit, Write and Bash call of every session waits on the hook. The
    wired line leaves in sh, before Python starts, for the main
    conversation's calls (about 13 ms here, against about 50 for a bare
    interpreter); a hunter's call costs little more than echolot's own start
    (about 0.34 s here, against 0.25).

    Each is held to a start measured beside it, in turns, so that both are
    paid at the same load. Fixed bars of 50 ms and a second failed on a
    machine running several suites at once, where echolot's start alone took
    two to four seconds and a bare interpreter's ten times its 50 ms (#1116).
    """
    command = hook.COMMAND.format(event="PreToolUse")
    env = {**os.environ, "PATH": f"{Path(sys.executable).parent}{os.pathsep}"
                                 f"{os.environ.get('PATH', '')}"}
    main_call = json.dumps(fixture.hook_call(project, "Bash", agent_type=None, command="ls"))
    hunter_call = json.dumps(fixture.hook_call(project, "Bash", command="ls"))
    runs = {
        "the wired line, a main conversation's call": (["sh", "-c", command], main_call),
        "a bare interpreter": ([sys.executable, "-c", "pass"], ""),
        "the wired line, a hunter's call": (["sh", "-c", command], hunter_call),
        # echolot's start and the hook's, with an event that asks nothing.
        "echolot hook with nothing to answer": (["echolot", "hook", "PreToolUse"], "null"),
    }
    took: dict[str, list[float]] = {name: [] for name in runs}
    for _ in range(5):
        for name, (argv, stdin) in runs.items():
            started = time.perf_counter()
            subprocess.run(argv, input=stdin, capture_output=True, text=True, cwd=project, env=env, timeout=120)
            took[name].append(time.perf_counter() - started)
    best = {name: min(times) for name, times in took.items()}
    check("the main conversation's call: done before a bare interpreter has started",
          best["the wired line, a main conversation's call"] < best["a bare interpreter"], best)
    # Its own work, reading the event and the project's files, at most twice
    # what starting echolot costs: a hook that answered in a second at rest
    # would fail this.
    check("a hunter's call: at most three starts of echolot",
          best["the wired line, a hunter's call"] < 3 * best["echolot hook with nothing to answer"], best)


@pytest.mark.skipif(os.name == "nt", reason="the wired command is run by sh here")
def test_the_wired_command_survives_an_echolot_without_the_command(tmp_path, project):
    """`echolot hook <event>; exit 0`: an echolot from before the command
    prints argparse's refusal and exits 2, and the line still exits 0 with
    nothing on stdout — Claude Code lets the call through."""
    old = tmp_path / "bin"
    old.mkdir()
    stub = old / "echolot"
    stub.write_text("#!/bin/sh\necho \"echolot: error: argument <command>: invalid choice: "
                    "'hook'\" >&2\nexit 2\n", encoding="utf-8")
    stub.chmod(stub.stat().st_mode | stat.S_IEXEC)
    event = json.dumps(fixture.hook_call(project, "Bash", command="cat report.json"))
    command = hook.COMMAND.format(event="PreToolUse")
    run = subprocess.run(["sh", "-c", command], input=event, capture_output=True, text=True,
                         cwd=project, env={**os.environ, "PATH": f"{old}{os.pathsep}/usr/bin:/bin"})
    check("exit 0, nothing on stdout", run.returncode == 0 and run.stdout == "",
          (run.returncode, run.stdout, run.stderr))
    missing = subprocess.run(["sh", "-c", command], input=event, capture_output=True, text=True,
                             cwd=project, env={**os.environ, "PATH": "/usr/bin:/bin"})
    check("and with no echolot at all", missing.returncode == 0 and missing.stdout == "",
          (missing.returncode, missing.stdout, missing.stderr))
