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

The setup page has a phone, which `mark --apply` does not. Where the phone
has the package and its APK is, byte for byte, the one APK this computer
built of one of those builds, the page names that build's task and says no
guess. Where it is none of them, two of them alike, or nothing was
built here to compare it with, the page guesses as the CLI does.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from echolot import installed, project_setup, runner, scan  # noqa: E402
from echolot import report as report_mod  # noqa: E402
from echolot.main import _install_lines, _markers_against_code, _planted  # noqa: E402
from tests.support import check  # noqa: E402
from tests.test_install_task_measured import PACKAGE, PAIR, _config, _run, repo  # noqa: E402
from tests.test_mark_edits import write  # noqa: E402
from tests.test_report_page import read  # noqa: E402
from tests.test_ui import LAUNCH as UI_LAUNCH  # noqa: E402
from tests.test_ui import Adb, Project, get, site_of  # noqa: E402
from tests.test_ui_setup import first_note  # noqa: E402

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


# --- the build the phone has ---------------------------------------------------------------------

@pytest.fixture
def adb(monkeypatch):
    return Adb(monkeypatch)


@pytest.fixture
def project(tmp_path, monkeypatch, adb) -> Project:
    monkeypatch.setenv("ECHOLOT_NO_RECORD", "1")
    monkeypatch.chdir(tmp_path)
    return Project(tmp_path)


def _built(root: Path, flavour: str, apk: bytes) -> Path:
    """`flavour`'s benchmark build as AGP leaves it on this computer: the APK
    and the `output-metadata.json` it writes beside it, naming the variant."""
    folder = root / "app" / "build" / "outputs" / "apk" / flavour / "benchmark"
    folder.mkdir(parents=True, exist_ok=True)
    name = f"app-{flavour}-benchmark.apk"
    (folder / name).write_bytes(apk)
    (folder / "output-metadata.json").write_text(json.dumps({
        "version": 3, "artifactType": {"type": "APK", "kind": "Directory"}, "applicationId": PACKAGE,
        "variantName": f"{flavour}Benchmark", "elementType": "File",
        "elements": [{"type": "SINGLE", "filters": [], "attributes": [], "versionCode": 1, "versionName": "1.0",
                      "outputFile": name}]}), encoding="utf-8")
    return folder / name


def _first(project: Project) -> str:
    """What the setup page says before the first check, whole: one line of
    it on the page, the rest in the drawer More opens (#1504)."""
    reply = get(site_of(project))
    check("the start page is drawn", reply.status == 200, reply.body[:300])
    return first_note(read(reply.body))


# The guess as the page's text reads, its code spans drawn as code.
GUESSED = f"./gradlew :app:installAlphaBenchmark ({BY_NAME.replace('`', '')})"


def _sums_asked(adb: Adb) -> bool:
    return any(len(args) > 4 and "echolot-sum" in args[4] for args in adb.asked)


def test_the_page_names_the_build_the_phone_has_and_no_guess(project: Project, adb: Adb) -> None:
    root = repo(project.root, flavours=FOUR, pin=None)
    project.config(UI_LAUNCH).agents().doctor()
    for flavour in FOUR:
        _built(root, flavour, f"an APK of {flavour}".encode())
    adb.apps.add(PACKAGE)
    # `zeta`'s APK is as long as `play`'s: what tells them apart is their bytes.
    adb.apks[PACKAGE] = b"an APK of play"
    note = _first(project)
    check("the task of the build on the phone, as a plain command", note == (
        f"{PACKAGE} is on the phone, and a check measures the build installed there as it is: echolot opens what is "
        "installed, and installs nothing. To measure a change to the code, install the new build first. Run it from "
        "Android Studio, or install it with ./gradlew :app:installPlayBenchmark in a terminal."), note)
    check("no guess", "guess" not in note, note)
    check("the phone was asked for its APK's size and digest", _sums_asked(adb), adb.asked)
    check("mark --apply, with no phone, still guesses", _install_lines(root, _config(root, UI_LAUNCH))
          == [":app:installAlphaBenchmark"] and scan.installs(root, PACKAGE)[0].guess == BY_NAME)


def test_a_build_the_page_cannot_tell_is_still_a_guess(project: Project, adb: Adb) -> None:
    root = repo(project.root, flavours=FOUR, pin=None)
    project.config(UI_LAUNCH).agents().doctor()
    for flavour in FOUR:
        zeta = _built(root, flavour, f"an APK of {flavour}".encode())
    adb.apps.add(PACKAGE)
    adb.apks[PACKAGE] = b"an APK built elsewhere"
    note = _first(project)
    check("none of the builds made here", GUESSED in note, note)
    zeta.write_bytes(b"an APK of play")
    adb.apks[PACKAGE] = b"an APK of play"
    note = _first(project)
    check("two of them alike", GUESSED in note, note)
    adb.apps.clear()
    adb.asked.clear()
    note = _first(project)
    check("none on the phone", note.startswith(f"Before the first check, {PACKAGE} has to be on the phone")
          and GUESSED in note, note)
    check("and the phone is not asked for a digest", not _sums_asked(adb), adb.asked)


def test_what_is_built_here_and_what_the_phone_says(tmp_path: Path) -> None:
    root = repo(tmp_path, flavours=FOUR, pin=None)
    app = scan.describe(root, devices=False).app
    play = _built(root, "play", b"an APK of play")
    # Android Studio's Run leaves its APK under intermediates, with the same metadata.
    studio = root / "app" / "build" / "intermediates" / "apk" / "zetaBenchmark"
    studio.mkdir(parents=True)
    (studio / "app-zeta-benchmark.apk").write_bytes(b"an APK of zeta")
    (studio / "output-metadata.json").write_text(json.dumps(
        {"variantName": "zetaBenchmark", "elements": [{"outputFile": "app-zeta-benchmark.apk"}, "?"]}),
        encoding="utf-8")
    for name, text in (("broken", "{"), ("nameless", "{}"), ("gone", json.dumps(
            {"variantName": "alphaBenchmark", "elements": [{"outputFile": "app-alpha-benchmark.apk"}]}))):
        (studio.parent / name).mkdir()
        (studio.parent / name / "output-metadata.json").write_text(text, encoding="utf-8")
    apks = scan.built_apks(root, app)
    check("the APKs there, by variant", apks == {"playBenchmark": [play],
                                                  "zetaBenchmark": [studio / "app-zeta-benchmark.apk"]}, apks)
    check("an app module at the root keeps its build there", scan.built_apks(root, {"dir": "."}) == {})

    def phone(answer):
        def run(args, timeout=60):
            if isinstance(answer, Exception):
                raise answer
            return answer
        return run

    check("the package not on the phone", installed.which("S", PACKAGE, apks, phone("echolot-none\n")) is None)
    check("adb failing", installed.which("S", PACKAGE, apks, phone(runner.RunnerError("adb: no device"))) is None)
    (studio / "app-zeta-benchmark.apk").unlink()
    gone = "echolot-sum 14 " + "0" * 64 + "  /data/app/base.apk\n"
    check("an APK gone since it was listed", installed.which("S", PACKAGE, apks, phone(gone)) is None)


def test_with_nothing_built_here_the_phone_is_not_asked(project: Project, adb: Adb) -> None:
    repo(project.root, flavours=FOUR, pin=None)
    project.config(UI_LAUNCH).agents().doctor()
    adb.apps.add(PACKAGE)
    adb.apks[PACKAGE] = b"an APK of play"
    note = _first(project)
    check("the guess", GUESSED in note, note)
    check("nothing to compare the phone's APK with", not _sums_asked(adb), adb.asked)
