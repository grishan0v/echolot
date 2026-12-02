"""The install line signs the build where the setup page signs it (#1214).

In launch and command modes `collect` records the build that is on the
phone, and four places name the gradle task that puts a new one there: the
setup page before the first check, the last line of `mark --apply`, the
stop of a `collect` whose build lacks the code's markers, and the report's
warnings about markers the traces and the code disagree on. Where `scan`
reads the measured build as unsigned on this computer (`signingConfig =
null`, outright or in one branch of an `if`), the page gave the task with
the four `-Pandroid.injected.signing.*` arguments that sign it with this
computer's debug key, and the other three gave the task alone. AGP makes no
install task for a build that is not signed, so on such a project gradle
answered the bare task with "ambiguous", naming two other builds' tasks.

All four now take the words from one place (`scan.Install`), and a person
copies the same command from each. `report.json` keeps them as what follows
`./gradlew`; a report written before keeps the task alone, and reads as it
did.

The words beside the arguments said nothing of what they assume. They
sign with the debug key in place of any key the build script signs with,
so where the other branch of the `if` signs with an upload key on this
computer, a phone holding the app signed with that key refuses the build
until the app, and its data, is uninstalled. And they name
`~/.android/debug.keystore`, which only the first debug build on a computer
makes. Every place now says both, in the same words, and the second before
the command, where the key is not there.
"""

from __future__ import annotations

import contextlib
import io
import json
import shlex
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from echolot import project_setup, ready, recorder, runner, scan  # noqa: E402
from echolot import render as render_mod  # noqa: E402
from echolot import report as report_mod  # noqa: E402
from echolot.config import Config  # noqa: E402
from echolot.main import _install_step, _markers_against_code, _planted, main  # noqa: E402
from tests.support import check  # noqa: E402
from tests.test_collect_fake_adb import ACTIVITY as COMPONENT  # noqa: E402
from tests.test_collect_fake_adb import FakeAdb  # noqa: E402
from tests.test_mark_edits import write  # noqa: E402
from tests.test_markers_in_build import answer  # noqa: E402
from tests.test_scan_variant_filters import repo as browser_repo  # noqa: E402

PACKAGE = "com.example.app"
LAUNCH = "project:\n  package: com.example.app\nrunner:\n  mode: launch\n"
ACTIVITY = ("package com.example.app\n\n"
            "class MainActivity : ComponentActivity() {\n"
            "    override fun onCreate(savedInstanceState: Bundle?) {\n"
            "        super.onCreate(savedInstanceState)\n"
            "    }\n"
            "}\n")
PAIR = ('    android.os.Trace.beginSection("{}") // echolot:mark\n'
        "    android.os.Trace.endSection() // echolot:mark\n")
SIGNS = ("the four `-P` arguments sign the build with this computer's debug key, since its build "
         "script may not sign it on this computer; where the script does sign it here, the debug key takes the "
         "place of the script's own key, and a phone that has the app signed with another key refuses the build "
         "(`INSTALL_FAILED_UPDATE_INCOMPATIBLE`) until the app is uninstalled, which deletes its data")

# A release build type that signs with nothing, and a benchmark build type
# the macrobenchmark cannot measure: it is debuggable. The build the config
# measures is then not one to install, and the page named the first build
# `scan.install_tasks` names instead, with nothing of how it signs.
DEBUGGABLE_BENCHMARK = """
plugins { id 'com.android.application' }

android {
    namespace 'com.example.app'
    defaultConfig { applicationId "com.example.app" }
    buildTypes {
        release {
            signingConfig = null
        }
        benchmark {
            initWith release
            debuggable true
            signingConfig signingConfigs.debug
            matchingFallbacks = ['release']
        }
    }
}
"""

# The same release build type, and a benchmark build type that signs with
# the debug key: both install as the package, the benchmark's first.
SIGNED_BENCHMARK = DEBUGGABLE_BENCHMARK.replace("            debuggable true\n", "")


@pytest.fixture(autouse=True)
def debug_key(tmp_path: Path, monkeypatch) -> Path:
    """This computer's debug key, which the four arguments name, in a folder of the test's own."""
    monkeypatch.setenv("ANDROID_USER_HOME", str(tmp_path / "android-home"))
    key = tmp_path / "android-home" / "debug.keystore"
    key.parent.mkdir(parents=True)
    key.write_bytes(b"a keystore")
    return key


def _signed(task: str) -> str:
    """The words the page gives for a build `scan` reads as unsigned."""
    return f"`./gradlew {shlex.join([task, *runner.signing_args()])}`"


def _unsigned_project(root: Path) -> Config:
    """The project shaped after an open-source browser app that the page's
    own test reads (`tests/test_ui_setup.py`): three flavours, the
    benchmark pinned to `internal`, and a release build type that sets
    `signingConfig = null` in one branch of an `if`. The build the config
    measures is `internalRelease`, and `scan` reads it as possibly unsigned.
    With a launcher `mark` can mark."""
    browser_repo(root)
    write(root, "app/src/main/java/com/example/app/MainActivity.kt", ACTIVITY)
    return _config(root)


def _app(root: Path, script: str) -> Config:
    """An app module of one build script, with no flavours and no benchmark module."""
    write(root, "settings.gradle", "include ':app'\n")
    write(root, "build.gradle", "")
    write(root, "app/build.gradle", script)
    write(root, "app/src/main/AndroidManifest.xml",
          '<manifest xmlns:android="http://schemas.android.com/apk/res/android">\n'
          '  <application>\n    <activity android:name=".MainActivity">\n      <intent-filter>\n'
          '        <action android:name="android.intent.action.MAIN" />\n'
          '        <category android:name="android.intent.category.LAUNCHER" />\n'
          "      </intent-filter>\n    </activity>\n  </application>\n</manifest>\n")
    write(root, "app/src/main/java/com/example/app/MainActivity.kt", ACTIVITY)
    return _config(root)


def _config(root: Path) -> Config:
    write(root, "echolot.yml", LAUNCH)
    return Config.load(root / "echolot.yml")


def _page(root: Path, cfg: Config, read: bool = True) -> str:
    """What the setup page says of the install before the first check, from
    its reading of the project, or with none (`read=False`)."""
    facts = scan.describe(root, devices=False) if read else None
    return project_setup._install_words(root, cfg, PACKAGE, facts)


def _run(*argv: str) -> tuple[int, str, str]:
    out, err = io.StringIO(), io.StringIO()
    with recorder.isolated(), contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        code = main(list(argv))
    return code, out.getvalue(), err.getvalue()


def _report(cfg: Config, in_trace: list[str]) -> dict:
    """A report whose traces hold `in_trace`, held against the code, and read back from its json."""
    markers = {"prefix": "AGENTTMP_", "globs": ["AGENTTMP_*"], "rows": [], "absent": [], "in_trace": in_trace}
    rep = report_mod.build("t", {"process": "p", "duration_ms": 1.0}, [], markers=markers)
    _markers_against_code(rep, cfg)
    return json.loads(json.dumps(rep))


# --- a measured build that may come out unsigned --------------------------------------------

def test_the_page_signs_the_build_it_names(tmp_path: Path) -> None:
    cfg = _unsigned_project(tmp_path)
    page = _page(tmp_path, cfg)
    check("why, in scan's words, then the task with the four arguments", page.startswith(
        "It may be built unsigned: buildTypes.release of app/build.gradle sets `signingConfig = null` in one "
        "branch of an `if`, and where that branch is taken `internalRelease` is unsigned and does not install. "
        f"So install it with {_signed(':app:installInternalRelease')} in a terminal: {SIGNS}."), page)


def test_mark_apply_ends_with_the_page_s_command(tmp_path: Path, monkeypatch) -> None:
    cfg = _unsigned_project(tmp_path)
    page = _page(tmp_path, cfg)
    monkeypatch.chdir(tmp_path)
    code, out, _ = _run("mark", "--root", str(tmp_path), "--apply")
    lines = out.strip().splitlines()
    check("exit 0, applied", code == 0 and lines[-2].startswith("applied 1 marker(s)"), out)
    words = _signed(":app:installInternalRelease")
    check("the next step gives the page's words, and says what the arguments do", lines[-1] == (
        f"next: build and install the app with {words} ({SIGNS}), then record with `echolot collect`. In "
        "launch mode `collect` records the build that is on the phone, and that build has none of these "
        "markers."), lines[-1])
    check("the very words the page gives", words in page, page)


def test_collect_stops_with_the_page_s_command(tmp_path: Path, monkeypatch) -> None:
    cfg = _unsigned_project(tmp_path / "app")
    write(tmp_path / "app", "app/src/main/java/com/example/app/App.kt",
          "class App {\n" + PAIR.format("AGENTTMP_a") + "}\n")
    adb = FakeAdb()
    monkeypatch.setattr(runner, "_run", adb)
    monkeypatch.delenv("ANDROID_SERIAL", raising=False)
    adb.script["build"] = [answer()]
    with pytest.raises(runner.RunnerError) as e:
        runner.collect(PACKAGE, tmp_path / "traces", 3, section={"activity": COMPONENT}, name="startup",
                       log=lambda _line: None, planted=_planted(cfg, tmp_path / "app"))
    said = str(e.value)
    words = _signed(":app:installInternalRelease")
    check("the stop names the page's words", f"Build and install the app with {words} ({SIGNS}), then collect "
          "again." in said, said)
    check("the very words the page gives", words in _page(tmp_path / "app", cfg))
    check("nothing recorded", adb.kinds() == ["devices", "installed", "build"], adb.kinds())


def test_the_report_keeps_and_says_the_page_s_command(tmp_path: Path) -> None:
    cfg = _unsigned_project(tmp_path)
    write(tmp_path, "app/src/main/java/com/example/app/App.kt", "class App {\n" + PAIR.format("AGENTTMP_a") + "}\n")
    rep = _report(cfg, ["AGENTTMP_gone"])
    line = shlex.join([":app:installInternalRelease", *runner.signing_args()])
    check("report.json keeps what follows ./gradlew, for both warnings",
          rep["markers"]["unbuilt"]["install"] == [line] and rep["markers"]["removed"]["install"] == [line],
          rep["markers"])
    text = report_mod.to_markdown(rep)
    words = _signed(":app:installInternalRelease")
    check("the markers the traces lack", f"the app on the phone was built before it. Build and install the app "
          f"with {words} ({SIGNS}), then record again." in text, text)
    check("and the ones the code no longer has", "and has none of the changes made to the code since. Build and "
          f"install the app with {words} ({SIGNS}), then record again." in text, text)
    check("the very words the page gives", words in _page(tmp_path, cfg))


# --- the measured build is not one to install -------------------------------------------------

def test_the_build_named_in_its_place_is_signed_where_it_may_be_unsigned(tmp_path: Path) -> None:
    """The variant the config measures is a debuggable benchmark build, and
    the page names the release build in its place: built unsigned, it gets
    the arguments, on the page with a reading of the project and without
    one, and in the CLI's lines alike."""
    cfg = _app(tmp_path, DEBUGGABLE_BENCHMARK)
    facts = scan.describe(tmp_path, devices=False)
    measured = ready.measured(cfg, facts)
    check("the build measured is the debuggable benchmark, not one to install",
          measured["name"] == "benchmark" and not scan.to_install(measured, PACKAGE), measured)
    words = _signed(":app:installRelease")
    for read in (True, False):
        page = _page(tmp_path, cfg, read=read)
        check(f"the page signs the release build ({'its reading' if read else 'no reading'})", page == (
            "It is built unsigned: buildTypes.release of app/build.gradle sets `signingConfig = null`, and an "
            f"unsigned APK does not install. So install it with {words} in a terminal: {SIGNS}."), page)
    check("and the CLI's lines give the same", _install_step(cfg, tmp_path) == (
        f"build and install the app with {words} ({SIGNS})"), _install_step(cfg, tmp_path))


# --- several builds, one of them unsigned ---------------------------------------------------------

def test_of_several_builds_the_unsigned_one_carries_the_arguments(tmp_path: Path) -> None:
    """The benchmark build signs with the debug key and is named alone,
    without the arguments, which would sign it with another key than its
    own; the release build after it, unsigned, carries them."""
    cfg = _app(tmp_path, SIGNED_BENCHMARK)
    release = shlex.join([":app:installRelease", *runner.signing_args()])
    got = [(i.task, i.line) for i in scan.installs(tmp_path, PACKAGE)]
    check("the benchmark's first, as it was; the release build's with the arguments",
          got == [(":app:installBenchmark", ":app:installBenchmark"), (":app:installRelease", release)], got)
    check("said with both, and what the arguments do", _install_step(cfg, tmp_path) == (
        f"build and install the app with `./gradlew :app:installBenchmark` (or `{release}`, whichever is on "
        f"the phone; {SIGNS})"), _install_step(cfg, tmp_path))
    page = _page(tmp_path, cfg)
    check("the page names the benchmark's, as the CLI does first", page == (
        "Run that build from Android Studio once, or install it with `./gradlew :app:installBenchmark` in a "
        "terminal."), page)


# --- the words, wherever the key is ---------------------------------------------------------------

def test_a_key_in_a_folder_with_a_space_is_quoted_alike(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setenv("ANDROID_USER_HOME", str(tmp_path / "Android Home"))
    cfg = _unsigned_project(tmp_path / "app")
    line = shlex.join([":app:installInternalRelease", *runner.signing_args()])
    check("the argument that names the key is quoted",
          f"'-Pandroid.injected.signing.store.file={tmp_path / 'Android Home' / 'debug.keystore'}'" in line, line)
    check("and a shell reads the four back as they are", shlex.split(line)[1:] == runner.signing_args(), line)
    words = f"`./gradlew {line}`"
    check("the page gives it so", words in _page(tmp_path / "app", cfg))
    check("and so does the CLI", words in _install_step(cfg, tmp_path / "app"), _install_step(cfg, tmp_path / "app"))


# --- what the arguments assume ----------------------------------------------------------------------

def test_where_the_other_branch_signs_the_words_say_the_debug_key_takes_its_place(tmp_path: Path) -> None:
    """The release build signs with the upload key where `useUploadSigning`
    is set, and with nothing where it is not. On a computer that has the
    keys the four arguments still sign it with the debug key, and a phone
    holding the app signed with the upload key refuses that build."""
    cfg = _unsigned_project(tmp_path)
    check("the other branch signs with the upload key",
          "signingConfig = signingConfigs.upload" in (tmp_path / "app" / "build.gradle").read_text(encoding="utf-8"))
    takes = ("where the script does sign it here, the debug key takes the place of the script's own key, and a "
             "phone that has the app signed with another key refuses the build (`INSTALL_FAILED_UPDATE_INCOMPATIBLE`) "
             "until the app is uninstalled, which deletes its data")
    words = _signed(":app:installInternalRelease")
    page = _page(tmp_path, cfg)
    check("the page says so after the command", takes in page and page.endswith(f"{words} in a terminal: {SIGNS}."),
          page)
    step = _install_step(cfg, tmp_path)
    check("and the CLI's lines in the same words", step == f"build and install the app with {words} ({SIGNS})", step)


def test_with_no_debug_key_yet_every_place_says_how_to_make_it_first(tmp_path: Path, debug_key: Path) -> None:
    """On a computer where no debug build was ever made, the keystore the
    first argument names is not there: the words say how it gets made,
    before the command on the page and before what the arguments do in the
    CLI's lines, and nothing of it once it is there."""
    cfg = _unsigned_project(tmp_path)
    write(tmp_path, "app/src/main/java/com/example/app/App.kt", "class App {\n" + PAIR.format("AGENTTMP_a") + "}\n")
    debug_key.unlink()
    first = (f"this computer has no debug key yet: `{debug_key}` is not there, and the first debug build makes it, "
             "so build any debug variant once first")
    words = _signed(":app:installInternalRelease")
    page = _page(tmp_path, cfg)
    check("the page, between why and the command", page.endswith(
        f"is unsigned and does not install. T{first[1:]}. So install it with {words} in a terminal: {SIGNS}."), page)
    step = _install_step(cfg, tmp_path)
    check("mark --apply and collect's stop", step == f"build and install the app with {words} ({first}; {SIGNS})",
          step)
    text = report_mod.to_markdown(_report(cfg, ["AGENTTMP_gone"]))
    check("the report", f"Build and install the app with {words} ({first}; {SIGNS}), then record again." in text,
          text)
    debug_key.write_bytes(b"made by a debug build")
    check("once it is there, nothing of it", "no debug key" not in _page(tmp_path, cfg) + _install_step(cfg, tmp_path))


def test_a_line_that_names_no_key_says_nothing_of_one() -> None:
    check("the task alone", scan.no_debug_key(":app:installRelease") is None)
    check("a line a shell cannot read, from a report edited by hand",
          scan.no_debug_key(":app:installRelease '-Pandroid.injected.signing.store.file=/nowhere") is None)


# --- a report written before --------------------------------------------------------------------

def test_a_report_written_before_reads_as_it_did(tmp_path: Path) -> None:
    """Before #1214 `install` held the tasks alone: said as they were, with
    nothing of signing."""
    rep = report_mod.build("t", {"process": "p", "duration_ms": 1.0}, [],
                           markers={"prefix": "AGENTTMP_", "globs": ["AGENTTMP_*"], "rows": [], "absent": [],
                                    "in_trace": ["AGENTTMP_gone"]})
    rep["markers"]["unbuilt"] = {"names": ["AGENTTMP_a"], "files": ["app/src/main/java/A.kt"], "mode": "launch",
                                 "install": [":app:installInternalRelease", ":app:installPlayRelease"]}
    rep["markers"]["removed"] = {"names": ["AGENTTMP_gone"], "mode": "launch",
                                 "install": [":app:installInternalRelease"]}
    text = report_mod.to_markdown(json.loads(json.dumps(rep)))
    check("the markers the traces lack", "Build and install the app with `./gradlew :app:installInternalRelease` "
          "(or `:app:installPlayRelease`, whichever is on the phone), then record again." in text, text)
    check("and the ones the code no longer has", "Build and install the app with `./gradlew "
          ":app:installInternalRelease`, then record again." in text, text)
    check("nothing of signing", "-P" not in text and "debug key" not in text, text)
    check("the same words install_command gives a signed build",
          render_mod.install_command([":app:installInternalRelease"]) == "`./gradlew :app:installInternalRelease`")
