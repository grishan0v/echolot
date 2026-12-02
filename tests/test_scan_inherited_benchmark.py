#!/usr/bin/env python3
"""`echolot scan` and a benchmark kept in a class that cannot run by itself (#1104).

A repository of several apps kept its startup benchmark in `abstract class
BaseStartupBenchmarks` of a shared library, and each app's test module ran it
as `class StartupBenchmarks : BaseStartupBenchmarks()`. `scan` drafted the
library, with a filter on the abstract class, and never named the modules
that run it. Their variants existed only with `-Pbenchmark=true`, which a
convention plugin reads, and nothing said so.

The doctor check of the same claim builds the repository these tests start
from (`selftest._apps_with_shared_benchmark`); the tests here take each shape
apart.
"""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from echolot import project_setup, scan, scan_cache, selftest  # noqa: E402
from echolot.config import Config  # noqa: E402
from tests.support import check  # noqa: E402
from tests.test_scan_startup_benchmark import KEEP  # noqa: E402

BASE = "benchmarks/src/main/kotlin/com/example/benchmarks/BaseStartupBenchmarks.kt"
ONE = "app-one/benchmarks/src/main/kotlin/com/example/one/benchmarks/StartupBenchmarks.kt"
CLASS_ARG = "-Pandroid.testInstrumentationRunnerArguments.class="


def _write(root: Path, files: dict[str, str]) -> None:
    for rel, text in files.items():
        path = root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")


def _apps(tmp_path: Path, **kwargs) -> scan.Facts:
    selftest._apps_with_shared_benchmark(tmp_path, **kwargs)
    return scan.describe(tmp_path, devices=False)


def _load(tmp_path: Path, facts: scan.Facts) -> Config:
    path = tmp_path / "echolot.yml"
    path.write_text("\n".join(scan.skeleton(facts)) + "\n", encoding="utf-8")
    return Config.load(path)


# --- the classes that run ------------------------------------------------------

def test_each_app_s_test_module_runs_the_class_its_library_keeps(tmp_path):
    facts = _apps(tmp_path)
    modules = [b["module"] for b in facts.benchmarks]
    check("each app's test module is a benchmark, the library none",
          modules == [":app-one:benchmarks", ":app-two:benchmarks"], modules)
    b = facts.benchmarks[0]
    cls = b["classes"][0]
    check("the class that runs, by its own name and file",
          (cls["name"], cls["file"]) == ("com.example.one.benchmarks.StartupBenchmarks", ONE), cls)
    check("what it extends", cls["inherits"] == [{"name": "com.example.benchmarks.BaseStartupBenchmarks",
                                                 "file": BASE}], cls)
    check("its tests and what they measure, from the class it extends",
          cls["tests"] == ["startup"] and cls["kind"] == scan.LAUNCH
          and cls["modes"] == [{"name": "startup", "start": "COLD", "compilation": None}], cls)
    check("the measuring code is the library's",
          cls["measured_in"] == {"name": "BaseStartupBenchmarks", "file": BASE}, cls)
    check("the module, its target and the package it drives",
          (b["dir"], b["target"], b["package_name"]) == ("app-one/benchmarks", ":app-one", "com.example.one"), b)


def test_the_draft_filters_on_the_class_that_runs_with_its_module_s_task(tmp_path):
    facts = _apps(tmp_path)
    cfg = _load(tmp_path, facts)
    draft = "\n".join(scan.skeleton(facts))
    check("the task is the app's test module's",
          cfg.runner["gradle_task"] == ":app-one:benchmarks:connectedReleaseAndroidTest", cfg.runner)
    check("its filter names the class that runs, and the property its variants need goes first",
          cfg.runner["gradle_args"] == ["-Pbenchmark=true",
                                        CLASS_ARG + "com.example.one.benchmarks.StartupBenchmarks", KEEP], cfg.runner)
    check("the window is the launch", cfg.scenario_window == "launch", cfg.raw)
    check("the window's evidence names the class that measures and the one that extends it",
          f"StartupTimingMetric in {BASE} (BaseStartupBenchmarks, which StartupBenchmarks extends): " in draft,
          draft)
    check("so does the runner's, for the rule",
          f'_evidence: "MacrobenchmarkRule in {BASE} (BaseStartupBenchmarks), which StartupBenchmarks in '
          f"{ONE} extends; gradle_args pass -Pbenchmark=true: without it, beforeVariants in "
          "build-logic/src/main/kotlin/BenchmarkConventionPlugin.kt, which the plugin `com.example.benchmark` "
          "app-one/benchmarks/build.gradle.kts applies runs, turns the module's variants off "
          "(if (!isBenchmarkEnabled()))" in draft, draft)


def test_scan_says_what_each_class_extends_and_which_module_it_drafts(tmp_path):
    text = scan.render(_apps(tmp_path))
    check("the class with what it extends",
          f"- `com.example.one.benchmarks.StartupBenchmarks` ({ONE}), which extends "
          f"`com.example.benchmarks.BaseStartupBenchmarks` ({BASE}): startup — measures the launch" in text, text)
    check("the library is no benchmark", "`:benchmarks` —" not in text, text)
    check("which of the two is drafted, and why",
          "- several modules have a macrobenchmark, and `:app-one:benchmarks` is drafted: its targetProjectPath "
          "is `:app-one`, the app module read. The others: `:app-two:benchmarks` (targetProjectPath `:app-two`)"
          in text, text)


def test_the_module_that_drives_the_app_read_comes_first(tmp_path):
    # The settings include the second app alone: it is the one read, and its
    # test module comes after the first's by path.
    facts = _apps(tmp_path, apps=("two",))
    check("the app read", facts.app and facts.app["module"] == ":app-two", facts.app)
    modules = [b["module"] for b in facts.benchmarks]
    check("its benchmark first", modules == [":app-two:benchmarks", ":app-one:benchmarks"], modules)
    check("and the draft's", ":app-two:benchmarks:connectedReleaseAndroidTest" in "\n".join(scan.skeleton(facts)))
    check("said", any(n.startswith("several modules have a macrobenchmark, and `:app-two:benchmarks` is drafted: "
                                   "its targetProjectPath is `:app-two`") for n in facts.notes), facts.notes)


def test_where_none_drives_the_app_read_the_first_found_is_drafted_and_said(tmp_path):
    selftest._apps_with_shared_benchmark(tmp_path)
    for a in ("one", "two"):
        script = tmp_path / f"app-{a}/benchmarks/build.gradle.kts"
        script.write_text(script.read_text(encoding="utf-8").replace(f'":app-{a}"', f'":other-{a}"'),
                          encoding="utf-8")
    facts = scan.describe(tmp_path, devices=False)
    modules = [b["module"] for b in facts.benchmarks]
    check("in the order found", modules == [":app-one:benchmarks", ":app-two:benchmarks"], modules)
    check("said", "several modules have a macrobenchmark, and `:app-one:benchmarks` is drafted, the first found: "
                  "none names `:app-one`, the app module read, in its targetProjectPath. The others: "
                  "`:app-two:benchmarks` (targetProjectPath `:other-two`)" in facts.notes, facts.notes)


def test_the_page_says_which_benchmark_of_several_it_sets_up(tmp_path):
    drafted = project_setup.draft(_apps(tmp_path))
    check("it can", drafted["can"] and drafted["mode"] == "gradle", drafted)
    check("which of the benchmarks, beside which of the apps",
          [line for _, line in drafted["noted"]] == [
              "several modules declare a launcher Activity, and :app-one (app-one) is read: settings.gradle.kts "
              "includes it. The others: :app-two (app-two)",
              "several modules have a macrobenchmark, and `:app-one:benchmarks` is drafted: its targetProjectPath "
              "is `:app-one`, the app module read. The others: `:app-two:benchmarks` (targetProjectPath "
              "`:app-two`)",
              # The other app, the two test modules and the shared library
              # of the benchmarks are no code of the app measured.
              "instrumentation.allowed holds the app module, :app-one, and the modules it depends on, as the build scripts say. "
              "Left out, as code the app does not run: other applications: app-two; test modules "
              "(`com.android.test`): app-one/benchmarks, app-two/benchmarks; not dependencies of the app: "
              "benchmarks"], drafted["noted"])


def test_the_class_a_benchmark_extends_counts_by_its_contents(tmp_path):
    facts = _apps(tmp_path)
    counts = scan_cache.watched(tmp_path, facts)
    check("the library's class, whose tests the benchmark runs", counts(BASE))
    check("the benchmark module's own", counts(ONE))
    check("not another source of the library",
          not counts("benchmarks/src/main/kotlin/com/example/benchmarks/Other.kt"))


# --- classes that cannot run -------------------------------------------------------

def test_a_class_that_cannot_run_and_nothing_extends_is_said_and_not_drafted(tmp_path):
    selftest._apps_with_shared_benchmark(tmp_path)
    for a in ("one", "two"):
        (tmp_path / f"app-{a}/benchmarks/src/main/kotlin/com/example/{a}/benchmarks/StartupBenchmarks.kt").unlink()
    facts = scan.describe(tmp_path, devices=False)
    check("no benchmark", facts.benchmarks == [], facts.benchmarks)
    check("said", f"`com.example.benchmarks.BaseStartupBenchmarks` ({BASE}) has a MacrobenchmarkRule and cannot "
                  "run by itself (abstract), and no class here that extends it runs: no benchmark is drafted "
                  "from it" in facts.notes, facts.notes)
    check("the draft opens the app itself", "  mode: launch" in "\n".join(scan.skeleton(facts)))


def test_a_class_with_the_rule_and_no_test_is_run_by_the_class_that_adds_one(tmp_path):
    _write(tmp_path, {
        "settings.gradle": "include ':app', ':base', ':benchmark'\n",
        "app/build.gradle": "android { defaultConfig { applicationId 'com.example.app' } }\n",
        "app/src/main/AndroidManifest.xml": (
            '<manifest xmlns:android="http://schemas.android.com/apk/res/android"><application>'
            '<activity android:name=".Main"><intent-filter><action android:name="android.intent.action.MAIN" />'
            '<category android:name="android.intent.category.LAUNCHER" /></intent-filter></activity>'
            '</application></manifest>\n'),
        "base/build.gradle": "plugins { id 'com.android.library' }\n",
        "base/src/main/java/com/example/base/StartupBase.kt": (
            "package com.example.base\n\n"
            "open class StartupBase {\n  @get:Rule\n  val rule = MacrobenchmarkRule()\n\n"
            "  fun measure(mode: StartupMode) = rule.measureRepeated(packageName = \"com.example.app\",\n"
            "    metrics = listOf(StartupTimingMetric()), startupMode = mode) { startActivityAndWait() }\n}\n"),
        "benchmark/build.gradle": "plugins { id 'com.android.test' }\nandroid { targetProjectPath ':app' }\n",
        "benchmark/src/main/java/com/example/benchmark/ColdStart.java": (
            "package com.example.benchmark;\n\nimport com.example.base.StartupBase;\n\n"
            "public class ColdStart extends StartupBase {\n"
            "  @Test\n  public void cold() { measure(StartupMode.COLD); }\n}\n"),
    })
    facts = scan.describe(tmp_path, devices=False)
    check("one benchmark, the module that adds the test", [b["module"] for b in facts.benchmarks] == [":benchmark"],
          facts.benchmarks)
    cls = facts.benchmarks[0]["classes"][0]
    check("the class that runs, its test, how it starts the app",
          (cls["name"], cls["tests"], cls["modes"][0]["start"]) == ("com.example.benchmark.ColdStart", ["cold"],
                                                                    "COLD"), cls)
    check("the metric is the base's", cls["kind"] == scan.LAUNCH and cls["measured_in"]["name"] == "StartupBase", cls)
    check("the package the base's code names", facts.benchmarks[0]["package_name"] == "com.example.app",
          facts.benchmarks[0])


def test_a_class_that_cannot_run_between_them_is_followed(tmp_path):
    selftest._apps_with_shared_benchmark(tmp_path)
    _write(tmp_path, {
        "app-one/benchmarks/src/main/kotlin/com/example/one/benchmarks/OneStartup.kt": (
            "package com.example.one.benchmarks\n\nimport com.example.benchmarks.BaseStartupBenchmarks\n\n"
            "abstract class OneStartup : BaseStartupBenchmarks() {\n  fun account() = Unit\n}\n"),
        ONE: "package com.example.one.benchmarks\n\nclass StartupBenchmarks : OneStartup()\n",
    })
    facts = scan.describe(tmp_path, devices=False)
    cls = facts.benchmarks[0]["classes"][0]
    check("the class that runs", cls["name"] == "com.example.one.benchmarks.StartupBenchmarks", cls)
    check("through the one between, to the one with the rule",
          [i["name"] for i in cls["inherits"]] == ["com.example.one.benchmarks.OneStartup",
                                                   "com.example.benchmarks.BaseStartupBenchmarks"], cls)
    check("its test", cls["tests"] == ["startup"], cls)


def test_a_class_of_the_same_name_in_another_package_is_not_the_one_extended(tmp_path):
    selftest._apps_with_shared_benchmark(tmp_path)
    _write(tmp_path, {
        "other/build.gradle.kts": "plugins { id(\"com.android.library\") }\n",
        "other/src/main/kotlin/com/example/other/BaseStartupBenchmarks.kt": (
            "package com.example.other\n\nopen class BaseStartupBenchmarks\n"),
        ONE: ("package com.example.one.benchmarks\n\nimport com.example.other.BaseStartupBenchmarks\n\n"
              "class StartupBenchmarks : BaseStartupBenchmarks()\n"),
    })
    facts = scan.describe(tmp_path, devices=False)
    modules = [b["module"] for b in facts.benchmarks]
    check("only the module that extends the library's", modules == [":app-two:benchmarks"], modules)


def test_a_header_with_type_parameters_a_constructor_and_a_full_name(tmp_path):
    selftest._apps_with_shared_benchmark(tmp_path)
    _write(tmp_path, {ONE: (
        "package com.example.one.benchmarks\n\n"
        "enum class Mode { COLD }\n\n"
        "class StartupBenchmarks<T : Any> @Inject constructor(\n  private val label: String = \"a, b\",\n)"
        " : com.example.benchmarks.BaseStartupBenchmarks(), java.io.Serializable {\n"
        "  fun other() = Mode.COLD\n}\n")})
    facts = scan.describe(tmp_path, devices=False)
    names = [(b["module"], b["classes"][0]["name"]) for b in facts.benchmarks]
    check("read through all of it",
          names == [(":app-one:benchmarks", "com.example.one.benchmarks.StartupBenchmarks"),
                    (":app-two:benchmarks", "com.example.two.benchmarks.StartupBenchmarks")], names)


def test_with_no_app_read_the_first_found_is_drafted_and_said(tmp_path):
    selftest._apps_with_shared_benchmark(tmp_path)
    for a in ("one", "two"):
        (tmp_path / f"app-{a}/src/main/AndroidManifest.xml").unlink()
    facts = scan.describe(tmp_path, devices=False)
    check("no app", facts.app is None, facts.app)
    check("said", any(n.startswith("several modules have a macrobenchmark, and `:app-one:benchmarks` is drafted, "
                                   "the first found. The others: ") for n in facts.notes), facts.notes)


def test_one_concrete_benchmark_drafts_as_it_did(tmp_path):
    # Pinned from `main` before #1104: a class that runs by itself is read as
    # it was, to the byte.
    _write(tmp_path, SINGLE)
    facts = scan.describe(tmp_path, devices=False)
    draft = "\n".join(scan.skeleton(facts))
    check("the same draft", draft == SINGLE_DRAFT, draft)
    check("nothing it extends", "inherits" not in facts.benchmarks[0]["classes"][0], facts.benchmarks)


SINGLE = {
    "settings.gradle": "include ':app', ':benchmark'\n",
    "build.gradle": "",
    "app/build.gradle": (
        "plugins { id 'com.android.application' }\n"
        "android {\n  namespace 'com.example.app'\n  defaultConfig { applicationId 'com.example.app' }\n"
        "  buildTypes { release { minifyEnabled true; signingConfig signingConfigs.debug } }\n}\n"),
    "app/src/main/AndroidManifest.xml": (
        '<manifest xmlns:android="http://schemas.android.com/apk/res/android"><application>'
        '<profileable android:shell="true" /><activity android:name=".MainActivity"><intent-filter>'
        '<action android:name="android.intent.action.MAIN" />'
        '<category android:name="android.intent.category.LAUNCHER" />'
        '</intent-filter></activity></application></manifest>\n'),
    "app/src/main/java/com/example/app/MainActivity.kt": "package com.example.app\n\nclass MainActivity\n",
    "benchmark/build.gradle": (
        "plugins { id 'com.android.test' }\n"
        "android {\n  namespace 'com.example.benchmark'\n  targetProjectPath ':app'\n"
        "  buildTypes { benchmark { matchingFallbacks = ['release'] } }\n}\n"),
    "benchmark/src/main/java/com/example/benchmark/StartupBenchmark.kt": (
        "package com.example.benchmark\n\n"
        "import androidx.benchmark.macro.junit4.MacrobenchmarkRule\n\n"
        "class StartupBenchmark {\n"
        "  @get:Rule\n  val rule = MacrobenchmarkRule()\n\n"
        "  @Test\n  fun startup() = rule.measureRepeated(\n"
        "    packageName = \"com.example.app\",\n"
        "    metrics = listOf(StartupTimingMetric()),\n"
        "    startupMode = StartupMode.COLD,\n"
        "  ) { startActivityAndWait() }\n}\n"),
}

SINGLE_DRAFT = """\
project:
  package: com.example.app
  process: "com.example.app*"
  mapping: app/build/outputs/mapping/release/mapping.txt
  _source: derived
  _evidence: "applicationId in app/build.gradle, variant release — the others: debug; the mapping, written when \
the variant is built: minifyEnabled in buildTypes.release of app/build.gradle"

scenario:
  name: startup
  window: {name: launch, _source: derived, _evidence: "StartupTimingMetric in \
benchmark/src/main/java/com/example/benchmark/StartupBenchmark.kt: the benchmark measures the launch, and the runner \
below runs it; the trace decides the end: the launch's end as the platform records it, or the app's reportFullyDrawn \
when that comes later, and the report says which (window.defined_by)"}

runner:
  mode: gradle
  gradle_task: ":benchmark:connectedBenchmarkAndroidTest"
  gradle_args:
    - "-Pandroid.testInstrumentationRunnerArguments.class=com.example.benchmark.StartupBenchmark"
    - "-Pandroid.injected.androidTest.leaveApksInstalledAfterRun=true"
  _evidence: "MacrobenchmarkRule in benchmark/src/main/java/com/example/benchmark/StartupBenchmark.kt; the module \
declares its own variants; -Pandroid.injected.androidTest.leaveApksInstalledAfterRun=true in gradle_args keeps the \
build the round measured on the phone after it (Android Gradle plugin 8.2 and later): without it the connected test \
task removes the app it tested when it ends, and the app's data with it"

instrumentation:
  allowed:
    - "app/src/main"
  temp_prefix: AGENTTMP_
  cleanup: always"""


# --- variants a Gradle property decides ---------------------------------------------

def _gated(tmp_path: Path, filters: str) -> scan.Facts:
    """The single benchmark above, its module's script ending in `filters`."""
    _write(tmp_path, SINGLE)
    script = tmp_path / "benchmark/build.gradle"
    script.write_text(script.read_text(encoding="utf-8").replace(
        "  buildTypes { benchmark { matchingFallbacks = ['release'] } }\n", "") + filters, encoding="utf-8")
    return scan.describe(tmp_path, devices=False)


def test_variants_the_module_s_script_builds_only_with_a_property_are_drafted_with_it(tmp_path):
    facts = _gated(tmp_path, "if (!project.hasProperty('benchmark')) {\n"
                             "  androidComponents { beforeVariants(selector().all()) { it.enable = false } }\n}\n")
    b = facts.benchmarks[0]
    check("none is off: they exist with the property", b["off"] == [] and b["unsure"] == [], b)
    check("which need it", b["needs"]["variants"] == ["debug", "release"] and b["needs"]["property"] == "benchmark",
          b["needs"])
    cfg = _load(tmp_path, facts)
    check("the draft's task, and the property passed",
          cfg.runner["gradle_task"] == ":benchmark:connectedReleaseAndroidTest"
          and cfg.runner["gradle_args"][0] == "-Pbenchmark=true", cfg.runner)
    text = scan.render(facts)
    check("said", "- its variants exist only with `-Pbenchmark=true`: without it, beforeVariants in "
                  "benchmark/build.gradle, turns them off (`if (!project.hasProperty('benchmark'))`), and the draft "
                  "passes it" in text, text)
    check("and the list of tasks asks with it",
          "`./gradlew :benchmark:tasks --all -Pbenchmark=true | grep connected`" in text, text)


def test_an_if_with_no_braces_is_read_the_same(tmp_path):
    facts = _gated(tmp_path, "if (!project.hasProperty('benchmark')) androidComponents.beforeVariants { it.enable = "
                             "false }\n")
    b = facts.benchmarks[0]
    check("they need it", b["off"] == [] and b["needs"]["variants"] == ["debug", "release"], b)


def test_a_filter_that_runs_only_with_a_property_is_in_no_build_without_it(tmp_path):
    facts = _gated(tmp_path, "if (project.hasProperty('skipBenchmarks')) {\n"
                             "  androidComponents { beforeVariants { it.enable = false } }\n}\n")
    b = facts.benchmarks[0]
    check("nothing off, nothing needed", b["off"] == [] and not b.get("needs"), b)
    check("no property in the draft", "-PskipBenchmarks" not in "\n".join(scan.skeleton(facts)))


def test_with_the_property_passed_a_filter_that_runs_with_it_counts(tmp_path):
    facts = _gated(tmp_path, "if (!project.hasProperty('benchmark')) {\n"
                             "  androidComponents { beforeVariants { it.enable = false } }\n"
                             "} else {\n"
                             "  androidComponents { beforeVariants { it.enable = it.buildType == 'release' } }\n"
                             "}\n")
    b = facts.benchmarks[0]
    check("debug is off with it", b["off"] == ["debug"], b)
    check("release needs it", b["needs"]["variants"] == ["debug", "release"], b["needs"])
    check("the draft runs release, with it", scan.gradle_tasks(b, facts.variants) == [
        ":benchmark:connectedReleaseAndroidTest"] and "-Pbenchmark=true" in "\n".join(scan.skeleton(facts)), b)


def test_a_condition_on_anything_else_is_read_as_before(tmp_path):
    facts = _gated(tmp_path, "if (System.getenv('CI') == null) {\n"
                             "  androidComponents { beforeVariants { it.enable = false } }\n}\n")
    b = facts.benchmarks[0]
    check("no property", not b.get("needs"), b)


FUNCTION = ("internal fun Project.isBenchmarkEnabled(): Boolean =\n"
            "  providers.gradleProperty(\"benchmark\").map(String::toBoolean).getOrElse(false) ||\n"
            "    providers.gradleProperty(\"android.injected.invoked.from.ide\").isPresent\n"
            "fun Project.isBenchmarkOn(): Boolean {\n"
            "  return providers.gradleProperty(\"benchmark\").isPresent\n}\n")


@pytest.mark.parametrize("cond, found", [
    ('!project.hasProperty("benchmark")', ("benchmark", None, False)),
    ("project.hasProperty('benchmark')", ("benchmark", None, True)),
    ('providers.gradleProperty("benchmark").isPresent', ("benchmark", None, True)),
    ('!providers.gradleProperty("benchmark").map(String::toBoolean).getOrElse(false)', ("benchmark", "true", False)),
    ('providers.gradleProperty("benchmark").orNull == "true"', ("benchmark", "true", True)),
    ('project.findProperty("benchmark") != "true"', ("benchmark", "true", False)),
    ('findProperty("benchmark")?.toString()?.toBoolean() == true', ("benchmark", "true", True)),
    ("project.findProperty('benchmark') == null", ("benchmark", None, False)),
    ('properties["benchmark"] == "on"', ("benchmark", "on", True)),
    ('findProperty("benchmark")?.toString()?.toBoolean() == false', ("benchmark", "true", False)),
    ("!isBenchmarkEnabled()", ("benchmark", "true", False)),
    ("(isBenchmarkEnabled())", ("benchmark", "true", True)),
    ("!project.isBenchmarkOn()", ("benchmark", None, False)),
    # Read only where one property alone decides it.
    ('providers.gradleProperty("benchmark")', None),
    ('project.hasProperty("a") || project.hasProperty("b")', None),
    ('project.hasProperty("a") && buildType == "release"', None),
    ('(project.property("benchmark") as String).toBoolean()', None),
    ('System.getenv("CI") != null', None),
    ('findProperty("benchmark").length > 2', None),
    ("isOther()", None),
])
def test_the_gradle_property_a_condition_reads(cond, found):
    got = scan._property_condition(cond, [FUNCTION])
    check(f"{cond} → {found}", got == found, got)
