"""A launch or command round stopped while perfetto records ends the recording.

`perfetto --background` and `--background-wait` detach and print the pid of
the session they leave running. A round that was stopped or failed between
the start and the end of its recording left that session on the phone: it
went on writing `echolot.pftrace` for the rest of `runner.duration_ms`,
after `collect` had exited and listed the file at the size it had then. The
session is ended now, by its pid or, where perfetto printed none, by its
output path, and the file is removed; where neither ends it, the stop line
says so.
"""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from echolot import recorder, runner  # noqa: E402
from echolot.main import main  # noqa: E402
from tests.support import check  # noqa: E402
from tests.test_collect_fake_adb import CONFIG, PACKAGE, FakeAdb  # noqa: E402
from tests.test_leftovers import Phone  # noqa: E402

PID = "4242"


class Recording(Phone):
    """A phone whose perfetto prints the pid of the session it leaves
    running (`pid`, None for one that prints nothing), interrupted at the
    `when`-th call of one kind. `refuse` names the calls, by their first
    word on the phone, that fail the way adb does."""

    def __init__(self, at: str = "start", when: int = 1, pid: str | None = PID,
                 refuse: tuple[str, ...] = ()):
        super().__init__(at, when)
        self.pid, self.refuse = pid, refuse

    def __call__(self, args, stdin=None, timeout=120) -> str:
        args = list(args)
        on_phone = args[4] if args[3:4] == ["shell"] and len(args) > 4 else ""
        if on_phone.split(" ", 1)[0] in self.refuse:
            self.calls.append(args)
            raise runner.RunnerError(" ".join(args) + "\nadb: device offline",
                                     gist=" ".join(args)[:120] + ": adb: device offline")
        said = super().__call__(args, stdin=stdin, timeout=timeout)
        if "perfetto -c" in " ".join(args) and self.pid is not None:
            # What perfetto prints: the lines it logs go to stderr.
            return f"{self.pid}\n"
        return said

    def after(self, what: str) -> list[str]:
        """The calls made on the phone after the first call of kind `what`."""
        texts = [" ".join(c[4:]) for c in self.calls]
        start = next(i for i, c in enumerate(self.calls) if what in " ".join(c))
        return texts[start + 1:]


@pytest.fixture
def quiet(monkeypatch) -> None:
    monkeypatch.delenv("ANDROID_SERIAL", raising=False)


def _round(phone: FakeAdb, monkeypatch, tmp_path: Path, mode: str = "launch") -> None:
    monkeypatch.setattr(runner, "_run", phone)
    section = {"mode": mode, **({"command": "true"} if mode == "command" else {})}
    runner.collect(PACKAGE, tmp_path / "traces", 3, section=section, name="startup",
                   log=lambda m: None)


@pytest.mark.parametrize("mode", ["launch", "command"])
def test_a_round_stopped_while_it_records_ends_the_recording_by_its_pid(
        tmp_path, monkeypatch, quiet, mode) -> None:
    phone = Recording()
    if mode == "command":
        def interrupted(*a, **kw):
            raise KeyboardInterrupt
        monkeypatch.setattr(runner, "run_command", interrupted)
    with pytest.raises(KeyboardInterrupt):
        _round(phone, monkeypatch, tmp_path, mode)
    after = phone.after("perfetto -c")
    check("the session perfetto printed the pid of is sent SIGTERM",
          after[:1] == [f"kill -TERM {PID}"], after)
    check("waited for until it is gone, and then its file is removed",
          after[1:2] and f"kill -0 {PID}" in after[1] and after[2:] == [f"rm -f {runner.DEVICE_TRACE}"],
          after)
    check("nothing of the recording is left on the phone", not phone.on_phone, phone.on_phone)


def test_a_perfetto_that_prints_no_pid_is_ended_by_its_output_path(tmp_path, monkeypatch, quiet) -> None:
    phone = Recording(pid=None)
    with pytest.raises(KeyboardInterrupt):
        _round(phone, monkeypatch, tmp_path)
    after = phone.after("perfetto -c")
    check("SIGTERM to the perfetto that writes echolot's file, and to nothing else",
          after[:1] == [runner.PKILL_RECORDING], after)
    check("waited for by the same path, then the file removed",
          after[1:2] and runner.RECORDING_MATCH in after[1]
          and after[2:] == [f"rm -f {runner.DEVICE_TRACE}"], after)


def test_a_pid_already_gone_falls_back_to_the_path(tmp_path, monkeypatch, quiet) -> None:
    phone = Recording(refuse=("kill",))
    with pytest.raises(KeyboardInterrupt):
        _round(phone, monkeypatch, tmp_path)
    after = phone.after("perfetto -c")
    check("the pid first, then the path", after[:2] == [f"kill -TERM {PID}", runner.PKILL_RECORDING], after)


def test_a_round_that_fails_while_it_records_ends_the_recording_too(tmp_path, monkeypatch, quiet) -> None:
    phone = Recording(at="none")
    phone.fail = "start"
    with pytest.raises(runner.RunnerError, match="start refused"):
        _round(phone, monkeypatch, tmp_path)
    check("the session ended before the error goes on",
          phone.after("am start")[:1] == [f"kill -TERM {PID}"], phone.after("am start"))


def test_a_round_stopped_after_the_recording_ended_ends_nothing(tmp_path, monkeypatch, quiet) -> None:
    phone = Recording(at="pull", when=1)
    with pytest.raises(KeyboardInterrupt):
        _round(phone, monkeypatch, tmp_path)
    check("no kill: perfetto had ended by the pull",
          not any("kill" in c for c in phone.after("perfetto -c")), phone.after("perfetto -c"))
    check("and its whole recording stays on the phone, for the leftovers list",
          phone.on_phone == {runner.DEVICE_TRACE}, phone.on_phone)


def _collect(phone: FakeAdb, tmp_path: Path, monkeypatch, capsys) -> tuple[int, str]:
    monkeypatch.setattr(runner, "_run", phone)
    (tmp_path / "echolot.yml").write_text(CONFIG, encoding="utf-8")
    monkeypatch.chdir(tmp_path)
    with recorder.isolated():
        code = main(["collect"])
    monkeypatch.setattr("echolot.state._alive", lambda pid: False)
    return code, capsys.readouterr().err


def test_collect_stopped_while_it_records_lists_no_recording_on_the_phone(
        tmp_path, monkeypatch, quiet, capsys) -> None:
    code, err = _collect(Recording(when=2), tmp_path, monkeypatch, capsys)
    check("stopped", code == 130, err[-600:])
    check("the stop line says nothing of the phone",
          "collect interrupted after 1 of 3 repeats: its trace is kept in .echolot/traces\n" in err, err)
    check("the recording it ended is not among what the round left; its trace is held to be read",
          runner.DEVICE_TRACE not in err and "Recorded before a round of startup was stopped" in err, err)


def test_a_recording_that_could_not_be_ended_is_said_in_the_stop_line(
        tmp_path, monkeypatch, quiet, capsys) -> None:
    code, err = _collect(Recording(refuse=("kill", "pkill")), tmp_path, monkeypatch, capsys)
    check("stopped", code == 130, err[-600:])
    check("the stop line says the recording may run on, and why",
          "collect interrupted before the first of 3 repeats was recorded: no trace was kept; "
          "the recording on the phone could not be stopped (adb: device offline) "
          "and may run on until its 12 s are up" in err, err)


def test_a_session_that_outlives_sigterm_is_said_too(tmp_path, monkeypatch, quiet, capsys) -> None:
    code, err = _collect(Recording(refuse=("i=0;",)), tmp_path, monkeypatch, capsys)
    check("stopped", code == 130, err[-600:])
    check("the stop line says the session did not end",
          f"the recording on the phone was still running {runner.STOP_WAIT_S} s after it was "
          f"stopped, and may run on until its 12 s are up" in err, err)


def test_said_in_the_log_where_the_round_failed(tmp_path, monkeypatch, quiet) -> None:
    phone = Recording(at="none", refuse=("kill", "pkill"))
    phone.fail = "start"
    said: list[str] = []
    monkeypatch.setattr(runner, "_run", phone)
    with pytest.raises(runner.RunnerError):
        runner.collect(PACKAGE, tmp_path / "traces", 1, section={}, name="startup", log=said.append)
    check("one [!] line before the error",
          any(s.startswith("  [!] the recording on the phone could not be stopped") for s in said), said)


def test_the_pattern_matches_perfettos_command_line_and_not_its_own() -> None:
    import re
    pattern = re.compile(runner.RECORDING_MATCH.strip("'"))
    started = f"perfetto -c - --txt -o {runner.DEVICE_TRACE} --background"
    check("perfetto's", pattern.search(started) is not None, started)
    check("not the shell that runs pkill or the wait",
          pattern.search(f"/system/bin/sh -c {runner.PKILL_RECORDING}") is None
          and pattern.search(f"/system/bin/sh -c {runner._ended(None)}") is None)
    check("the pid perfetto printed, on its last line",
          runner._printed_pid("[1.2] perfetto_cmd.cc:12 Connected\n4242\n") == "4242"
          and runner._printed_pid("") is None and runner._printed_pid(None) is None)
