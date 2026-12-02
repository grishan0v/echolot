"""`echolot scan` and the scripts a module's build script applies with
`apply from:` (#1103).

An older way to share build configuration, and still a common one in Groovy
projects: the app's `build.gradle` applies `../flavors.gradle`, and that
script declares the product flavours. Read off the module's script alone,
the variants were `debug` and `release`, the drafted mapping path named a
`release` folder R8 never writes, and the install task named
`:app:installRelease`, which a flavoured app does not have. `scan` follows
such a script the way it follows a convention plugin (#1034): only a file of
the repository, never a URL, and each file once.
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from echolot import project_setup, scan, scan_cache  # noqa: E402
from echolot.config import Config  # noqa: E402
from tests.support import check  # noqa: E402
from tests.test_mark_edits import LAUNCHER, manifest, write  # noqa: E402

PACKAGE = "com.example.app"
FOUR = {"freeDebug", "freeRelease", "playDebug", "playRelease"}

FLAVORS = """
android {
    flavorDimensions += ["market"]
    productFlavors {
        free {
            dimension "market"
        }
        play {
            dimension "market"
        }
    }
}
"""

FLAVORS_KTS = """
android {
    flavorDimensions += listOf("market")
    productFlavors {
        create("free") { dimension = "market" }
        create("play") { dimension = "market" }
    }
}
"""

SHARED = """
android {
    compileSdk 36
    buildTypes {
        release {
            proguardFiles getDefaultProguardFile("proguard-android-optimize.txt"), "proguard.cfg"
        }
    }
}
"""

APP = """
apply plugin: 'com.android.application'
APPLIED
android {
    namespace "com.example.app"
    buildTypes {
        release {
            minifyEnabled true
        }
    }
}
"""

APP_KTS = """
plugins { id("com.android.application") }
APPLIED
android {
    namespace = "com.example.app"
    buildTypes {
        getByName("release") { isMinifyEnabled = true }
    }
}
"""


def repo(root: Path, applied: str, files: dict[str, str], kotlin: bool = False) -> Path:
    """An app whose script applies `applied` and keeps `files` beside it,
    with a flavour manifest as the field run's app had."""
    write(root, "settings.gradle.kts" if kotlin else "settings.gradle",
          'include(":app")\n' if kotlin else "include ':app'\n")
    write(root, "build.gradle.kts" if kotlin else "build.gradle", "")
    write(root, "app/build.gradle.kts" if kotlin else "app/build.gradle",
          (APP_KTS if kotlin else APP).replace("APPLIED", applied))
    write(root, "app/src/main/AndroidManifest.xml",
          manifest('<profileable android:shell="true" />', LAUNCHER))
    write(root, "app/src/play/AndroidManifest.xml", manifest())
    write(root, "app/src/main/java/com/example/app/MainActivity.java",
          "package com.example.app;\nclass MainActivity {}\n")
    for rel, text in files.items():
        write(root, rel, text)
    return root


def _issue(root: Path) -> Path:
    """The issue's shape: two scripts applied by a path from the module."""
    return repo(root, 'apply from: "../shared.gradle"\napply from: "../flavors.gradle"\n',
                {"shared.gradle": SHARED, "flavors.gradle": FLAVORS})


def _names(facts: scan.Facts) -> set[str]:
    return {v["name"] for v in facts.variants}


# --- the issue's shape -------------------------------------------------------------------

def test_flavours_of_a_script_applied_from_the_module_are_read(tmp_path: Path) -> None:
    facts = scan.describe(_issue(tmp_path), devices=False)
    check("the four variants", _names(facts) == FOUR, _names(facts))
    check("both flavours, in their dimension",
          [(f["name"], f["dimension"]) for f in facts.flavors] == [("free", "market"), ("play", "market")],
          facts.flavors)
    check("each says the file it is in", {f.get("file") for f in facts.flavors} == {"flavors.gradle"},
          facts.flavors)
    text = scan.render(facts)
    check("the output says where they come from",
          "`free`, `play` are not in app/build.gradle: a script it applies registers them, in flavors.gradle."
          in text, text)
    check("the applied scripts are kept, for the page to watch",
          facts.app.get("applied") == ["shared.gradle", "flavors.gradle"], facts.app)


def test_the_draft_names_the_flavoured_mapping(tmp_path: Path) -> None:
    facts = scan.describe(_issue(tmp_path), devices=False)
    draft = "\n".join(scan.skeleton(facts))
    check("the mapping path names the variant",
          "  mapping: app/build/outputs/mapping/freeRelease/mapping.txt" in draft, draft)
    check("no release folder R8 never writes", "mapping/release/" not in draft, draft)


def test_the_install_task_names_the_flavour(tmp_path: Path) -> None:
    root = _issue(tmp_path)
    facts = scan.describe(root, devices=False)
    tasks = scan.install_tasks(root, PACKAGE, facts)
    check("both flavours' release builds, free first",
          tasks == [":app:installFreeRelease", ":app:installPlayRelease"], tasks)
    write(root, "echolot.yml", f"project:\n  package: {PACKAGE}\nrunner:\n  mode: launch\n")
    found = project_setup._install_task(root, Config.load(root / "echolot.yml"), PACKAGE, facts)
    check("the page names the flavour's task", found is not None and found.task == ":app:installFreeRelease",
          found)


def test_a_build_type_an_applied_script_minifies_is_minified(tmp_path: Path) -> None:
    """The flag in the applied script, none in the module's: the mapping is
    drafted, and its evidence names the applied script."""
    shared = SHARED.replace('"proguard.cfg"', '"proguard.cfg"\n            minifyEnabled true')
    root = repo(tmp_path, 'apply from: "../shared.gradle"\napply from: "../flavors.gradle"\n',
                {"shared.gradle": shared, "flavors.gradle": FLAVORS})
    app = root / "app/build.gradle"
    app.write_text(app.read_text(encoding="utf-8").replace("minifyEnabled true", ""), encoding="utf-8")
    facts = scan.describe(root, devices=False)
    release = next(v for v in facts.variants if v["name"] == "freeRelease")
    check("minified", release["minified"] is True, release)
    check("set in the applied script", release["minified_in"] == "shared.gradle", release)
    draft = "\n".join(scan.skeleton(facts))
    check("the evidence names it", "minifyEnabled in buildTypes.release of shared.gradle" in draft, draft)


# --- where the path is from ---------------------------------------------------------------

def test_a_path_from_the_root_of_the_build(tmp_path: Path) -> None:
    for i, how in enumerate(('apply from: "$rootDir/gradle/flavors.gradle"',
                             "apply from: \"${rootDir}/gradle/flavors.gradle\"",
                             "apply from: rootProject.file('gradle/flavors.gradle')",
                             'apply from: new File(rootDir, "gradle/flavors.gradle")')):
        root = repo(tmp_path / str(i), how + "\n", {"gradle/flavors.gradle": FLAVORS})
        facts = scan.describe(root, devices=False)
        check(f"read: {how}", _names(facts) == FOUR, (how, _names(facts), facts.notes))


def test_a_path_from_the_module(tmp_path: Path) -> None:
    for i, how in enumerate(("apply from: 'flavors.gradle'", "apply from: file('flavors.gradle')",
                             'apply(from: "$projectDir/flavors.gradle")')):
        root = repo(tmp_path / str(i), how + "\n", {"app/flavors.gradle": FLAVORS})
        facts = scan.describe(root, devices=False)
        check(f"read: {how}", _names(facts) == FOUR, (how, _names(facts), facts.notes))


def test_the_kotlin_dsl(tmp_path: Path) -> None:
    for i, how in enumerate(('apply(from = "../flavors.gradle.kts")',
                             'apply(from = rootProject.file("flavors.gradle.kts"))',
                             'apply(from = "$rootDir/flavors.gradle.kts")',
                             'apply { from("../flavors.gradle.kts") }')):
        root = repo(tmp_path / str(i), how + "\n", {"flavors.gradle.kts": FLAVORS_KTS}, kotlin=True)
        facts = scan.describe(root, devices=False)
        check(f"read: {how}", _names(facts) == FOUR, (how, _names(facts), facts.notes))
        check(f"the mapping names the variant: {how}",
              any(v["mapping"] == "app/build/outputs/mapping/freeRelease/mapping.txt" for v in facts.variants),
              facts.variants)


def test_an_applied_script_that_applies_another(tmp_path: Path) -> None:
    """Gradle resolves a path in an applied script from the project it is
    applied to, not from the script's own folder."""
    root = repo(tmp_path, 'apply from: "../gradle/common.gradle"\n',
                {"gradle/common.gradle": 'apply from: "../gradle/flavors.gradle"\n',
                 "gradle/flavors.gradle": FLAVORS})
    facts = scan.describe(root, devices=False)
    check("followed", _names(facts) == FOUR, (_names(facts), facts.notes))
    check("both kept", facts.app.get("applied") == ["gradle/common.gradle", "gradle/flavors.gradle"],
          facts.app)


# --- what is not read ----------------------------------------------------------------------

def test_a_script_that_applies_itself_is_read_once(tmp_path: Path) -> None:
    root = repo(tmp_path, 'apply from: "../flavors.gradle"\napply from: "build.gradle"\n',
                {"flavors.gradle": 'apply from: "../flavors.gradle"\napply from: "../other.gradle"\n' + FLAVORS,
                 "other.gradle": 'apply from: "../flavors.gradle"\n'})
    facts = scan.describe(root, devices=False)
    check("the four variants", _names(facts) == FOUR, _names(facts))
    check("each file once, the module's own not among them",
          facts.app.get("applied") == ["flavors.gradle", "other.gradle"], facts.app)


def test_a_url_is_said_and_not_read(tmp_path: Path) -> None:
    root = repo(tmp_path, "apply from: 'https://example.com/flavors.gradle'\n", {})
    facts = scan.describe(root, devices=False)
    check("no flavours", _names(facts) == {"debug", "release"}, _names(facts))
    said = [n for n in facts.notes if n.startswith("app/build.gradle applies scripts")]
    check("a note says it is not read, and why", said == [
        "app/build.gradle applies scripts this does not read: `apply from: 'https://example.com/flavors.gradle'` "
        "in app/build.gradle, a URL. What they set of flavours and build types is not in the variants below"],
        facts.notes)
    check("nothing kept", not facts.app.get("applied"), facts.app)


def test_a_file_outside_the_repository_is_not_read(tmp_path: Path) -> None:
    write(tmp_path, "outside.gradle", FLAVORS)
    root = repo(tmp_path / "repo", 'apply from: "../../outside.gradle"\napply from: "../gone.gradle"\n', {})
    facts = scan.describe(root, devices=False)
    check("no flavours", _names(facts) == {"debug", "release"}, _names(facts))
    note = next((n for n in facts.notes if "apply from" in n), "")
    check("the file outside is said", "../../outside.gradle" in note and "not in the repository" in note,
          facts.notes)
    check("so is the one that is not there", "../gone.gradle" in note, facts.notes)


def test_a_path_not_read_is_said(tmp_path: Path) -> None:
    root = repo(tmp_path, 'apply from: "${gradleScripts}/flavors.gradle"\n', {})
    facts = scan.describe(root, devices=False)
    note = next((n for n in facts.notes if "apply from" in n), "")
    check("said", "${gradleScripts}/flavors.gradle" in note, facts.notes)


# --- the page reads the repository again when one changes -----------------------------------

def test_an_applied_script_counts_by_its_contents(tmp_path: Path) -> None:
    root = _issue(tmp_path)
    facts = scan.describe(root, devices=False)
    counts = scan_cache.watched(root, facts)
    check("the applied scripts count", counts("flavors.gradle") and counts("shared.gradle"))
    check("another script at the root does not", not counts("other.gradle"))


def test_a_benchmark_modules_applied_script_counts_too(tmp_path: Path) -> None:
    from tests.test_install_task_measured import repo as benchmark_repo
    root = benchmark_repo(tmp_path)
    script = root / "macrobenchmark/build.gradle"
    script.write_text('apply from: "$rootDir/benchmark.gradle"\n' + script.read_text(encoding="utf-8"),
                      encoding="utf-8")
    write(root, "benchmark.gradle", "android { }\n")
    facts = scan.describe(root, devices=False)
    check("kept with the module", facts.benchmarks[0].get("applied") == ["benchmark.gradle"], facts.benchmarks)
    check("counts by its contents", scan_cache.watched(root, facts)("benchmark.gradle"))


# --- how far it is followed -----------------------------------------------------------------

def test_a_chain_and_a_fan_of_scripts_end(tmp_path: Path) -> None:
    chain = {f"gradle/s{i}.gradle": f'apply from: "../gradle/s{i + 1}.gradle"\n' for i in range(20)}
    root = repo(tmp_path / "chain", 'apply from: "../gradle/s0.gradle"\n', chain)
    applied = scan.describe(root, devices=False).app["applied"]
    check("nine deep, then no further", applied == [f"gradle/s{i}.gradle" for i in range(9)], applied)
    fan = {f"gradle/f{i}.gradle": "" for i in range(40)}
    root = repo(tmp_path / "fan", "".join(f'apply from: "../gradle/f{i}.gradle"\n' for i in range(40)), fan)
    applied = scan.describe(root, devices=False).app["applied"]
    check("no more than the cap", len(applied) == scan._APPLIED_MAX, applied)
