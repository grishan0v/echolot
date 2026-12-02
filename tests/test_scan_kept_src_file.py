"""The start page's kept reading follows a manifest a build script names
with `manifest.srcFile` under a name of its own (#1160).

Since #1101 `scan` reads the file a module's script names, whatever its
name. The stamp the page compares its kept reading by took manifests in by
the name `AndroidManifest.xml` alone, so an edit to `AppManifest.xml` was
missed until **Refresh**: the page kept the launcher it had read before.
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from echolot import scan_cache  # noqa: E402
from tests.support import check  # noqa: E402
from tests.test_scan_manifest_src_file import LAUNCHING, _write  # noqa: E402

APP = ('plugins { id("com.android.application") }\n'
       "android {\n"
       '    namespace = "com.example.app"\n'
       '    defaultConfig { applicationId = "com.example.app" }\n'
       '    sourceSets.getByName("main") {\n'
       '        manifest.srcFile("AppManifest.xml")\n'
       '        java.srcDirs("java")\n'
       "    }\n}\n")
SCREEN = "package com.example.app\n\nclass Screen\n"


def _tree(root: Path) -> Path:
    return _write(root, {
        "settings.gradle.kts": 'include(":app")\n',
        "app/build.gradle.kts": APP,
        "app/AppManifest.xml": LAUNCHING,
        "app/java/com/example/app/Screen.kt": SCREEN,
    })


def _touched(path: Path, text: str) -> None:
    """Written again, with a later time whatever the file system's grain."""
    path.write_text(text, encoding="utf-8")
    st = path.stat()
    os.utime(path, ns=(st.st_atime_ns, st.st_mtime_ns + 5_000_000_000))


def _kept() -> scan_cache.Kept:
    return scan_cache.Kept(ask_devices=lambda facts: None)


def test_an_edit_to_the_manifest_the_script_names_is_read_on_the_next_page(tmp_path: Path) -> None:
    root, kept = _tree(tmp_path), _kept()
    check("first reading", kept(root).app["launcher"] == ".MainActivity" and kept.reads == 1, kept.reads)
    check("the next page keeps it", kept(root) and kept.reads == 1, kept.reads)
    _touched(root / "app" / "AppManifest.xml", LAUNCHING.replace(".MainActivity", ".HomeActivity"))
    facts = kept(root)
    check("the manifest edited: read anew", kept.reads == 2, kept.reads)
    check("and the launcher is the new one", facts.app["launcher"] == ".HomeActivity", facts.app)


def test_a_source_edited_in_the_app_still_reads_nothing_anew(tmp_path: Path) -> None:
    root, kept = _tree(tmp_path), _kept()
    kept(root)
    _touched(root / "app" / "java" / "com" / "example" / "app" / "Screen.kt", SCREEN + "class More\n")
    kept(root)
    check("nothing scan says follows from it", kept.reads == 1, kept.reads)


def test_a_manifest_the_script_names_for_another_set_counts_too(tmp_path: Path) -> None:
    """`scan` reads a build type's manifest for whether the build is
    profileable, by the name the script gives it as well."""
    root = _tree(tmp_path)
    script = root / "app" / "build.gradle.kts"
    script.write_text(APP.replace("    }\n}\n", '    }\n    sourceSets.getByName("debug") {\n'
                                  '        manifest.srcFile("debug/DebugManifest.xml")\n    }\n}\n'),
                      encoding="utf-8")
    _write(root, {"app/debug/DebugManifest.xml": '<manifest><application/></manifest>\n'})
    kept = _kept()
    kept(root)
    _touched(root / "app" / "debug" / "DebugManifest.xml",
             '<manifest><application><profileable android:shell="true"/></application></manifest>\n')
    kept(root)
    check("the debug manifest edited: read anew", kept.reads == 2, kept.reads)


def test_a_file_the_script_no_longer_names_counts_no_more(tmp_path: Path) -> None:
    root, kept = _tree(tmp_path), _kept()
    kept(root)
    _write(root, {"app/src/main/AndroidManifest.xml": LAUNCHING})
    _touched(root / "app" / "build.gradle.kts", APP.replace('        manifest.srcFile("AppManifest.xml")\n', ""))
    kept(root)
    check("the script changed: read anew", kept.reads == 2, kept.reads)
    _touched(root / "app" / "AppManifest.xml", LAUNCHING.replace(".MainActivity", ".HomeActivity"))
    kept(root)
    check("the file the build no longer reads is only a file", kept.reads == 2, kept.reads)
