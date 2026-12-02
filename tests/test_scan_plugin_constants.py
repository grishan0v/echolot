"""A plugin a script applies through a constant of the build code (#1250).

A multi-app repository applied its convention plugins by constants that its
build logic keeps in nested objects, `id(SomePlugins.Library.androidCompose)`.
`scan` read plugin ids written as strings, catalog aliases and convention
plugins of the build (#1034), not a constant: the library that holds the
launcher Activity was neither application nor library, so it stayed a direct
candidate in `scan` and, since #1106, in `mark`, which stopped with "several
modules have a launcher Activity".

`id(<Qualified.Name>)` is read through the `const val`s of the build code, by
the objects they are nested in: two constants of one simple name in two
objects are two plugins. Where the name is not found, nothing is read, as
before.
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from echolot import mark, scan  # noqa: E402
from tests.support import check  # noqa: E402
from tests.test_scan_library_launcher import LAUNCHER, PLAIN  # noqa: E402

PLUGINS = ("object SomePlugins {\n"
           "    object App {\n"
           '        const val androidCompose = "example.app.android.compose"\n'
           "    }\n"
           "    object Library {\n"
           '        const val androidCompose = "example.library.android.compose"\n'
           '        const val jvm = "example.library.jvm"\n'
           "    }\n"
           "}\n")


def _write(root: Path, rel: str, text: str) -> None:
    path = root / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


def repo(root: Path, plugins: str = PLUGINS) -> Path:
    """The issue's shape: precompiled script plugins in an included build,
    their ids in nested objects of that build. `:app-common` is a library
    with the launcher Activity, `:app-one` an application that depends on
    it, `:catalog` an application with a launcher of its own."""
    _write(root, "settings.gradle.kts",
           'pluginManagement { includeBuild("build-logic") }\n'
           'include(":app-common", ":app-one", ":catalog")\n')
    logic = "build-logic/src/main/kotlin"
    _write(root, "build-logic/build.gradle.kts", "plugins { `kotlin-dsl` }\n")
    _write(root, f"{logic}/SomePlugins.kt", plugins)
    _write(root, f"{logic}/example.app.android.compose.gradle.kts",
           'plugins { id("com.android.application") }\n')
    _write(root, f"{logic}/example.library.android.compose.gradle.kts",
           'plugins { id("com.android.library") }\n')
    _write(root, "app-common/build.gradle.kts",
           "plugins {\n    id(SomePlugins.Library.androidCompose)\n}\n"
           'android { namespace = "com.example.app.common" }\n')
    _write(root, "app-common/src/main/AndroidManifest.xml", LAUNCHER)
    _write(root, "app-common/src/main/java/com/example/app/common/MainActivity.kt",
           "package com.example.app.common\n\nclass MainActivity : ComponentActivity() {\n"
           "    override fun onCreate(savedInstanceState: Bundle?) {\n"
           "        super.onCreate(savedInstanceState)\n    }\n}\n")
    _write(root, "app-one/build.gradle.kts",
           "plugins {\n    id(SomePlugins.App.androidCompose)\n}\n"
           'android {\n    namespace = "com.example.one"\n'
           '    defaultConfig { applicationId = "com.example.app" }\n}\n'
           'dependencies { implementation(project(":app-common")) }\n')
    _write(root, "app-one/src/main/AndroidManifest.xml", PLAIN)
    _write(root, "catalog/build.gradle.kts",
           "plugins {\n    id(SomePlugins.App.androidCompose)\n}\n"
           'android {\n    namespace = "com.example.catalog"\n'
           '    defaultConfig { applicationId = "com.example.catalog" }\n}\n')
    _write(root, "catalog/src/main/AndroidManifest.xml", LAUNCHER)
    _write(root, "catalog/src/main/java/com/example/catalog/MainActivity.kt",
           "package com.example.catalog\n\nclass MainActivity\n")
    return root


def _kind(root: Path, module: str) -> str | None:
    whole = scan._strip((root / module / "build.gradle.kts").read_text(encoding="utf-8"))
    return scan.module_kind(whole, scan.build_code(root))


def test_a_constant_of_a_nested_object_names_the_plugin(tmp_path: Path) -> None:
    root = repo(tmp_path)
    check("the library is a library", _kind(root, "app-common") == "library", _kind(root, "app-common"))
    check("the application is an application", _kind(root, "app-one") == "application", _kind(root, "app-one"))
    code = scan.build_code(root)
    check("both ids are read by their objects, though they share a simple name",
          code.qualified.get("SomePlugins.App.androidCompose") == "example.app.android.compose"
          and code.qualified.get("SomePlugins.Library.androidCompose") == "example.library.android.compose"
          and code.qualified.get("Library.androidCompose") == "example.library.android.compose",
          code.qualified)


def test_scan_reads_the_application_not_the_library(tmp_path: Path) -> None:
    facts = scan.describe(repo(tmp_path), devices=False)
    modules = {c["module"] for c in scan.app_candidates(tmp_path, scan.Facts(str(tmp_path)))}
    check("the library is no candidate of its own", ":app-common" not in modules, modules)
    check("the application that merges its launcher is", ":app-one" in modules and ":catalog" in modules, modules)
    check("the app read is an application", facts.app and facts.app["module"] in (":app-one", ":catalog"),
          facts.app)
    check("no package is the library's namespace",
          all(v.get("application_id") != "com.example.app.common" for v in facts.variants), facts.variants)


def test_mark_reads_the_application_the_package_names(tmp_path: Path) -> None:
    pl = mark.plan(repo(tmp_path), package="com.example.app")
    check("no ambiguity", not pl.ambiguity, pl.ambiguity)
    check("the application module is read", pl.module == ":app-one", pl.module)
    check("its launcher is the library's",
          any(p.kind == "activity_oncreate" and p.file.startswith("app-common/") for p in pl.proposals),
          pl.proposals)


def test_mark_without_a_package_lists_the_applications_not_the_library(tmp_path: Path) -> None:
    said = " ".join(mark.plan(repo(tmp_path)).ambiguity)
    check("both applications are named", ":app-one" in said and ":catalog" in said, said)
    check("the library is not a candidate", "(com.example.app.common)" not in said, said)


def test_a_name_not_found_reads_as_before(tmp_path: Path) -> None:
    code = scan.build_code(repo(tmp_path))
    check("an unknown constant applies nothing",
          scan.module_kind("plugins { id(Other.Library.androidCompose) }\n", code) is None)
    check("nor does a name of the object that is no constant",
          scan.module_kind("plugins { id(SomePlugins.Library) }\n", code) is None)
    check("a string id still reads", scan.module_kind('plugins { id("com.android.library") }\n', code) == "library")
    check("with no build code, nothing", scan.module_kind("plugins { id(SomePlugins.App.androidCompose) }\n",
                                                          None) is None)


def test_a_qualified_name_two_objects_end_with_is_not_guessed(tmp_path: Path) -> None:
    two = PLUGINS + ("object OtherPlugins {\n    object Library {\n"
                     '        const val androidCompose = "example.app.android.compose"\n    }\n}\n')
    code = scan.build_code(repo(tmp_path, two))
    check("the shared tail is neither", code.qualified.get("Library.androidCompose", "x") is None, code.qualified)
    check("the whole name still reads",
          scan.module_kind("plugins { id(SomePlugins.Library.androidCompose) }\n", code) == "library")
    check("the shared tail reads nothing", scan.module_kind("plugins { id(Library.androidCompose) }\n", code) is None)


def test_other_shapes_of_the_constant(tmp_path: Path) -> None:
    plugins = ("package com.example.build\n\n"
               "object Plugins {\n"
               '    const val LIBRARY = "example.library.android.compose"\n'
               "    object Nested { object Deeper {\n"
               '        const val app: String = "example.app.android.compose"\n'
               "    } }\n"
               "}\n"
               "class Holder {\n    companion object {\n"
               '        const val APP = "example.app.android.compose"\n    }\n}\n'
               "public final class JavaPlugins {\n"
               '    public static final String LIBRARY_ID = "example.library.android.compose";\n}\n')
    code = scan.build_code(repo(tmp_path, plugins))
    cases = {
        "plugins { id(Plugins.LIBRARY) }": "library",
        "plugins { id(com.example.build.Plugins.LIBRARY) }": "library",
        "plugins { id(Plugins.Nested.Deeper.app) }": "application",
        "plugins { id(Holder.APP) }": "application",
        "plugins { id(JavaPlugins.LIBRARY_ID) }": "library",
        "plugins {\n    id(\n        Plugins.LIBRARY\n    )\n}": "library",
        'apply(plugin = Plugins.Nested.Deeper.app)': "application",
        'pluginManager.apply(Plugins.LIBRARY)': "library",
    }
    for text, want in cases.items():
        check(f"{text!r} is {want}", scan.module_kind(text + "\n", code) == want, scan.module_kind(text, code))
