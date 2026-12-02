#!/usr/bin/env python3
"""A build type that is not debuggable is said as `release` is, and one made
for measuring is preferred to it (#1285).

`scan._measures` said "unknown" of every build type that was not debuggable
unless it was `release`, `benchmark`, profileable, or one androidx.
baselineprofile adds. AGP builds such a type as it builds `release`: not
debuggable, and profileable only where the manifest says so. So it reads
as `release` does now.

`preferred` started from `release` over every such type. A build type that
starts from a debuggable one with `initWith` and turns debuggable off in
its own block, the issue's `nightly`, keeps all of debug but the one thing
that skews a measurement: the project made it to be measured on. It now
comes before `release` and after any build type that is profileable or
benchmark by name. It also signs with the debug key, as debug does, where
`release` often signs with keys only the maintainers have, and installs
beside the store's app where it takes debug's applicationIdSuffix.

A type that is not debuggable for any other reason, its own default or
`initWith(release)`, is no sign of that, and stays after `release`.
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from echolot import scan  # noqa: E402
from tests.support import check  # noqa: E402

RELEASE = "release — profileable only if the manifest says so"
MADE = (RELEASE + "; it turns off the debuggable of debug, which it starts from with initWith, so it was made "
        "to be measured on")

MANIFEST = """<manifest xmlns:android="http://schemas.android.com/apk/res/android">
  <application>
    <activity android:name=".MainActivity">
      <intent-filter>
        <action android:name="android.intent.action.MAIN" />
        <category android:name="android.intent.category.LAUNCHER" />
      </intent-filter>
    </activity>
  </application>
</manifest>
"""

# The issue's build type.
NIGHTLY = """
        create("nightly") {
            initWith(getByName("debug"))
            isDebuggable = false
            applicationIdSuffix = ".debug"
        }
"""


def repo(root: Path, types: str, manifest: str = MANIFEST) -> Path:
    script = ('plugins { id("com.android.application") }\n\nandroid {\n    namespace = "com.example.app"\n'
              '    defaultConfig { applicationId = "com.example.app" }\n'
              f"    buildTypes {{\n{types}    }}\n}}\n")
    files = {"settings.gradle.kts": 'include(":app")\n', "build.gradle.kts": "",
             "app/build.gradle.kts": script, "app/src/main/AndroidManifest.xml": manifest}
    for rel, text in files.items():
        path = root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
    return root


def _facts(root: Path) -> tuple[scan.Facts, dict[str, dict]]:
    facts = scan.describe(root, devices=False)
    return facts, {v["name"]: v for v in facts.variants}


def test_the_issue_s_nightly_is_said_as_release_is_and_preferred(tmp_path: Path) -> None:
    facts, variants = _facts(repo(tmp_path, NIGHTLY))
    check("not debuggable", variants["nightly"]["debuggable"] is False, variants["nightly"])
    check("said as release is, and why it was made", variants["nightly"]["measure"] == MADE,
          variants["nightly"]["measure"])
    check("release as before", variants["release"]["measure"] == RELEASE, variants["release"])
    check("it is the one to start from", scan.preferred(facts.variants)["name"] == "nightly",
          [v["name"] for v in facts.variants])
    text = scan.render(facts)
    check("in the output", f"Start from **nightly**: {MADE}." in text, text)
    check("no unknown left", "unknown" not in text, text)


def test_in_groovy_too(tmp_path: Path) -> None:
    root = repo(tmp_path, "")
    (root / "app/build.gradle.kts").unlink()
    (root / "app/build.gradle").write_text(
        "plugins { id 'com.android.application' }\n\nandroid {\n    namespace 'com.example.app'\n"
        "    defaultConfig { applicationId 'com.example.app' }\n"
        "    buildTypes {\n        nightly {\n            initWith debug\n            debuggable false\n"
        "        }\n    }\n}\n", encoding="utf-8")
    facts, variants = _facts(root)
    check("said and preferred", variants["nightly"]["measure"] == MADE
          and scan.preferred(facts.variants)["name"] == "nightly", variants)


def test_any_type_that_is_not_debuggable_is_said_as_release_is(tmp_path: Path) -> None:
    types = ('        create("qa") { }\n'
             '        create("staging") { initWith(getByName("release")) }\n')
    facts, variants = _facts(repo(tmp_path, types))
    for name in ("qa", "staging", "release"):
        check(f"{name}: as release", variants[name]["measure"] == RELEASE, variants[name])
    check("release first: neither was made from a debuggable one", scan.preferred(facts.variants)["name"]
          == "release", [v["name"] for v in facts.variants])


def test_a_type_made_debuggable_stays_last(tmp_path: Path) -> None:
    types = '        create("dev") { initWith(getByName("debug")) }\n' + NIGHTLY
    facts, variants = _facts(repo(tmp_path, types))
    check("dev is debuggable as debug is", variants["dev"]["measure"].startswith("no — debuggable"), variants["dev"])
    ranked = [v["name"] for v in sorted(facts.variants, key=scan._rank)]
    check("nightly, release, then the debuggable ones", ranked == ["nightly", "release", "debug", "dev"], ranked)


def test_a_profileable_or_benchmark_type_still_comes_first(tmp_path: Path) -> None:
    for name, other in (("benchmark", '        create("benchmark") { initWith(getByName("release")) }\n'),
                        ("profiling", '        create("profiling") {\n            initWith(getByName("release"))\n'
                                      "            isProfileable = true\n        }\n")):
        facts, _ = _facts(repo(tmp_path / name, NIGHTLY + other))
        ranked = [v["name"] for v in sorted(facts.variants, key=scan._rank)]
        check(f"{name} before nightly before release", ranked[:3] == [name, "nightly", "release"], ranked)


def test_with_the_tag_in_the_main_manifest_nightly_is_profileable_and_first(tmp_path: Path) -> None:
    tagged = MANIFEST.replace("<application>", '<application>\n    <profileable android:shell="true" />')
    facts, variants = _facts(repo(tmp_path, NIGHTLY, tagged))
    check("profileable by the main manifest", variants["nightly"]["measure"].startswith("yes — release-like"),
          variants["nightly"])
    check("first", scan.preferred(facts.variants)["name"] == "nightly", [v["name"] for v in facts.variants])


def test_a_flag_set_to_something_not_read_leaves_it_as_debug_s(tmp_path: Path) -> None:
    types = ('        create("nightly") {\n            initWith(getByName("debug"))\n'
             '            isDebuggable = providers.gradleProperty("debuggable").isPresent\n        }\n')
    facts, variants = _facts(repo(tmp_path, types))
    check("debuggable as debug is, the flag not read", variants["nightly"]["debuggable"] is True,
          variants["nightly"])
    check("release first", scan.preferred(facts.variants)["name"] == "release", facts.variants)
