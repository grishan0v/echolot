"""A Compose app's composable names, switched on for a set of cold starts.

`androidx.compose.runtime:runtime-tracing` names every composable call in a
trace, and the `composables` detector reads those names. They reach a trace
only through the app's Perfetto SDK, which is off until something switches
it on. A macrobenchmark does it with `perfettoSdkTracing.enable=true`;
`runner.compose_names` does it over adb, the way #363's spike found works on
an SM-A515F (Android 13):

1. ask the app which version of `tracing-perfetto` it carries — the enable
   broadcast without a library answers `result=11` with `requiredVersion`;
2. take that version's `tracing-perfetto-binary` for the device's ABI, from
   Gradle's cache or Google's Maven, and push it into the app's own media
   directory, which the app may read and adb may write;
3. switch cold-start tracing on with the library's path, `persistent` so that
   it holds across the `force-stop` before every repeat.

A set with `reset_policy: none` stops nothing: its scenario finds the app on
the screen it was left on. If the app is running, the SDK is switched on in
that process (`ENABLE_TRACING`, as Macrobenchmark does for a process that is
alive) and nothing stops it; only an app that was not running gets the
cold-start switch, and is stopped again after it, as it was found.

After the set it is switched off again and the library removed, as
`runner.cooldown`'s keys put the device back. A running process keeps its SDK
until it ends: no broadcast switches it off, and nothing switches it on at the
app's next start. It costs the start: on that
device the app's `StartupTracingInitializer` took 54–87 ms to load the
library, and the start 67 ms more on the median. So a round with names
compares only with another round with names, and the report says which it
was (`environment.compose_names`).

From Compose 1.13 `runtime-tracing` no longer writes through `tracing-perfetto`
but through Tracing 2.0 (`androidx.tracing:tracing-wire`), into a trace the
app keeps itself (#1385). Such an app has no `TracingReceiver`, and the first
broadcast goes unanswered. Its `ConnectedProfilerTracingReceiver` takes three
actions from the shell, which holds the `DUMP` permission it asks for:

1. `START` clears the app's trace files no process holds open and switches
   tracing on, both in the process that runs and, through a component's
   enabled state that PackageManager keeps, in every process after it. So
   it holds across the `force-stop` before every repeat, with nothing pushed;
2. after each repeat, while the app is still up, `FLUSH_TRACES_GET_PATH`
   writes out what the process holds and copies the app's trace files to
   its media directory. The newest is the repeat's process, and it is
   appended to the repeat's trace. A Perfetto trace is a run of packets,
   so the two are one trace, as Macrobenchmark appends its own;
3. after the set, `START` once more to clear the files the set left in the
   app's own storage, and `STOP`, which switches it off for good.

It loads no native library: on the same device main-thread time over a
50 s scenario was 19.7 s with the names and 20.5 s without.

Every adb call goes through the `run` the runner hands in.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import tempfile
import urllib.error
import urllib.request
import zipfile
from collections.abc import Callable
from pathlib import Path
from typing import Any

from .config import FLAG, key
from .runner import RunnerError, installed

RECEIVER = "androidx.tracing.perfetto.TracingReceiver"
ENABLE = "androidx.tracing.perfetto.action.ENABLE_TRACING_COLD_START"
# The same switch for the process that is running, now; it writes nothing the
# app reads at its next start.
ENABLE_NOW = "androidx.tracing.perfetto.action.ENABLE_TRACING"
DISABLE = "androidx.tracing.perfetto.action.DISABLE_TRACING_COLD_START"
LIBRARY = "libtracing_perfetto.so"
# What the app reads at its start to switch its SDK on, beside the library.
CONFIG = "libtracing_perfetto_startup.properties"
MAVEN = ("https://dl.google.com/android/maven2/androidx/tracing/tracing-perfetto-binary/"
         "{v}/tracing-perfetto-binary-{v}.aar")

# Tracing 2.0's receiver, which runtime-tracing 1.13 and later brings with
# `tracing-wire-android`, and its actions (#1385).
PROFILER = "androidx.tracing.profiler.ConnectedProfilerTracingReceiver"
START = "androidx.tracing.profiler.action.START"
STOP = "androidx.tracing.profiler.action.STOP"
FLUSH = "androidx.tracing.profiler.action.FLUSH_TRACES_GET_PATH"
# What START switches on: a component of the app's that does nothing, and
# whose enabled state is the switch. Its manifest has it disabled.
ENABLED = "androidx.tracing.profiler.ConnectedProfilerTracingEnabledReceiver"
# FLUSH's answers: the files copied, from a driver that started with the
# process or from one the flush itself started, which has nothing before it.
FLUSHED, FLUSHED_LATE = 2, -2

# `am broadcast` prints the receiver's answer as one line; the json inside
# `data="…"` keeps its own escaped quotes, and `extras` may follow it.
_ANSWER = re.compile(r'^Broadcast completed: result=(?P<code>-?\d+)'
                     r'(?:, data="(?P<data>.*?)")?(?:, extras: .*)?\s*$', re.MULTILINE)


# The key of `runner:` read here, by `wanted`.
COMPOSE_NAMES = key("runner", "compose_names", FLAG, False,
                    "Record the names of composables, through the app's own "
                    "tracing receiver.")


def wanted(section: dict[str, Any]) -> bool:
    """`runner.compose_names`, refused in a sentence when it cannot be meant."""
    value = COMPOSE_NAMES.read(section)
    if value is None or value is False:
        return False
    if value is not True:
        raise RunnerError(f"runner.compose_names: {value!r} is not true or false")
    return True


def answer(text: str) -> tuple[int, dict[str, Any]]:
    """The receiver's answer: its result code, and the json it sent with it."""
    m = _ANSWER.search(text)
    if not m:
        raise RunnerError(f"the app's tracing receiver gave no answer: {text.strip()[:200]}")
    data: dict[str, Any] = {}
    if m.group("data"):
        try:
            data = json.loads(m.group("data"))
        except json.JSONDecodeError:
            data = {"message": m.group("data")}
    return int(m.group("code")), data


def flushed(text: str) -> tuple[int, str | None]:
    """FLUSH's answer: its code, and the directory it copied the files to,
    which it sends as the broadcast's data, a path and not json."""
    m = _ANSWER.search(text)
    if not m:
        raise RunnerError(f"the app's tracing receiver gave no answer: {text.strip()[:200]}")
    return int(m.group("code")), (m.group("data") or None)


# A trace file's name as Tracing 2.0 gives it, `perfetto-<time>-<n>`: the
# second its process made it, and a number for two made in the same second.
_FILE = re.compile(r"^perfetto-(?P<at>[\d-]+)-(?P<n>\d+)\.perfetto-trace$")


def _newest(names: list[str]) -> str | None:
    """The file of the process started last, by the time in its name."""
    dated = [(m.group("at"), int(m.group("n")), n) for n in names if (m := _FILE.match(n))]
    return max(dated)[2] if dated else None


def _gradle_cache(version: str) -> Path | None:
    """The AAR from Gradle's own cache, where a project that built once has it."""
    home = Path(os.environ.get("GRADLE_USER_HOME") or Path.home() / ".gradle")
    base = home / "caches/modules-2/files-2.1/androidx.tracing/tracing-perfetto-binary" / version
    found = sorted(base.glob(f"*/tracing-perfetto-binary-{version}.aar"))
    return found[0] if found else None


def _cache_dir() -> Path:
    return Path(os.environ.get("XDG_CACHE_HOME") or Path.home() / ".cache") / "echolot"


def _download(version: str, dest: Path) -> None:
    """The AAR from Google's Maven, checked against the SHA-1 published beside it."""
    url = MAVEN.format(v=version)
    try:
        with urllib.request.urlopen(url, timeout=60) as resp:
            body = resp.read()
        with urllib.request.urlopen(url + ".sha1", timeout=60) as resp:
            want = resp.read().decode().split()[0].strip().lower()
    except (urllib.error.URLError, OSError) as e:
        raise RunnerError(
            f"runner.compose_names: tracing-perfetto-binary {version} could not be "
            f"fetched from {url} ({getattr(e, 'reason', e)}). A project that built "
            f"once has it in Gradle's cache; or put the AAR at {dest}") from None
    got = hashlib.sha1(body).hexdigest()
    if got != want:
        raise RunnerError(
            f"runner.compose_names: {url} arrived with SHA-1 {got}, and Maven says {want}")
    dest.parent.mkdir(parents=True, exist_ok=True)
    tmp = dest.with_suffix(".part")
    tmp.write_bytes(body)
    tmp.replace(dest)


def library(version: str, abi: str, log: Callable[[str], None] = print) -> Path:
    """The app's version of the library, for the device's ABI, as a local file.

    The app checks the library against SHA-256 sums of its own version, so
    nothing but that version's binary will do, and the app says which version
    that is. Gradle's cache first, then echolot's own, then Google's Maven.
    """
    aar = _gradle_cache(version)
    if aar is None:
        aar = _cache_dir() / f"tracing-perfetto-binary-{version}.aar"
        if not aar.exists():
            log(f"  composable names: fetching tracing-perfetto-binary {version}")
            _download(version, aar)
    member = f"jni/{abi}/{LIBRARY}"
    out = _cache_dir() / f"tracing-perfetto-{version}-{abi}" / LIBRARY
    if not out.exists():
        try:
            with zipfile.ZipFile(aar) as z:
                data = z.read(member)
        except KeyError:
            raise RunnerError(
                f"runner.compose_names: tracing-perfetto-binary {version} has no "
                f"library for {abi}") from None
        except zipfile.BadZipFile:
            raise RunnerError(f"runner.compose_names: {aar} is not an AAR") from None
        out.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.NamedTemporaryFile(dir=out.parent, delete=False) as f:
            f.write(data)
        Path(f.name).replace(out)
    return out


# What a code means, for the sentence `collect` stops with.
_REFUSED = {
    0: "nothing answered: the app carries neither `tracing-perfetto`'s `TracingReceiver`, "
       "which `runtime-tracing` before 1.13 writes through, nor Tracing 2.0's "
       "`ConnectedProfilerTracingReceiver`, which 1.13 and later write through",
    12: "the library is another version than the app's `tracing-perfetto`",
    13: "the app refused the library's checksum",
}


class Names:
    """Composable names switched on for one set, and off again after it.

    `stays` is a set that stops nothing between repeats (`reset_policy:
    none`): what it finds running is switched on where it runs, and nothing
    here stops the app.
    """

    def __init__(self, package: str, device: str, *, run: Callable[..., str],
                 log: Callable[[str], None] = print, stays: bool = False,
                 noted: Callable[[str, str], None] | None = None) -> None:
        self.package = package
        # Told the library's path on the phone before it is pushed there:
        # a round cut short before it is put back leaves it (#1392).
        self.noted = noted
        self.device = device
        self.run = run
        self.log = log
        self.stays = stays
        self.media = f"/sdcard/Android/media/{package}"
        self._enabled = False
        self._live = False
        self._pushed = False
        # Tracing 2.0 switched on (#1385), and the directory its flushes
        # copied the app's files to.
        self.wire = False
        self._copies: str | None = None

    def _adb(self, *args: str) -> str:
        return self.run(["adb", "-s", self.device, *args])

    def _running(self) -> bool:
        import shlex
        return bool(self._adb("shell", f"pidof {shlex.quote(self.package)} || true").split())

    def _broadcast(self, action: str, *extras: str) -> tuple[int, dict[str, Any]]:
        out = self._adb("shell", "am", "broadcast", "-a", action,
                        "-n", f"{self.package}/{RECEIVER}", *extras)
        return answer(out)

    def _profiler(self, action: str) -> str:
        return self._adb("shell", "am", "broadcast", "-a", action,
                         "-n", f"{self.package}/{PROFILER}")

    def _refused(self, code: int, data: dict[str, Any]) -> RunnerError:
        why = _REFUSED.get(code) or data.get("message") or f"result {code}"
        version = f" (the app's tracing-perfetto is {data['requiredVersion']})" \
            if data.get("requiredVersion") else ""
        return RunnerError(f"runner.compose_names: {self.package} did not switch its "
                           f"Perfetto SDK on: {why}{version}")

    def __enter__(self) -> Names:
        try:
            self._switch_on()
        except BaseException:
            self.__exit__(None, None, None)
            raise
        return self

    def _switch_on(self) -> None:
        # Asked before the first broadcast, which starts an app that is not
        # running to deliver itself.
        live = self.stays and self._running()
        action, keep = (ENABLE_NOW, ()) if live else (ENABLE, ("--es", "persistent", "true"))
        if live:
            where = ("on in the running app, which stays on the screen it is on: "
                     "reset_policy: none stops nothing, and neither do the names")
        elif self.stays:
            where = ("on for the app's next start: it was not running, and is left "
                     "stopped, as it was found")
        else:
            where = "on for every cold start of the set"
        code, data = self._broadcast(action, *keep)
        if code == 2:
            self.log("  composable names: the app's Perfetto SDK was on already, and is "
                     "left as it is")
            return
        if code == 11:
            version = str(data.get("requiredVersion") or "")
            if not version:
                raise self._refused(code, data)
            abi = self._adb("shell", "getprop", "ro.product.cpu.abi").strip()
            local = library(version, abi, self.log)
            on_device = f"{self.media}/{LIBRARY}"
            self._adb("shell", "mkdir", "-p", self.media)
            if self.noted is not None:
                self.noted(self.device, on_device)
            self._adb("push", str(local), on_device)
            self._pushed = True
            code, data = self._broadcast(action, "--es", "path", on_device, *keep)
            if code not in (1, 2):
                raise self._refused(code, data)
            self._enabled = code == 1 and not live
            self._live = code == 1 and live
            self.log(f"  composable names: tracing-perfetto {version}, its library for "
                     f"{abi} pushed, the Perfetto SDK {where}")
        elif code == 1:
            self._enabled = not live
            self._live = live
            self.log(f"  composable names: with the library the app carries, the "
                     f"Perfetto SDK {where}")
        else:
            # Nothing answers for an app that is not there either, and the
            # sentence about its missing receiver was said of one (#385).
            if code == 0 and not installed(self.device, self.package, self.run):
                raise RunnerError(
                    f"runner.compose_names: {self.package} is not installed on "
                    f"{self.device}, so nothing answered. Install the build you "
                    f"mean to measure, and collect again.")
            # runtime-tracing 1.13 and later has no `TracingReceiver`, and
            # writes through Tracing 2.0 (#1385).
            if code != 0 or answer(self._profiler(START))[0] != 1:
                raise self._refused(code, data)
            self.wire = True
            self.log(f"  composable names: Tracing 2.0, which runtime-tracing 1.13 and "
                     f"later writes through, {where}; the app's own trace is appended "
                     f"to each repeat's")
        if live:
            return
        # The broadcast started the app to deliver it; the first repeat starts
        # it again, cold, with the SDK loading as it starts.
        self._adb("shell", "am", "force-stop", self.package)

    def take(self, trace: Path) -> int:
        """The app's in-process trace of the repeat just recorded, appended to
        `trace`, pulled from the phone: how many bytes it added.

        Only Tracing 2.0 keeps one; the Perfetto SDK writes into the system's
        trace, and nothing is added. The app has to be up: a flush asked of
        an app that is not starts a process with nothing in it, and its file
        would be the newest. A repeat whose trace gets none says so, and the
        report counts the repeats that had names.
        """
        if not self.wire:
            return 0
        if not self._running():
            self.log("      [!] composable names: the app was not running when the repeat "
                     "ended, so its own trace was not flushed, and this trace has none")
            return 0
        code, where = flushed(self._profiler(FLUSH))
        if code not in (FLUSHED, FLUSHED_LATE) or not where:
            self.log(f"      [!] composable names: the app's flush answered {code}, and this "
                     f"trace has none")
            return 0
        if code == FLUSHED_LATE:
            self.log("      [!] composable names: the app's tracing started with the flush, "
                     "not with its process: it does not start Tracing 2.0 at its launch, "
                     "and the launch has no names")
        self._copies = where
        listed = self._adb("shell", "ls", "-1", where).split()
        newest = _newest(listed)
        if newest is None:
            self.log("      [!] composable names: the app's flush copied no trace, and this "
                     "trace has none")
            return 0
        if self.noted is not None:
            for name in listed:
                self.noted(self.device, f"{where}/{name}")
        part = trace.with_name(f".{trace.name}.app")
        try:
            self._adb("pull", f"{where}/{newest}", str(part))
            with open(trace, "ab") as whole, open(part, "rb") as own:
                shutil.copyfileobj(own, whole)
            return part.stat().st_size
        finally:
            part.unlink(missing_ok=True)

    def _wire_off(self) -> None:
        """Tracing 2.0 switched off, and the files the set left cleared."""
        try:
            # START clears the app's files no process holds open, and switches
            # on; STOP switches off.
            self._profiler(START)
            if answer(self._profiler(STOP))[0] != 1:
                # Unanswered, as an app asleep on a locked phone answers:
                # the switch is the component, put back as the manifest
                # has it, disabled.
                self._adb("shell", "pm", "default-state", f"{self.package}/{ENABLED}")
            self.log("  put back: composable names, Tracing 2.0 switched off and the "
                     "app's trace files cleared")
        except RunnerError as e:
            self.log(f"  [!] could not put back composable names: {e.gist or e}")
        if self._copies:
            try:
                self._adb("shell", "rm", "-rf", self._copies)
            except RunnerError as e:
                self.log(f"  [!] could not remove the app's flushed traces: {e.gist or e}")
            self._copies = None
        self.wire = False

    def __exit__(self, *exc) -> bool:
        if self.wire:
            self._wire_off()
        if self._live:
            self.log("  put back: composable names, as far as a running app lets them: "
                     "nothing switches them on at its next start, and the process "
                     "running now keeps its Perfetto SDK until it ends")
            self._live = False
        if self._enabled:
            try:
                code, _ = self._broadcast(DISABLE)
                if code != 1:
                    # Unanswered, as an app asleep on a locked phone left it:
                    # `result=0` and the config still there. The config is
                    # what the app reads at its start, so removing it is the
                    # same as switching the SDK off.
                    self._adb("shell", "rm", "-f", f"{self.media}/{CONFIG}")
                self.log("  put back: composable names")
            except RunnerError as e:
                self.log(f"  [!] could not put back composable names: {e.gist or e}")
            self._enabled = False
        if self._pushed:
            try:
                self._adb("shell", "rm", "-f", f"{self.media}/{LIBRARY}")
            except RunnerError as e:
                self.log(f"  [!] could not remove the pushed library: {e.gist or e}")
            self._pushed = False
        return False
