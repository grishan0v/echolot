"""With many builds and nothing to choose one by, the setup page and the CLI
name the same build, and both say it is a guess (#1215).

Where more than `scan.INSTALL_TASKS_SHOWN` builds of the build type to
measure on install as the package, and no benchmark module says which
flavour it runs against, `mark --apply`, `collect`'s stop and the report
named no task and said so in words. The setup page named the build the
config measures, the first as `scan` ranks them, by `isDefault` or by name,
as if it knew. Both now name that build and say, in the same words from one
place (`scan.Install.guess`), that it is a guess, why it is this one, and how
to list the others.
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from echolot import project_setup, scan  # noqa: E402
from echolot import report as report_mod  # noqa: E402
from echolot.main import _install_lines, _markers_against_code, _planted  # noqa: E402
from tests.support import check  # noqa: E402
from tests.test_install_task_measured import PACKAGE, PAIR, _config, _run, repo  # noqa: E402
from tests.test_mark_edits import write  # noqa: E402

FOUR = ("alpha", "internal", "play", "zeta")
BY_NAME = ("a guess: 4 `benchmark` builds install as `com.example.app`, and nothing in the project says "
           "which one you measure, so this is the first by name; `./gradlew :app:tasks --group install` "
           "lists the others, and a flavour marked `isDefault = true` is named first")
NAMED = f"`./gradlew :app:installAlphaBenchmark` ({BY_NAME})"


def _page(root: Path) -> tuple[str | None, str]:
    """The task the setup page names, and its words, from its own reading."""
    cfg = _config(root)
    facts = scan.describe(root, devices=False)
    found = project_setup._install_task(root, cfg, PACKAGE, facts)
    return (found.task if found else None), project_setup._install_words(root, cfg, PACKAGE, facts)


def test_four_flavours_and_no_pin_name_the_first_and_say_it_is_a_guess(tmp_path: Path) -> None:
    root = repo(tmp_path, flavours=FOUR, pin=None)
    found = scan.installs(root, PACKAGE)
    check("one build, the first by name", [i.task for i in found] == [":app:installAlphaBenchmark"], found)
    check("said to be a guess, with why and how to see the others", found[0].guess == BY_NAME, found[0].guess)
    task, words = _page(root)
    check("the page names the same build", task == ":app:installAlphaBenchmark", task)
    check("in the same words", words == f"Run that build from Android Studio once, or install it with {NAMED} "
                                       "in a terminal.", words)
    check("and the CLI's lines start with it", _install_lines(root, _config(root)) == [":app:installAlphaBenchmark"])


def test_mark_apply_collect_and_the_report_say_the_same(tmp_path: Path, monkeypatch) -> None:
    root = repo(tmp_path, flavours=FOUR, pin=None)
    cfg = _config(root)
    monkeypatch.chdir(root)
    code, out, _ = _run("mark", "--root", str(root), "--apply")
    last = out.strip().splitlines()[-1]
    check("mark --apply", code == 0 and last.startswith(f"next: build and install the app with {NAMED}, then "
                                                         "record with `echolot collect`."), last)
    write(root, "app/src/main/kotlin/com/example/app/App.kt", "class App {\n" + PAIR.format("AGENTTMP_a") + "}\n")
    planted = _planted(cfg, root)
    check("collect's stop", planted.install == f"build and install the app with {NAMED}", planted.install)
    markers = {"prefix": "AGENTTMP_", "globs": ["AGENTTMP_*"], "rows": [], "absent": [], "in_trace": []}
    rep = report_mod.build("t", {"process": "p", "duration_ms": 1.0}, [], markers=markers)
    _markers_against_code(rep, cfg)
    unbuilt = rep["markers"]["unbuilt"]
    check("the report keeps the build and the guess",
          (unbuilt["install"], unbuilt.get("install_guess")) == ([":app:installAlphaBenchmark"], BY_NAME), unbuilt)
    text = report_mod.to_markdown(rep)
    check("and says it", f"Build and install the app with {NAMED}, then record again." in text, text)


def test_a_flavour_marked_default_is_the_guess_and_the_words_say_why(tmp_path: Path) -> None:
    root = repo(tmp_path, flavours=FOUR, pin=None)
    script = root / "app" / "build.gradle"
    script.write_text(script.read_text(encoding="utf-8").replace(
        'play { dimension "store" }', 'play { dimension "store"; isDefault true }'), encoding="utf-8")
    found = scan.installs(root, PACKAGE)
    check("play's", [i.task for i in found] == [":app:installPlayBenchmark"], found)
    check("why, without the advice to mark one", found[0].guess == (
        "a guess: 4 `benchmark` builds install as `com.example.app`, and nothing in the project says which one "
        "you measure, so this is the one of the flavour `isDefault = true` marks; `./gradlew :app:tasks "
        "--group install` lists the others"), found[0].guess)
    check("as the page says", _page(root)[0] == ":app:installPlayBenchmark")


def test_a_pin_or_a_few_builds_are_no_guess(tmp_path: Path) -> None:
    pinned = scan.installs(repo(tmp_path / "pinned", flavours=FOUR), PACKAGE)
    check("the flavour a benchmark runs against", [(i.task, i.guess) for i in pinned]
          == [(":app:installPlayBenchmark", None)], pinned)
    two = scan.installs(repo(tmp_path / "two", pin=None), PACKAGE)
    check("two are both named, as before", [(i.task, i.guess) for i in two]
          == [(":app:installInternalBenchmark", None), (":app:installPlayBenchmark", None)], two)
    root = repo(tmp_path / "two-page", pin=None)
    check("and the page says no guess", "guess" not in _page(root)[1], _page(root)[1])
