#!/usr/bin/env python3
"""How a benchmark test opens the app and compiles it, read off the words its
code says them in and off the evidence the draft writes: the kind, the order
closest to what users run, the one to start with, and the words of a card.
"""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from echolot import benchmodes as bm  # noqa: E402
from echolot.config import Config  # noqa: E402
from tests.support import check  # noqa: E402

Mode = bm.Mode


@pytest.mark.parametrize("written, read", [
    ("Partial()", Mode(None, bm.PROFILE)),
    ("Partial(BaselineProfileMode.Require)", Mode(None, bm.PROFILE)),
    ("Partial(baselineProfileMode = BaselineProfileMode.Require)", Mode(None, bm.PROFILE)),
    ("Partial(baselineProfileMode = Require)", Mode(None, bm.PROFILE)),
    ("Partial(warmupIterations = 2)", Mode(None, bm.PROFILE, 2)),
    ("Partial(BaselineProfileMode.UseIfAvailable)", Mode(None, bm.PROFILE, None, True)),
    ("Partial(baselineProfileMode = BaselineProfileMode.Disable, warmupIterations = 3)", Mode(None, bm.WARMED, 3)),
    ("Partial(baselineProfileMode = Disable, warmupIterations = 1)", Mode(None, bm.WARMED, 1)),
    ("Partial(BaselineProfileMode.Disable, 3)", Mode(None, bm.WARMED, 3)),
    ("DEFAULT", Mode(None, bm.PROFILE, None, True)),
    (None, Mode(None, bm.PROFILE, None, True)),
    ("Full()", Mode(None, bm.FULL)),
    ("Full.INSTANCE", Mode(None, bm.FULL)),
    ("None()", Mode(None, bm.NONE)),
    ("Ignore()", Mode(None, bm.AS_IS)),
    ("Partial(mode)", None),
    ("Partial(BaselineProfileMode.Require, warmupIterations = count)", None),
    ("Partial(BaselineProfileMode.Require, 1, 2)", None),
    ("None() or Partial()", None),
    ("Speed()", None),
    ("None(x)", None),
])
def test_a_compilation_by_its_words(written, read) -> None:
    check(f"{written!r}", bm.compiled(written) == read, bm.compiled(written))


def test_the_order_closest_to_what_users_run() -> None:
    # A class shaped as a sample app's: the profile's test third in the file.
    tests = [("startupWithoutPreCompilation", "COLD", "None()"),
             ("startupWithPartialCompilationAndDisabledBaselineProfile", "COLD",
              "Partial(baselineProfileMode = Disable, warmupIterations = 1)"),
             ("startupPrecompiledWithBaselineProfile", "COLD", "Partial(baselineProfileMode = Require)"),
             ("startupFullyPrecompiled", "COLD", "Full()"),
             ("startupHot", "HOT", "Partial()"),
             ("startupWarm", "WARM", None),
             ("startupOdd", "COLD", "Partial(mode)"),
             ("startupAnyhow", None, "Partial()")]
    ordered = [name for name, *_ in sorted(tests, key=lambda t: bm.order(t[1], t[2]))]
    check("a cold start first, the profile's first of those, what is not read last of them", ordered == [
        "startupPrecompiledWithBaselineProfile", "startupWithPartialCompilationAndDisabledBaselineProfile",
        "startupFullyPrecompiled", "startupWithoutPreCompilation", "startupOdd", "startupWarm", "startupHot",
        "startupAnyhow"], ordered)


def test_the_evidence_the_draft_writes_reads_back() -> None:
    said = ("StartupTimingMetric in benchmark/StartupBenchmark.kt, in partialNoProfile (StartupMode.COLD, "
            "CompilationMode.Partial(baselineProfileMode = BaselineProfileMode.Disable, warmupIterations = 3)): "
            "the benchmark measures the launch")
    check("both", bm.from_evidence(said) == Mode("COLD", bm.WARMED, 3), bm.from_evidence(said))
    check("a start alone: Macrobenchmark's own compilation",
          bm.from_evidence("in warm (StartupMode.WARM): the benchmark") == Mode("WARM", bm.PROFILE, None, True))
    check("a compilation alone", bm.from_evidence("in none (CompilationMode.None()): x") == Mode(None, bm.NONE))
    check("several of each are none", bm.from_evidence(
        "in both (StartupMode.COLD or WARM, CompilationMode.None() or Partial()): x") == Mode(None, None))
    check("a compilation whose parenthesis never closes is not read",
          bm.from_evidence("in odd (StartupMode.COLD, CompilationMode.Partial(x") == Mode("COLD", None))
    check("a start that is no start is none", bm.from_evidence("StartupMode.LUKEWARM") is None,
          bm.from_evidence("StartupMode.LUKEWARM"))
    check("evidence of a class, not a test, names neither", bm.from_evidence(
        "StartupTimingMetric in benchmark/StartupBenchmark.kt: the benchmark measures the launch") is None)


def test_from_a_config() -> None:
    raw = {"project": {"package": "com.example.app"}, "scenarios": {
        "cold": {"window": {"name": "launch", "_evidence": "in cold (StartupMode.COLD, CompilationMode.None())"}},
        "plain": {"window": "launch"},
        "feed": {"start": {"name": "a"}, "end": {"name": "b", "_evidence": "StartupMode.COLD"}},
    }}
    cfg = Config(raw)
    check("a launch whose evidence says how", bm.of_config(cfg.select("cold")) == Mode("COLD", bm.NONE))
    check("a launch with no evidence", bm.of_config(cfg.select("plain")) is None)
    check("a window that is no launch says nothing of it", bm.of_config(cfg.select("feed")) is None)
    check("a window the config cannot mean says nothing either",
          bm.of_config(Config({"scenarios": {"x": {"window": "sideways"}}})) is None)


def test_the_one_to_start_with() -> None:
    profile, warmed, none = Mode("COLD", bm.PROFILE), Mode("COLD", bm.WARMED, 3), Mode("COLD", bm.NONE)
    check("the closest to what users run, wherever it is in the file",
          bm.start_here({"warmed": warmed, "none": none, "profile": profile}) == "profile")
    check("the first of two as close", bm.start_here({"a": warmed, "b": Mode("COLD", bm.WARMED, 1), "c": none}) == "a")
    check("a cold start before a warm one with the profile",
          bm.start_here({"warm": Mode("WARM", bm.PROFILE), "cold": none}) == "cold")
    check("none where they read alike", bm.start_here({"a": profile, "b": Mode("COLD", bm.PROFILE)}) is None)
    check("none for one test", bm.start_here({"a": profile}) is None)


def test_the_words_of_a_card() -> None:
    drive = {"baselineProfile": Mode("COLD", bm.PROFILE), "partialNoProfile": Mode("COLD", bm.WARMED, 3),
             "noCompilation": Mode("COLD", bm.NONE)}
    starts, kinds = bm.apart(drive)
    check("they differ in how they compile, not how they start", (starts, kinds) == (False, True))
    titles = [bm.title(m, starts, kinds) for m in drive.values()]
    check("each line its own", titles == ["The launch, as users get it from the Play Store",
                                          "The launch without the baseline profile",
                                          "The launch with nothing compiled ahead of time"], titles)
    check("what the profile saves", bm.said(drive["partialNoProfile"], starts, kinds) == (
        "The benchmark compiles only what 3 warm-up launches ran and leaves the baseline profile out: set against "
        "the launch with the profile, it shows what the profile saves."), bm.said(drive["partialNoProfile"], starts, kinds))
    each = {"cold": Mode("COLD", bm.PROFILE), "warm": Mode("WARM", bm.PROFILE), "hot": Mode("HOT", bm.PROFILE)}
    starts, kinds = bm.apart(each)
    check("by their starts alone", [bm.title(m, starts, kinds) for m in each.values()] == [
        "The cold launch", "The warm launch", "The hot launch"])
    check("and what a hot one may lack", bm.said(each["hot"], starts, kinds).endswith(
        "the platform may record no launch for it."), bm.said(each["hot"], starts, kinds))
    both = {"a": Mode("COLD", bm.FULL), "b": Mode("WARM", bm.AS_IS), "c": Mode(None, bm.PROFILE, 1, True),
            "d": Mode("COLD", None), "e": Mode("COLD", bm.WARMED)}
    starts, kinds = bm.apart(both)
    lines = {k: (bm.title(m, starts, kinds), bm.said(m, starts, kinds)) for k, m in both.items()}
    check("everything compiled", lines["a"] == (
        "The cold launch with all of the app compiled ahead of time",
        "Each launch starts the app's process from nothing. The benchmark compiles all of the app ahead of time "
        "before it measures, which no install from the Play Store does."), lines["a"])
    check("as the phone has it", lines["b"][0] == "The warm launch, compiled as the phone has it"
          and lines["b"][1].endswith("so the numbers depend on what ran before."), lines["b"])
    check("where the build has one, and its warm-up", lines["c"] == (
        "The launch, as users get it from the Play Store",
        "The benchmark compiles the app with its baseline profile, where the build has one, and what 1 warm-up "
        "launch ran before it measures: the closest to what your users run."), lines["c"])
    check("a compilation not read is not said", lines["d"] == (
        "The cold launch", "Each launch starts the app's process from nothing."), lines["d"])
    check("warm-ups not counted", "a few warm-up launches" in lines["e"][1], lines["e"])
