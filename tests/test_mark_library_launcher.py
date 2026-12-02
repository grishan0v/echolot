"""`echolot mark` where the launcher Activity is a library's (#1106).

A multi-app repository kept its launcher Activity in a library that two
application modules depend on; each application's own manifest names its
`Application` class and declares no launcher. `mark` took every module whose
manifest declares a launcher, the library and a test library, so `--module`
could not name an application, and `project.package` (the application's id,
what the setup page writes since #1100) matched neither. On the library it
then read the `Application` class from the library's manifest, which declares
none, and said there was no custom Application class.

`mark` takes its candidates from `scan` (#1100): the applications, each with
the library its launcher comes from. The `Application` class is read from the
merged view, the application's own manifest first.
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from echolot import mark  # noqa: E402
from tests.support import check  # noqa: E402
from tests.test_scan_library_launcher import repo as library_repo  # noqa: E402


def _write(root: Path, rel: str, text: str) -> None:
    path = root / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


def _own(name: str) -> str:
    return ('<manifest xmlns:android="http://schemas.android.com/apk/res/android">'
            f'<application android:name=".{name}" /></manifest>\n')


def repo(root: Path) -> Path:
    """The issue's shape: `OneApp` → `CommonApplication` → `BaseApplication`,
    whose `onCreate` does the startup work, in the library beside the
    launcher Activity."""
    library_repo(root)
    _write(root, "app-one/src/main/AndroidManifest.xml", _own("OneApp"))
    _write(root, "app-two/src/main/AndroidManifest.xml", _own("TwoApp"))
    _write(root, "app-one/src/main/java/com/example/one/OneApp.kt",
           "package com.example.one\n\nclass OneApp : CommonApplication()\n")
    _write(root, "app-two/src/main/java/com/example/two/TwoApp.kt",
           "package com.example.two\n\nclass TwoApp : CommonApplication()\n")
    common = "app-common/src/main/java/com/example/app/common"
    _write(root, f"{common}/CommonApplication.kt",
           "package com.example.app.common\n\n"
           "abstract class CommonApplication : BaseApplication() {\n"
           "    override fun onCreate() {\n"
           "        super.onCreate()\n"
           "        flags()\n"
           "    }\n"
           "}\n")
    # Not the nearest base: the nearest that overrides is CommonApplication.
    # BaseApplication is where the work is, and both are in the library.
    _write(root, f"{common}/BaseApplication.kt",
           "package com.example.app.common\n\n"
           "abstract class BaseApplication : Application() {\n"
           "    override fun onCreate() {\n"
           "        super.onCreate()\n"
           "        startDi()\n"
           "        initCore()\n"
           "    }\n"
           "}\n")
    _write(root, f"{common}/MainActivity.kt",
           "package com.example.app.common\n\n"
           "class MainActivity : ComponentActivity() {\n"
           "    override fun onCreate(savedInstanceState: Bundle?) {\n"
           "        super.onCreate(savedInstanceState)\n"
           "        setContentView(R.layout.main)\n"
           "    }\n"
           "}\n")
    return root


def _by_kind(pl: mark.Plan) -> dict[str, mark.Proposal]:
    return {p.kind: p for p in pl.proposals}


def _reads_app_one(pl: mark.Plan) -> None:
    check("no ambiguity", not pl.ambiguity, pl.ambiguity)
    check("the application module is read", pl.module == ":app-one", pl.module)
    by = _by_kind(pl)
    app = by.get("app_oncreate")
    check("Application.onCreate is proposed, inherited from the library's base",
          app is not None and app.file.startswith("app-common/") and "which OneApp inherits" in app.what,
          pl.proposals)
    check("the launcher's onCreate is proposed, in the library",
          by.get("activity_oncreate") is not None
          and by["activity_oncreate"].file == "app-common/src/main/java/com/example/app/common/MainActivity.kt",
          pl.proposals)
    check("no note says there is no Application class",
          not any("no custom Application class" in n for n in pl.notes), pl.notes)


def test_module_names_the_application_whose_launcher_is_a_library_s(tmp_path: Path) -> None:
    _reads_app_one(mark.plan(repo(tmp_path), module=":app-one"))


def test_the_package_the_page_writes_picks_the_application(tmp_path: Path) -> None:
    root = repo(tmp_path)
    _reads_app_one(mark.plan(root, package="com.example.one"))
    # A build type's suffix after it, as installed.
    _reads_app_one(mark.plan(root, package="com.example.one.debug"))


def test_the_application_s_base_onCreate_is_the_one_in_the_library(tmp_path: Path) -> None:
    pl = mark.plan(repo(tmp_path), module=":app-two")
    app = _by_kind(pl).get("app_oncreate")
    check("the second application reads its own Application class",
          pl.module == ":app-two" and app is not None and "which TwoApp inherits" in app.what, pl.proposals)


def test_with_no_package_the_applications_are_listed_and_not_the_libraries(tmp_path: Path) -> None:
    pl = mark.plan(repo(tmp_path))
    said = " ".join(pl.ambiguity)
    check("it asks", bool(pl.ambiguity) and not pl.proposals, pl.ambiguity)
    check("naming both applications", ":app-one" in said and ":app-two" in said, said)
    check("and neither library as a candidate", ":testing" not in said and "(com.example.app.common)" not in said,
          said)
    check("saying where their launcher is from", "launcher from :app-common" in said, said)


def test_module_naming_the_library_says_whose_launcher_it_is(tmp_path: Path) -> None:
    pl = mark.plan(repo(tmp_path), module=":app-common")
    said = " ".join(pl.ambiguity)
    check("it stops", bool(pl.ambiguity) and not pl.proposals, pl.ambiguity)
    check("naming the applications to pass instead", ":app-one" in said and ":app-two" in said, said)
    check("and why the library is not one", ":app-common is a library" in said, said)
