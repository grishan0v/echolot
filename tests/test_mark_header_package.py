"""`mark`'s header without `project.package` gives the id the app installs as (#1251).

Since #1106 `mark` reads the application module rather than the library
that holds the launcher. Its header took the package from `module_package`,
which gives the namespace, and where `applicationId` is an expression the
namespace is not the installed id. `scan` resolves that id (`settle`, and
the `val` follow from #1100); `mark` now takes it for the module it reads,
and the namespace only where `scan` resolves none.
"""

from __future__ import annotations

import contextlib
import io
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from echolot import mark, scan, selftest  # noqa: E402
from echolot.main import main as cli  # noqa: E402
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


def repo(root: Path, app_id: str = "appIdVal") -> Path:
    """The issue's module: the id held in a `val`, the namespace another;
    the launcher in a library the application depends on."""
    _write(root, "settings.gradle.kts", 'include(":app", ":common")\n')
    _write(root, "app/build.gradle.kts",
           'plugins { id("com.android.application") }\n'
           'val appIdVal = "com.example.app"\n'
           "android {\n"
           '    namespace = "com.example.app.mobile"\n'
           f"    defaultConfig {{ applicationId = {app_id} }}\n"
           "}\n"
           'dependencies { implementation(project(":common")) }\n')
    _write(root, "app/src/main/AndroidManifest.xml", PLAIN)
    _write(root, "common/build.gradle.kts", 'plugins { id("com.android.library") }\n'
                                            'android { namespace = "com.example.common" }\n')
    _write(root, "common/src/main/AndroidManifest.xml", LAUNCHER)
    _write(root, "common/src/main/java/com/example/common/MainActivity.kt",
           "package com.example.common\n\nclass MainActivity : ComponentActivity() {\n"
           "    override fun onCreate(savedInstanceState: Bundle?) {\n"
           "        super.onCreate(savedInstanceState)\n        setContentView(R.layout.main)\n    }\n}\n")
    return root


def test_the_header_gives_the_id_scan_resolves(tmp_path: Path) -> None:
    root = repo(tmp_path)
    check("scan resolves it", scan.describe(root, devices=False).app["application_id"] == "com.example.app")
    pl = mark.plan(root)
    check("the plan's package", pl.package == "com.example.app", pl.package)
    check("and the header's", "# app module :app · package com.example.app" in mark.render(pl), mark.render(pl))


def test_the_json_package_is_the_same(tmp_path: Path, monkeypatch) -> None:
    root = repo(tmp_path / "proj")
    monkeypatch.chdir(tmp_path)
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        code = cli(["mark", "--root", str(root), "--json"])
    out, err = out.getvalue(), err.getvalue()
    check("exit 0", code == 0, err)
    check("package", json.loads(out)["package"] == "com.example.app", out)


def test_where_scan_resolves_none_the_namespace_stands(tmp_path: Path) -> None:
    pl = mark.plan(repo(tmp_path, app_id="computeId()"))
    check("module_package", pl.package == "com.example.app.mobile", pl.package)


def test_a_configured_package_is_kept_and_scan_s_id_not_read(tmp_path: Path, monkeypatch) -> None:
    root = repo(tmp_path)
    read: list[object] = []
    real = scan._app_and_variants
    monkeypatch.setattr(scan, "_app_and_variants", lambda *a, **k: read.append(a) or real(*a, **k))
    pl = mark.plan(root, package="com.example.app.debug")
    check("the configured one", pl.package == "com.example.app.debug", pl.package)
    check("and the variants not read for it", read == [], read)
