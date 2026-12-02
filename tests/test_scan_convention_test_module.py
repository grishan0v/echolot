"""A `com.android.test` module whose script applies the plugin only through a
convention plugin is a test module to `scan`, and so to `mark`.

The fixture: `:app`, and `:benchmarks`, whose script says
only `plugins { alias(libs.plugins.example.benchmark) }`. The convention
plugin of `build-logic` registered under that id is what applies
`com.android.test`. Read off the module's script alone it was no test
module: the draft's `instrumentation.allowed` held `benchmarks/src/main`,
and `mark` took a site there for the app's.
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from echolot import mark, scan, selftest  # noqa: E402
from tests.support import check  # noqa: E402

BENCH_PLUGIN = "build-logic/src/main/kotlin/BenchmarkConventionPlugin.kt"

CATALOG = """
[plugins]
android-application = { id = "com.android.application", version = "9.0.0" }
android-library = { id = "com.android.library", version = "9.0.0" }
android-test = { id = "com.android.test", version = "9.0.0" }
example-benchmark = { id = "com.example.benchmark" }
"""

BUILD_LOGIC = """
plugins { `kotlin-dsl` }

gradlePlugin {
    plugins {
        register("benchmark") {
            id = "com.example.benchmark"
            implementationClass = "BenchmarkConventionPlugin"
        }
    }
}
"""

# How the convention plugin applies the plugin: `{applies}`.
BENCH_CONVENTION = """
import org.gradle.api.Plugin
import org.gradle.api.Project

class BenchmarkConventionPlugin : Plugin<Project> {
    override fun apply(target: Project): Unit = with(target) {
        {applies}
    }
}
"""

APP = """
plugins { id("com.android.application") }

android {
    namespace = "com.example.app"
    defaultConfig { applicationId = "com.example.app" }
}
"""

BENCH_SCRIPT = """
plugins { alias(libs.plugins.example.benchmark) }

android {
    namespace = "com.example.benchmarks"
    targetProjectPath = ":app"
}
"""

APP_CLASS = """package com.example.app

class App : Application() {
    override fun onCreate() {
        super.onCreate()
    }
}
"""

# A site `mark` proposes wherever it is in the sources.
BENCH_SETUP = """package com.example.benchmarks

fun setUp() {
    startKoin { }
}
"""


def repo(root: Path, applies: str = 'pluginManager.apply("com.android.test")', *,
         bench_script: str = BENCH_SCRIPT, extra: dict[str, str] | None = None) -> Path:
    files = {
        "settings.gradle.kts": 'pluginManagement { includeBuild("build-logic") }\ninclude(":app", ":benchmarks")\n',
        "build.gradle.kts": "",
        "gradle/libs.versions.toml": CATALOG,
        "build-logic/build.gradle.kts": BUILD_LOGIC,
        BENCH_PLUGIN: BENCH_CONVENTION.replace("{applies}", applies),
        "app/build.gradle.kts": APP,
        "app/src/main/AndroidManifest.xml": (
            '<manifest xmlns:android="http://schemas.android.com/apk/res/android">'
            '<application android:name=".App">'
            f'<activity android:name=".MainActivity" android:exported="true">{selftest._LAUNCHER_FILTER}'
            "</activity></application></manifest>\n"),
        "app/src/main/kotlin/com/example/app/App.kt": APP_CLASS,
        "benchmarks/build.gradle.kts": bench_script,
        "benchmarks/src/main/kotlin/com/example/benchmarks/SetUp.kt": BENCH_SETUP,
        **(extra or {}),
    }
    for rel, text in files.items():
        path = root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
    return root


# --- the issue's fixture -----------------------------------------------------------

def test_the_module_is_a_test_module(tmp_path: Path) -> None:
    root = repo(tmp_path)
    check("benchmarks, and not the app", scan.test_modules(root) == {"benchmarks"}, scan.test_modules(root))


def test_the_draft_allows_the_app_and_not_the_test_module(tmp_path: Path) -> None:
    facts = scan.describe(repo(tmp_path), devices=False)
    check("app/src/main alone", facts.allowed == ["app/src/main"], facts.allowed)
    draft = "\n".join(scan.skeleton(facts))
    check("and the draft names no benchmarks folder", "benchmarks/src/main" not in draft, draft)


def test_mark_refuses_a_site_in_the_test_module(tmp_path: Path) -> None:
    root = repo(tmp_path)
    pl = mark.plan(root, allowed=scan.describe(root, devices=False).allowed)
    rows = [(p.kind, p.file, p.applicable, p.reason) for p in pl.proposals]
    there = [p for p in pl.proposals if p.file.startswith("benchmarks/")]
    check("the site there is shown", there, rows)
    check("as outside instrumentation.allowed",
          all(not p.applicable and mark._OUTSIDE in p.reason for p in there), rows)
    check("the app's own onCreate stays applicable",
          any(p.kind == "app_oncreate" and p.file.startswith("app/") and p.applicable for p in pl.proposals),
          rows)


# --- how the convention plugin applies it --------------------------------------------

def test_every_way_a_convention_plugin_applies_it(tmp_path: Path) -> None:
    for name, applies in (
            ("plugin-manager", 'pluginManager.apply("com.android.test")'),
            ("with", 'with(pluginManager) { apply("com.android.test") }'),
            ("kotlin-apply", 'apply(plugin = "com.android.test")'),
            ("provider", "pluginManager.apply(libs.plugins.android.test.get().pluginId)"),
            ("find", 'pluginManager.apply(libs.findPlugin("android-test").get().get().pluginId)')):
        root = repo(tmp_path / name, applies)
        check(f"{name}: a test module", scan.test_modules(root) == {"benchmarks"}, scan.test_modules(root))
        check(f"{name}: not allowed", scan.allowed_paths(root) == ["app/src/main"], scan.allowed_paths(root))


def test_a_precompiled_script_plugin(tmp_path: Path) -> None:
    root = repo(tmp_path, "", bench_script=BENCH_SCRIPT.replace(
        "alias(libs.plugins.example.benchmark)", 'id("example.benchmark")'), extra={
            "build-logic/src/main/kotlin/example.benchmark.gradle.kts": 'plugins { id("com.android.test") }\n'})
    check("a test module", scan.test_modules(root) == {"benchmarks"}, scan.test_modules(root))


def test_a_plugin_the_convention_plugin_applies(tmp_path: Path) -> None:
    logic = BUILD_LOGIC.replace('        register("benchmark") {', '''        register("test") {
            id = "com.example.test"
            implementationClass = "TestConventionPlugin"
        }
        register("benchmark") {''')
    root = repo(tmp_path, 'pluginManager.apply("com.example.test")', extra={
        "build-logic/build.gradle.kts": logic,
        "build-logic/src/main/kotlin/TestConventionPlugin.kt": (
            "class TestConventionPlugin : Plugin<Project> {\n"
            "    override fun apply(target: Project) {\n"
            '        target.pluginManager.apply("com.android.test")\n'
            "    }\n}\n")})
    check("a test module", scan.test_modules(root) == {"benchmarks"}, scan.test_modules(root))


def test_a_script_applied_with_apply_from(tmp_path: Path) -> None:
    root = repo(tmp_path, "", bench_script=BENCH_SCRIPT.replace(
        "plugins { alias(libs.plugins.example.benchmark) }", 'apply(from = "../gradle/test.gradle")'),
        extra={"gradle/test.gradle": "apply plugin: 'com.android.test'\n"})
    check("a test module", scan.test_modules(root) == {"benchmarks"}, scan.test_modules(root))


# --- what is no test module ----------------------------------------------------------

def test_a_convention_plugin_that_applies_another_plugin_makes_none(tmp_path: Path) -> None:
    for name, applies in (
            ("library", 'pluginManager.apply("com.android.library")'),
            ("library-provider", "pluginManager.apply(libs.plugins.android.library.get().pluginId)"),
            ("comment", '// pluginManager.apply("com.android.test")'),
            ("none", "")):
        root = repo(tmp_path / name, applies)
        check(f"{name}: no test module", scan.test_modules(root) == set(), scan.test_modules(root))
        check(f"{name}: and its sources stay allowed",
              scan.allowed_paths(root) == ["app/src/main", "benchmarks/src/main"], scan.allowed_paths(root))


def test_a_plugin_the_module_does_not_apply_makes_none(tmp_path: Path) -> None:
    """The convention plugin is in the build; the module's script applies another."""
    root = repo(tmp_path, bench_script=BENCH_SCRIPT.replace(
        "alias(libs.plugins.example.benchmark)", "alias(libs.plugins.android.library)"))
    check("no test module", scan.test_modules(root) == set(), scan.test_modules(root))
