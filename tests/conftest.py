"""Shared fixtures, and the two things every test here needs.

Before this, each test file carried its own collector, its own runner and its
own summary line, and CI ran three of them as three steps with three output
formats. None of that was about echolot; it was about having nowhere else to
put it.
"""

from __future__ import annotations

import os
import re
import subprocess
import sys
from pathlib import Path

import pytest
from hypothesis import settings

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from echolot import recorder, selftest  # noqa: E402
from tests import support  # noqa: E402

# Property-based tests (test_*_hypothesis.py) generate their own input, and a
# generated-but-random input in CI is the one kind of flake this project
# cannot have: the whole premise is that the same input yields the same
# answer, run after run. `derandomize=True` makes hypothesis pick its
# examples from a fixed hash of the test itself rather than from an
# actually-random seed, and `database=None` stops it from remembering
# machine-local failures between runs — so a red run is reproducible from the
# diff alone, on any machine, without a shared example database.
#
# The profile is loaded unconditionally rather than only under CI, which is
# what "everywhere" names: a laptop that explored different examples than the
# runner would report a different answer for the same commit, and finding out
# which examples ran would mean reading a seed out of a log.
#
# What the pin costs is worth writing down next to it. A fixed set of
# examples is a fixed set of blind spots: a property that is false for one
# input in a thousand passes, quietly and repeatably, until a hypothesis
# upgrade reshuffles the choice and turns CI red on a commit that changed
# nothing. That is not a reason to unpin it — it is the reason a test in
# test_*_hypothesis.py either carries `@example` cases for the inputs it
# exists to check or builds that input into every example it draws, so the
# case that matters is never left to the seed.
#
# "Changed nothing" is narrower than it sounds. Hypothesis also draws the
# literals of echolot's own modules (strings, numbers), so a pull request
# that adds one anywhere can move what a test here draws and turn it red on
# every run, with the test and the code it covers untouched (#1053). And the
# same pin draws differently on each hypothesis release: the 3.10 leg stays
# on the last release that installs there while the newest leg moves on.
settings.register_profile("echolot", derandomize=True, database=None,
                           deadline=None, print_blob=True)
settings.load_profile("echolot")


@pytest.fixture(autouse=True)
def no_record(monkeypatch):
    """Tests must not append to whatever run log they happen to run beside."""
    monkeypatch.setenv("ECHOLOT_NO_RECORD", "1")


@pytest.fixture(autouse=True)
def pages_in_english(monkeypatch):
    """A page is drawn in `ECHOLOT_LANG`'s language where nobody chose one
    (#1368): a machine that sets it would turn every page a test reads. A
    test that wants another language sets it, or draws under `i18n.use`."""
    monkeypatch.delenv("ECHOLOT_LANG", raising=False)


@pytest.fixture(autouse=True)
def no_agent_session(monkeypatch):
    """A run-log line names the agent session whose command it is, read off
    the environment (#543). Run from inside an agent, every line a test
    writes would carry that agent's id, and `reflect` would group them by it
    on that machine and by time on CI. A test that wants one sets its own."""
    for var, _host in recorder._SESSION_ENV:
        monkeypatch.delenv(var, raising=False)


@pytest.fixture(autouse=True)
def git_as_a_fresh_machine_has_it(monkeypatch, tmp_path_factory):
    """Every git a test starts, its own or echolot's, reads no config of the
    machine running it (#1114). A global `commit.gpgsign = true` had a commit
    in a temporary repository wait on GPG for a passphrase, and the suite
    hung there; a global hooks path, template directory or ignore file
    reaches a test the same way. Git here has no global or system config, an
    empty XDG_CONFIG_HOME for the ignore file it would look for there, and a
    fixed identity to commit under, so a test commits as `t` on any machine
    and as nobody who runs it. A test that wants a config sets its own.

    The environment can carry config too, at git's `command` scope:
    `GIT_CONFIG_COUNT` with its numbered `GIT_CONFIG_KEY_<n>` and
    `GIT_CONFIG_VALUE_<n>`, and `GIT_CONFIG_PARAMETERS`, which `git -c`
    passes to the git processes it starts. An agent's sandbox sets them for
    every command run in it, so they are the machine's config as well, and
    go the same way."""
    xdg = tmp_path_factory.getbasetemp() / "empty-xdg"
    xdg.mkdir(exist_ok=True)
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", os.devnull)
    monkeypatch.setenv("GIT_CONFIG_NOSYSTEM", "1")
    monkeypatch.setenv("XDG_CONFIG_HOME", str(xdg))
    for var in list(os.environ):
        if (var in ("GIT_CONFIG_COUNT", "GIT_CONFIG_PARAMETERS")
                or re.fullmatch(r"GIT_CONFIG_(KEY|VALUE)_\d+", var)):
            monkeypatch.delenv(var)
    for who in ("AUTHOR", "COMMITTER"):
        monkeypatch.setenv(f"GIT_{who}_NAME", "t")
        monkeypatch.setenv(f"GIT_{who}_EMAIL", "t@example.com")


@pytest.fixture(autouse=True)
def no_cursor_here(monkeypatch, tmp_path_factory):
    """`echolot` and `doctor` look for a copy of the plugin in Cursor's folder
    under the home directory (#399). A test sees an empty home instead,
    whatever the machine running it has installed. HOME itself stays: the
    pinned trace_processor is kept under it."""
    from echolot import plugin
    home = tmp_path_factory.getbasetemp() / "empty-home"
    home.mkdir(exist_ok=True)
    monkeypatch.setattr(plugin, "_home", lambda: home)


@pytest.fixture(autouse=True)
def no_agent_here(monkeypatch):
    """`echolot ui` looks for Claude Code on this computer to start it from a
    report (#449). A test finds none, whatever the machine running it has
    installed: no test ever starts the real client, nor asks it anything. A
    test that wants one hands in a double."""
    from echolot import dig
    monkeypatch.setattr(dig, "_which", lambda name: None)


@pytest.fixture(autouse=True)
def no_shell_asked(monkeypatch):
    """Before Start, the page asks the agent's login shell which `echolot`
    it runs (#704). A test reads no shell of the computer it runs on: the
    shell answers with the page's own `echolot`, and that one with the
    page's version. A test that wants another answer hands in its own."""
    import subprocess

    from echolot import __version__, dig

    def answer(argv, cwd, env):
        said = f"echolot {__version__}\n" if argv[1:] == ["--version"] else f"{dig._AT}{dig.own_bin() / 'echolot'}\n"
        return subprocess.CompletedProcess(argv, 0, stdout=said, stderr="")
    monkeypatch.setattr(dig, "_shell", answer)


@pytest.fixture(autouse=True)
def no_first_look(monkeypatch):
    """`collect` reads its first repeat's trace with trace_processor (#536),
    and a later one whose launch measured no start (#1159).
    The traces a fake adb pulls are a line of text, which says nothing and
    costs a trace_processor start each; a test that wants the look hands in
    its own. A fake that hands over a real trace gets the real look: the
    self-check that a permission dialog stops a launch round does (#810)."""
    from echolot import main
    real = main._scenario_ran

    def text(trace) -> bool:
        try:
            return Path(trace).read_bytes().isascii()
        except OSError:
            return True

    def look(cfg, trace, args=None, kept=False):
        return (None, None) if text(trace) else real(cfg, trace, args, kept)
    monkeypatch.setattr(main, "_scenario_ran", look)
    # The look at a later repeat whose launch measured no start (#1159), the
    # same way.
    crash = main._crashed_in
    monkeypatch.setattr(main, "_crashed_in",
                        lambda cfg, trace, args=None: None if text(trace)
                        else crash(cfg, trace, args))


@pytest.fixture(autouse=True)
def no_phone_here(monkeypatch, tmp_path_factory):
    """No test reaches a real phone. `runner._run` is the door to adb, and a
    call through it to an adb the test did not plant under its own temporary
    directory finds none, as on CI, whatever this machine has attached. Gradle
    mode asks the phone around its task (#524), and its tests used to fake
    nothing: on a laptop with a phone on the cable they read the real one.
    A test that wants a device hands in a fake `_run`."""
    import shutil

    from echolot import runner
    real = runner._run
    planted = tmp_path_factory.getbasetemp().resolve()

    def guarded(args, *rest, **kw):
        if Path(str(args[0])).name == "adb":
            found = shutil.which(str(args[0]))
            if found is None or not Path(found).resolve().is_relative_to(planted):
                raise runner.AdbNotFound("adb not found: a test reaches no real phone")
        return real(args, *rest, **kw)
    monkeypatch.setattr(runner, "_run", guarded)


@pytest.fixture(scope="session", autouse=True)
def reflect_reads_only_the_tests_own(tmp_path_factory):
    """`reflect` reads the run log of the project and of every directory a
    session's commands named, and may read the config they ran with (#543,
    #544). In a test every one of them is inside a temporary directory the
    test run made, pytest's or one a self-check made with `tempfile`, on any
    machine and whether anything is there or not; one outside fails the test
    that named it. A transcript with `-c /tmp/frames.yml` had `reflect` read
    /tmp/.echolot/log/runs.jsonl, which one machine had and CI did not, and
    count its lines as another session's (#1189). Session-scoped: the
    fixtures that run `reflect` once for a whole file are module-scoped, set
    up before any function's."""
    import tempfile

    from echolot.reflect import facts
    made = [tmp_path_factory.getbasetemp().resolve()]
    real_mkdtemp = tempfile.mkdtemp

    def mkdtemp(*args, **kwargs):
        path = real_mkdtemp(*args, **kwargs)
        made.append(Path(os.fsdecode(path)).resolve())
        return path

    def inside(path, what):
        where = Path(path).resolve()
        if not any(where.is_relative_to(own) for own in made):
            pytest.fail(f"reflect would read {what} {where}, outside every temporary "
                        f"directory this test run made, {made[0]} among them: a test "
                        f"names folders under its own tmp_path (#1189)")

    real_dirs, real_configs = facts.log_dirs, facts.session_configs

    def log_dirs(session, project=None):
        found = real_dirs(session, project)
        for d in ([] if project is None else [project]) + found:
            inside(d, "the run log of")
        return found

    def session_configs(session, runs, base=None):
        found = real_configs(session, runs, base)
        for c in found:
            inside(c["path"], "the config")
        return found

    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(tempfile, "mkdtemp", mkdtemp)
        mp.setattr(facts, "log_dirs", log_dirs)
        mp.setattr(facts, "session_configs", session_configs)
        yield


@pytest.fixture(autouse=True)
def no_self_check(request, monkeypatch):
    """`doctor` runs the self-check, and `init` ends in it: a minute of
    trace_processor sessions, which a test of what `init` installs or of what
    a line of `doctor -q` says paid for in full, several times over a run.
    A test gets a stand-in that passes, and hands in its own where the answer
    matters. The real one runs in the tests marked `self_check`, the whole of
    it once, in tests/test_selftest.py; every check also runs there on its
    own (#491)."""
    if request.node.get_closest_marker("self_check"):
        return

    def passes(tp_binary=None):
        return [("a stand-in for the self-check", None)]
    monkeypatch.setattr(selftest, "run", passes)
    monkeypatch.setattr(selftest, "run_full", passes)


@pytest.fixture(autouse=True)
def keep_cwd():
    """Several cases chdir into a temp project, and one of them may fail there.

    The old runners restored the directory in a `finally` around every case,
    because a test that dies mid-chdir takes the rest of the run with it.
    """
    here = Path.cwd()
    yield
    os.chdir(here)


@pytest.fixture(scope="session")
def marker_report():
    """The fixture trace, analysed once for the whole session.

    Building the trace is instant; running every detector over it through
    trace_processor is not, and every check in echolot/selftest.py reads the
    same report. `doctor` pays this once too.
    """
    with recorder.isolated():
        return selftest.build_report()


@pytest.fixture(scope="session")
def sampled_report():
    """The same trace with a callstack sampler behind it, analysed once.

    The default fixture is recorded without one, as the default recording is;
    the cases about sampling read this one.
    """
    with recorder.isolated():
        return selftest.build_report(sampling="arrived")


@pytest.fixture(scope="session")
def demo_report():
    """The demo app's five repeats, analysed and merged once.

    The sample in docs/analysing.md is this report, and the cases about the demo read it
    too: analysing five traces is not instant, and every one of them gets
    the same answer.
    """
    from echolot import demo
    with recorder.isolated():
        return demo.report()


@pytest.fixture(scope="session")
def demo_changed_report():
    """The same five repeats with the demo's one change planted."""
    from echolot import demo
    with recorder.isolated():
        return demo.report(changed=True)


@pytest.fixture(autouse=True)
def signals_only_what_it_started(monkeypatch):
    """A test sends a signal only to a process it started (#1231): one a
    `subprocess.Popen` of its own started, one under it, one it names with
    `support.started_by_this_test`, or a pid past `support.NO_PROCESS`,
    which no process holds. A made-up pid under that, handed to the real
    `os.kill` (`job.run` reaps a `tree` step's group with it when no `kill=`
    stands in), signals whatever process holds it on the machine running
    the suite: another worker, another program. Such a call is not sent, and
    the test fails, naming it.

    A probe (signal 0) asks and sends nothing, and is let through."""
    seen = support.Signals()
    support.current_signals = seen
    real_init = subprocess.Popen.__init__

    def init(self, *args, **kwargs):
        real_init(self, *args, **kwargs)
        seen.started.add(self.pid)

    def guarded(real, group):
        def send(pid, signum):
            if signum != 0 and not seen.ours(-pid if group else pid):
                seen.refuse(real.__name__, pid, signum)
                return None
            return real(pid, signum)
        return send

    monkeypatch.setattr(subprocess.Popen, "__init__", init)
    monkeypatch.setattr(os, "kill", guarded(os.kill, False))
    if hasattr(os, "killpg"):
        monkeypatch.setattr(os, "killpg", guarded(os.killpg, True))
    yield seen
    support.current_signals = None
    if seen.refused:
        pytest.fail("signalled a process this test did not start (#1231): pass `kill=` or a pid past "
                    "`support.NO_PROCESS`\n" + "\n".join(seen.refused), pytrace=False)
