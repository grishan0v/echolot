#!/usr/bin/env python3
"""A build signed with a keystore that is not on this computer (#1225).

`scan` read only a build type's `signingConfig`: set, `null`, or `null` in
one branch of an `if`. A release build type that signs with a config whose
`storeFile` is the maintainers' own file, kept out of the repository, was
`set`, so nothing was said and the install line was the bare task. On every
other clone the build stops at signing, and neither the page nor the CLI
said why.

Now `scan` reads `signingConfigs { name { storeFile … } }` in the common
forms, resolves the path from the module as Gradle does, and looks on the
disk. A keystore that is not here takes the way out of an unsigned build
(#1214): the four `-Pandroid.injected.signing.*` arguments, which sign it
with this computer's debug key, with words of its own. A keystore that is
here, gitignored or not, changes nothing. A form not read is said as such,
and the install line is left as it was.
"""

from __future__ import annotations

import shlex
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from echolot import project_setup, runner, scan  # noqa: E402
from echolot.config import Config  # noqa: E402
from tests.support import check  # noqa: E402
from tests.test_scan_baseline_profile_convention import _direct  # noqa: E402

PACKAGE = "com.example.app"
TASK = ":app:installRelease"
MANIFEST = """<manifest xmlns:android="http://schemas.android.com/apk/res/android">
  <application>
    <activity android:name=".MainActivity">
      <intent-filter>
        <action android:name="android.intent.action.MAIN" />
        <category android:name="android.intent.category.LAUNCHER" />
      </intent-filter>
    </activity>
  </application>
</manifest>
"""

# The issue's script.
GROOVY = """
plugins { id 'com.android.application' }

android {
    namespace 'com.example.app'
    defaultConfig { applicationId "com.example.app" }
    signingConfigs {
        releaseConfig {
            storeFile file(project.getProperties().getOrDefault("releaseStoreFile", "keystore"))
            storePassword project.getProperties().getOrDefault("releaseStorePassword", "")
            keyAlias project.getProperties().getOrDefault("releaseKeyAlias", "")
            keyPassword project.getProperties().getOrDefault("releaseKeyPassword", "")
        }
    }
    buildTypes { release { signingConfig signingConfigs.releaseConfig } }
}
"""

KOTLIN = """
import java.io.FileInputStream
import java.util.Properties

plugins { id("com.android.application") }

{before}

android {
    namespace = "com.example.app"
    defaultConfig { applicationId = "com.example.app" }
    signingConfigs {
        create("release") {
            {store}
            storePassword = "secret"
            keyAlias = "upload"
            keyPassword = "secret"
        }
    }
    buildTypes {
        release {
            signingConfig = signingConfigs.getByName("release")
        }
    }
}
"""

PROPERTIES_LOADED = """
val keystorePropertiesFile = rootProject.file("keystore.properties")
val keystoreProperties = Properties()
if (keystorePropertiesFile.exists()) {
    keystoreProperties.load(FileInputStream(keystorePropertiesFile))
}
"""


@pytest.fixture(autouse=True)
def _no_user_gradle(tmp_path_factory: pytest.TempPathFactory, monkeypatch: pytest.MonkeyPatch) -> None:
    """Gradle reads properties from its user home too: this computer's must not count."""
    monkeypatch.setenv("GRADLE_USER_HOME", str(tmp_path_factory.mktemp("gradle-home")))
    monkeypatch.delenv("ECHOLOT_KS", raising=False)
    monkeypatch.delenv("ORG_GRADLE_PROJECT_releaseStoreFile", raising=False)


def repo(root: Path, script: str, name: str = "build.gradle", extra: dict[str, str] | None = None) -> Path:
    files = {"settings.gradle": "include ':app'\n", "build.gradle": "",
             f"app/{name}": script, "app/src/main/AndroidManifest.xml": MANIFEST, **(extra or {})}
    for rel, text in files.items():
        path = root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
    return root


def kotlin(root: Path, store: str, before: str = "", extra: dict[str, str] | None = None) -> Path:
    return repo(root, KOTLIN.replace("{store}", store).replace("{before}", before), "build.gradle.kts", extra)


def _install(root: Path) -> tuple[scan.Facts, scan.Install]:
    facts = scan.describe(root, devices=False)
    release = next(v for v in facts.variants if v["name"] == "release")
    return facts, scan.install_of(facts, release)


def _signs(line: str) -> bool:
    return line == shlex.join([TASK, *runner.signing_args()])


# --- the issue's fixture ----------------------------------------------------------

def test_a_keystore_that_is_not_here_is_said_and_the_line_signs(tmp_path: Path) -> None:
    root = repo(tmp_path, GROOVY)
    facts, found = _install(root)
    check("the words", found.unsigned == "It is signed with `releaseConfig`, whose keystore `app/keystore` is "
          "not on this computer (`storeFile file(project.getProperties().getOrDefault(\"releaseStoreFile\", "
          "\"keystore\"))` in signingConfigs.releaseConfig of app/build.gradle): the build stops at signing.",
          found.unsigned)
    check("the four arguments", _signs(found.line), found.line)
    check("scan's output says it", found.unsigned in scan.render(facts), scan.render(facts))


def test_a_keystore_that_is_here_changes_nothing(tmp_path: Path) -> None:
    root = repo(tmp_path, GROOVY, extra={"app/keystore": "not really a keystore"})
    facts, found = _install(root)
    check("nothing said", found.unsigned is None, found)
    check("the bare task", found.line == TASK, found.line)
    check("not in the output", "keystore" not in scan.render(facts), scan.render(facts))


def test_the_property_the_script_reads_names_the_keystore(tmp_path: Path) -> None:
    for name, where in (("root", "gradle.properties"), ("module", "app/gradle.properties")):
        here = tmp_path / name / "here"
        repo(here, GROOVY, extra={where: "releaseStoreFile=../keys/release.jks\n",
                                  "keys/release.jks": "key"})
        check(f"{name}: present", _install(here)[1].unsigned is None, _install(here)[1])
        gone = tmp_path / name / "gone"
        repo(gone, GROOVY, extra={where: "releaseStoreFile=../keys/release.jks\n", "app/keystore": "x"})
        check(f"{name}: the property's file, not the default", "`keys/release.jks` is not on this computer"
              in (_install(gone)[1].unsigned or ""), _install(gone)[1])


def test_the_property_in_gradle_s_user_home_and_the_environment(tmp_path: Path,
                                                               monkeypatch: pytest.MonkeyPatch) -> None:
    import os
    home = Path(os.environ["GRADLE_USER_HOME"])
    keys = tmp_path / "elsewhere" / "release.jks"
    keys.parent.mkdir()
    keys.write_text("key")
    (home / "gradle.properties").write_text(f"releaseStoreFile={keys}\n")
    root = repo(tmp_path / "home", GROOVY)
    check("the user home's", _install(root)[1].unsigned is None, _install(root)[1])
    (home / "gradle.properties").unlink()
    monkeypatch.setenv("ORG_GRADLE_PROJECT_releaseStoreFile", str(keys))
    check("the environment's", _install(root)[1].unsigned is None, _install(root)[1])


# --- the common forms, present and missing ----------------------------------------------

FORMS = (
    # (name, storeFile statement, file it names from the root)
    ("file", 'storeFile = file("release.jks")', "app/release.jks"),
    ("root project", 'storeFile = rootProject.file("keys/release.jks")', "keys/release.jks"),
    ("findProperty", 'storeFile = file(findProperty("ks") ?: "release.jks")', "app/release.jks"),
    ("findProperty as String", 'storeFile = file(project.findProperty("ks") as String? ?: "../release.jks")',
     "release.jks"),
    ("rootDir", 'storeFile = file("$rootDir/keys/release.jks")', "keys/release.jks"),
    ("File(rootDir)", 'storeFile = File(rootDir, "keys/release.jks")', "keys/release.jks"),
)


@pytest.mark.parametrize("name,store,path", FORMS, ids=[f[0] for f in FORMS])
def test_each_form_present_and_missing(tmp_path: Path, name: str, store: str, path: str) -> None:
    here = kotlin(tmp_path / "here", store, extra={path: "key"})
    check("present: nothing said, the bare task", _install(here)[1] == scan.Install(TASK), _install(here)[1])
    gone = kotlin(tmp_path / "gone", store)
    found = _install(gone)[1]
    check("missing: the file", f"whose keystore `{path}` is not on this computer" in (found.unsigned or ""), found)
    check("missing: the four arguments", _signs(found.line), found.line)


def test_a_keystore_named_in_a_properties_file(tmp_path: Path) -> None:
    store = 'storeFile = file(keystoreProperties["storeFile"] as String)'
    here = kotlin(tmp_path / "here", store, PROPERTIES_LOADED,
                  {"keystore.properties": "storeFile=../keys/release.jks\n", "keys/release.jks": "key"})
    check("both here", _install(here)[1].unsigned is None, _install(here)[1])
    gone = kotlin(tmp_path / "gone", store, PROPERTIES_LOADED, {"keystore.properties": "storeFile=../keys/r.jks\n"})
    check("the keystore it names is not", "whose keystore `keys/r.jks` is not on this computer"
          in (_install(gone)[1].unsigned or ""), _install(gone)[1])
    none = kotlin(tmp_path / "none", store, PROPERTIES_LOADED)
    found = _install(none)[1]
    check("no properties file", "whose keystore is named in `keystore.properties`, which is not on this computer"
          in (found.unsigned or ""), found)
    check("and the arguments", _signs(found.line), found.line)
    groovy = repo(tmp_path / "groovy", GROOVY.replace(
        'storeFile file(project.getProperties().getOrDefault("releaseStoreFile", "keystore"))',
        "storeFile file(keystoreProperties['storeFile'])").replace(
        "android {", "def keystorePropertiesFile = rootProject.file('keystore.properties')\n"
        "def keystoreProperties = new Properties()\n"
        "keystoreProperties.load(new FileInputStream(keystorePropertiesFile))\n\nandroid {", 1))
    check("Groovy's form", "named in `keystore.properties`, which is not on this computer"
          in (_install(groovy)[1].unsigned or ""), _install(groovy)[1])


def test_a_keystore_named_by_the_environment(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    store = 'storeFile = file(System.getenv("ECHOLOT_KS"))'
    root = kotlin(tmp_path / "env", store)
    found = _install(root)[1]
    check("unset", "whose keystore is named by the environment variable `ECHOLOT_KS`, which is not set here"
          in (found.unsigned or ""), found)
    key = tmp_path / "release.jks"
    key.write_text("key")
    monkeypatch.setenv("ECHOLOT_KS", str(key))
    check("set, and there", _install(root)[1].unsigned is None, _install(root)[1])
    monkeypatch.setenv("ECHOLOT_KS", str(tmp_path / "gone.jks"))
    check("set, and not there", "is not on this computer" in (_install(root)[1].unsigned or ""), _install(root)[1])
    default = kotlin(tmp_path / "default", 'storeFile = file(System.getenv("ECHOLOT_KS") ?: "release.jks")')
    monkeypatch.delenv("ECHOLOT_KS")
    check("unset, with a default", "`app/release.jks` is not on this computer"
          in (_install(default)[1].unsigned or ""), _install(default)[1])


def test_a_form_not_read_is_said_and_guesses_nothing(tmp_path: Path) -> None:
    root = kotlin(tmp_path, "storeFile = file(keystorePath())")
    facts, found = _install(root)
    check("the line is left alone", found == scan.Install(TASK), found)
    text = scan.render(facts)
    check("said as not read", "signed with `release`, whose keystore is set by `storeFile = file(keystorePath())` "
          "in signingConfigs.release of app/build.gradle.kts, which this does not read: whether it is on this "
          "computer is not known" in text, text)


def test_the_debug_key_of_the_android_tools_is_never_missing(tmp_path: Path) -> None:
    """`signingConfigs.debug` with no storeFile of the project's is the
    computer's debug key, which the first debug build makes."""
    root = repo(tmp_path, GROOVY.replace("signingConfig signingConfigs.releaseConfig",
                                         "signingConfig signingConfigs.debug"))
    check("nothing said", _install(root)[1] == scan.Install(TASK), _install(root)[1])


def test_a_debug_keystore_of_the_project_s_own(tmp_path: Path) -> None:
    """A project that keeps a debug keystore of its own names it in
    `signingConfigs.debug`; a build type that starts from debug signs with it."""
    script = GROOVY.replace("releaseConfig {", "debug {\n            storeFile file('../debug.jks')\n        }\n"
                            "        releaseConfig {").replace(
        "buildTypes { release { signingConfig signingConfigs.releaseConfig } }",
        "buildTypes { release { signingConfig signingConfigs.releaseConfig }\n"
        "        staging { initWith debug\n            debuggable false } }")
    gone = repo(tmp_path / "gone", script, extra={"app/keystore": "k"})
    facts = scan.describe(gone, devices=False)
    staging = next(v for v in facts.variants if v["name"] == "staging")
    check("missing", "whose keystore `debug.jks` is not on this computer"
          in (scan.unsigned_said(staging, facts) or ""), scan.unsigned_said(staging, facts))
    here = repo(tmp_path / "here", script, extra={"app/keystore": "k", "debug.jks": "k"})
    facts = scan.describe(here, devices=False)
    staging = next(v for v in facts.variants if v["name"] == "staging")
    check("here", scan.unsigned_said(staging, facts) is None, scan.unsigned_said(staging, facts))


# --- where it is said ----------------------------------------------------------------------

def test_the_page_and_the_draft_say_it(tmp_path: Path) -> None:
    root = repo(tmp_path, GROOVY)
    facts = scan.describe(root, devices=False)
    drafted = project_setup.draft(facts)
    evidence = drafted["raw"]["project"].get("_evidence", "")
    check("the draft's evidence", "signingConfigs.releaseConfig of app/build.gradle signs it with a keystore "
          "that is not on this computer, app/keystore: the build stops at signing" in evidence, evidence)
    (root / "echolot.yml").write_text("project:\n  package: com.example.app\nrunner:\n  mode: launch\n")
    words = project_setup._install_words(root, Config.load(root / "echolot.yml"), PACKAGE, facts)
    check("the page", words.startswith("It is signed with `releaseConfig`, whose keystore `app/keystore` is not "
                                       "on this computer") and "-Pandroid.injected.signing.store.file=" in words,
          words)


def test_the_benchmark_build_the_plugin_adds_signs_as_release_does(tmp_path: Path) -> None:
    """androidx.baselineprofile gives `benchmarkRelease` release's
    signingConfig (#1224): its keystore is not here either."""
    root = _direct(tmp_path)
    script = root / "app/build.gradle.kts"
    script.write_text(script.read_text(encoding="utf-8").replace(
        "buildTypes { release { isMinifyEnabled = true } }",
        'signingConfigs { create("upload") { storeFile = file("upload.jks") } }\n'
        '    buildTypes { release { isMinifyEnabled = true\n'
        '        signingConfig = signingConfigs.getByName("upload") } }'), encoding="utf-8")
    facts = scan.describe(root, devices=False)
    chosen = scan.preferred(facts.variants)
    found = scan.install_of(facts, chosen)
    check("measured", chosen["name"] == "storeBenchmarkRelease", chosen)
    check("its keystore is release's", "whose keystore `app/upload.jks` is not on this computer"
          in (found.unsigned or ""), found)
    check("so it signs", found.line == shlex.join([":app:installStoreBenchmarkRelease", *runner.signing_args()]),
          found.line)
    (root / "app/upload.jks").write_text("k")
    facts = scan.describe(root, devices=False)
    check("here, nothing", scan.install_of(facts, scan.preferred(facts.variants)).unsigned is None, facts.variants)


MORE_FORMS = (
    ("a property's default", 'storeFile = file(providers.gradleProperty("ks").getOrElse("release.jks"))',
     "app/release.jks"),
    ("parentheses", 'storeFile = file((findProperty("ks") ?: "release.jks") as String)', "app/release.jks"),
    ("projectDir", 'storeFile = file("${projectDir}/keys/release.jks")', "app/keys/release.jks"),
    ("let", 'storeFile = (findProperty("ks") as String? ?: "release.jks")?.let { file(it) }', "app/release.jks"),
    ("a variable", 'storeFile = keystoreFile', "keys/release.jks"),
    ("a variable for the name", 'storeFile = file(keystoreName)', "app/release.jks"),
)
VARIABLES = 'val keystoreFile = rootProject.file("keys/release.jks")\nval keystoreName = "release.jks"\n'


@pytest.mark.parametrize("name,store,path", MORE_FORMS, ids=[f[0] for f in MORE_FORMS])
def test_more_forms_present_and_missing(tmp_path: Path, name: str, store: str, path: str) -> None:
    here = kotlin(tmp_path / "here", store, VARIABLES, extra={path: "key"})
    check("present", _install(here)[1] == scan.Install(TASK), _install(here)[1])
    found = _install(kotlin(tmp_path / "gone", store, VARIABLES))[1]
    check("missing", f"whose keystore `{path}` is not on this computer" in (found.unsigned or ""), found)


@pytest.mark.parametrize("store", ['storeFile = file("$buildToolsDir/release.jks")',
                                   'storeFile = file(keystoreProperties.storeFile)',
                                   'storeFile = file(notLoaded["storeFile"])'])
def test_forms_not_read(tmp_path: Path, store: str) -> None:
    facts, found = _install(kotlin(tmp_path, store))
    check("the line is left alone", found == scan.Install(TASK), found)
    check("said as not read", "which this does not read" in scan.render(facts), scan.render(facts))


SET_AFTER = """
val keystorePropertiesFile = rootProject.file("keystore.properties")
if (keystorePropertiesFile.exists()) {
    val props = Properties()
    props.load(FileInputStream(keystorePropertiesFile))
    val releaseSigningConfig = android.signingConfigs.getByName("release")
    releaseSigningConfig.storeFile = file(props.getProperty("storeFile"))
}
"""


def test_a_keystore_set_on_the_config_after_the_android_block(tmp_path: Path) -> None:
    """The config made empty in `signingConfigs`, its storeFile set below
    from a properties file that only the maintainers have."""
    def make(root: Path, extra: dict[str, str] | None = None) -> Path:
        return repo(root, KOTLIN.replace("{store}", "").replace("{before}", "") + SET_AFTER, "build.gradle.kts",
                    extra)
    found = _install(make(tmp_path / "none"))[1]
    check("no properties file", found.unsigned == (
        "It is signed with `release`, whose keystore is named in `keystore.properties`, which is not on this "
        "computer (`releaseSigningConfig.storeFile = file(props.getProperty(\"storeFile\"))` in "
        "signingConfigs.release of app/build.gradle.kts): the build stops at signing."), found)
    found = _install(make(tmp_path / "nokey", {"keystore.properties": "keyAlias=upload\n"}))[1]
    check("no such key", "named in `keystore.properties`, which has no `storeFile`" in (found.unsigned or ""), found)
    here = make(tmp_path / "here", {"keystore.properties": "# keys\nstoreFile: keys/upload.jks\n",
                                    "app/keys/upload.jks": "k"})
    check("both here", _install(here)[1].unsigned is None, _install(here)[1])


def test_a_config_named_from_outside_its_container(tmp_path: Path) -> None:
    script = KOTLIN.replace("{before}", "").replace("{store}", "").replace(
        "    buildTypes {", '    signingConfigs.create("upload") { storeFile = file("upload.jks") }\n    buildTypes {'
    ).replace('signingConfigs.getByName("release")', 'signingConfigs["upload"]')
    found = _install(repo(tmp_path, script, "build.gradle.kts"))[1]
    check("read", "It is signed with `upload`, whose keystore `app/upload.jks` is not on this computer"
          in (found.unsigned or ""), found)


def test_a_debug_storefile_inside_an_if_is_left_to_the_debug_key(tmp_path: Path) -> None:
    """Where the `if` does not hold, the computer's debug key signs: the
    keystore inside it is no sign the build stops."""
    script = GROOVY.replace("releaseConfig {", "debug {\n            if (project.hasProperty('ownDebugKey')) {\n"
                            "                storeFile file('own-debug.jks')\n            }\n        }\n"
                            "        releaseConfig {").replace(
        "signingConfig signingConfigs.releaseConfig", "signingConfig signingConfigs.debug")
    check("nothing said", _install(repo(tmp_path, script))[1] == scan.Install(TASK), _install(repo(tmp_path, script)))


def test_the_benchmark_build_of_an_unsigned_release_signs_as_the_debug_build_does(tmp_path: Path) -> None:
    """The plugin gives it the debug build type's signingConfig, whichever
    that is: here one whose keystore is not on this computer."""
    root = _direct(tmp_path)
    script = root / "app/build.gradle.kts"
    script.write_text(script.read_text(encoding="utf-8").replace(
        "buildTypes { release { isMinifyEnabled = true } }",
        'signingConfigs { create("team") { storeFile = file("team-debug.jks") } }\n'
        '    buildTypes {\n        release { isMinifyEnabled = true; signingConfig = null }\n'
        '        debug { signingConfig = signingConfigs.getByName("team") }\n    }'), encoding="utf-8")
    facts = scan.describe(root, devices=False)
    found = scan.install_of(facts, scan.preferred(facts.variants))
    check("the debug build's keystore", "It is signed with `team`, whose keystore `app/team-debug.jks` is not on "
          "this computer" in (found.unsigned or ""), found)


# --- the passwords and the alias the config names ---------------------------------------------

def _keys(root: Path, password: str = 'storePassword = "secret"', alias: str = 'keyAlias = "upload"',
          extra: dict[str, str] | None = None, before: str = "") -> Path:
    script = KOTLIN.replace("{store}", 'storeFile = file("release.jks")').replace("{before}", before).replace(
        'storePassword = "secret"', password).replace('keyAlias = "upload"', alias)
    return repo(root, script, "build.gradle.kts", {"app/release.jks": "key", **(extra or {})})


def test_a_password_that_is_not_set_stops_signing_too(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """The keystore is here, and the store password the config names comes
    from a variable that is not set: the build stops at signing all the
    same, and the same four arguments sign it with the debug key."""
    monkeypatch.delenv("ECHOLOT_PW", raising=False)
    root = _keys(tmp_path, 'storePassword = System.getenv("ECHOLOT_PW")')
    facts, found = _install(root)
    check("the words", found.unsigned == "It is signed with `release`, whose store password is named by the "
          "environment variable `ECHOLOT_PW`, which is not set here (`storePassword = System.getenv(\"ECHOLOT_PW\")` "
          "in signingConfigs.release of app/build.gradle.kts): the build stops at signing.", found.unsigned)
    check("the four arguments", _signs(found.line), found.line)
    check("scan's output says it", found.unsigned in scan.render(facts), scan.render(facts))
    evidence = project_setup.draft(facts)["raw"]["project"].get("_evidence", "")
    check("the draft's evidence", "signingConfigs.release of app/build.gradle.kts signs it with a store password "
          "that is named by the environment variable `ECHOLOT_PW`, which is not set here: the build stops at signing"
          in evidence, evidence)
    monkeypatch.setenv("ECHOLOT_PW", "secret")
    check("set: nothing said", _install(root)[1] == scan.Install(TASK), _install(root)[1])


def test_an_alias_from_a_properties_file_without_it(tmp_path: Path) -> None:
    alias = 'keyAlias = keystoreProperties["keyAlias"] as String'
    gone = _keys(tmp_path / "gone", alias=alias, before=PROPERTIES_LOADED,
                 extra={"keystore.properties": "storePassword=secret\n"})
    check("the key alias", "whose key alias is named in `keystore.properties`, which has no `keyAlias`"
          in (_install(gone)[1].unsigned or ""), _install(gone)[1])
    here = _keys(tmp_path / "here", alias=alias, before=PROPERTIES_LOADED,
                 extra={"keystore.properties": "keyAlias=upload\n"})
    check("in the file: nothing said", _install(here)[1] == scan.Install(TASK), _install(here)[1])


def test_the_keystore_is_said_before_a_password(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("ECHOLOT_PW", raising=False)
    root = kotlin(tmp_path, 'storeFile = file("release.jks")')
    script = root / "app/build.gradle.kts"
    script.write_text(script.read_text(encoding="utf-8").replace(
        'storePassword = "secret"', 'storePassword = System.getenv("ECHOLOT_PW")'), encoding="utf-8")
    check("the keystore first", "whose keystore `app/release.jks` is not on this computer"
          in (_install(root)[1].unsigned or ""), _install(root)[1])


def test_a_password_set_on_the_config_after_the_android_block(tmp_path: Path,
                                                             monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("ECHOLOT_PW", raising=False)
    root = repo(tmp_path, KOTLIN.replace("{store}", "").replace("{before}", "") + SET_AFTER.replace(
        "    releaseSigningConfig.storeFile",
        '    releaseSigningConfig.keyPassword = System.getenv("ECHOLOT_PW")\n    releaseSigningConfig.storeFile'),
        "build.gradle.kts", {"keystore.properties": "storeFile=keys/upload.jks\n", "app/keys/upload.jks": "k"})
    check("the key password", "whose key password is named by the environment variable `ECHOLOT_PW`"
          in (_install(root)[1].unsigned or ""), _install(root)[1])


# --- a keystore named where this does not see -------------------------------------------------

def test_a_keystore_named_by_a_property_set_nowhere_here_is_not_known(tmp_path: Path) -> None:
    """A CI computer passes `-PreleaseStoreFile=…` on Gradle's command line,
    which nothing here reads: where the property is set nowhere this reads
    and the script gives no default, whether the keystore is on this
    computer is not known. The line is left as it is."""
    root = kotlin(tmp_path, 'storeFile = file(findProperty("releaseStoreFile") as String)')
    facts, found = _install(root)
    check("the line is left alone", found == scan.Install(TASK), found)
    text = scan.render(facts)
    check("said as not known", "It is signed with `release`, whose keystore is named by the Gradle property "
          "`releaseStoreFile`, which no gradle.properties here or `ORG_GRADLE_PROJECT_releaseStoreFile` sets, so it "
          "may come with `-PreleaseStoreFile=…` on Gradle's command line (`storeFile = file(findProperty("
          "\"releaseStoreFile\") as String)` in signingConfigs.release of app/build.gradle.kts): whether the build "
          "signs on this computer is not known." in text, text)
    check("not said missing", "is not on this computer" not in text, text)
    evidence = project_setup.draft(facts)["raw"]["project"].get("_evidence", "")
    check("nor in the draft", "signs it with a keystore" not in evidence, evidence)
    (root / "gradle.properties").write_text("releaseStoreFile=release.jks\n", encoding="utf-8")
    check("set here, to a file that is not: missing", "whose keystore `app/release.jks` is not on this computer"
          in (_install(root)[1].unsigned or ""), _install(root)[1])


def test_a_property_with_a_default_is_the_default(tmp_path: Path) -> None:
    """With a default, the build echolot runs without `-P` takes it: a
    default keystore that is not here stops it."""
    root = kotlin(tmp_path, 'storeFile = file(providers.gradleProperty("releaseStoreFile").getOrElse("r.jks"))')
    check("missing", "whose keystore `app/r.jks` is not on this computer" in (_install(root)[1].unsigned or ""),
          _install(root)[1])


def test_a_password_named_by_a_property_set_nowhere_here_is_not_known(tmp_path: Path) -> None:
    root = _keys(tmp_path, 'storePassword = providers.gradleProperty("releaseStorePassword").get()')
    facts, found = _install(root)
    check("the line is left alone", found == scan.Install(TASK), found)
    check("said as not known", "whose store password is named by the Gradle property `releaseStorePassword`, which "
          "no gradle.properties here" in scan.render(facts), scan.render(facts))
