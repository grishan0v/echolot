"""The install command echolot gives goes to the device named to record on (#1442).

AGP's `install<Variant>` installs on every connected device unless
`ANDROID_SERIAL` names one. With two phones attached and `runner.device`
naming one, the line the start page, `mark --apply`, `collect`'s stop and the
report give installed the build on the other phone too. Each now puts
`ANDROID_SERIAL=<serial>` in front where a device is named (`--device`,
`runner.device`, or `ANDROID_SERIAL` itself), and says why; with none named
the line is as it was.
"""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from echolot import project_setup, render, runner, scan  # noqa: E402
from echolot import report as report_mod  # noqa: E402
from echolot.config import Config  # noqa: E402
from echolot.main import _install_step, _markers_against_code, _planted  # noqa: E402
from tests.support import check  # noqa: E402
from tests.test_install_guess import _first  # noqa: E402
from tests.test_install_task_measured import LAUNCH, PACKAGE, PAIR, _config, _run, repo  # noqa: E402
from tests.test_mark_edits import write  # noqa: E402
from tests.test_ui import LAUNCH as UI_LAUNCH  # noqa: E402
from tests.test_ui import ONE, Adb, Project  # noqa: E402

SERIAL = "EXAMPLE0001"
OTHER = "EXAMPLE0002"
ONLY = ("play",)
TASK = ":app:installPlayBenchmark"
PLAIN = f"`./gradlew {TASK}`"
PINNED = f"`ANDROID_SERIAL={SERIAL} ./gradlew {TASK}`"


@pytest.fixture(autouse=True)
def no_serial(monkeypatch):
    """No ANDROID_SERIAL from the shell the tests run in."""
    monkeypatch.delenv("ANDROID_SERIAL", raising=False)


def _named(root: Path, serial: str | None = SERIAL) -> Config:
    """The config, with `runner.device` in the local.yml beside it, as the start page's device tiles write it."""
    if serial:
        write(root, "local.yml", f"runner:\n  device: {serial}\n")
    return _config(root)


def test_the_device_named_is_the_flag_then_runner_device_then_the_environment(tmp_path, monkeypatch) -> None:
    root = repo(tmp_path, flavours=ONLY)
    cfg = _named(root)
    check("runner.device", runner.named_device(cfg) == SERIAL)
    check("--device wins over it", runner.named_device(cfg, OTHER) == OTHER)
    monkeypatch.setenv("ANDROID_SERIAL", OTHER)
    check("runner.device wins over the environment", runner.named_device(cfg) == SERIAL)
    (root / "local.yml").unlink()
    check("the environment where nothing else names one", runner.named_device(_config(root)) == OTHER)
    monkeypatch.delenv("ANDROID_SERIAL")
    check("none named", runner.named_device(_config(root)) is None and runner.named_device(None) is None)


def test_pinned_puts_the_serial_in_front_and_quotes_what_the_shell_would_split() -> None:
    check("in front", runner.pinned("./gradlew x", SERIAL) == f"ANDROID_SERIAL={SERIAL} ./gradlew x")
    check("an address over Wi-Fi stays as it is", runner.pinned("./gradlew x", "192.0.2.7:5555")
          == "ANDROID_SERIAL=192.0.2.7:5555 ./gradlew x")
    check("quoted where it has a space", runner.pinned("c", "a b") == "ANDROID_SERIAL='a b' c")
    check("unchanged with none", runner.pinned("./gradlew x", None) == "./gradlew x")
    check("render's install command", render.install_command([TASK], device=SERIAL) == f"{PINNED} ({runner.PINNED_SAID})")
    check("and with none", render.install_command([TASK]) == PLAIN)


def test_with_runner_device_mark_apply_collect_and_the_report_begin_with_it(tmp_path, monkeypatch) -> None:
    root = repo(tmp_path, flavours=ONLY)
    cfg = _named(root)
    monkeypatch.chdir(root)
    code, out, _ = _run("mark", "--root", str(root), "--apply")
    last = out.strip().splitlines()[-1]
    check("mark --apply's next line", code == 0 and last.startswith(f"next: build and install the app with {PINNED} (")
          and f"{runner.PINNED_SAID}), then record with `echolot collect`." in last, last)
    write(root, "app/src/main/kotlin/com/example/app/App.kt", "class App {\n" + PAIR.format("AGENTTMP_a") + "}\n")
    check("collect's stop", _planted(cfg, root).install.startswith(f"build and install the app with {PINNED} ("),
          _planted(cfg, root).install)
    check("--device on collect wins over runner.device", _planted(cfg, root, OTHER).install.startswith(
        f"build and install the app with {PINNED.replace(SERIAL, OTHER)} ("), _planted(cfg, root, OTHER).install)
    markers = {"prefix": "AGENTTMP_", "globs": ["AGENTTMP_*"], "rows": [], "absent": [], "in_trace": []}
    rep = report_mod.build("t", {"process": "p", "duration_ms": 1.0}, [], markers=markers)
    _markers_against_code(rep, cfg)
    unbuilt = rep["markers"]["unbuilt"]
    check("the report keeps the device beside the line", unbuilt["install"][0] == TASK
          and unbuilt["install_device"] == SERIAL, unbuilt)
    text = report_mod.to_markdown(rep)
    check("and its install line begins with it", f"Build and install the app with {PINNED} (" in text
          and f"{runner.PINNED_SAID}), then record again." in text, text)


def test_with_no_device_named_every_line_is_as_it_was(tmp_path, monkeypatch) -> None:
    root = repo(tmp_path, flavours=ONLY)
    cfg = _named(root, None)
    monkeypatch.chdir(root)
    _, out, _ = _run("mark", "--root", str(root), "--apply")
    check("mark --apply", f"next: build and install the app with {PLAIN} (" in out and "ANDROID_SERIAL" not in out, out)
    write(root, "app/src/main/kotlin/com/example/app/App.kt", "class App {\n" + PAIR.format("AGENTTMP_a") + "}\n")
    check("collect's stop", _planted(cfg, root).install.startswith(f"build and install the app with {PLAIN} (")
          and "ANDROID_SERIAL" not in _planted(cfg, root).install)
    markers = {"prefix": "AGENTTMP_", "globs": ["AGENTTMP_*"], "rows": [], "absent": [], "in_trace": []}
    rep = report_mod.build("t", {"process": "p", "duration_ms": 1.0}, [], markers=markers)
    _markers_against_code(rep, cfg)
    check("the report keeps no device", "install_device" not in rep["markers"]["unbuilt"], rep["markers"])
    text = report_mod.to_markdown(rep)
    check("and says the line as it was", f"Build and install the app with {PLAIN} (" in text
          and "ANDROID_SERIAL" not in text, text)
    facts = scan.describe(root, devices=False)
    words = project_setup._install_words(root, cfg, PACKAGE, facts)
    check("the page's words", "ANDROID_SERIAL" not in words and PLAIN in words, words)


def test_the_report_markers_removed_names_the_device_too(tmp_path) -> None:
    root = repo(tmp_path, flavours=ONLY)
    cfg = _named(root)
    markers = {"prefix": "AGENTTMP_", "globs": ["AGENTTMP_*"], "rows": [], "absent": [], "in_trace": ["AGENTTMP_gone"]}
    write(root, "app/src/main/kotlin/com/example/app/App.kt", "class App\n")
    rep = report_mod.build("t", {"process": "p", "duration_ms": 1.0}, [], markers=markers)
    _markers_against_code(rep, cfg)
    removed = rep["markers"]["removed"]
    check("kept", removed["install_device"] == SERIAL, removed)
    text = report_mod.to_markdown(rep)
    check("said", f"Build and install the app with {PINNED} (" in text
          and f"{runner.PINNED_SAID}), then record again." in text, text)


def test_project_install_is_pinned_as_it_is_written(tmp_path) -> None:
    root = repo(tmp_path, flavours=ONLY)
    write(root, "local.yml", f"runner:\n  device: {SERIAL}\n")
    cfg = _config(root, LAUNCH.replace("  package:", "  install: make install-app\n  package:"))
    check("the command the config names, with the device in front", _install_step(cfg, root) == (
        f"build and install the app with `ANDROID_SERIAL={SERIAL} make install-app` ({runner.PINNED_SAID})"),
        _install_step(cfg, root))
    (root / "local.yml").unlink()
    cfg = _config(root, LAUNCH.replace("  package:", "  install: make install-app\n  package:"))
    check("and as written with none", _install_step(cfg, root) == "build and install the app with `make install-app`")


# --- the start page --------------------------------------------------------------------------------

@pytest.fixture
def adb(monkeypatch):
    return Adb(monkeypatch)


@pytest.fixture
def project(tmp_path, monkeypatch, adb) -> Project:
    monkeypatch.setenv("ECHOLOT_NO_RECORD", "1")
    monkeypatch.chdir(tmp_path)
    return Project(tmp_path)


def test_the_start_page_begins_its_install_line_with_the_device_picked(project: Project, adb: Adb) -> None:
    adb.listing = ONE + f"{OTHER}          device product:x model:Pixel_7 device:x transport_id:2\n"
    repo(project.root, flavours=ONLY)
    project.config(UI_LAUNCH).agents().doctor()
    (project.root / "local.yml").write_text(f"runner:\n  device: {SERIAL}\n", encoding="utf-8")
    note = _first(project)
    check("the line begins with the device, and says why", f"install it with ANDROID_SERIAL={SERIAL} ./gradlew {TASK} "
          "in a terminal. ANDROID_SERIAL keeps the install off the other connected devices." in note, note)
    adb.apps.add(PACKAGE)
    note = _first(project)
    check("the same with the app on the phone", f"ANDROID_SERIAL={SERIAL} ./gradlew {TASK}" in note, note)


def test_the_start_page_with_one_device_and_none_named_is_as_it_was(project: Project, adb: Adb) -> None:
    repo(project.root, flavours=ONLY)
    project.config(UI_LAUNCH).agents().doctor()
    note = _first(project)
    check("no device in the line", f"install it with ./gradlew {TASK} in a terminal." in note
          and "ANDROID_SERIAL" not in note, note)
