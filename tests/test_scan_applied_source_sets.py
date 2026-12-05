"""A library the app depends on keeps its sources outside `src/`, in folders
only a script its script applies with `apply from:` names (#1444).

`scan` read the module's own script alone, found no `src/main` and no
folder named there, and left the module out of `instrumentation.allowed`
without a word: `mark` then refused a path no one saw left out. It now reads
the scripts the module's script applies, two levels deep as in the field,
and a module it still cannot place is named in a note with the reason.
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from echolot import mark, scan, selftest  # noqa: E402
from tests.support import check  # noqa: E402

APP = """plugins { id 'com.android.application' }

android {
    namespace 'com.example.app'
    defaultConfig { applicationId 'com.example.app' }
}

dependencies {
    implementation project(':core')
    implementation project(path: ':onboarding')
}
"""

MANIFEST = ('<manifest xmlns:android="http://schemas.android.com/apk/res/android">'
            '<application android:name=".App"><activity android:name=".MainActivity" android:exported="true">'
            f"{selftest._LAUNCHER_FILTER}</activity></application></manifest>\n")

LIBRARY = "plugins { id 'com.android.library' }\nandroid { namespace 'com.example.core' }\n"

RULES = """android {
    sourceSets.main.java.srcDirs = ['main/src', 'extra/java']
}
"""


def _source(package: str, name: str) -> str:
    return f"package {package};\n\npublic class {name} {{}}\n"


def repo(root: Path, **files: str) -> Path:
    """`:app`, the library `:core` laid out as usual, and `:onboarding`,
    whose script only applies `standalone.gradle`, which applies
    `rules.gradle`, which names its source folders."""
    tree = {
        "settings.gradle": "include ':app', ':core', ':onboarding'\n",
        "build.gradle": "",
        "app/build.gradle": APP,
        "app/src/main/AndroidManifest.xml": MANIFEST,
        "app/src/main/java/com/example/app/App.java": _source("com.example.app", "App"),
        "core/build.gradle": LIBRARY,
        "core/src/main/java/com/example/core/StoreRepository.java": _source("com.example.core", "StoreRepository"),
        "onboarding/build.gradle": "apply plugin: 'com.android.library'\napply from: 'standalone.gradle'\n",
        "onboarding/standalone.gradle": "apply from: 'rules.gradle'\n",
        "onboarding/rules.gradle": RULES,
        "onboarding/main/src/com/example/onboarding/Wizard.java": _source("com.example.onboarding", "Wizard"),
        "onboarding/extra/java/com/example/onboarding/Step.java": _source("com.example.onboarding", "Step"),
        **files,
    }
    for rel, text in tree.items():
        path = root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
    return root


def _note(facts: scan.Facts) -> str:
    return next((n for n in facts.notes if n.startswith("instrumentation.allowed has no line")), "")


def test_the_folders_an_applied_script_names_are_allowed(tmp_path: Path) -> None:
    facts = scan.describe(repo(tmp_path), devices=False)
    check("core as before, and onboarding's two folders from rules.gradle",
          facts.allowed == ["app/src/main", "core/src/main", "onboarding/extra/java", "onboarding/main/src"],
          facts.allowed)
    check("no note of a module left out", not _note(facts), facts.notes)


def test_mark_reads_the_folders_too(tmp_path: Path) -> None:
    root = repo(tmp_path)
    walked = {mark._rel(f, root) for f in mark.source_files(root)}
    check("mark walks both folders", {"onboarding/main/src/com/example/onboarding/Wizard.java",
                                      "onboarding/extra/java/com/example/onboarding/Step.java"} <= walked, walked)
    check("source_sets without the root reads the script alone",
          mark.source_sets(root / "onboarding" / "build.gradle") == {}, None)


def test_one_applied_script_names_a_folder(tmp_path: Path) -> None:
    root = repo(tmp_path, **{"onboarding/build.gradle": "apply from: 'rules.gradle'\n",
                             "onboarding/rules.gradle": "android { sourceSets.main.java.srcDirs = ['main/src'] }\n"})
    (root / "onboarding" / "extra" / "java" / "com" / "example" / "onboarding" / "Step.java").unlink()
    facts = scan.describe(root, devices=False)
    check("onboarding/main/src is in", "onboarding/main/src" in facts.allowed, facts.allowed)
    check("no note", not _note(facts), facts.notes)


def test_a_module_whose_folders_are_not_read_is_named(tmp_path: Path) -> None:
    root = repo(tmp_path, **{"onboarding/build.gradle": "apply from: \"$buildRules/rules.gradle\"\n"})
    facts = scan.describe(root, devices=False)
    check("onboarding is out", facts.allowed == ["app/src/main", "core/src/main"], facts.allowed)
    check("and named, with the apply from that was not read", _note(facts) == (
        "instrumentation.allowed has no line for onboarding, though the app depends on it. Left out, as its "
        "sources are outside src/, in a folder no build script read here names; not read: "
        "`apply from: \"$buildRules/rules.gradle\"` in onboarding/build.gradle, a path built in a way not read "
        "here. Add its folders to instrumentation.allowed by hand to have markers there"), facts.notes)
    check("echolot scan prints it", _note(facts) in scan.render(facts), scan.render(facts))


def test_two_modules_with_no_script_that_names_their_folders(tmp_path: Path) -> None:
    root = repo(tmp_path, **{
        "onboarding/build.gradle": LIBRARY,
        "core/build.gradle": LIBRARY,
        "core/java/com/example/core/Cache.java": _source("com.example.core", "Cache")})
    (root / "core" / "src" / "main" / "java" / "com" / "example" / "core" / "StoreRepository.java").unlink()
    facts = scan.describe(root, devices=False)
    check("both out", facts.allowed == ["app/src/main"], facts.allowed)
    check("both named, no apply from to name", _note(facts).startswith(
        "instrumentation.allowed has no line for core, onboarding, though the app depends on them. Left out, as "
        "their sources are outside src/, in a folder no build script read here names. Add their folders"),
        facts.notes)


def test_a_module_with_src_main_and_no_apply_from_is_unchanged(tmp_path: Path) -> None:
    root = repo(tmp_path, **{"onboarding/build.gradle": LIBRARY,
                             "onboarding/src/main/java/com/example/onboarding/Wizard.java":
                                 _source("com.example.onboarding", "Wizard"),
                             "onboarding/src/test/java/com/example/onboarding/WizardTest.java":
                                 _source("com.example.onboarding", "WizardTest")})
    for folder in ("main", "extra"):
        for f in (root / "onboarding" / folder).rglob("*.java"):
            f.unlink()
    facts = scan.describe(root, devices=False)
    check("a line for each library, src/main as ever",
          facts.allowed == ["app/src/main", "core/src/main", "onboarding/src/main"], facts.allowed)
    check("no note", not _note(facts), facts.notes)
