#!/usr/bin/env python3
"""`echolot scan` and a benchmark class whose tests start the app in
different ways: a scenario for each test, its filter that test alone (#1045).

The doctor check of the same claim builds the project these tests start from
(`selftest._android_repo`, with a class of its own); the tests here take each
shape apart.
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from echolot import benchmodes, project_setup, scan, selftest  # noqa: E402
from echolot.config import Config  # noqa: E402
from tests.support import check  # noqa: E402
from tests.test_scan_startup_benchmark import KEEP  # noqa: E402

KIWIX_LIKE = """package com.example.benchmark

class StartupBenchmark {
  @get:Rule val rule = MacrobenchmarkRule()

  // Cold start with no compilation.
  @Test
  fun startupColdNoCompilation() = rule.measureRepeated(
    packageName = "com.example.app.beta",
    metrics = listOf(StartupTimingMetric(), FrameTimingMetric()),
    iterations = 10,
    startupMode = StartupMode.COLD,
    compilationMode = CompilationMode.None()
  ) {
    pressHome()
    startActivityAndWait()
  }

  @Test
  fun startupCold() = rule.measureRepeated(
    packageName = "com.example.app.beta",
    metrics = listOf(StartupTimingMetric(), FrameTimingMetric()),
    startupMode = StartupMode.COLD,
    compilationMode = CompilationMode.Partial()
  ) {
    startActivityAndWait()
  }

  @Test
  fun startupWarm() = rule.measureRepeated(
    packageName = "com.example.app.beta",
    metrics = listOf(StartupTimingMetric()),
    startupMode = StartupMode.WARM,
    compilationMode = CompilationMode.Partial()
  ) { startActivityAndWait() }

  @Test
  fun startupHot() = rule.measureRepeated(
    packageName = "com.example.app.beta",
    metrics = listOf(StartupTimingMetric()),
    startupMode = StartupMode.HOT,
    compilationMode = CompilationMode.Partial()
  ) { startActivityAndWait() }
}
"""

FILTER = "-Pandroid.testInstrumentationRunnerArguments.class=com.example.benchmark.StartupBenchmark"


def _repo(tmp_path: Path, source: str = KIWIX_LIKE) -> Path:
    selftest._android_repo(tmp_path)
    (tmp_path / "benchmark/src/main/java/StartupBenchmark.kt").write_text(source, encoding="utf-8")
    return tmp_path


def _load(tmp_path: Path, name: str | None = None) -> Config:
    facts = scan.describe(tmp_path, devices=False)
    path = tmp_path / "echolot.yml"
    path.write_text("\n".join(scan.skeleton(facts)) + "\n", encoding="utf-8")
    return Config.load(path, scenario=name)


# --- reading each test ------------------------------------------------------------

def test_each_test_with_how_it_starts_the_app() -> None:
    modes = scan.test_modes(scan._strip(KIWIX_LIKE))
    check("in the file's order, each with its own", [(t["name"], t["start"], t["compilation"]) for t in modes] == [
        ("startupColdNoCompilation", "COLD", "None()"), ("startupCold", "COLD", "Partial()"),
        ("startupWarm", "WARM", "Partial()"), ("startupHot", "HOT", "Partial()")], modes)


def test_a_block_body_and_java() -> None:
    kotlin = scan.test_modes("@Test\nfun a() {\n  rule.measureRepeated(startupMode = StartupMode.WARM) { }\n}\n"
                             "@Test\nfun b() { rule.measureRepeated(startupMode = StartupMode.COLD) { } }\n")
    check("Kotlin blocks", [(t["name"], t["start"]) for t in kotlin] == [("a", "WARM"), ("b", "COLD")], kotlin)
    java = scan.test_modes("@Test public void cold() {\n  rule.measureRepeated(PKG, metrics, "
                           "CompilationMode.Full.INSTANCE, StartupMode.COLD, 5, scope -> null);\n}\n")
    check("Java", [(t["name"], t["start"]) for t in java] == [("cold", "COLD")], java)


def test_a_mode_set_in_a_function_the_test_calls() -> None:
    modes = scan.test_modes(scan._strip(
        "@Test\nfun none() = startup(CompilationMode.None())\n\n"
        "@Test\nfun profile() = startup(CompilationMode.Partial(BaselineProfileMode.Require))\n\n"
        "fun startup(mode: CompilationMode) = rule.measureRepeated(\n"
        "  compilationMode = mode,\n  startupMode = StartupMode.COLD,\n) { startActivityAndWait() }\n"))
    check("the helper's start, each test's compilation", [(t["start"], t["compilation"]) for t in modes] == [
        ("COLD", "None()"), ("COLD", "Partial(BaselineProfileMode.Require)")], modes)


def test_a_start_imported_on_its_own_and_a_body_on_the_next_line() -> None:
    modes = scan.test_modes(scan._strip(
        "@Test\nfun profile() =\n    startup(CompilationMode.Partial(baselineProfileMode = Require))\n\n"
        "@Test\nfun none() = startup(CompilationMode.None())\n\n"
        "private fun startup(mode: CompilationMode) = rule.measureRepeated(\n"
        "  compilationMode = mode,\n  startupMode = COLD,\n) { startActivityAndWait() }\n"))
    check("the expression after the line of its `=`, and `startupMode = COLD`",
          [(t["name"], t["start"], t["compilation"]) for t in modes] == [
              ("profile", "COLD", "Partial(baselineProfileMode = Require)"), ("none", "COLD", "None()")], modes)


def test_a_test_that_says_neither_is_no_other_way() -> None:
    cls = {"modes": [{"name": "start", "start": "COLD", "compilation": None},
                     {"name": "scroll", "start": None, "compilation": None}]}
    check("not mixed", not scan.mixed_starts(cls), cls)
    cls["modes"].append({"name": "hot", "start": "HOT", "compilation": None})
    check("mixed", scan.mixed_starts(cls), cls)


# --- the draft --------------------------------------------------------------------

def test_a_scenario_for_each_test_a_cold_start_first(tmp_path: Path) -> None:
    cfg = _load(_repo(tmp_path))
    check("each test, cold first and profile's compilation before none",
          cfg.scenarios == ["startupCold", "startupColdNoCompilation", "startupWarm", "startupHot"], cfg.raw)
    check("the first is the launch", cfg.scenario_name == "startupCold" and cfg.scenario_window == "launch",
          cfg.raw)
    check("its filter that test", cfg.runner["gradle_args"] == [FILTER + "#startupCold", KEEP], cfg.runner)


SAMPLE_LIKE = """package com.example.benchmark

class StartupBenchmark {
  @get:Rule val benchmarkRule = MacrobenchmarkRule()

  @Test
  fun startupWithoutPreCompilation() = startup(CompilationMode.None())

  @Test
  fun startupWithPartialCompilationAndDisabledBaselineProfile() = startup(
    CompilationMode.Partial(baselineProfileMode = Disable, warmupIterations = 1),
  )

  @Test
  fun startupPrecompiledWithBaselineProfile() =
    startup(CompilationMode.Partial(baselineProfileMode = Require))

  @Test
  fun startupFullyPrecompiled() = startup(CompilationMode.Full())

  private fun startup(compilationMode: CompilationMode) = benchmarkRule.measureRepeated(
    packageName = "com.example.app.beta",
    metrics = listOf(StartupTimingMetric()),
    compilationMode = compilationMode,
    iterations = 20,
    startupMode = COLD,
  ) { startActivityAndWait() }
}
"""


def test_the_baseline_profile_one_first_wherever_the_file_has_it(tmp_path: Path) -> None:
    cfg = _load(_repo(tmp_path, SAMPLE_LIKE))
    check("closest to what users run first: the profile's, then without it, all of it, none of it", cfg.scenarios == [
        "startupPrecompiledWithBaselineProfile", "startupWithPartialCompilationAndDisabledBaselineProfile",
        "startupFullyPrecompiled", "startupWithoutPreCompilation"], cfg.scenarios)
    check("the first is the one a check takes", cfg.runner["gradle_args"] == [
        FILTER + "#startupPrecompiledWithBaselineProfile", KEEP], cfg.runner)
    read = {name: benchmodes.of_config(cfg.select(name)) for name in cfg.scenarios}
    check("the page reads back from the evidence what the test does", read == {
        "startupPrecompiledWithBaselineProfile": benchmodes.Mode("COLD", benchmodes.PROFILE),
        "startupWithPartialCompilationAndDisabledBaselineProfile": benchmodes.Mode("COLD", benchmodes.WARMED, 1),
        "startupFullyPrecompiled": benchmodes.Mode("COLD", benchmodes.FULL),
        "startupWithoutPreCompilation": benchmodes.Mode("COLD", benchmodes.NONE)}, read)


def test_each_name_and_its_filter_say_the_same(tmp_path: Path) -> None:
    root = _repo(tmp_path)
    for name in ("startupColdNoCompilation", "startupWarm", "startupHot"):
        cfg = _load(root, name)
        check(name, cfg.runner["gradle_args"] == [f"{FILTER}#{name}", KEEP], cfg.runner)


def test_the_hot_one_says_what_it_may_lack(tmp_path: Path) -> None:
    draft = "\n".join(scan.skeleton(scan.describe(_repo(tmp_path), devices=False)))
    hot = draft.split("  startupHot:", 1)[1].split("\n", 2)[1]
    check("the caveat on the hot one", "the platform may record no launch for it" in hot, hot)
    cold = draft.split("  startupCold:", 1)[1].split("\n", 2)[1]
    check("not on the cold one", "may record no launch" not in cold, cold)
    check("which start, in the evidence", "in startupCold (StartupMode.COLD, CompilationMode.Partial())" in cold,
          cold)


def test_the_output_says_which_test_is_which(tmp_path: Path) -> None:
    text = scan.render(scan.describe(_repo(tmp_path), devices=False))
    check("the module's starts", "cold, warm and hot starts" in text, text)
    check("each test", "(`startupColdNoCompilation` COLD, None(); `startupCold` COLD, Partial(); "
          "`startupWarm` WARM, Partial(); `startupHot` HOT, Partial())" in text, text)


def test_one_way_of_starting_stays_one_scenario_named_after_the_class(tmp_path: Path) -> None:
    root = _repo(tmp_path, KIWIX_LIKE.replace("StartupMode.WARM", "StartupMode.COLD")
                 .replace("StartupMode.HOT", "StartupMode.COLD").replace("CompilationMode.None()",
                                                                       "CompilationMode.Partial()"))
    cfg = _load(root)
    check("one scenario", cfg.scenarios == ["StartupBenchmark"], cfg.raw)
    check("the class's filter", cfg.runner["gradle_args"] == [FILTER, KEEP], cfg.runner)


def test_one_test_keeps_its_name(tmp_path: Path) -> None:
    root = _repo(tmp_path, KIWIX_LIKE.split("  @Test\n  fun startupCold()")[0] + "}\n")
    cfg = _load(root)
    check("the test's name", cfg.scenarios == ["startupColdNoCompilation"], cfg.raw)
    check("the class's filter", cfg.runner["gradle_args"] == [FILTER, KEEP], cfg.runner)


def test_which_build_of_the_app_the_module_installs() -> None:
    variants = [{"name": n, "build_type": n, "flavor_names": []} for n in ("debug", "release", "store")]
    bench = {"build_types": ["benchmark"], "fallbacks": {"benchmark": ["staging", "release"]}}
    check("the first fallback the app has", scan.app_build_types(bench, variants) == {"benchmark": "release"})
    check("the variants it runs against", [v["name"] for v in scan._driven(bench, variants)] == ["release"])
    own = {"build_types": ["store"], "fallbacks": {"store": ["release"]}}
    check("its own name where the app has it", scan.app_build_types(own, variants) == {"store": "store"})


def test_the_output_names_the_build_the_runner_installs(tmp_path: Path) -> None:
    root = _repo(tmp_path)
    (root / "benchmark/build.gradle").write_text(
        "plugins { id 'com.android.test' }\n"
        "android { productFlavors { beta { } }\n"
        "  buildTypes { macro { matchingFallbacks = ['benchmark'] } } }\n", encoding="utf-8")
    text = scan.render(scan.describe(root, devices=False))
    check("said", "installs the app's `benchmark` build, which its `macro` build type falls back to" in text,
          text)


def test_build_types_that_fall_back_to_one_build_are_one_clause(tmp_path: Path) -> None:
    """Two build types of the module that both fall back to the app's
    `release` read as one clause, not one each that names `release` twice
    (#1151)."""
    root = _repo(tmp_path)
    (root / "benchmark/build.gradle").write_text(
        "plugins { id 'com.android.test' }\n"
        "android { buildTypes {\n"
        "  beta { matchingFallbacks = ['release'] }\n"
        "  daily { matchingFallbacks = ['release'] } } }\n", encoding="utf-8")
    text = scan.render(scan.describe(root, devices=False))
    check("one clause", "- installs the app's `release` build, which its `beta` and `daily` build "
          "types fall back to (`matchingFallbacks`)" in text, text)


# --- the page sets the first one up -----------------------------------------------

def test_the_page_writes_a_draft_of_several_with_the_limit_under_the_first(tmp_path: Path) -> None:
    facts = scan.describe(_repo(tmp_path), devices=False)
    drafted = project_setup.draft(facts)
    check("it can", drafted["can"], drafted)
    written = project_setup.config_text(drafted, 1500)
    lines = written.splitlines()
    i = lines.index("  startupCold:")
    check("the limit under the first scenario's window", lines[i + 2].startswith("    budget_ms: 1500  #"), lines)
    check("and nowhere else", written.count("budget_ms") == 1, written)
    off = project_setup.config_text(drafted)
    check("commented out with no limit", "\n    # budget_ms: 2000  #" in off, off)
