"""`echolot mark` where a Wear OS module shares the phone app's applicationId (#1105).

The Wear app sets `applicationId` to the phone app's id, as Wear data sync
needs, and both manifests declare a launcher. `project.package`, which the
setup page writes from `scan`'s choice, then matched both modules exactly:
`mark` stopped, asked to set a package that was set, and named the Wear
module by its namespace, so the reason both matched was not on the screen.
`mark` reads the module `scan` reads, by the same rule, and says so.
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from echolot import mark, scan, selftest  # noqa: E402
from tests.support import check  # noqa: E402


def _write(root: Path, rel: str, text: str) -> None:
    path = root / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


def _manifest(activity: str) -> str:
    return ('<manifest xmlns:android="http://schemas.android.com/apk/res/android"><application>'
            f'<activity android:name=".{activity}" android:exported="true">{selftest._LAUNCHER_FILTER}'
            "</activity></application></manifest>\n")


def _activity(package: str, name: str) -> str:
    return (f"package {package}\n\n"
            f"class {name} : ComponentActivity() {{\n"
            "    override fun onCreate(savedInstanceState: Bundle?) {\n"
            "        super.onCreate(savedInstanceState)\n"
            "        setContentView(R.layout.main)\n"
            "    }\n}\n")


def repo(root: Path) -> Path:
    """The issue's shape: the phone app installs as its namespace (#1033),
    the Wear app sets the phone app's id as its applicationId."""
    _write(root, "settings.gradle", "include ':app', ':wear'\n")
    _write(root, "app/build.gradle",
           "plugins { id 'com.android.application' }\n"
           'android { namespace "com.example.app" }\n')
    _write(root, "wear/build.gradle",
           "plugins { id 'com.android.application' }\n"
           "android {\n"
           '    namespace "com.example.app.wear"\n'
           '    defaultConfig { applicationId "com.example.app" }\n'
           "}\n")
    _write(root, "app/src/main/AndroidManifest.xml", _manifest("MainActivity"))
    _write(root, "wear/src/main/AndroidManifest.xml", _manifest("WearActivity"))
    _write(root, "app/src/main/java/com/example/app/MainActivity.kt", _activity("com.example.app", "MainActivity"))
    _write(root, "wear/src/main/java/com/example/app/wear/WearActivity.kt",
           _activity("com.example.app.wear", "WearActivity"))
    return root


def test_the_page_s_package_reads_the_module_scan_reads(tmp_path: Path) -> None:
    root = repo(tmp_path)
    facts = scan.describe(root, devices=False)
    check("scan reads the phone app", facts.app and facts.app["module"] == ":app", facts.app)
    pl = mark.plan(root, package="com.example.app")
    check("mark does not stop", not pl.ambiguity, pl.ambiguity)
    check("and reads the module scan reads", pl.module == ":app", pl.module)
    check("its launcher's onCreate is proposed",
          [p.file for p in pl.proposals if p.kind == "activity_oncreate"]
          == ["app/src/main/java/com/example/app/MainActivity.kt"], pl.proposals)
    note = next((n for n in pl.notes if ":wear" in n), "")
    check("a note says both install as the package", "install as com.example.app" in note
          and ":app" in note, pl.notes)
    check("and why :app is read, and how to read the other", "named `app`" in note
          and "--module :wear" in note, note)


def test_module_still_reads_the_other(tmp_path: Path) -> None:
    pl = mark.plan(repo(tmp_path), package="com.example.app", module=":wear")
    check("--module :wear reads the Wear app", pl.module == ":wear" and not pl.ambiguity, (pl.module, pl.ambiguity))


def test_with_no_package_it_still_asks_and_shows_the_ids(tmp_path: Path) -> None:
    pl = mark.plan(repo(tmp_path))
    said = " ".join(pl.ambiguity)
    check("it asks", bool(pl.ambiguity) and not pl.proposals, pl.ambiguity)
    check("naming both modules", ":app" in said and ":wear" in said, said)


def test_two_copies_of_one_module_still_ask_for_module_alone(tmp_path: Path) -> None:
    root = repo(tmp_path)
    for rel in ("app/build.gradle", "app/src/main/AndroidManifest.xml",
                "app/src/main/java/com/example/app/MainActivity.kt"):
        _write(root, "copy/" + rel, (root / rel).read_text(encoding="utf-8"))
    _write(root, "copy/settings.gradle", "include ':app'\n")
    pl = mark.plan(root, package="com.example.app")
    said = " ".join(pl.ambiguity)
    check("two copies of :app are asked about", bool(pl.ambiguity), (pl.module, pl.notes))
    check("with --module alone", said.endswith("pass --module") and "project.package" not in said, said)
