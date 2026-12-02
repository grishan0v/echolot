#!/usr/bin/env python3
"""A build type nothing gives a signingConfig is built unsigned.

AGP gives the debug build type the debug key and no other: a `release` that
names no signingConfig, and that nothing else gives one, comes out
unsigned, and AGP makes no `installRelease` for it. `scan` says so, in the
words of a `signingConfig = null`, and its install line carries the four
arguments that sign it with this computer's debug key.

It says so only once it has read every place that can give the build type
one: `defaultConfig { signingConfig … }`, whose config it then signs with,
`buildTypes.all { }`, the product flavours, the variant API, the scripts
the module applies and the convention plugins it runs. Where any of them
sets a signingConfig in a way not read, nothing is said.
"""

from __future__ import annotations

import shlex
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from echolot import project_setup, runner, scan  # noqa: E402
from tests.support import check  # noqa: E402
from tests.test_scan_baseline_profile_convention import BY_ID  # noqa: E402
from tests.test_scan_baseline_profile_convention import repo as convention_repo  # noqa: E402
from tests.test_scan_keystore import MANIFEST, TASK  # noqa: E402

GROOVY = """
plugins { id 'com.android.application' }

android {
    namespace 'com.example.app'
    defaultConfig {
        applicationId "com.example.app"
        {default}
    }
    {more}
    buildTypes {
        release { minifyEnabled true }
    }
}
{after}
"""

WORDS = ("It is built unsigned: nothing in app/build.gradle or the build code it runs gives buildTypes.release "
         "a signingConfig, and an unsigned APK does not install.")


@pytest.fixture(autouse=True)
def _no_user_gradle(tmp_path_factory: pytest.TempPathFactory, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("GRADLE_USER_HOME", str(tmp_path_factory.mktemp("gradle-home")))


def repo(root: Path, default: str = "", more: str = "", after: str = "",
         extra: dict[str, str] | None = None) -> Path:
    script = GROOVY.replace("{default}", default).replace("{more}", more).replace("{after}", after)
    files = {"settings.gradle": "include ':app'\n", "build.gradle": "", "app/build.gradle": script,
             "app/src/main/AndroidManifest.xml": MANIFEST, **(extra or {})}
    for rel, text in files.items():
        path = root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
    return root


def _install(root: Path, name: str = "release") -> tuple[scan.Facts, scan.Install]:
    facts = scan.describe(root, devices=False)
    variant = next(v for v in facts.variants if v["name"] == name)
    return facts, scan.install_of(facts, variant)


def test_a_release_with_no_signing_config_is_said_unsigned(tmp_path: Path) -> None:
    facts, found = _install(repo(tmp_path))
    check("the words", found.unsigned == WORDS, found.unsigned)
    check("the four arguments", found.line == shlex.join([TASK, *runner.signing_args()]), found.line)
    check("scan's output says it", WORDS in scan.render(facts), scan.render(facts))
    evidence = project_setup.draft(facts)["raw"]["project"].get("_evidence", "")
    check("the draft's evidence", "nothing in app/build.gradle or the build code it runs gives buildTypes.release "
          "a signingConfig: the APK is unsigned and does not install" in evidence, evidence)


def test_a_build_type_of_its_own_and_one_from_debug(tmp_path: Path) -> None:
    root = repo(tmp_path, more="buildTypes {\n        staging { debuggable false }\n"
                               "        qa { initWith debug\n            debuggable false }\n    }")
    check("one of its own is unsigned too", "gives buildTypes.staging a signingConfig"
          in (_install(root, "staging")[1].unsigned or ""), _install(root, "staging")[1])
    check("one from debug signs with the debug key", _install(root, "qa")[1].unsigned is None, _install(root, "qa"))
    check("debug signs", _install(root, "debug")[1].unsigned is None, _install(root, "debug"))


def test_the_default_config_s_signing_config_signs_it(tmp_path: Path) -> None:
    root = repo(tmp_path, "signingConfig signingConfigs.debug")
    check("the debug key: nothing said", _install(root)[1] == scan.Install(TASK), _install(root)[1])
    gone = repo(tmp_path / "gone", "signingConfig signingConfigs.upload",
                "signingConfigs { upload { storeFile file('upload.jks') } }")
    check("its keystore is read", "It is signed with `upload`, whose keystore `app/upload.jks` is not on this "
          "computer" in (_install(gone)[1].unsigned or ""), _install(gone)[1])
    here = repo(tmp_path / "here", "signingConfig signingConfigs.upload",
                "signingConfigs { upload { storeFile file('upload.jks') } }", extra={"app/upload.jks": "k"})
    check("and here, nothing", _install(here)[1] == scan.Install(TASK), _install(here)[1])


@pytest.mark.parametrize("more,after", [
    ("buildTypes.all { signingConfig signingConfigs.debug }", ""),
    ("buildTypes { all { signingConfig signingConfigs.debug } }", ""),
    ("flavorDimensions 'tier'\n    productFlavors { full { dimension 'tier'\n"
     "        signingConfig signingConfigs.debug } }", ""),
    ("", "android.buildTypes.release.signingConfig = android.signingConfigs.debug"),
    ("", "androidComponents { onVariants(selector().all()) { it.signingConfig.setConfig(android.signingConfigs.debug) } }"),
    ("", "apply from: 'https://example.com/signing.gradle'"),
], ids=["buildTypes.all", "all in buildTypes", "a flavour", "after the block", "the variant API",
        "a script not read"])
def test_signing_set_where_it_is_not_read_says_nothing(tmp_path: Path, more: str, after: str) -> None:
    facts, found = _install(repo(tmp_path, more=more, after=after), "fullRelease" if "full" in more else "release")
    check("nothing said", found.unsigned is None, found)
    check("not in the output", "unsigned" not in scan.render(facts), scan.render(facts))


def test_a_script_it_applies_is_read(tmp_path: Path) -> None:
    signs = repo(tmp_path / "signs", after="apply from: '../signing.gradle'",
                 extra={"signing.gradle": "android { buildTypes { release { signingConfig signingConfigs.debug } } }"})
    check("a script that signs release", _install(signs)[1] == scan.Install(TASK), _install(signs)[1])
    other = repo(tmp_path / "other", after="apply from: '../other.gradle'",
                 extra={"other.gradle": "android { buildTypes { release { debuggable false } } }"})
    check("one that does not", _install(other)[1].unsigned is not None, _install(other)[1])


CONVENTION_SIGNS = """
        extensions.configure<com.android.build.api.dsl.ApplicationExtension> {
            {block}
        }
"""


@pytest.mark.parametrize("block,signed", [
    ('buildTypes { getByName("release") { signingConfig = signingConfigs.getByName("debug") } }', True),
    ('defaultConfig { signingConfig = signingConfigs.getByName("debug") }', True),
    ("buildTypes.configureEach { signingConfig = signingConfigs.getByName(\"debug\") }", True),
    ('buildTypes { getByName("release") { isMinifyEnabled = true } }', False),
], ids=["release", "defaultConfig", "configureEach", "none"])
def test_a_convention_plugin_is_read_first(tmp_path: Path, block: str, signed: bool) -> None:
    root = convention_repo(tmp_path, app_applies=BY_ID + CONVENTION_SIGNS.replace("{block}", block))
    facts = scan.describe(root, devices=False)
    release = next(v for v in facts.variants if v["name"] == "storeRelease")
    said = scan.unsigned_said(release, facts)
    if signed:
        check("signed by the plugin: nothing said", said is None, said)
    else:
        check("the plugin read, and nothing gives it one", "It is built unsigned: nothing in app/build.gradle.kts "
              "or the build code it runs gives buildTypes.release a signingConfig" in (said or ""), said)


def test_a_library_s_signing_in_the_convention_plugin_is_not_the_app_s(tmp_path: Path) -> None:
    root = convention_repo(tmp_path, app_applies=BY_ID + CONVENTION_SIGNS.replace(
        "ApplicationExtension", "LibraryExtension").replace(
        "{block}", 'defaultConfig { signingConfig = signingConfigs.getByName("debug") }'))
    facts = scan.describe(root, devices=False)
    release = next(v for v in facts.variants if v["name"] == "storeRelease")
    check("said", (scan.unsigned_said(release, facts) or "").startswith("It is built unsigned"), facts.variants)


def test_the_benchmark_build_of_a_release_with_none_signs_with_the_debug_key(tmp_path: Path) -> None:
    """androidx.baselineprofile gives the build types it adds the debug
    build's signingConfig where the one they start from has none."""
    facts = scan.describe(convention_repo(tmp_path), devices=False)
    chosen = scan.preferred(facts.variants)
    check("measured", chosen["name"] == "storeBenchmarkRelease", chosen)
    check("its line is the task alone", scan.install_of(facts, chosen).unsigned is None, chosen)
    release = next(v for v in facts.variants if v["name"] == "storeRelease")
    check("where release is unsigned", scan.unsigned_said(release, facts) is not None, release)
    text = scan.render(facts)
    check("and the output says why", "`storeBenchmarkRelease` is signed all the same: androidx.baselineprofile "
          "gives a build type it adds the signingConfig of the one it starts from, `release`, and the debug build's "
          "where that one has none, as nothing in app/build.gradle.kts or the build code it runs gives "
          "buildTypes.release one." in text, text)
