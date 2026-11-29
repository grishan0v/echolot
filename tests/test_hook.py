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
    conversation's calls (about 5 ms here, against about 110 for the
    interpreter); a hunter's call still answers well under a second."""
    command = hook.COMMAND.format(event="PreToolUse")
    env = {**os.environ, "PATH": f"{Path(sys.executable).parent}{os.pathsep}"
                                 f"{os.environ.get('PATH', '')}"}

    def best(event: dict) -> float:
        took = []
        for _ in range(5):
            started = time.perf_counter()
            subprocess.run(["sh", "-c", command], input=json.dumps(event), capture_output=True,
                           text=True, cwd=project, env=env, timeout=60)
            took.append(time.perf_counter() - started)
        return min(took)

    main_thread = best(fixture.hook_call(project, "Bash", agent_type=None, command="ls"))
    check("the main conversation's call: under 50 ms", main_thread < 0.05, main_thread)
    hunter = best(fixture.hook_call(project, "Bash", command="ls"))
    check("a hunter's call: under a second", hunter < 1.0, hunter)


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
