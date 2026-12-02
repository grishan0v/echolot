#!/usr/bin/env python3
"""How the build types androidx.baselineprofile adds are signed (#1224).

The plugin makes `benchmark<Type>` and `nonMinified<Type>` for each build
type that is not debuggable, in AGP's `finalizeDsl`, after the module's
script has run. Each starts with `initWith(<Type>)` and then
`copySigningConfigIfNotSpecified` (androidx, `baselineprofile/gradle/utils/
BuildTypes.kt`, since commit 9c2a871 of April 2024): where the new build
type has no signingConfig, it takes `<Type>`'s, and the debug build's where
`<Type>` has none. Before that commit it always took the debug build's. So
neither is ever unsigned: a `release` that sets `signingConfig = null`, in
one branch of an `if` or outright, leaves `storeRelease` unsigned and
`storeBenchmarkRelease` signed with the debug key.

`scan` gave the same install lines already, by a rule that skipped the
plugin's build types; nothing said why the benchmark build signs while
release may not. Now the build types carry whose signing they take
(`signs_like`), and `scan` says it where the build it starts from is one of
them and the build type it starts from is unsigned.

The fixtures are the issue's: the app applies the plugin in its own script
(#906) or through a convention plugin (#1146).
"""

from __future__ import annotations

import shlex
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from echolot import project_setup, runner, scan  # noqa: E402
from tests.support import check  # noqa: E402
from tests.test_scan_baseline_profile_convention import _direct, repo  # noqa: E402

BRANCH = 'if (System.getenv("CI") == null) { signingConfig = null }'
OUTRIGHT = "signingConfig = null"
BENCH_TASK = ":app:installStoreBenchmarkRelease"
RELEASE_TASK = ":app:installStoreRelease"


def _release_signing(root: Path, signing: str, extra: str = "") -> Path:
    """The app's release build type, set to sign with `signing`."""
    script = root / "app/build.gradle.kts"
    script.write_text(script.read_text(encoding="utf-8").replace(
        "buildTypes { release { isMinifyEnabled = true } }",
        f"buildTypes {{\n        release {{\n            isMinifyEnabled = true\n            {signing}\n        }}\n"
        f"{extra}    }}"), encoding="utf-8")
    return root


def _signed(line: str) -> bool:
    return line != line.split(" ")[0] and line == shlex.join([line.split(" ")[0], *runner.signing_args()])


MAKERS = (("direct", _direct), ("convention", repo))


def test_the_benchmark_build_is_signed_where_release_may_not_be(tmp_path: Path) -> None:
    """The issue's fixture: `release` unsigned in one branch of an `if`.
    `storeRelease` needs the four arguments; `storeBenchmarkRelease`, the
    build measured, takes the debug build's signing there and needs none."""
    for name, make in MAKERS:
        root = _release_signing(make(tmp_path / name), BRANCH)
        facts = scan.describe(root, devices=False)
        lines = {i.task: i.line for i in scan.installs(root, "com.example.app", facts)}
        check(f"{name}: release may be unsigned, so its line signs it", _signed(lines[RELEASE_TASK]), lines)
        check(f"{name}: the benchmark build is the bare task", lines[BENCH_TASK] == BENCH_TASK, lines)
        chosen = scan.preferred(facts.variants)
        check(f"{name}: the page's line is the same", scan.install_of(facts, chosen).line == BENCH_TASK, chosen)
        check(f"{name}: nothing says the measured build may be unsigned",
              scan.unsigned_said(chosen, facts) is None, scan.unsigned_said(chosen, facts))


def test_the_plugin_s_build_types_say_whose_signing_they_take(tmp_path: Path) -> None:
    for name, make in MAKERS:
        facts = scan.describe(_release_signing(make(tmp_path / name), BRANCH), devices=False)
        types = {b["name"]: b for b in facts.build_types}
        check(f"{name}: both take release's", types["benchmarkRelease"].get("signs_like") == "release"
              and types["nonMinifiedRelease"].get("signs_like") == "release", types)
        check(f"{name}: the script's own build types take nobody's", "signs_like" not in types["release"], types)


def test_scan_says_why_the_benchmark_build_is_signed(tmp_path: Path) -> None:
    for name, make in MAKERS:
        for signing, verb in ((BRANCH, "may"), (OUTRIGHT, "does")):
            text = scan.render(scan.describe(_release_signing(make(tmp_path / name / verb), signing),
                                             devices=False))
            check(f"{name}, {verb}: the start", "Start from **storeBenchmarkRelease**" in text, text)
            check(f"{name}, {verb}: why it is signed",
                  "`storeBenchmarkRelease` is signed all the same: androidx.baselineprofile gives a build type "
                  "it adds the signingConfig of the one it starts from, `release`, and the debug build's where "
                  f"that one has none, as buildTypes.release of app/build.gradle.kts {verb}" in text, text)
            check(f"{name}, {verb}: and not that it may be unsigned", "built unsigned" not in text, text)


def test_with_release_signed_nothing_is_said(tmp_path: Path) -> None:
    for name, make in MAKERS:
        root = _release_signing(make(tmp_path / name), "signingConfig = signingConfigs.getByName(\"debug\")")
        text = scan.render(scan.describe(root, devices=False))
        check(f"{name}: no word of signing", "signed all the same" not in text and "unsigned" not in text, text)


def test_a_benchmark_build_type_the_script_declares_unsigned_is_signed_by_the_plugin(tmp_path: Path) -> None:
    """A `benchmarkRelease` of the script's own, with `signingConfig = null`:
    the plugin configures it in `finalizeDsl`, after the script, and gives
    it release's signingConfig, or the debug build's, as it does one it
    makes."""
    own = ('        create("benchmarkRelease") {\n            initWith(getByName("release"))\n'
           "            signingConfig = null\n        }\n")
    for name, make in MAKERS:
        root = _release_signing(make(tmp_path / name), BRANCH, own)
        facts = scan.describe(root, devices=False)
        types = {b["name"]: b for b in facts.build_types}
        check(f"{name}: it takes release's", types["benchmarkRelease"].get("signs_like") == "release", types)
        chosen = scan.preferred(facts.variants)
        check(f"{name}: measured", chosen["name"] == "storeBenchmarkRelease", chosen)
        check(f"{name}: the bare task", scan.install_of(facts, chosen).line == BENCH_TASK, chosen)


def test_the_set_it_up_page_installs_the_benchmark_build_with_the_bare_task(tmp_path: Path) -> None:
    root = _release_signing(repo(tmp_path), BRANCH)
    facts = scan.describe(root, devices=False)
    drafted = project_setup.draft(facts)
    check("the build measured", drafted["variant"] == "storeBenchmarkRelease", drafted["variant"])
    check("the draft's evidence says nothing of unsigned",
          "unsigned" not in drafted["raw"]["project"].get("_evidence", ""), drafted["raw"]["project"])
