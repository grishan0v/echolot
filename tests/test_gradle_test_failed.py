#!/usr/bin/env python3
"""A gradle round whose benchmark test failed: the test and what it threw
are the cause, from the result file the task wrote, and the traces the
round wrote are kept beside the set (runner.gradle_failed, testresults.py).

The round is fixture.connected_round: one test of three failed inside
Macrobenchmark, and the console named the task and none of its tests, its
first line a skipped task with `Errors` in its name.
"""

from __future__ import annotations

import json
import os
import shlex
import sys
import time
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from echolot import fixture, recorder, recording, runner, state, testresults  # noqa: E402
from echolot.main import main  # noqa: E402
from tests.support import check  # noqa: E402
from tests.test_collect_fake_adb import (  # noqa: E402,F401
    GRADLE_CONFIG,
    no_adb,
    old_set,
    wrapper,
)


def _project(tmp_path: Path) -> Path:
    """A project whose wrapper leaves that round behind and exits 1."""
    staged = tmp_path / "staged"
    fixture.connected_round(staged)
    (tmp_path / "out.txt").write_text(fixture.GRADLE_TEST_FAILED_OUT, encoding="utf-8")
    (tmp_path / "err.txt").write_text(fixture.GRADLE_TEST_FAILED_ERR, encoding="utf-8")
    project = tmp_path / "project"
    wrapper(project / "app",
            f"cp -R {shlex.quote(str(staged / 'benchmark'))} .\n"
            f"cat {shlex.quote(str(tmp_path / 'out.txt'))}\n"
            f"cat {shlex.quote(str(tmp_path / 'err.txt'))} >&2\nexit 1\n")
    (project / "echolot.yml").write_text(GRADLE_CONFIG, encoding="utf-8")
    return project


@pytest.mark.usefixtures("no_adb")
def test_the_test_that_failed_is_the_cause_not_the_first_task(tmp_path, monkeypatch,
                                                                capsys) -> None:
    monkeypatch.delenv("ECHOLOT_NO_RECORD", raising=False)
    project = _project(tmp_path)
    old_set(project / ".echolot" / "traces")
    monkeypatch.chdir(tmp_path)
    with recorder.isolated():
        code = main(["collect", "-c", str(project / "echolot.yml")])
    _, err = capsys.readouterr()
    check("exit 2", code == 2, err[-600:])
    printed = err[err.find("collection error:"):]
    check("no task that did not fail among the lines",
          "checkKotlinGradlePluginConfigurationErrors" not in printed
          and "reportReleaseComposeMappingErrors" not in printed
          and "> Task :benchmark:connectedBenchmarkAndroidTest FAILED" in printed, printed)
    check("the tests, from the file that has them",
          "1 of 3 failed" in printed
          and f"connected/benchmark/TEST-{fixture.CONNECTED_DEVICE}.xml" in printed
          and f"StartupBenchmark.startupWarm failed: {fixture.CONNECTED_THROWN}" in printed
          and "passed: StartupBenchmark.startupHot, StartupBenchmark.startupCold" in printed,
          printed)

    cause = "StartupBenchmark.startupWarm failed: java.lang.IllegalStateException: Observed"
    progress = json.loads((project / runner.PROGRESS_FILE).read_text(encoding="utf-8"))
    check("the progress file names the test", progress["error"].startswith(cause), progress)
    line = state.collect_line({"collect": state.collect_state(project),
                               "traces": {"newest": None}})
    check("and so does status", line and cause in line, line)
    logged = recorder.read(project / recorder.LOG_FILE)[-1].get("error") or ""
    check("and the run log", logged.startswith(f"collection error: {cause}"), logged[:200])


@pytest.mark.usefixtures("no_adb")
def test_the_traces_of_a_failed_round_are_kept_beside_the_set(tmp_path, monkeypatch,
                                                               capsys) -> None:
    project = _project(tmp_path)
    traces = project / ".echolot" / "traces"
    baseline = old_set(traces)
    monkeypatch.chdir(tmp_path)
    with recorder.isolated():
        main(["collect", "-c", str(project / "echolot.yml")])
    _, err = capsys.readouterr()
    check("the set before is where it was, whole",
          sorted(p.name for p in traces.glob("*.perfetto-trace")) == baseline,
          list(traces.iterdir()))
    folders = [d for d in traces.iterdir() if d.is_dir()]
    check("one folder that says the round failed",
          len(folders) == 1 and folders[0].name.startswith("startup-failed-"), folders)
    kept = sorted(folders[0].glob("*.perfetto-trace"))
    check("every trace the round wrote, under the name the benchmark gave it",
          [p.name.split("_iter")[0] for p in kept]
          == ["StartupBenchmark_startupCold"] * 2 + ["StartupBenchmark_startupHot"] * 2
          + ["StartupBenchmark_startupWarm"] * 2, kept)
    check("each with its account", all(recording.kept(p, "scenario") == "startup"
                                       and recording.read(p).get("runner") == "gradle"
                                       for p in kept))
    check("and said, by the test that wrote them",
          f"the 6 traces the round wrote are kept beside the set, in {folders[0]}/" in err
          and "StartupBenchmark_startupWarm: 2, its test failed" in err
          and "StartupBenchmark_startupHot: 2, its test passed" in err
          and f"echolot analyze {folders[0]}/StartupBenchmark_startupCold_iter*.perfetto-trace"
          in err, err)
    said = state.collect_state(project)
    check("collect.json names the folder, for the start page to offer it to Trace files from elsewhere",
          said["status"] == "failed" and said.get("kept") == str(folders[0]), said)


def test_a_build_that_failed_before_any_test_names_no_task_that_did_not_fail() -> None:
    gist = runner.failure_gist(1, fixture.GRADLE_TEST_FAILED_OUT, fixture.GRADLE_TEST_FAILED_ERR)
    check("the task that failed, not the first task gradle ran",
          gist == "> Task :benchmark:connectedBenchmarkAndroidTest FAILED", gist)
    said = runner.failure_gist(1, "> Task :app:lintVitalAnalyzeErrors\n",
                               "* What went wrong:\nExecution failed for task "
                               "':benchmark:connectedBenchmarkAndroidTest'.\n"
                               "> There were failing tests. See the report at: "
                               "file:///work/index.html\n")
    check("gradle's sentence for failing tests before its frame",
          said.startswith("> There were failing tests. See the report at:"), said)


def test_a_known_failure_inside_a_test_gets_its_fix(tmp_path) -> None:
    """The console named no test; the fix comes from what the test threw."""
    root = tmp_path / "project"
    since = time.time()
    results = root / fixture.CONNECTED_RESULTS
    results.mkdir(parents=True)
    (results / "TEST-Pixel 6 - 14.xml").write_text(
        '<testsuites><testsuite><testcase name="startup" '
        'classname="com.example.benchmark.StartupBenchmark">'
        '<failure>java.lang.IllegalStateException: Issue while enabling Perfetto SDK '
        'tracing in com.example.app: binary verification error\n\tat x</failure>'
        '</testcase></testsuite></testsuites>', encoding="utf-8")
    error = runner.RunnerError("the scenario command returned 1:\n  ./gradlew x\n"
                               "  > Task :benchmark:connectedBenchmarkAndroidTest FAILED")
    error.printed = ("> Task :benchmark:connectedBenchmarkAndroidTest FAILED\n", "")
    said = runner.gradle_failed(error, root, since, tmp_path / "traces", "startup", {})
    check("the test, and the fix after it", said.gist.startswith(
        "StartupBenchmark.startup failed: java.lang.IllegalStateException: Issue while")
          and "perfettoSdkTracing.enable=false" in said.gist, said.gist)
    check("the fix in the message too", "→ the Perfetto SDK half" in str(said), str(said))
    check("no traces, no folder", not (tmp_path / "traces").exists())


def test_a_cold_start_that_found_the_app_running_gets_a_hint_and_no_wrong_fix(tmp_path) -> None:
    """The benchmark stops a cold start that finds the app's process there.
    Nothing in the config causes it, and the round after it recorded every
    launch: the hint says it is most often a one-off, and what to look for
    when it repeats."""
    root = tmp_path / "project"
    since = time.time()
    results = root / fixture.CONNECTED_RESULTS
    results.mkdir(parents=True)
    (results / "TEST-Pixel 6 - 14.xml").write_text(
        '<testsuites><testsuite><testcase name="startup" '
        'classname="com.example.benchmark.StartupBenchmark">'
        '<failure>java.lang.IllegalStateException: Package com.example.app must not be running '
        'prior to cold start!\n\tat x</failure></testcase></testsuite></testsuites>', encoding="utf-8")
    error = runner.RunnerError("the scenario command returned 1:\n  ./gradlew x\n"
                               "  > Task :benchmark:connectedBenchmarkAndroidTest FAILED")
    error.printed = ("> Task :benchmark:connectedBenchmarkAndroidTest FAILED\n", "")
    said = runner.gradle_failed(error, root, since, tmp_path / "traces", "startup", {})
    hint = ("the app was still running when the benchmark wanted a cold start: something started it again, or "
            "the launch before had not ended. Often a one-off: record again, and if it repeats, look for a "
            "service or a broadcast that starts the app")
    check("the test, then the hint", said.gist == "StartupBenchmark.startup failed: java.lang.IllegalStateException: "
          f"Package com.example.app must not be running prior to cold start! → {hint}", said.gist)
    check("in the message too, and no other fix", f"→ {hint}" in str(said) and str(said).count("→") == 1, str(said))
    check("no traces, no folder kept", said.kept is None and not (tmp_path / "traces").exists())


def test_only_the_result_files_of_this_round_are_read(tmp_path) -> None:
    root = tmp_path / "project"
    results = root / fixture.CONNECTED_RESULTS
    results.mkdir(parents=True)
    stale = results / "TEST-old.xml"
    stale.write_text('<testsuite><testcase name="old" classname="a.B">'
                     '<failure>it failed then</failure></testcase></testsuite>',
                     encoding="utf-8")
    past = time.time() - 3600
    os.utime(stale, (past, past))
    since = time.time() - 60
    (results / "TEST-half.xml").write_text("<testsuite><testcase", encoding="utf-8")
    (results / "TEST-now.xml").write_text(
        '<testsuite><testcase name="a" classname="x.Y"/>'
        '<testcase name="b" classname="x.Y"><error message="boom" type="E"/></testcase>'
        '<testcase name="c" classname="x.Y"><skipped/></testcase></testsuite>',
        encoding="utf-8")
    (root / "elsewhere").mkdir()
    (root / "elsewhere/TEST-unit.xml").write_text(
        '<testsuite><testcase name="u" classname="x.Y"/></testsuite>', encoding="utf-8")
    ran = testresults.read(root, since)
    check("the file of this round alone: not an older one, a half-written one, "
          "or a unit test's", [f.name for f in ran.files] == ["TEST-now.xml"], ran.files)
    check("an error is a failure, its message the cause when there is no text",
          [(c.label, c.thrown) for c in ran.failed] == [("Y.b", "boom")], ran.cases)
    check("a skipped test did not pass", [c.label for c in ran.passed] == ["Y.a"], ran.cases)


def test_two_devices_traces_of_one_name_are_both_kept(tmp_path) -> None:
    root = tmp_path / "project"
    since = time.time()
    for device in ("Pixel 6 - 14", "SM-A515F - 13"):
        d = root / fixture.CONNECTED_TRACES / device
        d.mkdir(parents=True)
        (d / "StartupBenchmark_startup_iter000_2026-11-26.perfetto-trace").write_bytes(
            device.encode())
    folder, kept = runner.keep_failed(root, since, tmp_path / "traces", "startup", {})
    check("both, the second under a name of its own",
          sorted(p.name for p in kept) == [
              "StartupBenchmark_startup_iter000_2026-11-26-2.perfetto-trace",
              "StartupBenchmark_startup_iter000_2026-11-26.perfetto-trace"]
          and {p.read_bytes() for p in kept} == {b"Pixel 6 - 14", b"SM-A515F - 13"}, kept)
    check("and both read as that test's",
          {testresults.written_by(p) for p in kept} == {"StartupBenchmark_startup"}, kept)
    check("a round that wrote nothing keeps nothing",
          runner.keep_failed(root, time.time() + 60, tmp_path / "traces", "startup", {})
          == (None, []))
