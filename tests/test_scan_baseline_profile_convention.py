#!/usr/bin/env python3
"""`echolot scan` where androidx.baselineprofile comes through a convention plugin (#1146).

A module that applies the plugin in its own script gets the build types the
plugin adds, `benchmarkRelease` and `nonMinifiedRelease` (#906). A module
that gets it through a convention plugin did not: on the app and on the test
module only the script itself was read for it. `scan` started from the app's
`storeRelease`, named its mapping, and drafted
`:benchmarks:connectedStoreReleaseAndroidTest`, which does not run the build
the repository measures on.

The fixture is the issue's: an app and a `com.android.test` module, each
applying a convention plugin of `build-logic` that applies
androidx.baselineprofile; the test module's variants exist only with
`-Pbenchmark=true`.
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from echolot import project_setup, scan  # noqa: E402
from tests.support import check  # noqa: E402

APP_PLUGIN = "build-logic/src/main/kotlin/AppConventionPlugin.kt"
BENCH_PLUGIN = "build-logic/src/main/kotlin/BenchmarkConventionPlugin.kt"
TASK = ":benchmarks:connectedStoreBenchmarkReleaseAndroidTest"
MAPPING = "app/build/outputs/mapping/storeBenchmarkRelease/mapping.txt"

CATALOG = """
[versions]
benchmark = "1.5.0"

[plugins]
android-application = { id = "com.android.application", version = "9.0.0" }
android-test = { id = "com.android.test", version = "9.0.0" }
androidx-baselineprofile = { id = "androidx.baselineprofile", version.ref = "benchmark" }
example-application = { id = "com.example.application" }
example-benchmark = { id = "com.example.benchmark" }
"""

BUILD_LOGIC = """
plugins { `kotlin-dsl` }

gradlePlugin {
    plugins {
        register("application") {
            id = "com.example.application"
            implementationClass = "AppConventionPlugin"
        }
        register("benchmark") {
            id = "com.example.benchmark"
            implementationClass = "BenchmarkConventionPlugin"
        }
    }
}
"""

# How each convention plugin applies androidx.baselineprofile: `{applies}`.
APP_CONVENTION = """
import org.gradle.api.Plugin
import org.gradle.api.Project

class AppConventionPlugin : Plugin<Project> {
    override fun apply(target: Project): Unit = with(target) {
        pluginManager.apply("com.android.application")
        {applies}
    }
}
"""

BENCH_CONVENTION = """
import org.gradle.api.Plugin
import org.gradle.api.Project

class BenchmarkConventionPlugin : Plugin<Project> {
    override fun apply(target: Project): Unit = with(target) {
        pluginManager.apply("com.android.test")
        {applies}
        androidComponents {
            if (!providers.gradleProperty("benchmark").isPresent) {
                beforeVariants { it.enable = false }
            }
        }
    }
}
"""

BY_ID = 'pluginManager.apply("androidx.baselineprofile")'

APP = """
plugins { alias(libs.plugins.example.application) }

android {
    namespace = "com.example.app"
    defaultConfig { applicationId = "com.example.app" }
    flavorDimensions += "channel"
    productFlavors { create("store") { dimension = "channel" } }
    buildTypes { release { isMinifyEnabled = true } }
}
"""

BENCH_SCRIPT = """
plugins { alias(libs.plugins.example.benchmark) }

android {
    namespace = "com.example.benchmarks"
    targetProjectPath = ":app"
}
"""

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

BENCH = """
package com.example.benchmarks

import androidx.benchmark.macro.StartupMode
import androidx.benchmark.macro.StartupTimingMetric
import androidx.benchmark.macro.junit4.MacrobenchmarkRule
import org.junit.Rule
import org.junit.Test

class StartupBenchmarks {
    @get:Rule val rule = MacrobenchmarkRule()

    @Test
    fun startup() = rule.measureRepeated(
        packageName = "com.example.app",
        metrics = listOf(StartupTimingMetric()),
        startupMode = StartupMode.COLD,
        iterations = 10,
    ) { startActivityAndWait() }
}
"""


def repo(root: Path, *, app_applies: str = BY_ID, bench_applies: str = BY_ID,
         app: str = APP, bench_script: str = BENCH_SCRIPT, extra: dict[str, str] | None = None) -> Path:
    files = {
        "settings.gradle.kts": 'pluginManagement { includeBuild("build-logic") }\ninclude(":app", ":benchmarks")\n',
        "build.gradle.kts": "",
        "gradle/libs.versions.toml": CATALOG,
        "build-logic/build.gradle.kts": BUILD_LOGIC,
        APP_PLUGIN: APP_CONVENTION.replace("{applies}", app_applies),
        BENCH_PLUGIN: BENCH_CONVENTION.replace("{applies}", bench_applies),
        "app/build.gradle.kts": app,
        "app/src/main/AndroidManifest.xml": MANIFEST,
        "app/src/main/kotlin/com/example/app/MainActivity.kt": "package com.example.app\n\nclass MainActivity\n",
        "benchmarks/build.gradle.kts": bench_script,
        "benchmarks/src/main/kotlin/com/example/benchmarks/StartupBenchmarks.kt": BENCH,
        **(extra or {}),
    }
    for rel, text in files.items():
        path = root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
    return root


def _draft(facts: scan.Facts) -> str:
    return "\n".join(scan.skeleton(facts)) + "\n"


def _measured(root: Path) -> tuple[list[str], str, str]:
    """The app's build types, the variant `scan` starts from, the draft's task."""
    facts = scan.describe(root, devices=False)
    chosen = scan.preferred(facts.variants)
    drafted = project_setup.draft(facts)
    task = drafted["raw"]["runner"]["gradle_task"] if drafted.get("can") else None
    return [b["name"] for b in facts.build_types], (chosen or {}).get("name"), task


# --- the issue's fixture -----------------------------------------------------------

def test_the_app_gets_the_build_types_the_plugin_adds(tmp_path: Path) -> None:
    facts = scan.describe(repo(tmp_path), devices=False)
    names = [b["name"] for b in facts.build_types]
    check("benchmarkRelease and nonMinifiedRelease beside release and debug",
          sorted(names) == ["benchmarkRelease", "debug", "nonMinifiedRelease", "release"], names)
    chosen = scan.preferred(facts.variants)
    check("it starts from storeBenchmarkRelease", chosen["name"] == "storeBenchmarkRelease",
          [v["name"] for v in facts.variants])
    check("whose mapping is its own", chosen["mapping"] == MAPPING, chosen)


def test_the_test_module_gets_them_too_and_runs_the_benchmark_build(tmp_path: Path) -> None:
    facts = scan.describe(repo(tmp_path), devices=False)
    b = facts.benchmarks[0]
    check("the module has the plugin", b["baseline_profile"] is True, b)
    check("and its build types", b["build_types"] == ["benchmarkRelease", "nonMinifiedRelease"], b)
    check("the task of the benchmark build is there",
          TASK in scan.gradle_tasks(b, facts.variants), scan.gradle_tasks(b, facts.variants))
    check("and is the one measured",
          scan.measuring_task(b, facts.variants, scan.preferred(facts.variants)) == TASK,
          scan.gradle_tasks(b, facts.variants))


def test_scan_s_draft_runs_the_benchmark_build_with_the_property(tmp_path: Path) -> None:
    text = _draft(scan.describe(repo(tmp_path), devices=False))
    check("its mapping", f"  mapping: {MAPPING}\n" in text, text)
    check("its task", f'  gradle_task: "{TASK}"\n' in text, text)
    check("with the property its variants need", '    - "-Pbenchmark=true"\n' in text, text)
    check("the runner says where the module's build types come from",
          f"; androidx.baselineprofile, applied in {BENCH_PLUGIN}, which the plugin `com.example.benchmark` "
          "benchmarks/build.gradle.kts applies runs, gives the module its build types" in text, text)


def test_the_set_it_up_draft_is_the_same(tmp_path: Path) -> None:
    drafted = project_setup.draft(scan.describe(repo(tmp_path), devices=False))
    check("it can", drafted["can"] and drafted["mode"] == "gradle", drafted)
    check("the build measured", drafted["variant"] == "storeBenchmarkRelease", drafted["variant"])
    runner = drafted["raw"]["runner"]
    check("the task and the property", runner["gradle_task"] == TASK
          and runner["gradle_args"][0] == "-Pbenchmark=true", runner)
    check("the mapping", drafted["raw"]["project"]["mapping"] == MAPPING, drafted["raw"]["project"])


def test_scan_says_where_the_app_s_build_types_come_from(tmp_path: Path) -> None:
    text = scan.render(scan.describe(repo(tmp_path), devices=False))
    check("the plugin applied through the convention plugin, by its file and the plugin the script applies",
          "`benchmarkRelease`, `nonMinifiedRelease` are not in app/build.gradle.kts: androidx.baselineprofile, "
          f"applied in {APP_PLUGIN}, which the plugin `com.example.application` app/build.gradle.kts applies "
          "runs, adds them for each build type that is not debuggable" in text, text)
    check("start from the benchmark build", "Start from **storeBenchmarkRelease**" in text, text)


def test_the_install_task_and_how_it_signs_are_the_benchmark_build_s(tmp_path: Path) -> None:
    """#1205 and #1214: the CLI's install line names the measured variant's
    task, and it is a release-like build the plugin signs as release does."""
    root = repo(tmp_path)
    facts = scan.describe(root, devices=False)
    installs = scan.installs(root, "com.example.app", facts)
    check("the benchmark build first, the one for profiles not at all",
          [i.task for i in installs] == [":app:installStoreBenchmarkRelease", ":app:installStoreRelease"],
          [i.task for i in installs])
    chosen = scan.preferred(facts.variants)
    check("the page's task is the same", scan.install_of(facts, chosen).task == installs[0].task,
          scan.install_of(facts, chosen))
    check("signed as release is: no signing arguments where release needs none",
          installs[0].line == ":app:installStoreBenchmarkRelease", installs[0])


# --- how the convention plugin applies it --------------------------------------------

def test_by_its_catalog_name(tmp_path: Path) -> None:
    for name, applies in (
            ("provider", "pluginManager.apply(libs.plugins.androidx.baselineprofile.get().pluginId)"),
            ("with", "with(pluginManager) { apply(libs.plugins.androidx.baselineprofile.get().pluginId) }"),
            ("find", 'pluginManager.apply(libs.findPlugin("androidx-baselineprofile").get().get().pluginId)'),
            ("kotlin-apply", 'apply(plugin = "androidx.baselineprofile")')):
        types, chosen, task = _measured(repo(tmp_path / name, app_applies=applies, bench_applies=applies))
        check(f"{name}: the build types", "benchmarkRelease" in types, types)
        check(f"{name}: the variant and the task", (chosen, task) == ("storeBenchmarkRelease", TASK), (chosen, task))


def test_by_a_plugin_the_convention_plugin_applies(tmp_path: Path) -> None:
    logic = BUILD_LOGIC.replace('        register("benchmark") {', '''        register("profiles") {
            id = "com.example.profiles"
            implementationClass = "ProfilesConventionPlugin"
        }
        register("benchmark") {''')
    root = repo(tmp_path, app_applies='pluginManager.apply("com.example.profiles")',
                bench_applies='pluginManager.apply("com.example.profiles")', extra={
                    "build-logic/build.gradle.kts": logic,
                    "build-logic/src/main/kotlin/ProfilesConventionPlugin.kt": (
                        "class ProfilesConventionPlugin : Plugin<Project> {\n"
                        "    override fun apply(target: Project) {\n"
                        "        target.pluginManager.apply(\"androidx.baselineprofile\")\n"
                        "    }\n}\n")})
    types, chosen, task = _measured(root)
    check("the build types", "benchmarkRelease" in types, types)
    check("the variant and the task", (chosen, task) == ("storeBenchmarkRelease", TASK), (chosen, task))
    text = scan.render(scan.describe(root, devices=False))
    check("said where", "androidx.baselineprofile, applied in build-logic/src/main/kotlin/ProfilesConventionPlugin.kt, "
                        "which the plugin `com.example.application` app/build.gradle.kts applies runs" in text, text)


def test_by_a_function_the_convention_plugin_calls(tmp_path: Path) -> None:
    root = repo(tmp_path, app_applies="configureProfiles()", bench_applies="configureProfiles()", extra={
        "build-logic/src/main/kotlin/Profiles.kt": (
            "internal fun Project.configureProfiles() {\n"
            "    pluginManager.apply(\"androidx.baselineprofile\")\n}\n")})
    types, chosen, task = _measured(root)
    check("the build types", "benchmarkRelease" in types, types)
    check("the variant and the task", (chosen, task) == ("storeBenchmarkRelease", TASK), (chosen, task))


def test_by_a_script_applied_with_apply_from(tmp_path: Path) -> None:
    """`scan` follows `apply from:` the way it follows convention plugins
    (#1103), and reads what it runs for the plugin the same way."""
    shared = "../gradle/profiles.gradle"
    root = repo(tmp_path, app_applies="", bench_applies="",
                app=APP.replace("plugins { alias(libs.plugins.example.application) }",
                                f'plugins {{ alias(libs.plugins.example.application) }}\napply(from = "{shared}")'),
                bench_script=BENCH_SCRIPT.replace("plugins { alias(libs.plugins.example.benchmark) }",
                                                  "plugins { alias(libs.plugins.example.benchmark) }\n"
                                                  f'apply(from = "{shared}")'),
                extra={"gradle/profiles.gradle": "apply plugin: 'androidx.baselineprofile'\n"})
    types, chosen, task = _measured(root)
    check("the build types", "benchmarkRelease" in types, types)
    check("the variant and the task", (chosen, task) == ("storeBenchmarkRelease", TASK), (chosen, task))
    text = scan.render(scan.describe(root, devices=False))
    check("said where", "androidx.baselineprofile, applied in gradle/profiles.gradle, which `apply from:` in "
                        "app/build.gradle.kts runs, adds them" in text, text)


def test_the_consumer_part_alone_adds_none(tmp_path: Path) -> None:
    for name, applies in (("id", 'pluginManager.apply("androidx.baselineprofile.consumer")'),
                          ("comment", '// pluginManager.apply("androidx.baselineprofile")'),
                          ("none", "")):
        root = repo(tmp_path / name, app_applies=applies, bench_applies=applies)
        types, chosen, task = _measured(root)
        check(f"{name}: no build type of the plugin's", types == ["release", "debug"], types)
        check(f"{name}: release, as before", (chosen, task) == (
            "storeRelease", ":benchmarks:connectedStoreReleaseAndroidTest"), (chosen, task))
        facts = scan.describe(root, devices=False)
        check(f"{name}: the module has none either", facts.benchmarks[0]["baseline_profile"] is False,
              facts.benchmarks[0])


def test_on_the_app_alone_the_test_module_runs_the_variant_it_falls_back_to(tmp_path: Path) -> None:
    """Applied to the app only: the app has `storeBenchmarkRelease`, and the
    test module, which has none of the plugin's, still has its release."""
    facts = scan.describe(repo(tmp_path, bench_applies=""), devices=False)
    check("the app has them", "benchmarkRelease" in [b["name"] for b in facts.build_types], facts.build_types)
    check("the module has none", facts.benchmarks[0]["baseline_profile"] is False, facts.benchmarks[0])


# --- the plugin in each module's own script drafts what it drafted before -----------------

# What main drafts for it, to the byte.
DIRECT_DRAFT = """project:
  package: com.example.app
  process: "com.example.app*"
  mapping: app/build/outputs/mapping/storeBenchmarkRelease/mapping.txt
  _source: derived
  _evidence: "applicationId in app/build.gradle.kts, variant storeBenchmarkRelease, whose benchmarkRelease androidx.baselineprofile adds — the others: storeRelease, storeDebug, storeNonMinifiedRelease; the mapping, written when the variant is built: minifyEnabled in buildTypes.release of app/build.gradle.kts, which androidx.baselineprofile's benchmarkRelease starts from"

scenario:
  name: startup
  window: {name: launch, _source: derived, _evidence: "StartupTimingMetric in benchmarks/src/main/kotlin/com/example/benchmarks/StartupBenchmarks.kt: the benchmark measures the launch, and the runner below runs it; the trace decides the end: the launch's end as the platform records it, or the app's reportFullyDrawn when that comes later, and the report says which (window.defined_by)"}

runner:
  mode: gradle
  gradle_task: ":benchmarks:connectedStoreBenchmarkReleaseAndroidTest"
  gradle_args:
    - "-Pbenchmark=true"
    - "-Pandroid.testInstrumentationRunnerArguments.class=com.example.benchmarks.StartupBenchmarks"
    - "-Pandroid.injected.androidTest.leaveApksInstalledAfterRun=true"
  _evidence: "MacrobenchmarkRule in benchmarks/src/main/kotlin/com/example/benchmarks/StartupBenchmarks.kt; androidx.baselineprofile in its build script gives the module its build types; gradle_args pass -Pbenchmark=true: without it, beforeVariants in build-logic/src/main/kotlin/BenchmarkConventionPlugin.kt, which the plugin `com.example.benchmark` benchmarks/build.gradle.kts applies runs, turns the module's variants off (if (!providers.gradleProperty('benchmark').isPresent)); -Pandroid.injected.androidTest.leaveApksInstalledAfterRun=true in gradle_args keeps the build the round measured on the phone after it (Android Gradle plugin 8.2 and later): without it the connected test task removes the app it tested when it ends, and the app's data with it"

instrumentation:
  allowed:
    - "app/src/main"
    - "benchmarks/src/main"
  temp_prefix: AGENTTMP_
  cleanup: always
"""


def _direct(root: Path) -> Path:
    return repo(root, app_applies="", bench_applies="",
                app=APP.replace("plugins { alias(libs.plugins.example.application) }",
                                "plugins {\n    alias(libs.plugins.example.application)\n"
                                "    alias(libs.plugins.androidx.baselineprofile)\n}"),
                bench_script=BENCH_SCRIPT.replace("plugins { alias(libs.plugins.example.benchmark) }",
                                                  "plugins {\n    alias(libs.plugins.example.benchmark)\n"
                                                  '    id("androidx.baselineprofile")\n}'))


def test_in_each_module_s_own_script_the_draft_is_unchanged(tmp_path: Path) -> None:
    text = _draft(scan.describe(_direct(tmp_path), devices=False))
    check("the same bytes as before", text == DIRECT_DRAFT, text)


def test_the_install_lines_are_those_of_the_plugin_in_the_script(tmp_path: Path) -> None:
    """With `release` unsigned on one branch too: the lines `mark --apply`
    and the page name, how each signs, are the same either way."""
    unsigned = 'if (System.getenv("CI") == null) signingConfig = null'
    for name, make in (("direct", _direct), ("convention", repo)):
        lines = {}
        for how in ("signed", "unsigned"):
            root = make(tmp_path / name / how)
            if how == "unsigned":
                script = root / "app/build.gradle.kts"
                script.write_text(script.read_text(encoding="utf-8").replace(
                    "isMinifyEnabled = true }", f"isMinifyEnabled = true; {unsigned} }}"), encoding="utf-8")
            facts = scan.describe(root, devices=False)
            release = next(b for b in facts.build_types if b["name"] == "release")
            check(f"{name}, {how}: the one-line `if` is a branch",
                  release.get("signing") == (None if how == "signed" else "null in a branch"), release)
            lines[how] = ([i.line for i in scan.installs(root, "com.example.app", facts)],
                          scan.install_of(facts, scan.preferred(facts.variants)).line)
        if name == "direct":
            expected = lines
        check(f"{name}: as with the plugin in the script", lines == expected, (lines, expected))
