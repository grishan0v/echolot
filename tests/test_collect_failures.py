"""`collect` at the edges of the runner: a failure's hint, a launcher the device
cannot name, an interrupt, arguments with a `$` or a space in them, and a
trace that goes away before it is copied.
"""

from __future__ import annotations

import json
import os
import shlex
import signal
import subprocess
import sys
import time
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from echolot import recorder, runner  # noqa: E402
from echolot.main import main  # noqa: E402
from tests import support  # noqa: E402
from tests.support import check  # noqa: E402
from tests.test_collect_fake_adb import (  # noqa: E402,F401
    CONFIG,
    GRADLE_CONFIG,
    FakeAdb,
    kind,
    no_adb,
    old_set,
    wrapper,
)

ROOT = Path(__file__).resolve().parent.parent


def test_a_failed_install_is_not_called_no_device() -> None:
    gist = runner.failure_gist(
        1, "", "> com.android.builder.testing.api.DeviceException: "
               "com.android.ddmlib.InstallException: INSTALL_FAILED_UPDATE_INCOMPATIBLE: "
               "Package com.example.app signatures do not match newer version; ignoring!\n")
    check("the install hint, and no device hint before it",
          "the APK did not install" in gist and "no device it could use" not in gist, gist)
    gist = runner.failure_gist(
        1, "", "com.android.builder.testing.api.DeviceException: No online devices found.\n")
    check("a device gradle could not find still is", "no device it could use" in gist, gist)


def test_the_suppress_hint_names_what_the_benchmark_refused() -> None:
    gist = runner.failure_gist(
        1, "java.lang.AssertionError: ERRORS (not suppressed): DEBUGGABLE\n", "")
    check("suppressErrors=DEBUGGABLE", "suppressErrors=DEBUGGABLE to runner.gradle_args" in gist,
          gist)


def test_whitespace_on_stderr_does_not_hide_stdout() -> None:
    check("stdout's line is the cause", runner.failure_lines("hello\n", "\n") == ["hello"])
    check("and the command did print something",
          "printed nothing" not in runner.failure_gist(1, "hello\n", "\n"))


def test_the_system_chooser_is_not_the_launcher(monkeypatch) -> None:
    monkeypatch.setattr(runner, "_run", lambda args, **kw: (
        "priority=0 preferredOrder=0 match=0x108000 specificIndex=-1 isDefault=false\n"
        "android/com.android.internal.app.ResolverActivity\n"))
    with pytest.raises(runner.RunnerError, match="more than one launcher activity"):
        runner.resolve_activity("SERIAL", "com.example.app")
    monkeypatch.setattr(runner, "_run", lambda args, **kw: "com.example.app/.MainActivity\n")
    check("the app's own is taken",
          runner.resolve_activity("SERIAL", "com.example.app") == "com.example.app/.MainActivity")


@pytest.mark.skipif(os.name != "posix", reason="process groups are POSIX")
@pytest.mark.parametrize("how", ["SIGINT to the group", "SIGTERM to echolot", "SIGHUP to echolot"])
def test_an_interrupted_collect_takes_its_command_with_it(tmp_path: Path, how: str) -> None:
    """Ctrl-C reaches the foreground group, which holds echolot alone; an
    agent's harness sends SIGTERM, and a terminal that is closed sends
    SIGHUP. The command used to run on each way.

    Nothing here waits a fixed time (#1116). The signal goes once the command
    says it runs and echolot says it waits on it: a second's sleep for that
    sent it, on a busy machine, to an echolot still importing, which proved
    nothing. And the verdict is read once the command's process group is
    empty: whatever of it survived would have written the marker by then,
    where a sleep of three seconds stood for "it would have by now".

    Echolot says it waits from inside `run_command`'s `try`, where the
    cleanup is. A signal that comes sooner, while `Popen` is still returning
    the command it has started, is the next test's.
    """
    marker, started, ready = tmp_path / "survived.txt", tmp_path / "started", tmp_path / "started.tmp"
    waiting = tmp_path / "waiting"
    # The shell's pid (`$$` in a subshell too), which is its group's: the
    # command runs in a session of its own. The marker is written by a
    # subshell, which outlives a kill of the shell alone, and which says the
    # command runs: it is in the group before the signal is sent, rather than
    # forked while the group is being killed.
    command = (f"(echo $$ > {shlex.quote(str(ready))} && mv {shlex.quote(str(ready))} {shlex.quote(str(started))}; "
               f"sleep 30; echo survived > {shlex.quote(str(marker))})")
    # Ctrl-C as a terminal delivers it (`support.CTRL_C`).
    code = (("import signal, subprocess, sys; sys.path.insert(0, %r)\n"
             + support.CTRL_C + "\n"
             "from echolot import runner\n"
             "real = subprocess.Popen.communicate\n"
             "def waits(self, *args, **kw):\n"
             "    open(%r, 'w').close()\n"
             "    return real(self, *args, **kw)\n"
             "subprocess.Popen.communicate = waits\n"
             "runner.run_command(%r, timeout=600)\n")
            % (str(ROOT), str(waiting), command))
    proc = subprocess.Popen([sys.executable, "-c", code], start_new_session=True)
    until = time.monotonic() + 120
    while not (started.exists() and waiting.exists()) and proc.poll() is None and time.monotonic() < until:
        time.sleep(0.05)
    check("the command started, and echolot waits on it", started.exists() and waiting.exists(), proc.poll())
    group = int(started.read_text(encoding="utf-8"))
    if how.startswith("SIGINT"):
        os.killpg(proc.pid, signal.SIGINT)
    else:
        proc.send_signal(getattr(signal, how.split()[0]))
    code = proc.wait(timeout=120)
    if not how.startswith("SIGINT"):
        check("echolot ended through its cleanup, on the signal's code",
              code == 128 + getattr(signal, how.split()[0]), code)
    until = time.monotonic() + 120
    while time.monotonic() < until:
        try:
            os.killpg(group, 0)
        except ProcessLookupError:
            break
        time.sleep(0.05)
    check("the command did not finish after echolot did", not marker.exists())


@pytest.mark.skipif(os.name != "posix", reason="process groups are POSIX")
@pytest.mark.parametrize(("signum", "thread"), [(signal.SIGINT, False), (signal.SIGTERM, False), (signal.SIGINT, True),
                                               (signal.SIGHUP, False)],
                         ids=["SIGINT", "SIGTERM", "SIGINT with another thread running", "SIGHUP"])
def test_a_signal_while_the_command_starts_takes_it_with_it(tmp_path: Path, signum: int, thread: bool) -> None:
    """The window between the command's fork and `Popen` returning it (#1229).
    A signal there used to leave `run_command` with no process to kill: SIGINT
    raised inside `Popen`, and SIGTERM, whose handler was set only after it,
    ended echolot where it stood, as SIGHUP, which had no handler at all, did
    there and after it. The command ran on each way.

    The signal is sent from inside the window, not timed to it: the forked
    command sends it to echolot before its `exec`, and `Popen` returns only
    once the `exec` has happened. The forked command writes its pid first,
    which is its group's (a session of its own). The verdict is read once
    that group is empty: whatever of it survived would have written the
    marker by then.
    """
    marker, child = tmp_path / "survived.txt", tmp_path / "child"
    # A thread that does nothing: the kernel may hand the signal to it rather
    # than to the main thread, which is where a signal mask, held by one
    # thread only, would not have kept it out of `Popen`.
    other = "threading.Thread(target=time.sleep, args=(600,), daemon=True).start()\n" if thread else ""
    code = (("import os, signal, subprocess, sys, threading, time; sys.path.insert(0, %r)\n"
             + support.CTRL_C + "\n" + other +
             "from echolot import runner\n"
             "parent, real = os.getpid(), subprocess.Popen.__init__\n"
             "def before_exec():\n"
             "    with open(%r, 'w') as f:\n"
             "        f.write(str(os.getpid()))\n"
             "    os.kill(parent, %d)\n"
             "def init(self, *args, **kw):\n"
             "    real(self, *args, preexec_fn=before_exec, **kw)\n"
             "subprocess.Popen.__init__ = init\n"
             "runner.run_command(%r, timeout=600)\n")
            % (str(ROOT), str(child), signum, f"(sleep 10; echo survived > {shlex.quote(str(marker))})"))
    proc = subprocess.Popen([sys.executable, "-c", code], start_new_session=True,
                            stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    _out, err = proc.communicate(timeout=120)
    check("the command was forked, and echolot signalled before its exec", child.exists(), err)
    if signum == signal.SIGINT:
        check("echolot ended on the Ctrl-C", "KeyboardInterrupt" in err, (proc.returncode, err))
    else:
        check("echolot ended on the signal, through its cleanup", proc.returncode == 128 + signum,
              (proc.returncode, err))
    group = int(child.read_text(encoding="utf-8"))
    until = time.monotonic() + 120
    while time.monotonic() < until:
        try:
            os.killpg(group, 0)
        except ProcessLookupError:
            break
        time.sleep(0.05)
    check("the command did not finish after echolot did", not marker.exists())


@pytest.mark.skipif(os.name != "posix", reason="SIGHUP is POSIX")
def test_under_nohup_a_hangup_ends_neither_echolot_nor_its_command() -> None:
    """An ignored SIGHUP stays ignored while the command runs, for echolot
    and for the command, which inherits it: the hangup a run started with
    `nohup` was meant to outlive. The command sends one to echolot, then to
    itself, and says it is still there."""
    code = (("import signal, sys; sys.path.insert(0, %r)\n"
             "signal.signal(signal.SIGHUP, signal.SIG_IGN)\n"
             "from echolot import runner\n"
             "print(runner.run_command('kill -HUP $PPID; kill -HUP $$; echo alive', timeout=60).out, end='')\n"
             "print('ended', signal.getsignal(signal.SIGHUP) == signal.SIG_IGN)\n")
            % str(ROOT))
    proc = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, timeout=120,
                          start_new_session=True)
    check("both outlived the hangup, and it is still ignored after",
          proc.returncode == 0 and proc.stdout == "alive\nended True\n", (proc.returncode, proc.stdout, proc.stderr))


@pytest.mark.usefixtures("no_adb")
def test_gradle_args_reach_gradle_word_for_word(tmp_path, monkeypatch, capsys) -> None:
    project = tmp_path / "project"
    wrapper(project / "app", 'for a in "$@"; do printf "[%s]\\n" "$a"; done > args.txt\n')
    (project / "echolot.yml").write_text(GRADLE_CONFIG + (
        "  gradle_args:\n"
        "    - -Pandroid.testInstrumentationRunnerArguments.class=com.example.Benchmarks$Startup\n"
        "    - -Dorg.gradle.jvmargs=-Xmx4g -XX:+UseParallelGC\n"), encoding="utf-8")
    with recorder.isolated():
        main(["collect", "-c", str(project / "echolot.yml"), "-n", "1"])
    got = (project / "app" / "args.txt").read_text(encoding="utf-8").splitlines()
    check("each element one argument, with nothing expanded", got == [
        "[:benchmark:connectedBenchmarkAndroidTest]",
        "[-Pandroid.testInstrumentationRunnerArguments.class=com.example.Benchmarks$Startup]",
        "[-Dorg.gradle.jvmargs=-Xmx4g -XX:+UseParallelGC]"], got)
    err = capsys.readouterr().err
    check("and the line logged is the line run", "Benchmarks$Startup'" in err, err)


def test_a_trace_that_goes_away_is_skipped(tmp_path: Path, monkeypatch) -> None:
    src = tmp_path / "out"
    src.mkdir()
    for i in range(3):
        (src / f"Bench_iter{i:03d}.perfetto-trace").write_bytes(b"t%d" % i)
    gone = src / "Bench_iter001.perfetto-trace"
    read = Path.read_bytes

    def flaky(self):
        if self == gone:
            raise FileNotFoundError(self)
        return read(self)

    monkeypatch.setattr(Path, "read_bytes", flaky)
    got = runner.harvest(src, 0, tmp_path / "traces", "startup")
    check("the two left are copied, numbered without a hole",
          [p["path"].name for p in got]
          == ["startup_iter000.perfetto-trace", "startup_iter001.perfetto-trace"], got)


# A build that printed a D8 warning long before its test failed, as an SM-A515F
# round did (#521): the warning holds `error: Could`, and came first.
D8_THEN_FAILED = """\
> Task :app:mergeExtDexBenchmark
WARNING: /home/u/.gradle/caches/isoparser-1.9.41.jar: D8: Invalid stack map table at instruction 12, error: Could not assign java.lang.Object to int
w: file:///work/app/src/main/java/Foo.kt:12:5 'bar' is deprecated. Error: none
> Task :benchmark:connectedBenchmarkAndroidTest
com.example.benchmark.StartupBenchmark > startup[SM-A515F - 13] FAILED
        com.example.benchmark.SetupHelper$SetupException: setup failed: HTTP 400
        at com.example.benchmark.SetupHelper.run(SetupHelper.kt:40)
Tests on SM-A515F - 13 failed: There was 1 failure(s).
"""


def test_a_build_warning_is_not_the_cause_of_a_failed_test() -> None:
    gist = runner.failure_gist(1, D8_THEN_FAILED,
                               "FAILURE: Build failed with an exception.\n"
                               "* What went wrong:\n"
                               "Execution failed for task ':benchmark:connectedBenchmarkAndroidTest'.\n")
    check("the gist is what the test threw",
          gist.startswith("com.example.benchmark.SetupHelper$SetupException: setup failed: "
                          "HTTP 400"), gist)
    lines = runner.failure_lines(D8_THEN_FAILED, "")
    check("and the warnings are not among the lines shown",
          not any(ln.startswith(("WARNING", "w: ")) for ln in lines), lines)


def test_a_lowercase_error_still_speaks_when_nothing_was_thrown() -> None:
    gist = runner.failure_gist(1, "", "adb: error: failed to get feature set: no devices\n")
    check("adb's own line", gist.startswith("adb: error: failed to get feature set"), gist)


class _CtrlC(FakeAdb):
    """An adb that is interrupted at the `when`-th call of one kind."""

    def __init__(self, at: str, when: int):
        super().__init__()
        self.at, self.when, self.seen = at, when, 0

    def __call__(self, args, stdin=None, timeout=120) -> str:
        if kind(list(args)) == self.at:
            self.seen += 1
            if self.seen == self.when:
                if self.at == "pull":
                    Path(args[-1]).write_bytes(b"half a trace")
                raise KeyboardInterrupt
        return super().__call__(args, stdin=stdin, timeout=timeout)


def _interrupted(tmp_path: Path, monkeypatch, capsys, at: str, when: int):
    monkeypatch.setattr(runner, "_run", _CtrlC(at, when))
    monkeypatch.delenv("ANDROID_SERIAL", raising=False)
    (tmp_path / "echolot.yml").write_text(CONFIG, encoding="utf-8")
    monkeypatch.chdir(tmp_path)
    with recorder.isolated():
        code = main(["collect"])
    return code, capsys.readouterr().err


def test_an_interrupted_collect_says_how_far_it_got(tmp_path, monkeypatch, capsys) -> None:
    """Ctrl-C during the third repeat ended in thirty lines of traceback (#484)."""
    code, err = _interrupted(tmp_path, monkeypatch, capsys, "start", 3)
    check("exit 130, as a shell says for Ctrl-C", code == 130, err[-600:])
    check("no traceback", "Traceback" not in err and "KeyboardInterrupt" not in err, err)
    check("one line with the count and where the traces are",
          "collect interrupted after 2 of 3 repeats: their 2 traces are kept in "
          ".echolot/traces" in err, err)
    traces = sorted(p.name for p in (tmp_path / ".echolot" / "traces").glob("*.perfetto-trace"))
    check("the two finished traces are kept",
          traces == ["startup_iter000.perfetto-trace", "startup_iter001.perfetto-trace"],
          traces)
    progress = json.loads((tmp_path / runner.PROGRESS_FILE).read_text(encoding="utf-8"))
    check("the progress file is left unfinished, for status to read as interrupted",
          progress.get("finished") is None and progress.get("done") == 2, progress)


def test_half_a_pulled_trace_is_not_kept(tmp_path, monkeypatch, capsys) -> None:
    old = old_set(tmp_path / ".echolot" / "traces")
    code, err = _interrupted(tmp_path, monkeypatch, capsys, "pull", 2)
    check("exit 130", code == 130, err[-600:])
    traces = tmp_path / ".echolot" / "traces"
    check("no trace under the repeat's name, the one before it kept",
          sorted(p.name for p in traces.glob("*.perfetto-trace"))
          == ["startup_iter000.perfetto-trace"], list(traces.iterdir()))
    aside = [d for d in traces.iterdir() if d.is_dir()]
    check("the set before it was moved aside, whole",
          len(aside) == 1 and sorted(p.name for p in aside[0].iterdir()) == old, aside)
    check("and the line says how far it got",
          "collect interrupted after 1 of 3 repeats: its trace is kept in "
          ".echolot/traces" in err, err)


def test_an_interrupt_before_the_first_trace_is_in_leaves_the_set_where_it_was(
        tmp_path, monkeypatch, capsys) -> None:
    """The first trace waits for its check beside the set, and the set before
    moves once the check lets it in (#857): cut short in its copy, it leaves
    .echolot/traces as the round found it."""
    old = old_set(tmp_path / ".echolot" / "traces")
    code, err = _interrupted(tmp_path, monkeypatch, capsys, "pull", 1)
    check("exit 130", code == 130, err[-600:])
    traces = tmp_path / ".echolot" / "traces"
    check("the set is where it was, and nothing beside it",
          sorted(p.name for p in traces.iterdir()) == old, list(traces.iterdir()))
    check("and the line says nothing was kept, and moved nothing",
          "before the first of 3 repeats was recorded: no trace was kept" in err
          and "the set that was there before" not in err, err)
