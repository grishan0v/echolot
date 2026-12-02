#!/usr/bin/env python3
"""The device's state around a set: cooled before each repeat, held still
while they run, and put back afterwards (echolot/stabilize.py, #135).

The device answers from a script, as in test_collect_fake_adb.py. Its
answers are what an SM-A515F (Android 13) printed: `dumpsys battery` in
tenths of a degree, a thermal HAL with `AP`, `BAT`, `SKIN` and a `USB` that
reads 0.0, a fixed performance mode that the shell may switch and that moves
no frequency limit, and `cmd connectivity airplane-mode` that reads its state
back.
"""

from __future__ import annotations

import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from echolot import runner, screen, stabilize  # noqa: E402
from echolot.runner import RunnerError  # noqa: E402
from tests.support import check  # noqa: E402
from tests.test_collect_fake_adb import PACKAGE, SERIAL, FakeAdb  # noqa: E402

# `dumpsys thermalservice` on the SM-A515F, at rest.
THERMAL = """\
IsStatusOverride: false
Thermal Status: {status}
Cached temperatures:
\tTemperature{{mValue=30.1, mType=0, mName=AP, mStatus=0}}
\tTemperature{{mValue=27.1, mType=2, mName=BAT, mStatus=0}}
\tTemperature{{mValue=0.0, mType=4, mName=USB, mStatus=0}}
\tTemperature{{mValue=29.0, mType=3, mName=SKIN, mStatus=0}}
HAL Ready: true
HAL connection:
\tThermalHAL 2.0 connected: yes
Current temperatures from HAL:
\tTemperature{{mValue={ap}, mType=0, mName=AP, mStatus=0}}
\tTemperature{{mValue=27.1, mType=2, mName=BAT, mStatus=0}}
\tTemperature{{mValue=29.0, mType=3, mName=SKIN, mStatus=0}}
\tTemperature{{mValue=0.0, mType=4, mName=USB, mStatus=0}}
Current cooling devices from HAL:
Temperature static thresholds from HAL:
"""
# The same, on a device whose thermal HAL has no CPU sensor.
THERMAL_NO_CPU = """\
Current temperatures from HAL:
\tTemperature{mValue=27.1, mType=2, mName=BAT, mStatus=0}
\tTemperature{mValue=29.0, mType=3, mName=SKIN, mStatus=0}
Current cooling devices from HAL:
"""
BATTERY = "Current Battery Service state:\n  USB powered: true\n  level: 85\n  temperature: {tenths}\n"
LIMITS = "policy0 403000 1742000\npolicy4 936000 2314000\n"


def shell(args) -> str:
    """What one call asked the device's shell, without `adb -s <serial> shell`."""
    args = list(args)
    if args[:2] == ["adb", "-s"] and args[3:4] == ["shell"]:
        return " ".join(args[4:])
    return " ".join(args)


class Phone:
    """The device's answers to what stabilize asks, in order, and every
    question kept. `temps` is what the sensor reads, one value a reading;
    the last one stays. `cpu=False` is a thermal HAL without a CPU sensor,
    whose readings take nothing from `temps`."""

    def __init__(self, temps=(30.1,), airplane="disabled", refuse: str | None = None,
                 limits_after: str = LIMITS, cpu: bool = True, screen: str = ""):
        self.temps = list(temps)
        # What `stabilize.SCREEN_READ` prints: the screen timeout in ms, then
        # `stay_on_while_plugged_in`. Nothing, as a device that says neither.
        self.screen = screen
        self.cpu = cpu
        self.airplane = airplane
        self.refuse = refuse
        self.limits = LIMITS
        self.limits_after = limits_after
        self.asked: list[str] = []

    def _temp(self) -> float:
        return self.temps.pop(0) if len(self.temps) > 1 else self.temps[0]

    def __call__(self, args, stdin=None, timeout=120) -> str:
        text = shell(args)
        self.asked.append(text)
        if self.refuse and self.refuse in text:
            raise RunnerError(f"adb shell {text}\nError: {self.refuse} refused")
        if text == "dumpsys battery":
            return BATTERY.format(tenths=int(round(self._temp() * 10)))
        if text == "dumpsys thermalservice":
            if not self.cpu:
                return THERMAL_NO_CPU
            return THERMAL.format(status=0, ap=self._temp())
        if text.startswith("for p in /sys/devices/system/cpu/cpufreq"):
            return self.limits
        if text == "cmd power set-fixed-performance-mode-enabled true":
            self.limits = self.limits_after
            return ""
        if text == "cmd power set-fixed-performance-mode-enabled false":
            self.limits = LIMITS
            return ""
        if text == "cmd connectivity airplane-mode":
            return self.airplane + "\n"
        if text.startswith("cmd connectivity airplane-mode "):
            self.airplane = "enabled" if text.endswith("enable") else "disabled"
            return ""
        if text == "settings get system screen_brightness_mode":
            return "1\n"
        if text == "settings get system screen_brightness":
            return "39\n"
        if text == stabilize.SCREEN_READ:
            return self.screen
        return ""


class Clock:
    """Time that moves only when the code under test sleeps."""

    def __init__(self) -> None:
        self.now = 0.0
        self.slept: list[float] = []

    def sleep(self, s: float) -> None:
        self.slept.append(s)
        self.now += s

    def __call__(self) -> float:
        return self.now

    def stand_in(self, monkeypatch) -> None:
        """Be the time `stabilize` reads, and only that. Patching `sleep` on
        the `time` module itself would also catch the polling of a subprocess
        that gradle mode waits on (#429)."""
        monkeypatch.setattr(stabilize, "time", SimpleNamespace(sleep=self.sleep, monotonic=self,
                                                               time=self.wall))

    def wall(self) -> float:
        """The wall clock the progress file is told the wait began at."""
        return WALL + self.now


# The wall clock at the fake clock's 0.
WALL = 1_764_000_000.0


def settled(section, phone, log=None, clock=None, notify=None, rest=True) -> stabilize.Settled:
    clock = clock or Clock()
    return stabilize.Settled(section, SERIAL, run=phone,
                             log=log.append if log is not None else (lambda m: None),
                             notify=notify, sleep=clock.sleep, clock=clock, wall=clock.wall,
                             rest=rest)


def sensed(phone: Phone) -> list[str]:
    """What the phone was asked, but the read of its screen timeout."""
    return [q for q in phone.asked if q != stabilize.SCREEN_READ]


# --- what the section may say ------------------------------------------------

def test_cooldown_is_off_unless_set_and_refused_when_it_cannot_be_meant() -> None:
    check("absent or false is off", stabilize.cooldown_of({}) is None
          and stabilize.cooldown_of({"cooldown": False}) is None)
    check("true: no temperature, the sensor the phone has, three minutes a repeat",
          stabilize.cooldown_of({"cooldown": True}) == stabilize.Cooldown(None, None, 180)
          and stabilize.cooldown_of({"cooldown": {}}) == stabilize.Cooldown())
    check("an older block, a temperature alone, still reads",
          stabilize.cooldown_of({"cooldown": {"max_c": 33}}) == stabilize.Cooldown(33.0))
    check("a sensor of the thermal HAL, and a timeout",
          stabilize.cooldown_of({"cooldown": {"max_c": 34, "sensor": "cpu", "timeout_s": 120}})
          == stabilize.Cooldown(34.0, "cpu", 120))
    for value, said in ((36, "is not a setting. It is `true`"), ("on", "is not a setting"),
                        ({"max_c": 33, "poll_s": 5}, "no key 'poll_s'"),
                        ({"max_c": "33C"}, "is not a temperature"),
                        ({"max_c": True}, "is not a temperature"),
                        ({"max_c": 150}, "is not a temperature"),
                        ({"max_c": 33, "sensor": "BIG"}, "'BIG' is not one of battery, cpu"),
                        ({"max_c": 33, "timeout_s": "10m"}, "not a number of seconds")):
        with pytest.raises(RunnerError, match=said):
            stabilize.cooldown_of({"cooldown": value})


def test_the_state_to_hold_is_only_what_is_set() -> None:
    check("nothing asked, nothing held", stabilize.knobs_of({}) == {}
          and not stabilize.wanted({"fixed_performance": False}))
    check("each one as written",
          stabilize.knobs_of({"fixed_performance": True, "airplane_mode": True, "brightness": 0})
          == {"fixed_performance": True, "airplane_mode": True, "brightness": 0})
    for section, said in (({"airplane_mode": "yes"}, "is not true or false"),
                          ({"brightness": 300}, "is not a screen level"),
                          ({"brightness": True}, "is not a screen level"),
                          ({"brightness": 12.5}, "is not a screen level")):
        with pytest.raises(RunnerError, match=said):
            stabilize.knobs_of(section)


# --- reading the device -------------------------------------------------------

def test_the_readings_as_the_device_prints_them() -> None:
    check("the battery in tenths of a degree",
          stabilize.battery_c(BATTERY.format(tenths=273)) == 27.3)
    hal = stabilize.hal_temperatures(THERMAL.format(status=0, ap=30.1))
    check("the HAL's current readings, the USB's 0.0 left out",
          hal == [(0, "AP", 30.1), (2, "BAT", 27.1), (3, "SKIN", 29.0)], hal)
    cached = "Thermal Status: 2\nCached temperatures:\n\tTemperature{mValue=41.5, mType=0, mName=cpu0, mStatus=1}\nHAL Ready: true\n"
    check("the cached ones when the HAL lists none",
          stabilize.hal_temperatures(cached) == [(0, "cpu0", 41.5)])
    check("nothing to read is nothing", stabilize.battery_c("level: 85") is None
          and stabilize.hal_temperatures("") == [])


# --- around a set -------------------------------------------------------------

def test_a_repeat_waits_until_the_sensor_is_cool_enough() -> None:
    phone, clock, said = Phone(temps=(31.0, 41.0, 38.0, 33.5)), Clock(), []
    with settled({"cooldown": {"max_c": 34, "sensor": "cpu"}}, phone, said, clock) as s:
        waited = s.cool()
    check("asked until it read 33.5, ten seconds apart",
          clock.slept == [10, 10] and waited == 20, (clock.slept, waited))
    check("said with its target, why that one, and the limit",
          "  cooling: cpu 41.0 °C, waiting for 34 °C (runner.cooldown.max_c), up to 180s, "
          "then it records anyway" in said
          and "  cooled to 33.5 °C in 20s" in said, said)
    check("a cool device does not wait",
          settled({"cooldown": {"max_c": 34}}, Phone(temps=(30.0, 32.5))).cool() == 0)


def test_the_target_is_the_phones_own_reading_before_the_set_when_that_is_higher() -> None:
    """A `max_c` under where the phone rests is a wait that runs to its
    limit before every repeat (#1300): the target is the reading before the
    set + 2 °C, or `max_c`, whichever is higher, and `true` needs no `max_c`."""
    phone, clock, said = Phone(temps=(32.4, 36.0, 34.9, 34.3)), Clock(), []
    with settled({"cooldown": {"max_c": 31}}, phone, said, clock) as s:
        check("the rest reading + 2 over a max_c under it", s.target_c == 34.4
              and s.rest_c == 32.4, (s.target_c, s.rest_c))
        waited = s.cool()
    check("and the wait ends there", waited == 20 and "  cooled to 34.3 °C in 20s" in said, said)
    check("the line says why that target",
          "  cooling: cpu 36.0 °C, waiting for 34.4 °C (32.4 °C before the set, + 2), up to "
          "180s, then it records anyway" in said, said)
    with settled({"cooldown": True}, Phone(temps=(31.0, 32.9))) as s:
        check("true: the rest reading + 2, and a phone under it does not wait",
              s.target_c == 33.0 and s.cool() == 0, s.target_c)
    with settled({"cooldown": {"max_c": 36}}, Phone(temps=(31.0,))) as s:
        check("a max_c over the rest reading + 2 is kept", s.target_c == 36.0, s.target_c)


def test_the_sensor_is_the_cpu_where_the_phone_has_one_and_the_battery_otherwise() -> None:
    said: list[str] = []
    phone = Phone(temps=(31.0,))
    with settled({"cooldown": True}, phone, said) as s:
        check("the HAL's CPU sensor, read once for both questions",
              s.sensor == "cpu" and sensed(phone) == ["dumpsys thermalservice"], phone.asked)
    check("and the header says it chose it",
          any(line.startswith("  cooldown: cpu (the thermal HAL's CPU sensor) at or below "
                              "33 °C before each repeat") for line in said), said)
    said = []
    phone = Phone(temps=(29.5,), cpu=False)
    with settled({"cooldown": {"max_c": 33}}, phone, said) as s:
        check("no CPU sensor: the battery", s.sensor == "battery" and s.rest_c == 29.5
              and sensed(phone) == ["dumpsys thermalservice", "dumpsys battery"], phone.asked)
    check("said with why", any("battery (the thermal HAL has no CPU sensor)" in line
                               for line in said), said)
    phone = Phone(temps=(29.5,))
    with settled({"cooldown": {"max_c": 33, "sensor": "battery"}}, phone) as s:
        check("a sensor named is the one read", s.sensor == "battery"
              and sensed(phone) == ["dumpsys battery"], phone.asked)


def test_a_wait_ends_once_the_reading_stops_falling() -> None:
    """A phone that sits above the target with its screen on is as cool as it
    gets: past a minute in which it fell less than 0.3 °C, the wait ends and
    the repeat is recorded at the reading it reached (#1300)."""
    phone, clock, said = Phone(temps=(31.0, 40.0, 37.0, 35.5, 35.4, 35.3)), Clock(), []
    with settled({"cooldown": {"max_c": 33, "sensor": "cpu"}}, phone, said, clock) as s:
        waited = s.cool()
    # 40.0 at 0, 37.0 at 10, 35.5 at 20, 35.4 at 30, then 35.3: at 60 it is
    # 4.7 °C under its reading at 0, at 70 1.7 under 10's, at 80 0.2 under 20's.
    check("it stops at 80 s, not at the limit", waited == 80 and clock.slept == [10] * 8,
          (waited, clock.slept))
    check("and says the phone is not getting cooler, and at what",
          any(line.startswith("  [!] cpu 35.3 °C after 80s, 0.2 °C cooler than 60s before: "
                              "it is not getting cooler") for line in said), said)
    check("with a line a minute while it waited",
          "  cooling: cpu 35.3 °C after 60s, waiting for 33 °C, up to 180s" in said, said)
    stuck, clock, said = Phone(temps=(31.0, 36.0)), Clock(), []
    with settled({"cooldown": {"max_c": 33, "sensor": "cpu"}}, stuck, said, clock) as s:
        waited = s.cool()
    check("one stuck above the target: a minute, not three",
          waited == 60 and clock.slept == [10] * 6, (waited, clock.slept))


def test_a_device_that_does_not_cool_is_recorded_as_it_is() -> None:
    phone, clock, said = Phone(temps=(31.0, 40.0)), Clock(), []
    with settled({"cooldown": {"max_c": 34, "sensor": "cpu", "timeout_s": 25}},
                 phone, said, clock) as s:
        waited = s.cool()
    check("it gives up at the timeout, no later", waited == 25 and clock.slept == [10, 10, 5],
          (waited, clock.slept))
    check("and says the report will show the heat",
          any("still 40.0 °C after 25s, the limit; recording anyway" in line for line in said),
          said)
    falling = [31.0] + [round(40.0 - 0.1 * i, 1) for i in range(40)]
    phone, clock, said = Phone(temps=falling), Clock(), []
    with settled({"cooldown": {"max_c": 34, "sensor": "cpu"}}, phone, said, clock) as s:
        waited = s.cool()
    check("one still falling, 0.6 °C a minute, waits to the limit, three minutes by default",
          waited == 180 and len(clock.slept) == 18, (waited, clock.slept))
    check("with a line at each minute", [line for line in said if " after " in line
                                         and line.startswith("  cooling:")]
          == ["  cooling: cpu 39.4 °C after 60s, waiting for 34 °C, up to 180s",
              "  cooling: cpu 38.8 °C after 120s, waiting for 34 °C, up to 180s"], said)


def test_the_progress_is_told_the_wait_in_numbers() -> None:
    """What the start page shows while a repeat waits (#1295): the sensor, its
    reading, the target, the reading before the set, when the wait began on
    the wall clock and its limit; all of them null once it is over."""
    told: list[dict] = []
    clock = Clock()
    with settled({"cooldown": {"max_c": 34, "sensor": "cpu"}}, Phone(temps=(31.0, 40.0, 38.5,
                                                                             33.0)),
                 clock=clock, notify=lambda **kw: told.append(kw)) as s:
        s.cool()
    check("each poll: the numbers, and the text status reads",
          told[:2] == [{"cooling": "cpu 40.0 °C, waiting for 34", "cooling_sensor": "cpu",
                        "cooling_c": 40.0, "cooling_target_c": 34.0, "cooling_rest_c": 31.0,
                        "cooling_since": WALL, "cooling_limit_s": 180},
                       {"cooling": "cpu 38.5 °C, waiting for 34", "cooling_sensor": "cpu",
                        "cooling_c": 38.5, "cooling_target_c": 34.0, "cooling_rest_c": 31.0,
                        "cooling_since": WALL, "cooling_limit_s": 180}], told)
    check("then every one of them null", told[2:] == [dict.fromkeys(
        stabilize.PROGRESS_FIELDS)] and len(stabilize.PROGRESS_FIELDS) == 7, told)


def test_a_sensor_the_device_lacks_stops_the_set_before_anything_changes() -> None:
    phone = Phone()
    with pytest.raises(RunnerError, match="has no `gpu` sensor: it reports battery, cpu, skin"):
        with settled({"cooldown": {"max_c": 34, "sensor": "gpu"}, "brightness": 128}, phone):
            pass
    check("nothing was switched", not any(q.startswith(("settings put", "cmd"))
                                          for q in phone.asked), phone.asked)


def test_a_wait_that_can_outlast_the_screen_is_said_before_the_set() -> None:
    """On a phone that does not charge over its cable, a wait longer than its
    screen timeout turns the screen off, and a PIN on its lock screen then
    stops the set. The timeout is read once before the set, nothing is
    written, and a timeout under the wait's limit is said with what fixes it."""
    said: list[str] = []
    phone = Phone(temps=(31.0, 36.0, 32.0, 36.0, 32.0), screen="30000\n0\n")
    clock = Clock()
    with settled({"cooldown": True}, phone, said, clock) as s:
        s.cool()
        s.cool()
    warned = [line for line in said if "screen_off_timeout" in line]
    check("a 30 s timeout under the 180 s limit is said, with both fixes",
          len(warned) == 1 and warned[0].startswith(
              f"  [!] cooldown: the screen of {SERIAL} goes off after 30s without a touch "
              f"(`screen_off_timeout`), and a wait may last up to 180s.")
          and "a PIN" in warned[0] and "a screen timeout longer than 180s" in warned[0]
          and "Developer options, Stay awake" in warned[0], said)
    check("read once, before the set, and nothing written",
          phone.asked.count(stabilize.SCREEN_READ) == 1
          and phone.asked.index(stabilize.SCREEN_READ) < phone.asked.index("dumpsys thermalservice", 1)
          and not any(q.startswith(("settings put", "cmd")) for q in phone.asked), phone.asked)
    for section, answer, why in (
            ({"cooldown": True}, "600000\n0\n", "a timeout past the limit"),
            ({"cooldown": {"timeout_s": 25}}, "30000\n0\n", "a limit under the timeout"),
            ({"cooldown": True}, "30000\n2\n", "the screen kept on while on USB"),
            ({"cooldown": True}, "", "a device that says nothing"),
            ({"cooldown": True}, "null\nnull\n", "a timeout never set")):
        said = []
        with settled(section, Phone(temps=(31.0,), screen=answer), said):
            pass
        check(f"{why}: nothing said", not any("screen_off_timeout" in line for line in said), said)
    said = []
    with settled({"cooldown": True}, Phone(temps=(31.0,), refuse="screen_off_timeout"), said):
        pass
    check("a read the device refuses says nothing, and the set goes on",
          not any("screen" in line for line in said), said)
    phone = Phone(temps=(36.0,), screen="30000\n0\n")
    said = []
    with settled({"cooldown": True}, phone, said, rest=False):
        pass
    check("gradle mode with no max_c waits for nothing, so asks nothing of the screen",
          stabilize.SCREEN_READ not in phone.asked
          and not any("screen_off_timeout" in line for line in said), (phone.asked, said))


def test_collect_says_a_wait_can_outlast_the_screen(tmp_path, monkeypatch) -> None:
    phone = Phone(temps=(30.0,), screen="60000\n0\n")
    monkeypatch.setattr(runner, "_run", SettlingAdb(phone))
    monkeypatch.delenv("ANDROID_SERIAL", raising=False)
    Clock().stand_in(monkeypatch)
    said: list[str] = []
    runner.collect(PACKAGE, tmp_path / "traces", 2, section={"cooldown": {"max_c": 34}},
                   name="startup", log=said.append)
    check("a 60 s timeout under the 180 s limit, said once in the set",
          len([line for line in said if "goes off after 60s" in line]) == 1, said)


def test_what_is_changed_is_put_back_in_reverse_whatever_ends_the_set() -> None:
    phone, said = Phone(), []
    section = {"fixed_performance": True, "airplane_mode": True, "brightness": 128}
    with pytest.raises(RuntimeError):
        with settled(section, phone, said):
            changed = [q for q in phone.asked if q.startswith(("settings put", "cmd"))]
            raise RuntimeError("the recording failed")
    check("on the way in: the mode, the radio, the screen",
          changed == ["cmd power set-fixed-performance-mode-enabled true",
                      "cmd connectivity airplane-mode",
                      "cmd connectivity airplane-mode enable",
                      "settings put system screen_brightness_mode 0",
                      "settings put system screen_brightness 128"], changed)
    check("on the way out, in reverse, to what they were",
          phone.asked[-4:] == ["settings put system screen_brightness 39",
                               "settings put system screen_brightness_mode 1",
                               "cmd connectivity airplane-mode disable",
                               "cmd power set-fixed-performance-mode-enabled false"],
          phone.asked[-6:])
    check("each one said", sum(line.startswith("  put back: ") for line in said) == 3, said)
    check("the brightness said with what it was",
          "  screen brightness 128, auto-brightness off (was 39, auto)" in said, said)


def test_a_mode_the_device_takes_and_does_not_honour_is_called_so() -> None:
    said = []
    with settled({"fixed_performance": True}, Phone(), said):
        pass
    check("the limits did not move, and the line says the clock still follows the load",
          any("kept every frequency limit as it was (policy0 403–1742 MHz, policy4 "
              "936–2314 MHz)" in line for line in said), said)
    said = []
    with settled({"fixed_performance": True},
                 Phone(limits_after="policy0 1248000 1248000\npolicy4 1690000 1690000\n"), said):
        pass
    check("limits that moved are said as they now stand",
          "  fixed performance mode on: policy0 1248–1248 MHz, policy4 1690–1690 MHz" in said,
          said)


def test_a_change_the_device_refuses_is_said_and_the_set_goes_on() -> None:
    phone, said = Phone(refuse="airplane-mode enable"), []
    with settled({"airplane_mode": True, "brightness": 64}, phone, said):
        pass
    check("said, and not put back since it never happened",
          any(line.startswith("  [!] airplane mode: the device refused it") for line in said)
          and "cmd connectivity airplane-mode disable" not in phone.asked, said)
    check("the rest still applied and restored",
          "settings put system screen_brightness 64" in phone.asked
          and "  put back: screen brightness" in said, said)


def test_a_radio_already_off_is_left_as_it_was() -> None:
    phone, said = Phone(airplane="enabled"), []
    with settled({"airplane_mode": True}, phone, said):
        pass
    check("not switched, and not switched back",
          "  airplane mode: already on, and left as it is" in said
          and not any("airplane-mode e" in q or "airplane-mode d" in q for q in phone.asked),
          phone.asked)


# --- in collect ----------------------------------------------------------------

class SettlingAdb(FakeAdb):
    """FakeAdb, with a phone behind it for what stabilize asks."""

    def __init__(self, phone: Phone, **kw) -> None:
        super().__init__(**kw)
        self.phone = phone

    def __call__(self, args, stdin=None, timeout=120) -> str:
        text = shell(args)
        if text.startswith(("dumpsys", "settings", "cmd power", "cmd connectivity", "for p in")):
            self.calls.append(list(args))
            self.stdin.append(stdin)
            return self.phone(args, stdin, timeout)
        return super().__call__(args, stdin, timeout)


def test_collect_cools_before_each_repeat_and_puts_the_screen_back(tmp_path, monkeypatch) -> None:
    phone = Phone(temps=(30.0, 30.0, 36.0, 33.0, 30.0))
    adb = SettlingAdb(phone)
    monkeypatch.setattr(runner, "_run", adb)
    monkeypatch.delenv("ANDROID_SERIAL", raising=False)
    clock = Clock()
    clock.stand_in(monkeypatch)
    said: list[str] = []
    runner.collect(PACKAGE, tmp_path / "traces", 3,
                   section={"cooldown": {"max_c": 34}, "brightness": 100},
                   name="startup", log=said.append)
    asked = phone.asked
    check("the screen set before the first repeat, and back after the last",
          asked.index("settings put system screen_brightness 100") < asked.index(
              "dumpsys thermalservice", 2)
          and asked[-2:] == ["settings put system screen_brightness 39",
                             "settings put system screen_brightness_mode 1"], asked)
    kinds = [shell(c) for c in adb.calls]
    stops = [i for i, k in enumerate(kinds) if "am force-stop" in k]
    # The app is stopped before the wait, not after it (#611); the screen is
    # read after the wait, which can outlast it (screen.py); and the app's
    # process is looked for once more right before the recording.
    after = [kinds[i + 1:kinds.index(f"rm -f {runner.DEVICE_TRACE}", i)]
             for i in stops]
    check("each repeat: the stop, then the readings, the screen and a last look",
          len(stops) == 3 and all(
              set(a[:-2]) == {"dumpsys thermalservice"}
              and a[-2:] == [screen.READ, f"pidof {PACKAGE} || true"] for a in after),
          after)
    check("the warm one waited", clock.slept == [10] and "  cooled to 33.0 °C in 10s" in said,
          (clock.slept, said))
    check("and the set says the app is stopped before each wait",
          sum("the app is stopped before each wait" in s for s in said) == 1, said)


def test_an_app_a_job_restarted_during_the_wait_is_stopped_again(tmp_path, monkeypatch) -> None:
    """The case that made the order (#611): a job the app schedules is due
    after the wait, and starts the process again while the device cools. The
    look before the recording finds it, and the line names the wait."""
    phone = Phone(temps=(30.0, 30.0, 36.0, 33.0))
    adb = SettlingAdb(phone, script={"look": ["", "4242\n"]})
    monkeypatch.setattr(runner, "_run", adb)
    monkeypatch.delenv("ANDROID_SERIAL", raising=False)
    Clock().stand_in(monkeypatch)
    said: list[str] = []
    results = runner.collect(PACKAGE, tmp_path / "traces", 2,
                             section={"cooldown": {"max_c": 34}},
                             name="startup", log=said.append)
    kinds = [shell(c) for c in adb.calls]
    stops = [i for i, k in enumerate(kinds) if "am force-stop" in k]
    check("three stops: one a repeat, and one more for the app the wait found running",
          len(stops) == 3 and kinds[stops[2] - 1] == f"pidof {PACKAGE} || true", kinds)
    check("the line under the second repeat names the wait",
          f"      {PACKAGE} was running again after the 10s cooling wait (pid 4242), and "
          f"was stopped again before the recording" in said, said)
    check("and the repeat is a cold one", not any(r.get("not_cold") for r in results), results)


def test_a_collect_that_fails_still_puts_the_device_back(tmp_path, monkeypatch) -> None:
    phone = Phone()
    adb = SettlingAdb(phone, fail="pull")
    monkeypatch.setattr(runner, "_run", adb)
    monkeypatch.delenv("ANDROID_SERIAL", raising=False)
    with pytest.raises(RunnerError, match="pull refused"):
        runner.collect(PACKAGE, tmp_path / "traces", 2, section={"airplane_mode": True},
                       name="startup", log=lambda m: None)
    check("the radio came back on", phone.asked[-1] == "cmd connectivity airplane-mode disable"
          and phone.airplane == "disabled", phone.asked)


def test_a_typo_stops_collect_before_the_device_is_asked(tmp_path, monkeypatch) -> None:
    adb = SettlingAdb(Phone())
    monkeypatch.setattr(runner, "_run", adb)
    with pytest.raises(RunnerError, match="runner.cooldown.max_c"):
        runner.collect(PACKAGE, tmp_path / "traces", 2, section={"cooldown": {"max_c": "hot"}},
                       name="startup", log=lambda m: None)
    check("not even adb devices", adb.calls == [], adb.calls)


def test_status_says_a_collect_is_cooling_between_repeats() -> None:
    from echolot import state
    told: list[dict] = []
    phone, clock = Phone(temps=(31.0, 40.0, 33.0)), Clock()
    with stabilize.Settled({"cooldown": {"max_c": 34, "sensor": "cpu"}}, SERIAL, run=phone,
                           notify=lambda **kw: told.append(kw), sleep=clock.sleep,
                           clock=clock) as s:
        s.cool()
    check("the progress is told what the wait waits for, then that it is over",
          [t["cooling"] for t in told] == ["cpu 40.0 °C, waiting for 34", None], told)
    line = state.collect_line({"collect": {"status": "running", "scenario": "startup",
                                           "iterations": 8, "done": 2, "started": None,
                                           "cooling": told[0]["cooling"]}})
    check("and status says so", "2/8 iterations, cooling: cpu 40.0 °C, waiting for 34" in line,
          line)


def test_status_says_how_long_the_wait_has_run_and_its_limit(monkeypatch) -> None:
    """From the progress file's `cooling_since` and `cooling_limit_s`; a file
    an older collect wrote, with the words alone, reads as it did."""
    from echolot import state
    monkeypatch.setattr(state, "time", SimpleNamespace(time=lambda: WALL + 100))
    running = {"status": "running", "scenario": "startup", "iterations": 8, "done": 2,
               "started": None, "cooling": "cpu 40.0 °C, waiting for 34"}
    line = state.collect_line({"collect": {**running, "cooling_since": WALL,
                                           "cooling_limit_s": 180}})
    check("the time waited and the limit",
          "2/8 iterations, cooling: cpu 40.0 °C, waiting for 34, for 1:40 of up to 3:00, "
          "started never" in line, line)
    line = state.collect_line({"collect": {**running, "cooling_since": WALL}})
    check("a limit not said is left out", "waiting for 34, for 1:40, started" in line, line)
    line = state.collect_line({"collect": running})
    check("an older file: the words alone", "waiting for 34, started" in line, line)


def test_status_says_the_stage_the_repeat_is_in() -> None:
    from echolot import state
    running = {"status": "running", "scenario": "startup", "iterations": 8, "done": 2,
               "started": None}
    line = state.collect_line({"collect": {**running, "stage": runner.RECORD}})
    check("in the start page's words", "2/8 iterations, now recording, started" in line, line)
    line = state.collect_line({"collect": {**running, "stage": "dancing"}})
    check("a stage it does not know: nothing", "2/8 iterations, started" in line, line)


def test_gradle_mode_cools_once_before_the_task_and_hands_it_the_device(tmp_path,
                                                                        monkeypatch) -> None:
    """The macrobenchmark runs its repeats back to back, so the wait comes
    before the task; the device is picked first, since it has to be known to
    be held still, and gradle gets the same one."""
    from tests.test_collect_fake_adb import WRITES_TWO, wrapper
    root = tmp_path / "app"
    wrapper(root, WRITES_TWO)
    phone = Phone(temps=(30.0, 37.0, 33.0))
    adb = SettlingAdb(phone)
    monkeypatch.setattr(runner, "_run", adb)
    monkeypatch.delenv("ANDROID_SERIAL", raising=False)
    clock = Clock()
    clock.stand_in(monkeypatch)
    said: list[str] = []
    results = runner.collect(PACKAGE, tmp_path / "traces", 5, name="startup", log=said.append,
                             section={"mode": "gradle", "gradle": "./fake-gradlew",
                                      "gradle_task": ":benchmark:connectedBenchmarkAndroidTest",
                                      "project_root": str(root),
                                      "cooldown": {"max_c": 34, "sensor": "cpu"}})
    check("both traces collected", len(results) == 2, results)
    check("the device picked first, and handed to gradle",
          shell(adb.calls[0]) == "adb devices"
          and (root / "serial.txt").read_text() == SERIAL, adb.calls[:2])
    check("one wait, before the task, and said to be the only one",
          clock.slept == [10]
          and "  cooldown: before the task only; the macrobenchmark runs its repeats back "
              "to back" in said, (clock.slept, said))


def _gradle(tmp_path, monkeypatch, phone: Phone, cooldown) -> tuple[Clock, list[str]]:
    from tests.test_collect_fake_adb import WRITES_TWO, wrapper
    root = tmp_path / "app"
    wrapper(root, WRITES_TWO)
    monkeypatch.setattr(runner, "_run", SettlingAdb(phone))
    monkeypatch.delenv("ANDROID_SERIAL", raising=False)
    clock = Clock()
    clock.stand_in(monkeypatch)
    said: list[str] = []
    runner.collect(PACKAGE, tmp_path / "traces", 5, name="startup", log=said.append,
                   section={"mode": "gradle", "gradle": "./fake-gradlew",
                            "gradle_task": ":benchmark:connectedBenchmarkAndroidTest",
                            "project_root": str(root), "cooldown": cooldown})
    return clock, said


def test_gradle_mode_waits_for_max_c_alone(tmp_path, monkeypatch) -> None:
    """Gradle mode waits once, right after the reading before the set: that
    reading + 2 °C would be met every time, so there `max_c` is the target,
    and `true` waits for nothing, and says so (#1300)."""
    clock, said = _gradle(tmp_path, monkeypatch, Phone(temps=(36.0, 36.0, 33.0)),
                          {"max_c": 34, "sensor": "cpu"})
    check("a phone hot before the task waits for max_c", clock.slept == [10]
          and "  cooled to 33.0 °C in 10s" in said, (clock.slept, said))
    clock, said = _gradle(tmp_path / "2", monkeypatch, Phone(temps=(36.0,)), True)
    check("true, with no max_c: no wait, and the line says why", clock.slept == []
          and any("in gradle mode only `max_c` gives a wait" in line for line in said),
          (clock.slept, said))


def test_a_knob_the_device_cannot_read_is_skipped_and_an_interrupt_puts_back_the_rest() -> None:
    phone, said = Phone(refuse="cmd connectivity airplane-mode"), []
    with settled({"airplane_mode": True, "brightness": 64}, phone, said):
        pass
    check("an Android without the command: said, and the screen still held",
          any(line.startswith("  [!] airplane mode: ") for line in said)
          and "settings put system screen_brightness 64" in phone.asked, said)

    class Interrupted(Phone):
        def __call__(self, args, stdin=None, timeout=120):
            if shell(args) == "cmd connectivity airplane-mode":
                raise KeyboardInterrupt
            return super().__call__(args, stdin, timeout)

    phone = Interrupted()
    with pytest.raises(KeyboardInterrupt):
        with settled({"fixed_performance": True, "airplane_mode": True}, phone):
            pass
    check("what was switched before the interrupt is switched back",
          phone.asked[-1] == "cmd power set-fixed-performance-mode-enabled false", phone.asked)


# --- what the report is told about the cooling (#522) -------------------------

def test_collect_keeps_the_cooldown_and_each_repeats_temperature_beside_the_set(
        tmp_path, monkeypatch) -> None:
    phone = Phone(temps=(30.0, 30.0, 36.0, 33.0, 30.0))
    monkeypatch.setattr(runner, "_run", SettlingAdb(phone))
    monkeypatch.delenv("ANDROID_SERIAL", raising=False)
    Clock().stand_in(monkeypatch)
    out = tmp_path / "traces"
    runner.collect(PACKAGE, out, 3, section={"cooldown": {"max_c": 34}},
                   name="startup", log=lambda m: None)
    got = [runner.cooldown_record(out / f"startup_iter{i:03d}.perfetto-trace")
           for i in range(3)]
    check("each repeat: on, its limit and sensor, and how warm it was before",
          got == [{"on": True, "max_c": 34.0, "sensor": "cpu", "before_c": t}
                  for t in (30.0, 33.0, 30.0)], got)

    monkeypatch.setattr(runner, "_run", FakeAdb())
    runner.collect(PACKAGE, out, 1, section={}, name="startup", log=lambda m: None)
    check("a set recorded without it says so",
          runner.cooldown_record(out / "startup_iter000.perfetto-trace") == {"on": False})
    aside = [d for d in out.iterdir() if d.is_dir()]
    check("the record of the set before moved aside with its traces",
          len(aside) == 1 and runner.cooldown_record(
              aside[0] / "startup_iter002.perfetto-trace")["before_c"] == 30.0, aside)
    check("a trace with no record beside it gets none",
          runner.cooldown_record(tmp_path / "startup_iter000.perfetto-trace") is None)
    from echolot import recording
    older = tmp_path / "older_iter000.perfetto-trace"
    recording.write(older, {"runner": "launch", "reset_policy": "force-stop"})
    check("nor does one whose account was written before the cooldown was kept",
          runner.cooldown_record(older) is None)


def _throttled(cooldown) -> str:
    from echolot import render
    env = {"thermal": {"max_celsius": 83.0, "throttled": True,
                       "throttle_device": "thermal-cpufreq-1", "throttled_runs": "4/4"}}
    if cooldown is not None:
        env["cooldown"] = cooldown
    return "\n".join(render._environment_lines(env))


def test_the_throttle_warning_follows_how_the_set_was_cooled() -> None:
    from echolot import report
    merged = report._merge_cooldown(
        [{"on": True, "max_c": 38, "sensor": "cpu", "before_c": b} for b in (34.2, 35.0)])
    text = _throttled(merged)
    check("cooled and throttled anyway: the scenario heats the device",
          "though `runner.cooldown` was on: cpu at or below 38 °C before each repeat, "
          "35 °C at most" in text and "heats this device" in text
          and "Let it cool" not in text, text)
    text = _throttled(report._merge_cooldown([{"on": False}, {"on": False}]))
    check("recorded without it: the setting is named",
          "recorded without `runner.cooldown`: set it" in text and "Let it cool" not in text, text)
    text = _throttled(None)
    check("unknown: cool and record again, with the setting that does it",
          "Let it cool and record again" in text and "`runner.cooldown`" in text, text)
    check("a set that mixes the two, or lacks a record, is unknown",
          report._merge_cooldown([{"on": False}, {"on": True, "max_c": 38}]) is None
          and report._merge_cooldown([{"on": False}, None]) is None)


def test_a_collect_that_waits_writes_the_wait_to_its_progress_file(tmp_path, monkeypatch) -> None:
    """The fields reach `.echolot/log/collect.json` as `collect` writes it,
    for the start page to read while the repeat waits (#1300, #1295)."""
    from echolot import files
    phone = Phone(temps=(30.0, 30.0, 36.0, 33.0, 30.0))
    monkeypatch.setattr(runner, "_run", SettlingAdb(phone))
    monkeypatch.delenv("ANDROID_SERIAL", raising=False)
    Clock().stand_in(monkeypatch)
    path = tmp_path / "collect.json"
    progress = runner.Progress(path)
    during: list[dict] = []

    def tell(**fields) -> None:
        progress.update(**fields)
        if fields.get("cooling_c") is not None:
            during.append(dict(files.read_collect(path)))

    runner.collect(PACKAGE, tmp_path / "traces", 3, section={"cooldown": True},
                   name="startup", log=lambda m: None, progress=tell)
    check("while it waited, the file held the wait",
          len(during) == 2 and during[1]["cooling_c"] == 33.0 and {k: during[0][k] for k in stabilize.PROGRESS_FIELDS}
          == {"cooling": "cpu 36.0 °C, waiting for 32", "cooling_sensor": "cpu",
              "cooling_c": 36.0, "cooling_target_c": 32.0, "cooling_rest_c": 30.0,
              "cooling_since": WALL, "cooling_limit_s": 180}, during)
    after = files.read_collect(path)
    check("and after the set, every one null", all(after[k] is None
                                                   for k in stabilize.PROGRESS_FIELDS), after)
