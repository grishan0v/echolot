"""The command that builds and installs the measured build, said to the agent
and on the screen before it starts.

An investigation started from the page rebuilds the app and puts it on the
phone each round, and the request said "build and install the app" and
nothing of how. On a project whose release build signs only through the
`-Pandroid.injected.signing.*` properties, one agent lost minutes to a task
that could not sign, and the next gave up measuring. So `project.install`
names the command: setup drafts it from the line every other place names
first (`scan.Install.line`), a person writes their own where the signing is
done elsewhere, and the request and the screen before **Start** name it, or
say that none is known.

An install compiles the app anew, and not always the way the rounds before
it ran: a round recorded after it is not recorded alike with them. The
request says the compile state the report's recordings ran with and the
command that puts it back, and `analyze --hunt` says when a round ran the
app compiled otherwise than the round before it.
"""

from __future__ import annotations

import contextlib
import copy
import io
import shlex
import sys
from pathlib import Path

import pytest
import yaml

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from echolot import dig, project_setup, recorder, runner, scan  # noqa: E402
from echolot import hunt as hunt_mod  # noqa: E402
from echolot import main as main_mod  # noqa: E402
from echolot.config import INSTALL, Config  # noqa: E402
from echolot.main import _install_step  # noqa: E402
from tests.support import check  # noqa: E402
from tests.test_install_signing import DEBUGGABLE_BENCHMARK, _app  # noqa: E402
from tests.test_report_page import known  # noqa: E402
from tests.test_ui_dig import CONFIG, page, press, serving, ticked  # noqa: E402
from tests.test_ui import Adb, Project  # noqa: E402

PACKAGE = "com.example.app"

# One release-like build, signed with the debug key the script names.
SIGNED_RELEASE = """
plugins { id 'com.android.application' }

android {
    namespace 'com.example.app'
    defaultConfig { applicationId "com.example.app" }
    buildTypes {
        release {
            signingConfig signingConfigs.debug
        }
    }
}
"""
# The same, signed with nothing.
UNSIGNED_RELEASE = SIGNED_RELEASE.replace("signingConfig signingConfigs.debug", "signingConfig = null")

OWN = "./gradlew :app:installRelease -Pandroid.injected.signing.store.file=/keys/upload.jks"


@pytest.fixture(autouse=True)
def debug_key(tmp_path: Path, monkeypatch) -> Path:
    """This computer's debug key, in a folder of the test's own."""
    monkeypatch.setenv("ANDROID_USER_HOME", str(tmp_path / "android-home"))
    key = tmp_path / "android-home" / "debug.keystore"
    key.parent.mkdir(parents=True)
    key.write_bytes(b"a keystore")
    return key


@pytest.fixture
def digging(tmp_path: Path, monkeypatch) -> Project:
    """A project an agent can be started in from the page (`test_ui_dig`)."""
    monkeypatch.setenv("ECHOLOT_NO_RECORD", "1")
    Adb(monkeypatch)
    monkeypatch.chdir(tmp_path)
    p = Project(tmp_path).app().config(CONFIG).agents().doctor().traces().report()
    for rel in dig.LAYER:
        (tmp_path / rel).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / rel).write_text("the layer echolot init installs\n", encoding="utf-8")
    return p


def _drafted(root: Path) -> dict:
    drafted = project_setup.draft(scan.describe(root, devices=False))
    check("the page can write the draft", drafted["can"], drafted)
    return drafted["raw"]


# --- the key, drafted -----------------------------------------------------------------------

def test_setup_drafts_the_install_task_of_the_one_release_like_build(tmp_path: Path) -> None:
    _app(tmp_path, SIGNED_RELEASE)
    raw = _drafted(tmp_path)
    check("project.install, the task alone: the build is signed",
          raw["project"].get("install") == "./gradlew :app:installRelease", raw["project"])
    check("the line every other place names first",
          raw["project"]["install"] == "./gradlew " + scan.installs(tmp_path, PACKAGE)[0].line)
    check("the config reads it", Config(raw).value(INSTALL) == "./gradlew :app:installRelease")


def test_setup_drafts_the_signing_arguments_where_scan_reads_the_build_unsigned(tmp_path: Path) -> None:
    _app(tmp_path, UNSIGNED_RELEASE)
    raw = _drafted(tmp_path)
    check("the task with the four arguments that sign it with this computer's debug key",
          raw["project"].get("install") == "./gradlew " + shlex.join([":app:installRelease", *runner.signing_args()]),
          raw["project"])
    text = project_setup.config_text(project_setup.draft(scan.describe(tmp_path, devices=False)))
    check("and the file the page writes reads back the same", yaml.safe_load(text)["project"]["install"]
          == raw["project"]["install"], text)


def test_no_command_is_drafted_where_no_build_installs_as_the_package(tmp_path: Path) -> None:
    """Every build of this app is debuggable: none is one to measure, and no
    command is drafted rather than one for a build that is not measured."""
    _app(tmp_path, DEBUGGABLE_BENCHMARK.replace("signingConfig = null", "debuggable true"))
    lines = scan.skeleton(scan.describe(tmp_path, devices=False))
    check("no install line", not any(line.strip().startswith("install:") for line in lines), lines)


def test_the_cli_names_the_config_s_command_where_it_names_one(tmp_path: Path) -> None:
    """`mark --apply` and `collect`'s stop say the command the agent is told."""
    _app(tmp_path, UNSIGNED_RELEASE)
    cfg = Config({"project": {"package": PACKAGE, "install": OWN}})
    check("the person's own command", _install_step(cfg, tmp_path) == f"build and install the app with `{OWN}`",
          _install_step(cfg, tmp_path))


# --- the screen before the start, and the request ---------------------------------------------

def _with_install(command: str) -> str:
    return CONFIG.replace("\n\nscenario:", f"\n  install: {command}\n\nscenario:", 1)


def _does(consent) -> str:
    return {b.one("h2").text: b.text for b in consent.all("section", "dig-block")}["What it does"]


def test_the_screen_and_the_request_name_the_command(digging) -> None:
    digging.config(_with_install("./gradlew :app:installRelease"))
    site, claude, _ = serving(digging)
    consent = page(press(site, "dig/ask", ticked("main_thread_waits")))
    does = _does(consent)
    check("the screen names it before Start", "It builds and installs the app with ./gradlew :app:installRelease, "
          "the command project.install in echolot.yml names." in does, does)
    press(site, "dig/start", ticked("main_thread_waits"))
    handed = claude.argv[2]
    check("the agent is told the command", "- Build and install the app with `./gradlew :app:installRelease`, "
          "which `project.install` in echolot.yml names" in handed, handed)


def test_with_no_command_the_screen_says_so_before_start(digging) -> None:
    site, claude, _ = serving(digging)
    does = _does(page(press(site, "dig/ask", ticked("main_thread_waits"))))
    check("the screen says no command is known, and what the agent then has to do",
          "echolot.yml names no command that builds and installs the build measured (project.install), so the "
          "agent will have to find out how to install a signed build of this variant first" in does, does)
    press(site, "dig/start", ticked("main_thread_waits"))
    handed = claude.argv[2]
    check("and the agent is told the same", "- Build and install the app: echolot.yml names no command for it "
          "(`project.install`), so find out how a signed build of the variant measured, the one that installs "
          f"as `{PACKAGE}`, is built and installed" in handed, handed)


def test_a_command_the_agent_may_not_run_is_said_to_be_refused(digging) -> None:
    digging.config(_with_install("scripts/install-release.sh"))
    site, claude, _ = serving(digging)
    does = _does(page(press(site, "dig/ask", ticked("main_thread_waits"))))
    check("named, and said to be refused", "with scripts/install-release.sh" in does
          and "That command starts with scripts/install-release.sh, which the agent may not run" in does, does)


def test_in_gradle_mode_the_macrobenchmark_installs_it() -> None:
    build = dig.Build(install=None, gradle=True, package=PACKAGE)
    said = "\n".join(dig.facts(3, None, None, build))
    check("collect builds and installs it", "`echolot collect --hunt 3` builds the app and installs it through "
          "the macrobenchmark's Gradle task" in said, said)
    check("and no compile state to put back: the macrobenchmark compiles it", "cmd package compile" not in said, said)


# --- the compile state ---------------------------------------------------------------------------

def _state(filter_: str, reason: str) -> dict:
    return {"filter": filter_, "reason": reason, "status": "up-to-date", "jit": {"methods": 7, "ms": 9.0}}


def test_the_request_says_how_to_put_the_compile_state_back(digging) -> None:
    data = known()
    data.setdefault("environment", {})["compile"] = _state("verify", "cmdline")
    digging.report(data=data)
    site, claude, _ = serving(digging)
    press(site, "dig/start", ticked("main_thread_waits"))
    handed = claude.argv[2]
    check("the state the report's recordings ran with, and the command that puts it back",
          "the report's recordings ran it compiled `verify` (cmdline)" in handed
          and f"put it back with `adb shell cmd package compile -m verify -f {PACKAGE}`" in handed, handed)
    check("and that analyze says when a round differs",
          "`echolot analyze --hunt 1` says when a round ran the app compiled otherwise than the round before it"
          in handed, handed)


def test_a_profile_s_state_has_no_command_that_puts_it_back() -> None:
    build = dig.Build(install="./gradlew :app:installRelease", package=PACKAGE,
                      compiled=_state("speed-profile", "install-dm"))
    said = "\n".join(dig.facts(2, None, None, build))
    check("said, with no command", "ran it compiled `speed-profile` (install-dm)" in said
          and "cmd package compile -m" not in said and "install every build the way" in said, said)


# --- a round after an install that changed it --------------------------------------------------

ROUNDS = ("project:\n  package: com.example.app\n  process: com.example.app\n"
          "scenario:\n  name: coldStart\n")
LOOSE = ".echolot/traces"


@pytest.fixture
def hunting(tmp_path: Path, monkeypatch, marker_report) -> Path:
    """Investigation #1 open, and an `analyze` that needs no trace_processor:
    every recording reads as the fixture's report, compiled as its first
    word says."""
    (tmp_path / "echolot.yml").write_text(ROUNDS, encoding="utf-8")
    monkeypatch.chdir(tmp_path)
    hunt_mod.open_new(tmp_path, "the start got slower", scenario="coldStart")

    def analyzed(trace, *a, **kw):
        rep = copy.deepcopy(marker_report)
        rep["trace"] = str(trace)
        word = Path(trace).read_bytes().split()[0].decode()
        rep.setdefault("environment", {})["compile"] = (
            _state("verify", "cmdline") if word == "verify" else _state("speed-profile", "install-dm"))
        return rep
    monkeypatch.setattr("echolot.analyze.analyze_trace", analyzed)
    return tmp_path


def _round(root: Path, word: str, tag: str) -> str:
    (root / LOOSE).mkdir(parents=True, exist_ok=True)
    paths = [f"{LOOSE}/coldStart_iter{i:03d}.perfetto-trace" for i in range(3)]
    for i, p in enumerate(paths):
        (root / p).write_bytes(f"{word} {tag} recording {i}".encode())
    err = io.StringIO()
    with recorder.isolated(), contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(err):
        code = main_mod.main(["analyze", *paths, "--hunt", "1"])
    check("analyze files its report", code == 0, err.getvalue()[-600:])
    return err.getvalue()


def test_a_round_compiled_otherwise_than_the_round_before_says_so(hunting: Path) -> None:
    _round(hunting, "verify", "first")
    said = _round(hunting, "profile", "second")
    check("filed as round 2", "[i] filed as round 2" in said, said[-800:])
    check("and it says the compile state moved, and how to put it back",
          "[!] round 2 ran the app compiled `speed-profile` (install-dm), and round 1 `verify` (cmdline)" in said
          and f"`adb shell cmd package compile -m verify -f {PACKAGE}`" in said, said[-800:])


def test_a_round_compiled_alike_says_nothing_of_it(hunting: Path) -> None:
    _round(hunting, "verify", "first")
    said = _round(hunting, "verify", "second")
    check("nothing said of the compile state", "compiled" not in said.split("[i] filed as round 2", 1)[1], said[-800:])
