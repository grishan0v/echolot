"""`scan`, `mark` and the start page on a module whose build script names its
manifest with `manifest.srcFile` (#1101).

A project laid out as Android Studio's older ones were keeps a library's
manifest beside its build script and its code in `src/`, and that manifest
declared the app's launcher Activity. Read off `src/main` alone, `scan` found
no app, `mark` had nothing to mark, `instrumentation.allowed` left out the
library's `src/`, and the start page told the root of the project that no
Android app was in its folder.
"""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from echolot import mark, project_setup, ready, scan, selftest  # noqa: E402
from tests.support import check  # noqa: E402

NS = 'xmlns:android="http://schemas.android.com/apk/res/android"'
LAUNCHING = (f'<manifest {NS}><application><activity android:name=".MainActivity">'
             f'{selftest._LAUNCHER_FILTER}</activity></application></manifest>\n')
NO_LAUNCHER = f'<manifest {NS}><application android:name=".App"></application></manifest>\n'
ACTIVITY = ("package com.example.app.core\n\nimport android.app.Activity\nimport android.os.Bundle\n\n"
            "class MainActivity : Activity() {\n"
            "    override fun onCreate(savedInstanceState: Bundle?) {\n"
            "        super.onCreate(savedInstanceState)\n"
            "        setContentView(R.layout.main)\n"
            "    }\n}\n")
APPLICATION = ("package com.example.app\n\nimport android.app.Application\n\n"
               "class App : Application() {\n    override fun onCreate() {\n        super.onCreate()\n    }\n}\n")

# The library of the report, reduced, in each language a build script is
# written in: its manifest at the module's root, its code in `src/`.
CORE_KTS = ('plugins { id("com.android.library") }\n'
            "android {\n"
            '    namespace = "com.example.app.core"\n'
            '    sourceSets.getByName("main") {\n'
            '        manifest.srcFile("AndroidManifest.xml")   // at the module\'s root\n'
            '        java.srcDirs("src")\n'
            '        res.srcDirs("res")\n'
            "    }\n}\n")
CORE_GROOVY = ("apply plugin: 'com.android.library'\n"
               "android {\n"
               "    namespace 'com.example.app.core'\n"
               "    sourceSets {\n"
               "        main {\n"
               "            manifest.srcFile 'AndroidManifest.xml'\n"
               "            java.srcDirs = ['src']\n"
               "            res.srcDirs = ['res']\n"
               "        }\n"
               "    }\n}\n")


def _write(root: Path, files: dict[str, str]) -> Path:
    for rel, text in files.items():
        path = root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
    return root


def _report_shape(root: Path, core: str, name: str) -> Path:
    """The shape of the report: an application whose `src/main` manifest
    names its Application class, and the library it merges, which declares
    the launcher in a manifest its script names."""
    return _write(root, {
        "settings.gradle.kts": 'include(":apps:app", ":apps:app-core")\n',
        "apps/app/build.gradle.kts": ('plugins { id("com.android.application") }\n'
                                      'android { namespace = "com.example.app" }\n'
                                      'dependencies { implementation(project(":apps:app-core")) }\n'),
        "apps/app/src/main/AndroidManifest.xml": NO_LAUNCHER,
        "apps/app/src/main/java/com/example/app/App.kt": APPLICATION,
        f"apps/app-core/{name}": core,
        "apps/app-core/AndroidManifest.xml": LAUNCHING,
        "apps/app-core/src/com/example/app/core/MainActivity.kt": ACTIVITY,
    })


def _rels(found: list[mark.Manifest], root: Path) -> list[tuple[str, str]]:
    return [(m.path.relative_to(root).as_posix(), mark._rel(m.module, root)) for m in found]


# --- the reader ------------------------------------------------------------------

@pytest.mark.parametrize("script, sets", [
    # Groovy: the container, a block per set, a chain through one.
    (CORE_GROOVY, {"main": ("AndroidManifest.xml", ["src"])}),
    ("android.sourceSets.main.manifest.srcFile 'm/AndroidManifest.xml'\n",
     {"main": ("m/AndroidManifest.xml", [])}),
    ("android { sourceSets.main { manifest { srcFile \"${projectDir}/AndroidManifest.xml\" } } }\n",
     {"main": ("AndroidManifest.xml", [])}),
    ("android { sourceSets { main.java.srcDir 'gen' ; debug { manifest.srcFile 'debug/AndroidManifest.xml' } } }\n",
     {"main": (None, ["gen"]), "debug": ("debug/AndroidManifest.xml", [])}),
    # Kotlin: by name, through `named(…).configure`, the multiplatform template's index.
    (CORE_KTS, {"main": ("AndroidManifest.xml", ["src"])}),
    ('android {\n    sourceSets["main"].manifest.srcFile("src/androidMain/AndroidManifest.xml")\n}\n',
     {"main": ("src/androidMain/AndroidManifest.xml", [])}),
    ('android { sourceSets.named("main").configure { manifest.srcFile(file("$projectDir/x/AndroidManifest.xml"))'
     '; kotlin.srcDirs("kt") } }\n',
     {"main": ("x/AndroidManifest.xml", ["kt"])}),
    # A string under an `if` counts whichever way it goes, each folder once.
    ('android { sourceSets { getByName("main") {\n'
     '    java.srcDirs(if (v4) listOf("src", "v4/src") else listOf("src", "v3/src"))\n} } }\n',
     {"main": (None, ["src", "v4/src", "v3/src"])}),
    # Over lines, and a trailing comma.
    ('android {\n  sourceSets {\n    getByName("main").java.srcDirs(\n      "src",\n      "gen/src",\n    )\n  }\n}\n',
     {"main": (None, ["src", "gen/src"])}),
])
def test_the_reader_takes_what_a_script_names_for_a_set(tmp_path: Path, script: str, sets: dict) -> None:
    (tmp_path / "build.gradle").write_text(script, encoding="utf-8")
    found = mark.source_sets(tmp_path / "build.gradle")
    got = {name: (s.manifest.relative_to(tmp_path).as_posix() if s.manifest else None,
                  [p.relative_to(tmp_path).as_posix() for p in s.sources])
           for name, s in found.items() if s.manifest or s.sources}
    check("each set's manifest and folders, from the module's folder", got == sets, (got, sets))


@pytest.mark.parametrize("script", [
    # A comment, a string, and a path from another folder name nothing here.
    "android { sourceSets { main { // manifest.srcFile 'AndroidManifest.xml'\n } } }\n",
    "/* android.sourceSets.main.manifest.srcFile 'AndroidManifest.xml' */\n",
    "def text = \"sourceSets { main { manifest.srcFile 'AndroidManifest.xml' } }\"\n",
    'android { sourceSets { getByName("main") { manifest.srcFile(rootProject.file("AndroidManifest.xml"))\n'
    '    java.srcDir(layout.buildDirectory.dir("gen")); java.srcDir("$buildDir/x") } } }\n',
    # A brace inside a string opens no set.
    'android { sourceSets { println("main { manifest.srcFile(x)") } }\n',
    # Every set at once is no set by name.
    "android { sourceSets.all { manifest.srcFile 'AndroidManifest.xml' } }\n",
    # Kotlin Multiplatform's own sets have no manifest.
    "kotlin { sourceSets { val androidMain by getting { dependencies { } } } }\n",
])
def test_the_reader_names_nothing_it_cannot_read(tmp_path: Path, script: str) -> None:
    (tmp_path / "build.gradle").write_text(script, encoding="utf-8")
    found = mark.source_sets(tmp_path / "build.gradle")
    check("no manifest and no folder", not any(s.manifest or s.sources for s in found.values()), found)


# --- the report's shape --------------------------------------------------------------

@pytest.mark.parametrize("core, name", [(CORE_KTS, "build.gradle.kts"), (CORE_GROOVY, "build.gradle")],
                         ids=["kotlin", "groovy"])
def test_the_launcher_in_a_manifest_the_script_names_is_found(tmp_path: Path, core: str, name: str) -> None:
    root = _report_shape(tmp_path, core, name)
    check("both modules' manifests are read, each with its module",
          _rels(mark.manifests(root), root) == [("apps/app/src/main/AndroidManifest.xml", "apps/app"),
                                                ("apps/app-core/AndroidManifest.xml", "apps/app-core")],
          _rels(mark.manifests(root), root))
    facts = scan.describe(root, devices=False)
    # Which module the draft then measures is #1100's: the library's launcher
    # counts for the application that merges it.
    check("the app is found by its launcher", facts.app is not None
          and facts.app["activity"] == "com.example.app.core.MainActivity", facts.app)
    check("nothing says the launcher is missing", not facts.looked
          and not any("launcher Activity in" in n for n in facts.notes), facts.notes)
    check("allowed holds the library's src/ beside the src/main glob",
          facts.allowed == ["apps/*/src/main", "apps/app-core/src"], facts.allowed)
    pl = mark.plan(root, allowed=facts.allowed)
    started = [p for p in pl.proposals if p.kind == "activity_oncreate"]
    check("mark proposes the launcher's onCreate, inside allowed",
          [(p.file, p.applicable) for p in started]
          == [("apps/app-core/src/com/example/app/core/MainActivity.kt", True)],
          [(p.file, p.applicable, p.reason) for p in pl.proposals])
    chosen = mark.plan(root, module=":apps:app-core")
    check("and --module takes the library by its module path", not chosen.ambiguity
          and "apps/app-core/src/com/example/app/core/MainActivity.kt" in [p.file for p in chosen.proposals],
          (chosen.ambiguity, chosen.notes))


@pytest.mark.parametrize("core, name", [(CORE_KTS, "build.gradle.kts"), (CORE_GROOVY, "build.gradle")],
                         ids=["kotlin", "groovy"])
def test_root_at_the_library_finds_it_too(tmp_path: Path, core: str, name: str) -> None:
    """`--root apps/app-core` gave the same note again: following "pass
    --root" led nowhere."""
    facts = scan.describe(_report_shape(tmp_path, core, name) / "apps/app-core", devices=False)
    check("the launcher is found from the module's own folder",
          facts.app is not None and facts.app["manifest"] == "AndroidManifest.xml", (facts.app, facts.notes))


@pytest.mark.parametrize("script, name", [
    ("android {\n    namespace 'com.example.app'\n    defaultConfig { applicationId 'com.example.app' }\n"
     "    sourceSets { main { manifest.srcFile 'AndroidManifest.xml'; java.srcDirs = ['src'] } }\n}\n",
     "build.gradle"),
    ('android {\n    namespace = "com.example.app"\n    defaultConfig { applicationId = "com.example.app" }\n'
     '    sourceSets.getByName("main") {\n        manifest.srcFile("AndroidManifest.xml")\n'
     '        java.srcDirs("src")\n    }\n}\n', "build.gradle.kts"),
], ids=["groovy", "kotlin"])
def test_an_application_whose_script_names_its_manifest(tmp_path: Path, script: str, name: str) -> None:
    """The app module itself, in either language. Its `src/main` manifest is
    one the build does not read, and is left out as the build leaves it."""
    root = _write(tmp_path, {
        "settings.gradle": "include ':app'\n",
        f"app/{name}": "plugins { id 'com.android.application' }\n" if name == "build.gradle" else
        'plugins { id("com.android.application") }\n',
        "app/AndroidManifest.xml": LAUNCHING,
        "app/src/main/AndroidManifest.xml": LAUNCHING.replace(".MainActivity", ".OldActivity"),
        "app/src/com/example/app/core/MainActivity.kt": ACTIVITY,
    })
    (root / "app" / name).write_text((root / "app" / name).read_text(encoding="utf-8") + script, encoding="utf-8")
    check("the module's one manifest is the one its script names",
          _rels(mark.manifests(root), root) == [("app/AndroidManifest.xml", "app")], _rels(mark.manifests(root), root))
    facts = scan.describe(root, devices=False)
    check("the app, its module and its id", facts.app["module"] == ":app" and facts.app["dir"] == "app"
          and facts.app["manifest"] == "app/AndroidManifest.xml" and facts.app["launcher"] == ".MainActivity"
          and facts.app["application_id"] == "com.example.app", facts.app)
    check("no second launcher from the file the build leaves out",
          not any("several modules" in n for n in facts.notes), facts.notes)
    check("allowed is the folder the script names", facts.allowed == ["app/src"], facts.allowed)
    draft = "\n".join(scan.skeleton(facts))
    check("the draft starts the launcher it names", 'activity: "com.example.app.MainActivity"' in draft, draft)


def test_a_project_with_both_forms_and_a_plain_module(tmp_path: Path) -> None:
    root = _write(tmp_path, {
        "settings.gradle.kts": 'include(":app", ":lib", ":feature:home")\n',
        "app/build.gradle.kts": ('plugins { id("com.android.application") }\n'
                                 'android {\n    namespace = "com.example.app"\n'
                                 '    sourceSets["main"].manifest.srcFile("src/androidMain/AndroidManifest.xml")\n}\n'
                                 'dependencies {\n    implementation(project(":lib"))\n'
                                 '    implementation(project(":feature:home"))\n}\n'),
        "app/src/androidMain/AndroidManifest.xml": LAUNCHING,
        "app/src/main/java/com/example/app/core/MainActivity.kt": ACTIVITY,
        "lib/build.gradle": CORE_GROOVY,
        "lib/AndroidManifest.xml": NO_LAUNCHER,
        "lib/src/com/example/app/App.kt": APPLICATION,
        "feature/home/build.gradle.kts": 'plugins { id("com.android.library") }\n',
        "feature/home/src/main/AndroidManifest.xml": f"<manifest {NS}/>\n",
        "feature/home/src/main/java/com/example/home/Home.kt": "package com.example.home\n\nclass Home\n",
    })
    check("each module's manifest, wherever its script puts it",
          _rels(mark.manifests(root), root) == [("app/src/androidMain/AndroidManifest.xml", "app"),
                                                ("feature/home/src/main/AndroidManifest.xml", "feature/home"),
                                                ("lib/AndroidManifest.xml", "lib")],
          _rels(mark.manifests(root), root))
    facts = scan.describe(root, devices=False)
    check("the app is the module the Kotlin script points", facts.app["module"] == ":app"
          and facts.app["manifest"] == "app/src/androidMain/AndroidManifest.xml", facts.app)
    check("allowed: the src/main trees and the Groovy library's src/",
          facts.allowed == ["app/src/main", "feature/*/src/main", "lib/src"], facts.allowed)


def test_a_plain_project_reads_as_it_did(tmp_path: Path) -> None:
    """No script names a manifest: `src/main` as before, and a script naming
    a file that is not there leaves the module's `src/main` one in place."""
    root = _write(tmp_path / "project", {
        "settings.gradle": "include ':app', ':core'\n",
        "app/build.gradle": "android { namespace 'com.example.app' }\n",
        "app/src/main/AndroidManifest.xml": LAUNCHING,
        "app/src/main/java/com/example/app/core/MainActivity.kt": ACTIVITY,
        "core/build.gradle": "android { sourceSets { main { manifest.srcFile 'gone/AndroidManifest.xml' } } }\n",
        "core/src/main/AndroidManifest.xml": f"<manifest {NS}/>\n",
        "outside/build.gradle": "android { sourceSets { main { manifest.srcFile '../../AndroidManifest.xml' } } }\n",
    })
    (tmp_path / "AndroidManifest.xml").write_text(LAUNCHING, encoding="utf-8")
    check("src/main, and nothing from outside the root",
          _rels(mark.manifests(root), root) == [("app/src/main/AndroidManifest.xml", "app"),
                                                ("core/src/main/AndroidManifest.xml", "core")],
          _rels(mark.manifests(root), root))
    facts = scan.describe(root, devices=False)
    check("the app and allowed as before", facts.app["module"] == ":app" and facts.allowed == ["app/src/main"],
          (facts.app, facts.allowed))


def test_a_build_type_s_manifest_the_script_names_makes_it_profileable(tmp_path: Path) -> None:
    """The source sets `scan` reads besides `main`: a build type made to
    measure on, its manifest in a folder its script names (#1006)."""
    profileable = (f'<manifest {NS}><application><profileable android:shell="true" />'
                   '</application></manifest>\n')
    root = _write(tmp_path, {
        "settings.gradle": "include ':app'\n",
        "app/build.gradle": ("android {\n    namespace 'com.example.app'\n"
                             "    buildTypes {\n        benchmark {\n            initWith release\n"
                             "            debuggable false\n        }\n    }\n"
                             "    sourceSets {\n        benchmark {\n"
                             "            manifest.srcFile 'flavors/benchmark/AndroidManifest.xml'\n"
                             "        }\n    }\n}\n"),
        "app/src/main/AndroidManifest.xml": LAUNCHING,
        "app/flavors/benchmark/AndroidManifest.xml": profileable,
    })
    facts = scan.describe(root, devices=False)
    check("the build type is profileable by the file its script names",
          scan.profileable_source_sets(root, facts.app) == {"benchmark": "app/flavors/benchmark/AndroidManifest.xml"},
          scan.profileable_source_sets(root, facts.app))
    bench = next(b for b in facts.build_types if b["name"] == "benchmark")
    check("and the build type says so", bench.get("profileable_manifest") == "app/flavors/benchmark/AndroidManifest.xml",
          bench)


# --- where nothing has a launcher --------------------------------------------------------

def _library_only(root: Path) -> Path:
    return _write(root, {
        "settings.gradle.kts": 'include(":core", ":lib")\n',
        "core/build.gradle.kts": 'plugins { id("com.android.library") }\n',
        "core/src/main/AndroidManifest.xml": f"<manifest {NS}/>\n",
        "lib/build.gradle": CORE_GROOVY,
        "lib/AndroidManifest.xml": NO_LAUNCHER,
    })


def test_scan_and_mark_name_the_manifests_they_read(tmp_path: Path) -> None:
    root = _library_only(tmp_path)
    facts = scan.describe(root, devices=False)
    said = ("none of the 2 manifests read here declares a launcher Activity: core/src/main/AndroidManifest.xml, "
            "lib/AndroidManifest.xml")
    check("scan names the manifests", facts.app is None and any(n.startswith(said) for n in facts.notes), facts.notes)
    check("and the folders it read", facts.looked == ["core", "lib"], facts.looked)
    pl = mark.plan(root)
    check("mark says the same", any(n.startswith(said) and "pass --root" in n for n in pl.notes), pl.notes)


def test_a_project_with_no_manifest_at_all_names_its_modules(tmp_path: Path) -> None:
    root = _write(tmp_path, {
        "settings.gradle.kts": 'include(":a", ":b")\n',
        "build.gradle.kts": "",
        "a/build.gradle.kts": 'plugins { id("com.android.library") }\n',
        "b/build.gradle.kts": 'plugins { id("com.android.library") }\n',
    })
    facts = scan.describe(root, devices=False)
    check("the modules read, the root's left out", facts.looked == ["a", "b"], facts.looked)
    check("and where a manifest is read", any(n.startswith("no manifest here declares a launcher Activity: there is none "
                                                         "where echolot reads one") for n in facts.notes), facts.notes)
    line = ready.app(None, facts, ready.scan_says(facts))
    check("the page names them", "`a`, `b`" in line["text"] and "no Android project" not in line["text"], line)


def test_the_page_at_the_root_of_a_project_with_no_launcher(tmp_path: Path, monkeypatch) -> None:
    """It said "no Android project with a launcher Activity is in this
    folder" there, and sent the user to a folder that does not exist."""
    root = _library_only(tmp_path)
    monkeypatch.chdir(root)
    page = ready.read(root, "echolot.yml", ready.Sources(scan=lambda r: scan.describe(r, devices=False),
                                                          pick_device=lambda serial: "EXAMPLE0001"))
    line = page["ready"][2]
    check("the app line says where it looked", line["tone"] == ready.RED and "the modules in `core`, `lib`"
          in line["text"] and "manifest.srcFile" in line["text"], line)
    check("and never that no Android app is in the folder",
          "no Android" not in line["text"] and "no Android" not in page["next"]["text"], (line, page["next"]))
    check("the step stays this folder's", page["next"]["kind"] == "init" and page["next"]["command"] == "echolot init",
          page["next"])
    drafted = project_setup.draft(page["facts"])
    check("the setup leaves the agent's way open", not drafted["can"] and not drafted.get("no_app")
          and "`core`, `lib`" in drafted["plain"] and "no Android" not in drafted["plain"], drafted)


def test_an_empty_folder_still_has_no_android_app(tmp_path: Path) -> None:
    facts = scan.describe(tmp_path, devices=False)
    line = ready.app(None, facts, ready.scan_says(facts))
    check("nothing was read", facts.looked == [], facts.looked)
    check("and the page says what it said", "no Android project with a launcher Activity is in this folder"
          in line["text"], line)
    check("the draft too", project_setup.draft(facts).get("no_app") is True, project_setup.draft(facts))
    check("a long list is counted", ready.looked_words(["a", "b", "c", "d", "e"]) == "`a`, `b`, `c` and 2 more"
          and ready.looked_words(["."]) == "this folder", ready.looked_words(["a", "b", "c", "d", "e"]))
