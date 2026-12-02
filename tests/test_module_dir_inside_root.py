"""The module of a manifest is looked for inside the project (#1163).

`runner.alias_target` (#1007) reads what a launcher `<activity-alias>` stands
for from the project's manifests when the device does not say, with a name
that starts with a dot under the module's namespace. It found the module with
`mark.module_dir_of`, which climbed from the manifest to the nearest folder
named `src` with no stop at the project's root. A manifest at its module's
root (`manifest.srcFile("AndroidManifest.xml")`, #1101) has no `src` of its
own above it, so in a checkout at `~/src/proj` the climb left the project and
took the folder above `~/src` for the module: no namespace there, and the
alias was left unresolved.
"""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from echolot import mark, runner  # noqa: E402
from tests.support import check  # noqa: E402
from tests.test_collect_fake_adb import FakeAdb  # noqa: E402
from tests.test_launch_alias import RESOLVED_NONE  # noqa: E402

ALIAS = """<manifest xmlns:android="http://schemas.android.com/apk/res/android">
  <application>
    <activity android:name=".MainActivity" />
    <activity-alias android:name=".Launcher" android:targetActivity=".MainActivity">
      <intent-filter>
        <action android:name="android.intent.action.MAIN" />
        <category android:name="android.intent.category.LAUNCHER" />
      </intent-filter>
    </activity-alias>
  </application>
</manifest>
"""


def _write(root: Path, rel: str, text: str) -> None:
    path = root / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


def project(proj: Path) -> Path:
    """The issue's test app: the manifest beside the module's script."""
    _write(proj, "settings.gradle.kts", 'include(":app")\n')
    _write(proj, "app/build.gradle.kts",
           'plugins { id("com.android.application") }\n'
           "android {\n"
           '    namespace = "com.example.app"\n'
           '    sourceSets.getByName("main") { manifest.srcFile("AndroidManifest.xml") }\n'
           "}\n")
    _write(proj, "app/AndroidManifest.xml", ALIAS)
    _write(proj, "app/src/com/example/app/MainActivity.kt", "package com.example.app\n\nclass MainActivity\n")
    return proj


@pytest.mark.parametrize("parent", ["plain", "src"])
def test_alias_target_reads_the_manifest_s_module_wherever_the_checkout_sits(tmp_path, monkeypatch, parent):
    # Above the checkout's `src` parent, a script of something else: a climb
    # out of the project would take its namespace.
    _write(tmp_path, "build.gradle.kts", 'android { namespace = "com.example.other" }\n')
    proj = project(tmp_path / parent / "proj")
    monkeypatch.setattr(runner, "_run", FakeAdb(script={"resolve": [RESOLVED_NONE]}))
    got = runner.alias_target("serial", "com.example.app/com.example.app.Launcher", proj)
    check("the alias's activity, under the module's namespace",
          got == "com.example.app/com.example.app.MainActivity", got)


def test_module_dir_of_stays_inside_the_root(tmp_path):
    proj = project(tmp_path / "src" / "proj")
    mf = proj / "app/AndroidManifest.xml"
    check("the module, not a folder outside the root", mark.module_dir_of(mf, proj) == proj / "app",
          mark.module_dir_of(mf, proj))
    check("a manifest under src/main is of the folder above src",
          mark.module_dir_of(proj / "app/src/main/AndroidManifest.xml", proj) == proj / "app")
    check("mark's manifests agree", [m.module for m in mark.manifests(proj)] == [proj / "app"],
          mark.manifests(proj))


def test_a_manifest_in_no_module_is_of_its_own_folder(tmp_path):
    proj = tmp_path / "src" / "proj"
    _write(proj, "docs/AndroidManifest.xml", ALIAS)
    check("its folder, not one outside the root",
          mark.module_dir_of(proj / "docs/AndroidManifest.xml", proj) == proj / "docs",
          mark.module_dir_of(proj / "docs/AndroidManifest.xml", proj))
