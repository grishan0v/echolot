#!/usr/bin/env python3
"""Flavours written inside `buildTypes { }` are flavours, not a build type.

A Kotlin script may write `flavorDimensions += "…"` and `productFlavors { … }`
inside the `buildTypes { }` block: the lambda still reaches `android`. The
entry `productFlavors { … }` there declares no build type, and the variants
`scan` lists, and the packages the drafted `_evidence` names, are those of
the same project written with the flavours at the top level of `android`.
"""

from __future__ import annotations

import re
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from echolot import project_setup, scan  # noqa: E402
from tests.support import check  # noqa: E402
from tests.test_scan_keystore import MANIFEST  # noqa: E402

FLAVORS = """\
        flavorDimensions += "store"
        productFlavors {
            create("a") { dimension = "store" }
            create("b") {
                dimension = "store"
                applicationIdSuffix = ".b"
            }
        }
"""

# Feeder's shape: two build types as `val x = getByName("…") { }`, then the
# flavours, all in one `buildTypes { }`.
NESTED = """\
plugins { id("com.android.application") }

android {
    namespace = "com.example.app"
    defaultConfig { applicationId = "com.example.app" }
    buildTypes {
        val debug = getByName("debug") {
            isMinifyEnabled = false
            applicationIdSuffix = ".debug"
        }
        val release = getByName("release") {
            isMinifyEnabled = true
            signingConfig = signingConfigs.getByName("debug")
        }
""" + FLAVORS + """\
    }
}
"""

TOP_LEVEL = """\
plugins { id("com.android.application") }

android {
    namespace = "com.example.app"
    defaultConfig { applicationId = "com.example.app" }
""" + FLAVORS.replace("        ", "    ", 1).replace("\n        ", "\n    ") + """\
    buildTypes {
        val debug = getByName("debug") {
            isMinifyEnabled = false
            applicationIdSuffix = ".debug"
        }
        val release = getByName("release") {
            isMinifyEnabled = true
            signingConfig = signingConfigs.getByName("debug")
        }
    }
}
"""

VARIANTS = {"aDebug": "com.example.app.debug", "aRelease": "com.example.app",
            "bDebug": "com.example.app.b.debug", "bRelease": "com.example.app.b"}


@pytest.fixture(autouse=True)
def _no_user_gradle(tmp_path_factory: pytest.TempPathFactory, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("GRADLE_USER_HOME", str(tmp_path_factory.mktemp("gradle-home")))


def _repo(root: Path, script: str) -> Path:
    files = {"settings.gradle.kts": 'include(":app")\n', "build.gradle.kts": "",
             "app/build.gradle.kts": script, "app/src/main/AndroidManifest.xml": MANIFEST}
    for rel, text in files.items():
        path = root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
    return root


def test_the_block_reads_only_the_build_types() -> None:
    named, wide = scan.build_type_blocks(NESTED)
    check("debug and release, nothing else", [n for n, _, _ in named] == ["debug", "release"], named)
    check("nothing set apart", wide == [], wide)
    release = scan._type_fields(named[1][1])
    check("release keeps its own keys", release.get("minify") is True, release)
    check("and no flavour's suffix", "application_id_suffix" not in release, release)


@pytest.mark.parametrize("name", ["productFlavors", "flavorDimensions", "signingConfigs", "defaultConfig",
                                  "sourceSets", "buildFeatures", "compileOptions", "packaging", "lint",
                                  "testOptions"])
def test_another_android_block_among_the_entries_is_no_build_type(name: str) -> None:
    named, _ = scan.build_type_blocks(f"buildTypes {{\n  release {{ }}\n  {name} {{ x {{ }} }}\n}}\n")
    check("only release", [n for n, _, _ in named] == ["release"], named)


def test_a_build_type_created_by_such_a_name_is_still_one() -> None:
    named, _ = scan.build_type_blocks('buildTypes {\n  create("lint") { isDebuggable = false }\n}\n')
    check("lint, by create", [n for n, _, _ in named] == ["lint"], named)


def test_scan_lists_the_flavours_by_the_build_types(tmp_path: Path) -> None:
    facts = scan.describe(_repo(tmp_path, NESTED), devices=False)
    by = {v["name"]: v["application_id"] for v in facts.variants}
    check("the four variants and their packages", by == VARIANTS, by)
    check("no ProductFlavors variant", not any("ProductFlavors" in v for v in by), by)
    check("no build type productFlavors", [b["name"] for b in facts.build_types] == ["debug", "release"],
          facts.build_types)
    text = scan.render(facts)
    check("scan's output names none", "ProductFlavors" not in text, text)


def test_no_package_in_the_evidence_doubles_a_suffix(tmp_path: Path) -> None:
    facts = scan.describe(_repo(tmp_path, NESTED), devices=False)
    evidence = project_setup.draft(facts)["raw"]["project"].get("_evidence", "")
    check("evidence drafted", "com.example.app" in evidence, evidence)
    check("no ProductFlavors variant", "ProductFlavors" not in evidence, evidence)
    packages = re.findall(r"com\.example\.app[\w.]*", evidence)
    check("no doubled suffix", not any(re.search(r"\.(\w+)\.\1\b", p) for p in packages), packages)


def test_flavours_at_the_top_level_read_the_same(tmp_path: Path) -> None:
    top = scan.describe(_repo(tmp_path / "top", TOP_LEVEL), devices=False)
    nested = scan.describe(_repo(tmp_path / "nested", NESTED), devices=False)
    by = {v["name"]: v["application_id"] for v in top.variants}
    check("the four variants and their packages", by == VARIANTS, by)
    check("the same flavours either way", top.flavors == nested.flavors, (top.flavors, nested.flavors))
    check("the same variants either way", top.variants == nested.variants, (top.variants, nested.variants))
