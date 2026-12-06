#!/usr/bin/env python3
"""The device to record on, picked on the start page, and an emulator allowed
with a warning (#1390).

What is pinned here:
  - with several devices the phone line offers each, by model and serial,
    an emulator marked as one; a pick writes `runner.device` to `local.yml`
    (the file is made where there is none) and the line is green on the very
    next page, with no Refresh; the device can be changed later from the
    same line;
  - one device and nothing else attached shows no choice, as before; one
    usable and others that are not lists the one and says why the others
    are not there;
  - a pick is held against what adb lists at the press, and a pick that
    cannot be written by one line writes nothing and says which line to edit;
  - an emulator in force carries the warning; a gradle round on one passes
    the `EMULATOR` suppress to the benchmark and says so; every trace of a
    round keeps whether it was an emulator's, the report says so, and
    `compare` refuses an emulator's report against a phone's.
"""
from __future__ import annotations

import io
import json
import sys
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path

import pytest
import yaml

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from echolot import local_device, ready, recorder, runner, ui  # noqa: E402
from echolot import compare as compare_mod  # noqa: E402
from echolot import render as render_mod  # noqa: E402
from echolot import report as report_mod  # noqa: E402
from echolot.main import main  # noqa: E402
from echolot.pages import compare_page, report_page, start_page  # noqa: E402
from tests import test_collect_fake_adb as fake  # noqa: E402
from tests.support import check  # noqa: E402
from tests.test_compare_page import comparison  # noqa: E402
from tests.test_moves import known as known_report  # noqa: E402
from tests.test_report_page import known as known_page_report, read  # noqa: E402
from tests.test_ui_check import press  # noqa: E402
from tests.test_ui import EMULATOR, LOCKED, ONE, Adb, Project, get, lines, site_of  # noqa: E402

OTHER = "EXAMPLE0002          device product:husky model:Pixel_8_Pro device:husky transport_id:3\n"


@pytest.fixture(autouse=True)
def quiet(monkeypatch):
    monkeypatch.setenv("ECHOLOT_NO_RECORD", "1")


@pytest.fixture
def adb(monkeypatch):
    return Adb(monkeypatch)


@pytest.fixture
def project(tmp_path, monkeypatch, adb) -> Project:
    monkeypatch.chdir(tmp_path)
    return Project(tmp_path)


def page_of(site):
    reply = get(site)
    check("the start page is drawn", reply.status == 200, reply.body[:300])
    return read(reply.body)


def pick(site, serial: str) -> ui.Reply:
    """A press of "Record on this one", as the page's own form sends it."""
    return press(site, "device", {"serial": serial})


def offered(page) -> list[tuple[str, bool]]:
    """The devices the row offers to press: each serial, and whether it is
    the one marked as in force."""
    form = page.one("form", id="device-pick")
    return [(b.attrs["value"], b.attrs.get("aria-pressed") == "true") for b in form.all("button")
            if b.attrs.get("name") == "serial"]


def phone_row(page) -> str:
    """The tone of the phone's row in the Readiness card (#1458)."""
    return next(li for li in page.one("ul", "ready").all("li") if li.attrs["data-row"] == "phone").attrs["data-tone"]


# --- the choice on the phone line ---------------------------------------------------


def test_several_devices_are_offered_and_a_pick_is_green_with_no_refresh(project, adb):
    adb.listing = ONE + EMULATOR
    project.ready()
    site = site_of(project)
    page = page_of(site)
    tone, text = lines(page)["The phone"]
    check("red: none is named yet", tone == "red" and "several devices connected" in text, text)
    check("each device is offered, none checked", offered(page) == [("EXAMPLE0001", False), ("emulator-5554", False)],
          offered(page))
    buttons = [b for b in page.one("form", id="device-pick").all("button")]
    check("each labelled by its model and serial, the emulator as one",
          [b.attrs["aria-label"] for b in buttons] == ["Pixel_8, serial EXAMPLE0001",
                                                        "sdk_gphone64, serial emulator-5554, an emulator"],
          [b.attrs for b in buttons])
    check("and shown by its model alone (#1458)", [b.text for b in buttons] == ["Pixel_8", "sdk_gphone64"],
          [b.text for b in buttons])
    check("the emulator has an icon of its own", "dv-emu" in buttons[1].attrs["class"]
          and len(buttons[1].one("svg").kids) != len(buttons[0].one("svg").kids), buttons[1].attrs)
    check("how many were found, the list's name for a screen reader", page.one("p", id="device-found").text
          .startswith("2 devices found. Press the one to record on."), page.one("p", id="device-found").text)
    check("with what an emulator's timings are, on it", "its timings do not describe a phone" in buttons[1].attrs["title"],
          buttons[1].attrs)
    said = page.one("p", id="device-found").text
    check("and where the pick goes, with the list's name", "runner.device in local.yml" in said, said)
    check("the phone's row is red: none is connected for echolot yet", phone_row(page) == "red")

    reply = pick(site, "EXAMPLE0001")
    check("taken: back to the start page", reply.status == 303 and reply.headers[0][1].endswith("/the-token-of-a-test/"),
          (reply.status, reply.headers))
    check("runner.device is in local.yml beside echolot.yml",
          yaml.safe_load((project.root / "local.yml").read_text(encoding="utf-8")) == {"runner": {"device": "EXAMPLE0001"}})
    page = page_of(site)
    tone, text = lines(page)["The phone"]
    check("green on the next page, with no Refresh", tone == "green"
          and text.startswith("ready: The phone is connected: Pixel_8."), text)
    check("no emulator warning on a phone", not page.all("span", id="emulator-warning"))
    check("the phone's row is green", phone_row(page) == "green")
    check("and the device can be changed from the same row, the one in force marked",
          offered(page) == [("EXAMPLE0001", True), ("emulator-5554", False)], offered(page))


def test_an_emulator_picked_carries_the_warning_and_can_be_changed_back(project, adb):
    adb.listing = ONE + EMULATOR
    project.ready()
    site = site_of(project)
    check("taken", pick(site, "emulator-5554").status == 303)
    page = page_of(site)
    tone, text = lines(page)["The phone"]
    check("green, named an emulator", tone == "green"
          and text.startswith("ready: The phone is connected: sdk_gphone64, an emulator."), text)
    warning = page.one("span", id="emulator-warning").text
    check("with the warning the issue words", warning == (
        "Timings on an emulator do not describe a phone: the CPU, GPU and scheduler are the host's. "
        "Use it to try echolot out, not to measure."), warning)
    check("changed back", pick(site, "EXAMPLE0001").status == 303)
    check("the one line rewritten", (project.root / "local.yml").read_text(encoding="utf-8")
          == "runner:\n  device: EXAMPLE0001\n")
    check("and the warning gone", not page_of(site).all("span", id="emulator-warning"))


def test_before_the_setup_the_pick_makes_local_yml(project, adb):
    """No echolot.yml yet: the page reads local.yml alone (#1282), and the
    pick is the file's first line."""
    adb.listing = ONE + EMULATOR
    project.app().agents().doctor()
    site = site_of(project)
    check("offered before the setup", [serial for serial, _ in offered(page_of(site))] == ["EXAMPLE0001", "emulator-5554"])
    check("taken", pick(site, "EXAMPLE0001").status == 303)
    check("local.yml made, with the device alone",
          (project.root / "local.yml").read_text(encoding="utf-8") == "runner:\n  device: EXAMPLE0001\n")
    check("and no echolot.yml", not (project.root / "echolot.yml").exists())
    check("green", lines(page_of(site))["The phone"][0] == "green")


def test_one_device_shows_no_choice(project, adb):
    adb.listing = ONE
    page = page_of(site_of(project.ready()))
    tone, text = lines(page)["The phone"]
    check("as before: green, and nothing to pick", (tone, text) == ("green", "ready: The phone is connected: Pixel_8."), text)
    check("no row", not page.all("form", id="device-pick"))
    check("a green phone", phone_row(page) == "green")


def test_no_device_is_a_red_phone(project, adb):
    adb.listing = ""
    page = page_of(site_of(project.ready()))
    check("red, and its state said in words", phone_row(page) == "red"
          and lines(page)["The phone"][1].startswith("in the way: The phone is not ready"))
    check("no row", not page.all("form", id="device-pick"))


def test_one_usable_device_and_one_that_is_not_says_why_it_is_not_there(project, adb):
    adb.listing = ONE + LOCKED.replace("EXAMPLE0001", "EXAMPLE0003")
    page = page_of(site_of(project.ready()))
    tone, text = lines(page)["The phone"]
    check("green, the one there is", tone == "green", text)
    check("the row offers that one, marked", offered(page) == [("EXAMPLE0001", True)], offered(page))
    off = page.one("form", id="device-pick").one("button", "dv-off")
    why = "EXAMPLE0003: debugging is not allowed on its screen yet"
    check("the other is off and presses nothing, in the list the arrow keys move along, why beside it",
          off.attrs.get("type") == "button" and off.attrs.get("aria-disabled") == "true"
          and off.attrs.get("title") == why and off.attrs.get("aria-label") == why
          and off.one("span", "dv-why").text == "debugging is not allowed on its screen yet", off.attrs)
    check("and both are counted", "2 devices found" in page.one("p", id="device-found").text)


def test_a_named_device_that_is_gone_is_replaced_from_the_page(project, adb):
    adb.listing = ONE + OTHER
    project.ready()
    (project.root / "local.yml").write_text("# my phone\nrunner:\n  # the cable one\n  device: GONE0001\n",
                                            encoding="utf-8")
    site = site_of(project)
    page = page_of(site)
    tone, text = lines(page)["The phone"]
    check("red: not among the connected ones", tone == "red" and "GONE0001 is not among the connected ones" in text, text)
    check("and the two there are offered", [s for s, _ in offered(page)] == ["EXAMPLE0001", "EXAMPLE0002"])
    check("taken", pick(site, "EXAMPLE0002").status == 303)
    check("the value replaced, every comment kept",
          (project.root / "local.yml").read_text(encoding="utf-8")
          == "# my phone\nrunner:\n  # the cable one\n  device: EXAMPLE0002\n")


def test_a_pick_adb_does_not_list_now_writes_nothing(project, adb):
    adb.listing = ONE + EMULATOR
    project.ready()
    site = site_of(project)
    adb.listing = ONE + OTHER   # the emulator went away after the page was drawn
    reply = pick(site, "emulator-5554")
    page = read(reply.body)
    check("refused, and said", reply.status == 409 and "adb does not list emulator-5554" in page.one("p", "lead").text,
          (reply.status, reply.body[:400]))
    check("nothing written", not (project.root / "local.yml").exists())
    check("a serial the page never offered: the same", pick(site, "x;rm -rf").status == 409
          and not (project.root / "local.yml").exists())


def test_a_pick_while_a_recording_runs_writes_nothing(project, adb, monkeypatch):
    adb.listing = ONE + EMULATOR
    project.ready()
    monkeypatch.setattr(ready, "recording", lambda st: True)
    reply = pick(site_of(project), "EXAMPLE0001")
    check("refused", reply.status == 409 and "A recording is under way" in read(reply.body).one("p", "lead").text)
    check("nothing written", not (project.root / "local.yml").exists())


def test_a_local_yml_one_line_cannot_change_is_left_alone(project, adb):
    adb.listing = ONE + EMULATOR
    project.ready()
    (project.root / "local.yml").write_text("runner: {device: emulator-5554}\n", encoding="utf-8")
    reply = pick(site_of(project), "EXAMPLE0001")
    said = read(reply.body).one("p", "lead").text
    check("refused, with the line to edit", reply.status == 409 and "runner.device" in said and "line 1" in said, said)
    check("the file as it was", (project.root / "local.yml").read_text(encoding="utf-8")
          == "runner: {device: emulator-5554}\n")


def test_a_page_with_no_press_draws_no_choice(project, adb):
    adb.listing = ONE + EMULATOR
    view = ready.read(project.ready().root, "echolot.yml", ready.real_sources())
    page = read(start_page.render(view, lambda name, **kw: "/start" if name == "start" else None))
    check("no form where the server takes no press", not page.all("form", id="device-pick"))


# --- local.yml, one line at a time ------------------------------------------------------


@pytest.mark.parametrize("text, serial, want", [
    (None, "R58NB3P6X9M", "runner:\n  device: R58NB3P6X9M\n"),
    ("", "emulator-5554", "runner:\n  device: emulator-5554\n"),
    ("# nothing yet\n", "A1", "# nothing yet\nrunner:\n  device: A1\n"),
    ("toolchain:\n  tp_binary: /opt/tp", "A1", "toolchain:\n  tp_binary: /opt/tp\nrunner:\n  device: A1\n"),
    ("runner:\n    cooldown: true\n", "A1", "runner:\n    device: A1\n    cooldown: true\n"),
    ("runner:\r\n  device: OLD  # mine\r\n", "A1", "runner:\r\n  device: A1  # mine\r\n"),
    ("runner:\n  device: 'OLD'\n", "A1", "runner:\n  device: A1\n"),
    ("runner:\n  device: OLD\n", "12345", 'runner:\n  device: "12345"\n'),
    ("runner:\n  device: OLD\n", "192.168.1.20:5555", "runner:\n  device: 192.168.1.20:5555\n"),
])
def test_the_device_is_written_by_one_line(text, serial, want):
    got = local_device.with_device(text, serial)
    check("as the page writes it", got == want, got)
    check("and it reads back as the serial", yaml.safe_load(got)["runner"]["device"] == serial)


@pytest.mark.parametrize("text, reason, line", [
    ("runner: {device: A}\n", "by_hand", 1),
    ("runner:\n  device:\n    - A\n", "by_hand", 2),
    ("runner:\n", "by_hand", 1),
    ("- a\n- b\n", "shape", 1),
    ("runner:\n  device: [A\n", "unread", None),
])
def test_a_file_one_line_cannot_change_is_refused(text, reason, line):
    with pytest.raises(local_device.Unwritten) as e:
        local_device.with_device(text, "A1")
    check("why", e.value.reason == reason, e.value.reason)
    if line is not None:
        check("and where", e.value.line == line, e.value.line)


# --- an emulator in a recording ---------------------------------------------------------


def test_the_emulator_suppress_is_added_once_and_keeps_what_was_there():
    check("added", runner.suppress_emulator(["--offline"]) == (["--offline", runner.SUPPRESS + "EMULATOR"], True))
    check("beside the names there were",
          runner.suppress_emulator([runner.SUPPRESS + "DEBUGGABLE"]) == ([runner.SUPPRESS + "DEBUGGABLE,EMULATOR"], True))
    check("not twice", runner.suppress_emulator([runner.SUPPRESS + "EMULATOR,LOW-BATTERY"])
          == ([runner.SUPPRESS + "EMULATOR,LOW-BATTERY"], False))
    check("an emulator is one adb names so", runner.is_emulator("emulator-5554") and not runner.is_emulator("R58NB3P6X9M")
          and not runner.is_emulator(None))


ARGS_SEEN = fake.WRITES_TWO + 'printf "%s\\n" "$@" > args.txt\n'


@pytest.fixture
def no_adb(monkeypatch):
    double = fake.FakeAdb()
    monkeypatch.setattr(runner, "_run", double)
    monkeypatch.delenv("ANDROID_SERIAL", raising=False)
    return double


@pytest.mark.parametrize("serial, args, passed", [
    ("emulator-5554", "", runner.SUPPRESS + "EMULATOR"),
    ("emulator-5554", f"  gradle_args: ['{runner.SUPPRESS}DEBUGGABLE']\n", runner.SUPPRESS + "DEBUGGABLE,EMULATOR"),
    (fake.SERIAL, "", None),
])
def test_a_gradle_round_on_an_emulator_passes_the_suppress_and_says_so(tmp_path, monkeypatch, capsys, no_adb,
                                                                      serial, args, passed):
    root = tmp_path / "project"
    fake.wrapper(root / "app", ARGS_SEEN)
    (root / "echolot.yml").write_text(fake.GRADLE_CONFIG.replace(fake.SERIAL, serial) + args, encoding="utf-8")
    monkeypatch.chdir(root)
    with recorder.isolated():
        code = main(["collect", "-c", str(root / "echolot.yml"), "-n", "1"])
    _, err = capsys.readouterr()
    check("exit 0", code == 0, err[-800:])
    seen = (root / "app" / "args.txt").read_text(encoding="utf-8").split()
    suppress = [a for a in seen if a.startswith(runner.SUPPRESS)]
    check("the suppress the benchmark got", suppress == ([passed] if passed else []), seen)
    check("said in the log", ("is an emulator: suppressErrors=EMULATOR is passed" in err) == bool(passed), err[-800:])
    traces = sorted((root / ".echolot" / "traces").glob("*.perfetto-trace"))
    kept = [json.loads((t.parent / (t.name + ".recording.json")).read_text(encoding="utf-8")) for t in traces]
    check("every trace keeps whether the device was an emulator",
          len(kept) == 2 and all(k.get("emulator") is bool(passed) for k in kept), kept)
    state = json.loads((root / runner.PROGRESS_FILE).read_text(encoding="utf-8"))
    check("and the page is told", (state.get("emulator"), state.get("suppressed"))
          == ((True, "EMULATOR") if passed else (None, None)), state)


def test_a_launch_round_keeps_the_emulator_beside_each_trace(tmp_path, monkeypatch):
    double = fake.FakeAdb(listing="List of devices attached\nemulator-5554\tdevice\n\n")
    monkeypatch.setattr(runner, "_run", double)
    monkeypatch.delenv("ANDROID_SERIAL", raising=False)
    out = tmp_path / "traces"
    runner.collect(fake.PACKAGE, out, 2, section={}, name="startup", log=lambda m: None)
    kept = [json.loads(p.read_text(encoding="utf-8")) for p in sorted(out.glob("*.recording.json"))]
    check("emulator: true beside both", [k.get("emulator") for k in kept] == [True, True], kept)


def test_the_round_on_the_page_says_the_suppress_was_passed():
    rows = [{"round": True, "state": "now", "name": "The macrobenchmark", "note": "building…", "emulator": "suppressed"}]
    page = read(start_page.live(rows))
    said = page.one("p", id="round-emulator").text
    check("said beside the round", "passed suppressErrors=EMULATOR to the macrobenchmark" in said, said)


# --- the report and the comparison ------------------------------------------------------


def test_the_set_is_an_emulators_where_any_repeat_was():
    merge = report_mod._merge_emulator
    check("any", merge([False, True]) is True)
    check("every one not", merge([False, False]) is False)
    check("one unknown, none true", merge([False, None]) is None)


def test_the_report_says_it_was_recorded_on_an_emulator():
    rep = known_page_report()
    rep["environment"] = {**(rep.get("environment") or {}), "emulator": True}
    text = report_mod.to_markdown(rep)
    check("the markdown says it first about the machine", f"> ⚠️ {render_mod.EMULATOR_SAID}" in text, text[:1500])
    page = read(report_page.render(rep))
    said = page.one("div", id="emulator").text
    check("and the page, in its own words", "Recorded on an emulator" in said, said)
    rep["environment"]["emulator"] = False
    check("a phone's says nothing of it", not read(report_page.render(rep)).all("div", id="emulator"))


def _on(report: dict, emulator: bool | None) -> dict:
    out = json.loads(json.dumps(report))
    if emulator is not None:
        out.setdefault("environment", {})["emulator"] = emulator
    return out


def test_compare_refuses_an_emulator_against_a_phone(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    before, after = known_report()
    for name, base, emulator in (("emu", before, True), ("phone", after, False), ("old", before, None),
                                 ("emu2", after, True)):
        (tmp_path / name).mkdir()
        (tmp_path / name / "report.json").write_text(json.dumps(_on(base, emulator)), encoding="utf-8")

    def compared(a: str, b: str) -> tuple[int, str, str]:
        out, err = io.StringIO(), io.StringIO()
        with recorder.isolated(), redirect_stdout(out), redirect_stderr(err):
            code = main(["compare", f"{a}/report.json", f"{b}/report.json", "-c", "none.yml"])
        return code, out.getvalue(), err.getvalue()

    code, out, err = compared("emu", "phone")
    check("refused, in a sentence", code == 2 and "were not recorded alike" in err
          and "emu/report.json was recorded on an emulator" in err and "phone/report.json on a phone" in err, err)
    check("and no table", "| " not in out, out[:300])
    code, _, err = compared("old", "emu")
    check("a report that does not say is compared as ever", code == 0, err[-500:])
    code, out, err = compared("emu", "emu2")
    check("two emulator rounds are compared, and say so", code == 0 and compare_mod.EMULATOR_SAID in out, (err[-500:], out[:800]))


def test_the_comparison_page_says_both_rounds_were_on_an_emulator():
    before, after = known_report()
    page = read(compare_page.render(comparison(_on(before, True), _on(after, True))))
    said = page.one("p", id="cmp-emulator").text
    check("said under the verdict", said.startswith("Both rounds were recorded on an emulator"), said)
    check("not for phones", not read(compare_page.render(comparison(_on(before, False), _on(after, False))))
          .all("p", id="cmp-emulator"))
