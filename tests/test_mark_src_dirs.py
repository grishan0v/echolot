"""`echolot mark` in the folders a module's script names for its sources (#1162).

A module that keeps its code where `java.srcDirs("java")` says, beside its
build script and outside any `src/` folder, had that folder in the drafted
`instrumentation.allowed` (#1101) and nothing proposed: `mark`'s walk kept
only files under a `src/`. Its notes then said the Application class and the
launcher were declared "under src/" by no source, as if generated.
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


def repo(root: Path) -> Path:
    """The issue's test app: the manifest and the code where the script says."""
    _write(root, "settings.gradle.kts", 'include(":app")\n')
    _write(root, "app/build.gradle.kts",
           'plugins { id("com.android.application") }\n'
           "android {\n"
           '    namespace = "com.example.app"\n'
           "    sourceSets.getByName(\"main\") {\n"
           '        manifest.srcFile("AppManifest.xml")\n'
           '        java.srcDirs("java")\n'
           "    }\n}\n")
    _write(root, "app/AppManifest.xml",
           '<manifest xmlns:android="http://schemas.android.com/apk/res/android">'
           '<application android:name=".App">'
           f'<activity android:name=".MainActivity" android:exported="true">{selftest._LAUNCHER_FILTER}'
           "</activity></application></manifest>\n")
    _write(root, "app/java/com/example/app/App.kt",
           "package com.example.app\n\n"
           "class App : Application() {\n"
           "    override fun onCreate() {\n"
           "        super.onCreate()\n"
           "        init()\n"
           "    }\n}\n")
    _write(root, "app/java/com/example/app/MainActivity.kt",
           "package com.example.app\n\n"
           "class MainActivity : ComponentActivity() {\n"
           "    override fun onCreate(savedInstanceState: Bundle?) {\n"
           "        super.onCreate(savedInstanceState)\n"
           "        setContentView(R.layout.main)\n"
           "    }\n}\n")
    # A folder no script names, outside any src/: not compiled, not proposed.
    _write(root, "app/scratch/Db.kt",
           "package com.example.app\n\nfun open(ctx: Context) =\n"
           '    Room.databaseBuilder(ctx, AppDb::class.java, "app.db").build()\n')
    return root


def test_mark_proposes_in_the_folder_the_script_names(tmp_path: Path) -> None:
    root = repo(tmp_path)
    facts = scan.describe(root, devices=False)
    check("scan drafts the folder into allowed", "app/java" in facts.allowed, facts.allowed)
    pl = mark.plan(root, allowed=facts.allowed)
    rows = {(p.kind, p.file, p.applicable) for p in pl.proposals}
    check("App.onCreate and MainActivity.onCreate are proposed, inside allowed",
          {("app_oncreate", "app/java/com/example/app/App.kt", True),
           ("activity_oncreate", "app/java/com/example/app/MainActivity.kt", True)} <= rows,
          [(p.kind, p.file, p.applicable, p.reason) for p in pl.proposals])
    check("no note says the classes have no source",
          not any("no source declares it" in n for n in pl.notes), pl.notes)


def test_a_folder_no_script_names_stays_out(tmp_path: Path) -> None:
    pl = mark.plan(repo(tmp_path))
    check("the Room builder outside any src/ and any named folder is not proposed",
          not any(p.kind == "room_open" for p in pl.proposals), [(p.kind, p.file) for p in pl.proposals])


def test_a_test_source_set_s_folder_stays_out(tmp_path: Path) -> None:
    root = repo(tmp_path)
    script = root / "app/build.gradle.kts"
    script.write_text(script.read_text(encoding="utf-8").replace(
        "    }\n}\n", '    }\n    sourceSets.getByName("test") { java.srcDirs("tests") }\n}\n'), encoding="utf-8")
    _write(root, "app/tests/com/example/app/DbTest.kt",
           "package com.example.app\n\nfun open(ctx: Context) =\n"
           '    Room.databaseBuilder(ctx, AppDb::class.java, "test.db").build()\n')
    pl = mark.plan(root)
    check("the test set's folder is not walked (#814)",
          not any(p.file.startswith("app/tests/") for p in pl.proposals), [(p.kind, p.file) for p in pl.proposals])


def test_the_note_names_where_mark_looked(tmp_path: Path) -> None:
    root = repo(tmp_path)
    (root / "app/java/com/example/app/App.kt").unlink()
    pl = mark.plan(root)
    note = next((n for n in pl.notes if "Application class .App" in n), "")
    check("the note names the folder the script names, not src/ alone",
          "under src/ (" not in note and "app/java" in note, pl.notes)
