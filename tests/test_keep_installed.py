"""What a macrobenchmark's round does to the app on the phone, said before the
press, and the build it measured kept there after it.

The connected test task installs its own build of the app it tests, taking
the one that is on the phone off it, its data too, and removes its own when
it ends, passed or failed. On a person's own phone that was a build with ten
open tabs, and the page said so only after the round, in a line cut at
"(Android Gradle plugi …". `echolot scan`'s draft now keeps the measured build
installed, and the line beside the button says what the round will do.
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import yaml  # noqa: E402

from echolot import check as check_mod  # noqa: E402
from echolot import runner, scan  # noqa: E402
from tests.support import check  # noqa: E402
from tests.test_collect_power import GRADLE, PACKAGE, SERIAL, wrapper  # noqa: E402
from tests.test_collect_fake_adb import INSTALLED, WRITES_TWO, FakeAdb  # noqa: E402
from tests.test_scan_variant_filters import repo  # noqa: E402

KEEP = f"-P{runner.KEEP_INSTALLED}=true"


def test_a_round_keeps_its_build_where_its_arguments_say_so() -> None:
    check("in the list", runner.keeps_installed({"gradle_args": ["-Pa=b", KEEP]}))
    check("as one string", runner.keeps_installed({"gradle_args": KEEP}))
    check("not without it", not runner.keeps_installed({"gradle_args": ["-Pa=b"]}) and not runner.keeps_installed({}))
    check("nor where it says false", not runner.keeps_installed({"gradle_args": [KEEP.replace("true", "false")]}))


# --- after the round ---------------------------------------------------------------------------------

def _round(tmp_path: Path, monkeypatch, gradle_args: list[str]) -> list[str]:
    fake = FakeAdb()
    fake.script = {"installed": [INSTALLED, ""]}
    monkeypatch.setattr(runner, "_run", fake)
    monkeypatch.delenv("ANDROID_SERIAL", raising=False)
    root = tmp_path / "app"
    wrapper(root, WRITES_TWO)
    said: list[str] = []
    runner.collect(PACKAGE, tmp_path / "traces", 1, name="startup", log=said.append,
                   section={**GRADLE, "project_root": str(root), "gradle_args": gradle_args})
    return [s for s in said if "no longer installed" in s]


def test_an_app_the_round_took_away_is_said_with_the_switch_that_keeps_it(tmp_path, monkeypatch) -> None:
    gone = _round(tmp_path, monkeypatch, [])
    check("the switch to add", len(gone) == 1 and f"{KEEP} in runner.gradle_args keeps it installed" in gone[0], gone)


def test_a_round_whose_switch_did_not_keep_it_says_so(tmp_path, monkeypatch) -> None:
    gone = _round(tmp_path, monkeypatch, [KEEP])
    check("not the advice to add what is there", len(gone) == 1
          and f"{KEEP} in runner.gradle_args did not keep it" in gone[0]
          and "a build that installed, from Android Gradle plugin 8.2 on" in gone[0], gone)


# --- the draft ---------------------------------------------------------------------------------------

def test_the_draft_keeps_the_measured_build_installed(tmp_path) -> None:
    facts = scan.describe(repo(tmp_path), devices=False)
    raw = yaml.safe_load("\n".join(scan.skeleton(facts)))
    check("the round's arguments end with the switch", raw["runner"]["gradle_args"][-1] == KEEP, raw["runner"])
    check("and the evidence says why", "without it the connected test task removes the app it tested when it ends, "
          "and the app's data with it" in raw["runner"]["_evidence"], raw["runner"]["_evidence"])


# --- before the press ---------------------------------------------------------------------------------

def test_what_the_line_beside_the_button_says_of_the_phone() -> None:
    words = check_mod.phone_words
    check("an app that is there goes, with its data", words(PACKAGE, True, False) == (
        f"It takes `{PACKAGE}` off this phone, and the app's data with it, to put its own build there, and removes "
        "that build too when it ends."))
    check("and its build stays where the config keeps it", words(PACKAGE, True, True).endswith(
        "to put its own build there, which stays installed after it."))
    check("an app that is not there", words(PACKAGE, False, False)
          == f"It puts its own build of `{PACKAGE}` on the phone and removes it when it ends.")
    check("kept", words(PACKAGE, False, True)
          == f"It puts its own build of `{PACKAGE}` on the phone, which stays installed after it.")
    check("a phone that was not asked", words(PACKAGE, None, False) == (
        f"It puts its own build of `{PACKAGE}` on the phone in place of any that is there, and the app's data there "
        "goes with it; it removes its own build too when it ends."))
    check("an app with no name", words(None, False, True).startswith("It puts its own build of the app"))


def test_the_phone_is_asked_once_and_an_adb_that_fails_is_not_known(monkeypatch) -> None:
    lines = [{"lead": "This computer"}, {"lead": "The phone", "serial": SERIAL}, {"lead": "The app"}]
    asked: list[list[str]] = []

    def adb(args, stdin=None, timeout=120):
        asked.append(list(args))
        return INSTALLED

    monkeypatch.setattr(runner, "_run", adb)
    check("pm path on the phone of the line", check_mod._on_phone(lines, PACKAGE) is True
          and asked == [["adb", "-s", SERIAL, "shell", f"pm path {PACKAGE} || true"]], asked)
    check("no phone on the lines, no question", check_mod._on_phone(lines[:1], PACKAGE) is None)

    def broken(args, stdin=None, timeout=120):
        raise runner.RunnerError("adb: device offline")

    monkeypatch.setattr(runner, "_run", broken)
    check("an adb that fails says nothing either way", check_mod._on_phone(lines, PACKAGE) is None)
