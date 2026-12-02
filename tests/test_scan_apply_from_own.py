"""What a script applied with `apply from:` declares is the module's own (#1226).

`scan` follows `apply from:` since #1103, and read the applied script as it
reads a convention plugin: a variant filter in it was said as one that "may
include some that are not built", for a benchmark module every task became
unsure; a literal `applicationId` in it was "set in a way not read"; and
flavours declared partly in the module and partly in the applied script gave
half the variants, since the module's own `productFlavors` was taken alone.

Gradle runs an applied script against the module, where the `apply from:`
stands: what it declares is read as if it were written there, with the file
named. A convention plugin is still read as before: it is applied to modules
of every kind, and which of them its filter is for is not in its text.
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from echolot import scan  # noqa: E402
from tests.support import check  # noqa: E402
from tests.test_mark_edits import LAUNCHER, manifest, write  # noqa: E402
from tests.test_scan_variant_filters import APP as FILTERED_APP  # noqa: E402
from tests.test_scan_variant_filters import FILTER, TASK  # noqa: E402
from tests.test_scan_variant_filters import repo as filtered_repo  # noqa: E402

NOT_READ = "decides which variants are built in a way not read"


def _app(root: Path, script: str, files: dict[str, str], kotlin: bool = False) -> Path:
    write(root, "settings.gradle.kts" if kotlin else "settings.gradle",
          'include(":app")\n' if kotlin else "include ':app'\n")
    write(root, "build.gradle.kts" if kotlin else "build.gradle", "")
    write(root, "app/build.gradle.kts" if kotlin else "app/build.gradle", script)
    write(root, "app/src/main/AndroidManifest.xml", manifest('<profileable android:shell="true" />', LAUNCHER))
    write(root, "app/src/main/java/com/example/app/MainActivity.java",
          "package com.example.app;\nclass MainActivity {}\n")
    for rel, text in files.items():
        write(root, rel, text)
    return root


def _names(facts: scan.Facts) -> set[str]:
    return {v["name"] for v in facts.variants}


# --- 1. a variant filter -------------------------------------------------------------------

_APP_FILTER = """
android {
    variantFilter { variant ->
        def names = variant.flavors*.name
        if (names.contains("fdroid") && variant.buildType.name == "debug") {
            setIgnore(true)
        }
    }
}
"""


def test_the_app_s_filter_in_an_applied_script_leaves_its_variants_out(tmp_path: Path) -> None:
    filter_start = FILTERED_APP.index("    variantFilter")
    script = FILTERED_APP[:filter_start] + "}\napply from: 'variants.gradle'\n"
    root = filtered_repo(tmp_path, app=script)
    write(root, "app/variants.gradle", _APP_FILTER)
    facts = scan.describe(root, devices=False)
    names = _names(facts)
    check("no fdroidDebug", "fdroidDebug" not in names and "internalDebug" in names, names)
    check("said where, by the applied file", facts.app.get("variants_off") == {
        "names": ["fdroidDebug"], "by": "variantFilter in app/variants.gradle"}, facts.app)
    text = scan.render(facts)
    check("in the output", "`fdroidDebug` is not built: variantFilter in app/variants.gradle turns it off."
          in text, text)
    check("and not said as a filter not read", NOT_READ not in text, text)


def test_kotlin_a_filter_in_an_applied_script(tmp_path: Path) -> None:
    root = _app(tmp_path, 'plugins { id("com.android.application") }\n'
                          'android {\n    namespace = "com.example.app"\n'
                          '    defaultConfig { applicationId = "com.example.app" }\n}\n'
                          'apply(from = "$rootDir/gradle/variants.gradle.kts")\n',
                {"gradle/variants.gradle.kts":
                 'androidComponents {\n    beforeVariants(selector().withBuildType("debug")) { it.enable = false }\n}\n'},
                kotlin=True)
    facts = scan.describe(root, devices=False)
    check("debug is off", _names(facts) == {"release"}, _names(facts))
    check("by the applied file", facts.app.get("variants_off", {}).get("by")
          == "beforeVariants in gradle/variants.gradle.kts", facts.app)
    check("not said as not read", NOT_READ not in scan.render(facts), scan.render(facts))


def test_a_filter_in_the_module_and_one_in_an_applied_script(tmp_path: Path) -> None:
    root = _app(tmp_path, 'plugins { id("com.android.application") }\n'
                          'android {\n    namespace = "com.example.app"\n'
                          '    defaultConfig { applicationId = "com.example.app" }\n'
                          '    buildTypes { create("beta") { initWith(getByName("release")) } }\n}\n'
                          'androidComponents {\n'
                          '    beforeVariants(selector().withBuildType("beta")) { it.enable = false }\n}\n'
                          'apply(from = "variants.gradle.kts")\n',
                {"app/variants.gradle.kts":
                 'androidComponents {\n    beforeVariants(selector().withBuildType("debug")) { it.enable = false }\n}\n'},
                kotlin=True)
    facts = scan.describe(root, devices=False)
    check("both are off", _names(facts) == {"release"}, _names(facts))
    check("each by its file", facts.app.get("variants_off") == {
        "names": ["debug", "beta"],
        "by": "beforeVariants in app/build.gradle.kts and beforeVariants in app/variants.gradle.kts"}
        or facts.app.get("variants_off") == {
        "names": ["beta", "debug"],
        "by": "beforeVariants in app/build.gradle.kts and beforeVariants in app/variants.gradle.kts"}, facts.app)


def test_a_filter_in_an_if_not_read_in_an_applied_script_drops_nothing(tmp_path: Path) -> None:
    """#1147's `if` in the applied script: the filter may not run."""
    root = _app(tmp_path, "apply plugin: 'com.android.application'\n"
                          "apply from: 'ci.gradle'\n"
                          "android {\n    namespace 'com.example.app'\n"
                          "    defaultConfig { applicationId 'com.example.app' }\n}\n",
                {"app/ci.gradle": 'androidComponents {\n    if (System.getenv("CI") != null) {\n'
                                  '        beforeVariants(selector().withBuildType("debug")) { it.enable = false }\n'
                                  '    }\n}\n'})
    facts = scan.describe(root, devices=False)
    check("nothing is dropped", _names(facts) == {"debug", "release"}, _names(facts))
    text = scan.render(facts)
    check("the note names the applied file and quotes the if",
          "beforeVariants in app/ci.gradle turns variants off by a condition not read here, "
          '`if (System.getenv("CI") != null)`' in text, text)
    check("and not as a filter not read", NOT_READ not in text, text)


def test_a_filter_on_a_gradle_property_in_an_applied_script(tmp_path: Path) -> None:
    """#1104's `if` on a property, in the applied script: the draft passes it."""
    root = _app(tmp_path, "apply plugin: 'com.android.application'\n"
                          "android {\n    namespace 'com.example.app'\n"
                          "    defaultConfig { applicationId 'com.example.app' }\n"
                          "    buildTypes { benchmark { initWith release } }\n}\n"
                          "apply from: 'bench.gradle'\n",
                {"app/bench.gradle": "androidComponents {\n    if (!project.hasProperty('benchmark')) {\n"
                                     "        beforeVariants(selector().withBuildType('benchmark')) "
                                     "{ it.enable = false }\n    }\n}\n"})
    facts = scan.describe(root, devices=False)
    needs = facts.app.get("needs") or {}
    check("the property the draft passes", needs.get("property") == "benchmark"
          and needs.get("variants") == ["benchmark"], facts.app)
    check("said by the applied file", needs.get("by") == "beforeVariants in app/bench.gradle", needs)
    check("the variant stays", "benchmark" in _names(facts), _names(facts))


def test_a_benchmark_module_s_filter_in_an_applied_script(tmp_path: Path) -> None:
    root = filtered_repo(tmp_path, filter='apply from: "$rootDir/benchmark-filter.gradle"')
    write(root, "benchmark-filter.gradle", FILTER)
    facts = scan.describe(root, devices=False)
    b = facts.benchmarks[0]
    check("benchmarkRelease is off, nothing unsure", b["off"] == ["benchmarkRelease"] and not b["unsure"], b)
    check("no condition said unread", not b.get("filter_unread"), b)
    check("the tasks are those it builds",
          scan.gradle_tasks(b, facts.variants) == [TASK.format("Release"), TASK.format("NonMinifiedRelease")],
          scan.gradle_tasks(b, facts.variants))
    text = scan.render(facts)
    check("the output names the applied file",
          "- beforeVariants in benchmark-filter.gradle turns off `benchmarkRelease`: gradle has no "
          "`:macrobenchmark:connectedBenchmarkReleaseAndroidTest`" in text, text)


def test_a_convention_plugin_s_filter_is_still_not_read(tmp_path: Path) -> None:
    """What #1226 leaves as it was: a plugin is for modules of every kind."""
    root = _app(tmp_path, 'plugins {\n    id("com.android.application")\n    id("example.variants")\n}\n'
                          'android {\n    namespace = "com.example.app"\n'
                          '    defaultConfig { applicationId = "com.example.app" }\n}\n',
                {"settings.gradle.kts": 'pluginManagement { includeBuild("build-logic") }\ninclude(":app")\n',
                 "build-logic/build.gradle.kts": "plugins { `kotlin-dsl` }\n",
                 "build-logic/src/main/kotlin/example.variants.gradle.kts":
                 'androidComponents {\n    beforeVariants(selector().withBuildType("debug")) { it.enable = false }\n}\n'},
                kotlin=True)
    facts = scan.describe(root, devices=False)
    check("debug stays", _names(facts) == {"debug", "release"}, _names(facts))
    check("and the note says it is not read", NOT_READ in scan.render(facts), scan.render(facts))


# --- 2. a literal applicationId -------------------------------------------------------------

_IDS = "android {\n    defaultConfig {\n        applicationId \"com.example.app\"\n    }\n}\n"
_IDS_KTS = 'android {\n    defaultConfig {\n        applicationId = "com.example.app"\n    }\n}\n'


def test_an_applicationid_in_an_applied_script_is_taken(tmp_path: Path) -> None:
    root = _app(tmp_path, "apply plugin: 'com.android.application'\napply from: '../ids.gradle'\n"
                          "android { namespace 'com.example.ns' }\n", {"ids.gradle": _IDS})
    facts = scan.describe(root, devices=False)
    check("the applicationId is the applied script's", facts.app["application_id"] == "com.example.app"
          and "application_id_by" not in facts.app, facts.app)
    check("said where", facts.app.get("application_id_from") == "set in ids.gradle", facts.app)
    check("every variant installs as it", {v["application_id"] for v in facts.variants} == {"com.example.app"},
          facts.variants)
    text = scan.render(facts)
    check("not said as unread", "set where this does not read it" not in text
          and "could not be read" not in text, text)
    check("the draft names it", 'package: com.example.app' in "\n".join(scan.skeleton(facts)),
          scan.skeleton(facts))


def test_kotlin_an_applicationid_in_an_applied_script(tmp_path: Path) -> None:
    root = _app(tmp_path, 'plugins { id("com.android.application") }\napply(from = "ids.gradle.kts")\n'
                          'android { namespace = "com.example.ns" }\n', {"app/ids.gradle.kts": _IDS_KTS},
                kotlin=True)
    facts = scan.describe(root, devices=False)
    check("taken", facts.app["application_id"] == "com.example.app", facts.app)


def test_the_later_applicationid_wins_as_gradle_runs_them(tmp_path: Path) -> None:
    own = "android {\n    namespace 'com.example.ns'\n    defaultConfig { applicationId 'com.example.own' }\n}\n"
    after = _app(tmp_path / "after", "apply plugin: 'com.android.application'\n" + own
                 + "apply from: '../ids.gradle'\n", {"ids.gradle": _IDS})
    facts = scan.describe(after, devices=False)
    check("an applied script after the module's own sets it last", facts.app["application_id"]
          == "com.example.app", facts.app)
    before = _app(tmp_path / "before", "apply plugin: 'com.android.application'\napply from: '../ids.gradle'\n"
                  + own, {"ids.gradle": _IDS})
    facts = scan.describe(before, devices=False)
    check("the module's own after it sets it last", facts.app["application_id"] == "com.example.own"
          and not facts.app.get("application_id_from"), facts.app)


def test_an_applicationid_an_applied_script_sets_in_a_way_not_read_is_still_said(tmp_path: Path) -> None:
    root = _app(tmp_path, "apply plugin: 'com.android.application'\napply from: '../ids.gradle'\n"
                          "android { namespace 'com.example.ns' }\n",
                {"ids.gradle": "android { defaultConfig { applicationId computeId() } }\n"})
    facts = scan.describe(root, devices=False)
    check("no namespace taken for it", facts.app.get("application_id") is None, facts.app)
    check("said as set in a way not read, in the applied file",
          "ids.gradle" in (facts.app.get("application_id_unread") or facts.app.get("application_id_seen") or ""),
          facts.app)


# --- 3. flavours across both scripts ----------------------------------------------------------

_MODULE_FLAVORS = """apply plugin: 'com.android.application'
apply from: '../stores.gradle'
android {
    namespace 'com.example.app'
    defaultConfig { applicationId 'com.example.app' }
    flavorDimensions "tier", "store"
    productFlavors {
        free { dimension "tier" }
        paid { dimension "tier" }
    }
}
"""
_STORES = """android {
    productFlavors {
        play { dimension "store" }
        fdroid { dimension "store" }
    }
}
"""


def test_flavours_in_the_module_and_an_applied_script_are_merged(tmp_path: Path) -> None:
    facts = scan.describe(_app(tmp_path, _MODULE_FLAVORS, {"stores.gradle": _STORES}), devices=False)
    check("four flavours", [f["name"] for f in facts.flavors] == ["free", "paid", "play", "fdroid"],
          facts.flavors)
    want = {f"{t}{s}{b}" for t in ("free", "paid") for s in ("Play", "Fdroid") for b in ("Debug", "Release")}
    check("every variant", _names(facts) == want, sorted(_names(facts)))
    check("the applied ones say their file", {f["name"]: f.get("file") for f in facts.flavors}
          == {"free": None, "paid": None, "play": "stores.gradle", "fdroid": "stores.gradle"}, facts.flavors)
    text = scan.render(facts)
    check("the words say a script it applies registers them",
          "`play`, `fdroid` are not in app/build.gradle: a script it applies registers them, in stores.gradle."
          in text, text)


def test_kotlin_a_dimension_of_the_module_and_one_of_an_applied_script(tmp_path: Path) -> None:
    module = ('plugins { id("com.android.application") }\n'
              'android {\n    namespace = "com.example.app"\n'
              '    defaultConfig { applicationId = "com.example.app" }\n'
              '    flavorDimensions += listOf("tier")\n'
              '    productFlavors {\n        create("free") { dimension = "tier" }\n'
              '        create("paid") { dimension = "tier" }\n    }\n}\n'
              'apply(from = "stores.gradle.kts")\n')
    stores = ('android {\n    flavorDimensions += "store"\n    productFlavors {\n'
              '        create("play") { dimension = "store" }\n        create("fdroid") { dimension = "store" }\n'
              '    }\n}\n')
    facts = scan.describe(_app(tmp_path, module, {"app/stores.gradle.kts": stores}, kotlin=True), devices=False)
    want = {f"{t}{s}{b}" for t in ("free", "paid") for s in ("Play", "Fdroid") for b in ("Debug", "Release")}
    check("every variant, the module's dimension first", _names(facts) == want, sorted(_names(facts)))


def test_a_flavour_an_applied_script_configures_further_is_one(tmp_path: Path) -> None:
    module = _MODULE_FLAVORS.replace("'../stores.gradle'", "'../suffix.gradle'")
    suffix = 'android {\n    productFlavors {\n        paid { applicationIdSuffix ".paid" }\n    }\n}\n'
    facts = scan.describe(_app(tmp_path, module, {"suffix.gradle": suffix}), devices=False)
    check("two flavours, not three", [f["name"] for f in facts.flavors] == ["free", "paid"], facts.flavors)
    paid = {v["application_id"] for v in facts.variants if v["name"].startswith("paid")}
    check("paid takes the applied suffix", paid == {"com.example.app.paid"}, facts.variants)
