#!/usr/bin/env python3
"""`echolot scan` and what the build files leave to AGP or to the project's
build code: the applicationId of an app that sets none (#1033), and the build
types a plugin of `buildSrc` configures (#1034).

The doctor checks of the same claims build the project these tests start from
(`selftest._plugin_build_types_repo`); the tests here take each shape apart.
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from echolot import scan, selftest  # noqa: E402
from tests.support import check  # noqa: E402

CONFIGURER = "buildSrc/src/main/kotlin/plugin/AppConfigurer.kt"


def _repo(tmp_path: Path) -> Path:
    selftest._plugin_build_types_repo(tmp_path)
    return tmp_path


def _edit(path: Path, old: str, new: str) -> None:
    text = path.read_text(encoding="utf-8")
    assert old in text, old
    path.write_text(text.replace(old, new), encoding="utf-8")


# --- the applicationId AGP gives an app that sets none (#1033) --------------------

def test_no_application_id_is_the_namespace(tmp_path: Path) -> None:
    facts = scan.describe(_repo(tmp_path), devices=False)
    check("the namespace", facts.app["application_id"] == "com.example.app", facts.app)
    check("said to be AGP's default", facts.app["application_id_by"] == "namespace", facts.app)
    check("no note that it was not read", not any("applicationId" in n for n in facts.notes), facts.notes)
    as_json = scan.to_json(facts)
    check("in the JSON too", as_json["app"]["application_id"] == "com.example.app", as_json["app"])


def test_a_suffix_goes_on_the_namespace(tmp_path: Path) -> None:
    facts = scan.describe(_repo(tmp_path), devices=False)
    by = {v["name"]: v["application_id"] for v in facts.variants}
    check("beta's suffix on the namespace", by["beta"] == "com.example.app.beta", by)
    text = scan.render(facts)
    check("both packages said", "`com.example.app`, `com.example.app.beta`" in text, text)


def test_the_draft_is_derived_and_says_from_what(tmp_path: Path) -> None:
    draft = "\n".join(scan.skeleton(scan.describe(_repo(tmp_path), devices=False)))
    check("the package", "  package: com.example.app\n" in draft, draft)
    check("derived", "  _source: derived" in draft, draft)
    check("from the namespace", "AGP installs the app as its namespace, `com.example.app` in "
          "app/build.gradle.kts" in draft, draft)


def test_an_application_id_set_in_the_script_another_way_is_not_overridden(tmp_path: Path) -> None:
    root = _repo(tmp_path)
    _edit(root / "app/build.gradle.kts", "  defaultConfig { versionCode = 1 }",
          "  defaultConfig { versionCode = 1 }\n  defaultConfig.applicationId = Ids.APP")
    facts = scan.describe(root, devices=False)
    check("nothing taken", facts.app["application_id"] is None, facts.app)
    check("the line quoted", any("`defaultConfig.applicationId = Ids.APP` in app/build.gradle.kts" in n
                                 for n in facts.notes), facts.notes)


def test_a_flavour_that_sets_its_own_keeps_it(tmp_path: Path) -> None:
    root = _repo(tmp_path)
    _edit(root / "app/build.gradle.kts", "  buildTypes {",
          '  productFlavors { create("other") { applicationId = "com.example.other" }\n'
          '    create("main") { } }\n  buildTypes {')
    facts = scan.describe(root, devices=False)
    by = {v["name"]: v["application_id"] for v in facts.variants}
    check("the flavour's own", by["otherRelease"] == "com.example.other", by)
    check("the namespace for the other", by["mainRelease"] == "com.example.app", by)


def test_a_read_of_it_sets_nothing(tmp_path: Path) -> None:
    root = _repo(tmp_path)
    _edit(root / "app/build.gradle.kts", "android {",
          "androidComponents { onVariants { println(it.applicationId.get()) } }\nandroid {")
    facts = scan.describe(root, devices=False)
    check("still the namespace", facts.app["application_id"] == "com.example.app", facts.app)


def test_no_namespace_either_is_the_manifest_package(tmp_path: Path) -> None:
    root = _repo(tmp_path)
    _edit(root / "app/build.gradle.kts", '  namespace = "com.example.app"\n', "")
    facts = scan.describe(root, devices=False)
    check("nothing to take", facts.app["application_id"] is None, facts.app)
    check("the note says what is missing", any("neither an applicationId nor a namespace" in n
                                               for n in facts.notes), facts.notes)
    _edit(root / "app/src/main/AndroidManifest.xml", "<manifest ", '<manifest package="com.example.old" ')
    facts = scan.describe(root, devices=False)
    check("the manifest's package", facts.app["application_id"] == "com.example.old", facts.app)
    draft = "\n".join(scan.skeleton(facts))
    check("said in the draft", "the package its manifest names, `com.example.old` in "
          "app/src/main/AndroidManifest.xml" in draft, draft)


# --- build types a plugin of the build code configures (#1034) --------------------

def test_the_plugin_applied_by_its_class_is_reached(tmp_path: Path) -> None:
    root = _repo(tmp_path)
    code = scan.build_code(root)
    script = scan._strip((root / "app/build.gradle.kts").read_text(encoding="utf-8"))
    runs = scan.reached(script, code)
    files = {rel for rel, _, _ in runs}
    check("the plugin's class and the class it makes",
          files == {"buildSrc/src/main/kotlin/plugin/AppPlugin.kt", CONFIGURER}, runs)
    check("by the plugin's class", all(via == "AppPlugin" for _, _, via in runs), runs)


def test_each_form_of_applying_a_class_is_read() -> None:
    for text in ("plugins.apply(AppPlugin::class)", "apply<AppPlugin>()", "apply(plugin = AppPlugin::class.java)",
                 "project.plugins.apply(AppPlugin::class.java)", "apply plugin: AppPlugin"):
        m = scan._APPLIED_CLASS.search(text)
        check(text, m and "AppPlugin" in m.groups(), text)
    check("an id is not a class", not scan._APPLIED_CLASS.search('apply plugin: "com.android.application"'))


def test_a_library_block_is_not_the_apps(tmp_path: Path) -> None:
    coded, unread = scan.coded_build_types(
        [("a/P.kt", scan._strip(
            "class P {\n  fun lib(t: Project) {\n    t.extensions.configure<LibraryExtension> {\n"
            '      buildTypes { getByName("release") { isMinifyEnabled = false } }\n    }\n  }\n'
            "  fun app(t: Project) {\n    t.extensions.configure<ApplicationExtension> {\n"
            '      buildTypes.getByName("release") { isMinifyEnabled = true }\n    }\n  }\n}\n'), "P")],
        "app/build.gradle.kts")
    check("the app's alone", [(n, f) for n, _, f, _ in coded] == [("release", "a/P.kt")], coded)
    check("its body", "isMinifyEnabled = true" in coded[0][1], coded)
    check("nothing unread", unread == [], unread)


def test_the_script_is_laid_over_the_plugin(tmp_path: Path) -> None:
    coded = [("release", "isMinifyEnabled = true\nisDebuggable = true", "b/C.kt", "the plugin `P` s applies")]
    types = {b["name"]: b for b in scan.build_types_of("buildTypes { release { debuggable false } }", coded=coded)}
    release = types["release"]
    check("the plugin's minify", release["minify"] is True and release["set_in"]["minify"] == "b/C.kt", release)
    check("the script's debuggable", release["debuggable"] is False and "debuggable" not in release["set_in"],
          release)


def test_agp_defaults_where_nothing_says() -> None:
    types = {b["name"]: b for b in scan.build_types_of(
        "buildTypes { release { }\n staging { }\n qa { initWith debug }\n odd { initWith other } }")}
    check("release is not debuggable", types["release"]["debuggable"] is False, types["release"])
    check("a new one is not", types["staging"]["debuggable"] is False, types["staging"])
    check("debug is", types["debug"]["debuggable"] is True, types["debug"])
    check("one from debug takes debug's",
          scan.inherited(types["qa"], list(types.values()), "debuggable") is True, types["qa"])
    check("one from a type not read is not known",
          scan.inherited(types["odd"], list(types.values()), "debuggable") is None, types["odd"])


def test_all_at_once_is_said_and_no_build_type_called_all() -> None:
    named, wide = scan.build_type_blocks(
        "buildTypes { all { isMinifyEnabled = true }\n release { } }\nbuildTypes.configureEach { }")
    check("release only", [n for n, _, _ in named] == ["release"], named)
    check("both said", [w for w, _ in wide] == ["buildTypes { all { … } }", "buildTypes.configureEach { … }"],
          wide)


def test_a_flag_set_to_an_expression_is_said(tmp_path: Path) -> None:
    root = _repo(tmp_path)
    _edit(root / CONFIGURER, "isMinifyEnabled = true", 'isMinifyEnabled = target.hasProperty("minify")')
    facts = scan.describe(root, devices=False)
    by = {v["name"]: v for v in facts.variants}
    check("not called minified", by["release"]["minified"] is None, by["release"])
    check("said", any('`isMinifyEnabled = target.hasProperty("minify")` in buildTypes.release of '
                      + CONFIGURER in n for n in facts.notes), facts.notes)


def test_groovy_init_with_the_container() -> None:
    check("buildTypes.release", scan._init_with("initWith(buildTypes.release)") == "release")
    check("getByName", scan._init_with('initWith(buildTypes.getByName("release"))') == "release")
    check("bare", scan._init_with("initWith release") == "release")


def test_the_main_manifest_does_not_outrank_release(tmp_path: Path) -> None:
    facts = scan.describe(_repo(tmp_path), devices=False)
    chosen = scan.preferred(facts.variants)
    check("release first among those the main manifest makes profileable", chosen["name"] == "release",
          facts.variants)
    check("each says so", all(v["profileable_main"] == "app/src/main/AndroidManifest.xml"
                              for v in facts.variants), facts.variants)
