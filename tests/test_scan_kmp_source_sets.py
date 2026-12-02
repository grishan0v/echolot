"""A Kotlin Multiplatform project: the draft's `instrumentation.allowed`
holds the shared module's `commonMain` and `androidMain`, the source sets
built into the Android app, and `mark` reads the shared module's
`src/androidMain/AndroidManifest.xml` as its `main` manifest.

The fixture: `:androidApp`, a thin Android app; `:shared`, which applies
`com.android.kotlin.multiplatform.library` and holds the code in
`src/commonMain` and `src/androidMain`, with an iOS and a desktop target
beside; and `:desktopApp`, a desktop program that depends on `:shared`. The
draft held `androidApp/src/main` and `desktopApp/src/main`, not the shared
module's code, and `mark` proposed the DI container's start in `iosMain`
and in the desktop app.
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from echolot import mark, scan, selftest  # noqa: E402
from tests.support import check  # noqa: E402

NS = 'xmlns:android="http://schemas.android.com/apk/res/android"'

CATALOG = """
[plugins]
android-application = { id = "com.android.application", version = "9.0.0" }
android-kotlin-multiplatform-library = { id = "com.android.kotlin.multiplatform.library", version = "9.0.0" }
kotlin-multiplatform = { id = "org.jetbrains.kotlin.multiplatform", version = "2.2.0" }
kotlin-jvm = { id = "org.jetbrains.kotlin.jvm", version = "2.2.0" }
example-kmp-library = { id = "com.example.kmp.library" }
"""

APP = ('plugins { alias(libs.plugins.android.application) }\n\n'
       "android {\n"
       '    namespace = "com.example.app"\n'
       '    defaultConfig { applicationId = "com.example.app" }\n'
       "}\n\n"
       "dependencies {\n    implementation(projects.shared)\n}\n")

SHARED = ("plugins {\n"
          "    alias(libs.plugins.kotlin.multiplatform)\n"
          "    alias(libs.plugins.android.kotlin.multiplatform.library)\n"
          "}\n\n"
          "kotlin {\n"
          '    androidLibrary { namespace = "com.example.shared" }\n'
          "    iosArm64()\n"
          '    jvm("desktop")\n'
          "}\n")

DESKTOP = ("plugins { alias(libs.plugins.kotlin.jvm) }\n\n"
           "dependencies {\n    implementation(projects.shared)\n}\n")


def _koin(package: str, name: str) -> str:
    """A function that starts the DI container: a site `mark` proposes
    wherever it is in the sources."""
    return f"package {package}\n\nfun {name}() {{\n    startKoin {{ }}\n}}\n"


def _activity(package: str, name: str) -> str:
    return (f"package {package}\n\nimport android.app.Activity\nimport android.os.Bundle\n\n"
            f"class {name} : Activity() {{\n"
            "    override fun onCreate(savedInstanceState: Bundle?) {\n"
            "        super.onCreate(savedInstanceState)\n"
            "        setContentView(R.layout.main)\n"
            "    }\n}\n")


def _manifest(body: str = "") -> str:
    return f"<manifest {NS}><application>{body}</application></manifest>\n"


LAUNCHER = f'<activity android:name=".MainActivity" android:exported="true">{selftest._LAUNCHER_FILTER}</activity>'


def write(root: Path, files: dict[str, str]) -> Path:
    for rel, text in files.items():
        path = root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
    return root


def repo(root: Path, extra: dict[str, str] | None = None) -> Path:
    """The issue's Kotlin Multiplatform project, reduced."""
    return write(root, {
        "settings.gradle.kts": 'include(":androidApp", ":shared", ":desktopApp")\n',
        "build.gradle.kts": "",
        "gradle/libs.versions.toml": CATALOG,
        "androidApp/build.gradle.kts": APP,
        "androidApp/src/main/AndroidManifest.xml": _manifest(LAUNCHER),
        "androidApp/src/main/kotlin/com/example/app/MainActivity.kt": _activity("com.example.app", "MainActivity"),
        "shared/build.gradle.kts": SHARED,
        "shared/src/androidMain/AndroidManifest.xml": _manifest(
            '<provider android:name=".SharedInitializer" android:authorities="com.example.shared.init"/>'
            '<activity android:name=".SettingsActivity"/>'),
        "shared/src/androidMain/kotlin/com/example/shared/SettingsActivity.kt": _activity(
            "com.example.shared", "SettingsActivity"),
        "shared/src/androidMain/kotlin/com/example/shared/Koin.android.kt": _koin("com.example.shared", "initAndroid"),
        "shared/src/commonMain/kotlin/com/example/shared/Koin.kt": _koin("com.example.shared", "initKoin"),
        "shared/src/iosMain/kotlin/com/example/shared/Koin.ios.kt": _koin("com.example.shared", "initIos"),
        "shared/src/desktopMain/kotlin/com/example/shared/Koin.desktop.kt": _koin("com.example.shared", "initDesktop"),
        "shared/src/commonTest/kotlin/com/example/shared/KoinTest.kt": _koin("com.example.shared", "initTest"),
        "desktopApp/build.gradle.kts": DESKTOP,
        "desktopApp/src/main/kotlin/com/example/desktop/Main.kt": _koin("com.example.desktop", "main"),
        **(extra or {}),
    })


def _note(facts: scan.Facts) -> str:
    return next((n for n in facts.notes if n.startswith("instrumentation.allowed")), "")


def _rels(found: list[mark.Manifest], root: Path) -> list[tuple[str, str]]:
    return [(mark._rel(m.path, root), mark._rel(m.module, root)) for m in found]


# --- instrumentation.allowed ----------------------------------------------------

def test_allowed_holds_the_shared_modules_common_and_android_source_sets(tmp_path: Path) -> None:
    facts = scan.describe(repo(tmp_path), devices=False)
    check("the app, and the shared module's commonMain and androidMain",
          facts.allowed == ["androidApp/src/main", "shared/src/androidMain", "shared/src/commonMain"], facts.allowed)


def test_ios_desktop_and_test_source_sets_and_the_desktop_app_are_out(tmp_path: Path) -> None:
    facts = scan.describe(repo(tmp_path), devices=False)
    draft = "\n".join(scan.skeleton(facts))
    for folder in ("iosMain", "desktopMain", "commonTest", "desktopApp/"):
        check(f"the draft names no {folder}", folder not in "\n".join(facts.allowed) and folder not in draft,
              (facts.allowed, draft))
    check("the note names the desktop app as no dependency of the app", _note(facts) == (
        "instrumentation.allowed holds the app module, :androidApp, and the modules it depends on, as the build "
        "scripts say. Left out, as code the app does not run: not dependencies of the app: desktopApp"),
        facts.notes)


def test_a_glob_over_shared_modules(tmp_path: Path) -> None:
    """Every Kotlin Multiplatform module under `feature/` the app uses: one
    glob a source set; one beside them the app does not use breaks them."""
    feature = SHARED.replace("com.example.shared", "com.example.feature")
    files = {"settings.gradle.kts": 'include(":androidApp", ":feature:a", ":feature:b")\n',
             "androidApp/build.gradle.kts": APP.replace("implementation(projects.shared)",
                                                        "implementation(projects.feature.a)\n"
                                                        "    implementation(projects.feature.b)"),
             "androidApp/src/main/AndroidManifest.xml": _manifest(LAUNCHER),
             "androidApp/src/main/kotlin/com/example/app/MainActivity.kt": _activity("com.example.app",
                                                                                     "MainActivity"),
             "gradle/libs.versions.toml": CATALOG}

    def feature_module(name: str) -> None:
        files[f"feature/{name}/build.gradle.kts"] = feature
        for source_set in ("commonMain", "androidMain", "iosMain"):
            files[f"feature/{name}/src/{source_set}/kotlin/F.kt"] = "package com.example.feature\n\nclass F\n"
    feature_module("a")
    feature_module("b")
    root = write(tmp_path / "all", files)
    facts = scan.describe(root, devices=False)
    check("a glob a source set", facts.allowed == [
        "androidApp/src/main", "feature/*/src/androidMain", "feature/*/src/commonMain"], facts.allowed)
    feature_module("c")
    files["settings.gradle.kts"] = 'include(":androidApp", ":feature:a", ":feature:b", ":feature:c")\n'
    root = write(tmp_path / "some", files)
    facts = scan.describe(root, devices=False)
    check("a line a module that is in", facts.allowed == [
        "androidApp/src/main", "feature/a/src/androidMain", "feature/a/src/commonMain",
        "feature/b/src/androidMain", "feature/b/src/commonMain"], facts.allowed)
    check("the one left out is named", _note(facts).endswith("not dependencies of the app: feature/c"), facts.notes)


# --- mark -----------------------------------------------------------------------

def test_mark_proposes_nothing_outside_the_android_source_sets(tmp_path: Path) -> None:
    root = repo(tmp_path)
    allowed = scan.describe(root, devices=False).allowed
    pl = mark.plan(root, allowed=allowed, module=":androidApp")
    rows = {p.file: p for p in pl.proposals if p.kind == "di_koin"}
    check("the DI container's starts are in the plan, but the test's", set(rows) == {
        "shared/src/androidMain/kotlin/com/example/shared/Koin.android.kt",
        "shared/src/commonMain/kotlin/com/example/shared/Koin.kt",
        "shared/src/iosMain/kotlin/com/example/shared/Koin.ios.kt",
        "shared/src/desktopMain/kotlin/com/example/shared/Koin.desktop.kt",
        "desktopApp/src/main/kotlin/com/example/desktop/Main.kt"}, sorted(rows))
    inside = {f for f, p in rows.items() if mark._OUTSIDE not in p.reason}
    check("commonMain's and androidMain's are inside instrumentation.allowed", inside == {
        "shared/src/androidMain/kotlin/com/example/shared/Koin.android.kt",
        "shared/src/commonMain/kotlin/com/example/shared/Koin.kt"},
        {f: p.reason for f, p in rows.items()})
    check("the launcher's onCreate is applicable", any(
        p.kind == "activity_oncreate" and p.file.startswith("androidApp/") and p.applicable for p in pl.proposals),
        [(p.kind, p.file, p.applicable) for p in pl.proposals])
    check("none outside is applicable", all(not p.applicable for p in pl.proposals
                                             if not mark.under_allowed(p.file, allowed)),
          [(p.file, p.applicable, p.reason) for p in pl.proposals])


def test_mark_reads_the_shared_modules_android_main_manifest(tmp_path: Path) -> None:
    root = repo(tmp_path)
    check("the app's manifest and the shared module's, as its main one",
          _rels(mark.manifests(root), root) == [("androidApp/src/main/AndroidManifest.xml", "androidApp"),
                                                ("shared/src/androidMain/AndroidManifest.xml", "shared")],
          _rels(mark.manifests(root), root))
    check("an Activity it declares is known", "SettingsActivity" in mark.activity_names(root),
          mark.activity_names(root))


def test_a_launcher_the_shared_module_declares_is_the_apps(tmp_path: Path) -> None:
    """The shared module declares the launcher Activity, and the app module
    merges it: the app is read, with the launcher from the shared module,
    and `mark` proposes its `onCreate` in `androidMain`."""
    root = repo(tmp_path, {
        "androidApp/src/main/AndroidManifest.xml": _manifest(),
        "shared/src/androidMain/AndroidManifest.xml": _manifest(LAUNCHER),
        "shared/src/androidMain/kotlin/com/example/shared/MainActivity.kt": _activity(
            "com.example.shared", "MainActivity"),
    })
    (root / "androidApp/src/main/kotlin/com/example/app/MainActivity.kt").unlink()
    facts = scan.describe(root, devices=False)
    check("the app, its launcher from the shared module",
          facts.app and facts.app["module"] == ":androidApp" and facts.app.get("launcher_from") == ":shared",
          facts.app)
    pl = mark.plan(root, allowed=facts.allowed, module=":androidApp")
    on_create = [p for p in pl.proposals if p.kind == "activity_oncreate"]
    check("its onCreate, in androidMain, applicable",
          [(p.file, p.applicable) for p in on_create]
          == [("shared/src/androidMain/kotlin/com/example/shared/MainActivity.kt", True)],
          [(p.kind, p.file, p.applicable, p.reason) for p in pl.proposals])


def test_the_plugin_applied_through_a_convention_plugin(tmp_path: Path) -> None:
    root = repo(tmp_path, {
        "settings.gradle.kts": ('pluginManagement { includeBuild("build-logic") }\n'
                                'include(":androidApp", ":shared", ":desktopApp")\n'),
        "build-logic/settings.gradle.kts": 'rootProject.name = "build-logic"\n',
        "build-logic/build.gradle.kts": ("plugins { `kotlin-dsl` }\n\n"
                                         "gradlePlugin {\n    plugins {\n"
                                         '        register("kmpLibrary") {\n'
                                         '            id = "com.example.kmp.library"\n'
                                         '            implementationClass = "KmpLibraryConventionPlugin"\n'
                                         "        }\n    }\n}\n"),
        "build-logic/src/main/kotlin/KmpLibraryConventionPlugin.kt": (
            "class KmpLibraryConventionPlugin : Plugin<Project> {\n"
            "    override fun apply(target: Project): Unit = with(target) {\n"
            '        pluginManager.apply("org.jetbrains.kotlin.multiplatform")\n'
            '        pluginManager.apply("com.android.kotlin.multiplatform.library")\n'
            "    }\n}\n"),
        "shared/build.gradle.kts": "plugins { alias(libs.plugins.example.kmp.library) }\n",
    })
    check("the shared module's manifest is read",
          ("shared/src/androidMain/AndroidManifest.xml", "shared") in _rels(mark.manifests(root), root),
          _rels(mark.manifests(root), root))


def test_a_module_without_the_plugin_has_no_android_main_manifest_read(tmp_path: Path) -> None:
    """The Android plugin for multiplatform libraries reads
    `src/androidMain/AndroidManifest.xml`; `com.android.library` reads
    `src/main/AndroidManifest.xml`, and a file elsewhere is not its. A
    folder with no build script is no module, and its file is no manifest."""
    root = repo(tmp_path, {
        "shared/build.gradle.kts": 'plugins { id("com.android.library") }\nandroid { namespace = "com.example.s" }\n',
        "shared/src/main/AndroidManifest.xml": _manifest(),
        "stray/src/androidMain/AndroidManifest.xml": _manifest(),
    })
    check("its src/main manifest, as before, and none of the folder with no script",
          _rels(mark.manifests(root), root) == [("androidApp/src/main/AndroidManifest.xml", "androidApp"),
                                                ("shared/src/main/AndroidManifest.xml", "shared")],
          _rels(mark.manifests(root), root))

