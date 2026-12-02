"""`echolot scan` where the launcher Activity is a library's (#1100).

A multi-app repository kept its `MainActivity`, launcher filter and all, in a
library module that two application modules depend on; the applications'
own manifests declare no launcher, they get the library's by merging. `scan`
took the module whose manifest declares the launcher, the library, gave it
its namespace as the package (#1033, right for an application only), and the
two applications were never named: Set it up wrote a package no phone has.

The app is a module that applies `com.android.application`, directly or
through a convention plugin of the build (#1034). A library's launcher counts
for the applications that depend on it.
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from echolot import project_setup, scan, selftest  # noqa: E402
from tests.support import check  # noqa: E402

LAUNCHER = ('<manifest xmlns:android="http://schemas.android.com/apk/res/android"><application>'
            f'<activity android:name=".MainActivity" android:exported="true">{selftest._LAUNCHER_FILTER}'
            '</activity></application></manifest>\n')
PLAIN = ('<manifest xmlns:android="http://schemas.android.com/apk/res/android">'
         '<application android:label="app" /></manifest>\n')


def _write(root: Path, rel: str, text: str) -> None:
    path = root / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


def _application(name: str, package: str, plugin: str, beta: bool, common: str = 'project(":app-common")') -> str:
    return (f"plugins {{ {plugin} }}\n"
            "android {\n"
            f'    namespace = "{package}"\n'
            f'    defaultConfig {{ applicationId = "{package}" }}\n'
            "    buildTypes {\n"
            '        debug { applicationIdSuffix = ".debug" }\n'
            + ('        create("beta") { initWith(getByName("release")); applicationIdSuffix = ".beta" }\n'
               if beta else "")
            + "    }\n}\n"
            f"dependencies {{\n    implementation({common})\n"
            '    testImplementation(project(":testing"))\n}\n')


def repo(root: Path) -> Path:
    """The issue's shape, reduced: Kotlin DSL, a version catalog, convention
    plugins in an included build. `:app-common` is a library through a
    convention plugin and holds the launcher; `:app-one` applies
    `com.android.application` itself, `:app-two` through a convention plugin
    and reaches the library by its type-safe accessor."""
    _write(root, "settings.gradle.kts",
           'pluginManagement { includeBuild("build-logic") }\n'
           'enableFeaturePreview("TYPESAFE_PROJECT_ACCESSORS")\n'
           'include(":app-common", ":app-one", ":app-two", ":testing")\n')
    _write(root, "gradle/libs.versions.toml",
           '[versions]\nagp = "8.7.0"\n\n[plugins]\n'
           'android-application = { id = "com.android.application", version.ref = "agp" }\n'
           'example-android-library = { id = "example.android.library" }\n'
           'example-android-application = { id = "example.android.application" }\n')
    logic = "build-logic/convention"
    _write(root, f"{logic}/build.gradle.kts",
           "plugins { `kotlin-dsl` }\n"
           "gradlePlugin {\n  plugins {\n"
           '    register("androidLibrary") {\n'
           "      id = libs.plugins.example.android.library.get().pluginId\n"
           '      implementationClass = "AndroidLibraryConventionPlugin"\n    }\n'
           '    register("androidApplication") {\n'
           "      id = libs.plugins.example.android.application.get().pluginId\n"
           '      implementationClass = "AndroidApplicationConventionPlugin"\n    }\n'
           "  }\n}\n")
    _write(root, f"{logic}/src/main/kotlin/AndroidLibraryConventionPlugin.kt",
           "class AndroidLibraryConventionPlugin : Plugin<Project> {\n"
           "    override fun apply(target: Project) {\n"
           '        with(target) { with(pluginManager) { apply("com.android.library") } }\n'
           "    }\n}\n")
    _write(root, f"{logic}/src/main/kotlin/AndroidApplicationConventionPlugin.kt",
           "class AndroidApplicationConventionPlugin : Plugin<Project> {\n"
           "    override fun apply(target: Project) {\n"
           '        with(target) { with(pluginManager) { apply("com.android.application") } }\n'
           "    }\n}\n")
    _write(root, "app-common/build.gradle.kts",
           'plugins { alias(libs.plugins.example.android.library) }\n'
           'android { namespace = "com.example.app.common" }\n')
    _write(root, "app-common/src/main/AndroidManifest.xml", LAUNCHER)
    _write(root, "app-common/src/main/java/com/example/app/common/MainActivity.kt",
           "package com.example.app.common\nclass MainActivity\n")
    _write(root, "app-one/build.gradle.kts",
           _application("one", "com.example.one", 'id("com.android.application")', beta=True))
    _write(root, "app-one/src/main/AndroidManifest.xml", PLAIN)
    _write(root, "app-two/build.gradle.kts",
           _application("two", "com.example.two", "alias(libs.plugins.example.android.application)", beta=False,
                        common="projects.appCommon"))
    _write(root, "app-two/src/main/AndroidManifest.xml", PLAIN)
    _write(root, "testing/build.gradle.kts", 'plugins { id("com.android.library") }\n'
                                             'android { namespace = "com.example.testing" }\n')
    _write(root, "testing/src/main/AndroidManifest.xml", LAUNCHER)
    return root


def _packages(facts: scan.Facts) -> set[str]:
    return {v.get("application_id") for v in facts.variants}


def test_the_app_is_an_application_that_merges_the_library_s_launcher(tmp_path: Path) -> None:
    facts = scan.describe(repo(tmp_path), devices=False)
    text = scan.render(facts)
    check("an application module is read, the first by its path", facts.app and facts.app["module"] == ":app-one",
          facts.app)
    check("its launcher is the library's, by its full name",
          facts.app["activity"] == "com.example.app.common.MainActivity"
          and facts.app["launcher_from"] == ":app-common", facts.app)
    check("its package is its own applicationId", facts.app["application_id"] == "com.example.one"
          and "application_id_by" not in facts.app, facts.app)
    check("its variants install as it does",
          _packages(facts) == {"com.example.one", "com.example.one.debug", "com.example.one.beta"},
          [(v["name"], v.get("application_id")) for v in facts.variants])
    check("no line gives the library's namespace as a package", "`com.example.app.common`" not in text
          .replace("namespace `com.example.app.common`", ""), text)
    check("the module line says where the launcher is from",
          "App module `:app-one` (app-one)" in text and "launcher `.MainActivity` (from `:app-common`)" in text,
          text[:600])


def test_both_applications_are_listed_with_their_packages_and_why_one_is_read(tmp_path: Path) -> None:
    facts = scan.describe(repo(tmp_path), devices=False)
    note = next((n for n in facts.notes if n.startswith("several application modules")), "")
    check("a note names both", ":app-one" in note and ":app-two" in note, facts.notes)
    check("with the packages their variants install as",
          "`com.example.one`, `com.example.one.beta`, `com.example.one.debug`" in note
          and "`com.example.two`, `com.example.two.debug`" in note, note)
    check("and says which one is read and why", "is read" in note and "first by its path" in note, note)
    check("the library is no candidate of its own",
          not any("several modules declare a launcher" in n for n in facts.notes), facts.notes)
    check("nor is the test library that only a test depends on", "com.example.testing" not in note, note)


def test_the_page_writes_the_application_s_package_and_names_the_choice(tmp_path: Path) -> None:
    drafted = project_setup.draft(scan.describe(repo(tmp_path), devices=False))
    check("the page can set it up", drafted["can"], drafted)
    check("Set it up writes the application's package", drafted["package"] == "com.example.one"
          and "package: com.example.one\n" in drafted["text"]
          # Its debug and beta builds install beside it under longer names (#1113).
          and 'process: "com.example.one"\n' in drafted["text"],
          drafted.get("text"))
    check("the runner starts the library's Activity, by its full name",
          'activity: "com.example.app.common.MainActivity"' in drafted["text"], drafted.get("text"))
    check("the page says which app was taken, and the other",
          any(":app-two" in line and "com.example.two" in line for _, line in drafted["noted"]), drafted["noted"])


def test_a_library_with_a_launcher_no_application_depends_on_gives_no_package(tmp_path: Path) -> None:
    """Read all the same, for its launcher: `--root` at a library's folder
    finds it (#1101). Its namespace is no package, so the page writes none."""
    _write(tmp_path, "settings.gradle.kts", 'include(":lib")\n')
    _write(tmp_path, "lib/build.gradle.kts", 'plugins { id("com.android.library") }\n'
                                              'android { namespace = "com.example.lib" }\n')
    _write(tmp_path, "lib/src/main/AndroidManifest.xml", LAUNCHER)
    facts = scan.describe(tmp_path, devices=False)
    check("the library is read, as a library", facts.app and facts.app["module"] == ":lib"
          and facts.app["library"] is True, facts.app)
    check("and its namespace is not taken as a package", facts.app["application_id"] is None
          and "application_id_by" not in facts.app and _packages(facts) <= {None}, facts.app)
    check("the note says the launcher is a library's",
          any(n.startswith("the launcher Activity is declared by :lib (lib), which applies com.android.library, "
                           "and no application module here depends on it") for n in facts.notes), facts.notes)
    drafted = project_setup.draft(facts)
    check("the page writes nothing, and says why", not drafted["can"] and any(
        ":lib is a library, which AGP never installs" in line for _, line in drafted["says"]), drafted)


def test_a_single_application_with_its_own_launcher_reads_as_before(tmp_path: Path) -> None:
    _write(tmp_path, "settings.gradle.kts", 'include(":app", ":lib")\n')
    _write(tmp_path, "app/build.gradle.kts", 'plugins { id("com.android.application") }\n'
                                              'android { namespace = "com.example.app" }\n'
                                              'dependencies { implementation(project(":lib")) }\n')
    _write(tmp_path, "app/src/main/AndroidManifest.xml", LAUNCHER)
    _write(tmp_path, "lib/build.gradle.kts", 'plugins { id("com.android.library") }\n'
                                              'android { namespace = "com.example.lib" }\n')
    _write(tmp_path, "lib/src/main/AndroidManifest.xml", PLAIN)
    facts = scan.describe(tmp_path, devices=False)
    check(":app, by its namespace (#1033)", facts.app["module"] == ":app"
          and facts.app["application_id"] == "com.example.app" and facts.app["application_id_by"] == "namespace"
          and "launcher_from" not in facts.app, facts.app)
    check("no note of several", not any(n.startswith("several") for n in facts.notes), facts.notes)


def test_groovy_a_library_reached_through_another_and_a_moved_module(tmp_path: Path) -> None:
    """`implementation project(':core')` in Groovy, the launcher two libraries
    away, and a module `settings.gradle` moves with `projectDir`: the
    manifest merger reaches it all the same."""
    _write(tmp_path, "settings.gradle",
           "include ':mobile', ':core', ':ui'\n"
           "project(':ui').projectDir = file('libs/ui-impl')\n")
    _write(tmp_path, "mobile/build.gradle",
           "apply plugin: 'com.android.application'\n"
           "android {\n    namespace 'com.example.mobile'\n    defaultConfig { applicationId 'com.example.mobile' }\n}\n"
           "dependencies { implementation project(':core') }\n")
    _write(tmp_path, "mobile/src/main/AndroidManifest.xml", PLAIN)
    _write(tmp_path, "core/build.gradle",
           "apply plugin: 'com.android.library'\nandroid { namespace 'com.example.core' }\n"
           "dependencies { api project(path: ':ui') }\n")
    _write(tmp_path, "core/src/main/AndroidManifest.xml", PLAIN)
    _write(tmp_path, "libs/ui-impl/build.gradle",
           "plugins { id 'com.android.library' }\nandroid { namespace 'com.example.ui' }\n")
    _write(tmp_path, "libs/ui-impl/src/main/AndroidManifest.xml", LAUNCHER)
    facts = scan.describe(tmp_path, devices=False)
    check(":mobile, with the launcher of the moved library", facts.app and facts.app["module"] == ":mobile"
          and facts.app["activity"] == "com.example.ui.MainActivity"
          and facts.app["application_id"] == "com.example.mobile", facts.app)


def test_what_a_module_is(tmp_path: Path) -> None:
    check("both plugins: not read", scan.module_kind(
        'plugins { id("com.android.application") }\napply(plugin = "com.android.library")\n', None) is None)
    check("neither", scan.module_kind('plugins { id("org.jetbrains.kotlin.jvm") }\n', None) is None)
    check("the old Groovy names", scan.module_kind("apply plugin: 'android-library'\n", None) == "library"
          and scan.module_kind("apply plugin: 'android'\n", None) == "application")
    check("a test's dependency is not merged", scan.project_dependencies(
        'dependencies {\n    androidTestImplementation(project(":a"))\n    debugImplementation(projects.b)\n'
        '    kover(project(":c"))\n}\n') == {"projects.b"})


def test_two_libraries_and_an_application_with_its_own(tmp_path: Path) -> None:
    """An application's own launcher before one a library merges into it; the
    note names each library."""
    _write(tmp_path, "settings.gradle.kts", 'include(":app", ":first", ":second", ":lib-a", ":lib-b")\n')
    for lib in ("lib-a", "lib-b"):
        _write(tmp_path, f"{lib}/build.gradle.kts", 'plugins { id("com.android.library") }\n'
                                                    f'android {{ namespace = "com.example.{lib[-1]}" }}\n')
        _write(tmp_path, f"{lib}/src/main/AndroidManifest.xml", LAUNCHER)
    _write(tmp_path, "app/build.gradle.kts", _application("app", "com.example.app", 'id("com.android.application")',
                                                          beta=False, common='project(":lib-a")'))
    _write(tmp_path, "app/src/main/AndroidManifest.xml", LAUNCHER.replace(".MainActivity", ".Own"))
    _write(tmp_path, "first/build.gradle.kts", _application("first", "com.example.first",
                                                            'id("com.android.application")', beta=False,
                                                            common='project(":lib-a")'))
    _write(tmp_path, "second/build.gradle.kts", _application("second", "com.example.second",
                                                             'id("com.android.application")', beta=False,
                                                             common='project(":lib-b")'))
    facts = scan.describe(tmp_path, devices=False)
    check(":app, by its own launcher", facts.app["module"] == ":app" and facts.app["launcher"] == ".Own"
          and "launcher_from" not in facts.app, facts.app)
    check("its manifest is its own, the others' none", facts.app["manifest"] == "app/src/main/AndroidManifest.xml",
          facts.app)
    note = next((n for n in facts.notes if n.startswith("several application modules")), "")
    check("the note names both libraries, and why :app is read",
          "the libraries :lib-a, :lib-b declare one" in note and ":app is read: it is named `app`" in note
          and "`com.example.second`, `com.example.second.debug`" in note, note)
    check("the others are kept", [o["module"] for o in facts.app["others"]] == [":first", ":second"],
          facts.app["others"])


def test_an_applicationid_held_in_a_val_of_the_script_read_from_the_root_s_extra(tmp_path: Path) -> None:
    """The application's id is `val appIdVal = rootProject.extra["appId"]
    .toString()`: read off the library, the namespace happened to be that
    id; read off the application, the `val` is followed to the root's
    `extra` (#1004)."""
    _write(tmp_path, "settings.gradle.kts", 'include(":app", ":common")\n')
    _write(tmp_path, "build.gradle.kts", 'extra["appId"] = "com.example.one"\n')
    _write(tmp_path, "app/build.gradle.kts",
           'plugins { id("com.android.application") }\n'
           'val appIdVal = rootProject.extra["appId"].toString()\n'
           'android {\n    namespace = "com.example.mobile.app"\n'
           '    defaultConfig { applicationId = appIdVal }\n'
           '    buildTypes { debug { applicationIdSuffix = ".debug" } }\n}\n'
           'dependencies { implementation(project(":common")) }\n')
    _write(tmp_path, "app/src/main/AndroidManifest.xml", PLAIN)
    _write(tmp_path, "common/build.gradle.kts", 'plugins { id("com.android.library") }\n'
                                                 'android { namespace = "com.example.one" }\n')
    _write(tmp_path, "common/src/main/AndroidManifest.xml", LAUNCHER)
    facts = scan.describe(tmp_path, devices=False)
    check("the root's extra, through the val", facts.app["application_id"] == "com.example.one"
          and _packages(facts) == {"com.example.one", "com.example.one.debug"}, (facts.app, facts.variants))
    check("a val that holds itself is no loop", scan.resolve("x", None, "val x = x\n") is None)
