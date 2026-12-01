#!/usr/bin/env python3
"""`reflect` in a test reads no folder of the machine running it (#1189).

`reflect` reads the run log of the project and of every directory a session's
commands named, by `cd` or by a `-c` config there, and may read that config
(#543, #544). The first session of tests/test_reflect.py named
`-c /tmp/frames.yml`. On a machine where an earlier check had run echolot in
/tmp, `reflect` read /tmp/.echolot/log/runs.jsonl and counted its three lines
as another session's: the test failed there and passed on CI, whose /tmp
starts empty. `reflect_reads_only_the_tests_own` in tests/conftest.py holds
every such folder inside a temporary directory the test run made: pytest's,
or one a self-check made with `tempfile`. The claim is checked both ways: a
log in a folder of the test's own that a session names is read, and a folder
outside fails the test, whether anything is there or not.
"""

from __future__ import annotations

import contextlib
import io
import json
import sys
import tempfile
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from echolot import recorder  # noqa: E402
from echolot.main import main  # noqa: E402
from echolot.reflect import facts  # noqa: E402
from echolot.reflect.model import MAIN, Call, Session  # noqa: E402
from tests.support import check  # noqa: E402

AT = "2026-12-01T10:00:05.000Z"


def _session(cwd: Path | str, command: str) -> Session:
    s = Session(id="s", agent="claude-code", cwd=str(cwd), started="2026-12-01T10:00:00.000Z",
                ended="2026-12-01T10:10:00.000Z")
    s.calls = [Call(id="c", ts=AT, tool="Bash", input={"command": command}, agent=MAIN,
                    command=command)]
    return s


def test_a_log_in_a_folder_of_the_test_s_own_is_read(tmp_path):
    """The shape of the fixture, `-c <dir>/frames.yml` outside the project,
    with the folder in the test's own temporary directory."""
    project, own = tmp_path / "app", tmp_path / "tmp"
    log = own / recorder.LOG_FILE
    log.parent.mkdir(parents=True)
    log.write_text(json.dumps({"ts": "2026-12-01T10:00:06+00:00", "cmd": "analyze",
                               "argv": ["analyze"], "cwd": str(project), "exit": 0,
                               "ms": 900, "session": "s"}) + "\n", encoding="utf-8")
    s = _session(project, f"echolot analyze t.perfetto-trace -c {own}/frames.yml")
    got = facts.run_logs(s, project)
    check("the log of the folder -c named is read", got == [log.resolve()], got)


def test_a_folder_a_self_check_made_with_tempfile_is_its_own():
    """`doctor` runs its checks of `reflect` on a machine with no pytest, in a
    folder `tempfile` makes, outside pytest's temporary directory."""
    with tempfile.TemporaryDirectory() as made:
        log = Path(made) / "app" / recorder.LOG_FILE
        log.parent.mkdir(parents=True)
        log.write_text("{}\n", encoding="utf-8")
        s = _session(Path(made) / "work", f"cd {Path(made) / 'app'} && echolot doctor")
        got = facts.run_logs(s, Path(made) / "work")
        check("its run log is read", got == [log.resolve()], got)


@pytest.mark.parametrize("command", ["echolot analyze t.perfetto-trace -c /tmp/frames.yml",
                                     "cd /tmp && echolot doctor"])
def test_a_folder_outside_fails_the_test_whatever_is_there(tmp_path, command):
    s = _session(tmp_path, command)
    with pytest.raises(pytest.fail.Exception, match="outside") as refused:
        facts.run_logs(s, tmp_path)
    said = str(refused.value)
    check("the refusal names the folder", f"the run log of {Path('/tmp').resolve()}," in said,
          said)


def test_a_session_that_worked_elsewhere_fails_the_test(tmp_path):
    """A line of the run log names the directory it ran in: the session's own
    log is looked for there, and its config by the path it typed."""
    s = _session("/p", "echolot analyze t.perfetto-trace -c echolot.yml")
    with pytest.raises(pytest.fail.Exception, match="the run log of /p,"):
        facts.run_logs(s, tmp_path)
    with pytest.raises(pytest.fail.Exception, match="the config /p/echolot.yml,"):
        facts.session_configs(s, [], tmp_path)


def test_reflect_over_a_transcript_that_names_tmp_fails_the_test(tmp_path, monkeypatch):
    """The whole command, as the first session of tests/test_reflect.py ran it."""
    project, tdir = tmp_path / "app", tmp_path / "transcripts"
    project.mkdir()
    tdir.mkdir()
    cmd = "echolot analyze .echolot/traces/a.perfetto-trace -c /tmp/frames.yml"
    rows = [
        {"type": "user", "timestamp": "2026-12-01T10:00:00.000Z", "cwd": str(project),
         "message": {"role": "user", "content": "analyze it on a config of its own"}},
        {"type": "assistant", "timestamp": AT, "cwd": str(project),
         "message": {"id": "m1", "role": "assistant", "content": [
             {"type": "tool_use", "id": "t1", "name": "Bash", "input": {"command": cmd}}]}},
        {"type": "user", "timestamp": "2026-12-01T10:00:09.000Z", "cwd": str(project),
         "message": {"role": "user", "content": [
             {"type": "tool_result", "tool_use_id": "t1", "content": "# Marker Report"}]}},
    ]
    (tdir / "s1.jsonl").write_text("".join(json.dumps(r) + "\n" for r in rows),
                                   encoding="utf-8")
    monkeypatch.chdir(project)
    with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()), \
            pytest.raises(pytest.fail.Exception, match="outside"):
        main(["reflect", "--last", "--transcripts", str(tdir), "--project", str(project)])
