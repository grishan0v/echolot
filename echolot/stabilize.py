"""The device's state around a set of repeats: cooled before each one, and
held still while they run.

A duration is the work done over the speed it was done at, and a phone does
not keep its speed for long. Eight launches recorded back to back on an
SM-A515F ran at a clock that fell repeat by repeat, from 2066 to 1915 MHz, and
five of them began with the kernel still throttling the big cluster after the
start before. Waiting before each one for the `cpu` sensor to read 34 °C held
the next eight at 2032 to 2049 MHz, none of them starting throttled. `compare`
says afterwards that two rounds ran at different clocks (`environment`); this
is the part that keeps a set from drifting in the first place. Four keys under
`runner:`, each off unless set:

    cooldown           before each repeat, wait until a sensor reads at or
                       below its target: `max_c`, or the phone's own reading
                       before the set + 2 °C when that is higher
    fixed_performance  the platform's fixed performance mode, where the
                       device's power HAL has one
    airplane_mode      no radio while the set runs
    brightness         the screen at one level, auto-brightness off

Whatever is changed is put back when the set ends, whatever ended it: a
phone is somebody's phone between sets. A change the device refuses is said
and the set goes on, since a repeat recorded on a device in its usual state
is still a repeat; a sensor the device does not have stops the set before
anything is touched, since waiting on nothing would wait forever.

Every call goes through the `run` the runner hands in — its single door to
adb, the one the tests replace.
"""

from __future__ import annotations

import re
import time
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from .config import FLAG, SHAPES, INTEGER, key
from .runner import RunnerError

# What `cooldown.sensor` may name. `battery` is read from `dumpsys battery`,
# which every Android has. The rest are the types of the thermal HAL, which
# `dumpsys thermalservice` lists from Android 10 on: on the SM-A515F, `AP`
# (the CPU), `BAT`, `SKIN` and a `USB` that reads 0.0. Left out, the sensor
# is `cpu` where the HAL has one and `battery` otherwise: the battery follows
# the cores by minutes, and charging holds it up (#1300).
SENSORS = {"battery": None, "cpu": 0, "gpu": 1, "skin": 3}
_HAL_NAMES = {0: "cpu", 1: "gpu", 2: "battery", 3: "skin", 4: "usb_port",
              5: "power_amplifier", 9: "npu"}
# How often a cooling device is asked again. Ten seconds is a fraction of a
# degree on a phone at rest, and an adb call is cheap next to it.
POLL_S = 10
# How long a repeat may wait, unless `timeout_s` says. On the SM-A515F, waits
# for its `cpu` sensor to read 34 °C took 91 to 203 s a repeat (#135); a
# limit of 600 s let a phone that never got there wait ten minutes before
# every repeat, and with the wait below ending sooner, three minutes is past
# what a falling reading needs (#1300).
TIMEOUT_S = 180
# The target over the phone's own reading before the set. A `max_c` under
# where the phone rests is never reached, and every wait ran to its limit
# (#1300); a repeat that starts within 2 °C of where the set's first one
# started is the same phone again, which is what the wait is for.
REST_MARGIN_C = 2.0
# A wait that no longer pays: the reading fell less than LEVEL_C over the
# last LEVEL_S. The phone is as cool as it gets with its screen on, and
# waiting on records nothing different, only later.
LEVEL_S = 60
LEVEL_C = 0.3
# A line every this long while a wait lasts, so a terminal that shows nothing
# for minutes is not read as a hang.
SAY_EVERY_S = 60
_KEYS = ("max_c", "sensor", "timeout_s")
# How long the screen stays on without a touch, in ms, and whether it stays
# on while the phone is on a cable (a mask of the cables, 0 for none): read
# in one call before the set, and nothing is written. A wait longer than the
# timeout turns the screen off, and a lock screen with a PIN then stops the
# set at the next repeat (screen.py).
SCREEN_READ = ("settings get system screen_off_timeout; "
               "settings get global stay_on_while_plugged_in")
# What the progress file is told while a repeat waits, and told null when it
# is over: `cooling`, the line `status` prints, and the wait in numbers for
# the start page (#1295). Their names are read there; keep them.
PROGRESS_FIELDS = ("cooling", "cooling_sensor", "cooling_c", "cooling_target_c",
                   "cooling_rest_c", "cooling_since", "cooling_limit_s")


# The keys of `runner:` read here: `cooldown_of` and `knobs_of` below.
COOLDOWN = key("runner", "cooldown", SHAPES, None,
               "Wait before each repeat for the phone to cool: true, false, or a "
               "block with max_c, sensor and timeout_s.")
FIXED_PERFORMANCE = key("runner", "fixed_performance", FLAG, False,
                        "Hold the device in fixed performance mode for the set.")
AIRPLANE_MODE = key("runner", "airplane_mode", FLAG, False,
                    "Hold the device in airplane mode for the set.")
BRIGHTNESS = key("runner", "brightness", INTEGER, None,
                 "Hold the screen at this level, 0 to 255, for the set.")


@dataclass(frozen=True)
class Cooldown:
    """`runner.cooldown` as written. `max_c` None is no temperature of the
    config's own: the target is the phone's reading before the set + 2 °C.
    `sensor` None is the one the phone has (`Settled._begin`)."""
    max_c: float | None = None
    sensor: str | None = None
    timeout_s: int = TIMEOUT_S


def cooldown_of(section: dict[str, Any]) -> Cooldown | None:
    """`runner.cooldown`, or None when it is off: absent, or `false`."""
    value = COOLDOWN.read(section)
    if value is None or value is False:
        return None
    if value is True:
        return Cooldown()
    if not isinstance(value, dict):
        raise RunnerError(
            f"runner.cooldown: {value!r} is not a setting. It is `true`, which waits "
            f"for the phone's own reading before the set + 2 °C, or a mapping: "
            f"`max_c: 34` under it, the temperature each repeat waits for at least, "
            f"`sensor:`, one of {', '.join(SENSORS)} (cpu where the phone has one, "
            f"battery otherwise, when left out), and `timeout_s:`, {TIMEOUT_S} when "
            f"left out")
    unknown = [k for k in value if k not in _KEYS]
    if unknown:
        raise RunnerError(
            f"runner.cooldown: no key {', '.join(repr(k) for k in unknown)}. "
            f"It takes {', '.join(_KEYS)}")
    max_c = value.get("max_c")
    if max_c is not None and (isinstance(max_c, bool) or not isinstance(max_c, (int, float))
                              or not 0 < max_c < 100):
        raise RunnerError(
            f"runner.cooldown.max_c: {max_c!r} is not a temperature. Degrees "
            f"Celsius in digits: the sensor reading each repeat waits for")
    sensor = value.get("sensor")
    if sensor is not None and sensor not in SENSORS:
        raise RunnerError(
            f"runner.cooldown.sensor: {sensor!r} is not one of "
            f"{', '.join(SENSORS)}")
    timeout = value.get("timeout_s", TIMEOUT_S)
    if isinstance(timeout, bool) or not isinstance(timeout, (int, float)) or timeout < 1:
        raise RunnerError(
            f"runner.cooldown.timeout_s: {timeout!r} is not a number of "
            f"seconds. The unit is in the name; the value is digits alone")
    return Cooldown(None if max_c is None else float(max_c), sensor, int(timeout))


def knobs_of(section: dict[str, Any]) -> dict[str, Any]:
    """The state to hold the device in, from the runner section: only what
    is set, each refused in a sentence when it cannot be meant."""
    knobs: dict[str, Any] = {}
    for switch in (FIXED_PERFORMANCE, AIRPLANE_MODE):
        value = switch.read(section)
        if value is None or value is False:
            continue
        if value is not True:
            raise RunnerError(f"{switch.dotted}: {value!r} is not true or false")
        knobs[switch.name] = True
    level = BRIGHTNESS.read(section)
    if level is not None:
        if isinstance(level, bool) or not isinstance(level, int) or not 0 <= level <= 255:
            raise RunnerError(
                f"runner.brightness: {level!r} is not a screen level. A whole "
                f"number from 0 to 255, as `settings put system "
                f"screen_brightness` takes it")
        knobs["brightness"] = level
    return knobs


def wanted(section: dict[str, Any]) -> bool:
    """Whether the section asks for anything here at all."""
    return cooldown_of(section) is not None or bool(knobs_of(section))


# --- reading the device ------------------------------------------------------

_BATTERY = re.compile(r"^\s*temperature:\s*(-?\d+)\s*$", re.MULTILINE)
_TEMPERATURE = re.compile(
    r"Temperature\{mValue=(?P<value>-?[\d.]+), mType=(?P<type>-?\d+), "
    r"mName=(?P<name>[^,}]*)")


def battery_c(text: str) -> float | None:
    """The battery's temperature from `dumpsys battery`, which gives tenths
    of a degree: `temperature: 273` is 27.3 °C."""
    m = _BATTERY.search(text)
    return int(m.group(1)) / 10 if m else None


def hal_temperatures(text: str) -> list[tuple[int, str, float]]:
    """(type, name, °C) for each sensor `dumpsys thermalservice` lists under
    "Current temperatures from HAL:", else under "Cached temperatures:".

    A reading of exactly 0.0 is a sensor with nothing to say — the A51's
    `USB` reads it at rest — and is left out.
    """
    for heading in ("Current temperatures from HAL:", "Cached temperatures:"):
        at = text.find(heading)
        if at < 0:
            continue
        block = []
        for line in text[at + len(heading):].splitlines()[1:]:
            if line and not line[0].isspace():
                break
            m = _TEMPERATURE.search(line)
            if m and float(m.group("value")) != 0.0:
                block.append((int(m.group("type")), m.group("name"), float(m.group("value"))))
        if block:
            return block
    return []


def cpufreq_limits(run: Callable[..., str], device: str) -> dict[str, tuple[int, int]]:
    """Each cpufreq policy's (min, max) in kHz, as the kernel holds them."""
    out = run(["adb", "-s", device, "shell",
               "for p in /sys/devices/system/cpu/cpufreq/policy*; do "
               "echo $(basename $p) $(cat $p/scaling_min_freq) $(cat $p/scaling_max_freq); "
               "done"])
    limits = {}
    for line in out.splitlines():
        parts = line.split()
        if len(parts) == 3 and parts[1].isdigit() and parts[2].isdigit():
            limits[parts[0]] = (int(parts[1]), int(parts[2]))
    return limits


def _mhz(limits: dict[str, tuple[int, int]]) -> str:
    return ", ".join(f"{p} {lo // 1000}–{hi // 1000} MHz" for p, (lo, hi) in sorted(limits.items()))


# --- around a set --------------------------------------------------------------

class Settled:
    """The device held in the state the section asks for, for one set.

    `with` applies what the section asks and puts it back on the way out;
    `cool()` goes before each repeat. `notify` is told what a wait is waiting
    for (`PROGRESS_FIELDS`), and then that it is over, for the progress file
    `status` and the start page read: a collect that sits two minutes between
    repeats is cooling, not stuck. `sleep`, `clock` and `wall` are the test's
    to replace.

    `rest` is whether the target follows the phone's own reading before the
    set. Gradle mode waits once, right after that reading, where the reading
    + 2 °C would be met every time: there `max_c` alone is the target.
    """

    def __init__(self, section: dict[str, Any], device: str, *,
                 run: Callable[..., str], log: Callable[[str], None] = print,
                 notify: Callable[..., None] | None = None,
                 sleep: Callable[[float], None] | None = None,
                 clock: Callable[[], float] | None = None,
                 wall: Callable[[], float] | None = None,
                 rest: bool = True) -> None:
        self.cooldown = cooldown_of(section)
        self.rest = rest
        # The sensor read, `cooldown.sensor` or the one the phone has; the
        # reading before the set; and the temperature each repeat waits for
        # (None: none, in gradle mode without `max_c`). Set by `_begin`.
        self.sensor: str | None = None
        self.rest_c: float | None = None
        self.target_c: float | None = None
        # The sensor's last reading before a repeat, in °C, when `cool` read
        # one: what the set's record keeps for the report (#522).
        self.last_c: float | None = None
        self.knobs = knobs_of(section)
        self.device = device
        self.run = run
        self.log = log
        self.notify = notify or (lambda **kw: None)
        # Looked up here rather than bound as defaults, so that a test that
        # replaces this module's `time` is the one a collect it drives waits with.
        self.sleep = sleep or time.sleep
        self.clock = clock or time.monotonic
        self.wall = wall or time.time
        self._undo: list[tuple[str, list[list[str]]]] = []

    def _adb(self, *args: str) -> str:
        return self.run(["adb", "-s", self.device, "shell", *args])

    def read(self) -> float | None:
        """The sensor `cooldown` waits on, in °C, or None when the device
        has no such sensor."""
        sensor = self.sensor or self.cooldown.sensor or "battery"
        if SENSORS[sensor] is None:
            return battery_c(self._adb("dumpsys", "battery"))
        return _hottest(hal_temperatures(self._adb("dumpsys", "thermalservice")), sensor)

    def _begin(self) -> None:
        """The sensor, the phone's reading before the set, and the target.

        Without `sensor` the thermal HAL is read once: its CPU sensor where
        it has one, which is that reading too, and the battery otherwise.
        """
        c = self.cooldown
        if c.sensor is not None:
            self.sensor = c.sensor
            now = self.read()
        else:
            now = _hottest(hal_temperatures(self._adb("dumpsys", "thermalservice")), "cpu")
            self.sensor = "cpu" if now is not None else "battery"
            if now is None:
                now = self.read()
        if now is None:
            raise self._missing()
        self.rest_c = now
        own = round(now + REST_MARGIN_C, 1)
        if not self.rest:
            self.target_c = c.max_c
        else:
            self.target_c = own if c.max_c is None else max(c.max_c, own)

    def _why(self) -> str:
        """Where the target comes from, for the lines that name it."""
        if self.cooldown.max_c is not None and self.target_c == self.cooldown.max_c:
            return "runner.cooldown.max_c"
        return f"{self.rest_c:.1f} °C before the set, + {REST_MARGIN_C:g}"

    def _header(self) -> str:
        c = self.cooldown
        sensor = self.sensor
        if c.sensor is None:
            sensor = ("cpu (the thermal HAL's CPU sensor)" if sensor == "cpu"
                      else "battery (the thermal HAL has no CPU sensor)")
        if self.target_c is None:
            return (f"  cooldown: in gradle mode only `max_c` gives a wait, and none is "
                    f"set: the task starts with {sensor} at {self.rest_c:.1f} °C")
        return (f"  cooldown: {sensor} at or below {self.target_c:g} °C before each "
                f"repeat ({self._why()}), up to {c.timeout_s}s each, sooner once the "
                f"reading stops falling; now {self.rest_c:.1f} °C")

    def _missing(self) -> RunnerError:
        sensor = self.sensor or self.cooldown.sensor or "battery"
        if SENSORS[sensor] is None:
            return RunnerError("runner.cooldown: `dumpsys battery` gave no temperature on "
                               f"{self.device}")
        listed = sorted({_HAL_NAMES.get(k, f"type {k}")
                         for k, _, _ in hal_temperatures(self._adb("dumpsys", "thermalservice"))})
        has = (f"it reports {', '.join(listed)}" if listed
               else "it reports no temperatures at all")
        return RunnerError(
            f"runner.cooldown.sensor: {self.device}'s thermal HAL has no `{sensor}` "
            f"sensor: {has}. `battery` reads from `dumpsys battery`, which "
            f"every device has")

    def __enter__(self) -> Settled:
        if self.cooldown is not None:
            # Read before anything is changed: a sensor that is not there
            # stops the set with the device as it was.
            self._begin()
            self.log(self._header())
            if self.target_c is not None:
                self._screen_outlasted()
        steps: list[tuple[str, Callable[[], None]]] = []
        if self.knobs.get("fixed_performance"):
            steps.append(("fixed performance mode", self._fixed_performance))
        if self.knobs.get("airplane_mode"):
            steps.append(("airplane mode", self._airplane_mode))
        if "brightness" in self.knobs:
            steps.append(("screen brightness", lambda: self._brightness(self.knobs["brightness"])))
        try:
            for what, step in steps:
                # One knob the device will not read or take is that knob's
                # problem: an Android before 11 has no `cmd connectivity
                # airplane-mode`, and the screen can still be held.
                try:
                    step()
                except RunnerError as e:
                    self.log(f"  [!] {what}: {e.gist or e}; the set runs without it")
        except BaseException:
            # Out of `__enter__` the `with` never reaches `__exit__`, so what
            # was changed before an interrupt is put back here.
            self.__exit__(None, None, None)
            raise
        return self

    def _screen_outlasted(self) -> None:
        """A line when a wait can outlast the screen: its timeout shorter than
        the wait's limit, and Stay awake off. One read, nothing changed; a
        device that does not say either is said nothing of."""
        try:
            lines = self._adb(SCREEN_READ).split()
        except RunnerError:
            return
        if len(lines) != 2 or not lines[0].isdigit():
            return
        off_s, limit = int(lines[0]) / 1000, self.cooldown.timeout_s
        if off_s >= limit or (lines[1].isdigit() and int(lines[1]) > 0):
            return
        self.log(f"  [!] cooldown: the screen of {self.device} goes off after {off_s:g}s "
                 f"without a touch (`screen_off_timeout`), and a wait may last up to "
                 f"{limit}s. Behind a lock screen with a PIN, a pattern or a password, "
                 f"a screen that went off stops the set: collect cannot unlock it. Set "
                 f"a screen timeout longer than {limit}s (Settings, Display, Screen "
                 f"timeout), or keep the screen on while the phone charges (Developer "
                 f"options, Stay awake)")

    def _change(self, what: str, apply: list[list[str]], undo: list[list[str]]) -> bool:
        """Run `apply`; on success remember `undo` for the way out."""
        try:
            for args in apply:
                self._adb(*args)
        except RunnerError as e:
            self.log(f"  [!] {what}: the device refused it ({e.gist or e}); the set "
                     f"runs without it")
            return False
        self._undo.append((what, undo))
        return True

    def _fixed_performance(self) -> None:
        # The mode cannot be read back, so what it did is read off the
        # cpufreq limits instead. On the SM-A515F the command succeeds and
        # moves none of them: its power HAL has no such mode, and saying
        # "on" there would be saying something that is not so.
        before = cpufreq_limits(self.run, self.device)
        if not self._change("fixed performance mode",
                            [["cmd", "power", "set-fixed-performance-mode-enabled", "true"]],
                            [["cmd", "power", "set-fixed-performance-mode-enabled", "false"]]):
            return
        after = cpufreq_limits(self.run, self.device)
        if before and after == before:
            self.log(f"  [!] fixed performance mode: the device took it and kept every "
                     f"frequency limit as it was ({_mhz(after)}): its power HAL does not "
                     f"implement the mode, so the clock still follows the load")
        else:
            self.log(f"  fixed performance mode on: {_mhz(after) or 'limits not readable'}")

    def _airplane_mode(self) -> None:
        state = self._adb("cmd", "connectivity", "airplane-mode").strip()
        if state == "enabled":
            self.log("  airplane mode: already on, and left as it is")
            return
        if self._change("airplane mode", [["cmd", "connectivity", "airplane-mode", "enable"]],
                        [["cmd", "connectivity", "airplane-mode", "disable"]]):
            self.log("  airplane mode on")

    def _brightness(self, level: int) -> None:
        mode = self._adb("settings", "get", "system", "screen_brightness_mode").strip()
        value = self._adb("settings", "get", "system", "screen_brightness").strip()
        undo = [["settings", "put", "system", "screen_brightness", value]] if value.isdigit() else []
        if mode in ("0", "1"):
            undo.append(["settings", "put", "system", "screen_brightness_mode", mode])
        if self._change("screen brightness",
                        [["settings", "put", "system", "screen_brightness_mode", "0"],
                         ["settings", "put", "system", "screen_brightness", str(level)]],
                        undo):
            self.log(f"  screen brightness {level}, auto-brightness off (was "
                     f"{value}{', auto' if mode == '1' else ''})")

    def __exit__(self, *exc) -> bool:
        for what, undo in reversed(self._undo):
            try:
                for args in undo:
                    self._adb(*args)
                self.log(f"  put back: {what}")
            except RunnerError as e:
                self.log(f"  [!] could not put back {what}: {e.gist or e}")
        self._undo.clear()
        return False

    def cool(self) -> float:
        """Wait until the sensor reads at or below the target, and return how
        long that took. It ends sooner when the reading stops falling (less
        than LEVEL_C over the last LEVEL_S): the phone is as cool as it gets
        as it is. A device still above it at `timeout_s` is recorded as it
        is, and the line says so: the report then shows how hot it ran, and
        a set is not lost to a warm room."""
        if self.cooldown is None:
            return 0.0
        if self.sensor is None:
            self._begin()
        sensor, target, limit = self.sensor, self.target_c, self.cooldown.timeout_s
        now = self.read()
        self.last_c = now
        if target is None or now is None or now <= target:
            return 0.0
        self.log(f"  cooling: {sensor} {now:.1f} °C, waiting for {target:g} °C "
                 f"({self._why()}), up to {limit}s, then it records anyway")
        started, since = self.clock(), self.wall()
        # Every reading of this wait, (seconds into it, °C).
        seen = [(0.0, now)]
        said = 0.0
        try:
            while True:
                waited = self.clock() - started
                self.notify(cooling=f"{sensor} {now:.1f} °C, waiting for {target:g}",
                            cooling_sensor=sensor, cooling_c=now, cooling_target_c=target,
                            cooling_rest_c=self.rest_c, cooling_since=since,
                            cooling_limit_s=limit)
                if waited >= limit:
                    self.log(f"  [!] still {now:.1f} °C after {waited:.0f}s, the limit; "
                             f"recording anyway, and the report says how hot it ran")
                    return waited
                fell = _fell(seen, waited)
                if fell is not None and fell < LEVEL_C:
                    self.log(f"  [!] {sensor} {now:.1f} °C after {waited:.0f}s, {fell:.1f} °C "
                             f"cooler than {LEVEL_S}s before: it is not getting cooler with "
                             f"the phone as it is, so the repeat is recorded at "
                             f"{now:.1f} °C, and the report says how hot it ran")
                    return waited
                if waited - said >= SAY_EVERY_S:
                    said = waited
                    self.log(f"  cooling: {sensor} {now:.1f} °C after {waited:.0f}s, waiting "
                             f"for {target:g} °C, up to {limit}s")
                self.sleep(min(POLL_S, limit - waited))
                now = self.read()
                self.last_c = now
                if now is None:
                    waited = self.clock() - started
                    self.log(f"  [!] {sensor} gave no reading after {waited:.0f}s; "
                             f"recording as the phone is")
                    return waited
                seen.append((self.clock() - started, now))
                if now <= target:
                    break
        finally:
            self.notify(**dict.fromkeys(PROGRESS_FIELDS))
        waited = self.clock() - started
        self.log(f"  cooled to {now:.1f} °C in {waited:.0f}s")
        return waited


def _hottest(readings: list[tuple[int, str, float]], sensor: str) -> float | None:
    """The highest of the HAL's readings of `sensor`'s type, or None."""
    temps = [t for kind, _, t in readings if kind == SENSORS[sensor]]
    return max(temps) if temps else None


def _fell(seen: list[tuple[float, float]], waited: float) -> float | None:
    """How far the reading fell over the last LEVEL_S: the reading then, the
    latest taken at least that long ago, less the one now. None before the
    wait is that long."""
    then = [c for t, c in seen if t <= waited - LEVEL_S]
    if not then:
        return None
    return round(then[-1] - seen[-1][1], 2)
