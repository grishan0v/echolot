#!/usr/bin/env python3
"""A release build type that sets its signingConfig only inside an `if` (#1411).

An open-source RSS reader signs its release build only where a property
is passed:

    if (project.hasProperty("STORE_FILE")) {
        signingConfig = signingConfigs.getByName("release")
    }

Without `-PSTORE_FILE` its release variants are unsigned, and AGP makes no
install task for them. `scan` read the block as signed, since it set a
signingConfig and none of them `null`: nothing warned, and the setup page,
`mark --apply` and the drafted `project.install` all gave
`./gradlew :app:installFdroidRelease`, a task gradle does not have.

Such a block is now `set in a branch`: where the branch is not taken the
build type has no signingConfig of its own, and it is signed with what
signs it otherwise, the build type it starts from with `initWith`, or
`defaultConfig`, or, for `debug`, the debug key. Where nothing does, the
build may be unsigned: `scan` says so, naming the condition, and every
install line carries the four arguments that sign it with this computer's
debug key.
"""

from __future__ import annotations

import contextlib
import io
import shlex
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from echolot import project_setup, recorder, runner, scan  # noqa: E402
from echolot.config import Config  # noqa: E402
from echolot.main import _install_step, main  # noqa: E402
from tests.support import check  # noqa: E402
from tests.test_mark_edits import write  # noqa: E402
from tests.test_scan_baseline_profile_signing import MAKERS, _release_signing  # noqa: E402

PACKAGE = "com.nononsenseapps.feeder"
TASK = ":app:installFdroidRelease"
CONDITION = 'project.hasProperty("STORE_FILE")'
ACTIVITY = ("package com.nononsenseapps.feeder\n\n"
            "class MainActivity : ComponentActivity() {\n"
            "    override fun onCreate(savedInstanceState: Bundle?) {\n"
            "        super.onCreate(savedInstanceState)\n"
            "    }\n"
            "}\n")
MANIFEST = ('<manifest xmlns:android="http://schemas.android.com/apk/res/android">\n'
            '  <application>\n    <activity android:name=".MainActivity">\n      <intent-filter>\n'
            '        <action android:name="android.intent.action.MAIN" />\n'
            '        <category android:name="android.intent.category.LAUNCHER" />\n'
            "      </intent-filter>\n    </activity>\n  </application>\n</manifest>\n")

# The reader's app module, as the issue quotes it: a release signingConfig
# that exists, and is set, only with `-PSTORE_FILE`.
RELEASE = """\
        getByName("release") {
            isMinifyEnabled = true
            proguardFiles(getDefaultProguardFile("proguard-android-optimize.txt"), "proguard-rules.pro")
            if (project.hasProperty("STORE_FILE")) {
                signingConfig = signingConfigs.getByName("release")
            }
        }
"""
SCRIPT = """\
plugins {
    id("com.android.application")
    kotlin("android")
}

android {
    namespace = "com.nononsenseapps.feeder"
    defaultConfig {
        applicationId = "com.nononsenseapps.feeder"
DEFAULT    }
    signingConfigs {
        create("shareddebug") {
            storeFile = rootProject.file("shareddebug.keystore")
            storePassword = "android"
            keyAlias = "AndroidDebugKey"
            keyPassword = "android"
        }
        if (project.hasProperty("STORE_FILE")) {
            create("release") {
                storeFile = file(project.property("STORE_FILE") as String)
                storePassword = project.property("STORE_PASSWORD") as String
                keyAlias = project.property("KEY_ALIAS") as String
                keyPassword = project.property("KEY_PASSWORD") as String
            }
        }
    }
    buildTypes {
        getByName("debug") {
            applicationIdSuffix = ".debug"
            signingConfig = signingConfigs.getByName("shareddebug")
        }
RELEASE    }
    flavorDimensions.add("store")
    productFlavors {
        create("fdroid") {
            dimension = "store"
        }
        create("play") {
            dimension = "store"
            applicationIdSuffix = ".play"
        }
    }
}
"""
LAUNCH = f"project:\n  package: {PACKAGE}\nrunner:\n  mode: launch\n"
SAID = ("It may be built unsigned: buildTypes.release of app/build.gradle.kts sets `signingConfig` only inside "
        f"`if ({CONDITION})`, and where that branch is not taken `fdroidRelease` is unsigned and does not install.")


@pytest.fixture(autouse=True)
def debug_key(tmp_path: Path, monkeypatch) -> Path:
    """This computer's debug key, which the four arguments name, in a folder of the test's own."""
    monkeypatch.setenv("ANDROID_USER_HOME", str(tmp_path / "android-home"))
    key = tmp_path / "android-home" / "debug.keystore"
    key.parent.mkdir(parents=True)
    key.write_bytes(b"a keystore")
    return key


def _reader(root: Path, release: str = RELEASE, default: str = "") -> Path:
    write(root, "settings.gradle.kts", 'include(":app")\n')
    write(root, "build.gradle.kts", "")
    write(root, "shareddebug.keystore", "a keystore")
    write(root, "app/build.gradle.kts", SCRIPT.replace("RELEASE", release).replace("DEFAULT", default))
    write(root, "app/src/main/AndroidManifest.xml", MANIFEST)
    write(root, "app/src/main/java/com/nononsenseapps/feeder/MainActivity.kt", ACTIVITY)
    return root


def _line() -> str:
    """The install line that signs the build with this computer's debug key."""
    return shlex.join([TASK, *runner.signing_args()])


def _block(body: str) -> str | None:
    return scan._signing(body)


# --- how a build type's block is read ----------------------------------------------------------

def test_a_signing_config_set_only_inside_an_if_is_set_in_a_branch() -> None:
    signs = 'signingConfig = signingConfigs.getByName("release")'
    for body in (f'if (project.hasProperty("STORE_FILE")) {{\n    {signs}\n}}',
                 f'if (project.hasProperty("STORE_FILE"))\n    {signs}',
                 f'if (project.hasProperty("STORE_FILE")) {signs}',
                 f'if (a) {{\n    if (b) {{\n        {signs}\n    }}\n}}',
                 "if (keys) {\n    signingConfig signingConfigs.release\n}",
                 f"if (a) {{ {signs} }}\nif (b) {{ {signs} }}",
                 f'if (keys) {{\n    ndk {{ abiFilters += "arm64-v8a" }}\n    {signs}\n}}'):
        check(f"set in a branch: {body!r}", _block(body) == "set in a branch", _block(body))


def test_an_else_or_an_assignment_outside_the_if_is_still_set() -> None:
    signs = 'signingConfig = signingConfigs.getByName("release")'
    debug = 'signingConfig = signingConfigs.getByName("debug")'
    for body in (signs,
                 f"if (keys) {{\n    {signs}\n}} else {{\n    {debug}\n}}",
                 f"if (keys)\n    {signs}\nelse\n    {debug}",
                 f"if (keys) {signs} else {debug}",
                 f"{debug}\nif (keys) {{\n    {signs}\n}}",
                 f"when (store) {{\n    \"play\" -> {signs}\n}}",
                 f"apply {{\n    {signs}\n}}",
                 # Only an `if` with no `else` is read as a branch that may not be taken.
                 f"if (ci)\n    isDebuggable = true\nelse\n    {signs}"):
        check(f"set: {body!r}", _block(body) == "set", _block(body))
    check("null in one branch is as it was", _block("if (ci) { signingConfig = null }") == "null in a branch")


def test_the_build_type_names_the_condition_as_written() -> None:
    types = {b["name"]: b for b in scan.build_types_of(f"android {{ buildTypes {{\n{RELEASE}}} }}")}
    check("set in a branch, under its condition",
          types["release"].get("signing") == "set in a branch" and types["release"].get("signing_if") == CONDITION,
          types["release"])
    check("no signingConfig named, as none is where the branch is not taken",
          types["release"].get("signing_config") is None, types["release"])


def test_a_branch_after_a_block_that_signs_leaves_it_signed() -> None:
    """A convention plugin signs `release` before the script runs: where
    the script's branch is not taken, the plugin's signingConfig stands."""
    plugin = ("release", 'signingConfig = signingConfigs.getByName("upload")', "build-logic/Signing.kt", "plugin")
    types = {b["name"]: b for b in scan.build_types_of(f"android {{ buildTypes {{\n{RELEASE}}} }}", coded=[plugin])}
    release = types["release"]
    check("the plugin's, from its file", release.get("signing") == "set" and release.get("signing_config") == "upload"
          and release["set_in"]["signing"] == "build-logic/Signing.kt" and "signing_if" not in release, release)


# --- what scan says, and drafts ----------------------------------------------------------------

def test_scan_says_the_build_may_be_unsigned(tmp_path: Path) -> None:
    facts = scan.describe(_reader(tmp_path), devices=False)
    chosen = scan.preferred(facts.variants)
    check("the build to start from", chosen["name"] == "fdroidRelease", chosen)
    text = scan.render(facts)
    check("the output says so, with the condition", SAID in text, text)
    check("and not that it is signed with `release`", "It is signed with `release`" not in text, text)


def test_the_drafted_install_line_signs_the_build(tmp_path: Path) -> None:
    facts = scan.describe(_reader(tmp_path), devices=False)
    text = "\n".join(scan.skeleton(facts))
    check("project.install carries the four arguments",
          f"  install: \"./gradlew {_line()}\"" in text, text)
    check("and the evidence says why, with the condition",
          "buildTypes.release of app/build.gradle.kts sets signingConfig only inside "
          "if (project.hasProperty('STORE_FILE')): where that branch is not taken, the APK is unsigned and does "
          "not install" in text, text)


def test_the_page_and_mark_apply_give_the_command_that_installs(tmp_path: Path, monkeypatch) -> None:
    root = _reader(tmp_path / "reader")
    write(root, "echolot.yml", LAUNCH)
    cfg = Config.load(root / "echolot.yml")
    words = f"`./gradlew {_line()}`"
    page = project_setup._install_words(root, cfg, PACKAGE, scan.describe(root, devices=False))
    check("the page, before the first check", page.startswith(f"{SAID} So install it with {words} in a terminal: "),
          page)
    check("the CLI's line", _install_step(cfg, root).startswith(f"build and install the app with {words} ("),
          _install_step(cfg, root))
    monkeypatch.chdir(root)
    out = io.StringIO()
    with recorder.isolated(), contextlib.redirect_stdout(out), contextlib.redirect_stderr(io.StringIO()):
        code = main(["mark", "--root", str(root), "--apply"])
    last = out.getvalue().strip().splitlines()[-1]
    check("mark --apply's next line", code == 0 and last.startswith(f"next: build and install the app with {words}"),
          out.getvalue())


def test_a_config_drafted_from_scan_gives_mark_apply_the_same_command(tmp_path: Path) -> None:
    root = _reader(tmp_path / "reader")
    drafted = "\n".join(scan.skeleton(scan.describe(root, devices=False)))
    write(root, "echolot.yml", drafted)
    cfg = Config.load(root / "echolot.yml")
    check("the drafted install", cfg.install == f"./gradlew {_line()}", cfg.install)
    check("mark --apply names it", _install_step(cfg, root) == f"build and install the app with `./gradlew {_line()}`",
          _install_step(cfg, root))


# --- where something else signs it all the same ------------------------------------------------

def test_what_signs_it_where_the_branch_is_not_taken_keeps_it_signed(tmp_path: Path) -> None:
    """A build type that starts from a signed one, or a `defaultConfig`
    that names a signingConfig, is signed where the branch is not taken;
    `debug` is signed with the debug key."""
    starts = RELEASE + ("        create(\"staging\") {\n            initWith(getByName(\"debug\"))\n"
                        "            isDebuggable = false\n"
                        "            if (project.hasProperty(\"STORE_FILE\")) {\n"
                        "                signingConfig = signingConfigs.getByName(\"release\")\n"
                        "            }\n        }\n")
    cases = {"defaultConfig": _reader(tmp_path / "default", default=(
                 '        signingConfig = signingConfigs.getByName("shareddebug")\n')),
             "initWith": _reader(tmp_path / "init", release=starts)}
    for name, root in cases.items():
        facts = scan.describe(root, devices=False)
        variant = next(v for v in facts.variants
                       if v["name"] == ("fdroidRelease" if name == "defaultConfig" else "fdroidStaging"))
        check(f"{name}: nothing says it may be unsigned", scan.unsigned_said(variant, facts) is None,
              scan.unsigned_said(variant, facts))
        check(f"{name}: the bare task", scan.install_of(facts, variant).line == scan.install_task(facts.app, variant),
              scan.install_of(facts, variant).line)
    debug = "if (ci) { signingConfig = signingConfigs.getByName(\"shareddebug\") }"
    root = _reader(tmp_path / "debug")
    script = root / "app/build.gradle.kts"
    script.write_text(script.read_text(encoding="utf-8").replace(
        'signingConfig = signingConfigs.getByName("shareddebug")\n        }', f"{debug}\n        }}", 1),
        encoding="utf-8")
    facts = scan.describe(root, devices=False)
    variant = next(v for v in facts.variants if v["name"] == "fdroidDebug")
    check("debug: signed with the debug key", scan.unsigned_said(variant, facts) is None,
          scan.unsigned_said(variant, facts))


def test_the_benchmark_build_of_such_a_release_says_why_it_is_signed(tmp_path: Path) -> None:
    """androidx.baselineprofile gives `benchmarkRelease` the debug build's
    signingConfig where release has none: it is signed, and the output says
    why, as it does for a release that sets `signingConfig = null`."""
    branch = 'if (project.hasProperty("STORE_FILE")) { signingConfig = signingConfigs.getByName("debug") }'
    for name, make in MAKERS:
        root = _release_signing(make(tmp_path / name), branch)
        facts = scan.describe(root, devices=False)
        lines = {i.task: i.line for i in scan.installs(root, "com.example.app", facts)}
        check(f"{name}: release's line signs it",
              lines[":app:installStoreRelease"] == shlex.join([":app:installStoreRelease", *runner.signing_args()]),
              lines)
        check(f"{name}: the benchmark build's is the bare task",
              lines[":app:installStoreBenchmarkRelease"] == ":app:installStoreBenchmarkRelease", lines)
        text = scan.render(facts)
        check(f"{name}: why it is signed", "that one has none, as buildTypes.release of app/build.gradle.kts may "
              f"(`signingConfig` only inside `if ({CONDITION})`)." in text, text)
