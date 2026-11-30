"""A gradle round whose APK did not install on the phone.

On a project whose release build type sets `signingConfig = null` where its
keys are not, the connected test task built an unsigned APK, the phone
refused it with `INSTALL_PARSE_FAILED_NO_CERTIFICATES`, no test ran, and the
task still ended with BUILD SUCCESSFUL. `collect` dropped what a command that
ended well printed and said that no new traces appeared, naming three causes,
none of them this one. On a failing exit the known failures did not know the
code, and the hint they had for an install (uninstall the app first) does
nothing for an APK that is not signed.

The output below is the shape the Android Gradle plugin's test engine printed
on an SM-A515F, Android 13, with the paths made neutral.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from echolot import recorder, runner  # noqa: E402
from echolot.main import main  # noqa: E402
from tests.support import check  # noqa: E402
from tests.test_collect_fake_adb import (  # noqa: E402,F401
    GRADLE_CONFIG,
    no_adb,
    old_set,
    wrapper,
)

APK = "/work/app/build/outputs/apk/release/app-release-unsigned.apk"
REFUSED = ("INSTALL_PARSE_FAILED_NO_CERTIFICATES: Failed to collect certificates from "
           "/data/app/vmdl121956005.tmp/base.apk: Attempt to get length of null array")
# What the task printed, in order: the phone cleared first, then the install.
PRINTED = f"""\
> Task :benchmark:connectedBenchmarkAndroidTest
Running tests on devices: SM-A515F - 13
Failed to uninstall package com.example.app. Output: Failure [DELETE_FAILED_INTERNAL_ERROR]
AndroidTestRunner failed on R58M123ABC
java.lang.RuntimeException: Failed to install APK {APK}: Performing Streamed Install
 adb: failed to install {APK}: Failure [{REFUSED}]
\tat com.android.tools.androidtest.testengine.adb.AdbApkInstaller.installApk(AdbApkInstaller.kt:162)
BUILD SUCCESSFUL in 56s
"""


@pytest.fixture
def keystore(tmp_path, monkeypatch) -> Path:
    """This computer's debug key, where the Android tools are told to keep it."""
    home = tmp_path / "android-home"
    monkeypatch.setenv("ANDROID_USER_HOME", str(home))
    return home / "debug.keystore"


# --- what the output says -------------------------------------------------------------------------

def test_the_apk_and_the_phones_reason_are_read_from_the_output() -> None:
    missed = runner.not_installed(PRINTED, "")
    check("the APK by its file's name, and what the phone said", missed == runner.NotInstalled(
        "app-release-unsigned.apk", REFUSED), missed)
    check("on either stream", runner.not_installed("", PRINTED) == missed)


def test_the_ways_an_install_is_said_to_have_failed() -> None:
    ddmlib = ("com.android.builder.testing.api.DeviceException: com.android.ddmlib.InstallException: "
              "INSTALL_FAILED_UPDATE_INCOMPATIBLE: Package com.example.app signatures do not match newer version")
    check("ddmlib's exception, its code on the line",
          runner.not_installed(ddmlib, "") == runner.NotInstalled(
              None, "INSTALL_FAILED_UPDATE_INCOMPATIBLE: Package com.example.app signatures do not match newer version"))
    check("a line with no code is its own reason",
          runner.not_installed(f"Failed to install APK {APK}\n", "")
          == runner.NotInstalled("app-release-unsigned.apk", f"Failed to install APK {APK}"))
    check("the task clearing the phone is no install that failed", runner.not_installed(
        "Failed to uninstall package com.example.app. Output: Failure [DELETE_FAILED_INTERNAL_ERROR]\n"
        "BUILD SUCCESSFUL in 3s\n", "") is None)
    check("nor is a round that said nothing of an install", runner.not_installed("BUILD SUCCESSFUL\n", "") is None)


# --- the fix --------------------------------------------------------------------------------------

def test_the_debug_key_is_where_the_android_tools_keep_it(tmp_path, monkeypatch) -> None:
    monkeypatch.delenv("ANDROID_USER_HOME", raising=False)
    monkeypatch.delenv("ANDROID_SDK_HOME", raising=False)
    monkeypatch.setenv("HOME", str(tmp_path))
    check("in the home folder", runner.debug_keystore() == tmp_path / ".android" / "debug.keystore")
    monkeypatch.setenv("ANDROID_SDK_HOME", str(tmp_path / "sdk-home"))
    check("in .android under ANDROID_SDK_HOME",
          runner.debug_keystore() == tmp_path / "sdk-home" / ".android" / "debug.keystore")
    monkeypatch.setenv("ANDROID_USER_HOME", str(tmp_path / "user-home"))
    check("in ANDROID_USER_HOME itself, which comes first",
          runner.debug_keystore() == tmp_path / "user-home" / "debug.keystore")


def test_the_four_arguments_that_sign_with_it(keystore) -> None:
    check("the key, its password, its alias and the alias's password", runner.signing_args() == [
        f"-Pandroid.injected.signing.store.file={keystore}",
        "-Pandroid.injected.signing.store.password=android",
        "-Pandroid.injected.signing.key.alias=androiddebugkey",
        "-Pandroid.injected.signing.key.password=android"])
    check("a round's arguments that name a key sign it",
          runner.signs({"gradle_args": ["-Pa=b", runner.signing_args()[0]]})
          and not runner.signs({"gradle_args": ["-Pandroid.testInstrumentationRunnerArguments.class=X"]})
          and not runner.signs({}))
    words = runner.sign_words()
    check("a key that is not there yet is made by a debug build",
          "debug key, which the first debug build made on it creates, add these four" in words, words)
    keystore.parent.mkdir(parents=True)
    keystore.write_bytes(b"a key")
    words = runner.sign_words()
    check("one that is there is just named", "creates it" not in words
          and all(f"`{arg}`" in words for arg in runner.signing_args()), words)
    check("in the list the round reads", "in the scenario's own list where it has one (it replaces the shared one)" in words, words)


def test_a_failing_exit_gets_the_signing_hint_not_the_uninstall_one(keystore) -> None:
    gist = runner.failure_gist(1, PRINTED, "FAILURE: Build failed with an exception.\n")
    check("the phone's line leads", "INSTALL_PARSE_FAILED_NO_CERTIFICATES" in gist.split(" → ")[0], gist)
    check("and the fix is to sign it", "the APK is not signed" in gist
          and runner.signing_args()[0] in gist, gist)
    check("uninstalling would do nothing for it", "uninstall the app on the device first" not in gist, gist)
    check("a build signed differently still gets uninstall", "uninstall the app on the device first" in runner.hints(
        "INSTALL_FAILED_UPDATE_INCOMPATIBLE: Package com.example.app signatures do not match")[0])


# --- the round that ended well and wrote nothing ---------------------------------------------------

def test_the_error_names_the_apk_the_reason_and_the_fix(tmp_path, keystore) -> None:
    error = runner.nothing_written(tmp_path, runner.Ran(56.0, PRINTED, ""))
    said = str(error).splitlines()
    check("what happened, and the phone's words", said[0] == (
        "gradle finished, but `app-release-unsigned.apk` did not install on the phone, so the benchmark did not "
        f"run and wrote no trace. The phone said: {REFUSED}"), said)
    check("then the fix, on a line of its own", said[1].startswith("→ the APK is not signed") and len(said) == 2,
          said)
    check("the gist leads with the APK and its code", error.gist.startswith(
        "`app-release-unsigned.apk` did not install: INSTALL_PARSE_FAILED_NO_CERTIFICATES → the APK is not signed"),
        error.gist)
    check("and fits the run log's 800 characters behind `collection error: `, fix and all",
          len("collection error: " + error.gist) <= 800, len(error.gist))
    check("none of the causes that were not it", "no new traces" not in str(error)
          and "really is a macrobenchmark" not in str(error))


def test_without_an_install_that_failed_the_three_things_to_check_stay(tmp_path) -> None:
    error = runner.nothing_written(tmp_path, runner.Ran(9.0, "BUILD SUCCESSFUL in 9s\n", ""))
    check("the sentence it was", str(error).startswith(
        f"gradle finished but no new traces appeared under {tmp_path.resolve()}. Check that the task really is "
        "a macrobenchmark"), str(error))


# The task as gradle runs it: all of the above, then an exit that says it went well.
UNSIGNED_TASK = f"cat <<'EOF'\n{PRINTED}EOF\nexit 0\n"


@pytest.mark.usefixtures("no_adb", "keystore")
def test_collect_says_the_apk_did_not_install(tmp_path, monkeypatch, capsys) -> None:
    project = tmp_path / "project"
    wrapper(project / "app", UNSIGNED_TASK)
    (project / "echolot.yml").write_text(GRADLE_CONFIG, encoding="utf-8")
    baseline = old_set(project / ".echolot" / "traces")
    monkeypatch.chdir(project)

    with recorder.isolated():
        code = main(["collect"])
    err = capsys.readouterr().err
    check("exit 2", code == 2, err[-800:])
    printed = err[err.find("collection error:"):]
    check("the APK and what the phone said", printed.startswith(
        "collection error: gradle finished, but `app-release-unsigned.apk` did not install on the phone")
        and REFUSED in printed, printed)
    check("with every argument of the fix", all(arg in printed for arg in runner.signing_args()), printed)
    check("each line short enough for the page to show it whole",
          all(len(line) <= 1200 for line in printed.splitlines()), printed)
    progress = json.loads((project / runner.PROGRESS_FILE).read_text(encoding="utf-8"))
    check("status names the APK and the fix",
          progress["error"].startswith("`app-release-unsigned.apk` did not install: INSTALL_PARSE_FAILED_NO_CERTIFICATES → ")
          and "the APK is not signed" in progress["error"], progress)
    check("the set before it is where it was",
          sorted(p.name for p in (project / ".echolot" / "traces").iterdir()) == baseline)
