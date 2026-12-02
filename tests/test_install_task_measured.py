"""The install task a line names first is the measured variant's.

In launch and command modes `collect` records the build that is on the
phone, and three lines name the gradle task that puts a new one there:
the one `mark --apply` ends with, the one `collect` stops with on a build
that lacks the code's markers, and the report's warning about markers the
traces lack. Where several variants install as the package, the build the
benchmark module runs against is the one recorded: a module that takes one
flavour with `missingDimensionStrategy` measures that flavour only. The
setup page names that variant's task (`ready.measured`), and these lines
name it first, from the same reading of the project. Where no benchmark
says which flavour it runs against, they keep their order: the build type
to measure on, then the flavours `isDefault` marks, then by name.
"""

from __future__ import annotations

import contextlib
import io
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from echolot import project_setup, ready, recorder, scan  # noqa: E402
from echolot import report as report_mod  # noqa: E402
from echolot.config import Config  # noqa: E402
from echolot.main import _install_lines, _markers_against_code, _planted, main  # noqa: E402
from tests.support import check  # noqa: E402
from tests.test_mark_edits import LAUNCHER, manifest, write  # noqa: E402
from tests.test_scan_variant_filters import repo as filtered_repo  # noqa: E402

PACKAGE = "com.example.app"

APP = """
plugins { id 'com.android.application' }

android {
    namespace 'com.example.app'
    defaultConfig { applicationId "com.example.app" }
    buildTypes {
        benchmark {
            initWith release
            signingConfig signingConfigs.debug
            matchingFallbacks = ['release']
        }
    }
    flavorDimensions "store"
    productFlavors {
FLAVOURS    }
}
"""

BENCH_SCRIPT = """
plugins { id 'com.android.test' }

android {
    namespace 'com.example.macrobenchmark'
    targetProjectPath = ":app"
    defaultConfig { PIN }
    buildTypes {
        benchmark {
            debuggable = true
            signingConfig = debug.signingConfig
            matchingFallbacks = ["release"]
        }
    }
}
"""

BENCH = """
package com.example.macrobenchmark

import androidx.benchmark.macro.StartupMode
import androidx.benchmark.macro.StartupTimingMetric
import androidx.benchmark.macro.junit4.MacrobenchmarkRule

class StartupBenchmark {
    @get:Rule val rule = MacrobenchmarkRule()

    @Test
    fun startup() = rule.measureRepeated(
        packageName = "com.example.app",
        metrics = listOf(StartupTimingMetric()),
        startupMode = StartupMode.COLD,
    ) { startActivityAndWait() }
}
"""

ACTIVITY = ("package com.example.app\n\n"
            "class MainActivity : ComponentActivity() {\n"
            "    override fun onCreate(savedInstanceState: Bundle?) {\n"
            "        super.onCreate(savedInstanceState)\n"
            "    }\n"
            "}\n")
PAIR = ('    android.os.Trace.beginSection("{}") // echolot:mark\n'
        "    android.os.Trace.endSection() // echolot:mark\n")
LAUNCH = "project:\n  package: com.example.app\nrunner:\n  mode: launch\n"


def repo(root: Path, flavours: tuple[str, ...] = ("internal", "play"),
         pin: str | None = "play") -> Path:
    """An app whose flavours each have a `benchmark` build type, all of them
    installing as one package, and a benchmark module that runs against the
    flavour `pin` names; none with `pin=None`, no module at all with `pin=""`."""
    write(root, "settings.gradle", "include ':app'" + (", ':macrobenchmark'" if pin != "" else "") + "\n")
    write(root, "build.gradle", "")
    write(root, "app/build.gradle", APP.replace("FLAVOURS", "".join(
        f'        {f} {{ dimension "store" }}\n' for f in flavours)))
    write(root, "app/src/main/AndroidManifest.xml",
          manifest('<profileable android:shell="true" />', LAUNCHER))
    write(root, "app/src/main/kotlin/com/example/app/MainActivity.kt", ACTIVITY)
    if pin != "":
        write(root, "macrobenchmark/build.gradle", BENCH_SCRIPT.replace(
            "PIN", f'missingDimensionStrategy "store", "{pin}"' if pin else "minSdk 28"))
        write(root, "macrobenchmark/src/main/java/com/example/macrobenchmark/StartupBenchmark.kt", BENCH)
    return root


def _config(root: Path, text: str = LAUNCH) -> Config:
    write(root, "echolot.yml", text)
    return Config.load(root / "echolot.yml")


def _run(*argv: str) -> tuple[int, str, str]:
    out, err = io.StringIO(), io.StringIO()
    with recorder.isolated(), contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        code = main(list(argv))
    return code, out.getvalue(), err.getvalue()


def _page_task(root: Path, cfg: Config) -> str | None:
    """The task the setup page names before the first check, from the
    reading the page has of the project."""
    found = project_setup._install_task(root, cfg, PACKAGE, scan.describe(root, devices=False))
    return found.task if found else None


# --- the order -------------------------------------------------------------------------

def test_the_flavour_the_benchmark_runs_against_comes_first(tmp_path: Path) -> None:
    root = repo(tmp_path)
    got = scan.install_tasks(root, PACKAGE)
    check("play's benchmark build, which the benchmark measures, before internal's",
          got == [":app:installPlayBenchmark", ":app:installInternalBenchmark"], got)
    facts = scan.describe(root, devices=False)
    measured = ready.measured(_config(root), facts)
    check("the variant the page says is measured", measured["name"] == "playBenchmark", measured)


def test_the_page_and_the_lines_name_the_same_task(tmp_path: Path) -> None:
    root = repo(tmp_path)
    cfg = _config(root)
    page = _page_task(root, cfg)
    check("the page names play's", page == ":app:installPlayBenchmark", page)
    check("and the CLI's lines name it first", _install_lines(root, cfg)[0] == page, _install_lines(root, cfg))


def test_without_a_benchmark_that_says_which_the_order_is_as_it_was(tmp_path: Path) -> None:
    """The build type to measure on, then by name: which flavour is on the
    phone is written nowhere `scan` reads."""
    for pin in (None, ""):
        root = repo(tmp_path / ("module" if pin is None else "none"), pin=pin)
        got = scan.install_tasks(root, PACKAGE)
        check(f"by name ({'a benchmark of no flavour' if pin is None else 'no benchmark'})",
              got == [":app:installInternalBenchmark", ":app:installPlayBenchmark"], got)
        check("and the page names the first of them", _page_task(root, _config(root)) == got[0])


def test_of_many_flavours_the_one_the_benchmark_runs_against_is_named(tmp_path: Path) -> None:
    """Four flavours with a benchmark build each are more than anyone picks
    from; the benchmark's is the one recorded. With none pinned, the first
    alone is named, as a guess (`tests/test_install_guess.py`)."""
    four = ("alpha", "internal", "play", "zeta")
    root = repo(tmp_path / "pinned", flavours=four)
    got = scan.install_tasks(root, PACKAGE)
    check("play's alone, as the page names it",
          got == [":app:installPlayBenchmark"] and _page_task(root, _config(root)) == got[0], got)
    root = repo(tmp_path / "unpinned", flavours=four, pin=None)
    got = scan.installs(root, PACKAGE)
    check("with no flavour pinned, the first by name, said to be a guess",
          [i.task for i in got] == [":app:installAlphaBenchmark"] and got[0].guess, got)


def test_a_benchmark_whose_module_turns_its_own_build_off(tmp_path: Path) -> None:
    """Three flavours of a browser app, the benchmark pinned to `internal`,
    and its `benchmarkRelease` turned off by the module's script: what its
    remaining task installs is `internalRelease`, and that is what the page
    names (`tests/test_ui_setup.py`)."""
    root = filtered_repo(tmp_path)
    got = scan.install_tasks(root, PACKAGE)
    check("of the six builds that install as the package, internalRelease alone: every other one "
          "is a build no task of the module runs against", got == [":app:installInternalRelease"], got)
    check("as the page names it", _page_task(root, _config(root)) == got[0])


def test_the_facts_the_page_read_are_not_read_again(tmp_path: Path, monkeypatch) -> None:
    root = repo(tmp_path)
    facts = scan.describe(root, devices=False)

    def again(*_a, **_k):
        raise AssertionError("read again")
    for name in ("describe", "_app_and_benchmarks", "_app_and_variants", "benchmarks_of"):
        monkeypatch.setattr(scan, name, again)
    got = scan.install_tasks(root, PACKAGE, facts)
    check("the order from the facts given", got == [":app:installPlayBenchmark", ":app:installInternalBenchmark"], got)


# --- the lines -------------------------------------------------------------------------

BOTH = "`./gradlew :app:installPlayBenchmark` (or `:app:installInternalBenchmark`, whichever is on the phone)"


def test_mark_apply_ends_with_the_measured_build_first(tmp_path: Path, monkeypatch) -> None:
    root = repo(tmp_path)
    _config(root)
    monkeypatch.chdir(root)
    code, out, _ = _run("mark", "--root", str(root), "--apply")
    lines = out.strip().splitlines()
    check("exit 0, applied", code == 0 and lines[-2].startswith("applied 1 marker(s)"), out)
    check("the next step names play's task first", lines[-1] == (
        f"next: build and install the app with {BOTH}, then record with `echolot collect`. In launch "
        "mode `collect` records the build that is on the phone, and that build has none of these "
        "markers."), lines[-1])


def test_collect_and_the_report_name_it_first_too(tmp_path: Path) -> None:
    root = repo(tmp_path)
    cfg = _config(root)
    write(root, "app/src/main/kotlin/com/example/app/App.kt",
          "class App {\n" + PAIR.format("AGENTTMP_a") + "}\n")
    planted = _planted(cfg, root)
    check("collect's step, before it records", planted.install == f"build and install the app with {BOTH}",
          planted.install)
    markers = {"prefix": "AGENTTMP_", "globs": ["AGENTTMP_*"], "rows": [], "absent": [], "in_trace": []}
    rep = report_mod.build("t", {"process": "p", "duration_ms": 1.0}, [], markers=markers)
    _markers_against_code(rep, cfg)
    install = rep["markers"]["unbuilt"]["install"]
    check("the report's", install == [":app:installPlayBenchmark", ":app:installInternalBenchmark"], install)
    check("said so in it", f"Build and install the app with {BOTH}, then record again."
          in report_mod.to_markdown(rep), report_mod.to_markdown(rep))
