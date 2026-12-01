"""A failed gradle build's reason, whole, and everything the build printed.

The project's build needed a Java 21 runtime and the machine ran Java 20.
Gradle said why under "* What went wrong:" in the build's own words, and
`failure_lines` kept only lines with words such as Exception or FAILED: the
heading was kept and the reason under it dropped. The page then said
"* What went wrong:" and nothing more, and the log it pointed to held the same
six lines, since nothing kept the rest of what the command printed.

The output below is what that build printed on macOS, with its names made
neutral.
"""

from __future__ import annotations

import json
import os
import sys
import time
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from echolot import recorder, runner  # noqa: E402
from echolot.main import main  # noqa: E402
from tests.support import check  # noqa: E402
from tests.test_collect_fake_adb import (  # noqa: E402,F401
    GRADLE_CONFIG,
    no_adb,
    old_set,
    wrapper,
)

OUT = """\
Configuration on demand is an incubating feature.
> Task :buildSrc:checkKotlinGradlePluginConfigurationErrors SKIPPED
> Task :buildSrc:compileKotlin UP-TO-DATE
> Task :buildSrc:jar UP-TO-DATE

[Incubating] Problems report is available at: file:///work/build/reports/problems/problems-report.html

Deprecated Gradle features were used in this build, making it incompatible with Gradle 10.
"""
REASON = """\
A problem occurred configuring root project 'app'.
> Could not resolve all artifacts for configuration 'classpath'.
   > Could not resolve com.example.gradle:plugin:{require 1.6.0; reject _}.
     Required by:
         buildscript of root project 'app'
      > Dependency requires at least JVM runtime version 21. This build uses a Java 20 JVM."""
ERR = f"""\

FAILURE: Build failed with an exception.

* What went wrong:
{REASON}

* Try:
> Run this build using a Java 21 or newer JVM.
> Run with --stacktrace option to get the stack trace.
> Run with --info or --debug option to get more log output.
> Get more help at https://help.gradle.org.

BUILD FAILED in 1s
"""
ADVICE = "> Run this build using a Java 21 or newer JVM."


# --- the lines the error keeps -------------------------------------------------------------------

def test_the_reason_is_kept_whole_with_how_gradle_indents_it() -> None:
    lines = runner.failure_lines(OUT, ERR)
    check("the heading, the reason under it line by line, then gradle's advice for this failure",
          lines[-8:] == ["* What went wrong:", *REASON.splitlines(), ADVICE], lines)
    every = [line for line in ERR.split("* Try:\n", 1)[1].split("\n\n", 1)[0].splitlines() if line != ADVICE]
    check("the advice about every failure is left out", len(every) == 3 and not set(every) & set(lines), lines)


def test_a_reason_in_plain_words_is_kept_too() -> None:
    """A task that throws a GradleException with a sentence of its own."""
    err = ("FAILURE: Build failed with an exception.\n\n* What went wrong:\n"
           "Execution failed for task ':app:validateSomething'.\n"
           "> This build requires the signing properties of the release build.\n\n"
           "* Try:\n> Run with --stacktrace option to get the stack trace.\n\nBUILD FAILED in 4s\n")
    lines = runner.failure_lines("", err)
    check("both lines of the reason", lines[-2:] == [
        "Execution failed for task ':app:validateSomething'.",
        "> This build requires the signing properties of the release build."], lines)
    check("and it is the gist", runner.failure_gist(1, "", err)
          == "This build requires the signing properties of the release build.", runner.failure_gist(1, "", err))


def test_each_failure_of_a_build_that_failed_twice() -> None:
    err = ("FAILURE: Build completed with 2 failures.\n\n1: Task failed with an exception.\n-----------\n"
           "* What went wrong:\nExecution failed for task ':app:one'.\n> the first reason\n\n"
           "* Try:\n> Run with --stacktrace option to get the stack trace.\n"
           "==============================================================================\n\n"
           "2: Task failed with an exception.\n-----------\n* What went wrong:\n"
           "Execution failed for task ':app:two'.\n> the second reason\n\n"
           "* Try:\n> Run with --info or --debug option to get more log output.\n"
           "==============================================================================\n\nBUILD FAILED in 2s\n")
    lines = runner.failure_lines("", err)
    check("both reasons, each under its number, and none of the rules between them",
          [ln for ln in lines if "reason" in ln or ln[:2] in ("1:", "2:")] == [
              "1: Task failed with an exception.", "> the first reason",
              "2: Task failed with an exception.", "> the second reason"]
          and not any(ln.startswith(("=", "-")) for ln in lines), lines)


def test_the_gist_is_the_innermost_cause_and_gradles_advice() -> None:
    gist = runner.failure_gist(1, OUT, ERR)
    check("why, and what gradle says to do", gist == (
        "Dependency requires at least JVM runtime version 21. This build uses a Java 20 JVM. → "
        "Run this build using a Java 21 or newer JVM."), gist)


def test_the_message_holds_the_reason_whole() -> None:
    message = runner.failure_message("./gradlew :benchmark:connectedBenchmarkAndroidTest", 1, OUT, ERR)
    check("every line of the reason, after the command", all(
        f"  {line}" in message.splitlines() for line in REASON.splitlines()), message)
    check("and the advice", f"  {ADVICE}" in message.splitlines(), message)


# --- everything the command printed --------------------------------------------------------------

def test_a_command_that_ends_well_keeps_what_it_printed(tmp_path) -> None:
    log = tmp_path / "log" / "gradle.log"
    ran = runner.run_command("echo on stdout; echo on stderr >&2", timeout=30, cwd=tmp_path, keep=log)
    text = log.read_text(encoding="utf-8")
    check("what ran, where, and how it ended, then stdout and stderr", text.startswith(
        f"# echo on stdout; echo on stderr >&2\n# in {tmp_path.resolve()}\n# exit code 0 after ")
        and text.endswith("on stdout\non stderr\n"), text)
    check("and the round still gets both streams", (ran.out, ran.err) == ("on stdout\n", "on stderr\n"))


def test_a_command_that_fails_keeps_all_it_printed(tmp_path) -> None:
    log = tmp_path / "gradle.log"
    script = tmp_path / "fails.sh"
    script.write_text(f"cat <<'EOF'\n{OUT}EOF\ncat >&2 <<'EOF'\n{ERR}EOF\nexit 1\n", encoding="utf-8")
    with pytest.raises(runner.RunnerError):
        runner.run_command(f"sh {script}", timeout=30, keep=log)
    text = log.read_text(encoding="utf-8")
    check("how it ended", "# exit code 1 after " in text.splitlines()[1], text[:200])
    check("every line, both streams, as printed", text.endswith(OUT + ERR), text[-300:])


@pytest.mark.skipif(os.name != "posix", reason="the kill reaches the tree on POSIX")
def test_a_command_stopped_at_its_timeout_keeps_what_it_printed_until_then(tmp_path) -> None:
    log = tmp_path / "gradle.log"
    with pytest.raises(runner.RunnerError, match="still running"):
        runner.run_command("echo started; sleep 30", timeout=0.5, keep=log)
    text = log.read_text(encoding="utf-8")
    check("said, and what came before it", "# stopped after 0.5 s, still running" in text
          and text.endswith("started\n"), text)


def test_a_file_that_cannot_be_written_costs_nothing_else(tmp_path) -> None:
    blocked = tmp_path / "not-a-folder"
    blocked.write_text("a file", encoding="utf-8")
    ran = runner.run_command("echo fine", timeout=30, keep=blocked / "gradle.log")
    check("the command's own result", ran.out == "fine\n")


# --- collect, end to end ---------------------------------------------------------------------------

JAVA_TOO_OLD = (f"cat <<'EOF'\n{OUT}EOF\n"
                + "".join(f"echo '> Task :module{i}:preBuild UP-TO-DATE'\n" for i in range(400))
                + f"cat >&2 <<'EOF'\n{ERR}EOF\nexit 1\n")


@pytest.mark.usefixtures("no_adb")
def test_collect_says_the_whole_reason_and_where_everything_is(tmp_path, monkeypatch, capsys) -> None:
    project = tmp_path / "project"
    wrapper(project / "app", JAVA_TOO_OLD)
    (project / "echolot.yml").write_text(GRADLE_CONFIG, encoding="utf-8")
    old_set(project / ".echolot" / "traces")
    monkeypatch.chdir(project)

    with recorder.isolated():
        code = main(["collect"])
    err = capsys.readouterr().err
    check("exit 2", code == 2, err[-800:])
    said = err[err.find("collection error:"):].splitlines()
    check("the reason, every line of it, as gradle indents it",
          all(f"  {line}" in said for line in REASON.splitlines()), said)
    check("gradle's advice for it", f"  {ADVICE}" in said, said)
    check("and, last, where everything gradle printed is",
          said[-1] == f"everything gradle printed is in {runner.GRADLE_LOG.as_posix()}", said)
    kept = (project / runner.GRADLE_LOG).read_text(encoding="utf-8")
    check("that file has all of it, both streams",
          kept.endswith(OUT + "".join(f"> Task :module{i}:preBuild UP-TO-DATE\n" for i in range(400)) + ERR),
          kept[-400:])
    check("under the command that printed it", kept.startswith("# ./fake-gradlew :benchmark:connectedBenchmark"),
          kept[:200])
    progress = json.loads((project / runner.PROGRESS_FILE).read_text(encoding="utf-8"))
    check("status leads with why and what gradle says to do", progress["error"] == (
        "Dependency requires at least JVM runtime version 21. This build uses a Java 20 JVM. → "
        "Run this build using a Java 21 or newer JVM."), progress)


@pytest.mark.usefixtures("no_adb")
def test_a_task_that_never_ran_names_no_log_of_an_earlier_round(tmp_path, monkeypatch, capsys) -> None:
    project = tmp_path / "project"
    project.mkdir()
    (project / "echolot.yml").write_text(GRADLE_CONFIG.replace("project_root: app", "project_root: gone"),
                                         encoding="utf-8")
    earlier = project / runner.GRADLE_LOG
    earlier.parent.mkdir(parents=True)
    earlier.write_text("# an earlier round\n", encoding="utf-8")
    then = time.time() - 3600
    os.utime(earlier, (then, then))
    monkeypatch.chdir(project)

    with recorder.isolated():
        code = main(["collect"])
    err = capsys.readouterr().err
    check("it stops on the folder", code == 2 and "runner.project_root" in err, err[-600:])
    check("and names no file this round did not write", "everything gradle printed" not in err, err[-600:])
    check("which is left as it was", earlier.read_text(encoding="utf-8") == "# an earlier round\n")
