"""`instrumentation.allowed` for a module at the root of the Gradle build (#1161).

A test app's application module was the root of its build, with one library
beside it. `scan` took a file's module from the parts of its path before
`src`; in the root module's `src/main` that is nothing, read as "no
`src/main`", and the draft allowed `core/src/main` alone. `mark` with that
config refused the app's own `Application.onCreate` and launcher
`Activity.onCreate`, the first places an investigation marks.
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from echolot import mark, scan, selftest  # noqa: E402
from tests.support import check  # noqa: E402

APP_SCRIPT = ('plugins { id("com.android.application") }\n'
              "android {\n"
              '    namespace = "com.example.app"\n'
              '    defaultConfig { applicationId = "com.example.app" }\n'
              "}\n")


def _write(root: Path, rel: str, text: str) -> None:
    path = root / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


def repo(root: Path, *, library: bool = True, script: str = APP_SCRIPT, sources: str = "src/main/java") -> Path:
    """The issue's project: the application at the root, `core` beside it."""
    _write(root, "settings.gradle.kts", 'include(":core")\n' if library else 'rootProject.name = "app"\n')
    # The app is built from the library: `instrumentation.allowed` holds it.
    _write(root, "build.gradle.kts", script + ('\ndependencies { implementation(project(":core")) }\n'
                                               if library else ""))
    _write(root, "src/main/AndroidManifest.xml",
           '<manifest xmlns:android="http://schemas.android.com/apk/res/android">'
           '<application android:name=".App">'
           f'<activity android:name=".MainActivity" android:exported="true">{selftest._LAUNCHER_FILTER}'
           "</activity></application></manifest>\n")
    _write(root, f"{sources}/com/example/app/App.kt",
           "package com.example.app\n\n"
           "class App : Application() {\n"
           "    override fun onCreate() {\n"
           "        super.onCreate()\n"
           "        init()\n"
           "    }\n}\n")
    _write(root, f"{sources}/com/example/app/MainActivity.kt",
           "package com.example.app\n\n"
           "class MainActivity : ComponentActivity() {\n"
           "    override fun onCreate(savedInstanceState: Bundle?) {\n"
           "        super.onCreate(savedInstanceState)\n"
           "        setContentView(R.layout.main)\n"
           "    }\n}\n")
    if library:
        _write(root, "core/build.gradle.kts", 'plugins { id("com.android.library") }\n'
                                              'android { namespace = "com.example.core" }\n')
        _write(root, "core/src/main/java/com/example/core/Repo.kt", "package com.example.core\n\nclass Repo\n")
    return root


def test_the_root_module_and_a_library_each_get_their_line(tmp_path: Path) -> None:
    root = repo(tmp_path)
    facts = scan.describe(root, devices=False)
    check("the app module is the root", facts.app["module"] == ":", facts.app)
    check("both lines", facts.allowed == ["core/src/main", "src/main"], facts.allowed)
    pl = mark.plan(root, allowed=facts.allowed)
    rows = {(p.kind, p.file, p.applicable) for p in pl.proposals}
    check("mark proposes the app's own entry points as applicable",
          {("app_oncreate", "src/main/java/com/example/app/App.kt", True),
           ("activity_oncreate", "src/main/java/com/example/app/MainActivity.kt", True)} <= rows,
          [(p.kind, p.file, p.applicable, p.reason) for p in pl.proposals])


def test_a_folder_the_root_script_names_for_its_sources(tmp_path: Path) -> None:
    script = APP_SCRIPT.replace("android {\n", 'android {\n    sourceSets.getByName("main") { java.srcDirs("java") }\n')
    root = repo(tmp_path, script=script, sources="java")
    facts = scan.describe(root, devices=False)
    check("`java` is a line", facts.allowed == ["core/src/main", "java"], facts.allowed)
    pl = mark.plan(root, allowed=facts.allowed)
    check("and its App.onCreate is applicable",
          any(p.kind == "app_oncreate" and p.file == "java/com/example/app/App.kt" and p.applicable
              for p in pl.proposals), [(p.kind, p.file, p.applicable, p.reason) for p in pl.proposals])


def test_the_root_module_alone(tmp_path: Path) -> None:
    facts = scan.describe(repo(tmp_path, library=False), devices=False)
    check("src/main", facts.allowed == ["src/main"], facts.allowed)


def test_a_root_project_with_no_sources_adds_no_line(tmp_path: Path) -> None:
    """The usual layout: the root script configures, the modules hold code."""
    _write(tmp_path, "settings.gradle.kts", 'include(":app")\n')
    _write(tmp_path, "build.gradle.kts", 'plugins { id("com.android.application") version "8.7.0" apply false }\n')
    _write(tmp_path, "app/build.gradle.kts", APP_SCRIPT)
    _write(tmp_path, "app/src/main/java/com/example/app/App.kt", "package com.example.app\n\nclass App\n")
    check("app alone", scan.allowed_paths(tmp_path) == ["app/src/main"], scan.allowed_paths(tmp_path))
