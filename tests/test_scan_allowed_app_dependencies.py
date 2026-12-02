"""The draft's `instrumentation.allowed` holds the app module and the modules
its build puts into it, and a note names the modules left out and why.

The fixture: `:app`, the library `:core` it depends on, a second application
`:wear`, a JVM program `:tools:cli` (the `application` plugin), and
`:benchmarks`, a `com.android.test` module applied through a convention
plugin. Every module with sources was allowed, so `mark` proposed the DI
container's start in the Wear OS app's `Application` for the app's.
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from echolot import mark, project_setup, scan, selftest  # noqa: E402
from tests.support import check  # noqa: E402

CATALOG = """
[plugins]
android-application = { id = "com.android.application", version = "9.0.0" }
android-library = { id = "com.android.library", version = "9.0.0" }
example-benchmark = { id = "com.example.benchmark" }

[libraries]
design-system = { module = "com.example.components:design-system" }
"""

BUILD_LOGIC = """
plugins { `kotlin-dsl` }

gradlePlugin {
    plugins {
        register("benchmark") {
            id = "com.example.benchmark"
            implementationClass = "BenchmarkConventionPlugin"
        }
        register("feature") {
            id = "com.example.feature"
            implementationClass = "FeatureConventionPlugin"
        }
    }
}
"""

BENCH_CONVENTION = """
class BenchmarkConventionPlugin : Plugin<Project> {
    override fun apply(target: Project): Unit = with(target) {
        pluginManager.apply("com.android.test")
    }
}
"""

FEATURE_CONVENTION = """
class FeatureConventionPlugin : Plugin<Project> {
    override fun apply(target: Project): Unit = with(target) {
        pluginManager.apply("com.android.library")
        dependencies {
            add("implementation", project(":core:ui"))
            add("testImplementation", project(":core:testing"))
        }
    }
}
"""


def _app(deps: str = 'implementation(project(":core"))', extra: str = "") -> str:
    return ('plugins { id("com.android.application") }\n\n'
            "android {\n"
            '    namespace = "com.example.app"\n'
            '    defaultConfig { applicationId = "com.example.app" }\n'
            f"{extra}"
            "}\n\n"
            f"dependencies {{\n    {deps}\n}}\n")


def _manifest(launcher: bool = True) -> str:
    activity = (f'<activity android:name=".MainActivity" android:exported="true">{selftest._LAUNCHER_FILTER}'
                "</activity>" if launcher else "")
    return ('<manifest xmlns:android="http://schemas.android.com/apk/res/android">'
            f'<application android:name=".App">{activity}</application></manifest>\n')


def _application(package: str) -> str:
    """An `Application` that starts the DI container: a site `mark` proposes
    wherever it is in the sources."""
    return (f"package {package}\n\n"
            "class App : Application() {\n"
            "    override fun onCreate() {\n"
            "        super.onCreate()\n"
            "        startKoin { }\n"
            "    }\n}\n")


def _source(package: str, name: str = "Thing") -> str:
    return f"package {package}\n\nclass {name}\n"


LIBRARY = 'plugins { id("com.android.library") }\nandroid { namespace = "com.example.core" }\n'


def write(root: Path, files: dict[str, str]) -> Path:
    for rel, text in files.items():
        path = root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
    return root


def repo(root: Path, *, app: str | None = None, include: str = "", extra: dict[str, str] | None = None) -> Path:
    """The issue's fixture."""
    return write(root, {
        "settings.gradle.kts": ('pluginManagement { includeBuild("build-logic") }\n'
                                f'include(":app", ":core", ":wear", ":tools:cli", ":benchmarks"{include})\n'),
        "build.gradle.kts": "",
        "gradle/libs.versions.toml": CATALOG,
        "build-logic/settings.gradle.kts": 'rootProject.name = "build-logic"\n',
        "build-logic/build.gradle.kts": BUILD_LOGIC,
        "build-logic/src/main/kotlin/BenchmarkConventionPlugin.kt": BENCH_CONVENTION,
        "build-logic/src/main/kotlin/FeatureConventionPlugin.kt": FEATURE_CONVENTION,
        "app/build.gradle.kts": app or _app(),
        "app/src/main/AndroidManifest.xml": _manifest(),
        "app/src/main/kotlin/com/example/app/App.kt": _application("com.example.app"),
        "core/build.gradle.kts": LIBRARY,
        "core/src/main/kotlin/com/example/core/Repo.kt": _source("com.example.core", "Repo"),
        "wear/build.gradle.kts": ('plugins { id("com.android.application") }\n'
                                  'android { namespace = "com.example.wear" }\n'),
        "wear/src/main/AndroidManifest.xml": _manifest(),
        "wear/src/main/kotlin/com/example/wear/App.kt": _application("com.example.wear"),
        "tools/cli/build.gradle.kts": ('plugins {\n    kotlin("jvm")\n    application\n}\n\n'
                                       'application { mainClass.set("com.example.cli.MainKt") }\n'),
        "tools/cli/src/main/kotlin/com/example/cli/Main.kt": "package com.example.cli\n\nfun main() {}\n",
        "benchmarks/build.gradle.kts": ("plugins { alias(libs.plugins.example.benchmark) }\n"
                                        'android { targetProjectPath = ":app" }\n'),
        "benchmarks/src/main/kotlin/com/example/benchmarks/SetUp.kt": (
            "package com.example.benchmarks\n\nfun setUp() {\n    startKoin { }\n}\n"),
        **(extra or {}),
    })


def _note(facts: scan.Facts) -> str:
    return next((n for n in facts.notes if n.startswith("instrumentation.allowed")), "")


# --- the issue's fixture ------------------------------------------------------

def test_allowed_holds_the_app_and_the_library_it_depends_on(tmp_path: Path) -> None:
    facts = scan.describe(repo(tmp_path), devices=False)
    check("app and core", facts.allowed == ["app/src/main", "core/src/main"], facts.allowed)
    draft = "\n".join(scan.skeleton(facts))
    for folder in ("wear/", "tools/", "benchmarks/"):
        check(f"the draft names no {folder}", f'"{folder}' not in draft, draft)


def test_the_note_names_the_three_left_out_and_why(tmp_path: Path) -> None:
    facts = scan.describe(repo(tmp_path), devices=False)
    note = _note(facts)
    check("the note", note == (
        "instrumentation.allowed holds the app module, :app, and the modules it depends on, as the build scripts say. "
        "Left out, as code the app does not run: other applications: wear; "
        "JVM programs (the `application` plugin): tools/cli; test modules (`com.android.test`): benchmarks"),
        facts.notes)
    check("echolot scan prints it", note in scan.render(facts), scan.render(facts))


def test_the_page_shows_the_note_beside_the_app(tmp_path: Path) -> None:
    facts = scan.describe(repo(tmp_path), devices=False)
    drafted = project_setup.draft(facts)
    check("a draft the page can write", drafted["can"], drafted)
    check("with the note under it", ("echolot scan", _note(facts)) in drafted["noted"], drafted["noted"])


def test_mark_proposes_nothing_outside_allowed(tmp_path: Path) -> None:
    root = repo(tmp_path)
    allowed = scan.describe(root, devices=False).allowed
    pl = mark.plan(root, allowed=allowed, module=":app")
    rows = [(p.kind, p.file, p.applicable, p.reason) for p in pl.proposals]
    check("a plan", pl.proposals and not pl.ambiguity, (rows, pl.ambiguity))
    outside = [p for p in pl.proposals if not mark.under_allowed(p.file, allowed)]
    check("the sites outside are in the plan", {p.file.split("/")[0] for p in outside} >= {"wear", "benchmarks"},
          rows)
    check("none of them applicable, each as outside instrumentation.allowed",
          all(not p.applicable and mark._OUTSIDE in p.reason for p in outside), rows)
    check("the app's own start of the DI container stays applicable",
          any(p.file.startswith("app/") and p.applicable for p in pl.proposals), rows)


# --- how the build says what the app depends on ----------------------------------

def test_every_way_a_script_names_a_project(tmp_path: Path) -> None:
    for name, deps in (
            ("kotlin", 'implementation(project(":core"))'),
            ("groovy", "api project(':core')"),
            ("path", 'implementation(project(path = ":core"))'),
            ("accessor", "implementation(projects.core)"),
            ("flavour", 'freeImplementation(project(":core"))'),
            ("runtime", 'runtimeOnly(project(":core"))'),
            ("string", '"implementation"(project(":core"))')):
        facts = scan.describe(repo(tmp_path / name, app=_app(deps)), devices=False)
        check(f"{name}: core is in", facts.allowed == ["app/src/main", "core/src/main"], facts.allowed)


def test_what_a_test_or_the_build_uses_is_no_dependency(tmp_path: Path) -> None:
    for name, deps in (
            ("test", 'testImplementation(project(":core"))'),
            ("android-test", 'androidTestImplementation(project(":core"))'),
            ("processor", 'ksp(project(":core"))'),
            ("compile-only", 'compileOnly(project(":core"))')):
        facts = scan.describe(repo(tmp_path / name, app=_app(deps)), devices=False)
        check(f"{name}: core is out", facts.allowed == ["app/src/main"], facts.allowed)
        check(f"{name}: and named as no dependency", "not dependencies of the app: core" in _note(facts), facts.notes)


def test_the_dependencies_of_a_dependency(tmp_path: Path) -> None:
    root = repo(tmp_path, include=', ":core:model", ":core:ui", ":core:testing"', extra={
        "core/build.gradle.kts": LIBRARY + '\ndependencies { api(projects.core.model) }\n',
        "core/model/build.gradle.kts": 'plugins { id("java-library") }\n',
        "core/model/src/main/kotlin/com/example/model/Model.kt": _source("com.example.model"),
        "core/ui/build.gradle.kts": LIBRARY,
        "core/ui/src/main/kotlin/com/example/ui/Ui.kt": _source("com.example.ui"),
        "core/testing/build.gradle.kts": LIBRARY,
        "core/testing/src/main/kotlin/com/example/testing/Fake.kt": _source("com.example.testing")})
    facts = scan.describe(root, devices=False)
    # `core/*/src/main` would take in core/ui and core/testing, which the
    # app does not depend on: the module that is in has a line of its own.
    check("app, core and the model core depends on, by name",
          facts.allowed == ["app/src/main", "core/model/src/main", "core/src/main"], facts.allowed)
    check("the two left out named", "not dependencies of the app: core/testing, core/ui" in _note(facts), facts.notes)


def test_a_glob_stays_where_every_module_under_it_is_in(tmp_path: Path) -> None:
    root = repo(tmp_path, app=_app('implementation(project(":core:model"))\n    implementation(project(":core:ui"))'),
                include=', ":core:model", ":core:ui"', extra={
                    "core/model/build.gradle.kts": LIBRARY,
                    "core/model/src/main/kotlin/com/example/model/Model.kt": _source("com.example.model"),
                    "core/ui/build.gradle.kts": LIBRARY,
                    "core/ui/src/main/kotlin/com/example/ui/Ui.kt": _source("com.example.ui")})
    facts = scan.describe(root, devices=False)
    check("one glob for both", facts.allowed == ["app/src/main", "core/*/src/main"], facts.allowed)


def test_a_test_module_under_a_glob_breaks_it(tmp_path: Path) -> None:
    """With every module allowed, as `allowed_paths` has them, a test module
    beside two libraries under one folder: no glob over all three."""
    root = repo(tmp_path, extra={
        "feature/a/build.gradle.kts": LIBRARY,
        "feature/a/src/main/kotlin/com/example/a/A.kt": _source("com.example.a"),
        "feature/b/build.gradle.kts": LIBRARY,
        "feature/b/src/main/kotlin/com/example/b/B.kt": _source("com.example.b"),
        "feature/benchmarks/build.gradle.kts": "plugins { alias(libs.plugins.example.benchmark) }\n",
        "feature/benchmarks/src/main/kotlin/com/example/bench/S.kt": _source("com.example.bench")})
    found = scan.allowed_paths(root)
    check("each library by name, and no glob", [p for p in found if p.startswith("feature/")]
          == ["feature/a/src/main", "feature/b/src/main"], found)


def test_a_dependency_a_convention_plugin_adds(tmp_path: Path) -> None:
    root = repo(tmp_path, app=_app(extra="", deps='implementation(project(":feature:home"))'),
                include=', ":feature:home", ":core:ui", ":core:testing"', extra={
                    "feature/home/build.gradle.kts": 'plugins { id("com.example.feature") }\n',
                    "feature/home/src/main/kotlin/com/example/home/Home.kt": _source("com.example.home"),
                    "core/ui/build.gradle.kts": LIBRARY,
                    "core/ui/src/main/kotlin/com/example/ui/Ui.kt": _source("com.example.ui"),
                    "core/testing/build.gradle.kts": LIBRARY,
                    "core/testing/src/main/kotlin/com/example/testing/Fake.kt": _source("com.example.testing")})
    facts = scan.describe(root, devices=False)
    check("the feature and the module its plugin adds; not the test's",
          facts.allowed == ["app/src/main", "core/ui/src/main", "feature/*/src/main"], facts.allowed)


def test_a_project_named_by_a_constant_of_the_build_code(tmp_path: Path) -> None:
    root = repo(tmp_path, app=_app("implementation(project(Modules.CORE))"), extra={
        "build-logic/src/main/kotlin/Modules.kt": 'object Modules {\n    const val CORE = ":core"\n}\n'})
    facts = scan.describe(root, devices=False)
    check("core is in", facts.allowed == ["app/src/main", "core/src/main"], facts.allowed)


def test_a_dynamic_feature(tmp_path: Path) -> None:
    root = repo(tmp_path, app=_app(extra='    dynamicFeatures += setOf(":feature:maps")\n'),
                include=', ":feature:maps"', extra={
                    "feature/maps/build.gradle.kts": ('plugins { id("com.android.dynamic-feature") }\n'
                                                      'dependencies { implementation(project(":app")) }\n'),
                    "feature/maps/src/main/kotlin/com/example/maps/Maps.kt": _source("com.example.maps")})
    facts = scan.describe(root, devices=False)
    check("the feature is in", facts.allowed == ["app/src/main", "core/src/main", "feature/*/src/main"],
          facts.allowed)


def test_a_module_of_an_included_build_by_its_coordinates(tmp_path: Path) -> None:
    """An included build holds a design-system library the app uses and a
    demo app of its own: Gradle substitutes the library for the
    coordinates, and the demo app is another application."""
    components = {
        "components/settings.gradle.kts": ('rootProject.name = "components"\n'
                                           'include(":design-system", ":demo")\n'),
        "components/build.gradle.kts": 'allprojects { group = "com.example.components" }\n',
        "components/design-system/build.gradle.kts": LIBRARY,
        "components/design-system/src/main/kotlin/com/example/ds/Button.kt": _source("com.example.ds"),
        "components/demo/build.gradle.kts": ('plugins { id("com.android.application") }\n'
                                             'dependencies { implementation(project(":design-system")) }\n'),
        "components/demo/src/main/kotlin/com/example/demo/App.kt": _application("com.example.demo"),
    }
    for name, deps in (("coordinates", 'implementation("com.example.components:design-system")'),
                       ("catalog", "implementation(libs.design.system)")):
        root = repo(tmp_path / name, app=_app(deps), extra={
            **components,
            "settings.gradle.kts": ('pluginManagement { includeBuild("build-logic") }\n'
                                    'includeBuild("components")\n'
                                    'include(":app", ":core", ":wear", ":tools:cli", ":benchmarks")\n')})
        facts = scan.describe(root, devices=False)
        check(f"{name}: the library is in, and not the demo app",
              facts.allowed == ["app/src/main", "components/design-system/src/main"], facts.allowed)
        check(f"{name}: the demo app is another application",
              "other applications: components/demo, wear" in _note(facts), facts.notes)


def test_the_default_group_of_an_included_build(tmp_path: Path) -> None:
    root = repo(tmp_path, app=_app('implementation("components:design-system:1.0")'), extra={
        "settings.gradle.kts": ('pluginManagement { includeBuild("build-logic") }\n'
                                'includeBuild("components")\n'
                                'include(":app", ":core", ":wear", ":tools:cli", ":benchmarks")\n'),
        "components/settings.gradle.kts": 'rootProject.name = "components"\ninclude(":design-system")\n',
        "components/build.gradle.kts": 'tasks.register("x") { group = "build" }\n',
        "components/design-system/build.gradle.kts": LIBRARY,
        "components/design-system/src/main/kotlin/com/example/ds/Button.kt": _source("com.example.ds")})
    facts = scan.describe(root, devices=False)
    check("the root project's name is the group", facts.allowed == ["app/src/main", "components/*/src/main"],
          facts.allowed)


# --- where it is not read ------------------------------------------------------

def test_a_project_named_in_a_way_not_read_keeps_every_module(tmp_path: Path) -> None:
    root = repo(tmp_path, app=_app('listOf(":core").forEach { implementation(project(it)) }'))
    facts = scan.describe(root, devices=False)
    check("every module with sources, the test module aside",
          facts.allowed == ["app/src/main", "core/src/main", "tools/*/src/main", "wear/src/main"], facts.allowed)
    check("and the note says why", _note(facts) == (
        "instrumentation.allowed holds every module here with sources, but test modules and build logic: "
        "`project(it)` in app/build.gradle.kts names a project in a way not read here, so which modules the app "
        "is built from is not read"), facts.notes)


def test_a_path_built_in_code_is_not_read(tmp_path: Path) -> None:
    root = repo(tmp_path, app=_app('implementation(project(":${name}"))'))
    kept, why = scan.app_modules(root, root / "app")
    check("not read", kept is None and why == (
        '`project(":${name}")` in app/build.gradle.kts names a project in a way not read here'), (kept, why))


def test_no_app_keeps_every_module(tmp_path: Path) -> None:
    root = repo(tmp_path, extra={"app/src/main/AndroidManifest.xml": _manifest(launcher=False),
                                 "wear/src/main/AndroidManifest.xml": _manifest(launcher=False)})
    facts = scan.describe(root, devices=False)
    check("no app", facts.app is None, facts.app)
    check("every module with sources", "core/src/main" in facts.allowed and "wear/src/main" in facts.allowed,
          facts.allowed)
    check("and the note says why", "no app module was found" in _note(facts), facts.notes)


def test_an_app_with_no_script_keeps_every_module(tmp_path: Path) -> None:
    root = repo(tmp_path)
    (root / "app" / "build.gradle.kts").unlink()
    modules = scan._Modules(root)
    kept, why = scan.app_modules(root, root / "app", modules)
    check("not read", kept is None and "has no build script" in why, (kept, why))


def test_a_long_list_is_cut(tmp_path: Path) -> None:
    extra = {}
    for i in range(8):
        extra[f"samples/s{i}/build.gradle.kts"] = LIBRARY
        extra[f"samples/s{i}/src/main/kotlin/com/example/s{i}/S.kt"] = _source(f"com.example.s{i}")
    facts = scan.describe(repo(tmp_path, extra=extra), devices=False)
    check("six named and the rest counted",
          "not dependencies of the app: samples/s0, samples/s1, samples/s2, samples/s3, samples/s4, samples/s5 "
          "and 2 more" in _note(facts), facts.notes)
