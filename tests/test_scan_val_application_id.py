"""`echolot scan` where the applicationId is a `val` of the module's script
that holds the root script's `extra` (#1102).

A field run met `val appIdVal = rootProject.extra["appId"].toString()` in the
application module, used in `defaultConfig`, with the `.debug` suffix set in a
precompiled script plugin of `build-logic` and carried by `initWith` into two
other build types. The draft said the placeholder package and every variant
installed as "`?` + ?". #1100 follows a `val` of the script once; these tests
hold the issue's own shape, in Kotlin and in Groovy.
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from echolot import scan, selftest  # noqa: E402
from tests.support import check  # noqa: E402

LAUNCHER = ('<manifest xmlns:android="http://schemas.android.com/apk/res/android"><application>'
            f'<activity android:name=".MainActivity" android:exported="true">{selftest._LAUNCHER_FILTER}'
            '</activity></application></manifest>\n')


def _write(root: Path, rel: str, text: str) -> None:
    path = root / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


def _installs(facts: scan.Facts) -> dict[str, str]:
    return {v["name"]: v.get("application_id") for v in facts.variants}


def repo(root: Path) -> Path:
    """The issue's shape, reduced: the root's `extra`, a `val` in the app
    module, the build types in a precompiled script plugin."""
    _write(root, "settings.gradle.kts", 'pluginManagement { includeBuild("build-logic") }\n'
                                        'include(":apps:app")\n')
    _write(root, "build.gradle.kts", 'extra["appId"] = "com.example.player"\n')
    _write(root, "build-logic/settings.gradle.kts", 'rootProject.name = "build-logic"\n')
    _write(root, "build-logic/build.gradle.kts", "plugins { `kotlin-dsl` }\n")
    _write(root, "build-logic/src/main/kotlin/example.android.application.gradle.kts",
           'plugins { id("com.android.application") }\n'
           "android {\n"
           "    buildTypes {\n"
           '        getByName("debug") { applicationIdSuffix = ".debug" }\n'
           '        create("dev") { initWith(getByName("debug")) }\n'
           '        create("nightly") { initWith(getByName("debug")); isDebuggable = false }\n'
           "    }\n}\n")
    _write(root, "apps/app/build.gradle.kts",
           'plugins { id("example.android.application") }\n'
           'val appIdVal = rootProject.extra["appId"].toString()\n'
           "android {\n"
           '    namespace = "com.example.player.mobile"\n'
           "    defaultConfig { applicationId = appIdVal }\n"
           "}\n")
    _write(root, "apps/app/src/main/AndroidManifest.xml", LAUNCHER)
    return root


def test_the_issue_s_shape_reads_the_id_through_the_val_and_the_suffix_from_build_logic(tmp_path: Path) -> None:
    facts = scan.describe(repo(tmp_path), devices=False)
    check("the id, through the val to the root's extra", facts.app["application_id"] == "com.example.player",
          facts.app)
    check("where it was read", facts.app.get("application_id_from") == "`appIdVal` in build.gradle.kts",
          facts.app.get("application_id_from"))
    debug = "com.example.player.debug"
    check("the suffix from build-logic, carried by initWith",
          _installs(facts) == {"debug": debug, "dev": debug, "nightly": debug, "release": "com.example.player"},
          _installs(facts))
    text = scan.render(facts)
    check("no `?` and no placeholder", "`?`" not in text and "com.example.app" not in text, text)


def test_a_val_of_the_module_that_holds_a_string_used_inside_default_config(tmp_path: Path) -> None:
    repo(tmp_path)
    _write(tmp_path, "build.gradle.kts", "")
    script = tmp_path / "apps/app/build.gradle.kts"
    script.write_text(script.read_text(encoding="utf-8").replace(
        'val appIdVal = rootProject.extra["appId"].toString()', 'val appIdVal = "com.example.player"'),
        encoding="utf-8")
    facts = scan.describe(tmp_path, devices=False)
    check("the val's string", facts.app["application_id"] == "com.example.player"
          and _installs(facts)["dev"] == "com.example.player.debug", (facts.app, _installs(facts)))


def test_groovy_a_def_that_holds_the_root_s_ext(tmp_path: Path) -> None:
    _write(tmp_path, "settings.gradle", "include ':app'\n")
    _write(tmp_path, "build.gradle", "ext { appId = 'com.example.player' }\n")
    _write(tmp_path, "app/build.gradle",
           "apply plugin: 'com.android.application'\n"
           "def appId = rootProject.ext.appId\n"
           "android {\n"
           "    namespace 'com.example.player.mobile'\n"
           "    defaultConfig { applicationId appId }\n"
           "    buildTypes {\n"
           "        debug { applicationIdSuffix '.debug' }\n"
           "        dev { initWith debug }\n"
           "    }\n}\n")
    _write(tmp_path, "app/src/main/AndroidManifest.xml", LAUNCHER)
    facts = scan.describe(tmp_path, devices=False)
    check("the id, through the def to the root's ext", facts.app["application_id"] == "com.example.player"
          and facts.app.get("application_id_from") == "`appId` in build.gradle", facts.app)
    check("the variants", _installs(facts) == {"debug": "com.example.player.debug", "dev": "com.example.player.debug",
                                                "release": "com.example.player"}, _installs(facts))
