"""`echolot scan` and a variant filter inside an `if` (#1147).

A benchmark module turned its `benchmark` variant off only on CI:

    androidComponents {
        if (System.getenv("CI") != null) {
            beforeVariants(selector().withBuildType("benchmark")) { it.enable = false }
        }
    }

`scan` read the filter as if it always ran: the module had no task, and the
draft's `gradle_task` was `"?"`, on a machine where the task exists. #1104
reads an `if` on a Gradle property around a filter in the benchmark module;
an `if` on anything else was not part of the filter's statements, so nothing
saw it. In the app module's script no `if` was read at all: the app's
`benchmark` dropped out of the table, and the benchmark was said to install
the app's `release`.

An `if` that is not read now makes the filter one that may not run: the
variants it turns off are unsure, said with the `if` quoted, and nothing is
dropped. In the app module's script an `if` on a Gradle property is read as
in the benchmark module's.
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from echolot import scan  # noqa: E402
from echolot.config import Config  # noqa: E402
from tests.support import check  # noqa: E402

MANIFEST = """<manifest xmlns:android="http://schemas.android.com/apk/res/android">
  <application>
    <profileable android:shell="true" />
    <activity android:name=".MainActivity" android:exported="true">
      <intent-filter>
        <action android:name="android.intent.action.MAIN" />
        <category android:name="android.intent.category.LAUNCHER" />
      </intent-filter>
    </activity>
  </application>
</manifest>
"""

APP = """plugins { id("com.android.application") }
android {
    namespace = "com.example.app"
    defaultConfig { applicationId = "com.example.app" }
    buildTypes {
        create("benchmark") {
            initWith(getByName("release"))
            signingConfig = signingConfigs.getByName("debug")
            matchingFallbacks += "release"
        }
    }
}
"""

BENCH_SCRIPT = """plugins { id("com.android.test") }
android {
    namespace = "com.example.benchmarks"
    targetProjectPath = ":app"
    buildTypes { create("benchmark") { isDebuggable = true; matchingFallbacks += "release" } }
}
"""

BENCH = """package com.example.benchmarks

import androidx.benchmark.macro.StartupMode
import androidx.benchmark.macro.StartupTimingMetric
import androidx.benchmark.macro.junit4.MacrobenchmarkRule

class StartupBenchmark {
    @get:Rule val rule = MacrobenchmarkRule()

    @Test
    fun startup() = rule.measureRepeated(
        packageName = "com.example.app",
        metrics = listOf(StartupTimingMetric()),
        startupMode = StartupMode.COLD,
    ) { startActivityAndWait() }
}
"""

CI = 'System.getenv("CI") != null'
TASK = ":benchmarks:connectedBenchmarkAndroidTest"


def _filter(cond: str) -> str:
    return ("androidComponents {\n"
            f"    if ({cond}) {{\n"
            '        beforeVariants(selector().withBuildType("benchmark")) { it.enable = false }\n'
            "    }\n}\n")


def _write(root: Path, rel: str, text: str) -> None:
    path = root / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


def repo(root: Path, app: str = "", bench: str = "") -> scan.Facts:
    """The app with a `benchmark` build type and a benchmark module that runs
    against it, each script ending in what is given."""
    _write(root, "settings.gradle.kts", 'include(":app", ":benchmarks")\n')
    _write(root, "build.gradle.kts", "")
    _write(root, "app/build.gradle.kts", APP + app)
    _write(root, "app/src/main/AndroidManifest.xml", MANIFEST)
    _write(root, "benchmarks/build.gradle.kts", BENCH_SCRIPT + bench)
    _write(root, "benchmarks/src/main/kotlin/com/example/benchmarks/StartupBenchmark.kt", BENCH)
    return scan.describe(root, devices=False)


def _load(root: Path, facts: scan.Facts) -> Config:
    path = root / "echolot.yml"
    path.write_text("\n".join(scan.skeleton(facts)) + "\n", encoding="utf-8")
    return Config.load(path)


def _names(facts: scan.Facts) -> list[str]:
    return [v["name"] for v in facts.variants]


# --- the benchmark module ----------------------------------------------------

def test_a_filter_in_an_if_not_read_in_the_benchmark_module_may_not_run(tmp_path: Path) -> None:
    facts = repo(tmp_path, bench=_filter(CI))
    b = facts.benchmarks[0]
    check("nothing off, `benchmark` unsure", b["off"] == [] and b["unsure"] == ["benchmark"], b)
    check("its task is listed", scan.gradle_tasks(b, facts.variants) == [TASK], scan.gradle_tasks(b, facts.variants))
    cfg = _load(tmp_path, facts)
    check("and drafted", cfg.runner["gradle_task"] == TASK, cfg.runner)
    text = scan.render(facts)
    check("the if is quoted", f"`if ({CI})` of beforeVariants in benchmarks/build.gradle.kts" in text, text)
    check("no task said missing", "gradle has no" not in text, text)


def test_a_local_val_condition_is_not_read_either(tmp_path: Path) -> None:
    facts = repo(tmp_path, bench='val isCi = System.getenv("CI") != null\n' + _filter("isCi"))
    b = facts.benchmarks[0]
    check("unsure", b["off"] == [] and b["unsure"] == ["benchmark"], b)


def test_nested_ifs_one_on_a_property_one_not_are_not_read(tmp_path: Path) -> None:
    nested = ("androidComponents {\n"
              '    if (project.hasProperty("ci")) {\n'
              '        if (gradle.startParameter.taskNames.isNotEmpty()) {\n'
              '            beforeVariants(selector().withBuildType("benchmark")) { it.enable = false }\n'
              "        }\n    }\n}\n")
    facts = repo(tmp_path, bench=nested)
    b = facts.benchmarks[0]
    check("unsure, not off", b["off"] == [] and b["unsure"] == ["benchmark"] and not b.get("needs"), b)


def test_an_if_on_a_gradle_property_in_the_benchmark_module_is_read_as_before(tmp_path: Path) -> None:
    facts = repo(tmp_path, bench=_filter('project.hasProperty("ci")'))
    b = facts.benchmarks[0]
    check("runs only with -Pci: nothing off, nothing unsure, nothing needed",
          b["off"] == [] and b["unsure"] == [] and not b.get("needs"), b)


def test_a_filter_with_no_if_is_read_as_before(tmp_path: Path) -> None:
    facts = repo(tmp_path, bench='androidComponents {\n    beforeVariants(selector().withBuildType("benchmark")) '
                                 "{ it.enable = false }\n}\n")
    b = facts.benchmarks[0]
    check("off", b["off"] == ["benchmark"] and b["unsure"] == [], b)


# --- the app module ----------------------------------------------------------

def test_a_filter_in_an_if_not_read_in_the_app_module_drops_nothing(tmp_path: Path) -> None:
    facts = repo(tmp_path, app=_filter(CI))
    check("the app's benchmark stays", "benchmark" in _names(facts) and not facts.app.get("variants_off"),
          (_names(facts), facts.app.get("variants_off")))
    note = next((n for n in facts.notes if "turns variants off by a condition not read here" in n), "")
    check("with a note quoting the if", f"`if ({CI})`" in note and "benchmark may not be built" in note,
          facts.notes)
    text = scan.render(facts)
    check("the benchmark installs the app's benchmark",
          "`benchmark` is not built" not in text and "falls back to" not in text, text)
    cfg = _load(tmp_path, facts)
    check("the draft measures the app's benchmark", cfg.runner["gradle_task"] == TASK, cfg.runner)


def test_an_if_on_a_gradle_property_the_app_s_filter_runs_only_with(tmp_path: Path) -> None:
    facts = repo(tmp_path, app=_filter('project.hasProperty("ci")'))
    check("not run without -Pci: the app's benchmark is built, and nothing is said",
          "benchmark" in _names(facts) and not facts.app.get("variants_off") and not facts.app.get("needs")
          and not any("condition not read" in n for n in facts.notes), (_names(facts), facts.notes))
    check("no property in the draft", "-Pci" not in "\n".join(scan.skeleton(facts)))


def test_an_if_on_a_gradle_property_the_app_s_variants_exist_only_with(tmp_path: Path) -> None:
    facts = repo(tmp_path, app=_filter('!project.hasProperty("benchmark")'))
    check("the app's benchmark is kept: it exists with the property",
          "benchmark" in _names(facts) and not facts.app.get("variants_off"), (_names(facts), facts.app))
    check("which needs it", facts.app["needs"]["property"] == "benchmark"
          and facts.app["needs"]["variants"] == ["benchmark"], facts.app.get("needs"))
    cfg = _load(tmp_path, facts)
    check("the draft passes it", cfg.runner["gradle_task"] == TASK
          and cfg.runner["gradle_args"][0] == "-Pbenchmark=true", cfg.runner)
    text = scan.render(facts)
    check("said", "`benchmark` exists only with `-Pbenchmark=true`: without it, beforeVariants in "
                  "app/build.gradle.kts turns it off (`if (!project.hasProperty(\"benchmark\"))`)" in text, text)


def test_the_same_property_in_both_scripts_is_passed_once(tmp_path: Path) -> None:
    gate = _filter('!project.hasProperty("benchmark")')
    facts = repo(tmp_path, app=gate, bench=gate)
    cfg = _load(tmp_path, facts)
    check("once", cfg.runner["gradle_args"].count("-Pbenchmark=true") == 1, cfg.runner)
